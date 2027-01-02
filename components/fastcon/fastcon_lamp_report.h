// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Lamp reports: what each lamp last said about itself, next to what it was told, for Home Assistant. A bounded table in
// RAM, and when an event is due. Pure C++ with the clock passed in (tests/fastcon/lamp_report_test.cpp); the
// controller's side is fastcon_report.cpp, the meaning of every field is in docs/protocols/fastcon.md "Lamp reports".
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <functional>
#include <string>
#include <vector>
#include "fastcon_blocks.h"
#include "fastcon_delivery.h"
#include "fastcon_state.h"

namespace esphome {
namespace fastcon {

// The state the light data of a single-lamp command asks for, in the terms a status reply can be checked against. False
// if that can't be told: the power command alone (0x80, the lamp goes back to its previous state) or another form.
inline bool want_of_light_data(const uint8_t *d, size_t len, DeliveryWant &out) {
  out = DeliveryWant{};
  if (len == 1 && d[0] == 0x00)
    return true;  // off
  if ((len != 1 && len != 6) || d[0] <= 0x80)
    return false;
  out.on = true;
  out.brightness = static_cast<uint8_t>(((d[0] & 0x7F) * 255 + 63) / 127);  // delivery_bri7_of() makes the same 7 bits of it
  if (len == 6) {
    out.check_color = (d[1] | d[2] | d[3]) != 0;
    out.white = !out.check_color;  // the brightness alone (1 byte) keeps whatever the lamp shows
    out.blue = d[1];
    out.red = d[2];
    out.green = d[3];
  }
  return true;
}

// One report, as on_lamp_report and the Home Assistant event carry it. "" = not known, or not compared.
struct LampReport {
  std::string light_id;
  std::string verdict;  // confirmed, different, no_answer, asking, unknown
  std::string on, brightness, red, green, blue, warm, cold;                        // what the lamp said
  std::string expected_on, expected_brightness, expected_red, expected_green, expected_blue;  // what it was told
  std::string expected_from;  // command, entity
  std::string signal, signal_best;  // dBm, of the answer as the bridge in heard_by heard it: maybe through another lamp
  std::string heard_by;             // this, other
  std::string questions, answers, age_s;
  std::string known;  // "false": neither an answer nor a command since the start, so its light shows an old state
  std::string key;  // number of the mesh key that answer came under; "" also if the other bridge heard it
};

class LampReports {
 public:
  enum class Verdict : uint8_t { UNKNOWN, ASKING, CONFIRMED, DIFFERENT, NO_ANSWER };
  static constexpr size_t LAMPS_MAX = 64;
  static constexpr uint32_t BURST_MS = 3000;       // a copy this soon after the last one is the same answer
  static constexpr uint32_t OPEN_MS = 6000;        // how long an answer to this bridge's own question may take
  static constexpr uint32_t OPEN_OTHER_MS = 16000; // to a question of the other bridge, which repeats it for 15 s
  static constexpr uint8_t SILENT = 3;             // unanswered in a row: an older answer no longer counts
  static constexpr uint32_t HEAR_MS = 2000;        // listened less than this after a question: no answer means nothing
  static constexpr uint32_t QUIET_MS = 1000;       // no event before the commands and the copies of an answer are over
  static constexpr uint32_t LATEST_MS = 30000;     // but not later than this
  static constexpr uint32_t LAMP_GAP_MS = 2000;    // between two events for one lamp
  static constexpr uint32_t EVENT_GAP_MS = 50;     // between any two
  static constexpr uint32_t REFRESH_MS = 300000;   // a new answer that says the same: at most this often
  static constexpr uint32_t OLD_MS = 2592000000u;  // 30 days: times older than this stay there (the clock wraps at 49.7)

