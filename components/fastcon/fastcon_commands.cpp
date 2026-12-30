// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 Zoft123
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#include "fastcon_commands.h"

#include <cctype>
#include <cstdio>

namespace esphome {
namespace fastcon {
namespace cmd {

namespace {

Inner refuse(const char *name, const std::string &why) {
  Inner r;
  r.name = name;
  r.ok = false;
  r.error = why;
  return r;
}

Inner old_inner(const char *name, std::vector<uint8_t> bytes, uint16_t high_addr, bool forward = true) {
  Inner r;
  r.name = name;
  if (bytes.empty() || bytes.size() > OLD_MAX)
    return refuse(name, "old-protocol payload must be 1..12 bytes");
  r.ok = true;
  r.bytes = std::move(bytes);
  r.high_addr = high_addr;
  r.forward = forward;
  return r;
}

// New protocol: 00 (0x40|sub) ..., padded to 18 bytes.
Inner new_inner(const char *name, std::vector<uint8_t> bytes, uint16_t high_addr, bool forward = true) {
  Inner r;
  r.name = name;
  if (bytes.size() < 2 || bytes.size() > NEW_LEN)
    return refuse(name, "new-protocol payload must be 2..18 bytes");
  bytes.resize(NEW_LEN, 0);
  r.ok = true;
  r.new_protocol = true;
  r.bytes = std::move(bytes);
  r.high_addr = high_addr;
  r.forward = forward;
  return r;
}

Inner group_of(Inner r, uint8_t group) {
  r.group = group;
  return r;
}

Inner query(Inner r) {
  r.query = r.ok;
  return r;
}

Inner persistent(Inner r) {
  r.persistent = true;
  return r;
}

uint8_t lo(uint16_t v) { return static_cast<uint8_t>(v & 0xff); }
uint8_t hi(uint16_t v) { return static_cast<uint8_t>(v >> 8); }

Inner effect_common(const char *name, uint8_t op, uint8_t target, uint16_t high_addr, uint8_t speed,
                    const std::vector<uint8_t> &steps, bool jump, bool grayscale) {
  if (steps.empty() || steps.size() > 9)
    return refuse(name, "an effect needs 1..9 steps");
  if (speed < SPEED_MIN || speed > SPEED_MAX)
    return refuse(name, "speed must be 1..101 (the app's range)");
  for (uint8_t s : steps)
    if (s & 0xe0)
      return refuse(name, "a step is C<<4|W<<3|G<<2|R<<1|B (0x00..0x1f)");
  const uint8_t n = static_cast<uint8_t>(steps.size());
  std::vector<uint8_t> b;
  b.push_back(static_cast<uint8_t>(op | ((n + 2) << 4)));
  b.push_back(target);
  b.push_back(speed);
  b.insert(b.end(), steps.begin(), steps.end());
  if (jump)
    b[3] |= 0x80;
  if (grayscale)
    b[3] |= 0x40;
  return old_inner(name, b, high_addr);
}

void push_colors(std::vector<uint8_t> &b, const std::vector<Rgb> &colors) {
  for (const auto &c : colors) {
    b.push_back(c.r);
    b.push_back(c.g);
    b.push_back(c.b);
  }
}

}  // namespace

uint8_t scene_step(bool red, bool green, bool blue, bool warm, bool cold) {
  return static_cast<uint8_t>((cold ? 0x10 : 0) | (warm ? 0x08 : 0) | (green ? 0x04 : 0) | (red ? 0x02 : 0) |
                              (blue ? 0x01 : 0));
}

bool preset_steps(const std::string &name, std::vector<uint8_t> &steps, bool &jump) {
  struct P {
    const char *name;
    bool jump;
    std::vector<uint8_t> steps;
  };
  static const P presets[] = {
      {"full_color", false, {0x02, 0x03, 0x01, 0x05, 0x04, 0x06}},
      {"jump_full_color", true, {0x02, 0x03, 0x01, 0x05, 0x04, 0x06}},
      {"pr_color", false, {0x03, 0x02}},
      {"gb_color", false, {0x05, 0x01, 0x04}},
      {"yr_color", false, {0x06, 0x02}},
      {"rg_color", false, {0x02, 0x04}},
      {"bw_color", false, {0x01, 0x07}},
      {"gw_color", false, {0x04, 0x07}},
      {"rw_color", false, {0x02, 0x07}},
      {"rgb_jump", true, {0x02, 0x04, 0x01}},
      {"yg_jump", true, {0x06, 0x04}},
      {"pg_jump", true, {0x03, 0x04}},
      {"pb_jump", true, {0x03, 0x01}},
      {"yp_jump", true, {0x06, 0x03}},
      {"rg_jump", true, {0x02, 0x04}},
      {"rb_jump", true, {0x02, 0x01}},
      {"gb_jump", true, {0x04, 0x01}},
      {"r_jump", true, {0x02, 0x00}},
      {"g_jump", true, {0x04, 0x00}},
      {"b_jump", true, {0x01, 0x00}},
      {"rgb_white_jump", true, {0x07, 0x00}},
  };
  for (const auto &p : presets)
    if (name == p.name) {
      steps = p.steps;
      jump = p.jump;
      return true;
    }
  return false;
}

Inner scene_effect(uint16_t addr, uint8_t speed, const std::vector<uint8_t> &steps, bool jump, bool grayscale) {
  if (addr == 0)
    return refuse("scene_effect", "light ID 0 is not a lamp");
  return effect_common("scene_effect", 0x08, lo(addr), addr, speed, steps, jump, grayscale);
}

Inner scene_effect_group(uint8_t group, uint8_t speed, const std::vector<uint8_t> &steps, bool jump,
                         bool grayscale) {
  return group_of(effect_common("scene_effect_group", 0x0c, group, 0, speed, steps, jump, grayscale), group);
}

Inner music(uint8_t group, const std::vector<uint8_t> &data) {
  if (data.empty() || data.size() > 10)
    return refuse("music", "music data must be 1..10 bytes");
  std::vector<uint8_t> b;
  b.push_back(static_cast<uint8_t>(((data.size() + 1) << 4) | 6));
  b.push_back(group);
  b.insert(b.end(), data.begin(), data.end());
  return group_of(old_inner("music", b, 0), group);
}

std::vector<uint8_t> music_color(uint8_t level, uint8_t red, uint8_t green, uint8_t blue) {
  if (level > 127)
    level = 127;
  return {static_cast<uint8_t>(0x80 | level), blue, red, green, 0, 0};
}

Inner room_scene_run(uint32_t scene_id) {
  if (scene_id > 0xffffff)
    return refuse("room_scene_run", "scene ID is 24 bits");
  return old_inner("room_scene_run",
                   {0x3b, static_cast<uint8_t>(scene_id >> 16), static_cast<uint8_t>(scene_id >> 8),
                    static_cast<uint8_t>(scene_id)},
                   0);
}

Inner time_sync(const std::vector<uint8_t> &info7) {
  if (info7.size() != 7)
    return refuse("time_sync", "time sync info is exactly 7 bytes");
  std::vector<uint8_t> b{0x89, 0x00};
  b.insert(b.end(), info7.begin(), info7.end());
  Inner inner = old_inner("time_sync", b, 0);
  inner.light_state = false;
  return inner;
}

Inner timer_query(uint16_t addr, uint16_t local_time) {
  if (addr == 0 || addr > 255)
    return refuse("timer_query", "light ID must be 1..255 (old protocol)");
  return query(old_inner("timer_query", {0x3a, lo(addr), lo(local_time), hi(local_time)}, addr, false));
}

Inner alexa_query(uint16_t addr) {
  if (addr == 0)
    return refuse("alexa_query", "light ID 0 is not a lamp");
  return query(new_inner("alexa_query", {0x00, 0x42, lo(addr), 0x00}, addr));
}

Inner history_query(uint16_t addr, uint8_t index, bool forward) {
  if (addr == 0)
    return refuse("history_query", "light ID 0 is not a lamp");
  return query(new_inner("history_query", {0x00, 0x4f, 0x00, lo(addr), index, 0x00}, addr, forward));
}

Inner color_timer_query(uint16_t addr) {
  if (addr == 0)
    return refuse("color_timer_query", "light ID 0 is not a lamp");
  return query(new_inner("color_timer_query", {0x00, 0x55, lo(addr)}, addr));
}

Inner rgbcw_mode(bool group_form, uint16_t addr, bool jump, uint8_t speed, const std::vector<Rgb> &colors) {
  if (colors.empty() || colors.size() > 4)
    return refuse("rgbcw_mode", "1..4 colours");
  std::vector<Rgb> c = colors;
  if (c.size() == 1)
    c.push_back(Rgb{});  // the app adds black to a one-colour list
  std::vector<uint8_t> b{0x00, static_cast<uint8_t>(group_form ? 0x52 : 0x51), lo(addr),
                         static_cast<uint8_t>((jump ? 0x80 : 0) | (c.size() & 7)), speed};
  push_colors(b, c);
  return new_inner("rgbcw_mode", b, addr);  // high = addr/256 for both forms (SDK FCH:1648-1652)
}

Inner rgbcw_mode_v2(bool group_form, uint16_t addr, bool jump, uint8_t speed, uint8_t lightness,
                    const std::vector<Rgb> &colors) {
  if (colors.empty() || colors.size() > 3)
    return refuse("rgbcw_mode_v2", "1..3 colours");
  std::vector<uint8_t> b{0x00, static_cast<uint8_t>(group_form ? 0x6b : 0x6a), lo(addr),
                         static_cast<uint8_t>((jump ? 0x80 : 0) | (colors.size() & 7)), speed, lightness};
  push_colors(b, colors);
  return new_inner("rgbcw_mode_v2", b, addr);
}

Inner slow_rise(uint16_t addr, uint8_t value) {
  if (addr == 0)
    return refuse("slow_rise", "light ID 0 is not a lamp");
  return persistent(new_inner("slow_rise", {0x00, 0x46, 0x02, lo(addr), value}, addr));
}

Inner slow_rise_group(uint8_t group, uint16_t device_type, uint8_t value) {
  return group_of(
      persistent(new_inner("slow_rise_group", {0x00, 0x47, 0x04, lo(device_type), hi(device_type), group, value}, 0)),
      group);
}

Inner alexa_set(uint16_t addr, uint8_t state) {
  if (addr == 0 || state > 2)
    return refuse("alexa_set", "light ID 1.. and state 0 (off), 1 (on) or 2 (clear)");
  return persistent(new_inner("alexa_set", {0x00, 0x43, lo(addr), 0x01, state}, addr));
}

Inner history_clear(uint16_t addr) {
  if (addr == 0)
    return refuse("history_clear", "light ID 0 is not a lamp");
  return persistent(new_inner("history_clear", {0x00, 0x50, 0x00, lo(addr)}, addr));
}

Inner config_lock(uint8_t a, uint16_t addr, bool on) {
  return persistent(new_inner("config_lock", {0x00, 0x4a, a, lo(addr), static_cast<uint8_t>(on ? 8 : 0)}, addr));
}

Inner power_cut(uint8_t a, uint16_t addr, uint8_t mode) {
  return persistent(new_inner("power_cut", {0x00, 0x4b, a, lo(addr), mode}, addr));
}

Inner atom_switch(uint8_t a, uint16_t addr, bool on) {
  return persistent(new_inner("atom_switch", {0x00, 0x4c, a, lo(addr), static_cast<uint8_t>(on ? 1 : 0)}, addr));
}

Inner set_group(uint8_t addr, uint8_t group) {
  if (addr == 0)
    return refuse("set_group", "light ID 0 is not a lamp");
  if (group >= 253)
    return refuse("set_group", "groups 253-255 are reserved (temp, music, reserved)");
  return persistent(old_inner("set_group", {0x21, addr, group}, addr));
}

Inner room_scene_save(uint8_t addr, uint32_t scene_id, const std::vector<uint8_t> &command) {
  if (addr == 0 || scene_id > 0xffffff || command.size() > 6)
    return refuse("room_scene_save", "light ID 1.., 24-bit scene ID, 0..6 command bytes");
  std::vector<uint8_t> b{static_cast<uint8_t>(((command.size() + 5) << 4) | 4), addr, 0x00,
                         static_cast<uint8_t>(scene_id >> 16), static_cast<uint8_t>(scene_id >> 8),
                         static_cast<uint8_t>(scene_id)};
  b.insert(b.end(), command.begin(), command.end());
  return persistent(old_inner("room_scene_save", b, addr));
}

Inner room_scene_delete(uint8_t addr, uint32_t scene_id) {
  if (addr == 0 || scene_id > 0xffffff)
    return refuse("room_scene_delete", "light ID 1.. and a 24-bit scene ID");
  return persistent(old_inner("room_scene_delete",
                              {0x54, addr, 0x01, static_cast<uint8_t>(scene_id >> 16),
                               static_cast<uint8_t>(scene_id >> 8), static_cast<uint8_t>(scene_id)},
                              addr));
}

Inner delayed_operation(uint8_t addr, const std::vector<uint8_t> &info8) {
  if (addr == 0 || info8.size() != 8)
    return refuse("delayed_operation", "light ID 1.. and exactly 8 info bytes");
  std::vector<uint8_t> b{0x9e, addr};
  b.insert(b.end(), info8.begin(), info8.end());
  return persistent(old_inner("delayed_operation", b, addr));
}

Inner color_timer_set(uint16_t addr, const std::vector<uint8_t> &list15) {
  if (addr == 0 || list15.size() != 15)
    return refuse("color_timer_set", "light ID 1.. and exactly 15 timer bytes");
  std::vector<uint8_t> b{0x00, 0x53, lo(addr)};
  b.insert(b.end(), list15.begin(), list15.end());
  Inner inner = persistent(new_inner("color_timer_set", b, addr));
  inner.light_state = false;
  return inner;
}

bool parse_hex(const std::string &hex, std::vector<uint8_t> &out, size_t max_len) {
  out.clear();
  int high = -1;
  for (char ch : hex) {
    if (ch == ' ')
      continue;
    if (!std::isxdigit(static_cast<unsigned char>(ch)))
      return false;
    const int v = std::isdigit(static_cast<unsigned char>(ch)) ? ch - '0' : (std::tolower(ch) - 'a' + 10);
    if (high < 0) {
      high = v;
    } else {
      out.push_back(static_cast<uint8_t>((high << 4) | v));
      high = -1;
    }
  }
  return high < 0 && out.size() <= max_len;
}

std::string to_hex(const std::vector<uint8_t> &bytes) {
  std::string s;
  char buf[4];
  for (size_t i = 0; i < bytes.size(); i++) {
    snprintf(buf, sizeof(buf), i ? " %02x" : "%02x", bytes[i]);
    s += buf;
  }
  return s;
}

}  // namespace cmd
}  // namespace fastcon
}  // namespace esphome
