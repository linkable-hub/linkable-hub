// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Key ring: several mesh keys with version numbers (like Kerberos KVNOs) so lamps can be moved to a new key
// one at a time. A lamp that failed to move stays reachable on its old key until it is retried; an old key is
// forgotten only when no light uses it. Key material is never logged or published; only keys_told() gives it out, as
// the answer to the API action fastcon_get_keys.
#include <algorithm>
#include <cstddef>
#include <cstdio>
#include <cstring>

#include "fastcon_controller.h"
#include "fastcon_commands.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.keys";

// Flash copy of the ring. A new layout needs a new version (and hash): an unknown one is ignored.
static const uint32_t KEYS_PREF_HASH = 0x6b657931;  // "key1"
static const uint8_t KEYS_STORE_VERSION = 1;
struct StoredKeySlot {
  uint8_t kvno;
  uint8_t key[4];
};
struct StoredKeyRing {
  uint8_t version;
  uint8_t active;
  uint8_t count;
  uint8_t yaml_kvno;
  uint8_t yaml_key[4];
  StoredKeySlot slots[4];
  // [1..255]: key number of each light (0 = none: on the base key, the lowest stored number). [0] (no light has
  // ID 0): unused, written 0; some older builds stored the previously active key there, which is ignored.
  uint8_t light_kvno[256];
  uint32_t crc;
};
// Light IDs ever commanded (lamp_set), a separate record next to the ring: the ring's layout (and version 1) is
// unchanged, so rings stored by older builds load as before, with no ID known from flash. Written only when an ID
// becomes known, under the ring's write spacing (keys_loop_). IDs are never removed from it.
static const uint32_t KNOWN_PREF_HASH = 0x6b6e6f31;  // "kno1"
static const uint8_t KNOWN_STORE_VERSION = 1;
struct StoredKnownIds {
  uint8_t version;
  uint8_t bits[32];  // bit (id & 7) of byte (id >> 3) per light ID 1..255; bit 0 of byte 0 (ID 0) unused
  uint32_t crc;
};

static uint32_t crc32_(const uint8_t *data, size_t len) {
  uint32_t crc = 0xffffffff;
  for (size_t i = 0; i < len; i++) {
    crc ^= data[i];
    for (int k = 0; k < 8; k++)
      crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
  }
  return ~crc;
}

void FastconController::set_key_slot_(uint8_t kvno, const std::array<uint8_t, 4> &key) {
  for (auto &slot : this->key_ring_)
    if (slot.kvno == kvno) {
      if (slot.key != key)
        this->key_gone_(kvno);
      slot.key = key;
      return;
    }
  this->key_ring_.push_back(KeySlot{kvno, key});
}

void FastconController::key_gone_(uint8_t kvno) {
  this->link_stats_.key_gone(kvno);
  if (this->reports_)
    this->reports_->key_gone(kvno);
}

const FastconController::KeySlot *FastconController::key_slot_(uint8_t kvno) const {
  for (const auto &slot : this->key_ring_)
    if (slot.kvno == kvno)
      return &slot;
  return nullptr;
}

uint8_t FastconController::base_kvno_() const {
  uint8_t base = 0;
  for (const auto &slot : this->key_ring_)
    if (base == 0 || slot.kvno < base)
      base = slot.kvno;
  return base != 0 ? base : this->active_kvno_;
}

static bool bit_set_(const std::array<uint8_t, 32> &bits, uint8_t id) { return (bits[id >> 3] >> (id & 7)) & 1; }

// Known: in the lamp list or the lamp slots' list, a YAML light entity or group light, or ever commanded (stored), see
// light_known_ in the header.
bool FastconController::light_known_(uint8_t id) const {
  return id != 0 && (this->find_lamp(id) != nullptr || this->lamp_states_[id].known ||
                     bit_set_(this->known_ids_, id) || bit_set_(this->entity_ids_, id) || this->light_board_.find(id) != nullptr ||
                     (this->slot_hooks_ != nullptr && this->slot_hooks_->lamp_listed(id)));
}

