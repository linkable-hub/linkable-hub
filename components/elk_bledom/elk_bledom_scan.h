// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// MELK scan table: pure helpers (no ESPHome or ESP-IDF types), tested on the host (tests/elk_bledom/scan_table_test.cpp).
// The controller (elk_bledom.cpp) feeds it the adverts of a passive scan and reports one line and one event per lamp.
//
// Which adverts count as a MELK lamp (docs/protocols/elk_bledom.md, "MELK scan"):
// - a local name (AD type 0x09 complete or 0x08 shortened) that starts with "MELK", e.g. "MELK-OA21   2A";
// - an address already in the table (a lamp whose name was heard in another advert);
// - an address in the MELK block BE:28:4A (match "oui"): the scan is passive, so a name the lamp sends only in its
//   scan response is never heard. MELK lamps carry no service UUID in their adverts, so there is no UUID match.
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>

namespace esphome {
namespace elk_bledom {

static const size_t ELK_BLEDOM_SCAN_MAX_LAMPS = 16;  // further lamps are counted in dropped(), never stored
static const size_t ELK_BLEDOM_SCAN_NAME_MAX = 20;   // stored name length (longer names are cut)
static const int32_t ELK_BLEDOM_SCAN_MIN_S = 1;
static const int32_t ELK_BLEDOM_SCAN_MAX_S = 30;
static const uint8_t MELK_OUI[3] = {0xBE, 0x28, 0x4A};

enum class ElkBledomMatch : uint8_t { NONE = 0, NAME = 1, OUI = 2 };

inline const char *elk_bledom_match_str(ElkBledomMatch m) {
  return m == ElkBledomMatch::NAME ? "name" : (m == ElkBledomMatch::OUI ? "oui" : "none");
}

// The local name in advert data `adv` (advert and scan response back to back, `len` bytes), copied to `out` as
// printable ASCII (anything else becomes '?'), cut to out_size - 1. A complete name (0x09) wins over a shortened one
// (0x08). Returns the copied length; 0 (and out = "") when there is none. Malformed AD structures end the walk.
inline size_t elk_bledom_adv_name(const uint8_t *adv, size_t len, char *out, size_t out_size) {
  if (out_size == 0) return 0;
  out[0] = '\0';
  const uint8_t *best = nullptr;
  size_t best_len = 0;
  bool best_complete = false;
  for (size_t i = 0; i + 1 < len;) {
    const uint8_t l = adv[i];
    if (l == 0 || i + 1 + l > len) break;
    const uint8_t type = adv[i + 1];
    if ((type == 0x09 || type == 0x08) && l > 1 && !(best_complete && type == 0x08)) {
      best = adv + i + 2;
      best_len = l - 1;
      best_complete = type == 0x09;
    }
    i += 1 + l;
  }
  if (best == nullptr) return 0;
  size_t n = best_len < out_size - 1 ? best_len : out_size - 1;
  for (size_t k = 0; k < n; k++) out[k] = (best[k] >= 0x20 && best[k] < 0x7F) ? (char) best[k] : '?';
  out[n] = '\0';
  return n;
}

inline bool elk_bledom_name_is_melk(const char *name) { return strncmp(name, "MELK", 4) == 0; }
inline bool elk_bledom_addr_in_oui(const uint8_t a[6]) { return memcmp(a, MELK_OUI, 3) == 0; }

struct ElkBledomSeen {
  uint8_t addr[6]{};
  char name[ELK_BLEDOM_SCAN_NAME_MAX + 1]{};
  int8_t rssi_min{0}, rssi_max{0};
  int32_t rssi_sum{0};
  uint32_t count{0};
  ElkBledomMatch match{ElkBledomMatch::NONE};

