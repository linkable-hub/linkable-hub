// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Delivery manager (opt-in `delivery:` on the fastcon block; nothing here runs when it is off).
//
// Every lamp_set becomes one tracked delivery per light:
// 1. The control frames go out with forward=0 (direct) first, decided per light. Once a frame for the light has gone
//    on air, a status query for it follows (also direct), and the bridge listens for replies.
// 2. Replies are UDP-like: any checksummed state reply from the light (a new burst first heard after the command's
//    first frame went on air, see below) is its current state. One that shows the asked state (fastcon_delivery.h)
//    confirms the delivery. One that shows the state from before the command, or an earlier lamp_set of this bridge
//    that it replaced, means "not applied yet". One that shows neither means someone else (the phone app, a second
//    bridge, the lamp's remote, a wall switch) changed the lamp: the delivery ends "overridden" and is not resent.
//    With the state before the command unknown, a mismatch counts as "not applied yet". A "not applied yet" reply
//    brings the next resend forward at most DELIVERY_EARLY_MAX times per delivery; after that the schedule holds.
//    Replies are never matched to a command or sequence number.
// 3. With no confirmation after direct_window the resends go relayed (forward=1). A light that was confirmed only
//    after that starts relayed next time, until relay_memory has passed (then direct is tried again). RAM only.
// 4. Resends (DeliveryTiming): often at first (by default 1, 2, 4, ... 32 s), then every minute, then "failed" at
//    give_up. At most DELIVERY_FAST_MAX lights are in that fast phase at once: others wait in slow mode (a resend a
//    minute) for a slot. While one waits, a light with a slot gives it up after DELIVERY_SLICE_SENDS sends and waits
//    itself, so that a few silent lamps don't hold up the others; the light that has used the least of its fast phase
//    goes next. So every light still gets its whole fast phase, as long as give_up leaves the time (about 20 silent
//    lights with the defaults).
//    The power command is resent only if the lamp_set sent it for the light or a reply says the light is off, and
//    never once a reply showed it on. A lamp that never answers gets it at most DELIVERY_POWER_MAX times with each
//    forward flag: it may be on, and a repeated power command can make it flicker. Later resends carry the state only.
//    While lamps are being paired the resends wait (delivery_pause_).
//    A newer command for the light replaces the delivery (latest wins); delivery_cancel drops it.
// 5. Lights configured as never reading back get no queries: `no_readback_repeats` sends with forward=1, then
//    "unconfirmed". A light whose deliveries fail DELIVERY_SILENT_HINT times in a row without a single reply gets a
//    log hint to configure it so.
// Only the user's own lamp_set frames and status queries are sent. Everything runs in the main loop. on_delivery
// callbacks fire only after the delivery table has been changed (delivery_flush_), so they may call lamp_set.
//
// Stale replies: a lamp repeats one reply ~17 times over ~2 s with one header sequence number. Later copies of a
// burst already heard are not judged again, so a burst whose first copy came before the command never is. A burst
// first heard before the command's first frame went on air is the state before the command (it updates that state,
// it does not judge the delivery). The table of recent bursts is bounded: when a burst still running has to be
// evicted, its light's replies are not judged until that burst is surely over (delivery_seen_lost_), so an overflow
// never turns a late copy of an old burst into evidence. This drops duplicates only; it is not command matching.
#include "fastcon_elapsed.h"
#include <algorithm>
#include <cstdio>

#include "fastcon_controller.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.delivery";

static const uint8_t KIND_COLOR = 0;
static const uint8_t KIND_DIMMABLE = 2;

static bool before_(uint32_t a, uint32_t b) { return static_cast<int32_t>(a - b) < 0; }

// A show may have ended a little after the time that the loop pass counts with: 0 then, not 49 days.
uint32_t FastconController::delivery_age_(const Delivery &d, uint32_t now) {
  const uint32_t all = elapsed(now, d.created);
  return all - std::min(all, d.paused);
}

static std::vector<uint8_t> delivery_ids_(const std::vector<int32_t> &light_ids) {
  std::vector<uint8_t> ids;
  for (int32_t id : light_ids)
    if (id >= 1 && id <= 255)
      ids.push_back(static_cast<uint8_t>(id));
  return ids;
}

