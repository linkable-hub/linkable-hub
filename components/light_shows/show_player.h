// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Plays a light show on FastCon lamps (docs/SHOWS.md). No radio and no ESPHome: it is asked for one frame at a time and
// answers with what the lamps should get at that moment. So a busy radio makes a show coarser, never late, and when it
// stops nothing is left to send but the restore.
#pragma once
#include <array>
#include <cstdint>
#include <utility>
#include <vector>
#include "show_format.h"

namespace esphome {
namespace light_shows {

enum class LampType : uint8_t { RGBW = 0, RGB, CCT, DIMMABLE };

// The light data of a FastCon command: 1 or 6 bytes, or none (n = 0: not known).
struct Data {
  uint8_t n{0};
  std::array<uint8_t, 6> d{};
  bool operator==(const Data &o) const { return n == o.n && d == o.d; }
  bool operator!=(const Data &o) const { return !(*this == o); }
};

struct Frame {
  enum Kind : uint8_t { LAMP, SELECT, GROUP } kind{LAMP};
  std::vector<uint8_t> ids;  // the lamp, or the lamps of the group in order
  uint16_t type{0};
  Data data;  // not for SELECT
};

class ShowPlayer {
 public:
  static constexpr uint32_t FRAME_MS = 50;  // 20 commands a second at most
  static constexpr uint8_t COPIES = 3;      // of a value that stays, because lamps miss some
  static constexpr size_t GROUP_MIN = 3;    // below that, one command per lamp is no more than a selector and a command
  static constexpr unsigned GROUP_SPAN = 104;
  static constexpr uint32_t DIM_MS = 900, RISE_MS = 1400, OUT_MS = 900;
  static constexpr uint32_t SETTLE_MS = 500;       // about what the white at the start takes until all lamps have it
  static constexpr uint32_t SETTLE_MAX_MS = 4000;  // the start goes on without lamps that get no turn
  static constexpr uint8_t LAMPS_MAX = 64;
  // The selector is repeated this often while the same lamps stay selected: a lamp that missed all the first ones would
  // follow (or, if it was named, miss) every shared command until others are selected.
  static constexpr uint32_t SELECT_AGAIN_MS = 5000;
  static constexpr uint32_t FAST_CHASE_MS = 200;  // below this a repeat would cost a move
  static constexpr uint32_t STEP_START_MS = 150;  // the first changes of a step don't wait for that

  enum class Phase : uint8_t { OFF, DIM, WHITE, RISE, PLAY, OUT, RESTORE };

  struct Lamp {
    uint8_t id{0};
    LampType type{LampType::RGBW};
    uint16_t type_code{0};  // the app's device type; 0: no shared command
    uint8_t key{0};         // lamps on different mesh keys can't share a command
  };

  // In the order in which a show runs along them.
  void set_lamps(const std::vector<Lamp> &lamps);
  const std::vector<Lamp> &lamps() const { return this->lamps_; }
  void set_lamp(uint8_t index, uint16_t type_code, uint8_t key);  // before start()
  // Without it, or if none of its lamps is chosen: every other lamp of the show is A, the rest B, and the first the accent.
  void set_part(Part part, const std::vector<uint8_t> &indexes) { this->parts_[static_cast<size_t>(part)] = indexes; }
  void set_selects(uint8_t n) { this->selects_ = n < 1 ? 1 : n; }

  // What the lamp showed without the show, also while one runs: that is what it gets back at the end.
  void set_before(uint8_t index, const Data &data) { this->before_[index] = data; }
  const Data &before(uint8_t index) const { return this->before_[index]; }

  // Plays until the show ends, or `max_ms` is over, or stop(). Also changes to another show. `chosen`: the lamps that take
  // part (indexes, in any order; none = all). Lamps of a show before it that are not chosen get back what they had.
  void start(const Show &show, uint32_t now, uint32_t max_ms, uint32_t seed, const std::vector<uint8_t> &chosen = {});
  // Ends the show now and gives the lamps back.
  void stop(uint32_t now);
  // The lamps keep the picture they have and the time of the show stands still until resume(). False if there is nothing to
  // pause: no show, paused already, or it is ending. stop() and start() work as without a pause.
  bool pause(uint32_t now);
  bool resume(uint32_t now);
  bool paused() const { return this->paused_; }
  // Since the start, without pauses.
  uint32_t elapsed(uint32_t now) const { return this->running() ? this->clock_(now) - this->start_at_ : 0; }
  // How long a show takes on these lamps (none = all), about: lamps that are slow to start can add a little. 0 = until stopped.
  uint32_t length_ms(const Show &show, const std::vector<uint8_t> &chosen = {}) const;
  // Only gives these lamps back (after a restart in the middle of a show).
  void restore(uint32_t now, const std::vector<uint8_t> &lamps);
  // Ends without giving anything back.
  void drop() {
    this->phase_ = Phase::OFF;
    this->paused_ = false;
  }
  // Someone else commanded this lamp: it is out of the show and keeps what it got.
  void release(uint8_t index);
  // Not in the show: never was, taken by someone else, or given back already.
  bool released(uint8_t index) const { return this->state_[index].released; }
  // Of the show before, and still being given back beside this one.
  bool leaving(uint8_t index) const { return this->state_[index].leaving; }
  // The lamps given back beside a show since the last call.
  std::vector<uint8_t> take_given_back() { return std::exchange(this->given_back_, {}); }
  // Other lamps may have been selected since.
  void selection_lost() { this->selects_sent_ = 0; }

