// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// fastcon_route.h alone: which bridge a light's command goes to, what waits, what falls back.
#include <algorithm>
#include <map>
#include <memory>
#include <string>
#include "fastcon_route.h"
#include "check.h"

int g_failed = 0, g_checks = 0;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;
static const Bytes OFF = {0}, RED = {0xff, 0, 255, 0, 0, 0}, BLUE = {0xff, 255, 0, 0, 0, 0};

struct Link : LampLink {
  Taken answer{Taken::YES};
  uint32_t next{100};
  std::vector<std::pair<Bytes, bool>> got;
  Taken send_lamp(uint8_t, const Bytes &data, bool power, uint32_t &id) override {
    if (answer == Taken::YES) {
      got.emplace_back(data, power);
      id = ++next;
    }
    return answer;
  }
  std::vector<int> routed;
  void lamp_routed(uint8_t light) override { routed.push_back(light); }
};
struct Light : RouteClient {
  LampRouter *router{nullptr};
  std::vector<std::pair<Bytes, bool>> here;
  std::vector<bool> copies;
  int sent{0};
  bool on{false};
  void send_here(const Bytes &data, bool power, const char *) override {
    here.emplace_back(data, power);
    copies.push_back(router->same_command(7));
    router->commanded(7);  // as the controller's callback does for every command
  }
  void sent_elsewhere() override { sent++; }
  bool lamp_on() const override { return on; }
  std::vector<bool> told;
  void may_be_off(bool maybe) override { told.push_back(maybe); }
};
struct Rig {
  Link link;
  Light light;
  LampRouter r;
  explicit Rig(SendFrom mode = SendFrom::OTHER) {
    light.router = &r;
    r.set_link(&link);
    r.add(7, mode, &light);
  }
};

static void test_modes() {
  Rig a(SendFrom::THIS), b(SendFrom::OTHER);
  Rig z;
  z.r.add(0, SendFrom::OTHER, &z.light);
  CHECK(!z.r.elsewhere(0) && z.r.lights().size() == 1);
  CHECK(!a.r.elsewhere(7) && a.r.lights().empty() && b.r.elsewhere(7) && !b.r.elsewhere(8));
}

static void test_normal() {
  Rig t;
  t.r.send(7, RED, true, 1000);
  CHECK(t.link.got.size() == 1 && t.link.got[0].second && t.r.busy(7) && t.r.owns(7, 101) && !t.r.owns(7, 100));
  t.r.result(7, 101, "accepted", 1100);
  CHECK(t.r.busy(7));
  t.r.result(7, 101, "sent", 1200);
  CHECK(!t.r.busy(7) && t.light.sent == 1 && t.light.here.empty());
}

// The clock goes on while a loop pass runs: what a callback did is a little later than the pass.
static void test_later_than_the_pass() {
  Rig t;
  t.r.send(7, RED, true, 5001);
  t.r.send(7, BLUE, false, 5001);  // waits for its gap
  t.r.loop(5000);
  CHECK(t.link.got.size() == 1 && t.light.here.empty() && t.r.busy(7));
  t.r.loop(5300);
  CHECK(t.link.got.size() == 2);
}

// Many commands in a row: at most one per gap goes out, and the last one always does.
static void test_newest_wins() {
  Rig t;
  t.r.send(7, RED, true, 1000);
  for (uint32_t now = 1001; now < 1100; now++)
    t.r.send(7, {0x80, 1, 2, 3, 0, (uint8_t) now}, false, now), t.r.loop(now);
  t.r.send(7, BLUE, false, 1100);
  t.r.loop(1150);
  CHECK(t.link.got.size() == 1);
  t.r.loop(1200);
  CHECK(t.link.got.size() == 2 && t.link.got[1].first == BLUE);
  CHECK(t.link.got[1].second);  // the first one has not been accepted: its power command is asked for again
  t.r.result(7, 101, "replaced", 1201);  // late word about the old one
  CHECK(t.r.busy(7) && t.light.here.empty());
}

static void test_link_down() {
  Rig t;
  t.link.answer = LampLink::Taken::DOWN;
  t.r.send(7, RED, true, 1000);
  CHECK(t.light.here.size() == 1 && t.light.here[0].first == RED && t.light.here[0].second && !t.light.copies[0]);
  CHECK(!t.r.busy(7));
  t.link.answer = LampLink::Taken::YES;
  t.r.link_up(30000);  // soon back: the lamp may only hear the other bridge
  CHECK(t.link.got.size() == 1 && t.link.got[0].first == RED && t.link.got[0].second);
  t.r.link_up(31000);
  CHECK(t.link.got.size() == 1);  // once
}