void FastconController::note_known_(uint8_t id) {
  if (id == 0 || bit_set_(this->known_ids_, id))
    return;  // already stored (or about to be): no flash write
  this->known_ids_[id >> 3] |= static_cast<uint8_t>(1u << (id & 7));
  this->known_dirty_ = true;
}

void FastconController::add_light_entity(uint8_t id) {
  if (id != 0)
    this->entity_ids_[id >> 3] |= static_cast<uint8_t>(1u << (id & 7));
}

void FastconController::known_setup_() {
  this->known_pref_ = global_preferences->make_preference<StoredKnownIds>(KNOWN_PREF_HASH);
  StoredKnownIds st{};
  bool ok = this->known_pref_.load(&st);
  ok = ok && st.version == KNOWN_STORE_VERSION &&
       st.crc == crc32_(reinterpret_cast<const uint8_t *>(&st), offsetof(StoredKnownIds, crc));
  if (!ok)
    memset(st.bits, 0, sizeof(st.bits));  // none stored (older build), or damaged: nothing known from flash
  st.bits[0] &= 0xfe;
  // IDs commanded before setup ran and not in the stored copy still need a write.
  bool extra = false;
  for (size_t i = 0; i < sizeof(st.bits); i++) {
    extra = extra || (this->known_ids_[i] & ~st.bits[i]) != 0;
    this->known_ids_[i] |= st.bits[i];
  }
  this->known_dirty_ = extra;
}

bool FastconController::known_save_() {
  StoredKnownIds st;
  memset(&st, 0, sizeof(st));
  st.version = KNOWN_STORE_VERSION;
  std::copy(this->known_ids_.begin(), this->known_ids_.end(), st.bits);
  st.bits[0] &= 0xfe;
  st.crc = crc32_(reinterpret_cast<const uint8_t *>(&st), offsetof(StoredKnownIds, crc));
  return this->known_pref_.save(&st);
}

// The key a light ID is on: its explicit number (a pairing by this bridge, set_light_kvno) or else the base key.
// ID 0 (group/broadcast frames) and out-of-range IDs use the active key.
uint8_t FastconController::light_kvno(uint32_t light_id) const {
  if (light_id == 0 || light_id > 255)
    return this->active_kvno_;
  if (this->light_kvno_[light_id] == 0)
    return this->base_kvno_();
  return this->light_kvno_[light_id];
}

std::vector<FastconController::KeyTold> FastconController::keys_told() const {
  std::vector<KeyTold> told;
  if (this->first_key_unsaved_)
    return told;
  told.reserve(this->key_ring_.size());
  for (const auto &slot : this->key_ring_) {
    char hex[9];
    snprintf(hex, sizeof(hex), "%02x%02x%02x%02x", slot.key[0], slot.key[1], slot.key[2], slot.key[3]);
    told.push_back(KeyTold{slot.kvno, slot.kvno == this->active_kvno_, false, hex, {}});
  }
  for (size_t id = 1; id < this->light_kvno_.size(); id++) {
    if (this->light_kvno_[id] == 0 && !this->light_known_(static_cast<uint8_t>(id)))
      continue;
    const uint8_t kvno = this->light_kvno(id);
    for (auto &key : told)
      if (key.number == kvno)
        key.lamps.push_back(static_cast<uint8_t>(id));
  }
  return told;
}

const std::array<uint8_t, 4> &FastconController::key_for_light_(uint32_t light_id) const {
  const KeySlot *slot = this->key_slot_(this->light_kvno(light_id));
  return slot ? slot->key : this->mesh_key_;
}

const std::array<uint8_t, 4> &FastconController::frame_key_(uint32_t light_id) const {
  return this->send_key_ ? *this->send_key_ : this->key_for_light_(light_id);
}

