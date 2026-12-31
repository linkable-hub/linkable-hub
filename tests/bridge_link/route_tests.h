// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Part of glue_test.cpp: a light entity with send_from, through both bridges with the real controller and link.
#pragma once

static std::vector<Bytes> lamp_frames(const Bridges &b, int d) {
  std::vector<Bytes> out;
  for (const auto &a : b.stack.adverts[d])
    if (a.type == ADV_TYPE_NONCONN_IND)
      out.push_back(a.data);
  return out;
}
static void set21(Bridges &b, bool on, float brightness = 1.0f) {
  b.stack.cur = 0;
  b.state21.current_values.on = on;
  b.state21.current_values.brightness = brightness;
  b.light21.write_state(&b.state21);
}
static bool queued(const fastcon::FastconController &c, uint8_t light) {
  for (const auto &s : c.queue_.slots_)
    for (const auto &sub : s.submissions)
      if (sub.lights[light])
        return true;
  return false;
}
struct SendOther {
  explicit SendOther(fastcon::SendFrom m = fastcon::SendFrom::OTHER) { g_send21 = m; }
  ~SendOther() { g_send21 = fastcon::SendFrom::THIS; }
};
// The number of different frames for light 21 waiting at the secondary or sent by it since `from`.
static size_t different(const std::vector<Bytes> &f, size_t from) {
  std::vector<Bytes> seen;
  for (size_t i = from; i < f.size(); i++)
    if (std::find(seen.begin(), seen.end(), f[i]) == seen.end())
      seen.push_back(f[i]);
  return seen.size();
}

static void test_route_same_frames() {
  Bytes a_last;
  std::vector<Bytes> there, here;
  {
    SendOther o;
    Bridges b(true, true, 0, true);
    b.same_numbers();
    b.run(3000);
    CHECK(b.up());
    b.light21.set_was_on_(false);
    set21(b, true, 0.5f);
    CHECK(b.primary.router_.busy(21) && b.primary_fc.restart_held(false));  // a lamp slot's restart waits for it
    b.run(2000);
    CHECK(lamp_frames(b, 0).empty() && !b.primary.router_.busy(21) && !b.primary_fc.restart_held(false));
    CHECK(b.results.empty());  // a light's own commands are no events
    there = lamp_frames(b, 1);
  }
  {
    Bridges b(true, true, 0, true);
    b.same_numbers();
    b.run(3000);
    b.light21.set_was_on_(false);
    set21(b, true, 0.5f);
    b.run(2000);
    here = lamp_frames(b, 0);
    CHECK(lamp_frames(b, 1).empty());  // send_from: this
  }
  CHECK(!here.empty() && there.size() == here.size());
  for (size_t i = 0; i < here.size() && i < there.size(); i++)
    CHECK(here[i] == there[i]);  // power command, then the values, byte for byte
}

// The power command goes only where it is needed, also when the secondary's memory is out of date.
static void test_route_power() {
  SendOther o;
  Bridges b(true, true, 0, true);
  b.primary.readback_on_ = false;  // no questions between the commands
  b.run(3000);
  set21(b, true, 1.0f);
  b.run(3000);
  CHECK(different(lamp_frames(b, 1), 0) == 2);  // power, values
  size_t n = lamp_frames(b, 1).size();
  set21(b, true, 0.5f);
  b.run(3000);
  CHECK(different(lamp_frames(b, 1), n) == 1);  // it is on: values only
  // Switched off by something else, as its answer says. The secondary still remembers "on".
  b.stack.cur = 0;
  b.primary_fc.remote_reply(21, 0, {0x00, 0, 0, 0, 0xff, 0xff});
  b.run(3000);
  if (b.state21.current_values.on) {
    b.state21.current_values.on = false;
    b.light21.set_was_on_(false);
  }
  CHECK(b.secondary_fc.lamp_states_[21].on);
  n = lamp_frames(b, 1).size();
  set21(b, true, 0.5f);
  b.run(3000);
  CHECK(different(lamp_frames(b, 1), n) == 2);
  // This bridge switches it off itself; the light then switches it on through the other one.
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21}, false, -1, -1, -1, -1, -1, -1);
  b.run(3000);
  n = lamp_frames(b, 1).size();
  set21(b, true, 0.5f);
  b.run(3000);
  CHECK(different(lamp_frames(b, 1), n) == 2);
}

// Right after a restart, before the link was ever up: from here at once.
static void test_route_never_linked() {
  SendOther o;
  Bridges b(true, true, 0, true);
  b.stack.reachable = false;
  set21(b, true);
  CHECK(!b.primary.router_.busy(21) && !b.primary_fc.queue_.empty());
  b.run(200);
  CHECK(!lamp_frames(b, 0).empty());
}

static void test_route_link_down() {
  SendOther o;
  Bridges b(true, true, 0, true);
  b.primary.readback_on_ = false;  // no questions between the commands
  b.stack.reachable = false;
  b.run(2000);
  set21(b, true);
  b.run(1000);
  CHECK(!lamp_frames(b, 0).empty() && lamp_frames(b, 1).empty());
  b.stack.reachable = true;
  for (int i = 0; i < 400 && !b.up(); i++)
    b.run(100);
  CHECK(b.up());
  b.run(2000);
  CHECK(different(lamp_frames(b, 1), 0) == 2);  // back within a minute: the other bridge sends it as well
}

