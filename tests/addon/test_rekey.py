# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of changing a network's key. The bridges here keep keys as the firmware does (components/fastcon/fastcon_keys.cpp), and each lamp is on
one key. So what counts is checked at the lamps: nobody is lost by mistake. Keys, device IDs and lamps are made up."""
import asyncio
import copy
import json
import logging
import os
import pathlib
import random
import re
import sys
import tempfile
import time
import unittest
import zlib
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "addon"))

from aiohttp.test_utils import TestClient, TestServer, unused_port  # noqa: E402

import test_addon                                                   # noqa: E402
from lampui import bluetooth_lamps, exporting, hub as hubs, importers, networks as store_file, pairing, rekey, server, support      # noqa: E402
from lampui.calls import KEY_ACTIONS, NOBODY, PAIR, Call, NotReady, NotTaken, Refused, check      # noqa: E402
from lampui.networks import Lamp, Networks, NotSaved, Removed, Unsure      # noqa: E402
from lampui.store import Store                                      # noqa: E402

NORTH, SOUTH = test_addon.NORTH, test_addon.SOUTH
KEY, OTHER = "1234abcd", "0badf00d"
IDS = {n: f"2aad000000{n:02d}" for n in range(1, 100)}
OAK, PORCH, GATE = (Lamp(n, name, "rgbw", 43169, IDS[n], (2,), NORTH) for n, name in ((1, "Oak"), (3, "Porch"), (4, "Gate")))


def fixture(south=True, lights=()):
    """The made-up home, where the other bridge can change keys too. Its lights are these: (number, name, bridge)."""
    raw = copy.deepcopy(test_addon.FIXTURE)
    raw["settings"], raw["events"], raw["offering"] = {"numbers": {}, "kinds": {}}, [], []
    raw["entities"] = [e for e in raw["entities"] if not e["entity_id"].startswith("light.")]
    raw["states"] = [s for s in raw["states"] if not s["entity_id"].startswith("light.")]
    for side in ("north", "south") if south else ("north",):
        for what, name, state in (("pairing", "FastCon pairing", "off|"), ("ring", "FastCon key ring", "active=1 keys=1 lights=00000000")):
            entity = f"sensor.{side}_{what}"
            raw["entities"] = [e for e in raw["entities"] if e["entity_id"] != entity]
            raw["states"] = [s for s in raw["states"] if s["entity_id"] != entity]
            raw["entities"].append({"entity_id": entity, "original_name": name, "name": None, "device_id": f"dev-{side}", "area_id": None,
                                    "platform": "esphome", "disabled_by": None})
            raw["states"].append({"entity_id": entity, "state": state, "attributes": {}, "last_changed": "2026-12-01T12:00:00+00:00",
                                  "last_updated": "2026-12-01T12:00:00+00:00", "last_reported": "2026-12-01T12:00:00+00:00"})
    for number, name, bridge in lights:
        entity = f"light.l{number}_{bridge[4:]}"
        raw["entities"].append({"entity_id": entity, "original_name": name, "name": None, "device_id": bridge, "area_id": None, "platform": "esphome", "disabled_by": None})
        raw["states"].append({"entity_id": entity, "state": "on", "attributes": {"supported_color_modes": ["rgb", "white"]}, "last_changed": "2026-12-01T12:00:00+00:00",
                              "last_updated": "2026-12-01T12:00:00+00:00", "last_reported": "2026-12-01T12:00:00+00:00"})
        raw["settings"]["numbers"][entity] = number
    return raw


class Ring:
    """A bridge's keys, as in the firmware."""
    def __init__(self, keys=None):
        self.keys, self.active, self.lights, self.known = dict(keys or {1: KEY}), 1, {}, set()

    def of(self, number):
        return self.lights.get(number, min(self.keys))

    def text(self):
        return f"active={self.active} keys={','.join(map(str, sorted(self.keys)))} lights={zlib.crc32(repr(sorted(self.lights.items())).encode()) if self.lights else 0:08x}"

    def do(self, action, d):
        number = d["kvno"]
        if action == "set_key":
            if number in self.keys and self.keys[number] != d["key_hex"] or any(k == d["key_hex"] and n != number for n, k in self.keys.items()) \
                    or number not in self.keys and (len(self.keys) >= 4 or number < min(self.keys)):
                return
            self.keys[number] = d["key_hex"]
            self.active = number if d["make_active"] else self.active
        elif number not in self.keys:
            return
        elif action == "use_key":
            self.active = number
        elif action == "set_light_kvno":
            self.lights.update(dict.fromkeys(d["light_ids"], number))
        elif action == "forget_key" and number != self.active and number not in self.lights.values() \
                and not (number == min(self.keys) and any(n not in self.lights for n in self.known)):
            del self.keys[number]


