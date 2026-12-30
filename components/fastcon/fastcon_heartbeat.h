// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Pure decoder of a lamp's heartbeat (old protocol, frame type 3, payload command 4), host-testable.
//
// Lamps send heartbeats after they are paired and after a group or main-device change (not periodically, not at
// power-up). The 12-byte payload, after decryption with the mesh key (seen in app analysis):
//   p[0]      low nibble 4 = heartbeat (the light ID's high bits are in the frame header's low nibble)
//   p[1]      light ID, low byte
//   p[2]      group
//   p[3]      family           (version part 0)
//   p[4]      factory code     (version part 1)
//   p[5]      build            (version part 4)
//   p[6..9]   ability1, u32    (version part 3)
//   p[10..11] ability2, u16    (version part 2)
// The vendor app prints this as "family.factory.ability2.ability1.build", e.g. "4.4.0.3850.56".
//
// UNVERIFIED: the byte order of ability1 and ability2 on the wire. Little-endian is a guess that matches the one
// version string seen; a lamp with a non-zero ability2 or a capability bit in ability1's upper bytes would settle
// it. The mapping from those numbers to capability bytes (byte i = bits 8i..8i+7 of ability1 for i < 4, of
// ability2 for i = 4, 5) is how the app reads them.
//
// Capability bits: as (byte, bit). Names are what the app calls the feature;
// what each one does on a lamp is mostly unverified. Bits the table does not name are reported as raw hex.
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <string>

