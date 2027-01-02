# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Removes a light, and brings it back. What that means depends on what makes the light, and one lamp can have several (twins.py):

slot     a lamp slot of the bridge. The bridge forgets the lamp and restarts, and Home Assistant drops the light. What the slot held is remembered
         here, so the bridge can get it back. Home Assistant then has a new light.
config   the bridge's ESPHome configuration. The light only leaves the app, which remembers that, and its number also after it is gone from Home Assistant.
network  this computer's Bluetooth makes it from a saved network (bluetooth_lamps.py). The lamp goes off that list, and with it the light.

An effect of the app that runs on the lamp is ended first: later nobody could stop it. Apart from that the lamp gets no command: no reset, no address. So it keeps its number and key, and its number is not free for another lamp.
"""
import re
import time

from .calls import SLOT_ADD, SLOT_LIST, SLOT_REMOVE, SLOT_TYPES, Call, NotTaken, Refused, slot_name
from .networks import NotSaved
from .pairing import ACTIVE, Problem
from .world import SLOT_LIGHT, number_or_none

SENSOR = "FastCon lamp slots"
EVENT = "esphome.fastcon_lamp_slot"          # one for each lamp in a lamp slot, after SLOT_LIST
SLOT_ACTIONS = (SLOT_LIST, SLOT_ADD, SLOT_REMOVE)
ANSWER_S = 3                 # a bridge says within this time whether it took it
ADDED, REFUSED = 'added light {} "', "Adding refused: "
GONE, TAKEN, FULL = "{} no longer has this lamp's key. Reset and pair it.", "Number {} is another light's now.", "All lamp slots of {} are in use."
LEAVES_MS = 12 * 60_000      # it restarts a few seconds later, but waits up to 10 minutes for a pairing and for a show


def place(key):
    """(bridge, lamp number) of an entry of a lamp slot."""
    bridge, _, number = key.removeprefix("slot:").rpartition("/")
    return bridge, int(number) if number.isascii() and number.isdigit() else 0


def _bare(name):
    """A lamp's name without what the bridge leaves out for its light: device_name() in components/fastcon/fastcon_lamp_slots.cpp."""
    return re.sub(r"(?<=.) +light$", "", name.strip(" "), flags=re.I).casefold()


def in_slot(entity):
    """Whether this light looks like one of a lamp slot: a device of its own below the bridge, and the name that the firmware gives all of them."""
    return bool(entity.get("sub_device")) and entity.get("original_name") == SLOT_LIGHT