std::vector<std::pair<uint8_t, std::vector<uint8_t>>> FastconController::ids_by_kvno_(
    const std::vector<uint8_t> &ids) const {
  std::vector<std::pair<uint8_t, std::vector<uint8_t>>> out;
  auto bucket = [&](uint8_t kvno) -> std::vector<uint8_t> & {
    for (auto &b : out)
      if (b.first == kvno)
        return b.second;
    out.emplace_back(kvno, std::vector<uint8_t>{});
    return out.back().second;
  };
  bucket(this->active_kvno_);
  for (uint8_t id : ids)
    bucket(this->light_kvno(id)).push_back(id);
  out.erase(std::remove_if(out.begin(), out.end(), [](const auto &b) { return b.second.empty(); }), out.end());
  return out;
}

void FastconController::set_mesh_key_kvno(uint8_t kvno) {
  if (kvno == 0 || this->yaml_kvno_ == 0)
    return;
  this->yaml_kvno_ = kvno;
  // Re-label the YAML key (stored under the old active number) with its real version.
  for (auto &slot : this->key_ring_)
    if (slot.kvno == this->active_kvno_)
      slot.kvno = kvno;
  this->active_kvno_ = kvno;
}

bool FastconController::no_key_(const char *what) const {
  if (this->has_key())
    return false;
  ESP_LOGW(TAG, "%s refused: %s", what, NO_KEY);
  return true;
}

void FastconController::set_key(int32_t kvno, const std::string &key_hex, bool make_active) {
  std::vector<uint8_t> raw;
  if (kvno < 1 || kvno > 255 || !cmd::parse_hex(key_hex, raw, 4) || raw.size() != 4) {
    ESP_LOGW(TAG, "set_key refused: key number 1..255 and exactly 4 bytes of hex");
    return;
  }
  const std::array<uint8_t, 4> key{raw[0], raw[1], raw[2], raw[3]};
  if (key == std::array<uint8_t, 4>{}) {
    ESP_LOGW(TAG, "set_key refused: 00000000 is a placeholder, not a key");
    return;
  }
  if (!this->has_key()) {
    make_active = true;
    this->first_key_unsaved_ = true;
  }
  const KeySlot *existing = this->key_slot_(static_cast<uint8_t>(kvno));
  for (const auto &slot : this->key_ring_)
    if (slot.key == key && slot.kvno != kvno) {
      ESP_LOGW(TAG, "set_key refused: that key is already stored as number %u (keys are never reused)", slot.kvno);
      return;
    }
  if (!existing && this->key_ring_.size() >= KEY_SLOTS) {
    ESP_LOGW(TAG, "set_key refused: %u keys stored already; forget one first", (unsigned) KEY_SLOTS);
    return;
  }
  if (!existing && !this->key_ring_.empty() && kvno < this->base_kvno_()) {
    // Unpinned lamps are on the lowest-numbered key: a new lower number would silently move them all.
    ESP_LOGW(TAG, "set_key refused: a new key must be numbered above the base key %u", (unsigned) this->base_kvno_());
    return;
  }
  if (existing && existing->key != key) {
    // Changing what a number means would silently move every light on it to another key.
    ESP_LOGW(TAG, "set_key refused: key number %d already holds a different key", (int) kvno);
    return;
  }
  this->set_key_slot_(static_cast<uint8_t>(kvno), key);
  if (make_active && this->active_kvno_ != kvno)
    this->switch_active_(static_cast<uint8_t>(kvno));
  ESP_LOGI(TAG, "Key %d stored%s", (int) kvno, make_active ? " and active (new pairings use it)" : "");
  this->keys_changed_();
}

void FastconController::use_key(int32_t kvno) {
  if (this->no_key_("use_key"))
    return;
  if (kvno < 1 || kvno > 255 || !this->key_slot_(static_cast<uint8_t>(kvno))) {
    ESP_LOGW(TAG, "use_key refused: key %d is not stored", (int) kvno);
    return;
  }
  if (kvno == this->active_kvno_) {
    ESP_LOGI(TAG, "Key %d is already the active key", (int) kvno);
    return;
  }
  this->switch_active_(static_cast<uint8_t>(kvno));
  ESP_LOGI(TAG, "Key %d is now the active key (new pairings use it)", (int) kvno);
  this->keys_changed_();
}

