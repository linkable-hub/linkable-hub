// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#include "esp_bt_types.h"
typedef struct {
  uint16_t attr_max_len, attr_len;
  uint8_t *attr_value;
} esp_attr_value_t;
typedef struct {
  uint8_t auto_rsp;
} esp_attr_control_t;
typedef enum {
  ESP_GATTS_REG_EVT = 0,
  ESP_GATTS_WRITE_EVT = 2,
  ESP_GATTS_CONF_EVT = 5,
  ESP_GATTS_CREATE_EVT = 7,
  ESP_GATTS_ADD_CHAR_EVT = 9,
  ESP_GATTS_ADD_CHAR_DESCR_EVT = 10,
  ESP_GATTS_CONNECT_EVT = 14,
  ESP_GATTS_DISCONNECT_EVT = 15,
} esp_gatts_cb_event_t;
typedef union {
  struct {
    esp_gatt_status_t status;
    uint16_t app_id;
  } reg;
  struct {
    esp_gatt_status_t status;
    uint16_t service_handle;
  } create;
  struct {
    esp_gatt_status_t status;
    uint16_t attr_handle;
  } add_char, add_char_descr;
  struct {
    uint16_t conn_id;
    uint8_t link_role;
    esp_bd_addr_t remote_bda;
  } connect;
  struct {
    uint16_t conn_id;
    esp_bd_addr_t remote_bda;
  } disconnect;
  struct {
    uint16_t conn_id, handle;
    esp_bd_addr_t bda;
    bool need_rsp, is_prep;
    uint16_t len;
    uint8_t *value;
  } write;
  struct {
    esp_gatt_status_t status;
    uint16_t conn_id, handle;
  } conf;
} esp_ble_gatts_cb_param_t;
esp_err_t esp_ble_gatts_app_register(uint16_t app_id);
esp_err_t esp_ble_gatts_app_unregister(esp_gatt_if_t i);
esp_err_t esp_ble_gatts_create_service(esp_gatt_if_t i, esp_gatt_srvc_id_t *id, uint16_t handles);
esp_err_t esp_ble_gatts_start_service(uint16_t service);
esp_err_t esp_ble_gatts_add_char(uint16_t service, esp_bt_uuid_t *uuid, int perm, int prop, esp_attr_value_t *v,
                                 esp_attr_control_t *c);
esp_err_t esp_ble_gatts_add_char_descr(uint16_t service, esp_bt_uuid_t *uuid, int perm, esp_attr_value_t *v,
                                       esp_attr_control_t *c);
esp_err_t esp_ble_gatts_send_indicate(esp_gatt_if_t i, uint16_t conn_id, uint16_t handle, uint16_t len, uint8_t *v,
                                      bool confirm);
