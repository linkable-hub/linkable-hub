// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 Zoft123
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Pure decoder of a lamp's status reply (new-protocol type-4 reply, kind 0 "state"), host-testable.
//
// Data bytes of a kind-0 reply (6 bytes, verified on RGBW lamps, device type 43169, and RGBCW lamps, 43050):
//   [brightness 0..127] [blue] [red] [green] [warm white] [cold white]
// - byte 0: brightness on the lamp's 7-bit scale (what the bridge sends as 0x80 | brightness, without the 0x80
//   bit). 0 = off; the color bytes then keep the last color.
// - bytes 1..3: the color as the lamp holds it, in the same blue, red, green order the bridge sends.
// - bytes 4..5 on RGBCW lamps: warm and cold white exactly as they were sent (also measured by Zoft123). An RGBW lamp has
//   one white, so there they are no measure: 00 00 with a color, ff ff while it shows white, whatever was sent. A lamp
//   that is on and reports no color shows white.
// Anything else (another length, byte 0 above 127) is not decoded: the layout of other lamp types is unverified.
#pragma once
#include <cstddef>
#include <cstdint>

namespace esphome {
namespace fastcon {

static const size_t STATE_REPLY_LEN = 6;

struct FastconReportedState {
  bool valid{false};      // the data matched the layout above
  bool on{false};
  uint8_t bri7{0};        // 1..127 when on, 0 when off
  bool has_color{false};  // at least one of red/green/blue is non-zero
  uint8_t red{0}, green{0}, blue{0};
  uint8_t warm{0}, cold{0};  // only RGBCW lamps report what they show here
  bool says_white{false};  // on, no color, and bytes 4..5 not both 0: seen on lamps showing white
};

inline FastconReportedState fastcon_decode_state(const uint8_t *data, size_t len) {
  FastconReportedState s;
  if (data == nullptr || len != STATE_REPLY_LEN || data[0] > 0x7f)
    return s;
  s.valid = true;
  s.bri7 = data[0];
  s.on = data[0] != 0;
  s.blue = data[1];
  s.red = data[2];
  s.green = data[3];
  s.has_color = s.red != 0 || s.green != 0 || s.blue != 0;
  s.warm = data[4];
  s.cold = data[5];
  s.says_white = s.on && !s.has_color && (s.warm != 0 || s.cold != 0);
  return s;
}

// Brightness 0..1 -> the 7-bit value the bridge sends (fastcon_light_data: rounded, at least 1).
inline uint8_t fastcon_bri7(float bri) {
  if (bri < 0.0f)
    bri = 0.0f;
  if (bri > 1.0f)
    bri = 1.0f;
  const uint8_t v = static_cast<uint8_t>(bri * 127.0f + 0.5f);
  return v == 0 ? 1 : v;
}

// The 7-bit value -> ESPHome brightness 0..1.
inline float fastcon_brightness_of(uint8_t bri7) { return (bri7 > 127 ? 127 : bri7) / 127.0f; }

// Reported color bytes -> ESPHome's representation: red/green/blue as ratios with the largest channel at 1.0, and
// color_brightness = largest channel / 255. That is how Home Assistant's ESPHome integration splits an RGB color,
// and the bridge sends red * color_brightness * 255 (rounded), so the reported bytes round-trip exactly.
struct FastconRgb {
  float red{0}, green{0}, blue{0}, color_brightness{0};
};
inline FastconRgb fastcon_rgb_of(const FastconReportedState &s) {
  FastconRgb c;
  uint8_t m = s.red;
  if (s.green > m)
    m = s.green;
  if (s.blue > m)
    m = s.blue;
  if (m == 0)
    return c;
  c.red = static_cast<float>(s.red) / m;
  c.green = static_cast<float>(s.green) / m;
  c.blue = static_cast<float>(s.blue) / m;
  c.color_brightness = m / 255.0f;
  return c;
}

}  // namespace fastcon
}  // namespace esphome
