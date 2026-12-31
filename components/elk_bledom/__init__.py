# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""ELK-BLEDOM lamps over a plain GATT connection: the family that MELK lamps (Magic Lantern, MELK-OA21) belong to.

These lamps take 9-byte frames (7E .. EF) written without response to characteristic 0xFFF3 in service
0xFFF0. They have no pairing or keys. Only a MELK-OA21 is tested. See docs/protocols/elk_bledom.md.

Up to 0.1.0 this component was called melk. components/melk keeps that name working and uses the code here. The names
that Home Assistant sees (actions melk_*, events esphome.melk_*) did not change.

This component is lamp-agnostic: the MAC and the frames come from Home Assistant at run time.
It opens a direct connection to the given public address (no esp32_ble_tracker, no always-on scan,
so other BLE traffic is left alone), writes, and disconnects after an idle timeout.

idle_timeout: 0s means stay connected: the link to the last lamp is never dropped for idleness and is
re-opened after the lamp drops it (1 s after a link that held 30 s, else backing off to 60 s). While
connected the bridge can't see changes made with the lamp's RF remote; commanding the same state again
sends it in full. That saves the ~1.4 s connect on the first
command after a pause, but holds the connection slot all the time and keeps the lamp's phone app out
(a lamp accepts one connection). With several lamps on one controller, the bridge still connects to
one lamp at a time and stays on the one it used last.

