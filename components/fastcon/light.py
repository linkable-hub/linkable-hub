# SPDX-License-Identifier: GPL-3.0-or-later AND MIT
# Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
# Copyright (c) 2025 brett-todd (esphome-fastcon fork, MIT)
# Copyright (c) 2025 scross01 (esphome-fastcon fork, MIT)
# Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
# Copyright (c) 2026 MajorMaxdom
# Copyright (c) 2026 Chris Valentino
# MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
"""Light platform for Fastcon BLE lights."""

import esphome.codegen as cg
import esphome.config_validation as cv
import esphome.final_validate as fv
from esphome.components import light
from esphome.components.light.effects import register_monochromatic_effect
from esphome.const import CONF_COLOR_INTERLOCK, CONF_EFFECTS, CONF_ID, CONF_LIGHT, CONF_LIGHT_ID, CONF_NAME, CONF_OUTPUT_ID, CONF_PLATFORM, CONF_SPEED
from .fastcon_controller import CONF_DELIVERY, CONF_ENABLED, CONF_TYPE_CODE, FastconController

# New config key to toggle RGBCW capability per-entity
CONF_SUPPORTS_CWWW = "supports_cwww"
# Lamp type from the brMesh app: rgbcw, rgbw, rgb (color lamps), cct (cold/warm white) or dimmable.
CONF_LIGHT_TYPE = "light_type"
# Opt-in, needs `delivery:` on the fastcon block: the lamp is asked whether it shows a change of this light, and gets it
# again if not. A group light always is.
CONF_CONFIRM = "confirm"
LIGHT_TYPES = {"rgbcw": 0, "rgbw": 0, "rgb": 0, "cct": 1, "dimmable": 2}

# Opt-in: a lamp's checksummed status reply updates the entity's state in Home Assistant (nothing is sent back).
# Replies are ignored for state_reply_hold after this bridge commanded the lamp. The reply layout is verified on RGBW and
# RGBCW lamps only, so the option is refused for every other light_type (rgb, cct, dimmable).
CONF_STATE_FROM_REPLIES = "state_from_replies"
CONF_STATE_REPLY_HOLD = "state_reply_hold"
STATE_REPLY_LIGHT_TYPES = ("rgbw", "rgbcw")

# RGBW lamps (type 43169, tested) ignore a command that sets color and white at once, so their entity has separate color
# and white modes. Other light types are untested and keep one mode with both.
INTERLOCKED_LIGHT_TYPES = ("rgbw",)
COLOR_INTERLOCK_REMOVED = (
    "color_interlock is no longer an option: light_type decides it. An rgbw lamp shows either color or white, the other "
    "types are as with color_interlock: false. Remove this line"
)

# A group light: one entity for several lamps, sent as one command (docs/protocols/fastcon.md "Group lights").
CONF_LIGHT_IDS = "light_ids"
# The number of the group the BRMesh app stored in these lamps. 0 means none, and 253-255 are reserved (the same limit
# as for the set_group command).
CONF_STORED_GROUP = "stored_group"
# One group command names its lamps in a bitmap of 104 IDs, starting at the lowest.
GROUP_SPAN = 104
# The group command carries the lamps' device type. Only this one is confirmed on hardware; the other light types need
# type_code (the app's number), else the lamps get one command each.
GROUP_TYPE_CODES = {"rgbw": 43169}


def _check_state_from_replies(config):
    if config.get(CONF_STATE_FROM_REPLIES) and config[CONF_LIGHT_TYPE] not in STATE_REPLY_LIGHT_TYPES:
        raise cv.Invalid(
            f"{CONF_STATE_FROM_REPLIES} is only supported for light_type rgbw and rgbcw (the reply layouts verified "
            f"on hardware); the status reply of a '{config[CONF_LIGHT_TYPE]}' lamp is not decoded"
        )
    if config.get(CONF_STATE_FROM_REPLIES) and _supports_cwww(config) != (config[CONF_LIGHT_TYPE] == "rgbcw"):
        raise cv.Invalid(
            f"{CONF_STATE_FROM_REPLIES} needs the light_type to say which channels the lamp has: use rgbcw for lamps with "
            f"warm and cold white, rgbw for the others, and remove {CONF_SUPPORTS_CWWW}"
        )
    return config