class Home(hubs.FixtureHub):
    """Bridges with real key rings, and lamps that are on one key. offered: the lamps that were reset."""
    PAIR_STEP_S = 0.01

    def __init__(self, networks, raw=None):
        super().__init__(Store(), raw or fixture(), "garden", networks)
        self.rings = {b: Ring() for b in (NORTH, SOUTH) if self.world.has_key_ring(b)}
        self.lamps = {n: KEY for n in range(1, 100)}     # number -> its key, None: reset
        self.quiet = set()                               # numbers of lamps that work but are too far away to be heard
        self.away, self.deaf, self.offered = set(), set(), {}       # deaf: takes calls and does nothing
        self.late = set()                                # bridges whose sensor says nothing new
        self.lag, self.due = lambda: 0, {}               # seconds until a sensor shows what has happened; bridge -> when it shows the last thing
        self.trouble = lambda call: None                 # "before" or "after": this call times out, and the bridge did not get it, or did
        self.stalled, self.waiting = {}, {}              # bridge -> when its connection works again; the calls that wait for that, and come then
        self.hears = {}                                  # bridge -> the key number that it reports whatever the lamp has
        self.heard, self.says_key = {}, True             # (bridge, number) -> (when, key number); whether the firmware tells that number
        self.pairing.poll = self.rekey.poll = 0.002
        self.mode = "normal"

    async def _send(self, call):
        bridge = next((b for b, p in self.world.prefix.items() if call.service.startswith(p)), None)
        if bridge in self.away or "ha" in self.away:
            raise NotReady
        if bridge in self.stalled:                       # Home Assistant does not notice yet: it says yes
            return self.waiting[bridge].append(call)
        trouble = self.trouble(call)
        if trouble != "before":
            await super()._send(call)
        if trouble:
            raise asyncio.TimeoutError

    def stall(self, bridge, seconds, notices=None, arrive=1.0):
        """The connection is dead for a while and nobody says so. What was sent meanwhile arrives after that, one call after the other, and only then
        the sensor speaks. notices: after this time Home Assistant gives it up and the bridge is offline. Then this part of the calls still arrives."""
        loop = asyncio.get_running_loop()
        self.stalled[bridge], self.waiting[bridge] = loop.time() + seconds, []

        async def end():
            calls = self.waiting.pop(bridge)
            del self.stalled[bridge]
            for call in calls[:round(len(calls) * arrive)] if gone else calls:
                await hubs.FixtureHub._send(self, call)
            if gone:
                self.offline(bridge, False)
        gone = notices is not None and notices < seconds
        if gone:
            loop.call_later(notices, self.offline, bridge)
        loop.call_later(seconds, lambda: self._later(end()))

    def reset(self, number, kind=43169):
        self.lamps[number], self.offered[IDS[number]] = None, (number, kind)

    def tell_ring(self, bridge):
        if bridge in self.late:
            return
        text = self.rings[bridge].text()

        def show():
            if self.world:
                self._set(self.world.sensors[bridge]["FastCon key ring"], text)
        now, lag = time.monotonic(), self.lag()
        self.due[bridge] = max(self.due.get(bridge, 0), now + lag)       # late, but one after the other
        if self.due[bridge] > now:
            loop = asyncio.get_running_loop()
            loop.call_at(loop.time() + self.due[bridge] - now, show)
        else:
            show()

    def offline(self, bridge, off=True):
        (self.away.add if off else self.away.discard)(bridge)
        for sensor in (*self.world.sensors[bridge].values(), *self.world.lights_of.get(bridge, ())):
            if sensor in self.world.states:
                self.world.states[sensor]["state"] = "unavailable" if off else "on"
        if not off:
            self._set(self.world.sensors[bridge]["FastCon pairing"], "off|")
            self.tell_ring(bridge)

    def _key(self, call):
        bridge = next(b for b, p in self.world.prefix.items() if call.service.startswith(p))
        action, ring = call.service.partition("_fastcon_")[2], self.rings.get(bridge)
        if ring is None or bridge in self.deaf:
            return
        if action == "verify_key":                       # somebody else asks the lamp just then: a bridge hears it with any key that it has
            for n in call.data["light_ids"]:
                number = self.hears.get(bridge) or next((k for k, key in ring.keys.items() if key == self.lamps[n]), None)
                if number and n not in self.quiet:
                    self.heard[bridge, n] = hubs.now_ms() + 1, number
        elif action == "link_stats":
            for n in call.data["light_ids"]:
                at, number = self.heard.get((bridge, n), (None, ""))
                self.on_event("esphome.fastcon_link_stats", {"device_id": bridge, "light_id": str(n), "last_heard_ms": "0" if at else "-1",
                                                             **({"key": str(number)} if self.says_key else {})}, at or hubs.now_ms())
        elif action in ("set_key", "use_key", "set_light_kvno", "forget_key"):
            ring.do(action, call.data)
            self.tell_ring(bridge)

    def _pair(self, call):
        bridge = next(b for b, p in self.world.prefix.items() if call.service.startswith(p))
        sensor, ring = self.world.sensors[bridge]["FastCon pairing"], self.rings.get(bridge) or Ring()
        if not call.service.endswith(PAIR):
            return super()._pair(call)
        d = call.data
        if not d["force"] and ring.of(d["light_id"]) != ring.active and (d["light_id"] in ring.known or d["light_id"] in ring.lights):
            return self._set(sensor, "off|")                         # refused
        self.pairs += 1
        entries = ""
        for device, (number, kind) in list(self.offered.items()):
            if d["device_id"] != device:
                entries += f"0,{device},{kind},seen;"
            elif self.mode != "quiet":
                state = "wait" if number in self.quiet or self.mode == "wait" else "ok"
                if self.mode != "wait":                              # it takes the key
                    self.lamps[number] = ring.keys[ring.active]
                    del self.offered[device]
                if state == "ok":
                    ring.lights[d["light_id"]] = ring.active
                    self.tell_ring(bridge)
                entries += f"{d['light_id']},{device},{kind},{state};"
        self._set(sensor, f"on|{entries}heard=9/3/1/0/0/0/0/0/0/0;")

    def called(self, action, bridge=None):
        return [c.data for c in self.sent if c.service.endswith("_" + action) and (bridge is None or c.service.startswith(self.world.prefix[bridge]))]


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for module, name, value in ((pairing, "START_S", 0.1), (pairing, "SPARE_S", 0.1 - pairing.JOIN_S), (pairing, "GONE_S", 0.1), (rekey, "READ_S", 0.05),
                                    (rekey, "SETTLE_S", 0.01), (rekey, "LATE_S", 0.69), (rekey, "QUIET_S", 0), (rekey, "LISTEN_S", 1)):
            patch = mock.patch.object(module, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        # So that a test does not wait for real: the bridge is still told what the allow-list wants.
        real = rekey.asyncio.sleep
        fast = mock.patch.object(rekey.asyncio, "sleep", lambda s: real(min(s, 0.01)))
        fast.start()
        self.addCleanup(fast.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "networks.json"

    def home(self, lamps=(OAK, PORCH, GATE), raw=None, **more):
        self.path.unlink(missing_ok=True)
        networks = Networks(self.path)
        self.id = networks.add("Garden", bytes.fromhex(KEY), lamps, {2: "Path"}, **more)
        self.hub = Home(networks, raw)
        self.addAsyncCleanup(self.stop)
        return self.hub

    async def stop(self):
        await self.hub.stop()

    async def restart(self):
        """The add-on starts again from its file. The bridges go on as they are."""
        old = self.hub
        for task in list(old.tasks):
            task.cancel()
        await asyncio.gather(*old.tasks, return_exceptions=True)
        self.hub = Home(Networks(self.path), None)
        self.hub.rekey.born = rekey.time.monotonic()
        for name in ("rings", "lamps", "quiet", "offered", "mode", "says_key"):
            setattr(self.hub, name, getattr(old, name))
        for b in self.hub.rings:
            self.hub.tell_ring(b)
            self.hub.world.states[self.hub.world.sensors[b]["FastCon pairing"]]["state"] = old.world.states[old.world.sensors[b]["FastCon pairing"]]["state"]
        self.hub.pairing.resume()
        return self.hub

    @property
    def network(self):
        return self.hub.networks.get(self.id)

    @property
    def change(self):
        return self.network.change

    @property
    def new(self):
        return self.change.key.hex()

    @property
    def page(self):
        return self.hub.view()["networks"][0]["change"]

    def copy(self, network=None):
        """The user has the file with both keys."""
        self.hub.networks.exported([network or self.id])
        self.hub.networks.filed(network or self.id)

    async def begin(self, bridges=(NORTH, SOUTH), **how):
        hub = self.home(**how)
        hub.networks.new_key(self.id)
        self.copy()
        await hub.rekey.give(self.id, bridges)
        return hub

    async def search(self, number, bridge=NORTH):
        session = self.hub.pairing.move(bridge, self.id, number)
        await test_addon.until(lambda: session.lamps or session.state not in pairing.ACTIVE)
        return session

    async def end(self):
        session = self.hub.pairing.session
        await test_addon.until(lambda: session.state not in pairing.ACTIVE)
        await asyncio.sleep(0.02)
        await test_addon.until(lambda: not self.hub.rekey.lock.locked())
        return session

    async def move(self, number, bridge=NORTH):
        self.hub.reset(number)
        session = await self.search(number, bridge)
        self.hub.pairing.join(session.id, session.lamps[IDS[number]][0], number, "x", False)
        await self.end()
        state = session.state
        await self.hub.pairing.stop(session.id, state)
        return state


class NotAdded(Case):
    """A bridge that Home Assistant has and the user has not added (start_over.py) gets no new key, and nobody may miss that."""
    async def test_it_is_told(self):
        step = store_file.replace(PORCH, bridge=SOUTH)
        for lamps, sure in (((OAK, step), True), ((OAK, GATE), False)):
            hub = self.home(lamps)
            hub.start_over.remove(SOUTH)
            hub.networks.new_key(self.id)
            self.copy()
            self.assertEqual(self.page["apart"], [{"name": "BLE Bridge South", "sure": sure}])
            self.assertEqual(self.page["missing"], [{"id": NORTH, "name": hub.bridge_name(NORTH)}])      # also for a lamp of South alone: North is its partner
            with self.assertRaisesRegex(pairing.Problem, "not added"):
                await hub.rekey.give(self.id, [NORTH, SOUTH])
            hub.networks.set_change(self.id, bridges={})
            await hub.rekey.give(self.id, [NORTH])
            with self.assertRaisesRegex(pairing.Problem, "Add the bridge it is linked to"):       # says what helps
                await self.move(1)
            hub.networks.set_change(self.id, lamps={l.number: "said" for l in lamps})
            self.assertEqual(self.page["apart"], [{"name": "BLE Bridge South", "sure": sure}])
            self.assertEqual(await hub.rekey.finish(self.id, []), {})
            self.assertEqual(self.network.flash, {NORTH: 2, **({SOUTH: None} if sure else {})})     # its configuration has the old key
            await hub.stop()

    async def test_a_bridge_that_is_busy(self):
        """That it scans for somebody else comes first: the key change waits for that."""
        hub = self.home()
        hub.start_over.remove(SOUTH)
        self.assertEqual(hub.pairing.bridge_problem(NORTH), "apart")
        hub._set(hub.world.sensors[NORTH]["FastCon pairing"], "on|heard=0/0/0/0/0/0/0/0/0/0;")
        self.assertEqual(hub.pairing.bridge_problem(NORTH), "busy")
        with self.assertRaisesRegex(pairing.Problem, "busy|searching"):
            hub.rekey._check_bridge(NORTH)

    async def test_only_its_partner_reaches_the_lamp(self):
        """A removed bridge is known, so its lamp is not taken for one that nobody knows the bridge of."""
        hub = self.home((store_file.replace(PORCH, bridge=SOUTH),))
        other = hub.networks.add("Shed", bytes.fromhex(OTHER), [store_file.replace(OAK, bridge=SOUTH)])
        hub.start_over.remove(SOUTH)
        self.assertEqual(hub.rekey.reach(self.network), {NORTH})
        self.assertEqual(hub.rekey._paired(self.network, NORTH), {1})
        self.assertEqual(hub.rekey._paired(hub.networks.get(other), NORTH), {3})
        for sensors in hub.world.sensors.values():                                                # now without the link
            sensors.pop("Bridge link", None)
        hub.world.linked.clear()
        hub.world.lamps["light.x"] = {"entity_id": "light.x", "device_id": NORTH, "unique_id": "x"}
        hub.store["numbers"]["light.x"] = 3
        self.assertEqual(hub.rekey.reach(self.network), set())

    async def test_added_while_the_key_is_changed(self):
        hub = self.home((OAK,))
        hub.start_over.remove(SOUTH)
        hub.networks.new_key(self.id)
        self.copy()
        await hub.rekey.give(self.id, [NORTH])
        hub.start_over.add([SOUTH])
        self.assertEqual((self.page["apart"], [b["name"] for b in self.page["missing"]]), ([], ["BLE Bridge South"]))
        for bridge in (SOUTH, NORTH):
            with self.assertRaisesRegex(NotSaved, "The key of Garden is being changed"):
                hub.start_over.remove(bridge)
        await hub.rekey.give(self.id, [SOUTH])
        self.assertEqual([b["status"] for b in self.page["bridges"]], ["ready", "ready"])

    async def test_not_this_computers_bluetooth(self):
        """It has no key of its own: it takes that of the saved network."""
        raw = fixture()
        raw["devices"].append({"id": "dev-own", "name": "Own lights"})
        raw["entities"].append({"entity_id": "light.own", "platform": "mqtt", "device_id": "dev-own", "unique_id": "linkable_hub_bluetooth_a1b2c3d4_30", "original_name": "Shed"})
        hub = self.home(raw=raw)
        hub.start_over.remove("dev-own")
        hub.networks.new_key(self.id)
        self.assertEqual((set(hub.world.found), self.page["apart"]), ({"dev-own"}, []))


class Whole(Case):
    async def test_from_the_first_to_the_last_step(self):
        """With a restart after every step."""
        hub = self.home()
        groups = self.network.groups
        hub.networks.new_key(self.id)
        hub = await self.restart()
        new = self.new
        self.assertNotIn(new, (KEY, "00000000"))
        self.assertEqual(hub.sent, [])                                       # nobody has got it before there is a copy
        with self.assertRaisesRegex(pairing.Problem, "Save the file"):
            await hub.rekey.give(self.id, [NORTH])
        self.copy()
        hub = await self.restart()
        await hub.rekey.give(self.id, [NORTH, SOUTH])
        hub = await self.restart()
        self.assertEqual({b: (r.keys, r.active) for b, r in hub.rings.items()}, dict.fromkeys((NORTH, SOUTH), ({1: KEY, 2: new}, 2)))
        self.assertEqual(self.page["lamps"], {1: "waiting", 3: "waiting", 4: "waiting"})
        for at, lamp in enumerate((OAK, PORCH, GATE)):
            self.assertEqual(await self.move(lamp.number), "done")
            hub = await self.restart()
            self.assertEqual(self.network.lamp(lamp.number), store_file.replace(lamp, groups=()))      # same number, name and bridge
            self.assertEqual(hub.networks.get(self.id).key.hex(), KEY)
            for n in (1, 3, 4):                                              # every lamp can be reached all the time, through both bridges
                for ring in hub.rings.values():
                    self.assertEqual(ring.keys[ring.of(n)], hub.lamps[n], (n, at))
                self.assertEqual(self.network.key_of(n).hex(), hub.lamps[n])
            self.assertEqual([b["status"] for b in self.page["bridges"]], ["ready", "ready"])
        self.assertEqual((self.page["lamps"], self.page["left"]), ({1: "arrived", 3: "arrived", 4: "arrived"}, []))
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        hub = await self.restart()
        self.assertEqual((self.change, self.network.key.hex(), self.network.groups, self.network.flash), (None, new, groups, {NORTH: 2, SOUTH: 2}))
        for ring in hub.rings.values():
            self.assertEqual((ring.keys, ring.active), ({2: new}, 2))
        self.assertEqual({hub.lamps[n] for n in (1, 3, 4)}, {new})
        self.assertNotIn(KEY, self.path.read_text())

    async def test_force_only_for_the_confirmed_lamp(self):
        hub = await self.begin()
        await self.move(1)
        pairs = hub.called(PAIR)
        self.assertEqual([(p["device_id"], p["force"]) for p in pairs], [(NOBODY, False), (IDS[1], True)])
        self.assertEqual(pairs[1]["light_id"], 1)
        self.assertNotIn(pairs[0]["light_id"], (1, 3, 4))                    # the search uses a number that nobody has

    async def test_the_search_tries_other_numbers(self):
        """A bridge can know numbers that the add-on does not."""
        hub = await self.begin()
        hub.rings[NORTH].known = {255, 254}
        self.assertEqual(await self.move(1), "done")
        self.assertEqual([p["light_id"] for p in hub.called(PAIR)], [255, 254, 253, 1])

    async def test_unusual_order(self):
        hub = self.home()
        for job in (lambda: hub.rekey.give(self.id, [NORTH]), lambda: hub.rekey.finish(self.id, [1, 3, 4]), lambda: hub.rekey.turn(self.id, True),
                    lambda: hub.rekey.check(self.id, 1), lambda: hub.rekey.update(self.id, NORTH), lambda: hub.rekey.said(self.id, 1, True)):
            with self.assertRaises(pairing.Problem):                         # nothing was begun
                await job()
        with self.assertRaises(pairing.Problem):
            hub.pairing.move(NORTH, self.id, 1)
        hub.networks.new_key(self.id)
        with self.assertRaises(NotSaved):
            hub.networks.new_key(self.id)
        self.copy()
        for job in (lambda: hub.rekey.finish(self.id, [1, 3, 4]), lambda: hub.rekey.check(self.id, 1), lambda: hub.rekey.update(self.id, NORTH)):
            with self.assertRaises(pairing.Problem):                         # no bridge has it
                await job()
        with self.assertRaises(pairing.Problem):
            hub.pairing.move(NORTH, self.id, 1)
        self.assertEqual(hub.sent, [])
        await hub.rekey.give(self.id, [NORTH])
        with self.assertRaisesRegex(pairing.Problem, "already"):
            await hub.rekey.give(self.id, [NORTH])
        with self.assertRaisesRegex(pairing.Problem, "have changed"):        # not all of them were named
            await hub.rekey.finish(self.id, [1, 3])
        with self.assertRaises(pairing.Problem):
            await hub.rekey.said(self.id, 1, True)                           # it was not told to blink
        with self.assertRaises(pairing.Problem):
            hub.pairing.move(NORTH, self.id, 77)
        await self.move(1)
        with self.assertRaisesRegex(pairing.Problem, "has moved already"):
            hub.pairing.move(NORTH, self.id, 1)
        self.assertEqual(hub.lamps[3], KEY)
        self.assertIn(1, hub.rings[NORTH].keys)

    async def test_again_and_again(self):
        """Also with a bridge that knows a lamp of which the add-on knows nothing."""
        hub = await self.begin(lamps=[OAK, PORCH])
        hub.rings[NORTH].known = {66}
        for turn in range(5):
            if turn:
                for b in list(self.network.flash):
                    hub.networks.flashed(self.id, b)
                hub.networks.new_key(self.id)
                self.copy()
                await hub.rekey.give(self.id, [NORTH, SOUTH])
            back = turn == 2
            await self.move(1)
            if back:
                await hub.rekey.turn(self.id, True)
                await self.move(1)
            else:
                self.assertEqual(await self.move(3), "done", turn)
            self.assertEqual(await hub.rekey.finish(self.id, []), {}, turn)
            key = self.network.key.hex()
            self.assertEqual((hub.lamps[1], hub.lamps[3]), (key, key))
            self.assertEqual([list(r.keys.values()) for r in hub.rings.values()], [[key]] * 2)

    async def test_lamps_that_left_a_lamp_slot(self):
        """removal.py remembers which key they are on. One that did not move is on a key that nobody has any more."""
        for back in (False, True):
            hub = await self.begin(lamps=[OAK, PORCH])
            old = min(hub.rings[NORTH].keys)
            held = lambda of: {"of": of, "name": "Pond", "bridge": "North", "uid": None, "slot": {"type": "rgb", "key": old, "name": "Pond", "at": 5}}
            hub.store["removed"].update({k: held(k) for k in (f"slot:{NORTH}/1", f"slot:{NORTH}/30")})
            await self.move(1)
            if back:
                await hub.rekey.turn(self.id, True)
                await self.move(1)
            else:
                await self.move(3)
            self.assertEqual({e["slot"]["key"] for e in hub.store["removed"].values()}, {old})      # not before the end
            self.assertEqual(await hub.rekey.finish(self.id, []), {})
            now = lambda: [hub.store["removed"][f"slot:{NORTH}/{n}"]["slot"]["key"] for n in (1, 30)]
            new = hub.rings[NORTH].active
            self.assertEqual(now(), [old, old] if back else [new, None])
            if not back:                                                     # flashed with the new key: it keeps its number, or has the one of the configuration
                self.assertNotEqual(new, old)
                for keys, want in (((old, new), new), ((old, 9), new), ((new,), new), ((old,), old)):
                    with mock.patch.object(hub.world, "key_ring", return_value={"active": keys[0], "keys": list(keys), "lights": None}):
                        hub.removal.flashed(SOUTH, new)
                        self.assertEqual(now(), [new, None])
                        hub.removal.flashed(NORTH, new)
                    self.assertEqual(now(), [want, None], keys)
            await hub.stop()

    async def test_lamps_of_a_bridge_that_took_no_part(self):
        """It reaches lamps of the network, and nobody knows which keys it has."""
        hub = await self.begin(lamps=[OAK, PORCH])
        held = {"of": "slot:dev-far/40", "name": "Pond", "bridge": "Far", "uid": None, "slot": {"type": "rgb", "key": 1, "name": "Pond", "at": 5}}
        hub.store["removed"]["slot:dev-far/40"] = held
        await self.move(1)
        await self.move(3)
        real = hub.rekey.reach
        with mock.patch.object(hub.rekey, "reach", lambda network: {*real(network), "dev-far"}):
            self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertIsNone(hub.store["removed"]["slot:dev-far/40"]["slot"]["key"])

    async def test_a_network_without_a_key(self):
        hub = self.home()
        shed = hub.networks.add("Shed")
        with self.assertRaisesRegex(NotSaved, "is not saved"):
            hub.networks.new_key(shed)


class Halfway(Case):
    async def test_reset_but_not_paired(self):
        hub = await self.begin()
        hub.reset(1)
        session = await self.search(1)
        hub.mode = "quiet"
        hub.pairing.join(session.id, session.lamps[IDS[1]][0], 1, "x", False)
        await self.end()
        self.assertEqual((session.state, self.page["lamps"][1]), ("failed", "tried"))
        hub = await self.restart()
        self.assertEqual(self.page["lamps"][1], "tried")
        hub.mode = "normal"
        self.assertEqual(await self.move(1), "done")
        self.assertEqual(self.page["lamps"][1], "arrived")

    async def test_the_add_on_stops_in_the_middle(self):
        hub = await self.begin()
        hub.reset(1)
        session = await self.search(1)
        with mock.patch.object(pairing, "SPARE_S", 60):
            hub.mode = "wait"
            hub.pairing.join(session.id, session.lamps[IDS[1]][0], 1, "x", False)
            await test_addon.until(lambda: session.said >= {"wait"})
            self.assertTrue(json.loads(self.path.read_text())["pending"]["move"])
        hub = await self.restart()
        await self.end()
        self.assertEqual((hub.pairing.session.state, hub.pairing.session.move), ("unknown", True))
        self.assertEqual((self.page["lamps"][1], self.network.unsure, len(self.network.lamps)), ("unclear", {}, 3))
        await hub.pairing.stop(hub.pairing.session.id, "unknown")
        hub.mode = "normal"
        self.assertEqual(await self.move(1), "done")

    async def test_it_joined_while_the_add_on_was_away(self):
        hub = await self.begin()
        hub.reset(1)
        session = await self.search(1)
        hub.mode = "wait"
        hub.pairing.join(session.id, session.lamps[IDS[1]][0], 1, "x", False)
        await test_addon.until(lambda: session.said >= {"wait"})
        for task in hub.tasks:
            task.cancel()
        hub.lamps[1], hub.rings[NORTH].lights[1] = self.new, 2
        hub._set(hub.world.sensors[NORTH]["FastCon pairing"], f"on|1,{IDS[1]},43169,ok;")
        hub = await self.restart()
        await self.end()
        self.assertEqual((hub.pairing.session.state, self.page["lamps"][1]), ("done", "arrived"))
        self.assertEqual([r.of(1) for r in hub.rings.values()], [2, 2])      # the other bridge was told after the restart

    async def test_the_add_on_stops_before_it_told_the_other_bridge(self):
        hub = await self.begin()
        with mock.patch.object(hub.rekey, "after_move", lambda network: asyncio.sleep(0)):
            await self.move(1)
        hub = await self.restart()
        self.assertEqual([b["status"] for b in self.page["bridges"]], ["behind", "behind"])
        self.assertIn((SOUTH, 1), hub.rekey.unable())
        with self.assertRaisesRegex(pairing.Problem, "Update it first"):
            hub.pairing.move(NORTH, self.id, 3)
        for bridge in (NORTH, SOUTH):
            await hub.rekey.update(self.id, bridge)
        self.assertEqual(([b["status"] for b in self.page["bridges"]], [r.of(1) for r in hub.rings.values()]), (["ready", "ready"], [2, 2]))

    async def test_a_lamp_that_is_never_heard(self):
        """It works, but it is too far away. The user sees it blink."""
        hub = await self.begin()
        hub.quiet.add(3)
        self.assertEqual(await self.move(3), "unknown")
        self.assertEqual(self.page["lamps"][3], "unclear")
        self.assertEqual(await hub.rekey.check(self.id, 3), "North bridge")
        self.assertEqual([d["light_ids"] for d in hub.called("lamp_identify")], [[3]])
        self.assertEqual(hub.rings[NORTH].of(3), 2)                          # it blinks with the new key only
        hub = await self.restart()
        with self.assertRaisesRegex(pairing.Problem, "Check the lamp again"):        # who knows what the user saw since
            await hub.rekey.said(self.id, 3, True)
        self.assertEqual(self.page["lamps"][3], "unclear")
        await hub.rekey.check(self.id, 3)
        with mock.patch.object(rekey, "SAID_S", 0), self.assertRaisesRegex(pairing.Problem, "Too long ago"):
            await hub.rekey.said(self.id, 3, True)
        await hub.rekey.check(self.id, 3)
        await hub.rekey.said(self.id, 3, True)
        self.assertEqual(self.page["lamps"][3], "said")
        with self.assertRaises(pairing.Problem):
            await hub.rekey.said(self.id, 3, True)
        self.assertEqual([r.of(3) for r in hub.rings.values()], [2, 2])
        hub.quiet.clear()                                                    # and later it is heard
        self.assertEqual(await hub.rekey.check(self.id, 3), "heard")
        self.assertEqual(self.page["lamps"][3], "arrived")

    async def test_it_did_not_blink(self):
        hub = await self.begin()
        hub.quiet.add(1)
        self.assertEqual(await hub.rekey.check(self.id, 1), "North bridge")  # it is still on the old key
        self.assertEqual({b["status"] for b in self.page["bridges"]}, {"behind"})
        self.assertEqual(await hub.rekey.said(self.id, 1, False), "BLE Bridge South")        # one after the other makes it blink
        self.assertEqual([len(hub.called("lamp_identify", b)) for b in (NORTH, SOUTH)], [1, 1])
        self.assertIsNone(await hub.rekey.said(self.id, 1, False))
        self.assertEqual((self.page["lamps"][1], [r.keys[r.of(1)] for r in hub.rings.values()]), ("waiting", [KEY, KEY]))
        self.assertEqual({b["status"] for b in self.page["bridges"]}, {"ready"})
        hub.quiet.add(3)
        hub.mode = "wait"                                                    # offered, not taken
        self.assertEqual(await self.move(3), "unknown")
        await hub.rekey.check(self.id, 3)
        self.assertTrue(await hub.rekey.said(self.id, 3, False))
        self.assertFalse(await hub.rekey.said(self.id, 3, False))
        self.assertEqual(self.page["lamps"][3], "tried")

    async def test_an_older_answer_does_not_count(self):
        hub = await self.begin()
        hub.store["stats"][f"{NORTH}/1"] = {"rssi": None, "heardAt": hubs.now_ms() - 1, "queries": 1, "answered": 1, "rate": 100, "at": 1, "key": 2}
        hub.heard = {(NORTH, 1): (hubs.now_ms() - 5, 2)}
        hub.quiet.add(1)
        self.assertEqual(await hub.rekey.check(self.id, 1), "North bridge")

    async def test_an_answer_with_the_old_key(self):
        """A bridge hears a lamp with every key it has. So that a lamp answered says nothing about its key."""
        hub = await self.begin()
        for n in (1, 3, 4):
            self.assertEqual(await hub.rekey.check(self.id, n), "other")
        self.assertGreater(hub.store["stats"][f"{NORTH}/1"]["heardAt"], 0)
        self.assertEqual((self.change.lamps, hub.called("lamp_identify")), ({}, []))
        self.assertEqual({b["status"] for b in self.page["bridges"]}, {"ready"})
        for text in ("", "0", "7", "2.5", "x", None):                         # not known, or a number that is no key of ours
            hub.store["stats"].clear()
            real = hub.on_event
            with mock.patch.object(hub, "on_event", lambda kind, data, at: real(kind, {**data, "key": text}, at)):
                self.assertEqual(await hub.rekey.check(self.id, 1), "North bridge", text)

    async def test_somebody_changes_the_key_for_new_lamps_during_a_pairing(self):
        hub = await self.begin()
        hub.reset(1)
        session = await self.search(1)
        real = hub._pair

        def pair(call):
            hub.rings[NORTH].active = 1
            hub.tell_ring(NORTH)
            real(call)
        hub._pair = pair
        hub.pairing.join(session.id, session.lamps[IDS[1]][0], 1, "x", False)
        await self.end()
        self.assertEqual((hub.lamps[1], session.state, self.change.lamps), (KEY, "unknown", {1: "unclear"}))

    async def test_two_bridges_that_heard_different_keys(self):
        """One of them is wrong, and nobody knows which. So the user has to look."""
        for north, south in ((1, 2), (2, 1)):
            hub = await self.begin()
            hub.hears = {NORTH: north, SOUTH: south}
            self.assertEqual(await hub.rekey.check(self.id, 1), "North bridge")
            self.assertEqual(self.change.lamps, {})
            await hub.stop()

    async def test_firmware_that_does_not_tell_the_key(self):
        """Then only the user can see it."""
        hub = await self.begin()
        hub.says_key = False
        self.assertEqual(await self.move(3), "done")                         # the pairing itself is sure
        for n in (1, 3):
            hub.lamps[n] = self.new
        self.assertEqual(await hub.rekey.check(self.id, 1), "North bridge")
        self.assertEqual(self.page["lamps"][1], "waiting")
        await hub.rekey.said(self.id, 1, True)
        self.assertEqual(self.page["lamps"][1], "said")

    async def test_no_question_if_no_bridge_can_make_it_blink(self):
        raw = fixture()
        for side in ("north", "south"):
            del raw["esphome_services"][f"ble_bridge_{side}_fastcon_lamp_identify"]
        hub = await self.begin(raw=raw)
        hub.quiet.add(1)
        with self.assertRaisesRegex(pairing.Problem, "or can make it blink"):
            await hub.rekey.check(self.id, 1)
        with self.assertRaises(pairing.Problem):
            await hub.rekey.said(self.id, 1, True)
        self.assertEqual({b["status"] for b in self.page["bridges"]}, {"ready"})

    async def test_another_lamp_answers(self):
        """Its number and name stay with the lamp they belong to."""
        hub = await self.begin(lamps=[OAK, PORCH, Lamp(5, "Shed")], removed={9: Removed(Lamp(9, "Old", device_id=IDS[9]), 1)})
        for search, found, text in ((1, 3, "This is Porch, not Oak"), (1, 50, "This is not Oak"), (5, 1, "This is Oak, not Shed"), (5, 9, "This is Old, not Shed")):
            hub.offered.clear()
            hub.offered[IDS[found]] = (found, 43169)
            session = await self.search(search)
            with self.assertRaisesRegex(pairing.Problem, text):
                hub.pairing.join(session.id, session.lamps[IDS[found]][0], search, "x", True)
            with self.assertRaisesRegex(pairing.Problem, "keeps its number"):
                hub.pairing.join(session.id, session.lamps[IDS[found]][0], 60, "x", True)
            await hub.pairing.stop(session.id, session.state)
            await self.end()
            await hub.pairing.stop(session.id, session.state)
        self.assertEqual(len(hub.called(PAIR)), 4)                           # only the searches
        self.assertEqual(set(self.page["lamps"].values()), {"waiting"})
        # A lamp whose device ID nobody knew gets one.
        hub.offered = {IDS[5]: (5, 43169)}
        self.assertEqual(await self.move(5), "done")
        self.assertEqual((self.network.lamp(5).device_id, self.network.lamp(5).name), (IDS[5], "Shed"))


class Bridges(Case):
    async def test_one_is_offline_in_the_middle(self):
        hub = await self.begin()
        hub.offline(SOUTH)
        self.assertEqual(await self.move(1), "done")
        self.assertEqual([b["status"] for b in self.page["bridges"]], ["ready", "offline"])
        self.assertIn((SOUTH, 1), hub.rekey.unable())
        with self.assertRaisesRegex(pairing.Problem, "offline"):
            await hub.rekey.update(self.id, SOUTH)
        hub.offline(SOUTH, False)
        self.assertEqual([b["status"] for b in self.page["bridges"]], ["ready", "behind"])
        self.assertEqual(hub.rings[SOUTH].of(1), 1)
        await hub.rekey.update(self.id, SOUTH)
        self.assertEqual((hub.rings[SOUTH].of(1), self.page["bridges"][1]["status"], hub.rekey.unable()), (2, "ready", set()))

    async def test_offline_at_the_end(self):
        hub = await self.begin()
        for n in (1, 3, 4):
            await self.move(n)
        hub.offline(SOUTH)
        left = await hub.rekey.finish(self.id, [])
        self.assertEqual(list(left), [SOUTH])
        self.assertIn("offline", left[SOUTH])
        self.assertEqual((sorted(hub.rings[NORTH].keys), sorted(hub.rings[SOUTH].keys)), ([2], [1, 2]))
        hub = await self.restart()
        self.assertEqual((self.network.key.hex(), self.page["ending"], [b["status"] for b in self.page["bridges"]]), (KEY, True, ["done", "ready"]))
        for job in (lambda: hub.rekey.turn(self.id, True), lambda: hub.rekey.check(self.id, 1)):
            with self.assertRaisesRegex(pairing.Problem, "forgetting"):
                await job()
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual((sorted(hub.rings[SOUTH].keys), self.change), ([2], None))

    async def test_a_bridge_that_never_comes_back(self):
        hub = await self.begin()
        for n in (1, 3, 4):
            await self.move(n)
        hub.offline(SOUTH)
        await hub.rekey.finish(self.id, [])
        hub.rekey.leave_out(self.id, SOUTH)
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual(self.network.flash, {NORTH: 2, SOUTH: None})        # its configuration needs the key all the more
        self.assertEqual(hub.rekey.unable(), {(SOUTH, n) for n in (1, 3, 4)})

    async def test_a_bridge_that_lost_its_keys(self):
        """It was erased or replaced, and its configuration still has the old key."""
        hub = await self.begin()
        await self.move(1)
        hub.rings[NORTH] = Ring()
        hub.tell_ring(NORTH)
        self.assertEqual(self.page["bridges"][0]["status"], "lost")
        with self.assertRaises(pairing.Problem):
            hub.pairing.move(NORTH, self.id, 3)
        await hub.rekey.update(self.id, NORTH)
        ring = hub.rings[NORTH]
        self.assertEqual((ring.keys, ring.active, ring.of(1), ring.of(3)), ({1: KEY, 2: self.new}, 2, 2, 1))
        self.assertEqual(self.page["bridges"][0]["status"], "ready")

    async def test_the_configuration_was_changed_too_early(self):
        hub = await self.begin()
        await self.move(1)
        hub.rings[NORTH] = Ring({1: self.new})
        hub.tell_ring(NORTH)
        self.assertEqual(self.page["bridges"][0]["status"], "lost")
        await hub.rekey.update(self.id, NORTH)
        ring = hub.rings[NORTH]
        self.assertEqual((ring.keys, ring.active, ring.of(1), ring.of(3)), ({1: self.new, 2: KEY}, 1, 1, 2))
        hub.rings[NORTH] = ring = Ring({2: self.new})
        ring.active = 2
        hub.tell_ring(NORTH)
        self.assertEqual(self.page["bridges"][0]["status"], "lost")
        await hub.rekey.update(self.id, NORTH)
        self.assertEqual((ring.keys, ring.active, ring.of(1), ring.of(3)), ({2: self.new, 3: KEY}, 2, 2, 3))
        for n in (3, 4):
            self.assertEqual(await self.move(n), "done")
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual([list(r.keys.values()) for r in hub.rings.values()], [[self.network.key.hex()]] * 2)

    async def test_four_keys(self):
        for keys in ((1, 2, 3, 4), (1, 255)):
            hub = self.home()
            hub.rings[NORTH].keys = {n: KEY if n == 1 else f"0000000{n % 9}" for n in keys}
            hub.tell_ring(NORTH)
            hub.networks.new_key(self.id)
            self.copy()
            self.assertEqual(hub.view()["keyBridges"][0]["problem"], "full" if len(keys) == 4 else "number")
            with self.assertRaisesRegex(pairing.Problem, "four keys" if len(keys) == 4 else "used up"):
                await hub.rekey.give(self.id, [NORTH])
            self.assertEqual((self.change.bridges, hub.rings[NORTH].active, sorted(hub.rings[NORTH].keys)), ({}, 1, list(keys)))
            if len(keys) == 4:                                               # but one of the four may be the new key already
                hub.rings[NORTH].keys[3] = self.new
                await hub.rekey.give(self.id, [NORTH])
                x = self.change.bridges[NORTH]
                self.assertEqual((x.old, x.new, hub.rings[NORTH].active, len(hub.rings[NORTH].keys)), (1, 3, 3, 4))
                hub.networks.set_change(self.id, bridges={})
            hub.networks.drop_change(self.id)
            hub.networks.delete(self.id)

    async def test_keys_of_other_networks(self):
        """The bridge has three keys, and ours is not the first one. Only our lamps change."""
        hub = self.home()
        shed = hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(8, "Tool shed", bridge=NORTH)])
        ring = hub.rings[NORTH]
        ring.keys, ring.lights, ring.known = {1: OTHER, 2: KEY, 5: "11112222"}, {1: 2, 3: 2, 4: 2}, {8}
        hub.lamps[8] = OTHER
        hub.tell_ring(NORTH)
        hub.networks.new_key(self.id)
        self.copy()
        for active in (1, 2, 5):                                             # it finds out which number is ours, and puts everything back
            ring.active = active
            hub.tell_ring(NORTH)
            await hub.rekey.give(self.id, [NORTH])
            self.assertEqual((ring.keys[6], ring.active, self.change.bridges[NORTH].old), (self.new, 6, 2))
            await hub.rekey.turn(self.id, True)
            self.assertEqual((ring.keys, ring.active, self.change), ({1: OTHER, 2: KEY, 5: "11112222"}, active, None))
            hub.networks.new_key(self.id)
            self.copy()
        await hub.rekey.give(self.id, [NORTH])
        for n in (1, 3, 4):
            self.assertEqual(await self.move(n), "done")
        self.assertEqual(self.page["left"], [])
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual((sorted(ring.keys), ring.keys[ring.of(8)], ring.keys[ring.of(1)], ring.active), ([1, 5, 6], OTHER, hub.lamps[1], 5))
        self.assertEqual(hub.networks.get(shed).key.hex(), OTHER)

    async def test_a_bridge_with_another_key(self):
        """None of these lamps would hear it, so it does not keep the new key."""
        hub = self.home()
        hub.rings[SOUTH].keys = {1: OTHER}
        hub.networks.new_key(self.id)
        self.copy()
        for keys in ({1: OTHER}, {1: OTHER, 2: "11112222"}):
            hub.rings[SOUTH].keys = dict(keys)
            hub.tell_ring(SOUTH)
            with self.assertRaisesRegex(pairing.Problem, "did not confirm this network's key"):
                await hub.rekey.give(self.id, [SOUTH])
            self.assertEqual((hub.rings[SOUTH].keys, hub.rings[SOUTH].active, self.change.bridges), (keys, 1, {}))

    async def test_a_bridge_with_another_key_and_a_call_that_fails(self):
        """What the bridge got only for the check goes away again, and never counts as a sign."""
        for keys in ({1: OTHER}, {1: OTHER, 2: "11112222"}):
            for which in range(1, 7):
                for how in ("before", "after", "cut off", "gone"):
                    with self.subTest(keys=len(keys), which=which, how=how):
                        hub = self.home()
                        hub.rings[SOUTH].keys = dict(keys)
                        hub.tell_ring(SOUTH)
                        hub.networks.new_key(self.id)
                        self.copy()
                        await hub.rekey.give(self.id, [NORTH])
                        calls = []

                        def trouble(call):
                            calls.append(call)
                            if how == "gone" and len(calls) >= which:        # and nothing after it arrives
                                return "after" if len(calls) == which else "before"
                            if how == "cut off" and len(calls) == which:
                                raise asyncio.CancelledError                 # the add-on ends here
                            return how if len(calls) == which else None
                        real, hub.trouble = hub._send, trouble
                        if how == "cut off":
                            async def send(call):
                                hub.trouble = lambda call: None
                                await real(call)
                                trouble(call)
                            hub._send = send
                        try:
                            await hub.rekey.give(self.id, [SOUTH])
                        except (pairing.Problem, *pairing.TROUBLE, asyncio.CancelledError):
                            pass
                        ring = hub.rings[SOUTH]
                        if how in ("before", "after"):
                            self.assertEqual((ring.keys, ring.active), (keys, 1))
                            self.assertEqual(self.change.bridges[SOUTH].old, None)       # it stays in the list: that call may still arrive
                        hub = await self.restart()
                        hub.rekey.born = float("-inf")                       # some minutes later
                        await hub.rekey.after_move(self.id)                  # nobody clicks
                        self.assertEqual((ring.keys, ring.active, set(self.change.bridges)), (keys, 1, {NORTH}))
                        await hub.stop()

    async def test_a_check_that_was_cut_off_at_the_right_bridge(self):
        for keys in ({1: KEY}, {1: KEY, 2: "11112222"}, {1: "11112222", 2: KEY}):
            hub = self.home()
            ring = hub.rings[NORTH]
            ring.keys = dict(keys)
            hub.tell_ring(NORTH)
            hub.networks.new_key(self.id)
            self.copy()
            real = hub._send

            async def send(call):
                await real(call)
                if self.new in ring.keys.values():
                    raise asyncio.CancelledError
            hub._send = send
            with self.assertRaises(asyncio.CancelledError):
                await hub.rekey.give(self.id, [NORTH])
            self.assertEqual(self.change.bridges[NORTH].trial, (len(keys) + 1,))
            hub = await self.restart()
            await hub.rekey.update(self.id, NORTH)
            x = self.change.bridges[NORTH]
            self.assertEqual((ring.keys, ring.keys[x.old], ring.keys[x.new], x.trial, x.was), ({**keys, len(keys) + 1: self.new}, KEY, self.new, (), None))
            self.assertEqual(x.before, None if keys[1] == KEY else 1)
            await hub.stop()

    async def test_somebody_elses_key_under_the_number_of_a_cut_off_check(self):
        hub = await self.begin(bridges=[NORTH])
        ring = hub.rings[SOUTH]
        for keys, rest in (({1: KEY, 2: OTHER}, {1: KEY, 2: OTHER, 3: self.new}), ({2: KEY}, {2: KEY, 3: self.new})):      # added, or flashed
            ring.keys, ring.active, ring.lights = dict(keys), min(keys), {}
            hub.tell_ring(SOUTH)
            hub.networks.set_change(self.id, bridges={NORTH: self.change.bridges[NORTH], SOUTH: store_file.KeyNumbers(trial=(2,), was=1)})
            await hub.rekey.update(self.id, SOUTH)
            self.assertEqual(ring.keys, rest)

    async def test_a_key_from_a_cut_off_check_that_does_not_go(self):
        """The bridge does not say that it is gone, so nothing is taken for sure."""
        hub = await self.begin(bridges=[NORTH])
        ring = hub.rings[SOUTH]
        ring.keys, ring.lights = {1: OTHER, 2: self.new}, {77: 2}
        hub.tell_ring(SOUTH)
        hub.networks.set_change(self.id, bridges={NORTH: self.change.bridges[NORTH], SOUTH: store_file.KeyNumbers(trial=(2,), was=1)})
        with self.assertRaisesRegex(pairing.Problem, "still has a key from the last try"):
            await hub.rekey.update(self.id, SOUTH)
        self.assertEqual((self.change.bridges[SOUTH].old, self.change.bridges[SOUTH].trial), (None, (2,)))

    async def test_silence_does_not_make_it_somebody_elses_key(self):
        """The key from the last try is still there, and the sensor stops just then. It stays known where that key is from."""
        hub = await self.begin(bridges=[NORTH])
        ring = hub.rings[SOUTH]
        ring.keys = {1: OTHER, 2: self.new}
        hub.tell_ring(SOUTH)
        hub.networks.set_change(self.id, bridges={NORTH: self.change.bridges[NORTH], SOUTH: store_file.KeyNumbers(trial=(2,), was=1)})
        real = hub._send

        async def send(call):
            if call.service.endswith("set_key"):
                hub.late.add(SOUTH)
            await real(call)
        hub._send = send
        with self.assertRaises(pairing.Problem):
            await hub.rekey.update(self.id, SOUTH)
        self.assertEqual(self.change.bridges[SOUTH].trial, (2,))

    async def test_a_bridge_that_does_not_know_which_keys_it_has(self):
        """More keys than the saved networks explain: nobody can check the lamp numbers of that other network."""
        hub = self.home()
        for keys, shed, strange in (({1: KEY}, False, []), ({1: KEY, 2: OTHER}, False, [NORTH]), ({1: KEY, 2: OTHER}, True, []), ({1: KEY, 2: OTHER, 3: "11112222"}, True, [NORTH])):
            hub.rings[NORTH].keys = dict(keys)
            hub.tell_ring(NORTH)
            if shed and len(hub.networks.all()) == 1:
                hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(8, "Tool shed", bridge=NORTH)])
            hub.networks.new_key(self.id)
            self.copy()
            self.assertEqual([b["id"] for b in self.page["strange"]], strange)
            await hub.rekey.give(self.id, [NORTH])
            self.assertEqual([b["id"] for b in self.page["strange"]], strange)
            await hub.rekey.turn(self.id, True)

    async def test_how_many_keys_the_saved_networks_explain(self):
        """A network that is being changed can have two keys at a bridge: this one if the change comes from a file, and another one in any case."""
        hub = self.home()
        ring = hub.rings[NORTH]
        hub.networks.new_key(self.id)

        def strange(*numbers):
            ring.keys = {n: f"{n:08x}" for n in numbers}
            hub.tell_ring(NORTH)
            return [b["id"] for b in self.page["strange"]]
        self.assertEqual((strange(1), strange(1, 2)), ([], [NORTH]))         # the new key was made here, and no bridge has it yet
        hub.networks.set_change(self.id, own=False)
        self.assertEqual((strange(1, 2), strange(1, 2, 3)), ([], [NORTH]))
        shed = hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(8, "Tool shed", bridge=NORTH)])
        self.assertEqual((strange(1, 2, 3), strange(1, 2, 3, 4)), ([], [NORTH]))
        hub.networks.new_key(shed)
        self.assertEqual(strange(1, 2, 3, 4), [])

    async def test_older_firmware(self):
        for lacks in ("action", "sensor"):
            raw = fixture(south=lacks != "sensor")
            if lacks == "action":
                del raw["esphome_services"]["ble_bridge_south_fastcon_set_light_kvno"]
            hub = self.home(raw=raw)
            hub.networks.new_key(self.id)
            self.copy()
            self.assertEqual([b["problem"] for b in hub.view()["keyBridges"]], [None, "cannot"])
            with self.assertRaisesRegex(pairing.Problem, "firmware"):
                await hub.rekey.give(self.id, [NORTH, SOUTH])
            self.assertEqual(hub.sent, [])                                   # not even the other one: the user decides again
            await hub.rekey.give(self.id, [NORTH])
            self.assertEqual(self.page["missing"], [{"id": SOUTH, "name": "BLE Bridge South"}])
            await self.move(1)
            self.assertIn((SOUTH, 1), hub.rekey.unable())                    # the lamp is reached through the other one
            hub.networks.drop_change(self.id)
            hub.networks.delete(self.id)

    async def test_commands_take_the_bridge_with_the_right_key(self):
        """One lamp, one entry, also while one bridge has it with the old key and the other with the new one."""
        lights = [(n, name, b) for n, name in ((1, "Oak"), (3, "Porch")) for b in (NORTH, SOUTH)]
        hub = await self.begin(bridges=[NORTH], raw=fixture(lights=lights), lamps=[OAK, PORCH])
        hub.store["pins"]["light.l1_south"] = 1
        there = hub.there()
        self.assertEqual((len(there.ways("light.l1_north")), there.used[there.leader("light.l1_north")]), (2, "light.l1_south"))
        await self.move(1)
        there = hub.there()
        self.assertEqual((len(there.ways("light.l1_north")), there.used[there.leader("light.l1_north")]), (2, "light.l1_north"))
        await hub.set_lights([there.leader("light.l1_north")], {"on": False})
        self.assertEqual(hub.sent[-1].data["entity_id"], ["light.l1_north"])
        self.assertEqual(sum(l["number"] == 1 for l in hub.view()["lamps"]), 1)

    async def test_a_silent_bridge(self):
        """It takes the calls and nothing happens: nothing counts as done."""
        hub = self.home()
        hub.networks.new_key(self.id)
        self.copy()
        hub.deaf.add(NORTH)
        with self.assertRaisesRegex(pairing.Problem, "did not take the key"):
            await hub.rekey.give(self.id, [NORTH])
        self.assertEqual([b["status"] for b in self.page["bridges"]], ["behind"])        # what was sent may still arrive
        with self.assertRaises(pairing.Problem):
            hub.pairing.move(NORTH, self.id, 1)
        hub.deaf.clear()
        await hub.rekey.update(self.id, NORTH)
        self.assertEqual(self.page["bridges"][0]["status"], "ready")

    async def test_home_assistant_goes_away(self):
        hub = self.home()
        hub.networks.new_key(self.id)
        self.copy()
        real = hub._send

        async def send(call):
            await real(call)
            if call.service.endswith("set_key") and call.data["key_hex"] == self.new:
                hub.away.add("ha")
        hub._send = send
        with self.assertRaises(NotReady):
            await hub.rekey.give(self.id, [NORTH])
        hub = await self.restart()
        self.assertEqual([(b["name"], b["status"]) for b in self.page["bridges"]], [("North bridge", "behind")])
        await hub.rekey.update(self.id, NORTH)
        self.assertEqual((hub.rings[NORTH].keys, self.page["bridges"][0]["status"]), ({1: KEY, 2: self.new}, "ready"))


    async def test_the_sensor_is_late(self):
        """No news is not good news: without a sign from the bridge nothing is taken for sure, and no key is forgotten."""
        hub = self.home()
        shed = hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(8, "Tool shed", bridge=NORTH)])
        ring = hub.rings[NORTH]
        ring.keys, ring.lights = {1: OTHER, 2: KEY}, {8: 1, 1: 2, 3: 2, 4: 2}
        hub.tell_ring(NORTH)
        hub.networks.new_key(self.id)
        self.copy()
        hub.late.add(NORTH)
        with self.assertRaises(pairing.Problem):
            await hub.rekey.give(self.id, [NORTH])
        self.assertEqual({1: OTHER, 2: KEY}, {n: ring.keys[n] for n in (1, 2)})
        hub.late.clear()
        hub.tell_ring(NORTH)
        for b in list(self.change.bridges):
            await hub.rekey.update(self.id, b)
        if not self.change.bridges:
            await hub.rekey.give(self.id, [NORTH])
        for n in (1, 3, 4):
            self.assertEqual(await self.move(n), "done")
        hub.late.add(NORTH)
        left = await hub.rekey.finish(self.id, [])
        self.assertIn(NORTH, left)
        self.assertEqual({OTHER, KEY, self.new}, set(ring.keys.values()))
        hub.late.clear()
        hub.tell_ring(NORTH)
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual((set(ring.keys.values()), ring.keys[ring.of(8)], hub.networks.get(shed).key.hex()), ({OTHER, hub.lamps[1]}, OTHER, OTHER))

    async def test_an_old_answer_after_a_failed_try(self):
        """The sensor still has to show what was sent before that. It is no answer to the next question."""
        hub = self.home()
        ring = hub.rings[SOUTH]
        ring.keys = {1: OTHER, 2: KEY}
        hub.networks.new_key(self.id)
        self.copy()
        for before_restart in (False, True):
            ring.active = 2
            hub.tell_ring(SOUTH)
            ring.active = 1                                                  # taken back, and not shown yet
            hub.lag = lambda: 0.005
            hub.tell_ring(SOUTH)
            hub.lag = lambda: 0
            if before_restart:                                               # the file is all that is left
                hub.rekey.doubt, hub.rekey.born = {}, time.monotonic()
                hub.networks.set_change(self.id, bridges={SOUTH: store_file.KeyNumbers(was=1)})
                await hub.rekey.update(self.id, SOUTH)
            else:
                hub.rekey.doubt[SOUTH] = time.monotonic()
                await hub.rekey.give(self.id, [SOUTH])
            x = self.change.bridges[SOUTH]
            self.assertEqual((x.old, x.new, x.before), (2, 3, 1))
            ring.keys = {1: OTHER, 2: KEY}
            hub.networks.set_change(self.id, bridges={})

    async def test_what_the_page_says_while_it_waits(self):
        hub = await self.begin([NORTH])
        self.assertIsNone(self.page["slow"])
        hub.rekey.doubt[NORTH] = time.monotonic()
        for n in (1, 3, 4):
            await self.move(n)
        job = asyncio.create_task(hub.rekey.finish(self.id, []))             # a key does not go either while something is on its way
        await test_addon.until(lambda: self.page["slow"])
        self.assertEqual((self.page["slow"], self.page["working"], sorted(hub.rings[NORTH].keys)), ("waits", True, [1, 2]))
        self.assertEqual(hub.called("forget_key"), [])
        self.assertEqual((await job, sorted(hub.rings[NORTH].keys), hub.rekey.waits), ({}, [2], False))
        hub.networks.new_key(self.id)
        async with hub.rekey.lock:
            self.assertIsNone(self.page["slow"])
            hub.rekey.lock.since -= rekey.SLOW_S + 1
            self.assertEqual(self.page["slow"], "works")
        self.assertIsNone(self.page["slow"])

    async def test_a_call_that_surely_did_not_arrive(self):
        """Then nothing can be late."""
        hub = await self.begin([NORTH])
        self.assertAlmostEqual(rekey.Rekey(hub).born, time.monotonic(), delta=5)         # what was sent before a restart can be
        for error, sure in ((NotTaken(), True), (NotReady(), False), (asyncio.TimeoutError(), False)):
            hub.rekey.doubt[NORTH] = None
            with self.subTest(error=error), mock.patch.object(hub, "_send", mock.AsyncMock(side_effect=error)), self.assertRaises(type(error)):
                await hub.rekey._call(NORTH, "fastcon_use_key", kvno=1)
            self.assertEqual(hub.rekey._sure(NORTH), sure)

    async def test_a_proof_that_fails_at_the_end(self):
        """No clear answer about a key that is about to go: before the next question everything old has to be over."""
        hub = await self.begin([NORTH])
        for n in (1, 3, 4):
            await self.move(n)
        real = hub._send

        async def send(call):
            await real(call)
            if call.service.endswith("set_key"):
                hub.late.add(NORTH)
        hub._send = send
        self.assertIn(NORTH, await hub.rekey.finish(self.id, []))
        self.assertFalse(hub.rekey._sure(NORTH))
        self.assertEqual(sorted(hub.rings[NORTH].keys), [1, 2])

    async def test_a_late_yes_about_the_last_try(self):
        """It is a key from here after all, and goes."""
        hub = await self.begin(bridges=[NORTH])
        ring = hub.rings[SOUTH]
        ring.keys = {1: OTHER, 2: self.new}
        hub.tell_ring(SOUTH)
        hub.networks.set_change(self.id, bridges={NORTH: self.change.bridges[NORTH], SOUTH: store_file.KeyNumbers(trial=(2,), was=1)})
        real, held = hub._send, []

        async def send(call):
            if call.data.get("key_hex") == self.new and not held:
                return held.append(call)                                     # it arrives together with the next one
            if len(held) == 1:
                held.append(None)
                await real(held[0])
            await real(call)
        hub._send = send
        with self.assertRaisesRegex(pairing.Problem, "did not confirm this network's key"):
            await hub.rekey.update(self.id, SOUTH)
        self.assertEqual((len(held), ring.keys, ring.active, list(self.change.bridges)), (2, {1: OTHER}, 1, [NORTH]))

    async def test_since_when_a_bridge_is_in_doubt(self):
        """Since the very last call of a try that failed, also if only the file could not be written."""
        hub = self.home()
        hub.networks.new_key(self.id)
        self.copy()
        real, last = hub._send, []

        async def send(call):
            last.append(time.monotonic())
            await real(call)
        hub._send = send
        hub.late.add(NORTH)
        with self.assertRaises(pairing.Problem):
            await hub.rekey.give(self.id, [NORTH])
        self.assertGreater(hub.rekey.doubt[NORTH], last[-1])
        hub.rings[SOUTH].keys[2] = OTHER                                     # so it is asked something before a number is noted
        hub.tell_ring(SOUTH)
        note = hub.rekey._note

        def full(network, bridge, **what):
            if what.get("trial"):
                raise NotSaved("The card is full.")
            note(network, bridge, **what)
        with mock.patch.object(hub.rekey, "_note", full), self.assertRaises(NotSaved):
            await hub.rekey.give(self.id, [SOUTH])
        self.assertEqual((hub.rings[SOUTH].keys, self.change.bridges[SOUTH].trial), ({1: KEY, 2: OTHER}, ()))
        self.assertGreater(hub.rekey.doubt[SOUTH], last[-1])

    async def test_a_key_that_is_not_forgotten(self):
        """The bridge may still do it later. Before the next question that has to be over."""
        hub = await self.begin([NORTH])
        ring = hub.rings[NORTH]
        for n in (1, 3, 4):
            await self.move(n)
        ring.keys[5], ring.lights[77] = OTHER, 1
        hub.tell_ring(NORTH)
        self.assertIn("uses the key for an unknown lamp", (await hub.rekey.finish(self.id, []))[NORTH])
        self.assertFalse(hub.rekey._sure(NORTH))

    async def test_one_bridge_in_doubt_does_not_hold_the_others(self):
        hub = await self.begin()
        south = self.change.bridges[SOUTH]
        hub.networks.set_change(self.id, bridges={**self.change.bridges, SOUTH: store_file.KeyNumbers(pins=south.pins, trial=(2,), was=1)})
        hub.rekey.doubt[SOUTH] = time.monotonic() + 1000
        self.assertEqual(await self.move(1), "done")
        self.assertEqual([(b["status"], b["trial"]) for b in self.page["bridges"]], [("ready", False), ("behind", True)])
        self.assertEqual(await hub.rekey.check(self.id, 3), "other")         # the other bridge can say it
        self.assertEqual(hub.rekey.waits, False)
        job = asyncio.create_task(hub.rekey.update(self.id, SOUTH))
        await test_addon.until(lambda: self.page["slow"])
        self.assertEqual((self.page["slow"], job.done()), ("waits", False))
        hub.rekey.leave_out(self.id, SOUTH)                                  # that ends the wait
        with self.assertRaisesRegex(pairing.Problem, "left out"):
            await job
        self.assertEqual((self.page["working"], self.page["bridges"][1]["status"], self.page["bridges"][1]["trial"]), (False, "out", True))
        hub.networks.set_change(self.id, bridges={SOUTH: self.change.bridges[SOUTH]})        # nobody is left to ask
        hub.networks.set_change(self.id, bridges={SOUTH: store_file.replace(self.change.bridges[SOUTH], out=False)})
        with self.assertRaisesRegex(pairing.Problem, "no clear answer"):
            await hub.rekey.check(self.id, 3)

    async def test_left_out_while_the_end_waits_for_it(self):
        hub = await self.begin()
        for n in (1, 3, 4):
            await self.move(n)
        hub.rekey.doubt[SOUTH] = time.monotonic() + 1000
        job = asyncio.create_task(hub.rekey.finish(self.id, []))
        await test_addon.until(lambda: self.page["slow"])
        hub.rekey.leave_out(self.id, SOUTH)
        self.assertEqual((await job, self.change, self.network.flash), ({}, None, {NORTH: 2, SOUTH: None}))

    async def test_flashed_after_it_was_finished(self):
        """The first bridge has forgotten the old key, the second one is offline. Then somebody flashes the first one with the old key."""
        for number in (1, 2):                                                # under a number that nobody has, or under that of the new key
            for meanwhile in (False, True):
                with self.subTest(number=number, meanwhile=meanwhile):
                    hub = await self.begin()
                    for n in (1, 3, 4):
                        await self.move(n)
                    hub.offline(SOUTH)
                    self.assertEqual(list(await hub.rekey.finish(self.id, [])), [SOUTH])
                    self.assertEqual(self.page["bridges"][0]["status"], "done")
                    hub.offline(SOUTH, False)

                    def flash():
                        hub.rings[NORTH] = Ring({number: KEY})
                        hub.rings[NORTH].active = number
                        hub.tell_ring(NORTH)
                    if meanwhile:                                            # while the second one does its part
                        real = hub._send

                        async def send(call):
                            await real(call)
                            if call.service.endswith("forget_key"):
                                hub._send = real
                                flash()
                        hub._send = send
                        self.assertEqual(list(await hub.rekey.finish(self.id, [])), [NORTH])
                        self.assertNotEqual(self.page["bridges"][0]["status"], "done")
                    else:
                        flash()
                    self.assertEqual(await hub.rekey.finish(self.id, []), {})
                    self.assertIsNone(self.change)
                    self.assertEqual([set(r.keys.values()) for r in hub.rings.values()], [{self.network.key.hex()}] * 2)
                    await hub.stop()

    async def test_a_late_yes_is_no_no(self):
        """The bridge has the old key, and says so too late. Then it is not said to be gone."""
        hub = await self.begin([NORTH])
        ring = hub.rings[NORTH]
        for n in (1, 3, 4):
            await self.move(n)
        hub.networks.set_change(self.id, bridges={NORTH: store_file.replace(self.change.bridges[NORTH], old=None, new=None, told=None)})
        real, held = hub._send, []

        async def send(call):
            if call.data.get("key_hex") == KEY and not held:
                return held.append(call)                                     # it arrives together with the next one
            if len(held) == 1:
                held.append(None)
                await real(held[0])
            await real(call)
        hub._send = send
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual((len(held), sorted(ring.keys)), (2, [2]))

    async def test_a_known_bridge_that_was_flashed_with_a_foreign_key(self):
        """It keeps its place in the list: lamps may count on it."""
        hub = await self.begin()
        await self.move(1)
        hub.rings[NORTH] = ring = Ring({1: OTHER})
        hub.tell_ring(NORTH)
        with self.assertRaisesRegex(pairing.Problem, "did not confirm"):
            await hub.rekey.update(self.id, NORTH)
        self.assertEqual((ring.keys, ring.active, [b["status"] for b in self.page["bridges"]]), ({1: OTHER}, 1, ["lost", "ready"]))
        self.assertIn((NORTH, 1), hub.rekey.unable())

    async def test_which_key_is_which_is_checked_again_before_one_goes(self):
        """The bridge was flashed with other keys under the same numbers in the meantime."""
        hub = self.home()
        ring = hub.rings[NORTH]
        ring.keys = {1: KEY, 2: "11112222"}
        hub.tell_ring(NORTH)
        hub.networks.new_key(self.id)
        self.copy()
        await hub.rekey.give(self.id, [NORTH])
        for n in (1, 3, 4):
            await self.move(n)
        ring.keys = {1: OTHER, 2: KEY, 3: self.new}
        left = await hub.rekey.finish(self.id, [])
        self.assertIn("did not confirm its keys", left[NORTH])
        self.assertEqual(sorted(ring.keys), [1, 2, 3])
        self.assertEqual(await hub.rekey.finish(self.id, []), {})            # now it has found out
        self.assertEqual(ring.keys, {1: OTHER, 3: self.network.key.hex()})

    async def test_the_list_of_lamps_is_lost(self):
        """The bridge has both keys, but not which lamp has which: somebody else has changed it."""
        hub = await self.begin()
        await self.move(1)
        hub.rings[NORTH].lights.clear()
        hub.tell_ring(NORTH)
        self.assertEqual([b["status"] for b in self.page["bridges"]], ["behind", "ready"])
        self.assertIn((NORTH, 1), hub.rekey.unable())
        await hub.rekey.update(self.id, NORTH)
        self.assertEqual((hub.rings[NORTH].of(1), self.page["bridges"][0]["status"], hub.rekey.unable()), (2, "ready", set()))

    async def test_a_number_that_was_freed_meanwhile(self):
        """The bridge was told that this lamp has the old key, and it has a third one. That does not block the end."""
        hub = self.home(removed={9: Removed(Lamp(9, "Old", bridge=NORTH), 1)})
        ring = hub.rings[NORTH]
        ring.keys = {1: KEY, 2: "11112222"}
        hub.tell_ring(NORTH)
        hub.networks.new_key(self.id)
        self.copy()
        await hub.rekey.give(self.id, [NORTH])
        self.assertEqual(ring.of(9), 1)
        hub.networks.free(self.id, [9])
        for n in (1, 3, 4):
            await self.move(n)
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual(sorted(ring.keys), [2, 3])

    async def test_the_same_number_in_two_networks(self):
        hub = self.home()
        shed = hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(3, "Tool shed", bridge=NORTH)])
        ring = hub.rings[NORTH]
        ring.keys = {1: OTHER, 2: KEY}
        hub.tell_ring(NORTH)
        hub.networks.new_key(self.id)
        self.copy()
        with self.assertRaisesRegex(pairing.Problem, "Porch and Tool shed \\(Shed\\) both have number 3.*reaches both"):
            await hub.rekey.give(self.id, [NORTH])
        self.assertEqual((ring.keys, ring.active, ring.lights, self.change.bridges), ({1: OTHER, 2: KEY}, 1, {}, {}))
        hub.networks.remove(shed, [3])
        await hub.rekey.give(self.id, [NORTH])
        self.assertEqual(ring.active, 3)

    async def test_an_imported_lamp_without_a_bridge(self):
        """Nobody knows who paired it, but the bridge has a light with its number."""
        lamps = [dataclass_replace(l, bridge=None) for l in (OAK, PORCH)]
        hub = self.home(lamps=lamps, raw=fixture(lights=[(1, "Oak", SOUTH), (60, "Else", NORTH)]))
        hub.networks.new_key(self.id)
        self.copy()
        self.assertIn(SOUTH, {b["id"] for b in self.page["missing"]})
        await hub.rekey.give(self.id, [NORTH])
        self.assertIn(SOUTH, {b["id"] for b in self.page["missing"]})
        self.assertIsNone(self.change.lamps.get(1))
        # Another network has a lamp with this number at that bridge: the light is that one.
        hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(1, "x", bridge=SOUTH), Lamp(3, "y", bridge=SOUTH)])
        self.assertNotIn(SOUTH, hub.rekey.reach(self.network) - set(hub.world.network(NORTH)))


