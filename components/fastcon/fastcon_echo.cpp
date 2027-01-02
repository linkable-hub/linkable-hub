// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
// Echo watch (relay detection, opt-in `echo_watch`, see fastcon_echo.h and docs/protocols/fastcon.md). While the
// option is on and the bridge is listening (pairing, `listen`, a verify_key or probe listen), every frame the
// bridge puts on air is kept for ~10 s; a FastCon advert from another address that carries the same frame is a
// re-sent copy. Logs: one ECHO line (INFO) for the first copy of a frame from each advertising address (per header
// variant), every later copy at DEBUG, one ECHO-SUM line (copies, addresses, RSSI range) when the frame leaves the
// ring. Lamps may all advertise from one shared address, so RSSI, not the address, tells relays apart. Addresses
// appear as a 16-bit hash only, and no frame bytes are ever logged (the log must not reveal key material).
// echo_probe sends read-only status queries (kind 0, as verify_key builds them) with a chosen forward bit, one
// frame per light ID, so relaying of frames addressed to no lamp (an unused light ID) can be tested too.
#include <algorithm>
#include <cstdio>
#include <cstring>

#if __has_include(<esp_bt_device.h>)
#include <esp_bt_device.h>
#define FASTCON_ECHO_OWN_ADDR 1
#endif

#include "fastcon_controller.h"
#include "fastcon_echo.h"
#include "protocol.h"
#include "utils.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.echo";

// --- EchoRing --------------------------------------------------------------------------------------------------

uint16_t EchoRing::addr_hash(const uint8_t addr[6]) {
  uint32_t h = 2166136261u;
  for (size_t i = 0; i < 6; i++)
    h = (h ^ addr[i]) * 16777619u;
  return static_cast<uint16_t>((h >> 16) ^ (h & 0xffff));
}

bool EchoRing::header_of(const uint8_t *air, size_t len, size_t *at, size_t *tail, uint8_t hdr[4],
                         uint8_t *dewhitened) {
  if (len < 8 || len > AIR_MAX)
    return false;
  std::array<uint8_t, AIR_MAX> dw;  // on the stack: called for every FastCon advert while listening
  const auto layout = bridge_frame_layout(air, len, dw.data());  // the same rule the pairing decoder skips our frames by
  if (layout == BRIDGE_FRAME_LONG) {
    *at = 2;  // new protocol (diag_long_frame_): a5 5a, header, payload
    *tail = 0;
  } else if (layout == BRIDGE_FRAME_OLD) {
    *at = 3 + DEFAULT_BLE_FASTCON_ADDRESS.size();  // old protocol (prepare_payload): 71 0f 55, address, data, CRC
    *tail = 2;
  } else {
    return false;
  }
  const uint8_t *d = dw.data();
  for (size_t i = 0; i < 4; i++)
    hdr[i] = d[*at + i] ^ DEFAULT_ENCRYPT_KEY[i];
  if (dewhitened != nullptr)
    std::copy(dw.begin(), dw.begin() + len, dewhitened);
  return true;
}

EchoSummary EchoRing::summary_(const Entry &e) {
  EchoSummary s;
  s.meta = e.meta;
  s.fwd = e.fwd;
  s.seq = e.seq;
  s.copies = e.copies;
  s.sources = e.nsources;
  s.rssi_min = e.rssi_min;
  s.rssi_max = e.rssi_max;
  s.listen_gen = e.listen_gen;
  return s;
}

