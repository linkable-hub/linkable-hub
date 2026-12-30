// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Delivery manager (opt-in `delivery:`): pure rules, host-testable. The controller side is fastcon_delivery.cpp.
//
// Replies are treated like UDP: any checksummed state reply from a light is that light's
// current state; it is never matched to a command or a sequence number (a lamp's reply carries its own counter).
// A command is delivered when such a reply shows the state that was asked for, within the tolerances below.
#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

#include "fastcon_state.h"

namespace esphome {
namespace fastcon {

// Timing (all configurable; these are the defaults). Times are measured from the start of the fast phase (the
// lamp_set, or the moment a waiting light got a fast slot): resends back off, at fast_interval x 1, 2, 4, 8, ... as
// long as that is at most fast_phase; after that (and for a light in slow mode) every slow_interval. The delivery
// fails give_up after the lamp_set. With the defaults: resends at 1, 2, 4, 8, 16, 32 s, then 92, 152 s, failed at
// 180 s. give_up is kept short on purpose: a lamp that was off the mains gets the old command when it comes back
// (and answers) only within give_up of the lamp_set; a longer give_up widens that window.
struct DeliveryTiming {
  uint32_t fast_interval_ms{1000};
  uint32_t fast_phase_ms{32000};
  uint32_t slow_interval_ms{60000};
  uint32_t give_up_ms{180000};
};

// The last backoff point: the largest fast_interval x 2^k that is at most fast_phase (fast_interval if none is).
inline uint32_t delivery_backoff_last(const DeliveryTiming &t) {
  const uint32_t fast = t.fast_interval_ms == 0 ? 1 : t.fast_interval_ms;
  uint32_t last = fast;
  while (static_cast<uint64_t>(last) * 2 <= t.fast_phase_ms)
    last *= 2;
  return last;
}

// The time (ms after the start of the fast phase) of the first scheduled attempt strictly after `elapsed`: the next
// backoff point, or after the last one the slow grid (last backoff point + k x slow_interval). Never below 1 ms past
// elapsed. A result above delivery_backoff_last() means the light has left the fast phase.
inline uint32_t delivery_next_offset(const DeliveryTiming &t, uint32_t elapsed) {
  const uint32_t fast = t.fast_interval_ms == 0 ? 1 : t.fast_interval_ms;
  const uint32_t slow = t.slow_interval_ms == 0 ? 1 : t.slow_interval_ms;
  const uint32_t last = delivery_backoff_last(t);
  if (elapsed < last) {
    uint32_t next = fast;
    while (next <= elapsed)
      next *= 2;
    return next;
  }
  return last + ((elapsed - last) / slow + 1) * slow;
}

// Tolerances of the reply check. Brightness is compared on the lamp's 7-bit scale (what it reports), colour bytes
// one by one. A lamp reported the exact bytes it was sent in every bench case, so these only absorb rounding.
static const uint8_t DELIVERY_BRI7_TOLERANCE = 2;
static const uint8_t DELIVERY_COLOR_TOLERANCE = 4;

// The 7-bit brightness the bridge sends for a 0..255 brightness (fastcon_lamps.cpp lamp_data_: rounded, at least 1).
inline uint8_t delivery_bri7_of(uint8_t brightness) {
  const uint8_t v = static_cast<uint8_t>((brightness * 127 + 127) / 255);
  return v == 0 ? 1 : v;
}

// What a delivery asked for, in the terms a reply can be checked against.
struct DeliveryWant {
  bool on{false};
  uint8_t brightness{255};      // 0..255 as lamp_set keeps it
  bool check_color{false};      // a colour lamp asked for a colour (not white): compare the colour bytes
  uint8_t red{0}, green{0}, blue{0};
  bool white{false};            // a colour lamp asked for white (colour bytes 0): a reply with a colour shows something else
};

// True when the reported state shows what was asked for:
// - off asked: the lamp reports off (byte 0 = 0); its colour bytes keep the last colour and are not compared;
// - on asked: the lamp reports on, its brightness within DELIVERY_BRI7_TOLERANCE of the 7-bit value sent, and for a
//   colour (check_color) red, green and blue each within DELIVERY_COLOR_TOLERANCE. White on
//   a colour lamp (white): no colour at all. Otherwise (brightness only, or a cct/dimmable lamp) on/off and brightness
//   only. The white channels themselves are not compared: an RGBW lamp reports ff ff whatever was sent.
// An undecodable reply never matches.
inline bool delivery_state_matches(const DeliveryWant &want, const FastconReportedState &got) {
  if (!got.valid)
    return false;
  if (!want.on)
    return !got.on;
  if (!got.on)
    return false;
  auto near = [](uint8_t a, uint8_t b, uint8_t tol) { return (a > b ? a - b : b - a) <= tol; };
  if (!near(got.bri7, delivery_bri7_of(want.brightness), DELIVERY_BRI7_TOLERANCE))
    return false;
  if (!want.check_color)
    return !want.white || !got.has_color;
  return near(got.red, want.red, DELIVERY_COLOR_TOLERANCE) && near(got.green, want.green, DELIVERY_COLOR_TOLERANCE) &&
         near(got.blue, want.blue, DELIVERY_COLOR_TOLERANCE);
}

// True when two reports show the same state (the reply check's tolerances): both decodable, both off (colour bytes of
// an off lamp are not compared), or both on with brightness and colour bytes close. Used to tell "still the state from
// before the command" from "someone else changed the lamp".
inline bool delivery_same_state(const FastconReportedState &a, const FastconReportedState &b) {
  if (!a.valid || !b.valid || a.on != b.on)
    return false;
  if (!a.on)
    return true;
  auto near = [](uint8_t x, uint8_t y, uint8_t tol) { return (x > y ? x - y : y - x) <= tol; };
  return near(a.bri7, b.bri7, DELIVERY_BRI7_TOLERANCE) && near(a.red, b.red, DELIVERY_COLOR_TOLERANCE) &&
         near(a.green, b.green, DELIVERY_COLOR_TOLERANCE) && near(a.blue, b.blue, DELIVERY_COLOR_TOLERANCE);
}

// One delivery as on_delivery and the DELIVERY log lines report it.
struct DeliveryReport {
  std::string event;    // queued, confirmed, failed, unconfirmed, cancelled, overridden, status
  std::string state;    // pending, confirmed, failed, unconfirmed (sent, never read back), cancelled, overridden
  std::string reason;   // cancelled: replaced, superseded, action, queue_full; failed: no_reply or mismatch;
                        // overridden: changed_elsewhere (a reply showed neither the asked state nor the one before)
  int32_t light_id{0};
  int32_t attempts{0};          // control frames queued (the first send included)
  int32_t direct_attempts{0};   // of those with forward=0
  int32_t relay_attempts{0};    // and with forward=1
  bool forward{false};          // the flag of the last attempt
  bool no_readback{false};      // a light configured as never reading back
  int32_t elapsed_ms{0};        // since the lamp_set (to the end, for a finished delivery)
  int32_t replies{0};           // distinct state replies heard from the light during the delivery
  int32_t mismatches{0};        // of those, how many showed another state
};

}  // namespace fastcon
}  // namespace esphome
