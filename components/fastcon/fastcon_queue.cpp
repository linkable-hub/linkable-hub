// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
#include "fastcon_queue.h"
#include <algorithm>
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.queue";
static constexpr uint32_t NO_TARGET = 0xFFFFFFFF;  // no command uses it

std::vector<uint8_t> CommandQueue::push(uint32_t target, const Frame &data, bool required, uint32_t owner,
                                        std::vector<uint8_t> &&lights, uint8_t repeats, bool replaces,
                                        const std::shared_ptr<Group> &group,
                                        const std::shared_ptr<const Selector> &selector, const Lights *asks) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  std::vector<uint8_t> first;
  for (uint8_t id : lights)
    if (this->light_notified_tick_[id] != this->tick_) {
      this->light_notified_tick_[id] = this->tick_;
      first.push_back(id);
    }
  if (owner == 0)
    owner = target;
  Lights commands;
  if (replaces)
    for (uint8_t id : lights)
      commands.set(id);
  if (commands.any())
    this->supersede_elsewhere_(target, commands);

  auto it = std::find_if(this->slots_.begin(), this->slots_.end(),
                         [target](const Slot &s) { return s.target == target; });
  if (it == this->slots_.end()) {
    this->slots_.push_back(Slot{target, 0, {}});
    it = this->slots_.end() - 1;
  }
  Slot &slot = *it;
  if (slot.tick != this->tick_ || slot.submissions.empty() || slot.submissions.back().owner != owner ||
      this->newer_elsewhere_(slot, commands)) {
    this->supersede_(slot, owner);
    Submission fresh;
    fresh.owner = owner;
    fresh.order = ++this->order_;
    fresh.tick = this->tick_;
    fresh.queued_at = this->now_;
    slot.submissions.push_back(std::move(fresh));
    slot.tick = this->tick_;
  }
  this->end_repeats_(slot, commands);
  Submission &sub = slot.submissions.back();
  sub.lights |= commands;
  // A handler called between two packets of a submission may have commanded a light of the first one.
  sub.rounds_left = this->newer_overlaps_(sub) ? 1 : repeats;
  if (asks != nullptr) {
    sub.question = true;
    sub.asks |= *asks;
  }
  // The same group again in this tick: an unsent power command stays in the submission, so the group keeps it too.
  if (sub.group != nullptr && group != nullptr && sub.group != group)
    for (uint8_t id : sub.group->power)
      if (std::find(group->power.begin(), group->power.end(), id) == group->power.end())
        group->power.push_back(id);
  sub.group = group;
  // A second state for the same lights in the same tick replaces the first, or both would repeat in turn.
  if (!required && commands.any() && !commands[0] && !sub.started())
    sub.packets.erase(std::remove_if(sub.packets.begin(), sub.packets.end(),
                                     [&](const Packet &p) { return !p.required && p.lights == lights; }),
                      sub.packets.end());
  sub.packets.push_back(Packet{data, required, false, std::move(lights), selector});
  this->trim_();
  return first;
}

void CommandQueue::end_repeats_(Slot &slot, const Lights &lights) {
  // Older submissions of other owners stay ahead of the newest one. Those that command one of its lights are not
  // repeated any more, or the light would go back to the older state; the others keep their repeats. Called for every
  // packet: the packets of one submission can be for different lights (a group split by key).
  for (size_t i = 0; i + 1 < slot.submissions.size();) {
    Submission &sub = slot.submissions[i];
    const bool together = sub.lights.none() && lights.none() && sub.tick == this->tick_;  // several questions at once
    const bool apart = together || (sub.lights.any() && lights.any() && !sub.lights[0] && !lights[0] &&
                                    !overlap_(sub.lights, lights));
    if (!apart && sub.first_pass_done && !sub.started()) {
      slot.submissions.erase(slot.submissions.begin() + i);
      continue;
    }
    if (!apart)
      sub.rounds_left = 1;
    i++;
  }
}

