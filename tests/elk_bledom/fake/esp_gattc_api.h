// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Host-test stand-in for the parts of ESP-IDF's GATT client API that components/elk_bledom uses.
// Calls are recorded in fake_ble (controller_test.cpp); nothing here talks to a radio.
#include <cstdint>
#include <cstring>
#include <vector>

typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_ERR_INVALID_STATE 0x103
typedef uint8_t esp_gatt_if_t;
#define ESP_GATT_IF_NONE 0xFF
typedef uint8_t esp_bd_addr_t[6];
typedef enum { ESP_GATT_OK = 0, ESP_GATT_ERROR = 0x85 } esp_gatt_status_t;
typedef enum { BLE_ADDR_TYPE_PUBLIC = 0 } esp_ble_addr_type_t;
typedef enum { ESP_GATT_WRITE_TYPE_NO_RSP = 1, ESP_GATT_WRITE_TYPE_RSP = 2 } esp_gatt_write_type_t;
typedef enum { ESP_GATT_AUTH_REQ_NONE = 0 } esp_gatt_auth_req_t;
#define ESP_UUID_LEN_16 2
typedef struct {
  uint16_t len;
  union {
    uint16_t uuid16;
    uint32_t uuid32;
    uint8_t uuid128[16];
  } uuid;
} esp_bt_uuid_t;
typedef struct {
  esp_bt_uuid_t uuid;
  uint8_t inst_id;
} esp_gatt_id_t;
typedef struct {
  uint16_t char_handle;
  uint8_t properties;
  esp_bt_uuid_t uuid;
} esp_gattc_char_elem_t;
typedef enum {
  ESP_GATTC_REG_EVT = 0,
  ESP_GATTC_READ_CHAR_EVT = 3,
  ESP_GATTC_SEARCH_CMPL_EVT = 6,
  ESP_GATTC_SEARCH_RES_EVT = 7,
  ESP_GATTC_OPEN_EVT = 2,
  ESP_GATTC_WRITE_CHAR_EVT = 4,
  ESP_GATTC_DISCONNECT_EVT = 41,
} esp_gattc_cb_event_t;
typedef union {
  struct {
    esp_gatt_status_t status;
    uint16_t app_id;
  } reg;
  struct {
    esp_gatt_status_t status;
    uint16_t conn_id;
    esp_bd_addr_t remote_bda;
    uint16_t mtu;
  } open;
  struct {
    uint16_t conn_id;
    uint16_t start_handle;
    uint16_t end_handle;
    esp_gatt_id_t srvc_id;
    bool is_primary;
  } search_res;
  struct {
    esp_gatt_status_t status;
    uint16_t conn_id;
  } search_cmpl;
  struct {
    esp_gatt_status_t status;
    uint16_t conn_id;
    uint16_t handle;
    uint8_t *value;
    uint16_t value_len;
  } read;
  struct {
    int reason;
    uint16_t conn_id;
    esp_bd_addr_t remote_bda;
  } disconnect;
} esp_ble_gattc_cb_param_t;

esp_err_t esp_ble_gattc_app_register(uint16_t app_id);
esp_err_t esp_ble_gattc_open(esp_gatt_if_t gattc_if, esp_bd_addr_t remote_bda, esp_ble_addr_type_t t, bool direct);
esp_err_t esp_ble_gattc_close(esp_gatt_if_t gattc_if, uint16_t conn_id);
esp_err_t esp_ble_gattc_search_service(esp_gatt_if_t gattc_if, uint16_t conn_id, esp_bt_uuid_t *filter);
esp_gatt_status_t esp_ble_gattc_get_char_by_uuid(esp_gatt_if_t gattc_if, uint16_t conn_id, uint16_t start,
                                                 uint16_t end, esp_bt_uuid_t uuid, esp_gattc_char_elem_t *result,
                                                 uint16_t *count);
esp_err_t esp_ble_gattc_write_char(esp_gatt_if_t gattc_if, uint16_t conn_id, uint16_t handle, uint16_t len,
                                   uint8_t *value, esp_gatt_write_type_t write_type, esp_gatt_auth_req_t auth);
esp_err_t esp_ble_gattc_read_char(esp_gatt_if_t gattc_if, uint16_t conn_id, uint16_t handle,
                                  esp_gatt_auth_req_t auth);
