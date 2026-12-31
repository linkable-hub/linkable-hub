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

from . import backup
from .networks import NotSaved, saved_form
from .pairing import ACTIVE
from .store import EMPTY

LOG = logging.getLogger("lampui.start_over")
ADDED, REMOVED = "added", "removed"
OWN_LIGHTS = "Your networks also make the lights of this computer's Bluetooth in Home Assistant, and those must stay. Keep the networks, or remove them one by one on the Networks page."
BY_BRIDGE = ("stats", "info", "reports", "earlier", "entities")          # tables with keys that start with a bridge


class StartOver:
    def __init__(self, hub):
        self.hub = hub
        self.secret = secrets.token_bytes(32)    # for mark(). New with every start: a backup from before does not count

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
                *(l.bridge for n in self.hub.networks.all() for l in n.lamps if l.bridge)} - {""}

    def add(self, bridges):
        """bridges: IDs of found ones."""
        hub, there = self.hub, self.hub.there()
        if not bridges or not all(b in there.found for b in bridges):
            raise NotSaved("This bridge is not there any more. Look again.")
        self._decide(bridges, ADDED)
        hub.told -= {hub.world.prefix.get(b) for b in bridges}           # it is asked again: what it told meanwhile was not kept
        hub._later(hub.read_reports())

    def remove(self, bridge):
        """Takes a bridge and its lamps off the page. What the user said about them stays saved, for when it is added again."""
        hub, there = self.hub, self.hub.there()
        if bridge not in there.bridges:
            raise NotSaved("This bridge is not there any more. Look again.")
        if any(n.change and bridge in n.change.bridges for n in hub.networks.all()):
            raise NotSaved("A key is being changed on this bridge. Finish that first.")
        if self._pairs(bridge):
            raise NotSaved("This bridge is searching or pairing. Stop that first.")
        self._decide([bridge], REMOVED)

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
        changing = next((n for n in networks.all() if n.change), None)
        if changing:
            return f"The key of {changing.name} is being changed. Finish that first."
        return "A lamp is being searched or paired. Finish that first." if self._pairs() else None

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
        store, old, jpeg = hub.store, hub.store.data, hub.picture.data and (hub.picture.data, hub.picture.about["width"], hub.picture.about["height"])
        store.data = {k: type(v)() for k, v in EMPTY.items()}
        store["bridges"].update(dict.fromkeys([*old["bridges"], *there.bridges, *there.found], REMOVED))
        try:
            if not store.save():
                raise NotSaved("This could not be saved. Nothing was changed.")
            hub.picture.remove()
            if not keep_networks:
                hub.networks.forget_all()
        except (NotSaved, OSError) as err:
            self._put_back(old, jpeg)
            raise err if isinstance(err, NotSaved) else NotSaved("The add-on could not write to its folder. Nothing was changed.") from None
        for memory in (hub.asking, hub.told, hub.missed, hub.changes, hub.listed, hub.quieted, hub.quieting, hub.woken, hub.offers.handles):
            memory.clear()
        hub.pairing.session = None                                       # an ended one, or check() had said no
        hub.see_again()
        LOG.info("started over, the networks %s", "stay" if keep_networks else "were removed")

    def _put_back(self, old, jpeg):
        store, picture = self.hub.store, self.hub.picture
        store.data = old
        store.save()                             # if that fails too, it is tried again until it works
        if jpeg and not picture.data:
            try:
                picture.save(*jpeg)
            except OSError as err:
                LOG.warning("the picture could not be put back: %s", type(err).__name__)

    # -- restore -------------------------------------------------------------------------------------------------------

    def summary(self, found):
        """What a backup would bring back, for the page. No key and no IDs."""
        hub, tables = self.hub, found.tables
        there, keys = hub.there(), {k for n in hub.networks.all() for k in n.keys}
        lights = {i for t in ("numbers", "kinds", "pins", "places", "ground") for i in tables[t] if i.startswith("light.")} | set(tables["order"])
        return {
            "created": found.created, "bad": found.bad, "order": len(tables["order"]), "numbers": len(tables["numbers"]), "kinds": len(tables["kinds"]),
            "same": len(tables["same"]), "pins": len(tables["pins"]), "places": len(tables["places"]), "ground": len(tables["ground"]),
            "picture": found.picture is not None, "source": bool(tables["imagery"]), "missing": len(lights - set(there.lamps)),
            "networks": [{"name": n.name, "lamps": len(n.lamps), "here": hub.networks.get(n.id) is not None or bool(keys & set(n.keys))} for n in found.networks]}

    def restore(self, found):
        """Puts back what is in the backup. What is not in it stays. All or nothing. Returns how many typed numbers were left out."""
        hub, store = self.hub, self.hub.store
        there = hub.there()
        self.check()
        old, jpeg = store.data, hub.picture.data and (hub.picture.data, hub.picture.about["width"], hub.picture.about["height"])
        new = copy.deepcopy(old)
        for name in backup.MINE:
            if name not in ("order", "numbers"):
                new[name].update(copy.deepcopy(found.tables[name]))
        if found.tables["order"]:
            new["order"] = list(dict.fromkeys([*found.tables["order"], *old["order"]]))
        store.data, left_out = new, 0
        for lamp, number in found.tables["numbers"].items():             # as when it is typed: two lights of one bridge never get the same number
            if lamp in there.lamps and (lamp in there.bluetooth or there.number_taken(lamp, number, store)):
                left_out += 1
            else:
                new["numbers"][lamp] = number
        try:
            if not store.save():
                raise NotSaved("This could not be saved. Nothing was changed.")
            if found.picture:
                hub.picture.save(*found.picture)
            added = hub.networks.add_again(found.networks)
        except (NotSaved, OSError) as err:
            self._put_back(old, None)
            self._old_picture(jpeg)
            raise err if isinstance(err, NotSaved) else NotSaved("The add-on could not write to its folder. Nothing was changed.") from None
        hub.see_again()
        LOG.info("restored a backup with %d networks, %d of them new", len(found.networks), len(added))
        return left_out

    def _old_picture(self, jpeg):
        picture = self.hub.picture
        if (jpeg and jpeg[0]) == picture.data:
            return
        try:
            picture.save(*jpeg) if jpeg else picture.remove()
        except OSError as err:
            LOG.warning("the picture could not be put back: %s", type(err).__name__)

    def view(self):
        return {"problem": self.problem(), "ownLights": self._makes_own_lights()}
