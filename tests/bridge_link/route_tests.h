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

// ---- fastcon_send_from: another bridge at run time ----

struct EntityEvents {
  std::vector<fastcon::LightEntityReport> got;
  explicit EntityEvents(Bridges &b) {
    b.primary_fc.add_on_light_entity_callback([this](const fastcon::LightEntityReport &r) { got.push_back(r); });
  }
};

static void test_send_from_switches() {
  g_flash().clear();
  Bridges b(true, true, 0, true);
  b.primary.readback_on_ = false;
  EntityEvents events(b);
  b.run(3000);
  b.stack.cur = 0;
  b.light21.set_was_on_(false);
  b.primary_fc.send_from(21, "other");
  CHECK(events.got.size() == 1 && events.got[0].light_ids == "21" && events.got[0].send_from == "other");
  CHECK(events.got[0].send_from_why.empty());
  b.run(1000);
  CHECK(lamp_frames(b, 0).empty() && lamp_frames(b, 1).empty());  // choosing sends nothing
  set21(b, true, 0.5f);
  b.run(2000);
  CHECK(lamp_frames(b, 0).empty() && different(lamp_frames(b, 1), 0) == 2);
  b.stack.cur = 0;
  b.primary_fc.send_from(21, "this");
  const size_t n = lamp_frames(b, 1).size();
  set21(b, true, 0.7f);
  b.run(2000);
  CHECK(different(lamp_frames(b, 0), 0) == 1 && lamp_frames(b, 1).size() == n);  // it is on: no second power command
  // Commands that are no light's (lamp_set) end the other bridge's work too, although the light began as send_from: this.
  b.stack.cur = 0;
  b.primary_fc.send_from(21, "other");
  b.stack.cur = 1;
  for (int id = 100; id < 130; id++)
    b.secondary_fc.lamp_set({id}, true, 200, -1, -1, -1, -1, -1);
  set21(b, true, 0.2f);
  b.run(300);
  CHECK(queued(b.secondary_fc, 21));
  b.stack.cur = 0;
  b.primary_fc.lamp_set({21}, false, -1, -1, -1, -1, -1, -1);
  b.run(300);
  CHECK(!queued(b.secondary_fc, 21));
}

// The change at any moment of a command, in both directions: the lamp gets it, whole, and the bridges never both have
// a newest one of their own.
static void test_send_from_in_the_middle() {
  for (bool to_other : {false, true})
    for (int after = 0; after < 400; after += 7) {
      g_flash().clear();
      SendOther o(to_other ? fastcon::SendFrom::THIS : fastcon::SendFrom::OTHER);
      Bridges b(true, true, 0, true);
      b.primary.readback_on_ = false;
      b.run(3000);
      b.light21.set_was_on_(false);
      set21(b, true, 0.5f);
      b.run(after);
      b.stack.cur = 0;
      b.primary_fc.send_from(21, to_other ? "other" : "this");
      b.run(3000);
      const auto here = lamp_frames(b, 0), there = lamp_frames(b, 1);
      CHECK(different(to_other ? here : there, 0) == 2 && (to_other ? there : here).empty());  // power and values, one bridge
      const size_t h = here.size(), t = there.size();
      set21(b, true, 0.6f);
      b.run(3000);
      CHECK(different(lamp_frames(b, to_other ? 1 : 0), to_other ? t : h) == (to_other ? 2 : 1));  // the secondary knows nothing of it yet: it adds the power command
      CHECK(lamp_frames(b, to_other ? 0 : 1).size() == (to_other ? h : t));
      CHECK(b.primary_fc.queue_.empty() && b.secondary_fc.queue_.empty() && !b.primary.router_.busy(21));
    }
}

// The same with a newer command right after the change. The old bridge may not have sent the power command: the newer
// one brings it, and nothing of the old one follows.
static void test_send_from_then_a_newer_command() {
  for (bool to_other : {false, true})
    for (int after = 0; after < 200; after += 5) {
      g_flash().clear();
      SendOther o(to_other ? fastcon::SendFrom::THIS : fastcon::SendFrom::OTHER);
      Bridges b(true, true, 0, true);
      b.primary.readback_on_ = false;
      b.run(3000);
      b.light21.set_was_on_(false);
      set21(b, true, 0.5f);
      b.run(after);
      const size_t old_before = different(lamp_frames(b, to_other ? 0 : 1), 0);
      b.stack.cur = 0;
      b.primary_fc.send_from(21, to_other ? "other" : "this");
      set21(b, true, 0.6f);
      b.run(5000);
      const size_t now = different(lamp_frames(b, to_other ? 1 : 0), 0), old = different(lamp_frames(b, to_other ? 0 : 1), 0);
      CHECK(now == 2 || (now == 1 && old >= 1));  // the power command came from one of them
      CHECK(old <= 2 && old >= old_before);
      CHECK(b.primary_fc.queue_.empty() && b.secondary_fc.queue_.empty() && !b.primary.router_.busy(21));
    }
}

