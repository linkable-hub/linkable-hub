// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
// The packets waiting to be advertised, and which one goes next.
//
// The brMesh app replaces whatever it is advertising as soon as a newer command is sent, so lamps only ever see
// the latest state. This queue does the same per target (light ID, group or broadcast): every write_state() call
// becomes one "submission", a newer submission for the same target cancels the repeats of older ones, and targets
// are served round-robin so one busy light cannot starve the others. Each submission is repeated to make up for
// advertisements the lamps miss.
//
// Commands reach a light through several targets (its own, a temporary group, a batch, ...). A new command also ends
// the older ones for its lights on every other target: their repeats are dropped, and what still has to go out (a
// power-on, or a group's state for its other lights) goes out once, before the new command.
//
// It knows nothing about the radio, keys or frame contents. Every public method takes the lock itself, so the
// test functions passed in (FrameTest, TargetTest) must not call back into the queue.
#pragma once
#include <array>
#include <bitset>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <vector>

namespace esphome {
namespace fastcon {

class CommandQueue {
 public:
  using Frame = std::vector<uint8_t>;
  using FrameTest = std::function<bool(const Frame &)>;
  using TargetTest = std::function<bool(uint32_t)>;
  using Lights = std::bitset<256>;  // light IDs; bit 0 = a stored group or the whole mesh, i.e. unknown lights

  // A temporary group's selector: the frame that says which lamps are in the group. A lamp stays in it until it hears a
  // selector that does not name it, so a lamp that missed one would follow the next group's command, and a lamp that
  // missed the one that names it would miss the command. The queue sends a selector again until every lamp has had
  // `selects` in a row that say the same about it (set_selects).
  struct Selector {
    Lights keyed;        // the lights that can read it: those on its key
    Lights named;        // the lights it puts in the group
    bool direct{false};  // sent with forward=0: lamps out of the bridge's own range don't get it
    bool repeat{true};   // false: only counted, never sent again (diagnostics)
  };
  struct Packet {
    Frame data;
    bool required{false};
    bool sent{false};
    std::vector<uint8_t> lights;
    std::shared_ptr<const Selector> selector{};
  };
  // A temporary group from lamp_set or a group light: its lights and state, so it can be cancelled for some of them
  // only. The queue keeps it with the submission and hands it back from cancel().
  struct Group {
    std::vector<uint8_t> ids;
    std::vector<uint8_t> power;  // of those, the lights that get the power command first
    Frame state;                 // the light data all of them get
    uint16_t device_type{0};
    bool power_only{false};      // the state is out of date: only the power command is still needed
    uint8_t stored_group{0};     // the group stored in all these lamps, used instead of a selector (0 = none)
  };
  // What cancel() took out for all its lights although only some were cancelled.
  struct Rest {
    std::shared_ptr<Group> group;
    uint32_t order;  // its place among all submissions, for insert()
  };

  // Targets of query retries and routine questions (0x10000 above the base): sent only when no other target has packets,
  // never counted toward the bound.
  static constexpr uint32_t RETRY_TARGET_BASE = 0x200000;
  static bool is_retry_target(uint32_t target) {
    return target >= RETRY_TARGET_BASE && target <= RETRY_TARGET_BASE + 0x10000;
  }

  // Packets kept at most, not counting query retries. Past it old submissions are dropped, except the one being sent:
  // that only goes past twice the bound. Every target's newest submission always stays, and so does a light's unsent
  // power-on whose newer state is waiting (past twice the bound: only one per light), so many targets at once can exceed both.
  void set_max_size(size_t size) {
    std::lock_guard<std::mutex> lock(this->mutex_);
    this->max_size_ = size;
  }

