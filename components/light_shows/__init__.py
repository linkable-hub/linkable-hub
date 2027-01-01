# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Light shows for FastCon lamps (experimental, docs/SHOWS.md).

    light_shows:
      id: light_shows
      lamps: [1, 2, 3, 4]        # your lamps, in the order a show runs along them
      shows: [breathing, chase, roll_the_dice, my_shows/sunset.yaml]

Start one with id(light_shows).start("breathing") or the action from packages/light_shows.yaml, on all lamps or some. Without this block nothing
of it is compiled.
"""
import re
from pathlib import Path

import esphome.codegen as cg
import esphome.config_validation as cv
import esphome.final_validate as fv
from esphome import automation
from esphome.components import text_sensor
from esphome.components.fastcon.fastcon_controller import CONF_TYPE_CODE, FastconController
from esphome.const import CONF_ID, CONF_LIGHT, CONF_LIGHT_ID, CONF_PLATFORM, CONF_STATUS, CONF_TRIGGER_ID, ENTITY_CATEGORY_DIAGNOSTIC
from esphome.core import CORE

from . import show_file

DEPENDENCIES = ["fastcon"]
AUTO_LOAD = ["text_sensor"]

CONF_CONTROLLER_ID = "controller_id"
CONF_LAMPS = "lamps"
CONF_LIGHT_TYPE = "light_type"
CONF_MAX_RUN_TIME = "max_run_time"
CONF_ON_SHOW = "on_show"  # a show starts, pauses, goes on or ends; also each show after announce()
CONF_PARTS = "parts"
CONF_SHOWS = "shows"

LAMPS_MAX = 64
SHOWS_MAX = 16
SAMPLES = Path(__file__).resolve().parent / "shows"
# As in show_player.h. An rgbcw lamp takes the same white and color commands as an rgbw one.
LAMP_TYPES = {"rgbw": 0, "rgbcw": 0, "rgb": 1, "cct": 2, "dimmable": 3}
# Lamps share a command only if their device type is known; this is the one confirmed on hardware (fastcon/light.py).
TYPE_CODES = {"rgbw": 43169}

ns = cg.esphome_ns.namespace("light_shows")
LightShows = ns.class_("LightShows", cg.Component)
ShowReportConstRef = ns.struct("ShowReport").operator("ref").operator("const")
ShowTrigger = ns.class_("ShowTrigger", automation.Trigger.template(ShowReportConstRef))


def _lamp(value):
    if not isinstance(value, dict):
        value = {CONF_LIGHT_ID: value}
    return cv.Schema(
        {
            cv.Required(CONF_LIGHT_ID): cv.int_range(min=1, max=255),
            cv.Optional(CONF_LIGHT_TYPE): cv.one_of(*LAMP_TYPES, lower=True),
            cv.Optional(CONF_TYPE_CODE): cv.int_range(min=1, max=0xFFFF),
        }
    )(value)


def _show(value):
    value = cv.string_strict(value)
    sample = SAMPLES / f"{value}.yaml"
    path = sample if re.fullmatch(r"[a-z0-9_]+", value) and sample.is_file() else Path(CORE.relative_config_path(value))
    if not re.fullmatch(r"[a-z0-9_]{1,40}", path.stem):
        raise cv.Invalid(f"{path.name}: name the file with a-z, 0-9 and _ only (at most 40); that is the ID to start it by")
    if not path.is_file():
        samples = ", ".join(sorted(p.stem for p in SAMPLES.glob("*.yaml")))
        raise cv.Invalid(f"No show file {value}. Shows that come with it: {samples}")
    try:
        show_file.load(path)
    except show_file.ShowError as err:
        raise cv.Invalid(f"Show {path.name}: {err}") from err
    return str(path)


def _check(config):
    ids = [lamp[CONF_LIGHT_ID] for lamp in config[CONF_LAMPS]]
    twice = sorted({i for i in ids if ids.count(i) > 1})
    if twice:
        raise cv.Invalid(f"{CONF_LAMPS} lists lamp {twice[0]} more than once")
    for part, members in config.get(CONF_PARTS, {}).items():
        for i in members:
            if i not in ids:
                raise cv.Invalid(f"{CONF_PARTS}: lamp {i} in '{part}' is not in {CONF_LAMPS}")
        if len(set(members)) != len(members):
            raise cv.Invalid(f"{CONF_PARTS}: '{part}' lists a lamp more than once")
    names = [Path(p).stem for p in config[CONF_SHOWS]]
    twice = sorted({n for n in names if names.count(n) > 1})
    if twice:
        raise cv.Invalid(f"{CONF_SHOWS}: two shows have the ID {twice[0]}")
    return config


CONFIG_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(LightShows),
            cv.Optional(CONF_CONTROLLER_ID, default="fastcon_controller"): cv.use_id(FastconController),
            cv.Required(CONF_LAMPS): cv.All(cv.ensure_list(_lamp), cv.Length(min=1, max=LAMPS_MAX)),
            cv.Optional(CONF_PARTS): cv.Schema(
                {cv.Optional(p): cv.All(cv.ensure_list(cv.int_range(min=1, max=255)), cv.Length(min=1))
                 for p in show_file.PARTS if p != "all"}
            ),
            cv.Optional(CONF_SHOWS, default=["breathing", "chase", "roll_the_dice"]): cv.All(
                cv.ensure_list(_show), cv.Length(min=1, max=SHOWS_MAX)
            ),
            # Always in force: a show that nobody stops ends by itself.
            cv.Optional(CONF_MAX_RUN_TIME, default="10min"): cv.All(
                cv.positive_time_period_milliseconds,
                cv.Range(min=cv.TimePeriod(seconds=10), max=cv.TimePeriod(minutes=60)),
            ),
            cv.Optional(CONF_STATUS): text_sensor.text_sensor_schema(
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC, icon="mdi:string-lights"
            ),
            cv.Optional(CONF_ON_SHOW): automation.validate_automation({cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(ShowTrigger)}),
        }
    ).extend(cv.COMPONENT_SCHEMA),
    _check,
)


def _final_validate(config):
    # The lamp's own light says its type; a type given here too must be the same.
    for light in fv.full_config.get().get(CONF_LIGHT, []):
        if light.get(CONF_PLATFORM) != "fastcon" or light.get(CONF_CONTROLLER_ID) != config[CONF_CONTROLLER_ID]:
            continue
        for lamp in config[CONF_LAMPS]:
            if light.get(CONF_LIGHT_ID) == lamp[CONF_LIGHT_ID] and lamp.get(CONF_LIGHT_TYPE, light[CONF_LIGHT_TYPE]) != light[CONF_LIGHT_TYPE]:
                raise cv.Invalid(f"Lamp {lamp[CONF_LIGHT_ID]} is {lamp[CONF_LIGHT_TYPE]} here and {light[CONF_LIGHT_TYPE]} in its light")
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


def _light_types(config):
    """Lamp ID -> (light type, device type) from the fastcon lights in this config."""
    out = {}
    for light in CORE.config.get(CONF_LIGHT, []):
        if light.get(CONF_PLATFORM) != "fastcon" or light.get(CONF_CONTROLLER_ID) != config[CONF_CONTROLLER_ID]:
            continue
        for i in [light[CONF_LIGHT_ID]] if CONF_LIGHT_ID in light else light["light_ids"]:
            old = out.get(i, (None, 0))
            out[i] = (light[CONF_LIGHT_TYPE], light.get(CONF_TYPE_CODE, old[1]))
    return out


async def to_code(config):
    cg.add_define("USE_LIGHT_SHOWS")
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_controller(await cg.get_variable(config[CONF_CONTROLLER_ID])))
    cg.add(var.set_max_run_time(config[CONF_MAX_RUN_TIME].total_milliseconds))
    types = _light_types(config)
    ids = []
    for lamp in config[CONF_LAMPS]:
        i = lamp[CONF_LIGHT_ID]
        ids.append(i)
        known, code = types.get(i, ("rgbw", 0))
        light_type = lamp.get(CONF_LIGHT_TYPE, known)
        cg.add(var.add_lamp(i, LAMP_TYPES[light_type], lamp.get(CONF_TYPE_CODE, code or TYPE_CODES.get(light_type, 0))))
    # Parts that are not set: the player makes them, from the lamps a show is started on (ShowPlayer::set_part).
    for name, members in config.get(CONF_PARTS, {}).items():
        cg.add(var.set_part(show_file.PARTS[name], [ids.index(i) for i in members]))
    for n, path in enumerate(config[CONF_SHOWS]):
        show = show_file.load(path)
        data_id = cv.declare_id(cg.uint8)(f"{config[CONF_ID].id}_data_{n}")
        data = cg.progmem_array(data_id, list(show["data"]))
        cg.add(var.add_show(Path(path).stem, show["name"], data, len(show["data"])))
    if CONF_STATUS in config:
        cg.add(var.set_status_sensor(await text_sensor.new_text_sensor(config[CONF_STATUS])))
    for conf in config.get(CONF_ON_SHOW, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(ShowReportConstRef, "show")], conf)
