# SPDX-License-Identifier: GPL-3.0-or-later AND MIT
# Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
# Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
# Copyright (c) 2026 Chris Valentino
# License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
# Provenance: CREDITS.md.
"""FastCon / BRMesh lamps: commands go out as BLE advertisements (no connections). See docs/protocols/fastcon.md.

Sharing the radio with other components in the same firmware:
- Connection slots: none. FastCon never opens a BLE connection, so it uses no esp32_ble connection slot;
  elk_bledom (1 slot) and the optional bluetooth_proxy (2 slots) keep the ESP32's default 3.
- Advertising: FastCon owns the ESP32's advertising set while it sends. Do not combine it with
  esp32_ble_server / esp32_ble_beacon, which also advertise.
- Scanning: FastCon starts its own passive scan only while pairing, listening for status replies or with
  pairing_watch. esp32_ble_tracker (used by the experimental bluetooth_proxy) scans too; both drive the
  same Bluedroid scanner, so with the proxy on those FastCon features may miss frames or stop the proxy's
  scan. Plain light commands are unaffected (a validation warning says so).
"""
import logging
import os

import esphome.codegen as cg
import esphome.final_validate as fv
import esphome.config_validation as cv
from esphome.components import esp32_ble, text_sensor
from esphome import automation
from esphome.const import CONF_ID, CONF_NAME, CONF_OTA, CONF_PLATFORM, CONF_TRIGGER_ID, ENTITY_CATEGORY_DIAGNOSTIC
from esphome.const import __version__ as ESPHOME_VERSION
from esphome.core import CORE

from .pairing_mode import PAIRING_MODE_SCHEMA, pairing_mode_to_code

# The controller only needs the BLE stack, not a GATT server or the always-on scanner of
# esp32_ble_tracker: both compete with the advertisements that carry the light commands. It
# scans by itself, only while pairing.
AUTO_LOAD = ["esp32_ble", "text_sensor", "light"]  # light: color helpers shared with the light platform

CONF_MESH_KEY = "mesh_key"
CONF_ADV_INTERVAL_MIN = "adv_interval_min"
CONF_ADV_INTERVAL_MAX = "adv_interval_max"
CONF_ADV_DURATION = "adv_duration"
CONF_ADV_GAP = "adv_gap"
CONF_MAX_QUEUE_SIZE = "max_queue_size"
CONF_REPEATS = "repeats"
# How often the bridge selects the lamps of a temporary group (group lights, fastcon_lamp_set with several IDs) before
# their command. Lamps that miss it could follow the next group's command.
CONF_GROUP_SELECTS = "group_selects"
DEFAULT_GROUP_SELECTS = 3
# Status queries: while listening for replies, send each query again this many times, this far apart.
CONF_QUERY_RETRIES = "query_retries"
CONF_QUERY_RETRY_INTERVAL = "query_retry_interval"
# Radio priority: while listening for replies (or pairing), stop the scan while our frames are on air and scan
# at 100% duty while nothing is sent. Off by default (the scan then keeps 25 ms every 50 ms, also while sending).
CONF_RADIO_PRIORITY = "radio_priority"
# Listen priority: after a status query goes on air during a listen, light commands wait up to this long after it
# (and never longer than this in total) so the lamps' replies are heard. 0 = off.
CONF_LISTEN_PRIORITY = "listen_priority"
# query_state listens for its own replies this long (0 = off: replies only while a listen or verify_key runs).
CONF_QUERY_LISTEN = "query_listen"
# Text sensor with the lamps found and paired by start_pairing().
CONF_PAIRING_STATUS = "pairing_status"
# Lamp-agnostic control: the lamp list lives in Home Assistant. These are optional.
CONF_LAMP_LIST = "lamp_list"          # text sensor "count:crc32" of the list the controller holds
CONF_STORE_LAMPS = "store_lamps"      # keep the list HA sent in flash (screen works without HA)
CONF_LAMPS = "lamps"                  # built-in list, used until HA sends one (or one is stored)
CONF_LAMP_ID = "id"
CONF_KIND = "kind"
CONF_TYPE_CODE = "type_code"
CONF_ON_LAMP_STATE = "on_lamp_state"
# SDK commands that change stored lamp settings (groups, scenes, power-loss mode, lock, ...): off by default.
CONF_ALLOW_PERSISTENT_COMMANDS = "allow_persistent_commands"
CONF_MESH_KEY_KVNO = "mesh_key_kvno"   # version number of mesh_key in the key ring
CONF_PAIRING_MODE = "pairing_mode"    # a lamp that offers itself: never, ask or auto (pairing_mode.py)
CONF_KEY_RING = "key_ring"            # text sensor "active=K keys=a,b lights=crc" (no key material)
# Prepared lights for lamps added while the bridge runs (lamp_slots.py). Without it nothing of it is compiled in.
CONF_LAMP_SLOTS = "lamp_slots"
LAMP_KINDS = {"color": 0, "rgbcw": 0, "rgbw": 0, "rgb": 0, "cct": 1, "dimmable": 2}

