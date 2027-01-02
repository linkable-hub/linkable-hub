// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
// Pairing reset brMesh/FastCon lamps from the ESP32.
//
// It works the way the brMesh app does (CREDITS.md, "Studying the vendor app"): the bridge sends a discovery
// request (type 0), a reset lamp answers with its device ID and type (type 1), the bridge replies with the light ID
// (type 2), and the lamp joins and sends heartbeats (type 3) from that ID. The caller passes the device IDs it
// already has, and those lamps are ignored.
//
// Lamps that answer in the "new protocol" frame (light IDs above 255, gateways) need the app's
// 18 byte reply, which is not implemented; they are reported as unsupported.
#include <algorithm>
#include <cstdio>
#include <cstring>
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "fastcon_controller.h"
#include "fastcon_types.h"
#include "protocol.h"
#include "utils.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.pairing";

static const uint32_t PAIRING_SEND_INTERVAL_MS = 1000;
static const size_t PAIRING_MAX_LAMPS = 64;
// The text sensor's state goes to Home Assistant, which rejects states over 255 characters.
static const size_t PAIRING_STATUS_MAX_LEN = 250;
static const uint16_t TYPE_GATEWAY_NEW = 43756;
// How often the status sensor gets new packet counts while pairing.
static const uint32_t PAIRING_STATS_INTERVAL_MS = 5000;

// A lamp this bridge cannot pair: extended (new) protocol, high address bits above 2, or a new gateway.
static bool pairing_unsupported(bool new_protocol, uint8_t high, uint16_t type) {
  return new_protocol || high > 2 || type == TYPE_GATEWAY_NEW;
}

// 16-bit hash of a device ID, shown instead of the ID where it may be the bytes of some other frame.
static uint16_t did_hash(const std::array<uint8_t, 6> &did) {
  uint32_t h = 2166136261u;
  for (uint8_t b : did)
    h = (h ^ b) * 16777619u;
  return static_cast<uint16_t>((h >> 16) ^ (h & 0xffff));
}
// If no advertisement at all was heard for this long, the scan is started again.
static const uint32_t PAIRING_SCAN_RETRY_MS = 4000;
// "a1b2c3d4e5f6,0011223344ff" -> device IDs; anything that is not 12 hex digits is skipped (counted in `bad`).
static std::vector<std::array<uint8_t, 6>> parse_device_ids(const std::string &text, size_t *bad = nullptr) {
  std::vector<std::array<uint8_t, 6>> out;
  if (bad)
    *bad = 0;
  bool any = false;
  std::array<uint8_t, 6> did{};
  size_t digits = 0;
  bool valid = true;
  for (size_t i = 0; i <= text.size(); i++) {
    const char ch = i < text.size() ? text[i] : ',';
    if (ch == ',' || ch == ';' || ch == ' ') {
      if (valid && digits == 12)
        out.push_back(did);
      else if (any && bad)
        (*bad)++;
      any = false;
      digits = 0;
      valid = true;
      did = {};
      continue;
    }
    any = true;
    int v = ch >= '0' && ch <= '9' ? ch - '0' : ch >= 'a' && ch <= 'f' ? ch - 'a' + 10 : ch >= 'A' && ch <= 'F' ? ch - 'A' + 10 : -1;
    if (v < 0 || digits >= 12) {
      valid = false;
      continue;
    }
    did[digits / 2] = static_cast<uint8_t>((did[digits / 2] << 4) | v);
    digits++;
  }
  return out;
}

void FastconController::start_pairing(const std::vector<int32_t> &light_ids, int32_t seconds,
                                      const std::string &known_lamps, const std::string &only_devices, bool force) {
  this->start_session_(light_ids, seconds, known_lamps, only_devices, force, false);
}

