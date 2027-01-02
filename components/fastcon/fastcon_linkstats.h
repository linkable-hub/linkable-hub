// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Per-light link statistics, kept in RAM only (lost at reboot): how often a light answers a status query, how fast,
// how loud its replies are and from which Bluetooth addresses they arrive. A measurement tool, it changes nothing
// that is sent. Pure (no ESPHome or BLE headers) so it can be host-tested; the controller feeds it from the main loop
// only (the frame going on air in loop(), replies from esp32_ble's event dispatch, which also runs in the main loop).
#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <string>
#include <vector>
#include "fastcon_blocks.h"

namespace esphome {
namespace fastcon {

// 16-bit FNV-1a of a 6-byte Bluetooth address: names a source in logs without revealing it (48 bits do not fit back
// into 16). Collisions are possible and harmless (logs only).
inline uint16_t addr_hash16(const uint8_t *addr) {
  uint32_t h = 2166136261u;
  for (int i = 0; i < 6; i++)
    h = (h ^ addr[i]) * 16777619u;
  return static_cast<uint16_t>((h >> 16) ^ (h & 0xFFFF));
}

class LinkStatsTable {
 public:
  static constexpr size_t LIGHTS_MAX = 64;      // lights tracked; the least recently touched one is dropped first
  static constexpr size_t SOURCES_MAX = 4;      // distinct source addresses kept per light
  static constexpr size_t WINDOW = 16;          // answer rate over the last WINDOW queries
  static constexpr uint32_t ANSWER_MS = 5000;   // a query not answered within this long counts as unanswered
  static constexpr uint8_t ATTEMPT_BINS = 4;    // attempts-to-first-answer histogram: 1, 2, 3, 4 or more
  static constexpr size_t RECENT_MAX = 4;       // reply sequence numbers remembered per light (duplicate check)
  static constexpr uint32_t REPEAT_MS = 3000;   // a copy with a remembered seq is a repeat within this long of the last

  struct Mode {  // queries sent with one forward flag (0 = direct, 1 = relayed)
    uint32_t queries{0};
    uint32_t answered{0};
    // Delivery effort: for each query whose sends (first send, then retries) got an answer, the attempt the first
    // answer followed (1 = the first send, 2 = the first retry, ...). Counted under the answering attempt's flag.
    uint32_t att_count{0}, att_sum{0};
    uint8_t att_min{0}, att_max{0};
    std::array<uint32_t, ATTEMPT_BINS> att_hist{};
  };
  struct Entry {
    uint16_t light{0};
    uint32_t touched{0};  // LRU serial (not a time: never wraps in practice, never compares across a millis() wrap)
    // Replies heard: every decoded reply advert for this light (a lamp repeats one reply ~17 times).
    uint32_t replies{0};
    uint32_t last_heard{0};  // millis() of the last reply (valid when replies > 0)
    uint8_t key{0};          // number of the key that reply came under, 0 = not known (no checksum)
    // The last RECENT_MAX distinct replies (header sequence numbers) and their copies: a lamp sends one reply ~17
    // times with one sequence number, and relayed copies of an earlier reply can arrive after a newer reply's burst.
    struct Recent {
      bool used{false};
      uint8_t seq{0};
      uint32_t last_at{0};  // millis() of its last copy
      uint32_t copies{0};
    };
    std::array<Recent, RECENT_MAX> recent{};
    // Copies heard per distinct reply: finished bursts (a remembered reply is finished once its slot is reused).
    uint32_t bursts{0}, copies_sum{0}, copies_max{0};
    uint32_t rssi_count{0};  // replies that carried an RSSI
    int32_t rssi_sum{0};
    int8_t rssi_min{0}, rssi_max{0};
    std::array<std::array<uint8_t, 6>, SOURCES_MAX> sources{};
    uint8_t source_count{0};
    bool sources_more{false};  // a further distinct address was heard after SOURCES_MAX were stored
    Mode mode[2];              // [0] direct (forward=0), [1] relayed (forward=1)
    uint32_t lat_count{0}, lat_sum{0}, lat_min{0}, lat_max{0};  // on air -> first reply, answered queries only
    uint32_t window_bits{0};  // bit i: the i-th most recent finished query was answered
    uint8_t window_n{0};      // finished queries in the window (<= WINDOW)
    bool open{false};         // a query is on air and not answered yet
    bool open_forward{true};
    uint16_t open_kinds{0};  // reply kinds that answer it (bit k = kind k)
    uint32_t open_at{0};
    uint8_t open_attempt{1};  // which send of its query the last one aired is (1 = first send, 2 = first retry, ...)
    bool first_answered{false};  // the current query (its first send and retries) has had its first answer