static void test_owed_expires_and_yields() {
  Rig t;
  t.link.answer = LampLink::Taken::DOWN;
  t.r.send(7, RED, true, 1000);
  t.link.answer = LampLink::Taken::YES;
  t.r.link_up(62000);
  CHECK(t.link.got.empty());  // too long ago
  Rig u;
  u.link.answer = LampLink::Taken::DOWN;
  u.r.send(7, RED, true, 1000);
  u.r.commanded(7);  // a group light, for example
  u.link.answer = LampLink::Taken::YES;
  u.r.link_up(2000);
  CHECK(u.link.got.empty());
}

static void test_link_drops_in_the_middle() {
  Rig t;  // before it is accepted: from here at once, and the link keeps trying
  t.r.send(7, RED, true, 1000);
  t.r.link_down(1100);
  CHECK(t.light.here.size() == 1 && t.light.here[0].second && t.light.copies[0]);
  t.r.link_down(1200);
  CHECK(t.light.here.size() == 1);
  t.r.link_up(3000);
  CHECK(t.link.got.size() == 1);
  t.r.result(7, 101, "accepted", 3100);
  t.r.result(7, 101, "sent", 3200);
  CHECK(!t.r.busy(7) && t.light.here.size() == 1);
  Rig u;  // accepted: the other bridge sends it
  u.r.send(7, RED, true, 1000);
  u.r.result(7, 101, "accepted", 1050);
  u.r.link_down(1100);
  CHECK(u.light.here.empty());
  u.r.result(7, 101, "not_confirmed", 16050);
  CHECK(u.light.here.empty() && !u.r.busy(7));
  // Whether it is on is not known, so the next one from here carries the power command.
  u.link.answer = LampLink::Taken::DOWN;
  u.r.send(7, BLUE, false, 17000);
  CHECK(u.light.here.size() == 1 && u.light.here[0].second);
  Rig v;  // one that still waits for its turn
  v.r.send(7, RED, true, 1000);
  v.r.send(7, OFF, false, 1050);
  v.r.link_down(1100);
  CHECK(v.light.here.size() == 1 && v.light.here[0].first == OFF && !v.light.here[0].second && !v.light.copies[0]);
}

static void test_refused_and_no_answer() {
  for (const char *what : {"refused", "no_answer"}) {
    Rig t;
    t.r.send(7, RED, true, 1000);
    t.r.result(7, 101, what, 11000);
    CHECK(t.light.here.size() == 1 && t.light.here[0].first == RED && t.light.here[0].second && !t.light.copies[0]);
    CHECK(!t.r.busy(7));
  }
  Rig t;
  t.r.send(7, RED, true, 1000);
  t.r.result(7, 101, "replaced", 1100);  // a command from elsewhere took over
  CHECK(t.light.here.empty() && !t.r.busy(7));
}

static void test_busy_link() {
  Rig t;
  t.link.answer = LampLink::Taken::BUSY;
  t.r.send(7, RED, true, 1000);
  for (uint32_t now = 1000; now < 5000; now += 10)
    t.r.loop(now);
  CHECK(t.light.here.empty() && t.r.busy(7));
  t.link.answer = LampLink::Taken::YES;
  t.r.loop(5200);
  CHECK(t.link.got.size() == 1 && t.link.got[0].second);
  Rig u;
  u.link.answer = LampLink::Taken::BUSY;
  u.r.send(7, RED, true, 1000);
  for (uint32_t now = 1000; now < 11300; now += 10)
    u.r.loop(now);
  CHECK(u.light.here.size() == 1 && !u.r.busy(7));
}

static void test_group_power() {
  Rig t;
  t.r.send(7, RED, 1000);
  t.light.on = true;
  t.r.result(7, 101, "sent", 1100);
  t.r.send(7, BLUE, 2000);
  CHECK(t.link.got.size() == 2 && t.link.got[0].second && !t.link.got[1].second);
}

// A link with 8 places, as the real one: a newer command for a lamp takes its own place, any other needs a free one.
struct NarrowLink : LampLink {
  struct Open { uint8_t light; uint32_t id, at; };
  std::vector<Open> open;
  std::vector<int> taken = std::vector<int>(256);
  uint32_t next{0}, now{0};
  int asked_when_full{0};
  Taken send_lamp(uint8_t light, const Bytes &, bool, uint32_t &id) override {
    auto own = std::find_if(open.begin(), open.end(), [&](const Open &o) { return o.light == light; });
    if (own != open.end())
      open.erase(own);
    else if (open.size() >= 8) {
      asked_when_full++;
      return Taken::BUSY;
    }
    id = ++next;
    open.push_back({light, id, now});
    taken[light]++;
    return Taken::YES;
  }
};

