// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include <cstdint>
#include "esp_bt_types.h"
struct FakeTimer {
  void (*callback)(void *);
  bool running;
  uint64_t us;  // time left; glue_test.cpp counts it down
};
typedef FakeTimer *esp_timer_handle_t;
struct esp_timer_create_args_t {
  void (*callback)(void *);
  void *arg;
  const char *name;
};
extern FakeTimer g_timer;
inline esp_err_t esp_timer_create(const esp_timer_create_args_t *a, esp_timer_handle_t *out) {
  g_timer.callback = a->callback;
  *out = &g_timer;
  return ESP_OK;
}
inline esp_err_t esp_timer_start_once(esp_timer_handle_t t, uint64_t us) {
  t->running = true;
  t->us = us;
  return ESP_OK;
}
inline esp_err_t esp_timer_stop(esp_timer_handle_t t) {
  t->running = false;
  return ESP_OK;
}
