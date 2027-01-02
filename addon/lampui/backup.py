# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The full backup of what the add-on keeps: write it, and read it again. docs/NETWORKS_FILE.md describes the format.

The file holds the keys, as an export of the networks does (exporting.py), so its text must never get into a log, an error message or an address.
Reading takes nothing on trust: the file may be damaged, changed or somebody else's.
"""
import base64
import binascii
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import brmesh, identity, picture, version
from .exporting import BACKUP, NeedsPassword, TooLarge, locked, read_object, unlock
from .networks import VERSION as NETWORKS_VERSION, from_backup, saved_form
from .store import clean

VERSION = 1
MAX_TEXT = 16 * 1024 * 1024      # the largest picture takes 7 MB of it with a password
MAX_ENTRIES = 5000               # of one table: far more than a home has, and the page still opens quickly
MAX_BRIDGES = 256                # as many as can be added at once
MAX_ID, MAX_VALUE = 600, 255     # two entity IDs have room in one ID; an address of a map service has its own limit (imagery.py)
# What only the user can tell. The rest of saved.json is what bridges and lamps told: they tell it again, and by then it may have changed.
MINE = ("order", "numbers", "kinds", "prefixes", "same", "pins", "places", "ground", "moved", "imagery", "removed")

__all__ = ["MAX_TEXT", "MINE", "Backup", "NeedsPassword", "TooLarge", "read", "write"]


@dataclass(frozen=True)
class Backup:
    tables: dict                                 # the good entries of MINE
    bad: int                                     # how many entries made no sense and were left out
    networks: list = field(repr=False)
    picture: tuple | None = field(repr=False)    # (JPEG, width, height)
    created: str | None = None
    app: str | None = None                       # the version of the app that made it
    bridges: dict = field(default_factory=dict)  # those the page had: ID -> name, None where the file has no name, "" for this computer's Bluetooth
    marks: dict = field(default_factory=dict, repr=False)        # what they are recognized by: ID -> {"mac", "node"} (identity.py). Files from before have none
    lights: dict = field(default_factory=dict, repr=False)       # the same for the lights of the tables: ID -> {"bridge", "ref"}


def write(saved, networks, jpeg, bridges, marks=None, lights=None, password=None):
    """The text of the file. saved: all tables of the store. bridges: {ID: name or None} of those on the page. marks, lights: see Backup. Raises TooLarge for what read() would refuse."""
    if any(len(saved[k]) > MAX_ENTRIES for k in MINE) or len(bridges) > MAX_BRIDGES or len(lights or ()) > MAX_ENTRIES:
        raise TooLarge
    text = json.dumps({"format": BACKUP, "version": VERSION, "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "created_by": f"LinkaBLE Hub add-on {version()}", "bridges": [{"id": i, "name": name, **(marks or {}).get(i, {})} for i, name in bridges.items()],
                       "lights": lights or {}, "saved": saved, "networks": saved_form(networks),
                       "picture": base64.b64encode(jpeg).decode() if jpeg else None})
    if password is not None:
        text = json.dumps(locked(text, password, BACKUP, VERSION))
    if len(text) > MAX_TEXT:
        raise TooLarge
    return text


def _damaged():
    return brmesh.ExportError("this file is damaged")


def _newer():
    return brmesh.ExportError("this file is from a newer app version. Update the app first")


def _short(table):
    """Without what is too long to be from a home: an ID, or a text."""
    if type(table) is list:
        return [i for i in table if len(i) <= MAX_ID]
    return {k: v for k, v in table.items() if len(k) <= MAX_ID and (type(v) is not str or len(v) <= MAX_VALUE)}


def _created(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def _app(value):
    found = re.fullmatch(r"LinkaBLE Hub add-on ([0-9][0-9A-Za-z.-]{0,29})", value) if type(value) is str else None
    return found and found[1]


def _bridges(data, saved):
    """({ID: name or None}, {ID: what it is recognized by}, how many made no sense). A file from before the list had names only has the table of the store."""
    if "bridges" not in data:
        table = saved.get("bridges")
        rows = [{"id": i, "name": None} for i, how in table.items() if how == "added"] if type(table) is dict else []
    elif type(rows := data["bridges"]) is not list:
        raise _damaged()
    if len(rows) > MAX_BRIDGES:
        raise brmesh.ExportError("this file has too many entries")
    good = [r for r in rows if type(r) is dict and type(r.get("id")) is str and 0 < len(r["id"]) <= MAX_ID]
    return {r["id"]: r["name"] if type(name := r.get("name")) is str and len(name) <= MAX_VALUE and name.isprintable() else None for r in good}, {
        r["id"]: {"mac": r.get("mac") if identity.good_mac(r.get("mac")) else None, "node": node if type(node := r.get("node")) is str and 0 < len(node) <= MAX_VALUE else None}
        for r in good if "mac" in r or "node" in r}, len(rows) - len(good)


def _lights(data, bridges):
    """({ID: {"bridge", "ref"}}, how many made no sense)"""
    rows = data.get("lights", {})
    if type(rows) is not dict:
        raise _damaged()
    if len(rows) > MAX_ENTRIES:
        raise brmesh.ExportError("this file has too many entries")
    good = {i: {"bridge": r["bridge"], "ref": r["ref"]} for i, r in rows.items() if identity.good_light(i) and type(r) is dict and type(r.get("bridge")) is str
            and "ref" in r and (r["ref"] is None or identity.good_ref(r["ref"]))}
    return {i: r for i, r in good.items() if r["bridge"] in bridges or r["bridge"] == identity.OWN}, len(rows) - len(good)


def read(text, password=None):
    """Raises brmesh.ExportError with a text for the user, NeedsPassword if there is one and it was not told."""
    text = text.removeprefix("\ufeff")
    data = read_object(text, BACKUP)
    if data is None:
        raise _damaged() if f'"{BACKUP}"' in text[:200] else brmesh.ExportError("this is not a config of this app")
    number = data.get("version")
    if type(number) is not int or number < 1:
        raise _damaged()
    if number > VERSION:
        raise _newer()
    if "protected" in data:
        data = read_object(unlock(data["protected"], password, BACKUP, number), BACKUP)
        if data is None or data.get("version") != number or "protected" in data:
            raise _damaged()
    saved, jpeg = data.get("saved"), data.get("picture")
    if type(saved) is not dict or jpeg is not None and type(jpeg) is not str:
        raise _damaged()
    if any(type(saved.get(k)) in (dict, list) and len(saved[k]) > MAX_ENTRIES for k in MINE):
        raise brmesh.ExportError("this file has too many entries")
    tables, bad = clean({k: v for k, v in saved.items() if k in MINE})
    tables, all_of_them = {k: _short(tables[k]) for k in MINE}, tables
    bad += sum(len(all_of_them[k]) - len(tables[k]) for k in MINE)
    bridges, marks, more = _bridges(data, saved)
    lights, most = _lights(data, marks)
    bad += more + most
    inside = data.get("networks")
    if type(inside) is dict and type(inside.get("version")) is int and inside["version"] > NETWORKS_VERSION:
        raise _newer()
    try:
        networks = from_backup(inside)
        found = picture.clean(base64.b64decode(jpeg, validate=True)) if jpeg is not None else None
    except (binascii.Error, ValueError, RecursionError):         # also picture.BadPicture. The error itself may quote the file
        raise _damaged() from None
    return Backup(tables, bad, networks, found, _created(data.get("created")), _app(data.get("created_by")), bridges, marks, lights)
