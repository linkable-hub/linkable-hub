// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later).
// CommandQueue on its own: no controller, no radio.
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <set>
#include <string>
#define protected public
#include "fastcon_queue.h"
#undef protected
using Q = esphome::fastcon::CommandQueue;
using F = std::vector<uint8_t>;
static const uint32_t R = Q::RETRY_TARGET_BASE;
#define CHECK(c, what) do { if (!(c)) { printf("FAILED line %d: %s\n", __LINE__, what); exit(1); } } while (0)

static void add(Q &q, uint32_t target, F data, bool required = false, uint32_t owner = 0, uint8_t repeats = 1) {
  q.push(target, data, required, owner, {}, repeats);
}
static std::string drain(Q &q, int max = 100000, const Q::FrameTest &only = nullptr) {
  std::string s;
  F out;
  uint32_t t;
  while (max-- > 0 && q.pop(out, t, 0, only)) {
    for (size_t i = 0; i < out.size(); i++)
      s += (i ? "." : "") + std::to_string(out[i]);
    s += " ";
  }
  return s;
}

static void test_turns() {
  Q q;  // removing nothing leaves the turn alone: the new target 3 still goes next
  add(q, 1, {1, 0}); add(q, 1, {1, 1}); add(q, 2, {2, 0}); add(q, 2, {2, 1});
  CHECK(drain(q, 2) == "1.0 2.0 ", "round robin");
  q.remove_targets([](uint32_t) { return false; });
  add(q, 3, {3, 0});
  CHECK(drain(q) == "3.0 1.1 2.1 ", "nothing removed: same turn");
  Q r;  // removing a target before the turn keeps the turn on the same target
  for (uint8_t t = 1; t <= 4; t++) { add(r, t, {t, 0}); add(r, t, {t, 1}); }
  CHECK(drain(r, 2) == "1.0 2.0 ", "first two");
  r.remove_targets([](uint32_t t) { return t == 1; });
  CHECK(drain(r) == "3.0 4.0 2.1 3.1 4.1 ", "target 1 removed: 3 is still next");
  Q n;  // removing the target whose turn it is passes the turn to the one after it
  for (uint8_t t = 1; t <= 4; t++) { add(n, t, {t, 0}); add(n, t, {t, 1}); }
  CHECK(drain(n, 2) == "1.0 2.0 ", "first two again");
  n.remove_targets([](uint32_t t) { return t == 3; });
  CHECK(drain(n) == "4.0 1.1 2.1 4.1 ", "target 3 removed: 4 is next");
  Q c;
  add(c, 1, {1}); add(c, 2, {2}); add(c, 3, {3});
  drain(c, 2); c.clear();
  CHECK(c.empty() && c.size() == 0, "cleared");
  add(c, 1, {1}); add(c, 2, {2}); add(c, 3, {3});
  CHECK(drain(c) == "1 2 3 ", "clear starts at the first target");
}

static void test_only_and_retries() {
  auto query = [](const F &f) { return f[0] >= 100; };
  Q q;
  F out{7};
  uint32_t t = 42;
  CHECK(!q.pop(out, t, 0) && out == F{7} && t == 42, "empty: outputs left alone");
  add(q, 1, {1});
  CHECK(!q.pop(out, t, 0, query) && out == F{7} && t == 42, "nothing passes: outputs left alone");
  add(q, R + 1, {2});
  CHECK(q.others_waiting() && q.others_waiting_except(query), "a command waits");
  CHECK(drain(q, 9, query) == "2 ", "while commands are held a retry may go, whatever it holds");
  add(q, R + 1, {101}); add(q, 5, {100});
  CHECK(drain(q, 9, query) == "100 101 ", "queries before retries");
  add(q, R + 1, {101});
  CHECK(drain(q) == "1 101 ", "commands before retries");
  add(q, R + 1, {101});
  CHECK(!q.others_waiting() && !q.others_waiting_except([](const F &) { return false; }), "retries are not others");
  q.clear();
  add(q, 5, {100});
  CHECK(q.others_waiting() && !q.others_waiting_except(query), "only a query waits");
  drain(q, 1);
  CHECK(!q.others_waiting(), "sent completely: nothing waits, before the next pop tidies up");
}

static void test_owners() {
  Q q;  // another owner's submission: finished ones go, one in the middle of a repeat finishes it
  add(q, 1, {1, 0}, false, 1, 3);
  drain(q, 1); q.next_tick();
  add(q, 1, {2, 0}, false, 2);
  CHECK(drain(q) == "2.0 ", "finished: dropped");
  add(q, 1, {1, 0}, false, 1, 3); add(q, 1, {1, 1}, false, 1, 3);
  drain(q, 3); q.next_tick();
  add(q, 1, {2, 0}, false, 2);
  CHECK(drain(q) == "1.1 2.0 ", "mid-repeat: that round ends, no further one");
  add(q, 1, {1, 0}, true, 1); add(q, 1, {1, 1}, true, 1); add(q, 1, {1, 2}, false, 1);
  drain(q, 1); q.next_tick();
  add(q, 1, {1, 3}, false, 1);
  CHECK(drain(q) == "1.1 1.3 ", "superseded mid-pass: the unsent required packet, then the new state");
}