void EchoRing::note_sent(const uint8_t *air, size_t len, uint32_t now, const EchoMeta &meta, uint32_t listen_gen) {
  len = std::min(len, AIR_MAX);
  size_t at, tail;
  uint8_t hdr[4];
  std::array<uint8_t, AIR_MAX> dw;  // kept de-whitened: a relay's copy may be whitened for another channel
  if (!header_of(air, len, &at, &tail, hdr, dw.data()))
    return;
  std::lock_guard<std::mutex> lock(this->mutex_);
  Entry *slot = nullptr;
  for (auto &e : this->ring_) {
    if (e.used && e.len == len && std::equal(dw.begin(), dw.begin() + len, e.air.begin())) {
      e.last_ms = now;  // another copy of a frame already kept
      e.listen_gen = listen_gen;
      if (e.meta.light < 0) e.meta.light = meta.light;
      if (e.meta.kvno < 0) e.meta.kvno = meta.kvno;
      if (e.meta.kind < 0) e.meta.kind = meta.kind;
      return;
    }
    if (!e.used && slot == nullptr)
      slot = &e;
  }
  if (slot == nullptr) {
    // Full: the frame sent longest ago leaves now (with its summary).
    slot = &this->ring_[0];
    for (auto &e : this->ring_)
      if (static_cast<int32_t>(e.last_ms - slot->last_ms) < 0)
        slot = &e;
    this->evicted_.push_back(summary_(*slot));
  }
  *slot = Entry{};
  slot->used = true;
  std::copy(dw.begin(), dw.begin() + len, slot->air.begin());
  slot->len = static_cast<uint8_t>(len);
  slot->hdr_at = static_cast<uint8_t>(at);
  slot->tail = static_cast<uint8_t>(tail);
  slot->last_ms = now;
  slot->serial = ++this->serial_;
  slot->listen_gen = listen_gen;
  slot->meta = meta;
  slot->fwd = (hdr[0] & 0x80) != 0;
  slot->seq = hdr[1];
}

int EchoRing::plain_copy_mask(const uint8_t *sent_plain, size_t sent_len, size_t at, size_t tail,
                              const uint8_t *heard, size_t heard_len, uint8_t heard_hdr[4]) {
  if (at + 4 + tail > sent_len)
    return -1;
  size_t off;  // where heard[0] sits in the sent plain frame
  if (heard_len == sent_len)
    off = 0;  // the whole plain frame (new protocol: a5 5a + header + payload)
  else if (tail > 0 && heard_len == sent_len - at - tail)
    off = at;  // old protocol: the body alone
  else
    return -1;
  const size_t heard_tail = off == 0 ? tail : 0;
  uint8_t mask = 0;
  bool tail_diff = false;
  for (size_t i = 0; i < heard_len; i++) {
    if (heard[i] == sent_plain[off + i])
      continue;
    const size_t j = off + i;  // index in the sent frame
    if (j >= at && j < at + 4)
      mask |= static_cast<uint8_t>(1u << (j - at));
    else if (heard_tail > 0 && i >= heard_len - heard_tail)
      tail_diff = true;  // old-protocol CRC: follows the header
    else
      return -1;  // payload or prefix differs: another frame
  }
  if (tail_diff && mask == 0)
    return -1;  // only the CRC differing: damaged
  if (heard_hdr != nullptr)
    for (size_t i = 0; i < 4; i++)
      heard_hdr[i] = heard[at - off + i] ^ DEFAULT_ENCRYPT_KEY[i];
  return mask;
}

bool EchoRing::match(const uint8_t *air, size_t len, const uint8_t addr[6], int8_t rssi, uint32_t now, EchoHit *hit) {
  if (len > AIR_MAX || len < 4)
    return false;
  uint8_t heard_hdr[4] = {0, 0, 0, 0};
  std::lock_guard<std::mutex> lock(this->mutex_);
  Entry *best = nullptr;
  uint8_t best_mask = 0;
  int best_bits = 99;
  for (auto &e : this->ring_) {
    if (!e.used || now - e.last_ms >= LIFETIME_MS)
      continue;
    uint8_t hdr[4];
    const int m = plain_copy_mask(e.air.data(), e.len, e.hdr_at, e.tail, air, len, hdr);
    if (m < 0)
      continue;
    const uint8_t mask = static_cast<uint8_t>(m);
    int bits = 0;
    for (uint8_t b = mask; b; b &= b - 1)
      bits++;
    if (bits < best_bits || (bits == best_bits && e.serial > best->serial)) {
      best = &e;
      best_mask = mask;
      best_bits = bits;
      std::copy(hdr, hdr + 4, heard_hdr);
    }
  }
  if (best == nullptr)
    return false;
  const uint16_t src = addr_hash(addr);
  if (best->copies == 0 || rssi < best->rssi_min)
    best->rssi_min = rssi;
  if (best->copies == 0 || rssi > best->rssi_max)
    best->rssi_max = rssi;
  best->copies++;
  bool first = false;
  size_t k = 0;
  while (k < best->nsources && best->sources[k] != src)
    k++;
  if (k == best->nsources && k < SOURCES_MAX) {
    best->sources[k] = src;
    best->seen_masks[k] = 0;
    best->nsources++;
  }
  if (k < best->nsources && !(best->seen_masks[k] & (1u << best_mask))) {
    best->seen_masks[k] |= static_cast<uint16_t>(1u << best_mask);
    first = true;
  }
  if (hit != nullptr) {
    hit->src = src;
    hit->rssi = rssi;
    hit->dt_ms = now - best->last_ms;
    hit->meta = best->meta;
    hit->fwd = best->fwd;
    hit->seq = best->seq;
    hit->diff_mask = best_mask;
    hit->first = first;
    hit->heard_fwd = (heard_hdr[0] & 0x80) != 0;
    hit->heard_seq = heard_hdr[1];
  }
  return true;
}

