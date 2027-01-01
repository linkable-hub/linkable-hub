# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The add-on's own export file: write it, and read it for the import page. The format is described in docs/NETWORKS_FILE.md.

The file holds the keys, so its text must never get into a log, an error message or an address.
"""
import base64
import binascii
import hashlib
import json
import os
import re
import time
import unicodedata
from datetime import datetime, timezone

from . import brmesh, version
from .networks import LAMP_STATES, LIGHT_TYPES, MAX_NETWORKS, Change, KeyNumbers, Lamp, Removed, Unsure

FORMAT = "linkable-hub-networks"
BACKUP = "linkable-hub-backup"             # backup.py
VERSION = 1
MAX_TEXT = 1024 * 1024
# scrypt's cost: 32 MB and well under a second on a small computer, with passwords that are not short. A file with other numbers is refused:
# they come from outside and could ask for all the memory there is.
COST = {"n": 2**15, "r": 8, "p": 3}
MIN_PASSWORD, MAX_PASSWORD = 10, 200
MAX_AT = 10**14
ADDRESS = re.compile(r"(?<![0-9a-f])[0-9a-f]{2}(?:[\W_]?[0-9a-f]{2}){5}(?![0-9a-f])", re.IGNORECASE)      # a Bluetooth address, however it is typed
MAX_ENTRIES = 2000                           # lamps and reserved numbers of all networks together


class NotMine(brmesh.ExportError):
    """This text is something else, maybe for another reader."""


class NeedsPassword(brmesh.ExportError):
    pass


class TooLarge(Exception):
    pass


# -- writing -----------------------------------------------------------------------------------------------------------

def write(networks, bridge_name, keys=True, password=None, secret=()):
    """The text of the file. bridge_name: what a bridge is called now, or None. keys False: leaves out the keys and all device IDs, also where
    they are part of a name. secret: the keys of the networks that are not in the file, since a name can have one of those too."""
    # The keys, however somebody typed them: with capitals, spaces, colons or dashes.
    typed = re.compile("|".join(r"[\W_]*".join(k.hex()) for k in {*(k for n in networks for k in n.keys), *secret}) or r"(?!)", re.IGNORECASE)

    def no_address(found):                   # with a key in it: what is left of the address would tell where the key was
        return "(address removed)" if typed.search(found[0]) else found[0]

    def clean(name):                         # a name can have a key or an address in it, which is not for a problem report
        return name if keys or name is None else brmesh.clean_name(typed.sub("(key removed)", ADDRESS.sub(no_address, name)), None)

    def bridge(value):
        if value is None:
            return None
        return {**({"id": value} if keys else {}), "name": clean(bridge_name(value))}

    def lamp(l):
        return {"number": l.number, "name": clean(l.name), "light_type": l.light_type, "type": l.type, **({"device_id": l.device_id} if keys else {}),
                "groups": list(l.groups), "bridge": bridge(l.bridge)}

    def change(c):
        """The network has two keys right now."""
        lamps = [{"number": n, "state": s} for n, s in sorted(c.lamps.items())]
        return {**({"key": c.key.hex()} if keys else {}), "started_at": c.at, "back": c.back, "ending": c.ending, "lamps": lamps, "bridges": [
            {**bridge(b), "old_number": x.old, "new_number": x.new, "done": x.done, "left_out": x.out} for b, x in c.bridges.items()]}

    if sum(len(n.lamps) + len(n.removed) + len(n.unsure) for n in networks) > MAX_ENTRIES:
        raise TooLarge
    data = {"format": FORMAT, "version": VERSION, "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "created_by": f"LinkaBLE Hub add-on {version()}", "keys": keys, "networks": [{
                "id": n.id, "name": clean(n.name), **({"key": n.key.hex() if n.key else None} if keys else {"key_saved": n.key is not None}),
                **({"key_change": change(n.change)} if n.change else {}),
                "lamps": [lamp(l) for l in n.lamps], "groups": [{"number": k, "name": clean(v)} for k, v in sorted(n.groups.items())],
                "reserved": [*({"reason": "removed", "removed_at": r.at, **({"other_key": True} if r.other_key else {}), **lamp(r.lamp)} for _, r in sorted(n.removed.items())),
                             *({"reason": "pairing_unclear", "number": k, **({"device_id": u.device_id} if keys else {}), "bridge": bridge(u.bridge)}
                               for k, u in sorted(n.unsure.items()))]} for n in networks]}
    text = json.dumps(data, indent=1)
    if password is not None:
        text = json.dumps(locked(text, password), indent=1)
    if len(text) > MAX_TEXT:
        raise TooLarge
    return text


def _b64(raw):
    return base64.b64encode(raw).decode()


def _cipher(password, salt):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    # The same letters can come in two forms, depending on the keyboard.
    secret = unicodedata.normalize("NFC", password).encode("utf-8", "surrogatepass")
    return AESGCM(hashlib.scrypt(secret, salt=salt, dklen=32, maxmem=64 * 1024 * 1024, **COST))


def _seal(kind, number):
    """What the encryption covers besides the content, so that it is never taken for something else."""
    return f"{kind}/{number}".encode()


def locked(text, password, kind=FORMAT, number=VERSION):
    """The envelope of a file with a password. backup.py uses the same one."""
    salt, nonce = os.urandom(16), os.urandom(12)
    return {"format": kind, "version": number, "protected": {
        "kdf": "scrypt", **COST, "salt": _b64(salt), "cipher": "aes-256-gcm", "nonce": _b64(nonce),
        "data": _b64(_cipher(password, salt).encrypt(nonce, text.encode(), _seal(kind, number)))}}


# -- reading -----------------------------------------------------------------------------------------------------------

def _bad():
    return brmesh.ExportError("this file is damaged or was changed: it cannot be read")


def check_size(networks, entries):
    if networks > MAX_NETWORKS or entries > MAX_ENTRIES:
        raise brmesh.ExportError(f"this file is too large: at most {MAX_NETWORKS} networks and {MAX_ENTRIES} lamps fit in")


def _need(good):
    if not good:
        raise _bad()


def read_object(text, kind=FORMAT):
    """The JSON object in the text if it is a file of this kind, or None."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return data if type(data) is dict and data.get("format") == kind else None