// 100 queues, 120 commands each to 30-59 groups of one target. Returns the groups whose latest state never went out;
// `bare` = those of them that got a selector and no state at all.
static int mixed_groups(bool sending, int &bare) {
  unsigned rnd = 1;
  auto next = [&rnd](unsigned n) { rnd = rnd * 1103515245u + 12345u; return (rnd >> 16) % n; };
  int lost = 0;
  bare = 0;
  for (int run = 0; run < 100; run++) {
    Q q;
    q.set_max_size(100);
    const unsigned count = 30 + next(30);
    std::vector<int> latest(count, -1), state(count, -1), selector(count, -1);
    auto pop = [&]() {
      F out;
      uint32_t t;
      if (!q.pop(out, t, 0))
        return false;
      (out[1] == 1 ? selector : state)[out[0]] = out[2];
      return true;
    };
    for (uint8_t n = 0; n < 120; n++) {
      const uint8_t o = next(count);
      latest[o] = n;
      add(q, 1, {o, 1, n}, true, o + 100u);
      add(q, 1, {o, 2, n}, false, o + 100u);
      q.next_tick();
      if (next(4) == 0 && sending)
        pop();
    }
    while (pop()) {
    }
    for (unsigned o = 0; o < count; o++)
      if (latest[o] >= 0 && state[o] != latest[o]) {
        lost++;
        bare += selector[o] >= 0 && state[o] < 0;
      }
  }
  printf("%d groups without their latest state, %d of them selector only\n", lost, bare);
  return lost;
}

