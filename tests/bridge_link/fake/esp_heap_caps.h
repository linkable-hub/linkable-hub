// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Host-test stand-in: a heap with plenty of room. Only the memory that malloc() can use counts: INTERNAL alone has
// instruction memory in it, and 8BIT alone PSRAM.
#include <cstddef>
#include <cstdint>
#define MALLOC_CAP_8BIT (1 << 2)
#define MALLOC_CAP_INTERNAL (1 << 11)
inline size_t heap_caps_get_free_size(uint32_t caps) {
  return caps == (MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) ? 100000 : 1;
}
inline size_t heap_caps_get_largest_free_block(uint32_t caps) {
  return caps == (MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) ? 50000 : 1;
}
