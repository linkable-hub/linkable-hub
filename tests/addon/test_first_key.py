# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of the first setup of a bridge without a mesh key (first_key.py). Keys, device IDs and lamps are made up."""
import asyncio
import copy
import json
import pathlib
import re
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "addon"))

from aiohttp.test_utils import TestClient, TestServer, unused_port  # noqa: E402

import test_addon                                                   # noqa: E402
from lampui import calls, hub as hubs, pairing, rekey, server       # noqa: E402
from lampui.calls import Call, NotReady, Refused                    # noqa: E402
from lampui.networks import Lamp, Networks, NotSaved                # noqa: E402
from lampui.pairing import Problem                                  # noqa: E402
from lampui.store import Store                                      # noqa: E402
from new_home import EMPTY, NORTH, SOUTH, new_home, says_name                  # noqa: E402

KEY, OTHER = "9f3ac15e", "c4d2817b"
RING = "FastCon key ring"
OAK, GATE, BOTH = (NORTH, "light.oak", "Oak", 1), (SOUTH, "light.gate", "Gate", 4), (NORTH, "light.both", "Both", (1, 2))


class Home(hubs.FixtureHub):
    """trouble(call): "before" or "after": the call times out, and the bridge did not get it, or did. mute: its sensor says nothing new."""
    PAIR_STEP_S = SLOT_RESTART_S = 0.01

    def __init__(self, networks, raw, store=None):
        super().__init__(store or Store(), raw, "garden", networks)
        self.pairing.poll = self.rekey.poll = 0.002
        self.trouble, self.mute, self.seen = (lambda call: None), False, []

    def _set(self, entity, state, **more):
        if not (self.mute and entity == self.world.sensors[NORTH].get(RING)):
            super()._set(entity, state, **more)

    async def _send(self, call):
        trouble = self.trouble(call)
        self.seen.append((call, trouble))
        if isinstance(trouble, Exception):
            raise trouble
        if trouble != "before":
            await super()._send(call)
        if trouble:
            raise asyncio.TimeoutError

    async def _ask_keys(self, call):
        trouble = self.trouble(call)
        if trouble:
            raise asyncio.TimeoutError
        return await super()._ask_keys(call)

    def given(self, bridge=None):
        """The keys that were sent to a bridge, lost ones too."""
        return [c.data for c, _ in self.seen if c.service.endswith("_set_key") and (bridge is None or c.service.startswith(self.world.prefix[bridge]))]

    def ring(self, bridge=NORTH):
        return self.world.states[self.world.sensors[bridge][RING]]["state"]


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for module, name, value in ((rekey, "READ_S", 0.05), (pairing, "START_S", 0.1), (pairing, "SPARE_S", 0.1 - pairing.JOIN_S), (pairing, "GONE_S", 0.1), (pairing, "LIGHT_S", 0.3)):
            patch = mock.patch.object(module, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def home(self, bridges=(NORTH,), networks=None, store=None, **how):
        hub = Home(networks or Networks(self.folder / "networks.json"), new_home(test_addon.FIXTURE, bridges, **how), store or Store(self.folder / "settings.json"))
        self.addAsyncCleanup(hub.stop)
        return hub

    def again(self, old, **how):
        """The add-on starts again, from its files. The bridges go on as they are."""
        store, raw = Store(self.folder / "settings.json"), new_home(test_addon.FIXTURE, tuple(old.world.sensors), **how)
        raw["settings"] = copy.deepcopy(store.data)                          # a fixture brings its own
        hub = Home(Networks(self.folder / "networks.json"), raw, store)
        self.addAsyncCleanup(hub.stop)
        hub.keys, hub.key_lights = old.keys, old.key_lights
        for b in old.world.sensors:
            hub._set(hub.world.sensors[b][RING], old.ring(b))
        return hub

    def key(self, hub, network_id):
        return hub.networks.get(network_id).key.hex()

    async def refused(self, hub, text, bridge=NORTH, network=None, kind=Problem):
        before = len(hub.seen)
        with self.assertRaisesRegex(kind, text):
            await hub.first_key.give(bridge, network)
        self.assertEqual(len(hub.seen), before)
        self.assertIsNone(hub.first_key.permit)
        self.assertIsNone(hub.first_key.using)


class Giving(Case):
    async def test_a_new_network(self):
        hub = self.home()
        self.assertEqual(hub.view()["setups"], {NORTH: {"again": False}})
        self.assertTrue(hub.view()["bridges"][0]["noKey"])
        self.assertEqual(hub.view()["askKeys"], [])                       # nothing to get from it
        saved = []
        hub.trouble = lambda call: saved.append((Networks(self.folder / "networks.json").all(), json.loads((self.folder / "settings.json").read_text())["first"]))
        with self.assertLogs("lampui", "INFO") as logs:
            made = await hub.first_key.give(NORTH, None)
        key = self.key(hub, made)
        self.assertRegex(key, r"^(?!0{8})[0-9a-f]{8}$")
        self.assertEqual([c.data for c in hub.sent if "set_key" in c.service], [{"kvno": 1, "key_hex": key, "make_active": True}])
        self.assertEqual(([n.key.hex() for n in saved[0][0]], saved[0][1]), ([key], {NORTH: {"network": made, "has": False, "made": [made]}}))      # saved before it was sent
        self.assertEqual([n.name for n in hub.networks.all()], ["Home"])
        self.assertEqual(hub.view()["setups"], {})
        self.assertFalse(hub.view()["bridges"][0]["noKey"])
        self.assertTrue(hub.ring().startswith("active=1 keys=1 "))
        self.assertEqual(hub.view()["askKeys"], [])                       # the key is saved
        self.assertTrue(hub.first_key.has(NORTH))
        self.assertNotIn(key, json.dumps(hub.view()) + "".join(logs.output) + repr(hub.first_key.__dict__) + json.dumps(hub.store.data))
        await self.refused(hub, "has a key already")

    async def test_two_bridges_one_network(self):
        hub = self.home((NORTH, SOUTH))
        made = await hub.first_key.give(NORTH, None)
        self.assertEqual(hub.view()["setups"], {SOUTH: {"again": False}})
        self.assertEqual(await hub.first_key.give(SOUTH, made), made)
        self.assertEqual(hub.given(NORTH), hub.given(SOUTH))
        self.assertEqual(len(hub.networks.all()), 1)

    async def test_which_network(self):
        hub = self.home()
        bare = hub.networks.add("Porch", None, [Lamp(3, "Porch")])
        await self.refused(hub, "not saved", network=bare)
        await self.refused(hub, "is gone", network="01234567")
        self.assertEqual(hub.store["first"], {})
        garden = hub.networks.add("Garden", bytes.fromhex(KEY), [Lamp(1, "Oak")])
        await hub.first_key.give(NORTH, garden)
        self.assertEqual([d["key_hex"] for d in hub.given()], [KEY])
        self.assertEqual(hub.networks.get(garden).lamps, (Lamp(1, "Oak"),))

    async def test_each_new_key_is_another_one(self):
        hub = self.home((NORTH, SOUTH))
        with mock.patch("lampui.networks.secrets.token_bytes", side_effect=[bytes(4), bytes.fromhex(KEY), b"\1" * 4, bytes.fromhex(KEY), bytes.fromhex(OTHER), b"\2" * 4]):
            self.assertEqual([self.key(hub, await hub.first_key.give(b, None)) for b in (NORTH, SOUTH)], [KEY, OTHER])
        self.assertEqual([n.name for n in hub.networks.all()], ["Home", "Home 2"])

    async def test_a_name_that_is_taken(self):
        hub = self.home()
        for name in ("HOME", "Home 2"):
            hub.networks.add(name, None, [])
        self.assertEqual(hub.networks.get(await hub.first_key.give(NORTH, None)).name, "Home 3")

    async def test_what_is_lost_on_the_way(self):
        """Whatever is lost, and also after a restart of the add-on: the same key, and one network."""
        ask = lambda call: call.service.endswith("get_keys")                                                                        # noqa: E731
        for lost in (lambda call: not ask(call) and "before", lambda call: not ask(call) and "after", lambda call: ask(call)):
            for restart in (False, True):
                (self.folder / "networks.json").unlink(missing_ok=True)
                (self.folder / "settings.json").unlink(missing_ok=True)
                hub = self.home()
                hub.trouble, hub.mute = lost, lost(Call("esphome", "x_set_key", {})) == "after"
                with self.assertRaisesRegex(Problem, "No answer yet"):
                    await hub.first_key.give(NORTH, None)
                hub.mute = False
                if hub.keys.get(NORTH):                                      # the sensor says it after all
                    hub._set(hub.world.sensors[NORTH][RING], "active=1 keys=1 lights=00000000")
                self.assertEqual(hub.view()["setups"], {NORTH: {"again": True}})
                self.assertFalse(hub.first_key.has(NORTH))
                sent = hub.given()
                hub = self.again(hub) if restart else hub
                hub.trouble = lambda call: None
                self.assertEqual(hub.view()["setups"], {NORTH: {"again": True}})
                made = await hub.first_key.give(NORTH, None)
                self.assertEqual({d["key_hex"] for d in sent + hub.given()}, {self.key(hub, made)})
                self.assertEqual(len(hub.networks.all()), 1)
                self.assertEqual(hub.view()["setups"], {})
                self.assertTrue(hub.first_key.has(NORTH))

    async def test_the_bridge_loses_it(self):
        """It restarts before it has stored the key: it says again that it has none."""
        hub = self.home()
        made = await hub.first_key.give(NORTH, None)
        hub.keys.clear()
        hub._set(hub.world.sensors[NORTH][RING], EMPTY)
        self.assertEqual(hub.view()["setups"], {NORTH: {"again": False}})     # the user may choose, and the network is on offer
        await hub.first_key.give(NORTH, made)
        self.assertEqual(len({d["key_hex"] for d in hub.given()}), 1)

    async def test_another_key_by_now(self):
        """Somebody else was faster. The bridge keeps that key."""
        for before in (True, False):
            hub = self.home(networks=Networks())
            garden = hub.networks.add("Garden", bytes.fromhex(KEY), [])

            def faster(call):
                if "set_key" in call.service:
                    hub.keys[NORTH] = {1: OTHER}
                    hub._set(hub.world.sensors[NORTH][RING], "active=1 keys=1 lights=00000000")
                    return before and "before"
            hub.trouble = faster
            with self.assertRaisesRegex(Problem, "another key by now, and keeps it"):
                await hub.first_key.give(NORTH, garden)
            self.assertEqual(hub.keys[NORTH], {1: OTHER})
            self.assertEqual((hub.view()["setups"], hub.store["first"]), ({}, {}))
            self.assertEqual([b["id"] for b in hub.view()["askKeys"]], [NORTH])       # "Get the key" is there for it
            await self.refused(hub, "has a key already")
            self.assertFalse(hub.first_key.has(NORTH))

    async def test_a_try_goes_on_with_its_own_network(self):
        hub = self.home()
        garden = hub.networks.add("Garden", bytes.fromhex(KEY), [])
        hub.trouble = lambda call: "before"
        with self.assertRaises(Problem):
            await hub.first_key.give(NORTH, None)
        await self.refused(hub, "is to get the key of", network=garden)
        made = hub.store["first"][NORTH]["network"]
        hub.networks.delete(made)                                            # the user removed it: a fresh start
        self.assertEqual(hub.view()["setups"], {NORTH: {"again": False}})
        hub.trouble = lambda call: None
        self.assertEqual(await hub.first_key.give(NORTH, garden), garden)

    async def test_nothing_was_sent(self):
        """Then the user may choose again, but a new network stays the one for this bridge."""
        hub = self.home()
        garden = hub.networks.add("Garden", bytes.fromhex(KEY), [])
        hub.trouble = lambda call: calls.NotTaken()
        with self.assertRaises(calls.NotTaken):
            await hub.first_key.give(NORTH, garden)
        self.assertEqual(hub.view()["setups"], {NORTH: {"again": False}})
        for _ in range(2):
            with self.assertRaises(calls.NotTaken):
                await hub.first_key.give(NORTH, None)
        self.assertEqual(len(hub.networks.all()), 2)
        self.assertEqual(hub.view()["setups"], {NORTH: {"again": True}})

    async def test_it_can_not_be_saved(self):
        hub = self.home()
        with mock.patch("os.replace", side_effect=OSError):
            await self.refused(hub, "", kind=Exception)
        hub = self.home(networks=Networks())
        with mock.patch.object(hub.store, "save", return_value=False):
            await self.refused(hub, "bridge got nothing", kind=NotSaved)
        self.assertEqual(hub.store["first"], {})

    async def test_when_it_is_refused(self):
        def missing(action):
            return lambda raw: raw["esphome_services"].pop(f"ble_bridge_north_fastcon_{action}")

        def sensor(state):
            return lambda raw: next(s for s in raw["states"] if s["entity_id"] == "sensor.north_ring").update(state=state)
        for change, text in ((missing("set_key"), "actions are not known"), (missing("get_keys"), "actions are not known"), (sensor("active=1 keys=1,2 lights=0badc0de"), "has a key already"),
                             (sensor("unknown"), "does not say yet"), (lambda raw: [s.update(state="unavailable") for s in raw["states"]], "offline|does not say")):
            raw = new_home(test_addon.FIXTURE)
            change(raw)
            hub = Home(Networks(), raw)
            await self.refused(hub, text)
            self.assertEqual(hub.networks.all(), [])
        hub = self.home((NORTH, SOUTH))
        await self.refused(hub, "isn't connected", bridge="dev-gone")
        hub.start_over.remove(NORTH)
        await self.refused(hub, "isn't connected|not added")
        self.assertNotIn(NORTH, hub.view()["setups"])
        garden = hub.networks.add("Garden", bytes.fromhex(KEY), [])
        hub.networks.new_key(garden)
        await self.refused(hub, "is being changed", bridge=SOUTH)

    async def test_two_taps_and_what_waits_for_it(self):
        hub = self.home((NORTH, SOUTH))
        hold, real = asyncio.Event(), hub._ask_keys

        async def slow(call):
            await hold.wait()
            return await real(call)
        hub._ask_keys = slow
        first = asyncio.create_task(hub.first_key.give(NORTH, None))
        await test_addon.until(lambda: hub.given())
        for bridge in (NORTH, SOUTH):
            with self.assertRaisesRegex(Problem, "already"):
                await hub.first_key.give(bridge, None)
        self.assertEqual(hub.start_over.problem(), "A bridge is being set up. Wait for that.")
        with self.assertRaisesRegex(NotSaved, "being set up"):
            hub.start_over.remove(NORTH)
        hold.set()
        await first
        self.assertIsNone(hub.start_over.problem())
        hub.start_over.remove(NORTH)
        self.assertEqual(len(hub.networks.all()), 1)


class WhoseActions(Case):
    """Home Assistant puts the name in ESPHome before the actions, and shows the friendly name. The bridge tells the first one itself, or the user does."""
    OLD = "old_board"            # actions of a bridge that is gone

    def named(self, *names, told=True, old=True, **how):
        raw = new_home(test_addon.FIXTURE, tuple((NORTH, SOUTH)[:len(names)]), says=False, **how)
        for device, name in zip(raw["devices"], names):
            device["name"] = name
        if told:
            for device in raw["devices"]:
                says_name(raw, device["id"], f"ble-bridge-{device['id'][4:]}")
        if old:
            raw["esphome_services"].update({s.replace("ble_bridge_north", self.OLD): {} for s in [*raw["esphome_services"]] if "north" in s})
        return raw

    def made(self, raw, store=None):
        hub = Home(Networks(), raw, store or Store())
        self.addAsyncCleanup(hub.stop)
        return hub

    def bridge(self, hub, device=NORTH):
        return next(b for b in hub.view()["bridges"] if b["id"] == device)

    async def test_set_up_without_a_choice(self):
        hub = self.made(self.named("First key test"))
        self.assertEqual((self.bridge(hub)["actions"], self.bridge(hub)["freeActions"], hub.world.free_prefixes), ("ble_bridge_north", [], [self.OLD]))
        await hub.first_key.give(NORTH, None)
        self.assertEqual({c.service.partition("_fastcon")[0] for c, _ in hub.seen}, {"ble_bridge_north"})

    async def test_it_says_more_than_any_other_name(self):
        """Two bridges called like each other, and a choice by hand that was wrong: each has what it says itself."""
        raw = self.named("BLE Bridge South", "BLE Bridge North")
        raw["settings"]["prefixes"] = {NORTH: self.OLD, SOUTH: "ble_bridge_north"}
        self.assertEqual(self.made(raw).world.prefix, {NORTH: "ble_bridge_north", SOUTH: "ble_bridge_south"})

    async def test_only_one_of_them_says_it(self):
        """The other has older firmware. It never gets what is somebody else's, neither by its name nor by a choice."""
        for prefixes in ({}, {SOUTH: "ble_bridge_north"}):
            raw = self.named("Hall", "BLE Bridge North", told=False, old=False)
            says_name(raw, NORTH, "ble-bridge-north")
            raw["settings"]["prefixes"] = prefixes
            hub = self.made(raw)
            self.assertEqual(hub.world.prefix, {NORTH: "ble_bridge_north"})
            self.assertEqual(self.bridge(hub, SOUTH)["freeActions"], ["ble_bridge_south"])

    async def test_two_say_the_same(self):
        raw = self.named("Hall", "Porch", told=False)
        for device in (NORTH, SOUTH):
            says_name(raw, device, "ble-bridge-north")
        hub = self.made(raw)
        self.assertEqual((hub.world.prefix, hub.world.free_prefixes), ({}, ["ble_bridge_south", self.OLD]))
        self.assertEqual((self.bridge(hub)["freeActions"], self.bridge(hub)["sameName"]), ([], True))
        await self.refused(hub, "Two bridges have this name in ESPHome")
        self.assertFalse(self.bridge(self.made(self.named("Hall", "Porch")))["sameName"])
        self.assertFalse(self.bridge(self.made(self.named("Hall", "Porch", told=False)))["sameName"])

    async def test_its_actions_are_not_there_yet(self):
        raw = self.named("Hall")
        raw["esphome_services"] = {s: {} for s in raw["esphome_services"] if s.startswith(self.OLD)}
        hub = self.made(raw)
        self.assertEqual((hub.world.prefix, self.bridge(hub)["freeActions"]), ({}, []))           # the others are surely not its own
        with self.assertRaisesRegex(Problem, "not known yet"):
            await hub.first_key.give(NORTH, None)

    async def test_when_it_says_so_later(self):
        for nothing in (None, "unknown", "unavailable", "", "no name!"):
            raw = self.named("Hall", told=False)
            sensor = says_name(raw, NORTH, nothing)
            raw["settings"]["prefixes"] = {NORTH: self.OLD}
            hub = self.made(raw)
            self.assertEqual((hub.world.prefix, hub.store["nodes"]), ({NORTH: self.OLD}, {}), nothing)
            hub.world.states.setdefault(sensor, {"entity_id": sensor, "state": "unknown", "attributes": {}})
            hub._set(sensor, "ble-bridge-north")
            self.assertEqual((hub.world.prefix, hub.store["nodes"]), ({NORTH: "ble_bridge_north"}, {NORTH: "ble_bridge_north"}), nothing)

    async def test_offline_and_renamed(self):
        store, raw = Store(), self.named("Hall")
        raw["settings"] = {}
        hub = self.made(raw, store)
        sensor = next(iter(hub.world.node_sensors))
        for state in ("unavailable", "unknown"):
            hub._set(sensor, state)
            hub.see_again()
            self.assertEqual(hub.world.prefix, {NORTH: "ble_bridge_north"})
        next(s for s in raw["states"] if s["entity_id"] == sensor)["state"] = "unavailable"
        raw["settings"] = copy.deepcopy(store.data)
        again = self.made(raw)                                                                      # after a restart of the add-on
        self.assertEqual(again.world.prefix, {NORTH: "ble_bridge_north"})
        again._set(sensor, "old-board")                                                             # flashed with another name
        self.assertEqual(again.world.prefix, {NORTH: self.OLD})
        again.registry = (again.registry[0], [e for e in again.registry[1] if e["entity_id"] != sensor], *again.registry[2:])      # older firmware again
        again.see_again()
        self.assertEqual((again.world.prefix, again.store["nodes"]), ({}, {}))

    async def test_an_old_name_that_another_bridge_has_now(self):
        """North is offline. South was flashed with the name that North had."""
        raw = self.named("Hall", "Porch", told=False)
        says_name(raw, NORTH, "unavailable")
        says_name(raw, SOUTH, "ble-bridge-north")
        raw["settings"]["nodes"] = {NORTH: "ble_bridge_north"}
        self.assertEqual(self.made(raw).world.prefix, {SOUTH: "ble_bridge_north"})

    async def test_older_firmware(self):
        """As before: by its name, or as chosen. Two with one name have to be told apart by the user."""
        self.assertEqual(self.made(self.named("BLE Bridge North", "Porch", told=False)).world.prefix, {NORTH: "ble_bridge_north"})
        raw = self.named("Hall", told=False)
        self.assertEqual(self.bridge(self.made(raw))["freeActions"], ["ble_bridge_north", self.OLD])                 # one is as likely as the other
        raw["settings"]["prefixes"] = {NORTH: "ble_bridge_north"}
        self.assertEqual(self.made(raw).world.prefix, {NORTH: "ble_bridge_north"})
        twins = self.named("BLE Bridge North", "BLE Bridge North", told=False)
        self.assertEqual(self.made(twins).world.prefix, {})
        twins["settings"]["prefixes"] = {SOUTH: "ble_bridge_south"}
        self.assertEqual(self.made(twins).world.prefix, {SOUTH: "ble_bridge_south"})
        twins["settings"]["prefixes"] = {SOUTH: self.OLD, NORTH: self.OLD}
        self.assertEqual(self.made(twins).world.prefix, {})

    async def test_an_old_choice_of_a_bridge_that_says_its_name(self):
        """It counts no more, so the other bridge may have it."""
        raw = self.named("Hall", "Porch", told=False)
        says_name(raw, NORTH, "ble-bridge-north")
        raw["settings"]["prefixes"] = {NORTH: self.OLD, SOUTH: self.OLD}
        self.assertEqual(self.made(raw).world.prefix, {NORTH: "ble_bridge_north", SOUTH: self.OLD})

    async def test_another_device_called_like_it(self):
        """It has none of the sensors of a bridge. The bridge with that name, or that the user chose it for, comes first."""
        for name, other, prefixes, prefix in (("BLE Bridge North", "BLE Bridge North", {}, "ble_bridge_north"), ("Hall", "Old board", {NORTH: self.OLD}, self.OLD)):
            raw = self.named(name, told=False)
            raw["devices"].append({"id": "dev-plug", "name": other})
            raw["entities"].append({"entity_id": "switch.plug", "original_name": "Plug", "device_id": "dev-plug", "platform": "esphome"})
            raw["settings"]["prefixes"] = prefixes
            self.assertEqual(self.made(raw).world.prefix, {NORTH: prefix})

    async def test_an_import_knows_it_offline_too(self):
        raw = self.named("Hall", told=False)
        says_name(raw, NORTH, "unavailable")
        raw["settings"]["nodes"] = {NORTH: "ble_bridge_north"}
        self.assertEqual(self.made(raw).start_over._everything().prefix, {NORTH: "ble_bridge_north"})

    async def test_a_lamp_called_like_a_bridge(self):
        raw = self.named("Hall", told=False, old=False)
        raw["devices"].append({"id": "dev-lamp", "name": "BLE Bridge North", "via_device_id": NORTH})
        raw["entities"].append({"entity_id": "light.lamp", "platform": "esphome", "device_id": "dev-lamp", "original_name": None, "unique_id": "x/7/light/"})
        hub = self.made(raw)
        self.assertEqual((hub.world.prefix, [*hub.world.bridges]), ({}, [NORTH]))

    async def test_one_that_is_not_added(self):
        raw = self.named("Hall", "Porch", old=False)
        raw["settings"]["bridges"] = {NORTH: "added", SOUTH: "removed"}
        hub = self.made(raw)
        self.assertEqual((hub.world.prefix, hub.world.free_prefixes), ({NORTH: "ble_bridge_north"}, []))

    async def choose(self, hub, actions):
        client = TestClient(TestServer(server.make_app(hub, port := unused_port()), port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return (await client.post("/api/bridge", json={"bridge": NORTH, "actions": actions}, headers={"X-Lamp-Page": "1"})).status

    async def test_chosen_by_hand(self):
        raw = self.named("Hall", told=False)
        hub = self.made(raw)
        self.assertEqual(hub.pairing.bridge_problem(NORTH), "nokey")                                # "Set up" comes first
        self.assertEqual(await self.choose(hub, "ble_bridge_north"), 200)
        await hub.first_key.give(NORTH, None)
        self.assertEqual(hub.store["prefixes"], {NORTH: "ble_bridge_north"})
        self.assertEqual(len(hub.given()), 1)
        raw = self.named("Hall")
        raw["esphome_services"] = {s: {} for s in raw["esphome_services"] if s.startswith(self.OLD)}
        self.assertEqual(await self.choose(self.made(raw), self.OLD), 400)                          # it has said which are its own

    async def test_a_wrong_choice_gets_no_key(self):
        """The actions are those of another bridge: that one has a key, or does not answer."""
        answer = {"keys": [{"number": 1, "key": OTHER, "lamps": []}], "placeholder": False}
        for says, problem in ((answer, "another bridge"), (hubs.NotTaken(), "No answer under that name"), (asyncio.TimeoutError(), "No answer under that name"), (NotReady(), "No connection")):
            hub = self.made(self.named("Hall", told=False))
            hub.store["prefixes"][NORTH] = self.OLD
            hub.see_again()

            async def ask(call, says=says):
                self.assertEqual(call.service, f"{self.OLD}_fastcon_get_keys")
                if isinstance(says, Exception):
                    raise says
                return says
            hub._ask_keys = ask
            with self.assertRaisesRegex(Problem, problem):
                await hub.first_key.give(NORTH, None)
            self.assertEqual((hub.given(), hub.networks.all(), hub.store["first"]), ([], [], {}))
            lost = problem != "No connection"
            self.assertEqual((hub.store["prefixes"], hub.view()["bridges"][0]["actions"]), ({}, None) if lost else ({NORTH: self.OLD}, self.OLD))

    async def test_a_second_try_after_a_choice(self):
        """The bridge has the key already, and its sensor does not say so yet."""
        hub = self.made(self.named("Hall", told=False))
        hub.store["prefixes"][NORTH] = "ble_bridge_north"
        hub.see_again()
        hub.mute = True
        with self.assertRaises(Problem):
            await hub.first_key.give(NORTH, None)
        hub.mute, key = False, hub.seen[0][0].data["key_hex"]
        self.assertEqual(hub.keys[NORTH], {1: key})
        self.assertEqual((hub.store["prefixes"], self.bridge(hub)["freeActions"]), ({}, ["ble_bridge_north", self.OLD]))      # it may have been wrong
        self.assertEqual(await self.choose(hub, "ble_bridge_north"), 200)
        await hub.first_key.give(NORTH, None)
        self.assertEqual({d["key_hex"] for d in hub.given()}, {key})
        self.assertTrue(hub.first_key.has(NORTH))

    async def test_another_bridge_without_a_key(self):
        """North has older firmware. By a wrong choice or by its name, its actions are South's: the key would go there, and North would never answer."""
        def offline(raw):
            next(s for s in raw["states"] if s["entity_id"] == "sensor.south_ring")["state"] = "unavailable"

        def switched_off(raw):
            next(e for e in raw["entities"] if e["entity_id"] == "sensor.south_ring")["disabled_by"] = "user"
            raw["states"] = [s for s in raw["states"] if s["entity_id"] != "sensor.south_ring"]

        def not_added(raw):
            raw["settings"]["bridges"] = {NORTH: "added", SOUTH: "removed"}
        for name, chosen in (("Hall", {NORTH: "ble_bridge_south"}), ("BLE Bridge South", {})):
            for change in (lambda raw: None, offline, switched_off, not_added):
                raw = self.named(name, "Porch", told=False)
                raw["settings"]["prefixes"] = chosen
                change(raw)
                hub = self.made(raw)
                self.assertEqual(hub.world.prefix[NORTH], "ble_bridge_south")
                await self.refused(hub, "Update this bridge's firmware first")
                self.assertEqual((hub.networks.all(), hub.store["first"]), ([], {}))
            says_name(raw, NORTH, "ble-bridge-north")                                              # after the update
            hub = self.made(raw)
            await hub.first_key.give(NORTH, None)
            self.assertEqual((len(hub.given(NORTH)), len(hub.given())), (1, 1))

    async def test_another_bridge_that_is_no_question(self):
        """It says its name, or that it has a key. Then North with older firmware can be set up, if the actions are not those of that one."""
        def keyed(hub):
            hub.keys[SOUTH] = {1: OTHER}
            hub._set(hub.world.sensors[SOUTH][RING], "active=1 keys=1 lights=00000000")
        for says in (True, False):
            raw = self.named("BLE Bridge North", "Porch", told=False)
            if says:
                says_name(raw, SOUTH, "ble-bridge-south")
            hub = self.made(raw)
            if not says:
                keyed(hub)
            await hub.first_key.give(NORTH, None)
            self.assertEqual((len(hub.given(NORTH)), len(hub.given())), (1, 1))
        for name, chosen, text in (("Hall", {NORTH: "ble_bridge_south"}, "Choose again"), ("BLE Bridge South", {}, "Update this bridge's firmware first")):
            raw = self.named(name, "Porch", told=False)
            raw["settings"]["prefixes"] = chosen
            hub = self.made(raw)
            keyed(hub)
            hub._ask_keys = mock.AsyncMock(return_value={"keys": [{"number": 1, "key": OTHER, "lamps": []}], "placeholder": False})
            await self.refused(hub, "belongs to another bridge.*" + text)

    async def test_it_only_has_to_be_confirmed(self):
        """The bridge says by now that it has the key of the try before. Nothing is sent any more, so another bridge does not matter."""
        raw = self.named("BLE Bridge North", "Porch", told=False)
        says_name(raw, SOUTH, "ble-bridge-south")
        hub = self.made(raw)
        hub.mute = True
        with self.assertRaises(Problem):
            await hub.first_key.give(NORTH, None)
        hub.mute = False
        hub._set(hub.world.sensors[NORTH][RING], "active=1 keys=1 lights=00000000")
        hub.world.nodes.clear()
        await hub.first_key.give(NORTH, None)
        self.assertEqual((len(hub.given()), hub.first_key.has(NORTH)), (1, True))

    async def test_no_answer_under_its_name(self):
        hub = self.made(self.named("BLE Bridge North", told=False))
        hub.trouble = lambda call: "before"
        await self.refused(hub, "No answer. Nothing changed")
        hub.trouble = lambda call: None
        await hub.first_key.give(NORTH, None)

    async def test_it_can_be_chosen_again(self):
        """Nobody here knows the bridge that got the key. North has none, and says so still."""
        hub, ask = self.made(self.named("Hall", told=False)), None
        self.assertEqual(await self.choose(hub, self.OLD), 200)
        ask = hub._ask_keys

        async def nobody(call):
            return {"keys": [], "placeholder": False}
        hub._ask_keys = nobody
        hub.trouble = lambda call: "before"
        with self.assertRaisesRegex(Problem, "the key stays the same"):
            await hub.first_key.give(NORTH, None)
        key = hub.seen[0][0].data["key_hex"]
        hub._ask_keys, hub.trouble = ask, lambda call: None
        self.assertEqual(hub.view()["setups"], {NORTH: {"again": True}})
        self.assertEqual(await self.choose(hub, "ble_bridge_north"), 200)
        await hub.first_key.give(NORTH, None)
        self.assertEqual([(c.service, c.data["key_hex"]) for c, _ in hub.seen], [(f"{p}_fastcon_set_key", key) for p in (self.OLD, "ble_bridge_north")])

    async def test_no_proof_after_a_choice(self):
        """The bridge says that it has a key, but under this name nobody tells which."""
        hub = self.made(self.named("Hall", told=False))
        self.assertEqual(await self.choose(hub, "ble_bridge_north"), 200)
        ask = hub._ask_keys

        async def once(call):
            if hub.seen:
                raise asyncio.TimeoutError
            return await ask(call)
        hub._ask_keys = once
        with self.assertRaisesRegex(Problem, "the key stays the same"):
            await hub.first_key.give(NORTH, None)
        self.assertEqual(hub.store["prefixes"], {})

    async def test_what_it_says_needs_no_check(self):
        """Also with an old choice that says the same: nobody is asked before, and the choice stays."""
        raw = self.named("Hall")
        raw["settings"]["prefixes"] = {NORTH: "ble_bridge_north"}
        hub, asked = self.made(raw), []
        ask = hub._ask_keys

        async def watch(call):
            asked.append(len(hub.seen))
            return await ask(call)
        hub._ask_keys = watch
        await hub.first_key.give(NORTH, None)
        self.assertEqual(asked, [1])                                                                # only after the key was sent
        hub = self.made(raw)
        hub.trouble = lambda call: "before"
        with self.assertRaises(Problem):
            await hub.first_key.give(NORTH, None)
        self.assertEqual(hub.store["prefixes"], {NORTH: "ble_bridge_north"})

    def test_the_name_in_both_places(self):
        """The firmware's sensor is found by its name."""
        source = (HERE.parent.parent / "components/linkable_firmware/__init__.py").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r'^NODE = "(.+)"$', source, re.M), [hubs.world.NODE])


class AllowList(Case):
    """No new action: fastcon_set_key once more, as the first key of a bridge that says it has none."""
    def call(self, hub, side="north", **data):
        return Call("esphome", f"ble_bridge_{side}_fastcon_set_key", {"kvno": 1, "key_hex": KEY, "make_active": True, **data})

    async def test_only_that_call(self):
        hub = self.home((NORTH, SOUTH))
        good = self.call(hub)
        with self.assertRaises(Refused):
            await hub.call(good)                                             # nobody asked for it
        hub.first_key.permit = NORTH, good
        for wrong in (self.call(hub, key_hex=OTHER), self.call(hub, kvno=2), self.call(hub, make_active=False), self.call(hub, "south"), self.call(hub, more=1),
                      Call("esphome", "ble_bridge_north_fastcon_use_key", {"kvno": 1}), Call("esphome", "ble_bridge_north_fastcon_forget_key", {"kvno": 1})):
            with self.assertRaises(Refused, msg=wrong.data):
                await hub.call(wrong)
        for bad in ({"kvno": 2}, {"make_active": False}, {"key_hex": "00000000"}, {"key_hex": KEY.upper()}):      # not even if the add-on wanted it
            hub.first_key.permit = NORTH, self.call(hub, **bad)
            with self.assertRaises(Refused, msg=bad):
                await hub.call(hub.first_key.permit[1])
        self.assertEqual(hub.seen, [])
        hub.first_key.permit = NORTH, good
        await hub.call(good)
        with self.assertRaises(Refused):                                     # it has a key now
            await hub.call(good)
        self.assertEqual(hub.given(), [good.data])

    async def test_it_does_not_open_the_other_actions(self):
        hub = self.home()
        for action in calls.KEY_ACTIONS:
            if action != calls.SET_KEY:
                call = Call("esphome", f"ble_bridge_north_{action}", {"kvno": 1})
                hub.first_key.permit = NORTH, call
                with self.assertRaises(Refused, msg=action):
                    await hub.call(call)


class WithoutKey(Case):
    """What is not offered on such a bridge, and what is refused if somebody asks for it all the same."""
    async def test_lights(self):
        hub = self.home((NORTH, SOUTH), lights=(OAK, GATE, BOTH))
        view = hub.view()
        self.assertEqual({l["id"]: l["reach"] for l in view["lamps"]}, {"light.oak": "nokey", "light.gate": "nokey", "light.both": "nokey"})
        self.assertEqual({l["askProblem"] for l in view["lamps"] if l["id"] != "light.both"}, {"nokey"})
        for lamps in (["light.oak"], ["light.both"], ["light.oak", "light.gate"]):
            with self.assertRaisesRegex(Problem, "no network yet"):
                await hub.set_lights(lamps, {"on": False})
        with self.assertRaisesRegex(Problem, "no network yet"):
            await hub.start_effect(["light.oak"], "r_jump", "Jump", 50)
        self.assertEqual(hub.seen, [])
        await hub.first_key.give(SOUTH, None)
        del hub.seen[:]
        await hub.set_lights(["light.oak", "light.gate"], {"on": False})
        await test_addon.until(lambda: hub.seen)
        self.assertNotIn("light.oak", str(hub.seen))
        self.assertEqual({l["id"]: l["reach"] for l in hub.view()["lamps"]}, {"light.oak": "nokey", "light.both": "nokey", "light.gate": "ok"})

    async def test_an_old_firmware_is_as_before(self):
        raw = new_home(test_addon.FIXTURE, lights=(OAK,))
        raw["states"] = [s for s in raw["states"] if s["entity_id"] != "sensor.north_ring"]
        hub = Home(Networks(), raw)
        self.assertEqual((hub.view()["setups"], hub.view()["bridges"][0]["noKey"], hub.view()["lamps"][0]["reach"]), ({}, False, "ok"))
        await hub.set_lights(["light.oak"], {"on": False})

    async def test_pairing_offers_and_keys(self):
        hub = self.home()
        self.assertEqual(hub.view()["pair"]["bridges"][0]["problem"], "nokey")
        with self.assertRaisesRegex(Problem, "Set it up first"):
            hub.pairing.search(NORTH, None, 1, "Garden")
        self.assertFalse(hub.offers.able(NORTH))
        with self.assertRaisesRegex(Problem, "Set it up first"):
            await hub.bridge_keys.take(NORTH, {})
        garden = hub.networks.add("Garden", bytes.fromhex(KEY), [Lamp(1, "Oak", bridge=NORTH)])
        self.assertEqual([(b["problem"], b["keeps"]) for b in hub.view()["keyBridges"]], [("nokey", False)])
        hub.networks.new_key(garden)
        hub.networks.exported([garden])
        hub.networks.filed(garden)
        with self.assertRaisesRegex(Problem, "no network yet"):
            await hub.rekey.give(garden, [NORTH])
        self.assertEqual(hub.seen, [])

    async def test_shows(self):
        raw = new_home(test_addon.FIXTURE, (NORTH, SOUTH))
        raw["script_services"] = {"garden_show": {}}
        hub = Home(Networks(), raw)
        rows = hub.view()["shows"]
        self.assertTrue(rows)
        self.assertEqual({(r["why"], r["usable"]) for r in rows}, {("nokey", False)})
        await hub.first_key.give(NORTH, None)
        self.assertEqual({r["why"] for r in hub.view()["shows"]}, {None})


class After(Case):
    """The key is like any other."""
    async def test_a_lamp_without_a_flash(self):
        hub = self.home()
        made = await hub.first_key.give(NORTH, None)
        self.assertIsNone(hub.view()["pair"]["bridges"][0]["problem"])
        session = hub.pairing.search(NORTH, made, 1)
        await test_addon.until(lambda: session.lamps)
        device = next(iter(session.lamps))
        hub.pairing.join(session.id, session.lamps[device][0], 1, "Oak", False)
        await test_addon.until(lambda: session.state == "done")
        self.assertEqual([(l.number, l.name) for l in hub.networks.get(made).lamps], [(1, "Oak")])
        await test_addon.until(lambda: hub.view()["lamps"])
        self.assertEqual([l["name"] for l in hub.view()["lamps"]], ["Oak"])
        self.assertEqual({re.sub(r".*fastcon_", "", c.service) for c, _ in hub.seen} - {"clear_pairing", "pair_device", "stop_pairing"}, {"set_key", "slot_pair"})

    async def test_nobody_is_told_to_put_it_into_the_configuration(self):
        """After a key change, a bridge with the key in its configuration has to be flashed. This one keeps it itself."""
        for own in (True, False):
            hub = self.home(networks=Networks())
            made = await hub.first_key.give(NORTH, None)
            if not own:
                hub.store["first"].clear()
            self.assertEqual([b["keeps"] for b in hub.view()["keyBridges"]], [own])
            network = hub.networks.get(made)
            hub.networks._networks[made] = replace(network, lamps=(Lamp(1, "Oak", bridge=NORTH),))
            hub.networks.new_key(made)
            hub.networks.exported([made])
            hub.networks.filed(made)
            await hub.rekey.give(made, [NORTH])
            hub.networks.set_change(made, lamps={1: "said"})
            with mock.patch.object(rekey, "LATE_S", 0):
                await hub.rekey.finish(made, [])
            self.assertEqual(hub.networks.get(made).flash, {} if own else {NORTH: 2})

    async def test_reset_and_get_the_key(self):
        """The bridge keeps its key. So the app, which has forgotten everything, can get it back."""
        hub = self.home()
        made = await hub.first_key.give(NORTH, None)
        key = self.key(hub, made)
        hub.networks.delete(made)
        hub.store["first"].clear()
        hub.store["keyed"].clear()
        self.assertEqual(hub.view()["setups"], {})
        self.assertEqual([b["id"] for b in hub.view()["askKeys"]], [NORTH])
        await hub.bridge_keys.take(NORTH, {})
        self.assertEqual([n.key.hex() for n in hub.networks.all()], [key])

    async def test_a_reset_forgets_it(self):
        hub = self.home()
        await hub.first_key.give(NORTH, None)
        self.assertIn(NORTH, hub.store["first"])
        hub.start_over.clear(hub.start_over.mark(), False)
        self.assertEqual(hub.store["first"], {})


class Request(Case):
    async def test_over_http(self):
        hub = self.home()
        port = unused_port()
        client = TestClient(TestServer(server.make_app(hub, port), port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)

        async def post(data):
            answer = await client.post("/api/bridges/setup", json=data, headers={server.GUARD: "1"})
            return answer.status, await answer.text()
        good = {"bridge": NORTH, "network": None, "lost": []}
        for wrong in ({}, {"bridge": NORTH}, {**good, "bridge": 5}, {**good, "network": 5}, {**good, "lost": [0]}, {**good, "lost": None}, {**good, "key": KEY}):
            self.assertEqual((await post(wrong))[0], 400, wrong)
        self.assertEqual(hub.seen, [])
        status, text = await post(good)
        self.assertEqual(status, 200)
        made = hub.networks.all()[0]
        self.assertIn(made.id, text)
        self.assertNotIn(made.key.hex(), text)
        status, text = await post(good)
        self.assertIn("has a key already", text)


class OldHome(unittest.TestCase):
    def test_keys_0(self):
        raw = new_home(test_addon.FIXTURE)
        hub = hubs.FixtureHub(Store(), copy.deepcopy(raw), "garden")
        self.assertEqual(hub.world.key_ring(NORTH), {"active": 0, "keys": [], "lights": "00000000"})
        for text, none in ((EMPTY, True), ("active=1 keys=1 lights=00000000", False), ("unknown", False), ("active=0 keys= lights=00000000", False)):
            hub.world.states[hub.world.sensors[NORTH][RING]]["state"] = text
            self.assertIs(hub.world.no_key(NORTH), none, text)


if __name__ == "__main__":
    unittest.main()