static void test_bound() {
  Q q;  // exactly at the bound nothing goes
  q.set_max_size(3);
  for (uint8_t o = 1; o <= 3; o++) { add(q, 1, {o}, false, o); q.next_tick(); }
  CHECK(q.size() == 3, "at the bound: all kept");
  add(q, 1, {4}, false, 4);
  CHECK(drain(q) == "2 3 4 ", "one over: the oldest goes");
  Q n;  // a target's newest submission is never dropped
  n.set_max_size(1);
  for (uint8_t t = 1; t <= 6; t++) add(n, t, {t});
  CHECK(drain(n) == "1 2 3 4 5 6 ", "newest of every target kept");
  Q r;  // retries do not count and go first
  r.set_max_size(1);
  add(r, 1, {1}); add(r, R + 1, {9});
  CHECK(r.size() == 2, "a retry does not count");
  add(r, 2, {2});
  CHECK(drain(r) == "1 2 ", "over the bound: retries go first");
  Q g;  // groups of different owners: never a selector without its state, and as many as fit
  g.set_max_size(100);
  for (uint8_t o = 1; o <= 101; o++) { add(g, 1, {o, 1}, true, o); add(g, 1, {o, 2}, false, o); g.next_tick(); }
  std::string want;
  for (int o = 52; o <= 101; o++) want += std::to_string(o) + ".1 " + std::to_string(o) + ".2 ";
  CHECK(drain(g) == want, "101 groups: the newest 50, each complete");
  Q m;  // the one being sent is finished, not cut after its selector
  m.set_max_size(4);
  add(m, 1, {1, 1}, true, 1); add(m, 1, {1, 2}, false, 1); m.next_tick();
  drain(m, 1);
  for (uint8_t o = 2; o <= 3; o++) { add(m, 1, {o, 1}, true, o); add(m, 1, {o, 2}, false, o); m.next_tick(); }
  CHECK(drain(m) == "1.2 3.1 3.2 ", "group 1 finishes, group 2 goes");
  Q same;  // one group sent over and over: its old selectors are not kept past the bound
  same.set_max_size(100);
  for (int n = 0; n < 160; n++) { add(same, 1, {7, 1}, true, 7); add(same, 1, {7, 2}, false, 7); same.next_tick(); }
  CHECK(same.size() <= 100, "one group 160 times: within the bound");
  Q sdk;  // a command that is no light's (target above 255), repeated fast: its old copies are not kept past the bound
  sdk.set_max_size(100);
  for (uint8_t o = 1; o <= 20; o++) { add(sdk, 300, {o, 1}, true, o); add(sdk, 300, {o, 2}, false, o); sdk.next_tick(); }
  for (uint8_t n = 0; n < 150; n++) { add(sdk, 400, {99, n}, true); sdk.next_tick(); }
  CHECK(sdk.size() <= 100, "repeated command: within the bound");
  const std::string sent = " " + drain(sdk);
  for (int o = 1; o <= 20; o++)
    CHECK(sent.find(" " + std::to_string(o) + ".2 ") != std::string::npos, "every group still gets its state");
  Q mix;  // a target's own unsent power-on is not kept once another owner's submission is the newest there
  mix.set_max_size(2);
  add(mix, 1, {0x80}, true); add(mix, 1, {1}); mix.next_tick();
  add(mix, 1, {2}); mix.next_tick();
  add(mix, 1, {3}, false, 9);
  CHECK(drain(mix) == "2 3 ", "the state may be dropped too, so its power-on is not protected");
  // Many groups (4105 in all) on one target, commanded again in mixed order past the bound. Queued before anything is sent, no
  // group may get only its selector. With sending under way that can happen (a selector goes out, then the newer
  // command is dropped), but no more groups may miss their latest state than with "always drop the oldest" (656).
  int bare = 0;
  CHECK(mixed_groups(false, bare) <= 733 && bare == 0, "as many as by dropping the oldest, none with only its selector");
  CHECK(mixed_groups(true, bare) < 656, "fewer groups miss their latest state than by dropping the oldest");
  Q p;  // power-ons waiting under a newer state always survive
  p.set_max_size(10);
  auto lights = [&p](int n) {
    p.clear();
    for (int l = 1; l <= n; l++) { add(p, l, {0x80}, true); add(p, l, {1}); }
    p.next_tick();
    for (int l = 1; l <= n; l++) add(p, l, {2});
    int on = 0;
    F out; uint32_t t;
    while (p.pop(out, t, 0)) on += out[0] == 0x80;
    p.next_tick();
    return on;
  };
  CHECK(lights(10) == 10, "10 lights, bound 10: all power-ons go out");
  CHECK(lights(30) == 30, "three times the bound: still all of them");
  p.clear();  // one light switched many times: past twice the bound one power-on is enough
  for (int n = 0; n < 40; n++) { add(p, 1, {0x80}, true); add(p, 1, {1}); p.next_tick(); }
  CHECK(p.size() <= 20, "one light: within twice the bound");
  CHECK(drain(p).find("128 1 ") != std::string::npos, "and its last power-on stays, before its state");
  Q d;  // a submission with only repeats left goes before older ones never sent, whatever the target
  d.set_max_size(4);
  add(d, 1, {1}, false, 1); add(d, 1, {2}, false, 2); add(d, 2, {3}, false, 3); add(d, 2, {4}, false, 4);
  d.slots_[1].submissions[0].first_pass_done = true;
  add(d, 3, {5});
  CHECK(drain(d) == "1 4 5 2 ", "3 had only repeats left: it went");
  Q l;  // otherwise the target with the most waiting gives one up
  l.set_max_size(5);
  add(l, 1, {1}, false, 1); add(l, 1, {2}, false, 2);
  add(l, 2, {3}, false, 3); add(l, 2, {4}, false, 4); add(l, 2, {5}, false, 5);
  add(l, 3, {6});
  CHECK(drain(l) == "1 4 6 2 5 ", "3 went, from the longest");
}

// A command for `lights`; with `group`, a temporary group's.
static void cmd(Q &q, uint32_t target, F data, const F &lights, bool required = false, uint8_t repeats = 1,
                std::shared_ptr<Q::Group> group = nullptr) {
  q.push(target, data, required, 0, F(lights), repeats, true, group);
}
static std::shared_ptr<Q::Group> group_of(const F &ids) {
  return std::make_shared<Q::Group>(Q::Group{ids, ids, {1}, 0, false});
}
static Q::Lights bits(const F &ids) {
  Q::Lights b;
  for (uint8_t id : ids) b.set(id);
  return b;
}

