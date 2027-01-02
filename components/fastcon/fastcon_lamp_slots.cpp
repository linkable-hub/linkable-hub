// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#include "fastcon_lamp_slots.h"
#ifdef USE_FASTCON_LAMP_SLOTS

#include <algorithm>
#include <cstddef>
#include <cstdio>
#include <cstring>
#include <memory>
#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"
#include "fastcon_types.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.slots";

// Two copies of the list, written in turn: a write that is cut off leaves the older one. Each has a sequence number
// and a checksum. The size does not depend on the number of slots, so changing `lamp_slots:` keeps the list.
static const uint32_t SLOTS_PREF_HASH[2] = {0x736c7431, 0x736c7432};  // "slt1", "slt2"
static const uint8_t SLOTS_STORE_VERSION = 1;
struct StoredLamp {
  uint32_t uid;
  uint8_t id;
  uint8_t kvno;
  uint8_t type;
  uint8_t reserved;
  uint8_t did[6];
  char name[FastconLampSlots::MAX_NAME + 2];  // ends with at least one 0
};
struct StoredRemoved {
  uint8_t id;  // 0 = no entry
  uint8_t kvno;
  uint8_t did[6];
};
struct StoredSlots {
  uint8_t version;
  uint8_t count;
  uint16_t reserved;
  uint32_t seq;
  StoredLamp lamps[FastconLampSlots::MAX_LAMPS];
  StoredRemoved removed[FastconLampSlots::MAX_REMOVED];
  uint32_t crc;
};
static_assert(sizeof(StoredLamp) == 56 && sizeof(StoredSlots) == 12 + 32 * 56 + 32 * 8, "the layout in flash must not change");

static const uint32_t RESTART_DELAY_MS = 5000;     // after the last change, so several become one restart
static const uint32_t RESTART_MAX_WAIT_MS = 60000;  // for commands and deliveries: a silent lamp can't hold it longer
static const uint32_t RESTART_MAX_PAIR_MS = 600000;  // for somebody who is adding lamps
static const uint32_t SAVE_RETRY_MS = 10000;
static const uint32_t KEYS_CHECK_MS = 5000;
// An update that reports nothing for this long has ended without saying so.
static const uint32_t UPDATE_TIMEOUT_MS = 120000;

static uint32_t crc32_(const uint8_t *data, size_t len) {
  uint32_t crc = 0xffffffff;
  for (size_t i = 0; i < len; i++) {
    crc ^= data[i];
    for (int k = 0; k < 8; k++)
      crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
  }
  return ~crc;
}

static const char *const TYPE_NAMES[] = {"rgbcw", "rgbw", "rgb", "cct", "dimmable"};

static const char *type_name(LampKind t) {
  const auto i = static_cast<size_t>(t);
  return i < 5 ? TYPE_NAMES[i] : "?";
}

static LampKind parse_type(const std::string &s) {
  for (size_t i = 0; i < 5; i++)
    if (s == TYPE_NAMES[i])
      return static_cast<LampKind>(i);
  return LampKind::INVALID;
}

static bool did_known(const std::array<uint8_t, 6> &did) { return did != std::array<uint8_t, 6>{}; }

static bool parse_did(const std::string &text, std::array<uint8_t, 6> &did) {
  if (text.size() != 12)
    return false;
  for (size_t i = 0; i < 12; i++) {
    const char c = text[i];
    const int v = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
    if (v < 0)
      return false;
    did[i / 2] = static_cast<uint8_t>((did[i / 2] << 4) | v);
  }
  return did_known(did);
}

// Characters that show nothing, look like a plain space or change the direction of the text: with one of them two names could
// look the same, or a name could look like another one. {first, last}
static const uint32_t UNSEEN[][2] = {
    {0x00a0, 0x00a0}, {0x00ad, 0x00ad}, {0x034f, 0x034f}, {0x061c, 0x061c}, {0x115f, 0x1160}, {0x1680, 0x1680},
    {0x17b4, 0x17b5}, {0x180b, 0x180f}, {0x2000, 0x200f}, {0x2028, 0x202f}, {0x205f, 0x206f}, {0x2800, 0x2800},
    {0x3000, 0x3000}, {0x3164, 0x3164}, {0xfe00, 0xfe0f}, {0xfeff, 0xfeff}, {0xffa0, 0xffa0}, {0xfff0, 0xfffb},
    {0xfffe, 0xffff}, {0x1bca0, 0x1bca3}, {0x1d173, 0x1d17a}, {0xe0000, 0xe0fff}};

// Well-formed UTF-8 without control characters or those above.
static bool printable_utf8(const std::string &s) {
  for (size_t i = 0; i < s.size();) {
    const auto c = static_cast<uint8_t>(s[i]);
    const size_t n = c < 0x80 ? 1 : (c >> 5) == 6 ? 2 : (c >> 4) == 14 ? 3 : (c >> 3) == 30 ? 4 : 0;
    if (n == 0 || i + n > s.size())
      return false;
    uint32_t cp = n == 1 ? c : c & (0x7f >> n);
    for (size_t k = 1; k < n; k++) {
      const auto b = static_cast<uint8_t>(s[i + k]);
      if ((b & 0xc0) != 0x80)
        return false;
      cp = (cp << 6) | (b & 0x3f);
    }
    static const uint32_t MIN_CP[] = {0, 0, 0x80, 0x800, 0x10000};
    if (cp < 0x20 || (cp >= 0x7f && cp < 0xa0) || cp < MIN_CP[n] || (cp >= 0xd800 && cp <= 0xdfff) || cp > 0x10ffff)
      return false;
    for (const auto &range : UNSEEN)
      if (cp >= range[0] && cp <= range[1])
        return false;
    i += n;
  }
  return true;
}