void FastconController::start_session_(const std::vector<int32_t> &light_ids, int32_t seconds,
                                       const std::string &known_lamps, const std::string &only_devices, bool force,
                                       bool listen_only) {
  // Every check comes first: a refused call changes nothing (a running session keeps going).
#ifdef USE_LIGHT_SHOWS
  if (this->show_refuses_("Pairing/listen"))
    return;
#endif
  if (this->external_scan_busy_now_()) {
    ESP_LOGW(TAG, "Pairing/listen refused: a MELK scan is running (it ends by itself within 30 s)");
    return;
  }
  size_t bad_only = 0;
  auto only = parse_device_ids(only_devices, &bad_only);
  if (bad_only != 0) {
    ESP_LOGW(TAG, "Pairing refused: the device list must be 12-digit device IDs");
    return;
  }
  if (!listen_only && this->no_key_("Pairing"))  // a lamp would be given a key of zeros
    return;
  auto known = parse_device_ids(known_lamps);
  std::deque<uint16_t> free_ids;
  for (int32_t id : light_ids) {
    if (id >= 1 && id <= 255 && std::find(free_ids.begin(), free_ids.end(), id) == free_ids.end())
      free_ids.push_back(static_cast<uint16_t>(id));
  }
  if (!force) {
    // A light ID that is a lamp already, or that a lamp on another key holds (a key number, or a known lamp
    // (light_known_) with no number, which is on the base key), would give a second lamp that ID (or move the lamp to the
    // active key).
    for (uint16_t id : free_ids) {
      const uint8_t pinned = this->light_kvno_[id];
      const uint8_t on = this->light_kvno(id);
      if (this->slot_hooks_ != nullptr && this->slot_hooks_->light_id_taken(static_cast<uint8_t>(id), only)) {
        ESP_LOGW(TAG, "Pairing refused: a lamp in the lamp slots has light ID %u; pass force to give it to another one",
                 (unsigned) id);
        return;
      }
      if (this->find_lamp(static_cast<uint8_t>(id)) != nullptr || (pinned != 0 && pinned != this->active_kvno_) ||
          (this->light_known_(static_cast<uint8_t>(id)) && on != this->active_kvno_)) {
        ESP_LOGW(TAG, "Pairing refused: light %u is in the lamp list or on key %u; pass force to re-pair it",
                 (unsigned) id, (unsigned) on);
        return;
      }
    }
  }
  if (this->key_ring_.size() > 1 && only.empty() && known.empty() && !free_ids.empty()) {
    // Only the lamps the user means may be paired.
    ESP_LOGW(TAG, "Pairing refused: %u keys stored; name the lamp to pair (pair_device) or the lamps to skip",
             (unsigned) this->key_ring_.size());
    return;
  }
  this->query_retry_cancel_();  // a new pairing or listen session ends the last listen's query retries
  this->listen_only_ = listen_only;
  this->listen_until_answered_ = false;
  this->listen_own_ = false;
  this->pairing_lamps_.clear();
  this->pairing_skipped_.clear();
  this->pairing_known_ = std::move(known);
  this->pairing_only_ = std::move(only);
  this->pairing_free_ids_ = std::move(free_ids);
  seconds = std::max<int32_t>(10, std::min<int32_t>(seconds <= 0 ? 120 : seconds, 600));
  this->pairing_ = true;
  this->pairing_until_ = millis() + static_cast<uint32_t>(seconds) * 1000;
  this->pairing_last_send_ = millis() - PAIRING_SEND_INTERVAL_MS;
  this->pairing_heard_ = {};
  this->pairing_stats_time_ = millis();
  this->pairing_scan_check_time_ = millis();
  this->pairing_scan_check_count_ = 0;
  this->pairing_set_scanning_(false);  // a scan left over from the last session is restarted
  this->pairing_set_scanning_(true);
  ESP_LOGI(TAG, "Pairing for %d s, %u light IDs available, %u known lamps skipped%s", (int) seconds,
           (unsigned) this->pairing_free_ids_.size(), (unsigned) this->pairing_known_.size(),
           this->pairing_only_.empty() ? "" : ", only the named lamp(s) paired");
  this->pairing_dirty_ = true;
  this->pairing_publish_();
}

void FastconController::pair_device(int32_t light_id, int32_t seconds, const std::string &device_id, bool force) {
  size_t bad = 0;
  const auto ids = parse_device_ids(device_id, &bad);
  if (light_id < 1 || light_id > 255 || ids.size() != 1 || bad != 0) {
    ESP_LOGW(TAG, "pair_device refused: one light ID 1..255 and exactly one 12-digit device ID");
    return;
  }
  this->start_pairing({light_id}, seconds, "", device_id, force);
}

bool FastconController::pairing_waits() const {
  if (this->pairing_mode_ != nullptr && this->pairing_mode_->busy())
    return true;  // another lamp is waiting for its turn
  return this->pairing_ && !this->listen_only_ &&
         (!this->pairing_free_ids_.empty() ||
          std::any_of(this->pairing_lamps_.begin(), this->pairing_lamps_.end(),
                      [](const PairingLamp &l) { return l.state == PairingLamp::State::OFFERED; }));
}

void FastconController::restarting() {
  if (this->pairing_mode_ != nullptr)
    this->pairing_mode_->restarting();
}

