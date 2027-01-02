# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Which bridges the page shows, a full backup, an empty page to start with again, and what comes back from the backup.

All of this is about the add-on's own lists. Nothing is removed from Home Assistant or from a bridge, and no lamp gets a command. A bridge that is added
is asked once for what it knows of its lights (Hub.read_reports), which it answers without asking a lamp.
"""
import copy
import hashlib
import hmac
import json
import logging
import secrets
from dataclasses import replace

from . import backup, identity, imagery, removal
from .networks import NotSaved, renamed_bridges, saved_form
from .pairing import ACTIVE
from .store import EMPTY
from .world import World

LOG = logging.getLogger("lampui.start_over")
ADDED, REMOVED = "added", "removed"
WAITING = "waiting"      # from an imported config, and not in Home Assistant then: it counts as added as soon as it is there
OWN_LIGHTS = "This computer's Bluetooth lights need the networks. Keep them, or remove them one by one."
SETS_UP = "A bridge is being set up. Wait for that."
UNSAVED = "Could not be saved. Nothing changed."
HALF = "Not everything was saved. A restart may lose some. Export your config now."
BY_BRIDGE = ("stats", "info", "reports", "earlier", "entities")          # tables with keys that start with a bridge ("lengths" has scripts too)


class StartOver:
    def __init__(self, hub):
        self.hub = hub
        self.secret = secrets.token_bytes(32)    # for mark(). New with every start: a backup from before does not count
        self.fresh = set()                       # bridges that were added since the start: see settle_numbers()
        self.restored = {}                       # light -> the number it got from a backup since the start

    # -- the bridges of the page ---------------------------------------------------------------------------------------

    def know_bridges(self):
        """The first time there is a bridge, all that are there count as added: after an update nobody loses one, and a new installation just works.
        From then on a new bridge is shown as found, and the user adds it."""
        table, there = self.hub.store["bridges"], self.hub.world.bridges
        for bridge in [b for b in there if table.get(b) == WAITING]:     # its settings are saved since the import. Only its numbers could not be checked then
            table[bridge] = ADDED
            self.fresh.add(bridge)
            self.hub.store.dirty = True
        new = [b for b in there if b not in table]                       # later only the add-on's own lights, see World._is_added()
        if new:
            if not table:                                                # Home Assistant may still be starting, and miss one that was here before
                new += self._known_before()
            table.update(dict.fromkeys(new, ADDED))
            self.hub.store.dirty = True

    def _known_before(self):
        store = self.hub.store
        return {*store["prefixes"], *store["partners"], *(key.partition("/")[0] for table in BY_BRIDGE for key in store[table]),
                *(key for table in ("places", "ground", "moved") for key in store[table] if "." not in key),          # the others are lights
                *(l.bridge for n in self.hub.networks.all() for l in n.lamps if l.bridge)} - {""}

    def add(self, bridges):
        """bridges: IDs of found ones. Returns how many typed numbers were left out."""
        hub, there, before = self.hub, self.hub.there(), len(self.hub.store["numbers"])
        if not bridges or not all(b in there.found for b in bridges):
            raise NotSaved("This bridge is gone. Look again.")
        self.fresh.update(bridges)
        self._decide(bridges, ADDED)
        self._ask(bridges)
        return before - len(hub.store["numbers"])

    def _ask(self, bridges):
        """Bridges that were added are asked again: what they told meanwhile was not kept."""
        hub = self.hub
        hub.told = {(p, action) for p, action in hub.told if p not in {hub.world.prefix.get(b) for b in bridges}}
        hub._later(hub.read_reports())

    def settle_numbers(self, bridge=None):
        """Two lights of one bridge never have the same number. Whoever types one is told so. A number that was saved before its bridge was added could not
        be checked then, so it goes now, or when the bridge tells its own numbers. The same for one from a backup. All others are the user's, and stay."""
        there, store = self.hub.world, self.hub.store
        some = {bridge} if bridge else set(there.bridges)
        typed = [i for i, n in store["numbers"].items() if i in there.every and (at := there.every[i]["device_id"]) in some
                 and (at in self.fresh or self.restored.get(i) == n) and there.kind(i, store) != "group"] if self.fresh or self.restored else []
        typed.sort(key=lambda i: (i in there.lamps, there.reported_number(i, store) == store["numbers"][i]))      # removed lights and those that the bridge does not confirm go first
        while double := next((i for i in typed if there.number_taken(i, store["numbers"][i], store)), None):
            typed.remove(double)
            del store["numbers"][double]
            store.dirty = True

    def remove(self, bridge):
        """Takes a bridge and its lamps off the page. What the user said about them stays saved, for when it is added again."""
        hub, there = self.hub, self.hub.there()
        if bridge not in there.bridges:
            raise NotSaved("This bridge is gone. Look again.")
        if self._changing():                     # also one that has no part in it: it may still reach lamps of that network
            raise NotSaved(self._changing())
        if self.hub.install.busy(bridge):
            raise NotSaved(self.hub.install.busy(bridge))
        if self._pairs(bridge):
            raise NotSaved("This bridge is searching or pairing. Stop that first.")
        if self.hub.first_key.using:
            raise NotSaved(SETS_UP)
        first = self.hub.store["first"]
        before = first.pop(bridge) if self.hub.first_key.has(bridge) else None       # a try that has not ended stays, or its key would be lost
        try:
            self._decide([bridge], REMOVED)
        except NotSaved:
            first.update({bridge: before} if before else {})
            raise

    def _changing(self):
        network = next((n for n in self.hub.networks.all() if n.change), None)
        return network and f"The key of {network.name} is being changed. Finish that first."

    def _pairs(self, bridge=None):
        session, pending = self.hub.pairing.session, self.hub.networks.pending
        return bool(session and session.state in ACTIVE and bridge in (None, session.bridge) or pending and bridge in (None, pending.bridge))

    def _decide(self, bridges, what):
        store = self.hub.store
        before = dict(store["bridges"])
        store["bridges"].update(dict.fromkeys(bridges, what))
        if not store.save():
            store["bridges"].clear()
            store["bridges"].update(before)
            raise NotSaved("Could not be saved. Nothing changed.")
        self.hub.see_again()

    # -- backup --------------------------------------------------------------------------------------------------------

    def problem(self):
        """Why there can be no backup, no start over and no restore right now, or None."""
        networks = self.hub.networks
        if networks.locked:
            return networks.locked
        if self.hub.install.active():
            return "A bridge is being updated. Wait for that."
        if self.hub.first_key.using:
            return SETS_UP
        return self._changing() or ("A lamp is being searched or paired. Finish that first." if self._pairs() else None)

    def check(self):
        if not self.hub.networks.locked:
            self.hub.networks.settle()
        if self.problem():
            raise NotSaved(self.problem())

    def mark(self):
        """Stands for what a backup made now would bring back. It changes when the user changes something. The page gets it, so it must not help to find a key."""
        hub = self.hub
        facts = [{k: hub.store[k] for k in backup.MINE}, sorted(b for b, how in hub.store["bridges"].items() if how != REMOVED), saved_form(hub.networks.all()), hub.picture.about]
        return hmac.new(self.secret, json.dumps(facts, sort_keys=True).encode(), hashlib.sha256).hexdigest()

    def contents(self):
        """(mark, what backup.write() needs): a copy, for a thread."""
        self.check()
        there, table = self.hub.there(), self.hub.store["bridges"]
        bridges = {**dict.fromkeys(b for b, how in table.items() if how in (WAITING, ADDED)), **{b: "" if there.own_radio(b) else there.bridge_name(b)[:backup.MAX_VALUE] for b in there.bridges}}
        later, lights = self.hub.store["later"], {}
        for light in identity.mentioned(self.hub.store.data):
            if light in there.every:
                lights[light] = dict(zip(("bridge", "ref"), identity.light_facts(there, light)))
        lights |= {i: {"bridge": b, "ref": ref} for b, entry in later.items() for i, ref in entry["lights"].items()}
        marks = {b: identity.bridge_facts(there, b) if b in there.bridges else {k: later[b][k] for k in ("mac", "node")} for b in bridges if b in there.bridges or b in later}
        return self.mark(), (copy.deepcopy(self.hub.store.data), self.hub.networks.all(), self.hub.picture.data, bridges, marks, {i: l for i, l in lights.items() if l["bridge"] in (*marks, identity.OWN)})

    # -- start over ----------------------------------------------------------------------------------------------------

    def _makes_own_lights(self):
        """Whether lights in Home Assistant exist only because of the saved networks (bluetooth_lamps.py): without the networks they would go."""
        there = self.hub.world
        return bool(self.hub.bluetooth and any(n.key and n.lamps for n in self.hub.networks.all())
                    or there and (there.bluetooth or any(f["bluetooth"] for f in there.found.values())))

    def clear(self, mark, keep_networks):
        """Empties the add-on's lists. All or nothing. mark: of the backup that the user has."""
        hub, there = self.hub, self.hub.there()
        self.check()
        if not hmac.compare_digest(mark.encode(), self.mark().encode()):
            raise NotSaved("Your exported config is missing or outdated. Export it again.")
        if not keep_networks and self._makes_own_lights():
            raise NotSaved(OWN_LIGHTS)
        store, old = hub.store, hub.store.data
        store.data = {k: type(v)() for k, v in EMPTY.items()}
        store["bridges"].update(dict.fromkeys([*old["bridges"], *there.bridges, *there.found], REMOVED))
        self._all_or_nothing(old, () if keep_networks else (hub.networks.forget_all,), hub.picture.remove)
        for memory in (hub.asking, hub.told, hub.missed, hub.changes, hub.listed, hub.pairing.noticed, hub.quieted, hub.quieting, hub.woken, hub.offers.handles, hub.shows.listed, hub.shows.runs, hub.removal.leaving, hub.removal.left, hub.removal.coming, hub.removal.not_slots, self.restored):
            memory.clear()
        hub.pairing.session = None                                       # an ended one, or check() had said no
        hub.see_again()
        if keep_networks:                        # two whole sentences: the support bundle takes out words that it does not know
            LOG.info("started over, the networks stay")
        else:
            LOG.info("started over, the networks were removed")

    def _all_or_nothing(self, old, networks, picture):
        """Saves what is in the store now, then the networks, then the picture, which changes completely or not at all: so nobody ever has to put that one back.
        If a step fails, all is as before. old: the tables of before."""
        hub, store, before = self.hub, self.hub.store, self.hub.networks.all()
        if not store.save():                     # the file is still the one of before
            store.data = old
            raise NotSaved(UNSAVED)
        try:
            for step in (*networks, picture):
                step()
        except (NotSaved, OSError) as err:
            store.data = old
            saved = store.save()                 # if not, it is tried again until it works
            if networks:
                saved = hub.networks.back_to(before) and saved
            if not saved:
                LOG.warning("not everything could be put back")
                raise NotSaved(HALF) from None
            raise err if isinstance(err, NotSaved) else NotSaved(UNSAVED) from None

    # -- restore -------------------------------------------------------------------------------------------------------

    def summary(self, found):
        """What a backup would bring back, for the page. No key and no IDs."""
        hub, tables = self.hub, found.tables
        there, keys = hub.there(), {k for n in hub.networks.all() for k in n.keys}
        known, lights = self._recognized(found.bridges, found.marks, found.lights, tables)
        missing = [name for i, name in found.bridges.items() if name != "" and i not in known]
        some = lambda n, what: [f"{n} {what}{'' if n == 1 else 's'}"] if n else []
        # Lights of a bridge that is not there are not counted: its name says it.
        missing = [n for n in missing if n] + some(missing.count(None), "bridge") + some(sum(
            new.startswith(identity.PARKED) and i in found.lights and found.lights[i]["bridge"] in known for i, new in lights.items()), "light")
        return {
            "created": found.created, "app": found.app, "bad": found.bad, "order": len(tables["order"]), "numbers": len(tables["numbers"]), "kinds": len(tables["kinds"]),
            "same": len(tables["same"]), "pins": len(tables["pins"]), "places": len(tables["places"]), "ground": len(tables["ground"]),
            "removed": len({e["of"] for e in tables["removed"].values()}),
            "picture": found.picture is not None, "source": imagery.hosts(tables["imagery"].get("source")), 
            "bridges": {"here": [(there.bridge_name if i in there.bridges else there.found_name)(i) for i in known.values()], "missing": missing},
            "networks": [{"name": n.name, "lamps": len(n.lamps), "here": hub.networks.get(n.id) is not None or bool(keys & set(n.keys)),
                          "differs": self._differs(renamed_bridges(n, known))} for n in found.networks]}

    def _differs(self, network):
        """Whether the network that stays here instead of this one of a file is another: with another key, name or other lamps."""
        here = self.hub.networks.get(network.id) or next((n for n in self.hub.networks.all() if set(n.keys) & set(network.keys)), None)
        return here is not None and saved_form([here])["networks"] != saved_form([replace(network, id=here.id)])["networks"]

    def _everything(self):
        """A World in which every bridge and light counts, also those that are not added."""
        hub = self.hub
        devices, entities, areas, services, scripts = hub.registry
        return World(devices, entities, hub.world.states if hub.world else {}, areas, services, scripts, hub.show_prefix, hub.store["prefixes"], nodes=hub.store["nodes"])

    def _recognized(self, listed, marks, lights, tables):
        """({bridge in the file: bridge here}, {ID of a light in the file: ID for its settings here}). A light that is not recognized gets an ID that no other light has."""
        there = self._everything()
        known = identity.bridges({b: marks.get(b, {"mac": None, "node": None}) for b in listed}, there)
        found, new = identity.lights(lights, known, there), {}
        for light, entry in lights.items():
            # In the same Home Assistant a light that is away right now comes back under its own ID.
            stays = known.get(entry["bridge"]) == entry["bridge"] and light not in there.every and light not in found.values()
            new[light] = found.get(light) or (light if stays else identity.parked(entry["bridge"], light))
        if lights or marks:                      # lights that were gone already when the file was made: here their IDs can be those of others, now or later
            elsewhere = not any(a == b for a, b in known.items())
            new |= {i: identity.parked("gone", i) for i in identity.mentioned(tables) - set(lights) if i in new.values() or elsewhere}
        return known, new

    def recognize(self):
        """Before the page is made from what Home Assistant has now: bridges and lights of an imported config that have come since get their settings. What the user
        has set for them meanwhile stays."""
        store = self.hub.store
        later, table = store["later"], store["bridges"]
        if not later or any(n.change for n in self.hub.networks.all()):
            return
        there = self._everything()
        known = identity.bridges({b: e for b, e in later.items() if b != identity.OWN}, there)
        for old, entry in list(later.items()):
            new = identity.OWN if old == identity.OWN else known.get(old)
            if new is None or new != old and table.get(old) in (ADDED, REMOVED):      # one that was recognized before, and is not there right now
                continue
            try:
                if new != old:
                    self.hub.networks.rename_bridges({old: new})
            except NotSaved:                     # tried again the next time
                continue
            lights = identity.lights({i: {"bridge": old, "ref": ref} for i, ref in entry["lights"].items()}, known, there)
            if lights or new != old:
                numbers = store["numbers"]
                self.restored.update({b: numbers[a] for a, b in lights.items() if a in numbers and b not in numbers})
                identity.rename(store.data, {**lights, **({old: new} if new != old else {})})
                store.dirty = True
            if table.get(old) == WAITING:
                del table[old]
                if table.get(new) != REMOVED:    # the user has taken it off the page since
                    table[new] = ADDED
                    self.fresh.add(new)
                store.dirty = True
            rest = {i: ref for i, ref in entry["lights"].items() if i not in lights}
            if new != old or rest != entry["lights"]:
                del later[old]
                later[new] = {**entry, "lights": rest}
                store.dirty = True
        # While a bridge of the file is missing, the recognized ones stay in the list: none of them is taken for it, and a name that two have stays unclear.
        if all(b in there.bridges for b in later if b != identity.OWN):
            for bridge in [b for b, entry in later.items() if not entry["lights"]]:
                del later[bridge]
                store.dirty = True

    def restore(self, found):
        """Puts back what is in the config, and adds its bridges: one that is not in Home Assistant yet as soon as it is. What is not in the file stays, also a
        bridge that the user has removed. All or nothing. Returns how many typed numbers were left out."""
        hub, store = self.hub, self.hub.store
        there = hub.there()
        self.check()
        tables = copy.deepcopy(found.tables)
        known, lights = self._recognized(found.bridges, found.marks, found.lights, tables)
        identity.rename(tables, {**known, **lights})
        networks = [renamed_bridges(n, known) for n in found.networks]
        old, wanted = store.data, tables["numbers"]
        new = copy.deepcopy(old)
        identity.rename(new, known)              # what is saved here can be from the other Home Assistant too
        for key, entry in tables["removed"].items():
            if "slot" in entry and self._other_key(removal.place(key)[0], networks):
                entry["slot"]["key"] = None
        for name in backup.MINE:
            if name not in ("order", "numbers"):
                new[name].update({k: v for k, v in tables[name].items() if name != "removed" or k not in new[name]})
        if tables["order"]:
            new["order"] = list(dict.fromkeys([*tables["order"], *old["order"]]))
        listed = {known.get(b, b): name for b, name in found.bridges.items()}
        back = [b for b in listed if b in there.found]
        new["bridges"].update({b: ADDED if b in there.bridges or b in there.found else WAITING for b, name in listed.items() if name != "" or b in there.found})
        waits = any(name != "" and b not in known for b, name in found.bridges.items())
        for bridge in {*found.marks, *(l["bridge"] for l in found.lights.values())}:
            rest = {lights[i]: l["ref"] for i, l in found.lights.items() if l["bridge"] == bridge and lights[i].startswith(identity.PARKED)}
            if rest or waits and bridge != identity.OWN and found.bridges[bridge] != "":                          # also those that are here: see recognize()
                at = known.get(bridge, bridge)
                new["later"][at] = {"mac": None, "node": None, **found.marks.get(bridge, {}), "lights": {**new["later"].get(at, {}).get("lights", {}), **rest}}
        store.data = new
        self._put_numbers(wanted, old["numbers"])
        count = len(hub.networks.all())
        self._all_or_nothing(old, (lambda: hub.networks.rename_bridges(known), lambda: hub.networks.add_again(networks)), lambda: found.picture and hub.picture.save(*found.picture))
        # What a bridge tells from now on may still say that a number is taken. One that was there before is not from the backup.
        self.restored.update({i: n for i, n in wanted.items() if store["numbers"].get(i) == n != old["numbers"].get(i)})
        self.fresh.update(back)
        hub.see_again()
        if back:
            self._ask(back)
        LOG.info("restored a backup with %d networks, %d of them new", len(found.networks), len(hub.networks.all()) - count)
        there = hub.world
        return sum((there.number(i, store) if i in there.every else store["numbers"].get(i)) != number for i, number in wanted.items())

    def _other_key(self, bridge, networks):
        """Whether a key number of this bridge can stand for another key than when the file was made. networks: those of the file."""
        near, entries = {bridge, *(self.hub.near(bridge) or ())}, self.hub.pairing.entries
        # An imported lamp can be at any bridge. Nobody knows which network it is: then any.
        mine = [n for n in networks if any(x.bridge is None or x.bridge in near for _, x in entries(n))] or networks
        return any((here := self.hub.networks.get(n.id)) and (here.key, here.flash.get(bridge)) != (n.key, n.flash.get(bridge)) for n in mine if n.key)

    def _put_numbers(self, wanted, before):
        """As when they are typed: two lights of one bridge never get the same number. What counts is how it is at the end, so two lights can swap theirs."""
        there, store, numbers = self.hub.world, self.hub.store, self.hub.store["numbers"]
        wanted = {i: n for i, n in wanted.items() if i not in there.bluetooth}
        numbers.update(wanted)
        here = [i for i in wanted if i in there.every]
        while double := next((i for i in here if there.number_taken(i, numbers[i], store)), None):
            here.remove(double)
            if double in before:
                numbers[double] = before[double]
            else:
                del numbers[double]

    def view(self):
        return {"problem": self.problem(), "ownLights": self._makes_own_lights()}
