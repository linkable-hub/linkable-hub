# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Chris Valentino
"""TEMPLATE: ESPHome component for a new lamp protocol. Rename and fill in.

Mirrors components/elk_bledom/__init__.py, including the non-obvious BLE wiring: a GATT client without
esp32_ble_tracker needs the USE_ESP32_BLE_CLIENT define, the GATTC/GATTS sdkconfig options, a registered
event handler, and a reserved connection slot. Replace every TEMPLATE marker.
"""
import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import esp32_ble
from esphome.components.esp32 import add_idf_sdkconfig_option
from esphome.const import CONF_ID

AUTO_LOAD = ["esp32_ble"]
DEPENDENCIES = ["esp32"]

template_ns = cg.esphome_ns.namespace("template_proto")  # TEMPLATE
TemplateController = template_ns.class_("TemplateController", cg.Component)  # TEMPLATE

CONFIG_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(TemplateController),
            cv.GenerateID(esp32_ble.CONF_BLE_ID): cv.use_id(esp32_ble.ESP32BLE),
            cv.Optional("idle_timeout", default="10s"): cv.positive_time_period_milliseconds,
        }
    ).extend(cv.COMPONENT_SCHEMA),
    # One BLE connection slot, counted together with bluetooth_proxy / ble_client / other protocols.
    esp32_ble.consume_connection_slots(1, "template"),  # TEMPLATE: use the protocol name
)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_idle_timeout(config["idle_timeout"]))

    # GATT client without esp32_ble_tracker: esp32_ble only routes GATTC events when this define is set,
    # and Bluedroid needs GATTS enabled whenever GATTC is (esp-idf issue 17724).
    cg.add_define("USE_ESP32_BLE_CLIENT")
    add_idf_sdkconfig_option("CONFIG_BT_GATTC_ENABLE", True)
    add_idf_sdkconfig_option("CONFIG_BT_GATTS_ENABLE", True)

    ble = await cg.get_variable(config[esp32_ble.CONF_BLE_ID])
    esp32_ble.register_gattc_event_handler(ble, var)
    esp32_ble.register_ble_status_event_handler(ble, var)
