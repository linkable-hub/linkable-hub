// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Lamp heartbeats: what a lamp says about itself (version, capability bits). A lamp sends heartbeats after it is
// paired and after a group or main-device change, so this costs no radio traffic: the bridge decodes the ones it
// hears while scanning (pairing, listen, pairing_watch) and keeps the last one per light ID in RAM. The payload
// layout and the capability table are in fastcon_heartbeat.h.
//
// Not kept in flash on purpose: the stored known-lamps record ("kno1") is a fixed v1 bitmap whose loader rejects any
// other size or version, so growing it would drop every stored known ID on upgrade (and again on a downgrade).
// Heartbeats come in bursts and would cost flash writes. Home Assistant gets each new heartbeat as an event and
// can keep it; lamp_info() sends the stored ones again.
//
// Heartbeats are not authenticated. The data is for the interview only and must never drive a security decision.
// Unlisted IDs are evicted first and an unknown ID never evicts a listed lamp.
#include <algorithm>
#include "fastcon_controller.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "protocol.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.heartbeat";

bool FastconController::heartbeat_decrypt_(const uint8_t *frame, size_t len, uint8_t *payload, bool *on_active) const {
  if (len < 4 + HEARTBEAT_LEN || !this->has_key())
    return false;
  uint8_t header[4];
  for (size_t i = 0; i < 4; i++)
    header[i] = frame[i] ^ DEFAULT_ENCRYPT_KEY[i];
  auto decodes = [&](const std::array<uint8_t, 4> &key) {
    uint8_t checksum = header[0] + header[1] + header[2];
    for (size_t i = 0; i < HEARTBEAT_LEN; i++) {
      payload[i] = frame[4 + i] ^ key[i & 3];
      checksum += payload[i];
    }
    return checksum == header[3];
  };
  // The active key first; a lamp on an older key of the ring still counts as heard.
  const bool active = decodes(this->mesh_key_);
  bool matched = active;
  for (const auto &slot : this->key_ring_) {
    if (matched)
      break;
    if (slot.key != this->mesh_key_)
      matched = decodes(slot.key);
  }
  if (on_active)
    *on_active = active;
  return matched;
}

bool FastconController::heartbeat_listed_(uint16_t light) const {
  return light >= 1 && light <= 255 && this->find_lamp(static_cast<uint8_t>(light)) != nullptr;
}