DEFAULT_ADV_INTERVAL_MIN = 0x20
DEFAULT_ADV_INTERVAL_MAX = 0x28
DEFAULT_ADV_DURATION = 40
DEFAULT_ADV_GAP = 5
DEFAULT_MAX_QUEUE_SIZE = 100
# Each command is advertised this many times (round-robin with other pending lights).
DEFAULT_REPEATS = 3
DEFAULT_QUERY_RETRIES = 2
DEFAULT_QUERY_RETRY_INTERVAL = "1500ms"


def validate_hex_bytes(value):
    """The mesh key as 8 hex digits (a string, so cv.sensitive can mask it in config dumps)."""
    if isinstance(value, str):
        value = value.replace(" ", "")
        if len(value) != 8:
            raise cv.Invalid("Mesh key must be exactly 4 bytes (8 hex characters)")

        # Not int(value, 16): it also accepts "0x1234ab", "-1234567" and "1_234567", which would be another key.
        if any(c not in "0123456789abcdefABCDEF" for c in value):
            raise cv.Invalid("Mesh key must contain only the characters 0-9 and a-f")
        # The placeholder of examples/secrets.example.yaml; CI builds the examples with it.
        if value == "00000000" and os.environ.get("LINKABLE_HUB_ALLOW_EXAMPLE_KEY") != "1":
            raise cv.Invalid(
                "Mesh key is the placeholder 00000000: no lamp would listen. Put in the key of your own BRMesh "
                "network (README, FastCon / BRMesh). If you have no key yet, leave the mesh_key line out: use "
                "packages/fastcon_without_key.yaml instead of packages/fastcon.yaml"
            )
        return value.lower()
    raise cv.Invalid("Mesh key must be a string")


fastcon_ns = cg.esphome_ns.namespace("fastcon")
FastconController = fastcon_ns.class_("FastconController", cg.Component)
LampStateTrigger = fastcon_ns.class_("LampStateTrigger", automation.Trigger.template(
    cg.int32, cg.bool_, cg.int32, cg.int32, cg.int32, cg.int32, cg.int32, cg.int32, cg.int32))
LampInfoTrigger = fastcon_ns.class_("LampInfoTrigger", automation.Trigger.template(
    cg.int32, cg.int32, cg.std_string, cg.std_string, cg.int32))
TimersTrigger = fastcon_ns.class_("TimersTrigger", automation.Trigger.template(
    cg.int32, cg.std_string, cg.std_string, cg.std_string, cg.std_string))
