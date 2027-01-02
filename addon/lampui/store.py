# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""What the add-on keeps itself: the lamp order, lamp numbers the user typed, the last thing each bridge told, and the effects it started."""
import json
import logging
import os
import pathlib
import re

from . import identity, imagery, sender
from .calls import SLOT_TYPES
from .effects import PRESETS, SPEED_MAX

LOG = logging.getLogger("lampui.store")
EMPTY = {"bridges": {},          # which bridges the page shows: "added", "removed", or "waiting": in an imported config and not seen since (start_over.py). Empty: nobody has decided yet, so all of them
         "keyed": {},                 # bridge -> what it said when it was asked for its keys (bridge_keys.py): the IDs of the networks with these keys, its firmware then, and lamps left out
         "first": {},                 # bridge -> the network whose key was the bridge's first one, from here (first_key.py), whether the bridge surely has it, which
                                      # network it is leaving for that ("old"), and which of these were made here ("made"). "lost": lamp numbers that the user gives up with the old one
         "typed": {},                 # networks (ID) whose key the user typed, until a bridge has told the same one
         "order": [], "numbers": {}, "kinds": {}, "prefixes": {}, "partners": {}, "stats": {}, "info": {}, "replies": {}, "asked": {},
         "reports": {}, "earlier": {}, "entities": {}, "running": {}, "bluetooth": {},
         "lengths": {},               # seconds that a show took the last time it ran to its end (shows.py): "bridge/show", or the script
         # One lamp at several bridges (twins.py): what the user said about two lights, the way to use if one was chosen, the way that is used and since when
         "same": {}, "pins": {}, "chosen": {},
         "places": {},                # on the picture of the property: lamp or bridge -> its place, as parts of the width and height
         # The satellite map: lamp or bridge -> latitude and longitude, when a bridge was really moved, and {"source": the map service} if the user turned it on
         "ground": {}, "moved": {}, "imagery": {},
         "later": {},                 # of bridges in an imported config: what they and their lights are recognized by (identity.py), until they are
         "nodes": {},                 # bridge -> prefix of its actions, from the name that it last told itself
         "removed": {}}               # lights that the user has removed from the app, and the numbers that their lamps keep (removal.py)
VERDICTS = ("confirmed", "different", "asking", "no_answer", "unknown")
MEMBERS_MAX = 255
NUMBER = "(?:[1-9][0-9]?|1[0-9][0-9]|2[0-4][0-9]|25[0-5])"          # a lamp number


def _whole(value, low, high):
    return type(value) is int and low <= value <= high


def _time(value):
    return _whole(value, 0, 10**14)


def _maybe(ok, value, *args):
    return value is None or ok(value, *args)


def _text(value):
    return type(value) is str


def _rgb(value):
    return type(value) is list and len(value) == 3 and all(_whole(c, 0, 255) for c in value)


def _color(value):
    if type(value) is not dict:
        return False
    if set(value) == {"rgb"}:
        return _rgb(value["rgb"])
    return value.get("white") is True and set(value) <= {"white", "kelvin"} and _maybe(_whole, value.get("kelvin"), 1000, 12000)


def _look(value):
    """A state with its time: what was asked, or what a lamp said."""
    return (type(value) is dict and set(value) <= {"on", "brightness", "color", "at"} and type(value.get("on")) is bool
            and _maybe(_whole, value.get("brightness"), 1, 255) and _maybe(_color, value.get("color")) and _time(value.get("at")))


def _stats(value):
    names = {"rssi", "heardAt", "queries", "answered", "rate", "at"}        # older settings do not have the others
    return (type(value) is dict and names <= set(value) <= names | {"silent", "missed", "key", "direct", "relay", "replyMs", "board", "firmware", "restarted"} and _time(value["at"]) and type(value.get("restarted", False)) is bool and _maybe(_time, value["heardAt"])
            and _maybe(lambda v: type(v) is list and len(v) == 2 and all(map(_time, v)), value.get("silent"))
            and _maybe(_whole, value.get("key"), 0, 255) and _maybe(_whole, value.get("missed"), 0, 10**12) and all(_maybe(_text, value.get(n)) for n in ("board", "firmware"))
            and all(_maybe(lambda v: type(v) is list and len(v) == 2 and all(_whole(i, 0, 10**9) for i in v), value.get(n)) for n in ("direct", "relay"))
            and _maybe(lambda v: type(v) is list and len(v) == 3 and all(_whole(i, -200, 200) for i in v), value["rssi"])
            and _maybe(lambda v: type(v) is list and len(v) == 3 and all(_whole(i, 0, 10**6) for i in v), value.get("replyMs"))
            and all(_maybe(_whole, value[n], 0, 10**12) for n in ("queries", "answered", "rate")))