void FastconController::stop_pairing() {
  if (!this->pairing_)
    return;
  const bool own = this->own_listen_();
  this->pairing_ = false;
  this->listen_over_();
  this->pairing_set_scanning_(false);
  this->pairing_drop_packets_();
  this->query_retry_cancel_();
  if (own)
    return;  // nobody asked for this listen: no news for the pairing status
  size_t paired = std::count_if(this->pairing_lamps_.begin(), this->pairing_lamps_.end(),
                                [](const PairingLamp &l) { return l.state == PairingLamp::State::OK; });
  ESP_LOGI(TAG, "Pairing stopped, %u lamp(s) paired", (unsigned) paired);
  this->pairing_dirty_ = true;
  this->pairing_publish_();
}

void FastconController::clear_pairing() {
  // Forget the lamps of the last session, so the status no longer lists them.
  const bool was_pairing = this->pairing_;
  this->pairing_ = false;
  if (was_pairing)
    this->listen_over_();
  this->pairing_set_scanning_(false);
  this->pairing_drop_packets_();
  this->query_retry_cancel_();
  this->pairing_lamps_.clear();
  this->pairing_free_ids_.clear();
  this->pairing_known_.clear();
  this->pairing_only_.clear();
  this->pairing_skipped_.clear();
  this->pairing_heard_ = {};
  this->pairing_lamps_.shrink_to_fit();
  this->pairing_known_.shrink_to_fit();
  this->pairing_only_.shrink_to_fit();
  this->pairing_skipped_.shrink_to_fit();
  ESP_LOGI(TAG, "Pairing %scleared", was_pairing ? "stopped and " : "");
  this->pairing_dirty_ = true;
  this->pairing_publish_();
}

void FastconController::pairing_drop_packets_() {
  // Discovery requests and replies still queued must not go out once pairing has ended.
  // The discovery request, and the replies (TARGET_PAIRING + 0x100 + light ID). Not the diagnostic or lamp targets
  // in between.
  this->queue_.remove_targets([](uint32_t t) {
    return t == TARGET_PAIRING || (t > TARGET_PAIRING + 0x100 && t <= TARGET_PAIRING + 0x1FF);
  });
}

