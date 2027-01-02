// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2026 christian881980-cpu (esphome-fastcon group light, MIT)
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
// Status queries, batch and temporary-group commands, and the diagnostic sends (listen, unicast_hold, send_inner).
#include <algorithm>
#include <cctype>
#include <cstdio>
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "fastcon_controller.h"
#include "protocol.h"
#include "utils.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.pairing";  // kept from when this was part of fastcon_pairing.cpp

// --- Diagnostic commands from the BroadLink SDK ---------------------------------------------

// Builds the header (type, forwarded, high 0, seq, key check byte, checksum) and encrypts header and payload.
std::vector<uint8_t> FastconController::diag_body_(uint8_t type, const std::vector<uint8_t> &payload) {
  const auto &key = this->send_key_ ? *this->send_key_ : this->mesh_key_;
  return frame_body({type, 0, !this->forward_off_, this->next_sequence_(), key[3]}, key, payload);
}

// Long frame: 15 zero bytes, a5 5a, body; whiten (seed 0x25) all of it; keep from offset 15.
std::vector<uint8_t> FastconController::diag_long_frame_(const std::vector<uint8_t> &body) {
  if (body.empty())  // frame_body: a key of zeros
    return {};
  std::vector<uint8_t> buf(15, 0);
  buf.push_back(0xa5);
  buf.push_back(0x5a);
  buf.insert(buf.end(), body.begin(), body.end());
  WhiteningContext ctx;
  whitening_init(0x25, ctx);
  whitening_encode(buf, ctx);
  return std::vector<uint8_t>(buf.begin() + 15, buf.end());
}

void FastconController::diag_log_(const char *what, const std::vector<uint8_t> &payload) {
  // The payload before encryption is logged on purpose; the encrypted frame never is (the log must not
  // reveal key material).
  char p[3 * 18 + 1] = {0};
  for (size_t k = 0; k < payload.size() && k < 18; k++)
    snprintf(p + 3 * k, 4, "%02x ", payload[k]);
  ESP_LOGI(TAG, "%s seq=%u payload=%s", what, (unsigned) this->last_seq_, p);
}

static std::vector<uint8_t> diag_ids_(const std::vector<int32_t> &light_ids) {
  std::vector<uint8_t> ids;
  for (int32_t id : light_ids)
    if (id >= 1 && id <= 255)
      ids.push_back(static_cast<uint8_t>(id));
  std::sort(ids.begin(), ids.end());
  ids.erase(std::unique(ids.begin(), ids.end()), ids.end());
  return ids;
}

static std::vector<uint8_t> diag_hex_(const std::string &hex, size_t max_len) {
  std::vector<uint8_t> out;
  int hi = -1;
  for (char ch : hex) {
    int v = (ch >= '0' && ch <= '9') ? ch - '0' : (ch >= 'a' && ch <= 'f') ? ch - 'a' + 10
          : (ch >= 'A' && ch <= 'F') ? ch - 'A' + 10 : -1;
    if (v < 0)
      continue;
    if (hi < 0) {
      hi = v;
    } else {
      out.push_back(static_cast<uint8_t>((hi << 4) | v));
      hi = -1;
    }
  }
  if (out.size() > max_len)
    out.resize(max_len);
  return out;
}

// Bitmap of (id - base) starting at `at`, 13 bytes (104 IDs), as status queries and temporary
// groups use it.
static void diag_bitmap_(const std::vector<uint8_t> &ids, std::vector<uint8_t> &out, size_t at) {
  const uint8_t base = ids[0];
  for (uint8_t id : ids) {
    const unsigned off = id - base;
    if (off < 13 * 8)
      out[at + (off >> 3)] |= static_cast<uint8_t>(1u << (off & 7));
    else
      ESP_LOGW(TAG, "light %u is more than 103 above %u: left out (the SDK would send a second packet)", id, base);
  }
}