void CommandQueue::supersede_(Slot &slot, uint32_t owner) {
  // A new state from this owner. Its older submissions are superseded: drop them, unless one still
  // holds a required packet that has not been sent yet. Those are kept but sent only once. Other owners' submissions:
  // end_repeats_.
  std::deque<Submission> kept;
  for (auto &sub : slot.submissions) {
    if (sub.owner != owner) {
      kept.push_back(std::move(sub));
      continue;
    }
    // Keep only its required packets that have not gone out yet (power-on, group selectors), in order, once.
    // Its state packets are superseded by the new submission, which carries the new state for every lamp
    // (and, for a group split by key, every key group), so they are not sent stale.
    if (keep_unsent_required_(sub)) {
      sub.leftover = true;
      kept.push_back(std::move(sub));
    }
  }
  slot.submissions = std::move(kept);
}

bool CommandQueue::overlap_(Lights a, Lights b) {
  const bool any_a = a[0], any_b = b[0];
  a.reset(0);
  b.reset(0);
  return (a & b).any() || (any_a && b.any()) || (any_b && a.any());
}

void CommandQueue::supersede_elsewhere_(uint32_t target, const Lights &lights) {
  for (auto &slot : this->slots_) {
    if (slot.target == target)
      continue;  // its own target: supersede_ does this per owner
    for (size_t i = 0; i < slot.submissions.size();) {
      Submission &sub = slot.submissions[i];
      if (!overlap_(sub.lights, lights)) {  // queries and pairing command no light
        i++;
        continue;
      }
      bool drop = sub.first_pass_done && !sub.started();  // sent completely: only repeats are left
      // All its lights get the new command: only a required packet that has not gone out is still needed. Bit 0 says
      // nothing about which lights, so such a command replaces nothing completely.
      if (!drop && !lights[0] && (sub.lights & ~lights).none()) {
        drop = !keep_unsent_required_(sub);
        sub.leftover = true;  // a light's own power-on: trim_ protects it once a newer state is queued behind it
      }
      if (drop) {
        slot.submissions.erase(slot.submissions.begin() + i);
        continue;
      }
      sub.rounds_left = 1;
      i++;
    }
  }
}

size_t CommandQueue::waits_for_(size_t idx) const {
  const Submission &sub = this->slots_[idx].submissions.front();
  if (sub.lights.any())
    for (size_t i = 0; i < this->slots_.size(); i++)
      if (i != idx)
        for (const auto &other : this->slots_[i].submissions)
          if (static_cast<int32_t>(other.order - sub.order) < 0 && overlap_(other.lights, sub.lights))
            return i;
  return idx;
}

bool CommandQueue::held_by_group_(const Submission &sub) const {
  if (!sub.question)
    return false;
  for (const auto &slot : this->slots_)
    for (const auto &group : slot.submissions) {
      if (group.first_pass_done)
        continue;
      const bool overlaps = overlap_(group.lights, sub.asks);
      if (overlaps && group.group != nullptr && group.group->stored_group != 0)
        return true;
      if ((group.started() || overlaps) &&
          std::any_of(group.packets.begin(), group.packets.end(), [](const Packet &p) { return p.selector != nullptr; }))
        return true;
    }
  return false;
}

bool CommandQueue::newer_overlaps_(const Submission &sub) const {
  for (const auto &slot : this->slots_)
    for (const auto &other : slot.submissions)
      if (static_cast<int32_t>(other.order - sub.order) > 0 && overlap_(other.lights, sub.lights))
        return true;
  return false;
}

bool CommandQueue::newer_elsewhere_(const Slot &slot, const Lights &lights) const {
  for (const auto &s : this->slots_)
    if (&s != &slot)
      for (const auto &other : s.submissions)
        if (static_cast<int32_t>(other.order - slot.submissions.back().order) > 0 && overlap_(other.lights, lights))
          return true;
  return false;
}