class Stall(Case):
    """The connection to a bridge is dead for a while, and Home Assistant does not notice: calls and answers come late. 240 times as fast as real."""
    FAST = 240

    async def walk(self, dice, keys, seconds, early=False):
        """Tries again and again while the connection comes and goes. No key may ever be taken for another one."""
        hub = self.home()
        ring = hub.rings[SOUTH]
        ring.keys = dict(keys)
        hub.tell_ring(SOUTH)
        hub.networks.new_key(self.id)
        self.copy()
        ours, calls, real = KEY in keys.values(), 0, hub._send
        at = {dice.randrange(1, 4)} if early else {dice.randrange(1, 14) for _ in range(dice.choice((1, 1, 2, 3)))}

        async def send(call):
            nonlocal calls
            calls += 1
            if calls in at and SOUTH not in hub.stalled and SOUTH not in hub.away:
                long = dice.uniform(*seconds)
                hub.stall(SOUTH, long / self.FAST, dice.uniform(90, 110) / self.FAST, dice.random() if long < 150 else 0)     # the bridge has ended it
            await real(call)
        hub._send = send

        def look():
            x = self.change and self.change.bridges.get(SOUTH)
            if x and x.old is not None:
                self.assertTrue(ours, "a bridge of somebody else counts as ours")
                for number, key in ((x.old, KEY), (x.new, self.new)):
                    self.assertIn(ring.keys.get(number), (key, None))
        for last in (False,) * (3 if early else dice.choice((1, 2, 3))) + (True,):
            if last:                                                         # and now everything works
                hub._send = real
                await test_addon.until(lambda: not hub.stalled and not hub.away)
            try:
                if SOUTH in self.change.bridges:
                    await hub.rekey.update(self.id, SOUTH)
                else:
                    await hub.rekey.give(self.id, [SOUTH])
            except (pairing.Problem, *pairing.TROUBLE):
                self.assertFalse(last and ours)
            look()
            if not last and not early:
                await asyncio.sleep(dice.choice((0, 0.01, 0.01)))
        self.assertEqual((ring.keys, ring.active), ({**keys, max(keys) + 1: self.new}, max(keys) + 1) if ours else (keys, 1))
        await hub.stop()

    async def finish(self, dice, keys, seconds):
        """The same when a key goes. The bridge may have been flashed with other keys under the same numbers in the meantime."""
        hub = await self.begin([NORTH])
        ring = hub.rings[NORTH]
        for n in (1, 3, 4):
            self.assertEqual(await self.move(n), "done")
        ring.keys = dict(dice.choice(({1: KEY, 2: self.new, 3: OTHER}, {1: self.new, 2: KEY, 3: OTHER}, {1: OTHER, 2: KEY, 3: self.new}, {1: KEY, 2: OTHER, 3: self.new})))
        ring.lights, ring.active = {}, 2
        hub.tell_ring(NORTH)
        calls, real, new = 0, hub._send, self.new
        at = {dice.randrange(1, 20) for _ in range(dice.choice((1, 1, 2, 3)))}

        async def send(call):
            nonlocal calls
            calls += 1
            if calls in at and NORTH not in hub.stalled and NORTH not in hub.away:
                long = dice.uniform(*seconds)
                hub.stall(NORTH, long / self.FAST, dice.uniform(90, 110) / self.FAST, dice.random() if long < 150 else 0)
            await real(call)
        hub._send = send
        for last in (False,) * dice.choice((1, 2, 3)) + (True,) * 3:
            if last:
                hub._send = real
                await test_addon.until(lambda: not hub.stalled and not hub.away)
            try:
                await hub.rekey.finish(self.id, [])
            except (pairing.Problem, *pairing.TROUBLE):
                pass
            self.assertTrue({OTHER, new} <= set(ring.keys.values()), "a key went that somebody needs")
            if self.change is None:
                break
        await test_addon.until(lambda: not hub.stalled)
        self.assertEqual((self.change, set(ring.keys.values())), (None, {OTHER, new}))
        await hub.stop()

    async def test_calls_that_arrive_late(self):
        """RUNS=150 LENGTH=36-72 for more."""
        runs, lengths = int(os.environ.get("RUNS", "3")), os.environ.get("LENGTH", "12-36 36-72 72-180").split()
        for length in lengths:
            wrong = {}
            for seed in range(int(os.environ.get("FROM", "0")), int(os.environ.get("FROM", "0")) + runs):
                dice = random.Random(f"{length} {seed}")
                keys = dice.choice(({1: OTHER}, {1: OTHER, 2: "11112222"}, {1: OTHER, 2: "11112222"}, {1: KEY}, {1: KEY, 2: OTHER}, {1: OTHER, 2: KEY}))
                try:
                    seconds = [int(s) for s in length.split("-")]
                    if seed % 3 == 0:                                        # the hardest: somebody else's bridge, and the user tries again at once
                        await self.walk(dice, {1: OTHER, 2: "11112222"}, seconds, True)
                    else:
                        await (self.walk if seed % 3 == 1 else self.finish)(dice, keys, seconds)
                except AssertionError as err:
                    wrong[seed] = str(err).splitlines()[0]
            if "RUNS" in os.environ:
                print(f"{length} s: {runs} runs, {len(wrong)} wrong", file=sys.stderr)
            self.assertEqual(wrong, {}, length)