// Status query: 00 40 kind 00 base bitmap[13]; no list: base 0, bit 0 ("all"). Byte 2 ("kind" here) is
// the low byte of `kind`; BroadLink's newer batch-query engine uses it as a maximum delay.
// Sent as type 5, forwarded, new protocol. One query per key: the lights listed on
// each key, or for "all" one query under every stored key. Inside a SendKeyScope (verify_key) only that key.
void FastconController::query_state_send_(const std::vector<uint8_t> &ids, int32_t kind) {
  const auto &key = this->send_key_ ? *this->send_key_ : this->mesh_key_;
  const uint8_t kvno = this->kvno_of_key_(key);
  std::vector<uint8_t> payload(18, 0);
  payload[1] = 0x40;
  payload[2] = static_cast<uint8_t>(kind & 0xff);
  if (ids.empty()) {
    payload[5] = 0x01;
    this->note_query_(0, kvno);
  } else {
    payload[4] = ids[0];
    diag_bitmap_(ids, payload, 5);
    for (uint8_t id : ids)
      if (static_cast<unsigned>(id - ids[0]) < 13 * 8)
        this->note_query_(id, kvno);
  }
  const auto frame = this->diag_long_frame_(this->diag_body_(5, payload));
  if (this->delivery_capture_ != nullptr)
    this->delivery_capture_->push_back(frame);  // the delivery manager tracks its query in flight
  ESP_LOGI(TAG, "QUERY kvno=%u lights=%u%s", (unsigned) kvno, (unsigned) ids.size(), ids.empty() ? " (all)" : "");
  this->diag_log_("QUERY", payload);
  this->note_query_frame_(frame, ids.empty() ? std::vector<uint16_t>{0} : std::vector<uint16_t>(ids.begin(), ids.end()));
  {
    // Link statistics: the lights this frame asks (for "all lamps", the listed lamps on this key).
    std::vector<uint16_t> asked;
    if (ids.empty()) {
      for (const auto &lamp : this->lamps_)
        if (this->light_kvno(lamp.id) == kvno)
          asked.push_back(lamp.id);
    } else {
      for (uint8_t id : ids)
        if (static_cast<unsigned>(id - ids[0]) < 13 * 8)
          asked.push_back(id);
    }
    this->link_note_query_(frame, std::move(asked), kind, this->last_seq_, ids.empty());
  }
  if (this->echo_watch_) {
    // Echo watch: what the ECHO lines say about this frame (light for a one-light query, its key and kind).
    EchoMeta meta;
    if (ids.size() == 1)
      meta.light = ids[0];
    meta.kvno = static_cast<int16_t>(kvno);
    meta.kind = static_cast<int16_t>(kind & 0xff);
    this->echo_pending_.push_back({frame, meta});
  }
  if (this->query_resend_target_ != 0) {
    this->query_resend_frame_ = frame;
    this->queueCommand(this->query_resend_target_, frame);
    return;
  }
  this->query_retry_note_state_(ids, kind, key, frame);
  // The delivery manager's queries have their own targets, so they never replace a user's query or each other.
  this->queueCommand(this->delivery_query_target_ != 0 ? this->delivery_query_target_ : TARGET_QUERY, frame, false,
                     this->query_owner_);
}

void FastconController::query_state(const std::vector<int32_t> &light_ids, int32_t kind) {
  if (this->no_key_("query_state"))
    return;
  this->query_state_queue_(light_ids, kind);
  // query_listen (off by default): listen for the replies by itself, like verify_key, so state_from_replies
  // and the REPLY log see them without a separate listen. A running listen is only extended; pairing is left alone.
  // It ends early once all have answered, but not when nobody knows who has to ("all lamps" without a lamp list).
  if (this->query_listen_s_ > 0 && !(this->pairing_ && !this->listen_only_))  // pairing hears replies already
    this->listen_for_replies_(static_cast<int32_t>(this->query_listen_s_), !light_ids.empty() || !this->lamps_.empty());
}

bool FastconController::query_and_listen(const std::vector<int32_t> &light_ids, int32_t seconds) {
  if (!this->has_key() || (this->pairing_ && !this->listen_only_) || this->external_scan_busy_now_() || light_ids.empty())
    return false;  // empty would ask every lamp
#ifdef USE_LIGHT_SHOWS
  if (this->show_running_)
    return false;
#endif
  this->query_state_queue_(light_ids, 0);
  this->listen_for_replies_(seconds, false, true);  // a linked bridge asks, also as its readback
  return true;
}

void FastconController::query_state_queue_(const std::vector<int32_t> &light_ids, int32_t kind) {
  const auto all_ids = diag_ids_(light_ids);
  // Asking the same lights again replaces the older question; one about other lights waits its turn and goes out once.
  std::vector<uint8_t> question = all_ids;
  question.push_back(static_cast<uint8_t>(kind));
  question.push_back(this->send_key_ ? this->kvno_of_key_(*this->send_key_) : 0);
  this->query_owner_ = this->delivery_query_target_ != 0 ? 0 : ids_owner(question);
  auto send = [&](const std::vector<uint8_t> &ids) { this->query_state_send_(ids, kind); };
  if (this->send_key_) {
    send(all_ids);
    return;
  }
  if (all_ids.empty()) {
    // "All lamps": lamps on an older key only hear a query under that key. Active key first.
    std::vector<const KeySlot *> slots;
    for (const auto &slot : this->key_ring_)
      if (slot.kvno == this->active_kvno_)
        slots.insert(slots.begin(), &slot);
      else
        slots.push_back(&slot);
    for (const KeySlot *slot : slots) {
      SendKeyScope scope(this, &slot->key);
      send({});
    }
    return;
  }
  for (const auto &g : this->ids_by_kvno_(all_ids)) {
    const KeySlot *slot = this->key_slot_(g.first);
    SendKeyScope scope(this, slot ? &slot->key : &this->mesh_key_);
    send(g.second);
  }
}