// `n` lamps on a narrow link.
struct Crowd {
  NarrowLink link;
  LampRouter r;
  std::vector<std::unique_ptr<Light>> lights;
  explicit Crowd(int n) {
    r.set_link(&link);
    for (int i = 1; i <= n; i++) {
      lights.push_back(std::make_unique<Light>());
      lights.back()->router = &r;
      r.add(i, SendFrom::OTHER, lights.back().get());
    }
  }
  void send(int i, const Bytes &data) { r.send(i, data, false, link.now); }
  void finish_oldest() {
    const auto o = link.open.front();
    link.open.erase(link.open.begin());
    aired[o.light]++;
    r.result(o.light, o.id, "sent", link.now);
  }
  std::map<int, int> aired;
};

// Fast steps for more lamps than the link has places (an effect on a group light): every lamp gets its turn, whatever
// the order of the components in the main loop. The other bridge sends a command every 46 ms, the oldest one first; a
// newer command for a lamp goes to the end of its queue.
static void test_more_lamps_than_places() {
  for (uint32_t start : {1000u, 0xffffffffu - 9000u})  // the clock also wraps
    for (int n : {9, 12, 20})
      for (uint32_t pass : {2u, 16u})
        for (uint32_t step : {pass, 48u, 96u, 256u})
          for (const std::string order : {"slr", "rsl", "rls"}) {  // s = send, l = the router's loop, r = results
            Crowd c(n);
            uint32_t air = 0;
            for (uint32_t t = 0; t < 20000; t += pass) {
              c.link.now = start + t;
              for (char what : order) {
                if (what == 's' && t % step == 0)
                  for (int i = 1; i <= n; i++)
                    c.send(i, {0xff, (uint8_t) t, 1, 2, 0, 0});
                if (what == 'l')
                  c.r.loop(c.link.now);
                if (what == 'r' && t - air >= 46 && !c.link.open.empty())
                  air = t, c.finish_oldest();
              }
            }
            int least = 1000, most = 0, here = 0;
            for (int i = 1; i <= n; i++) {
              least = std::min(least, c.aired[i]);
              most = std::max(most, c.aired[i]);
              here += c.lights[i - 1]->here.size();
            }
            if (least * 3 < most * 2 || least < 12 || here != 0)
              printf("  %d lamps, pass %u, step %u, %s: %d..%d, %d from here\n", n, pass, step, order.c_str(), least, most, here);
            CHECK(least * 3 >= most * 2 && least >= 12);
            CHECK(here == 0);
            CHECK(c.link.asked_when_full < 1000);  // not every lamp again and again
          }
}

// The link finishes nothing for a while: a lamp that has a place there still gets a newer command across soon, one
// without a place is sent from here after 10 s, and a lamp with a place whose commands never go on air as well.
static void test_places_that_stay_taken() {
  Crowd c(12);
  c.link.now = 1000;
  for (int i = 1; i <= 12; i++)
    c.send(i, RED);
  CHECK(c.link.open.size() == 8);
  c.link.now = 1500;
  c.send(1, OFF);
  int after = 0;
  for (; c.link.now < 10900; c.link.now += 10) {
    c.r.loop(c.link.now);
    if (after == 0 && c.link.taken[1] == 2)
      after = c.link.now - 1500;
  }
  CHECK(after > 0 && after <= 1500);
  for (auto &l : c.lights)
    CHECK(l->here.empty());
  c.send(2, BLUE);
  c.link.now = 11100;
  c.r.loop(c.link.now);
  for (int i = 9; i <= 12; i++)
    CHECK(c.lights[i - 1]->here.size() == 1);
}

// Steps without end, and the lamp's place is never finished: it falls back after 10 s although it renews its place.
static void test_renewing_does_not_put_off_the_fallback() {
  Crowd c(9);
  for (c.link.now = 1000; c.link.now < 11500; c.link.now += 16) {
    for (int i = 1; i <= 9; i++)
      c.send(i, {0xff, (uint8_t) c.link.now, 1, 2, 0, 0});
    c.r.loop(c.link.now);
  }
  CHECK(c.lights[0]->here.size() == 1 && c.lights[8]->here.size() == 1);
  // After that it renews its place soon again.
  const int before = c.link.taken[1];
  for (; c.link.now < 15000; c.link.now += 16) {
    for (int i = 1; i <= 9; i++)
      c.send(i, {0xff, (uint8_t) c.link.now, 1, 2, 0, 0});
    c.r.loop(c.link.now);
  }
  CHECK(c.link.taken[1] > before);
}

