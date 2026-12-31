// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Readback (opt-in): which lamps to ask for their state, and when. Lamps report it only when asked. A lamp is asked once
// a command to it has settled, and again when no answer came; while nothing else happens, a few lamps at a time are
// asked in turn, so a change made by an app, a timer or a wall switch shows up too. A lamp that doesn't answer is asked
// less and less often. Two users: fastcon's own readback asks from this bridge (fastcon_report.cpp), the bridge link's
// primary has the secondary ask, which may hear other lamps. Pure C++ with the clock passed in
// (tests/bridge_link/readback_test.cpp).
#include <algorithm>
#include <cstdint>
#include <vector>
#include "fastcon_elapsed.h"

namespace esphome {
namespace fastcon {

class Readback {
 public:
  static constexpr uint32_t RETRY_MS = 20000;      // no answer: asked again after this (a secondary itself asks for 15 s)
  static constexpr uint32_t WAIT_MS = 16000;       // for the answers to one query before the next: here, those of a secondary
  static constexpr uint32_t IDLE_MS = 10000;       // no routine asking this soon after any lamp command
  static constexpr uint8_t TRIES = 3;              // after a command
  static constexpr uint8_t SILENT = 3;             // this many unanswered in a row: the lamp counts as not answering
  static constexpr uint8_t POLL_LIGHTS = 4;        // per routine query
  static constexpr uint32_t REST_MAX_MS = 900000;  // a silent lamp's turn comes at least this often (or every poll)
  static constexpr uint8_t SPAN = 104;             // light IDs one query can hold: the lowest and the 103 above it

  void setup(uint32_t settle_ms, uint32_t poll_ms, uint32_t wait_ms = WAIT_MS) {
    this->settle_ms_ = settle_ms;
    this->wait_ms_ = wait_ms;
    this->poll_ms_ = poll_ms;  // 0 = only after commands
  }
  void add_light(uint8_t id) {
    Light l;
    l.id = id;
    this->lights_.push_back(l);
  }

  // A command for this light was queued; 0 = a group or the whole mesh, so possibly every light.
  void commanded(uint8_t id, uint32_t now) {
    this->any_command_ = true;
    this->command_at_ = now;
    for (auto &l : this->lights_)
      if (id == 0 || l.id == id) {
        // A question still out is about the state before this command: nobody waits for its answer.
        if (l.waiting && elapsed(now, l.asked_at) < this->wait_ms_ && l.misses > 0)
          l.misses--;
        l.due = true;
        l.asked = l.waiting = l.heard = false;
        l.tries = 0;
        l.at = now + this->settle_ms_;
      }
  }
  // The bridge sent this light's last command again. That is no new command: the times keep running, also those of the
  // routine questions, and an answer to a question that is out still counts. But a lamp that has already answered may
  // change now, so it is asked once more, a while later: resends can come every few seconds.
  void resent(uint8_t id, uint32_t now) {
    for (auto &l : this->lights_)
      if (l.id == id && l.heard && !l.due) {
        l.heard = false;
        l.due = true;
        l.tries = 0;
        l.at = now + RETRY_MS;
      }
  }
  // Ask about every light as soon as possible (a sync button). A light with a command still settling keeps its time.
  void ask_all(uint32_t now) {
    for (auto &l : this->lights_)
      if (!l.due || l.asked) {  // asked: it only waits for its retry
        l.due = true;
        l.tries = TRIES - 1;  // once
        l.at = now;
      }
  }
  // Ask about this light once, as soon as possible, unless that is planned anyway.
  void ask(uint8_t id, uint32_t now) {
    for (auto &l : this->lights_)
      if (l.id == id && !l.due) {
        l.due = true;
        l.tries = TRIES - 1;
        l.at = now;
      }
  }
  // The light was asked since the last command to it, so an answer is not from before that command.
  bool fresh(uint8_t id) const {
    const Light *l = this->find_(id);
    return l != nullptr && l->asked;
  }
  void answered(uint8_t id) {
    for (auto &l : this->lights_)
      if (l.id == id) {
        l.misses = 0;
        l.waiting = l.resting = false;
        if (l.asked) {
          l.due = false;
          l.heard = true;
        }
      }
  }
  // Its state is known from elsewhere, and from after the last command: no need to ask.
  void done(uint8_t id) {
    this->answered(id);
    if (Light *l = const_cast<Light *>(this->find_(id))) {
      l->due = false;
      l->heard = true;
    }
  }
  // It will be asked, or asked again.
  bool due(uint8_t id) const {
    const Light *l = this->find_(id);
    return l != nullptr && l->due;
  }
  bool silent(uint8_t id, uint32_t now) const {
    const Light *l = this->find_(id);
    // The latest question counts once its time to answer is over.
    return l != nullptr && l->misses >= SILENT + (l->waiting && elapsed(now, l->asked_at) < this->wait_ms_ ? 1 : 0);
  }