void FastconController::query_state_delay(const std::vector<int32_t> &light_ids, int32_t delay) {
  if (delay < 0 || delay > 255) {
    ESP_LOGW(TAG, "query_state_delay refused: delay must be 0..255");
    return;
  }
  // Above 15, query_state adds no reply kind to wait for: byte 2 is the delay alone.
  this->query_state(light_ids, QUERY_DELAY_ONLY | delay);
}

// Batch control: [0x07 | ((len + 5) << 4)] data[len] addr[5]; 12 bytes, old protocol for IDs < 256.
void FastconController::batch_command(const std::vector<int32_t> &light_ids, const std::string &data_hex) {
  const auto ids = diag_ids_(light_ids);
  const auto data = diag_hex_(data_hex, 6);
  if (ids.empty() || data.empty()) {
    ESP_LOGW(TAG, "BATCH needs light IDs and data");
    return;
  }
  if (this->no_key_("BATCH"))
    return;
  CommandScope commanded(this, ids);
  std::vector<uint8_t> addr(DEFAULT_BLE_FASTCON_ADDRESS.begin(), DEFAULT_BLE_FASTCON_ADDRESS.end());
  auto send = [&](const std::vector<uint8_t> &group) {
    for (size_t start = 0; start < group.size(); start += 5) {
      std::vector<uint8_t> payload(12, 0);
      payload[0] = static_cast<uint8_t>(0x07 | (((data.size() + 5) & 0x0f) << 4));
      std::copy(data.begin(), data.end(), payload.begin() + 1);
      for (size_t k = 0; k < 5 && start + k < group.size(); k++)
        payload[1 + data.size() + k] = group[start + k];
      const auto frame = prepare_payload(addr, this->diag_body_(5, payload));
      this->diag_log_("BATCH", payload);
      this->queueCommand(TARGET_BATCH, frame, true);
    }
  };
  if (this->send_key_) {
    send(ids);
    return;
  }
  // One batch per key: a lamp only decrypts frames under the key it is on.
  for (const auto &g : this->ids_by_kvno_(ids)) {
    const KeySlot *slot = this->key_slot_(g.first);
    SendKeyScope scope(this, slot ? &slot->key : &this->mesh_key_);
    send(g.second);
  }
}

// Selecting the lamps: 45 group base nonce_lo nonce_hi bitmap[13] (new protocol), then
// the group command: [0x03 | ((len + 3) << 4)] type_lo type_hi group data (old protocol).
void FastconController::temp_group_command(const std::vector<int32_t> &light_ids, const std::string &data_hex,
                                           int32_t device_type) {
  const auto ids = diag_ids_(light_ids);
  const auto data = diag_hex_(data_hex, 8);
  if (ids.empty() || data.empty()) {
    ESP_LOGW(TAG, "TEMPGROUP needs light IDs and data");
    return;
  }
  if (this->no_key_("TEMPGROUP"))
    return;
  const uint8_t group = 0xFD;  // the temporary group
  CommandScope commanded(this, ids);
  std::vector<uint8_t> addr(DEFAULT_BLE_FASTCON_ADDRESS.begin(), DEFAULT_BLE_FASTCON_ADDRESS.end());
  // Queued in one loop pass on one target: one submission, so every key group gets the full repeats.
  auto send = [&](const std::vector<uint8_t> &g) {
    const uint16_t nonce = this->next_nonce_();
    std::vector<uint8_t> select(18, 0);
    select[0] = 0x45;
    select[1] = group;
    select[2] = g[0];
    select[3] = nonce & 0xFF;
    select[4] = nonce >> 8;
    diag_bitmap_(g, select, 5);
    const auto select_frame = this->diag_long_frame_(this->diag_body_(5, select));
    this->diag_log_("TEMPGROUP select", select);

    std::vector<uint8_t> control(12, 0);
    control[0] = static_cast<uint8_t>(0x03 | (((data.size() + 3) & 0x0f) << 4));
    control[1] = static_cast<uint8_t>(device_type & 0xFF);
    control[2] = static_cast<uint8_t>((device_type >> 8) & 0xFF);
    control[3] = group;
    std::copy(data.begin(), data.end(), control.begin() + 4);
    const auto control_frame = prepare_payload(addr, this->diag_body_(5, control));
    this->diag_log_("TEMPGROUP control", control);

    this->queue_selector_ = this->selector_info_(this->light_kvno(g[0]), g, false);  // sent as asked, only counted
    this->queueCommand(TARGET_TEMP_GROUP, select_frame, true);
    this->queueCommand(TARGET_TEMP_GROUP, control_frame, true);
  };
  if (this->send_key_) {
    send(ids);
    return;
  }
  for (const auto &g : this->ids_by_kvno_(ids)) {
    const KeySlot *slot = this->key_slot_(g.first);
    SendKeyScope scope(this, slot ? &slot->key : &this->mesh_key_);
    send(g.second);
  }
}