bool FastconController::pairing_handle_frame_(const uint8_t *frame, size_t len, bool new_protocol) {
  if (len < 16)
    return false;
  uint8_t header[4];
  for (size_t i = 0; i < 4; i++)
    header[i] = frame[i] ^ DEFAULT_ENCRYPT_KEY[i];
  const uint8_t type = (header[0] >> 4) & 0x07;
  const uint8_t high = header[0] & 0x0f;

  // Old protocol frames are 16 or 24 bytes (the app accepts both), new protocol ones 22.
  if (type == 1 && (new_protocol ? len == 22 : (len == 16 || len == 24))) {
    // Discovery answer of a lamp in pairing mode. The body is not encrypted.
    this->pairing_heard_.answers++;
    if (this->listen_only_)
      return false;  // a listen sends no discovery requests: counted only, never recorded or logged
    PairingLamp lamp;
    std::copy(frame + 4, frame + 10, lamp.did.begin());
    lamp.type = frame[10] | (frame[11] << 8);
    std::copy(frame + 12, frame + 16, lamp.key.begin());
    if (std::find(this->pairing_known_.begin(), this->pairing_known_.end(), lamp.did) != this->pairing_known_.end())
      return false;  // already one of the caller's lamps
    if (lamp.did == std::array<uint8_t, 6>{})
      return false;  // no lamp's ID: pair_device("000000000000") only lists who answers, so it must match nobody
    if (!this->pairing_only_.empty() &&
        std::find(this->pairing_only_.begin(), this->pairing_only_.end(), lamp.did) == this->pairing_only_.end()) {
      // Not the lamp asked for: never offered an ID or the key. Logged once per session, listed as "seen".
      auto seen = std::find_if(this->pairing_skipped_.begin(), this->pairing_skipped_.end(),
                               [&lamp](const SeenLamp &l) { return l.did == lamp.did; });
      if (seen != this->pairing_skipped_.end()) {
        seen->last_answer = millis();
      } else if (this->pairing_skipped_.size() < PAIRING_MAX_LAMPS) {
        this->pairing_skipped_.push_back(
            {lamp.did, lamp.type, pairing_unsupported(new_protocol, high, lamp.type), millis()});
        this->pairing_dirty_ = true;
#ifndef FASTCON_LISTEN_LOG
        if (pairing_unsupported(new_protocol, high, lamp.type))
          ESP_LOGI(TAG, "Found lamp #%04x (ID hash), type %u -> ignored (not the lamp asked for)",
                   (unsigned) did_hash(lamp.did), lamp.type);
        else
#endif
          ESP_LOGI(TAG, "Found lamp %02x%02x%02x%02x%02x%02x, type %u -> ignored (not the lamp asked for)",
                   lamp.did[0], lamp.did[1], lamp.did[2], lamp.did[3], lamp.did[4], lamp.did[5], lamp.type);
      }
      return false;
    }
    for (auto &known : this->pairing_lamps_) {
      if (known.did == lamp.did) {
        known.key = lamp.key;  // replies are encrypted with the latest key it announced
        return false;
      }
    }
    if (this->pairing_lamps_.size() >= PAIRING_MAX_LAMPS)
      return false;
    if (pairing_unsupported(new_protocol, high, lamp.type)) {
      lamp.state = PairingLamp::State::UNSUPPORTED;
    } else if (this->pairing_free_ids_.empty()) {
      lamp.state = PairingLamp::State::NO_FREE_ID;
    } else {
      lamp.light_id = this->pairing_free_ids_.front();
      this->pairing_free_ids_.pop_front();
      lamp.state = PairingLamp::State::OFFERED;
      // Answer right away instead of waiting for the next round.
      this->pairing_last_send_ = millis() - PAIRING_SEND_INTERVAL_MS;
    }
    lamp.last_change = millis();
#ifndef FASTCON_LISTEN_LOG
    if (lamp.state == PairingLamp::State::UNSUPPORTED) {
      // Not pairable, so its device ID is of no use here; whatever looked like one may be the bytes of some other
      // frame. Normal builds log a 16-bit hash of it only (raw ID: FASTCON_LISTEN_LOG diagnostic builds).
      ESP_LOGI(TAG, "Found lamp #%04x (ID hash), type %u -> not supported (extended protocol)",
               (unsigned) did_hash(lamp.did), lamp.type);
    } else
#endif
      ESP_LOGI(TAG, "Found lamp %02x%02x%02x%02x%02x%02x, type %u -> %s", lamp.did[0], lamp.did[1], lamp.did[2],
               lamp.did[3], lamp.did[4], lamp.did[5], lamp.type,
               lamp.state == PairingLamp::State::OFFERED       ? "pairing"
               : lamp.state == PairingLamp::State::NO_FREE_ID ? "no free light ID"
                                                               : "not supported (extended protocol)");
    if (lamp.state == PairingLamp::State::OFFERED)
      ESP_LOGI(TAG, "  assigned light ID %u", lamp.light_id);
    ESP_LOGI(TAG, "  light class: %s", fastcon_type_class_name(fastcon_type_class(lamp.type)));
    this->pairing_lamps_.push_back(lamp);
    this->pairing_dirty_ = true;
    return false;
  }

  if (type == 4 && new_protocol)
    return this->handle_reply_(frame, len, high);  // status / Alexa / colour-timer reply (fastcon_sdk.cpp)

  if (type == 3 && !new_protocol) {
    // Heartbeat: body encrypted with the mesh key, checksum over header and the 12 byte payload.
    // The active key is tried first; a lamp on an older key of the ring still counts as heard.
    uint8_t payload[HEARTBEAT_LEN];
    bool on_active = false;
    if (!this->heartbeat_decrypt_(frame, len, payload, &on_active)) {
      this->pairing_heard_.other_mesh++;  // a lamp of another mesh key
      return false;
    }
    this->pairing_heard_.heartbeats++;
    if ((payload[0] & 0x0f) != 4)
      return false;
    const uint16_t addr = payload[1] | (high << 8);
    // Version and capability bits (fastcon_heartbeat.cpp), also for a lamp on an older key. A lamp being paired
    // (offered or confirmed in this running session) gets the device type it announced, under the active key only.
    this->heartbeat_note_(payload, high, on_active && this->pairing_ && !this->listen_only_);
    // A lamp being paired was sent the ACTIVE key: only a heartbeat under that key proves it joined. A
    // heartbeat from the same light ID under an older key is the lamp (or another one) still on the old key.
    if (!on_active)
      return false;
    for (auto &lamp : this->pairing_lamps_) {
      if (lamp.state == PairingLamp::State::OFFERED && lamp.light_id == addr) {
        lamp.state = PairingLamp::State::OK;
        lamp.last_change = millis();
        this->pairing_dirty_ = true;
        if (addr >= 1 && addr <= 255 && this->light_kvno_[addr] != this->active_kvno_) {
          // Now on the active key, by number: it must not follow a later key switch.
          this->light_kvno_[addr] = this->active_kvno_;
          this->keys_changed_();
        }
        ESP_LOGI(TAG, "Lamp %02x%02x%02x%02x%02x%02x paired as light %u (key %u)", lamp.did[0], lamp.did[1],
                 lamp.did[2], lamp.did[3], lamp.did[4], lamp.did[5], addr, (unsigned) this->active_kvno_);
        if (this->slot_hooks_ != nullptr && addr >= 1 && addr <= 255)
          this->slot_hooks_->lamp_paired(static_cast<uint8_t>(addr), lamp.did, lamp.type);
      }
    }
  }
  return false;
}