// The bound and "a new command ends every older one for its lights" together.
static void test_bound_and_cancel() {
  const uint32_t G = 300;
  for (int room = 0; room < 2; room++) {
    // Light 1's own power-on, cut down by a group, is still needed when 1's part of that group comes back as its own
    // command (light 3 was cancelled). The bound leaves it alone.
    Q q;
    q.set_max_size(room ? 2 : 1);
    cmd(q, 1, {80}, {1}, true); cmd(q, 1, {1}, {1}); q.next_tick();
    cmd(q, G, {2}, {1, 3}, false, 1, group_of({1, 3})); q.next_tick();
    CHECK(q.size() == 2, "the group replaced the state, not the power-on");
    auto rest = q.cancel(bits({3}));
    CHECK(rest.size() == 1 && rest[0].group->ids == F({1, 3}), "the group comes back to be cut");
    q.insert(1, 1, {Q::Packet{{3}, false, false, {1}}}, 1, rest[0].order, false, nullptr);
    cmd(q, 50, {5}, {50});
    CHECK(drain(q) == "80 5 3 ", "power-on, then the state, even past twice the bound");
  }
  { // a group's power command that comes back for one light, with a newer state behind it
    Q q;
    q.set_max_size(2);
    cmd(q, G, {2}, {1, 3}, false, 1, group_of({1, 3})); q.next_tick();
    cmd(q, 1, {4}, {1}); q.next_tick();
    auto rest = q.cancel(bits({3}));
    CHECK(rest.size() == 1 && q.newer_queued(1, rest[0].order) && !q.newer_queued(3, rest[0].order), "1 has a newer one");
    q.insert(1, 1, {Q::Packet{{80}, true, false, {1}}}, 1, rest[0].order, true, nullptr);
    cmd(q, 50, {5}, {50});
    CHECK(drain(q) == "80 5 4 ", "the bound does not take the power command");
  }
  { // the bound takes a group away: what waited for it goes out, and nothing of the group does
    Q q;
    q.set_max_size(4);
    cmd(q, 50, {50}, {50});
    cmd(q, G, {1, 1}, {1, 3}, true); cmd(q, G, {1, 2}, {1, 3}); q.next_tick();
    cmd(q, 1, {1}, {1}); q.next_tick();
    CHECK(drain(q, 2) == "50 1.1 ", "1 waits for the older group");
    Q r;
    r.set_max_size(4);
    cmd(r, G, {1, 1}, {1, 3}, true); cmd(r, G, {1, 2}, {1, 3}); r.next_tick();
    cmd(r, 1, {1}, {1}); r.next_tick();
    r.push(G, {2, 1}, true, 77, {20, 21}, 1); r.push(G, {2, 2}, false, 77, {20, 21}, 1);
    CHECK(drain(r) == "2.1 1 2.2 ", "the old group went whole, 1 waits for nothing");
  }
  { // repeats ended by a newer command free the room: nothing is dropped for the bound
    Q q;
    q.set_max_size(3);
    cmd(q, 1, {1}, {1}, false, 3); drain(q, 1); q.next_tick();
    cmd(q, 3, {2}, {3}); cmd(q, 4, {3}, {4}); q.next_tick();
    cmd(q, G, {4}, {1, 5});
    CHECK(q.size() == 3 && drain(q) == "2 3 4 ", "1's repeats made room for the group");
  }
  { // light 1, a group with it and light 1 again in one loop pass: the last state is sent last
    Q q;
    cmd(q, 1, {80}, {1}, true); cmd(q, 1, {1}, {1}); cmd(q, G, {2}, {1, 3}); cmd(q, 1, {3}, {1});
    CHECK(drain(q) == "80 2 3 ", "1's second state does not join its first command, which goes before the group");
  }
  { // two groups cut by one cancel come back newest first, so the older one is queued knowing the newer one
    Q q;
    cmd(q, G, {1}, {1, 3, 4}, false, 1, group_of({1, 3, 4})); q.next_tick();
    q.push(G, {2}, false, 77, {1, 3, 5}, 1, true, group_of({1, 3, 5}));
    auto rest = q.cancel(bits({1}));
    CHECK(rest.size() == 2 && rest[0].group->ids == F({1, 3, 5}) && rest[1].group->ids == F({1, 3, 4}),
          "newest first");
  }
  { // cancel: a group already sent once is not sent again for its other lights, one not sent yet is
    Q q;
    cmd(q, G, {1}, {1, 3}, false, 3, group_of({1, 3}));
    drain(q, 1); q.next_tick();
    CHECK(q.cancel(bits({1})).empty() && drain(q).empty(), "sent: only its repeats are lost");
    cmd(q, G, {1}, {1, 3}, false, 3, group_of({1, 3}));
    CHECK(q.cancel(bits({1})).size() == 1 && drain(q).empty(), "not sent: handed back");
  }
  { // cancel: commands that also reach other lights (a batch), or unknown ones, end their repeats
    for (const F &lights : {F{1, 3}, F{0}}) {
      Q q;
      cmd(q, G, {1}, lights, false, 3); q.next_tick();
      CHECK(q.cancel(bits({1})).empty() && drain(q) == "1 ", "not sent yet: goes out once");
      cmd(q, G, {1}, lights, false, 3); drain(q, 1); q.next_tick();
      q.cancel(bits({1}));
      CHECK(drain(q).empty(), "sent: no more repeats");
    }
    Q o;
    cmd(o, 4, {1}, {4}, false, 3);
    o.cancel(bits({1}));
    CHECK(drain(o) == "1 1 1 ", "another light's repeats stay");
  }
  { // take_dropped: the lights whose required packets the bound took before they were sent
    auto fill = [](Q &q) { q.next_tick(); q.push(G, {7}, false, 77, {30}, 1); };
    Q q;
    q.set_max_size(1);
    cmd(q, G, {80}, {1, 3}, true); cmd(q, G, {1}, {1, 3}); q.next_tick();
    CHECK(q.take_dropped().none(), "nothing dropped yet");
    fill(q);
    CHECK(drain(q) == "7 " && q.take_dropped() == bits({1, 3}) && q.take_dropped().none(), "reported once");
    Q s;  // only a state: those lamps were on already
    s.set_max_size(1);
    cmd(s, G, {1}, {1, 3}); fill(s);
    CHECK(drain(s) == "7 " && s.take_dropped().none(), "no power command lost");
    Q d;  // sent, repeats left
    d.set_max_size(1);
    cmd(d, G, {80}, {1}, true, 3); cmd(d, G, {1}, {1}, false, 3); drain(d, 3); d.set_max_size(0);
    d.next_tick(); d.push(G, {7}, false, 77, {30}, 1);
    CHECK(d.take_dropped().none(), "sent before: not reported");
    Q u;  // unknown lights, and a lamp's settings
    u.set_max_size(1);
    cmd(u, G, {1}, {0}, true); fill(u);
    CHECK(drain(u) == "7 " && u.take_dropped().none(), "unknown lights: nothing to say");
    u.push(G, {2}, true, 0, {1}, 1, false); fill(u);
    CHECK(drain(u) == "7 " && u.take_dropped().none(), "settings: no power command");
  }
  { // settings replace nothing, and nothing waits for them
    Q q;
    cmd(q, 1, {1}, {1});
    q.push(G, {2}, true, 0, {1}, 1, false);
    CHECK(drain(q) == "1 2 " && q.empty(), "both go out");
  }
  { // light_aired_since
    Q q;
    F out;
    uint32_t t;
    cmd(q, 1, {1}, {1}); q.pop(out, t, 1000);
    CHECK(q.light_aired_since(1, 1000) && q.light_aired_since(1, 999) && !q.light_aired_since(1, 1001) &&
              !q.light_aired_since(3, 0), "on air at or after");
  }
}