void FastconController::listen(int32_t seconds) {
#ifdef USE_LIGHT_SHOWS
  if (this->show_refuses_("LISTEN"))
    return;
#endif
  if (this->external_scan_busy_now_()) {
    ESP_LOGW(TAG, "LISTEN refused: a MELK scan is running (it ends by itself within 30 s)");
    return;
  }
  // Nothing may go out while listening: drop discovery requests or replies a pairing left queued.
  this->pairing_drop_packets_();
  this->start_session_({}, seconds, "", "", false, true);
  ESP_LOGI(TAG, "LISTEN only (nothing sent) for %d s", (int) seconds);
}

void FastconController::unicast_hold(int32_t light_id, const std::string &data_hex, int32_t copies) {
  const auto data = diag_hex_(data_hex, 10);
  if (light_id < 1 || light_id > 255 || data.empty()) {
    ESP_LOGW(TAG, "UNICAST needs a light ID 1..255 and data");
    return;
  }
  if (this->no_key_("UNICAST"))
    return;
  copies = std::max<int32_t>(1, std::min<int32_t>(copies, 40));
  const auto frame = this->lamp_frame(static_cast<uint32_t>(light_id), data);
  // Every copy carries the same seq, and each copy is advertised repeats_ times.
  ESP_LOGI(TAG, "UNICAST light=%d seq=%u copies=%d x %u repeats data=%s", (int) light_id,
           (unsigned) this->last_seq_, (int) copies, (unsigned) this->repeats_, data_hex.c_str());
  CommandScope commanded(this, {static_cast<uint8_t>(light_id)});
  for (int32_t k = 0; k < copies; k++)
    this->queueCommand(TARGET_UNICAST_HOLD, frame, true);
}

// Test-only: send a raw old-protocol inner payload (up to 12 bytes, zero-padded to 12, as lamp_frame does)
// so every command type (single 2, group 3, batch 7, effect 8/0C, group set 0x21, ...) can be tried without a
// rebuild. light_id only sets the header's high address nibble (light_id / 256), as in short_frame_.
void FastconController::send_inner(int32_t light_id, const std::string &inner_hex, int32_t copies) {
  // Any command type can be built this way, including the ones that change stored lamp settings.
  if (!this->allow_persistent_) {
    ESP_LOGW(TAG, "SEND_INNER refused: raw commands can change stored lamp settings; set allow_persistent_commands");
    return;
  }
  // Strict: only hex digits (spaces allowed), an even count, at most 12 bytes. Anything else is refused,
  // never repaired, so a typo can't put a different frame on air.
  std::string digits;
  for (char ch : inner_hex) {
    if (ch == ' ')
      continue;
    if (!std::isxdigit(static_cast<unsigned char>(ch))) {
      ESP_LOGW(TAG, "SEND_INNER refused: '%c' is not a hex digit", ch);
      return;
    }
    digits.push_back(ch);
  }
  if (digits.empty() || digits.size() % 2 != 0 || digits.size() > 24 || light_id < 1 || light_id > 4095) {
    ESP_LOGW(TAG, "SEND_INNER refused: needs 1..12 whole bytes of hex and a light ID 1..4095");
    return;
  }
  if (this->no_key_("SEND_INNER"))
    return;
  auto inner = diag_hex_(digits, 12);
  inner.resize(12, 0);
  char shown[12 * 3 + 1];
  for (size_t i = 0; i < inner.size(); i++)
    snprintf(shown + i * 3, 4, "%02x ", inner[i]);
  copies = std::max<int32_t>(1, std::min<int32_t>(copies, 40));
  const auto frame = this->short_frame_(5, static_cast<uint32_t>(light_id), inner, true);
  ESP_LOGI(TAG, "SEND_INNER light=%d seq=%u copies=%d inner=%s", (int) light_id, (unsigned) this->last_seq_,
           (int) copies, shown);
  // The raw inner payload names its own addressee (any command type): hold every light's status replies.
  CommandScope commanded(this, {0});
  for (int32_t k = 0; k < copies; k++)
    this->queueCommand(TARGET_UNICAST_HOLD, frame, true);
}

}  // namespace fastcon
}  // namespace esphome