def parse(text, password=None):
    """A reader for importers.py."""
    data = read_object(text)
    if data is None and read_object(text, BACKUP):
        raise brmesh.ExportError("this is a full backup. Open it under Bridges, Restore a backup")
    if data is None:
        raise NotMine("not an export of this add-on")
    number = data.get("version")
    _need(type(number) is int and number >= 1)
    if number > VERSION:
        raise brmesh.ExportError("this file is from a newer version of the add-on. Update the add-on first")
    if "protected" in data:
        data = read_object(unlock(data["protected"], password))
        _need(data is not None and data.get("version") == VERSION and "protected" not in data)
    networks = data.get("networks")
    _need(type(networks) is list and networks)
    check_size(len(networks), sum(len(n[k]) for n in networks if type(n) is dict for k in ("lamps", "reserved") if type(n.get(k)) is list))
    meshes = [_network(n) for n in networks]
    for there in ([m["id"] for m in meshes if m["id"]], [k for m in meshes for k in (m["key"], m["change"] and m["change"].key.hex()) if k]):
        _need(len(set(there)) == len(there))         # the same network twice
    return meshes


def unlock(box, password, kind=FORMAT, number=VERSION):
    from cryptography.exceptions import InvalidTag
    _need(type(box) is dict and box.get("kdf") == "scrypt" and box.get("cipher") == "aes-256-gcm")
    _need(all(type(box.get(k)) is int and box[k] == v for k, v in COST.items()))
    try:
        salt, nonce, data = (base64.b64decode(box[k], validate=True) for k in ("salt", "nonce", "data"))
    except (KeyError, TypeError, binascii.Error, ValueError):
        raise _bad() from None
    _need(len(salt) == 16 and len(nonce) == 12 and len(data) > 16)
    if password is None:
        raise NeedsPassword("this file is protected with a password")
    try:
        return _cipher(password, salt).decrypt(nonce, data, _seal(kind, number)).decode()
    except UnicodeDecodeError:
        raise _bad() from None
    except InvalidTag:
        raise brmesh.ExportError("the password is wrong, or the file was changed") from None