    // Copies per reply, including the remembered replies (still collecting copies).
    uint32_t copy_bursts() const {
      uint32_t n = bursts;
      for (const auto &r : recent)
        n += r.used ? 1 : 0;
      return n;
    }
    uint32_t copy_total() const {
      uint32_t n = copies_sum;
      for (const auto &r : recent)
        n += r.used ? r.copies : 0;
      return n;
    }
    uint32_t copy_max() const {
      uint32_t n = copies_max;
      for (const auto &r : recent)
        if (r.used)
          n = std::max(n, r.copies);
      return n;
    }

    uint32_t queries() const { return mode[0].queries + mode[1].queries; }
    uint32_t answered() const { return mode[0].answered + mode[1].answered; }
    // Answer rate in percent over the last window_n finished queries; -1 when none finished yet.
    int32_t rate_pct() const {
      if (window_n == 0)
        return -1;
      uint32_t hits = 0;
      for (uint8_t i = 0; i < window_n; i++)
        hits += (window_bits >> i) & 1u;
      return static_cast<int32_t>((hits * 100 + window_n / 2) / window_n);
    }
  };

  // A query for `light` went on air now (its first copy) with this forward flag. `kinds`: reply kinds that answer it.
  // `attempt`: 1 for a query's first send, n + 1 for its n-th retry. A query still open for that light is closed as
  // unanswered first. Retries of one query keep its forward flag and have rising attempt numbers, so another flag or
  // an attempt no higher than the light's last one starts a new query for the attempts count; a retry that re-asks a light which already answered an earlier send
  // of the same query (an "all lamps" retry) counts as a query but adds no attempt. (Two queries for one light whose
  // retries interleave are not told apart.)
  void query_aired(uint16_t light, bool forward, uint16_t kinds, uint32_t now, uint8_t attempt = 1) {
    Entry *const entry = this->get_(light);
    if (entry == nullptr)
      return;
    Entry &e = *entry;
    this->close_(e, false, 0);
    const uint8_t a = attempt == 0 ? 1 : attempt;
    // Not a later send of the last query (retries keep the flag and count up): a new query, whose first send may not
    // have counted (sent while nothing listened).
    if (a <= e.open_attempt || forward != e.open_forward)
      e.first_answered = false;
    e.mode[forward ? 1 : 0].queries++;
    e.open = true;
    e.open_forward = forward;
    e.open_kinds = kinds;
    e.open_at = now;
    e.open_attempt = a;
  }

  // A reply of `kind` from `light` was decoded. rssi/addr are null when the advert's details are not known.
  // `seq`: the reply's header sequence number (-1 = not known). A lamp repeats one reply about 17 times with the same
  // sequence number, and other lamps relay copies, so a copy whose seq is one of the light's last RECENT_MAX replies
  // and that arrives within REPEAT_MS of that reply's previous copy is a repeat: it counts as a reply heard but never
  // answers a query (a late copy of an earlier answer must not close the next query). The same seq heard later is a
  // new reply (sequence numbers wrap at 256). `key`: the number of the key its checksum matched, 0 = no checksum.
  void reply_heard(uint16_t light, uint8_t kind, uint32_t now, const int8_t *rssi, const uint8_t *addr,
                   int16_t seq = -1, uint8_t key = 0) {
    Entry *const entry = this->get_(light);
    if (entry == nullptr)
      return;
    Entry &e = *entry;
    this->expire_(e, now);
    const bool repeat = this->note_copy_(e, seq, now);
    e.replies++;
    e.last_heard = now;
    e.key = key;  // goes with last_heard: an older reply's key is not the last one's
    if (rssi != nullptr) {
      if (e.rssi_count == 0 || *rssi < e.rssi_min)
        e.rssi_min = *rssi;
      if (e.rssi_count == 0 || *rssi > e.rssi_max)
        e.rssi_max = *rssi;
      e.rssi_count++;
      e.rssi_sum += *rssi;
    }
    if (addr != nullptr) {
      bool seen = false;
      for (uint8_t i = 0; i < e.source_count; i++)
        seen |= std::equal(addr, addr + 6, e.sources[i].begin());
      if (!seen) {
        if (e.source_count < SOURCES_MAX)
          std::copy(addr, addr + 6, e.sources[e.source_count++].begin());
        else
          e.sources_more = true;
      }
    }
    if (e.open && !repeat && kind < 16 && ((e.open_kinds >> kind) & 1u))
      this->close_(e, true, now - e.open_at);
  }

  // Closes queries that have waited longer than ANSWER_MS (counted as unanswered). Call from the loop.
  void expire(uint32_t now) {
    for (auto &e : this->entries_)
      this->expire_(e, now);
  }

  // The bridge stops listening: a query that went on air less than `heard_for` ago got no time to be answered, so it is
  // taken out of the counts again.
  void stop_listening(uint32_t heard_for, uint32_t now) {
    for (auto &e : this->entries_)
      if (e.open && now - e.open_at < heard_for) {
        e.open = false;
        e.mode[e.open_forward ? 1 : 0].queries--;
      }
  }

