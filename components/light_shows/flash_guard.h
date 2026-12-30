// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Keeps a light show under the flash limit for people with photosensitive epilepsy, whatever the show file says.
//
// A flash is a change and the change back. Red, green and blue are watched one by one (white is all three), so blue
// flashes and a change between two colors of the same brightness count too. So is the brightness of the three together:
// red on, red off, green on, green off is one flash in red and one in green, but two in brightness. A change counts if
// either is true:
// - The light itself (linear) changes by LINEAR_STEP, 5 % of a lamp's most. The usual rule (WCAG 2) counts from 10 % of
//   the most luminance on, and only if the darker side is below 80 % of it. What we know is the level sent to a lamp,
//   not its light, and a lamp with a curve of its own can change up to about twice as much near full brightness: hence
//   half the step, and at any brightness.
// - It changes by 9 of 100 as the eye sees it (square root of the light): a tenth, less a little for rounding. That is
//   the stricter of the two in dim light, below about 5 % of the most.
// Counted are each lamp, the average of all lamps, and all lamps as if they were one: two lamps that blink in turn are
// twice as many flashes for whoever sees both. The last is counted by color only: many lamps that each run through the
// colors are never all as bright, and would stop each other.
// White is taken to be as bright as all three colors at full. Real white LEDs can be brighter or darker than that, and so
// can the app's white from colors: hence what the color LEDs alone are told is watched too, and a change between two kinds
// of white counts.
// The usual limit is 3 flashes a second. This one stops at 2, because lamps miss commands, and lamps that miss different
// ones are out of step: then the room sees more changes than were sent (docs/SHOWS.md has the numbers).
#pragma once
#include <algorithm>
#include <array>
#include <cstdint>
#include <vector>

namespace esphome {
namespace light_shows {

static constexpr uint16_t LIGHT_MAX = 1000;
// What is watched of a lamp's light, each 0..LIGHT_MAX and linear.
enum Channel : uint8_t { CH_RED, CH_GREEN, CH_BLUE, CH_COLOR_LEDS, CH_BRIGHTNESS, CH_COUNT };
using Light = std::array<uint16_t, CH_COUNT>;
// `color_leds`: the highest value the color LEDs were told, 0 if only the white ones are on.
inline Light light_of(uint32_t red, uint32_t green, uint32_t blue, uint32_t color_leds) {
  // How much each color adds to the brightness (WCAG 2's relative luminance).
  const uint32_t brightness = (213 * red + 715 * green + 72 * blue + 500) / 1000;
  return {static_cast<uint16_t>(red), static_cast<uint16_t>(green), static_cast<uint16_t>(blue),
          static_cast<uint16_t>(color_leds), static_cast<uint16_t>(brightness)};
}

class FlashGuard {
 public:
  static constexpr uint8_t FLASHES_MAX = 2;  // a second
  // A second, and a bit: lamps hear a command up to this much later than others.
  static constexpr uint32_t WINDOW_MS = 1150;
  // For all lamps as one a bit more: a slow change counts here a little earlier than for someone who notices only bigger
  // ones, differently in each lamp, so changes of several lamps can come closer together for them.
  static constexpr uint32_t WINDOW_ALL_MS = 1300;
  static constexpr uint16_t LINEAR_STEP = LIGHT_MAX / 20;

  static bool brighter(uint32_t from, uint32_t to) {  // by enough to count
    if (to < from + 8)
      return false;
    // sqrt(to) >= sqrt(from) + 0.09 * sqrt(1000), squared: to >= from + 8 + 5.7 * sqrt(from)
    static_assert(LIGHT_MAX == 1000, "the numbers here are for 1000");
    const uint32_t rest = to - from - 8;
    return rest >= LINEAR_STEP - 8 || rest * rest >= 32 * from;
  }

  struct Change {
    uint8_t lamp;
    Light to;
  };

  // Lamps keep their history from show to show, so that starting shows one after another is no way around the limit.
  void set_lamps(size_t n) {
    this->lamps_.assign(n, {});
    this->shown_.assign(n, Light{});
    this->in_.assign(n, true);
  }
  // The average is of the lamps in the show only: lamps that stay as they are would hide what the others do.
  void only(const std::vector<bool> &in) {
    this->in_ = in;
    this->mean_base_();
  }
  void leaves(uint8_t lamp) {
    this->in_[lamp] = false;
    this->mean_base_();
  }
  // What the lamp shows without this show having set it (at a start).
  void shows(uint8_t lamp, const Light &light) {
    this->shown_[lamp] = light;
    for (int c = 0; c < CH_COUNT; c++)
      this->lamps_[lamp][c].base(light[c]);
    this->mean_base_();
  }
  // May these lamps change to this at the same time? `flashes`: how many a second one lamp may have in each color; the
  // average of all may have one more (a light that runs along the lamps), but never more than FLASHES_MAX. Brightness may
  // always have FLASHES_MAX: a lamp that runs through the colors once is brighter three times (yellow, cyan, violet).
  bool allowed(const std::vector<Change> &changes, uint32_t now, uint8_t flashes) const {
    FlashGuard *self = const_cast<FlashGuard *>(this);
    return self->run_(changes, now, flashes, false);
  }
  void apply(const std::vector<Change> &changes, uint32_t now) { this->run_(changes, now, FLASHES_MAX, true); }