def good_place(value):
    return type(value) is dict and set(value) == {"x", "y"} and all(type(v) in (int, float) and 0 <= v <= 1 for v in value.values())


def good_spot(value):
    """A latitude and a longitude that a web map can show."""
    return (type(value) is dict and set(value) == {"lat", "lon"} and all(type(v) in (int, float) for v in value.values())
            and -85.05 <= value["lat"] <= 85.05 and -180 <= value["lon"] <= 180)


def _info(value):
    names = {"type", "version", "caps", "group", "at"}
    return (type(value) is dict and set(value) == names and _time(value["at"]) and _maybe(_text, value["version"])
            and _maybe(_text, value["caps"]) and all(_maybe(_whole, value[n], 0, 10**9) for n in ("type", "group")))


def _report(value):
    """What a bridge last told of a lamp (esphome.fastcon_lamp_report)."""
    names = {"verdict", "signal", "best", "by", "questions", "answers", "heardAt", "at"}
    # known: only there, and then false, while the bridge has neither heard nor commanded the lamp since its start.
    return (type(value) is dict and set(value) - {"known"} == names and value.get("known", False) is False
            and value["verdict"] in VERDICTS and value["by"] in ("this", "other") and _time(value["at"])
            and _maybe(_time, value["heardAt"]) and all(_maybe(_whole, value[n], -200, 0) for n in ("signal", "best"))
            and all(_maybe(_whole, value[n], 0, 10**12) for n in ("questions", "answers")))


def good_entity(value):
    """Which lamps a light of a bridge stands for (esphome.fastcon_light_entity). from, why: which bridge sends for it (sender.py); older firmware does not say it."""
    return (type(value) is dict and {"group", "lights"} <= set(value) <= {"group", "lights", "from", "why"} and value.get("from") in (None, *sender.ROUTES)
            and value.get("why") in (None, *sender.WHY) and type(value["group"]) is bool and type(value["lights"]) is list
            and 1 <= len(value["lights"]) <= MEMBERS_MAX and all(_whole(i, 1, 255) for i in value["lights"])
            and len(set(value["lights"])) == len(value["lights"]) and (value["group"] or len(value["lights"]) == 1))


def _running(value):
    """An effect that the add-on started, with the look to go back to (Hub.running)."""
    return (type(value) is dict and set(value) == {"preset", "speed", "at", "look"} and _text(value["preset"]) and value["preset"] in PRESETS
            and _whole(value["speed"], 1, SPEED_MAX) and _time(value["at"])
            and (value["look"] is None or type(value["look"]) is dict and "at" not in value["look"] and _look({**value["look"], "at": 0})))


def _slot(value):
    """What a lamp slot held, to bring it back (removal.py). key: the number of the key, never the key. None: the bridge does not have that one any more."""
    return (type(value) is dict and set(value) == {"type", "key", "name", "at"} and _text(value["type"]) and value["type"] in SLOT_TYPES and _maybe(_whole, value["key"], 0, 255)
            and _text(value["name"]) and len(value["name"]) <= 300 and _time(value["at"]))


def _removed(value):
    """of: what stands for the lamp. Everything that was removed with it has the same. slot: only for a lamp that left a lamp slot. number, where: of a light of the
    configuration, its lamp number and the ID of its bridge, if the number was known."""
    return (type(value) is dict and {"of", "name", "bridge", "uid"} <= set(value) <= {"of", "name", "bridge", "uid", "slot", "number", "where"} and ("slot" not in value or _slot(value["slot"]))
            and ("number" in value) == ("where" in value) and _whole(value.get("number", 1), 1, 255) and _text(value.get("where", "")) and len(value.get("where", "")) <= 600 and all(_text(value[k]) and len(value[k]) <= 300 for k in ("of", "name", "bridge"))
            and _maybe(lambda v: _text(v) and len(v) <= 600, value["uid"]))


def _later(value):
    return (type(value) is dict and set(value) == {"mac", "node", "lights"} and _maybe(identity.good_mac, value["mac"]) and _maybe(lambda v: _text(v) and len(v) <= 255, value["node"])
            and type(value["lights"]) is dict and all(identity.good_light(k) and _maybe(identity.good_ref, v) for k, v in value["lights"].items()))


