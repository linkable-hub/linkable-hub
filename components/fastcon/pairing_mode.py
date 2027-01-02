# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
"""`pairing_mode:` in the fastcon block: what the bridge does with a lamp that offers itself for pairing.

Never (the default) or ask first, and automatic for 5 minutes when it is turned on while the bridge runs. Without the block nothing of it is compiled in. The packages file
packages/fastcon_pairing_mode.yaml adds the Home Assistant side. docs/protocols/fastcon.md, "Pairing modes".
"""
import esphome.codegen as cg
import esphome.config_validation as cv
from esphome import automation
from esphome.components import text_sensor
from esphome.const import CONF_ID, CONF_MODE, CONF_TRIGGER_ID, ENTITY_CATEGORY_DIAGNOSTIC

CONF_LIMIT = "limit"
CONF_MIN_SIGNAL = "min_signal"
CONF_FIRST_NUMBER = "first_number"
CONF_LAST_NUMBER = "last_number"
CONF_OFFERS = "offers"
CONF_ON_OFFER = "on_offer"
CONF_ON_MODE = "on_mode"

MODES = {"never": 0, "ask": 1}

fastcon_ns = cg.esphome_ns.namespace("fastcon")
FastconPairingMode = fastcon_ns.class_("FastconPairingMode")
PairingOfferReport = fastcon_ns.struct("PairingOfferReport")
PairingOfferReportConstRef = PairingOfferReport.operator("ref").operator("const")
PairingOfferTrigger = fastcon_ns.class_(
    "PairingOfferTrigger", automation.Trigger.template(PairingOfferReportConstRef)
)
PairingModeTrigger = fastcon_ns.class_(
    "PairingModeTrigger", automation.Trigger.template(cg.std_string, cg.int32)
)


def _mode(value):
    if str(value).lower() == "auto":
        raise cv.Invalid(
            "`auto` can't be the mode at the start: automatic pairing ends by itself after 5 minutes. Use `ask` or `never`, "
            'and turn it on when you add lamps: select "FastCon pairing mode" or action fastcon_pairing_mode'
        )
    return cv.one_of(*MODES, lower=True)(value)


def _numbers(config):
    if config[CONF_FIRST_NUMBER] > config[CONF_LAST_NUMBER]:
        raise cv.Invalid("first_number must not be above last_number", path=[CONF_FIRST_NUMBER])
    return config


PAIRING_MODE_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(FastconPairingMode),
            # The mode until another one is set while the bridge runs. YAML reads a bare word like `never` as text.
            cv.Optional(CONF_MODE, default="never"): _mode,
            # Lamps paired automatically per run (since automatic was turned on); after that it asks.
            cv.Optional(CONF_LIMIT, default=10): cv.int_range(min=1, max=100),
            # Weaker lamps are asked about: a neighbor's lamp is usually weaker than your own.
            cv.Optional(CONF_MIN_SIGNAL, default=-80): cv.All(cv.decibel, cv.int_range(min=-100, max=-20)),
            # The light IDs the bridge may give by itself.
            cv.Optional(CONF_FIRST_NUMBER, default=1): cv.int_range(min=1, max=255),
            cv.Optional(CONF_LAST_NUMBER, default=255): cv.int_range(min=1, max=255),
            cv.Optional(CONF_OFFERS): text_sensor.text_sensor_schema(
                icon="mdi:lightbulb-question-outline", entity_category=ENTITY_CATEGORY_DIAGNOSTIC
            ),
            cv.Optional(CONF_ON_OFFER): automation.validate_automation(
                {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(PairingOfferTrigger)}
            ),
            cv.Optional(CONF_ON_MODE): automation.validate_automation(
                {cv.GenerateID(CONF_TRIGGER_ID): cv.declare_id(PairingModeTrigger)}
            ),
        }
    ),
    _numbers,
)


async def pairing_mode_to_code(controller, config):
    var = cg.new_Pvariable(config[CONF_ID])
    cg.add(var.set_controller(controller))
    cg.add(var.set_default_mode(MODES[config[CONF_MODE]]))
    cg.add(var.set_limit(config[CONF_LIMIT]))
    cg.add(var.set_min_signal(config[CONF_MIN_SIGNAL]))
    cg.add(var.set_numbers(config[CONF_FIRST_NUMBER], config[CONF_LAST_NUMBER]))
    if CONF_OFFERS in config:
        cg.add(var.set_offers_sensor(await text_sensor.new_text_sensor(config[CONF_OFFERS])))
    for conf in config.get(CONF_ON_OFFER, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(PairingOfferReportConstRef, "offer")], conf)
    for conf in config.get(CONF_ON_MODE, []):
        trigger = cg.new_Pvariable(conf[CONF_TRIGGER_ID], var)
        await automation.build_automation(trigger, [(cg.std_string, "mode"), (cg.int32, "seconds")], conf)