static std::string lower(std::string s) {
  for (char &c : s)
    if (c >= 'A' && c <= 'Z')
      c = static_cast<char>(c + 32);
  return s;
}

// The device's name. Home Assistant shows "<device> Light", so "Porch light" becomes the device "Porch".
static std::string device_name(const std::string &name) {
  static const std::string TAIL = " light";
  if (name.size() > TAIL.size() && lower(name.substr(name.size() - TAIL.size())) == TAIL) {
    const std::string head = name.substr(0, name.find_last_not_of(' ', name.size() - TAIL.size()) + 1);
    if (!head.empty())
      return head;
  }
  return name;
}

// The light's key in ESPHome's API: from the uid, so it stays too. An odd factor gives every uid its own key.
static uint32_t entity_key(uint32_t uid) { return uid * 0x9e3779b1u; }

// The key of any light. ESPHome 2026.12 gave the function another name; the old one means something else there.
template<typename T> static auto key_of(const T *light, int) -> decltype(light->get_entity_key()) {
  return light->get_entity_key();
}
template<typename T> static uint32_t key_of(const T *light, long) { return light->get_object_id_hash(); }

void SlotLightState::setup() {
  light::LightState::setup();
  if (!this->has_lamp_)
    return;
  // The output takes the first write for the restored state and sends nothing. So there must be only one: a restored effect
  // does not go on (the lamp shows what it was sent last), and the default transition does not run from "off" to it.
  if (this->get_current_effect_index() != 0)
    this->stop_effect_();
  if (this->is_transitioning())
    this->set_immediately_(this->remote_values, true);
}

void FastconLampSlots::add_slot(FastconLight *output, SlotLightState *light, Device *device) {
  this->slots_.push_back(Slot{output, light, device, 0, 0, nullptr, {}});
}

LampKind FastconLampSlots::group_type_(uint8_t id) const {
  for (const auto &g : this->group_lamps_)
    if (g.id == id)
      return g.type;
  return LampKind::INVALID;
}

const char *FastconLampSlots::conflict_(uint8_t id, LampKind type) const {
  if ((this->configured_[id >> 3] >> (id & 7)) & 1)
    return "a light in the bridge's YAML has this light ID";
  for (const auto &g : this->group_lamps_)
    if (g.id == id && g.type != type)
      return "it is in a group light with another light_type";
  return nullptr;
}

FastconLampSlots::Lamp *FastconLampSlots::find_(int32_t id) {
  for (auto &l : this->lamps_)
    if (l.light_id == id)
      return &l;
  return nullptr;
}

FastconLampSlots::Lamp *FastconLampSlots::find_did_(const std::array<uint8_t, 6> &did) {
  if (!did_known(did))
    return nullptr;
  for (auto &l : this->lamps_)
    if (l.did == did)
      return &l;
  return nullptr;
}

const char *FastconLampSlots::check_name_(std::string &name, const Lamp *self) const {
  const size_t from = name.find_first_not_of(' ');
  name = from == std::string::npos ? "" : name.substr(from, name.find_last_not_of(' ') - from + 1);
  if (name.empty())
    return "the name is empty";
  if (name.size() > MAX_NAME)
    return "the name is longer than 40 bytes";
  if (!printable_utf8(name))
    return "the name has characters that can't be seen";
  for (const auto &l : this->lamps_)
    if (&l != self && lower(device_name(l.name)) == lower(device_name(name)))
      return "another lamp has this name";
  return nullptr;
}

std::string FastconLampSlots::free_name_(uint8_t id) const {
  std::string name = "Lamp " + std::to_string(id);
  for (int n = 2; this->check_name_(name, nullptr) != nullptr; n++)
    name = "Lamp " + std::to_string(id) + " (" + std::to_string(n) + ")";
  return name;
}

static const uint32_t NO_LAMPS_UID = 1;

uint32_t FastconLampSlots::new_uid_() const {
  while (true) {
    const uint32_t uid = random_uint32();
    const uint32_t key = entity_key(uid);
    // key ^ uid is where ESPHome saves the light's state, so that must be its own (and then the uid is). NO_LAMPS_UID is
    // the device "No added lamps".
    bool used = uid == 0 || uid == NO_LAMPS_UID || key == 0 || uid == key;
    for (const auto &l : this->lamps_)
      used = used || (entity_key(l.uid) ^ l.uid) == (key ^ uid);
    for (auto *d : App.get_devices())
      used = used || d->get_device_id() == uid;
    for (auto *l : App.get_lights())
      used = used || key_of(l, 0) == key;
    if (!used)
      return uid;
  }
}

// --- flash ---

