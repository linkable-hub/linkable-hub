// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// When an event that can wait may go to Home Assistant: the light entities, lamp reports, link statistics and the list of
// shows. Right after a start they come by the dozen, while every connection is still being told all entities. While little
// memory is free, they go out one at a time with a pause, in turn, and none while there is no room to build one. Whoever
// asks here keeps its event until it may go, so none is lost. Pure C++ with the clock passed in (tests/fastcon/memory_test.cpp).
#include <cstdint>

namespace esphome {
namespace fastcon {

class EventRoom {
 public:
  enum Kind : uint8_t { LIGHT, LAMP, LINK, SHOW, KINDS };
  struct Memory {
    uint32_t free, block;  // in all, and the largest piece
  };
  static constexpr uint32_t CLOSED = UINT32_MAX;
  static constexpr uint32_t MEASURE_MS = 50;  // measuring walks through the whole heap
  // It just fits. Right after a start that passes, so wait; if it stays like this, such as with a heap in many small pieces,
  // one now and then, or the events would wait for ever.
  static constexpr uint32_t SCARCE_MS = 30000;
  static constexpr uint32_t TURN_MS = 200;    // how long the others that wait may take to come for their turn

  // The pause between two events. An event needs about 3 KB for a moment, its largest piece is 0.6 KB; each connection
  // can hold up to 6 KB that is on its way.
  static constexpr uint32_t gap(const Memory &m) {
    return m.free < 5 * 1024 || m.block < 1024        ? CLOSED  // building it could end in a restart
           : m.free < 6 * 1024 || m.block < 2 * 1024  ? SCARCE_MS
           : m.free < 14 * 1024 || m.block < 4 * 1024 ? 5000
           : m.free < 28 * 1024 || m.block < 8 * 1024 ? 500
                                                      : 0;
  }

  // No room now, not even to see whether an event is to be built.
  template<typename Measure> bool closed(uint32_t now, const Measure &measure) {
    if (!this->measured_ || now - this->measured_at_ >= MEASURE_MS) {
      const uint32_t before = this->gap_;
      this->gap_ = gap(measure());
      if (this->gap_ >= SCARCE_MS && before < SCARCE_MS)  // going to and fro between these two does not start the wait anew
        this->scarce_at_ = now;
      this->measured_ = true;
      this->measured_at_ = now;
    }
    return this->gap_ == CLOSED;
  }

  // May an event of this kind go now? True: it must. `measure()`: the memory now.
  template<typename Measure> bool take(Kind kind, uint32_t now, const Measure &measure) {
    this->closed(now, measure);
    if (this->gap_ != 0) {
      const uint32_t since = now - this->sent_at_;
      this->waiting_ |= 1u << kind;
      if (this->gap_ == CLOSED || (this->sent_ && since < this->gap_) ||
          (this->gap_ == SCARCE_MS && now - this->scarce_at_ < SCARCE_MS))
        return false;
      if (this->sent_ && since - this->gap_ < TURN_MS && this->others_first_(kind))
        return false;
    }
    this->waiting_ = this->sent_ && now - this->sent_at_ < this->gap_ + TURN_MS ? this->waiting_ & ~(1u << kind) : 0;
    this->last_ = kind;
    this->sent_ = true;
    this->sent_at_ = now;
    this->measured_ = false;  // it takes memory itself
    return true;
  }
  bool tight() const { return this->gap_ != 0; }

 protected:
  // One that waits comes before this one, counted from the last that went.
  bool others_first_(Kind kind) const {
    for (uint8_t k = (this->last_ + 1) % KINDS; k != kind; k = (k + 1) % KINDS)
      if ((this->waiting_ >> k) & 1u)
        return true;
    return false;
  }
  uint32_t gap_{0}, measured_at_{0}, sent_at_{0}, scarce_at_{0};
  uint8_t waiting_{0}, last_{SHOW};
  bool measured_{false}, sent_{false};
};

}  // namespace fastcon
}  // namespace esphome
