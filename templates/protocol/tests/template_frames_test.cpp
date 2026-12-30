// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Chris Valentino
// TEMPLATE: host test for the frame builders. Add one CHECK per verified frame.
#include <cstdio>
#include "template_frames.h"
using namespace esphome::template_proto;
typedef std::vector<uint8_t> F;
int fails = 0;
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)
int main() {
  CHECK(frame_power(true) == (F{0xAA, 0x01, 0x55}));
  CHECK(frame_power(false) == (F{0xAA, 0x00, 0x55}));
  printf(fails ? "frames: %d failed\n" : "frames: all ok\n", fails);
  return fails ? 1 : 0;
}
