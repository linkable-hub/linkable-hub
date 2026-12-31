# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# License: LICENSE (GPL-3.0-or-later).
# Provenance: CREDITS.md.
"""`lamp_slots:` of the fastcon component: prepared lights for lamps added while the bridge runs (no new firmware).

fastcon_lamp_slots.h describes the runtime side. ESPHome's lists of lights and sub-devices are fixed when the firmware is
built (since 2026.12 nothing can be registered while it runs). So here every slot gets an ordinary light and an ordinary
sub-device, the lights hidden (internal); FastconLampSlots::begin() then gives them to the lamps in the saved list.
"""
import copy
import pathlib

import esphome.codegen as cg
import esphome.config_validation as cv
import esphome.final_validate as fv
import esphome.core.config as core_config
from esphome import automation
from esphome.components import light, text_sensor
from esphome.const import (
    CONF_COUNT,
    CONF_DEFAULT_TRANSITION_LENGTH,
    CONF_DEVICE_ID,
    CONF_DEVICES,
    CONF_EFFECTS,
    CONF_ESPHOME,
    CONF_FLASH_TRANSITION_LENGTH,
    CONF_GAMMA_CORRECT,
    CONF_ID,
    CONF_INITIAL_STATE,
    CONF_INTERNAL,
    CONF_LIGHT,
    CONF_NAME,
    CONF_OTA,
    CONF_OUTPUT_ID,
    CONF_PLATFORM,
    CONF_RESTORE_MODE,
    CONF_STATUS,
    CONF_TRIGGER_ID,
    ENTITY_CATEGORY_DIAGNOSTIC,
)
from esphome.const import __version__ as ESPHOME_VERSION
from esphome.core import CORE
from esphome.coroutine import CoroPriority, coroutine_with_priority

from .light import (
    CONF_CONTROLLER_ID,
    CONF_LAMP_EFFECTS,
    CONF_LIGHT_IDS,
    CONF_LIGHT_TYPE,
    CONF_STATE_FROM_REPLIES,
    CONF_STATE_REPLY_HOLD,
    FastconLight,
    _add_lamp_effects,
    _supports_cwww,
    fastcon_ns,
)

# As FastconLampSlots::MAX_LAMPS: the saved list has room for this many, whatever `count` is.
MAX_SLOTS = 32
# As enum LampKind in fastcon_lamp_slots.h.
SLOT_TYPES = {"rgbcw": 0, "rgbw": 1, "rgb": 2, "cct": 3, "dimmable": 4}

CONF_LIGHTS = "lights"  # made by _expand: one light config per slot, so that each gets its own IDs
CONF_DEVICE = "device"
CONF_ON_SLOT = "on_slot"
CONF_RESTORE_STATE = "restore_state"
CONF_RELATION = "relation"

# The oldest ESPHome lamp slots were built with. Newer ones: _needs_from_esphome.
MIN_ESPHOME = (2026, 10)

LampSlotReport = fastcon_ns.struct("LampSlotReport")
LampSlotTrigger = fastcon_ns.class_("LampSlotTrigger", automation.Trigger.template(LampSlotReport))
FastconLampSlots = fastcon_ns.class_("FastconLampSlots", cg.Component)
SlotLightState = fastcon_ns.class_("SlotLightState", light.LightState)

# What every slot's light gets. The transition and gamma are the ones the examples use for a FastCon light, not ESPHome's.
_LIGHT_OPTIONS = (
    CONF_DEFAULT_TRANSITION_LENGTH,
    CONF_FLASH_TRANSITION_LENGTH,
    CONF_GAMMA_CORRECT,
    CONF_RESTORE_MODE,
    CONF_RESTORE_STATE,
    CONF_INITIAL_STATE,
    CONF_EFFECTS,
    CONF_LAMP_EFFECTS,
)

_SLOT_LIGHT_SCHEMA = light.BRIGHTNESS_ONLY_LIGHT_SCHEMA.extend(
    {
        cv.GenerateID(CONF_OUTPUT_ID): cv.declare_id(FastconLight),
        cv.GenerateID(): cv.declare_id(SlotLightState),
        cv.GenerateID(CONF_DEVICE): cv.declare_id(core_config.Device),
    }
).extend(cv.COMPONENT_SCHEMA)

_OPTIONS_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(FastconLampSlots),
        cv.Required(CONF_COUNT): cv.int_range(min=0, max=MAX_SLOTS),
        cv.Optional(CONF_STATUS): text_sensor.text_sensor_schema(
            icon="mdi:lightbulb-group", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
        ),
        # Once per lamp of the list after report().
        cv.Optional(CONF_ON_SLOT): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(LampSlotTrigger)}
        ),
        cv.Optional(CONF_STATE_FROM_REPLIES, default=False): cv.boolean,
        cv.Optional(CONF_STATE_REPLY_HOLD, default="3s"): cv.All(
            cv.positive_time_period_milliseconds, cv.Range(max=cv.TimePeriod(seconds=60))
        ),
    }
).extend(cv.COMPONENT_SCHEMA)


def _needs_from_esphome():
    """What begin() uses of ESPHome beyond its documented interface, and None or the first one that is missing."""
    root = pathlib.Path(cv.__file__).parent
    for path, code in (
        ("core/entity_base.h", "void configure_entity_(const char *name, uint32_t "),
        ("core/device.h", "void set_device_id(uint32_t "),
        ("core/device.h", "void set_name(const char *"),
        ("components/light/light_state.h", "void stop_effect_()"),
        ("components/light/light_state.h", "void set_immediately_(const LightColorValues &"),
    ):
        try:
            if code not in (root / path).read_text(encoding="utf-8"):
                return code
        except OSError:
            return path
    return None if hasattr(core_config, "Device") and hasattr(light, "register_light") else "Device, register_light"


