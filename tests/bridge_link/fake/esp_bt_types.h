// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Host-test stand-ins for the ESP-IDF Bluetooth API used by components/bridge_link and components/fastcon. The calls
// are implemented by the fake stack in glue_test.cpp; nothing here talks to a radio.
#include <cstddef>
#include <cstdint>
#include <cstring>
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1
typedef uint8_t esp_bd_addr_t[6];
typedef uint8_t esp_gatt_if_t;
#define ESP_GATT_IF_NONE 0xFF
#define ESP_UUID_LEN_16 2
#define ESP_UUID_LEN_128 16
enum { BLE_ADDR_TYPE_PUBLIC };
typedef enum { ESP_GATT_OK = 0, ESP_GATT_ERROR = 0x85, ESP_GATT_CONGESTED = 0x8f } esp_gatt_status_t;
enum { ESP_GATT_WRITE_TYPE_NO_RSP = 1, ESP_GATT_WRITE_TYPE_RSP = 2 };
enum { ESP_GATT_AUTH_REQ_NONE };
#define ESP_GATT_PERM_READ 1
#define ESP_GATT_PERM_WRITE 16
#define ESP_GATT_CHAR_PROP_BIT_WRITE_NR 4
#define ESP_GATT_CHAR_PROP_BIT_NOTIFY 16
#define ESP_GATT_AUTO_RSP 1
#define ESP_GATT_RSP_BY_APP 0
typedef struct {
  uint16_t len;
  union {
    uint16_t uuid16;
    uint8_t uuid128[16];
  } uuid;
} esp_bt_uuid_t;
typedef struct {
  esp_bt_uuid_t uuid;
  uint8_t inst_id;
} esp_gatt_id_t;
typedef struct {
  esp_gatt_id_t id;
  bool is_primary;
} esp_gatt_srvc_id_t;
