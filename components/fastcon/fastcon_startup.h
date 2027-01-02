// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// The lamps' real state after a restart (ask_after_start). The bridge restarts, the lamps don't: until a lamp answers or
// gets a command, its light entity only shows what ESPHome restored. This plans the questions of the first minutes: every
// lamp in the first round, then only those still silent, with growing pauses. A lamp often misses a question, so a single
// round is not enough. One that was silent in every round has no power, or is out of reach: it is asked now and then, as its
// wall switch may be turned on hours later. Which lamps, and when; the asking itself is fastcon_startup.cpp's. Pure C++ with
// the clock passed in (tests/fastcon/startup_test.cpp).
#include <algorithm>
#include <cstdint>
#include <vector>

namespace esphome {
namespace fastcon {

class StartupAsk {
 public:
  static constexpr uint32_t FIRST_MS = 10000;  // Wi-Fi, a bridge link and lamps that got power at the same moment come first
  static constexpr uint8_t ROUNDS = 6;
  static constexpr uint8_t SPAN = 104;  // light IDs one question can hold: the lowest and the 103 above it
  // The pause before a lamp's next question, after its 1st, 2nd... unanswered one. About 19 minutes in all.
  static constexpr uint32_t PAUSE_MS[ROUNDS - 1] = {20000, 60000, 180000, 300000, 600000};

  // After that: the pause before its next question, and between any two such questions, however many lamps are silent.
  static constexpr uint32_t LATE_MS = 900000, LATE_GAP_MS = 60000;

  // What the bridge knows about a lamp since its start.
  enum class Known : uint8_t { NO, COMMANDED, HEARD };

  void begin(uint32_t now) {
    this->begun_ = true;
    for (auto &l : this->lights_)
      l.at = now + FIRST_MS;
  }
  void add(uint8_t id, uint32_t now) {
    if (id == 0 || this->find_(id) != nullptr)
      return;
    Light l;
    l.id = id;
    l.at = now + FIRST_MS;
    this->lights_.push_back(l);
  }
  void remove(uint8_t id) {
    this->lights_.erase(std::remove_if(this->lights_.begin(), this->lights_.end(),
                                       [id](const Light &l) { return l.id == id; }),
                        this->lights_.end());
  }

  // A command for this light was queued: what it asks for is newer than any answer to an older question. The lamp is still
  // asked, until its light shows that command (shown()): an action such as fastcon_lamp_set changes the lamp, not the light.
  // 0 = a group or the whole mesh, and nobody knows whether this lamp is in it: nothing changes here. After any of these
  // the light ignores answers for a moment.
  void commanded(uint8_t id) {
    Light *l = this->find_(id);
    if (l != nullptr && l->known == Known::NO) {
      l->known = Known::COMMANDED;
      this->changed_ = true;
    }
  }
  // Its light entity sent the command itself, or took it over from a group light: nothing more is asked here.
  void shown(uint8_t id) {
    this->commanded(id);
    if (Light *l = this->find_(id))
      l->shown = true;
  }
  // Its light entity took over an answer.
  void heard(uint8_t id) {
    Light *l = this->find_(id);
    if (l != nullptr && l->known != Known::HEARD) {
      this->changed_ |= l->known == Known::NO;
      l->known = Known::HEARD;
      l->shown = true;
    }
  }

  // The lights to ask about now, at most `max`. asked() must follow when the question went out. `skip(id)`: not now.
  template<typename Skip> uint8_t next(uint32_t now, uint8_t *out, uint8_t max, const Skip &skip) {
    return this->pick_(now, out, max, skip, false);
  }
  // The same for lamps that were silent in every round. They can wait for anything else.
  template<typename Skip> uint8_t next_late(uint32_t now, uint8_t *out, uint8_t max, const Skip &skip) {
    if (this->late_ && now - this->late_at_ < LATE_GAP_MS)
      return 0;
    this->late_ = false;
    return this->pick_(now, out, max, skip, true);
  }
  // `wait_ms`: the time for its answers; no other question before that.
  void asked(const uint8_t *ids, uint8_t count, uint32_t now, uint32_t wait_ms) {
    this->asked_ = true;
    this->asked_at_ = now;
    this->wait_ms_ = wait_ms;
    this->last_.assign(ids, ids + count);
    for (uint8_t i = 0; i < count; i++)
      if (Light *l = this->find_(ids[i])) {
        if (l->tries >= ROUNDS) {
          this->late_ = true;
          this->late_at_ = now;
          this->late_turn_ = static_cast<size_t>(l - this->lights_.data()) + 1;
        }
        l->at = now + wait_ms + (l->tries < ROUNDS - 1 ? PAUSE_MS[l->tries] : LATE_MS);
        if (l->tries <= ROUNDS)  // one more than the rounds: not_asked() takes one off, and it still is a late one
          l->tries++;
      }
  }
  // The last question never went out, or nobody listened for its answers: it doesn't count, and is asked again soon.
  void not_asked(uint32_t now) {
    if (!this->waiting(now))
      return;
    this->asked_ = false;
    for (uint8_t id : this->last_)
      if (Light *l = this->find_(id)) {
        l->at = now + AGAIN_MS;
        if (l->tries > 0)
          l->tries--;
      }
  }