// Which key a light ID uses (the rule, in one place). A lamp only leaves the key the phone app paired it with
// through this bridge's pair_device, which stores the active key as the lamp's explicit number. So:
//  1. An ID with an explicit key number (a pairing here, set_light_kvno) uses it.
//  2. Every other ID, listed, commanded or unknown, uses the BASE key: the lowest key number still stored (the
//     phone app's key). Switching the active key never moves or pins a lamp; it only changes which key new
//     pairings get. If the base key is forgotten, unpinned lamps follow the next-lowest key.
void FastconController::switch_active_(uint8_t kvno) {
  const KeySlot *slot = this->key_slot_(kvno);
  if (slot == nullptr)
    return;
  this->active_kvno_ = kvno;
  this->mesh_key_ = slot->key;
}

void FastconController::forget_key(int32_t kvno) {
  if (this->no_key_("forget_key"))
    return;
  if (kvno == this->active_kvno_) {
    ESP_LOGW(TAG, "forget_key refused: key %d is the active key", (int) kvno);
    return;
  }
  for (size_t id = 1; id < this->light_kvno_.size(); id++)
    if (this->light_kvno_[id] == kvno) {
      ESP_LOGW(TAG, "forget_key refused: light %u is still on key %d", (unsigned) id, (int) kvno);
      return;
    }
  const size_t before = this->key_ring_.size();
  if (kvno == this->base_kvno_() && this->key_ring_.size() > 1) {
    // Lamps the bridge knows (listed, a YAML light entity or group light, or ever commanded) with no key number are on the base key:
    // forgetting it would silently move them.
    for (size_t id = 1; id < this->light_kvno_.size(); id++)
      if (this->light_kvno_[id] == 0 && this->light_known_(static_cast<uint8_t>(id))) {
        ESP_LOGW(TAG, "forget_key refused: key %d is the base key and known light %u has no other key number",
                 (int) kvno, (unsigned) id);
        return;
      }
    ESP_LOGW(TAG, "Key %d was the base key: light IDs with no key number now use the next-lowest key", (int) kvno);
  }
  this->key_ring_.erase(std::remove_if(this->key_ring_.begin(), this->key_ring_.end(),
                                       [&](const KeySlot &s) { return s.kvno == kvno; }),
                        this->key_ring_.end());
  if (this->key_ring_.size() != before) {
    ESP_LOGI(TAG, "Key %d forgotten", (int) kvno);
    this->key_gone_(static_cast<uint8_t>(kvno));
    this->keys_changed_();
  }
}

void FastconController::set_light_kvno(const std::vector<int32_t> &light_ids, int32_t kvno) {
  if (this->no_key_("set_light_kvno"))
    return;
  if (kvno < 1 || kvno > 255 || !this->key_slot_(static_cast<uint8_t>(kvno))) {
    ESP_LOGW(TAG, "set_light_kvno refused: key %d is not stored", (int) kvno);
    return;
  }
  for (int32_t id : light_ids)
    if (id < 1 || id > 255) {
      ESP_LOGW(TAG, "set_light_kvno refused: light IDs 1..255");
      return;
    }
  // Always the explicit number, also for the active key: an assigned light must not follow a later switch.
  for (int32_t id : light_ids)
    this->light_kvno_[id] = static_cast<uint8_t>(kvno);
  ESP_LOGI(TAG, "%u light(s) now on key %d", (unsigned) light_ids.size(), (int) kvno);
  this->keys_changed_();
}

void FastconController::verify_key(const std::vector<int32_t> &light_ids, int32_t kvno, int32_t listen_seconds) {
  this->verify_key_send_(light_ids, kvno, listen_seconds, 0);
}

void FastconController::verify_key_delay(const std::vector<int32_t> &light_ids, int32_t kvno, int32_t listen_seconds,
                                         int32_t delay) {
  if (delay < 0 || delay > 255) {
    ESP_LOGW(TAG, "verify_key_delay refused: delay must be 0..255");
    return;
  }
  this->verify_key_send_(light_ids, kvno, listen_seconds, QUERY_DELAY_ONLY | delay);
}

