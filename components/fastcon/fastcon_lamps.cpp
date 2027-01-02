// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2026 christian881980-cpu (esphome-fastcon group light, MIT)
// Copyright (c) 2026 MajorMaxdom
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Lamp-agnostic control: commands name their light IDs, so the firmware needs no per-lamp entities and
// adding, removing or renaming a lamp never needs a rebuild. Home Assistant keeps the lamp list and may
// send it here (set_lamps) for the screen and the logs.
#include <algorithm>
#include <cstring>
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"
#include "fastcon_color_helpers.h"
#include "fastcon_controller.h"
#include "protocol.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.lamps";

static const uint8_t KIND_COLOR = 0;
static const uint8_t KIND_CCT = 1;
static const uint8_t KIND_DIMMABLE = 2;
static const uint8_t TEMP_GROUP_ID = 0xFD;
static const unsigned TEMP_GROUP_SPAN = 13 * 8;  // IDs one temporary-group bitmap can hold
static const uint32_t IDENTIFY_STEP_MS = 700;

// Flash layout of the stored lamp list. Changing it needs a new hash, which drops the stored list.
static const size_t STORED_LAMPS = 64;
// Names are cut to this many bytes (at a UTF-8 character boundary) when the list is set, not only when it
// is stored, so the list in RAM, in flash and the signature Home Assistant computes always agree.
// The Home Assistant side applies the same limits.
static const size_t STORED_NAME = 40;
struct StoredLamp {
  uint8_t id;
  uint8_t kind;
  uint16_t type_code;
  char name[STORED_NAME];
};
// `count` carries STORED_FROM_API when the list came from Home Assistant: then an empty list (count 0) is a real
// list and survives a reboot. Older builds never set it (and read a flagged count as damaged: default list).
static const uint16_t STORED_FROM_API = 0x8000;
struct StoredLamps {
  uint16_t count;
  StoredLamp lamps[STORED_LAMPS];
};
static const uint32_t LAMPS_PREF_HASH = 0x6c616d71;  // "lamp", v2 (40-byte names)

static std::vector<uint8_t> valid_ids(const std::vector<int32_t> &light_ids) {
  std::vector<uint8_t> ids;
  for (int32_t id : light_ids)
    if (id >= 1 && id <= 255)
      ids.push_back(static_cast<uint8_t>(id));
  std::sort(ids.begin(), ids.end());
  ids.erase(std::unique(ids.begin(), ids.end()), ids.end());
  return ids;
}

// Scheduler owner of a temporary-group submission: a newer command for the same lamps replaces an older
// one; a command for other lamps is kept and sent after it (the slot sends one submission at a time, so
// one selector + command never interleaves with another's).
uint32_t FastconController::ids_owner(const std::vector<uint8_t> &ids) {
  uint32_t h = 2166136261u;
  for (uint8_t id : ids)
    h = (h ^ id) * 16777619u;
  return h | 0x80000000u;  // never 0 (0 means "the target")
}

static std::string cut_name(const std::string &name) {
  if (name.size() <= STORED_NAME)
    return name;
  size_t n = STORED_NAME;
  while (n > 0 && (static_cast<uint8_t>(name[n]) & 0xC0) == 0x80)
    n--;  // name[n] continues the character before it: cut before that character
  return name.substr(0, n);
}

static uint8_t clamp8(int32_t v) { return static_cast<uint8_t>(v < 0 ? 0 : v > 255 ? 255 : v); }

// --- lamp list ---------------------------------------------------------------------------------------

void FastconController::lamps_setup_() {
  this->lamps_ = this->default_lamps_;
  if (this->store_lamps_) {
    this->lamps_pref_ = global_preferences->make_preference<StoredLamps>(LAMPS_PREF_HASH);
    StoredLamps stored{};
    const bool loaded = this->lamps_pref_.load(&stored);
    const bool from_api = loaded && (stored.count & STORED_FROM_API) != 0;
    const size_t count = stored.count & ~STORED_FROM_API;
    if (loaded && count <= STORED_LAMPS && (count > 0 || from_api)) {
      this->lamps_.clear();
      this->lamps_set_by_api_ = from_api;
      for (size_t i = 0; i < count; i++) {
        const StoredLamp &s = stored.lamps[i];
        if (s.id == 0)
          continue;
        this->lamps_.push_back(LampInfo{s.id, s.kind, s.type_code,
                                        std::string(s.name, strnlen(s.name, STORED_NAME))});
      }
      ESP_LOGI(TAG, "%u lamps loaded from flash", (unsigned) this->lamps_.size());
    }
  }
  this->lamps_publish_();
}