def _keyed(value):
    return type(value) is dict and value.keys() == {"networks", "firmware", "left"} and all(type(v) is list for v in value.values()) and 1 <= len(value["networks"]) <= 4 \
        and all(type(i) is str and re.fullmatch(r"[0-9a-f]{8}", i) for i in value["networks"]) and len(value["firmware"]) == 2 and all(_maybe(_text, v) for v in value["firmware"]) \
        and all(_whole(n, 1, 255) for n in value["left"])


def _first(value):
    def network(v):
        return type(v) is str and re.fullmatch(r"[0-9a-f]{8}", v) is not None
    return (type(value) is dict and {"network", "has"} <= value.keys() <= {"network", "has", "made", "old", "lost"} and network(value["network"]) and type(value["has"]) is bool
            and ("old" not in value or network(value["old"]) and not value["has"]) and type(value.get("made", [])) is list and all(map(network, value.get("made", [])))
            and type(value.get("lost", [])) is list and all(_whole(n, 1, 255) for n in value.get("lost", [])))


ENTRY = {"first": _first, "bridges": lambda v: v in ("added", "waiting", "removed"), "keyed": _keyed, "typed": lambda v: type(v) is int and v == 1, "numbers": lambda v: _whole(v, 1, 255), "kinds": lambda v: v in ("lamp", "group"), "prefixes": _text, "nodes": lambda v: type(v) is str and re.fullmatch(r"[a-z0-9_]{1,63}", v) is not None, "partners": _text, "stats": _stats, "info": _info,
         "replies": lambda v: _look(v) and len(v) == 4, "asked": _look, "reports": _report, "earlier": _time, "entities": good_entity,
         "running": _running, "lengths": lambda v: _whole(v, 1, 86_400), "bluetooth": _text, "same": lambda v: v in ("same", "not"), "pins": _time, "chosen": _time, "places": good_place,
         "ground": good_spot, "moved": _time, "imagery": imagery.good_source, "removed": _removed, "later": _later}


REMOVED_KEY = re.compile(rf"light:{identity.LIGHT}|slot:[^/]+/{NUMBER}|saved:[^/]+/{NUMBER}", re.A)
KEY = {"removed": lambda k: REMOVED_KEY.fullmatch(k) is not None}


def clean(saved):
    """(the good entries of saved settings, how many were left out). Whatever is in the file, the rest of the add-on can rely on it."""
    data, bad = {k: type(v)() for k, v in EMPTY.items()}, 0
    if type(saved) is not dict:
        return data, 1
    for key, empty in EMPTY.items():
        entries = saved.get(key, empty)
        if type(entries) is not type(empty):
            bad += 1
        elif key == "order":
            data[key] = list(dict.fromkeys(i for i in entries if type(i) is str))
            bad += len(entries) - len(data[key])
        else:
            data[key] = {k: v for k, v in entries.items() if type(k) is str and (key not in KEY or KEY[key](k)) and _hashable(v) and ENTRY[key](v)}
            bad += len(entries) - len(data[key])
    return data, bad


def _hashable(value):
    return type(value) in (int, str, dict)


class Store:
    def __init__(self, path=None):
        """path None: keep everything in memory only."""
        self.path = pathlib.Path(path) if path else None
        self.data = {k: type(v)() for k, v in EMPTY.items()}
        self.dirty = False
        if self.path and self.path.exists():
            try:
                self.load(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, ValueError, RecursionError) as err:
                # Keep the unreadable file for a look, and go on without it.
                LOG.warning("saved settings cannot be read (%s); starting with none", type(err).__name__)
                try:
                    os.replace(self.path, self.path.with_suffix(".unreadable"))
                except OSError:
                    pass

    def load(self, saved):
        self.data, bad = clean(saved)
        if bad:
            LOG.warning("left out %d saved entries that make no sense", bad)

    def __getitem__(self, key):
        return self.data[key]

    def save(self):
        """Whether it worked. If not, it stays marked as not saved and is tried again."""
        self.dirty = True
        if self.path:
            new = self.path.with_suffix(".new")
            try:
                new.unlink(missing_ok=True)              # like the networks: only the add-on can read it
                with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
                    file.write(json.dumps(self.data))
                os.replace(new, self.path)
            except OSError as err:
                LOG.warning("settings cannot be saved: %s", type(err).__name__)
                return False
        self.dirty = False
        return True