void EchoRing::expire(uint32_t now, std::vector<EchoSummary> &out) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  out.insert(out.end(), this->evicted_.begin(), this->evicted_.end());
  this->evicted_.clear();
  for (auto &e : this->ring_) {
    if (e.used && now - e.last_ms >= LIFETIME_MS) {
      out.push_back(summary_(e));
      e.used = false;
    }
  }
}

size_t EchoRing::size() const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  size_t n = 0;
  for (const auto &e : this->ring_)
    n += e.used ? 1 : 0;
  return n;
}

void EchoRing::clear() {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (auto &e : this->ring_)
    e.used = false;
  this->evicted_.clear();
}

// --- OwnFrames ------------------------------------------------------------------------------------------------

void OwnFrames::note_sent(const uint8_t *air, size_t len, uint32_t now) {
  if (len > EchoRing::AIR_MAX)
    return;
  size_t at, tail;
  uint8_t hdr[4];
  std::array<uint8_t, EchoRing::AIR_MAX> plain;
  if (!EchoRing::header_of(air, len, &at, &tail, hdr, plain.data()))
    return;  // not a layout we send
  Entry *slot = nullptr;
  for (auto &e : this->ring_) {
    if (e.used && e.len == len && std::equal(plain.begin(), plain.begin() + len, e.plain.begin())) {
      e.last_ms = now;  // a repeat of a frame already kept
      return;
    }
    if (slot == nullptr && (!e.used || now - e.last_ms >= LIFETIME_MS))
      slot = &e;
  }
  if (slot == nullptr) {
    slot = &this->ring_[0];  // full: the one sent longest ago makes room
    for (auto &e : this->ring_)
      if (static_cast<int32_t>(e.last_ms - slot->last_ms) < 0)
        slot = &e;
  }
  slot->used = true;
  std::copy(plain.begin(), plain.begin() + len, slot->plain.begin());
  slot->len = static_cast<uint8_t>(len);
  slot->at = static_cast<uint8_t>(at);
  slot->tail = static_cast<uint8_t>(tail);
  slot->last_ms = now;
}

bool OwnFrames::is_copy(const uint8_t *heard, size_t len, uint32_t now) const {
  for (const auto &e : this->ring_)
    if (e.used && now - e.last_ms < LIFETIME_MS &&
        EchoRing::plain_copy_mask(e.plain.data(), e.len, e.at, e.tail, heard, len) >= 0)
      return true;
  return false;
}

bool OwnFrames::holds_payload(const uint8_t *heard, size_t len, uint32_t now) const {
  for (const auto &e : this->ring_) {
    if (!e.used || now - e.last_ms >= LIFETIME_MS || e.len < e.at + 4 + e.tail + 8)
      continue;  // (8+ payload bytes: short runs could match by chance)
    const uint8_t *p = e.plain.data() + e.at + 4;
    const size_t n = e.len - e.at - 4 - e.tail;
    if (len >= n && std::search(heard, heard + len, p, p + n) != heard + len)
      return true;
  }
  return false;
}

// --- Controller ------------------------------------------------------------------------------------------------

static void echo_num_(char *buf, size_t n, int v) {
  if (v < 0)
    snprintf(buf, n, "?");
  else
    snprintf(buf, n, "%d", v);
}

void FastconController::set_echo_own_address(const uint8_t addr[6]) {
  std::copy(addr, addr + 6, this->echo_own_addr_.begin());
  this->echo_own_known_ = true;
}

