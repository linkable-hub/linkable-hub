// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Host-test stand-in for the parts of ESP-IDF's GAP API that components/elk_bledom uses (the MELK scan). Only scanning is
// declared: advertising (anything that would put elk_bledom on air outside a connection) does not even compile here.
// The calls are recorded by the tests (scan_test.cpp, controller_test.cpp).
#include "esp_gattc_api.h"

#define ESP_BT_STATUS_SUCCESS 0
#define ESP_GAP_SEARCH_INQ_RES_EVT 0
typedef enum { BLE_SCAN_TYPE_PASSIVE = 0, BLE_SCAN_TYPE_ACTIVE = 1 } esp_ble_scan_type_t;
typedef enum { BLE_SCAN_FILTER_ALLOW_ALL = 0 } esp_ble_scan_filter_t;
typedef enum { BLE_SCAN_DUPLICATE_DISABLE = 0, BLE_SCAN_DUPLICATE_ENABLE = 1 } esp_ble_scan_duplicate_t;
typedef struct {
  esp_ble_scan_type_t scan_type;
  esp_ble_addr_type_t own_addr_type;
  esp_ble_scan_filter_t scan_filter_policy;
  uint16_t scan_interval;
  uint16_t scan_window;
  esp_ble_scan_duplicate_t scan_duplicate;
} esp_ble_scan_params_t;
typedef enum {
  ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT = 2,
  ESP_GAP_BLE_SCAN_START_COMPLETE_EVT = 7,
  ESP_GAP_BLE_SCAN_STOP_COMPLETE_EVT = 18,
} esp_gap_ble_cb_event_t;
typedef union {
  struct {
    int status;
  } scan_param_cmpl;
  struct {
    int status;
  } scan_start_cmpl;
  struct {
    int status;
  } scan_stop_cmpl;
} esp_ble_gap_cb_param_t;

esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *params);
esp_err_t esp_ble_gap_start_scanning(uint32_t duration);
esp_err_t esp_ble_gap_stop_scanning();