  // Queues one packet. Packets pushed for the same target and owner before the next next_tick() form one
  // submission and are sent in order; a later one replaces it (owner 0 = the target). Submissions of other owners
  // are kept: with all their repeats if they command other lights only, else sent once. `required` packets not sent yet survive being replaced. `lights` = the light IDs the
  // packet commands (0 = every light). Returns those that had no command yet in this tick.
  // With `replaces`, the packet replaces the state of those lights (false: it changes a lamp's settings, not its
  // light). `group`: the temporary group it belongs to; `selector`: set if it is that group's selector.
  // `asks`: it is a question to these lights (bit 0 = all). The bridge listens for a while after each question and sends
  // nothing, so a question never goes between a temporary group's selector and its command: once the group has begun, it
  // waits until all the group's packets went out once. A question to one of the group's lamps also waits for a group that
  // has not begun, also one that needs no selector (stored_group). Commands never wait for questions.
  std::vector<uint8_t> push(uint32_t target, const Frame &data, bool required, uint32_t owner,
                            std::vector<uint8_t> &&lights, uint8_t repeats, bool replaces = true,
                            const std::shared_ptr<Group> &group = nullptr,
                            const std::shared_ptr<const Selector> &selector = nullptr, const Lights *asks = nullptr);
  // How many selectors in a row a light must have had that name it, or leave it out, before a group's command goes out
  // (1 = never repeat one).
  void set_selects(uint8_t n) {
    std::lock_guard<std::mutex> lock(this->mutex_);
    this->selects_ = n < 1 ? 1 : n > SELECTS_MAX ? SELECTS_MAX : n;
  }
  static constexpr uint8_t SELECTS_MAX = 5;
  // Everything pushed from here on starts new submissions. Must be called before every peek() or pop(), as loop() does: a
  // packet pushed after its submission went out, in the same tick, would count as sent.
  void next_tick();
  // The time push() notes for drop_stale().
  void set_now(uint32_t now) {
    std::lock_guard<std::mutex> lock(this->mutex_);
    this->now_ = now;
  }
  // The newest command for these lights switches them off or brings its own power command: power commands left over
  // from older ones, for no other light, are not needed any more. Older = queued up to `mark`, last_order() from before
  // that command: a handler it called may have queued newer ones.
  void drop_older_power(const std::vector<uint8_t> &lights, uint32_t mark);
  uint32_t last_order() const {
    std::lock_guard<std::mutex> lock(this->mutex_);
    return this->order_;
  }
  // Drops what sets no light's state (settings, questions, pairing, the clock) and was queued more than `max_age_ms`
  // before `now`. Returns the targets.
  std::vector<uint32_t> drop_stale(uint32_t now, uint32_t max_age_ms);
  // Takes the next packet to advertise at `now`; false if there is none (`out` and `target` are then left alone).
  // With `only` set, just targets whose next packet passes it, and retries, may go.
  bool pop(Frame &out, uint32_t &target, uint32_t now, const FrameTest &only = nullptr);

  // pop() in two steps, for a radio that may refuse: peek() shows the next packet, sent() counts it as on air. Without
  // sent(), the packet stays next in line.
  bool peek(Frame &out, uint32_t &target, const FrameTest &only = nullptr);
  void sent(uint32_t now);
  // A temporary group's selector went on air without this queue (a light show's).
  void note_selector(const Selector &selector) {
    std::lock_guard<std::mutex> lock(this->mutex_);
    this->note_selector_(selector);
  }

  // The lights whose power command (or group selector) push() dropped unsent to stay within the bound, since the last
  // call. Those lamps may still be off.
  Lights take_dropped();

  void clear();
  // Drops every packet of the matching targets; the others keep their turn.
  void remove_targets(const TargetTest &match);
  // Drops every submission of `target`, and those of any target that consist of just this frame.
  // With `shared`, also out of a submission that holds other frames as well (a question asked under several keys).
  void remove_question(uint32_t target, const Frame &frame, bool shared = false);
  // Another bridge commands these lights now: nothing queued for them may still go out. A temporary group that also
  // has other lights and has not gone out yet is taken out too and returned, newest first; the caller builds a
  // smaller one and puts it back with insert(). {0} says nothing about which lights, so commands that have not gone
  // out yet still go out, once.
  std::vector<Rest> cancel(const Lights &lights);
  // Puts a submission in its place by `order`. `power_only`: it holds only power commands (and their selector), whose
  // newer state is queued already.
  void insert(uint32_t target, uint32_t owner, std::vector<Packet> &&packets, uint8_t repeats, uint32_t order,
              bool power_only, const std::shared_ptr<Group> &group);
  // A submission newer than `order` replaces this light's state.
  bool newer_queued(uint8_t id, uint32_t order) const;

  bool empty() const;
  size_t size() const;  // packets left in the current round of every submission
  // A packet of a target other than a query retry is waiting; with `skip`, one that does not pass it.
  bool others_waiting() const;
  bool others_waiting_except(const FrameTest &skip) const;
  // Such a packet whose submission has not gone out once yet.
  bool unsent_waiting_except(const FrameTest &skip) const;
  bool contains(const Frame &frame) const;
  // A packet naming this light has not been sent at all yet.
  bool unsent_for_light(uint8_t id) const;
  // The same for a required one that is no selector: its power command.
  bool power_unsent_for_light(uint8_t id) const;