  struct Burst {
    bool used{false};
    uint8_t seq{0};
    uint32_t at{0};
  };
  struct Lamp {
    uint8_t id{0};
    bool keep{false};  // in a light entity: never makes room for another lamp
    // Told.
    bool commanded{false}, want_known{false}, from_entity{false};
    DeliveryWant want;
    uint32_t command_at{0};
    // Said.
    bool heard{false};    // `got` and got_at are set
    bool current{false};  // it answered after the newest command
    FastconReportedState got;
    uint32_t got_at{0};
    uint8_t key{0};         // number of the key `got` came under, 0 = not known
    bool key_gone{false};   // that key was forgotten or replaced since
    bool signal_known{false}, by_other{false};
    int8_t signal{0}, best[2]{0, 0};  // best: by this bridge, by the other; 0 = none yet
    Burst bursts[3];
    // Asked.
    uint32_t questions{0}, answers{0};
    bool open{false}, open_other{false};
    uint32_t open_at{0}, first_at{0};  // its latest repeat, and the question itself
    bool missed{false};  // asked since the newest command, and no answer
    uint8_t streak{0};   // unanswered in a row
    // Reported.
    bool requested{false}, reported{false}, dirty{false}, news{false};
    uint32_t changed_at{0}, dirty_at{0}, reported_at{0}, used_at{0};
    Verdict r_verdict{Verdict::UNKNOWN};
    bool r_heard{false}, r_want_known{false};
    FastconReportedState r_got;
    DeliveryWant r_want;
    uint8_t r_key{0};
  };

  // Whether a lamp's answer can tell white from a color (FastconController::white_readable). Not set: every lamp's can.
  void set_white_readable(std::function<bool(uint8_t)> &&readable) { this->white_readable_ = std::move(readable); }

  // The number of the key a lamp is listed on: an answer under another one confirms nothing. Not set: any key will do.
  void set_listed_key(std::function<uint8_t(uint8_t)> &&key) { this->listed_key_ = std::move(key); }
  // This key was forgotten, or the number now stands for another one: it no longer says anything about an earlier answer.
  void key_gone(uint8_t key) {
    for (auto &l : this->lamps_)
      if (key != 0 && l.key == key) {
        l.key = 0;
        l.key_gone = true;
      }
  }

  // A lamp of a light entity. False: no room.
  bool add(uint8_t id, uint32_t now) {
    Lamp *l = this->touch_(id, now);
    if (l != nullptr)
      l->keep = true;
    return l != nullptr;
  }
  // A command for this lamp was queued (0 = possibly any): answers from before it say nothing about it. `data`: the light
  // data it carries, nullptr = unknown. `resend`: the same command once more, so what it asks for stays.
  void commanded(uint8_t id, const std::vector<uint8_t> *data, bool resend, uint32_t now) {
    if (id != 0)
      this->touch_(id, now);
    for (auto &l : this->lamps_) {
      if (id != 0 && l.id != id)
        continue;
      if (l.open)  // nobody waits for its answer any more
        this->close_(l, false);
      l.current = l.missed = false;
      l.commanded = true;
      l.command_at = l.changed_at = now;
      if (!resend || data != nullptr) {
        l.from_entity = false;
        l.want_known = data != nullptr && want_of_light_data(data->data(), data->size(), l.want);
      }
    }
  }
  // This bridge stops listening. Its questions that went out less than `heard_for` ago got no time to be answered, so they
  // count for nothing.
  void stop_listening(uint32_t heard_for, uint32_t now) {
    for (auto &l : this->lamps_)
      if (l.open && !l.open_other && since_(now, l.first_at) < heard_for)
        close_(l, false);
  }
  // What a light entity shows after a restart, sent to nobody: expected as long as no command was.
  void shown(uint8_t id, const std::vector<uint8_t> &data, uint32_t now) {
    Lamp *l = this->touch_(id, now);
    if (l != nullptr && !l->commanded && !l->want_known)
      l->want_known = l->from_entity = want_of_light_data(data.data(), data.size(), l->want);
  }
  // A question to this lamp went out. `again`: a repeat of the one that is open.
  void question(uint8_t id, bool again, bool other, uint32_t now) {
    Lamp *l = this->touch_(id, now);
    if (l == nullptr || (again && !l->open))
      return;  // answered already, or given up
    if (!again) {
      if (l->open)
        this->close_(*l, true);
      l->questions++;
      l->open = true;
      l->open_other = other;
      l->first_at = now;
    }
    l->open_at = now;
  }
  // One copy of an answer this bridge heard. rssi: 0 = unknown. `counts`: it can't be from before the newest command. A
  // lamp repeats one answer for about 2 s; all copies carry the same number, and the first one decides. `key`: the number
  // of the key it came under, 0 = unknown. True: it was new and counts.
  bool heard(uint8_t id, const FastconReportedState &got, int rssi, uint8_t seq, bool counts, uint32_t now,
             uint8_t key = 0) {
    Lamp *l = this->touch_(id, now);
    if (l == nullptr)
      return false;
    Burst *slot = &l->bursts[0];
    for (auto &b : l->bursts) {
      if (b.used && b.seq == seq && since_(now, b.at) < BURST_MS) {
        b.at = now;
        if (!l->by_other && rssi != 0 && (!l->signal_known || rssi > l->signal))
          this->signal_(*l, rssi, false);
        return false;
      }
      if (!b.used || (slot->used && since_(now, b.at) > since_(now, slot->at)))
        slot = &b;
    }
    *slot = Burst{true, seq, now};
    return this->answer_(*l, got, rssi, false, counts, now, key);
  }
  // The same for an answer the other bridge heard; it passes on one copy of each, and only under the key it lists the lamp
  // on, but not the number.
  bool heard_other(uint8_t id, const FastconReportedState &got, int rssi, bool counts, uint32_t now) {
    Lamp *l = this->touch_(id, now);
    return l != nullptr && this->answer_(*l, got, rssi, true, counts, now, 0);
  }
  bool commanded_within(uint8_t id, uint32_t ms, uint32_t now) const {
    const Lamp *l = this->find(id);
    return l != nullptr && l->commanded && since_(now, l->command_at) < ms;
  }