// A group's selector goes out until every lamp it leaves out has had enough of them.
static void test_selectors() {
  auto select = [](Q &q, const F &ids, uint8_t name, bool direct = false, bool repeat = true) {
    auto s = std::make_shared<Q::Selector>();
    for (uint8_t id : {1, 3, 4}) s->keyed.set(id);
    s->named = bits(ids);
    s->direct = direct;
    s->repeat = repeat;
    q.push(300, {name}, true, 0, F(ids), 1, true, group_of(ids), s);
  };
  { // a new state before anything went out: the old selector has nothing to select for
    Q q;
    select(q, {1, 3}, 1); cmd(q, 300, {2}, {1, 3}); q.next_tick();
    select(q, {1, 3}, 3); cmd(q, 300, {4}, {1, 3}); q.next_tick();
    CHECK(drain(q) == "3 3 3 4 ", "the old selector is dropped");
  }
  { // but it stays for a power command that still has to go out
    Q q;
    q.set_selects(1);
    select(q, {1, 3}, 1); cmd(q, 300, {80}, {1, 3}, true); cmd(q, 300, {2}, {1, 3}); q.next_tick();
    select(q, {1, 3}, 3); cmd(q, 300, {4}, {1, 3}); q.next_tick();
    CHECK(drain(q) == "1 80 3 4 ", "selector and power command, without the old state");
  }
  { // relayed selectors reach further than direct ones
    Q q;
    select(q, {1, 3}, 1); cmd(q, 300, {2}, {1, 3}); q.next_tick();
    CHECK(drain(q) == "1 1 1 2 ", "4 has heard three");
    select(q, {4}, 3, true); cmd(q, 300, {4}, {4}); q.next_tick();
    CHECK(drain(q) == "3 3 3 4 ", "direct: 1 and 3 get three");
    select(q, {4}, 5); cmd(q, 300, {6}, {4}); q.next_tick();
    CHECK(drain(q) == "5 5 5 6 ", "relayed: they were selected by a relayed one and may not have heard the direct ones");
    select(q, {4}, 7); cmd(q, 300, {8}, {4}); q.next_tick();
    CHECK(drain(q) == "7 8 ", "now they have");
  }
  { // a lamp that is new in the group must hear a selector that names it, or it misses the command
    Q q;
    select(q, {1}, 1); cmd(q, 300, {2}, {1}); q.next_tick();
    CHECK(drain(q) == "1 1 1 2 ", "after a start");
    select(q, {1, 3}, 3); cmd(q, 300, {4}, {1, 3}); q.next_tick();
    CHECK(drain(q) == "3 3 3 4 ", "3 is new: it gets three");
    select(q, {1, 3}, 5); cmd(q, 300, {6}, {1, 3}); q.next_tick();
    CHECK(drain(q) == "5 6 ", "now it has had them");
    select(q, {1, 3, 4}, 7, true); cmd(q, 300, {8}, {1, 3, 4}); q.next_tick();
    CHECK(drain(q) == "7 7 7 8 ", "4 gets three direct ones");
    select(q, {1, 3, 4}, 9); cmd(q, 300, {10}, {1, 3, 4}); q.next_tick();
    CHECK(drain(q) == "9 9 9 10 ", "the relayed command may reach it where the direct selectors did not");
    select(q, {1, 3, 4}, 11, true); cmd(q, 300, {12}, {1, 3, 4}); q.next_tick();
    CHECK(drain(q) == "11 12 ", "a relayed selector counts for a direct command too");
  }
  { // a direct selector does not make a lamp out of range one in range
    Q q;
    select(q, {1, 3}, 1); cmd(q, 300, {2}, {1, 3}); q.next_tick();
    CHECK(drain(q) == "1 1 1 2 ", "both, relayed");
    select(q, {1, 3}, 3, true); cmd(q, 300, {4}, {1, 3}); q.next_tick();
    CHECK(drain(q) == "3 4 ", "both, direct");
    select(q, {3}, 5, true); cmd(q, 300, {6}, {3}); q.next_tick();
    CHECK(drain(q) == "5 5 5 6 ", "3 alone, direct");
    select(q, {3}, 7); cmd(q, 300, {8}, {3}); q.next_tick();
    CHECK(drain(q) == "7 7 7 8 ", "1 was selected by relayed ones, and only direct ones left it out");
    select(q, {1, 3}, 9, true); cmd(q, 300, {10}, {1, 3}); q.next_tick();
    CHECK(drain(q) == "9 9 9 10 ", "both again, direct");
    select(q, {3}, 11, true); cmd(q, 300, {12}, {3}); q.next_tick();
    CHECK(drain(q) == "11 11 11 12 ", "3 alone, direct");
    select(q, {3}, 13); cmd(q, 300, {14}, {3}); q.next_tick();
    CHECK(drain(q) == "13 14 ", "relayed ones had left 1 out before: direct ones were enough");
  }
  { // diagnostics: counted, never repeated
    Q q;
    select(q, {1}, 1, false, false); cmd(q, 300, {2}, {1}); q.next_tick();
    CHECK(drain(q) == "1 2 ", "once");
    select(q, {1}, 3); cmd(q, 300, {4}, {1}); q.next_tick();
    CHECK(drain(q) == "3 3 4 ", "the first one counts");
  }
}