namespace esphome {
namespace fastcon {

static const size_t HEARTBEAT_LEN = 12;

struct FastconHeartbeat {
  bool valid{false};
  uint16_t light{0};     // light ID: (header high nibble << 8) | p[1]
  uint8_t group{0};
  uint8_t family{0};
  uint8_t factory{0};
  uint8_t build{0};
  uint32_t ability1{0};  // little-endian on the wire (unverified, see above)
  uint16_t ability2{0};  // little-endian on the wire (unverified, see above)
};

// `p` is the decrypted 12-byte payload, `high` the frame header's low nibble (light ID bits 8..11).
inline FastconHeartbeat fastcon_decode_heartbeat(const uint8_t *p, size_t len, uint8_t high) {
  FastconHeartbeat h;
  if (p == nullptr || len < HEARTBEAT_LEN || (p[0] & 0x0f) != 4)
    return h;
  h.valid = true;
  h.light = static_cast<uint16_t>(((high & 0x0f) << 8) | p[1]);
  h.group = p[2];
  h.family = p[3];
  h.factory = p[4];
  h.build = p[5];
  h.ability1 = static_cast<uint32_t>(p[6]) | (static_cast<uint32_t>(p[7]) << 8) |
               (static_cast<uint32_t>(p[8]) << 16) | (static_cast<uint32_t>(p[9]) << 24);
  h.ability2 = static_cast<uint16_t>(p[10] | (p[11] << 8));
  return h;
}

// "family.factory.ability2.ability1.build", as the app prints it.
inline std::string fastcon_heartbeat_version(const FastconHeartbeat &h) {
  char buf[48];
  snprintf(buf, sizeof(buf), "%u.%u.%u.%lu.%u", (unsigned) h.family, (unsigned) h.factory, (unsigned) h.ability2,
           (unsigned long) h.ability1, (unsigned) h.build);
  return buf;
}

// Capability byte 0..5 as the app reads it: 0..3 from ability1, 4..5 from ability2.
inline uint8_t fastcon_cap_byte(const FastconHeartbeat &h, int index) {
  if (index < 0 || index > 5)
    return 0;
  if (index < 4)
    return static_cast<uint8_t>((h.ability1 >> (index * 8)) & 0xff);
  return static_cast<uint8_t>((h.ability2 >> ((index - 4) * 8)) & 0xff);
}

struct FastconCapBit {
  uint8_t byte;
  uint8_t bit;
  const char *name;
};

// The capability bits the vendor app knows.
static const FastconCapBit FASTCON_CAP_BITS[] = {
    {0, 0, "controller"},        {0, 1, "timer"},           {0, 3, "room_scene"},     {0, 4, "color_switch"},
    {0, 5, "scene_control"},     {1, 0, "color_jump"},      {1, 1, "room_scene_except"}, {1, 2, "temp_group"},
    {1, 3, "status_upload"},     {1, 4, "gateway"},         {1, 5, "cw_switch"},      {2, 0, "backlight"},
    {2, 1, "sync_bind"},         {2, 2, "super_panel"},     {3, 0, "alexa"},          {3, 1, "white_mode"},
    {3, 2, "dazzle"},            {3, 3, "group_scene"},     {3, 4, "slow_rise"},      {3, 5, "radar_uart"},
    {3, 6, "power_cut"},         {3, 7, "atom_switch"},     {4, 0, "config_lock"},    {4, 1, "fan_light"},
    {4, 2, "mic_open"},          {4, 4, "group_main"},      {4, 6, "color_timer"},
};
// Two-bit fields the app reads as numbers: byte 0 bits 6..7 (minimum brightness), byte 1 bits 6..7 (scene limit).
static const uint8_t FASTCON_CAP_FIELD_MASK[6] = {0xc0, 0xc0, 0, 0, 0, 0};

inline bool fastcon_has_cap(const FastconHeartbeat &h, uint8_t byte, uint8_t bit) {
  return (fastcon_cap_byte(h, byte) >> bit) & 1;
}

// Minimum brightness, byte 0: bit 6 only 7, bits 6+7 20, bit 7 only 13, neither 2.
inline uint8_t fastcon_min_brightness(const FastconHeartbeat &h) {
  const bool b6 = fastcon_has_cap(h, 0, 6), b7 = fastcon_has_cap(h, 0, 7);
  return b6 ? (b7 ? 20 : 7) : (b7 ? 13 : 2);
}

// Scene limit for an ordinary lamp type: byte 1 bits 7..6 as a number, 0 -> 10, 1 -> 16, 2 -> 32, 3 -> 64.
// (The app uses fixed limits for a few types, e.g. gateways; not applied here.)
inline uint8_t fastcon_scene_limit(const FastconHeartbeat &h) {
  static const uint8_t LIMITS[4] = {10, 16, 32, 64};
  return LIMITS[(fastcon_cap_byte(h, 1) >> 6) & 3];
}

// Comma-separated names of the set bits ("none" if there are none), then the two-bit fields when not at their
// default (min_brightness=N, scene_limit=N), then any bit the table does not name as "b<byte>=0x<mask>".
inline std::string fastcon_heartbeat_caps(const FastconHeartbeat &h) {
  std::string out;
  auto add = [&out](const std::string &token) {
    if (!out.empty())
      out += ',';
    out += token;
  };
  uint8_t named[6] = {0, 0, 0, 0, 0, 0};
  for (const auto &c : FASTCON_CAP_BITS) {
    named[c.byte] |= static_cast<uint8_t>(1u << c.bit);
    if (fastcon_has_cap(h, c.byte, c.bit))
      add(c.name);
  }
  char buf[24];
  if ((fastcon_cap_byte(h, 0) & 0xc0) != 0) {
    snprintf(buf, sizeof(buf), "min_brightness=%u", (unsigned) fastcon_min_brightness(h));
    add(buf);
  }
  if ((fastcon_cap_byte(h, 1) & 0xc0) != 0) {
    snprintf(buf, sizeof(buf), "scene_limit=%u", (unsigned) fastcon_scene_limit(h));
    add(buf);
  }
  for (int i = 0; i < 6; i++) {
    const uint8_t unknown = fastcon_cap_byte(h, i) & static_cast<uint8_t>(~(named[i] | FASTCON_CAP_FIELD_MASK[i]));
    if (unknown != 0) {
      snprintf(buf, sizeof(buf), "b%d=0x%02x", i, (unsigned) unknown);
      add(buf);
    }
  }
  return out.empty() ? std::string("none") : out;
}

}  // namespace fastcon
}  // namespace esphome