void FastconController::lamps_save_() {
  if (!this->store_lamps_)
    return;
  // Large struct: keep it off the (small) main task stack.
  auto stored = make_unique<StoredLamps>();
  memset(stored.get(), 0, sizeof(StoredLamps));
  const size_t count = std::min(this->lamps_.size(), STORED_LAMPS);
  stored->count = static_cast<uint16_t>(count | (this->lamps_set_by_api_ ? STORED_FROM_API : 0));
  for (size_t i = 0; i < count; i++) {
    const LampInfo &l = this->lamps_[i];
    stored->lamps[i].id = l.id;
    stored->lamps[i].kind = l.kind;
    stored->lamps[i].type_code = l.type_code;
    strncpy(stored->lamps[i].name, l.name.c_str(), STORED_NAME);  // not NUL-terminated when full
  }
  if (!this->lamps_pref_.save(stored.get()) || !global_preferences->sync())
    ESP_LOGW(TAG, "Could not store the lamp list in flash");
}

void FastconController::set_lamps(const std::string &spec) {
  std::vector<LampInfo> lamps;
  size_t start = 0;
  while (start <= spec.size()) {
    size_t end = spec.find('\n', start);
    if (end == std::string::npos)
      end = spec.size();
    const std::string line = spec.substr(start, end - start);
    start = end + 1;
    // id \t kind \t type_code \t name
    size_t t1 = line.find('\t');
    size_t t2 = t1 == std::string::npos ? t1 : line.find('\t', t1 + 1);
    size_t t3 = t2 == std::string::npos ? t2 : line.find('\t', t2 + 1);
    if (t3 == std::string::npos)
      continue;
    const auto id = parse_number<int>(line.substr(0, t1));
    const auto kind = parse_number<int>(line.substr(t1 + 1, t2 - t1 - 1));
    const auto type = parse_number<int>(line.substr(t2 + 1, t3 - t2 - 1));
    if (!id || *id < 1 || *id > 255 || !kind || *kind < 0 || *kind > 2 || !type || *type < 0 || *type > 0xFFFF)
      continue;
    std::string name = cut_name(line.substr(t3 + 1));
    if (name.empty())
      name = "Light " + to_string(*id);
    if (std::any_of(lamps.begin(), lamps.end(), [&](const LampInfo &l) { return l.id == *id; }))
      continue;  // first one wins
    if (lamps.size() >= STORED_LAMPS) {
      ESP_LOGW(TAG, "More than %u lamps: the rest are left out", (unsigned) STORED_LAMPS);
      break;
    }
    lamps.push_back(LampInfo{static_cast<uint8_t>(*id), static_cast<uint8_t>(*kind), static_cast<uint16_t>(*type), name});
  }
  const bool same = lamps.size() == this->lamps_.size() &&
                    std::equal(lamps.begin(), lamps.end(), this->lamps_.begin(), [](const LampInfo &a, const LampInfo &b) {
                      return a.id == b.id && a.kind == b.kind && a.type_code == b.type_code && a.name == b.name;
                    });
  if (same && this->lamps_set_by_api_) {
    ESP_LOGD(TAG, "Lamp list unchanged (%u lamps)", (unsigned) lamps.size());
    return;
  }
  this->lamps_ = std::move(lamps);
  this->lamps_set_by_api_ = true;
  ESP_LOGI(TAG, "Lamp list set: %u lamps", (unsigned) this->lamps_.size());
  this->lamps_save_();
  if (!same)
    this->lamps_publish_();
}

const LampInfo *FastconController::find_lamp(uint8_t id) const {
  for (const auto &l : this->lamps_)
    if (l.id == id)
      return &l;
  return nullptr;
}

std::string FastconController::lamp_name(uint8_t id) const {
  const LampInfo *info = this->find_lamp(id);
  if (info != nullptr && !info->name.empty())
    return info->name;
  for (const auto &describe : this->lights_) {
    LightEntityReport light;
    if (describe(light) && !light.group && light.light_ids == std::to_string(id) && !light.name.empty())
      return light.name;
  }
  return "light " + std::to_string(id);
}