# Two linked bridges (docs/BRIDGE_LINK.md): who sends this light's commands. fastcon_route.h.
CONF_SEND_FROM = "send_from"
SEND_FROM_THIS = "this"
SEND_FROM = {SEND_FROM_THIS: "THIS", "other": "OTHER"}


def _check_send_from(config):
    if config[CONF_SEND_FROM] != SEND_FROM_THIS and config[CONF_LIGHT_TYPE] == "dimmable":
        raise cv.Invalid(f"{CONF_SEND_FROM} is not supported for light_type dimmable")
    return config


DEPENDENCIES = ["fastcon"]
AUTO_LOAD = ["light"]

CONF_CONTROLLER_ID = "controller_id"

fastcon_ns = cg.esphome_ns.namespace("fastcon")
FastconLight = fastcon_ns.class_("FastconLight", light.LightOutput, cg.Component)
FastconGroupLight = fastcon_ns.class_("FastconGroupLight", FastconLight)
FastconLampEffect = fastcon_ns.class_("FastconLampEffect", light.types.LightEffect)

# Effects the lamp runs itself: an entry `fastcon:` in `effects:`, or all of them with `lamp_effects: true`.
CONF_LAMP_EFFECTS = "lamp_effects"
CONF_PRESET = "preset"
EFFECT_KEY = "fastcon"
EFFECT_LIGHT_TYPES = ("rgbw", "rgbcw", "rgb")
# Names of cmd::preset_steps() (fastcon_commands.cpp) and how the light's effect list shows them.
LAMP_EFFECTS = {
    "full_color": "Rainbow",
    "jump_full_color": "Rainbow jump",
    "pr_color": "Purple and red fade",
    "gb_color": "Green and blue fade",
    "yr_color": "Yellow and red fade",
    "rg_color": "Red and green fade",
    "bw_color": "Blue and white fade",
    "gw_color": "Green and white fade",
    "rw_color": "Red and white fade",
    "rgb_jump": "Red, green and blue jump",
    "yg_jump": "Yellow and green jump",
    "pg_jump": "Purple and green jump",
    "pb_jump": "Purple and blue jump",
    "yp_jump": "Yellow and purple jump",
    "rg_jump": "Red and green jump",
    "rb_jump": "Red and blue jump",
    "gb_jump": "Green and blue jump",
    "r_jump": "Red flash",
    "g_jump": "Green flash",
    "b_jump": "Blue flash",
    "rgb_white_jump": "White flash",
}


DEFAULT_EFFECT_NAME = "Lamp effect"


def _preset_name(config):
    if config[CONF_NAME] == DEFAULT_EFFECT_NAME:
        return {**config, CONF_NAME: LAMP_EFFECTS[config[CONF_PRESET]]}
    return config


@register_monochromatic_effect(
    EFFECT_KEY,
    FastconLampEffect,
    DEFAULT_EFFECT_NAME,
    {
        cv.Required(CONF_PRESET): cv.one_of(*LAMP_EFFECTS, lower=True),
        cv.Optional(CONF_SPEED, default=60): cv.int_range(min=1, max=101),
    },
    _preset_name,
)
async def lamp_effect_to_code(config, effect_id):
    return cg.new_Pvariable(effect_id, config[CONF_NAME], config[CONF_PRESET], config[CONF_SPEED])