// A temporary group's first pass is not interrupted by questions, and nothing else changes its turn.
static void test_questions_and_groups() {
  auto group = [](Q &q, uint8_t name, const F &ids, bool power = false, uint8_t repeats = 1) {
    auto s = std::make_shared<Q::Selector>();
    for (int id = 1; id <= 40; id++) s->keyed.set(id);
    s->named = bits(ids);
    const auto g = group_of(ids);
    q.push(300, {name, 0}, true, name, F(ids), repeats, true, g, s);
    if (power) q.push(300, {name, 80}, true, name, F(ids), repeats, true, g);
    q.push(300, {name, 1}, false, name, F(ids), repeats, true, g);
  };
  auto ask = [](Q &q, uint32_t target, uint8_t name, const F &ids, uint8_t repeats = 1) {
    const Q::Lights asks = bits(ids);
    q.push(target, {name}, false, 0, {}, repeats, true, nullptr, nullptr, &asks);
  };
  { // questions to other lamps: before the group begins, or after its first pass
    Q q;
    ask(q, 400, 100, {9}); ask(q, 400, 101, {9}); ask(q, 401, 102, {9}); q.next_tick();
    group(q, 1, {1, 3}, true); q.next_tick();
    CHECK(drain(q) == "100 102 1.0 1.0 1.0 1.80 1.1 101 ", "not between selector and command");
  }
  { // a question to one of its lamps, or to all: only after the first pass, also when the group has not begun
    for (uint8_t asked : {3, 0})
      for (uint32_t target : {400u, R + 1}) {
        Q q;
        ask(q, target, 100, {asked}); q.next_tick();
        group(q, 1, {1, 3}); cmd(q, 5, {5}, {5}); q.next_tick();
        CHECK(drain(q) == "1.0 5 1.0 1.0 1.1 100 ", "the lamp has its command first");
      }
  }
  { // before the group's repeats: those are for lamps that missed the first
    Q q;
    group(q, 1, {1, 3}, false, 2); q.next_tick();
    ask(q, 400, 100, {3}, 2); q.next_tick();
    CHECK(drain(q) == "1.0 1.0 1.0 1.1 100 1.0 100 1.1 ", "then they take turns");
  }
  { // only questions allowed (listen priority): one to other lamps goes while the group has not begun, and none after that
    auto questions = [](const F &f) { return f[0] >= 100; };
    for (uint32_t target : {400u, R + 1}) {
      Q q;
      group(q, 1, {1, 3}); q.next_tick();
      ask(q, target, 100, {9}); q.next_tick();
      CHECK(drain(q, 1, questions) == "100 ", "not begun");
      ask(q, target, 101, {3}); q.next_tick();
      CHECK(drain(q, 1, questions).empty(), "its own lamp");
      q.remove_targets([&](uint32_t t) { return t == target; });
      CHECK(drain(q, 1) == "1.0 ", "it begins");
      ask(q, target, 102, {9}); q.next_tick();
      CHECK(drain(q, 1, questions).empty(), "begun");
      CHECK(drain(q) == "1.0 1.0 1.1 102 ", "and the question is not lost");
    }
  }
  { // what is no question but sets no light either (pairing, the clock) keeps its turn
    Q q;
    group(q, 1, {1, 3}); q.next_tick();
    add(q, 500, {50}); q.next_tick();
    CHECK(drain(q) == "1.0 50 1.0 1.0 1.1 ", "not held");
  }
  { // two questions of one submission: both sets of lamps count
    for (uint8_t first : {3, 9}) {
      Q q;
      ask(q, 400, 100, {first}); ask(q, 400, 101, {static_cast<uint8_t>(12 - first)}); q.next_tick();
      group(q, 1, {1, 3}); q.next_tick();
      CHECK(drain(q) == "1.0 1.0 1.0 1.1 100 101 ", "after the command");
    }
  }
  { // commands to single lamps and to several groups keep their turns, whether questions wait or not
    for (bool asking : {false, true}) {
      Q q;
      group(q, 1, {1, 3}); q.next_tick();
      if (asking) { ask(q, 400, 100, {9}); ask(q, 401, 101, {1}); q.next_tick(); }
      for (uint8_t id : {5, 6, 7}) { cmd(q, id, {id, 80}, {id}, true); cmd(q, id, {id, 1}, {id}); }
      group(q, 2, {8, 9}); q.next_tick();
      const std::string want = "1.0 5.80 6.80 7.80 1.0 5.1 6.1 7.1 1.0 1.1 ";
      const std::string got = drain(q);
      std::string sent = got;
      for (const char *x : {"100 ", "101 "})
        if (sent.find(x) != std::string::npos) sent.erase(sent.find(x), 4);
      CHECK(sent == want + "2.0 2.0 2.0 2.1 ", "each target in turn");
      CHECK(!asking || got.find("101 ") > got.find("1.1 "), "the question to lamp 1 comes after its command");
    }
  }
  { // random: the rule holds, everything goes out, and a lamp's command never waits longer than one turn of every target
    unsigned rnd = 7;
    auto next = [&rnd](unsigned n) { rnd = rnd * 1103515245u + 12345u; return (rnd >> 16) % n; };
    int worst = 0;
    for (int run = 0; run < 300; run++) {
      Q q;
      q.set_max_size(1000);
      std::array<int, 256> waited{};  // frames of others while a lamp's own new command waits
      F out;
      uint32_t t;
      auto step = [&]() {
        std::set<uint32_t> targets;
        for (const auto &s : q.slots_)
          for (const auto &sub : s.submissions)
            if (!sub.first_pass_done) targets.insert(s.target);  // repeats wait for everything new
        if (!q.pop(out, t, 0)) return false;
        if (t >= 400)
          for (const auto &s : q.slots_)
            for (const auto &sub : s.submissions)
              CHECK(s.target != 300 || sub.first_pass_done ||
                        (!sub.started() && !(sub.lights & bits({out[1], out[2]})).any()), "no question into a first pass");
        for (uint32_t x : targets)
          if (x < 300) waited[x] = x == t ? 0 : waited[x] + 1, worst = std::max(worst, waited[x]);
        return true;
      };
      for (uint8_t n = 0; n < 60; n++) {
        const uint8_t a = 1 + next(12), b = 1 + next(12);
        const unsigned what = next(4);
        if (what == 0) group(q, n, {a, static_cast<uint8_t>(a + 1), b}, next(2), 1 + next(3));
        if (what == 1) { cmd(q, a, {n, 80}, {a}, true, 2); cmd(q, a, {n, 1}, {a}, false, 2); }
        if (what >= 2) {
          const Q::Lights asks = bits({a, b});
          q.push(next(3) ? 400 + next(3) : R + next(3), {n, a, b}, false, n + 1u, {}, 1 + next(3), true, nullptr, nullptr, &asks);
        }
        q.next_tick();
        for (unsigned i = next(5); i > 0; i--) step();
      }
      int left = 0;
      while (step()) CHECK(++left < 5000, "it ends");
      CHECK(q.empty(), "all out");
    }
    CHECK(worst <= 40, "no lamp waits long");
    printf("a lamp's command waited %d frames at most\n", worst);
  }
}

