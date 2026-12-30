// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include <cstdint>
inline uint32_t esp_get_free_heap_size() { return 100000; }
void esp_restart();