void FastconLampSlots::load_() {
  std::unique_ptr<StoredSlots> best, st(new StoredSlots);
  bool damaged = false;
  for (uint8_t i = 0; i < 2; i++) {
    this->prefs_[i] = global_preferences->make_preference<StoredSlots>(SLOTS_PREF_HASH[i]);
    if (!this->prefs_[i].load(st.get()))
      continue;  // never written
    if (st->version != SLOTS_STORE_VERSION || st->count > MAX_LAMPS ||
        st->crc != crc32_(reinterpret_cast<const uint8_t *>(st.get()), offsetof(StoredSlots, crc))) {
      damaged = true;
      continue;
    }
    if (best == nullptr || static_cast<int32_t>(st->seq - best->seq) > 0) {
      best.reset(new StoredSlots(*st));
      this->next_copy_ = 1 - i;
    }
  }
  if (best == nullptr) {
    if (damaged) {
      ESP_LOGW(TAG, "The saved lamp list is damaged: no lamp has a slot light. Add the lamps again");
      this->message_ = "the saved lamp list is damaged, add the lamps again";
    }
    return;
  }
  if (damaged)
    ESP_LOGW(TAG, "One copy of the saved lamp list is damaged; using the other one");
  this->seq_ = best->seq;
  for (size_t i = 0; i < best->count; i++) {
    const StoredLamp &s = best->lamps[i];
    Lamp l;
    l.uid = s.uid;
    l.light_id = s.id;
    l.kvno = s.kvno;
    l.kind = static_cast<LampKind>(s.type);
    std::copy(s.did, s.did + 6, l.did.begin());
    l.name.assign(s.name, strnlen(s.name, sizeof(s.name)));
    bool ok = l.uid != 0 && l.light_id != 0 && s.type < 5 && this->find_(l.light_id) == nullptr && this->find_did_(l.did) == nullptr;
    for (const auto &other : this->lamps_)
      ok = ok && other.uid != l.uid;
    if (!ok) {
      ESP_LOGW(TAG, "Entry %u of the saved lamp list makes no sense and is left out", (unsigned) (i + 1));
      continue;
    }
    if (this->check_name_(l.name, nullptr) != nullptr) {
      l.name = this->free_name_(l.light_id);
      ESP_LOGW(TAG, "Light %u: the saved name can't be used, now \"%s\"", (unsigned) l.light_id, l.name.c_str());
    }
    this->lamps_.push_back(std::move(l));
  }
  for (const auto &s : best->removed) {
    if (s.id == 0)
      continue;
    this->removed_.push_back({s.id, s.kvno, {}});
    std::copy(s.did, s.did + 6, this->removed_.back().did.begin());
  }
}

bool FastconLampSlots::save_() {
  // With the list, not seconds later: if the power fails in between, a number must not find the choice of an earlier lamp.
  if (this->controller_ != nullptr)
    this->controller_->send_from_flush();
  std::unique_ptr<StoredSlots> st(new StoredSlots);
  memset(st.get(), 0, sizeof(StoredSlots));
  st->version = SLOTS_STORE_VERSION;
  st->count = static_cast<uint8_t>(this->lamps_.size());
  st->seq = this->seq_ + 1;
  for (size_t i = 0; i < this->lamps_.size(); i++) {
    const Lamp &l = this->lamps_[i];
    StoredLamp &s = st->lamps[i];
    s.uid = l.uid;
    s.id = l.light_id;
    s.kvno = l.kvno;
    s.type = static_cast<uint8_t>(l.kind);
    std::copy(l.did.begin(), l.did.end(), s.did);
    std::copy(l.name.begin(), l.name.end(), s.name);
  }
  for (size_t i = 0; i < this->removed_.size(); i++) {
    st->removed[i].id = this->removed_[i].id;
    st->removed[i].kvno = this->removed_[i].kvno;
    std::copy(this->removed_[i].did.begin(), this->removed_[i].did.end(), st->removed[i].did);
  }
  st->crc = crc32_(reinterpret_cast<const uint8_t *>(st.get()), offsetof(StoredSlots, crc));
  if (!this->prefs_[this->next_copy_].save(st.get()) || !global_preferences->sync())
    return false;
  this->seq_ = st->seq;
  this->next_copy_ = 1 - this->next_copy_;
  if (this->controller_ != nullptr)
    this->controller_->release_key_ring();
  return true;
}

void FastconLampSlots::changed_(bool restart) {
  this->dirty_ = true;
  this->restart_ = this->restart_ || restart;
  this->changed_at_ = millis();
  this->save_tried_at_ = this->changed_at_ - SAVE_RETRY_MS;  // on the next loop
  this->block_outputs_();
}

// --- lamps that are gone ---

uint8_t FastconLampSlots::key_of_(const Lamp &lamp) const {
  const uint8_t assigned = this->controller_->assigned_kvno(lamp.light_id);
  return assigned != 0 ? assigned : lamp.kvno != 0 ? lamp.kvno : this->controller_->base_kvno();
}

void FastconLampSlots::note_removed_(const Lamp &lamp, uint8_t kvno) {
  // One entry per light ID and key is enough for the warning.
  this->removed_.erase(std::remove_if(this->removed_.begin(), this->removed_.end(),
                                      [&](const Removed &r) { return r.id == lamp.light_id && r.kvno == kvno; }),
                       this->removed_.end());
  if (this->removed_.size() == MAX_REMOVED)
    this->removed_.erase(this->removed_.begin());
  this->removed_.push_back({lamp.light_id, kvno, lamp.did});
}