CONF_ON_TIMERS = "on_timers"  # result of fastcon_timers_read, fastcon_timer_set and fastcon_timer_clear
CONF_ON_LAMP_INFO = "on_lamp_info"  # a lamp's heartbeat (version, capability bits) was new or changed
PairingSeenTrigger = fastcon_ns.class_("PairingSeenTrigger", automation.Trigger.template(cg.int32, cg.int32, cg.int32))
CONF_PAIRING_WATCH = "pairing_watch"          # scan lightly and report pairing traffic this bridge did not send
CONF_ON_PAIRING_SEEN = "on_pairing_seen"
# Echo watch: while listening, log copies of our own frames heard again from other advertising addresses. Logs address
# hashes and header fields only, never frame bytes. Off by default; fastcon_echo_probe needs it.
CONF_ECHO_WATCH = "echo_watch"
# Link statistics (fastcon_linkstats.cpp): called once per light (one per loop pass) after link_stats(), with a
# const reference `stats`, so the event lambdas do not copy the report.
LinkStatsReport = fastcon_ns.struct("LinkStatsReport")
LinkStatsReportConstRef = LinkStatsReport.operator("ref").operator("const")
LinkStatsTrigger = fastcon_ns.class_("LinkStatsTrigger", automation.Trigger.template(LinkStatsReportConstRef))
CONF_ON_LINK_STATS = "on_link_stats"
# Delivery manager (fastcon_delivery.cpp, opt-in): lamp_set is confirmed by read-back and resent (after
# fast_interval x 1, 2, 4, ... until the gap is fast_max_gap, then every fast_max_gap up to fast_phase, then every
# slow_interval) until it is, someone else changes the lamp ("overridden") or give_up passes. Without
# the block (or with enabled: false) nothing changes: the generated code and every frame on air are as before.
CONF_DELIVERY = "delivery"
CONF_ENABLED = "enabled"
CONF_FAST_INTERVAL = "fast_interval"
CONF_FAST_MAX_GAP = "fast_max_gap"
CONF_FAST_PHASE = "fast_phase"
CONF_SLOW_INTERVAL = "slow_interval"
CONF_GIVE_UP = "give_up"
CONF_DIRECT_WINDOW = "direct_window"
CONF_RELAY_MEMORY = "relay_memory"
CONF_LISTEN = "listen"
CONF_NO_READBACK = "no_readback"
CONF_NO_READBACK_REPEATS = "no_readback_repeats"
CONF_ON_DELIVERY = "on_delivery"
DeliveryReport = fastcon_ns.struct("DeliveryReport")
DeliveryReportConstRef = DeliveryReport.operator("ref").operator("const")
DeliveryTrigger = fastcon_ns.class_("DeliveryTrigger", automation.Trigger.template(DeliveryReportConstRef))
# Lamp reports (fastcon_report.cpp): on_lamp_report is called with what a lamp last said about itself next to what it was
# told; on_light_entity once per light entity after lamp_report(). Both pass a const reference.
CONF_ON_LAMP_REPORT = "on_lamp_report"
LampReport = fastcon_ns.struct("LampReport")
LampReportConstRef = LampReport.operator("ref").operator("const")
LampReportTrigger = fastcon_ns.class_("LampReportTrigger", automation.Trigger.template(LampReportConstRef))
CONF_ON_LIGHT_ENTITY = "on_light_entity"
LightEntityReport = fastcon_ns.struct("LightEntityReport")
LightEntityReportConstRef = LightEntityReport.operator("ref").operator("const")
LightEntityTrigger = fastcon_ns.class_("LightEntityTrigger", automation.Trigger.template(LightEntityReportConstRef))
# Readback (fastcon_readback.h, opt-in): this bridge asks the lamps of its light entities for their state. settle: how
# long after a command. poll_interval: how often a few lamps are asked in turn while idle (0s = only after commands).
CONF_READBACK = "readback"
CONF_SETTLE = "settle"
CONF_POLL_INTERVAL = "poll_interval"

# After a start, ask the lamps of the lights with state_from_replies for their state (fastcon_startup.cpp). The default is
# yes, except beside a Bluetooth proxy (esp32_ble_tracker), whose scan the listening would disturb.
CONF_ASK_AFTER_START = "ask_after_start"
CONF_NOT_HEARD = "not_heard"  # text sensor: the lamps whose state is not known since the start


def _ms(lo, hi):
    return cv.All(cv.positive_time_period_milliseconds,
                  cv.Range(min=cv.TimePeriod(milliseconds=lo), max=cv.TimePeriod(milliseconds=hi)))


def _validate_delivery(conf):
    if conf[CONF_FAST_PHASE].total_milliseconds > conf[CONF_GIVE_UP].total_milliseconds:
        raise cv.Invalid("delivery: fast_phase must not be longer than give_up")
    if conf[CONF_FAST_INTERVAL].total_milliseconds > conf[CONF_FAST_PHASE].total_milliseconds:
        raise cv.Invalid("delivery: fast_interval must not be longer than fast_phase")
    return conf


