// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
#pragma once
#include <cstdarg>
#include <cstdio>
#include <deque>
#include <string>
#define ESPHOME_LOG_LEVEL_VERBOSE 6
#define ESPHOME_LOG_LEVEL 3
// Log lines are kept (last 4000) so tests can check what reaches the log; warnings are also printed.
inline std::deque<std::string> &g_log() { static std::deque<std::string> l; return l; }
__attribute__((format(printf, 2, 3))) inline void stub_log_(char level, const char *fmt, ...) {
  char buf[1024];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(buf, sizeof(buf), fmt, ap);
  va_end(ap);
  if (level == 'W')
    printf("W: %s\n", buf);
  g_log().push_back(std::string(1, level) + ": " + buf);
  if (g_log().size() > 4000)
    g_log().pop_front();
}
#define ESP_LOGE(tag, ...) stub_log_('W', __VA_ARGS__)
#define ESP_LOGW(tag, ...) stub_log_('W', __VA_ARGS__)
#define ESP_LOGI(tag, ...) stub_log_('I', __VA_ARGS__)
#define ESP_LOGV(tag, ...) ((void)0)
#define ESP_LOGD(tag, ...) ((void)0)
#define ESP_LOGCONFIG(tag, ...) ((void)0)