static void test_send_from_in_a_transition() {
  for (bool to_other : {false, true}) {
    g_flash().clear();
    SendOther o(to_other ? fastcon::SendFrom::THIS : fastcon::SendFrom::OTHER);
    Bridges b(true, true, 0, true);
    b.primary.readback_on_ = false;
    b.run(3000);
    set21(b, true, 0.1f);
    b.run(3000);
    const uint32_t id = b.primary.core_.next_id_;
    const size_t here = lamp_frames(b, 0).size();
    light::LightColorValues target = b.state21.current_values;
    target.brightness = 0.9f;
    b.state21.remote_values.target = target;
    b.state21.transforming = true;
    for (int i = 1; i < 50; i++) {
      if (i == 25) {
        b.stack.cur = 0;
        b.primary_fc.send_from(21, to_other ? "other" : "this");
      }
      set21(b, true, 0.1f + 0.8f * i / 50);
      b.run(20);
    }
    b.state21.transforming = false;
    b.state21.remote_values.target.reset();
    set21(b, true, 0.9f);
    b.run(3000);
    CHECK(b.primary.core_.next_id_ - id == 1);  // its end, once
    if (!to_other)
      CHECK(lamp_frames(b, 0).size() == here);  // no step from the middle after its end
    set21(b, true, 0.5f);
    b.run(3000);
    CHECK((lamp_frames(b, 0).size() > here) == !to_other || to_other);
    CHECK(b.primary.core_.next_id_ - id == (to_other ? 2 : 1));
  }
}

// A new transition after the change goes out from the bridge chosen now, step by step; only the old one's end stays there.
static void test_send_from_then_a_new_transition() {
  g_flash().clear();
  SendOther o;
  Bridges b(true, true, 0, true);
  b.primary.readback_on_ = false;
  b.run(3000);
  set21(b, true, 0.1f);
  b.run(3000);
  light::LightColorValues target = b.state21.current_values;
  target.brightness = 0.9f;
  b.state21.remote_values.target = target;
  b.state21.transforming = true;
  set21(b, true, 0.2f);
  b.run(500);
  b.stack.cur = 0;
  b.primary_fc.send_from(21, "this");
  target.brightness = 0.4f;
  b.state21.remote_values.target = target;
  const size_t here = lamp_frames(b, 0).size();
  for (int i = 1; i <= 5; i++) {
    set21(b, true, 0.2f + 0.04f * i);
    const auto step = b.primary_fc.lamp_frame(21, b.light21.light_bytes_(b.state21.current_values));
    bool found = false;  // the step itself, not the end of the transition five times (without header and CRC: every frame has a number)
    for (const auto &slot : b.primary_fc.queue_.slots_)
      for (const auto &sub : slot.submissions)
        for (const auto &p : sub.packets)
          found |= p.data.size() == step.size() && std::equal(step.begin() + 10, step.end() - 2, p.data.begin() + 10);
    CHECK(found);
    b.run(1000);
  }
  CHECK(different(lamp_frames(b, 0), here) >= 5);
}

// The secondary believes the lamp is on, from a command of its own. A power command that this bridge still had in its queue
// when the other one was chosen goes out over the link instead.
static void test_send_from_with_the_power_command_unsent() {
  g_flash().clear();
  Bridges b(true, true, 0, true);
  b.primary.readback_on_ = false;
  b.run(3000);
  b.stack.cur = 1;
  b.secondary_fc.lamp_set({21}, true, 200, -1, -1, -1, -1, -1);
  b.run(3000);
  b.stack.cur = 0;
  for (int id = 100; id < 130; id++)
    b.primary_fc.lamp_set({id}, true, 200, -1, -1, -1, -1, -1);
  b.light21.set_was_on_(false);
  set21(b, true, 0.5f);
  CHECK(b.primary_fc.power_unsent(21));
  b.primary_fc.send_from(21, "other");
  const size_t n = lamp_frames(b, 1).size();
  set21(b, true, 0.6f);
  CHECK(!queued(b.primary_fc, 21));
  b.run(3000);
  CHECK(different(lamp_frames(b, 1), n) == 2);  // power, values
}

static int stored21() {
  for (auto &f : g_flash())
    if (f.second.size() == 260)
      return f.second[4 + 21];
  return -1;
}