  // Sends the reports again, changed or not. Empty = every lamp in the table.
  void request(const std::vector<int32_t> &ids, uint32_t now) {
    for (int32_t id : ids)
      if (id >= 1 && id <= 255)
        if (Lamp *l = this->touch_(static_cast<uint8_t>(id), now))
          l->requested = true;
    if (ids.empty())
      for (auto &l : this->lamps_)
        l.requested = true;
  }
  // Call often. The lamp whose report is due, or 0. `pending(id)`: a question to it is planned.
  template<typename Pending> uint8_t next(uint32_t now, const Pending &pending) {
    if (this->any_event_ && since_(now, this->event_at_) < EVENT_GAP_MS)
      return 0;
    this->any_event_ = true;
    this->event_at_ = now;
    uint8_t out = 0;
    const size_t n = this->lamps_.size();
    for (size_t k = 0; k < n; k++) {
      const size_t i = (this->turn_ + k) % n;
      Lamp &l = this->lamps_[i];
      this->age_(l, now);
      const bool due = this->due_(l, this->verdict(l, pending(l.id)), now);
      if (due && out == 0) {
        out = l.id;
        this->turn_next_ = (i + 1) % n;
      }
    }
    this->turn_before_ = this->turn_;
    if (out != 0)
      this->turn_ = this->turn_next_;
    return out;
  }
  // The one next() just named can't go yet: it is the first again.
  void not_now() { this->turn_ = this->turn_before_; }
  LampReport take(uint8_t id, bool pending, uint32_t now) {
    Lamp &l = *this->find_(id);
    const Verdict v = this->verdict(l, pending);
    l.requested = l.dirty = l.news = false;
    l.reported = true;
    l.reported_at = now;
    l.r_verdict = v;
    l.r_heard = l.heard;
    l.r_got = l.got;
    l.r_want_known = l.want_known;
    l.r_want = l.want;
    if (l.key != 0 || l.key_gone)
      l.r_key = l.key;
    return report_(l, v, now);
  }