  float rssi_avg() const { return count ? (float) rssi_sum / (float) count : 0.0f; }
  std::string address() const {
    char b[18];
    snprintf(b, sizeof(b), "%02X:%02X:%02X:%02X:%02X:%02X", addr[0], addr[1], addr[2], addr[3], addr[4], addr[5]);
    return b;
  }
  std::string name_str() const { return name; }
  std::string rssi_avg_str() const {  // one decimal, e.g. "-67.4"
    char b[12];
    snprintf(b, sizeof(b), "%.1f", (double) this->rssi_avg());
    return b;
  }
  std::string match_str() const { return elk_bledom_match_str(match); }
};

enum class ElkBledomScanAdd { NOT_MELK, NEW, UPDATED, FULL };

class ElkBledomScanTable {
 public:
  void clear() {
    this->n_ = 0;
    this->adverts_ = this->others_ = this->dropped_ = 0;
  }
  // One advert. Non-MELK adverts are only counted (others()). A new lamp when the table is full is not stored
  // (dropped()).
  ElkBledomScanAdd add(const uint8_t addr[6], int8_t rssi, const uint8_t *adv, size_t adv_len) {
    char name[ELK_BLEDOM_SCAN_NAME_MAX + 1];
    elk_bledom_adv_name(adv, adv_len, name, sizeof(name));
    ElkBledomSeen *s = this->find_(addr);
    ElkBledomMatch m = elk_bledom_name_is_melk(name) ? ElkBledomMatch::NAME
                                          : (elk_bledom_addr_in_oui(addr) ? ElkBledomMatch::OUI : ElkBledomMatch::NONE);
    if (s == nullptr && m == ElkBledomMatch::NONE) {
      if (this->others_ < UINT32_MAX) this->others_++;
      return ElkBledomScanAdd::NOT_MELK;
    }
    if (s == nullptr) {
      if (this->n_ >= ELK_BLEDOM_SCAN_MAX_LAMPS) {
        if (this->dropped_ < UINT32_MAX) this->dropped_++;
        return ElkBledomScanAdd::FULL;
      }
      s = &this->seen_[this->n_++];
      *s = ElkBledomSeen{};
      memcpy(s->addr, addr, 6);
      s->rssi_min = s->rssi_max = rssi;
      s->match = m;
      this->note_(*s, rssi, name, m);
      return ElkBledomScanAdd::NEW;
    }
    this->note_(*s, rssi, name, m);
    return ElkBledomScanAdd::UPDATED;
  }
  size_t size() const { return this->n_; }
  const ElkBledomSeen &at(size_t i) const { return this->seen_[i]; }
  uint32_t adverts() const { return this->adverts_; }  // adverts counted for stored lamps
  uint32_t others() const { return this->others_; }    // adverts from anything else (shows the scan ran)
  uint32_t dropped() const { return this->dropped_; }  // adverts from MELK lamps beyond ELK_BLEDOM_SCAN_MAX_LAMPS

 protected:
  ElkBledomSeen *find_(const uint8_t addr[6]) {
    for (size_t i = 0; i < this->n_; i++)
      if (memcmp(this->seen_[i].addr, addr, 6) == 0) return &this->seen_[i];
    return nullptr;
  }
  void note_(ElkBledomSeen &s, int8_t rssi, const char *name, ElkBledomMatch m) {
    if (s.count == UINT32_MAX) return;  // saturated: keep the statistics as they are
    s.count++;
    s.rssi_sum += rssi;
    if (rssi < s.rssi_min) s.rssi_min = rssi;
    if (rssi > s.rssi_max) s.rssi_max = rssi;
    if (m == ElkBledomMatch::NAME) {
      s.match = ElkBledomMatch::NAME;  // a lamp first matched by address keeps the name once one is heard
      memcpy(s.name, name, sizeof(s.name));
    }
    if (this->adverts_ < UINT32_MAX) this->adverts_++;
  }

  std::array<ElkBledomSeen, ELK_BLEDOM_SCAN_MAX_LAMPS> seen_{};
  size_t n_{0};
  uint32_t adverts_{0}, others_{0}, dropped_{0};
};

// The end of a scan (or why none ran), for the log and the on_scan_done trigger.
struct ElkBledomScanSummary {
  std::string status;  // "done", "refused", "failed"
  std::string reason;  // empty when done
  int32_t seconds{0};
  uint32_t lamps{0}, adverts{0}, others{0}, dropped{0};
};

}  // namespace elk_bledom
}  // namespace esphome
