# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The allow-list. Every call to Home Assistant passes check() right before it is sent (hub.py), whoever made it.

What is not described here cannot be sent: no raw frames, no stored lamp settings, no resets.
Pairing is there for one lamp at a time: the one the user has confirmed (Allowed.pair), never "any lamp". With force only for a lamp that
gets the new key of its network and keeps its number (Allowed.force).
Keys of a bridge change only while the user changes the key of a network: each such call must be the one that rekey.py is making (Allowed.key).
Two more: a bridge that says it has no key gets its first one when the user sets it up (Allowed.first): fastcon_set_key, as number 1, and nothing else.
And while none of its lamps is paired, the user can choose another network: then it gets that key, and loses the first one (Allowed.other).
A button is pressed only to restart a bridge, and only the one that the user is restarting right now (Allowed.restart).
No call gets an answer, but one: GET_KEYS, which goes through check_ask() and only for the bridge that the user is asking right now (Allowed.ask).
"""
import re
from dataclasses import dataclass, field

from .effects import PRESETS, SPEED_MAX

MAX_LAMPS_PER_ACTION = 8     # an empty list would mean "every lamp" to the bridge, so it is refused
SHOWS_MAX = 8                # lamp_show_pick knows shows 0 to 8
SHOW_HOLD_S = 20             # how long the bridge keeps the last picture of a show


class Refused(Exception):
    """The call is not on the list."""


class NotReady(Exception):
    """Home Assistant cannot be reached."""


class NotTaken(NotReady):
    """The call surely had no effect: Home Assistant said no, or it never got it. A plain NotReady or a timeout leaves that open."""


@dataclass(frozen=True)
class Call:
    domain: str
    service: str
    data: dict = field(default_factory=dict, repr=False)     # it can hold a key


@dataclass(frozen=True)
class Allowed:
    """What exists right now: only these may be named in a call."""
    lights: frozenset
    prefixes: frozenset      # action name prefixes of the bridges, e.g. "ble_bridge"
    scripts: frozenset
    services: frozenset      # names in the esphome domain
    stoppable: frozenset = frozenset()   # scripts that are shows, the only ones that may be stopped
    effects: frozenset = frozenset()     # (light, effect) for every effect a light offers itself
    areas: frozenset = frozenset()       # Home Assistant's own areas
    pair: tuple | None = None            # (action name prefix, lamp number, device ID) that may be paired right now
    pair_name: str | None = None         # the name that this lamp gets in a lamp slot. None: it may not be paired into one
    force: bool = False                  # that lamp keeps its number, which the bridge has with another key
    offer: tuple | None = None           # (action name prefix, device ID) of the offered lamp the user has just answered
    slot: tuple | None = None            # (action name prefix, lamp number) of the lamp that the user has just removed
    again: Call | None = None            # the one call that may bring a removed lamp back into its lamp slot right now
    devices: frozenset = frozenset()     # (light, its own device) for every light whose area Home Assistant keeps at that device; never a bridge
    key: Call | None = field(default=None, repr=False)      # the one call about keys that may be made right now
    first: Call | None = field(default=None, repr=False)    # the one call that may give a bridge without any key its first one right now
    other: Call | None = field(default=None, repr=False)    # the one step that a bridge without lamps may make right now to another network
    bridges: frozenset = frozenset()     # devices of the bridges that the user has added
    named: frozenset = frozenset()       # those of them that may get another name: not this computer's own Bluetooth
    restart: str | None = None           # the restart button that may be pressed right now
    ask: str | None = None               # action name prefix of the bridge that may be asked for its keys right now


@dataclass(frozen=True)
class AreaChange:
    """One of the two things the add-on may change in Home Assistant's registry: which area a light is in, or the lamp's own device
    if the light has no name of its own. None: no area of its own."""
    entity_id: str
    area_id: str | None


@dataclass(frozen=True)
class BridgeChange:
    """The other one: the name that the user gives to a bridge (None: the one it came with), or the area of its device (None: none)."""
    device_id: str
    field: str                   # "name_by_user" or "area_id"
    value: str | None


def _int(low, high):
    return lambda v: type(v) is int and low <= v <= high


def _light_ids(v):
    return type(v) is list and 1 <= len(v) <= MAX_LAMPS_PER_ACTION and all(_int(1, 255)(i) for i in v) \
        and len(set(v)) == len(v)


NOBODY = "0" * 12            # no lamp has this device ID: the bridge lists who answers and pairs none
PAIR = "fastcon_pair_device"
SLOT_PAIR, SLOT_REMOVE, SLOT_ADD, SLOT_LIST = "fastcon_slot_pair", "fastcon_slot_remove", "fastcon_slot_add", "fastcon_slot_list"
SLOT_TYPES = ("rgbcw", "rgbw", "rgb", "cct", "dimmable")
SLOT_NAME_MAX = 40           # bytes
PAIRING_MODE = "fastcon_pairing_mode"
AUTO_S = 300                 # automatic pairing, at most
OFFER_NAME_MAX = 64
BRIDGE_NAME_MAX = 64
# What a bridge refuses in the name of a lamp slot (UNSEEN in components/fastcon/fastcon_lamp_slots.cpp), and isprintable() lets through.
UNSEEN = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0000-\U000e0fff]")


def slot_name(v):
    """Whether a lamp slot takes this name."""
    return type(v) is str and v == v.strip(" ") and v.isprintable() and not UNSEEN.search(v) and 0 < len(v.encode("utf-8", "replace")) <= SLOT_NAME_MAX


def bridge_name(v):
    """Whether a bridge takes this name."""
    return type(v) is str and v == v.strip() and v.isprintable() and 0 < len(v) <= BRIDGE_NAME_MAX


def _device_id(v):
    return type(v) is str and re.fullmatch(r"[0-9a-f]{12}", v) is not None


# Action of a bridge -> the fields it needs, all of them and no others.
BRIDGE_ACTIONS = {
    "fastcon_query_state": {"light_ids": _light_ids, "kind": _int(0, 0)},
    "fastcon_lamp_info": {"light_ids": _light_ids},
    "fastcon_lamp_identify": {"light_ids": _light_ids, "times": _int(1, 5)},
    "fastcon_link_stats": {"light_ids": _light_ids},
    # Asks the bridge to tell again what it knows. Sends nothing to a lamp, so here the empty list (all) is meant, and only that.
    "fastcon_lamp_report": {"light_ids": lambda v: type(v) is list and not v},
    # A preset by its name only: no steps of one's own, and the preset decides whether it jumps.
    "fastcon_effect": {"light_ids": _light_ids, "preset": lambda v: type(v) is str and v in PRESETS, "steps_hex": lambda v: v == "",
                       "speed": _int(1, SPEED_MAX), "jump": lambda v: v is False},
    # Ends the resending of an older command at a bridge, before another bridge changes the lamp. Sends nothing to a lamp.
    "fastcon_delivery_cancel": {"light_ids": _light_ids},
    # Which of two linked bridges sends for a light (sender.py). Sends nothing to a lamp.
    "fastcon_send_from": {"light_id": _int(1, 255), "from": lambda v: type(v) is str and v in ("this", "other", "default")},
    "lamp_show_pick": {"show": _int(0, SHOWS_MAX), "hold_s": _int(0, 60)},
    "lamp_show_stop": {"hold_s": _int(0, 60)},
    # Always on all lamps of the show and for as long as it takes.
    "light_show_start": {"show": lambda v: type(v) is str and re.fullmatch(r"[a-z0-9_]{1,40}", v) is not None, "seconds": _int(0, 0), "light_ids": lambda v: type(v) is list and not v},
    **{f"{kind}_{what}": {} for kind in ("light_show", "lamp_show") for what in ("pause", "resume", "list")},      # list: the bridge tells its shows and what runs
    "light_show_stop": {},
    PAIR: {"light_id": _int(1, 255), "seconds": _int(10, 120), "device_id": _device_id, "force": lambda v: type(v) is bool},
    "fastcon_stop_pairing": {},
    "fastcon_clear_pairing": {},
    # The pairing mode. These two about a lamp need Allowed.offer too: only the lamp that the user has just answered.
    PAIRING_MODE: {"mode": lambda v: type(v) is str and v in ("never", "ask", "auto"), "seconds": _int(0, AUTO_S)},
    "fastcon_offer_accept": {"lamp": _device_id, "light_id": _int(1, 255), "name": lambda v: type(v) is str and len(v) <= OFFER_NAME_MAX},
    "fastcon_offer_ignore": {"lamp": _device_id},
    # The bridge forgets a lamp in a lamp slot, and restarts. Sends nothing to the lamp. Needs Allowed.slot too.
    SLOT_REMOVE: {"light_id": _int(1, 255)},
    # The bridge gets a removed lamp back in a lamp slot, and restarts. Sends nothing to the lamp. Needs Allowed.again too.
    SLOT_ADD: {"light_id": _int(1, 255), "name": slot_name, "light_type": lambda v: type(v) is str and v in SLOT_TYPES, "key_number": _int(0, 255)},
    # Pairs the same one lamp as PAIR, and the bridge makes a light with this name for it. Needs Allowed.pair and Allowed.pair_name too.
    SLOT_PAIR: {"light_id": _int(1, 255), "name": slot_name, "seconds": _int(10, 120), "device_id": _device_id, "force": lambda v: type(v) is bool},
    SLOT_LIST: {},               # the bridge tells what its lamp slots hold. Sends nothing to a lamp
}
# The pairing mode of bridges with a beta before 0.2.0. There 0 minutes is automatic without an end: refused.
PAIRING_MODE_OLD = {"mode": BRIDGE_ACTIONS[PAIRING_MODE]["mode"], "minutes": _int(0, AUTO_S // 60)}
# The same for the bridge's keys. These need Allowed.key too, or Allowed.first for the first key of a bridge, or Allowed.other to put another one in its place.
SET_KEY, FIRST = "fastcon_set_key", 1        # the number of a bridge's first key
SET_LIGHTS, FORGET = "fastcon_set_light_kvno", "fastcon_forget_key"
KEY_ACTIONS = {
    SET_KEY: {"kvno": _int(1, 255), "key_hex": lambda v: type(v) is str and re.fullmatch(r"(?!0{8})[0-9a-f]{8}", v) is not None,
                        "make_active": lambda v: type(v) is bool},
    "fastcon_use_key": {"kvno": _int(1, 255)},
    # Sends nothing to a lamp, so here all lamps of a network at once are fine.
    SET_LIGHTS: {"light_ids": lambda v: type(v) is list and 1 <= len(v) <= 255 and len(set(map(str, v))) == len(v) and all(_int(1, 255)(i) for i in v),
                               "kvno": _int(1, 255)},
    FORGET: {"kvno": _int(1, 255)},
    "fastcon_verify_key": {"light_ids": _light_ids, "kvno": _int(1, 255), "listen_seconds": _int(1, 30)},
}
GET_KEYS = "fastcon_get_keys"        # the only action that answers. Not in the lists above: check() refuses it
LIGHT_FIELDS = {
    "brightness": _int(1, 255),
    "white": _int(1, 255),
    "color_temp_kelvin": _int(1000, 12000),
    "rgb_color": lambda v: type(v) is list and len(v) == 3 and all(_int(0, 255)(c) for c in v),
}
COLOR_FIELDS = {"white", "color_temp_kelvin", "rgb_color"}
BUTTON_ID = re.compile(r"button\.[a-z0-9_]+")
SCRIPT_ID = re.compile(r"script\.[a-z0-9_]+")


def check(call, allowed):
    """Raises Refused unless the call is exactly one of the few this add-on may make."""
    if type(call.data) is not dict:
        raise Refused("data")
    if call.domain == "light":
        _check_light(call, allowed)
    elif call.domain == "esphome":
        _check_bridge(call, allowed)
    elif call.domain == "script":
        these = {"turn_on": allowed.scripts, "turn_off": allowed.stoppable}.get(call.service)
        if these is None or set(call.data) != {"entity_id"}:
            raise Refused("script")
        script = call.data["entity_id"]
        if type(script) is not str or not SCRIPT_ID.fullmatch(script) or script not in these:
            raise Refused("script")
    elif call.domain == "button":
        button = call.data.get("entity_id")
        if call.service != "press" or set(call.data) != {"entity_id"} or type(button) is not str or not BUTTON_ID.fullmatch(button) or button != allowed.restart:
            raise Refused("button")
    else:
        raise Refused("domain")


def check_ask(call, allowed):
    """Raises Refused unless it asks the one bridge for its keys that the user is asking right now."""
    if call.domain != "esphome" or call.data != {} or allowed.ask is None or allowed.ask not in allowed.prefixes \
            or call.service != f"{allowed.ask}_{GET_KEYS}" or call.service not in allowed.services:
        raise Refused("ask")


def check_area(change, allowed):
    """Raises Refused unless it moves a light of the bridges to an area that Home Assistant has. Returns the fields to send."""
    if type(change.entity_id) is not str or change.entity_id not in allowed.lights:
        raise Refused("light")
    if change.area_id is not None and (type(change.area_id) is not str or change.area_id not in allowed.areas):
        raise Refused("area")
    device = dict(allowed.devices).get(change.entity_id)
    return {"entity_id": change.entity_id, **({"device_id": device} if device else {}), "area_id": change.area_id}


def check_bridge(change, allowed):
    """Raises Refused unless it names a bridge that the user has added, or puts it in an area that Home Assistant has. Returns the fields to send."""
    device, value = change.device_id, change.value
    if type(device) is not str or device not in allowed.bridges:
        raise Refused("bridge")
    if change.field == "name_by_user":
        if device not in allowed.named or value is not None and not bridge_name(value):
            raise Refused("name")
    elif change.field != "area_id" or value is not None and (type(value) is not str or value not in allowed.areas):
        raise Refused("area")
    return {"device_id": device, change.field: value}


def _check_light(call, allowed):
    lights = call.data.get("entity_id")
    if type(lights) is not list or not lights or not all(type(i) is str and i in allowed.lights for i in lights):
        raise Refused("light")
    rest = {k: v for k, v in call.data.items() if k != "entity_id"}
    if call.service == "turn_off":
        if rest:
            raise Refused("light fields")
    elif call.service == "turn_on":
        if "effect" in rest:        # alone, and only one that each of the lights offers itself
            if type(rest["effect"]) is not str or len(rest) > 1 or not all((i, rest["effect"]) in allowed.effects for i in lights):
                raise Refused("effect")
            return
        if len(COLOR_FIELDS & set(rest)) > 1 or ("white" in rest and "brightness" in rest):
            raise Refused("light fields")
        for name, value in rest.items():
            if name not in LIGHT_FIELDS or not LIGHT_FIELDS[name](value):
                raise Refused("light fields")
    else:
        raise Refused("light service")


def _check_bridge(call, allowed):
    if call.service not in allowed.services:
        raise Refused("action")
    for prefix in allowed.prefixes:
        action = call.service.removeprefix(prefix + "_") if call.service.startswith(prefix + "_") else None
        fields = {**BRIDGE_ACTIONS, **KEY_ACTIONS}.get(action)
        if fields is not None:
            if action == PAIRING_MODE and "minutes" in call.data:
                fields = PAIRING_MODE_OLD
            if set(call.data) != set(fields) or not all(ok(call.data[name]) for name, ok in fields.items()):
                raise Refused("action fields")
            if action == PAIRING_MODE and (call.data["mode"] == "auto") != any(v for k, v in call.data.items() if k != "mode"):
                raise Refused("only automatic has a time, and never none")
            if action in (PAIR, SLOT_PAIR) and (prefix, call.data["light_id"], call.data["device_id"]) != allowed.pair:
                raise Refused("not the lamp the user has confirmed")
            if action == SLOT_PAIR and (call.data["device_id"] == NOBODY or call.data["name"] != allowed.pair_name):
                raise Refused("not the name the user has confirmed")
            if action in (PAIR, SLOT_PAIR) and call.data["force"] is not (allowed.force and call.data["device_id"] != NOBODY):
                raise Refused("force")
            if action.startswith("fastcon_offer_") and (prefix, call.data["lamp"]) != allowed.offer:
                raise Refused("not the lamp the user has answered")
            if action == SLOT_REMOVE and (prefix, call.data["light_id"]) != allowed.slot:
                raise Refused("not the lamp the user has removed")
            if action == SLOT_ADD and call != allowed.again:
                raise Refused("not the lamp the user brings back")
            first = action == SET_KEY and call == allowed.first and call.data["kvno"] == FIRST and call.data["make_active"]
            other = call == allowed.other and (action in (SET_LIGHTS, FORGET) or action == SET_KEY and call.data["kvno"] > FIRST and call.data["make_active"])
            if action in KEY_ACTIONS and call != allowed.key and not first and not other:
                raise Refused("not a step of a key change")
            return
    raise Refused("action")
