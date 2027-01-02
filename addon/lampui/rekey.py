# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Changes the key of a network, one lamp after the other.

The bridges get the new key next to the old one, each lamp is reset and paired again with its own number (pairing.py), and the old key goes
when no lamp needs it any more. Everything is saved in the network (networks.Change) before a bridge is told, so that a restart of anything
at any time leaves a state from where it goes on. Each step can be repeated: update() tells a bridge all it has to know again.

A bridge tells which key numbers it has, not which key is behind a number, and it only logs why it refuses something. But it makes a number
active together with a key only if it has exactly that key there, and its sensor "FastCon key ring" shows the active number. So that is the
proof (_where), and only that: a sensor that stays as it was proves nothing. No key is forgotten without it.

A call that seems to have failed can still arrive, and Home Assistant says yes to one that is stuck on a dead connection. Then the sensor would
show the end of an old question as the answer to a new one. So after each question the sensor has to show something that only the last call can
have done (_settle). If it does not, the bridge is in doubt, and there is no new question before everything old has arrived or is lost (_calm).
"""
import asyncio
import logging
import time
from dataclasses import replace

from .calls import KEY_ACTIONS, PAIR, Call, NotTaken, Refused
from .networks import KeyNumbers, NotSaved
from .pairing import ACTIVE, NO_KEY, TROUBLE, Problem

LOG = logging.getLogger("lampui.rekey")
SLOTS = 4                    # keys a bridge can keep
READ_S = 12                  # how long until the sensor should show what was sent
LATE_S = 165                 # a call arrives within that time or never: ESPHome's API ends a connection on which it got nothing for 150 s (2.5 times
                             # its keepalive of 60 s), Home Assistant after 110 s (it asks every 20 s and waits 90 s). And the sensor has to follow.
SLOW_S = 10                  # the page explains a step that takes longer
SETTLE_S = 2                 # the same for something that may change nothing
QUIET_S = 5                  # answers to older questions should be over by then
LISTEN_S = 8
SAID_S = 900                 # how long "it blinked" is about the last check
NEEDED = (PAIR, "fastcon_stop_pairing", "fastcon_clear_pairing", *(a for a in KEY_ACTIONS if a != "fastcon_verify_key"))
WORDS = {"gone": "This bridge is gone from Home Assistant.", "found": "This bridge is not added. Add it under Bridges.", "actions": "This bridge's actions are not known yet.",
         "cannot": "This bridge can't change keys. Update its firmware first.", "offline": "This bridge is offline.",
         "silent": "This bridge does not say which keys it has. Try later.", "nokey": NO_KEY, "busy": "This bridge is searching or pairing. Stop that first.",
         "behind": "This bridge is not up to date. Update it first.", "lost": "This bridge lacks a key. Update it first.",
         "full": "This bridge is full: four keys. Forget one with the action fastcon_forget_key.",
         "out": "This bridge is left out.",
         "doubt": "This bridge gave no clear answer. Press “Update it”.",
         "number": "This bridge has used up its key numbers. Flash it with another mesh_key_kvno, for example 2."}


class Undone(Problem):
    """And the bridge is as it was before."""


class Doubt(Problem):
    """It would take a long wait to go on with this bridge."""


class Step(asyncio.Lock):
    """Knows since when it is taken."""
    since = 0.0

    async def acquire(self):
        await super().acquire()
        self.since = time.monotonic()
        return True


class Rekey:
    def __init__(self, hub):
        self.hub = hub
        self.lock = Step()               # one step at a time, whichever window it came from
        self.permit = None               # for the allow-list: the call that is being made
        self.poll = 0.4
        self.checks = {}                 # (network, number) -> when the lamp was told to blink
        self.born = time.monotonic()     # nobody knows what was sent before that
        self.doubt = {}                  # bridge -> since when a call may still be on its way, or None: surely nothing is
        self.waits = False               # for the page: it waits for such calls

    # -- what the bridges say ------------------------------------------------------------------------------------------

    def bridge_problem(self, bridge):
        """Why this bridge cannot take part right now (one of WORDS), or None."""
        there = self.hub.there()
        if bridge not in there.bridges or there.own_radio(bridge):
            return "found" if bridge in there.found else "gone"
        if bridge not in there.prefix:
            return "actions"
        if not there.has_pairing(bridge) or not there.has_key_ring(bridge) or not all(f"{there.prefix[bridge]}_{a}" in there.services for a in NEEDED):
            return "cannot"
        if there.online(bridge) is not True:
            return "offline"
        return "nokey" if there.no_key(bridge) or self.hub.first_key.moves(bridge) else None if there.key_ring(bridge) else "silent"

    def _check_bridge(self, bridge):
        if self.hub.install.busy(bridge):
            raise Problem(self.hub.install.busy(bridge))
        problem = self.bridge_problem(bridge) or (self.hub.pairing.bridge_problem(bridge) == "busy" or self._pairs(bridge)) and "busy"
        if problem:
            raise Problem(WORDS[problem])

    def _pairs(self, bridge):
        session = self.hub.pairing.session
        return session is not None and session.state in ACTIVE and session.bridge == bridge

    async def _call(self, bridge, action, **data):
        call = self.permit = Call("esphome", f"{self.hub.there().prefix.get(bridge)}_{action}", data)
        try:
            await self.hub.call(call)
        except (NotTaken, Refused):
            raise
        except TROUBLE:
            self._doubt(bridge)
            raise
        finally:
            self.permit = None

    def _doubt(self, bridge):
        self.doubt[bridge] = time.monotonic()

    def _sure(self, bridge):
        """Whether nothing that was sent to this bridge can still be on its way."""
        return self.doubt.get(bridge, self.born) is None

    def _late(self, bridge):
        """How many seconds until that is so."""
        return float("-inf") if self._sure(bridge) else self.doubt.get(bridge, self.born) + LATE_S - time.monotonic()

    async def _calm(self, network_id, bridge):
        """Waits until that is so, or until the user leaves the bridge out."""
        while not self._sure(bridge):
            late = self._late(bridge)
            if self._changing(network_id, ending=True).change.bridges[bridge].out:
                raise Problem(WORDS["out"])
            if late <= 0:
                self._check_bridge(bridge)
                self.doubt[bridge] = None
                return
            self.waits = True
            try:
                await asyncio.sleep(min(late, 1))
            finally:
                self.waits = False

    async def _settle(self, bridge):
        """Whatever was sent before this is done now: the active number goes to another one and back, and nothing else that is on its way does that."""
        ring = self.hub.there().key_ring(bridge)
        other = next((n for n in ring["keys"] if n != ring["active"]), None)
        if other is None:
            self._doubt(bridge)
            raise Problem(f"{self.hub.bridge_name(bridge)} did not answer. Try again.")
        await self._active(bridge, other)
        await self._active(bridge, ring["active"])

    async def _until(self, bridge, good, seconds):
        """Whether the bridge's sensor says so within that time."""
        end = time.monotonic() + seconds
        while True:
            there = self.hub.there()
            ring = there.key_ring(bridge) if bridge in there.bridges else None
            if ring and good(ring):
                return True
            if time.monotonic() >= end:
                return False
            await asyncio.sleep(self.poll)

    def reach(self, network):
        """The bridges that probably reach lamps of this network: those that paired one, those with a light of the same number if nobody knows who
        paired the lamp (an import), and the partners of all these."""
        there, store = self.hub.world, self.hub.store       # not there(), which asks unable()
        if there is None:
            return set()
        known = {*there.bridges, *there.found}
        found = {b for l in network.lamps if l.bridge in known for b in there.network(l.bridge)} - set(there.found)
        lost = {l.number for l in network.lamps if l.bridge not in known}
        for i, light in there.every.items() if lost else ():
            bridge = light["device_id"]
            if bridge in there.bridges and bridge not in found and not there.own_radio(bridge) and there.kind(i, store) != "group" \
                    and lost & set(there.numbers(i, store)) - self._paired(network, bridge):
                found |= set(there.network(bridge))
        return found

    def _paired(self, network, bridge):
        """The numbers of the lamps in other networks that are known to be at this bridge."""
        there = self.hub.world
        known = {*there.bridges, *there.found}
        return {l.number for n in self.hub.networks.all() if n.id != network.id for l in n.lamps if l.bridge in known and bridge in there.network(l.bridge)}

    def apart(self, network):
        """{bridge: whether it has paired a lamp of this network}, for all that the user has not added: they get no new key. Not this computer's Bluetooth, which has none."""
        there = self.hub.world
        return {b: any(l.bridge == b for l in network.lamps) for b, f in there.found.items() if not f["bluetooth"] and b not in network.change.bridges} if there else {}

    @staticmethod
    def numbers(network):
        return sorted({l.number for l in network.lamps} | set(network.removed) | set(network.unsure))

    def _told(self, network):
        """What a bridge should have been told: the lamps that are on the new key."""
        return tuple(n for n in self.numbers(network) if network.change.on_new(n))

    def status(self, network, bridge):
        """ready, done, out, behind (it was not told everything), lost (it does not have a key it needs), or a word of bridge_problem()."""
        change, x = network.change, network.change.bridges[bridge]
        if x.out or x.done:
            return "out" if x.out else "done"
        problem = self.bridge_problem(bridge)
        if problem:
            return problem
        ring, told = self.hub.there().key_ring(bridge), self._told(network)
        if x.old is None:
            return "behind"
        if not self._has_all(network, x, ring["keys"]):
            return "lost"
        # lights: it changes with the bridge's list of which lamp has which key. That can be lost, or somebody else has changed it.
        if ring["active"] != self._wins(change, x) or x.told != told or x.lights != ring["lights"]:
            return "behind"
        return "ready"

    def _has_all(self, network, x, keys):
        """Whether the bridge has the keys it needs now."""
        return x.old is not None and (x.new in keys or not self._needs_new(network)) and (x.old in keys or not (network.change.back or self._needs_old(network)))

    def _needs_new(self, network):
        return not network.change.back or not network.change.ending and bool(self._told(network))

    def _needs_old(self, network):
        """Whether a lamp of the list may be on the old key, and may stay there for now."""
        return not network.change.ending and any(not network.change.on_new(l.number) or network.change.lamps[l.number] == "noted" for l in network.lamps)

    @staticmethod
    def _wins(change, x):
        return x.old if change.back else x.new

    def unable(self):
        """{(bridge, lamp number)}: this bridge does not have the key that the lamp is on. The lamp may have another way."""
        found = set()
        for n in self.hub.networks.all():
            if n.change:
                for b in {*self.reach(n), *n.change.bridges}:
                    x = n.change.bridges.get(b)
                    ring = self.hub.world.key_ring(b) if b in self.hub.world.bridges else None
                    lost = x is None or x.out or ring is not None and ring["lights"] != x.lights
                    found |= {(b, number) for number in self._told(n) if lost or number not in (x.told or ())}
            else:
                found |= {(b, l.number) for b, number in n.flash.items() if number is None for l in n.lamps}
        return found

    # -- what the user does --------------------------------------------------------------------------------------------

    def _changing(self, network_id, ending=False):
        networks = self.hub.networks
        networks.settle()
        network = networks.get(network_id)
        if network is None or network.change is None:
            raise Problem("The key is not being changed now. Look again.")
        if network.change.ending and not ending:
            raise Problem("The bridges are forgetting a key. Finish that first.")
        return network

    def _quiet(self, network):
        session = self.hub.pairing.session
        if self.hub.networks.pending or session and session.state in ACTIVE and session.network == network.id:
            raise Problem("A lamp is being searched or paired. Wait for that.")

    async def give(self, network_id, chosen):
        """These bridges get the new key. One that has it already keeps it, under the number it has there."""
        async with self.lock:
            network = self._changing(network_id)
            self._quiet(network)
            if not network.change.backup:
                raise Problem("Save the file with both keys first.")
            if network.change.back and network.change.own:
                raise Problem("The lamps are going back to the old key.")
            for bridge in chosen:
                self._check_bridge(bridge)
                if bridge in network.change.bridges:
                    raise Problem("This bridge has the key already. Look again.")
                if any(bridge in n.change.bridges for n in self.hub.networks.all() if n.change and n.id != network_id):
                    raise Problem("This bridge is changing another network's key. Finish that first.")
            for bridge in chosen:
                self.hub.networks.set_change(network_id, bridges={**self._changing(network_id).change.bridges, bridge: KeyNumbers()})
                await self._tell(network_id, bridge, wait=True)

    # -- which number is which key -------------------------------------------------------------------------------------

    async def _where(self, bridge, key, numbers):
        """Which of these numbers of the bridge is this key, or None if it shows no proof. Another number is the active one after that: this is
        only for new pairings, and _tell() sets it right."""
        active = self.hub.there().key_ring(bridge)["active"]
        for some in ([n for n in numbers if n != active], [n for n in numbers if n == active]):
            if not some:
                continue
            if some == [active]:                                 # it has to change, or there is nothing to see
                other = next((n for n in self.hub.there().key_ring(bridge)["keys"] if n != active), None)
                if other is None:
                    return None
                await self._active(bridge, other)
            for n in some:
                await self._call(bridge, "fastcon_set_key", kvno=n, key_hex=key, make_active=True)
            if await self._until(bridge, lambda r: r["active"] in some, READ_S):
                return self.hub.there().key_ring(bridge)["active"]
            await self._settle(bridge)                           # it refused them. Else a late yes would count for the next key
        return None

    async def _add(self, network_id, bridge, keys, added):
        """The bridge gets the first of these keys that it takes: it refuses one that it has. Returns that key."""
        ring = self.hub.there().key_ring(bridge)
        if len(ring["keys"]) >= SLOTS:
            raise Problem(WORDS["full"])
        number = max(ring["keys"]) + 1
        if number > 255:
            raise Problem(WORDS["number"])
        self._note(network_id, bridge, trial=(*added, number))   # first: whatever happens now, this number is known to be from here
        added.append(number)
        for key in keys:
            await self._call(bridge, "fastcon_set_key", kvno=number, key_hex=key, make_active=True)
            if await self._until(bridge, lambda r: number in r["keys"], READ_S):
                return key                                       # or the one before, if that was late. Then the other key does not prove itself either
        raise Problem(f"{self.hub.bridge_name(bridge)} did not take the key. Try again.")

    async def _prove(self, network_id, bridge):
        """Finds out which numbers the two keys have at this bridge. A key that it needs and does not have, it gets. If this fails, the bridge gets
        back what it had, and it does not take part if it was never proved to have the key of this network."""
        strange = await self._clean(network_id, bridge)
        network = self._changing(network_id, ending=True)
        x, ring, added, found = network.change.bridges[bridge], self.hub.there().key_ring(bridge), [], {}
        old, new = network.key.hex(), network.change.key.hex()
        unproven = Problem(f"{self.hub.bridge_name(bridge)} did not confirm this network's key. Only for other lamps? Leave it out. Else try again.")
        try:
            if len(ring["keys"]) == 1:                           # it cannot show anything about its only key until it has another one
                only = ring["keys"][0]
                key = await self._add(network_id, bridge, (new, old), added)
                found = {key: added[0], old if key == new else new: await self._where(bridge, old if key == new else new, [only])}
                if None in found.values():
                    raise unproven
            else:
                async def look(key):
                    number = await self._where(bridge, key, [n for n in ring["keys"] if n not in found.values() and n not in strange])
                    found.update({key: number} if number else {})
                for key in (old, new):
                    await look(key)
                if not found:
                    raise unproven
                for key, needed in ((new, self._needs_new(network)), (old, network.change.back or self._needs_old(network))):
                    if key not in found and needed:
                        await self._add(network_id, bridge, (key,), added)
                        found[key] = added[-1]
                    elif key not in found:
                        await look(key)                          # "It does not have it" is the last word about this key, and a yes can have been late
                    if key not in found:                         # a number that no key has, so there is nothing to forget
                        found[key] = next(n for n in range(255, 0, -1) if n not in {*self.hub.there().key_ring(bridge)["keys"], *found.values()})
            self._no_double(network, bridge, found.values())
        except (Problem, NotSaved, *TROUBLE) as err:
            undone = await self._undo(bridge, x.was, added)
            if not undone or isinstance(err, NotSaved):
                self._doubt(bridge)
                raise                                            # the numbers of this try are saved, so the next one takes them back first
            if x.pins:
                self._note(network_id, bridge, trial=(), was=None)
            else:
                self.hub.networks.set_change(network_id, bridges={b: k for b, k in self._changing(network_id, ending=True).change.bridges.items() if b != bridge})
            raise Undone(str(err) if isinstance(err, Problem) else f"{self.hub.bridge_name(bridge)} did not answer and was set back. Try again.") from None
        before = x.before or (x.was if x.was not in found.values() else None)
        self._note(network_id, bridge, old=found[old], new=found[new], before=before, trial=(), was=None)

    async def _clean(self, network_id, bridge):
        """An earlier try was cut off, by an error or a restart. The bridge may have the key that it was only tried with, and that would look like a
        proof now. So it goes first. Returns the numbers that turned out to have another key: somebody else has put it there."""
        network, strange = self._changing(network_id, ending=True), []
        x = network.change.bridges[bridge]
        await self._calm(network_id, bridge)
        ring = self.hub.there().key_ring(bridge)
        rest = [n for n in ring["keys"] if n not in x.trial]
        active = next((n for n in (x.was, ring["active"]) if n in rest), rest[0] if rest else ring["active"])
        for number in x.trial if rest else ():                   # else the bridge was erased meanwhile, and this is its own key
            if number not in ring["keys"]:
                continue
            if not await self._ours(network, bridge, number, rest[0]):
                strange.append(number)
            elif not await self._undo(bridge, active, [number]):
                raise Problem(f"{self.hub.bridge_name(bridge)} still has a key from the last try. Try again.")
        self._note(network_id, bridge, trial=(), was=active)
        return strange

    async def _ours(self, network, bridge, number, other):
        """Whether one of the two keys has this number. No is only an answer if the sensor follows, so that is looked at before."""
        for key in (network.change.key, network.key) * 2:        # twice: a yes that was only late is no "no"
            await self._active(bridge, other)
            await self._call(bridge, "fastcon_set_key", kvno=number, key_hex=key.hex(), make_active=True)
            if await self._until(bridge, lambda r: r["active"] == number, READ_S):
                return True
            await self._settle(bridge)
        return False

    async def _undo(self, bridge, active, added):
        """Whether the bridge is surely as before. That is so only if nothing is on its way and the sensor has shown what was added, and then that it
        went. Everything is sent in any case: a bridge takes one call after the other, so this also ends what is still on its way."""
        if self._sure(bridge) and set(added) - set(self.hub.there().key_ring(bridge)["keys"]):
            try:
                await self._settle(bridge)                       # it refused it, or it has it by now
            except (Problem, *TROUBLE):
                pass                                             # in doubt now
        for _ in range(2):                                       # one call that fails is no reason to leave a key there
            try:
                await self._call(bridge, "fastcon_use_key", kvno=active)
                good = await self._until(bridge, lambda r: r["active"] == active, READ_S)
                for number in added:
                    await self._call(bridge, "fastcon_forget_key", kvno=number)
                    good = await self._until(bridge, lambda r: number not in r["keys"], READ_S) and good
                if not good:
                    self._doubt(bridge)
                return self._sure(bridge)
            except TROUBLE:
                pass
        return False

    def _others(self, network, bridge, own):
        """{number: (lamp, network)} of other networks at this bridge, if it has more keys than these two."""
        if not set(self.hub.there().key_ring(bridge)["keys"]) - set(own):
            return {}
        return {l.number: (l, n) for n in self.hub.networks.all() if n.id != network.id and bridge in self.reach(n) for l in n.lamps}

    def _no_double(self, network, bridge, own):
        """A bridge keeps one key for each lamp number."""
        others = self._others(network, bridge, own)
        lamp = next((l for l in network.lamps if l.number in others), None)
        if lamp:
            other, there = others[lamp.number]
            raise Problem(f"{lamp.name} and {other.name} ({there.name}) both have number {lamp.number}, and {self.hub.bridge_name(bridge)} reaches both. Remove one or give it another number.")

    async def _active(self, bridge, number):
        if self.hub.there().key_ring(bridge)["active"] != number:
            await self._call(bridge, "fastcon_use_key", kvno=number)
            if not await self._until(bridge, lambda r: r["active"] == number, READ_S):
                self._doubt(bridge)
                raise Problem(f"{self.hub.bridge_name(bridge)} did not take the key for new lamps. Try again.")

    async def update(self, network_id, bridge):
        """Tells a bridge again all it has to know. It was offline, or it has lost its keys."""
        async with self.lock:
            network = self._changing(network_id)
            if bridge not in network.change.bridges:
                raise Problem("This bridge is left out now. Look again.")
            self._check_bridge(bridge)
            self._note(network_id, bridge, out=False)
            await self._tell(network_id, bridge, wait=True)

    async def _tell(self, network_id, bridge, sure=False, wait=False):
        """sure: a key is about to go, so a bridge that has only one of the two keys has to prove which one.
        wait: the user wants this bridge, so a long wait is fine. Else Doubt is raised, and the other bridges go on."""
        network = self._changing(network_id, ending=True)
        x, ring = network.change.bridges[bridge], self.hub.there().key_ring(bridge)
        if ring is None:
            raise Problem(WORDS["silent"])
        # It is new, or it has forgotten more than a key. Or it was flashed with one of the keys: with firmware up to 0.2.0-beta.6 that has the number of the configuration then, which was the other one's.
        if not self._has_all(network, x, ring["keys"]) or not {x.old, x.new} <= set(ring["keys"]) and (sure or x.lights != ring["lights"]):
            self._note(network_id, bridge, told=None, lights=None)
            if not wait and self._late(bridge) > 0:
                raise Doubt(WORDS["doubt"])
            await self._prove(network_id, bridge)
            network = self._changing(network_id, ending=True)
            x = network.change.bridges[bridge]
        self._no_double(network, bridge, (x.old, x.new))
        await self._active(bridge, self._wins(network.change, x))
        ring, told = self.hub.there().key_ring(bridge), self._told(network)
        mine = [n for n in self.numbers(network) if n not in self._others(network, bridge, (x.old, x.new))]
        self._note(network_id, bridge, pins=tuple(sorted({*x.pins, *mine})))
        for numbers, kvno in (([n for n in mine if n in told], x.new), ([n for n in mine if n not in told], x.old)):
            if numbers and kvno in ring["keys"]:
                await self._call(bridge, "fastcon_set_light_kvno", light_ids=numbers, kvno=kvno)
        if ring["lights"]:
            await self._until(bridge, lambda r: r["lights"] != ring["lights"], SETTLE_S)
        self._note(network_id, bridge, told=told, lights=self.hub.there().key_ring(bridge)["lights"])

    def _note(self, network_id, bridge, **what):
        change = self.hub.networks.get(network_id).change
        new = replace(change.bridges[bridge], **what)
        if new != change.bridges[bridge]:
            self.hub.networks.set_change(network_id, bridges={**change.bridges, bridge: new})

    async def after_move(self, network_id):
        """A lamp has another key now: the other bridges have to know. One that cannot be told now is shown as not up to date."""
        async with self.lock:
            try:
                await self._tell_all(network_id)
            except (Problem, NotSaved) as err:
                LOG.info("the bridges were not told: %s", type(err).__name__)

    async def _tell_all(self, network_id):
        """Returns the bridges that could not be told, with the reason."""
        left = {}
        for bridge in self._changing(network_id, ending=True).change.bridges:
            if self._changing(network_id, ending=True).change.bridges[bridge].out:
                continue
            try:
                self._check_bridge(bridge)
                await self._tell(network_id, bridge)
            except (Problem, *TROUBLE) as err:
                LOG.info("a bridge was not told: %s", type(err).__name__)
                left[bridge] = str(err) if isinstance(err, Problem) else WORDS["offline"]
        return left

    def leave_out(self, network_id, bridge):
        """The bridge is broken or gone, or it has its new key from its configuration. It is not asked any more, until update()."""
        network = self._changing(network_id, ending=True)
        self._quiet(network)
        if bridge not in network.change.bridges:
            raise Problem("This bridge is left out now. Look again.")
        self._note(network_id, bridge, out=True)

    # -- one lamp ------------------------------------------------------------------------------------------------------

    def check_move(self, network_id, number, bridge):
        """Makes sure that this lamp can be paired with the other key through this bridge now. Returns (network, lamp)."""
        network = self._changing(network_id)
        lamp = network.lamp(number)
        if lamp is None:
            raise Problem("This lamp is off the list.")
        if network.change.arrived(number):
            raise Problem(f"{lamp.name} has moved already.")
        if bridge not in network.change.bridges:
            raise Problem("Give this bridge the new key first.")
        status = self.status(network, bridge)
        if status != "ready" or self.lock.locked():
            raise Problem(WORDS.get(status, WORDS["behind"]))
        return network, lamp

    def right_key(self, network_id, bridge):
        """Whether the bridge still pairs with the key that lamps should get now."""
        network = self.hub.networks.get(network_id)
        x = network and network.change and network.change.bridges.get(bridge)
        ring = self.hub.world.key_ring(bridge) if self.hub.world and bridge in self.hub.world.bridges else None
        return bool(x and ring) and ring["active"] == self._wins(network.change, x)

    def identity_problem(self, network, lamp, device_id):
        """Why the lamp that was found cannot be this saved one, or None."""
        everywhere = [(n, l) for n in self.hub.networks.all() for l in [*n.lamps, *(r.lamp for r in n.removed.values())] if l.device_id == device_id]
        other = next((l for n, l in everywhere if (n.id, l.number) != (network.id, lamp.number)), None)
        if other:
            return f"This is {other.name}, not {lamp.name}. Turn on only the lamp you want to move."
        if lamp.device_id and lamp.device_id != device_id:
            return f"This is not {lamp.name}: another ID."
        return None

    async def check(self, network_id, number):
        """Asks the lamp which key it has. Returns "heard" (the one it should have now), "other" (the other one) or the name of a bridge: nobody heard
        an answer, so this bridge told the lamp to blink with the key it should have, and the user has to look. A lamp can be too far away to be heard."""
        async with self.lock:
            network = self._changing(network_id)
            self._quiet(network)
            lamp, change = network.lamp(number), network.change
            if lamp is None:
                raise Problem("This lamp is off the list.")
            if change.arrived(number) and change.lamps.get(number) != "said":
                raise Problem(f"{lamp.name} has moved already.")
            self.checks.pop((network_id, number), None)
            bridges = [b for b in change.bridges if self.status(network, b) in ("ready", "behind")]
            if not bridges:
                raise Problem("No bridge with the new key is ready. Update one first.")
            for b in list(bridges):
                self._check_bridge(b)
                try:
                    await self._tell(network_id, b)
                except Doubt:
                    bridges.remove(b)
                    if not bridges:
                        raise
            change = self._changing(network_id).change
            for b in bridges:                                    # if this is not finished, the bridge counts as not up to date
                self._note(network_id, b, told=None)
                await self._call(b, "fastcon_set_light_kvno", light_ids=[number], kvno=self._wins(change, change.bridges[b]))
            await asyncio.sleep(QUIET_S)
            heard = await self._heard(change, bridges, number)
            if heard:
                self._mark(network_id, number, "heard" if heard == "new" else None)
                await self._tell_all(network_id)
                return "heard" if heard == ("old" if change.back else "new") else "other"
            there = self.hub.there()
            able = sorted((b for b in bridges if f"{there.prefix[b]}_fastcon_lamp_identify" in there.services), key=lambda b: b != lamp.bridge)
            if not able:
                await self._tell_all(network_id)
                raise Problem(f"No bridge heard {lamp.name} or can make it blink. Bring it closer, or update the bridge.")
            return await self._blink(network_id, number, able)

    async def _heard(self, change, bridges, number):
        """The key that the lamp has: "new", "old", or None if nobody knows. A bridge hears a lamp with any of its keys, so an answer counts only if
        the bridge says which key it was. Older firmware does not."""
        from .hub import now_ms                                  # it uses this module
        there, stats = self.hub.there(), self.hub.store["stats"]
        bridges = [b for b in bridges if all(f"{there.prefix[b]}_{a}" in there.services for a in ("fastcon_verify_key", "fastcon_link_stats"))]
        for ask in ("wins", "loses"):
            asked = now_ms()
            for b in bridges:
                x = change.bridges[b]
                kvno = self._wins(change, x) if ask == "wins" else x.old + x.new - self._wins(change, x)
                if kvno in there.key_ring(b)["keys"]:
                    await self._call(b, "fastcon_verify_key", light_ids=[number], kvno=kvno, listen_seconds=LISTEN_S)
            end = time.monotonic() + LISTEN_S
            while bridges and time.monotonic() < end:
                await asyncio.sleep(LISTEN_S / 4)
                for b in bridges:
                    await self.hub.call(Call("esphome", f"{there.prefix[b]}_fastcon_link_stats", {"light_ids": [number]}))
                await asyncio.sleep(min(1, LISTEN_S / 8))
                told = {b: stats.get(f"{b}/{number}") or {} for b in bridges}
                keys = {{change.bridges[b].old: "old", change.bridges[b].new: "new"}.get(s["key"]) for b, s in told.items() if s.get("key") and (s["heardAt"] or 0) > asked}
                if len(keys) == 1 and None not in keys:
                    return keys.pop()
            bridges = [b for b in bridges if told[b].get("key") is not None]
        return None

    async def _blink(self, network_id, number, bridges):
        """One bridge after the other: a lamp that is too far away from the first one still gets its chance."""
        await self.hub.call(Call("esphome", f"{self.hub.there().prefix[bridges[0]]}_fastcon_lamp_identify", {"light_ids": [number], "times": 3}))
        self.checks[network_id, number] = time.monotonic(), bridges[1:]
        return self.hub.bridge_name(bridges[0])

    async def said(self, network_id, number, blinked):
        """The user has looked at the lamp after check(). Returns the name of the next bridge that made it blink, or None: this is over."""
        async with self.lock:
            network = self._changing(network_id)
            at, more = self.checks.pop((network_id, number), (float("-inf"), ()))
            if time.monotonic() - at > SAID_S or network.lamp(number) is None:
                raise Problem("Too long ago. Check the lamp again.")
            more = [b for b in more if self.bridge_problem(b) is None]
            if blinked:
                self._mark(network_id, number, None if network.change.back else "said")
            elif more:
                return await self._blink(network_id, number, more)
            elif network.change.lamps.get(number):
                self._mark(network_id, number, "tried")
            await self._tell_all(network_id)
            return None

    def _mark(self, network_id, number, state):
        """state None: it is on the old key."""
        rest = {n: s for n, s in self._changing(network_id).change.lamps.items() if n != number}
        self.hub.networks.set_change(network_id, lamps={**rest, number: state} if state else rest)

    # -- the end -------------------------------------------------------------------------------------------------------

    def left(self, network):
        """[{"number", "name", "why"}]: what nobody reaches any more once the key that lost is forgotten. why: "list", "removed" (off the list),
        "unsure" (a pairing without a clear end) or "light" (Home Assistant has a light with this number that is not in the network)."""
        change, mine = network.change, set(self.numbers(network))
        left = [{"number": l.number, "name": l.name, "why": "list"} for l in network.lamps if not change.arrived(l.number)]
        left += [{"number": n, "name": r.lamp.name, "why": "removed"} for n, r in sorted(network.removed.items()) if not change.arrived(n) and not r.other_key]
        if not change.back:
            left += [{"number": n, "name": None, "why": "unsure"} for n in sorted(set(network.unsure) - {l["number"] for l in left} - {l.number for l in network.lamps})]
            there, store, lights = self.hub.there(), self.hub.store, {}
            others = {n for x in self.hub.networks.all() if x.id != network.id for n in self.numbers(x)}
            for i, l in there.every.items():
                if l["device_id"] in change.bridges and not change.bridges[l["device_id"]].out and there.kind(i, store) != "group":
                    for n in set(there.numbers(i, store)) - mine - others:
                        lights.setdefault(n, there.lamp_name(i))
            left += [{"number": n, "name": name, "why": "light"} for n, name in sorted(lights.items())]
        return left

    async def turn(self, network_id, back):
        """The user wants the old key again after all, or the new one."""
        async with self.lock:
            network = self._changing(network_id)
            self._quiet(network)
            if back and not network.change.bridges:
                if not network.change.own:
                    raise Problem("Lamps may have the new key already. Give it to your bridges and check them first.")
                self.hub.networks.drop_change(network_id)                               # nobody has got the new key
                return
            bridges = {b: replace(x, told=None, done=False) for b, x in network.change.bridges.items()}
            self.hub.networks.set_change(network_id, back=back, bridges=bridges)
            if back and not network.change.lamps:                                       # no lamp has moved
                self.hub.networks.give_up(network_id, set())
                await self._end(network_id)
            else:
                await self._tell_all(network_id)

    async def finish(self, network_id, give_up):
        """The key that nobody needs any more goes. give_up: the numbers of left(), which the user has seen and confirmed.
        Returns {bridge: why it still has the key}. Then this can be asked for again."""
        async with self.lock:
            network = self._changing(network_id, ending=True)
            self._quiet(network)
            if not network.change.ending:
                if not network.change.backup:
                    raise Problem("Save the file with both keys first.")
                if all(x.out for x in network.change.bridges.values()):
                    raise Problem("No bridge has the new key.")
                left = self.left(network)
                if sorted(l["number"] for l in left) != sorted(give_up):
                    raise Problem("The lamps have changed. Look again.")
                self.hub.networks.give_up(network_id, {l["number"] for l in left if l["why"] == "list"})
            return await self._end(network_id)

    async def _end(self, network_id):
        left = {}

        def now(bridge):
            return self._changing(network_id, ending=True).change.bridges[bridge]
        for bridge in self._changing(network_id, ending=True).change.bridges:
            try:
                if not now(bridge).out and not self._finished(network_id, bridge):
                    self._check_bridge(bridge)
                    await self._forget(network_id, bridge)
            except (Problem, *TROUBLE) as err:
                LOG.info("a bridge still has the old key: %s", type(err).__name__)
                left[bridge] = str(err) if isinstance(err, Problem) else WORDS["offline"]
        network = self._changing(network_id, ending=True)
        for bridge, x in network.change.bridges.items():         # the others took a while, and one that was finished can have been flashed meanwhile
            if x.out:
                left.pop(bridge, None)
            elif bridge not in left and not self._finished(network_id, bridge):
                left[bridge] = WORDS.get(self.bridge_problem(bridge), WORDS["behind"])
        network = self._changing(network_id, ending=True)
        if left:
            return left
        if self.hub.store["typed"].pop(network_id, None):        # the bridges have proved that they have it
            self.hub.store.dirty = True
        if network.change.back:
            self.hub.networks.drop_change(network_id)
        else:                                # their configuration still has the old key
            change, near = network.change, self.reach(network)
            flash = {**network.flash, **dict.fromkeys(self.reach(network)),
                     **{b: None for b, sure in self.apart(network).items() if sure},
                     **{b: None if x.out else x.new for b, x in network.change.bridges.items()}}
            # One that got its first key from here has none in its configuration, so there is nothing to replace.
            self.hub.networks.end_change(network_id, {b: number for b, number in flash.items() if number is None or not self.hub.first_key.has(b)})
            self.hub.removal.key_changed({**dict.fromkeys(near, (None, None)), **{b: (x.old, None if x.out else x.new) for b, x in change.bridges.items()}},
                                         {l.number for l in network.lamps if change.arrived(l.number)})
        return {}

    def _finished(self, network_id, bridge):
        """Whether the bridge has done its part and is still as it was then. If not, it has to do it again."""
        change = self._changing(network_id, ending=True).change
        x, ring = change.bridges[bridge], self.hub.there().key_ring(bridge) if self.bridge_problem(bridge) is None else None
        wins = self._wins(change, x)
        same = x.done and ring is not None and wins in ring["keys"] and x.old + x.new - wins not in ring["keys"] and ring["lights"] == x.lights
        if x.done and not same:
            self._note(network_id, bridge, done=False)
        return same

    async def _forget(self, network_id, bridge):
        await self._calm(network_id, bridge)
        await self._tell(network_id, bridge, sure=True, wait=True)
        network, name = self._changing(network_id, ending=True), self.hub.bridge_name(bridge)
        change, x, keys = network.change, network.change.bridges[bridge], self.hub.there().key_ring(bridge)["keys"]
        wins = self._wins(change, x)
        loses = x.old + x.new - wins
        if loses in keys:
            good, bad = (network.key.hex(), change.key.hex()) if change.back else (change.key.hex(), network.key.hex())
            if await self._where(bridge, bad, [loses]) != loses or await self._where(bridge, good, [wins]) != wins:
                self._note(network_id, bridge, old=None, new=None, told=None)            # to be found out again
                raise Problem(f"{name} did not confirm its keys, so it forgot none. Try again.")
            # The bridge keeps a key as long as it knows a lamp with it. The add-on speaks for the lamps it knows, and for those it has told the
            # bridge about in the meantime. If the bridge knows more, and has no other keys that these could be on, for them too. Not for the numbers
            # that a search takes: the bridge refuses one that is tied to another key, and nothing unties it, so the next key change could not begin.
            mine = {*self.numbers(network), *(l["number"] for l in self.left(network)), *x.pins} - set(self._others(network, bridge, (x.old, x.new)))
            more = set(range(1, 256)) - set(self.hub.pairing.spare(bridge)) if set(keys) == {x.old, x.new} else ()
            for numbers in filter(None, (mine, more)):
                await self._call(bridge, "fastcon_set_light_kvno", light_ids=sorted(numbers), kvno=wins)
                await self._call(bridge, "fastcon_forget_key", kvno=loses)
                if await self._until(bridge, lambda r: loses not in r["keys"], READ_S):
                    break
            else:
                self._doubt(bridge)
                raise Problem(f"{name} uses the key for an unknown lamp. Leave it out and flash it with the new key.")
        if x.before in keys:                                     # new lamps got the key of another network there
            await self._active(bridge, x.before)
        self._note(network_id, bridge, done=True, lights=self.hub.there().key_ring(bridge)["lights"])

    # -- what the page is told: numbers and words, never a key ---------------------------------------------------------

    @staticmethod
    def _word(change, number):
        """arrived, said (the same, but only the user has seen it), tried, unclear, noted (a file says that it has the new key) or waiting."""
        state = change.lamps.get(number)
        return (state if state == "said" else "arrived") if change.arrived(number) else state if state in ("tried", "unclear", "noted") else "waiting"

    def _strange(self, network, bridge):
        """Whether the bridge has more keys than the saved networks explain. The numbers of those lamps are not known, so nobody can warn of a double one."""
        ring, x = self.hub.world.key_ring(bridge), network.change.bridges.get(bridge)
        if ring is None:
            return False
        own = len({x.old, x.new} & set(ring["keys"])) if x and x.old else 1 if network.change.own else 2       # after an import it may have both
        return len(ring["keys"]) - own > sum(2 if n.change else 1 for n in self.hub.networks.all() if n.id != network.id and bridge in self.reach(n))

    def view(self, network):
        """About the change of one network."""
        change = network.change
        facts = {"back": change.back, "ending": change.ending, "backup": change.backup, "own": change.own, "made": change.made, "fresh": change.fresh,
                 "touched": bool(change.lamps)}
        if self.hub.world is None:
            return {**facts, "lamps": {}, "bridges": [], "left": [], "missing": [], "apart": [], "strange": []}
        there = self.hub.there()

        name = there.told_name
        # trial, new: that it may have the new key only from a check, or surely has it. If it is left out, nobody takes it back.
        bridges = [{"id": b, "name": name(b), "status": self.status(network, b), "trial": bool(x.trial), "new": x.new is not None} for b, x in change.bridges.items()]
        return {**facts, "at": change.at, "working": self.lock.locked(),
                "slow": self.lock.locked() and ("waits" if self.waits else "works" if time.monotonic() - self.lock.since > SLOW_S else None) or None,
                "lamps": {l.number: self._word(change, l.number) for l in network.lamps},
                "bridges": bridges, "left": self.left(network),
                "strange": [{"id": b, "name": name(b)} for b in there.bridges if not there.own_radio(b) and self._strange(network, b)],
                "apart": sorted(({"name": there.found_name(b), "sure": sure} for b, sure in self.apart(network).items()), key=lambda b: b["name"]),
                "missing": sorted(({"id": b, "name": name(b)} for b in self.reach(network) - set(change.bridges)), key=lambda b: b["name"])}

    def several(self, bridge, number):
        """Whether the bridge has keys of other networks too after a change, as far as it says that. number: its number of the new key there, or None if
        it was left out: then it may have both keys of this network."""
        ring = self.hub.world.key_ring(bridge) if self.hub.world and bridge in self.hub.world.bridges else None
        return ring is not None and (len(ring["keys"]) > 2 if number is None else bool(set(ring["keys"]) - {number}))

    def other_keys(self, network):
        """Whether there are other networks, or a bridge says that it has more keys than the one of this network."""
        there = self.hub.world
        return len(self.hub.networks.all()) > 1 or any(self.several(b, network.flash[b]) if b in network.flash else len((there.key_ring(b) or {"keys": ()})["keys"]) > 1
                                                       for b in (there.bridges if there else ()))

    def bridges(self):
        """All bridges, for choosing some of them."""
        there = self.hub.there()
        found = []
        for b in there.bridges:
            if not there.own_radio(b):
                ring, problem = there.key_ring(b), self.bridge_problem(b)
                keys = ring["keys"] if ring else []
                partner = there.partner(b)
                found.append({"id": b, "name": there.bridge_name(b), "keys": keys, "partner": partner and there.bridge_name(partner), "keeps": self.hub.first_key.has(b), "problem":
                              problem or ("full" if len(keys) >= SLOTS else "number" if max(keys) >= 255 else None)})
        return found