// A lamp that only waits for the end of its own gap needs no place yet: it doesn't hold up the others.
static void test_gap_of_one_lamp_does_not_slow_another() {
  Crowd c(2);
  c.link.now = 1000;
  c.send(2, RED);
  c.link.now = 1100;
  c.send(1, RED);
  std::swap(c.link.open[0], c.link.open[1]);
  c.finish_oldest();
  c.link.now = 1150;
  c.send(1, BLUE);
  c.link.now = 1200;
  c.send(2, BLUE);
  CHECK(c.link.taken[1] == 1 && c.link.taken[2] == 2);
}

// A free place is given out in the next loop, not at the next try.
static void test_free_place_is_used_at_once() {
  Crowd c(9);
  c.link.now = 1000;
  for (int i = 1; i <= 9; i++)
    c.send(i, RED);
  c.link.now = 1010;
  c.finish_oldest();
  c.r.loop(1011);
  CHECK(c.link.taken[9] == 1);
}

// After the link was down there is nothing left of "no place".
static void test_full_link_goes_down() {
  Crowd c(9);
  c.link.now = 1000;
  for (int i = 1; i <= 9; i++)
    c.send(i, RED);
  c.r.link_down(1010);
  CHECK(c.lights[8]->here.size() == 1);
  c.link.open.clear();
  c.link.now = 1020;
  c.send(9, BLUE);
  CHECK(c.link.taken[9] == 1);
}

// Owed since the link went down; the 10 s for a place count from when it is back.
static void test_owed_waits_from_link_up() {
  Rig t;
  t.link.answer = LampLink::Taken::DOWN;
  t.r.send(7, RED, true, 1000);
  t.link.answer = LampLink::Taken::BUSY;
  t.r.link_up(30000);
  t.r.loop(30300);
  CHECK(t.light.here.size() == 1 && t.r.busy(7));
  t.link.answer = LampLink::Taken::YES;
  t.r.loop(30600);
  CHECK(t.link.got.size() == 1);
}

// Newer commands all the time don't put off sending from here when the link has no place for 10 s.
static void test_busy_link_with_newer_commands() {
  Rig t;
  t.link.answer = LampLink::Taken::BUSY;
  for (uint32_t now = 1000; now < 11300; now += 100)
    t.r.send(7, now % 200 ? RED : BLUE, false, now), t.r.loop(now);
  CHECK(t.light.here.size() == 1);
}

// ---- choose(): another bridge at run time ----

static void test_choose() {
  Rig t(SendFrom::THIS);
  CHECK(t.r.has(7) && !t.r.has(8) && !t.r.choose(8, CHOICE_OTHER, 1000));
  CHECK(t.r.choose(7, CHOICE_OTHER, 1000) && t.r.elsewhere(7) && t.r.lights().size() == 1);
  CHECK(t.link.routed.size() == 1 && t.link.got.empty());  // nothing is sent by choosing
  t.r.choose(7, CHOICE_OTHER, 1000);
  CHECK(t.link.routed.size() == 1);
  t.r.choose(7, CHOICE_DEFAULT, 1000);
  CHECK(!t.r.elsewhere(7) && t.light.here.empty() && t.light.told.empty());
  for (int later : {3, 200, (int) CHOICE_AUTO}) {  // what a newer version may have stored
    t.r.choose(7, later, 1000);
    CHECK(!t.r.elsewhere(7));
  }
  Rig u;
  u.r.choose(7, CHOICE_THIS, 1000);
  CHECK(!u.r.elsewhere(7));
  u.r.choose(7, CHOICE_AUTO, 1000);
  CHECK(u.r.elsewhere(7));
}

