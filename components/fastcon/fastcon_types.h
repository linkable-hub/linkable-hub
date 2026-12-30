// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT): part of the type IDs
//
// FastCon device type IDs -> light class. A lamp reports its 16-bit device type when it answers a
// discovery request (pairing). Only 43169 has been seen on a real lamp; every other ID is unverified. Per class, the
// first line comes from the light-type tables of the vendor app (seen in app analysis), the second one from Zoft123's
// table in ha-esp-ble-bridge (CREDITS.md) and is not in the first. Unknown IDs map to UNKNOWN, which callers treat as
// on/off + brightness only (docs/FEATURE_MATRIX.md). addon/lampui/brmesh.py and devices/registry.yaml list the same
// IDs (checked by tests/import and tests/registry). Pure header, no ESPHome types: host-tested in
// tests/fastcon/types_test.cpp.
#pragma once

#include <cstdint>

namespace esphome {
namespace fastcon {

enum class FastconTypeClass : uint8_t { UNKNOWN = 0, RGBCW, W, CW, RGBW, RGB };

inline FastconTypeClass fastcon_type_class(uint16_t type) {
  static const uint16_t RGBCW_IDS[] = {43050, 45856,
      43709, 44235, 44483, 44493, 44935};
  static const uint16_t W_IDS[] = {43049, 45855, 45543, 45545, 45547, 45549, 45551, 45655,
      43759, 44060, 44601, 44876, 45559, 45776};
  static const uint16_t CW_IDS[] = {43051, 45544, 45546, 45548, 45550, 45552, 45852, 45854,
      43745, 43754, 44495, 44838};
  // The vendor app names 43169 "RGBW light" and 43168 "RGB light". A lamp reporting 43169 was paired and
  // driven (color, brightness) on the maintainer's bench; 43168 is untested.
  static const uint16_t RGBW_IDS[] = {43169};
  static const uint16_t RGB_IDS[] = {43168};
  for (uint16_t t : RGBCW_IDS)
    if (t == type)
      return FastconTypeClass::RGBCW;
  for (uint16_t t : W_IDS)
    if (t == type)
      return FastconTypeClass::W;
  for (uint16_t t : CW_IDS)
    if (t == type)
      return FastconTypeClass::CW;
  for (uint16_t t : RGBW_IDS)
    if (t == type)
      return FastconTypeClass::RGBW;
  for (uint16_t t : RGB_IDS)
    if (t == type)
      return FastconTypeClass::RGB;
  return FastconTypeClass::UNKNOWN;
}

inline const char *fastcon_type_class_name(FastconTypeClass c) {
  switch (c) {
    case FastconTypeClass::RGBCW:
      return "RGBCW (color + cold/warm white)";
    case FastconTypeClass::W:
      return "W (dimmable white)";
    case FastconTypeClass::CW:
      return "CW (cold/warm white)";
    case FastconTypeClass::RGBW:
      return "RGBW (color + white)";
    case FastconTypeClass::RGB:
      return "RGB (color)";
    default:
      return "unknown type (on/off + brightness only)";
  }
}

// The light platform's `light_type` that fits the class ("" when unknown: the user chooses).
inline const char *fastcon_type_light_type(FastconTypeClass c) {
  switch (c) {
    case FastconTypeClass::RGBCW:
      return "rgbcw";
    case FastconTypeClass::W:
      return "dimmable";
    case FastconTypeClass::CW:
      return "cct";
    case FastconTypeClass::RGBW:
      return "rgbw";
    case FastconTypeClass::RGB:
      return "rgb";
    default:
      return "";
  }
}

}  // namespace fastcon
}  // namespace esphome