void FastconController::echo_note_sent_(const std::vector<uint8_t> &data, uint32_t now) {
  if (!this->pairing_)
    return;  // only while the bridge listens: outside a listen nothing could be heard
#ifdef FASTCON_ECHO_OWN_ADDR
  if (!this->echo_own_known_) {
    const uint8_t *own = esp_bt_dev_get_address();  // our adverts use the public address (start_advertising_)
    if (own != nullptr)
      this->set_echo_own_address(own);
  }
#endif
  EchoMeta meta;
  bool noted = false;
  for (auto it = this->echo_pending_.begin(); it != this->echo_pending_.end(); ++it) {
    if (it->first == data) {
      meta = it->second;
      this->echo_pending_.erase(it);
      noted = true;
      break;
    }
  }
  if (!noted) {
    if (this->last_target_ >= 1 && this->last_target_ <= 255)
      meta.light = static_cast<int16_t>(this->last_target_);  // single-light commands are scheduled by light ID
    size_t at, tail;
    uint8_t hdr[4];
    if (EchoRing::header_of(data.data(), std::min(data.size(), EchoRing::AIR_MAX), &at, &tail, hdr)) {
      // The key check byte names the key when it fits exactly one stored key.
      int kvno = -1, found = 0;
      for (const auto &slot : this->key_ring_)
        if (slot.key[3] == hdr[2]) {
          kvno = slot.kvno;
          found++;
        }
      if (found == 1)
        meta.kvno = static_cast<int16_t>(kvno);
    }
  }
  this->echo_->note_sent(data.data(), data.size(), now, meta, this->echo_listen_gen_);
}

void FastconController::echo_scan_(const esp32_ble::BLEScanResult &scan_result) {
  if (this->echo_own_known_ && std::equal(this->echo_own_addr_.begin(), this->echo_own_addr_.end(), scan_result.bda))
    return;  // our own advert
  const uint8_t *adv = scan_result.ble_adv;
  const size_t total = scan_result.adv_data_len + scan_result.scan_rsp_len;
  const uint32_t now = millis();
  for (size_t i = 0; i + 1 < total;) {
    const uint8_t len = adv[i];
    if (len == 0 || i + 1 + len > total)
      break;
    if (adv[i + 1] == ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE && len >= 3 && adv[i + 2] == (MANUFACTURER_DATA_ID & 0xff) &&
        adv[i + 3] == (MANUFACTURER_DATA_ID >> 8)) {
      EchoHit hit;
      const bool matched = this->echo_->match(adv + i + 4, len - 3, scan_result.bda, scan_result.rssi, now, &hit);
      if (matched && !hit.first) {
        // A later copy (same address and header variant): its RSSI and timing still tell relays sharing one
        // address apart. DEBUG only; the summary keeps the RSSI range.
        ESP_LOGD(TAG, "ECHO copy src=%04x rssi=%d dt_ms=%u seq=%u", (unsigned) hit.src, (int) hit.rssi,
                 (unsigned) hit.dt_ms, (unsigned) hit.seq);
      } else if (matched) {
        char light[8], kvno[8], kind[8], match[16];
        echo_num_(light, sizeof(light), hit.meta.light);
        echo_num_(kvno, sizeof(kvno), hit.meta.kvno);
        echo_num_(kind, sizeof(kind), hit.meta.kind);
        if (hit.diff_mask == 0) {
          snprintf(match, sizeof(match), "exact");
        } else {
          size_t n = snprintf(match, sizeof(match), "hdr");
          bool comma = false;
          for (int b = 0; b < 4; b++)
            if (hit.diff_mask & (1u << b)) {
              n += snprintf(match + n, sizeof(match) - n, comma ? ",%d" : "%d", b);
              comma = true;
            }
        }
        if (hit.diff_mask == 0)
          ESP_LOGI(TAG, "ECHO src=%04x rssi=%d dt_ms=%u light=%s kvno=%s kind=%s fwd=%u seq=%u match=%s",
                   (unsigned) hit.src, (int) hit.rssi, (unsigned) hit.dt_ms, light, kvno, kind, (unsigned) hit.fwd,
                   (unsigned) hit.seq, match);
        else
          ESP_LOGI(TAG, "ECHO src=%04x rssi=%d dt_ms=%u light=%s kvno=%s kind=%s fwd=%u seq=%u match=%s hfwd=%u hseq=%u",
                   (unsigned) hit.src, (int) hit.rssi, (unsigned) hit.dt_ms, light, kvno, kind, (unsigned) hit.fwd,
                   (unsigned) hit.seq, match, (unsigned) hit.heard_fwd, (unsigned) hit.heard_seq);
      }
    }
    i += len + 1;
  }
}

