// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// send_from (light.py, and at run time fastcon_send_from.cpp): which of two linked bridges sends a light entity's
// commands. One LampRouter lives in the bridge link's primary (components/bridge_link); without a link there is none and
// every light sends from here, as always.
// It keeps, per light: the command the link has not finished and the newest one still waiting for a place on the link.
// Pure C++ with the clock passed in, main loop only.
//
// Order: a newer command always ends the older one on both sides (the link's own replace and cancel, and the queue
// here). A command that also goes out from here because the link did not take it in time is the same one, so whichever
// copy lands last, the lamp shows the newest state.
//
// The link holds a few open commands only. When it is full, the lamps get the next free place in the order in which they
// began to wait. Until then a lamp that has a place keeps the command it holds there and renews it only now and then: a
// newer one would let it wait longer there. So with fast steps for many lamps (an effect on a group light) each of them
// gets its turn. Not guaranteed with more lamps than places and a step on every pass of the main loop: the other
// bridge's queue (fastcon_queue.h) gives a place to a new lamp right at the current turn, so in some orders of the
// components a few lamps wait for seconds, or are sent from here after PLACE_MS.
//
// choose() changes the bridge at any time, for the commands that follow. The one under way is finished by the bridge that
// has it: neither lost nor sent by both. The next one ends it there like any newer command does.
// Not guaranteed when the link goes down in the same moment as `this` is chosen: the other bridge then can't be told to
// stop, goes on repeating the command it has for its usual time (some 200 ms), and may have the last word over a command
// sent from here meanwhile. The router sees that there was a newer command, not what it was, so it can't send it again.
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <memory>
#include <utility>
#include <vector>
#include "fastcon_elapsed.h"

namespace esphome {
namespace fastcon {

enum class SendFrom : uint8_t { THIS = 0, OTHER = 1 };

// A choice made at run time, one byte per light ID in flash: never renumber. 1 = this bridge, 2 = the linked one. The
// numbers after that are for more bridges, CHOICE_AUTO for a bridge that is chosen by itself. Neither exists yet: such a
// value, stored by a newer version, counts as CHOICE_DEFAULT and is kept.
static constexpr uint8_t CHOICE_DEFAULT = 0, CHOICE_THIS = 1, CHOICE_OTHER = 2, CHOICE_AUTO = 255;

// The way to the other bridge.
class LampLink {
 public:
  enum class Taken : uint8_t { YES, BUSY, DOWN };
  virtual ~LampLink() = default;
  // `data`: light data, 1 byte (off) or 6. `power`: the lamp may be off, so the other bridge must send the power command
  // whatever it remembers. YES: `id` names the command, and result() follows with it.
  virtual Taken send_lamp(uint8_t light, const std::vector<uint8_t> &data, bool power, uint32_t &id) = 0;
  // From now on the other bridge may have commands for this lamp: a newer one from here has to end them.
  virtual void lamp_routed(uint8_t light) {}
};

// The light entity.
class RouteClient {
 public:
  virtual ~RouteClient() = default;
  virtual void send_here(const std::vector<uint8_t> &data, bool power, const char *why) = 0;
  virtual void sent_elsewhere() = 0;        // the other bridge has put the command on air
  virtual bool lamp_on() const = 0;         // as last commanded or reported
  // The other bridge still has a command and is no longer chosen. Until that one is on air (then false) the lamp may be
  // off: a command from here needs the power command.
  virtual void may_be_off(bool maybe) {}
};

class LampRouter {
 public:
  static constexpr uint32_t GAP_MS = 200;         // between two commands for one lamp over the link: the newest one goes
  static constexpr uint32_t PLACE_MS = 10000;     // no place on the link for this long: sent from here
  static constexpr uint32_t RENEW_MS = 1500;      // a lamp with a place, while others wait for one; doubles each time
  static constexpr uint32_t OWED_MS = 60000;      // link back within this: a command it missed goes over it as well