  Verdict verdict(const Lamp &l, bool pending) const {
    if (!l.want_known)
      return Verdict::UNKNOWN;
    if (l.current) {
      if (l.streak >= SILENT)
        return Verdict::NO_ANSWER;
      if (!l.got.valid)
        return Verdict::UNKNOWN;  // a layout this bridge can't read
      // White: a type whose answer to it is not known can be off, or at another brightness, but nothing more can be told.
      const bool readable = !l.want.white || !this->white_readable_ || this->white_readable_(l.id);
      DeliveryWant want = l.want;
      want.white = want.white && readable;
      if (!delivery_state_matches(want, l.got))
        return Verdict::DIFFERENT;
      // Under another key than the one commands to it use: it may show this by chance, or not have got the command.
      if (l.key_gone || (l.key != 0 && this->listed_key_ && this->listed_key_(l.id) != l.key))
        return Verdict::UNKNOWN;
      // No color, but nothing in the answer says white either: maybe a type that doesn't report white this way.
      return !readable || (want.white && !l.got.says_white) ? Verdict::UNKNOWN : Verdict::CONFIRMED;
    }
    if (pending || (l.open && !l.missed))
      return Verdict::ASKING;
    return l.missed ? Verdict::NO_ANSWER : Verdict::UNKNOWN;
  }
  const Lamp *find(uint8_t id) const {
    for (const auto &l : this->lamps_)
      if (l.id == id)
        return &l;
    return nullptr;
  }
  size_t size() const { return this->lamps_.size(); }