FastconController::DeliveryMemory &FastconController::delivery_memory_of_(uint8_t id, uint32_t now) {
  for (auto &m : this->delivery_memory_)
    if (m.light == id) {
      m.used = now;
      return m;
    }
  if (this->delivery_memory_.size() >= DELIVERY_MEMORY_MAX) {
    auto oldest = std::min_element(this->delivery_memory_.begin(), this->delivery_memory_.end(),
                                   [now](const DeliveryMemory &a, const DeliveryMemory &b) {
                                     return now - a.used > now - b.used;
                                   });
    this->delivery_memory_.erase(oldest);
  }
  DeliveryMemory m;
  m.light = id;
  m.used = now;
  this->delivery_memory_.push_back(m);
  return this->delivery_memory_.back();
}

bool FastconController::delivery_unsent_(uint8_t id) const {
  return this->queue_.unsent_for_light(id);
}

bool FastconController::light_command_settling(uint8_t id, uint32_t hold_ms) const {
  for (const auto &d : this->deliveries_)
    if (d.light == id && d.attempts > 1)
      return !d.aired || millis() - d.aired_at < hold_ms;
  return this->light_recently_commanded(id, hold_ms);
}

bool FastconController::delivery_starts_relayed_(uint8_t id, uint32_t now) {
  for (const auto &m : this->delivery_memory_)
    if (m.light == id)
      return m.needs_relay && now - m.relay_at < this->delivery_relay_memory_ms_;
  return false;
}

DeliveryReport FastconController::delivery_report_(const Delivery &d, const char *event, const char *state,
                                                   const char *reason, uint32_t now) const {
  DeliveryReport r;
  r.event = event;
  r.state = state;
  r.reason = reason;
  r.light_id = d.light;
  r.attempts = d.attempts;
  r.direct_attempts = d.direct_attempts;
  r.relay_attempts = d.relay_attempts;
  r.forward = d.forward;
  r.no_readback = d.no_readback;
  r.elapsed_ms = static_cast<int32_t>(delivery_age_(d, now));
  r.replies = d.replies;
  r.mismatches = d.mismatches;
  return r;
}

void FastconController::delivery_log_(const DeliveryReport &r) const {
  ESP_LOGI(TAG, "DELIVERY %s light=%d state=%s attempts=%d direct=%d relay=%d forward=%d elapsed_ms=%d replies=%d "
                "mismatches=%d%s%s%s",
           r.event.c_str(), (int) r.light_id, r.state.c_str(), (int) r.attempts, (int) r.direct_attempts,
           (int) r.relay_attempts, r.forward ? 1 : 0, (int) r.elapsed_ms, (int) r.replies, (int) r.mismatches,
           r.reason.empty() ? "" : " reason=", r.reason.c_str(), r.no_readback ? " no_readback=1" : "");
}

const FastconController::DeliveryLast *FastconController::delivery_last_of_(uint8_t id) const {
  for (const auto &l : this->delivery_last_)
    if (l.light == id)
      return &l;
  return nullptr;
}

void FastconController::delivery_note_last_(uint8_t id, const FastconReportedState &st, uint32_t now) {
  for (auto &l : this->delivery_last_)
    if (l.light == id) {
      l.st = st;
      l.at = now;
      return;
    }
  if (this->delivery_last_.size() >= DELIVERY_LAST_MAX) {
    auto oldest = std::min_element(this->delivery_last_.begin(), this->delivery_last_.end(),
                                   [now](const DeliveryLast &a, const DeliveryLast &b) {
                                     return now - a.at > now - b.at;
                                   });
    this->delivery_last_.erase(oldest);
  }
  this->delivery_last_.push_back(DeliveryLast{id, st, now});
}