  // Time passes, whether or not the radio has room.
  void tick(uint32_t now);
  bool next(uint32_t now, Frame &out);
  void sent(uint32_t now);

  Phase phase() const { return this->phase_; }
  bool running() const { return this->phase_ != Phase::OFF; }

 protected:
  struct Look {
    float eye{1};  // brightness as the eye sees it, 0..1
    Color color{Color::WHITE, 0, 0, 0};
  };
  struct State {
    Look from;             // at the start of the step
    Data sent;             // n = 0: nothing yet
    uint8_t copies{0};     // of that
    uint8_t power{0};      // power commands still to send
    uint32_t turn{0};      // the number of its last frame: who waited longest goes first
    bool released{false};
    bool leaving{false};
  };

  using Parts = std::array<std::vector<uint8_t>, PARTS>;

  void enter_(Phase phase, uint32_t now);
  // The time of the show. The radio's own times (frame_at_, selected_at_) go on during a pause.
  uint32_t clock_(uint32_t now) const { return this->paused_ ? this->paused_at_ : now; }
  void begin_step_(uint32_t at);
  void next_step_();
  static uint32_t step_ms_(const Step &s, const Parts &parts);
  uint32_t step_ms_() const { return step_ms_(this->show_.steps[this->step_], this->playing_); }
  int place_(uint8_t index) const;  // in the step's part, -1 if not in it
  Look look_(uint8_t index, uint32_t t) const;
  Data data_(const Lamp &lamp, const Look &look) const;
  Data level_data_(const Lamp &lamp, uint8_t level) const;
  Data want_(uint8_t index, uint32_t now) const;
  bool settled_(uint32_t now) const;
  bool select_again_(uint32_t now) const;
  bool can_share_(const std::vector<uint8_t> &group, uint32_t now) const;
  bool same_group_(uint8_t a, uint8_t b) const { return this->group_[a] != 0 && this->group_[a] == this->group_[b]; }
  void make_groups_();
  Parts parts_of_(const std::vector<bool> &chosen) const;
  uint8_t level_of_(uint8_t index) const;
  bool off_(uint8_t index) const;
  bool needs_power_(uint8_t index) const;
  uint32_t random_();

  std::vector<Lamp> lamps_;
  Parts parts_;    // as set
  Parts playing_;  // of the chosen lamps
  std::vector<bool> chosen_;
  std::vector<uint8_t> given_back_;
  std::vector<uint8_t> group_;  // lamps with the same number can share a command (0: none)
  std::vector<State> state_;
  std::vector<Data> before_;
  std::vector<uint8_t> pick_;  // the color each lamp stops at (LAND)
  Show show_;
  Phase phase_{Phase::OFF};
  uint32_t phase_at_{0};
  uint32_t start_at_{0}, max_ms_{0};
  bool paused_{false};
  uint32_t paused_at_{0};
  uint8_t dim_from_{127};
  size_t step_{0};
  uint32_t step_at_{0};
  uint16_t round_{0};
  float hue_{0};  // at the start of the step, 0..1
  uint32_t random_state_{1};

  bool frame_seen_{false};
  uint32_t frame_at_{0};
  uint32_t frames_{0};     // sent so far
  uint8_t since_copy_{0};  // new values since the last repeated one
  uint8_t selects_{3};
  std::vector<uint8_t> selected_;  // indexes, in the order of their IDs
  bool select_unused_{false};      // the last selector had no command yet
  uint8_t selects_sent_{0};        // selectors in a row for them, at most selects_
  uint32_t selected_at_{0};        // the last of them
  // The frame next() showed.
  struct Ready {
    Frame::Kind kind{Frame::LAMP};
    std::vector<uint8_t> lamps;
    Data data;
    bool copy{false};
  } ready_;
};

}  // namespace light_shows
}  // namespace esphome