std::vector<CommandQueue::Rest> CommandQueue::cancel(const Lights &lights) {
  std::vector<Rest> rest;
  std::lock_guard<std::mutex> lock(this->mutex_);
  if (!lights[0]) {
    // Nothing puts this bridge's frames in order with the other one's, so nothing for these lights may still go out.
    for (auto &slot : this->slots_)
      for (size_t i = 0; i < slot.submissions.size();) {
        const Submission &sub = slot.submissions[i];
        const bool covered = sub.lights.any() && (sub.lights & ~lights).none();
        const bool part = sub.group != nullptr && (sub.lights & lights).any();
        if (!covered && !part) {
          i++;
          continue;
        }
        if (!covered && !sub.first_pass_done)
          rest.push_back(Rest{sub.group, sub.order});
        slot.submissions.erase(slot.submissions.begin() + i);
      }
  }
  this->supersede_elsewhere_(NO_TARGET, lights);  // the rest: batches, and commands for unknown lights
  // Newest first, so each one put back sees what is newer than it.
  std::sort(rest.begin(), rest.end(),
            [](const Rest &a, const Rest &b) { return static_cast<int32_t>(a.order - b.order) > 0; });
  return rest;
}

void CommandQueue::drop_older_power(const std::vector<uint8_t> &lights, uint32_t mark) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  Lights covered;
  for (uint8_t id : lights)
    covered.set(id);
  for (auto &slot : this->slots_)
    slot.submissions.erase(std::remove_if(slot.submissions.begin(), slot.submissions.end(),
                                          [&](const Submission &sub) {
                                            return sub.leftover && static_cast<int32_t>(sub.order - mark) <= 0 &&
                                                   sub.lights.any() && (sub.lights & ~covered).none();
                                          }),
                           slot.submissions.end());
}

std::vector<uint32_t> CommandQueue::drop_stale(uint32_t now, uint32_t max_age_ms) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  std::vector<uint32_t> targets;
  for (auto &slot : this->slots_)
    slot.submissions.erase(std::remove_if(slot.submissions.begin(), slot.submissions.end(),
                                          [&](const Submission &sub) {
                                            const bool old = sub.lights.none() && now - sub.queued_at > max_age_ms;
                                            if (old)
                                              targets.push_back(slot.target);
                                            return old;
                                          }),
                           slot.submissions.end());
  return targets;
}

CommandQueue::Lights CommandQueue::take_dropped() {
  std::lock_guard<std::mutex> lock(this->mutex_);
  const Lights dropped = this->dropped_;
  this->dropped_.reset();
  return dropped;
}

bool CommandQueue::newer_queued(uint8_t id, uint32_t order) const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (const auto &slot : this->slots_)
    for (const auto &sub : slot.submissions)
      if (sub.lights[id] && static_cast<int32_t>(sub.order - order) > 0)
        return true;
  return false;
}

void CommandQueue::insert(uint32_t target, uint32_t owner, std::vector<Packet> &&packets, uint8_t repeats,
                          uint32_t order, bool power_only, const std::shared_ptr<Group> &group) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  Submission sub;
  sub.owner = owner;
  sub.rounds_left = repeats;
  sub.leftover = power_only;
  sub.order = order;
  sub.group = group;
  for (const auto &p : packets)
    for (uint8_t id : p.lights)
      sub.lights.set(id);
  if (this->newer_overlaps_(sub))
    sub.rounds_left = 1;
  sub.packets = std::move(packets);
  auto it = std::find_if(this->slots_.begin(), this->slots_.end(),
                         [target](const Slot &s) { return s.target == target; });
  if (it == this->slots_.end()) {
    this->slots_.push_back(Slot{target, 0, {}});
    it = this->slots_.end() - 1;
  }
  auto at = it->submissions.begin();
  while (at != it->submissions.end() && static_cast<int32_t>(at->order - order) < 0)
    ++at;
  it->submissions.insert(at, std::move(sub));
}