std::string FastconController::lamp_list_signature() const {
  uint32_t crc = 0xFFFFFFFFu;
  auto feed = [&crc](uint8_t b) {
    crc ^= b;
    for (int k = 0; k < 8; k++)
      crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
  };
  for (const auto &l : this->lamps_) {
    feed(l.id);
    feed(l.kind);
    feed(l.type_code & 0xFF);
    feed(l.type_code >> 8);
    for (char c : l.name)
      feed(static_cast<uint8_t>(c));
    feed(0);
  }
  char buf[24];
  snprintf(buf, sizeof(buf), "%u:%08x", (unsigned) this->lamps_.size(), (unsigned) (crc ^ 0xFFFFFFFFu));
  return buf;
}

void FastconController::lamps_publish_() {
  if (this->lamp_list_sensor_ != nullptr)
    this->lamp_list_sensor_->publish_state(this->lamp_list_signature());
  this->lamps_changed_callbacks_.call();
}

// --- commands ----------------------------------------------------------------------------------------

std::vector<uint8_t> FastconController::lamp_data_(uint8_t kind, const LampState &st) const {
  if (!st.on)
    return {0x00};
  uint8_t bri7 = static_cast<uint8_t>((st.brightness * 127 + 127) / 255);
  if (bri7 == 0)
    bri7 = 1;
  const uint8_t head = 0x80 | bri7;
  if (kind == KIND_DIMMABLE)
    return {head};
  // [0x80 | brightness] [blue] [red] [green] [warm] [cold], as fastcon_light_data() / the brMesh app.
  return {head, st.blue, st.red, st.green, st.warm, st.cold};
}

void FastconController::temp_group_queue_(std::vector<uint8_t> ids, std::vector<uint8_t> power,
                                          const std::vector<uint8_t> &state, uint16_t device_type, uint32_t owner,
                                          uint8_t stored_group) {
  const auto group = std::make_shared<CommandQueue::Group>(
      CommandQueue::Group{std::move(ids), std::move(power), state, device_type, false, stored_group});
  for (auto &p : this->temp_group_packets_(*group)) {
    CommandScope commanded(this, p.lights);
    this->queue_group_ = group;
    this->queue_selector_ = p.selector;
    this->queue_expect_ = &group->state;
    this->queueCommand(TARGET_TEMP_GROUP, p.data, p.required, owner);
  }
}

std::vector<CommandQueue::Packet> FastconController::temp_group_packets_(const CommandQueue::Group &group) {
  // Every packet but a key's last (the state) must go out even if a newer command arrives first.
  std::vector<CommandQueue::Packet> packets;
  // Selecting lamps: 45 group base nonce_lo nonce_hi bitmap[13] (new protocol, long frame).
  auto select = [&](uint8_t kvno, const std::vector<uint8_t> &ids) {
    const uint16_t nonce = this->next_nonce_();  // each selector has its own
    std::vector<uint8_t> d(18, 0);
    d[0] = 0x45;
    d[1] = TEMP_GROUP_ID;
    d[2] = ids[0];
    d[3] = nonce & 0xFF;
    d[4] = nonce >> 8;
    for (uint8_t id : ids)
      d[5 + ((id - ids[0]) >> 3)] |= static_cast<uint8_t>(1u << ((id - ids[0]) & 7));
    packets.push_back({this->diag_long_frame_(this->diag_body_(5, d)), true, false, ids,
                       this->selector_info_(kvno, ids, true)});
  };
  for (const auto &g : this->ids_by_kvno_(group.ids)) {
    const std::vector<uint8_t> &ids = g.second;  // in order
    const KeySlot *slot = this->key_slot_(g.first);
    SendKeyScope scope(this, slot ? &slot->key : &this->mesh_key_);
    std::vector<uint8_t> power;
    for (uint8_t id : ids)
      if (std::find(group.power.begin(), group.power.end(), id) != group.power.end())
        power.push_back(id);
    const bool all_power = power.size() == ids.size();
    if (!all_power && power.size() <= this->group_selects_ + 1u) {
      // A few lamps: one by one takes no more frames.
      for (uint8_t id : power)
        packets.push_back({this->lamp_frame(id, {0x80}), true, false, {id}});
    } else if (!all_power) {
      // Only the lamps that need it are selected for the power command, then all of them for the state. A lamp that was
      // off and misses the second selector is still in the group from the first. A lit one that misses it gets the
      // state in the next round. Each selector undoes what the other one said about the lit lamps, so the queue
      // repeats both in every round (group_selects).
      select(g.first, power);
      packets.push_back({this->group_control_(TEMP_GROUP_ID, {0x80}, group.device_type), true, false, power});
    }
    // The lamps know a stored group's number by themselves, so nothing has to be selected.
    const uint8_t to = group.stored_group != 0 ? group.stored_group : TEMP_GROUP_ID;
    if (group.stored_group == 0)
      select(g.first, ids);
    if (all_power)
      packets.push_back({this->group_control_(to, {0x80}, group.device_type), true, false, ids});
    if (!group.power_only)
      packets.push_back({this->group_control_(to, group.state, group.device_type), false, false, ids});
  }
  return packets;
}

