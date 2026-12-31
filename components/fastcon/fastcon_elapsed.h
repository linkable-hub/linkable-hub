// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// The time since `at`. A callback may set `at` while a loop pass still counts with the time it began at, so it can be a
// little later than `now`: 0, not 49 days. The bridge link has the same one (bridge_link_proto.h), to stay on its own.
#include <cstdint>

namespace esphome {
namespace fastcon {
inline uint32_t elapsed(uint32_t now, uint32_t at) { return at - now <= 60000 ? 0 : now - at; }
}  // namespace fastcon
}  // namespace esphome