void FastconController::pairing_loop_(uint32_t now) {
  // query_listen: nobody left to wait for (all answered, or out of retries).
  const bool answered = this->listen_only_ && this->listen_until_answered_ && this->query_retries_ > 0 &&
                        this->query_retry_list_.empty();
  if (answered || static_cast<int32_t>(now - this->pairing_until_) >= 0) {
    this->stop_pairing();
    return;
  }
  if (!this->listen_only_ && now - this->pairing_last_send_ >= PAIRING_SEND_INTERVAL_MS) {
    this->pairing_last_send_ = now;
    bool offered = false;
    for (auto &lamp : this->pairing_lamps_) {
      if (lamp.state != PairingLamp::State::OFFERED)
        continue;
      offered = true;
      std::vector<uint8_t> reply(lamp.did.begin(), lamp.did.end());
      reply.push_back(static_cast<uint8_t>(lamp.light_id & 0xff));
      reply.push_back(1);
      reply.insert(reply.end(), this->mesh_key_.begin(), this->mesh_key_.end());
      // One scheduler slot per lamp, so replies to different lamps do not replace each other.
      this->queueCommand(TARGET_PAIRING + 0x100 + lamp.light_id,
                         this->short_frame_with_key_(2, lamp.light_id, reply, false, lamp.key, lamp.key[3]));
    }
    // The app keeps asking for new lamps while it answers found ones, less often.
    static uint8_t round = 0;
    if (!offered || ++round % 3 == 0) {
      std::vector<uint8_t> request(12, 0);
      std::array<uint8_t, 4> default_key = {DEFAULT_ENCRYPT_KEY[0], DEFAULT_ENCRYPT_KEY[1], DEFAULT_ENCRYPT_KEY[2],
                                            DEFAULT_ENCRYPT_KEY[3]};
      this->queueCommand(TARGET_PAIRING, this->short_frame_with_key_(0, 0, request, false, default_key, 0xff));
    }
  }
  // No advertisement at all for seconds means the scan is not running (any home has BLE traffic).
  // With radio_priority a scan paused for our own frames still gets a listening slot at least every
  // RADIO_PAUSE_MAX_MS (fastcon_radio.cpp), so it hears that traffic too.
  if (now - this->pairing_scan_check_time_ >= PAIRING_SCAN_RETRY_MS) {
    if (this->pairing_heard_.adverts == this->pairing_scan_check_count_) {
      ESP_LOGW(TAG, "No Bluetooth advertisements heard, starting the scan again");
      this->pairing_heard_.scan_restarts++;
      this->pairing_set_scanning_(false);
      this->pairing_set_scanning_(true);
    }
    this->pairing_scan_check_time_ = now;
    this->pairing_scan_check_count_ = this->pairing_heard_.adverts;
  }
  if (now - this->pairing_stats_time_ >= PAIRING_STATS_INTERVAL_MS) {
    this->pairing_stats_time_ = now;
    this->pairing_dirty_ |= !this->own_listen_();
    ESP_LOGI(TAG,
             "Heard %u advertisements, %u FastCon, %u pairing answers, %u heartbeats (%u of other meshes), "
             "%u whitened frames, %u relayed copies of ours, %u replies no key could read, "
             "%u replies read but not vouched for",
             (unsigned) this->pairing_heard_.adverts, (unsigned) this->pairing_heard_.fastcon,
             (unsigned) this->pairing_heard_.answers, (unsigned) this->pairing_heard_.heartbeats,
             (unsigned) this->pairing_heard_.other_mesh, (unsigned) this->pairing_heard_.whitened,
             (unsigned) this->pairing_heard_.own_copies, (unsigned) this->pairing_heard_.undecoded_replies,
             (unsigned) this->pairing_heard_.unvouched_replies);
  }
  if (this->pairing_dirty_)
    this->pairing_publish_();
}