class End(Case):
    async def test_nobody_is_given_up_by_accident(self):
        hub = await self.begin(removed={9: Removed(Lamp(9, "Old", bridge=NORTH), 1)}, unsure={11: Unsure(IDS[11], NORTH)},
                               raw=fixture(lights=[(1, "Oak", NORTH), (20, "Not in the list", NORTH)]))
        hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(21, "x")])
        await self.move(1)
        await self.move(3)
        left = self.page["left"]
        self.assertEqual([(l["number"], l["name"], l["why"]) for l in left],
                         [(4, "Gate", "list"), (9, "Old", "removed"), (11, None, "unsure"), (20, "Not in the list", "light")])
        for some in ([], [4], [4, 9, 11], [1, 4, 9, 11, 20], [4, 9, 11, 20, 20]):
            with self.assertRaisesRegex(pairing.Problem, "Look again"):
                await hub.rekey.finish(self.id, some)
        self.assertIn(1, hub.rings[NORTH].keys)
        self.assertEqual(await hub.rekey.finish(self.id, [4, 9, 11, 20]), {})
        self.assertEqual((sorted(self.network.removed), [l.number for l in self.network.lamps]), ([4, 9], [1, 3]))
        self.assertEqual(sorted(hub.rings[NORTH].keys), [2])

    async def test_not_without_a_copy(self):
        hub = await self.begin()
        hub.networks.set_change(self.id, backup=False)
        with self.assertRaisesRegex(pairing.Problem, "Save the file"):
            await hub.rekey.finish(self.id, [1, 3, 4])

    async def test_a_key_that_the_bridge_still_needs(self):
        """With a third key the add-on only speaks for the lamps it knows. The bridge knows one more, and keeps the key."""
        hub = self.home(lamps=[OAK])
        ring = hub.rings[NORTH]
        ring.keys, ring.known = {1: KEY, 2: "11112222"}, {66}
        hub.tell_ring(NORTH)
        hub.networks.new_key(self.id)
        self.copy()
        await hub.rekey.give(self.id, [NORTH])
        await self.move(1)
        left = await hub.rekey.finish(self.id, [])
        self.assertIn("uses the key for an unknown lamp", left[NORTH])
        self.assertEqual(self.network.key.hex(), KEY)                        # it is not over, and nothing is lost
        hub.rekey.leave_out(self.id, NORTH)
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual(self.network.flash, {NORTH: None, SOUTH: None})

    async def test_back_before_anybody_moved(self):
        hub = self.home()
        hub.networks.new_key(self.id)
        await hub.rekey.turn(self.id, True)
        self.assertEqual((self.change, hub.sent), (None, []))
        hub.networks.new_key(self.id)
        self.copy()
        await hub.rekey.give(self.id, [NORTH, SOUTH])
        await hub.rekey.turn(self.id, True)
        self.assertEqual((self.change, self.network.key.hex(), self.network.flash), (None, KEY, {}))
        for ring in hub.rings.values():
            self.assertEqual((ring.keys, ring.active), ({1: KEY}, 1))

    async def test_back_with_a_lamp_in_doubt(self):
        """It may have the new key, so the bridges keep that until somebody has looked."""
        for mode, state in (("quiet", "tried"), ("wait", "unclear")):
            hub = await self.begin()
            hub.mode = mode
            hub.reset(1)
            session = await self.search(1)
            hub.pairing.join(session.id, session.lamps[IDS[1]][0], 1, "x", False)
            await self.end()
            await hub.pairing.stop(session.id, session.state)
            self.assertEqual((self.change.lamps, self.page["touched"]), ({1: state}, True))
            hub.lamps[1] = self.new                                          # it did take the key
            await hub.rekey.turn(self.id, True)
            self.assertEqual((self.page["ending"], self.page["lamps"][1], [l["number"] for l in self.page["left"]]), (False, state, [1]))
            self.assertEqual([sorted(r.keys) for r in hub.rings.values()], [[1, 2]] * 2)
            self.assertEqual(await hub.rekey.check(self.id, 1), "other")
            self.assertEqual(self.page["lamps"][1], "waiting")
            hub.mode = "normal"
            self.assertEqual(await self.move(1), "done")
            self.assertEqual(await hub.rekey.finish(self.id, []), {})
            self.assertEqual((hub.lamps[1], self.network.key.hex()), (KEY, KEY))
            await hub.stop()

    async def test_a_lamp_left_behind_is_marked(self):
        hub = await self.begin(removed={9: Removed(Lamp(9, "Old", bridge=NORTH), 1)})
        await self.move(1)
        await hub.rekey.finish(self.id, [3, 4, 9])
        self.assertEqual({r["number"]: r["otherKey"] for r in hub.view()["networks"][0]["removed"]}, {3: True, 4: True, 9: True})
        mesh = importers.read(exporting.write([self.network], {}.get, True, None))[0]
        self.assertEqual({n: r.other_key for n, r in mesh["removed"].items()}, {3: True, 4: True, 9: True})
        hub.networks.new_key(self.id)                                        # they are not asked about again: no key of this network is theirs
        self.assertNotIn(9, [l["number"] for l in self.page["left"]])
        await hub.rekey.turn(self.id, True)
        self.assertTrue(self.network.removed[9].other_key)

    async def test_back_with_a_bridge_that_was_flashed_too_early(self):
        """Its only key is the new one, under the number that the old one had. "As before" is only true with the old one."""
        for keys in ({1: "new"}, {1: "new", 2: "11112222"}, {2: "new"}):
            for moved in (False, True):
                with self.subTest(keys=keys, moved=moved):
                    hub = await self.begin()
                    if moved:
                        await self.move(1)
                        await hub.rekey.turn(self.id, True)
                        await self.move(1)
                    hub.rings[NORTH] = ring = Ring({n: self.new if k == "new" else k for n, k in keys.items()})
                    ring.active = min(keys)
                    hub.tell_ring(NORTH)
                    if moved:
                        self.assertIn(self.page["bridges"][0]["status"], ("behind", "lost"))
                        await hub.rekey.finish(self.id, [])
                    else:
                        await hub.rekey.turn(self.id, True)
                    if len(keys) == 2:                                       # a third key has the number of ours: it stops, and finds out again
                        self.assertEqual((ring.keys, self.page["ending"]), (dict(ring.keys), True))
                        self.assertIn("11112222", ring.keys.values())
                        self.assertEqual(await hub.rekey.finish(self.id, []), {})
                    self.assertIsNone(self.change)
                    self.assertEqual((set(ring.keys.values()), ring.keys[ring.of(1)], ring.keys[ring.of(3)]), ({KEY, *keys.values()} - {"new"}, KEY, KEY))
                    if len(keys) == 1:
                        self.assertEqual(ring.keys[ring.active], KEY)
                    await hub.stop()

    async def test_flashed_too_early_on_the_way_back(self):
        """All lamps are back, so the bridge does not need the new key. It has only that one, under the number of the old one."""
        hub = await self.begin()
        await self.move(1)
        await hub.rekey.turn(self.id, True)
        await self.move(1)
        hub.rings[NORTH] = ring = Ring({1: self.new})
        hub.tell_ring(NORTH)
        await hub.rekey.update(self.id, NORTH)
        self.assertEqual([ring.keys[n] for n in (ring.active, ring.of(1), ring.of(3))], [KEY] * 3)

    async def test_the_winning_key_is_proved_if_the_other_one_is_not_there(self):
        """The bridge was flashed: under the number of the new key is one of another network now."""
        hub = self.home()
        ring = hub.rings[NORTH]
        ring.keys = {1: KEY, 2: "11112222"}
        hub.tell_ring(NORTH)
        hub.networks.new_key(self.id)
        self.copy()
        await hub.rekey.give(self.id, [NORTH])
        for n in (1, 3, 4):
            await self.move(n)
        ring.keys = {2: "11112222", 3: OTHER}
        hub.tell_ring(NORTH)
        await hub.rekey.finish(self.id, [])
        self.assertEqual({k: ring.keys.get(k) for k in (2, 3)}, {2: "11112222", 3: OTHER})
        self.assertTrue(self.change is not None or self.network.key.hex() in ring.keys.values())

    async def test_back_with_an_offline_bridge(self):
        hub = await self.begin()
        hub.offline(SOUTH)
        await hub.rekey.turn(self.id, True)
        hub = await self.restart()
        self.assertEqual((self.page["back"], self.page["ending"], self.page["left"]), (True, True, []))
        self.assertEqual(await hub.rekey.finish(self.id, []), {})            # it is there again
        self.assertEqual((self.change, hub.rings[SOUTH].keys), (None, {1: KEY}))

    async def test_back_after_some_have_moved(self):
        hub = await self.begin()
        await self.move(1)
        await self.move(3)
        await hub.rekey.turn(self.id, True)
        hub = await self.restart()
        self.assertEqual(self.page["lamps"], {1: "waiting", 3: "waiting", 4: "arrived"})
        self.assertEqual([(l["number"], l["why"]) for l in self.page["left"]], [(1, "list"), (3, "list")])
        self.assertEqual([r.active for r in hub.rings.values()], [1, 1])
        for n in (1, 3, 4):
            self.assertEqual(hub.rings[NORTH].keys[hub.rings[NORTH].of(n)], hub.lamps[n])
        with self.assertRaisesRegex(pairing.Problem, "has moved already"):
            hub.pairing.move(NORTH, self.id, 4)
        self.assertEqual(await self.move(1), "done")
        self.assertEqual((hub.lamps[1], self.network.key_of(1).hex(), self.page["lamps"][1]), (KEY, KEY, "arrived"))
        await hub.rekey.turn(self.id, False)                                 # and changes the mind again
        self.assertEqual(self.page["lamps"], {1: "waiting", 3: "arrived", 4: "waiting"})
        await hub.rekey.turn(self.id, True)
        await self.move(3)
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual((self.change, self.network.key.hex(), len(self.network.lamps)), (None, KEY, 3))
        for ring in hub.rings.values():
            self.assertEqual((ring.keys, ring.active), ({1: KEY}, 1))

    async def test_what_else_waits_meanwhile(self):
        hub = await self.begin()
        shed = hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(8, "x")])
        for bridge, network in ((NORTH, shed), (NORTH, self.id)):            # it would pair with the new key
            with self.assertRaisesRegex(pairing.Problem, "key of Garden is being changed"):
                hub.pairing.search(bridge, network, 60)
        for job in (lambda: hub.networks.delete(self.id), lambda: hub.networks.merge(self.id, bytes.fromhex(KEY), [Lamp(70, "x")])):
            with self.assertRaisesRegex(NotSaved, "being changed"):
                job()
        hub.networks.new_key(shed)
        self.copy(shed)
        with self.assertRaisesRegex(pairing.Problem, "another network"):
            await hub.rekey.give(shed, [NORTH])
        await self.move(1)
        hub.networks.rename_lamp(self.id, 1, "Big oak")
        hub.networks.remove(self.id, [1])
        self.assertEqual(self.change.lamps, {1: "heard"})
        hub.networks.put_back(self.id, [1])
        self.assertEqual((self.page["lamps"][1], self.network.lamp(1).name), ("arrived", "Big oak"))
        hub.networks.remove(self.id, [1])
        hub.networks.free(self.id, [1])
        self.assertEqual(self.change.lamps, {})

    async def test_two_windows(self):
        hub = await self.begin()
        both = await asyncio.gather(hub.rekey.check(self.id, 1), hub.rekey.update(self.id, NORTH), return_exceptions=True)
        self.assertEqual(both, ["other", None])                                # one after the other
        hub.reset(1)
        await hub.rekey.update(self.id, SOUTH)
        await self.search(1)
        with self.assertRaisesRegex(pairing.Problem, "already"):
            hub.pairing.move(NORTH, self.id, 3)
        for job in (lambda: hub.rekey.turn(self.id, True), lambda: hub.rekey.finish(self.id, [1, 3, 4]), lambda: hub.rekey.check(self.id, 3)):
            with self.assertRaisesRegex(pairing.Problem, "searched or paired"):
                await job()
        self.assertFalse(self.change.back)

    async def test_nothing_is_sent_that_could_not_be_saved(self):
        hub = await self.begin()
        hub.reset(1)
        session = await self.search(1)
        sent = len(hub.called(PAIR))
        with mock.patch.object(store_file, "_write", side_effect=OSError(28, "full")):
            with self.assertRaises(NotSaved):
                hub.pairing.join(session.id, session.lamps[IDS[1]][0], 1, "x", False)
            with self.assertRaises(NotSaved):
                hub.networks.new_key(hub.networks.add("Shed", bytes.fromhex(OTHER)))
        self.assertEqual((len(hub.called(PAIR)), self.page["lamps"][1]), (sent, "waiting"))
        self.assertEqual(Networks(self.path).get(self.id).change, self.change)