void FastconController::delivery_start_(uint8_t id, uint8_t kind, const LampState &st, bool forward, bool power,
                                        uint32_t now, uint32_t settle_ms) {
  Delivery d;
  bool own_full = false;  // more of this bridge's states aired than are kept: the lamp may show one of them
  if (power)
    d.power_sent[forward] = 1;  // the first send had it
  // Latest wins: a pending delivery for this light is replaced. Its asked state (and the ones it replaced) may still
  // show in a reply until this command is applied: those are "not applied yet", not someone else's change. Only
  // commands whose frames went on air can show; one replaced before it aired (a slider: many calls in a row) cannot.
  // The power command it still owed carries over to a new ON command: until a reply showed the lamp on, it may
  // still be off. An off command never inherits it (that would flash the lamp on before each off resend).
  const auto take_over = [&](const Delivery &old) {
    if (this->queue_.light_aired(id) && !before_(this->queue_.light_air_at(id), old.created))
      d.own[d.own_n++] = old.check;
    for (uint8_t k = 0; k < old.own_n && d.own_n < DELIVERY_OWN_MAX; k++)
      d.own[d.own_n++] = old.own[k];
    own_full = old.own_full || d.own_n >= DELIVERY_OWN_MAX;
    if (st.on && old.power && !old.seen_on) {  // only an on command owes the power frame; never an off
      if (!power) {  // the same turn-on: what it has had counts
        d.power_sent[0] = old.power_sent[0];
        d.power_sent[1] = old.power_sent[1];
      }
      power = true;
    }
    if (old.pre_known) {
      d.pre_known = true;
      d.pre = old.pre;
      d.pre_at = old.pre_at;
    }
  };
  for (size_t i = 0; i < this->deliveries_.size(); i++)
    if (this->deliveries_[i].light == id) {
      take_over(this->deliveries_[i]);
      this->delivery_finish_(i, "cancelled", "replaced", now);
      break;
    }
  // A light entity's change: queueCommand has ended the older delivery already.
  const Replaced &replaced = this->replaced_;
  if (settle_ms != 0 && replaced.light == id && now - replaced.at < 50) {
    if (replaced.pending)
      take_over(replaced.delivery);
    if (replaced.reported && (!d.pre_known || !before_(replaced.last.at, d.pre_at))) {
      d.pre_known = true;
      d.pre = replaced.last.st;
      d.pre_at = replaced.last.at;
    }
  }
  if (this->deliveries_.size() >= DELIVERY_MAX)
    this->delivery_finish_(0, "cancelled", "queue_full", now);  // the oldest has had the most attempts
  d.light = id;
  d.kind = kind;
  d.want = st;
  d.check.on = st.on;
  d.check.brightness = st.brightness;
  d.check.check_color = kind == KIND_COLOR && (st.red != 0 || st.green != 0 || st.blue != 0);
  d.check.red = st.red;
  d.check.green = st.green;
  d.check.blue = st.blue;
  d.check.white = st.on && kind == KIND_COLOR && !d.check.check_color && this->white_readable(id);
  // The state before the command: the newest report heard, if it is recent. An older one may be stale (another
  // controller can have changed the lamp unheard), and a stale one would turn the lamp's answer into a false
  // "overridden": then it is unknown, and a mismatch means "not applied yet".
  if (const DeliveryLast *l = this->delivery_last_of_(id))
    if (!d.pre_known || !before_(l->at, d.pre_at)) {
      d.pre_known = true;
      d.pre = l->st;
      d.pre_at = l->at;
    }
  if (d.pre_known && now - d.pre_at > DELIVERY_PRE_MAX_AGE_MS)
    d.pre_known = false;
  d.own_full = own_full;
  if (settle_ms != 0 && own_full)
    d.pre_known = false;
  d.from_light = d.settling = settle_ms != 0;
  d.settle_at = now + settle_ms;
  d.power = power;
  d.no_readback = this->delivery_no_readback_of_(id);
  d.started_relayed = forward && !d.no_readback;
  d.created = now;
  d.phase_at = now;
  d.last_attempt = now;
  d.sent_at = now;
  d.attempts = 1;  // lamp_set queued the first send itself
  d.forward = forward;
  if (forward)
    d.relay_attempts = 1;
  else
    d.direct_attempts = 1;
  if (!d.settling)
    this->delivery_schedule_(d, now);
  this->deliveries_.push_back(d);
  if (!d.settling)
    this->delivery_log_(
        this->delivery_report_(d, "queued", "pending", d.started_relayed ? "relay_remembered" : "", now));
}

// After the first send: its question, its place in the fast phase and its next send.
void FastconController::delivery_schedule_(Delivery &d, uint32_t now) {
  d.phase_at = now;
  d.query_due = !d.no_readback;
  if (d.no_readback) {
    d.next_at = now + this->delivery_timing_.fast_interval_ms;  // a fixed, short series (no_readback_repeats)
  } else {
    size_t fast = 0;
    for (const auto &x : this->deliveries_)
      fast += x.fast;
    d.fast = fast < DELIVERY_FAST_MAX;
    d.waiting = !d.fast;
    d.slice_sends = 1;
    d.next_at = now + (d.fast ? delivery_next_offset(this->delivery_timing_, 0) : this->delivery_timing_.slow_interval_ms);
  }
}