DELIVERY_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.Optional(CONF_ENABLED, default=True): cv.boolean,
            cv.Optional(CONF_FAST_INTERVAL, default="1s"): _ms(500, 10000),
            cv.Optional(CONF_FAST_MAX_GAP, default="10min"): _ms(500, 600000),
            cv.Optional(CONF_FAST_PHASE, default="32s"): _ms(1000, 600000),
            cv.Optional(CONF_SLOW_INTERVAL, default="60s"): _ms(1000, 600000),
            cv.Optional(CONF_GIVE_UP, default="3min"): _ms(1000, 3600000),
            cv.Optional(CONF_DIRECT_WINDOW, default="3s"): _ms(0, 600000),
            cv.Optional(CONF_RELAY_MEMORY, default="60min"): _ms(0, 86400000),
            cv.Optional(CONF_LISTEN, default="4s"): cv.All(
                cv.positive_time_period_seconds, cv.Range(min=cv.TimePeriod(seconds=1), max=cv.TimePeriod(seconds=10))
            ),
            cv.Optional(CONF_NO_READBACK, default=[]): cv.ensure_list(cv.int_range(min=1, max=255)),
            cv.Optional(CONF_NO_READBACK_REPEATS, default=3): cv.int_range(min=1, max=20),
        }
    ),
    _validate_delivery,
)

def _poll_interval(value):
    value = cv.positive_time_period_milliseconds(value)
    if value.total_milliseconds != 0 and not 20000 <= value.total_milliseconds <= 86400000:
        raise cv.Invalid("poll_interval must be 20s to 24h, or 0s: ask only after commands")
    return value


READBACK_SCHEMA = cv.Schema(
    {
        cv.Optional(CONF_SETTLE, default="5s"): _ms(4000, 60000),
        cv.Optional(CONF_POLL_INTERVAL, default="60s"): _poll_interval,
    }
)


def _readback(value):
    """`readback:` alone turns it on with the defaults."""
    return READBACK_SCHEMA({} if value is None else value)


LAMP_SCHEMA = cv.Schema(
    {
        cv.Required(CONF_LAMP_ID): cv.int_range(min=1, max=255),
        # Same limit as the firmware's stored names (fastcon_lamps.cpp STORED_NAME) and Home Assistant.
        cv.Required(CONF_NAME): cv.All(cv.string_strict, cv.Length(max=40)),
        cv.Optional(CONF_KIND, default="color"): cv.one_of(*LAMP_KINDS, lower=True),
        cv.Optional(CONF_TYPE_CODE, default=0): cv.int_range(min=0, max=0xFFFF),
    }
)


def _unique_lamp_ids(lamps):
    seen = set()
    for lamp in lamps:
        if lamp[CONF_LAMP_ID] in seen:
            raise cv.Invalid(f"Lamp ID {lamp[CONF_LAMP_ID]} is listed twice")
        seen.add(lamp[CONF_LAMP_ID])
    return lamps


def _lamp_slots(value):
    # lamp_slots.py imports light.py, which imports this file.
    from .lamp_slots import validate_lamp_slots

    return validate_lamp_slots(value)


def _supported_esphome(config):
    """First of all checks, so an ESPHome that is too old gets this message and not a Python error."""
    if not (hasattr(cv, "sensitive") and hasattr(esp32_ble, "register_gap_scan_event_handler")):
        raise cv.Invalid(f"fastcon needs a newer ESPHome than {ESPHOME_VERSION}; it is tested with 2026.10.1")
    return config


def _key_number(config):
    if CONF_MESH_KEY_KVNO in config and CONF_MESH_KEY not in config:
        raise cv.Invalid(
            f"{CONF_MESH_KEY_KVNO} is the number of {CONF_MESH_KEY}: leave it out too if you have no key yet",
            path=[CONF_MESH_KEY_KVNO],
        )
    return config


# Masks the key in config dumps. Without it _supported_esphome refuses the config.
_sensitive = getattr(cv, "sensitive", lambda validator: validator)

