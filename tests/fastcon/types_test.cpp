// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Host test for fastcon_types.h: known device type IDs map to their light class, everything else is UNKNOWN.
#include <cstdio>
#include <cstring>
#include <initializer_list>
#include "fastcon_types.h"
using namespace esphome::fastcon;
static int fails = 0;
#define CHECK(c, m) do { if (!(c)) { printf("FAIL: %s\n", m); fails++; } } while (0)
int main() {
  CHECK(fastcon_type_class(43050) == FastconTypeClass::RGBCW, "43050 is RGBCW");
  CHECK(fastcon_type_class(45856) == FastconTypeClass::RGBCW, "45856 is RGBCW");
  for (unsigned t : {43709, 44235, 44483, 44493, 44935}) CHECK(fastcon_type_class(t) == FastconTypeClass::RGBCW, "RGBCW id");
  const unsigned w[] = {43049, 45855, 45543, 45545, 45547, 45549, 45551, 45655, 43759, 44060, 44601, 44876, 45559, 45776};
  for (unsigned t : w) CHECK(fastcon_type_class(t) == FastconTypeClass::W, "W id");
  const unsigned cw[] = {43051, 45544, 45546, 45548, 45550, 45552, 45852, 45854, 43745, 43754, 44495, 44838};
  for (unsigned t : cw) CHECK(fastcon_type_class(t) == FastconTypeClass::CW, "CW id");
  const unsigned unk[] = {0, 1, 43048, 43052, 43167, 43170, 43756, 45542, 45553, 45853, 45857, 65535};
  for (unsigned t : unk) CHECK(fastcon_type_class(t) == FastconTypeClass::UNKNOWN, "unknown id stays unknown");
  CHECK(fastcon_type_class(43169) == FastconTypeClass::RGBW, "43169 is RGBW");
  CHECK(fastcon_type_class(43168) == FastconTypeClass::RGB, "43168 is RGB");
  CHECK(strcmp(fastcon_type_light_type(FastconTypeClass::RGBCW), "rgbcw") == 0, "RGBCW -> light_type rgbcw");
  CHECK(strcmp(fastcon_type_light_type(FastconTypeClass::RGBW), "rgbw") == 0, "RGBW -> rgbw");
  CHECK(strcmp(fastcon_type_light_type(FastconTypeClass::RGB), "rgb") == 0, "RGB -> rgb");
  CHECK(strcmp(fastcon_type_class_name(FastconTypeClass::RGBW), "RGBW (color + white)") == 0, "RGBW class name");
  CHECK(strcmp(fastcon_type_class_name(FastconTypeClass::RGB), "RGB (color)") == 0, "RGB class name");
  CHECK(strcmp(fastcon_type_light_type(FastconTypeClass::W), "dimmable") == 0, "W -> dimmable");
  CHECK(strcmp(fastcon_type_light_type(FastconTypeClass::CW), "cct") == 0, "CW -> cct");
  CHECK(fastcon_type_light_type(FastconTypeClass::UNKNOWN)[0] == 0, "unknown -> no light_type guess");
  CHECK(strstr(fastcon_type_class_name(FastconTypeClass::UNKNOWN), "on/off + brightness") != nullptr,
        "unknown type says it gets the minimal feature set");
  if (fails) return 1;
  printf("types: ok\n");
  return 0;
}
