# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tells Home Assistant which LinkaBLE Hub version the bridge runs, as a diagnostic text sensor. The add-on compares it with its own.

packages/fastcon.yaml and packages/elk_bledom.yaml bring it. In a config without them, add linkable_firmware to the `components:` list and

    linkable_firmware:

The add-on finds the sensor by its name, so that can't be changed here (in Home Assistant it can). To leave it out: `linkable_firmware: !remove`.

The version is the release this code belongs to, from components/fastcon/version.h: the only place in the firmware that has it, also
without FastCon. scripts/check_version.py keeps the add-on's version the same.
"""
import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import text_sensor
from esphome.const import CONF_NAME, ENTITY_CATEGORY_DIAGNOSTIC

from .release import version

AUTO_LOAD = ["text_sensor"]

FirmwareVersion = cg.esphome_ns.namespace("linkable_firmware").class_("FirmwareVersion", text_sensor.TextSensor, cg.Component)


NAME = "LinkaBLE firmware"


def _named(config):
    config = {CONF_NAME: NAME, **(config or {})}
    if config[CONF_NAME] != NAME:
        raise cv.Invalid(f'the add-on finds this sensor by its name "{NAME}". Leave out the name here; you can rename the sensor in Home Assistant', [CONF_NAME])
    return config


def _version_is_there(config):
    try:
        version()
    except (OSError, ValueError) as err:
        raise cv.Invalid("linkable_firmware needs all of LinkaBLE Hub's components folder: it reads the version from fastcon/version.h") from err
    return config


CONFIG_SCHEMA = cv.All(
    _named,
    text_sensor.text_sensor_schema(FirmwareVersion, icon="mdi:tag-outline", entity_category=ENTITY_CATEGORY_DIAGNOSTIC).extend(cv.COMPONENT_SCHEMA),
    _version_is_there,
)


async def to_code(config):
    var = await text_sensor.new_text_sensor(config, version())
    await cg.register_component(var, config)
