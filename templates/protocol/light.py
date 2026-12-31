# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Chris Valentino
"""TEMPLATE: light platform for a new protocol. Rename and fill in.

See components/elk_bledom/light.py for a working platform (RGB light, effects, assumed state). Only expose
features that were verified on a lamp. Replace every TEMPLATE marker.
"""
import esphome.config_validation as cv
from esphome.components import light

DEPENDENCIES = ["template_proto"]  # TEMPLATE: the component's directory name

# TEMPLATE: build the schema with light.light_schema(...), declare a LightOutput subclass in C++, and
# register it in to_code() with light.register_light.
CONFIG_SCHEMA = cv.Schema({})


async def to_code(config):
    raise NotImplementedError("TEMPLATE: not a working light platform")
