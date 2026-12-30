// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Chris Valentino
#pragma once
// TEMPLATE: pure frame builders. No ESPHome includes, so they can be host-tested.
// Replace the example frames with the real protocol. Document each in docs/protocols/<name>.md.
#include <cstdint>
#include <vector>

namespace esphome {
namespace template_proto {  // TEMPLATE: rename the namespace

// TEMPLATE: example only. A real builder returns the exact bytes verified on a lamp.
inline std::vector<uint8_t> frame_power(bool on) { return {0xAA, static_cast<uint8_t>(on ? 1 : 0), 0x55}; }

}  // namespace template_proto
}  // namespace esphome