class Secrets(Case):
    def secret(self, *texts):
        for text in texts:
            for key in (KEY, self.keys_new):
                self.assertNotRegex(str(text), re.compile(r"[\W_]*".join(key), re.I))
                self.assertNotIn(str(bytes.fromhex(key)), str(text))

    async def test_nowhere_to_be_seen(self):
        with self.assertLogs("lampui", logging.DEBUG) as log:
            hub = await self.begin()
            self.keys_new = self.new
            await self.move(1)
            await hub.rekey.check(self.id, 3)
            views = [json.dumps(hub.view()), repr(self.network), repr(self.change), repr(hub.sent)]
            events = repr(hub.history.events)
            texts = [support.collect(hub, time.time() - 3600, time.time() + 1, True)()[0]]
            await hub.rekey.finish(self.id, [3, 4])
        self.secret(*views, events, *texts, *log.output)
        self.assertIn("got another key", texts[0])
        with self.subTest("the bundle knows both keys"):
            hub.networks.new_key(self.id)
            text = support.collect(hub, time.time() - 3600, time.time() + 1, True)()[0]
            self.assertNotIn(self.new, text)
            self.assertNotEqual(self.new, self.keys_new)

    async def test_the_allow_list(self):
        hub = self.home()
        allowed = hub.world.allowed()
        good = {"fastcon_set_key": {"kvno": 2, "key_hex": OTHER, "make_active": True}, "fastcon_use_key": {"kvno": 2}, "fastcon_forget_key": {"kvno": 1},
                "fastcon_set_light_kvno": {"light_ids": list(range(1, 256)), "kvno": 2}, "fastcon_verify_key": {"light_ids": [1], "kvno": 2, "listen_seconds": 8}}
        self.assertEqual(set(good), set(KEY_ACTIONS))
        for action, data in good.items():
            call = Call("esphome", f"ble_bridge_north_{action}", data)
            with self.assertRaises(Refused):
                check(call, allowed)
            with self.assertRaises(Refused):
                await hub.call(call)
            check(call, store_file.replace(allowed, key=call))
            other = Call("esphome", call.service, {**data, "kvno": 3})
            with self.assertRaises(Refused):
                check(other, store_file.replace(allowed, key=call))
            for bad in ({**data, "kvno": 0}, {**data, "kvno": True}, {**data, "more": 1}, {}):
                call = Call("esphome", f"ble_bridge_north_{action}", bad)
                with self.assertRaises(Refused):
                    check(call, store_file.replace(allowed, key=call))
        for key in ("00000000", OTHER.upper(), "123", OTHER + "\n", None):
            call = Call("esphome", "ble_bridge_north_fastcon_set_key", {"kvno": 2, "key_hex": key, "make_active": True})
            with self.assertRaises(Refused):
                check(call, store_file.replace(allowed, key=call))
        for device, force, permit in ((IDS[1], True, False), (IDS[1], False, True), (NOBODY, True, True)):
            call = Call("esphome", f"ble_bridge_north_{PAIR}", {"light_id": 1, "seconds": 60, "device_id": device, "force": force})
            with self.assertRaises(Refused):
                check(call, store_file.replace(allowed, pair=("ble_bridge_north", 1, device), force=permit))
        self.assertEqual(hub.sent, [])

    async def test_the_new_key_is_a_good_one(self):
        hub = self.home()
        tries = iter([bytes(4), bytes.fromhex(KEY), bytes.fromhex(OTHER), bytes.fromhex("00000001")])
        hub.networks.add("Shed", bytes.fromhex(OTHER))
        with mock.patch.object(store_file.secrets, "token_bytes", lambda n: next(tries)):
            hub.networks.new_key(self.id)
        self.assertEqual(self.new, "00000001")

    async def test_bluetooth_uses_the_key_of_each_lamp(self):
        hub = await self.begin()
        await self.move(1)
        self.assertEqual({l.number: l.key.hex() for l in bluetooth_lamps.saved_lamps(hub.networks)}, {1: self.new, 3: KEY, 4: KEY})