std::string FastconLampSlots::removed_note_(uint8_t id, uint8_t kvno, const std::array<uint8_t, 6> &did, bool forget) {
  bool found = false;
  for (size_t i = 0; i < this->removed_.size();) {
    const Removed &r = this->removed_[i];
    const bool same_lamp = did_known(did) && r.did == did;  // it was reset to be paired: its old number is gone
    const bool same_number = r.id == id && r.kvno == kvno;
    found = found || (same_number && !same_lamp);
    if (forget && (same_lamp || same_number)) {
      this->removed_.erase(this->removed_.begin() + i);
      continue;
    }
    i++;
  }
  if (!found)
    return "";
  ESP_LOGW(TAG, "Light ID %u on key %u belonged to a lamp that was removed here. Unless that lamp was reset, it still "
                "listens to it: then every command for light %u goes to both lamps",
           (unsigned) id, (unsigned) kvno, (unsigned) id);
  return "; a removed lamp had light ID " + std::to_string(id) + ": if it was not reset, both react";
}

static const char *const KEY_GONE = "the lamp's key is not stored";

void FastconLampSlots::block_outputs_() {
  for (auto &slot : this->slots_) {
    if (slot.uid == 0)
      continue;
    const Lamp *lamp = nullptr;
    for (const auto &l : this->lamps_)
      if (l.uid == slot.uid)
        lamp = &l;
    const char *why = nullptr;
    if (lamp == nullptr)
      why = "the lamp was removed from the lamp slots";
    else if (lamp->light_id != slot.id)
      why = "the lamp has another light ID now; the bridge restarts soon";
    else if (lamp->kvno != 0 && !this->controller_->has_key(lamp->kvno))
      why = KEY_GONE;
    if (why != nullptr && slot.blocked == nullptr)
      this->controller_->cancel_lights({slot.id});  // also what is queued: another lamp may have the number now
    if (why == nullptr && slot.blocked == KEY_GONE)
      this->say_("light " + std::to_string(slot.id) + ": its key is stored again");
    slot.blocked = why;
    slot.output->set_blocked(why);
  }
}

// --- start-up ---

void FastconLampSlots::begin() {
  for (int id = 1; id <= 255; id++)
    if (this->controller_->has_light_entity(static_cast<uint8_t>(id)))
      this->configured_[id >> 3] |= static_cast<uint8_t>(1u << (id & 7));
  this->load_();
  size_t used = 0;
  for (const auto &lamp : this->lamps_) {
    const char *why = this->conflict_(lamp.light_id, lamp.kind);
    if (why == nullptr && used == this->slots_.size())
      why = "there are more lamps than lamp slots";
    if (why != nullptr) {
      ESP_LOGW(TAG, "Light %u \"%s\" has no slot light: %s", (unsigned) lamp.light_id, lamp.name.c_str(), why);
      this->message_ = "light " + std::to_string(lamp.light_id) + " has no slot light: " + why;
      continue;
    }
    this->announce_(this->slots_[used++], lamp);
  }
  for (size_t i = used; i < this->slots_.size(); i++)
    this->slots_[i].light->set_save_enabled(false);  // no lamp, no state worth a flash write
  if (used == this->slots_.size())
    return;
  // ESPHome sends Home Assistant every sub-device of the firmware, used or not. Those of the empty slots become copies of a
  // device that is there anyway, which Home Assistant takes for one and the same, or say that there are no lamps.
  Device *filler = nullptr;
  for (auto *device : App.get_devices()) {
    const bool of_slot = std::any_of(this->slots_.begin(), this->slots_.end(),
                                     [device](const Slot &slot) { return slot.device == device; });
    if (filler == nullptr && !of_slot)
      filler = device;
  }
  if (filler == nullptr) {
    filler = this->slots_[0].device;
    if (used == 0) {
      filler->set_device_id(NO_LAMPS_UID);
      filler->set_name("No added lamps");
    }
  }
  for (size_t i = used; i < this->slots_.size(); i++)
    if (this->slots_[i].device != filler)
      *this->slots_[i].device = *filler;
}

void FastconLampSlots::announce_(Slot &slot, const Lamp &lamp) {
  slot.uid = lamp.uid;
  slot.id = lamp.light_id;
  snprintf(slot.name, sizeof(slot.name), "%s", device_name(lamp.name).c_str());
  slot.device->set_device_id(lamp.uid);
  slot.device->set_name(slot.name);
  FastconLight *out = slot.output;
  switch (lamp.kind) {
    case LampKind::CCT:
      out->set_kind(1);
      break;
    case LampKind::DIMMABLE:
      out->set_kind(2);
      break;
    case LampKind::RGBCW:
      out->set_supports_cwww(true);
      break;
    case LampKind::RGBW:
      out->set_color_interlock(true);
      if (this->state_from_replies_) {
        out->set_state_from_replies(true);
        out->set_state_reply_hold(this->state_reply_hold_ms_);
      }
      break;
    default:
      break;
  }
  out->set_light_id(lamp.light_id);
  out->set_controller(this->controller_);  // from now on the light ID counts as one with a light
  slot.light->take_lamp(entity_key(lamp.uid));
}

