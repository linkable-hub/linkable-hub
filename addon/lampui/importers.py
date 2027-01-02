# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""What the import page can read, and what happens with it until the user has said yes.

To add another source, write a function that takes the text of the file and returns a list of networks, and put it in READERS:

    [{"label": "Garden",                     # shown as the suggested name
      "key": "1234abcd",                     # 8 hex digits, or None
      "key_present": True,                   # there was one, even if it was not usable
      "lights": [{"light_id": 1, "name": "Porch", "light_type": "rgbw", "type_code": 43169,
                  "device_id": "020000000001", "group": 1}],     # all but light_id and name may be None
      "groups": {1: "Path"},
      "skipped": [(None, "Plug", "socket, not a light")]}]       # (number or None, name, reason)

A reader that knows more may add "id" (of the network), "lamps" (networks.Lamp), "removed" and "unsure" (as in networks.Network), and "key_left_out".

It raises exporting.NotMine if the text is for another reader, and brmesh.ExportError if it cannot be read. The text comes from outside: check everything, never repeat it in an error
or in the log. Put names through brmesh.clean_name(). The importer for Zoft123's add-on goes here (addon/DOCS.md, "Import").
"""
import secrets
import time

from . import brmesh, exporting
from .networks import MAX_NAME, Lamp, differences
from .pairing import LIGHT_TEXT, kind_text

READERS = (exporting.parse, brmesh.parse_export)
MAX_TEXT = 1024 * 1024           # a real export is a few kB
KEEP_S = 15 * 60
KEEP = 4                         # previews that wait for a yes


def read(text, password=None):
    """The networks in the text. Raises brmesh.ExportError with a text for the user, NeedsPassword if there is one and it was not told."""
    problem, text = None, text.removeprefix("\ufeff")
    for reader in READERS:
        try:
            meshes = reader(text, password) if reader is exporting.parse else reader(text)
            exporting.check_size(len(meshes), sum(len(m["lights"]) for m in meshes))
            return meshes
        except exporting.NotMine:
            pass
        except brmesh.ExportError as err:
            problem = problem or err
            if reader is exporting.parse:    # it is this add-on's file, so no other reader has anything to say
                break
    raise problem


def lamps_of(mesh):
    if "lamps" in mesh:
        return mesh["lamps"]
    return [Lamp(l["light_id"], l["name"], l["light_type"], l["type_code"] if l["type_code"] in range(65536) else None, l["device_id"],
                 (l["group"],) if l["group"] else ()) for l in mesh["lights"]]


def key_of(mesh):
    return bytes.fromhex(mesh["key"]) if mesh["key"] else None


def block(lamps):
    """The `light:` part of an ESPHome configuration for these lamps."""
    return brmesh.render_yaml([{"label": "", "skipped": [], "lights": [
        {"light_id": l.number, "name": brmesh.clean_name(l.name, l.number), "type_code": l.type, "light_type": l.light_type} for l in lamps]}])


class Waiting:
    """What was read and not saved yet. In memory only, and the page gets just a summary, without the key."""

    def __init__(self):
        self.items = {}

    def put(self, meshes):
        self._tidy()
        while len(self.items) >= KEEP:
            self.items.pop(next(iter(self.items)))
        ticket = secrets.token_hex(16)
        self.items[ticket] = time.monotonic(), meshes
        return ticket

    def get(self, ticket):
        self._tidy()
        return self.items[ticket][1] if type(ticket) is str and ticket in self.items else None

    def done(self, ticket):
        self.items.pop(ticket, None)

    def _tidy(self):
        now = time.monotonic()
        self.items = {k: v for k, v in self.items.items() if now - v[0] < KEEP_S}


def same_network(networks, mesh):
    """The network with the same key. If one side does not tell a key: the one with the same ID."""
    there = networks.by_key(key_of(mesh)) or networks.get(mesh.get("id"))
    return there if there and (there.key == key_of(mesh) or None in (there.key, key_of(mesh))) else None


def targets(networks, mesh, bridges=()):
    """Where this can be saved: the network that is the same, or else a new one or one whose key is not known.
    stays: what the user has to know first, and may decide per lamp. bridges: the IDs that Home Assistant knows."""
    lamps, same = lamps_of(mesh), same_network(networks, mesh)
    places = [same] if same else [None, *(n for n in networks.all() if not n.key)]
    theirs = {l.number: l for l in lamps}
    return [{"id": n and n.id, "name": n.name if n else mesh["label"][:MAX_NAME], "stays": [
        {"number": d.number, "kind": d.kind, "saved": d.saved and d.saved.name, "savedNumber": d.saved and d.saved.number, "fields": list(d.fields),
         "effects": [list(e) for e in d.effects], **({} if d.kind == "same" else {
             "savedAbout": d.saved and _about(d.saved, n.groups, d), "theirAbout": _about(theirs[d.number], mesh["groups"], d)})}
        for d in differences(n, lamps, bridges)] if n else [],
        "groups": [{"number": g, "saved": n.groups[g], "name": name} for g, name in mesh["groups"].items() if n.groups.get(g, name) != name] if n else [],
        } for n in places]


def _about(lamp, groups, d):
    """What tells two lamps apart, in words. Of a device ID only the end, as on the page that pairs lamps."""
    kind = kind_text(lamp.type) or LIGHT_TEXT.get(lamp.light_type) or "Kind not known"
    if "type" in d.fields and lamp.type is not None:
        kind += f" (type {lamp.type})"
    return ", ".join([kind, " and ".join(groups.get(g, f"Group {g}") for g in lamp.groups) or "no group",
                      *([f"ID ends in {lamp.device_id[-4:]}"] if lamp.device_id and not d.same else [])])


def keeps_other(target, take):
    """The numbers of the file that do not mean the same lamp here, since the user keeps what is saved."""
    return {s["number"] for s in target["stays"] if s["kind"] not in ("same", "changed") and s["number"] not in take}


def matches(world, store, mesh):
    """Lights in Home Assistant that go with these lamps: by the number the add-on has already, or else by the very same name.
    A name counts only if one lamp and one light without a number have it, since Home Assistant does not know lamp numbers."""
    if world is None:
        return []
    found, names, lights = [], {}, {}
    for light in mesh["lights"]:
        names.setdefault(light["name"].casefold(), []).append(light)
    numbered = {}
    for entity_id in world.lamps:
        if world.kind(entity_id, store) == "group" or entity_id in world.bluetooth:      # those of this computer's Bluetooth come from the saved lamps
            continue
        number = world.number(entity_id, store)
        if number:
            numbered.setdefault(number, []).append(entity_id)
        else:
            lights.setdefault(world.lamp_name(entity_id).casefold(), []).append(entity_id)
    for light in mesh["lights"]:
        number = light["light_id"]
        for entity_id in numbered.get(number, []):
            found.append({"number": number, "light": entity_id, "lightName": world.lamp_name(entity_id), "by": "number"})
        name = light["name"].casefold()
        if len(names[name]) == 1 and len(lights.get(name, [])) == 1 and not world.number_taken(lights[name][0], number, store):
            found.append({"number": number, "light": lights[name][0], "lightName": world.lamp_name(lights[name][0]), "by": "name"})
    return found