class Files(Case):
    def write(self, keys=True, password=None):
        return exporting.write([self.network], {NORTH: "North"}.get, keys, password)

    async def test_export_and_import(self):
        hub = await self.begin()
        await self.move(1)
        hub.quiet.add(3)
        await self.move(3)
        text = self.write()
        for some in (text, exporting.write([self.network], {}.get, True, "a long password")):
            mesh = importers.read(some, "a long password" if some is not text else None)[0]
            other = Networks()
            new, _ = server.bring(other, mesh, None, "Garden", (), {NORTH, SOUTH})
            there, here = other.get(new), self.network
            self.assertEqual((there.key, there.lamps, there.change.key), (here.key, here.lamps, here.change.key))
            # The file may be old: nothing in it is taken for sure.
            self.assertEqual((there.change.lamps, there.change.bridges, there.change.own, there.change.backup), ({1: "noted", 3: "unclear", 4: "unclear"}, {}, False, True))
        with self.assertRaisesRegex(NotSaved, "being changed"):              # here it goes on
            server.bring(hub.networks, importers.read(text)[0], self.id, None, (), ())
        plain = self.write(keys=False)
        self.keys_new = self.new
        Secrets.secret(self, plain)
        self.assertEqual(json.loads(plain)["networks"][0]["key_change"]["lamps"], [{"number": 1, "state": "heard"}, {"number": 3, "state": "unclear"}])
        self.assertIsNone(importers.read(plain)[0]["change"])
        for wrong in ({"key": KEY}, {"key": "00000000"}, {"key": 5}, {"lamps": [{"number": 99, "state": "heard"}]}, {"lamps": [{"number": 1, "state": "x"}]},
                      {"back": None}, {"bridges": [{"id": "x", "old_number": 1, "new_number": 1, "done": False, "left_out": False}]}):
            data = json.loads(text)
            data["networks"][0]["key_change"].update(wrong)
            with self.subTest(wrong), self.assertRaises(importers.brmesh.ExportError):
                importers.read(json.dumps(data))

    async def test_a_file_from_the_middle_after_the_end(self):
        hub = await self.begin(lamps=[OAK])
        text = self.write()
        await self.move(1)
        await hub.rekey.finish(self.id, [])
        mesh = importers.read(text)[0]
        self.assertEqual([t["id"] for t in importers.targets(hub.networks, mesh)], [None])
        with self.assertRaisesRegex(NotSaved, "before the key change of Garden ended"):
            server.bring(hub.networks, mesh, None, "Garden", (), ())

    async def test_a_file_from_the_middle_into_an_older_add_on(self):
        """The add-on was put back to a backup from before the change, and the file brings the new key."""
        await self.begin()
        await self.move(1)
        mesh = importers.read(self.write())[0]
        old = Networks()
        garden = old.add("Garden", bytes.fromhex(KEY), [OAK, dataclass_replace(PORCH, device_id=IDS[50])])
        server.bring(old, mesh, garden, None, (), {NORTH, SOUTH})
        self.assertEqual((old.get(garden).change.key.hex(), old.get(garden).change.lamps), (self.new, {1: "noted", 3: "unclear", 4: "unclear"}))

    def test_older_and_damaged_files(self):
        networks = Networks(self.path)
        garden = networks.add("Garden", bytes.fromhex(KEY), [OAK])
        data = json.loads(self.path.read_text())
        data["version"] = 3
        for name in ("change", "flash"):
            del data["networks"][0][name]
        self.path.write_text(json.dumps(data))
        networks = Networks(self.path)
        self.assertEqual((networks.locked, networks.get(garden).change, networks.get(garden).flash), (None, None, {}))
        networks.new_key(garden)
        good = json.loads(self.path.read_text())
        for wrong in ({"key": KEY}, {"key": "00000000"}, {"lamps": {"7": "heard"}}, {"lamps": {"1": "x"}}, {"back": 1}, {"bridges": {"x": {}}}, {"more": 1}):
            data = copy.deepcopy(good)
            data["networks"][0]["change"].update(wrong)
            self.path.write_text(json.dumps(data))
            self.assertTrue(Networks(self.path).damaged, wrong)