void FastconController::delivery_attempt_(Delivery &d, uint32_t now) {
  // A light whose reply just asked for this send gets it first, and lends its slot at the next one.
  if (d.fast && !d.prompted && d.slice_sends >= DELIVERY_SLICE_SENDS &&
      std::any_of(this->deliveries_.begin(), this->deliveries_.end(), [](const Delivery &x) { return x.waiting; })) {
    // Others wait for a slot: they go first. This send comes when it is the light's turn again (delivery_loop_).
    d.fast = false;
    d.waiting = true;
    d.fast_used = std::min(elapsed(now, d.phase_at), delivery_fast_last(this->delivery_timing_));
    d.next_at = now + this->delivery_timing_.slow_interval_ms;
    ESP_LOGI(TAG, "DELIVERY wait light=%u after %u sends: others go first", d.light, (unsigned) d.slice_sends);
    return;
  }
  d.prompted = false;
  if (d.slice_sends < 255)
    d.slice_sends++;
  const uint32_t age = delivery_age_(d, now);
  const bool forward = d.no_readback || d.started_relayed || age - std::min(age, d.paused_ms) >= this->delivery_direct_window_ms_;
  if (forward && !d.forward && !d.no_readback && !d.started_relayed)
    d.escalated = true;
  d.forward = forward;
  d.attempts++;
  if (forward)
    d.relay_attempts++;
  else
    d.direct_attempts++;
  {
    // The frames lamp_set queues for this light: the power command only if it sent one or a reply says the lamp is
    // off, and not once a reply showed it on (a repeated power command can make a lamp that is on flicker).
    DirectScope direct(this, !forward);
    this->delivery_sending_ = true;
    this->delivery_resending_ = true;
    const uint32_t mark = this->last_order();
    const bool with_power =
        d.power && !d.seen_on && d.power_sent[forward] < DELIVERY_POWER_MAX;
    if (with_power) {
      d.power_sent[forward]++;
      this->set_power_needed(d.light, false);  // before queueCommand: a full queue may set it again
      d.flagged = false;
      this->queueCommand(d.light, this->lamp_frame(d.light, {0x80}), true);
    }
    this->queueCommand(d.light, this->lamp_frame(d.light, this->lamp_data_(d.kind, d.want)));
    if (!d.want.on || with_power)
      this->drop_older_power({d.light}, mark);
    this->delivery_resending_ = false;
    this->delivery_sending_ = false;
  }
  d.last_attempt = now;
  d.sent_at = now;
  d.query_due = !d.no_readback;
  if (d.no_readback) {
    d.next_at = now + this->delivery_timing_.fast_interval_ms;
  } else if (d.fast) {
    const uint32_t off = delivery_next_offset(this->delivery_timing_, elapsed(now, d.phase_at));
    if (off > delivery_fast_last(this->delivery_timing_))
      d.fast = false;  // the fast phase is over: slow mode from here, the slot is free
    d.next_at = d.phase_at + off;
  } else {
    d.next_at = now + this->delivery_timing_.slow_interval_ms;
  }
  ESP_LOGI(TAG, "DELIVERY attempt light=%u n=%u forward=%u elapsed_ms=%u%s", d.light, d.attempts, forward ? 1 : 0,
           (unsigned) age, d.fast ? "" : " slow=1");
}

// Pairing needs the radio more: its requests and replies go out once a second and take turns with everything queued.
// Resends wait until the session is over, and their times move on with it, so nothing is skipped and the lights go on
// in the order and at the distances they had. give_up is not moved: the command must not reach a lamp later than that.
// Lights that never read back keep their short series, which has no give_up. A listen is no pairing session.
bool FastconController::delivery_pause_(uint32_t now) {
  if (this->delivery_paused_) {
    const uint32_t passed = now - this->delivery_paused_at_;
    for (auto &d : this->deliveries_) {
      if (d.no_readback)
        continue;
      const uint32_t by = std::min(passed, elapsed(now, d.created));
      d.next_at += by;
      d.phase_at += by;
      d.paused_ms += by;
    }
  }
  const bool pause = this->pairing_ && !this->listen_only_;
  if (pause != this->delivery_paused_ && !this->deliveries_.empty())
    ESP_LOGI(TAG, "DELIVERY %s, %u pending", pause ? "paused: resends wait for the pairing to end" : "goes on",
             (unsigned) this->deliveries_.size());
  this->delivery_paused_ = pause;
  this->delivery_paused_at_ = now;
  return pause;
}