allow_persistent_commands (default false, same name as fastcon's): the melk_write action only sends the live
commands (brightness, effect speed, effect, power, color, scene, the DIY query) and scene DIY frames; any other
frame refuses the whole request (status "refused_persistent"): stored settings (pixel count 0x21, wire order 0x81),
clock sync 0x83, commands elk_bledom.md does not document, and the 21-byte AA..55 frames this firmware can't decode.

write_spacing: pause between frames on one connection. Default 100 ms (unchanged; see
docs/protocols/elk_bledom.md "Latency" for the evidence for lower values).

MELK scan (scan(seconds), the melk_scan action in packages/elk_bledom.yaml): a passive scan, 1..30 s, that lists
the MELK lamps this bridge hears with their RSSI min/avg/max and advert count (on_scan_seen, once per lamp, then on_scan_done).
It sends nothing on air. It works without any elk_bledom light (e.g. a listen-only bridge). The scanner is shared with fastcon
when both are in one firmware: this file wires the two so only one of them scans at a time (see elk_bledom.h and
docs/protocols/elk_bledom.md "MELK scan").
"""
import logging

import esphome.codegen as cg
import esphome.final_validate as fv
import esphome.config_validation as cv
from esphome import automation
from esphome.components import esp32_ble
from esphome.components.esp32 import add_idf_sdkconfig_option
from esphome.const import CONF_ID, CONF_TRIGGER_ID
from esphome.core import CORE, AutoLoad

AUTO_LOAD = ["esp32_ble"]
DEPENDENCIES = ["esp32"]

CONF_IDLE_TIMEOUT = "idle_timeout"
CONF_WRITE_SPACING = "write_spacing"
CONF_ALLOW_PERSISTENT_COMMANDS = "allow_persistent_commands"
CONF_ON_READ = "on_read"
CONF_ON_STATUS = "on_status"
CONF_ON_SCAN_SEEN = "on_scan_seen"
CONF_ON_SCAN_DONE = "on_scan_done"

elk_bledom_ns = cg.esphome_ns.namespace("elk_bledom")
ElkBledomController = elk_bledom_ns.class_("ElkBledomController", cg.Component)
ReadTrigger = elk_bledom_ns.class_(
    "ReadTrigger", automation.Trigger.template(cg.std_string, cg.std_string)
)
StatusTrigger = elk_bledom_ns.class_(
    "StatusTrigger", automation.Trigger.template(cg.std_string, cg.std_string)
)
# MELK scan results: the lambdas get a const reference (`lamp`, `scan`), so they do not copy it.
ElkBledomSeen = elk_bledom_ns.struct("ElkBledomSeen")
ElkBledomSeenConstRef = ElkBledomSeen.operator("ref").operator("const")
ElkBledomScanSummary = elk_bledom_ns.struct("ElkBledomScanSummary")
ElkBledomScanSummaryConstRef = ElkBledomScanSummary.operator("ref").operator("const")
ScanSeenTrigger = elk_bledom_ns.class_("ScanSeenTrigger", automation.Trigger.template(ElkBledomSeenConstRef))
ScanDoneTrigger = elk_bledom_ns.class_("ScanDoneTrigger", automation.Trigger.template(ElkBledomScanSummaryConstRef))

_BLOCK_SCHEMA = cv.All(
    cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(ElkBledomController),
        cv.GenerateID(esp32_ble.CONF_BLE_ID): cv.use_id(esp32_ble.ESP32BLE),
        cv.Optional(CONF_IDLE_TIMEOUT, default="10s"): cv.positive_time_period_milliseconds,
        cv.Optional(CONF_WRITE_SPACING, default="100ms"): cv.positive_time_period_milliseconds,
        cv.Optional(CONF_ALLOW_PERSISTENT_COMMANDS, default=False): cv.boolean,
        cv.Optional(CONF_ON_READ): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(ReadTrigger)}
        ),
        cv.Optional(CONF_ON_STATUS): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(StatusTrigger)}
        ),
        cv.Optional(CONF_ON_SCAN_SEEN): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(ScanSeenTrigger)}
        ),
        cv.Optional(CONF_ON_SCAN_DONE): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(ScanDoneTrigger)}
        ),
    }
).extend(cv.COMPONENT_SCHEMA),
    # Reserve one BLE connection slot (elk_bledom holds one lamp connection at a time), so the total is
    # checked against esp32_ble max_connections together with bluetooth_proxy / ble_client.
    esp32_ble.consume_connection_slots(1, "elk_bledom"),
)


def CONFIG_SCHEMA(config):
    # Loaded by components/melk for its code only: the controller is the one in the `melk:` block.
    return config if isinstance(config, AutoLoad) else _BLOCK_SCHEMA(config)


_LOGGER = logging.getLogger(__name__)


def _final_validate(config):
    if "esp32_ble_tracker" in fv.full_config.get():
        _LOGGER.warning(
            "elk_bledom: esp32_ble_tracker (bluetooth_proxy) also scans. melk_scan uses the same scanner and may stop the "
            "proxy's scan or miss adverts; lamp commands are not affected."
        )
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


async def to_code(config):
    if CONF_ID not in config:  # loaded for its code only, see CONFIG_SCHEMA
        return
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_idle_timeout(config[CONF_IDLE_TIMEOUT]))
    cg.add(var.set_write_spacing(config[CONF_WRITE_SPACING]))
    cg.add(var.set_allow_persistent_commands(config[CONF_ALLOW_PERSISTENT_COMMANDS]))

    # GATT client without esp32_ble_tracker: esp32_ble only routes GATTC events when this define
    # is set, and Bluedroid needs GATTS enabled whenever GATTC is (esp-idf issue 17724).
    # These run after esp32_ble's final validation, so they override its "no client" defaults.
    cg.add_define("USE_ESP32_BLE_CLIENT")
    add_idf_sdkconfig_option("CONFIG_BT_GATTC_ENABLE", True)
    add_idf_sdkconfig_option("CONFIG_BT_GATTS_ENABLE", True)

    ble = await cg.get_variable(config[esp32_ble.CONF_BLE_ID])
    esp32_ble.register_gattc_event_handler(ble, var)
    esp32_ble.register_ble_status_event_handler(ble, var)
    # MELK scan: scan results and the scan's own confirmations (parameters set, scan started).
    if not hasattr(esp32_ble, "register_gap_scan_event_handler"):
        raise cv.Invalid("elk_bledom needs a newer ESPHome (esp32_ble callback API); it is tested with 2026.10.1")
    esp32_ble.register_gap_event_handler(ble, var)
    esp32_ble.register_gap_scan_event_handler(ble, var)

    # One scanner, two users: with fastcon in the same firmware, each refuses to start a scan while the other has
    # one (fastcon pairing/listen/pairing watch vs the MELK scan). Plain globals, so the lambdas capture nothing.
    fastcon_conf = CORE.config.get("fastcon")
    if isinstance(fastcon_conf, list):
        fastcon_conf = fastcon_conf[0] if fastcon_conf else None
    if fastcon_conf is not None:
        fastcon = await cg.get_variable(fastcon_conf[CONF_ID])
        cg.add(var.set_other_scan_busy(
            cg.RawExpression(f"[]() -> const char * {{ return {fastcon}->scan_busy_reason(); }}")))
        cg.add(fastcon.set_external_scan_busy(
            cg.RawExpression(f"[]() -> bool {{ return {var}->scan_running(); }}")))

    for conf in config.get(CONF_ON_READ, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(
            trigger, [(cg.std_string, "mac"), (cg.std_string, "data_hex")], conf
        )
    for conf in config.get(CONF_ON_STATUS, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(
            trigger, [(cg.std_string, "mac"), (cg.std_string, "status")], conf
        )
    for conf in config.get(CONF_ON_SCAN_SEEN, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(ElkBledomSeenConstRef, "lamp")], conf)
    for conf in config.get(CONF_ON_SCAN_DONE, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(ElkBledomScanSummaryConstRef, "scan")], conf)