def _add_lamp_effects(config):
    """lamp_effects: true lists every lamp effect that `effects:` doesn't have yet."""
    if not isinstance(config, dict) or not cv.boolean(config.get(CONF_LAMP_EFFECTS, False)):
        return config
    effects = list(config.get(CONF_EFFECTS) or [])
    own = [e[EFFECT_KEY] or {} for e in effects if isinstance(e, dict) and EFFECT_KEY in e]
    listed = {e.get(CONF_PRESET) for e in own}
    effects += [
        {EFFECT_KEY: {CONF_PRESET: p, CONF_NAME: n}}
        for p, n in LAMP_EFFECTS.items()
        if p not in listed
    ]
    return {**config, CONF_EFFECTS: effects}


def _check_lamp_effects(config):
    if config[CONF_LIGHT_TYPE] not in EFFECT_LIGHT_TYPES and any(EFFECT_KEY in e for e in config.get(CONF_EFFECTS, [])):
        raise cv.Invalid(f"Lamp effects need a color lamp, not light_type {config[CONF_LIGHT_TYPE]}")
    return config



def _group_ids(value):
    ids = cv.ensure_list(cv.int_range(min=1, max=255))(value)
    if len(ids) < 2:
        raise cv.Invalid(f"{CONF_LIGHT_IDS} needs at least 2 lamps; for one lamp use {CONF_LIGHT_ID}")
    twice = sorted({i for i in ids if ids.count(i) > 1})
    if twice:
        raise cv.Invalid(f"{CONF_LIGHT_IDS} lists lamp {', '.join(map(str, twice))} more than once")
    if max(ids) - min(ids) >= GROUP_SPAN:
        raise cv.Invalid(
            f"{CONF_LIGHT_IDS}: lamps {min(ids)} and {max(ids)} are too far apart. One group command reaches IDs up to "
            f"{GROUP_SPAN - 1} above the lowest. Make two groups"
        )
    return sorted(ids)


BASE_SCHEMA = light.BRIGHTNESS_ONLY_LIGHT_SCHEMA.extend(
    {
        cv.Optional(CONF_CONTROLLER_ID, default="fastcon_controller"): cv.use_id(FastconController),
        cv.Optional(CONF_SUPPORTS_CWWW): cv.boolean,
        cv.Optional(CONF_LIGHT_TYPE, default="rgbw"): cv.one_of(*LIGHT_TYPES, lower=True),
        cv.Optional(CONF_COLOR_INTERLOCK): cv.invalid(COLOR_INTERLOCK_REMOVED),
    }
).extend(cv.COMPONENT_SCHEMA)

LAMP_LIGHT_SCHEMA = cv.All(
    BASE_SCHEMA.extend(
        {
            cv.GenerateID(CONF_OUTPUT_ID): cv.declare_id(FastconLight),
            cv.Required(CONF_LIGHT_ID): cv.int_range(min=1, max=255),
            cv.Optional(CONF_TYPE_CODE): cv.invalid(
                f"{CONF_TYPE_CODE} is for a light with {CONF_LIGHT_IDS}; a single lamp does not need it"
            ),
            cv.Optional(CONF_STORED_GROUP): cv.invalid(f"{CONF_STORED_GROUP} is for a light with {CONF_LIGHT_IDS}"),
            cv.Optional(CONF_CONFIRM, default=False): cv.boolean,
            cv.Optional(CONF_LAMP_EFFECTS, default=False): cv.boolean,
            cv.Optional(CONF_SEND_FROM, default=SEND_FROM_THIS): cv.one_of(*SEND_FROM, lower=True),
            cv.Optional(CONF_STATE_FROM_REPLIES, default=False): cv.boolean,
            cv.Optional(CONF_STATE_REPLY_HOLD, default="3s"): cv.All(
                cv.positive_time_period_milliseconds,
                cv.Range(max=cv.TimePeriod(seconds=60)),
            ),
        }
    ),
    _check_state_from_replies,
    _check_lamp_effects,
    _check_send_from,
)

