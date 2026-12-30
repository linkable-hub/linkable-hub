// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Prints frames as this component makes them, one per line with what they were made from. run.sh compares the lines with
// tests/addon/fastcon_vectors.txt, and tests/addon/test_bluetooth.py makes the same frames in Python (addon/lampui/bluetooth).
// So neither side can change alone. After a wanted change: put the new output into that file.
#include <array>
#include <cstdio>
#include <functional>
#include <string>
#include <vector>
#define private public
#define protected public
#include "fastcon_controller.h"
#undef private
#undef protected
#include "fastcon_color_helpers.h"
#include "protocol.h"
#include "utils.h"

namespace esphome { uint32_t g_now = 0; }
using namespace esphome;
using namespace esphome::fastcon;
using Bytes = std::vector<uint8_t>;

static Bytes cur, last;
esp_err_t esp_ble_gap_config_adv_data_raw(uint8_t *d, uint32_t n) { cur.assign(d, d + n); return 0; }
esp_err_t esp_ble_gap_start_advertising(esp_ble_adv_params_t *) { last = cur; return 0; }
esp_err_t esp_ble_gap_stop_advertising() { return 0; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { return 0; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { return 0; }
esp_err_t esp_ble_gap_stop_scanning() { return 0; }

template <class T> static std::string hex(const T &bytes) {
  std::string s;
  char b[3];
  for (uint8_t v : bytes) { snprintf(b, sizeof b, "%02x", v); s += b; }
  return s;
}

int main() {
  const std::array<uint8_t, 4> keys[] = {{0x11, 0x22, 0x33, 0x44}, {0xa7, 0x00, 0xff, 0x5c}};  // made up
  // light: key, lamp, sequence, light data -> frame, whitened for byte 15
  for (const auto &key : keys)
    for (int id : {1, 7, 128, 254})
      for (const Bytes &data : {Bytes{0x00}, Bytes{0x80}, Bytes{0xc0}, Bytes{0xff, 0x00, 0xff, 0x80, 0x00, 0x00},
                                Bytes{0x81, 0x00, 0x00, 0x00, 0x7f, 0x7f}}) {
        FastconController c;
        c.set_mesh_key(key);
        c.sequence_ = static_cast<uint8_t>(id == 128 ? 254 : id + 3);
        const uint8_t seq = c.sequence_;
        const Bytes frame = c.lamp_frame(id, data);
        printf("light %s %d %d %s %s\n", hex(key).c_str(), id, seq, hex(data).c_str(), hex(frame).c_str());
      }
  // question: key, lamps, sequence -> the whole advert data, with Flags
  for (const auto &key : keys)
    for (const std::vector<int32_t> &ids : {std::vector<int32_t>{5}, {1, 3, 4}, {20, 21, 27, 28, 123}, {254}}) {
      FastconController c;
      c.set_mesh_key(key);
      c.sequence_ = 77;
      c.query_state(ids, 0);
      for (int i = 0; i < 100; i++) { g_now++; c.loop(); }
      std::string names;
      for (int32_t id : ids) names += (names.empty() ? "" : ",") + std::to_string(id);
      printf("question %s %s 77 %s\n", hex(key).c_str(), names.c_str(), hex(last).c_str());
    }
  // state: brightness 1..255, red, green, blue, white, warm of 255 -> the last step's data
  for (int bri = 1; bri <= 255; bri++)
    for (int kind : {0, 1, 2}) {
      light::LightColorValues v;
      v.on = true;
      v.brightness = bri / 255.0f;
      const int r = 255, g = bri, b = 255 - bri, warm = (bri * 37) % 256;
      v.mode = kind == 0 ? light::ColorMode::RGB : kind == 1 ? light::ColorMode::WHITE : light::ColorMode::COLD_WARM_WHITE;
      v.red = r / 255.0f; v.green = g / 255.0f; v.blue = b / 255.0f; v.color_brightness = 1.0f;
      v.warm = warm / 255.0f; v.cold = 1.0f - warm / 255.0f;
      const char *what = kind == 0 ? "rgb" : kind == 1 ? "white" : "warm";
      printf("state %s %d %d %d %d %d %s\n", what, bri, r, g, b, warm, hex(fastcon_light_data(v, true)).c_str());
    }
  // reply: key, lamp, group, sequence, state data -> the plain bytes after the company number, as our own decoder reads them
  for (const auto &key : keys)
    for (int id : {1, 7, 254})
      for (const Bytes &data : {Bytes{0x7f, 0x00, 0xff, 0x80, 0x00, 0x00}, Bytes{0x00, 0x00, 0x00, 0x00, 0x7f, 0x7f}}) {
        const uint8_t group = id == 7 ? 3 : 0;
        Bytes p = {static_cast<uint8_t>(id), group, 0x60};
        p.insert(p.end(), data.begin(), data.end());
        p.resize(18, 0);
        const Bytes body = frame_body({4, 0, false, 200, key[3]}, key, p);
        FastconController c;
        c.set_mesh_key(key);
        std::string heard = "nothing";
        c.add_on_reply_check_callback([&](uint16_t light, uint8_t kind, const Bytes &d, bool strong) {
          if (strong && kind == 0) heard = std::to_string(light) + " " + hex(d);
        });
        c.pairing_handle_frame_(body.data(), body.size(), true);
        printf("reply %s %d 200 a55a%s %s\n", hex(key).c_str(), group, hex(body).c_str(), heard.c_str());
      }
  return 0;
}