void FastconLampSlots::check_registered_() {
  size_t missing = 0;
  for (const auto &slot : this->slots_) {
    bool device = false, light = false;
    for (auto *d : App.get_devices())
      device = device || d == slot.device;
    for (auto *l : App.get_lights())
      light = light || l == slot.light;
    const bool right = slot.uid == 0 ? slot.light->is_internal()
                                     : !slot.light->is_internal() && key_of(slot.light, 0) == entity_key(slot.uid) &&
                                           slot.light->get_device_id() == slot.uid;
    if (!device || !light || !right)
      missing++;
  }
  if (missing == 0)
    return;
  ESP_LOGE(TAG, "%u of %u lamp slots are not set up in ESPHome as they should be; their lamps may be missing in Home "
                "Assistant. Please report this with your ESPHome version",
           (unsigned) missing, (unsigned) this->slots_.size());
  this->message_ = "error: " + std::to_string(missing) + " lamp slots are not set up in ESPHome, see the bridge's log";
}

// The YAML has another key now, and the ring dropped the keys these lamps are on. Without a note of that here, a lamp on the
// base key would follow the new one. It is saved at once: the controller writes its ring in its first loop. False: not saved.
bool FastconLampSlots::keys_dropped_() {
  bool changed = false;
  for (auto &lamp : this->lamps_) {
    // The ring's number can belong to the lamp of a light in the YAML, see keys_loop_().
    uint8_t kvno = this->conflict_(lamp.light_id, lamp.kind) != nullptr ? 0 : this->controller_->dropped_kvno(lamp.light_id);
    if (kvno == 0 && lamp.kvno == 0)  // if the ring has a number for it that stays, keys_loop_() sets that
      kvno = this->controller_->dropped_kvno(0);
    if (kvno == 0 || kvno == lamp.kvno)
      continue;
    lamp.kvno = kvno;
    changed = true;
  }
  if (!changed || this->save_())
    return true;
  this->changed_(false);
  return false;
}

void FastconLampSlots::setup() {
  const bool saved = this->keys_dropped_();
  this->keys_loop_();
  if (!saved)
    this->controller_->hold_key_ring();
  this->keys_checked_at_ = millis();
  for (const auto &lamp : this->lamps_) {
    if (lamp.kvno == 0 || this->controller_->has_key(lamp.kvno))
      continue;
    ESP_LOGW(TAG, "Light %u was on key %u, which the bridge no longer has", (unsigned) lamp.light_id, (unsigned) lamp.kvno);
    this->message_ = "light " + std::to_string(lamp.light_id) + ": its key " + std::to_string(lamp.kvno) + " is not stored";
  }
  this->check_registered_();
#ifdef USE_OTA_STATE_LISTENER
  ota::get_global_ota_callback()->add_global_state_listener(this);
#endif
  this->publish_();
}

#ifdef USE_OTA_STATE_LISTENER
void FastconLampSlots::on_ota_global_state(ota::OTAState state, float progress, uint8_t error,
                                            ota::OTAComponent *component) {
  // Completed counts too: the update restarts the bridge itself.
  this->updating_ = state == ota::OTA_STARTED || state == ota::OTA_IN_PROGRESS || state == ota::OTA_COMPLETED;
  this->update_seen_at_ = millis();
}
#endif

bool FastconLampSlots::updating_now_(uint32_t now) const {
  return this->updating_ && now - this->update_seen_at_ < UPDATE_TIMEOUT_MS;
}

void FastconLampSlots::keys_loop_() {
  // The key ring decides; the list keeps a copy of the numbers. The ring is saved apart: if it was lost, a lamp has no
  // number there, and gets it back from the list as soon as the key is there again.
  bool changed = false;
  for (auto &lamp : this->lamps_) {
    if (this->conflict_(lamp.light_id, lamp.kind) != nullptr)
      continue;
    const uint8_t kvno = this->controller_->assigned_kvno(lamp.light_id);
    if (kvno == 0) {
      if (lamp.kvno != 0 && this->controller_->has_key(lamp.kvno))
        this->controller_->set_light_kvno({lamp.light_id}, lamp.kvno);
    } else if (kvno != lamp.kvno) {
      lamp.kvno = kvno;
      changed = true;
    }
  }
  if (changed)
    this->changed_(false);
  this->block_outputs_();
}

void FastconLampSlots::loop() {
  const uint32_t now = millis();
  if (!this->paired_.empty()) {
    const auto paired = std::move(this->paired_);
    this->paired_.clear();
    for (const auto &p : paired)
      this->fill_from_pairing_(p);
  }
  if (this->wanted_id_ != 0 && !this->controller_->is_pairing_lamps()) {
    this->say_("light " + std::to_string(this->wanted_id_) + " \"" + this->wanted_name_ + "\" was not paired");
    this->wanted_id_ = 0;
  }
  if (now - this->keys_checked_at_ >= KEYS_CHECK_MS) {
    this->keys_checked_at_ = now;
    this->keys_loop_();
  }
  if (this->dirty_ && now - this->save_tried_at_ >= SAVE_RETRY_MS) {
    this->save_tried_at_ = now;
    if (this->save_()) {
      this->dirty_ = false;
      if (this->save_failed_)
        this->say_("saved");
      this->save_failed_ = false;
    } else if (!this->save_failed_) {
      this->save_failed_ = true;
      this->say_("the lamp list could not be saved; trying again");
    }
  }
  if (!this->restart_ || this->dirty_)
    return;
  const uint32_t waited = now - this->changed_at_;
  bool wait = waited < RESTART_DELAY_MS || this->updating_now_(now);
  // Pairing, or a lamp that somebody has just accepted.
  wait = wait || (waited < RESTART_MAX_PAIR_MS && (this->controller_->pairing_waits() || this->controller_->restart_held(true)));
#ifdef USE_LIGHT_SHOWS
  wait = wait || this->controller_->show_running();  // it has a time limit of its own (max_run_time)
#endif
  if (wait) {
    this->restart_free_at_ = now;
    return;
  }
  // What was sent until now gets its time from here on, so also what a show gives back at its end.
  if (now - this->restart_free_at_ < RESTART_MAX_WAIT_MS &&
      (this->controller_->delivery_pending() != 0 || !this->controller_->is_queue_empty() ||
       this->controller_->restart_held(false)))
    return;
  this->restart_ = false;
  ESP_LOGI(TAG, "Restarting so that Home Assistant reads the changed lights");
  this->controller_->restarting();
  App.safe_reboot();
}