_ONLY_ONE_LAMP = cv.invalid(
    f"not on a light with {CONF_LIGHT_IDS}: set it on the lamps' own entities, the group light follows them"
)
_NO_LAMP_EFFECTS = f"the lamps' own effects are not supported on a light with {CONF_LIGHT_IDS}; ESPHome's other effects are"

GROUP_LIGHT_SCHEMA = BASE_SCHEMA.extend(
    {
        cv.GenerateID(CONF_OUTPUT_ID): cv.declare_id(FastconGroupLight),
        cv.Required(CONF_LIGHT_IDS): _group_ids,
        cv.Optional(CONF_TYPE_CODE): cv.int_range(min=1, max=0xFFFF),
        cv.Optional(CONF_STORED_GROUP): cv.int_range(min=1, max=252),
        cv.Optional(CONF_STATE_FROM_REPLIES): _ONLY_ONE_LAMP,
        cv.Optional(CONF_STATE_REPLY_HOLD): _ONLY_ONE_LAMP,
        cv.Optional(CONF_SEND_FROM): _ONLY_ONE_LAMP,
        cv.Optional(CONF_CONFIRM): cv.invalid(
            f"not on a light with {CONF_LIGHT_IDS}: with delivery: on the fastcon block its commands are always confirmed"
        ),
        cv.Optional(CONF_LAMP_EFFECTS): cv.invalid(_NO_LAMP_EFFECTS),
    }
)


def CONFIG_SCHEMA(config):
    if isinstance(config, dict) and CONF_LIGHT_IDS in config:
        if CONF_LIGHT_ID in config:
            raise cv.Invalid(f"Use either {CONF_LIGHT_ID} (one lamp) or {CONF_LIGHT_IDS} (a group), not both")
        config = GROUP_LIGHT_SCHEMA(config)
        if any(EFFECT_KEY in e for e in config.get(CONF_EFFECTS, [])):
            raise cv.Invalid(_NO_LAMP_EFFECTS)
        return config
    return LAMP_LIGHT_SCHEMA(_add_lamp_effects(config))


def _supports_cwww(config):
    # supports_cwww (older configs) wins over the type default; rgbcw lamps have CW/WW LEDs.
    return config.get(CONF_SUPPORTS_CWWW, config[CONF_LIGHT_TYPE] == "rgbcw")


def _check_stored_group(config):
    # The command reaches every lamp with that number, and a lamp stores one number.
    number = config.get(CONF_STORED_GROUP)
    for other in fv.full_config.get().get(CONF_LIGHT, []) if number is not None else []:
        if (
            other.get(CONF_PLATFORM) != "fastcon"
            or other[CONF_CONTROLLER_ID] != config[CONF_CONTROLLER_ID]
            or CONF_STORED_GROUP not in other
        ):
            continue
        if other[CONF_STORED_GROUP] == number and other[CONF_LIGHT_IDS] != config[CONF_LIGHT_IDS]:
            raise cv.Invalid(f"Two group lights use {CONF_STORED_GROUP} {number} with different {CONF_LIGHT_IDS}")
        shared = set(other[CONF_LIGHT_IDS]) & set(config[CONF_LIGHT_IDS])
        if other[CONF_STORED_GROUP] != number and shared:
            raise cv.Invalid(
                f"Lamp {min(shared)} is in {CONF_STORED_GROUP} {number} and {other[CONF_STORED_GROUP]}. A lamp stores "
                "only one group"
            )


def _check_link(config):
    if config.get(CONF_SEND_FROM, SEND_FROM_THIS) == SEND_FROM_THIS:
        return
    link = fv.full_config.get().get("bridge_link")
    links = link if isinstance(link, list) else [link] if link else []
    if not any(one.get("role") == "primary" for one in links):
        raise cv.Invalid(
            f"{CONF_SEND_FROM}: {config[CONF_SEND_FROM]} needs a second bridge: bridge_link with role primary in this "
            "configuration. See docs/BRIDGE_LINK.md",
            path=[CONF_SEND_FROM],
        )
