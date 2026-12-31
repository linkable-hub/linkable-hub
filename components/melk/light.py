# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""`platform: melk`, the name of `platform: elk_bledom` up to 0.1.0, with its option `melk_id`."""
from esphome.components.elk_bledom import light as elk_bledom_light

from . import hint

DEPENDENCIES = ["elk_bledom"]


def CONFIG_SCHEMA(config):
    hint()
    return elk_bledom_light.CONFIG_SCHEMA(
        {(elk_bledom_light.CONF_ELK_BLEDOM_ID if k == "melk_id" else k): v for k, v in config.items()}
    )


to_code = elk_bledom_light.to_code
