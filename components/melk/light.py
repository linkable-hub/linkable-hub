# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""MELK lamp as an ESPHome RGB light, with the lamp's scenes and symphony effects as light effects.

    melk:
      id: melk_controller
    light:
      - platform: melk
        melk_id: melk_controller
        mac_address: BE:28:4A:00:00:00
        name: "Pole lamp"

State is assumed (the lamp cannot be read back). Defaults: restore_mode RESTORE_DEFAULT_OFF,
default_transition_length 0s (every transition step would be a BLE write) and gamma_correct 1.0
(the component bypasses ESPHome's gamma LUT and sends raw values).

Color is sent unscaled and dimming is the lamp's own brightness frame (hardware-verified 2026-12-20). With an effect
running, a brightness-only change sends just the brightness frame; a color change ends the effect.
The boot restore never commands the lamp unless send_on_boot: true.
"""
import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import light
from esphome.components.light.effects import EFFECTS_REGISTRY, register_effect
from esphome.const import (
    CONF_DEFAULT_TRANSITION_LENGTH,
    CONF_EFFECTS,
    CONF_GAMMA_CORRECT,
    CONF_MAC_ADDRESS,
    CONF_NAME,
    CONF_OUTPUT_ID,
)

from . import MelkController, melk_ns

DEPENDENCIES = ["melk"]

CONF_MELK_ID = "melk_id"
CONF_SCENE_EFFECTS = "scene_effects"
CONF_SYMPHONY_EFFECTS = "symphony_effects"
CONF_SEND_ON_BOOT = "send_on_boot"
CONF_KIND = "kind"
CONF_NUMBER = "number"

MelkLight = melk_ns.class_("MelkLight", light.LightOutput)
MelkEffect = melk_ns.class_("MelkEffect", cg.esphome_ns.namespace("light").class_("LightEffect"))

# Scene numbers 1..28 (docs/protocols/melk.md).
SCENES = [
    "Sunrise", "Sunset", "Birthday", "Candlelight", "Fireworks", "Party", "Datiny",
    "Starry sky", "Romantic", "Disco", "Rainbow", "Movie", "Christmas", "Flowing",
    "Sleeping", "Ocean", "Forest", "Reading", "Working", "Dazzle", "Gentle",
    "Wedding", "Snow", "Fire", "Lightning", "Valentine's Day", "Hallowmas", "Warning",
]  # fmt: skip
MAX_SYMPHONY = 212


@register_effect(
    "melk_effect",
    MelkEffect,
    "MELK effect",
    {
        cv.Required(CONF_MELK_ID): cv.use_id(MelkController),
        cv.Required(CONF_MAC_ADDRESS): cv.string,
        cv.Required(CONF_KIND): cv.one_of("scene", "symphony"),
        cv.Required(CONF_NUMBER): cv.int_range(1, MAX_SYMPHONY),
    },
)
async def melk_effect_to_code(config, effect_id):
    var = cg.new_Pvariable(effect_id, config[CONF_NAME])
    ctrl = await cg.get_variable(config[CONF_MELK_ID])
    cg.add(var.set_controller(ctrl))
    cg.add(var.set_mac(config[CONF_MAC_ADDRESS]))
    if config[CONF_KIND] == "scene":
        cg.add(var.set_scene(config[CONF_NUMBER]))
    else:
        cg.add(var.set_symphony(config[CONF_NUMBER]))
    return var


def _add_builtin_effects(config):
    """Append the lamp's scenes and the chosen symphony numbers to the light's own effects."""
    mac = str(config[CONF_MAC_ADDRESS])
    raw = []
    if config[CONF_SCENE_EFFECTS]:
        for i, name in enumerate(SCENES, start=1):
            raw.append((f"Scene: {name}", "scene", i))
    for n in config[CONF_SYMPHONY_EFFECTS]:
        raw.append((f"Symphony {n}", "symphony", n))
    existing = {next(iter(e.values()))[CONF_NAME] for e in config.get(CONF_EFFECTS, [])}
    entries = []
    for name, kind, number in raw:
        if name in existing:
            raise cv.Invalid(f"Effect name '{name}' is already used by another effect")
        entries.append(
            {
                "melk_effect": {
                    CONF_NAME: name,
                    CONF_MELK_ID: config[CONF_MELK_ID],
                    CONF_MAC_ADDRESS: mac,
                    CONF_KIND: kind,
                    CONF_NUMBER: number,
                }
            }
        )
    if entries:
        config[CONF_EFFECTS] = list(config.get(CONF_EFFECTS, [])) + (
            cv.validate_registry("effect", EFFECTS_REGISTRY)(entries)
        )
    return config


def _unique(values):
    if len(set(values)) != len(values):
        raise cv.Invalid("symphony_effects must not contain duplicate numbers")
    return values


CONFIG_SCHEMA = cv.All(
    light.light_schema(
        MelkLight, light.LightType.RGB, default_restore_mode="RESTORE_DEFAULT_OFF"
    ).extend(
        {
            cv.Required(CONF_MELK_ID): cv.use_id(MelkController),
            cv.Required(CONF_MAC_ADDRESS): cv.mac_address,
            cv.Optional(CONF_GAMMA_CORRECT, default=1.0): cv.positive_float,
            cv.Optional(
                CONF_DEFAULT_TRANSITION_LENGTH, default="0s"
            ): cv.positive_time_period_milliseconds,
            cv.Optional(CONF_SCENE_EFFECTS, default=True): cv.boolean,
            cv.Optional(CONF_SYMPHONY_EFFECTS, default=list(range(1, 11))): cv.All(
                [cv.int_range(1, MAX_SYMPHONY)], cv.Length(max=MAX_SYMPHONY), _unique
            ),
            cv.Optional(CONF_SEND_ON_BOOT, default=False): cv.boolean,
        }
    ),
    _add_builtin_effects,
)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_OUTPUT_ID])
    await light.register_light(var, config)
    ctrl = await cg.get_variable(config[CONF_MELK_ID])
    cg.add(var.set_controller(ctrl))
    cg.add(var.set_mac(str(config[CONF_MAC_ADDRESS])))
    cg.add(var.set_send_on_boot(config[CONF_SEND_ON_BOOT]))