void FastconController::heartbeat_note_(const uint8_t *payload, uint8_t high, bool pairing_type) {
  const FastconHeartbeat hb = fastcon_decode_heartbeat(payload, HEARTBEAT_LEN, high);
  if (!hb.valid || hb.light == 0)
    return;
  // The heartbeat has no device type: take it from this session's pairing, else the lamp list. A pairing lamp
  // lends its type only while its session runs and only to a heartbeat under the active key (the key it was sent):
  // a heartbeat under an older key, or after the session, may be another lamp that reuses the light ID.
  uint16_t type = 0;
  if (pairing_type)
    for (const auto &lamp : this->pairing_lamps_)
      if (lamp.light_id == hb.light && lamp.type != 0 &&
          (lamp.state == PairingLamp::State::OFFERED || lamp.state == PairingLamp::State::OK))
        type = lamp.type;
  if (type == 0 && hb.light <= 255) {
    const LampInfo *info = this->find_lamp(static_cast<uint8_t>(hb.light));
    if (info != nullptr)
      type = info->type_code;
  }
  const uint32_t now = millis();
  LampHeartbeat *rec = nullptr;
  for (auto &r : this->lamp_heartbeats_)
    if (r.light == hb.light)
      rec = &r;
  bool changed = false;
  if (rec == nullptr) {
    if (this->lamp_heartbeats_.size() >= HEARTBEATS_MAX) {
      // Full: the unlisted light heard from longest ago makes room. A lamp in the lamp list is never evicted, so
      // heartbeats for unknown IDs can't push real lamps out.
      LampHeartbeat *oldest = nullptr;
      for (auto &r : this->lamp_heartbeats_)
        if (!this->heartbeat_listed_(r.light) && (oldest == nullptr || now - r.seen_at > now - oldest->seen_at))
          oldest = &r;
      // Every record is a listed lamp: a listed lamp still gets a place (the listed one heard from longest ago
      // makes room); an unknown light ID is dropped.
      if (oldest == nullptr && this->heartbeat_listed_(hb.light))
        for (auto &r : this->lamp_heartbeats_)
          if (oldest == nullptr || now - r.seen_at > now - oldest->seen_at)
            oldest = &r;
      if (oldest == nullptr) {
        ESP_LOGI(TAG, "HEARTBEAT light=%u dropped: table full of listed lamps", (unsigned) hb.light);
        return;
      }
      if (this->heartbeat_listed_(oldest->light))
        ESP_LOGI(TAG, "HEARTBEAT table full: listed light %u makes room for light %u", (unsigned) oldest->light,
                 (unsigned) hb.light);
      *oldest = LampHeartbeat{};
      rec = oldest;
    } else {
      this->lamp_heartbeats_.emplace_back();
      rec = &this->lamp_heartbeats_.back();
    }
    changed = true;
  } else {
    const FastconHeartbeat &o = rec->hb;
    changed = o.group != hb.group || o.family != hb.family || o.factory != hb.factory || o.build != hb.build ||
              o.ability1 != hb.ability1 || o.ability2 != hb.ability2 || (type != 0 && type != rec->type);
  }
  rec->light = hb.light;
  rec->hb = hb;
  if (type != 0)
    rec->type = type;  // a type learned earlier is kept when this heartbeat has none
  rec->seen_at = now;
  if (!changed)
    return;  // lamps repeat heartbeats: one log line and one event per new or changed heartbeat
  const std::string version = fastcon_heartbeat_version(hb), caps = fastcon_heartbeat_caps(hb);
  ESP_LOGI(TAG, "HEARTBEAT light=%u type=%u version=%s group=%u caps=%s", (unsigned) rec->light,
           (unsigned) rec->type, version.c_str(), (unsigned) hb.group, caps.c_str());
  this->lamp_info_callbacks_.call(rec->light, rec->type, version, caps, hb.group);
}

const FastconController::LampHeartbeat *FastconController::get_lamp_heartbeat(uint16_t light_id) const {
  for (const auto &r : this->lamp_heartbeats_)
    if (r.light == light_id && light_id != 0)
      return &r;
  return nullptr;
}

void FastconController::lamp_info_fire_(const LampHeartbeat &rec) {
  const std::string version = fastcon_heartbeat_version(rec.hb), caps = fastcon_heartbeat_caps(rec.hb);
  ESP_LOGI(TAG, "LAMP_INFO light=%u type=%u version=%s group=%u caps=%s age=%us", (unsigned) rec.light,
           (unsigned) rec.type, version.c_str(), (unsigned) rec.hb.group, caps.c_str(),
           (unsigned) ((millis() - rec.seen_at) / 1000));
  this->lamp_info_callbacks_.call(rec.light, rec.type, version, caps, rec.hb.group);
}

void FastconController::lamp_info(const std::vector<int32_t> &light_ids) {
  if (light_ids.empty()) {
    ESP_LOGW(TAG, "lamp_info needs light IDs (%u lamps have a stored heartbeat)",
             (unsigned) this->lamp_heartbeats_.size());
    return;
  }
  for (int32_t id : light_ids) {
    const LampHeartbeat *rec = (id >= 1 && id <= 4095) ? this->get_lamp_heartbeat(static_cast<uint16_t>(id)) : nullptr;
    if (rec == nullptr) {
      ESP_LOGI(TAG, "LAMP_INFO light=%d: no heartbeat heard since boot", (int) id);
      continue;
    }
    this->lamp_info_fire_(*rec);
  }
}

}  // namespace fastcon
}  // namespace esphome