  static constexpr uint32_t OLD_MS = 24 * 3600000u;
  void forget_old(uint32_t now);  // every OLD_MS
  // A command for this light (or for every light) is still queued, or went on air less than `hold_ms` ago.
  bool light_recently_commanded(uint8_t id, uint32_t now, uint32_t hold_ms) const;
  bool light_aired(uint8_t id) const {
    std::lock_guard<std::mutex> lock(this->mutex_);
    return this->light_aired_[id];
  }
  uint32_t light_air_at(uint8_t id) const {
    std::lock_guard<std::mutex> lock(this->mutex_);
    return this->light_air_at_[id];
  }
  // Its power command went on air less than `ms` ago.
  bool light_powered_within(uint8_t id, uint32_t now, uint32_t ms) const {
    std::lock_guard<std::mutex> lock(this->mutex_);
    return this->light_powered_[id] && now - this->light_power_at_[id] < ms;
  }
  // A command for this light went on air at or after `since`.
  bool light_aired_since(uint8_t id, uint32_t since) const {
    std::lock_guard<std::mutex> lock(this->mutex_);
    return this->light_aired_[id] && static_cast<int32_t>(this->light_air_at_[id] - since) >= 0;
  }

 protected:
  struct Submission {
    uint32_t owner{0};
    std::vector<Packet> packets;
    size_t cursor{0};
    uint8_t rounds_left{1};
    bool selecting{false};  // the selector at `cursor` went out, and has to again
    bool first_pass_done{false};
    bool leftover{false};  // cut down to its unsent required packets by a newer command for its lights
    uint32_t order{0};     // when it was queued, across all targets
    uint32_t tick{0};      // the next_tick() period it was queued in
    uint32_t queued_at{0};
    Lights lights{};       // the lights whose state its packets replace
    bool question{false};
    Lights asks{};         // the lights a question asks; bit 0 = all
    std::shared_ptr<Group> group{};
    bool started() const { return cursor != 0 || selecting; }  // in the middle of a round
  };
  struct Slot {
    uint32_t target{0};
    uint32_t tick{0};
    std::deque<Submission> submissions;
  };

  // All of these are called with the lock held.
  void supersede_(Slot &slot, uint32_t owner);
  void end_repeats_(Slot &slot, const Lights &lights);
  // The same for the other targets, by light.
  void supersede_elsewhere_(uint32_t target, const Lights &lights);
  // Two group or whole-mesh commands (bit 0) may address different groups: those leave each other alone.
  static bool overlap_(Lights a, Lights b);
  // The slot with an older submission for one of the same lights, which must go first; `idx` itself if there is none.
  size_t waits_for_(size_t idx) const;
  // A question that has to wait for a temporary group (see push()).
  bool held_by_group_(const Submission &sub) const;
  // A newer command for one of its lights is queued, or one for unknown lights. Then it must not repeat: the lights would go
  // back to the older state, and waits_for_() could wait in a circle (a newer submission of its target goes before its
  // repeats, waits for the newer command, and that for these repeats).
  bool newer_overlaps_(const Submission &sub) const;
  bool newer_elsewhere_(const Slot &slot, const Lights &lights) const;
  void trim_();
  void drop_empty_();
  // Drops one old submission and takes its packets off `total`; false if there is none to drop.
  bool drop_one_(size_t &total, bool any);
  bool erase_slots_(const TargetTest &match);
  // Cuts a submission down to its required packets that were never sent, to go out once. False if none.
  static bool keep_unsent_required_(Submission &sub);
  // Counts a selector that went on air; true if it has to go out again before its command.
  bool note_selector_(const Selector &selector);

  std::vector<Slot> slots_;
  size_t next_slot_{0};
  uint32_t tick_{1};
  uint32_t now_{0};
  uint32_t order_{0};
  bool peeked_{false};  // peek() showed a packet that sent() may still count
  uint32_t peeked_target_{0};
  uint32_t peeked_order_{0};
  size_t max_size_{100};
  Lights dropped_{};
  // The selectors in a row that named a light, or that left it out: all of them, and the relayed ones. 0 after a start:
  // any lamp may still be in the group.
  struct Selected {
    bool named{false};
    uint8_t any{0}, relayed{0};
    bool far{true};  // a relayed selector named it (or nobody knows) and too few relayed ones have left it out since
  };
  std::array<Selected, 256> selected_{};
  uint8_t selects_{3};
  std::array<uint32_t, 256> light_notified_tick_{};
  std::array<uint32_t, 256> light_air_at_{};  // millis() a command for the light last went on air
  std::array<bool, 256> light_aired_{};
  std::array<uint32_t, 256> light_power_at_{};  // the same for a required packet that is no selector: the power command
  Lights light_powered_{};
  mutable std::mutex mutex_;
};

}  // namespace fastcon
}  // namespace esphome