CONFIG_SCHEMA = cv.All(_supported_esphome, cv.Schema(
    {
        cv.Optional(CONF_ID, default="fastcon_controller"): cv.declare_id(
            FastconController
        ),
        # Left out: no key yet. The bridge sends nothing until it gets one while it runs (fastcon_set_key).
        cv.Optional(CONF_MESH_KEY): _sensitive(validate_hex_bytes),
        cv.Optional(
            CONF_ADV_INTERVAL_MIN, default=DEFAULT_ADV_INTERVAL_MIN
        ): cv.uint16_t,
        cv.Optional(
            CONF_ADV_INTERVAL_MAX, default=DEFAULT_ADV_INTERVAL_MAX
        ): cv.uint16_t,
        cv.Optional(CONF_ADV_DURATION, default=DEFAULT_ADV_DURATION): cv.uint16_t,
        cv.Optional(CONF_ADV_GAP, default=DEFAULT_ADV_GAP): cv.uint16_t,
        cv.Optional(
            CONF_MAX_QUEUE_SIZE, default=DEFAULT_MAX_QUEUE_SIZE
        ): cv.positive_int,
        cv.Optional(CONF_REPEATS, default=DEFAULT_REPEATS): cv.int_range(min=1, max=20),
        cv.Optional(CONF_GROUP_SELECTS, default=DEFAULT_GROUP_SELECTS): cv.int_range(min=1, max=5),
        cv.Optional(CONF_QUERY_RETRIES, default=DEFAULT_QUERY_RETRIES): cv.int_range(min=0, max=5),
        cv.Optional(CONF_QUERY_RETRY_INTERVAL, default=DEFAULT_QUERY_RETRY_INTERVAL): cv.All(
            cv.positive_time_period_milliseconds,
            cv.Range(min=cv.TimePeriod(milliseconds=500), max=cv.TimePeriod(milliseconds=5000)),
        ),
        cv.Optional(CONF_RADIO_PRIORITY, default=False): cv.boolean,
        cv.Optional(CONF_LISTEN_PRIORITY, default="0ms"): cv.All(
            cv.positive_time_period_milliseconds,
            cv.Range(max=cv.TimePeriod(milliseconds=2000)),
        ),
        cv.Optional(CONF_QUERY_LISTEN, default="0s"): cv.All(
            cv.positive_time_period_seconds,
            cv.Range(max=cv.TimePeriod(seconds=30)),
        ),
        cv.GenerateID(esp32_ble.CONF_BLE_ID): cv.use_id(esp32_ble.ESP32BLE),
        cv.Optional(CONF_PAIRING_STATUS): text_sensor.text_sensor_schema(
            icon="mdi:link-variant", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
        ),
        cv.Optional(CONF_LAMP_LIST): text_sensor.text_sensor_schema(
            icon="mdi:format-list-bulleted", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
        ),
        cv.Optional(CONF_STORE_LAMPS, default=False): cv.boolean,
        cv.Optional(CONF_ALLOW_PERSISTENT_COMMANDS, default=False): cv.boolean,
        cv.Optional(CONF_MESH_KEY_KVNO): cv.int_range(min=1, max=255),  # 1 if left out; only with mesh_key
        cv.Optional(CONF_KEY_RING): text_sensor.text_sensor_schema(
            icon="mdi:key-chain-variant", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
        ),
        cv.Optional(CONF_LAMPS, default=[]): cv.All(cv.ensure_list(LAMP_SCHEMA), _unique_lamp_ids),
        cv.Optional(CONF_LAMP_SLOTS): _lamp_slots,
        cv.Optional(CONF_PAIRING_WATCH, default=False): cv.boolean,
        cv.Optional(CONF_PAIRING_MODE): PAIRING_MODE_SCHEMA,
        cv.Optional(CONF_ECHO_WATCH, default=False): cv.boolean,
        cv.Optional(CONF_ON_PAIRING_SEEN): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(PairingSeenTrigger)}
        ),
        cv.Optional(CONF_ON_LINK_STATS): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(LinkStatsTrigger)}
        ),
        cv.Optional(CONF_ON_LAMP_INFO): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(LampInfoTrigger)}
        ),
        cv.Optional(CONF_ON_TIMERS): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(TimersTrigger)}
        ),
        cv.Optional(CONF_DELIVERY): DELIVERY_SCHEMA,
        cv.Optional(CONF_ON_DELIVERY): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(DeliveryTrigger)}
        ),
        cv.Optional(CONF_READBACK): _readback,
        cv.Optional(CONF_ASK_AFTER_START): cv.boolean,
        cv.Optional(CONF_NOT_HEARD): text_sensor.text_sensor_schema(
            icon="mdi:lightbulb-question", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
        ),
        cv.Optional(CONF_ON_LAMP_REPORT): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(LampReportTrigger)}
        ),
        cv.Optional(CONF_ON_LIGHT_ENTITY): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(LightEntityTrigger)}
        ),
        cv.Optional(CONF_ON_LAMP_STATE): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(LampStateTrigger)}
        ),
    }
).extend(cv.COMPONENT_SCHEMA), _key_number)


_LOGGER = logging.getLogger(__name__)


