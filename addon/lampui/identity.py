# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Recognizes the same bridges and lights in another Home Assistant, which gives all of them new IDs.

A bridge is known by its ID, else by its hardware address, else by its node name if only one bridge has that on both sides. A light is known by its bridge
and by what names it there (world.light_ref), else by its entity ID there. Whatever fits twice is not recognized: nobody gets the settings of another one.

The hardware address is in the config file and in saved.json only. It never gets into an export without keys, a support bundle or a log.
"""
import re
from collections import Counter

from .world import bluetooth_lamp, light_ref, slug

PARKED = "later:"            # start of the ID that the settings of a light have until it is recognized: its entity ID can be another light's here
LIGHT = r"(?:later:[^\n]*/)?light\.[a-z0-9_]+"      # its ID, or the one until it is recognized
OWN = ""                     # stands for this computer's Bluetooth in place of a bridge: the lights of a saved network are the same at any device


def hardware(device):
    """The hardware addresses of a device of Home Assistant: 12 hex digits each, without colons."""
    found = (re.sub("[:-]", "", str(c[1])).lower() for c in device.get("connections") or () if isinstance(c, (list, tuple)) and len(c) == 2 and c[0] == "mac")
    return {m for m in found if good_mac(m)}


def good_mac(value):
    return type(value) is str and re.fullmatch(r"(?!0{12})[0-9a-f]{12}", value) is not None


def good_light(value):
    return len(value) <= 600 and re.fullmatch(LIGHT, value) is not None


def good_ref(value):
    """What names a light at its bridge, or a lamp of a saved network."""
    return type(value) is list and len(value) == 3 and value[0] in ("id", "name", "own") and all(type(v) is str and len(v) <= 300 for v in value)


def bridge_facts(there, bridge):
    device = there.bridges[bridge]
    return {"mac": min(hardware(device), default=None), "node": (there.prefix.get(bridge) or slug(device.get("name")) or None) if not there.own_radio(bridge) else None}


def light_facts(there, light):
    """(its bridge, what names it there or None)"""
    entity = there.entity(light)
    if own := bluetooth_lamp(there.bluetooth.get(light)):
        return OWN, ["own", own[0], str(own[1])]
    ref = there._ref(entity, entity.get("sub_device") or there.bridges[entity["device_id"]])
    return entity["device_id"], list(ref) if ref and good_ref(list(ref)) else None


def bridges(old, there):
    """{ID in the file: ID here}, without those that are not recognized. old: {ID: {"mac", "node"}}. there: a World in which every bridge counts."""
    here = {b: {"mac": hardware(d), "node": bridge_facts(there, b)["node"]} for b, d in there.bridges.items()}
    found = {b: b for b in old if b in here}
    for fits in (lambda a, b: a["mac"] in b["mac"], lambda a, b: a["node"] is not None and a["node"] == b["node"]):
        # Counted among all, also those that are recognized already: a name that two bridges have says nothing.
        pairs = [(a, b) for a in old for b in here if fits(old[a], here[b])]
        left, right = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
        found |= {a: b for a, b in pairs if left[a] == right[b] == 1 and a not in found and b not in found.values()}
    return found


def _same(a, b):
    """Whether two refs name one light. Home Assistant turns object IDs into names one day: an object ID is made from the name."""
    if a is None or b is None or a[1] != b[1]:
        return False
    return a == b if a[0] == b[0] else "own" not in (a[0], b[0]) and slug(a[2]) == slug(b[2]) != ""


def lights(old, known, there):
    """{ID in the file: ID here}, without those that are not recognized. old: {ID: {"bridge", "ref"}}. known: what bridges() says."""
    facts = {i: light_facts(there, i) for i in there.every}
    at = lambda b: OWN if b == OWN else known.get(b)
    found, named = {}, {}
    for light, entry in old.items():
        mine = {i: ref for i, (b, ref) in facts.items() if b == at(entry["bridge"])}
        fits = [i for i, ref in mine.items() if _same(entry["ref"], ref)]
        name = light.removeprefix(f"{PARKED}{entry['bridge']}/")
        if len(fits) > 1 and name in fits:
            fits = [name]
        if len(fits) == 1:
            found[light] = fits[0]
        elif not fits and name in mine and (entry["ref"] is None or mine[name] is None or at(entry["bridge"]) == entry["bridge"]):     # the same Home Assistant: its IDs count
            named[light] = name
    twice = Counter(found.values())
    return {a: b for a, b in found.items() if twice[b] == 1} | {a: b for a, b in named.items() if b not in twice}


def parked(bridge, light):
    return light if light.startswith(PARKED) else f"{PARKED}{bridge}/{light}"


def mentioned(tables):
    """The lights that these tables of the store are about."""
    found = {*tables["order"], *(i for k in tables["same"] for i in k.split("|")), *(k.partition(":")[2] for k in tables["removed"] if k.startswith("light:"))}
    found = found.union(*(tables[t] for t in ("numbers", "kinds", "pins", "places", "ground")), (e["of"] for e in tables["removed"].values()))
    return {i for i in found if i.startswith(("light.", PARKED))}


def _removed_key(key, new):
    what, _, rest = key.partition(":")
    bridge, slash, number = rest.rpartition("/")
    return f"light:{new.get(rest, rest)}" if what == "light" else f"slot:{new.get(bridge, bridge)}{slash}{number}" if what == "slot" else key


def rename(tables, new):
    """Gives lights and bridges in these tables of the store their other IDs: {old: new}. What is there under the new one already stays as it is."""
    def move(table, key_of, value_of=lambda v: v):
        before = dict(table)
        table.clear()
        table.update({k: v for k, v in before.items() if key_of(k) == k})
        for key, value in before.items():
            table.setdefault(key_of(key), value_of(value))
    whole = lambda i: new.get(i, i)
    stays = {i for i in tables["order"] if whole(i) == i}
    tables["order"][:] = dict.fromkeys(w for i in tables["order"] if (w := whole(i)) == i or w not in stays)
    for name in ("numbers", "kinds", "prefixes", "pins", "places", "ground", "moved", "keyed", "first"):
        if name in tables:                       # the last two are not in a file
            move(tables[name], whole)
    move(tables["same"], lambda k: "|".join(sorted(map(whole, k.split("|")))))
    move(tables["removed"], lambda k: _removed_key(k, new), lambda e: {**e, **({"where": whole(e["where"])} if "where" in e else {}), "of": _removed_key(e["of"], new) if e["of"].startswith("slot:") else whole(e["of"])})