  void set_link(LampLink *link) { this->link_ = link; }
  // Every light that can send over the link. `mode`: as the YAML says.
  void add(uint8_t light, SendFrom mode, RouteClient *client) {
    if (light == 0 || client == nullptr || this->find_(light) != nullptr)
      return;
    this->lamps_.push_back(std::make_unique<Lamp>());
    Lamp &l = *this->lamps_.back();
    l.light = light;
    l.mode = mode;
    l.client = client;
    l.other = mode == SendFrom::OTHER;
  }
  bool has(uint8_t light) const { return this->find_(light) != nullptr; }
  // CHOICE_DEFAULT = as the YAML says. False if this light can't be chosen for.
  bool choose(uint8_t light, uint8_t choice, uint32_t now) {
    Lamp *l = this->find_(light);
    if (l == nullptr)
      return false;
    const SendFrom to = choice == CHOICE_THIS ? SendFrom::THIS : choice == CHOICE_OTHER ? SendFrom::OTHER : l->mode;
    if (l->other == (to == SendFrom::OTHER))
      return true;
    l->other = to == SendFrom::OTHER;
    if (l->other) {
      // What this bridge has queued goes on until the first command over the link, which ends it here.
      if (this->link_ != nullptr)
        this->link_->lamp_routed(light);
      return true;
    }
    l->owed = false;
    if (l->waiting) {
      this->here_(*l, "send_from was changed", false, now);  // the link does not have it yet
    } else if (l->unsure) {
      l->told_off = true;
      l->client->may_be_off(true);
    }
    return true;
  }
  std::vector<uint8_t> lights() const {  // whose commands go to the other bridge
    std::vector<uint8_t> out;
    for (const auto &l : this->lamps_)
      if (l->other)
        out.push_back(l->light);
    return out;
  }
  bool elsewhere(uint8_t light) const {  // its commands go to the other bridge
    const Lamp *l = this->find_(light);
    return l != nullptr && l->other;
  }
  // A command is on its way through the link, so what the lamp reports can be from before it.
  bool busy(uint8_t light) const {
    const Lamp *l = this->find_(light);
    return l != nullptr && (l->open || l->waiting);
  }
  bool busy() const {  // the same for any lamp
    for (const auto &l : this->lamps_)
      if (l->open || l->waiting)
        return true;
    return false;
  }
  bool owns(uint8_t light, uint32_t id) const {
    const Lamp *l = this->find_(light);
    return l != nullptr && l->used && l->id == id;
  }
  // The command being queued here is one that the link could not take or deliver, not a newer one.
  bool falling_back(uint8_t light) const {
    const Lamp *l = this->find_(light);
    return l != nullptr && l->falling;
  }
  // A copy of the command the link holds is being queued here: not a newer one, so the link must not drop it.
  bool same_command(uint8_t light) const {
    const Lamp *l = this->find_(light);
    return l != nullptr && l->copying;
  }