def _check_confirm(config):
    if not config.get(CONF_CONFIRM):
        return
    hub = fv.full_config.get().get("fastcon") or {}
    for conf in hub if isinstance(hub, list) else [hub]:
        delivery = conf.get(CONF_DELIVERY)
        if conf.get(CONF_ID) == config[CONF_CONTROLLER_ID] and delivery is not None and delivery[CONF_ENABLED]:
            return
    raise cv.Invalid(f"{CONF_CONFIRM} needs {CONF_DELIVERY}: on the fastcon block")


def _final_validate(config):
    _check_link(config)
    _check_stored_group(config)
    _check_confirm(config)
    # A group light and every other light with one of its lamps take over each other's state, so they must have the same
    # color modes.
    for other in fv.full_config.get().get(CONF_LIGHT, []) if CONF_LIGHT_IDS in config else []:
        if (
            other.get(CONF_PLATFORM) != "fastcon"
            or other[CONF_CONTROLLER_ID] != config[CONF_CONTROLLER_ID]
            or (other[CONF_LIGHT_TYPE], _supports_cwww(other)) == (config[CONF_LIGHT_TYPE], _supports_cwww(config))
        ):
            continue
        types = f"{CONF_LIGHT_TYPE} or {CONF_SUPPORTS_CWWW} ({other[CONF_LIGHT_TYPE]}, here {config[CONF_LIGHT_TYPE]})"
        if other.get(CONF_LIGHT_ID) in config[CONF_LIGHT_IDS]:
            raise cv.Invalid(
                f"Lamp {other[CONF_LIGHT_ID]} has its own light with another {types}. All lamps of a group must be of "
                "one type"
            )
        shared = set(other.get(CONF_LIGHT_IDS, [])) & set(config[CONF_LIGHT_IDS])
        if shared:
            raise cv.Invalid(f"Lamp {min(shared)} is also in a group light with another {types}. A lamp has one type")
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


async def to_code(config):
    group = CONF_LIGHT_IDS in config
    if group:
        var = cg.new_Pvariable(config[CONF_OUTPUT_ID])
    else:
        var = cg.new_Pvariable(config[CONF_OUTPUT_ID], config[CONF_LIGHT_ID])

    await cg.register_component(var, config)
    await light.register_light(var, config)

    controller = await cg.get_variable(config[CONF_CONTROLLER_ID])
    cg.add(var.set_controller(controller))

    light_type = config[CONF_LIGHT_TYPE]
    cg.add(var.set_kind(LIGHT_TYPES[light_type]))
    supports_cwww = _supports_cwww(config)
    if supports_cwww:
        cg.add(var.set_supports_cwww(True))
    if light_type in INTERLOCKED_LIGHT_TYPES and not supports_cwww:
        cg.add(var.set_color_interlock(True))
    if group:
        cg.add(var.set_light_ids(config[CONF_LIGHT_IDS]))
        type_code = config.get(CONF_TYPE_CODE, 0 if supports_cwww else GROUP_TYPE_CODES.get(light_type, 0))
        cg.add(var.set_type_code(type_code))
        if CONF_STORED_GROUP in config:
            cg.add(var.set_stored_group(config[CONF_STORED_GROUP]))
        return
    if config[CONF_SEND_FROM] != SEND_FROM_THIS:
        cg.add(var.set_send_from(cg.RawExpression(f"fastcon::SendFrom::{SEND_FROM[config[CONF_SEND_FROM]]}")))
    if config[CONF_CONFIRM]:
        cg.add(var.set_confirm(True))
    if config[CONF_STATE_FROM_REPLIES]:
        cg.add(var.set_state_from_replies(True))
        cg.add(var.set_state_reply_hold(config[CONF_STATE_REPLY_HOLD].total_milliseconds))
