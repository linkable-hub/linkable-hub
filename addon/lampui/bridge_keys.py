# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Gets the mesh keys that a bridge has, so that the user need not type or import what is in the bridge's firmware already.

Only when the user asks (Hub.ask_keys). The answer goes straight into the saved networks: it is never logged, never on the page and never in an error.
No lamp and no bridge gets anything by this.
"""
import asyncio
import logging
import re
from dataclasses import dataclass, field

import aiohttp

from . import brmesh
from .calls import GET_KEYS, Call, NotReady
from .networks import MAX_NAME, Lamp, NotSaved
from .pairing import ACTIVE, Problem
from .world import FIRMWARE

LOG = logging.getLogger("lampui.bridge_keys")
SLOTS = 4                        # so many keys fit into a bridge


@dataclass(frozen=True)
class Told:
    number: int                  # of the key in this bridge
    key: bytes = field(repr=False)
    lamps: frozenset             # the lamp numbers that the bridge uses it for


def read(answer):
    """([Told], whether the bridge has the placeholder key) from what a bridge answers. The error never quotes it."""
    def good(k):
        return (type(k) is dict and type(k.get("number")) is int and 1 <= k["number"] <= 255 and type(k.get("key")) is str and re.fullmatch(r"(?!0{8})[0-9a-f]{8}", k["key"])
                and type(k.get("lamps")) is list and all(type(n) is int and 1 <= n <= 255 for n in k["lamps"]))
    keys = answer.get("keys") if type(answer) is dict else None
    if type(keys) is not list or len(keys) > SLOTS or not all(map(good, keys)) or type(answer.get("placeholder")) is not bool \
            or len({k["number"] for k in keys}) != len(keys) or len({k["key"] for k in keys}) != len(keys) or len({n for k in keys for n in k["lamps"]}) != sum(len(k["lamps"]) for k in keys):
        raise Problem("The bridge's answer makes no sense. Update its firmware.")
    return [Told(k["number"], bytes.fromhex(k["key"]), frozenset(k["lamps"])) for k in sorted(keys, key=lambda k: k["number"])], answer["placeholder"]


class BridgeKeys:
    def __init__(self, hub):
        self.hub = hub
        self.permit = None       # for the allow-list: the prefix of the bridge that may be asked right now
        self.lock = asyncio.Lock()

    def can(self, bridge):
        there = self.hub.there()
        return bridge in there.prefix and f"{there.prefix[bridge]}_{GET_KEYS}" in there.services

    def view(self):
        """The bridges to offer this for. As far as the add-on knows: only the bridge itself can tell which key it has."""
        there = self.hub.there()
        return [] if self.hub.networks.locked else sorted(({"id": b, "name": there.bridge_name(b)} for b in there.bridges if self.can(b) and not self._known(b)), key=lambda b: b["name"].lower())

    def _known(self, bridge):
        """Whether the saved networks have the keys and the lamps of this bridge: the bridge said so, or has paired a lamp of one with a key."""
        networks, said = self.hub.networks, self.hub.store["keyed"].get(bridge)
        if said and any(a and b and a != b for a, b in zip(said["firmware"], self._firmware(bridge))):
            return False                         # flashed since then, maybe with another key
        mine = [networks.get(i) for i in said["networks"]] if said else [n for n in networks.all() if self._of(n, {bridge})]
        return bool(mine) and all(n and n.key for n in mine) and not self._missing(bridge, mine) - set(said["left"] if said else ())

    def _firmware(self, bridge):
        """[ESPHome's version with the build time, the version of LinkaBLE Hub], None for what nobody says right now."""
        there = self.hub.there()
        return [str(there.bridges[bridge].get("sw_version") or "") or None, there._sensor(bridge, FIRMWARE)[0]]

    def _missing(self, bridge, networks):
        """The numbers of this bridge's lamps that are in none of these networks, as far as the add-on knows them."""
        return set(self._lights(bridge)) - {n for network in networks for n, _ in self.hub.pairing.entries(network)}

    def _of(self, network, bridges):
        """Whether one of these bridges has paired a lamp of this network."""
        return any(x.bridge in bridges for _, x in self.hub.pairing.entries(network))

    def check(self, bridge):
        """Raises why this bridge can't be asked right now."""
        hub, there = self.hub, self.hub.there()
        if bridge not in there.bridges or not self.can(bridge):
            raise Problem("This bridge can't tell its key. Update its firmware.")
        hub.networks.settle()
        if hub.networks.locked:
            raise NotSaved(hub.networks.locked)
        if change := next((n for n in hub.networks.all() if n.change), None):
            raise Problem(f"The key of {change.name} is being changed. Finish that first.")
        if busy := hub.install.busy(bridge):
            raise Problem(busy)
        if there.online(bridge) is not True:
            raise Problem("This bridge is offline.")
        near, session, pending = {bridge, *hub.pairing._reach(bridge)}, hub.pairing.session, hub.networks.pending
        if session and session.state in ACTIVE and session.bridge in near or pending and pending.bridge in near or any(b in there.bridges and hub.pairing._pairs_lamps(b) for b in near):
            raise Problem("This bridge is searching or pairing. Stop that first.")

    async def _ask(self, bridge):
        prefix = self.hub.there().prefix[bridge]
        self.permit = prefix
        try:
            return read(await self.hub.ask_keys(Call("esphome", f"{prefix}_{GET_KEYS}", {})))
        finally:
            self.permit = None

    async def take(self, bridge, chosen):
        """Saves the keys of this bridge. chosen: {key number: ID of a network without a key, or None for a new one}, the answers to what was asked before.
        Returns {"ask": ...} if the user has to say which network a key belongs to. Then nothing is saved."""
        if self.lock.locked():
            raise Problem("A bridge is being asked already.")
        async with self.lock:
            self.check(bridge)
            told = {bridge: await self._ask(bridge)}
            other = self.hub.there().partner(bridge)
            if other and self.can(other) and not self.hub.install.busy(other):
                try:                             # its lamps belong to the same network, if it has the same key
                    told[other] = await self._ask(other)
                except (Problem, NotReady, aiohttp.ClientError, asyncio.TimeoutError):
                    pass
            self.check(bridge)                   # asking took a while
            return self._save(bridge, told, chosen)

    def _save(self, bridge, told, chosen):
        hub, networks = self.hub, self.hub.networks
        keys, placeholder = told[bridge]
        if not keys:
            raise Problem("This bridge only has the placeholder key." if placeholder else "This bridge has no key.")
        homes, question = self._homes(bridge, told, [k for k in keys if not networks.by_key(k.key)], chosen)
        if question:
            return {"ask": question}

        def apply(networks):
            return [self._put(networks, bridge, told, key, homes.get(key.number), len(keys) > 1) for key in keys]
        apply(networks.trial())                  # all of them or none
        done = apply(networks)
        for b, (some, _) in told.items():
            mine = [networks.by_key(k.key) for k in some]
            if mine and all(mine):
                hub.store["keyed"][b] = {"networks": [n.id for n in mine], "firmware": self._firmware(b), "left": sorted(self._missing(b, mine))}
                hub.store.dirty = True
        LOG.info("a bridge told its keys: %d networks were added, %d got their key, %d lamps were added", *(sum(d["what"] == w for d in done) for w in ("new", "filled")),
                 sum(d["lamps"] for d in done))
        left = len(self._missing(bridge, [networks.by_key(k.key) for k in keys]))        # the bridge did not say which key these are on
        return {"networks": done, "left": left + sum(d.pop("left") for d in done)}

    def _put(self, networks, bridge, told, key, home, several):
        saved, lamps = networks.by_key(key.key), self._lamps(told, key.key)
        if there := saved or home and networks.get(home):
            have = {l.number for l in there.lamps}                       # they stay as they are
            kept = {*there.removed, *there.unsure} - have                # not free
            new = [l for l in lamps if l.number not in have | kept]
            if new or not saved:
                networks.merge(there.id, key.key, new)
            return {"name": there.name, "what": "saved" if saved else "filled", "lamps": len(new), "left": sum(l.number in kept for l in lamps)}
        name = self._name(bridge, key.number if several else None)
        networks.add(name, key.key, lamps)
        return {"name": name, "what": "new", "lamps": len(lamps), "left": 0}

    def _homes(self, bridge, told, new, chosen):
        """({key number: ID of the saved network without a key that it belongs to, or None for a new one}, what to ask the user or None).
        Sure is only: the network has a lamp that this bridge has paired, or a linked one with the same keys, and the bridge has one key or uses one
        for all of these lamps."""
        networks, keys = self.hub.networks, told[bridge][0]
        near = {b for b, (some, _) in told.items() if {k.key for k in some} == {k.key for k in keys}}
        empty = [n for n in networks.all() if not n.key]
        mine, fits = [n for n in empty if self._of(n, near)], {k.number: [] for k in new}
        unclear = []
        for network in mine:
            numbers = {n for n, x in self.hub.pairing.entries(network) if x.bridge in near}
            on = [k for k in keys if k.lamps & numbers] if len(keys) > 1 else keys
            if len(on) != 1 or not numbers <= on[0].lamps and len(keys) > 1:
                unclear.append(network)
            elif on[0].number in fits:
                fits[on[0].number].append(network)
        # Nobody here knows which bridge these belong to, or it is the linked one, which did not say what it has.
        others = self.hub.bridges() - (set(self.hub.pairing._reach(bridge)) - set(told))
        strays = [n for n in empty if n not in mine and not any(x.bridge in others for _, x in self.hub.pairing.entries(n))]
        homes = {}
        for key in new:
            sure = fits[key.number]
            left = [n for n in (sure or [*unclear, *strays]) if n.id not in homes.values()]
            if len(sure) == 1 or not left:
                homes[key.number] = sure[0].id if sure else None
            elif key.number in chosen and chosen[key.number] in {None, *(n.id for n in left)}:
                homes[key.number] = chosen[key.number]
            else:
                return homes, {"key": key.number, "several": len(new) > 1, "networks": [{"id": n.id, "name": n.name} for n in left]}
        return homes, None

    def _name(self, bridge, number):
        end = f", key {number}" if number else ""
        return brmesh.clean_name(self.hub.there().bridge_name(bridge), None)[:MAX_NAME - len(end)].strip() + end

    def _lights(self, bridge):
        """{lamp number: its light, or None if only a group has it} of a bridge, as far as the add-on knows them."""
        there, store, found = self.hub.there(), self.hub.store, {}
        for light in there.lights_of.get(bridge, ()):
            for number in there.numbers(light, store):
                if there.kind(light, store) != "group":
                    found[number] = light
                else:
                    found.setdefault(number, None)
        return found

    def _lamps(self, told, key):
        """The lamps of these bridges that are on this key."""
        there, lamps = self.hub.there(), {}
        for bridge, (keys, placeholder) in told.items():
            mine = next((k for k in keys if k.key == key), None)
            for number, light in self._lights(bridge).items() if mine else ():
                if number in mine.lamps or len(keys) == 1 and not placeholder:
                    kind = there._about([bridge], number, self.hub.store)["type"]
                    kind = kind if kind and 0 < kind <= 65535 else None
                    name = brmesh.clean_name(there.lamp_name(light), number) if light else f"Lamp {number}"
                    if number not in lamps or light and not lamps[number][0]:
                        lamps[number] = light, Lamp(number, name, brmesh.LIGHT_TYPES.get(kind), kind, bridge=bridge)
        return [lamp for _, lamp in lamps.values()]