void FastconController::delivery_loop_(uint32_t now) {
  const bool paused = this->delivery_pause_(now);
  if (this->deliveries_.empty()) {
    this->delivery_flush_();
    return;
  }
#ifdef USE_LIGHT_SHOWS
  if (this->show_running_) {  // everything waits, the time until "failed" too; show_end() moves the clocks on
    this->delivery_flush_();
    return;
  }
#endif
  for (size_t i = 0; i < this->deliveries_.size();) {
    Delivery &d = this->deliveries_[i];
    if (!d.aired && this->queue_.light_aired(d.light) && !before_(this->queue_.light_air_at(d.light), d.created) &&
        !this->delivery_unsent_(d.light)) {
      d.aired = true;
      d.aired_at = this->queue_.light_air_at(d.light);
    }
    if (d.settling) {
      if (before_(now, d.settle_at)) {
        i++;
        continue;
      }
      this->delivery_settled_(d, now);
    }
    if (d.no_readback) {
      if (!before_(now, d.next_at)) {
        if (d.attempts >= this->delivery_nrb_repeats_) {
          this->delivery_finish_(i, "unconfirmed", "no_readback", now);
          continue;
        }
        this->delivery_attempt_(d, now);
      }
      i++;
      continue;
    }
    if (delivery_age_(d, now) >= this->delivery_timing_.give_up_ms) {
      this->delivery_finish_(i, "failed", d.mismatches > 0 ? "mismatch" : "no_reply", now);
      continue;
    }
    if (!paused && !before_(now, d.next_at))
      this->delivery_attempt_(d, now);
    i++;
  }

  // Free fast slots go to the waiting lights: the one that has used the least of its fast phase first, then the oldest.
  // Its fast phase starts now, or goes on where it stopped, with the send that was due then.
  size_t fast = 0;
  for (const auto &d : this->deliveries_)
    fast += d.fast;
  for (; !paused && fast < DELIVERY_FAST_MAX; fast++) {
    Delivery *d = nullptr;
    for (auto &x : this->deliveries_)
      if (x.waiting && (d == nullptr || x.fast_used < d->fast_used))
        d = &x;
    if (d == nullptr)
      break;
    d->waiting = false;
    d->fast = true;
    d->phase_at = now - d->fast_used;
    d->slice_sends = d->fast_used == 0 ? 1 : 0;
    d->next_at = d->fast_used == 0 ? now + delivery_next_offset(this->delivery_timing_, 0) : now;
  }

  // Read-back queries: one per key and forward flag, for the lights whose last control frame has gone on air,
  // and only once the previous delivery query of that key and flag has no copies left in the queue.
  const bool rests = this->delivery_rest_(now);
  bool queried = false;
  for (int pass = 0; pass < 2; pass++) {
    const bool forward = pass == 1;
    std::vector<std::pair<uint8_t, std::vector<int32_t>>> groups;  // kvno -> lights
    for (auto &d : this->deliveries_) {
      if (!d.query_due || d.forward != forward)
        continue;
      if (!this->queue_.light_aired(d.light) || before_(this->queue_.light_air_at(d.light), d.sent_at) ||
          this->delivery_unsent_(d.light))
        continue;  // the control frames (power, then state) have not all gone on air once: the query follows them
      if (rests || this->external_scan_busy_now_() || this->asking_held())
        continue;  // no reply could be heard (a MELK scan holds the scanner), asking is held, or listening pauses: it waits, not "unanswered"
      const uint8_t kvno = this->light_kvno(d.light);
      auto g = std::find_if(groups.begin(), groups.end(), [kvno](const std::pair<uint8_t, std::vector<int32_t>> &x) {
        return x.first == kvno;
      });
      if (g == groups.end()) {
        groups.push_back({kvno, {}});
        g = groups.end() - 1;
      }
      g->second.push_back(d.light);
    }
    for (auto &g : groups) {
      auto q = std::find_if(this->delivery_queries_.begin(), this->delivery_queries_.end(),
                            [&](const DeliveryQuery &x) { return x.kvno == g.first && x.forward == forward; });
      if (q != this->delivery_queries_.end() && this->frame_queued_(q->frame))
        continue;  // one query in flight per key and flag
      std::vector<std::vector<uint8_t>> frames;
      this->delivery_capture_ = &frames;
      this->delivery_query_target_ = TARGET_DELIVERY_QUERY_BASE + g.first * 2u + (forward ? 1u : 0u);
      {
        DirectScope direct(this, !forward);
        this->query_state_queue_(g.second, 0);  // kind 0: the query fastcon_verify_key sends
      }
      this->delivery_query_target_ = 0;
      this->delivery_capture_ = nullptr;
      if (frames.empty())
        continue;
      if (q == this->delivery_queries_.end()) {
        this->delivery_queries_.push_back(DeliveryQuery{g.first, forward, frames.back()});
      } else {
        q->frame = frames.back();
      }
      for (auto &d : this->deliveries_)
        if (d.query_due && d.forward == forward &&
            std::find(g.second.begin(), g.second.end(), d.light) != g.second.end())
          d.query_due = false;
      queried = true;
    }
  }
  // Listen for the replies: `listen` seconds after each delivery query (a running listen is only extended; real
  // pairing hears them already). With the defaults that is all of a light's fast phase (a query about every 4 s) and
  // `listen` seconds a minute after it.
  if (queried && !(this->pairing_ && !this->listen_only_))
    this->listen_for_replies_(static_cast<int32_t>(this->delivery_listen_s_), false, true);
  this->delivery_flush_();
}