def _whole(value, low, high):
    _need(type(value) is int and low <= value <= high)
    return value


def _name(value, number=None):
    _need(type(value) is str)
    clean = brmesh.clean_name(value, number)
    return value if value.strip() == clean and len(value) <= 64 else clean


def _hex(value, digits):
    _need(value is None or (type(value) is str and re.fullmatch(f"[0-9a-f]{{{digits}}}", value) and (digits != 12 or value.strip("0"))))
    return value


def _bridge(value):
    """Only Home Assistant's ID counts: the name is for people."""
    if value is None:
        return None
    _need(type(value) is dict)
    there = value.get("id")
    _need(there is None or (type(there) is str and 0 < len(there) <= 255))
    return there


def _list(value, most=255):
    _need(type(value) is list and len(value) <= most and all(type(v) is dict for v in value))
    return value


def _lamp(value):
    number, kind, groups = _whole(value.get("number"), 1, 255), value.get("type"), value.get("groups", [])
    light_type = value.get("light_type")
    _need(light_type is None or (type(light_type) is str and light_type in LIGHT_TYPES))
    _need(type(groups) is list and len(groups) <= 255)
    return Lamp(number, _name(value.get("name"), number), light_type, None if kind is None else _whole(kind, 0, 65535),
                _hex(value.get("device_id"), 12), tuple(_whole(g, 1, 255) for g in groups), _bridge(value.get("bridge")))


def _change(value, numbers):
    """None also for a file without keys: there it is only for people."""
    if value is None:
        return None
    _need(type(value) is dict)
    key = _hex(value.get("key"), 8)
    if key is None:
        return None
    _need(key.strip("0") and all(type(value.get(k)) is bool for k in ("back", "ending")))
    lamps, bridges = {}, {}
    for l in _list(value.get("lamps")):
        _need(type(l.get("state")) is str and l["state"] in LAMP_STATES)
        lamps[_whole(l.get("number"), 1, 255)] = l["state"]
    for b in _list(value.get("bridges")):
        old, new = (None if b.get(k) is None else _whole(b[k], 1, 255) for k in ("old_number", "new_number"))
        _need((old is None) is (new is None) and (old is None or old != new) and type(b.get("done")) is bool and type(b.get("left_out")) is bool)
        if _bridge(b):
            bridges[_bridge(b)] = KeyNumbers(old, new, None, b["done"], b["left_out"])     # only read: networks.py finds out for itself
    _need(set(lamps) <= numbers)
    return Change(bytes.fromhex(key), _whole(value.get("started_at"), 0, MAX_AT), lamps, bridges, True, value["back"], value["ending"], own=False)


def _network(value):
    _need(type(value) is dict)
    lamps = [_lamp(l) for l in _list(value.get("lamps"))]
    groups = {_whole(g.get("number"), 1, 255): _name(g.get("name")) for g in _list(value.get("groups", []))}
    removed, unsure = {}, {}
    for r in _list(value.get("reserved", []), 2 * 255):
        number = _whole(r.get("number"), 1, 255)
        if r.get("reason") == "removed":
            _need(number not in removed)
            removed[number] = Removed(_lamp(r), _whole(r.get("removed_at", int(time.time() * 1000)), 0, MAX_AT), r.get("other_key") is True)
        else:
            _need(r.get("reason") == "pairing_unclear" and number not in unsure)
            unsure[number] = Unsure(_hex(r.get("device_id"), 12), _bridge(r.get("bridge")))
    numbers = {l.number for l in lamps}
    _need(len(numbers) == len(lamps) and not numbers & set(removed))
    key, change = _hex(value.get("key"), 8), _change(value.get("key_change"), numbers | set(removed))
    _need(change is None or key and change.key.hex() != key)
    return {"change": change, "id": _hex(value.get("id"), 8), "label": _name(value.get("name")), "key": key, "key_present": key is not None, "key_left_out": key is None and value.get("key_saved") is True,
            "lamps": lamps, "removed": removed, "unsure": unsure, "groups": groups, "skipped": [], "lights": [
                {"light_id": l.number, "name": l.name, "light_type": l.light_type, "type_code": l.type, "device_id": l.device_id,
                 "group": l.groups[0] if l.groups else None} for l in lamps]}
