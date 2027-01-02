# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Gets the mesh keys that a bridge has, so that the user need not type or import what is in the bridge's firmware already.

Only when the user asks (Hub.ask_keys). The answer goes straight into the saved networks: it is never logged and never in an error, and the page gets only what was
saved. It shows a saved key like any other: when the user asks for it.
No lamp and no bridge gets anything by this.
"""
import asyncio
import logging
import re
from dataclasses import dataclass, field
from itertools import count

import aiohttp

from . import brmesh
from .calls import GET_KEYS, Call, NotReady
from .networks import MAX_NAME, Lamp, NotSaved
from .pairing import ACTIVE, NO_KEY, Problem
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
        return [] if self.hub.networks.locked else sorted(({"id": b, "name": there.bridge_name(b)} for b in there.bridges if self.can(b) and not there.no_key(b) and not self._known(b)), key=lambda b: b["name"].lower())

    def _known(self, bridge):
        """Whether the saved networks have the keys and the lamps of this bridge: the bridge said so, or has paired a lamp of one with a key."""
        networks, said = self.hub.networks, self.hub.store["keyed"].get(bridge)
        if said and any(a and b and a != b for a, b in zip(said["firmware"], self._firmware(bridge))):
            return False                         # flashed since then, maybe with another key
        near = [n for n in networks.all() if self._of(n, {bridge})]
        if any(n.id in self.hub.store["typed"] for n in near):
            return False                         # a typed key can be wrong
        mine = [networks.get(i) for i in said["networks"]] if said else near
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
        if bridge not in there.bridges:
            raise Problem("This bridge isn't connected.")
        if there.online(bridge) is not True:
            raise Problem("This bridge is offline.")
        if there.no_key(bridge):
            raise Problem(NO_KEY)
        if not self.can(bridge):
            raise Problem("This bridge can't tell its key. Update its firmware.")
        self.check_quiet(bridge)

    def check_quiet(self, bridge):
        """Raises why the keys of this bridge are left alone right now. Also for first_key.py."""
        hub, there = self.hub, self.hub.there()
        hub.networks.settle()
        if hub.networks.locked:
            raise NotSaved(hub.networks.locked)
        if change := next((n for n in hub.networks.all() if n.change), None):
            raise Problem(f"The key of {change.name} is being changed. Finish that first.")
        if busy := hub.install.busy(bridge):
            raise Problem(busy)
        near, session, pending = {bridge, *hub.pairing._reach(bridge)}, hub.pairing.session, hub.networks.pending
        if session and session.state in ACTIVE and session.bridge in near or pending and pending.bridge in near or any(b in there.bridges and hub.pairing._pairs_lamps(b) for b in near):
            raise Problem("This bridge is searching or pairing. Stop that first.")

    async def ask(self, bridge):
        """What read() makes of the bridge's answer, for first_key.py."""
        if self.lock.locked():
            raise Problem("A bridge is being asked already.")
        async with self.lock:
            return await self._ask(bridge)

    def new_name(self):
        """For a new network that begins with a bridge: not that bridge's name, because others join it."""
        taken = {n.name.lower() for n in self.hub.networks.all()}
        return next(name for again in count(1) if (name := "Home" if again == 1 else f"Home {again}").lower() not in taken)

    def know(self, bridge, keys):
        """The bridge has told these keys, and all of them are saved."""
        mine = [self.hub.networks.by_key(k.key) for k in keys]
        if mine and all(mine):
            self.hub.store["keyed"][bridge] = {"networks": [n.id for n in mine], "firmware": self._firmware(bridge), "left": sorted(self._missing(bridge, mine))}
            self.hub.store.dirty = True

    async def _ask(self, bridge):
        prefix = self.hub.there().prefix[bridge]
        self.permit = prefix
        try:
            return read(await self.hub.ask_keys(Call("esphome", f"{prefix}_{GET_KEYS}", {})))
        finally:
            self.permit = None

    async def take(self, bridge, chosen):
        """Saves the keys of this bridge. chosen: {key number: ID of a network without a key or with a typed one, or None for a new one}, the answers
        to what was asked before.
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
            here = self.hub.there().bridges
            told = {b: t for b, t in told.items() if b == bridge or b in here and not self.hub.install.busy(b)}
            return self._save(bridge, told, chosen)

    def _save(self, bridge, told, chosen):
        """All of it in one go, or nothing."""
        hub, networks, keys = self.hub, self.hub.networks, told[bridge][0]
        if not keys:
            raise Problem("This bridge has no key of its own yet.")
        near = self._near(bridge, told)
        suspects = [(n, b) for n in networks.all() for b in near if b in n.flash and self._maybe_old(n, b, told[b][0])]
        for old, b in sorted(suspects, key=lambda s: (s[0].flash[s[1]] is None, s[1] != bridge)):      # what is sure comes first
            if old.flash[b] is None:             # left out of the change, or only linked to a bridge of this network: no advice to replace its key, it may be another one
                raise Problem(f"This may be the old key of {old.name}. If not, tap Done for {hub.there().told_name(b)} under Networks, {old.name}.")
            raise Problem(f"This bridge still has the old key of {old.name}. Put the new key in ESPHome first.")
        homes, question = self._homes(bridge, near, told, [k for k in keys if not networks.by_key(k.key)], chosen)
        if question:
            return {"ask": question}
        # The network that each key has from now on, as it is before anything is added to it.
        before = {k.key: n for t, _ in told.values() for k in t if (n := networks.by_key(k.key))}
        before.update({k.key: networks.get(homes[k.number]) for k in keys if homes.get(k.number)})
        trial, unclear, reserved = networks.trial(), set(), set()
        done = [self._put(trial, before, bridge, told, key, len(keys) > 1, unclear, reserved) for key in keys]
        networks.take_over(trial)
        for n in {n.id for t, _ in told.values() for k in t if (n := networks.by_key(k.key))} & set(hub.store["typed"]):
            del hub.store["typed"][n]
            hub.store.dirty = True
        for b, (some, _) in told.items():
            self.know(b, some)
        LOG.info("a bridge told its keys: %d networks were added, %d got their key, %d lamps were added", *(sum(d["what"] == w for d in done) for w in ("new", "filled")),
                 sum(d["lamps"] for d in done))
        unclear |= self._missing(bridge, [networks.by_key(k.key) for k in keys]) - reserved         # the bridge did not say which key these are on
        other = [n.name for n in networks.all() if n.id in hub.store["typed"] and self._of(n, {bridge})]           # typed, and not a key of this bridge
        return {"networks": done, "unclear": len(unclear), "reserved": len(reserved), **({"other": other} if other else {})}

    @staticmethod
    def _near(bridge, told):
        """This bridge, and the linked one if it has the same keys."""
        return {b for b, (keys, _) in told.items() if {k.key for k in keys} == {k.key for k in told[bridge][0]}}

    def _maybe_old(self, network, bridge, keys):
        """Whether the bridge may have the key that this network had before its key was changed. Nobody keeps the old one: it can only be a key that no
        network has. A bridge that got the new one (a number) has lost the old one if it still has the new one. Any other (None) may have both."""
        return any(not self.hub.networks.by_key(k.key) for k in keys) and (network.flash[bridge] is None or network.key not in {k.key for k in keys})

    @staticmethod
    def _one_key(told):
        """Whether all lamps of a bridge are on the same key, also those it does not name. Besides the placeholder that is not certain."""
        keys, placeholder = told
        return len(keys) == 1 and not placeholder

    def _put(self, networks, before, bridge, told, key, several, unclear, reserved):
        """Saves one key with its lamps in networks. Adds the numbers of lamps that are left out to unclear and reserved."""
        there, new = before.get(key.key), []
        for lamp in self._lamps(told, key.key):
            if there and there.lamp(lamp.number):
                continue                                                 # it stays as it is
            if there and (lamp.number in there.removed or lamp.number in there.unsure) or self._not_free(lamp, there):
                reserved.add(lamp.number)
            elif any(n and n.lamp(lamp.number) for k in told[lamp.bridge][0] if k.key != key.key and (n := before.get(k.key))):
                unclear.add(lamp.number)                                 # saved with another key of this bridge
            else:
                new.append(lamp)
        if there:
            what = "saved" if there.key == key.key else "filled"
            if there.key and what == "filled":                           # a typed one: the user chose this
                networks.correct_key(there.id, key.key)
            if new or not there.key:
                networks.merge(there.id, key.key, new)
            return {"name": there.name, "what": what, "lamps": len(new)}
        name = self._name(networks, bridge, key.number if several else None)
        networks.add(name, key.key, new)
        return {"name": name, "what": "new", "lamps": len(new)}

    def _not_free(self, lamp, home):
        """Whether its number is reserved or in doubt in another network of its bridge."""
        return any(lamp.number in n.removed or lamp.number in n.unsure for n in self.hub.networks.all() if n is not home and self._of(n, {lamp.bridge}))

    def _homes(self, bridge, near, told, new, chosen):
        """({key number: ID of the saved network without a key that it belongs to, or None for a new one}, what to ask the user or None).
        A network with a typed key that no bridge here has counts as one without, but its key is never replaced without asking.
        Sure is only: the network has a lamp that this bridge has paired, or a linked one with the same keys (near), none of another bridge, and the
        bridge has one key or uses one for all of these lamps."""
        networks, keys, there = self.hub.networks, told[bridge][0], self.hub.there()
        typed = {n.id for n in networks.all() if n.key and n.id in self.hub.store["typed"]} - {n.id for t, _ in told.values() for k in t if (n := networks.by_key(k.key))}
        empty = [n for n in networks.all() if not n.key or n.id in typed]
        mine, fits = [n for n in empty if self._of(n, near)], {k.number: [] for k in new}
        named, unclear = {k.key: {n for b in near for x in told[b][0] if x.key == k.key for n in x.lamps} for k in keys}, []
        for network in mine:
            entries, certain = self.hub.pairing.entries(network), all(self._one_key(told[b]) for b in near)
            numbers, far = {n for n, x in entries if x.bridge in near}, {x.bridge for _, x in entries} & {*there.bridges, *there.found} - near
            on = keys if certain else [k for k in keys if named[k.key] & numbers]
            if far or len(on) != 1 or not certain and not numbers <= named[on[0].key]:
                unclear.append(network)
            elif on[0].number in fits:
                fits[on[0].number].append(network)
        # Nobody here knows which bridge these belong to, or it is the linked one, which did not say what it has.
        others = self.hub.bridges() - (set(self.hub.pairing._reach(bridge)) - set(told))
        strays = [n for n in empty if n not in mine and not any(x.bridge in others for _, x in self.hub.pairing.entries(n))]
        homes = {}
        for key in new:
            sure = fits[key.number]
            lamps = {l.number for l in self._lamps(told, key.key)}
            left = [n for n in (sure or [*unclear, *strays]) if n.id not in homes.values() and (n not in strays or n.id not in typed or any(x in lamps for x, _ in self.hub.pairing.entries(n)))]
            one = len(sure) == 1                 # then a new network would have the same lamps
            if one and sure[0].id not in typed or not left:
                homes[key.number] = sure[0].id if sure else None
            elif key.number in chosen and chosen[key.number] in {*(() if one else (None,)), *(n.id for n in left)}:
                homes[key.number] = chosen[key.number]
            else:
                return homes, {"key": key.number, "several": len(new) > 1, "new": not one, "networks": [{"id": n.id, "name": n.name, "typed": n.id in typed} for n in left]}
        return homes, None

    def _name(self, networks, bridge, number):
        """The name of the bridge. With a number behind it if another network has that name."""
        taken, name = {n.name.lower() for n in networks.all()}, brmesh.clean_name(self.hub.there().bridge_name(bridge), None)
        for again in count(1):
            end = (f" {again}" if again > 1 else "") + (f", key {number}" if number else "")
            if (made := name[:MAX_NAME - len(end)].strip() + end).lower() not in taken:
                return made

    def _lights(self, bridge):
        """{lamp number: its light, or None if only a group has it} of a bridge, as far as the add-on knows them. Without the lamps that the user has removed:
        a light of theirs can still be there, a group can still have their number, and a linked bridge reaches the same lamps."""
        there, store, removal, near = self.hub.there(), self.hub.store, self.hub.removal, self.hub.there().network(bridge)
        lights, groups, gone = {}, set(), removal.numbers(near)
        for light, number in ((i, n) for b in near for i in there.lights_of.get(b, ()) for n in there.numbers(i, store)):
            here = there.entity(light)["device_id"] == bridge
            if there.kind(light, store) == "group":
                groups |= {number} if here else set()
            elif light in there.removed or removal.leaves(light):
                gone.add(number)
            elif here:
                lights[number] = light
        return {**dict.fromkeys(groups - gone), **lights}

    def _lamps(self, told, key):
        """The lamps of these bridges that are on this key."""
        there, lamps = self.hub.there(), {}
        for bridge, (keys, _) in told.items():
            mine = next((k for k in keys if k.key == key), None)
            for number, light in self._lights(bridge).items() if mine else ():
                if number in mine.lamps or self._one_key(told[bridge]):
                    kind = there._about([bridge], number, self.hub.store)["type"]
                    kind = kind if kind and 0 < kind <= 65535 else None
                    name = brmesh.clean_name(there.lamp_name(light), number) if light else f"Lamp {number}"
                    if number not in lamps or light and not lamps[number][0]:
                        lamps[number] = light, Lamp(number, name, brmesh.LIGHT_TYPES.get(kind), kind, bridge=bridge)
        return [lamp for _, lamp in lamps.values()]