def _check_esphome():
    """An ESPHome that can't build lamp slots gives this message, not a compiler error."""
    if tuple(int(n) for n in ESPHOME_VERSION.split(".")[:2]) < MIN_ESPHOME:
        raise cv.Invalid(
            f"lamp_slots needs ESPHome {MIN_ESPHOME[0]}.{MIN_ESPHOME[1]} or newer, this is {ESPHOME_VERSION}. Update "
            "ESPHome, or remove lamp_slots; the rest of fastcon works without it"
        )
    if missing := _needs_from_esphome():
        raise cv.Invalid(
            f"lamp_slots does not work with ESPHome {ESPHOME_VERSION} yet: it has changed something lamp_slots needs "
            f"({missing.strip()}). Use an older ESPHome or a newer version of this component, or remove lamp_slots; "
            "the rest of fastcon works without it"
        )


def validate_lamp_slots(value):
    """`lamp_slots: 20`, or a block with `count:` and the options of the lights. None = 0 slots, the default."""
    if not isinstance(value, dict):
        value = {CONF_COUNT: cv.int_range(min=0, max=MAX_SLOTS)(value)}
    if value.get(CONF_COUNT) == 0:
        return None  # nothing of it is built
    _check_esphome()
    if CONF_LIGHTS in value:  # validated before: ESPHome may do it twice
        return value
    options = {CONF_DEFAULT_TRANSITION_LENGTH: "0s", CONF_GAMMA_CORRECT: 1.0}
    options.update({k: v for k, v in value.items() if k in _LIGHT_OPTIONS})
    if CONF_RESTORE_MODE not in options and CONF_RESTORE_STATE not in options:
        # Every change of the list restarts the bridge: without this all lights would then read "off".
        options[CONF_RESTORE_MODE] = "RESTORE_DEFAULT_OFF"
    options = _add_lamp_effects(options)
    options.pop(CONF_LAMP_EFFECTS, None)
    config = _OPTIONS_SCHEMA({k: v for k, v in value.items() if k not in _LIGHT_OPTIONS})
    # internal: a slot without a lamp is not shown, and ESPHome's check for lights with the same name skips them.
    config[CONF_LIGHTS] = [
        _SLOT_LIGHT_SCHEMA({**copy.deepcopy(options), CONF_NAME: "Light", CONF_INTERNAL: True})
        for _ in range(config[CONF_COUNT])
    ]
    return config


def final_validate(config):
    full = fv.full_config.get()
    if "mqtt" in full:
        raise cv.Invalid(
            "lamp_slots does not work with mqtt: its topics have only the light's name, and all slot lights are "
            'called "Light". Use the Home Assistant API'
        )
    # One sub-device per slot, next to the user's own in `esphome: devices:`. ESPHome makes them from there.
    devices = full[CONF_ESPHOME].setdefault(CONF_DEVICES, [])
    known = [device[CONF_ID] for device in devices]
    for number, conf in enumerate(config[CONF_LIGHTS], 1):
        if conf[CONF_DEVICE] in known:  # validated before
            continue
        device = {CONF_ID: conf[CONF_DEVICE], CONF_NAME: f"Lamp slot {number}"}
        if relations := getattr(core_config, "DEVICE_RELATIONS", None):  # since 2026.12
            device[CONF_RELATION] = cv.enum(relations, lower=True)("via")
        devices.append(device)


async def slots_to_code(controller, config, controller_id):
    cg.add_define("USE_FASTCON_LAMP_SLOTS")
    slots = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(slots, config)
    cg.add(slots.set_controller(controller))
    if config[CONF_STATE_FROM_REPLIES]:
        cg.add(slots.set_state_from_replies(config[CONF_STATE_REPLY_HOLD].total_milliseconds))
    if CONF_STATUS in config:
        cg.add(slots.set_status_sensor(await text_sensor.new_text_sensor(config[CONF_STATUS])))
    for conf in config.get(CONF_ON_SLOT, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], slots)
        await automation.build_automation(trigger, [(LampSlotReport, "slot")], conf)
    if CONF_OTA in CORE.config:
        from esphome.components import ota

        ota.request_ota_state_listeners()  # no restart during an update
    for conf in config[CONF_LIGHTS]:
        output = cg.new_Pvariable(conf[CONF_OUTPUT_ID])
        await cg.register_component(output, {})
        await light.register_light(output, {**conf, CONF_DEVICE_ID: conf[CONF_DEVICE]})
        state = await cg.get_variable(conf[CONF_ID])
        cg.add(slots.add_slot(output, state, await cg.get_variable(conf[CONF_DEVICE])))
    CORE.add_job(_begin, slots, controller_id)


@coroutine_with_priority(CoroPriority.FINAL)
async def _begin(slots, controller_id):
    """After the code of every light in the YAML: begin() must know their light IDs, and ESPHome's own set-up of the slot
    lights must not come after it."""
    for conf in CORE.config.get(CONF_LIGHT, []):
        if conf.get(CONF_PLATFORM) != "fastcon" or conf[CONF_CONTROLLER_ID] != controller_id:
            continue
        slot_type = SLOT_TYPES[conf[CONF_LIGHT_TYPE]]
        if _supports_cwww(conf) != (conf[CONF_LIGHT_TYPE] == "rgbcw"):
            slot_type = 0xFF  # color modes no slot light has
        for light_id in conf.get(CONF_LIGHT_IDS, []):
            cg.add(slots.add_group_lamp(light_id, slot_type))
    cg.add(slots.begin())
