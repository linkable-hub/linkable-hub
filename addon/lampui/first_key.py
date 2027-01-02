# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Sets up a bridge that has no mesh key yet, for somebody with new lamps who never used BRMesh.

Only when the user asks, and only for a bridge that says itself that it has no key. It gets the key of a saved network, or that of a new one. The key is saved
before it is sent, and so is which network this bridge is to get: whatever is lost on the way, the next try sends the same key. The bridge keeps it itself.

Its sensor only says that there is a key now, not which one: somebody else may have been faster. So the bridge is asked (bridge_keys.py), and a key that it has is
never replaced: the bridge refuses another key under the same number, and this asks nothing else of it. No lamp gets anything by this.

A wrong choice can be changed (change()), as long as no lamp is on that key. The bridge gets the other key with the next number, and then it has to lose the first one:
a light without a key number of its own, like those of its configuration, uses the lowest key that the bridge has (light_kvno() in components/fastcon/fastcon_keys.cpp).
It refuses to lose it while it knows such a light, so those get the new number before that.
"""
import asyncio
import logging

from . import rekey, removal
from .calls import FIRST, FORGET, SET_KEY, SET_LIGHTS, Call, NotReady, NotTaken, Refused
from .networks import NotSaved
from .pairing import TROUBLE, Problem

LOG = logging.getLogger("lampui.first_key")
SILENT = "No answer yet. Try again in a moment: the key stays the same."
TWINS = "Two bridges have this name in ESPHome."
UNSURE = "Update this bridge's firmware first. Another bridge may have no key either, and the add-on can't tell them apart."


class Strays(Exception):
    """The bridge has the key that it is to lose for lamps that the user has not been asked about. numbers: all that nobody here knows."""
    def __init__(self, numbers):
        super().__init__("lamps that nobody here knows")
        self.numbers = numbers


class FirstKey:
    def __init__(self, hub):
        self.hub = hub
        self.lock = asyncio.Lock()
        self.permit = None       # for the allow-list: (bridge, the call that gives it its first key)
        self.other = None        # the same for a step of change()
        self.made = False        # whether the last network came from _network()
        self.using = None        # the IDs of the networks that this is about right now

    # -- what is known -------------------------------------------------------------------------------------------------

    def has(self, bridge):
        """Whether the bridge has got its first key from here. Then it keeps the key itself, and its configuration needs none."""
        return self.hub.store["first"].get(bridge, {"has": False})["has"]

    def _begun(self, bridge):
        """The network of a try that has not ended well yet, or None."""
        entry = self.hub.store["first"].get(bridge)
        network = self.hub.networks.get(entry["network"]) if entry and not entry["has"] else None
        return network if network and network.key else None

    def moves(self, bridge):
        """The ID of the network that the bridge is leaving, if that has not ended yet: until then nobody knows which key a new lamp would get."""
        return self.hub.store["first"][bridge].get("old") if self._begun(bridge) else None

    def leaving(self, bridge):
        """The name of that network, None if there is none."""
        network = self.hub.networks.get(self.moves(bridge))
        return network and network.name

    def uses(self, network_id):
        """Whether this network has to stay as it is: a bridge is getting its key right now, or has not yet changed to or from it for sure."""
        there, first = self.hub.world, self.hub.store["first"]       # also without Home Assistant. Then any bridge may still be there
        return network_id in (self.using or ()) or any(network_id in (e["network"], e["old"]) for b, e in first.items() if "old" in e and (there is None or b in there.bridges))

    def _free(self, bridge):
        """The network of this bridge, if it may still get another one: it is from here, and no lamp is on its key as far as anybody knows."""
        hub, there, entry = self.hub, self.hub.there(), self.hub.store["first"].get(bridge)
        network, ring = hub.networks.get(entry["network"]) if entry and entry["has"] else None, there.key_ring(bridge)
        if not network or not network.key or network.change or network.lamps or network.unsure or network.removed or not ring or len(ring["keys"]) != 1:
            return None
        said = there._sensor(bridge, removal.SENSOR)[0] or ""
        slots = any(l["device_id"] == bridge and removal.in_slot(l) for l in there.every.values()) or said and not said.startswith("0/") and said[0].isdigit()
        return None if slots or any(k.startswith(f"slot:{bridge}/") for k in hub.store["removed"]) else network

    def networks(self):
        """{bridge: {"id", "name", "free": whether it may get another one}} of the bridges that were set up here."""
        there, out = self.hub.there(), {}
        for bridge, entry in self.hub.store["first"].items():
            network = self.hub.networks.get(entry["network"]) if entry["has"] and bridge in there.bridges and not there.no_key(bridge) else None
            if network:
                out[bridge] = {"id": network.id, "name": network.name, "free": self._free(bridge) is not None}
        return out

    def view(self):
        """{bridge: {"again": whether there was a try}} of the bridges to set up. One that has a key by now, and has not said that it is the right one, too."""
        there = self.hub.there()
        out = {b: {"again": self._begun(b) is not None} for b in there.bridges if not there.own_radio(b) and there.key_ring(b)}
        return {b: entry for b, entry in out.items() if entry["again"] or there.no_key(b)}

    def permitted(self):
        """The call that may be made, as long as its bridge says that it has no key."""
        bridge, call = self.permit or (None, None)
        there = self.hub.world
        return call if call and there and bridge in there.bridges and there.no_key(bridge) else None

    def permitted_other(self):
        """The step of change() that may be made: only at a bridge that is leaving a network, and only if it fits what the bridge says it has."""
        bridge, call = self.other or (None, None)
        there, entry = self.hub.world, self.hub.store["first"].get(bridge)
        ring = there.key_ring(bridge) if there and bridge in there.bridges else None
        if not call or not ring or not ring["keys"] or not entry or entry["has"] or "old" not in entry:
            return None
        action, number, network = call.service.partition("_fastcon_")[2], call.data["kvno"], self.hub.networks.get(entry["network"])
        good = {"set_key": network and network.key and call.data.get("key_hex") == network.key.hex() and number in (*ring["keys"], max(ring["keys"]) + 1),
                "set_light_kvno": number == ring["active"], "forget_key": number in ring["keys"] and number != ring["active"]}.get(action)
        return call if good else None

    # -- what the user does --------------------------------------------------------------------------------------------

    def _check(self, bridge):
        there, keys = self.hub.there(), self.hub.bridge_keys
        if bridge not in there.bridges or there.own_radio(bridge):
            raise Problem("This bridge isn't connected.")
        if there.online(bridge) is not True:
            raise Problem("This bridge is offline.")
        if f"{there.prefix.get(bridge)}_{SET_KEY}" not in there.services or not keys.can(bridge):
            raise Problem(TWINS if there.same_name(bridge) else "This bridge's actions are not known yet.")
        if there.key_ring(bridge) is None:
            raise Problem("This bridge does not say yet whether it has a key. Try later.")
        keys.check_quiet(bridge)

    def _network(self, bridge, network_id):
        """The network to use. A try that was begun goes on with the same one, and so there is never a second new key for one bridge."""
        networks, begun, self.made = self.hub.networks, self._begun(bridge), False
        if begun and network_id not in (None, begun.id):       # a page that is not up to date. That key may be on its way still
            raise Problem(f"This bridge is to get the key of {begun.name}. Try again.")
        if begun:
            return begun
        self.made = network_id is None
        if self.made:
            network_id = networks.make(self.hub.bridge_keys.new_name())
            LOG.info("made a network with a new key")
        network = networks.get(network_id)
        if network is None or not network.key:
            raise Problem("This network is gone, or its key is not saved.")
        return network

    def _note(self, bridge, network_id, has, old=None):
        """Saved at once: after a restart of the add-on this has to be known. "made": which of the two networks were made here, for this or another bridge."""
        store, before = self.hub.store, self.hub.store["first"].get(bridge)
        made = {network_id, old} & {*(i for e in store["first"].values() for i in e.get("made", ())), *((network_id,) if self.made else ())}
        store["first"][bridge] = {"network": network_id, "has": has, **({"made": sorted(made)} if made else {}), **({"old": old} if old else {})}
        if not store.save() and not has:
            store["first"].pop(bridge)
            store["first"].update({bridge: before} if before else {})
            raise NotSaved("Could not be saved. The bridge got nothing.")

    async def give(self, bridge, network_id, lost=()):
        """network_id None: a new one, or the one of a try before. Returns the ID of the network that the bridge has now. Strays: only if it is leaving one.
        lost: as in change()."""
        if self.lock.locked():
            raise Problem("A bridge is being set up already.")
        async with self.lock:
            return await self._give(bridge, network_id, lost)

    async def _give(self, bridge, network_id, lost):
        self._check(bridge)
        if not self.hub.there().no_key(bridge) and not self._begun(bridge):
            raise Problem("This bridge has a key already.")
        if self.hub.there().no_key(bridge) and not self.hub.world.sure_of(bridge):
            raise Problem(UNSURE)
        await self._check_choice(bridge)
        begun, network, old = self._begun(bridge), self._network(bridge, network_id), self.moves(bridge)
        if old and not self.hub.there().no_key(bridge):
            return await self._move(bridge, network, old, lost)
        made = self.hub.store["first"].get(bridge, {}).get("made", ())
        self._note(bridge, network.id, False, old)           # old: the bridge was erased while it was leaving that one
        self.using = {network.id, old}
        try:
            if self.hub.there().no_key(bridge):
                await self._send(bridge, network)
            await self._prove(bridge, network)
            if old in made:
                self._clear(old)
        except (NotTaken, Refused):              # nothing was sent, so the user can choose again. A new key stays the one for this bridge
            if network_id is not None and begun is None:
                self.hub.store["first"].pop(bridge, None)
                self.hub.store.dirty = True
            raise
        finally:
            self.using = None
        return network.id

    async def _check_choice(self, bridge):
        """Which actions are this bridge's comes from its name in Home Assistant or from the user, and that can be wrong. So before a key goes there: whoever answers must
        have none, as this bridge says, or the one of a try before. Otherwise it is another bridge, and a choice is undone. So it is if nobody answers, as for a bridge that is gone."""
        hub, begun = self.hub, self._begun(bridge)
        if bridge in hub.world.nodes or not hub.there().no_key(bridge):
            return
        try:
            wrong = {k.key for k in (await hub.bridge_keys.ask(bridge))[0]} - {begun.key if begun else None} and "That name belongs to another bridge. Choose again."
        except TROUBLE as err:
            if isinstance(err, NotReady) and not isinstance(err, NotTaken):
                raise Problem("No connection to Home Assistant. Nothing changed.") from None
            wrong = "No answer under that name. Choose again."
        if wrong:
            self._choose_again(bridge)
            raise Problem(wrong if bridge not in hub.world.prefix else "No answer. Nothing changed." if wrong.startswith("No") else "Its name belongs to another bridge. Update this bridge's firmware first.")
        self._check(bridge)                      # asking took a while

    def _choose_again(self, bridge):
        """What the user has chosen as this bridge's actions counts no more, so the page asks again."""
        if bridge not in self.hub.world.nodes and self.hub.store["prefixes"].pop(bridge, None):
            self.hub.store.dirty = True
            self.hub.see_again()

    async def _send(self, bridge, network):
        call = Call("esphome", f"{self.hub.there().prefix[bridge]}_{SET_KEY}", {"kvno": FIRST, "key_hex": network.key.hex(), "make_active": True})
        self.permit = bridge, call
        try:
            await self.hub.call(call)
        except (NotTaken, Refused):
            raise
        except TROUBLE:                          # it may have arrived: its sensor tells
            self.hub.rekey._doubt(bridge)
        finally:
            self.permit = None
        if not await self.hub.rekey._until(bridge, lambda ring: ring["keys"], rekey.READ_S):
            self.hub.rekey._doubt(bridge)
            self._choose_again(bridge)           # maybe that was wrong, and another bridge has got it
            raise Problem(SILENT)

    async def _prove(self, bridge, network):
        """The bridge has a key. Is it this one?"""
        try:
            told = await self.hub.bridge_keys.ask(bridge)
        except TROUBLE:
            self._choose_again(bridge)
            raise Problem(SILENT) from None
        if network.key not in {k.key for k in told[0]}:
            self.hub.store["first"].pop(bridge, None)
            self.hub.store.dirty = True
            raise Problem("This bridge has another key by now, and keeps it. See Networks.")
        self._note(bridge, network.id, True)
        self.hub.bridge_keys.know(bridge, told[0])
        LOG.info("a bridge has got its first key")

    # -- another network -----------------------------------------------------------------------------------------------

    async def change(self, bridge, old_id, network_id, lost):
        """The bridge leaves the network it was set up with for another one. old_id: what the page has shown. lost: the lamps that the user gives up.
        Returns {"network": the ID of the new one}, or {"lost": numbers} if the bridge has the key for lamps that nobody here knows. Then nothing was done."""
        if self.lock.locked():
            raise Problem("A bridge is being set up already.")
        async with self.lock:
            if self.moves(bridge) == old_id:     # the answer to Strays when the bridge had the new key already
                try:
                    return {"network": await self._give(bridge, network_id, lost)}
                except Strays as more:
                    return {"lost": more.numbers}
            self._check(bridge)
            old = self._free(bridge)
            if old is None or old.id != old_id or network_id == old_id:
                raise Problem("This has changed. Look again.")
            try:
                told = (await self.hub.bridge_keys.ask(bridge))[0]
            except TROUBLE:
                raise Problem("No answer. Nothing changed.") from None
            if {k.key for k in told} != {old.key}:
                raise Problem("This bridge has another key by now. See Networks.")
            strays = self._strays(bridge, told[0])
            if strays != lost:
                return {"lost": strays}
            if told[0].number == 255:
                raise Problem(rekey.WORDS["number"])
            self._check(bridge)                  # asking took a while
            if (now := self._free(bridge)) is None or now.id != old.id:
                raise Problem("This has changed. Look again.")
            store, network = self.hub.store, self._network(bridge, network_id)
            before, keyed, made = store["first"][bridge], store["keyed"].pop(bridge, None), self.made
            try:
                self._note(bridge, network.id, False, old.id)
                return {"network": await self._move(bridge, network, old.id, lost)}
            except (NotSaved, NotTaken, Refused, Strays) as err:
                if len(self._ring(bridge)["keys"]) == 1:                             # the bridge got nothing
                    store["first"][bridge] = before
                    store["keyed"].update({bridge: keyed} if keyed else {})
                    store.dirty = True
                    if made:
                        self._clear(network.id)
                if isinstance(err, Strays):
                    return {"lost": err.numbers}
                raise

    def _strays(self, bridge, told):
        """The lamps that the bridge has this key for and that are not in its configuration. Either it still has the number of one that is gone, or somebody
        has paired one there without the app."""
        there, store = self.hub.there(), self.hub.store
        known = {n for b in there.network(bridge) for i, l in there.every.items() if l["device_id"] == b and not removal.in_slot(l) for n in there.numbers(i, store)}
        return sorted(told.lamps - known)

    def _look(self, bridge, old, told):
        """Before every step: a lamp can be paired on the old key until the bridge has lost it. Raises Strays if there is one that the user has not given up."""
        if not old or old.key not in told:
            return
        store, entry, lamps = self.hub.store, self.hub.store["first"][bridge], told[old.key].lamps
        if lamps and old.id in entry.get("made", ()):        # so its key stays saved
            entry = store["first"][bridge] = {**entry, "made": [i for i in entry["made"] if i != old.id]}
            store.save()
        strays = self._strays(bridge, told[old.key])
        if not set(strays) <= set(entry.get("lost", ())):
            raise Strays(strays)

    async def _step(self, bridge, action, good, **data):
        """One step. good: what the bridge's sensor says once it has done that, None if it does not tell."""
        call = Call("esphome", f"{self.hub.there().prefix.get(bridge)}_{action}", data)
        self.other = bridge, call
        try:
            await self.hub.call(call)
        except (NotTaken, Refused):
            raise
        except TROUBLE:
            self.hub.rekey._doubt(bridge)
        finally:
            self.other = None
        if good and not await self.hub.rekey._until(bridge, good, rekey.READ_S):
            self.hub.rekey._doubt(bridge)
            raise Problem(SILENT)

    async def _move(self, bridge, network, old_id, lost):
        """Every step can be done again: what the bridge has done already is left out."""
        old, self.using, store = self.hub.networks.get(old_id), {network.id, old_id}, self.hub.store
        if lost:                                 # kept, so that the next try does not ask again
            store["first"][bridge] = {**store["first"][bridge], "lost": sorted({*lost, *store["first"][bridge].get("lost", ())})}
            store.save()
        try:
            told = await self._told(bridge)
            if network.key not in told:
                if not old or set(told) != {old.key}:
                    self.hub.store["first"].pop(bridge, None)
                    self.hub.store.dirty = True
                    raise Problem("This bridge has another key by now, and keeps it. See Networks.")
            self._look(bridge, old, told)
            number = told[network.key].number if network.key in told else max(k.number for k in told.values()) + 1
            if network.key not in told or self._ring(bridge)["active"] != number:
                await self._step(bridge, SET_KEY, lambda ring: ring["active"] == number, kvno=number, key_hex=network.key.hex(), make_active=True)
                told = await self._told(bridge)
                if network.key not in told or told[network.key].number != number:
                    raise Problem(SILENT)
                self._look(bridge, old, told)
            if old and old.key in told:
                first = told[old.key]
                if first.lamps:
                    await self._step(bridge, SET_LIGHTS, None, light_ids=sorted(first.lamps), kvno=number)
                    self._look(bridge, old, await self._told(bridge))
                await self._step(bridge, FORGET, lambda ring: first.number not in ring["keys"], kvno=first.number)
                told = await self._told(bridge)
                if network.key not in told or old.key in told:
                    raise Problem(SILENT)
            made, self.made = store["first"][bridge].get("made", ()), False
            self._note(bridge, network.id, True)
            self.hub.bridge_keys.know(bridge, list(told.values()))
            LOG.info("a bridge has got the key of another network")
        finally:
            self.using = None
        if old_id in made:
            self._clear(old_id)
        return network.id

    def _ring(self, bridge):
        there = self.hub.there()
        return bridge in there.bridges and there.key_ring(bridge) or {"active": None, "keys": []}

    async def _told(self, bridge):
        """{key: what the bridge says about it}"""
        try:
            return {k.key: k for k in (await self.hub.bridge_keys.ask(bridge))[0]}
        except TROUBLE:
            raise Problem(SILENT) from None

    def _clear(self, network_id):
        """Forgets a network that was made here for a bridge, if nobody uses it: no lamp, and no bridge as far as anybody knows."""
        hub, network = self.hub, self.hub.networks.get(network_id)
        if network is None or network.lamps or network.unsure or network.removed or network.change or network.flash or hub.networks.pending \
                or any(network_id in (e["network"], e.get("old")) for e in hub.store["first"].values()) or any(network_id in e["networks"] for e in hub.store["keyed"].values()):
            return
        try:
            hub.networks.delete(network_id)
        except NotSaved:                         # then it stays in the list, and the user can remove it
            return
        hub.forget_network(network)
