// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include "esp_bt_types.h"
typedef struct {
  uint16_t char_handle;
  uint8_t properties;
  esp_bt_uuid_t uuid;
} esp_gattc_char_elem_t;
typedef struct {
  uint16_t handle;
  esp_bt_uuid_t uuid;
} esp_gattc_descr_elem_t;
typedef enum {
  ESP_GATTC_REG_EVT = 0,
  ESP_GATTC_UNREG_EVT = 1,
  ESP_GATTC_OPEN_EVT = 2,
  ESP_GATTC_WRITE_CHAR_EVT = 4,
  ESP_GATTC_SEARCH_CMPL_EVT = 6,
  ESP_GATTC_SEARCH_RES_EVT = 7,
  ESP_GATTC_WRITE_DESCR_EVT = 9,
  ESP_GATTC_NOTIFY_EVT = 10,
  ESP_GATTC_REG_FOR_NOTIFY_EVT = 38,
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
  } open;
  struct {
    uint16_t conn_id, start_handle, end_handle;
  } search_res;
  struct {
    esp_gatt_status_t status;
    uint16_t conn_id;
  } search_cmpl;
  struct {
    esp_gatt_status_t status;
    uint16_t handle;
  } reg_for_notify;
  struct {
    esp_gatt_status_t status;
    uint16_t conn_id, handle;
  } write;
  struct {
    uint16_t conn_id;
    esp_bd_addr_t remote_bda;
    uint16_t handle, value_len;
    uint8_t *value;
  } notify;
  struct {
    int reason;
    uint16_t conn_id;
    esp_bd_addr_t remote_bda;
  } disconnect;
} esp_ble_gattc_cb_param_t;
esp_err_t esp_ble_gattc_app_register(uint16_t app_id);
esp_err_t esp_ble_gattc_app_unregister(esp_gatt_if_t i);
esp_err_t esp_ble_gattc_open(esp_gatt_if_t i, esp_bd_addr_t a, int type, bool direct);
esp_err_t esp_ble_gattc_close(esp_gatt_if_t i, uint16_t conn_id);
esp_err_t esp_ble_gattc_search_service(esp_gatt_if_t i, uint16_t conn_id, esp_bt_uuid_t *filter);
esp_gatt_status_t esp_ble_gattc_get_char_by_uuid(esp_gatt_if_t i, uint16_t conn_id, uint16_t start, uint16_t end,
                                                 esp_bt_uuid_t uuid, esp_gattc_char_elem_t *result, uint16_t *count);
esp_gatt_status_t esp_ble_gattc_get_descr_by_char_handle(esp_gatt_if_t i, uint16_t conn_id, uint16_t handle,
                                                         esp_bt_uuid_t uuid, esp_gattc_descr_elem_t *result,
                                                         uint16_t *count);
esp_err_t esp_ble_gattc_register_for_notify(esp_gatt_if_t i, esp_bd_addr_t a, uint16_t handle);
esp_err_t esp_ble_gattc_write_char_descr(esp_gatt_if_t i, uint16_t conn_id, uint16_t handle, uint16_t len, uint8_t *v,
                                         int type, int auth);
esp_err_t esp_ble_gattc_write_char(esp_gatt_if_t i, uint16_t conn_id, uint16_t handle, uint16_t len, uint8_t *v,
                                   int type, int auth);
esp_err_t esp_ble_gattc_cache_refresh(esp_bd_addr_t a);