class Removal:
    def __init__(self, hub):
        self.hub = hub
        self.permit = None       # for the allow-list: (action name prefix, lamp number) that may be removed right now
        self.again = None        # the same: the one call that may bring a lamp back into its slot
        self.asked = None        # what a bridge has told so far while it lists its lamp slots (_held)
        self.begun = False       # whether the lights that were leaving before a restart of the add-on are known again
        self.coming = {}         # entry of a lamp slot -> when its bridge was told to take the lamp back. It stays until the light is there
        self.leaving = {}        # light -> when its bridge was told to forget it. It stays until Home Assistant drops it
        self.left = {}           # the same light -> what its bridge said then. Without an entry: not known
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

    def _can(self, bridge, *actions):
        return all(f"{self.hub.world.prefix.get(bridge)}_{a}" in self.hub.world.services for a in actions)

    def _slot_problem(self, light, now):
        """Why the bridge can't forget this lamp right now, or None."""
        there = self.hub.world
        bridge = there.lamps[light]["device_id"]
        name = there.bridge_name(bridge)
        if there.online(bridge) is True and now - self.leaving.get(light, -LEAVES_MS) < LEAVES_MS:
            return f"Being removed. {name} restarts."
        # Only what the bridge told itself: with a number that was typed wrong it would forget another lamp.
        return self._bridge_problem(bridge, SLOT_REMOVE, "remove", now) or (None if there.reported_number(light, self.hub.store) else f"{name} has not told this lamp's number yet.")

    def _bridge_problem(self, bridge, action, word, now):
        """Why the bridge can't change its lamp slots right now, or None. It restarts after that."""
        hub, there = self.hub, self.hub.world
        name = there.bridge_name(bridge)
        if there.online(bridge) is not True:
            return f"{name} is offline."
        if not self._can(bridge, action):
            return f"{name} can't {word} lamps yet. Update its firmware."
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
        return None

    def _comes(self, key, now):
        return now - self.coming.get(key, -LEAVES_MS) < LEAVES_MS

    def _add_problem(self, key, now):
        """Why the lamp of this entry can't get back into its lamp slot right now, or None."""
        there, slot, (bridge, number) = self.hub.world, self.hub.store["removed"][key]["slot"], place(key)
        name, ring, lights = there.bridge_name(bridge), there.key_ring(bridge), self.hub._lights_at(number, {bridge})
        if self._comes(key, now) or any(now - self.leaving.get(i, -LEAVES_MS) < LEAVES_MS for i in lights):
            return f"{name} restarts."
        if problem := self._bridge_problem(bridge, SLOT_ADD, "add", now):
            return problem
        if slot["key"] is None or ring and slot["key"] and slot["key"] not in ring["keys"]:
            return GONE.format(name)
        if lights:
            return TAKEN.format(number)
        full = re.match(r"(\d+)/(\d+)(?:;|$)", self._said(bridge), re.A)
        return FULL.format(name) if full and int(full[1]) >= int(full[2]) else None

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
        """{"slot", "config", "network": the names of the bridges where the lamp has such a light, "again": whether it can get back into its lamp slots,
        "problem"}. None for a group: it is no lamp."""
        there = self.hub.world
        if lead not in there.lamps or there.kind(lead, self.hub.store) == "group":
            return None
        ways = there.ways(lead)
        return {**{kind: [there.bridge_name(there.lamps[w]["device_id"]) for w in ways if self.kind(w) == kind] for kind in ("slot", "config", "network")},
                "again": all(self._can(there.lamps[w]["device_id"], SLOT_LIST, SLOT_ADD) for w in ways if self.kind(w) == "slot"), "ways": ways, "problem": self._problem(ways, now)}

    def tell(self, view):
        """Adds to the page what removing each lamp would do, and the lights that were removed."""
        now = int(time.time() * 1000)
        self.look()
        for lamp in view["lamps"]:
            lamp["removal"] = self.hub.world._safely(lambda i=lamp["id"]: self._view(i, now), lambda _: None, lamp["id"])
        view["removedLights"] = self.removed(now)

    # -- what is removed -----------------------------------------------------------------------------------------------

    def look(self):
        """Notices what the bridges have done since: a lamp slot that has its lamp again needs no entry any more."""
        there, table, now = self.hub.world, self.hub.store["removed"], int(time.time() * 1000)
        for light in [i for i, at in self.leaving.items() if i not in there.lamps or self._returned(i, at)]:
            del self.leaving[light]
            self.left.pop(light, None)
        lights, typed = {}, {}                   # where the bridge itself says so, and also where the user does
        for light, l in there.lamps.items() if table else ():
            if light not in there.bluetooth and there.kind(light, self.hub.store) != "group":
                for found, number in ((lights, there.reported_number(light, self.hub.store)), (typed, there.number(light, self.hub.store))):
                    found.setdefault((l["device_id"], number), []).append(light)
        for key, entry in list(table.items()):
            some = (lights if key.startswith("slot:") else typed).get(self._at(key), ()) if not self._here(key) else ()
            at = entry.get("slot", {}).get("at", -LEAVES_MS)
            for light in some if not self.begun and 0 <= now - at < LEAVES_MS else ():
                if not self._returned(light, at):
                    self.leaving.setdefault(light, at)
            if any(now - self.leaving.get(i, -LEAVES_MS) >= LEAVES_MS for i in some):
                del table[key]
                self.coming.pop(key, None)
                self.hub.store.dirty = True
        self.begun = True

    def _returned(self, light, since):
        """Whether this light is one that somebody has added again by hand, without this page, since its bridge was told to forget the lamp."""
        there = self.hub.world
        entity, said = there.lamps[light], self._said(there.lamps[light]["device_id"])
        made, number = entity.get("created_at"), there.reported_number(light, self.hub.store)
        return type(made) in (int, float) and made * 1000 > since or said != self.left.get(light, said) and ADDED.format(number) in said

    def _at(self, key):
        """(bridge, lamp number) that this entry keeps, (None, 0) if none."""
        entry = self.hub.store["removed"][key]
        return place(key) if key.startswith("slot:") else (entry.get("where"), entry.get("number", 0)) if key.startswith("light:") else (None, 0)

    def _here(self, key):
        """Whether this is the entry of a light that Home Assistant still has. Then its number is the one of that light."""
        there = self.hub.world
        uid = self.hub.store["removed"][key]["uid"]
        return key.startswith("light:") and (key.removeprefix("light:") in there.removed or uid is not None and any(e.get("unique_id") == uid for e in there.removed.values()))

    def _back(self):
        """{"of": [keys]}: the removed lights that can come back, each with all that was removed with it."""
        there, table, found = self.hub.world, self.hub.store["removed"], {}
        for key, entry in table.items():
            what, _, rest = key.partition(":")
            if self._here(key) or what == "saved" and self._saved(rest) or what == "slot" and "slot" in entry and place(key)[0] in there.bridges:
                found.setdefault(entry["of"], []).append(key)
        return found

    def _saved(self, place):
        """(network ID, number) of a lamp that is still off the list of its network, or None."""
        network, _, number = place.rpartition("/")
        network, number = self.hub.networks.get(network), number_or_none(number)
        return (network.id, int(number)) if network and number in network.removed else None

    def removed(self, now):
        """For the page that adds lights. number: of a lamp that left a lamp slot, if it can be given free. add: whether the light can come back at all,
        problem: why not right now."""
        table, rows = self.hub.store["removed"], []
        for of, keys in self._back().items():
            slots = [k for k in keys if k.startswith("slot:")]
            number = place(slots[0])[1] if slots and not any(self._is_saved(n, b) for b, n in map(place, slots)) else None
            rows.append({"id": of, "name": table[keys[0]]["name"], "bridge": ", ".join(dict.fromkeys(table[k]["bridge"] for k in keys)), "number": number, "add": True,
                         "problem": next(filter(None, (self._add_problem(k, now) for k in slots)), None)})
        for key, entry in table.items():         # what cannot come back, and keeps its number
            bridge, number = self._at(key)
            if number and "slot" not in entry and not self._here(key) and bridge in self.hub.world.bridges and not self._is_saved(number, bridge):
                rows.append({"id": key, "name": entry["name"], "bridge": entry["bridge"], "number": number, "add": False, "problem": None})
        return sorted(rows, key=lambda r: (r["name"].casefold(), r["id"]))

    def numbers(self, bridges):
        """The numbers that removed lamps of these bridges keep."""
        return {n for b, n in (self._at(k) for k in self.hub.store["removed"] if not self._here(k)) if b in bridges and n}

    def leaves(self, light):
        """Whether its bridge was told to forget it, and Home Assistant still has it."""
        return time.time() * 1000 - self.leaving.get(light, -LEAVES_MS) < LEAVES_MS

    def holder(self, light, number):
        """The name of the removed light that has this number at the bridge of this light, or None if one on the page has it."""
        there, store = self.hub.world, self.hub.store
        some = [i for i in self.hub._lights_at(number, {there.every[light]["device_id"]}) if i != light]
        return there.lamp_name(some[0]) if some and all(i in there.removed for i in some) else None

    def freed(self, number, bridge):
        """The user has given this number of a saved network free: then the lamp that left a lamp slot with it does not come back either."""
        table, near = self.hub.store["removed"], self.hub.near(bridge) or ()
        for key in [k for k in table if self._at(k)[0] in near and self._at(k)[1] == number and not self._here(k)]:
            del table[key]
            self.hub.store.dirty = True

    def key_changed(self, bridges, moved):
        """The key of a network has changed (rekey.py). bridges: {bridge: (number of the old key, of the new one)}, None: not known. moved: the numbers of
        the lamps that have the new key. A removed lamp that is not one of them is on a key that its bridge does not have any more."""
        for key, entry in self.hub.store["removed"].items():
            bridge, number = place(key) if "slot" in entry else (None, None)
            if bridge in bridges and bridges[bridge][0] in (None, entry["slot"]["key"]):
                entry["slot"] = {**entry["slot"], "key": bridges[bridge][1] if number in moved else None}
                self.hub.store.dirty = True

    def flashed(self, bridge, number):
        """The user has flashed the bridge with the new key, which had this number there until then. Alone in the bridge, it still has it, or with firmware
        up to 0.2.0-beta.6, another mesh_key_kvno or an erased flash the number of the configuration.
        number None: the bridge had only the old key, as far as anybody knows. With any firmware the new one can have the old one's number then."""
        if number is None:
            for key, entry in self.hub.store["removed"].items():
                if "slot" in entry and place(key)[0] == bridge and entry["slot"]["key"] is not None:
                    entry["slot"] = {**entry["slot"], "key": None}
                    self.hub.store.dirty = True
            return
        ring = self.hub.there().key_ring(bridge) if bridge in self.hub.there().bridges else None
        if ring and len(ring["keys"]) == 1:
            for key, entry in self.hub.store["removed"].items():
                if "slot" in entry and place(key)[0] == bridge and entry["slot"]["key"] == number != ring["keys"][0]:
                    entry["slot"] = {**entry["slot"], "key": ring["keys"][0]}
                    self.hub.store.dirty = True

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
            await self._end_effect(lead, ways)
            there = hub.there()
            if not set(ways) <= set(there.lamps):
                raise Problem("This light has changed. Look again.")
            kinds, name = {w: self.kind(w) for w in ways}, there.lamp_name(lead)
            bridges = {w: (there.lamps[w]["device_id"], there.bridge_name(there.lamps[w]["device_id"])) for w in ways}
            keeps = {w: {"number": n, "where": bridges[w][0]} if (n := there.number(w, hub.store)) else {} for w in ways}
            uids, own = {w: there.lamps[w].get("unique_id") for w in ways}, {w: there.own_lamp(w) for w in ways if kinds[w] == "network"}
            restarts, new, first = [], {}, {}      # first: number -> what stands for the lamp with it
            for light in [w for w in ways if kinds[w] == "slot"]:
                bridge, where = bridges[light]
                number = hub.there().reported_number(light, hub.store) if light in hub.there().lamps else None
                try:
                    if number is None:
                        raise Problem(f"{where} has not told this lamp's number yet.")
                    held = await self._held(bridge, number, [(there.lamps[light].get("sub_device") or {}).get("name")]) if self._can(bridge, SLOT_LIST, SLOT_ADD) else None
                    key = f"slot:{bridge}/{number}"
                    if held or not self._is_saved(number, bridge):
                        # Not the light's own ID: the next light with this name can be another lamp.
                        new[key] = {"of": first.setdefault(number, key), "name": name[:300], "bridge": where[:300], "uid": None, **({"slot": {**held, "at": int(time.time() * 1000)}} if held else {})}
                    await self._forget(light, bridge, number, {k: v for k, v in new.items() if k == key})
                except Exception as err:
                    if not restarts:
                        raise
                    if isinstance(err, Problem):
                        raise
                    raise Problem(f"{restarts[0]} removes it. {where} did not take it.") from None
                restarts.append(where)
            steps, of = [], next((new[k]["of"] for k in new if "slot" in new[k]), lead)
            for light in ways:
                entry = {"of": of, "name": name[:300], "bridge": bridges[light][1][:300], "uid": uids[light]}
                if kinds[light] == "config":
                    new[f"light:{light}"] = {**entry, **keeps[light]}
                elif kinds[light] == "network":
                    network, number = own[light]
                    new[f"saved:{network}/{number}"] = {**entry, "uid": None}
                    steps.append(lambda network=network, number=number: hub.networks.remove(network, [number]))
            try:
                self._change({**hub.store["removed"], **new}, steps)
            except NotSaved:
                if restarts:                     # what has left a bridge is saved already
                    raise NotSaved(f"{restarts[0]} removes it, but the app could not save that.") from None
                raise
            return restarts

    async def _end_effect(self, lead, ways):
        """Ends an effect that the app runs on this lamp."""
        hub = self.hub
        runs = [w for w in ways if w in hub.running]
        if not runs:
            return
        if any(hub.there().reachable(w) for w in ways):      # else nobody can end it, and the light can still be removed
            try:
                await hub.stop_effect([lead])
            except Exception as err:
                raise Problem("The effect could not be stopped. Try again.") from err
        for light in runs:
            hub.running.pop(light, None)
        hub.store.dirty = True

    def _is_saved(self, number, bridge):
        """Whether a saved network keeps this number for a lamp of this bridge."""
        near, pairing = set(self.hub.there().network(bridge)), self.hub.pairing
        return any(n == number and x.bridge in near for network in self.hub.networks.all() for n, x in pairing.entries(network))

    def _said(self, bridge):
        there = self.hub.world
        return there._sensor(bridge, SENSOR)[0] or "" if there and bridge in there.bridges else ""

    def heard(self, data):
        """A bridge tells of a lamp in its lamp slots. The event does not say which bridge, and its device_id is the lamp's: that stays out of everything."""
        number, used = (number_or_none(data.get(k)) if isinstance(data, dict) else None for k in ("light_id", "used"))
        asked = self.asked
        if asked is None or number is None or used is None or not 0 <= number <= 255:
            return
        asked["told"] |= {int(number)} - {0}                 # 0: the list is empty
        asked["whole"] = len(asked["told"]) >= used
        key, kind, name = number_or_none(data.get("key_number")), data.get("light_type"), data.get("name")
        if number == asked["number"] and isinstance(kind, str) and kind in SLOT_TYPES and isinstance(name, str) and len(name) <= 300 and key is not None and 0 <= key <= 255:
            row = {"type": kind, "key": int(key), "name": name}
            asked["held"] += [] if row in asked["held"] else [row]

    async def _held(self, bridge, number, names):
        """{"type", "key", "name"} of the lamp in the bridge's lamp slot, or None if the bridge says that it has none. names: what it can be called."""
        hub, asked = self.hub, {"number": number, "told": set(), "whole": False, "held": []}
        self.asked = asked
        try:
            await hub.call(Call("esphome", f"{hub.there().prefix[bridge]}_{SLOT_LIST}", {}))
            await hub._until(lambda: asked["whole"], ANSWER_S)
        finally:
            self.asked = None
        if not asked["whole"] or len(asked["held"]) > 1:     # more than one: another bridge has told of its lamps meanwhile
            raise Problem(f"{hub.bridge_name(bridge)} did not answer. Try again.")
        row, ring = next(iter(asked["held"]), None), hub.there().key_ring(bridge) if bridge in hub.there().bridges else None
        if row and _bare(row["name"]) not in {_bare(n or row["name"]) for n in names}:
            raise Problem(f"{hub.bridge_name(bridge)} did not answer. Try again.")           # another bridge did
        # After the flash with a new key (firmware up to 0.2.0-beta.6, or an erased flash) the slot can still have the number of a key that is gone. The lamp can leave all the same, but not come back without a reset.
        return {**row, "key": None} if row and ring and row["key"] and row["key"] not in ring["keys"] else row

    async def _forget(self, light, bridge, number, note):
        """Tells the bridge to forget the lamp in its lamp slot. It sends nothing to the lamp (remove_lamp() in components/fastcon/fastcon_lamp_slots.cpp).
        note: the entry that keeps the lamp's number. It is saved first, and only goes again if the bridge surely has not done it: an answer can get lost."""
        hub, table = self.hub, self.hub.store["removed"]
        before_it = {k: table.get(k) for k in note}
        prefix, good, bad = hub.there().prefix[bridge], f"removed light {number} ", f"Removing refused: no slot has light {number}"
        def never_mind():
            self.leaving.pop(light, None)
            for key, entry in before_it.items():
                table.pop(key, None)
                table.update({key: entry} if entry else {})
            hub.store.save()
        table.update(note)
        if note and not hub.store.save():
            never_mind()
            raise NotSaved("Could not be saved. Nothing changed.")
        self.leaving[light] = int(time.time() * 1000)        # also without an answer: the sensor can be switched off
        before, self.permit = self._said(bridge), (prefix, number)
        try:
            await hub.call(Call("esphome", f"{prefix}_{SLOT_REMOVE}", {"light_id": number}))
        except (Refused, NotTaken):
            never_mind()
            raise
        finally:
            self.permit = None
        await hub._until(lambda: self._said(bridge) != before and (good in self._said(bridge) or bad in self._said(bridge)), ANSWER_S)
        if self._said(bridge).endswith(bad):
            never_mind()
            self.not_slots.add(light)
            raise Problem(f"{hub.bridge_name(bridge) or 'The bridge'} has it in no lamp slot. Look again.")
        self.left[light] = self._said(bridge)

    async def add(self, of):
        """Brings back a removed light, with all that was removed with it. Returns the names of the bridges that restart."""
        hub = self.hub
        async with hub.turn:
            hub.there()
            self.look()
            keys = self._back().get(of)
            if not keys:
                raise Problem("This light is gone.")
            hub.networks.settle()
            slots, now = [k for k in keys if k.startswith("slot:")], int(time.time() * 1000)
            problem = next(filter(None, (self._add_problem(k, now) for k in slots)), None)
            if problem or hub.networks.pending:
                raise Problem(problem or "A lamp is being paired. Finish that first.")
            restarts = []
            for key in slots:
                try:
                    await self._take(key)
                except Exception as err:
                    if not restarts:
                        raise
                    raise Problem(f"{restarts[0]} adds it. {err if isinstance(err, Problem) else f'{hub.bridge_name(place(key)[0])} did not take it.'}") from None
                self.coming[key] = int(time.time() * 1000)         # the entry goes when the light is there: until then it keeps the number
                restarts.append(hub.bridge_name(place(key)[0]))
            rest = [k for k in keys if k not in slots]
            saved = [self._saved(k.removeprefix("saved:")) for k in rest if k.startswith("saved:")]
            if rest:
                try:
                    self._change({k: v for k, v in hub.store["removed"].items() if k not in rest}, [lambda p=p: hub.networks.put_back(p[0], [p[1]]) for p in saved])
                except NotSaved:
                    if restarts:
                        raise NotSaved(f"{restarts[0]} adds it, but the app could not save that.") from None
                    raise
            return restarts

    async def _take(self, key):
        """Tells the bridge to take the lamp into a lamp slot again. It sends nothing to the lamp (add_() in components/fastcon/fastcon_lamp_slots.cpp)."""
        hub, entry, (bridge, number) = self.hub, self.hub.store["removed"][key], place(key)
        slot, prefix, where = entry["slot"], hub.there().prefix[bridge], hub.bridge_name(bridge)
        names = [n for n in dict.fromkeys((entry["name"].strip(" "), slot["name"].strip(" "))) if slot_name(n)] or [f"Lamp {number}"]
        for name in names:
            before = self._said(bridge)
            self.again = Call("esphome", f"{prefix}_{SLOT_ADD}", {"light_id": number, "name": name, "light_type": slot["type"], "key_number": slot["key"]})
            try:
                await hub.call(self.again)
            finally:
                self.again = None
            await hub._until(lambda before=before: self._said(bridge) != before and (ADDED.format(number) in self._said(bridge) or REFUSED in self._said(bridge)), ANSWER_S)
            said = self._said(bridge)
            if said != before and ADDED.format(number) in said:
                return
            why = said.partition(REFUSED)[2]
            if said == before or not why:                    # the same answer again, none at all, or the sensor is switched off
                other = re.fullmatch(f'light {number} is "(.*)"', why)
                held = await self._held(bridge, number, [*names, *(other.groups() if other else ())])
                if held and _bare(held["name"]) in map(_bare, names):
                    return
                if not why or other and not held:
                    raise Problem(f"{where} did not add it. Try again.")
            if why in [f'light {number} is "{n}"' for n in names]:       # it has done that already
                return
            if why != "another lamp has this name":
                break
        raise Problem(TAKEN.format(number) if why.startswith(f"light {number}") else GONE.format(where) if why.startswith("key ") else FULL.format(where) if why.startswith("all ")
                      else f"Another lamp at {where} has this name." if why.startswith("another ") else f"{where} did not add it. Try again.")

    def free(self, key):
        """The user says that a removed lamp was reset or is gone: another one may have its number. Returns the names of the bridges where something still has it."""
        hub, table = self.hub, self.hub.store["removed"]
        there = hub.there()
        keys = [k for k, e in table.items() if self._at(k)[1] and not self._here(k) and key in (k, e["of"])]
        if not keys:
            raise Problem("This number is free already.")
        places = [self._at(k) for k in keys]
        if any(self._comes(k, int(time.time() * 1000)) for k in keys):
            raise Problem("The light is coming back. Look again in a minute.")
        self._change({k: v for k, v in table.items() if k not in keys})
        kept = {}
        for bridge, number in places:
            near = hub.near(bridge)
            if bridge not in there.bridges:
                continue
            kept.update(dict.fromkeys(e["bridge"] for k, e in table.items() if self._at(k)[0] in near and self._at(k)[1] == number))
            kept.update(dict.fromkeys(hub.bridge_name(l["device_id"]) for i, l in there.every.items() if i not in there.bluetooth and l["device_id"] in near and number in there.numbers(i, hub.store)))
            if not hub.has_light(number, near) and not hub.sharing(number, None, near):
                hub._forget_at(number, near)
        return list(kept)