  // Only for a lamp that is elsewhere(). Over the link, or from here if that is not possible: dealt with either way.
  void send(uint8_t light, std::vector<uint8_t> data, bool power, uint32_t now) {
    Lamp *l = this->find_(light);
    if (l == nullptr || data.empty())
      return;
    // A command that never went out may have held the power command: this one needs it too.
    l->power = data[0] != 0 && (power || (l->waiting && l->power) || (l->open && !l->accepted && l->power));
    l->data = std::move(data);
    l->owed = false;
    l->since = now;
    if (!l->waiting) {
      l->waits_from = now;
      if (!l->open)
        l->unsent_from = now;
    }
    const bool others = this->others_wait_(l, now);
    l->waiting = true;
    // With others waiting for a place, loop() gives the turns.
    if (!others && (l->open || !this->full_) && due_(*l, now))
      this->offer_(*l, now);
  }
  // For a group light: whether the power command is needed is what the lamp's own entity knows.
  void send(uint8_t light, const std::vector<uint8_t> &data, uint32_t now) {
    const Lamp *l = this->find_(light);
    if (l != nullptr)
      this->send(light, data, !l->client->lamp_on(), now);
  }
  // Something else commanded the lamp, from here or through the link's own action: what waits here is out of date.
  void commanded(uint8_t light) {
    Lamp *l = this->find_(light);
    if (l == nullptr || l->falling)
      return;
    l->waiting = l->owed = false;
    if (!l->other)
      l->unsure = l->told_off = false;  // may_be_off() made that command bring the power command
  }
  // `result`: the link's word for it (docs/BRIDGE_LINK.md). Only for a command this router owns().
  void result(uint8_t light, uint32_t id, const char *result, uint32_t now) {
    Lamp *l = this->find_(light);
    if (l == nullptr || !l->used || l->id != id || l->sending)
      return;  // sending: a newer one takes its place right now
    if (strcmp(result, "accepted") == 0) {
      l->accepted = true;
      return;
    }
    this->full_ = false;  // its place is free: loop() gives it to the lamp that has waited longest
    if (strcmp(result, "sent") == 0) {
      l->open = l->unsure = false;
      l->unsent_from = now;
      l->renewals = 0;
      if (l->told_off && l->data[0] != 0)
        l->client->may_be_off(false);
      l->told_off = false;
      l->client->sent_elsewhere();
      return;
    }
    const bool accepted = l->accepted, refused = strcmp(result, "refused") == 0;
    l->open = false;
    // "replaced": something newer has the lamp. "not_confirmed": the other bridge has it and may still send it; sending
    // it here as well could make a lamp blink that got it long ago.
    if (strcmp(result, "replaced") == 0 || accepted || l->waiting)
      return;
    if (l->copied) {
      l->owed = !refused && l->other;  // the link never came back in its 10 s
      return;
    }
    this->here_(*l, refused ? "the other bridge refused it" : "the other bridge did not answer", false, now);
  }
  void link_up(uint32_t now) {
    for (auto &l : this->lamps_)
      if (l->owed && l->other && elapsed(now, l->since) < OWED_MS) {
        l->owed = false;
        l->power = l->data[0] != 0;
        l->waits_from = l->unsent_from = now;
        l->renewals = 0;
        l->waiting = true;
        if (!this->full_)
          this->offer_(*l, now);
      }
  }
  void link_down(uint32_t now) {
    this->full_ = false;
    for (auto &l : this->lamps_) {
      if (l->waiting)
        this->here_(*l, "the bridge link is down", false, now);
      else if (l->open && !l->accepted && !l->copied)
        // The link goes on trying for the rest of its 10 s: the lamp may hear only the other bridge. Not if that one is no
        // longer chosen: then this command ends the one on the link.
        this->here_(*l, "the bridge link went down", l->other, now);
    }
  }
  void loop(uint32_t now) {
    if (this->full_ && elapsed(now, this->full_at_) >= GAP_MS)
      this->full_ = false;  // another command may have had the place: ask again
    for (auto &l : this->lamps_)
      if (l->waiting && l->open && due_(*l, now)) {
        const bool others = this->others_wait_(l.get(), now);
        if (others && elapsed(now, l->sent_at) < std::min(RENEW_MS << std::min<uint8_t>(l->renewals, 8), PLACE_MS))
          continue;
        if (others && l->renewals < 8)
          l->renewals++;
        this->offer_(*l, now);
      }
    // No more rounds than lamps: a handler of a command may give a newer one.
    for (size_t i = 0; i < this->lamps_.size() && !this->full_; i++) {
      Lamp *first = nullptr;
      for (auto &l : this->lamps_)
        if (l->waiting && !l->open && due_(*l, now) && (first == nullptr || before_(*l, *first, now)))
          first = l.get();
      if (first == nullptr)
        break;
      this->offer_(*first, now);
    }
    for (auto &l : this->lamps_)
      if (l->waiting && elapsed(now, l->unsent_from) >= PLACE_MS && (!l->open || this->others_wait_(l.get(), now)))
        this->here_(*l, "the bridge link is busy", false, now);
    for (auto &l : this->lamps_)
      if (l->owed && elapsed(now, l->since) >= OWED_MS)
        l->owed = false;
  }