void CommandQueue::trim_() {
  // Bound memory: if far too much is pending, drop old submissions. Query retries never count
  // toward the bound and are the first thing dropped, so they can never cost a light command a submission.
  size_t total = 0;
  for (auto &s : this->slots_)
    if (!is_retry_target(s.target))
      for (auto &sub : s.submissions)
        total += sub.packets.size();
  if (total <= this->max_size_)
    return;
  if (this->erase_slots_(is_retry_target))
    ESP_LOGW(TAG, "Too many pending commands, dropped the queued query retries");
  while (total > this->max_size_ && this->drop_one_(total, false)) {
  }
  // What drop_one_ protects may take the queue to twice the bound, then they go as well.
  while (total > 2 * this->max_size_ && this->drop_one_(total, true)) {
  }
}

bool CommandQueue::drop_one_(size_t &total, bool any) {
  // Always a whole submission: a group's selector without its state would only cost air time. Never a target's
  // newest one, nor a light's last unsent power-on whose newer state is the target's newest submission: without it the
  // lamp stays off. Submissions with only repeats left go first, then the oldest of the target with the most. A submission
  // being sent is kept unless `any`. Other targets (above 255: groups, SDK commands) get no such protection for their
  // power-ons; their oldest go first.
  Slot *from = nullptr;
  size_t at = 0;
  bool from_done = false;
  for (auto &slot : this->slots_) {
    if (slot.submissions.empty())
      continue;
    size_t newest = 0;  // not always the last one: pop() moves one with repeats left behind the others
    for (size_t i = 1; i < slot.submissions.size(); i++)
      if (static_cast<int32_t>(slot.submissions[i].order - slot.submissions[newest].order) > 0)
        newest = i;
    for (size_t i = 0; i < slot.submissions.size(); i++) {
      if (i == newest)
        continue;
      const Submission &sub = slot.submissions[i];
      const bool done = sub.first_pass_done;
      // Switched off and on several times meanwhile: past twice the bound one power-on is enough.
      const bool power_again = any && i + 1 < newest && slot.submissions[i + 1].leftover;
      const bool newer_stays =
          slot.target <= 255 && sub.owner == slot.target && slot.submissions[newest].owner == sub.owner;
      if (!done && ((sub.leftover && newer_stays && !power_again) || (!any && sub.started())))
        continue;
      if (from == nullptr || (done && !from_done) ||
          (done == from_done && slot.submissions.size() > from->submissions.size())) {
        from = &slot;
        at = i;
        from_done = done;
      }
    }
  }
  if (from == nullptr)
    return false;
  const Submission &gone = from->submissions[at];
  total -= gone.packets.size();
  for (const auto &p : gone.packets)
    if (p.required && !p.sent)
      for (uint8_t id : p.lights)
        if (id != 0 && gone.lights[id])  // not a lamp's settings
          this->dropped_.set(id);
  from->submissions.erase(from->submissions.begin() + at);
  ESP_LOGW(TAG, "Too many pending commands, dropped an old one for target %u", (unsigned) from->target);
  return true;
}

bool CommandQueue::erase_slots_(const TargetTest &match) {
  size_t kept = 0, next = this->next_slot_;
  for (size_t i = 0; i < this->slots_.size(); i++) {
    if (match(this->slots_[i].target)) {
      if (i < this->next_slot_)
        next--;
      continue;
    }
    if (kept != i)
      this->slots_[kept] = std::move(this->slots_[i]);
    kept++;
  }
  const bool erased = kept != this->slots_.size();
  this->slots_.resize(kept);
  this->next_slot_ = next;
  return erased;
}