void FastconController::delivery_hold_queries_() {
  for (const auto &q : this->delivery_queries_) {
    if (!this->frame_queued_(q.frame))
      continue;
    for (auto &d : this->deliveries_)
      if (!d.no_readback && !d.settling && d.forward == q.forward && this->light_kvno(d.light) == q.kvno)
        d.query_due = true;  // delivery_loop_ asks when the hold is over
    const uint32_t target = TARGET_DELIVERY_QUERY_BASE + q.kvno * 2u + (q.forward ? 1u : 0u);
    this->queue_.remove_targets([target](uint32_t t) { return t == target; });
  }
}

void FastconController::delivery_reply_(uint16_t light, uint8_t kind, const std::vector<uint8_t> &data,
                                        uint8_t seq) {
  if (kind != 0 || light < 1 || light > 255)
    return;
  const uint32_t now = millis();
  if (this->delivery_seen_lost_any_ && !before_(now, this->delivery_seen_lost_until_)) {
    this->delivery_seen_lost_ = {};
    this->delivery_seen_lost_any_ = false;
  }
  // Burst bookkeeping (light, sequence number): repeats within DELIVERY_BURST_MS of the previous copy.
  bool repeat = false;
  for (auto &s : this->delivery_seen_)
    if (s.light == light && s.seq == seq && now - s.last_at < DELIVERY_BURST_MS) {
      s.last_at = now;
      repeat = true;
      break;
    }
  if (!repeat) {
    if (this->delivery_seen_.size() >= DELIVERY_SEEN_MAX) {
      auto oldest = std::min_element(this->delivery_seen_.begin(), this->delivery_seen_.end(),
                                     [now](const DeliverySeen &a, const DeliverySeen &b) {
                                       return now - a.last_at > now - b.last_at;
                                     });
      if (now - oldest->last_at < DELIVERY_BURST_MS) {
        // Still running: a later copy of it would look new. Its light's replies are not judged until it is over.
        this->delivery_seen_lost_[oldest->light >> 3] |= static_cast<uint8_t>(1u << (oldest->light & 7));
        const uint32_t until = oldest->last_at + DELIVERY_BURST_MS;
        if (!this->delivery_seen_lost_any_ || before_(this->delivery_seen_lost_until_, until))
          this->delivery_seen_lost_until_ = until;
        this->delivery_seen_lost_any_ = true;
      }
      this->delivery_seen_.erase(oldest);
    }
    this->delivery_seen_.push_back(DeliverySeen{static_cast<uint8_t>(light), seq, now});
  }
  // A repeat was judged at its first copy. A burst whose first copy came before a lamp_set (the state before the
  // command) is therefore never judged by that delivery: its later copies are all repeats.
  if (repeat)
    return;
  if (this->delivery_seen_lost_any_ && ((this->delivery_seen_lost_[light >> 3] >> (light & 7)) & 1))
    return;  // may be a late copy of an evicted burst: not evidence
#ifdef USE_LIGHT_SHOWS
  if (this->show_shows_(static_cast<uint8_t>(light), DELIVERY_BURST_MS))
    return;  // a linked bridge can still hear lamps: what they report is the show
#endif
  const FastconReportedState got = fastcon_decode_state(data.data(), data.size());
  for (size_t i = 0; i < this->deliveries_.size(); i++) {
    Delivery &d = this->deliveries_[i];
    if (d.light != light)
      continue;
    // Any reply counts, also from a light that never reads back: it is not a "never" light after all.
    this->delivery_memory_of_(d.light, now).silent = 0;
    d.replies++;
    if (!this->queue_.light_aired(d.light) || before_(this->queue_.light_air_at(d.light), d.created)) {
      // Heard before the command's first frame went on air: the state before the command, not an answer to it.
      if (got.valid) {
        d.pre_known = true;
        d.pre = got;
        d.pre_at = now;
      }
      break;
    }
    if (d.settling)
      break;  // the light may still be changing: it is asked when it has settled
    // A lamp repeats a reply for about 2 s. One that says off and is first heard this soon after a power command can be
    // from before it: no reason to think that a lamp believed on is off.
    const bool maybe_old =
        got.valid && !got.on && this->queue_.light_powered_within(d.light, now, DELIVERY_BURST_MS);
    if (got.valid && !(maybe_old && d.seen_on))
      d.seen_on = got.on;
    if (got.valid && !got.on) {
      // Kept with the lamp, not only with this delivery: that may end before its resend, and then the next command, from
      // wherever, has to bring the power command. Maybe old counts too while this delivery still owes it one.
      if ((!maybe_old || (d.power && !d.seen_on)) && !this->power_needed(d.light)) {
        this->set_power_needed(d.light, true);
        d.flagged = true;
      }
      d.power_sent[0] = d.power_sent[1] = 0;  // not a silent lamp: it says it still needs the power command
      if (d.want.on && !d.power && !maybe_old && d.kind != KIND_DIMMABLE)
        d.power = true;  // it was thought to be on, so the lamp_set left the power command out
    }
    if (got.valid && got.on && d.flagged) {
      this->set_power_needed(d.light, false);  // on after all; one that something else asked for stays
      d.flagged = false;
    }
    if (delivery_state_matches(d.check, got)) {
      this->delivery_finish_(i, "confirmed", "", now);
      break;
    }
    d.mismatches++;
    const bool ours = delivery_ours_(d, got);
    if (d.from_light && got.valid && !d.pre_known) {
      // Nothing was known about the light before. This is taken for the state before the command; if it shows yet another
      // one later, someone else changed it.
      d.pre_known = true;
      d.pre = got;
      d.pre_at = now;
    }
    if (!ours) {
      // Neither the asked state nor the one before it (nor an earlier lamp_set of ours): someone else changed the
      // lamp. Resending would undo their change.
      this->delivery_finish_(i, "overridden", "changed_elsewhere", now);
      break;
    }
    const bool early = !d.no_readback && d.early < DELIVERY_EARLY_MAX;
    ESP_LOGI(TAG, "DELIVERY mismatch light=%u n=%u elapsed_ms=%u (not applied yet: %s)", d.light, d.attempts,
             (unsigned) delivery_age_(d, now), early ? "resending" : "resend on schedule");
    if (!early)
      break;
    // Not applied yet: the next resend comes now, but never closer than fast_interval after the last one.
    uint32_t soon = d.last_attempt + this->delivery_timing_.fast_interval_ms;
    if (before_(soon, now))
      soon = now;
    const bool sooner = before_(soon, d.next_at);
    if (sooner)
      d.next_at = soon;
    // Also when the send is due by then anyway, but would only have lent the slot.
    if (sooner || (d.fast && !d.prompted && d.slice_sends >= DELIVERY_SLICE_SENDS)) {
      d.prompted = true;
      d.early++;
    }
    break;
  }
  if (got.valid)
    this->delivery_note_last_(static_cast<uint8_t>(light), got, now);
  this->delivery_flush_();
}