def _final_validate(config):
    full = fv.full_config.get()
    if "esp32_ble_tracker" in full:
        _LOGGER.warning(
            "fastcon: esp32_ble_tracker (bluetooth_proxy) is also scanning. FastCon pairing, status replies "
            "and pairing_watch use the same scanner and may be unreliable; light commands are not affected."
        )
    for other in ("esp32_ble_server", "esp32_ble_beacon"):
        if other in full:
            raise cv.Invalid(f"fastcon sends commands as BLE advertisements and cannot share them with {other}")
    if config.get(CONF_LAMP_SLOTS):
        from .lamp_slots import final_validate

        final_validate(config[CONF_LAMP_SLOTS])
    if CONF_NOT_HEARD in config and not _asks_after_start(config, full):
        raise cv.Invalid(
            f"{CONF_NOT_HEARD} needs {CONF_ASK_AFTER_START}: true and a light or lamp_slots with state_from_replies: true",
            path=[CONF_NOT_HEARD],
        )
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


def _asks_after_start(config, full):
    """Only for lights that show what the lamps answer. Without one, the generated code stays as it was."""
    lights = full.get("light", [])
    slots = config.get(CONF_LAMP_SLOTS) or {}
    if not slots.get("state_from_replies") and not any(
        light.get(CONF_PLATFORM) == "fastcon"
        and light.get("state_from_replies")
        and light.get("controller_id") == config[CONF_ID]
        for light in lights
    ):
        return False
    return config.get(CONF_ASK_AFTER_START, "esp32_ble_tracker" not in full)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)

    if CONF_MESH_KEY in config:
        mesh_key = int(str(config[CONF_MESH_KEY]), 16)
        key_bytes = [(mesh_key >> (i * 8)) & 0xFF for i in range(3, -1, -1)]
        cg.add(var.set_mesh_key(key_bytes))
        cg.add(var.set_mesh_key_kvno(config.get(CONF_MESH_KEY_KVNO, 1)))

    if config[CONF_ADV_INTERVAL_MAX] < config[CONF_ADV_INTERVAL_MIN]:
        raise cv.Invalid(
            f"adv_interval_max ({config[CONF_ADV_INTERVAL_MAX]}) must be >= "
            f"adv_interval_min ({config[CONF_ADV_INTERVAL_MIN]})"
        )

    cg.add(var.set_adv_interval_min(config[CONF_ADV_INTERVAL_MIN]))
    cg.add(var.set_adv_interval_max(config[CONF_ADV_INTERVAL_MAX]))
    cg.add(var.set_adv_duration(config[CONF_ADV_DURATION]))
    cg.add(var.set_adv_gap(config[CONF_ADV_GAP]))
    cg.add(var.set_max_queue_size(config[CONF_MAX_QUEUE_SIZE]))
    cg.add(var.set_repeats(config[CONF_REPEATS]))
    if config[CONF_GROUP_SELECTS] != DEFAULT_GROUP_SELECTS:
        cg.add(var.set_group_selects(config[CONF_GROUP_SELECTS]))
    cg.add(var.set_query_retries(config[CONF_QUERY_RETRIES]))
    cg.add(var.set_query_retry_interval(config[CONF_QUERY_RETRY_INTERVAL].total_milliseconds))
    # Only when set, so a configuration without them generates exactly the code it did before.
    if config[CONF_RADIO_PRIORITY]:
        cg.add(var.set_radio_priority(True))
    if config[CONF_LISTEN_PRIORITY].total_milliseconds > 0:
        cg.add(var.set_listen_priority_ms(config[CONF_LISTEN_PRIORITY].total_milliseconds))
    if config[CONF_QUERY_LISTEN].total_seconds > 0:
        cg.add(var.set_query_listen(config[CONF_QUERY_LISTEN].total_seconds))
    if config[CONF_ECHO_WATCH]:
        cg.add(var.set_echo_watch(True))
    delivery = config.get(CONF_DELIVERY)
    if delivery is not None and delivery[CONF_ENABLED]:
        cg.add(var.set_delivery(True))
        cg.add(var.set_delivery_timing(delivery[CONF_FAST_INTERVAL].total_milliseconds,
                                       delivery[CONF_FAST_PHASE].total_milliseconds,
                                       delivery[CONF_SLOW_INTERVAL].total_milliseconds,
                                       delivery[CONF_GIVE_UP].total_milliseconds,
                                       delivery[CONF_FAST_MAX_GAP].total_milliseconds))
        cg.add(var.set_delivery_direct_window(delivery[CONF_DIRECT_WINDOW].total_milliseconds))
        cg.add(var.set_delivery_relay_memory(delivery[CONF_RELAY_MEMORY].total_milliseconds))
        cg.add(var.set_delivery_listen(delivery[CONF_LISTEN].total_seconds))
        cg.add(var.set_delivery_no_readback_repeats(delivery[CONF_NO_READBACK_REPEATS]))
        for light in delivery[CONF_NO_READBACK]:
            cg.add(var.add_delivery_no_readback(light))
    for conf in config.get(CONF_ON_DELIVERY, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(DeliveryReportConstRef, "delivery")], conf)
    if (readback := config.get(CONF_READBACK)) is not None:
        cg.add(var.set_readback(readback[CONF_SETTLE].total_milliseconds,
                                readback[CONF_POLL_INTERVAL].total_milliseconds))
    if _asks_after_start(config, CORE.config):
        cg.add(var.set_ask_after_start(True))
        if CONF_OTA in CORE.config:
            from esphome.components import ota

            ota.request_ota_state_listeners()  # lamps that were silent all along are not asked during an update
        if CONF_NOT_HEARD in config:
            cg.add(var.set_not_heard_sensor(await text_sensor.new_text_sensor(config[CONF_NOT_HEARD])))
    for conf in config.get(CONF_ON_LAMP_REPORT, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(LampReportConstRef, "report")], conf)
    for conf in config.get(CONF_ON_LIGHT_ENTITY, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(LightEntityReportConstRef, "light")], conf)

    ble = await cg.get_variable(config[esp32_ble.CONF_BLE_ID])
    esp32_ble.register_gap_event_handler(ble, var)
    esp32_ble.register_gap_scan_event_handler(ble, var)

    if CONF_PAIRING_STATUS in config:
        sensor = await text_sensor.new_text_sensor(config[CONF_PAIRING_STATUS])
        cg.add(var.set_pairing_sensor(sensor))

    if CONF_LAMP_LIST in config:
        sensor = await text_sensor.new_text_sensor(config[CONF_LAMP_LIST])
        cg.add(var.set_lamp_list_sensor(sensor))
    if CONF_KEY_RING in config:
        sensor = await text_sensor.new_text_sensor(config[CONF_KEY_RING])
        cg.add(var.set_key_ring_sensor(sensor))
    cg.add(var.set_store_lamps(config[CONF_STORE_LAMPS]))
    cg.add(var.set_allow_persistent_commands(config[CONF_ALLOW_PERSISTENT_COMMANDS]))
    for lamp in config[CONF_LAMPS]:
        cg.add(var.add_default_lamp(lamp[CONF_LAMP_ID], LAMP_KINDS[lamp[CONF_KIND]], lamp[CONF_TYPE_CODE],
                                    lamp[CONF_NAME]))
    for conf in config.get(CONF_ON_LAMP_STATE, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(
            trigger,
            [(cg.int32, "light_id"), (cg.bool_, "on"), (cg.int32, "brightness"), (cg.int32, "red"),
             (cg.int32, "green"), (cg.int32, "blue"), (cg.int32, "warm"), (cg.int32, "cold"),
             (cg.int32, "source")],
            conf,
        )
    cg.add(var.set_pairing_watch(config[CONF_PAIRING_WATCH]))
    if CONF_PAIRING_MODE in config:
        await pairing_mode_to_code(var, config[CONF_PAIRING_MODE])
    for conf in config.get(CONF_ON_PAIRING_SEEN, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(
            trigger, [(cg.int32, "requests"), (cg.int32, "answers"), (cg.int32, "replies")], conf
        )
    for conf in config.get(CONF_ON_LINK_STATS, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(LinkStatsReportConstRef, "stats")], conf)
    for conf in config.get(CONF_ON_TIMERS, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(
            trigger,
            [(cg.int32, "light_id"), (cg.std_string, "result"), (cg.std_string, "timer_1"),
             (cg.std_string, "timer_2"), (cg.std_string, "timer_3")],
            conf,
        )
    for conf in config.get(CONF_ON_LAMP_INFO, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(
            trigger,
            [(cg.int32, "light_id"), (cg.int32, "type"), (cg.std_string, "version"), (cg.std_string, "caps"),
             (cg.int32, "group")],
            conf,
        )
    if config.get(CONF_LAMP_SLOTS):
        from .lamp_slots import slots_to_code

        await slots_to_code(var, config[CONF_LAMP_SLOTS], config[CONF_ID])