void FastconLampSlots::dump_config() {
  ESP_LOGCONFIG(TAG, "Lamp slots: %u, lamps in the list: %u", (unsigned) this->slots_.size(),
                (unsigned) this->lamps_.size());
  for ([[maybe_unused]] const auto &l : this->lamps_)
    ESP_LOGCONFIG(TAG, "  Light %u: \"%s\", %s, key %u", (unsigned) l.light_id, l.name.c_str(), type_name(l.kind),
                  (unsigned) this->controller_->light_kvno(l.light_id));
}

// --- status ---

void FastconLampSlots::publish_() {
  if (this->status_sensor_ == nullptr)
    return;
  std::string out = std::to_string(this->lamps_.size()) + "/" + std::to_string(this->slots_.size());
  if (!this->message_.empty())
    out += "; " + this->message_;
  this->status_sensor_->publish_state(out);
}

void FastconLampSlots::say_(const std::string &message) {
  ESP_LOGI(TAG, "%s", message.c_str());
  this->message_ = message;
  this->publish_();
}

bool FastconLampSlots::refuse_(const char *what, const std::string &why) {
  ESP_LOGW(TAG, "%s refused: %s", what, why.c_str());
  this->last_error_ = why;
  this->message_ = std::string(what) + " refused: " + why;
  this->publish_();
  return false;
}

void FastconLampSlots::report() {
  ESP_LOGI(TAG, "Lamps in the list: %u, slots: %u", (unsigned) this->lamps_.size(), (unsigned) this->slots_.size());
  LampSlotReport out;
  out.used = static_cast<uint8_t>(this->lamps_.size());
  out.slots = static_cast<uint8_t>(this->slots_.size());
  if (this->lamps_.empty()) {
    this->slot_callbacks_.call(out);
    return;
  }
  for (const auto &l : this->lamps_) {
    out.light_id = l.light_id;
    out.kvno = this->key_of_(l);
    out.light_type = type_name(l.kind);
    out.name = l.name;
    out.device_id.clear();
    if (did_known(l.did)) {
      char hex[13];
      snprintf(hex, sizeof(hex), "%02x%02x%02x%02x%02x%02x", l.did[0], l.did[1], l.did[2], l.did[3], l.did[4], l.did[5]);
      out.device_id = hex;
    }
    const char *why = this->conflict_(l.light_id, l.kind);
    for (const auto &slot : this->slots_)
      if (slot.uid == l.uid)
        why = slot.blocked != nullptr ? slot.blocked : "yes";
    out.has_light = why != nullptr ? why : this->restart_ ? "after the restart" : "there are more lamps than lamp slots";
    ESP_LOGI(TAG, "  Light %u \"%s\": %s, key %u, light: %s", (unsigned) l.light_id, l.name.c_str(),
             out.light_type.c_str(), (unsigned) out.kvno, out.has_light.c_str());
    this->slot_callbacks_.call(out);
  }
}

// --- actions ---

bool FastconLampSlots::pair_lamp(int32_t light_id, const std::string &name_in, const std::string &device_id,
                                  int32_t seconds, bool force) {
  static const char *const WHAT = "Pairing";
  std::array<uint8_t, 6> did{};
  std::string name = name_in;
  if (light_id < 1 || light_id > 255)
    return this->refuse_(WHAT, "the light ID must be 1 to 255");
  if (!parse_did(device_id, did))
    return this->refuse_(WHAT, "the device ID must be 12 hex digits");
  const Lamp *self = this->find_did_(did);  // paired again: it keeps its entity
  const Lamp *holder = this->find_(light_id);
  if (holder != nullptr && holder != self)
    return this->refuse_(WHAT, "light " + std::to_string(light_id) + " is \"" + holder->name + "\"; remove it first");
  if ((this->configured_[light_id >> 3] >> (light_id & 7)) & 1)
    return this->refuse_(WHAT, "a light in the bridge's YAML has light ID " + std::to_string(light_id));
  if (const char *why = this->check_name_(name, self))
    return this->refuse_(WHAT, why);
  if (!this->controller_->has_key())
    return this->refuse_(WHAT, FastconController::NO_KEY);
  if (self == nullptr && this->lamps_.size() >= this->slots_.size())
    return this->refuse_(WHAT, "all " + std::to_string(this->slots_.size()) + " lamp slots are in use");
  if (this->controller_->is_pairing_lamps())
    return this->refuse_(WHAT, "the bridge is already pairing");
  this->controller_->pair_device(light_id, seconds, device_id, force);
  if (!this->controller_->is_pairing_lamps())
    return this->refuse_(WHAT, "see the bridge's log");
  this->wanted_id_ = static_cast<uint8_t>(light_id);
  this->wanted_did_ = did;
  this->wanted_name_ = name;
  this->say_("pairing light " + std::to_string(light_id) + " \"" + name + "\"" +
             this->removed_note_(this->wanted_id_, this->controller_->active_kvno(), did, false));
  return true;
}

