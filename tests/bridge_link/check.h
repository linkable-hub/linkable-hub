// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include <cstdio>
extern int g_failed, g_checks;
#define CHECK(x) \
  do { \
    g_checks++; \
    if (!(x)) { \
      g_failed++; \
      printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #x); \
    } \
  } while (0)
#define RUN(f) \
  do { \
    const int before = g_failed; \
    f(); \
    printf("%s %s\n", g_failed == before ? "ok  " : "FAIL", #f); \
  } while (0)