  Known known(uint8_t id) const {
    for (const auto &l : this->lights_)
      if (l.id == id)
        return l.known;
    return Known::COMMANDED;  // not one of ours: nothing to say about it
  }
  bool has(uint8_t id) const {
    return std::any_of(this->lights_.begin(), this->lights_.end(), [id](const Light &l) { return l.id == id; });
  }
  // The latest question went out less than `ms` ago.
  bool asked_within(uint32_t ms, uint32_t now) const { return this->asked_ && now - this->asked_at_ < ms; }
  // The latest question may still be answered.
  bool waiting(uint32_t now) const { return this->asked_within(this->wait_ms_, now); }
  // The rounds are over: every light shows what is known of its lamp, or the lamp was silent in all of them.
  bool finished(uint32_t now) const {
    return !this->waiting(now) && std::none_of(this->lights_.begin(), this->lights_.end(),
                                               [](const Light &l) { return !l.shown && l.tries < ROUNDS; });
  }
  // Nothing left to ask at all, or to wait for.
  bool idle(uint32_t now) const {
    return !this->waiting(now) &&
           std::all_of(this->lights_.begin(), this->lights_.end(), [](const Light &l) { return l.shown; });
  }
  // Which lamps are known has changed since the last call.
  bool take_changed() {
    const bool was = this->changed_;
    this->changed_ = false;
    return was;
  }
  std::vector<uint8_t> not_heard() const {
    std::vector<uint8_t> out;
    for (const auto &l : this->lights_)
      if (l.known == Known::NO)
        out.push_back(l.id);
    std::sort(out.begin(), out.end());
    return out;
  }
  size_t size() const { return this->lights_.size(); }

 protected:
  static constexpr uint32_t AGAIN_MS = 3000;
  struct Light {
    uint8_t id{0}, tries{0};
    Known known{Known::NO};
    bool shown{false};  // its light entity shows what is known
    uint32_t at{0};
  };
  template<typename Skip> uint8_t pick_(uint32_t now, uint8_t *out, uint8_t max, const Skip &skip, bool late) {
    if (!this->begun_ || this->waiting(now))
      return 0;
    this->asked_ = false;
    uint8_t n = 0, low = 0, high = 0;
    // Late ones in turn: with very many, the first are due again before the last had theirs.
    const size_t first = late ? this->late_turn_ : 0, count = this->lights_.size();
    for (size_t i = 0; i < count; i++) {
      Light &l = this->lights_[(first + i) % count];
      if (l.shown || (l.tries >= ROUNDS) != late || static_cast<int32_t>(now - l.at) < 0)
        continue;
      l.at = now;  // so a long wait never looks like the future again
      const uint8_t lo = n == 0 ? l.id : std::min(low, l.id), hi = n == 0 ? l.id : std::max(high, l.id);
      if (n >= max || hi - lo >= SPAN || skip(l.id))
        continue;
      low = lo;
      high = hi;
      out[n++] = l.id;
    }
    return n;
  }
  Light *find_(uint8_t id) {
    for (auto &l : this->lights_)
      if (l.id == id)
        return &l;
    return nullptr;
  }
  std::vector<Light> lights_;
  std::vector<uint8_t> last_;  // whom the last question asked
  bool begun_{false}, asked_{false}, changed_{true};
  bool late_{false};  // late_at_ is set
  size_t late_turn_{0};
  uint32_t asked_at_{0}, wait_ms_{0}, late_at_{0};
};

}  // namespace fastcon
}  // namespace esphome