 protected:
  // When the last changes of direction were.
  struct Turns {
    int8_t dir{0};
    uint8_t n{0}, at{0};
    std::array<uint32_t, FLASHES_MAX * 2> t{};
    void add(int8_t d, uint32_t now) {
      this->dir = d;
      this->t[this->at] = now;
      this->at = (this->at + 1) % this->t.size();
      this->n = std::min<uint8_t>(this->n + 1, this->t.size());
    }
    uint8_t recent(uint32_t now, uint32_t window = WINDOW_MS) const {
      uint8_t r = 0;
      for (uint8_t i = 0; i < this->n; i++)
        r += now - this->t[(this->at + this->t.size() - 1 - i) % this->t.size()] < window;
      return r;
    }
  };
  struct Signal {
    uint16_t lo{0}, hi{0};  // since the last change of direction
    Turns turns;
    void base(uint16_t v) {
      // The jump from what it showed before is not the show's; the times of its last flashes stay.
      this->lo = this->hi = v;
      this->turns.dir = 0;
    }
    int8_t turn(uint16_t v) const {  // +1 or -1 if this value is a change in a new direction
      if (this->turns.dir <= 0 && brighter(this->lo, v))
        return 1;
      if (this->turns.dir >= 0 && brighter(v, this->hi))
        return -1;
      return 0;
    }
    int8_t set(uint16_t v, uint32_t now) {
      const int8_t d = this->turn(v);
      if (d != 0) {
        this->turns.add(d, now);
        this->lo = this->hi = v;
      } else {
        this->lo = std::min(this->lo, v);
        this->hi = std::max(this->hi, v);
      }
      return d;
    }
  };

  bool run_(const std::vector<Change> &changes, uint32_t now, uint8_t flashes, bool keep) {
    std::array<uint32_t, CH_COUNT> sum = this->sum_;
    std::array<bool, CH_COUNT> up{}, down{};
    for (const auto &ch : changes) {
      for (int c = 0; c < CH_COUNT; c++) {
        Signal &s = this->lamps_[ch.lamp][c];
        const int8_t d = keep ? s.set(ch.to[c], now) : s.turn(ch.to[c]);
        if (!keep && d != 0 && s.turns.recent(now) >= (c == CH_BRIGHTNESS ? FLASHES_MAX : flashes) * 2)
          return false;
        up[c] = up[c] || d > 0;
        down[c] = down[c] || d < 0;
        sum[c] = sum[c] + ch.to[c] - this->shown_[ch.lamp][c];
      }
      if (keep)
        this->shown_[ch.lamp] = ch.to;
    }
    for (int c = 0; c < CH_COUNT; c++) {
      const uint16_t mean = this->count_ == 0 ? 0 : sum[c] / this->count_;
      Turns &all = this->all_[c];
      if (keep) {
        this->mean_[c].set(mean, now);
        if (up[c] && down[c]) {  // some lamps up and others down at once: both count
          const int8_t first = all.dir > 0 ? -1 : 1;
          all.add(first, now);
          all.add(-first, now);
        } else if ((up[c] && all.dir <= 0) || (down[c] && all.dir >= 0)) {
          all.add(up[c] ? 1 : -1, now);
        }
        continue;
      }
      if (this->mean_[c].turn(mean) != 0 && this->mean_[c].turns.recent(now) >= std::min<int>(flashes + 1, FLASHES_MAX) * 2)
        return false;
      if (c == CH_BRIGHTNESS)
        continue;
      const uint8_t turns = up[c] && down[c] ? 2 : (up[c] && all.dir <= 0) || (down[c] && all.dir >= 0);
      if (turns != 0 && all.recent(now, WINDOW_ALL_MS) + turns > FLASHES_MAX * 2)
        return false;
    }
    if (keep)
      this->sum_ = sum;
    return true;
  }
  void mean_base_() {
    this->count_ = std::count(this->in_.begin(), this->in_.end(), true);
    for (int c = 0; c < CH_COUNT; c++) {
      this->sum_[c] = 0;
      for (size_t i = 0; i < this->shown_.size(); i++)
        this->sum_[c] += this->in_[i] ? this->shown_[i][c] : 0;
      this->mean_[c].base(this->count_ == 0 ? 0 : this->sum_[c] / this->count_);
    }
  }

  std::vector<std::array<Signal, CH_COUNT>> lamps_;
  std::vector<Light> shown_;
  std::vector<bool> in_;
  size_t count_{0};
  std::array<uint32_t, CH_COUNT> sum_{};
  std::array<Signal, CH_COUNT> mean_{};
  std::array<Turns, CH_COUNT> all_{};
};

}  // namespace light_shows
}  // namespace esphome