// An older command never repeats once a newer one for one of its lights is queued.
static void test_no_repeats_after_newer() {
  { // a handler commands lamp 1 between two packets of a group: the group's later packet does not bring the repeats back
    Q q;
    cmd(q, 300, {1}, {1, 4}, false, 3); cmd(q, 1, {9}, {1}, false, 3); cmd(q, 300, {2}, {3}, false, 3); q.next_tick();
    CHECK(drain(q) == "1 2 9 9 9 ", "lamp 1 ends with the newer state");
  }
  { // put back in its old place, before a command for unknown lights; then a group with no lamp in common
    for (int gap = 0; gap < 4; gap++) {
      Q q;
      cmd(q, 300, {1}, {1, 3, 4}, false, 3, group_of({1, 3, 4})); q.next_tick();
      cmd(q, 200, {5}, {0}, true, 3); q.next_tick();
      const auto rest = q.cancel(bits({1}));
      CHECK(rest.size() == 1, "taken out");
      q.insert(300, 34, {{{2}, false, false, {3, 4}}}, 3, rest[0].order, false, group_of({3, 4}));
      std::string s = drain(q, gap); q.next_tick();
      q.push(300, {7}, false, 56, {5, 6}, 3, true, group_of({5, 6}));
      s += drain(q, 50);
      CHECK(q.empty() && s.find("2 ") == 0 && s.find("2 ", 1) == std::string::npos && s.find("7 ") != std::string::npos,
            "once, and everything goes out");
    }
  }
  { // put back next to a newer command for another lamp: keeps its repeats
    Q q;
    cmd(q, 300, {1}, {1, 3, 4}, false, 3, group_of({1, 3, 4})); q.next_tick();
    cmd(q, 9, {9}, {9}, false, 3); q.next_tick();
    const auto rest = q.cancel(bits({1}));
    q.insert(300, 34, {{{2}, false, false, {3, 4}}}, 3, rest[0].order, false, group_of({3, 4}));
    const std::string s = drain(q);
    CHECK(std::count(s.begin(), s.end(), '2') == 3, "keeps its repeats");
  }
}

