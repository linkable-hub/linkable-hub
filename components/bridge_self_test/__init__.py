# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Bridge self-test: a fixed, harmless test sequence on one lamp, and a report to paste into a compatibility report.

Add the block to turn it on (it is off, and not compiled, without it):

    bridge_self_test:
      id: self_test
      summary:
        name: "Self-test"

Then run it from an API action or a button: id(self_test).start_fastcon(5) or
id(self_test).start_elk_bledom("BE:28:4A:00:00:00"). packages/self_test.yaml has the actions and the Home Assistant
event. What it sends and what the report holds: docs/SELF_TEST.md.

It finds the fastcon and elk_bledom components in the same firmware by itself; each start_* is compiled only when that
protocol is in the firmware.
"""
import re
import subprocess
from pathlib import Path

import esphome.codegen as cg
import esphome.config_validation as cv
from esphome import automation
from esphome.components import text_sensor
from esphome.const import CONF_ID, CONF_TRIGGER_ID, ENTITY_CATEGORY_DIAGNOSTIC, __version__ as ESPHOME_VERSION
from esphome.core import CORE

AUTO_LOAD = ["text_sensor"]

CONF_SUMMARY = "summary"
CONF_ON_REPORT = "on_report"
CONF_STEP_INTERVAL = "step_interval"
CONF_STEP_TIMEOUT = "step_timeout"

ns = cg.esphome_ns.namespace("bridge_self_test")
BridgeSelfTest = ns.class_("BridgeSelfTest", cg.Component)
ReportTrigger = ns.class_("ReportTrigger", automation.Trigger.template(cg.std_string, cg.std_string))

CONFIG_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(BridgeSelfTest),
        cv.Optional(CONF_SUMMARY): text_sensor.text_sensor_schema(
            entity_category=ENTITY_CATEGORY_DIAGNOSTIC, icon="mdi:clipboard-check-outline"
        ),
        # A person watches the lamp: each step stays at least this long.
        cv.Optional(CONF_STEP_INTERVAL, default="2500ms"): cv.All(
            cv.positive_time_period_milliseconds,
            cv.Range(min=cv.TimePeriod(milliseconds=1500), max=cv.TimePeriod(seconds=10)),
        ),
        cv.Optional(CONF_STEP_TIMEOUT, default="20s"): cv.All(
            cv.positive_time_period_milliseconds,
            cv.Range(min=cv.TimePeriod(seconds=5), max=cv.TimePeriod(seconds=60)),
        ),
        cv.Optional(CONF_ON_REPORT): automation.validate_automation(
            {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(ReportTrigger)}
        ),
    }
).extend(cv.COMPONENT_SCHEMA)


def _firmware_version() -> str:
    """The repository's `git describe` (tag, commits since, commit, -dirty), or "unknown"."""
    here = Path(__file__).resolve().parent
    try:
        out = subprocess.run(
            ["git", "-C", str(here), "describe", "--always", "--dirty", "--tags", "--abbrev=8"],
            capture_output=True, text=True, timeout=10, check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    out = re.sub(r"[^A-Za-z0-9._-]", "", out)[:40]
    return out or "unknown"


def _first(conf):
    if isinstance(conf, list):
        return conf[0] if conf else None
    return conf


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_firmware(_firmware_version()))
    cg.add(var.set_esphome_version(ESPHOME_VERSION))
    cg.add(var.set_step_interval(config[CONF_STEP_INTERVAL].total_milliseconds))
    cg.add(var.set_step_timeout(config[CONF_STEP_TIMEOUT].total_milliseconds))

    fastcon_conf = _first(CORE.config.get("fastcon"))
    if fastcon_conf is not None:
        cg.add_define("USE_BRIDGE_SELF_TEST_FASTCON")
        cg.add(var.set_fastcon(await cg.get_variable(fastcon_conf[CONF_ID])))
    # `melk:` is the older name of the same block
    elk_bledom_conf = _first(CORE.config.get("elk_bledom") or CORE.config.get("melk"))
    if elk_bledom_conf is not None:
        cg.add_define("USE_BRIDGE_SELF_TEST_ELK_BLEDOM")
        cg.add(var.set_elk_bledom(await cg.get_variable(elk_bledom_conf[CONF_ID])))
    if fastcon_conf is None and elk_bledom_conf is None:
        raise cv.Invalid("bridge_self_test needs the fastcon or elk_bledom component in the same firmware")

    if CONF_SUMMARY in config:
        sensor = await text_sensor.new_text_sensor(config[CONF_SUMMARY])
        cg.add(var.set_summary_sensor(sensor))
    for conf in config.get(CONF_ON_REPORT, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(
            trigger, [(cg.std_string, "report"), (cg.std_string, "summary")], conf
        )