bool FastconLampSlots::add_lamp(int32_t light_id, const std::string &name_in, const std::string &light_type,
                                 int32_t key_number) {
  return this->add_(light_id, name_in, parse_type(light_type), key_number);
}

int FastconLampSlots::add(uint8_t light_id, uint8_t kvno, LampKind kind, const std::string &name) {
  if (kind > LampKind::DIMMABLE)
    kind = LampKind::INVALID;
  if (!this->add_(light_id, name.empty() ? this->free_name_(light_id) : name, kind, kvno))
    return -1;
  return static_cast<int>(this->lamps_.size()) - 1;
}

bool FastconLampSlots::add_(int32_t light_id, const std::string &name_in, LampKind type, int32_t key_number) {
  static const char *const WHAT = "Adding";
  this->last_error_.clear();
  std::string name = name_in;
  if (light_id < 1 || light_id > 255)
    return this->refuse_(WHAT, "the light ID must be 1 to 255");
  if (type == LampKind::INVALID)
    return this->refuse_(WHAT, "light_type must be rgbcw, rgbw, rgb, cct or dimmable");
  if (const Lamp *holder = this->find_(light_id))
    return this->refuse_(WHAT, "light " + std::to_string(light_id) + " is \"" + holder->name + "\"");
  const auto id = static_cast<uint8_t>(light_id);
  if (const char *why = this->conflict_(id, type))
    return this->refuse_(WHAT, "light " + std::to_string(light_id) + ": " + why);
  if (const char *why = this->check_name_(name, nullptr))
    return this->refuse_(WHAT, why);
  if (key_number != 0 && (key_number < 1 || key_number > 255 || !this->controller_->has_key(static_cast<uint8_t>(key_number))))
    return this->refuse_(WHAT, "key " + std::to_string(key_number) + " is not stored");
  if (this->lamps_.size() >= this->slots_.size())
    return this->refuse_(WHAT, "all " + std::to_string(this->slots_.size()) + " lamp slots are in use");
  if (key_number != 0)
    this->controller_->set_light_kvno({light_id}, key_number);
  Lamp lamp;
  lamp.uid = this->new_uid_();
  lamp.light_id = id;
  lamp.kvno = this->controller_->assigned_kvno(id);
  lamp.kind = type;
  lamp.name = name;
  this->lamps_.push_back(lamp);
  this->controller_->send_from_forget(id);  // left from a light in an older YAML
  std::string note;
  if (key_number == 0 && lamp.kvno != 0 && lamp.kvno != this->controller_->base_kvno())
    note = "; on key " + std::to_string(lamp.kvno) + ", remembered for this light ID";
  note += this->removed_note_(id, this->key_of_(lamp), {}, true);
  this->changed_(true);
  this->say_("added light " + std::to_string(light_id) + " \"" + name + "\"; restarting soon" + note);
  return true;
}

bool FastconLampSlots::rename_lamp(int32_t light_id, const std::string &name_in) {
  static const char *const WHAT = "Renaming";
  this->last_error_.clear();
  std::string name = name_in;
  Lamp *lamp = this->find_(light_id);
  if (lamp == nullptr)
    return this->refuse_(WHAT, "no slot has light " + std::to_string(light_id));
  if (const char *why = this->check_name_(name, lamp))
    return this->refuse_(WHAT, why);
  if (name == lamp->name)
    return true;
  lamp->name = name;
  this->changed_(true);
  this->say_("light " + std::to_string(light_id) + " is now \"" + name + "\"; restarting soon");
  return true;
}

bool FastconLampSlots::set_lamp_type(int32_t light_id, const std::string &light_type) {
  static const char *const WHAT = "Changing the type";
  Lamp *lamp = this->find_(light_id);
  const LampKind type = parse_type(light_type);
  if (lamp == nullptr)
    return this->refuse_(WHAT, "no slot has light " + std::to_string(light_id));
  if (type == LampKind::INVALID)
    return this->refuse_(WHAT, "light_type must be rgbcw, rgbw, rgb, cct or dimmable");
  if (const char *why = this->conflict_(lamp->light_id, type))
    return this->refuse_(WHAT, "light " + std::to_string(light_id) + ": " + why);
  if (type == lamp->kind)
    return true;
  lamp->kind = type;
  this->changed_(true);
  this->say_("light " + std::to_string(light_id) + " is now " + light_type + "; restarting soon");
  return true;
}

bool FastconLampSlots::remove_lamp(int32_t light_id) {
  this->last_error_.clear();
  const Lamp *lamp = this->find_(light_id);
  if (lamp == nullptr)
    return this->refuse_("Removing", "no slot has light " + std::to_string(light_id));
  const std::string name = lamp->name;
  this->note_removed_(*lamp, this->key_of_(*lamp));
  this->lamps_.erase(this->lamps_.begin() + (lamp - this->lamps_.data()));
  if (this->controller_ != nullptr)
    this->controller_->send_from_forget(static_cast<uint8_t>(light_id));  // another lamp may get the number
  this->changed_(true);
  this->say_("removed light " + std::to_string(light_id) + " \"" + name + "\"; restarting soon");
  return true;
}