bool CommandQueue::keep_unsent_required_(Submission &sub) {
  std::vector<Packet> still;
  if (!sub.first_pass_done)
    for (size_t i = sub.cursor; i < sub.packets.size(); i++)
      if (sub.packets[i].required && !sub.packets[i].sent)
        still.push_back(std::move(sub.packets[i]));
  // A selector is only of use to a command after it.
  for (size_t i = still.size(); i-- > 0;)
    if (still[i].selector != nullptr && (i + 1 == still.size() || still[i + 1].selector != nullptr))
      still.erase(still.begin() + i);
  sub.packets = std::move(still);
  sub.cursor = 0;
  sub.selecting = false;
  sub.rounds_left = 1;
  return !sub.packets.empty();
}

void CommandQueue::next_tick() {
  std::lock_guard<std::mutex> lock(this->mutex_);
  if (++this->tick_ == 0)
    this->tick_ = 1;
}

void CommandQueue::drop_empty_() {
  // Drop finished targets.
  for (auto &slot : this->slots_) {
    while (!slot.submissions.empty() && slot.submissions.front().packets.empty())
      slot.submissions.pop_front();
  }
  // Remove empty slots, keeping the round-robin position on the same target.
  size_t kept = 0;
  const size_t old_next = this->next_slot_;
  for (size_t i = 0; i < this->slots_.size(); i++) {
    if (this->slots_[i].submissions.empty()) {
      if (i < old_next && this->next_slot_ > 0)
        this->next_slot_--;
      continue;
    }
    if (kept != i)
      this->slots_[kept] = std::move(this->slots_[i]);
    kept++;
  }
  this->slots_.resize(kept);
}

bool CommandQueue::pop(Frame &out, uint32_t &target, uint32_t now, const FrameTest &only) {
  if (!this->peek(out, target, only))
    return false;
  this->sent(now);
  return true;
}

bool CommandQueue::peek(Frame &out, uint32_t &target, const FrameTest &only) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  this->peeked_ = false;
  this->drop_empty_();
  if (this->slots_.empty())
    return false;
  auto unsent = [](const Submission &sub) { return !sub.first_pass_done; };
  // A submission with only repeats left makes way for one of its target that has not gone out yet.
  for (auto &slot : this->slots_) {
    auto &subs = slot.submissions;
    const auto first = std::find_if(subs.begin(), subs.end(), unsent);
    if (first != subs.end() && std::all_of(subs.begin(), first, [](const Submission &s) { return !s.started(); }))
      std::rotate(subs.begin(), first, subs.end());
  }

  // Round-robin over targets, but every target's first transmission goes before any repeat, so a
  // large change (many lights at once) reaches every lamp once as fast as possible. Query retries go out only
  // when no other target has packets, so they never delay or reorder a command.
  const size_t count = this->slots_.size();
  auto allowed = [&](size_t idx) {
    const Slot &slot = this->slots_[idx];
    if (!only || is_retry_target(slot.target))
      return true;
    const Submission &sub = slot.submissions.front();
    return only(sub.packets[sub.cursor].data);
  };
  bool others = false;
  for (size_t i = 0; i < count; i++)
    others |= !is_retry_target(this->slots_[i].target) && allowed(i);
  auto eligible = [&](size_t idx) {
    return allowed(idx) && (!others || !is_retry_target(this->slots_[idx].target)) && this->waits_for_(idx) == idx &&
           !this->held_by_group_(this->slots_[idx].submissions.front());
  };
  size_t pick = count;
  for (size_t i = 0; i < count && pick == count; i++) {
    size_t idx = (this->next_slot_ + i) % count;
    const auto &subs = this->slots_[idx].submissions;
    if (std::none_of(subs.begin(), subs.end(), unsent))
      continue;
    // What it waits for goes first, even a started repeat: other targets' new commands could hold that up forever.
    for (size_t n = 0; n < count && this->waits_for_(idx) != idx; n++)
      idx = this->waits_for_(idx);
    if (eligible(idx))
      pick = idx;
  }
  for (size_t i = 0; i < count && pick == count; i++) {
    const size_t idx = (this->next_slot_ + i) % count;
    if (eligible(idx))
      pick = idx;
  }
  if (pick == count)
    return false;  // nothing passes `only`, or what passes waits for an older command that does not

  const Slot &slot = this->slots_[pick];
  target = slot.target;
  const Submission &sub = slot.submissions.front();
  out = sub.packets[sub.cursor].data;
  this->peeked_ = true;
  this->peeked_target_ = slot.target;
  this->peeked_order_ = sub.order;
  return true;
}

