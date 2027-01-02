# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Sets up a bridge that has no mesh key yet, for somebody with new lamps who never used BRMesh.

Only when the user asks, and only for a bridge that says itself that it has no key. It gets the key of a saved network, or that of a new one. The key is saved
before it is sent, and so is which network this bridge is to get: whatever is lost on the way, the next try sends the same key. The bridge keeps it itself.

Its sensor only says that there is a key now, not which one: somebody else may have been faster. So the bridge is asked (bridge_keys.py), and a key that it has is
never replaced: the bridge refuses another key under the same number, and this asks nothing else of it. No lamp gets anything by this.
"""
import asyncio
import logging

from . import rekey
from .calls import FIRST, SET_KEY, Call, NotTaken, Refused
from .networks import NotSaved
from .pairing import TROUBLE, Problem

LOG = logging.getLogger("lampui.first_key")
SILENT = "No answer yet. Try again in a moment: the key stays the same."


class FirstKey:
    def __init__(self, hub):
        self.hub = hub
        self.lock = asyncio.Lock()
        self.permit = None       # for the allow-list: the call that is being made
        self.using = None        # the ID of the network whose key is on its way

    # -- what is known -------------------------------------------------------------------------------------------------

    def has(self, bridge):
        """Whether the bridge has got its first key from here. Then it keeps the key itself, and its configuration needs none."""
        return self.hub.store["first"].get(bridge, {"has": False})["has"]

    def _begun(self, bridge):
        """The network of a try that has not ended well yet, or None."""
        entry = self.hub.store["first"].get(bridge)
        network = self.hub.networks.get(entry["network"]) if entry and not entry["has"] else None
        return network if network and network.key else None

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

    # -- what the user does --------------------------------------------------------------------------------------------

    def _check(self, bridge):
        there, keys = self.hub.there(), self.hub.bridge_keys
        if bridge not in there.bridges or there.own_radio(bridge):
            raise Problem("This bridge isn't connected.")
        if there.online(bridge) is not True:
            raise Problem("This bridge is offline.")
        if f"{there.prefix.get(bridge)}_{SET_KEY}" not in there.services or not keys.can(bridge):
            raise Problem("This bridge's actions are not known yet.")
        if there.key_ring(bridge) is None:
            raise Problem("This bridge does not say yet whether it has a key. Try later.")
        keys.check_quiet(bridge)

    def _network(self, bridge, network_id):
        """The network to use. A try that was begun goes on with the same one, and so there is never a second new key for one bridge."""
        networks, begun = self.hub.networks, self._begun(bridge)
        if begun and network_id not in (None, begun.id):       # a page that is not up to date. That key may be on its way still
            raise Problem(f"This bridge is to get the key of {begun.name}. Try again.")
        if begun:
            return begun
        if network_id is None:
            network_id = networks.make(self.hub.bridge_keys.new_name(bridge))
            LOG.info("made a network with a new key")
        network = networks.get(network_id)
        if network is None or not network.key:
            raise Problem("This network is gone, or its key is not saved.")
        return network

    def _note(self, bridge, network_id, has):
        """Saved at once: after a restart of the add-on this has to be known."""
        store, before = self.hub.store, self.hub.store["first"].get(bridge)
        store["first"][bridge] = {"network": network_id, "has": has}
        if not store.save() and not has:
            store["first"].pop(bridge)
            store["first"].update({bridge: before} if before else {})
            raise NotSaved("Could not be saved. The bridge got nothing.")

    async def give(self, bridge, network_id):
        """network_id None: a new one, or the one of a try before. Returns the ID of the network that the bridge has now."""
        if self.lock.locked():
            raise Problem("A bridge is being set up already.")
        async with self.lock:
            self._check(bridge)
            if not self.hub.there().no_key(bridge) and network_id is None and not self._begun(bridge):
                raise Problem("This bridge has a key already.")
            begun, network = self._begun(bridge), self._network(bridge, network_id)
            self._note(bridge, network.id, False)
            self.using = network.id
            try:
                if self.hub.there().no_key(bridge):
                    await self._send(bridge, network)
                await self._prove(bridge, network)
            except (NotTaken, Refused):          # nothing was sent, so the user can choose again. A new key stays the one for this bridge
                if network_id is not None and begun is None:
                    self.hub.store["first"].pop(bridge, None)
                    self.hub.store.dirty = True
                raise
            finally:
                self.using = None
            return network.id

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
            raise Problem(SILENT)

    async def _prove(self, bridge, network):
        """The bridge has a key. Is it this one?"""
        try:
            told = await self.hub.bridge_keys.ask(bridge)
        except TROUBLE:
            raise Problem(SILENT) from None
        if network.key not in {k.key for k in told[0]}:
            self.hub.store["first"].pop(bridge, None)
            self.hub.store.dirty = True
            raise Problem("This bridge has another key by now, and keeps it. See Networks.")
        self._note(bridge, network.id, True)
        self.hub.bridge_keys.know(bridge, told[0])
        LOG.info("a bridge has got its first key")