void FastconController::pairing_publish_() {
  if (!this->pairing_dirty_)
    return;
  this->pairing_dirty_ = false;
  if (this->pairing_sensor_ == nullptr)
    return;
  // "on|" is pairing or a search only. A listen says "off|" with its counts, if somebody asked for it (own_listen_).
  // "on|<light id>,<device id>,<type>,<state>;...;heard=<adverts>/<fastcon>/<answers>/<heartbeats>/
  // <other mesh heartbeats>/<scan restarts>/<bridge-layout whitened frames>/<relayed copies of ours>/
  // <replies no key could read>/<replies read but not vouched for>;" with the most recently changed lamps first.
  // After them, while there is room, the lamps that answered but are not the one asked for: "0,<device id>,<type>,seen;",
  // the latest answer first, so with many of them the list changes from one update to the next.
  // The counts say what the scan picked up in this session. An unsupported lamp's device ID is published as
  // "#<16-bit hash>" only: it may be the bytes of some other frame, and the sensor's history is kept.
  std::vector<const PairingLamp *> lamps;
  for (auto &lamp : this->pairing_lamps_)
    lamps.push_back(&lamp);
  std::stable_sort(lamps.begin(), lamps.end(),
                   [](const PairingLamp *a, const PairingLamp *b) { return a->last_change > b->last_change; });
  std::string out = this->is_pairing_lamps() ? "on|" : "off|";
  char heard[128] = "";  // "heard=" + 10 counters of up to 10 digits + 9 slashes + ";" + NUL = 117
  if (this->pairing_ || !this->pairing_lamps_.empty() || this->pairing_heard_.adverts != 0)
    snprintf(heard, sizeof(heard), "heard=%u/%u/%u/%u/%u/%u/%u/%u/%u/%u;", (unsigned) this->pairing_heard_.adverts,
             (unsigned) this->pairing_heard_.fastcon, (unsigned) this->pairing_heard_.answers,
             (unsigned) this->pairing_heard_.heartbeats, (unsigned) this->pairing_heard_.other_mesh,
             (unsigned) this->pairing_heard_.scan_restarts, (unsigned) this->pairing_heard_.whitened,
             (unsigned) this->pairing_heard_.own_copies, (unsigned) this->pairing_heard_.undecoded_replies,
             (unsigned) this->pairing_heard_.unvouched_replies);
  for (const PairingLamp *lamp : lamps) {
    const char *state = lamp->state == PairingLamp::State::OK           ? "ok"
                        : lamp->state == PairingLamp::State::OFFERED    ? "wait"
                        : lamp->state == PairingLamp::State::NO_FREE_ID ? "nofree"
                                                                        : "unsup";
    char entry[48];
    if (lamp->state == PairingLamp::State::UNSUPPORTED)
      snprintf(entry, sizeof(entry), "%u,#%04x,%u,%s;", lamp->light_id, (unsigned) did_hash(lamp->did), lamp->type,
               state);
    else
      snprintf(entry, sizeof(entry), "%u,%02x%02x%02x%02x%02x%02x,%u,%s;", lamp->light_id, lamp->did[0],
               lamp->did[1], lamp->did[2], lamp->did[3], lamp->did[4], lamp->did[5], lamp->type, state);
    if (out.size() + strlen(entry) + strlen(heard) > PAIRING_STATUS_MAX_LEN)
      break;
    out += entry;
  }
  std::vector<const SeenLamp *> seen;
  for (auto &lamp : this->pairing_skipped_)
    if (!lamp.unsupported)
      seen.push_back(&lamp);
  std::stable_sort(seen.begin(), seen.end(),
                   [](const SeenLamp *a, const SeenLamp *b) { return a->last_answer > b->last_answer; });
  for (const SeenLamp *lamp : seen) {
    char entry[48];
    snprintf(entry, sizeof(entry), "0,%02x%02x%02x%02x%02x%02x,%u,seen;", lamp->did[0], lamp->did[1], lamp->did[2],
             lamp->did[3], lamp->did[4], lamp->did[5], lamp->type);
    if (out.size() + strlen(entry) + strlen(heard) > PAIRING_STATUS_MAX_LEN)
      break;
    out += entry;
  }
  out += heard;
  this->pairing_sensor_->publish_state(out);
}

}  // namespace fastcon
}  // namespace esphome