std::vector<uint8_t> FastconController::group_control_(uint8_t group, const std::vector<uint8_t> &data,
                                                       uint16_t device_type) {
  // The group command: [0x03 | ((len + 3) << 4)] type_lo type_hi group data (old protocol).
  std::vector<uint8_t> control(12, 0);
  control[0] = static_cast<uint8_t>(0x03 | (((data.size() + 3) & 0x0f) << 4));
  control[1] = static_cast<uint8_t>(device_type & 0xFF);
  control[2] = static_cast<uint8_t>(device_type >> 8);
  control[3] = group;
  std::copy(data.begin(), data.end(), control.begin() + 4);
  const std::vector<uint8_t> addr(DEFAULT_BLE_FASTCON_ADDRESS.begin(), DEFAULT_BLE_FASTCON_ADDRESS.end());
  return prepare_payload(addr, this->diag_body_(5, control));
}

std::shared_ptr<const CommandQueue::Selector> FastconController::selector_info_(uint8_t kvno,
                                                                                const std::vector<uint8_t> &ids,
                                                                                bool repeat) const {
  auto s = std::make_shared<CommandQueue::Selector>();
  for (unsigned id = 1; id <= 255; id++)
    s->keyed.set(id, this->light_kvno(id) == kvno);
  for (uint8_t id : ids)
    s->named.set(id);
  s->direct = this->forward_off_;
  s->repeat = repeat;
  return s;
}

std::string FastconController::group_problem(const std::vector<uint8_t> &ids, uint16_t type_code) const {
  uint16_t type = 0;
  uint8_t first = 0;
  for (uint8_t id : ids) {
    const LampInfo *info = this->find_lamp(id);
    const uint16_t t = info != nullptr && info->type_code != 0 ? info->type_code : type_code;
    if (t == 0)
      return "the device type of lamp " + to_string(id) + " is not known (type_code)";
    if (first == 0) {
      type = t;
      first = id;
    } else if (t != type) {
      return "lamps " + to_string(first) + " and " + to_string(id) + " have different device types";
    }
  }
  return "";
}

void FastconController::group_light_set(const std::vector<uint8_t> &ids, uint8_t kind, uint16_t type_code,
                                        const light::LightColorValues &values, bool supports_cwww,
                                        uint8_t stored_group) {
  const std::vector<int32_t> light_ids(ids.begin(), ids.end());
  const GroupHint hint{kind, type_code, stored_group};
  if (!values.is_on()) {
    this->lamp_set_(light_ids, false, -1, -1, -1, -1, -1, -1, SOURCE_API, false, &hint);
    return;
  }
  // The bytes a single light entity sends: [0x80 | brightness] [blue] [red] [green] [warm] [cold].
  const auto d = fastcon_light_data(values, supports_cwww || kind == KIND_CCT);
  const int32_t brightness = ((d[0] & 0x7F) * 255 + 63) / 127;  // lamp_data_ makes the same 7 bits of it
  if (kind == KIND_DIMMABLE)
    this->lamp_set_(light_ids, true, brightness, -1, -1, -1, -1, -1, SOURCE_API, false, &hint);
  else
    this->lamp_set_(light_ids, true, brightness, d[2], d[3], d[1], d[4], d[5], SOURCE_API, false, &hint);
}

void FastconController::lamp_set(const std::vector<int32_t> &light_ids, bool on, int32_t brightness, int32_t red,
                                 int32_t green, int32_t blue, int32_t warm, int32_t cold, int32_t source) {
  this->lamp_set_(light_ids, on, brightness, red, green, blue, warm, cold, source, false);
}