void CommandQueue::sent(uint32_t now) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  if (!this->peeked_)
    return;
  this->peeked_ = false;
  const auto it = std::find_if(this->slots_.begin(), this->slots_.end(),
                               [this](const Slot &s) { return s.target == this->peeked_target_; });
  if (it == this->slots_.end() || it->submissions.empty() || it->submissions.front().order != this->peeked_order_)
    return;  // replaced meanwhile
  Slot &slot = *it;
  const size_t pick = it - this->slots_.begin();
  Submission &sub = slot.submissions.front();
  Packet &packet = sub.packets[sub.cursor];
  for (uint8_t id : packet.lights) {
    this->light_air_at_[id] = now;
    this->light_aired_[id] = true;
    if (packet.required && packet.selector == nullptr) {
      this->light_power_at_[id] = now;
      this->light_powered_.set(id);
    }
  }
  this->next_slot_ = pick + 1;
  sub.selecting = packet.selector != nullptr && this->note_selector_(*packet.selector);
  if (sub.selecting)
    return;  // its command only follows the last copy
  packet.sent = true;

  sub.cursor++;
  if (sub.cursor >= sub.packets.size()) {
    sub.cursor = 0;
    sub.first_pass_done = true;
    if (sub.rounds_left <= 1) {
      slot.submissions.pop_front();
    } else {
      sub.rounds_left--;
      // Its repeats wait until the target's other submissions went out once. None of those is for the same lights:
      // end_repeats_ leaves only submissions with nothing in common their repeats.
      if (slot.submissions.size() > 1) {
        Submission again = std::move(sub);
        slot.submissions.pop_front();
        slot.submissions.push_back(std::move(again));
      }
    }
  }
}

bool CommandQueue::note_selector_(const Selector &selector) {
  bool again = false;
  for (unsigned id = 1; id <= 255; id++) {
    if (!selector.keyed[id])
      continue;
    Selected &s = this->selected_[id];
    const bool named = selector.named[id];
    if (s.named != named) {
      s.named = named;
      s.any = s.relayed = 0;
    }
    if (s.any < SELECTS_MAX)
      s.any++;
    if (!selector.direct && s.relayed < SELECTS_MAX)
      s.relayed++;
    // Only relayed frames surely reach every lamp. A direct selector can do nothing about a lamp that only hears those,
    // and its command does not reach it.
    if (named && !selector.direct)
      s.far = true;
    else if (!named && s.relayed >= this->selects_)
      s.far = false;
    again |= (!selector.direct && s.far ? s.relayed : s.any) < this->selects_;
  }
  return again && selector.repeat;
}

void CommandQueue::clear() {
  std::lock_guard<std::mutex> lock(this->mutex_);
  this->slots_.clear();
  this->next_slot_ = 0;
}

void CommandQueue::remove_targets(const TargetTest &match) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  this->erase_slots_(match);
}