static void test_send_from_is_kept() {
  g_flash().clear();
  {
    Bridges b(true, true, 0, true);
    b.run(6000);
    const int saves = g_flash_saves();
    b.stack.cur = 0;
    b.primary_fc.send_from(21, "other");
    b.primary_fc.send_from(23, "other");
    b.primary_fc.send_from(21, "this");
    b.primary_fc.send_from(21, "other");
    b.run(4900);
    b.primary_fc.send_from(23, "this");
    b.primary_fc.send_from(23, "other");
    b.run(4900);
    CHECK(stored21() == -1);  // 5 s after the last one
    b.run(300);
    CHECK(stored21() == 2 && g_flash_saves() == saves + 1);  // one write for all of them
    b.primary_fc.send_from(21, "other");
    b.run(6000);
    CHECK(g_flash_saves() == saves + 1);  // nothing new
  }
  {
    Bridges b(true, true, 0, true);
    CHECK(b.primary.router_.elsewhere(21) && b.primary.router_.elsewhere(23));
    CHECK(b.primary.core_.watched_[21] && b.primary.core_.watched_[23]);
    b.stack.cur = 0;
    b.primary_fc.send_from(21, "default");
    CHECK(!b.primary.router_.elsewhere(21) && b.primary.router_.elsewhere(23));
    b.primary_fc.on_shutdown();  // a planned restart right after it
    CHECK(stored21() == 0);
  }
  {  // a choice wins over the YAML, "this" as well; "default" goes back to it
    SendOther o;
    Bridges b(true, true, 0, true);
    CHECK(b.primary.router_.elsewhere(21));
    b.primary_fc.send_from(21, "this");
    b.primary_fc.on_shutdown();
    Bridges c(true, true, 0, true);
    CHECK(!c.primary.router_.elsewhere(21));
    c.primary_fc.send_from(21, "default");
    CHECK(c.primary.router_.elsewhere(21));
    c.primary_fc.on_shutdown();
  }
  {  // a write that fails is tried again; a number from a newer version counts as "default" and stays
    Bridges b(true, true, 0, true);
    g_sync_fail() = true;
    b.primary_fc.send_from(21, "other");
    b.run(6000);
    g_sync_fail() = false;
    CHECK(stored21() == 0);
    b.run(60000);
    CHECK(stored21() == 2);
    for (auto &f : g_flash())
      if (f.second.size() == 260)
        f.second[4 + 21] = 255;
    Bridges c(true, true, 0, true);
    CHECK(!c.primary.router_.elsewhere(21) && c.primary.router_.elsewhere(23));
    c.primary_fc.send_from(23, "this");
    c.primary_fc.on_shutdown();
    CHECK(stored21() == 255);
  }
  {  // a record of another layout: as if there were none
    for (auto &f : g_flash())
      if (f.second.size() == 260) {
        f.second[4 + 21] = 2;
        f.second[0] = 9;
      }
    Bridges b(true, true, 0, true);
    CHECK(!b.primary.router_.elsewhere(21));
  }
  g_flash().clear();
}

static bool warned(const std::string &what) {
  return std::any_of(g_log().begin(), g_log().end(), [&](const auto &l) { return l.find(what) != std::string::npos; });
}

static void test_send_from_refusals() {
  g_flash().clear();
  Bridges b(true, true, 0, true);
  EntityEvents events(b);
  fastcon::FastconLight dim{30};
  light::LightState dim_state;
  dim.set_controller(&b.primary_fc);
  dim.set_kind(2);
  dim.setup_state(&dim_state);
  dim.setup();
  g_log().clear();
  b.primary_fc.send_from(30, "other");
  CHECK(warned("a light of this type"));
  CHECK(events.got.size() == 1 && events.got[0].send_from.empty() && events.got[0].send_from_why == "lamp_type");
  b.primary_fc.send_from(99, "other");
  CHECK(warned("no light of its own"));
  b.primary_fc.send_from(21, "auto");
  CHECK(warned("use this, other or default") && !b.primary.router_.elsewhere(21));
  CHECK(events.got.size() == 2 && events.got[1].send_from == "this");
  for (int id : {0, -1, 256, 21 + 256})
    b.primary_fc.send_from(id, "other");
  CHECK(warned("1 to 255") && !b.primary.router_.elsewhere(21));
  // A bridge without a link.
  g_log().clear();
  fastcon::FastconController alone;
  fastcon::FastconLight light{5};
  light::LightState state;
  light.set_controller(&alone);
  light.setup_state(&state);
  light.setup();
  std::vector<fastcon::LightEntityReport> got;
  alone.add_on_light_entity_callback([&](const fastcon::LightEntityReport &r) { got.push_back(r); });
  const int saves = g_flash_saves();
  alone.send_from(5, "other");
  alone.on_shutdown();
  CHECK(warned("no second bridge") && got.size() == 1 && got[0].send_from.empty() && got[0].send_from_why == "no_link");
  CHECK(g_flash_saves() == saves);
}

static void route_tests() {
  test_send_from_switches();
  test_send_from_in_the_middle();
  test_send_from_then_a_newer_command();
  test_send_from_in_a_transition();
  test_send_from_then_a_new_transition();
  test_send_from_with_the_power_command_unsent();
  test_send_from_is_kept();
  test_send_from_refusals();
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