// The command under way at the change, in each of its states: sent once, by one bridge.
static void test_choose_with_a_command_under_way() {
  Rig t;  // the link has it: that bridge finishes it
  t.r.send(7, RED, true, 1000);
  t.r.choose(7, CHOICE_THIS, 1010);
  CHECK(t.light.here.empty() && t.r.busy(7) && t.light.told == std::vector<bool>{true});
  t.r.result(7, 101, "accepted", 1050);
  t.r.result(7, 101, "sent", 1100);
  CHECK(t.light.here.empty() && !t.r.busy(7) && t.light.told == (std::vector<bool>{true, false}));  // on air: no second power command
  t.r.loop(20000);
  CHECK(t.link.got.size() == 1 && t.light.here.empty());

  Rig u;  // not handed over yet: from here, at once
  u.link.answer = LampLink::Taken::BUSY;
  u.r.send(7, RED, true, 1000);
  u.r.choose(7, CHOICE_THIS, 1010);
  CHECK(u.light.here.size() == 1 && u.light.here[0].first == RED && u.light.here[0].second && !u.light.copies[0]);
  u.link.answer = LampLink::Taken::YES;
  u.r.loop(1300);
  u.r.link_up(1400);
  CHECK(u.link.got.empty() && u.light.here.size() == 1 && !u.r.busy(7));

  Rig v;  // an older one is on the link, a newer one waits: only the newer one, and that from here
  v.r.send(7, RED, true, 1000);
  v.r.send(7, BLUE, false, 1050);
  v.r.choose(7, CHOICE_THIS, 1060);
  CHECK(v.light.here.size() == 1 && v.light.here[0].first == BLUE && v.light.here[0].second && !v.light.copies[0]);

  for (const char *what : {"refused", "no_answer"}) {  // the link gives up on it: from here
    Rig w;
    w.r.send(7, RED, true, 1000);
    w.r.choose(7, CHOICE_THIS, 1010);
    w.r.result(7, 101, what, 11000);
    CHECK(w.light.here.size() == 1 && w.light.here[0].second && !w.r.busy(7));
    w.r.link_up(12000);
    CHECK(w.link.got.size() == 1);  // and not owed to a bridge that is no longer chosen
  }
  Rig x;  // the link goes down: from here, and no copy goes on there
  x.r.send(7, RED, true, 1000);
  x.r.choose(7, CHOICE_THIS, 1010);
  x.r.link_down(1100);
  CHECK(x.light.here.size() == 1 && !x.light.copies[0]);
  Rig y;  // sent from here as the link was down, then this bridge is chosen: not again when the link is back
  y.link.answer = LampLink::Taken::DOWN;
  y.r.send(7, RED, true, 1000);
  y.r.choose(7, CHOICE_THIS, 1010);
  y.link.answer = LampLink::Taken::YES;
  y.r.link_up(2000);
  CHECK(y.link.got.empty() && y.light.here.size() == 1);
  y.r.choose(7, CHOICE_OTHER, 2100);
  y.r.link_up(2200);
  CHECK(y.link.got.empty());  // also if the other one is chosen again meanwhile
}

// A newer command from here ended the one on the link and brought the power command. Nothing is left of it.
// Only "on" over the link shows that the lamp is on. After an "off" the light isn't told so, then or later.
static void test_choose_with_an_off_under_way() {
  Rig t;
  t.r.send(7, OFF, false, 1000);
  t.r.choose(7, CHOICE_THIS, 1010);
  t.r.result(7, 101, "sent", 1100);
  CHECK(t.light.told == std::vector<bool>{true});
  t.r.choose(7, CHOICE_OTHER, 1200);
  t.r.send(7, RED, true, 2000);
  t.r.result(7, 102, "sent", 2100);
  CHECK(t.light.sent == 2 && t.light.told == std::vector<bool>{true});
}

static void test_choose_then_a_command_from_here() {
  Rig t;
  t.r.send(7, RED, true, 1000);
  t.r.choose(7, CHOICE_THIS, 1010);
  t.r.result(7, 101, "replaced", 1020);
  t.r.commanded(7);
  CHECK(t.light.here.empty() && !t.r.busy(7));
  t.r.choose(7, CHOICE_OTHER, 2000);
  t.r.choose(7, CHOICE_THIS, 2010);
  CHECK(t.light.told == std::vector<bool>{true});
}

int main() {
  test_choose();
  test_choose_with_a_command_under_way();
  test_choose_with_an_off_under_way();
  test_choose_then_a_command_from_here();
  test_modes();
  test_normal();
  test_later_than_the_pass();
  test_newest_wins();
  test_link_down();
  test_owed_expires_and_yields();
  test_link_drops_in_the_middle();
  test_refused_and_no_answer();
  test_busy_link();
  test_group_power();
  test_more_lamps_than_places();
  test_places_that_stay_taken();
  test_renewing_does_not_put_off_the_fallback();
  test_gap_of_one_lamp_does_not_slow_another();
  test_free_place_is_used_at_once();
  test_full_link_goes_down();
  test_owed_waits_from_link_up();
  test_busy_link_with_newer_commands();
  printf("%d checks, %d failed\n", g_checks, g_failed);
  return g_failed != 0;
}
