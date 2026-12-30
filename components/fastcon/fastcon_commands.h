// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 Zoft123
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once
// Builders for the BroadLink FastCon SDK commands that the app supports but this bridge did not send yet.
// Pure functions (no radio, no ESPHome): each returns the inner payload in the SDK's layout, so the
// layouts can be unit-tested on the host. Where the layouts come from: CREDITS.md, "Studying the vendor app".
//
// Old protocol: inner is at most 12 bytes (the controller pads it to 12). New protocol: inner is padded to 18
// bytes here and always starts 00 (0x40 | sub).
//
// `persistent` marks commands that change stored lamp state (schedules, scenes, power-loss behaviour, lock,
// Alexa flag, history). The controller refuses those unless allow_persistent_commands is set in YAML.
// Factory reset (fixed-key type 7), OTA, short-address and key changes are deliberately not implemented.
#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace esphome {
namespace fastcon {
namespace cmd {

struct Inner {
  const char *name{""};
  bool ok{false};
  std::string error;            // why it was refused (ok == false)
  bool new_protocol{false};
  std::vector<uint8_t> bytes;   // old: 1..12 bytes (unpadded); new: exactly 18 bytes
  uint16_t high_addr{0};        // light ID whose /256 goes in the header's high nibble (0 for groups)
  int16_t group{-1};             // group addressed by a group command (-1: none); only picks the scheduler slot
  bool forward{true};
  bool persistent{false};
  bool query{false};             // a reply is expected: send with the listen quiet window
  bool light_state{true};        // false: changes no lamp's light, so it leaves deliveries and state replies alone
};

struct Rgb {
  uint8_t r{0}, g{0}, b{0};
};

static const size_t OLD_MAX = 12;
static const size_t NEW_LEN = 18;
static const uint8_t SPEED_MIN = 1;
static const uint8_t SPEED_MAX = 101;

// Step byte of a scene/effect: C<<4 | W<<3 | G<<2 | R<<1 | B.
uint8_t scene_step(bool red, bool green, bool blue, bool warm, bool cold);

// Built-in app effect presets; `jump` is the preset's mode. Returns false if unknown.
bool preset_steps(const std::string &name, std::vector<uint8_t> &steps, bool &jump);

// Scene/effect cmd 8 (one lamp) / 0x0C (a stored group): [op|(n+2)<<4][addr|group][speed][steps...].
// Step 1 gets 0x80 for jump mode and 0x40 for grayscale (the app always sets grayscale). 1..9 steps.
Inner scene_effect(uint16_t addr, uint8_t speed, const std::vector<uint8_t> &steps, bool jump, bool grayscale = true);
Inner scene_effect_group(uint8_t group, uint8_t speed, const std::vector<uint8_t> &steps, bool jump,
                         bool grayscale = true);

// Music cmd 6: ((n+1)<<4)|6, group, data (1..10 bytes). App data: [0x80|level][B][R][G][0][0].
Inner music(uint8_t group, const std::vector<uint8_t> &data);
std::vector<uint8_t> music_color(uint8_t level, uint8_t red, uint8_t green, uint8_t blue);

// Room scene run: 3b id_hi id_mid id_lo (24-bit scene ID stored in the lamps).
Inner room_scene_run(uint32_t scene_id);

// Time sync 0x89 00 info[7]. The 7-byte clock layout is not decoded yet, so callers give it raw.
Inner time_sync(const std::vector<uint8_t> &info7);

// Timer list query 0x3a addr lc (u16, little-endian: inferred). Reply = old type 3, cmd nibble 0xB.
Inner timer_query(uint16_t addr, uint16_t local_time);

// New protocol queries.
Inner alexa_query(uint16_t addr);                         // 00 42 addr 00 -> reply kind 1
Inner history_query(uint16_t addr, uint8_t index, bool forward = true);  // 00 4f 00 addr idx 00
Inner color_timer_query(uint16_t addr);                   // 00 55 addr -> reply kind 12

// RGBCW colour modes (lamp runs the sequence itself). v1: up to 4 colours, v2: up to 3.
// `group_form` is the SDK's first argument (0x51 vs 0x52, 0x6a vs 0x6b); which value means group is unknown.
Inner rgbcw_mode(bool group_form, uint16_t addr, bool jump, uint8_t speed, const std::vector<Rgb> &colors);
Inner rgbcw_mode_v2(bool group_form, uint16_t addr, bool jump, uint8_t speed, uint8_t lightness,
                    const std::vector<Rgb> &colors);

// --- Persistent (refused unless allowed) -------------------------------------------------------------------
Inner slow_rise(uint16_t addr, uint8_t value);                               // 00 46 02 addr v
Inner slow_rise_group(uint8_t group, uint16_t device_type, uint8_t value);   // 00 47 04 t_lo t_hi g v
Inner alexa_set(uint16_t addr, uint8_t state);                               // 00 43 addr 01 s (0 off,1 on,2 clear)
Inner history_clear(uint16_t addr);                                          // 00 50 00 addr
Inner config_lock(uint8_t a, uint16_t addr, bool on);                        // 00 4a a addr 8/0
Inner power_cut(uint8_t a, uint16_t addr, uint8_t mode);                     // 00 4b a addr mode
Inner atom_switch(uint8_t a, uint16_t addr, bool on);                        // 00 4c a addr 1/0
Inner set_group(uint8_t addr, uint8_t group);                                // 21 addr group
Inner room_scene_save(uint8_t addr, uint32_t scene_id, const std::vector<uint8_t> &command);  // ((n+5)<<4)|4
Inner room_scene_delete(uint8_t addr, uint32_t scene_id);                    // 54 addr 01 id[3]
Inner delayed_operation(uint8_t addr, const std::vector<uint8_t> &info8);    // 9e addr info[8]
// Replaces all 3 timers of a color_timer lamp (list: fastcon_timers.h). 00 53 addr list[15]
Inner color_timer_set(uint16_t addr, const std::vector<uint8_t> &list15);

// Hex helpers shared with the controller and tests. parse_hex is strict: hex digits and spaces only, even count.
bool parse_hex(const std::string &hex, std::vector<uint8_t> &out, size_t max_len);
std::string to_hex(const std::vector<uint8_t> &bytes);

}  // namespace cmd
}  // namespace fastcon
}  // namespace esphome