dataclass_replace = store_file.replace


def quick():
    """The time in which nobody is heard passes 20 times as fast. The bridge is still told what the allow-list wants."""
    return mock.patch.object(rekey, "time", mock.Mock(monotonic=lambda: time.monotonic() * 20))


class Rescue(Case):
    """The add-on is gone, and with it everything it knew. There is a file, and the bridges and lamps as they are."""

    async def fresh(self, text):
        old = self.hub
        await old.stop()
        self.path.unlink()
        networks = Networks(self.path)
        self.id, _ = server.bring(networks, importers.read(text)[0], None, "Garden", (), {NORTH, SOUTH})
        self.hub = Home(networks)
        self.hub.rekey.born = rekey.time.monotonic()
        for name in ("rings", "lamps", "quiet", "says_key"):
            setattr(self.hub, name, getattr(old, name))
        for b in self.hub.rings:
            self.hub.tell_ring(b)
        return self.hub

    def file(self):
        self.copy()
        return exporting.write([self.network], {}.get, True, None)

    async def go_on(self):
        """What the page asks for, until the end."""
        hub = self.hub
        with self.assertRaisesRegex(pairing.Problem, "Give it to your bridges and check them first"):       # a lamp may have it
            await hub.rekey.turn(self.id, True)
        await hub.rekey.give(self.id, [NORTH, SOUTH])
        for n, word in self.page["lamps"].items():
            self.assertIn(word, ("noted", "unclear", "tried"))
            answer = await hub.rekey.check(self.id, n)
            while answer not in ("heard", "other", None):                    # the user says what is there to see
                bridge = next(b for b in (NORTH, SOUTH) if hub.world.bridge_name(b) == answer)
                ring = hub.rings[bridge]
                answer = await hub.rekey.said(self.id, n, ring.keys[ring.of(n)] == hub.lamps[n])
            on_new = hub.lamps[n] == self.new
            self.assertEqual(self.change.arrived(n), on_new != self.change.back, n)
        for n in [n for n in (1, 3, 4) if not self.change.arrived(n)]:
            self.assertEqual(await self.move(n), "done")
        self.assertEqual(self.page["left"], [])
        self.assertEqual(await hub.rekey.finish(self.id, []), {})
        self.assertEqual({hub.lamps[n] for n in (1, 3, 4)}, {self.network.key.hex()})
        self.assertEqual([list(r.keys.values()) for r in hub.rings.values()], [[self.network.key.hex()]] * 2)

    async def test_at_every_step(self):
        """With the first file, which knows nothing of all that, and with a fresh one."""
        async def nothing(hub):
            pass

        async def give(hub):
            await hub.rekey.give(self.id, [NORTH, SOUTH])

        async def one(hub):
            await give(hub)
            await self.move(1)

        async def every(hub):
            await one(hub)
            await self.move(3)
            await self.move(4)

        async def ending(hub):
            await every(hub)
            hub.offline(SOUTH)
            self.assertEqual(list(await hub.rekey.finish(self.id, [])), [SOUTH])

        async def back(hub):
            await one(hub)
            await self.move(3)
            await hub.rekey.turn(self.id, True)
            await self.move(1)

        async def ended(hub):
            await every(hub)
            await hub.rekey.finish(self.id, [])
        for step in (nothing, give, one, every, ending, back, ended):
            for which in ("first", "last"):
                for hears in (True, False):
                    if step is ended and which == "last":
                        continue                                             # then it is an ordinary network again
                    with self.subTest(step=step.__name__, file=which, hears=hears), quick():
                        hub = self.home()
                        hub.networks.new_key(self.id)
                        text = self.file()
                        await step(hub)
                        if which == "last":
                            hub.networks.exported([self.id])
                            text = self.file() if self.change.made else exporting.write([self.network], {}.get, True, None)
                        hub.says_key = hears
                        await self.fresh(text)
                        await self.go_on()
                        await self.hub.stop()

    async def test_a_bridge_with_a_new_id(self):
        """It was taken out of Home Assistant and added again."""
        hub = await self.begin(bridges=[NORTH])
        await self.move(1)
        self.path.write_text(self.path.read_text().replace(NORTH, "dev-before"))
        hub = await self.restart()
        self.assertEqual([b["status"] for b in self.page["bridges"]], ["gone"])
        hub.rekey.leave_out(self.id, "dev-before")
        await hub.rekey.give(self.id, [NORTH])
        x = self.change.bridges[NORTH]
        self.assertEqual((x.old, x.new, hub.rings[NORTH].keys), (1, 2, {1: KEY, 2: self.new}))
        for n in (3, 4):
            self.assertEqual(await self.move(n), "done")
        self.assertEqual(await hub.rekey.finish(self.id, []), {})

    async def test_an_imported_change_can_be_removed(self):
        hub = await self.begin()
        text = self.file()
        hub = await self.fresh(text)
        with self.assertRaises(NotSaved):
            hub.networks.drop_change("nobody")
        hub.networks.delete(self.id)
        self.assertEqual(hub.networks.all(), [])

    async def test_when_a_new_file_is_due(self):
        hub = self.home()
        hub.networks.new_key(self.id)

        def state():
            return self.change.backup, self.change.made, self.change.fresh
        self.assertEqual(state(), (False, False, False))
        with self.assertRaises(NotSaved):
            hub.networks.filed(self.id)
        self.copy()
        self.assertEqual(state(), (True, False, True))
        await hub.rekey.give(self.id, [NORTH])
        self.assertEqual(state(), (True, False, False))
        hub.networks.exported([self.id])
        self.assertEqual(state(), (True, True, False))
        await self.move(1)                                                   # the file just made does not know that
        self.assertEqual(state(), (True, False, False))
        self.copy()
        self.assertEqual(state(), (True, False, True))
        await hub.rekey.check(self.id, 3)                                    # nothing new
        self.assertEqual(state(), (True, False, True))

    async def test_random_steps(self):
        """Whatever happens in whatever order: a lamp that counts as moved is on that key, no key of another network goes, and in the end every lamp
        can be reached."""
        for seed in range(int(os.environ.get("FROM", "0")), int(os.environ.get("SEEDS", "6"))):
            with self.subTest(seed=seed), quick():
                await self.walk(random.Random(seed))
                await self.hub.stop()

    async def walk(self, dice):
        hub = self.home()
        south = hub.rings[SOUTH]
        south.keys, south.lights, south.known = {1: OTHER, 2: KEY}, {8: 1, 1: 2, 3: 2, 4: 2}, {8}
        hub.networks.add("Shed", bytes.fromhex(OTHER), [Lamp(8, "Tool shed", bridge=SOUTH)])
        hub.lamps[8] = OTHER
        hub.tell_ring(SOUTH)
        done, file = [], None

        def look():
            for n in (1, 3, 4):
                if self.change and self.change.arrived(n) and self.hub.lamps[n]:         # None: the user has reset it and then did something else
                    self.assertEqual(self.hub.lamps[n], self.network.key.hex() if self.change.back else self.new, (n, done))
                if self.hub.lamps[n]:
                    self.assertIn(self.hub.lamps[n], {k for r in self.hub.rings.values() for k in r.keys.values()} | {k.hex() for k in self.network.keys}, (n, done))
            self.assertEqual(south.keys[south.of(8)], OTHER, done)
        self.assertEqual(len(hub.networks.all()), 2)

        async def ask(n):
            answer = await self.hub.rekey.check(self.id, n)
            while answer not in ("heard", "other", None):
                bridge = next(b for b in (NORTH, SOUTH) if self.hub.world.bridge_name(b) == answer)
                ring = self.hub.rings[bridge]
                answer = await self.hub.rekey.said(self.id, n, (bridge, n) not in far and ring.keys[ring.of(n)] == self.hub.lamps[n])

        async def step(what):
            nonlocal file
            hub, n, bridge = self.hub, dice.choice((1, 3, 4)), dice.choice((NORTH, SOUTH))
            if self.change is None and what in ("give", "file"):
                hub.networks.new_key(self.id)
                file = self.file()
            elif what == "give":
                await hub.rekey.give(self.id, dice.choice(([NORTH], [SOUTH], [NORTH, SOUTH])))
            elif what == "move":
                hub.mode = dice.choice(("normal", "normal", "normal", "quiet", "wait"))
                hub.rekey.check_move(self.id, n, bridge)
                await self.move(n, bridge)
            elif what == "check":
                await ask(n)
            elif what == "update":
                await hub.rekey.update(self.id, bridge)
            elif what == "offline":
                hub.offline(bridge, bridge not in hub.away)
            elif what == "restart":
                await self.restart()
            elif what == "flashed":                                          # erased, with the key of the configuration
                if self.network.key.hex() == KEY or self.change is None:
                    hub.rings[NORTH], hub.due = Ring({1: self.network.key.hex()}), {}
                    lag, hub.lag = hub.lag, lambda: 0                        # it has started again, and tells everything at once
                    hub.tell_ring(NORTH)
                    hub.lag = lag
            elif what == "forgets":
                hub.rings[NORTH].lights.clear()
                hub.tell_ring(NORTH)
            elif what == "quiet":
                (hub.quiet.discard if n in hub.quiet else hub.quiet.add)(n)
            elif what == "far":
                far.symmetric_difference_update({(bridge, n)})
            elif what == "firmware":
                hub.says_key = not hub.says_key
            elif what == "slow":
                hub.lag = (lambda: 0) if dice.random() < 0.5 else lambda: dice.choice((0, 0, 0.001, 0.004))
            elif what == "trouble":
                count = iter([None] * dice.randrange(12) + [dice.choice(("before", "after"))])
                hub.trouble = lambda call: next(count, None)
            elif what == "turn":
                await hub.rekey.turn(self.id, dice.random() < 0.5)
            elif what == "finish":
                if self.page and not self.page["left"]:                             # nobody is given up in this test
                    await hub.rekey.finish(self.id, [])
            elif what == "file" and self.change:
                file = self.file() if not self.change.fresh else file
            elif what == "import" and file:
                await self.fresh(file)
        far, steps = set(), ("give", "give", "move", "move", "move", "check", "check", "update", "offline", "restart", "flashed", "forgets", "quiet", "far", "firmware",
                             "slow", "trouble", "trouble", "turn", "finish", "file", "import")
        for _ in range(35):
            what = dice.choice(steps)
            done.append(what)
            try:
                await step(what)
            except (pairing.Problem, NotSaved, NotReady, asyncio.TimeoutError, IndexError, KeyError) as err:
                if isinstance(err, KeyError) and err.args[0] not in IDS.values():
                    raise
                done.append(type(err).__name__)
                if self.hub.pairing.session:
                    session = await self.end()
                    await self.hub.pairing.stop(session.id, session.state)
            look()
        # And now somebody brings it to an end.
        far.clear()
        done.append("end")
        hub = await self.restart()
        hub.mode, hub.says_key = "normal", True
        hub.quiet.clear()
        if hub.pairing.session:                                              # one that was cut off
            session = await self.end()
            await hub.pairing.stop(session.id, session.state)
        for b in hub.rings:                                                  # a search that nobody could stop ends after a minute
            hub._set(hub.world.sensors[b]["FastCon pairing"], "off|")
        if self.change is None:
            hub.networks.new_key(self.id)
            self.copy()
        if south is hub.rings[SOUTH] and not {k.hex() for k in self.network.keys} & set(south.keys.values()):
            # It was not chosen in a change that is over. The page said that it only has the old key, until somebody flashes it.
            south.keys, south.active = {1: OTHER, 2: self.network.key.hex()}, 1
            hub.tell_ring(SOUTH)
        if not self.change.ending:
            missing = [b for b in (NORTH, SOUTH) if b not in self.change.bridges]
            if missing and not (self.change.back and self.change.own):       # on the way back nobody else gets the new key
                await hub.rekey.give(self.id, missing)
            for b in list(self.change.bridges):
                await hub.rekey.update(self.id, b)
            for n in (1, 3, 4):
                if hub.lamps[n] and not self.change.arrived(n):
                    await ask(n)
                for _ in range(5):                                           # a search can end before the lamp was seen
                    if not self.change.arrived(n):
                        try:
                            await self.move(n, next(iter(self.change.bridges)))
                        except KeyError:
                            session = await self.end()
                            await self.hub.pairing.stop(session.id, session.state)
                look()
        self.assertEqual(await hub.rekey.finish(self.id, []), {}, done)
        key = self.network.key.hex()
        self.assertEqual({hub.lamps[n] for n in (1, 3, 4)} - {None}, {key}, done)        # one that was only reset is paired like a new one now
        for ring in hub.rings.values():
            self.assertEqual([ring.keys[ring.of(n)] for n in (1, 3, 4)], [key] * 3, done)
        self.assertEqual((set(hub.rings[NORTH].keys.values()), set(south.keys.values())), ({key}, {OTHER, key}), done)


