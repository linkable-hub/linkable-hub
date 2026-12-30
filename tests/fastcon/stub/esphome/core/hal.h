// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
#pragma once
#include <cstdint>
namespace esphome { extern uint32_t g_now; inline uint32_t millis() { return g_now; } }