// The link ends between the command and its acknowledgment.
static void test_route_drop_in_the_middle() {
  for (int after = 0; after < 40; after += 3) {
    SendOther o;
    Bridges b(true, true, 0, true);
    b.run(3000);
    set21(b, true);
    b.run(after);
    b.stack.drop_link();
    b.run(20000);
    CHECK(!lamp_frames(b, 0).empty() || !lamp_frames(b, 1).empty());
    // A newer command after it, through whatever is there: the last frames everywhere are from it or nothing is left.
    set21(b, false);
    b.run(30000);
    CHECK(b.up() && !b.primary.router_.busy(21) && !b.secondary_fc.lamp_states_[21].on);
    CHECK(b.primary_fc.queue_.empty() && b.secondary_fc.queue_.empty());
  }
}

// An older command from one bridge never follows a newer one from the other.
static void test_route_order() {
  SendOther o;
  Bridges b(true, true, 0, true);
  b.run(3000);
  b.stack.cur = 1;
  for (int id = 100; id < 130; id++)
    b.secondary_fc.lamp_set({id}, true, 200, -1, -1, -1, -1, -1);  // the secondary's radio is busy for a while
  set21(b, true);
  b.run(300);
  CHECK(b.secondary_fc.lamp_states_[21].on);
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21}, false, -1, -1, -1, -1, -1, -1);  // from here
  b.run(300);
  CHECK(!queued(b.secondary_fc, 21));
  // And the other way round.
  b.stack.cur = 0;
  for (int id = 100; id < 130; id++)
    b.primary_fc.lamp_set({id}, true, 200, -1, -1, -1, -1, -1);
  b.primary_fc.lamp_set({21}, true, 200, -1, -1, -1, -1, -1);
  set21(b, true, 0.3f);
  CHECK(!queued(b.primary_fc, 21));
  b.run(60000);
  CHECK(b.up() && b.secondary_fc.lamp_states_[21].on);
}

// A transition: its end goes over the link once, not every step.
static void test_route_transition() {
  SendOther o;
  Bridges b(true, true, 0, true);
  b.primary.readback_on_ = false;  // no questions between the commands
  b.run(3000);
  set21(b, true, 0.1f);
  b.run(3000);
  const uint32_t id = b.primary.core_.next_id_;
  light::LightColorValues target = b.state21.current_values;
  target.brightness = 0.9f;
  b.state21.remote_values.target = target;
  b.state21.transforming = true;
  for (int i = 1; i < 50; i++) {
    set21(b, true, 0.1f + 0.8f * i / 50);
    b.run(20);
  }
  b.state21.transforming = false;
  b.state21.remote_values.target.reset();
  set21(b, true, 0.9f);
  b.run(1000);
  CHECK(b.primary.router_.find_(21)->data[0] == (0x80 | 114));
  CHECK(b.primary.core_.next_id_ - id == 1);
  CHECK(lamp_frames(b, 0).empty());
}

// A scene with more lamps than the link has places: all of them arrive.
static void test_route_many_lamps() {
  SendOther o;
  Bridges b(true, true, 0, true);
  std::vector<std::unique_ptr<fastcon::FastconLight>> lights;
  std::vector<std::unique_ptr<light::LightState>> states;
  for (int id = 50; id < 70; id++) {
    lights.push_back(std::make_unique<fastcon::FastconLight>(id));
    states.push_back(std::make_unique<light::LightState>());
    lights.back()->set_controller(&b.primary_fc);
    lights.back()->set_send_from(fastcon::SendFrom::OTHER);
    lights.back()->setup_state(states.back().get());
    lights.back()->setup();
    lights.back()->write_state(states.back().get());
  }
  b.run(3000);
  b.stack.cur = 0;
  for (size_t i = 0; i < lights.size(); i++) {
    states[i]->current_values.on = true;
    states[i]->current_values.brightness = 1.0f;
    lights[i]->write_state(states[i].get());
  }
  b.run(20000);
  for (int id = 50; id < 70; id++)
    CHECK(b.secondary_fc.lamp_states_[id].on || b.primary_fc.queue_.light_recently_commanded(id, g_now, 30000));
  int over = 0;
  for (int id = 50; id < 70; id++)
    over += b.secondary_fc.lamp_states_[id].on;
  CHECK(over == 20);
  CHECK(lamp_frames(b, 0).empty());
}

// While the command is on its way, an answer from before it does not undo the entity.
static void test_route_old_answers() {
  SendOther o;
  Bridges b(true, true, 0, true);
  b.run(3000);
  set21(b, true);
  b.light21.last_command_at_ = g_now - 60000;  // the hold after a command alone would be over
  b.stack.cur = 0;
  const int performs = b.state21.performs;
  b.light21.on_reply(21, 0, {0x00, 0, 0, 0, 0, 0}, true);
  CHECK(b.primary.router_.busy(21) && b.state21.performs == performs && b.state21.current_values.on);
}

static void route_tests() {
  test_route_same_frames();
  test_route_power();
  test_route_never_linked();
  test_route_link_down();
  test_route_drop_in_the_middle();
  test_route_order();
  test_route_transition();
  test_route_many_lamps();
  test_route_old_answers();
}