void FastconController::delivery_superseded_(const std::vector<uint8_t> &lights) {
  const uint32_t now = millis();
  const bool all = std::find(lights.begin(), lights.end(), static_cast<uint8_t>(0)) != lights.end();
  this->delivery_remember_(lights, now);
  // Another command of this bridge: what the lamp shows before a reply is no longer known.
  for (size_t i = 0; i < this->delivery_last_.size();) {
    if (all || std::find(lights.begin(), lights.end(), this->delivery_last_[i].light) != lights.end()) {
      this->delivery_last_.erase(this->delivery_last_.begin() + i);
      continue;
    }
    i++;
  }
  for (size_t i = 0; i < this->deliveries_.size();) {
    const uint8_t id = this->deliveries_[i].light;
    if (all || std::find(lights.begin(), lights.end(), id) != lights.end()) {
      this->delivery_finish_(i, "cancelled", "superseded", now);
      continue;
    }
    i++;
  }
  this->delivery_flush_();
}

// Ends a delivery: takes it out of the table, logs it and queues its report. The on_delivery callbacks run later, in
// delivery_flush_, once the table change is complete (a callback may call lamp_set).
void FastconController::delivery_finish_(size_t index, const char *state, const char *reason, uint32_t now) {
  const Delivery d = this->deliveries_[index];
  this->deliveries_.erase(this->deliveries_.begin() + index);
  if (d.settling)
    return;  // never reported as queued
  const DeliveryReport r = this->delivery_report_(d, state, state, reason, now);
  const std::string st = state;
  if (st == "confirmed" && !d.no_readback) {
    DeliveryMemory &m = this->delivery_memory_of_(d.light, now);
    m.silent = 0;
    if (!d.started_relayed) {
      // Started direct: confirmed while still direct -> direct works; only after escalating -> needs relay.
      m.needs_relay = d.escalated;
      if (d.escalated)
        m.relay_at = now;
    }
  } else if (st == "failed") {
    DeliveryMemory &m = this->delivery_memory_of_(d.light, now);
    if (d.replies == 0 && d.paused_ms == 0 && m.silent < 255)  // a pause for pairing may have left it few chances
      m.silent++;
    if (m.silent == DELIVERY_SILENT_HINT)
      ESP_LOGW(TAG, "DELIVERY hint light=%u: %u deliveries in a row failed without a single reply. If this lamp never "
                    "reads back, list it under delivery: no_readback.",
               d.light, (unsigned) m.silent);
  }
  this->delivery_log_(r);
  while (this->delivery_recent_.size() >= DELIVERY_RECENT_MAX)
    this->delivery_recent_.pop_front();
  this->delivery_recent_.push_back(r);
  this->delivery_out_.push_back(r);
}

