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

from . import backup, imagery
from .networks import NotSaved, saved_form
from .pairing import ACTIVE
from .store import EMPTY

LOG = logging.getLogger("lampui.start_over")
ADDED, REMOVED = "added", "removed"
OWN_LIGHTS = "Your networks also make the lights of this computer's Bluetooth in Home Assistant, and those must stay. Keep the networks, or remove them one by one on the Networks page."
UNSAVED = "The add-on could not write to its folder. Nothing was changed."
HALF = "The add-on could not write all of its files. This page still has everything, but after a restart something may be missing. Save a backup now."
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
            raise NotSaved("This bridge is not there any more. Look again.")
        self.fresh.update(bridges)
        self._decide(bridges, ADDED)
        hub.told = {(p, action) for p, action in hub.told if p not in {hub.world.prefix.get(b) for b in bridges}}         # it is asked again: what it told meanwhile was not kept
        hub._later(hub.read_reports())
        return before - len(hub.store["numbers"])

    def settle_numbers(self, bridge=None):
        """Two lights of one bridge never have the same number. Whoever types one is told so. A number that was saved before its bridge was added could not
        be checked then, so it goes now, or when the bridge tells its own numbers. The same for one from a backup. All others are the user's, and stay."""
        there, store = self.hub.world, self.hub.store
        some = {bridge} if bridge else set(there.bridges)
        typed = [i for i, n in store["numbers"].items() if i in there.lamps and (at := there.lamps[i]["device_id"]) in some
                 and (at in self.fresh or self.restored.get(i) == n) and there.kind(i, store) != "group"] if self.fresh or self.restored else []
        typed.sort(key=lambda i: there.reported_number(i, store) == store["numbers"][i])                 # those that the bridge does not confirm go first
        while double := next((i for i in typed if there.number_taken(i, store["numbers"][i], store)), None):
            typed.remove(double)
            del store["numbers"][double]
            store.dirty = True

    def remove(self, bridge):
        """Takes a bridge and its lamps off the page. What the user said about them stays saved, for when it is added again."""
        hub, there = self.hub, self.hub.there()
        if bridge not in there.bridges:
            raise NotSaved("This bridge is not there any more. Look again.")
        if self._changing():                     # also one that has no part in it: it may still reach lamps of that network
            raise NotSaved(self._changing())
        if self.hub.install.busy(bridge):
            raise NotSaved(self.hub.install.busy(bridge))
        if self._pairs(bridge):
            raise NotSaved("This bridge is searching or pairing. Stop that first.")
        self._decide([bridge], REMOVED)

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
            raise NotSaved("This could not be saved. Nothing was changed.")
        self.hub.see_again()

    # -- backup --------------------------------------------------------------------------------------------------------

    def problem(self):
        """Why there can be no backup, no start over and no restore right now, or None."""
        networks = self.hub.networks
        if networks.locked:
            return networks.locked
        if self.hub.install.active():
            return "New firmware is being installed on a bridge. Wait until that is done."
        return self._changing() or ("A lamp is being searched or paired. Finish that first." if self._pairs() else None)

    def check(self):
        if not self.hub.networks.locked:
            self.hub.networks.settle()
        if self.problem():
            raise NotSaved(self.problem())

    def mark(self):
        """Stands for what a backup made now would bring back. It changes when the user changes something. The page gets it, so it must not help to find a key."""
        hub = self.hub
        facts = [{k: hub.store[k] for k in backup.MINE}, saved_form(hub.networks.all()), hub.picture.about]
        return hmac.new(self.secret, json.dumps(facts, sort_keys=True).encode(), hashlib.sha256).hexdigest()

    def contents(self):
        """(mark, what backup.write() needs): a copy, for a thread."""
        self.check()
        return self.mark(), (copy.deepcopy(self.hub.store.data), self.hub.networks.all(), self.hub.picture.data)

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
            raise NotSaved("Something has changed since the backup, or there is none yet. Make a new backup first.")
        if not keep_networks and self._makes_own_lights():
            raise NotSaved(OWN_LIGHTS)
        store, old = hub.store, hub.store.data
        store.data = {k: type(v)() for k, v in EMPTY.items()}
        store["bridges"].update(dict.fromkeys([*old["bridges"], *there.bridges, *there.found], REMOVED))
        self._all_or_nothing(old, () if keep_networks else (hub.networks.forget_all,), hub.picture.remove)
        for memory in (hub.asking, hub.told, hub.missed, hub.changes, hub.listed, hub.pairing.noticed, hub.quieted, hub.quieting, hub.woken, hub.offers.handles, hub.shows.listed, hub.shows.runs, self.restored):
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
        lights = {i for t in ("numbers", "kinds", "pins", "places", "ground") for i in tables[t] if i.startswith("light.")} | set(tables["order"])
        return {
            "created": found.created, "bad": found.bad, "order": len(tables["order"]), "numbers": len(tables["numbers"]), "kinds": len(tables["kinds"]),
            "same": len(tables["same"]), "pins": len(tables["pins"]), "places": len(tables["places"]), "ground": len(tables["ground"]),
            "picture": found.picture is not None, "source": imagery.hosts(tables["imagery"].get("source")), "missing": len(lights - set(there.lamps)),
            "networks": [{"name": n.name, "lamps": len(n.lamps), "here": hub.networks.get(n.id) is not None or bool(keys & set(n.keys))} for n in found.networks]}

    def restore(self, found):
        """Puts back what is in the backup. What is not in it stays. All or nothing. Returns how many typed numbers were left out."""
        hub, store = self.hub, self.hub.store
        there = hub.there()
        self.check()
        old, wanted = store.data, found.tables["numbers"]
        new = copy.deepcopy(old)
        for name in backup.MINE:
            if name not in ("order", "numbers"):
                new[name].update(copy.deepcopy(found.tables[name]))
        if found.tables["order"]:
            new["order"] = list(dict.fromkeys([*found.tables["order"], *old["order"]]))
        store.data = new
        self._put_numbers(wanted, old["numbers"])
        count = len(hub.networks.all())
        self._all_or_nothing(old, (lambda: hub.networks.add_again(found.networks),), lambda: found.picture and hub.picture.save(*found.picture))
        # What a bridge tells from now on may still say that a number is taken. One that was there before is not from the backup.
        self.restored.update({i: n for i, n in wanted.items() if store["numbers"].get(i) == n != old["numbers"].get(i)})
        hub.see_again()
        LOG.info("restored a backup with %d networks, %d of them new", len(found.networks), len(hub.networks.all()) - count)
        there = hub.world
        return sum((there.number(i, store) if i in there.lamps else store["numbers"].get(i)) != number for i, number in wanted.items())

    def _put_numbers(self, wanted, before):
        """As when they are typed: two lights of one bridge never get the same number. What counts is how it is at the end, so two lights can swap theirs."""
        there, store, numbers = self.hub.world, self.hub.store, self.hub.store["numbers"]
        wanted = {i: n for i, n in wanted.items() if i not in there.bluetooth}
        numbers.update(wanted)
        here = [i for i in wanted if i in there.lamps]
        while double := next((i for i in here if there.number_taken(i, numbers[i], store)), None):
            here.remove(double)
            if double in before:
                numbers[double] = before[double]
            else:
                del numbers[double]

    def view(self):
        return {"problem": self.problem(), "ownLights": self._makes_own_lights()}
