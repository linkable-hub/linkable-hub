# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The name `elk_bledom` had up to 0.1.0. `melk:` and `platform: melk` keep working; the code is in components/elk_bledom.

Entities, their IDs and saved states don't depend on the component's name, so they stay the same with either one.
"""
import importlib.util
import logging
from pathlib import Path

import esphome.config_validation as cv
import esphome.final_validate as fv
from esphome import loader
from esphome.core import CORE

# A config with `components: [melk]` lets ESPHome find only this folder, so the one next to it is added here.
if importlib.util.find_spec("esphome.components.elk_bledom") is None:
    loader.install_meta_finder(Path(__file__).resolve().parent.parent, allowed_components=["elk_bledom"])

from esphome.components import elk_bledom  # noqa: E402

AUTO_LOAD = ["elk_bledom"]
DEPENDENCIES = ["esp32"]

_LOGGER = logging.getLogger(__name__)


def hint():
    """Says once per run that there is a new name."""
    if not CORE.data.setdefault("melk_renamed_hint", False):
        CORE.data["melk_renamed_hint"] = True
        _LOGGER.warning(
            "melk is now called elk_bledom. Your config keeps working as it is. To use the new name: "
            "https://github.com/linkable-hub/linkable-hub/blob/main/docs/protocols/elk_bledom.md#from-melk-to-elk_bledom"
        )


def CONFIG_SCHEMA(config):
    hint()
    return elk_bledom.CONFIG_SCHEMA(config)


def FINAL_VALIDATE_SCHEMA(config):
    if fv.full_config.get().get("elk_bledom"):
        raise cv.Invalid("melk: and elk_bledom: are two names for the same block, so put everything under elk_bledom")
    return elk_bledom.FINAL_VALIDATE_SCHEMA(config)


to_code = elk_bledom.to_code
