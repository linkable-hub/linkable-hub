// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
enum esp_reset_reason_t { ESP_RST_POWERON = 1, ESP_RST_SW = 3, ESP_RST_PANIC = 4 };
inline esp_reset_reason_t &g_reset_reason() { static esp_reset_reason_t r = ESP_RST_SW; return r; }
inline esp_reset_reason_t esp_reset_reason() { return g_reset_reason(); }