// --- pairing ---

bool FastconLampSlots::light_id_taken(uint8_t id, const std::vector<std::array<uint8_t, 6>> &only) const {
  for (const auto &l : this->lamps_)
    if (l.light_id == id)
      return !(only.size() == 1 && did_known(l.did) && only[0] == l.did);
  return false;
}

bool FastconLampSlots::lamp_listed(uint8_t id) const {
  return std::any_of(this->lamps_.begin(), this->lamps_.end(), [id](const Lamp &l) { return l.light_id == id; });
}

void FastconLampSlots::lamp_paired(uint8_t id, const std::array<uint8_t, 6> &device_id, uint16_t type) {
  this->paired_.push_back({id, device_id, type});
}

void FastconLampSlots::fill_from_pairing_(const Paired &p) {
  static const char *const WHAT = "A slot light for the paired lamp";
  const std::string light = "light " + std::to_string(p.id);
  std::string name;
  if (this->wanted_id_ == p.id && this->wanted_did_ == p.did) {
    name = this->wanted_name_;
    this->wanted_id_ = 0;
  }
  if ((this->configured_[p.id >> 3] >> (p.id & 7)) & 1) {
    // Its light is the one in the YAML.
    if (const Lamp *old = this->find_did_(p.did))
      this->say_("\"" + old->name + "\" is now " + light + ", a light in the YAML; remove light " +
                 std::to_string(old->light_id));
    return;
  }

  const FastconTypeClass type_class = fastcon_type_class(p.type);
  LampKind type = parse_type(fastcon_type_light_type(type_class));
  Lamp *lamp = this->find_did_(p.did);
  Lamp *holder = this->find_(p.id);
  if (type == LampKind::INVALID) {
    // Not in our table: as set before, or like the group light it is in, or on/off and brightness only.
    type = lamp != nullptr ? lamp->kind : holder != nullptr && !did_known(holder->did) ? holder->kind
                                                                                       : this->group_type_(p.id);
    if (type == LampKind::INVALID)
      type = LampKind::DIMMABLE;
  }
  bool shown_changes = false;
  if (holder != nullptr && holder != lamp) {
    if (lamp == nullptr && !did_known(holder->did)) {
      // Added by number, so the list can't tell whether this is that lamp. Pairing it needed `force`.
      ESP_LOGW(TAG, "Light %u: \"%s\" was added without a device ID; the lamp just paired is taken for it",
               (unsigned) p.id, holder->name.c_str());
      lamp = holder;
    } else {
      // Another lamp has the number now: never the old one's entity.
      ESP_LOGW(TAG, "Light %u: \"%s\" lost its light ID to another lamp and is removed", (unsigned) p.id,
               holder->name.c_str());
      // Its old key: the light ID is on the new lamp's key by now.
      this->note_removed_(*holder, holder->kvno != 0 ? holder->kvno : this->controller_->base_kvno());
      this->lamps_.erase(this->lamps_.begin() + (holder - this->lamps_.data()));
      this->controller_->send_from_forget(p.id);
      lamp = this->find_did_(p.did);
      shown_changes = true;
    }
  }
  std::string why;
  if (const char *conflict = this->conflict_(p.id, type))
    why = conflict;
  else if (lamp == nullptr && this->lamps_.size() >= this->slots_.size())
    why = "all " + std::to_string(this->slots_.size()) + " lamp slots are in use";
  if (!why.empty()) {
    if (shown_changes)
      this->changed_(true);  // a lamp was removed above
    this->refuse_(WHAT, light + ": " + why);
    return;
  }
  if (lamp == nullptr) {
    if (name.empty() || this->check_name_(name, nullptr) != nullptr)
      name = this->free_name_(p.id);
    Lamp fresh;
    fresh.uid = this->new_uid_();
    this->lamps_.push_back(fresh);
    lamp = &this->lamps_.back();
    this->controller_->send_from_forget(p.id);
    shown_changes = true;
  } else if (name.empty() || this->check_name_(name, lamp) != nullptr) {
    name = lamp->name;
  }
  shown_changes = shown_changes || lamp->light_id != p.id || lamp->kind != type || lamp->name != name;
  if (lamp->light_id != 0 && lamp->light_id != p.id)
    this->controller_->send_from_move(lamp->light_id, p.id);
  lamp->light_id = p.id;
  lamp->did = p.did;
  lamp->kind = type;
  lamp->name = name;
  lamp->kvno = this->controller_->assigned_kvno(p.id);
  const std::string note = this->removed_note_(p.id, this->key_of_(*lamp), p.did, true);
  this->changed_(shown_changes);
  std::string message = "paired " + light + " \"" + name + "\" as " + type_name(type);
  if (type_class == FastconTypeClass::UNKNOWN)
    message += " (type " + std::to_string(p.type) + " is not known, set its light_type)";
  this->say_(message + (shown_changes ? "; restarting soon" : "") + note);
}

}  // namespace fastcon
}  // namespace esphome
#endif  // USE_FASTCON_LAMP_SLOTS
