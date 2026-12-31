// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// fastcon_route.h alone: which bridge a light's command goes to, what waits, what falls back.
#include <algorithm>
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

int main() {
  test_modes();
  test_normal();
  test_newest_wins();
  test_link_down();
  test_owed_expires_and_yields();
  test_link_drops_in_the_middle();
  test_refused_and_no_answer();
  test_busy_link();
  test_group_power();
  printf("%d checks, %d failed\n", g_checks, g_failed);
  return g_failed != 0;
}