void CommandQueue::remove_question(uint32_t target, const Frame &frame, bool shared) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (auto &slot : this->slots_) {
    auto &subs = slot.submissions;
    if (shared) {
      for (auto it = subs.begin(); it != subs.end();) {
        Submission &sub = *it;
        for (size_t i = 0; sub.packets.size() > 1 && i < sub.packets.size();) {
          if (sub.packets[i].data != frame) {
            i++;
            continue;
          }
          sub.packets.erase(sub.packets.begin() + i);
          if (i < sub.cursor)
            sub.cursor--;
        }
        bool sent = false;
        if (sub.cursor >= sub.packets.size()) {  // it was the last one of this round
          sub.cursor = 0;
          sub.first_pass_done = true;
          sent = sub.rounds_left <= 1;
          if (!sent)
            sub.rounds_left--;
        }
        it = sent ? subs.erase(it) : it + 1;
      }
    }
    subs.erase(std::remove_if(subs.begin(), subs.end(),
                              [&](const Submission &s) {
                                return slot.target == target || (s.packets.size() == 1 && s.packets[0].data == frame);
                              }),
               subs.end());
  }
}

bool CommandQueue::empty() const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  return this->slots_.empty();
}

size_t CommandQueue::size() const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  size_t total = 0;
  for (auto &s : this->slots_)
    for (auto &sub : s.submissions)
      total += sub.packets.size() - sub.cursor;
  return total;
}

bool CommandQueue::others_waiting() const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (auto &slot : this->slots_)
    if (!is_retry_target(slot.target) && !slot.submissions.empty())
      return true;
  return false;
}

bool CommandQueue::others_waiting_except(const FrameTest &skip) const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (const auto &slot : this->slots_) {
    if (is_retry_target(slot.target))
      continue;
    for (const auto &sub : slot.submissions)
      for (const auto &p : sub.packets)
        if (!skip(p.data))
          return true;
  }
  return false;
}

bool CommandQueue::unsent_waiting_except(const FrameTest &skip) const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (const auto &slot : this->slots_)
    if (!is_retry_target(slot.target))
      for (const auto &sub : slot.submissions)
        if (!sub.first_pass_done && sub.cursor < sub.packets.size() && !skip(sub.packets[sub.cursor].data))
          return true;
  return false;
}

bool CommandQueue::contains(const Frame &frame) const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (const auto &slot : this->slots_)
    for (const auto &sub : slot.submissions)
      for (const auto &p : sub.packets)
        if (p.data == frame)
          return true;
  return false;
}

bool CommandQueue::unsent_for_light(uint8_t id) const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (const auto &slot : this->slots_)
    for (const auto &sub : slot.submissions)
      for (const auto &p : sub.packets)
        if (!p.sent && std::find(p.lights.begin(), p.lights.end(), id) != p.lights.end())
          return true;
  return false;
}

bool CommandQueue::power_unsent_for_light(uint8_t id) const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (const auto &slot : this->slots_)
    for (const auto &sub : slot.submissions)
      for (const auto &p : sub.packets)
        if (!p.sent && p.required && p.selector == nullptr &&
            std::find(p.lights.begin(), p.lights.end(), id) != p.lights.end())
          return true;
  return false;
}

// millis() starts again after 49.7 days: what was on air more than a day ago must not look recent then.
void CommandQueue::forget_old(uint32_t now) {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (size_t id = 0; id < this->light_air_at_.size(); id++) {
    if (this->light_aired_[id] && now - this->light_air_at_[id] >= OLD_MS)
      this->light_aired_[id] = false;
    if (this->light_powered_[id] && now - this->light_power_at_[id] >= OLD_MS)
      this->light_powered_.reset(id);
  }
}

bool CommandQueue::light_recently_commanded(uint8_t id, uint32_t now, uint32_t hold_ms) const {
  std::lock_guard<std::mutex> lock(this->mutex_);
  for (uint8_t k : {id, static_cast<uint8_t>(0)})
    if (this->light_aired_[k] && now - this->light_air_at_[k] < hold_ms)
      return true;
  for (const auto &slot : this->slots_)
    for (const auto &sub : slot.submissions)
      for (const auto &p : sub.packets)
        for (uint8_t k : p.lights)
          if (k == id || k == 0)
            return true;
  return false;
}

}  // namespace fastcon
}  // namespace esphome