// `kind` as query_state takes it: 0 (verify_key) or QUERY_DELAY_ONLY | delay. Both count only state replies.
void FastconController::verify_key_send_(const std::vector<int32_t> &light_ids, int32_t kvno, int32_t listen_seconds,
                                         int32_t kind) {
  if (this->no_key_("verify_key"))
    return;
  const KeySlot *slot = (kvno >= 1 && kvno <= 255) ? this->key_slot_(static_cast<uint8_t>(kvno)) : nullptr;
  if (!slot || light_ids.empty()) {
    ESP_LOGW(TAG, "verify_key refused: needs light IDs and a stored key number");
    return;
  }
  ESP_LOGI(TAG, "VERIFY key %d on %u light(s)", (int) kvno, (unsigned) light_ids.size());
  {
    // query_state_queue_ records the outstanding query under this key, so a lamp listed on another key that
    // answers under this one is accepted (and logged as on the wrong key).
    SendKeyScope scope(this, &slot->key);
    this->query_state_queue_(light_ids, kind);
  }
  this->listen_for_replies_(listen_seconds);
}

std::string FastconController::key_ring_signature() const {
  std::vector<uint8_t> numbers;
  const bool none = this->key_ring_.empty() || this->first_key_unsaved_;
  for (const auto &slot : this->key_ring_)
    if (!none)
      numbers.push_back(slot.kvno);
  if (none)
    numbers.push_back(0);  // no key at all: an app tells this apart from a firmware that says nothing
  std::sort(numbers.begin(), numbers.end());
  uint32_t crc = 0xffffffff;
  for (size_t id = 1; id < this->light_kvno_.size(); id++) {
    const uint8_t v = none ? 0 : this->light_kvno(id);
    for (uint8_t b : {static_cast<uint8_t>(id), v}) {
      crc ^= b;
      for (int k = 0; k < 8; k++)
        crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
    }
  }
  std::string s = "active=" + std::to_string(none ? 0 : this->active_kvno_) + " keys=";
  for (size_t i = 0; i < numbers.size(); i++)
    s += (i ? "," : "") + std::to_string(numbers[i]);
  char buf[24];
  snprintf(buf, sizeof(buf), " lights=%08x", (unsigned) ~crc);
  return s + buf;
}

uint8_t FastconController::kvno_of_key_(const std::array<uint8_t, 4> &key) const {
  for (const auto &slot : this->key_ring_)
    if (slot.key == key)
      return slot.kvno;
  return 0;
}

void FastconController::note_query_(uint16_t light, uint8_t kvno) {
  if (kvno == 0)
    return;
  const uint32_t now = millis();
  while (!this->outstanding_.empty() && static_cast<int32_t>(this->outstanding_.front().until - now) <= 0)
    this->outstanding_.pop_front();
  this->outstanding_.erase(std::remove_if(this->outstanding_.begin(), this->outstanding_.end(),
                                          [&](const OutstandingQuery &q) { return q.light == light && q.kvno == kvno; }),
                           this->outstanding_.end());
  while (this->outstanding_.size() >= OUTSTANDING_MAX)
    this->outstanding_.pop_front();
  this->outstanding_.push_back(OutstandingQuery{light, kvno, now + OUTSTANDING_MS});
}

bool FastconController::query_outstanding_(uint16_t light, uint8_t kvno) const {
  const uint32_t now = millis();
  for (const auto &q : this->outstanding_) {
    if (q.kvno != kvno || static_cast<int32_t>(q.until - now) <= 0)
      continue;
    if (q.light == light && light != 0)
      return true;
    // An "all lamps" query only vouches for lamps this bridge knows.
    if (q.light == 0 && light <= 255 && this->find_lamp(static_cast<uint8_t>(light)) != nullptr)
      return true;
  }
  return false;
}

void FastconController::keys_changed_() {
  this->keys_dirty_ = true;
  this->keys_held_changed_ = true;
  if (!this->first_key_unsaved_)
    this->publish_key_ring_();
}

