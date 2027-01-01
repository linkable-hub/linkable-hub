# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Removes a light, and brings it back. What that means depends on what makes the light, and one lamp can have several (twins.py):

slot     a lamp slot of the bridge. The bridge forgets the lamp and restarts, and Home Assistant drops the light.
config   the bridge's ESPHome configuration. The light only leaves the app, which remembers that.
network  this computer's Bluetooth makes it from a saved network (bluetooth_lamps.py). The lamp goes off that list, and with it the light.

The lamp itself never gets a command: no reset, no address. So it keeps its number and key, and its number is not free for another lamp.
"""
import time

from .calls import SLOT_REMOVE, Call
from .networks import NotSaved
from .pairing import ACTIVE, Problem
from .world import SLOT_LIGHT, number_or_none

SENSOR = "FastCon lamp slots"
SLOT_ACTIONS = ("fastcon_slot_list", "fastcon_slot_add", SLOT_REMOVE)
ANSWER_S = 3                 # a bridge says within this time whether it took it
LEAVES_MS = 12 * 60_000      # it restarts a few seconds later, but waits up to 10 minutes for a pairing and for a show


def in_slot(entity):
    """Whether this light looks like one of a lamp slot: a device of its own below the bridge, and the name that the firmware gives all of them."""
    return bool(entity.get("sub_device")) and entity.get("original_name") == SLOT_LIGHT


class Removal:
    def __init__(self, hub):
        self.hub = hub
        self.permit = None       # for the allow-list: (action name prefix, lamp number) that may be removed right now
        self.leaving = {}        # light -> when its bridge was told to forget it. It stays until Home Assistant drops it
        self.not_slots = set()   # lights that only look like one of a lamp slot: the bridge said so

    # -- what removing would do ----------------------------------------------------------------------------------------

    def kind(self, light):
        there = self.hub.world
        if light in there.bluetooth:
            return "network"
        bridge = there.lamps[light]["device_id"]
        prefix = there.prefix.get(bridge)
        # Without its actions nobody can say whether the bridge has lamp slots. One that is online tells them.
        slots = any(f"{prefix}_{a}" in there.services for a in SLOT_ACTIONS) or prefix is None or there.online(bridge) is not True
        return "slot" if in_slot(there.lamps[light]) and light not in self.not_slots and slots else "config"

    def _slot_problem(self, light, now):
        """Why the bridge can't forget this lamp right now, or None."""
        hub, there = self.hub, self.hub.world
        bridge = there.lamps[light]["device_id"]
        name = there.bridge_name(bridge)
        if there.online(bridge) is not True:
            return f"{name} is offline."
        if now - self.leaving.get(light, -LEAVES_MS) < LEAVES_MS:
            return f"Being removed. {name} restarts."
        if f"{there.prefix.get(bridge)}_{SLOT_REMOVE}" not in there.services:
            return f"{name} can't remove lamps yet. Update its firmware."
        if hub.install.busy(bridge):
            return hub.install.busy(bridge)
        changing = next((n for n in hub.networks.all() if n.change), None)
        if changing:
            return f"The key of {changing.name} is being changed. Finish that first."
        session, pending = hub.pairing.session, hub.networks.pending
        if session and session.state in ACTIVE and session.bridge == bridge or pending and pending.bridge == bridge or hub.pairing.bridge_problem(bridge) == "busy":
            return f"{name} is searching or pairing. Stop that first."
        if hub.shows.plays_at(bridge, now):
            return "A light show is running. Stop it first."
        # Only what the bridge told itself: with a number that was typed wrong it would forget another lamp.
        return None if there.reported_number(light, hub.store) else f"{name} has not told this lamp's number yet."

    def _problem(self, ways, now):
        hub = self.hub
        for light in ways:
            kind = self.kind(light)
            if kind == "slot" and (problem := self._slot_problem(light, now)):
                return problem
            if kind == "network":
                session, network = hub.pairing.session, hub.world.own_lamp(light)[0]
                if hub.networks.locked:
                    return hub.networks.locked
                if hub.networks.pending or session and session.state in ACTIVE and session.network == network:
                    return "A lamp is being searched or paired. Finish that first."
        return None

    def _view(self, lead, now):
        """{"slot", "config", "network": the names of the bridges where the lamp has such a light, "problem"}. None for a group: it is no lamp."""
        there = self.hub.world
        if lead not in there.lamps or there.kind(lead, self.hub.store) == "group":
            return None
        ways = there.ways(lead)
        return {**{kind: [there.bridge_name(there.lamps[w]["device_id"]) for w in ways if self.kind(w) == kind] for kind in ("slot", "config", "network")},
                "ways": ways, "problem": self._problem(ways, now)}

    def tell(self, view):
        """Adds to the page what removing each lamp would do, and the lights that were removed."""
        now = int(time.time() * 1000)
        for lamp in view["lamps"]:
            lamp["removal"] = self.hub.world._safely(lambda i=lamp["id"]: self._view(i, now), lambda _: None, lamp["id"])
        view["removedLights"] = self.removed()

    # -- what is removed -----------------------------------------------------------------------------------------------

    def _back(self):
        """{"of": [keys]}: the removed lights that can come back, each with all that was removed with it."""
        there, table, found = self.hub.world, self.hub.store["removed"], {}
        uids = {e.get("unique_id") for e in there.removed.values()} - {None}
        for key, entry in table.items():
            what, _, rest = key.partition(":")
            if what == "light" and (rest in there.removed or entry["uid"] in uids) or what == "saved" and self._saved(rest):
                found.setdefault(entry["of"], []).append(key)
        return found

    def _saved(self, place):
        """(network ID, number) of a lamp that is still off the list of its network, or None."""
        network, _, number = place.rpartition("/")
        network, number = self.hub.networks.get(network), number_or_none(number)
        return (network.id, int(number)) if network and number in network.removed else None

    def removed(self):
        """For the page that adds lights. number: only for a lamp that left a lamp slot. Nobody brings that one back, but its number can be given free."""
        table, rows = self.hub.store["removed"], []
        for of, keys in self._back().items():
            rows.append({"id": of, "name": table[keys[0]]["name"], "bridge": ", ".join(dict.fromkeys(table[k]["bridge"] for k in keys)), "number": None})
        for key, entry in table.items():
            if key.startswith("slot:") and key.partition(":")[2].rpartition("/")[0] in self.hub.world.bridges:
                rows.append({"id": key, "name": entry["name"], "bridge": entry["bridge"], "number": int(key.rpartition("/")[2])})
        return sorted(rows, key=lambda r: (r["name"].casefold(), r["id"]))

    def numbers(self, bridges):
        """The numbers of lamps that left a lamp slot of these bridges."""
        places = (key.partition(":")[2].rpartition("/") for key in self.hub.store["removed"] if key.startswith("slot:"))
        return {int(n) for bridge, _, n in places if bridge in bridges and n.isascii() and n.isdigit()}

    # -- what the user does --------------------------------------------------------------------------------------------

    def _change(self, new, steps=()):
        """Saves this table, then takes the steps with the saved networks. All or nothing."""
        hub = self.hub
        table, before, networks = hub.store["removed"], dict(hub.store["removed"]), hub.networks.all()
        table.clear()
        table.update(new)
        try:
            if not hub.store.save():
                raise NotSaved("Could not be saved. Nothing changed.")
            for step in steps:
                step()
        except NotSaved:
            table.clear()
            table.update(before)
            hub.store.save()                     # if not, it is tried again until it works
            if steps:
                hub.networks.back_to(networks)
            raise
        hub.see_again()

    async def remove(self, lead, ways):
        """ways: the lights of this lamp that the page has shown. Returns the names of the bridges that restart."""
        hub = self.hub
        async with hub.turn:                     # no command of the page in between
            there = hub.there()
            if lead not in there.lamps or there.kind(lead, hub.store) == "group" or sorted(ways) != sorted(there.ways(lead)):
                raise Problem("This light has changed. Look again.")
            hub.networks.settle()
            problem = self._problem(ways, int(time.time() * 1000))
            if problem:
                raise Problem(problem)
            kinds, name = {w: self.kind(w) for w in ways}, there.lamp_name(lead)
            bridges = {w: (there.lamps[w]["device_id"], there.bridge_name(there.lamps[w]["device_id"])) for w in ways}
            uids, own = {w: there.lamps[w].get("unique_id") for w in ways}, {w: there.own_lamp(w) for w in ways if kinds[w] == "network"}
            restarts, new = [], {}
            for light in [w for w in ways if kinds[w] == "slot"]:
                bridge, where = bridges[light]
                number = hub.there().reported_number(light, hub.store) if light in hub.there().lamps else None
                try:
                    if number is None:
                        raise Problem(f"{where} has not told this lamp's number yet.")
                    await self._forget(light, bridge, number)
                except Exception as err:
                    if not restarts:
                        raise
                    self._note(new)
                    if isinstance(err, Problem):
                        raise
                    raise Problem(f"{restarts[0]} removes it. {where} did not take it.") from None
                restarts.append(where)
                if not self._is_saved(number, bridge):
                    new[f"slot:{bridge}/{number}"] = {"of": lead, "name": name[:300], "bridge": where[:300], "uid": None}
            steps = []
            for light in ways:
                entry = {"of": lead, "name": name[:300], "bridge": bridges[light][1][:300], "uid": uids[light]}
                if kinds[light] == "config":
                    new[f"light:{light}"] = entry
                elif kinds[light] == "network":
                    network, number = own[light]
                    new[f"saved:{network}/{number}"] = {**entry, "uid": None}
                    steps.append(lambda network=network, number=number: hub.networks.remove(network, [number]))
            try:
                self._change({**hub.store["removed"], **new}, steps)
            except NotSaved:
                if restarts:
                    self._note({k: v for k, v in new.items() if k.startswith("slot:")})
                    raise NotSaved(f"{restarts[0]} removes it, but the app could not save that.") from None
                raise
            return restarts

    def _note(self, new):
        """Keeps the numbers of what has left a bridge already, also if a later step failed."""
        self.hub.store["removed"].update(new)
        self.hub.store.save()

    def _is_saved(self, number, bridge):
        """Whether a saved network keeps this number for a lamp of this bridge."""
        near, pairing = set(self.hub.there().network(bridge)), self.hub.pairing
        return any(n == number and x.bridge in near for network in self.hub.networks.all() for n, x in pairing.entries(network))

    def _said(self, bridge):
        there = self.hub.world
        return there._sensor(bridge, SENSOR)[0] or "" if there and bridge in there.bridges else ""

    async def _forget(self, light, bridge, number):
        """Tells the bridge to forget the lamp in its lamp slot. It sends nothing to the lamp (remove_lamp() in components/fastcon/fastcon_lamp_slots.cpp)."""
        hub = self.hub
        prefix, good, bad = hub.there().prefix[bridge], f"removed light {number} ", f"Removing refused: no slot has light {number}"
        before, self.permit = self._said(bridge), (prefix, number)
        try:
            await hub.call(Call("esphome", f"{prefix}_{SLOT_REMOVE}", {"light_id": number}))
        finally:
            self.permit = None
        await hub._until(lambda: self._said(bridge) != before and (good in self._said(bridge) or bad in self._said(bridge)), ANSWER_S)
        if self._said(bridge).endswith(bad):
            self.not_slots.add(light)
            raise Problem(f"{hub.bridge_name(bridge) or 'The bridge'} has it in no lamp slot. Look again.")
        self.leaving[light] = int(time.time() * 1000)        # also without an answer: the sensor can be switched off

    def add(self, of):
        """Brings back a removed light, with all that was removed with it."""
        hub = self.hub
        hub.there()
        keys = self._back().get(of)
        if not keys:
            raise Problem("This light is gone.")
        hub.networks.settle()
        if hub.networks.pending:
            raise Problem("A lamp is being paired. Finish that first.")
        saved = [self._saved(k.removeprefix("saved:")) for k in keys if k.startswith("saved:")]
        self._change({k: v for k, v in hub.store["removed"].items() if k not in keys}, [lambda p=p: hub.networks.put_back(p[0], [p[1]]) for p in saved])

    def free(self, key):
        """The user says that the lamp that left a lamp slot was reset or is gone: another one may have its number."""
        hub, table = self.hub, self.hub.store["removed"]
        there = hub.there()
        if not key.startswith("slot:") or key not in table:
            raise Problem("This number is free already.")
        bridge, _, number = key.partition(":")[2].rpartition("/")
        near = hub.near(bridge)
        self._change({k: v for k, v in table.items() if k != key})
        if bridge in there.bridges and not hub.has_light(int(number), near) and not hub.sharing(int(number), None, near):
            hub._forget_at(int(number), near)
