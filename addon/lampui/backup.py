# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The full backup of what the add-on keeps: write it, and read it again. docs/NETWORKS_FILE.md describes the format.

The file holds the keys, as an export of the networks does (exporting.py), so its text must never get into a log, an error message or an address.
Reading takes nothing on trust: the file may be damaged, changed or somebody else's.
"""
import base64
import binascii
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import brmesh, picture, version
from .exporting import BACKUP, FORMAT, NeedsPassword, TooLarge, locked, read_object, unlock
from .networks import from_backup, saved_form
from .store import clean

VERSION = 1
MAX_TEXT = 16 * 1024 * 1024      # the largest picture takes 7 MB of it with a password
# What only the user can tell. The rest of saved.json is what bridges and lamps told: they tell it again, and by then it may have changed.
MINE = ("order", "numbers", "kinds", "prefixes", "same", "pins", "places", "ground", "moved", "imagery")

__all__ = ["MAX_TEXT", "MINE", "Backup", "NeedsPassword", "TooLarge", "read", "write"]


@dataclass(frozen=True)
class Backup:
    tables: dict                                 # the good entries of MINE
    bad: int                                     # how many entries made no sense and were left out
    networks: list = field(repr=False)
    picture: tuple | None = field(repr=False)    # (JPEG, width, height)
    created: str | None = None


def write(saved, networks, jpeg, password=None):
    """The text of the file. saved: all tables of the store."""
    text = json.dumps({"format": BACKUP, "version": VERSION, "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "created_by": f"LinkaBLE Hub add-on {version()}", "saved": saved, "networks": saved_form(networks),
                       "picture": base64.b64encode(jpeg).decode() if jpeg else None})
    if password is not None:
        text = json.dumps(locked(text, password, BACKUP, VERSION))
    if len(text) > MAX_TEXT:
        raise TooLarge
    return text


def _damaged():
    return brmesh.ExportError("this file is damaged or was changed: it cannot be read")


def _created(value):
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def read(text, password=None):
    """Raises brmesh.ExportError with a text for the user, NeedsPassword if there is one and it was not told."""
    text = text.removeprefix("\ufeff")
    data = read_object(text, BACKUP)
    if data is None:
        raise brmesh.ExportError("this file only has networks. Open it under Networks, Import" if read_object(text, FORMAT) else "this is not a backup of this add-on")
    number = data.get("version")
    if type(number) is not int or number < 1:
        raise _damaged()
    if number > VERSION:
        raise brmesh.ExportError("this file is from a newer version of the add-on. Update the add-on first")
    if "protected" in data:
        data = read_object(unlock(data["protected"], password, BACKUP, number), BACKUP)
        if data is None or data.get("version") != number or "protected" in data:
            raise _damaged()
    saved, jpeg = data.get("saved"), data.get("picture")
    if type(saved) is not dict or jpeg is not None and type(jpeg) is not str:
        raise _damaged()
    tables, bad = clean({k: v for k, v in saved.items() if k in MINE})
    try:
        networks = from_backup(data.get("networks"))
        found = picture.clean(base64.b64decode(jpeg, validate=True)) if jpeg is not None else None
    except (binascii.Error, ValueError, RecursionError):         # also picture.BadPicture. The error itself may quote the file
        raise _damaged() from None
    return Backup({k: tables[k] for k in MINE}, bad, networks, found, _created(data.get("created")))