void FastconController::keys_setup_() {
  this->keys_pref_ = global_preferences->make_preference<StoredKeyRing>(KEYS_PREF_HASH);
  this->known_setup_();  // independent of the ring: kept when the ring is dropped (YAML key changed, damaged)
  this->keys_ready_ = true;
  StoredKeyRing st{};
  const bool yaml = this->yaml_kvno_ != 0;
  if (!this->keys_pref_.load(&st)) {
    if (!yaml)
      ESP_LOGW(TAG, "No mesh key yet: nothing is sent to lamps until fastcon_set_key gives this bridge one");
    this->publish_key_ring_();
    return;
  }
  const uint32_t crc = crc32_(reinterpret_cast<const uint8_t *>(&st), offsetof(StoredKeyRing, crc));
  bool ok = st.version == KEYS_STORE_VERSION && st.crc == crc && st.count >= 1 && st.count <= KEY_SLOTS;
  std::vector<KeySlot> ring;
  for (size_t i = 0; ok && i < st.count; i++) {
    const KeySlot slot{st.slots[i].kvno, {st.slots[i].key[0], st.slots[i].key[1], st.slots[i].key[2], st.slots[i].key[3]}};
    for (const auto &other : ring)
      if (other.kvno == slot.kvno || other.key == slot.key)
        ok = false;
    if (slot.kvno == 0)
      ok = false;
    ring.push_back(slot);
  }
  const KeySlot *active = nullptr;
  for (const auto &slot : ring)
    if (slot.kvno == st.active)
      active = &slot;
  ok = ok && active != nullptr;
  for (size_t id = 0; ok && id < 256; id++) {
    const uint8_t v = id == 0 ? 0 : st.light_kvno[id];
    if (v != 0 && std::none_of(ring.begin(), ring.end(), [&](const KeySlot &s) { return s.kvno == v; }))
      ok = false;
  }
  if (!ok) {
    ESP_LOGW(TAG, "Stored key ring is damaged or from another version: %s",
             yaml ? "using the YAML key" : "this bridge has no mesh key, give it the lamps' key again (fastcon_set_key)");
    this->publish_key_ring_();
    return;
  }
  const std::array<uint8_t, 4> yaml_key{st.yaml_key[0], st.yaml_key[1], st.yaml_key[2], st.yaml_key[3]};
  if (yaml_key == std::array<uint8_t, 4>{})
    st.yaml_kvno = 0;  // an older build of an example with the placeholder: it had no key
  if (!yaml && st.yaml_kvno != 0)
    this->keys_dirty_ = true;  // the YAML's key is gone from it: one that comes back later is compared with the whole ring
  // Without a key in YAML nothing there can contradict the ring, also one from a build that had a key in YAML.
  bool differs = yaml && (st.yaml_kvno != this->yaml_kvno_ || yaml_key != this->yaml_key_);
  if (differs && st.yaml_kvno == 0) {
    // There was no key in YAML until now. One that is in the ring was copied from there, so nothing changes, not even other
    // keys and the lamps on them. mesh_key_kvno 1 is also what it is when it was left out.
    for (const auto &slot : ring)
      if (slot.key == this->yaml_key_ && (slot.kvno == this->yaml_kvno_ || this->yaml_kvno_ == 1))
        differs = false;
    this->keys_dirty_ = !differs;  // with the YAML's key from now on
  }
  if (differs) {
    // The YAML key changed since the ring was stored: the new build's key wins, the stored ring is replaced.
    ESP_LOGW(TAG, "mesh_key or mesh_key_kvno changed in YAML since the key ring was stored: using the YAML key");
    for (const auto &slot : ring)
      if (slot.key == this->yaml_key_)
        this->keep_yaml_key_(ring, st.light_kvno, slot.kvno, st.yaml_kvno != this->yaml_kvno_);
    this->keys_dirty_ = true;
    this->publish_key_ring_();
    return;
  }
  if (!this->drop_zero_key_(ring, st.active, st.light_kvno)) {
    this->publish_key_ring_();
    return;
  }
  this->key_ring_ = ring;
  this->switch_active_(st.active);
  this->light_kvno_.fill(0);
  for (size_t id = 1; id < 256; id++)
    this->light_kvno_[id] = st.light_kvno[id];
  // st.light_kvno[0] held the key active before the latest switch in older builds: no longer used, ignored.
  ESP_LOGI(TAG, "Key ring restored from flash: %u key(s), active %u", (unsigned) ring.size(),
           (unsigned) this->active_kvno_);
  if (this->base_kvno_() < this->yaml_kvno_)
    ESP_LOGW(TAG, "Stored key %u is numbered below mesh_key_kvno %u: light IDs with no key number use key %u",
             (unsigned) this->base_kvno_(), (unsigned) this->yaml_kvno_, (unsigned) this->base_kvno_());
  this->publish_key_ring_();
}