LampState FastconController::lamp_next_state_(LampState st, bool on, int32_t brightness, int32_t red, int32_t green,
                                              int32_t blue, int32_t warm, int32_t cold) {
  st.known = true;
  st.on = on;
  if (brightness >= 0)
    st.brightness = clamp8(brightness) == 0 ? 1 : clamp8(brightness);
  if (red >= 0 || green >= 0 || blue >= 0 || warm >= 0 || cold >= 0) {
    // A color given in part: missing channels are 0 (a new color replaces the old one entirely).
    st.red = red >= 0 ? clamp8(red) : 0;
    st.green = green >= 0 ? clamp8(green) : 0;
    st.blue = blue >= 0 ? clamp8(blue) : 0;
    st.warm = warm >= 0 ? clamp8(warm) : 0;
    st.cold = cold >= 0 ? clamp8(cold) : 0;
  }
  if (on && st.red == 0 && st.green == 0 && st.blue == 0 && st.warm == 0 && st.cold == 0)
    st.warm = st.cold = APP_WHITE_PARAM;  // never send "on, no light": white, like the app
  return st;
}

void FastconController::lamp_set_(const std::vector<int32_t> &light_ids, bool on, int32_t brightness, int32_t red,
                                  int32_t green, int32_t blue, int32_t warm, int32_t cold, int32_t source,
                                  bool direct, const GroupHint *hint) {
  const auto ids = valid_ids(light_ids);
  if (ids.empty()) {
    ESP_LOGW(TAG, "lamp_set: no valid light IDs (1..255)");
    return;
  }
  if (this->no_key_(hint != nullptr ? "Group light command" : "lamp_set"))
    return;

  // New state per lamp, and whether it needs the power command first.
  struct Change {
    uint8_t id;
    uint8_t kind;
    uint16_t type;
    LampState st;
    bool power;
  };
  std::vector<Change> changes;
  for (uint8_t id : ids) {
    const LampInfo *info = this->find_lamp(id);
    LampState st = this->lamp_states_[id];
    // A group light also counts what the lamp's own entity knows: a power command can make a lit lamp flicker.
    const bool was_on = (st.known && st.on) || (hint != nullptr && this->entity_on_[id]);
    const bool power_needed = this->take_power_needed(id);
    if (!on)
      this->set_power_needed(id, true);  // a light entity for this lamp may still think it is on
    this->note_known_(id);
    st = lamp_next_state_(st, on, brightness, red, green, blue, warm, cold);
    const uint8_t kind = hint != nullptr ? hint->kind : info ? info->kind : KIND_COLOR;
    uint16_t type = info ? info->type_code : 0;
    if (type == 0 && hint != nullptr)
      type = hint->type;
    changes.push_back(Change{id, kind, type, st,
                             on && (!was_on || power_needed) && kind != KIND_DIMMABLE});
  }

  // Delivery manager (opt-in): this call becomes one tracked delivery per light. Each light's first send is direct
  // unless that light needs relay (remembered) or never reads back. lamp_set_direct (a measurement) is not tracked.
  const bool track = this->delivery_on_ && !direct;
  const uint32_t now = millis();
  std::vector<bool> relay_first(changes.size(), false);
  if (track)
    for (size_t i = 0; i < changes.size(); i++)
      relay_first[i] = this->delivery_no_readback_of_(changes[i].id) || this->delivery_starts_relayed_(changes[i].id, now);
  // One lamp of a group light needs relaying: then all of them get the one command relayed.
  if (hint != nullptr && std::find(relay_first.begin(), relay_first.end(), true) != relay_first.end())
    relay_first.assign(changes.size(), true);

  // One temporary-group command when every lamp has the same known device type, kind and resulting
  // data, and the IDs fit one bitmap; otherwise one command per lamp.
  bool group = changes.size() > 1 && static_cast<unsigned>(ids.back() - ids.front()) < TEMP_GROUP_SPAN;
  for (size_t i = 0; i < changes.size(); i++) {
    const auto &c = changes[i];
    if (!group)
      break;
    if (c.type == 0 || c.type != changes[0].type || c.kind != changes[0].kind ||
        this->lamp_data_(c.kind, c.st) != this->lamp_data_(changes[0].kind, changes[0].st) ||
        relay_first[i] != relay_first[0])  // tracked lights with different first-send flags go one by one
      group = false;
  }

  {
    // Direct (lamp_set_direct): only these frames lose the forward flag; the scope ends before the state callbacks,
    // so anything they send is relayed as usual.
    const bool base_direct = direct || this->forward_off_;
    DirectScope direct_scope(this, base_direct || (group && track && !relay_first[0]));
    const bool was_sending = this->delivery_sending_;
    if (track) {
      this->query_retry_commanded_(ids);  // queueCommand leaves the delivery manager's questions alone
      this->delivery_sending_ = true;  // its own frames replace a pending delivery below, not as "superseded"
    }
    const uint32_t mark = this->last_order();
    if (group) {
      std::vector<uint8_t> power;
      for (const auto &c : changes)
        if (c.power)
          power.push_back(c.id);
      if (hint == nullptr && !power.empty())
        power = ids;  // lamp_set: all of them
      // One owner for the whole call, so the groups of all keys are one submission and get the full repeats; a newer
      // call for the same lamps replaces all of it.
      this->temp_group_queue_(ids, std::move(power), this->lamp_data_(changes[0].kind, changes[0].st), changes[0].type,
                              ids_owner(ids), hint != nullptr ? hint->stored_group : 0);
      // Not when it switches on: a full queue may drop the group's power command, but not a lamp's own.
      if (!on)
        this->drop_older_power(ids, mark);
      ESP_LOGD(TAG, "Group of %u lamps (from %u): %s", (unsigned) ids.size(), ids.front(), on ? "on" : "off");
    } else {
      for (size_t i = 0; i < changes.size(); i++) {
        const auto &c = changes[i];
        DirectScope light_scope(this, base_direct || (track && !relay_first[i]));
        const uint32_t light_mark = this->last_order();
        const auto light_data = this->lamp_data_(c.kind, c.st);
        if (c.power) {
          this->expect_next(light_data);
          this->queueCommand(c.id, this->lamp_frame(c.id, {0x80}), true);
        }
        this->expect_next(light_data);
        this->queueCommand(c.id, this->lamp_frame(c.id, light_data));
        if (!on || c.power)
          this->drop_older_power({c.id}, light_mark);
      }
      ESP_LOGD(TAG, "%u lamp(s) one by one: %s", (unsigned) changes.size(), on ? "on" : "off");
    }
    this->delivery_sending_ = was_sending;
  }
  if (track) {
    for (size_t i = 0; i < changes.size(); i++)
      this->delivery_start_(changes[i].id, changes[i].kind, changes[i].st, relay_first[i] && !this->forward_off_,
                            changes[i].power, now);
  }

  for (const auto &c : changes) {
    this->lamp_states_[c.id] = c.st;
#ifdef USE_LIGHT_SHOWS
    this->show_note_(c.id, this->lamp_data_(c.kind, c.st));
#endif
    this->lamp_state_callbacks_.call(c.id, c.st, source);
  }
  // on_delivery (replaced / queue_full) only now: every delivery is in the table and lamp_states_ holds this call's
  // state, so a callback that calls lamp_set again leaves its own (newer) state there.
  if (track)
    this->delivery_flush_();
}

