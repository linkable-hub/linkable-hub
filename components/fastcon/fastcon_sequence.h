// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Message numbers (header byte 1) across restarts. A lamp ignores a number it has heard lately, so a bridge that starts
// must not use its own recent ones again. The numbers run 1..254 and wrap.
//
// - Restart without a power cut (update, crash, restart button): RTC memory has the next number, so it just goes on.
// - Power cut: only flash is left, and writing every number there would wear it out and stall light shows. Instead flash
//   names the number to start with after the next power cut, and until then the counter jumps over that number and the
//   ones after it (the gap). However many numbers a show uses, nothing has to be written for them.
// - A start after a power cut uses the first RECENT numbers of the gap itself. The rest of the gap is for a second and a
//   third power cut soon after it. Once RECENT numbers were sent, renewed() makes a new, full gap in a quiet moment.
#pragma once
#include <cstdint>

namespace esphome {
namespace fastcon {

class MessageNumbers {
 public:
  // A number is not used again within this many. Lamps seem to remember about the last dozen.
  static constexpr uint8_t RECENT = 40;
  static constexpr uint8_t GAP = 3 * RECENT;
  static constexpr uint8_t COUNT = 254;  // 1..254
  static_assert(COUNT > GAP + 2 * RECENT, "the numbers outside the gap must be more than the recent ones");

  struct Stored {  // in flash; don't change the layout, make a new preference instead
    uint8_t start, gap, check, reserved;
  };
  struct Rtc {  // in RTC memory, whose content is random after a power cut
    uint32_t state, inverse;
  };

  static constexpr uint8_t ahead(uint8_t number, uint8_t by) { return (number - 1 + by) % COUNT + 1; }

  bool valid() const { return this->start_ != 0; }
  uint8_t start() const { return this->start_; }
  uint8_t gap() const { return this->gap_; }

  Stored stored() const { return {this->start_, this->gap_, check_(this->start_, this->gap_), 0}; }
  static bool usable(const Stored &s) {
    return s.start >= 1 && s.start <= COUNT && gap_ok_(s.gap) && s.check == check_(s.start, s.gap);
  }

  // After a restart that kept RTC memory: true, and the next number.
  bool resume(const volatile Rtc &rtc, uint8_t &next) {
    const uint32_t state = rtc.state;
    const uint8_t n = state, start = state >> 8, gap = state >> 16, sent = state >> 24;
    if (rtc.inverse != (~state ^ RTC_MARK) || n < 1 || n > COUNT || start < 1 || start > COUNT || !gap_ok_(gap) ||
        sent > RECENT)
      return false;
    next = n;
    this->start_ = start;
    this->gap_ = gap;
    this->sent_ = sent;
    return true;
  }
  void keep(volatile Rtc &rtc, uint8_t next) const {
    const uint32_t state = next | this->start_ << 8 | this->gap_ << 16 | static_cast<uint32_t>(this->sent_) << 24;
    rtc.state = state;
    rtc.inverse = ~state ^ RTC_MARK;  // a restart between the two writes: resume() refuses it
  }

  // Starts at `from`: after a power cut the stored start and gap, for the first time any number and GAP + RECENT.
  // stored() must be in flash before that number is used.
  void begin(uint8_t from, uint8_t gap) {
    this->start_ = ahead(from, RECENT);
    this->gap_ = gap > RECENT ? gap - RECENT : RECENT;  // used up: a small one, though nobody knows if it is unused
    this->sent_ = 0;
  }
  // `number` was used: the one after it.
  uint8_t after(uint8_t number) {
    if (this->sent_ < RECENT)
      this->sent_++;
    const uint8_t next = ahead(number, 1);
    return this->valid() && next == this->start_ ? ahead(next, this->gap_) : next;
  }
  // Is a full gap due, and possible? Only after RECENT numbers: before that nobody knows which ones the lamps remember.
  bool renewable() const { return this->valid() && this->gap_ < GAP && this->sent_ >= RECENT; }
  // With a full gap that ends where the last RECENT numbers begin. Takes effect once it is in flash.
  MessageNumbers renewed(uint8_t next) const {
    MessageNumbers n = *this;
    n.start_ = ahead(next, COUNT - RECENT - GAP);
    n.gap_ = GAP;
    return n;
  }

 protected:
  static constexpr uint32_t RTC_MARK = 0x46435351;  // "FCSQ"
  static constexpr bool gap_ok_(uint8_t gap) { return gap >= RECENT && gap <= GAP; }
  static constexpr uint8_t check_(uint8_t start, uint8_t gap) { return static_cast<uint8_t>(start * 7 + gap * 31 + 0x5A); }

  uint8_t start_{0};  // the first number after a power cut, never used before it (0: not known yet)
  uint8_t gap_{0};    // how many numbers from start_ on are not used
  uint8_t sent_{0};   // since the last power cut, up to RECENT
};

}  // namespace fastcon
}  // namespace esphome
