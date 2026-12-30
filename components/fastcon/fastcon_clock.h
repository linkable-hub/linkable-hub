// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Lamp clocks: the 7 time bytes of the clock command and the rule for when the bridge sends it.
// Pure header (no ESPHome types), host-tested in tests/fastcon/clock_test.cpp.
#pragma once

#include <cstdint>
#include <vector>

namespace esphome {
namespace fastcon {

// Local wall-clock time. weekday: 0 = Sunday .. 6 = Saturday.
struct ClockTime {
  int32_t year{0}, month{0}, day{0}, weekday{0}, hour{0}, minute{0}, second{0};
};

inline int32_t clock_days_in_month(int32_t year, int32_t month) {
  static const uint8_t DAYS[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
  const bool leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0;
  return month == 2 && leap ? 29 : DAYS[month - 1];
}

// 0 = Sunday (Sakamoto's method; valid for the years accepted below).
inline int32_t clock_weekday(int32_t year, int32_t month, int32_t day) {
  static const uint8_t T[12] = {0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4};
  if (month < 3)
    year--;
  return (year + year / 4 - year / 100 + year / 400 + T[month - 1] + day) % 7;
}

// YY MM DD WW hh mm ss. False (out untouched) unless every field is in range, the date exists and the weekday
// belongs to it: a clock that is not set yet (1970) must never reach a lamp.
inline bool clock_info(const ClockTime &t, std::vector<uint8_t> &out) {
  if (t.year < 2025 || t.year > 2099 || t.month < 1 || t.month > 12 || t.day < 1 ||
      t.day > clock_days_in_month(t.year, t.month) || t.hour < 0 || t.hour > 23 || t.minute < 0 || t.minute > 59 ||
      t.second < 0 || t.second > 59 || t.weekday != clock_weekday(t.year, t.month, t.day))
    return false;
  out = {static_cast<uint8_t>(t.year - 2000), static_cast<uint8_t>(t.month),  static_cast<uint8_t>(t.day),
         static_cast<uint8_t>(t.weekday),     static_cast<uint8_t>(t.hour),   static_cast<uint8_t>(t.minute),
         static_cast<uint8_t>(t.second)};
  return true;
}

// When to set the lamps' clocks by itself: once the bridge's own time is known, once a day from 03:00 local time,
// and when the UTC offset changes (daylight saving). Only with a time source heard since start and within MAX_AGE_S.
class ClockKeeper {
 public:
  static constexpr int64_t MAX_AGE_S = 7 * 86400;
  static constexpr int32_t DAILY_HOUR = 3;
  enum class Due : uint8_t { NO, START, DAILY, OFFSET };

  void synced(int64_t epoch) {
    this->has_sync_ = true;
    this->sync_epoch_ = epoch;
  }
  // epoch: UTC seconds; offset_s: local time minus UTC.
  bool sure(int64_t epoch) const {
    return this->has_sync_ && epoch >= this->sync_epoch_ && epoch - this->sync_epoch_ <= MAX_AGE_S;
  }
  Due due(int64_t epoch, int32_t offset_s) const {
    if (!this->sure(epoch))
      return Due::NO;
    if (!this->sent_)
      return Due::START;
    if (offset_s != this->sent_offset_)
      return Due::OFFSET;
    return period_(epoch, offset_s) != this->sent_period_ ? Due::DAILY : Due::NO;
  }
  void sent(int64_t epoch, int32_t offset_s) {
    this->sent_ = true;
    this->sent_offset_ = offset_s;
    this->sent_period_ = period_(epoch, offset_s);
  }
  // Start over (the switch was turned on, or another key was chosen).
  void reset() { this->sent_ = false; }

 protected:
  // Day number of a day that starts at DAILY_HOUR local time.
  static int64_t period_(int64_t epoch, int32_t offset_s) {
    return (epoch + offset_s - DAILY_HOUR * 3600) / 86400;
  }
  bool has_sync_{false}, sent_{false};
  int64_t sync_epoch_{0}, sent_period_{0};
  int32_t sent_offset_{0};
};

}  // namespace fastcon
}  // namespace esphome
