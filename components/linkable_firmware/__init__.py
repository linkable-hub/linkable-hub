# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Two diagnostic text sensors: which LinkaBLE Hub version the bridge runs, which the add-on compares with its own, and the bridge's own
`name:`. Home Assistant puts that name before the bridge's actions, so the add-on knows from it which actions are this bridge's.

packages/fastcon.yaml and packages/elk_bledom.yaml bring it. In a config without them, add linkable_firmware to the `components:` list and

    linkable_firmware:

The add-on finds the sensors by their names, so that can't be changed here (in Home Assistant it can). To leave both out: `linkable_firmware: !remove`.

The version is the release this code belongs to, from components/fastcon/version.h: the only place in the firmware that has it, also
without FastCon. scripts/check_version.py keeps the add-on's version the same.
"""
import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import text_sensor
from esphome.const import CONF_NAME, ENTITY_CATEGORY_DIAGNOSTIC

from .release import version

AUTO_LOAD = ["text_sensor"]

ns = cg.esphome_ns.namespace("linkable_firmware")
FirmwareVersion = ns.class_("FirmwareVersion", text_sensor.TextSensor, cg.Component)
NodeName = ns.class_("NodeName", text_sensor.TextSensor, cg.Component)

NAME = "LinkaBLE firmware"
NODE = "LinkaBLE node name"
CONF_NODE_NAME = "node_name"


def _named(config):
    def named(part, name, path):
        part = {CONF_NAME: name, **(part or {})}
        if part[CONF_NAME] != name:
            raise cv.Invalid(f'the add-on finds this sensor by its name "{name}". Leave out the name here; you can rename the sensor in Home Assistant', [*path, CONF_NAME])
        return part
    config = named(config, NAME, [])
    return {**config, CONF_NODE_NAME: named(config.get(CONF_NODE_NAME), NODE, [CONF_NODE_NAME])}


def _version_is_there(config):
    try:
        version()
    except (OSError, ValueError) as err:
        raise cv.Invalid("linkable_firmware needs all of LinkaBLE Hub's components folder: it reads the version from fastcon/version.h") from err
    return config


CONFIG_SCHEMA = cv.All(
    _named,
    text_sensor.text_sensor_schema(FirmwareVersion, icon="mdi:tag-outline", entity_category=ENTITY_CATEGORY_DIAGNOSTIC).extend(cv.COMPONENT_SCHEMA).extend({
        cv.Required(CONF_NODE_NAME): text_sensor.text_sensor_schema(NodeName, icon="mdi:tag-text-outline", entity_category=ENTITY_CATEGORY_DIAGNOSTIC).extend(cv.COMPONENT_SCHEMA),
    }),
    _version_is_there,
)


async def to_code(config):
    var = await text_sensor.new_text_sensor(config, version())
    await cg.register_component(var, config)
    node = await text_sensor.new_text_sensor(config[CONF_NODE_NAME])
    await cg.register_component(node, config[CONF_NODE_NAME])