void FastconController::lamp_raw(const std::vector<int32_t> &light_ids, const std::string &data_hex, bool power_on) {
  const auto ids = valid_ids(light_ids);
  std::vector<uint8_t> data;
  // Strict: a typo is refused, never repaired into a different command.
  if (ids.empty() || !cmd::parse_hex(data_hex, data, 8) || data.empty()) {
    ESP_LOGW(TAG, "lamp_raw needs light IDs (1..255) and 1..8 whole bytes of hex");
    return;
  }
  if (this->no_key_("lamp_raw"))
    return;
  // One byte 01..7f sets the brightness only: the lamp keeps its color, and one that is on stays on (read back from one
  // RGBCW lamp). Anything else without the top bit switches it off.
  const bool level_only = data.size() == 1 && data[0] > 0 && data[0] < 0x80;
  for (uint8_t id : ids) {
    if ((data[0] & 0x80) == 0)
      this->set_power_needed(id, true);  // for level_only just in case another lamp type goes off: costs one frame
    const uint32_t mark = this->last_order();
    if (power_on)
      this->queueCommand(id, this->lamp_frame(id, {0x80}), true);
    this->expect_next(data);
    this->queueCommand(id, this->lamp_frame(id, data));
    if (power_on || ((data[0] & 0x80) == 0 && !level_only))  // an "on" still waiting is needed with level_only
      this->drop_older_power({id}, mark);
#ifdef USE_LIGHT_SHOWS
    this->show_note_(id, data);
#endif
  }
}