void FastconController::delivery_flush_() {
  if (this->delivery_flushing_)
    return;  // a callback called back in: the outer flush fires what it queued
  this->delivery_flushing_ = true;
  while (!this->delivery_out_.empty()) {
    std::vector<DeliveryReport> out;
    out.swap(this->delivery_out_);
    for (const auto &r : out)
      this->delivery_callbacks_.call(r);
  }
  this->delivery_flushing_ = false;
}

void FastconController::delivery_status(const std::vector<int32_t> &light_ids) {
  if (!this->delivery_on_) {
    ESP_LOGW(TAG, "delivery_status: the delivery manager is off (delivery: in the fastcon block)");
    return;
  }
  const auto ids = delivery_ids_(light_ids);
  auto wanted = [&](int32_t id) { return ids.empty() || std::find(ids.begin(), ids.end(), id) != ids.end(); };
  const uint32_t now = millis();
  ESP_LOGI(TAG, "DELIVERY status: %u pending, %u recently finished", (unsigned) this->deliveries_.size(),
           (unsigned) this->delivery_recent_.size());
  // Copies: a callback may call back into the controller.
  std::vector<DeliveryReport> out;
  for (const auto &d : this->deliveries_)
    if (wanted(d.light))
      out.push_back(this->delivery_report_(d, "status", "pending", "", now));
  for (const auto &r : this->delivery_recent_)
    if (wanted(r.light_id)) {
      DeliveryReport c = r;
      c.event = "status";
      out.push_back(c);
    }
  for (const auto &r : out) {
    this->delivery_log_(r);
    this->delivery_out_.push_back(r);
  }
  this->delivery_flush_();
}

void FastconController::delivery_cancel(const std::vector<int32_t> &light_ids) {
  if (!this->delivery_on_) {
    ESP_LOGW(TAG, "delivery_cancel: the delivery manager is off (delivery: in the fastcon block)");
    return;
  }
  const auto ids = delivery_ids_(light_ids);
  const uint32_t now = millis();
  for (size_t i = 0; i < this->deliveries_.size();) {
    const uint8_t id = this->deliveries_[i].light;
    if (ids.empty() || std::find(ids.begin(), ids.end(), id) != ids.end()) {
      this->delivery_finish_(i, "cancelled", "action", now);
      continue;
    }
    i++;
  }
  this->delivery_flush_();
}

}  // namespace fastcon
}  // namespace esphome