static void test_ticks_sizes_lights() {
  Q q;
  q.tick_ = 0xFFFFFFFF;
  q.next_tick();
  CHECK(q.tick_ == 1, "tick 0 is skipped");
  CHECK(q.push(1, {1}, false, 0, {0, 5}, 2) == F({0, 5}), "first command of this tick");
  CHECK(q.push(1, {2}, false, 0, {5, 6}, 2) == F({6}), "5 was reported already");
  CHECK(q.size() == 2 && q.contains({2}) && !q.contains({3}), "two waiting");
  CHECK(q.unsent_for_light(6) && !q.unsent_for_light(7), "unsent for 6");
  CHECK(q.light_recently_commanded(77, 0, 10), "a queued whole-mesh command counts for every light");
  F out;
  uint32_t t;
  CHECK(q.pop(out, t, 1000) && t == 1 && q.size() == 1, "size drops with every packet sent");
  CHECK(q.light_aired(0) && q.light_air_at(0) == 1000 && !q.light_aired(6), "air time kept");
  while (q.pop(out, t, 1000)) {
  }
  CHECK(q.empty(), "tidied up");
  CHECK(q.light_recently_commanded(77, 1009, 10) && !q.light_recently_commanded(77, 1010, 10), "hold ends");
  q.next_tick();
  CHECK(q.push(1, {1}, false, 0, {5}, 1) == F({5}), "a new tick reports again");
}

// millis() starts again after 49.7 days: old times must be gone by then, and recent ones kept.
static void test_old_is_forgotten() {
  Q q;
  F out;
  uint32_t t;
  q.push(7, F{1, 2}, true, 0, {7}, 1);  // power
  q.next_tick();
  CHECK(q.pop(out, t, 1000), "sent");
  q.forget_old(1000 + 60000);
  CHECK(q.light_aired(7) && q.light_powered_within(7, 2000, 3000), "a minute later nothing is forgotten");
  q.forget_old(1000 + Q::OLD_MS);
  CHECK(!q.light_powered_within(7, 1500, 3000), "49.7 days later: not powered just now");
  CHECK(!q.light_recently_commanded(7, 1500, 3000), "nor commanded just now");
  CHECK(!q.light_aired(7) && !q.light_aired_since(7, 1000 + 25 * Q::OLD_MS), "nor on air since a later time");
}

int main() {
  test_old_is_forgotten();
  test_turns();
  test_only_and_retries();
  test_owners();
  test_bound();
  test_bound_and_cancel();
  test_selectors();
  test_questions_and_groups();
  test_no_repeats_after_newer();
  test_ticks_sizes_lights();
  printf("ALL OK\n");
}