// Older builds stored 00000000 as any other key. It goes, and the other keys stay. Light IDs that had its number have none
// after that, so they are on the base key like every light without a number; a lamp in a lamp slot sends nothing until its
// number is stored again (dropped_kvno). If it was the active key, the base key is active now. False: no key is left.
bool FastconController::drop_zero_key_(std::vector<KeySlot> &ring, uint8_t &active, uint8_t *light_kvno) {
  const auto zero = std::find_if(ring.begin(), ring.end(), [](const KeySlot &s) { return s.key == std::array<uint8_t, 4>{}; });
  if (zero == ring.end())
    return true;
  const uint8_t gone = zero->kvno;
  uint8_t base_before = gone, base = 0;
  ring.erase(zero);
  for (const auto &slot : ring) {
    base_before = std::min(base_before, slot.kvno);
    base = base == 0 ? slot.kvno : std::min(base, slot.kvno);
  }
  this->dropped_kvno_.assign(256, 0);
  this->dropped_kvno_[0] = base_before == gone ? gone : 0;
  for (size_t id = 1; id < 256; id++)
    if (light_kvno[id] == gone) {
      this->dropped_kvno_[id] = gone;
      light_kvno[id] = 0;
    }
  ESP_LOGW(TAG, "Stored key %u is 00000000, which is no key: dropped. Lights on it use key %u now (0: there is no other)",
           (unsigned) gone, (unsigned) (base != 0 ? base : this->base_kvno_()));
  if (active == gone)
    active = base;
  this->keys_dirty_ = !ring.empty() || this->has_key();
  return !ring.empty();
}

// The new YAML key was in the stored ring already, as number `was`: the end of a key change. The lamps on it stay on it,
// with the number they know it by. All other keys go, as with any new YAML key, but no number may come to mean another key
// by that: a lamp slot would send under it. So the key gets the number of the YAML only if that was changed too (by hand),
// and if it did not stand for another key. One record in flash has all of it, so a power cut leaves the old or the new one.
void FastconController::keep_yaml_key_(const std::vector<KeySlot> &ring, const uint8_t *light_kvno, uint8_t was,
                                       bool renumbered) {
  const bool taken = std::any_of(ring.begin(), ring.end(), [&](const KeySlot &s) { return s.kvno == this->yaml_kvno_; });
  const uint8_t kvno = renumbered && !taken ? this->yaml_kvno_ : was;
  uint8_t base = was;
  for (const auto &slot : ring)
    base = std::min(base, slot.kvno);
  this->key_ring_ = {KeySlot{kvno, this->yaml_key_}};
  this->active_kvno_ = kvno;
  this->dropped_kvno_.assign(256, 0);
  this->dropped_kvno_[0] = base != was ? base : 0;
  for (size_t id = 1; id < 256; id++) {
    if (light_kvno[id] == was)
      this->light_kvno_[id] = kvno;
    else
      this->dropped_kvno_[id] = light_kvno[id];
  }
  ESP_LOGI(TAG, "The YAML key was key %u here already: now key %u, and the lamps on it stay on it", (unsigned) was, (unsigned) kvno);
}

