# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Encrypted Bluetooth link between two of your own bridges, so they can work together when Wi-Fi does not reach one.

role: primary connects to the secondary's Bluetooth address and can ask it to query a FastCon light or set one lamp.
role: secondary waits for the primary (GATT server). Its advertising gives way to every FastCon frame.

Both need the same link_key: 32 random bytes in base64 (`openssl rand -base64 32`), used for nothing else. Neither side
does anything for a peer that has not proved it knows the key. There is no message for raw frames, keys, pairing,
groups, resets, timers, OTA or configuration. See docs/BRIDGE_LINK.md.
"""
import base64
import binascii
import logging

import esphome.codegen as cg
import esphome.config_validation as cv
import esphome.final_validate as fv
from esphome import automation
from esphome.components import binary_sensor, esp32_ble, sensor, text_sensor
from esphome.components.esp32 import add_idf_sdkconfig_option
from esphome.const import (
    CONF_ID,
    CONF_TRIGGER_ID,
    DEVICE_CLASS_CONNECTIVITY,
    DEVICE_CLASS_DATA_SIZE,
    DEVICE_CLASS_DURATION,
    DEVICE_CLASS_SIGNAL_STRENGTH,
    ENTITY_CATEGORY_DIAGNOSTIC,
    STATE_CLASS_MEASUREMENT,
    STATE_CLASS_TOTAL_INCREASING,
    UNIT_BYTES,
    UNIT_DECIBEL_MILLIWATT,
    UNIT_SECOND,
)
from esphome.const import __version__ as ESPHOME_VERSION
from esphome.core import CORE

from .key_check import ALLOW_EXAMPLE_ENV, MAKE_ONE, example_allowed, guessable, is_example
from .readback_check import readback_warning
from .restarts import restart_warnings

_LOGGER = logging.getLogger(__name__)

AUTO_LOAD = ["esp32_ble", "binary_sensor", "sensor", "text_sensor"]
DEPENDENCIES = ["esp32"]

CONF_ROLE = "role"
CONF_LINK_KEY = "link_key"
CONF_SECONDARY_ADDRESS = "secondary_address"
CONF_LINKED = "linked"
CONF_RSSI = "rssi"
CONF_LAST_HEARD = "last_heard"
CONF_SENT = "messages_sent"
CONF_RECEIVED = "messages_received"
CONF_REFUSED = "messages_refused"
CONF_PEER_WIFI = "peer_wifi"
CONF_PEER_API = "peer_api"
CONF_PEER_FREE_HEAP = "peer_free_heap"
CONF_ON_RESULT = "on_result"
CONF_ON_REPLY = "on_reply"
CONF_READBACK = "readback"
CONF_SETTLE = "settle"
CONF_POLL_INTERVAL = "poll_interval"
CONF_NOT_ANSWERING = "not_answering"
ROLE_PRIMARY = "primary"
ROLE_SECONDARY = "secondary"

bridge_link_ns = cg.esphome_ns.namespace("bridge_link")
BridgeLinkPrimary = bridge_link_ns.class_("BridgeLinkPrimary", cg.PollingComponent)
BridgeLinkSecondary = bridge_link_ns.class_("BridgeLinkSecondary", cg.PollingComponent)
LinkResultConstRef = bridge_link_ns.struct("LinkResult").operator("ref").operator("const")
LinkReplyConstRef = bridge_link_ns.struct("LinkReply").operator("ref").operator("const")
ResultTrigger = bridge_link_ns.class_("ResultTrigger", automation.Trigger.template(LinkResultConstRef))
ReplyTrigger = bridge_link_ns.class_("ReplyTrigger", automation.Trigger.template(LinkReplyConstRef))


def _link_key(value):
    # The value itself never appears in an error text.
    value = cv.string_strict(value)
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise cv.Invalid("link_key must be base64 (make one with `openssl rand -base64 32`)") from None
    if len(raw) != 32:
        raise cv.Invalid(f"link_key must be 32 bytes in base64, this is {len(raw)}")
    if len(set(raw)) < 8:
        raise cv.Invalid("link_key is not random (make one with `openssl rand -base64 32`)")
    return value


def _counter():
    return sensor.sensor_schema(
        accuracy_decimals=0,
        state_class=STATE_CLASS_TOTAL_INCREASING,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    )


def _connectivity():
    return binary_sensor.binary_sensor_schema(
        device_class=DEVICE_CLASS_CONNECTIVITY, entity_category=ENTITY_CATEGORY_DIAGNOSTIC
    )


def _supported_esphome(config):
    """First of all checks, so an ESPHome that is too old gets this message and not a Python error."""
    if not hasattr(cv, "sensitive"):
        raise cv.Invalid(f"bridge_link needs a newer ESPHome than {ESPHOME_VERSION}; it is tested with 2026.10.1")
    return config


# Masks the key in config dumps. Without it _supported_esphome refuses the config.
_sensitive = getattr(cv, "sensitive", lambda validator: validator)

COMMON = cv.Schema(
    {
        cv.GenerateID(esp32_ble.CONF_BLE_ID): cv.use_id(esp32_ble.ESP32BLE),
        cv.Required(CONF_LINK_KEY): _sensitive(_link_key),
        cv.Optional(CONF_LINKED): _connectivity(),
        cv.Optional(CONF_RSSI): sensor.sensor_schema(
            unit_of_measurement=UNIT_DECIBEL_MILLIWATT,
            accuracy_decimals=0,
            device_class=DEVICE_CLASS_SIGNAL_STRENGTH,
            state_class=STATE_CLASS_MEASUREMENT,
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
        ),
        cv.Optional(CONF_LAST_HEARD): sensor.sensor_schema(
            unit_of_measurement=UNIT_SECOND,
            accuracy_decimals=0,
            device_class=DEVICE_CLASS_DURATION,
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
        ),
        cv.Optional(CONF_SENT): _counter(),
        cv.Optional(CONF_RECEIVED): _counter(),
        cv.Optional(CONF_REFUSED): _counter(),
        cv.Optional(CONF_PEER_WIFI): _connectivity(),
        cv.Optional(CONF_PEER_API): _connectivity(),
        cv.Optional(CONF_PEER_FREE_HEAP): sensor.sensor_schema(
            unit_of_measurement=UNIT_BYTES,
            accuracy_decimals=0,
            device_class=DEVICE_CLASS_DATA_SIZE,
            state_class=STATE_CLASS_MEASUREMENT,
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
        ),
    }
).extend(cv.polling_component_schema("60s"))

# After a command to a lamp the primary asks the secondary for its state; settle: how long after. poll_interval: how
# often a few lamps are asked in turn while idle (0s = only after commands). Light entities take the answers with
# state_from_replies: true. settle must outlast the lights' state_reply_hold (3 s by default).
READBACK_SCHEMA = cv.Schema(
    {
        cv.Optional(CONF_SETTLE, default="5s"): cv.All(
            cv.positive_time_period_milliseconds,
            cv.Range(min=cv.TimePeriod(seconds=4), max=cv.TimePeriod(seconds=60)),
        ),
        cv.Optional(CONF_POLL_INTERVAL, default="60s"): cv.All(
            cv.positive_time_period_milliseconds,
            cv.Any(cv.Range(max=cv.TimePeriod(seconds=0)),
                   cv.Range(min=cv.TimePeriod(seconds=20), max=cv.TimePeriod(hours=24))),
        ),
        cv.Optional(CONF_NOT_ANSWERING): text_sensor.text_sensor_schema(
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC
        ),
    }
)

PRIMARY_SCHEMA = COMMON.extend(
    {
        cv.GenerateID(): cv.declare_id(BridgeLinkPrimary),
        cv.Required(CONF_SECONDARY_ADDRESS): cv.mac_address,
        cv.Optional(CONF_READBACK): READBACK_SCHEMA,
        cv.Optional(CONF_ON_RESULT): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(ResultTrigger)}
        ),
        cv.Optional(CONF_ON_REPLY): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(ReplyTrigger)}
        ),
    }
)
SECONDARY_SCHEMA = COMMON.extend({cv.GenerateID(): cv.declare_id(BridgeLinkSecondary)})


def _consume_slots(config):
    # The secondary takes one more than the primary needs, so one stranger that connects can't keep the primary out.
    return esp32_ble.consume_connection_slots(1 if config[CONF_ROLE] == ROLE_PRIMARY else 2, "bridge_link")(config)


CONFIG_SCHEMA = cv.All(
    _supported_esphome,
    cv.typed_schema({ROLE_PRIMARY: PRIMARY_SCHEMA, ROLE_SECONDARY: SECONDARY_SCHEMA}, key=CONF_ROLE, lower=True),
    _consume_slots,
)


def _final_validate(config):
    full = fv.full_config.get()
    if CONF_READBACK in config and "fastcon" not in full:
        raise cv.Invalid("readback needs the fastcon component", path=[CONF_READBACK])
    raw = base64.b64decode(config[CONF_LINK_KEY])
    api_key = ((full.get("api") or {}).get("encryption") or {}).get("key")
    if api_key and base64.b64decode(api_key) == raw:
        raise cv.Invalid("link_key must not be the API encryption key: make another one", path=[CONF_LINK_KEY])
    otas = full.get("ota") or []
    for ota in otas if isinstance(otas, list) else [otas]:
        if ota.get("password") and str(ota["password"]) == config[CONF_LINK_KEY]:
            raise cv.Invalid("link_key must not be the OTA password: make another one", path=[CONF_LINK_KEY])
    if is_example(raw):
        if not example_allowed():
            raise cv.Invalid(f"link_key is the public example key, so anyone could use this link. {MAKE_ONE} (Only to "
                             f"build the examples unchanged: set {ALLOW_EXAMPLE_ENV}=1 in the environment.)",
                             path=[CONF_LINK_KEY])
        _LOGGER.warning("bridge_link: link_key is the public example key. Don't use this firmware on a bridge.")
    elif why := guessable(raw):
        _LOGGER.warning("bridge_link: link_key does not look random: %s. Whoever guesses it can use the link. %s",
                        why, MAKE_ONE)
    timeouts = [getattr((full.get(n) or {}).get("reboot_timeout"), "total_milliseconds", None) for n in ("api", "wifi")]
    has_ap = bool((full.get("wifi") or {}).get("ap"))
    for text in restart_warnings(config[CONF_ROLE], *timeouts, has_ap):
        _LOGGER.warning("bridge_link: %s See docs/BRIDGE_LINK.md.", text)
    if CONF_READBACK in config and (text := readback_warning(
            full.get("light"), bool((full.get("fastcon") or {}).get("on_lamp_report")))):
        _LOGGER.warning("bridge_link: %s See docs/BRIDGE_LINK.md.", text)
    for other in ("esp32_ble_server", "esp32_ble_beacon"):
        if other in full:
            raise cv.Invalid(f"bridge_link can't be combined with {other}: both use the one legacy advertiser")
    if (full.get("esp32_ble") or {}).get("advertising"):
        raise cv.Invalid("bridge_link can't be combined with esp32_ble advertising: true (one legacy advertiser)")
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


async def _other(name):
    conf = CORE.config.get(name)
    if isinstance(conf, list):
        conf = conf[0] if conf else None
    return await cg.get_variable(conf[CONF_ID]) if conf else None


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    primary = config[CONF_ROLE] == ROLE_PRIMARY
    raw = base64.b64decode(config[CONF_LINK_KEY])
    cg.add(var.set_link_key(cg.ArrayInitializer(*raw)))

    # As in components/elk_bledom: these run after esp32_ble's own defaults. Bluedroid needs GATTS whenever GATTC is on.
    cg.add_define("USE_BRIDGE_LINK_PRIMARY" if primary else "USE_BRIDGE_LINK_SECONDARY")
    add_idf_sdkconfig_option("CONFIG_BT_GATTS_ENABLE", True)
    ble = await cg.get_variable(config[esp32_ble.CONF_BLE_ID])
    if primary:
        cg.add_define("USE_ESP32_BLE_CLIENT")
        add_idf_sdkconfig_option("CONFIG_BT_GATTC_ENABLE", True)
        esp32_ble.register_gattc_event_handler(ble, var)
        cg.add(var.set_secondary_address(config[CONF_SECONDARY_ADDRESS].as_hex))
    else:
        cg.add_define("USE_ESP32_BLE_SERVER")
        esp32_ble.register_gatts_event_handler(ble, var)
    esp32_ble.register_gap_event_handler(ble, var)
    esp32_ble.register_ble_status_event_handler(ble, var)

    fastcon = await _other("fastcon")
    if fastcon is not None:
        cg.add_define("USE_BRIDGE_LINK_FASTCON")
        cg.add(var.set_fastcon(fastcon))
    # `melk:` is the older name of the same block
    lamps = (await _other("elk_bledom") or await _other("melk")) if primary else None
    if lamps is not None:
        cg.add(var.set_client_busy(cg.RawExpression(
            f"[]() -> bool {{ return {lamps}->connect_busy() || {lamps}->scan_running(); }}")))

    if (readback := config.get(CONF_READBACK)) is not None:
        cg.add(var.set_readback(readback[CONF_SETTLE], readback[CONF_POLL_INTERVAL]))
        if CONF_NOT_ANSWERING in readback:
            cg.add(var.set_not_answering_sensor(await text_sensor.new_text_sensor(readback[CONF_NOT_ANSWERING])))

    for key, setter in (
        (CONF_LINKED, var.set_linked_sensor),
        (CONF_PEER_WIFI, var.set_peer_wifi_sensor),
        (CONF_PEER_API, var.set_peer_api_sensor),
    ):
        if key in config:
            cg.add(setter(await binary_sensor.new_binary_sensor(config[key])))
    for key, setter in (
        (CONF_RSSI, var.set_rssi_sensor),
        (CONF_LAST_HEARD, var.set_last_heard_sensor),
        (CONF_SENT, var.set_sent_sensor),
        (CONF_RECEIVED, var.set_received_sensor),
        (CONF_REFUSED, var.set_refused_sensor),
        (CONF_PEER_FREE_HEAP, var.set_peer_free_heap_sensor),
    ):
        if key in config:
            cg.add(setter(await sensor.new_sensor(config[key])))
    for conf in config.get(CONF_ON_RESULT, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(LinkResultConstRef, "result")], conf)
    for conf in config.get(CONF_ON_REPLY, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(LinkReplyConstRef, "reply")], conf)