 protected:
  struct Lamp {
    uint8_t light{0};
    SendFrom mode{SendFrom::THIS};  // as the YAML says
    RouteClient *client{nullptr};
    bool other{false};  // the bridge used now
    // The newest command.
    std::vector<uint8_t> data;
    bool power{false};
    uint32_t since{0};
    bool waiting{false};  // not handed to the link yet
    uint32_t waits_from{0};   // since then, whatever newer commands came
    uint32_t unsent_from{0};  // since then nothing for it was put on air by the other bridge
    uint8_t renewals{0};      // of its place while others waited, since then
    bool owed{false};     // sent from here only, as the link was down
    // The last one handed to the link.
    bool used{false}, open{false}, accepted{false}, copied{false};  // copied: it went out from here as well
    uint32_t id{0}, sent_at{0};
    bool sent_any{false};
    uint32_t turn{0};    // in which order the link took the lamps' last commands
    bool unsure{false};  // no word yet that it went on air, so the lamp may still be off
    bool told_off{false};  // the light was told so by choose()
    bool sending{false}, falling{false}, copying{false};
  };
  Lamp *find_(uint8_t light) const {
    for (const auto &l : this->lamps_)
      if (l->light == light)
        return l.get();
    return nullptr;
  }
  // Which of two waiting lamps goes first; began at the same time: the one whose last turn is longer ago.
  static bool before_(const Lamp &a, const Lamp &b, uint32_t now) {
    if (a.waits_from != b.waits_from)
      return elapsed(now, a.waits_from) > elapsed(now, b.waits_from);
    return a.turn < b.turn;
  }
  // Another lamp needs a place on the link now, not only when its GAP_MS is over.
  bool others_wait_(const Lamp *l, uint32_t now) const {
    for (const auto &o : this->lamps_)
      if (o.get() != l && o->waiting && !o->open && due_(*o, now))
        return true;
    return false;
  }
  static bool due_(const Lamp &l, uint32_t now) { return !l.sent_any || elapsed(now, l.sent_at) >= GAP_MS; }
  void offer_(Lamp &l, uint32_t now) {
    uint32_t id = 0;
    l.sending = true;
    const auto taken =
        this->link_ == nullptr ? LampLink::Taken::DOWN : this->link_->send_lamp(l.light, l.data, l.power, id);
    l.sending = false;
    if (taken == LampLink::Taken::YES) {
      l.used = l.open = l.sent_any = l.unsure = true;
      l.waiting = l.accepted = l.copied = false;
      l.id = id;
      l.sent_at = now;
      l.turn = ++this->turns_;
    } else if (taken == LampLink::Taken::DOWN) {
      this->here_(l, "the bridge link is down", false, now);
    } else {
      this->full_ = true;  // asked again after GAP_MS, or as soon as a place is free
      this->full_at_ = now;
    }
  }
  // copy: the link still holds this command.
  void here_(Lamp &l, const char *why, bool copy, uint32_t now) {
    l.waiting = false;
    l.unsent_from = now;
    l.renewals = 0;
    l.copied = copy;
    // A lamp set to `other` may be out of reach of this bridge: once the link is back it gets the command that way too.
    l.owed = !copy && l.other;
    const bool power = l.data[0] != 0 && (l.power || l.unsure);
    l.unsure = l.told_off = false;
    l.falling = true;
    l.copying = copy;
    const std::vector<uint8_t> data = l.data;  // a handler of the command may give a newer one
    l.client->send_here(data, power, why);
    l.falling = l.copying = false;
  }
  LampLink *link_{nullptr};
  bool full_{false};  // no place on the link when last asked, at full_at_
  uint32_t full_at_{0};
  uint32_t turns_{0};
  std::vector<std::unique_ptr<Lamp>> lamps_;
};

}  // namespace fastcon
}  // namespace esphome
