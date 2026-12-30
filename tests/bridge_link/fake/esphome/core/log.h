// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include_next "esphome/core/log.h"
#ifndef ESP_LOGE
#define ESP_LOGE ESP_LOGW
#endif
#ifndef ESP_LOGCONFIG
#define ESP_LOGCONFIG ESP_LOGI
#endif