 protected:
  // Time since `t`. A moment ahead of `now` counts as 0: one pass of the main loop reads the clock more than once.
  static uint32_t since_(uint32_t now, uint32_t t) { return now - t > 0xffff0000u ? 0 : now - t; }
  Lamp *find_(uint8_t id) { return const_cast<Lamp *>(this->find(id)); }
  // The lamp's record; in a full table, or without memory for another one, the one used longest ago
  // that is not in a light entity makes room.
  Lamp *touch_(uint8_t id, uint32_t now) {
    Lamp *l = this->find_(id);
    if (l != nullptr) {
      l->used_at = now;
      return l;
    }
    l = this->lamps_.add();
    if (l == nullptr) {
      for (auto &o : this->lamps_)
        if (!o.keep && (l == nullptr || since_(now, o.used_at) > since_(now, l->used_at)))
          l = &o;
      if (l == nullptr)
        return nullptr;
      *l = Lamp{};
    }
    l->id = id;
    l->used_at = now;
    return l;
  }
  static void close_(Lamp &l, bool missed) {
    l.open = false;
    if (!missed) {
      l.questions--;  // it was not given its time to answer: counts for nothing
      return;
    }
    l.missed = true;
    if (l.streak < 255)
      l.streak++;
  }
  static void signal_(Lamp &l, int rssi, bool other) {
    l.signal = static_cast<int8_t>(std::max(-127, std::min(rssi, 20)));
    l.signal_known = true;
    if (l.best[other] == 0 || l.signal > l.best[other])
      l.best[other] = l.signal;
  }
  static bool answer_(Lamp &l, const FastconReportedState &got, int rssi, bool other, bool counts, uint32_t now,
                      uint8_t key) {
    l.by_other = other;
    l.signal_known = false;
    if (rssi != 0)
      signal_(l, rssi, other);
    if (l.open) {
      l.open = false;
      l.answers++;
    }
    l.streak = 0;
    l.missed = false;
    if (!counts)
      return false;  // maybe from before the command: says that the lamp is there, not what it shows now
    l.heard = l.current = l.news = true;
    l.got = got;
    l.got_at = l.changed_at = now;
    l.key = key;
    l.key_gone = false;
    return true;
  }
  static void age_(Lamp &l, uint32_t now) {
    if (l.open && since_(now, l.open_at) >= (l.open_other ? OPEN_OTHER_MS : OPEN_MS))
      close_(l, true);
    for (uint32_t *t : {&l.command_at, &l.got_at, &l.changed_at, &l.dirty_at, &l.reported_at, &l.used_at})
      if (since_(now, *t) > OLD_MS)
        *t = now - OLD_MS;
    for (auto &b : l.bursts)
      if (b.used && since_(now, b.at) >= BURST_MS)
        b.used = false;
  }
  static bool due_(Lamp &l, Verdict v, uint32_t now) {
    if (l.requested)
      return true;
    // Nothing to say about a lamp nobody asked or heard.
    if (!l.reported && !l.heard && l.questions == 0 && v != Verdict::ASKING)
      return false;
    const bool differs = !l.reported || v != l.r_verdict || l.heard != l.r_heard ||
                         (l.heard && !delivery_same_state(l.got, l.r_got) && (l.got.valid || l.r_got.valid)) ||
                         (l.heard && l.got.on && !same_whites_(l.got, l.r_got)) ||
                         // Not when it only isn't known, or two bridges that take turns would make an event each time.
                         ((l.key != 0 || l.key_gone) && l.key != l.r_key) || !same_want_(l);
    if (!differs) {
      l.dirty = false;
      return l.news && since_(now, l.reported_at) >= REFRESH_MS;
    }
    if (!l.dirty) {
      l.dirty = true;
      l.dirty_at = now;
    }
    if (l.reported && since_(now, l.reported_at) < LAMP_GAP_MS)
      return false;
    return since_(now, l.changed_at) >= QUIET_MS || since_(now, l.dirty_at) >= LATEST_MS;
  }
  static bool same_whites_(const FastconReportedState &a, const FastconReportedState &b) {
    return std::abs(a.warm - b.warm) <= DELIVERY_COLOR_TOLERANCE && std::abs(a.cold - b.cold) <= DELIVERY_COLOR_TOLERANCE;
  }
  // In what a report says: it doesn't tell white from the brightness alone.
  static bool same_want_(const Lamp &l) {
    const DeliveryWant &a = l.want, &b = l.r_want;
    if (l.want_known != l.r_want_known || !l.want_known)
      return l.want_known == l.r_want_known;
    if (a.on != b.on || !a.on)
      return a.on == b.on;
    return a.brightness == b.brightness && a.check_color == b.check_color && a.red == b.red && a.green == b.green &&
           a.blue == b.blue;
  }
  static LampReport report_(const Lamp &l, Verdict v, uint32_t now) {
    static const char *const NAMES[] = {"unknown", "asking", "confirmed", "different", "no_answer"};
    auto yes = [](bool b) { return std::string(b ? "true" : "false"); };
    LampReport r;
    r.light_id = std::to_string(l.id);
    r.verdict = NAMES[static_cast<uint8_t>(v)];
    if (l.heard && l.got.valid) {
      r.on = yes(l.got.on);
      r.brightness = std::to_string((l.got.bri7 * 255 + 63) / 127);
      r.red = std::to_string(l.got.red);
      r.green = std::to_string(l.got.green);
      r.blue = std::to_string(l.got.blue);
      r.warm = std::to_string(l.got.warm);
      r.cold = std::to_string(l.got.cold);
    }
    if (l.want_known) {
      r.expected_from = l.from_entity ? "entity" : "command";
      r.expected_on = yes(l.want.on);
      if (l.want.on)
        r.expected_brightness = std::to_string(l.want.brightness);
      if (l.want.on && l.want.check_color) {
        r.expected_red = std::to_string(l.want.red);
        r.expected_green = std::to_string(l.want.green);
        r.expected_blue = std::to_string(l.want.blue);
      }
    }
    if (l.signal_known) {
      r.signal = std::to_string(l.signal);
      r.signal_best = std::to_string(l.best[l.by_other]);
    }
    if (l.heard || l.signal_known)
      r.heard_by = l.by_other ? "other" : "this";
    r.questions = std::to_string(l.questions);
    r.answers = std::to_string(l.answers);
    if (l.heard)
      r.age_s = std::to_string((since_(now, l.got_at)) / 1000);
    if (l.key != 0)
      r.key = std::to_string(l.key);
    return r;
  }

  Blocks<Lamp, 8, LAMPS_MAX> lamps_;
  std::function<bool(uint8_t)> white_readable_;
  std::function<uint8_t(uint8_t)> listed_key_;
  size_t turn_{0}, turn_next_{0}, turn_before_{0};
  uint32_t event_at_{0};
  bool any_event_{false};
};

}  // namespace fastcon
}  // namespace esphome
