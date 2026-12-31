// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Host test for the MELK scan table (components/elk_bledom/elk_bledom_scan.h): which adverts count as a MELK lamp, the name
// parser, RSSI min/avg/max and counts, the table bound and the event field strings. Made-up addresses only.
#include <cstdio>
#include <string>
#include <vector>
#include "elk_bledom_scan.h"

using namespace esphome::elk_bledom;

static int fails = 0;
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)

// Advert data: flags, then an optional name of AD type `type`.
static std::vector<uint8_t> adv_named(const std::string &name, uint8_t type = 0x09) {
  std::vector<uint8_t> a = {0x02, 0x01, 0x06};
  if (!name.empty()) {
    a.push_back((uint8_t) (name.size() + 1));
    a.push_back(type);
    a.insert(a.end(), name.begin(), name.end());
  }
  return a;
}

int main() {
  const uint8_t L1[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x01};  // MELK block
  const uint8_t L2[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x02};
  const uint8_t X1[6] = {0x11, 0x22, 0x33, 0x00, 0x00, 0x01};  // not MELK
  const uint8_t X2[6] = {0xBE, 0x28, 0x4B, 0x00, 0x00, 0x01};  // one bit off the MELK block

  // 1. name parser
  {
    char n[21];
    auto a = adv_named("MELK-OA21   2A");
    CHECK(elk_bledom_adv_name(a.data(), a.size(), n, sizeof(n)) == 14 && std::string(n) == "MELK-OA21   2A");
    auto s = adv_named("MELK-OA", 0x08);
    CHECK(elk_bledom_adv_name(s.data(), s.size(), n, sizeof(n)) == 7 && std::string(n) == "MELK-OA");
    // complete beats shortened, either order
    auto both = adv_named("MELK-OA", 0x08);
    auto c = adv_named("MELK-OA21 31");
    both.insert(both.end(), c.begin() + 3, c.end());
    CHECK(elk_bledom_adv_name(both.data(), both.size(), n, sizeof(n)) == 12 && std::string(n) == "MELK-OA21 31");
    auto both2 = adv_named("MELK-OA21 31");
    auto sh = adv_named("ZZ", 0x08);
    both2.insert(both2.end(), sh.begin() + 3, sh.end());
    CHECK(elk_bledom_adv_name(both2.data(), both2.size(), n, sizeof(n)) == 12 && std::string(n) == "MELK-OA21 31");
    // cut to the buffer, non-printable bytes replaced
    auto lng = adv_named("MELK-ABCDEFGHIJKLMNOPQRSTUVWXYZ");
    CHECK(elk_bledom_adv_name(lng.data(), lng.size(), n, sizeof(n)) == 20 && std::string(n) == "MELK-ABCDEFGHIJKLMNO");
    std::string bad = "MELK\x01\xff";
    auto b = adv_named(bad);
    CHECK(elk_bledom_adv_name(b.data(), b.size(), n, sizeof(n)) == 6 && std::string(n) == "MELK??");
    // no name, a malformed length, a zero length: no read past the data
    auto none = adv_named("");
    CHECK(elk_bledom_adv_name(none.data(), none.size(), n, sizeof(n)) == 0 && n[0] == 0);
    std::vector<uint8_t> over = {0x02, 0x01, 0x06, 0x10, 0x09, 'M', 'E', 'L', 'K'};
    CHECK(elk_bledom_adv_name(over.data(), over.size(), n, sizeof(n)) == 0);
    std::vector<uint8_t> zero = {0x00, 0x09, 'M', 'E', 'L', 'K'};
    CHECK(elk_bledom_adv_name(zero.data(), zero.size(), n, sizeof(n)) == 0);
    // a name split between advert and scan response is read from the joined data
    std::vector<uint8_t> j = {0x02, 0x01, 0x06, 0x05, 0x09, 'M', 'E', 'L', 'K'};
    CHECK(elk_bledom_adv_name(j.data(), j.size(), n, sizeof(n)) == 4 && std::string(n) == "MELK");
    CHECK(elk_bledom_name_is_melk("MELK-OA21") && elk_bledom_name_is_melk("MELK") && !elk_bledom_name_is_melk("MEL") &&
          !elk_bledom_name_is_melk("melk-oa21") && !elk_bledom_name_is_melk("ELK-BLEDOM") && !elk_bledom_name_is_melk(""));
  }

  // 2. filtering: name, address in the MELK block, an address already in the table; everything else is "others"
  {
    ElkBledomScanTable t;
    auto named = adv_named("MELK-OA21 01");
    auto other = adv_named("Some Speaker");
    auto none = adv_named("");
    CHECK(t.add(X1, -50, other.data(), other.size()) == ElkBledomScanAdd::NOT_MELK);
    CHECK(t.add(X2, -50, none.data(), none.size()) == ElkBledomScanAdd::NOT_MELK);
    CHECK(t.add(X1, -50, named.data(), named.size()) == ElkBledomScanAdd::NEW);  // a MELK name on another address
    CHECK(t.at(0).match == ElkBledomMatch::NAME && t.at(0).name_str() == "MELK-OA21 01");
    CHECK(t.add(L1, -60, none.data(), none.size()) == ElkBledomScanAdd::NEW);    // no name, MELK block
    CHECK(t.at(1).match == ElkBledomMatch::OUI && t.at(1).name_str().empty());
    CHECK(t.add(X1, -52, other.data(), other.size()) == ElkBledomScanAdd::UPDATED);  // known address, no MELK name
    CHECK(t.at(0).name_str() == "MELK-OA21 01" && t.at(0).match == ElkBledomMatch::NAME);  // the name is kept
    auto l1named = adv_named("MELK-OA21 01");
    CHECK(t.add(L1, -61, l1named.data(), l1named.size()) == ElkBledomScanAdd::UPDATED);
    CHECK(t.at(1).match == ElkBledomMatch::NAME && t.at(1).name_str() == "MELK-OA21 01");  // upgraded once heard
    CHECK(t.size() == 2 && t.others() == 2 && t.adverts() == 4 && t.dropped() == 0);
    t.clear();
    CHECK(t.size() == 0 && t.others() == 0 && t.adverts() == 0 && t.dropped() == 0);
  }

  // 3. RSSI min/avg/max and count
  {
    ElkBledomScanTable t;
    auto a = adv_named("MELK-OA21 02");
    const int8_t r[] = {-70, -60, -80, -65, -66};
    for (int8_t x : r) t.add(L2, x, a.data(), a.size());
    const ElkBledomSeen &s = t.at(0);
    CHECK(s.count == 5 && s.rssi_min == -80 && s.rssi_max == -60 && s.rssi_sum == -341);
    CHECK(s.rssi_avg() > -68.21f && s.rssi_avg() < -68.19f);
    CHECK(s.rssi_avg_str() == "-68.2");
    // one sample: min = avg = max, and the first sample is not counted twice
    ElkBledomScanTable u;
    u.add(L1, -90, a.data(), a.size());
    CHECK(u.at(0).count == 1 && u.at(0).rssi_min == -90 && u.at(0).rssi_max == -90 && u.at(0).rssi_avg_str() == "-90.0");
    // the first sample can be the max or the min
    ElkBledomScanTable v;
    v.add(L1, -40, a.data(), a.size());
    v.add(L1, -45, a.data(), a.size());
    CHECK(v.at(0).rssi_max == -40 && v.at(0).rssi_min == -45);
    ElkBledomScanTable w;
    w.add(L1, -45, a.data(), a.size());
    w.add(L1, -40, a.data(), a.size());
    CHECK(w.at(0).rssi_max == -40 && w.at(0).rssi_min == -45);
    // extremes
    ElkBledomScanTable e;
    e.add(L1, -128, a.data(), a.size());
    e.add(L1, 127, a.data(), a.size());
    CHECK(e.at(0).rssi_min == -128 && e.at(0).rssi_max == 127 && e.at(0).rssi_avg_str() == "-0.5");
    // a saturated count keeps the statistics unchanged
    ElkBledomScanTable sat;
    sat.add(L1, -50, a.data(), a.size());
    const_cast<ElkBledomSeen &>(sat.at(0)).count = UINT32_MAX;
    sat.add(L1, -99, a.data(), a.size());
    CHECK(sat.at(0).count == UINT32_MAX && sat.at(0).rssi_min == -50);
  }

  // 4. bound: 16 lamps; adverts from a 17th are dropped, known lamps keep counting
  {
    ElkBledomScanTable t;
    auto a = adv_named("MELK-OA21 xx");
    for (int i = 0; i < 16; i++) {
      uint8_t m[6] = {0xBE, 0x28, 0x4A, 0x00, 0x01, (uint8_t) i};
      CHECK(t.add(m, -70, a.data(), a.size()) == ElkBledomScanAdd::NEW);
    }
    uint8_t m17[6] = {0xBE, 0x28, 0x4A, 0x00, 0x01, 0x10};
    CHECK(t.add(m17, -70, a.data(), a.size()) == ElkBledomScanAdd::FULL);
    CHECK(t.add(m17, -70, a.data(), a.size()) == ElkBledomScanAdd::FULL);
    uint8_t m0[6] = {0xBE, 0x28, 0x4A, 0x00, 0x01, 0x00};
    CHECK(t.add(m0, -60, a.data(), a.size()) == ElkBledomScanAdd::UPDATED);
    CHECK(t.size() == ELK_BLEDOM_SCAN_MAX_LAMPS && t.size() == 16 && t.dropped() == 2 && t.adverts() == 17);
    auto o = adv_named("Other");
    CHECK(t.add(X1, -60, o.data(), o.size()) == ElkBledomScanAdd::NOT_MELK && t.dropped() == 2 && t.others() == 1);
  }

  // 5. event field strings
  {
    ElkBledomScanTable t;
    auto a = adv_named("MELK-OA21 31");
    const uint8_t m[6] = {0xBE, 0x28, 0x4A, 0x0A, 0xB0, 0x0C};
    t.add(m, -71, a.data(), a.size());
    t.add(m, -72, a.data(), a.size());
    const ElkBledomSeen &s = t.at(0);
    CHECK(s.address() == "BE:28:4A:0A:B0:0C");
    CHECK(s.name_str() == "MELK-OA21 31");
    CHECK(s.rssi_avg_str() == "-71.5");
    CHECK(s.match_str() == "name");
    CHECK(std::string(elk_bledom_match_str(ElkBledomMatch::OUI)) == "oui" && std::string(elk_bledom_match_str(ElkBledomMatch::NONE)) == "none");
  }

  printf(fails ? "FAILED %d\n" : "scan table: all ok\n", fails);
  return fails;
}