  // This key was forgotten, or the number now stands for another one.
  void key_gone(uint8_t key) {
    for (auto &e : this->entries_)
      if (e.key == key)
        e.key = 0;
  }

  void reset() { this->entries_.clear(); }
  // Memory for this many lights, taken while there is plenty. More lights take more as they come, in small blocks.
  void reserve(size_t lights) { this->entries_.reserve(std::min(lights, LIGHTS_MAX)); }
  const Entry *find(uint16_t light) const {
    for (const auto &e : this->entries_)
      if (e.light == light)
        return &e;
    return nullptr;
  }
  // Every tracked light, by light ID.
  std::vector<const Entry *> sorted() const {
    std::vector<const Entry *> out;
    for (const auto &e : this->entries_)
      out.push_back(&e);
    std::sort(out.begin(), out.end(), [](const Entry *a, const Entry *b) { return a->light < b->light; });
    return out;
  }
  size_t size() const { return this->entries_.size(); }
  size_t capacity() const { return this->entries_.capacity(); }

 protected:
  // The light's record; in a full table, or without memory for another one, the least recently touched makes room. nullptr:
  // there is no record at all.
  Entry *get_(uint16_t light) {
    const uint32_t serial = ++this->serial_;
    for (auto &e : this->entries_)
      if (e.light == light) {
        e.touched = serial;
        return &e;
      }
    Entry *entry = this->entries_.add();
    if (entry == nullptr) {
      if (this->entries_.size() == 0)
        return nullptr;
      auto oldest = std::min_element(this->entries_.begin(), this->entries_.end(),
                                     [](const Entry &a, const Entry &b) { return a.touched < b.touched; });
      entry = &*oldest;
      *entry = Entry{};
    }
    entry->light = light;
    entry->touched = serial;
    return entry;
  }
  static void finish_burst_(Entry &e, uint32_t copies) {
    e.bursts++;
    e.copies_sum += copies;
    e.copies_max = std::max(e.copies_max, copies);
  }
  // Records one copy of reply `seq`; true when it repeats a remembered reply.
  static bool note_copy_(Entry &e, int16_t seq, uint32_t now) {
    if (seq < 0) {  // sequence number not known: a reply of its own, never a repeat
      finish_burst_(e, 1);
      return false;
    }
    Entry::Recent *slot = nullptr;
    for (auto &r : e.recent)
      if (r.used && r.seq == static_cast<uint8_t>(seq)) {
        if (now - r.last_at <= REPEAT_MS) {
          r.last_at = now;
          r.copies++;
          return true;
        }
        slot = &r;  // the same seq, but too late: a new reply reusing that number
        break;
      }
    if (slot == nullptr)
      for (auto &r : e.recent)
        if (!r.used) {
          slot = &r;
          break;
        }
    if (slot == nullptr)  // all remembered: replace the one heard longest ago
      slot = &*std::max_element(e.recent.begin(), e.recent.end(), [now](const Entry::Recent &a,
                                                                       const Entry::Recent &b) {
        return now - a.last_at < now - b.last_at;
      });
    if (slot->used)
      finish_burst_(e, slot->copies);
    slot->used = true;
    slot->seq = static_cast<uint8_t>(seq);
    slot->last_at = now;
    slot->copies = 1;
    return false;
  }
  void expire_(Entry &e, uint32_t now) {
    if (e.open && now - e.open_at > ANSWER_MS)
      this->close_(e, false, 0);
  }
  static void close_(Entry &e, bool answered, uint32_t latency) {
    if (!e.open)
      return;
    e.open = false;
    e.window_bits = ((e.window_bits << 1) | (answered ? 1u : 0u)) & ((1u << WINDOW) - 1u);
    if (e.window_n < WINDOW)
      e.window_n++;
    if (!answered)
      return;
    Mode &m = e.mode[e.open_forward ? 1 : 0];
    m.answered++;
    if (!e.first_answered) {
      e.first_answered = true;
      const uint8_t a = e.open_attempt;
      if (m.att_count == 0 || a < m.att_min)
        m.att_min = a;
      if (m.att_count == 0 || a > m.att_max)
        m.att_max = a;
      m.att_count++;
      m.att_sum += a;
      m.att_hist[std::min<uint8_t>(a, ATTEMPT_BINS) - 1]++;
    }
    if (e.lat_count == 0 || latency < e.lat_min)
      e.lat_min = latency;
    if (e.lat_count == 0 || latency > e.lat_max)
      e.lat_max = latency;
    e.lat_count++;
    e.lat_sum += latency;
  }

  Blocks<Entry, 4, LIGHTS_MAX> entries_;  // 896 bytes each
  uint32_t serial_{0};
};

}  // namespace fastcon
}  // namespace esphome