void FastconController::echo_loop_(uint32_t now) {
  // A listen ended: frames sent during it were not listened for over their whole lifetime.
  if (this->echo_was_listening_ && !this->pairing_)
    this->echo_listen_gen_++;
  this->echo_was_listening_ = this->pairing_;
  std::vector<EchoSummary> done;
  this->echo_->expire(now, done);
  for (const auto &s : done) {
    char light[8], kvno[8], kind[8], rssi[24];
    echo_num_(light, sizeof(light), s.meta.light);
    echo_num_(kvno, sizeof(kvno), s.meta.kvno);
    echo_num_(kind, sizeof(kind), s.meta.kind);
    if (s.copies > 0)
      snprintf(rssi, sizeof(rssi), " rssi=%d..%d", (int) s.rssi_min, (int) s.rssi_max);
    else
      rssi[0] = 0;
    ESP_LOGI(TAG, "ECHO-SUM light=%s kvno=%s kind=%s fwd=%u seq=%u copies=%u sources=%u%s%s", light, kvno, kind,
             (unsigned) s.fwd, (unsigned) s.seq, (unsigned) s.copies, (unsigned) s.sources, rssi,
             s.listen_gen != this->echo_listen_gen_ ? " listen_ended=1" : "");
  }
  // A probe frame that never went on air (cleared queue) is not kept around.
  if (this->echo_pending_.size() > ECHO_PENDING_MAX)
    this->echo_pending_.erase(this->echo_pending_.begin(),
                              this->echo_pending_.begin() + (this->echo_pending_.size() - ECHO_PENDING_MAX));
}

void FastconController::echo_probe(const std::vector<int32_t> &light_ids, int32_t kvno, bool forward,
                                   int32_t listen_seconds) {
  if (this->no_key_("echo_probe"))
    return;
  if (!this->echo_watch_) {
    ESP_LOGW(TAG, "echo_probe refused: echo_watch is off");
    return;
  }
  const KeySlot *slot = (kvno >= 1 && kvno <= 255) ? this->key_slot_(static_cast<uint8_t>(kvno)) : nullptr;
  std::vector<uint8_t> ids;
  for (int32_t id : light_ids) {
    if (id < 1 || id > 255) {
      ESP_LOGW(TAG, "echo_probe refused: light IDs 1..255");
      return;
    }
    if (std::find(ids.begin(), ids.end(), static_cast<uint8_t>(id)) == ids.end())
      ids.push_back(static_cast<uint8_t>(id));
  }
  if (!slot || ids.empty() || ids.size() > ECHO_PROBE_IDS_MAX || listen_seconds < 1 || listen_seconds > 30) {
    ESP_LOGW(TAG, "echo_probe refused: needs 1..%u light IDs, a stored key number and listen_seconds 1..30",
             (unsigned) ECHO_PROBE_IDS_MAX);
    return;
  }
  {
    SendKeyScope scope(this, &slot->key);
    for (uint8_t id : ids) {
      // The status query query_state_send_ builds for one light with kind 0
      // (00 40 kind 00 base bitmap); only the forward bit is the caller's. Read-only: lamps answer with their state.
      std::vector<uint8_t> payload(18, 0);
      payload[1] = 0x40;
      payload[2] = 0;
      payload[4] = id;
      payload[5] = 0x01;
      this->note_query_(id, static_cast<uint8_t>(kvno));
      const auto frame = this->diag_long_frame_(this->new_body_(5, payload, 0, forward));
      this->note_query_frame_(frame, {id});  // the quiet window after it, as for any query
      EchoMeta meta;
      meta.light = id;
      meta.kvno = static_cast<int16_t>(kvno);
      meta.kind = 0;
      this->echo_pending_.push_back({frame, meta});
      ESP_LOGI(TAG, "ECHO-PROBE light=%u kvno=%d fwd=%u seq=%u", (unsigned) id, (int) kvno, (unsigned) forward,
               (unsigned) this->last_seq_);
      this->queueCommand(TARGET_QUERY, frame);
    }
  }
  this->listen_for_replies_(listen_seconds);
}

}  // namespace fastcon
}  // namespace esphome