void FastconController::lamp_identify(const std::vector<int32_t> &light_ids, int32_t times) {
  auto ids = valid_ids(light_ids);
  if (ids.empty() || this->no_key_("lamp_identify"))
    return;
  if (this->identify_jobs_.size() >= IDENTIFY_JOBS_MAX) {
    ESP_LOGW(TAG, "lamp_identify refused: %u blink jobs already waiting", (unsigned) IDENTIFY_JOBS_MAX);
    return;
  }
  times = std::max<int32_t>(1, std::min<int32_t>(times, 10));
  // off, on, off, on ... then restore: 2 * times steps, the last one restores.
  this->identify_jobs_.push_back(IdentifyJob{std::move(ids), 2 * times, millis()});
}

void FastconController::lamps_loop_(uint32_t now) {
  if (this->identify_jobs_.empty())
    return;
  IdentifyJob &job = this->identify_jobs_.front();
  if (static_cast<int32_t>(now - job.next_at) < 0)
    return;
  job.next_at = now + IDENTIFY_STEP_MS;
  job.steps_left--;
  job.started = true;
  const int32_t steps_left = job.steps_left;
  const bool blink_on = (steps_left % 2) == 0;
  // A handler of a command queued here may command or cancel these lights, which changes the jobs (identify_commanded_):
  // `job` is not used from here on, and a light taken away gets nothing more of this step.
  this->identify_now_.assign(job.ids.begin(), job.ids.end());
  if (steps_left <= 0)
    this->identify_jobs_.pop_front();
  while (!this->identify_now_.empty()) {
    const uint8_t id = this->identify_now_.front();
    const LampState &st = this->lamp_states_[id];
    const uint8_t kind = this->find_lamp(id) ? this->find_lamp(id)->kind : KIND_COLOR;
    LampState shown = st;
    if (steps_left <= 0) {
      // Back to the last commanded state (off when unknown).
      shown.on = st.known && st.on;
      if (!shown.on)
        this->power_needed_.set(id);  // a light entity for this lamp may still think it is on
    } else {
      shown.on = blink_on;
      shown.brightness = 255;
    }
    if (shown.on && shown.red == 0 && shown.green == 0 && shown.blue == 0 && shown.warm == 0 && shown.cold == 0)
      shown.warm = shown.cold = APP_WHITE_PARAM;
    // Blinks bypass lamp_states_ (they are not a new state) and always send the power command on "on".
    this->identify_sending_ = true;
    if (shown.on && kind != KIND_DIMMABLE)
      this->queueCommand(id, this->lamp_frame(id, {0x80}), true);
    if (!this->identify_now_.empty() && this->identify_now_.front() == id) {
      const auto light_data = this->lamp_data_(kind, shown);
      if (steps_left <= 0)
        this->expect_next(light_data);
      this->queueCommand(id, this->lamp_frame(id, light_data));
    }
    this->identify_sending_ = false;
    if (!this->identify_now_.empty() && this->identify_now_.front() == id)
      this->identify_now_.pop_front();
  }
}

void FastconController::identify_commanded_(const std::vector<uint8_t> &lights) {
  auto taken = [&](uint8_t id) { return std::find(lights.begin(), lights.end(), id) != lights.end(); };
  for (uint8_t id : this->identify_now_)
    if (taken(id))
      this->power_needed_.set(id);  // the blink may have left it off
  this->identify_now_.erase(std::remove_if(this->identify_now_.begin(), this->identify_now_.end(), taken),
                            this->identify_now_.end());
  for (size_t i = 0; i < this->identify_jobs_.size();) {
    IdentifyJob &job = this->identify_jobs_[i];
    if (job.started)
      for (uint8_t id : job.ids)
        if (taken(id))
          this->power_needed_.set(id);
    job.ids.erase(std::remove_if(job.ids.begin(), job.ids.end(), taken), job.ids.end());
    if (job.ids.empty())
      this->identify_jobs_.erase(this->identify_jobs_.begin() + i);
    else
      i++;
  }
}

}  // namespace fastcon
}  // namespace esphome