bool FastconController::keys_save_() {
  StoredKeyRing st;
  memset(&st, 0, sizeof(st));
  st.version = KEYS_STORE_VERSION;
  st.active = this->active_kvno_;
  st.count = static_cast<uint8_t>(std::min(this->key_ring_.size(), KEY_SLOTS));
  st.yaml_kvno = this->yaml_kvno_;
  std::copy(this->yaml_key_.begin(), this->yaml_key_.end(), st.yaml_key);
  for (size_t i = 0; i < st.count; i++) {
    st.slots[i].kvno = this->key_ring_[i].kvno;
    std::copy(this->key_ring_[i].key.begin(), this->key_ring_[i].key.end(), st.slots[i].key);
  }
  for (size_t id = 1; id < 256; id++)
    st.light_kvno[id] = this->light_kvno_[id];
  st.light_kvno[0] = 0;  // unused (older builds: previous active key)
  st.crc = crc32_(reinterpret_cast<const uint8_t *>(&st), offsetof(StoredKeyRing, crc));
  return this->keys_pref_.save(&st);
}

void FastconController::hold_key_ring() {
  this->keys_held_ = true;
  this->keys_held_at_ = millis();
  this->keys_held_changed_ = false;
}

bool FastconController::keys_wait_(uint32_t now) const {
  return this->keys_held_ && (now - this->keys_held_at_ < KEYS_HOLD_MAX_MS || !this->keys_held_changed_);
}

void FastconController::keys_loop_(uint32_t now) {
  if (!this->keys_ready_ || (!this->known_dirty_ && (!this->keys_dirty_ || this->keys_wait_(now))))
    return;
  // Flash wear: at most one write per KEYS_SAVE_MIN_MS (ring and known IDs together); later changes are folded
  // into the next write. Only the record that changed is written. A few ring changes in a row are written at once.
  if (this->keys_ever_saved_) {
    const uint32_t since = now - this->keys_saved_at_;
    if (since < KEYS_SAVE_MIN_MS) {
      if (!this->keys_dirty_ || this->keys_save_failed_ || this->keys_burst_ == 0)
        return;
      this->keys_burst_--;
    } else {
      this->keys_burst_ = static_cast<uint8_t>(
          std::min<uint32_t>(KEYS_BURST_MAX, this->keys_burst_ + since / KEYS_SAVE_MIN_MS - 1));  // this write takes one
    }
  }
  this->keys_write_(now);
}

void FastconController::on_shutdown() {
  if (this->keys_held_changed_)
    this->keys_held_ = false;
  if ((this->keys_dirty_ || this->known_dirty_) && this->keys_ready_)
    this->keys_write_(millis());
  this->send_from_flush();
}

void FastconController::keys_write_(uint32_t now) {
  const bool waits = this->keys_dirty_ && this->keys_wait_(now);
  const bool ring = this->keys_dirty_ && !waits, known = this->known_dirty_;
  this->keys_dirty_ = this->known_dirty_ = false;
  this->keys_ever_saved_ = true;
  this->keys_saved_at_ = now;
  const bool ring_ok = !ring || this->keys_save_();
  const bool known_ok = !known || this->known_save_();
  const bool synced = global_preferences->sync();
  this->keys_save_failed_ = !(ring_ok && known_ok && synced);
  if ((ring && !(ring_ok && synced)) || (known && !(known_ok && synced))) {
    // Try again later: the same KEYS_SAVE_MIN_MS spacing applies, so a failing flash is not hammered.
    this->keys_dirty_ = ring && !(ring_ok && synced);
    this->known_dirty_ = known && !(known_ok && synced);
    const char *what = this->keys_dirty_ && this->known_dirty_ ? "the key ring and the known light IDs"
                       : this->keys_dirty_                      ? "the key ring"
                                                                : "the known light IDs";
    ESP_LOGW(TAG, "Could not store %s in flash; retrying in %u s", what, (unsigned) (KEYS_SAVE_MIN_MS / 1000));
  }
  if (ring && ring_ok && synced && this->first_key_unsaved_) {
    this->first_key_unsaved_ = false;
    this->publish_key_ring_();
  }
  this->keys_dirty_ = this->keys_dirty_ || waits;
}

void FastconController::publish_key_ring_() {
  if (this->key_ring_sensor_ != nullptr)
    this->key_ring_sensor_->publish_state(this->key_ring_signature());
}

}  // namespace fastcon
}  // namespace esphome