  // On every loop, also without a link: times that have passed are noted, so none of them looks like the future again
  // when the 32-bit clock has gone half way round (24.8 days).
  void loop(uint32_t now) {
    if (this->any_command_ && static_cast<int32_t>(now - this->command_at_) >= static_cast<int32_t>(IDLE_MS))
      this->any_command_ = false;
    for (auto &l : this->lights_) {
      if (l.due && static_cast<int32_t>(now - l.at) > 0)
        l.at = now;
      if (l.waiting && elapsed(now, l.asked_at) >= this->wait_ms_)
        l.waiting = false;
      if (l.resting && static_cast<int32_t>(now - l.rest_until) >= 0)
        l.resting = false;
    }
  }
  // The lights to ask about now, at most `max`; 0 = nothing to do. asked() must follow when the query went out.
  // `skip(id)`: not now, for a reason only the caller knows. Such a lamp keeps its turn from nobody.
  uint8_t next(uint32_t now, uint8_t *out, uint8_t max) {
    return this->next(now, out, max, [](uint8_t) { return false; });
  }
  template<typename Skip> uint8_t next(uint32_t now, uint8_t *out, uint8_t max, const Skip &skip) {
    this->loop(now);
    // One query at a time: its answers first. A lamp known not to answer holds nobody up.
    for (const auto &l : this->lights_)
      if (l.waiting && l.misses < SILENT && elapsed(now, l.asked_at) < this->wait_ms_)
        return 0;
    uint8_t n = 0, low = 0, high = 0;
    auto take = [&](uint8_t id) {
      const uint8_t lo = n == 0 ? id : std::min(low, id), hi = n == 0 ? id : std::max(high, id);
      if (n >= max || hi - lo >= SPAN)
        return false;
      low = lo;
      high = hi;
      out[n++] = id;
      return true;
    };
    for (const auto &l : this->lights_)
      if (l.due && static_cast<int32_t>(now - l.at) >= 0 && n < max && !skip(l.id))
        take(l.id);  // one that doesn't fit is asked next
    if (n > 0 || this->poll_ms_ == 0 || this->lights_.empty())
      return n;
    if ((this->any_query_ && elapsed(now, this->query_at_) < this->poll_ms_) ||
        this->any_command_)
      return 0;
    for (size_t i = 0; i < this->lights_.size() && n < POLL_LIGHTS; i++) {
      const Light &l = this->lights_[(this->turn_ + i) % this->lights_.size()];
      if (!l.resting && !skip(l.id) && !take(l.id))
        break;  // the next turn starts with it
    }
    return n;
  }
  void asked(const uint8_t *ids, uint8_t count, uint32_t now) {
    this->any_query_ = true;
    this->query_at_ = now;
    for (uint8_t i = 0; i < count; i++)
      for (size_t k = 0; k < this->lights_.size(); k++) {
        Light &l = this->lights_[k];
        if (l.id != ids[i])
          continue;
        const bool was_silent = l.misses >= SILENT;
        if (l.misses < 255)
          l.misses++;  // until an answer comes
        l.asked = l.waiting = true;
        l.asked_at = now;
        // Silent: its turn is skipped for twice the poll interval, then 4 times, 8 times...
        l.resting = l.misses >= SILENT && this->poll_ms_ != 0;
        if (l.resting)
          l.rest_until = now + this->rest_ms_(l.misses - SILENT + 1);
        if (l.due) {
          l.at = now + RETRY_MS;
          if (++l.tries >= TRIES || was_silent)
            l.due = false;
        } else {
          this->turn_ = (k + 1) % this->lights_.size();
        }
      }
  }
  // The latest question went out less than `ms` ago.
  bool asked_within(uint32_t ms, uint32_t now) const { return this->any_query_ && elapsed(now, this->query_at_) < ms; }
  // The secondary refused the query or never confirmed it: the lamps were not asked. Counted like a silent lamp
  // otherwise.
  void not_asked(uint32_t now) {
    for (auto &l : this->lights_)
      if (l.waiting && l.asked_at == this->query_at_) {
        l.waiting = l.asked = l.resting = false;
        if (l.misses > 0)
          l.misses--;
        l.due = true;
        l.at = now + RETRY_MS;
        if (l.tries > 0)
          l.tries--;
      }
  }

 protected:
  struct Light {
    uint8_t id{0}, tries{0}, misses{0};
    bool due{false}, asked{false}, waiting{false}, resting{false};
    bool heard{false};  // answered since the last command, or its last resend
    uint32_t at{0}, asked_at{0}, rest_until{0};
  };
  uint32_t rest_ms_(uint8_t doublings) const {
    const uint32_t most = std::max<uint32_t>(REST_MAX_MS, this->poll_ms_);
    uint32_t ms = this->poll_ms_;
    while (doublings-- > 0 && ms < most)
      ms *= 2;
    return std::min(ms, most);
  }
  const Light *find_(uint8_t id) const {
    for (const auto &l : this->lights_)
      if (l.id == id)
        return &l;
    return nullptr;
  }
  std::vector<Light> lights_;
  size_t turn_{0};
  uint32_t settle_ms_{5000}, poll_ms_{0}, wait_ms_{WAIT_MS}, command_at_{0}, query_at_{0};
  bool any_command_{false};  // in the last IDLE_MS
  bool any_query_{false};
};

}  // namespace fastcon
}  // namespace esphome