class Preview(Case):
    async def test_the_preview_does_it_too(self):
        """Without bridges and lamps, so that the pages can be looked at."""
        networks = Networks(self.path)
        self.id = networks.add("Garden", bytes.fromhex(KEY), [OAK, PORCH])
        self.hub = hub = hubs.FixtureHub(Store(), fixture(), "garden", networks)
        self.addAsyncCleanup(self.stop)
        hub.rekey.poll = 0.002
        networks.new_key(self.id)
        self.copy()
        await hub.rekey.give(self.id, [NORTH, SOUTH])
        self.assertEqual([b["status"] for b in self.page["bridges"]], ["ready", "ready"])
        with quick():
            self.assertEqual(await hub.rekey.check(self.id, 1), "North bridge")
        await hub.rekey.said(self.id, 1, True)
        self.assertEqual((self.page["lamps"][1], [b["status"] for b in self.page["bridges"]]), ("said", ["ready", "ready"]))
        self.assertEqual(await hub.rekey.finish(self.id, [3]), {})
        self.assertEqual([hub.world.key_ring(b)["keys"] for b in (NORTH, SOUTH)], [[2], [2]])


class Requests(Case):
    async def client(self, hub):
        port = unused_port()
        client = TestClient(TestServer(server.make_app(hub, preview_port=port), port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def ask(self, client, path, status=200, **data):
        answer = await client.post(f"/api/{path}", json=data, headers={"X-Lamp-Page": "1"})
        text = await answer.text()
        self.assertEqual(answer.status, status, text)
        if path not in ("networks/export", "rekey/secret"):
            for key in {k.hex() for k in self.network.keys}:
                self.assertNotIn(key, text)
        data = json.loads(text)
        if "step" in data:                                                   # it takes longer: the end is in the state
            def step():
                return next(s for s in self.hub.view()["steps"] if s["id"] == data["step"])
            await test_addon.until(lambda: not step()["working"])
            data = step().get("answer") or {"error": step()["error"]}
        return answer, data

    async def test_a_step_that_takes_long(self):
        """The answer comes at once, and the end is in the state."""
        hub = await self.begin([NORTH])
        client, go = await self.client(hub), asyncio.Event()
        for error, end in ((None, {"answer": {"done": 1}}), (pairing.Problem("Not now."), {"error": "Not now."}), (NotReady(), {"error": "Home Assistant did not take it. Try again."}),
                           (ZeroDivisionError("a secret"), {"error": "Something went wrong in the app."})):
            async def update(*_):
                await go.wait()
                if error:
                    raise error
            go.clear()
            with mock.patch.object(hub.rekey, "update", update):
                answer = await asyncio.wait_for(client.post("/api/rekey/update", json={"network": self.id, "bridge": NORTH}, headers={"X-Lamp-Page": "1"}), 20)
                step = (await answer.json())["step"]
                self.assertEqual((answer.status, hub.view()["steps"][-1]), (200, {"id": step, "working": True}))
                go.set()
                await test_addon.until(lambda: not hub.view()["steps"][-1]["working"])
            self.assertEqual(hub.view()["steps"][-1], {"id": step, "working": False, **end})
        waits = {"id": "x", "working": True}
        hub.steps = [waits] + [{"id": str(n), "working": False} for n in range(30)]
        go.clear()
        with mock.patch.object(hub.rekey, "update", lambda *_: go.wait()):
            await client.post("/api/rekey/update", json={"network": self.id, "bridge": NORTH}, headers={"X-Lamp-Page": "1"})
            self.assertEqual([s["id"] for s in hub.steps[:-1]], ["x"] + [str(n) for n in range(10, 30)])     # one that works is never dropped
            await hub.stop()                                                 # and the add-on can end
            await asyncio.sleep(0.01)
        self.assertEqual(hub.steps[-1]["error"], "The app was stopped.")

    async def test_the_whole_way(self):
        hub = self.home(lamps=[OAK, PORCH])
        client, network = await self.client(hub), {"network": self.id}
        await self.ask(client, "rekey/secret", 400, **network)
        await self.ask(client, "rekey/start", **network)
        await self.ask(client, "rekey/start", 400, **network)
        await self.ask(client, "rekey/give", 400, **network, bridges=[NORTH])
        await self.ask(client, "rekey/filed", 400, **network)
        await self.ask(client, "networks/export", networks=[self.id], keys=False, password=None)
        self.assertFalse(self.change.backup)                                 # that is no copy
        _, file = await self.ask(client, "networks/export", networks=[self.id], keys=True, password=None)
        self.assertEqual((file["networks"][0]["key"], file["networks"][0]["key_change"]["key"]), (KEY, self.new))
        new = self.new
        self.assertFalse(self.change.backup)                                 # the browser may not have saved it
        await self.ask(client, "rekey/give", 400, **network, bridges=[NORTH])
        await self.ask(client, "rekey/filed", **network)
        for bad in ({}, [], {NORTH: 1}, ["nobody"], [1], [NORTH, NORTH]):
            await self.ask(client, "rekey/give", 400, **network, bridges=bad)
        await self.ask(client, "rekey/give", **network, bridges=[NORTH, SOUTH])
        hub.reset(1)
        _, answer = await self.ask(client, "rekey/move", **network, number=1, bridge=NORTH)
        await test_addon.until(lambda: hub.pairing.session.lamps)
        lamp = hub.view()["pair"]["session"]
        self.assertEqual((lamp["move"], lamp["number"], lamp["name"]), (True, 1, "Oak"))
        await self.ask(client, "pair/join", session=answer["session"], lamp=lamp["lamps"][0]["handle"], number=1, name="Oak", again=True)
        self.assertEqual((await self.end()).state, "done")
        self.assertEqual((await self.ask(client, "rekey/check", **network, number=3))[1], {"answer": "other", "blink": None})
        hub.quiet.add(3)
        with mock.patch.object(hub, "bridge_name", lambda b: "heard"):
            self.assertEqual((await self.ask(client, "rekey/check", **network, number=3))[1], {"answer": None, "blink": "heard"})
        self.assertEqual((await self.ask(client, "rekey/check", **network, number=3))[1], {"answer": None, "blink": "North bridge"})
        await self.ask(client, "rekey/said", 400, **network, number=3, blinked=1)
        self.assertEqual((await self.ask(client, "rekey/said", **network, number=3, blinked=False))[1], {"blink": "BLE Bridge South"})
        self.assertEqual((await self.ask(client, "rekey/said", **network, number=3, blinked=False))[1], {"blink": None})
        await self.ask(client, "rekey/turn", **network, back=True)
        await self.ask(client, "rekey/turn", **network, back=False)
        await self.ask(client, "rekey/update", **network, bridge=SOUTH)
        await self.ask(client, "rekey/leave-out", **network, bridge=SOUTH)
        self.assertEqual(self.page["bridges"][1]["status"], "out")
        await self.ask(client, "rekey/finish", 400, **network, give_up=[])
        hub.store["typed"][self.id] = 1                                       # the old key was typed: the bridges have it, as the change has shown
        self.assertEqual((await self.ask(client, "rekey/finish", **network, give_up=[3]))[1], {"left": []})
        self.assertEqual(hub.store["typed"], {})
        answer, file = await self.ask(client, "rekey/secret", **network)
        self.assertIn(f'\nfastcon_mesh_key: "{new}"\n', file["text"])
        self.assertEqual(answer.headers["Cache-Control"], "no-store")
        self.assertIn("attachment", answer.headers["Content-Disposition"])
        self.assertNotIn("Garden", file["text"])
        self.assertEqual([(f["id"], f["got"]) for f in hub.view()["networks"][0]["flash"]], [(SOUTH, False), (NORTH, True)])
        told = mock.patch.object(hub.removal, "flashed").start()
        self.addCleanup(mock.patch.stopall)
        numbers = dict(self.network.flash)
        for bridge in (NORTH, SOUTH):
            await self.ask(client, "rekey/flashed", **network, bridge=bridge)
        self.assertEqual([c.args for c in told.call_args_list], [(b, numbers[b]) for b in (NORTH, SOUTH)])
        await self.ask(client, "rekey/secret", 400, **network)
        self.assertEqual(hub.rekey.unable(), set())


if __name__ == "__main__":
    unittest.main()
