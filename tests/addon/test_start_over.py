#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Added and found bridges, the full backup, starting over and restoring. Made-up bridges and lamps only."""
import asyncio
import base64
import copy
import json
import logging
import os
import pathlib
import re
import tempfile
import unittest
from dataclasses import replace
from unittest import mock

import test_addon as base
import test_firmware
from newer import entity as told, newer
from test_addon import FIXTURE, NORTH, SOUTH, hubs, until

from lampui import backup, brmesh, exporting, history, identity, networks, picture, start_over, support, version
from lampui.networks import Change, Lamp, Networks, NotSaved, Pending, Removed, Unsure
from lampui.pairing import Problem
from lampui.store import EMPTY, Store

KEY = bytes.fromhex("a1b2c3d4")
JPEG = b"\xff\xd8" + b"\xff\xc0\x00\x0b\x08\x00\x10\x00\x20\x01\x01\x11\x00" + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x12\x34" + b"\xff\xd9"
MINE = {"order": ["light.oak_2", "light.oak_1"], "numbers": {"light.oak_1": 1, "light.oak_2": 2}, "kinds": {"light.all_oaks": "group"},
        "same": {"light.oak_1|light.step": "not"}, "pins": {"light.oak_1": 5}, "places": {"light.oak_1": {"x": .5, "y": .25}, NORTH: {"x": 0, "y": 1}},
        "ground": {"light.oak_1": {"lat": 10.5, "lon": 20}}, "moved": {NORTH: 7}, "imagery": {"source": {"preset": "osm"}}, "prefixes": {}, "removed": {}}
READS = re.compile(r"ble_bridge_(north|south)_(fastcon_lamp_report|light_show_list)")


def home(settings=None):
    raw = newer(FIXTURE)
    raw["settings"] = {**copy.deepcopy(MINE), **(settings or {})}
    saved = Networks()
    saved.add("Garden", KEY, [Lamp(1, "Oak 1", "rgbw", 43169, "be284a000001", (), NORTH), Lamp(2, "Oak 2", "rgbw", 43169)], {1: "Path"},
              removed={9: Removed(Lamp(9, "Old"), 5)})
    hub = hubs.FixtureHub(Store(), raw, "garden", saved)
    hub.picture.save(*picture.clean(JPEG))
    return hub


def own_light(raw, network):
    raw["devices"].append({"id": "dev-own", "name": "Own lights"})
    raw["entities"].append({"entity_id": "light.own", "platform": "mqtt", "device_id": "dev-own", "unique_id": f"linkable_hub_bluetooth_{network}_30", "original_name": "Shed"})


EAST, WEST = "dev-east", "dev-west"
FOUR = {NORTH: "light.oak_1", SOUTH: "light.south_1", EAST: "light.east_1", WEST: "light.west_1"}       # at each bridge the lamp with number 1


def four(raw):
    """Two pairs of linked bridges: North with South, and East with West. Nothing says who belongs to whom, and each pair has a lamp with number 1."""
    for bridge, like in ((EAST, NORTH), (WEST, SOUTH)):
        side, other = bridge.removeprefix("dev-"), like.removeprefix("dev-")
        raw["devices"].append({**next(d for d in raw["devices"] if d["id"] == like), "id": bridge, "name": f"BLE Bridge {side.title()}", "name_by_user": None})
        raw["entities"].append({"entity_id": f"binary_sensor.{side}_link", "original_name": "Bridge link", "name": None, "device_id": bridge, "area_id": None,
                                "platform": "esphome", "disabled_by": None})
        raw["esphome_services"].update({k.replace(f"_{other}_", f"_{side}_"): v for k, v in raw["esphome_services"].items() if f"_{other}_" in k})
    row, state = (next(r for r in raw[t] if r["entity_id"] == "light.oak_1") for t in ("entities", "states"))
    for bridge, light in list(FOUR.items())[1:]:
        own = light.partition(".")[2]
        raw["entities"].append({**row, "entity_id": light, "original_name": f"Oak {bridge}", "device_id": bridge, "unique_id": f"made-up-light-{own}"})
        raw["states"].append({**copy.deepcopy(state), "entity_id": light})
        raw["events"].append(told(bridge, own, "1"))


def linked(settings=None):
    raw = newer(FIXTURE)
    raw["settings"].update({**copy.deepcopy(EMPTY), **(settings or {})})
    four(raw)
    return hubs.FixtureHub(Store(), raw, "garden")


def names(bridges):
    return {b["id"] for b in bridges}


def mine(hub):
    return {k: hub.store[k] for k in backup.MINE}


class Adopted(unittest.IsolatedAsyncioTestCase):
    async def test_after_an_update_every_bridge_is_there(self):
        """Saved settings from before have no list."""
        for settings in (None, {"bridges": {}}, {"bridges": "damaged"}, {"bridges": {NORTH: "nonsense"}}):
            hub = home(settings)
            view = hub.view()
            self.assertEqual((names(view["bridges"]), view["found"]), ({NORTH, SOUTH}, []), settings)
            self.assertEqual(hub.store["bridges"], {NORTH: "added", SOUTH: "added"})
            self.assertTrue(hub.store.dirty)

    async def test_one_that_is_missing_during_the_update(self):
        """Home Assistant may still be starting: a bridge that the settings or the networks know counts, too."""
        raw = copy.deepcopy(FIXTURE)
        raw["devices"] = [d for d in raw["devices"] if d["id"] != SOUTH]
        raw["entities"] = [e for e in raw["entities"] if e.get("device_id") != SOUTH]
        saved = Networks()
        saved.add("Garden", KEY, [Lamp(1, "Oak 1", bridge="dev-west")])
        hub = hubs.FixtureHub(Store(), raw, "garden", saved)
        hub.on_event("esphome.fastcon_link_stats", {}, 5)
        self.assertEqual(hub.store["bridges"], {NORTH: "added", "dev-west": "added"})
        raw["settings"]["stats"] = {f"{SOUTH}/3": {"rssi": None, "heardAt": None, "queries": 1, "answered": 0, "rate": 1, "at": 5}}
        self.assertEqual(hubs.FixtureHub(Store(), raw, "garden").store["bridges"], {NORTH: "added", SOUTH: "added"})

    async def test_a_new_installation(self):
        """No bridge: nothing is decided. The first ones count at once, a later one is found."""
        raw = {**copy.deepcopy(FIXTURE), "settings": {}, "events": []}
        none = {**raw, "devices": [d for d in raw["devices"] if d["id"] not in (NORTH, SOUTH)], "entities": []}
        store = Store()
        self.assertEqual((hubs.FixtureHub(store, none, "garden").view()["bridges"], store["bridges"]), ([], {}))
        one = {**raw, "devices": [d for d in raw["devices"] if d["id"] != SOUTH], "entities": [e for e in raw["entities"] if e.get("device_id") != SOUTH]}
        first = hubs.FixtureHub(store, {**one, "settings": store.data}, "garden").view()
        self.assertEqual((names(first["bridges"]), first["found"]), ({NORTH}, []))
        both = hubs.FixtureHub(store, {**raw, "settings": store.data}, "garden").view()
        self.assertEqual((names(both["bridges"]), names(both["found"])), ({NORTH}, {SOUTH}))

    async def test_only_added_bridges_count(self):
        hub = home({"bridges": {NORTH: "added"}})
        view = hub.view()
        self.assertEqual((names(view["bridges"]), names(view["found"])), ({NORTH}, {SOUTH}))
        self.assertEqual({l["bridge"] for l in view["lamps"]}, {view["bridges"][0]["name"]})
        self.assertNotIn("Step", {l["name"] for l in view["lamps"]})
        found = view["found"][0]
        self.assertEqual((found["lamps"], found["online"], found["bluetooth"]), (3, True, False))
        allowed = hub.world.allowed()
        self.assertNotIn("light.step", allowed.lights)
        self.assertFalse(any("south" in p for p in allowed.prefixes))
        before = len(hub.sent)
        for lamps in (["light.step"], ["light.oak_1", "light.step"]):
            with self.assertRaises(hubs.Refused):
                await hub.call(hubs.Call("light", "turn_on", {"entity_id": lamps}))
        with self.assertRaises(hubs.Refused):
            await hub.call(hubs.Call("esphome", "ble_bridge_south_fastcon_lamp_report", {"light_ids": []}))
        self.assertEqual(len(hub.sent), before)
        hub.on_event("esphome.fastcon_light_entity", {"device_id": SOUTH, "name": "x", "object_id": "x", "group": "false", "light_ids": "5"}, 5)
        self.assertFalse(any(k.startswith(SOUTH) for k in hub.store["entities"]))
        self.assertFalse(any("south" in p for p in hub.world.free_prefixes))

    async def test_a_linked_bridge_that_is_not_added(self):
        """Its numbers are not known here, so nothing is paired at the other end."""
        hub = home({"bridges": {NORTH: "added"}})
        north = hub.view()["bridges"][0]
        self.assertEqual((north["link"]["to"], north["link"]["apart"]), (None, {"names": [next(d["name"] for d in FIXTURE["devices"] if d["id"] == SOUTH)], "sure": True}))
        self.assertEqual(hub.pairing.bridge_problem(NORTH), "apart")
        with self.assertRaisesRegex(Problem, "Add the bridge it is linked to"):
            hub.pairing.check_search(NORTH, None, 50, "New")
        hub.start_over.add([SOUTH])
        self.assertIsNone(hub.world.apart(NORTH))
        self.assertIsNone(hub.pairing.bridge_problem(NORTH))

    async def test_a_lamp_may_have_its_light_there(self):
        """The hint that a paired lamp has no light yet comes only when it is sure."""
        hub = test_firmware.home()
        self.assertIn(21, hub._lamps_with_a_light())
        hub.start_over.remove(SOUTH)
        self.assertIsNone(hub._lamps_with_a_light())

    async def test_the_support_bundle(self):
        raw = newer(FIXTURE)
        next(d for d in raw["devices"] if d["id"] == SOUTH)["connections"] = [["mac", "be:28:4a:00:00:10"]]
        hub = hubs.FixtureHub(Store(), raw, "garden")
        self.assertNotIn("not added", "".join(support.now_lines(hub, support.Labels(hub), {})))
        hub.start_over.remove(SOUTH)
        self.assertIn("Home Assistant has 1 bridge more that is not added to the add-on.", "".join(support.now_lines(hub, support.Labels(hub), {})))
        self.assertTrue(support.known_secrets(hub).inside("see BE-28-4A-00-00-10"))
        self.assertTrue(support.known_secrets(hub).inside(SOUTH))

    async def test_remove_and_add_one(self):
        hub = home()
        before = hub.view()
        hub.start_over.remove(SOUTH)
        self.assertEqual((names(hub.view()["bridges"]), names(hub.view()["found"])), ({NORTH}, {SOUTH}))
        self.assertEqual(mine(hub), {**{k: type(EMPTY[k])() for k in backup.MINE}, **MINE})           # nothing the user said is lost
        with self.assertRaises(NotSaved):
            hub.start_over.remove(SOUTH)
        with self.assertRaises(NotSaved):
            hub.start_over.add([NORTH])
        hub.start_over.add([SOUTH])
        await asyncio.sleep(0)
        self.assertEqual([l["id"] for l in hub.view()["lamps"]], [l["id"] for l in before["lamps"]])

    async def test_not_while_it_is_needed(self):
        hub = home()
        network = hub.networks.all()[0]
        hub.networks._networks[network.id] = networks.replace(network, change=Change(b"\1\2\3\4", bridges={SOUTH: networks.KeyNumbers()}))
        for bridge in (SOUTH, NORTH):                                                             # also one without a part in it: it may reach lamps of that network
            with self.assertRaisesRegex(NotSaved, "The key of Garden is being changed"):
                hub.start_over.remove(bridge)
        self.assertEqual(names(hub.view()["bridges"]), {NORTH, SOUTH})
        hub = home()
        hub.networks.begin(Pending(hub.networks.all()[0].id, NORTH, 5, Lamp(7, "New", device_id="be284a000002", bridge=NORTH)))
        with self.assertRaisesRegex(NotSaved, "pairing"):
            hub.start_over.remove(NORTH)

    async def test_a_removal_that_cannot_be_saved(self):
        hub = home()
        with mock.patch.object(hub.store, "save", return_value=False), self.assertRaises(NotSaved):
            hub.start_over.remove(SOUTH)
        hub.see_again()
        self.assertEqual(names(hub.view()["bridges"]), {NORTH, SOUTH})

    async def test_lights_of_this_computers_bluetooth(self):
        """They are there as soon as the user turns the option on. After Remove or a start over they wait like a bridge."""
        raw = newer(FIXTURE)
        raw["settings"]["bridges"] = {NORTH: "added", SOUTH: "added"}
        own_light(raw, "a1b2c3d4")
        hub = hubs.FixtureHub(Store(), raw, "garden")
        self.assertIn("dev-own", names(hub.view()["bridges"]))
        self.assertEqual(hub.store["bridges"]["dev-own"], "added")
        hub.start_over.remove("dev-own")
        self.assertEqual([(b["id"], b["bluetooth"]) for b in hub.view()["found"]], [("dev-own", True)])
        self.assertNotIn("light.own", hub.world.lamps)
        hub.start_over.clear(hub.start_over.contents()[0], True)
        self.assertEqual((hub.view()["bridges"], names(hub.view()["found"])), ([], {NORTH, SOUTH, "dev-own"}))
        hub.start_over.add(["dev-own"])
        self.assertIn("light.own", hub.world.bluetooth)
        found = backup.read(backup.write(*hub.start_over.contents()[1]))                           # an import adds them too, where they are
        self.assertEqual(found.bridges, {"dev-own": ""})
        hub.start_over.remove("dev-own")
        hub.start_over.restore(found)
        self.assertIn("light.own", hub.world.bluetooth)
        other = home()                                                                             # elsewhere nobody waits for them: they come with the option
        self.assertEqual(other.start_over.summary(found)["bridges"], {"here": [], "missing": []})
        other.start_over.restore(found)
        self.assertNotIn("dev-own", other.store["bridges"])

    async def test_what_an_update_can_know_a_bridge_from(self):
        """One that is missing at that moment counts, whatever table has it. A light in the same tables is no bridge."""
        spot = {"lat": 10.5, "lon": 20}
        for table, entries in (("prefixes", {WEST: "ble_bridge_west"}), ("partners", {WEST: SOUTH}), ("places", {WEST: {"x": 0, "y": 1}, "light.oak_1": {"x": 0, "y": 1}}),
                               ("ground", {WEST: spot, "light.oak_1": spot}), ("moved", {WEST: 7}), ("earlier", {f"{WEST}/3": 7}),
                               ("info", {f"{WEST}/3": {"type": 1, "version": None, "caps": None, "group": None, "at": 5}}),
                               ("entities", {f"{WEST}/name/0/x": {"group": False, "lights": [1]}})):
            raw = newer(FIXTURE)
            raw["settings"] = {table: entries}
            with self.subTest(table):
                self.assertEqual(hubs.FixtureHub(Store(), raw, "garden").store["bridges"], dict.fromkeys((NORTH, SOUTH, WEST), "added"))

    async def test_nothing_is_left_of_a_removed_bridge(self):
        hub = home()
        self.assertIn(SOUTH, hub.world.refs)
        hub.start_over.remove(SOUTH)
        self.assertFalse({SOUTH} & {*hub.world.refs, *hub.world.prefix, *hub.world.sensors, *hub.world.bridges})

    async def test_its_name_in_a_list(self):
        """A removed bridge is not "gone"."""
        hub = home()
        network = hub.networks.all()[0]
        hub.networks._networks[network.id] = networks.replace(network, flash={SOUTH: None, "dev-lost": None})
        hub.start_over.remove(SOUTH)
        name = next(d["name"] for d in FIXTURE["devices"] if d["id"] == SOUTH)
        self.assertEqual([b["name"] for b in hub.view()["networks"][0]["flash"]], ["A bridge that is gone", f"{name} (not added)"])

    async def test_forgetting_a_lamp_of_a_removed_bridge(self):
        """What the picture and the map have about a lamp with the same number at another bridge stays."""
        spot, place = {"lat": 10.5, "lon": 20}, {"x": .5, "y": .25}
        raw = newer(FIXTURE)
        raw["settings"].update({"places": {"light.oak_1": place, "light.step": place}, "ground": {"light.oak_1": spot, "light.step": spot}, "numbers": {}})
        raw["entities"] = [e for e in raw["entities"] if e.get("original_name") != "Bridge link"]     # two bridges that have nothing to do with each other
        raw["events"].append(told(SOUTH, "step", "1"))                                             # both have a lamp 1
        saved = Networks()
        garden = saved.add("Garden", KEY, [Lamp(1, "Step", bridge=SOUTH)])
        hub = hubs.FixtureHub(Store(), raw, "garden", saved)
        hub.start_over.remove(SOUTH)
        self.assertEqual(hub.near(SOUTH), {SOUTH})
        self.assertIsNone(hub.near("dev-lost"))
        saved.delete(garden)
        hub.forget_number(1, SOUTH, garden, freed=True)
        self.assertIn("light.oak_1", hub.store["places"])
        self.assertIn("light.oak_1", hub.store["ground"])


class Linked(unittest.IsolatedAsyncioTestCase):
    """Two pairs of linked bridges. A bridge does not say which one it is linked to, so nothing may be taken for a pair, however many are added."""

    def nobody_is_a_pair(self, hub):
        there = hub.world
        for bridge in there.bridges:
            self.assertEqual((there.network(bridge), hub.pairing._reach(bridge), hub.near(bridge)), ([bridge], [bridge], {bridge}))
        self.assertEqual(hub.store["partners"], {})
        lamps = [i for i in FOUR.values() if i in there.lamps]
        self.assertEqual([l["id"] for l in hub.view()["lamps"] if l["id"] in lamps], lamps)
        self.assertEqual(len(lamps), len(there.bridges))

    async def gets_it(self, hub, light):
        hub.sent.clear()
        await hub.set_lights([light], {"on": False})
        self.assertEqual([c.data["entity_id"] for c in hub.sent if c.domain == "light"], [[light]])

    async def test_one_of_each_pair_is_removed(self):
        hub = linked()
        self.nobody_is_a_pair(hub)
        hub.start_over.remove(SOUTH)
        self.nobody_is_a_pair(hub)
        hub.start_over.remove(EAST)
        self.nobody_is_a_pair(hub)
        for light in (FOUR[NORTH], FOUR[WEST]):
            await self.gets_it(hub, light)

    async def test_added_one_by_one(self):
        """During a start over."""
        hub = linked()
        hub.start_over.clear(hub.start_over.contents()[0], True)
        for bridge in (NORTH, WEST, SOUTH, EAST):
            hub.start_over.add([bridge])
            self.nobody_is_a_pair(hub)
            for some in hub.world.bridges:
                await self.gets_it(hub, FOUR[some])

    async def test_a_wrong_pair_that_was_saved(self):
        """By an earlier version, or while Home Assistant did not know the others yet."""
        hub = linked({"partners": {NORTH: WEST, WEST: NORTH}, "bridges": {NORTH: "added", WEST: "added", SOUTH: "removed", EAST: "removed"}})
        self.nobody_is_a_pair(hub)
        hub.store.dirty = False
        hub.see_again()
        self.assertFalse(hub.store.dirty)
        hub.store["partners"].update({NORTH: WEST, WEST: NORTH})
        hub.see_again()
        self.assertEqual((hub.store["partners"], hub.store.dirty), ({}, True))

    async def test_three_linked_bridges(self):
        """The fourth is not in Home Assistant. Two of them have the same role, so each of these has only one that it could be linked to, and still nobody knows."""
        raw = newer(FIXTURE)
        four(raw)
        raw["devices"] = [d for d in raw["devices"] if d["id"] != EAST]
        raw["entities"] = [e for e in raw["entities"] if e.get("device_id") != EAST]
        hub = hubs.FixtureHub(Store(), raw, "garden")
        self.nobody_is_a_pair(hub)
        hub.start_over.remove(SOUTH)
        self.nobody_is_a_pair(hub)

    async def test_a_right_one_stays(self):
        """Two linked bridges, also while one is not added. And one whose sensor of the link is gone, so that nobody can tell any more."""
        pair = {NORTH: SOUTH, SOUTH: NORTH}
        hub = home({"partners": dict(pair)})
        hub.start_over.remove(SOUTH)
        self.assertEqual((hub.store["partners"], hub.world.network(NORTH), hub.near(NORTH)), (pair, [NORTH], {NORTH, SOUTH}))
        raw = newer(FIXTURE)
        raw["settings"]["partners"] = dict(pair)
        raw["entities"] = [e for e in raw["entities"] if e.get("original_name") != "Bridge link" or e["device_id"] != SOUTH]
        raw["settings"]["reports"] = {f"{SOUTH}/79": {"verdict": "confirmed", "signal": -50, "best": -50, "by": "this", "questions": 1, "answers": 1, "heardAt": 5, "at": 5}}
        hub = hubs.FixtureHub(Store(), raw, "garden")
        self.assertEqual(hub.store["partners"], pair)
        self.assertIn(79, hub.pairing.used_at(NORTH))

    async def test_numbers_of_any_possible_other_end_are_taken(self):
        """Nobody knows which one it is, so a number that is in use at one of them is not free. For everything else each bridge stays alone."""
        for settings in ({}, {"partners": {NORTH: SOUTH, SOUTH: NORTH}}):
            with self.subTest(settings=settings):
                hub = linked({**settings, "numbers": {"light.south_1": 78}, "reports": {f"{SOUTH}/79": {
                    "verdict": "confirmed", "signal": -50, "best": -50, "by": "this", "questions": 1, "answers": 1, "heardAt": 5, "at": 5}}})
                garden = hub.networks.get(hub.networks.add("Garden", KEY))
                hub.networks.add("Shed", bytes(4), [Lamp(77, "Far", device_id="be284a000055", bridge=SOUTH)])
                house = hub.networks.get(hub.networks.add("House", b"abcd", [Lamp(77, "Own", device_id="be284a000001"), Lamp(76, "Own too", device_id="be284a000002")]))
                self.assertIsNone(hub.pairing.number_problem(NORTH, house, 76, "be284a000002"))
                self.assertIn("on this bridge", hub.pairing.number_problem(NORTH, house, 77, "be284a000001"))      # its own number, but Far has it too
                taken = lambda bridge: [n for n in (76, 77, 78, 79) if hub.pairing.number_problem(bridge, garden, n)]
                self.assertEqual([(b, taken(b)) for b in (NORTH, EAST, WEST)], [(NORTH, [77, 78, 79]), (EAST, [77, 78, 79]), (WEST, [])])      # West has the same role as South
                self.assertLessEqual({77, 78, 79}, hub.pairing.used_at(NORTH))
                view = {b["id"]: b["used"] for b in hub.pairing.view()["bridges"]}
                self.assertEqual([n for n in view[NORTH] if n > 70], [77, 78, 79])
                why = lambda bridge, n: (hub.pairing.still_used(garden, n, bridge) or {}).get("why")
                self.assertEqual([why(NORTH, n) for n in (76, 77, 78)], [None, "network", "light"])
                self.nobody_is_a_pair(hub)
                unknown = lambda: next(b["unnumbered"] for b in hub.pairing.view()["bridges"] if b["id"] == NORTH)
                before = unknown()
                del hub.store["numbers"]["light.south_1"]
                told_of = hub.world._told_keys(SOUTH, hub.world._ref(hub.world.lamps["light.south_1"], hub.world.bridges[SOUTH]))
                for key in told_of:
                    hub.store["entities"].pop(key, None)
                self.assertEqual(unknown() - before, 1)
                hub.store["numbers"]["light.south_1"] = 78
                hub.start_over.remove(SOUTH)                                                       # only added ones: pairing is refused now anyway
                self.assertEqual(taken(NORTH), [])
                self.assertIsNone(why(NORTH, 78))

    async def test_a_sensor_that_is_switched_off(self):
        """The link goes on. So the two others of four are no pair, and two bridges stay one."""
        def off(raw, bridges):
            for row in raw["entities"]:
                if row.get("original_name") == "Bridge link" and row["device_id"] in bridges:
                    row["disabled_by"] = "user"
        for bridges in ((SOUTH, EAST), (EAST, WEST), (SOUTH, WEST)):
            for removed in ((), (EAST,)):
                raw = newer(FIXTURE)
                four(raw)
                off(raw, bridges)
                hub = hubs.FixtureHub(Store(), raw, "garden")
                for bridge in removed:
                    hub.start_over.remove(bridge)
                self.nobody_is_a_pair(hub)
        for bridges in ((), (NORTH,), (SOUTH,), (NORTH, SOUTH)):
            raw = newer(FIXTURE)
            off(raw, bridges)
            hub = hubs.FixtureHub(Store(), raw, "garden")
            self.assertEqual([hub.world.network(b) for b in (NORTH, SOUTH)], [[NORTH, SOUTH], [SOUTH, NORTH]])
            hub.start_over.remove(SOUTH)
            self.assertTrue(hub.world.apart(NORTH)["sure"])

    async def test_actions_that_are_another_bridges_by_name(self):
        """Saved when North had no name that told. Its name does not tell now either, and the actions are those of South."""
        south = "ble_bridge_south"
        for name, saved, wanted in (("Old one", south, None), ("Old one", "other_prefix", "other_prefix"), ("BLE Bridge North", south, "ble_bridge_north")):
            raw = newer(FIXTURE)
            next(d for d in raw["devices"] if d["id"] == NORTH)["name"] = name
            raw["devices"].append({"id": "dev-old-board", "name": "Other prefix"})                     # a board that is switched off has no actions, so its name takes nothing away
            raw["entities"].append({"entity_id": "sensor.old", "original_name": "Old", "device_id": "dev-old-board", "platform": "esphome", "disabled_by": "device"})
            raw["esphome_services"]["other_prefix_fastcon_query_state"] = {}
            raw["settings"]["prefixes"] = {NORTH: saved}
            prefix = hubs.FixtureHub(Store(), raw, "garden").world.prefix
            self.assertEqual((prefix.get(NORTH), prefix[SOUTH]), (wanted, south))
        raw["devices"].append({"id": "dev-lamp", "name": "Other prefix", "via_device_id": SOUTH})          # a lamp with a device of its own is no bridge
        raw["entities"].append({"entity_id": "light.other_prefix", "platform": "esphome", "device_id": "dev-lamp", "original_name": None, "unique_id": "x/7/light/"})
        raw["devices"] = [{**d, "name": "Old one"} if d["id"] == NORTH else d for d in raw["devices"] if d["id"] != "dev-old-board"]
        raw["settings"]["prefixes"] = {NORTH: "other_prefix"}
        self.assertEqual(hubs.FixtureHub(Store(), raw, "garden").world.prefix.get(NORTH), "other_prefix")

    async def test_who_may_be_the_other_end(self):
        def apart(change=lambda raw: None, removed=(SOUTH,)):
            raw = newer(FIXTURE)
            change(raw)
            hub = hubs.FixtureHub(Store(), raw, "garden")
            for bridge in removed:
                hub.start_over.remove(bridge)
            return hub.world.apart(NORTH), hub.pairing.bridge_problem(NORTH)

        def same_role(raw):
            raw["esphome_services"] = {k.replace("bridge_link_wifi_pause", "bridge_link_query"): v for k, v in raw["esphome_services"].items()}

        def no_role(raw):
            raw["esphome_services"] = {k: v for k, v in raw["esphome_services"].items() if "south_bridge_link" not in k}

        def no_roles(raw):
            raw["esphome_services"] = {k: v for k, v in raw["esphome_services"].items() if "_bridge_link" not in k}

        def no_link(raw):
            raw["entities"] = [e for e in raw["entities"] if e.get("original_name") != "Bridge link"]
        south = next(d["name"] for d in FIXTURE["devices"] if d["id"] == SOUTH)
        self.assertEqual(apart(), ({"names": [south], "sure": True}, "apart"))
        self.assertEqual(apart(no_role), ({"names": [south], "sure": True}, "apart"))
        self.assertEqual(apart(no_roles)[0], {"names": [south], "sure": True})
        self.assertIsNone(apart(removed=())[0])
        self.assertIsNone(apart(same_role)[0])                                                     # two of the same role are never linked to each other
        self.assertNotEqual(apart(same_role)[1], "apart")
        self.assertIsNone(apart(no_link)[0])
        self.assertEqual(apart(four, (SOUTH, EAST, WEST)), ({"names": sorted(["BLE Bridge West", south]), "sure": False}, "apart"))       # East has the same role as North
        self.assertEqual(apart(four, (SOUTH,)), ({"names": [south], "sure": False}, "apart"))
        self.assertIsNone(apart(four, (EAST,))[0])


class Over(unittest.IsolatedAsyncioTestCase):
    async def test_the_last_bridge_of_a_start_over(self):
        """Whatever was in the lists: absent bridges stay known as removed, so they do not come back by themselves."""
        hub = home({"bridges": {NORTH: "added", SOUTH: "removed", "dev-away": "added"}})
        hub.start_over.clear(hub.start_over.contents()[0], True)
        self.assertEqual(hub.store["bridges"], dict.fromkeys((NORTH, SOUTH, "dev-away"), "removed"))
        raw = newer(FIXTURE)                                                                       # one that nobody has decided about yet
        four(raw)
        raw["settings"]["bridges"] = {NORTH: "added", SOUTH: "added"}
        hub = hubs.FixtureHub(Store(), raw, "garden")
        self.assertEqual(names(hub.view()["found"]), {EAST, WEST})
        hub.start_over.clear(hub.start_over.contents()[0], True)
        self.assertEqual(hub.store["bridges"], dict.fromkeys((NORTH, SOUTH, EAST, WEST), "removed"))

    async def test_nothing_is_left_in_memory(self):
        """What was found out about lights, handles of lamps that asked to be let in, and a pairing that is over."""
        hub = home()
        memories = [hub.asking, hub.told, hub.missed, hub.changes, hub.listed, hub.quieted, hub.quieting, hub.woken, hub.offers.handles,
                    hub.start_over.restored]
        mark = hub.start_over.contents()[0]
        for memory in memories:
            memory.add("x") if isinstance(memory, set) else memory.update(x=5)
        hub.pairing.session = mock.Mock(state="done")
        hub.start_over.clear(mark, True)
        self.assertFalse(any(memories))
        self.assertIsNone(hub.pairing.session)

    async def test_a_lamp_that_is_being_paired(self):
        hub = home()
        hub.networks.begin(Pending(hub.networks.all()[0].id, NORTH, 5, Lamp(7, "New", device_id="be284a000002", bridge=NORTH)))
        self.assertEqual((hub.start_over._pairs(), hub.start_over._pairs(NORTH), hub.start_over._pairs(SOUTH)), (True, True, False))

    async def test_a_search_that_runs(self):
        hub = home()
        for state, free in (("searching", False), ("joining", False), ("found", True), ("done", True), ("failed", True)):
            hub.pairing.session = mock.Mock(state=state, bridge=NORTH)
            with self.subTest(state):
                self.assertEqual(hub.start_over.problem() is None, free)
                self.assertEqual((hub.start_over._pairs(NORTH), hub.start_over._pairs(SOUTH)), (not free, False))

    async def test_the_end_of_a_pairing_that_was_not_saved(self):
        """It is saved first, so that the backup has the lamp and nothing stands in the way."""
        hub = home()
        hub.networks.begin(Pending(hub.networks.all()[0].id, NORTH, 5, Lamp(7, "New", device_id="be284a000002", bridge=NORTH)))
        with mock.patch.object(hub.networks, "_save", side_effect=NotSaved("no")), self.assertRaises(NotSaved):
            hub.networks.end(True)
        contents = hub.start_over.contents()[1]
        self.assertEqual([l.number for l in contents[1][0].lamps], [1, 2, 7])
        hub.networks.begin(Pending(hub.networks.all()[0].id, NORTH, 5, Lamp(8, "Newer", device_id="be284a000010", bridge=NORTH)))
        with mock.patch.object(hub.networks, "_save", side_effect=NotSaved("no")), self.assertRaises(NotSaved):
            hub.networks.end(True)
        hub.networks.add_again([networks.Network("00000001", "Shed")])
        self.assertEqual([l.number for l in hub.networks.all()[0].lamps], [1, 2, 7, 8])

    async def test_the_folder_cannot_be_written_any_more(self):
        """The first file that fails leaves all as it was. After that nobody can promise it, and the page says so."""
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder)
            for step in ("clear", "restore"):
                hub = home()
                hub.store.path = folder / "saved.json"
                found = backup.read(backup.write(*hub.start_over.contents()[1]))
                if step == "restore":
                    hub.start_over.clear(hub.start_over.contents()[0], False)
                hub.store.save()
                data, saved, jpeg, mark = copy.deepcopy(hub.store.data), hub.networks.all(), hub.picture.data, hub.start_over.mark()
                run = lambda: hub.start_over.clear(mark, False) if step == "clear" else hub.start_over.restore(found)
                disk = hub.store.path.read_text()
                fails = mock.patch("lampui.store.os.replace", side_effect=OSError)
                with self.subTest(step), fails, self.assertRaisesRegex(NotSaved, "Nothing changed"):
                    run()
                self.assertEqual((hub.store.path.read_text(), hub.store.data, hub.networks.all(), hub.picture.data), (disk, data, saved, jpeg))
                real, left = os.replace, [1]                                                       # room for one file

                def once(*args):
                    if not left:
                        raise OSError
                    left.pop()
                    real(*args)
                with self.subTest(step), mock.patch("lampui.store.os.replace", once), mock.patch.object(hub.networks, "_save", side_effect=NotSaved("no")), \
                        self.assertRaisesRegex(NotSaved, "Export your config now"):
                    run()
                self.assertEqual((hub.store.data, hub.networks.all(), hub.picture.data), (data, saved, jpeg))
                self.assertTrue(hub.store.dirty)                                                   # it is tried again

    async def test_only_the_networks_cannot_be_put_back(self):
        hub = home()
        mark, saved = hub.start_over.contents()[0], hub.networks.all()
        real, times = hub.networks._save, []

        def save(*args):
            times.append(1)
            if len(times) > 1:
                raise NotSaved("no")
            real(*args)
        with mock.patch.object(hub.networks, "_save", save), mock.patch.object(hub.picture, "remove", side_effect=OSError), self.assertRaisesRegex(NotSaved, "Export your config now"):
            hub.start_over.clear(mark, False)
        self.assertEqual((hub.networks.all(), hub.store["numbers"]), (saved, MINE["numbers"]))

    async def test_the_picture_goes_last(self):
        """Nobody has to put it back: it is still there when something else fails."""
        for step in ("clear", "restore"):
            hub, order = home(), []
            found = backup.read(backup.write(*hub.start_over.contents()[1]))
            mark = hub.start_over.contents()[0]
            real = {n: getattr(hub.picture, n) for n in ("save", "remove")}
            with mock.patch.object(hub.store, "save", side_effect=lambda: order.append("store") or True), \
                    mock.patch.object(hub.networks, "forget_all", side_effect=lambda: order.append("networks")), \
                    mock.patch.object(hub.networks, "add_again", side_effect=lambda _: order.append("networks")), \
                    mock.patch.multiple(hub.picture, **{n: mock.Mock(side_effect=lambda *a, f=f: (order.append("picture"), f(*a))) for n, f in real.items()}):
                hub.start_over.clear(mark, False) if step == "clear" else hub.start_over.restore(found)
            self.assertEqual(order, ["store", "networks", "picture"])

    async def test_too_many_networks(self):
        hub = home()
        found = backup.read(backup.write(*hub.start_over.contents()[1]))
        hub.start_over.clear(hub.start_over.contents()[0], False)
        for i in range(networks.MAX_NETWORKS - 1):
            hub.networks.add(f"Shed {i}")
        hub.start_over.restore(found)
        self.assertEqual(len(hub.networks.all()), networks.MAX_NETWORKS)
        hub.networks.delete(next(n.id for n in hub.networks.all() if n.name == "Garden"))
        hub.networks.add("Shed 99")
        data = copy.deepcopy(hub.store.data)
        with self.assertRaisesRegex(NotSaved, "At most 32"):
            hub.start_over.restore(found)
        self.assertEqual((hub.store.data, len(hub.networks.all())), (data, networks.MAX_NETWORKS))

    async def test_lights_can_swap_their_numbers(self):
        """What counts is how it is at the end. A light of the bridge that has the number and is not in the file keeps it."""
        raw = newer(FIXTURE)
        raw["events"] = []                                                                         # older firmware: only the user knows the numbers
        raw["settings"].update({"numbers": {"light.oak_1": 2, "light.oak_2": 1, "light.strip": 5}, "entities": {}})
        hub = hubs.FixtureHub(Store(), raw, "garden")
        found = backup.read(backup.write(*hub.start_over.contents()[1]))
        hub.store["numbers"].update({"light.oak_1": 1, "light.oak_2": 2})
        self.assertEqual(hub.start_over.restore(found), 0)
        self.assertEqual(hub.store["numbers"], {"light.oak_1": 2, "light.oak_2": 1, "light.strip": 5})
        del hub.store["numbers"]["light.strip"]
        hub.store["numbers"].update({"light.oak_1": 1, "light.oak_2": 3, "light.porch": 2})        # Porch has the 2 that Oak 1 wants, so Oak 1 stays 1, and Oak 2 cannot get that
        self.assertEqual(hub.start_over.restore(found), 2)
        self.assertEqual(hub.store["numbers"], {"light.oak_1": 1, "light.oak_2": 3, "light.porch": 2, "light.strip": 5})

    async def test_numbers_that_wait_for_their_bridge(self):
        """Nobody could check them before the bridge was added, or told its own numbers."""
        def start(before=lambda hub: None):
            hub = home({"numbers": {"light.strip": 10, "light.oak_2": 2}})                         # the bridge says that Oak 10 has the 10
            text = json.loads(backup.write(*hub.start_over.contents()[1]))
            hub.start_over.clear(hub.start_over.contents()[0], True)
            before(hub)
            self.assertEqual(hub.start_over.restore(backup.read(json.dumps(text))), 0)             # this adds the bridges
            return hub
        hub = start()
        self.assertEqual(hub.store["numbers"], {"light.strip": 10, "light.oak_2": 2})              # North has not told yet
        hub.on_event("esphome.fastcon_light_entity", told(NORTH, "oak_10", "10")["data"], 5)
        self.assertEqual(hub.store["numbers"], {"light.oak_2": 2})
        hub = start(lambda hub: hub.store["numbers"].update({"light.oak_10": 10}))                 # two typed ones: the one of the file counts
        self.assertEqual(sorted(hub.store["numbers"].values()), [2, 10])
        hub = start()
        hub.start_over.remove(NORTH)
        hub.store["entities"][f"{NORTH}/name/0/x"] = {"group": False, "lights": [1]}
        hub.store["numbers"]["light.oak_10"] = 10                                                  # two typed ones: the bridge confirms neither
        self.assertEqual(hub.start_over.add([NORTH]), 1)
        self.assertEqual(sorted(hub.store["numbers"].values()), [2, 10])

    async def test_which_typed_number_goes(self):
        """The one that the bridge does not confirm. A group has no number, so nothing is wrong with one that was typed for it."""
        for numbers, left in (({"light.strip": 10, "light.oak_10": 10}, {"light.oak_10": 10}), ({"light.oak_10": 10, "light.strip": 10}, {"light.oak_10": 10}),
                              ({"light.drive_group": 10}, {"light.drive_group": 10})):
            hub = home({"numbers": dict(numbers), "kinds": {"light.drive_group": "group"}})
            hub.start_over.remove(NORTH)
            self.assertEqual(hub.store["numbers"], numbers)
            self.assertEqual(hub.start_over.add([NORTH]), len(numbers) - len(left))
            self.assertEqual(hub.store["numbers"], left)

    async def test_a_number_that_the_light_has_anyway_is_not_left_out(self):
        """The bridge says it. The wrong one that another light had is not from the backup, so it stays."""
        hub = home({"numbers": {"light.oak_10": 10}})
        found = backup.read(backup.write(*hub.start_over.contents()[1]))
        hub.store["numbers"].clear()
        hub.store["numbers"]["light.strip"] = 10
        self.assertEqual(hub.start_over.restore(found), 0)
        self.assertEqual((hub.store["numbers"], hub.world.number("light.oak_10", hub.store)), ({"light.strip": 10}, 10))

    async def test_what_a_bridge_tells_after_a_restore(self):
        hub = home({"numbers": {"light.strip": 10}})
        data = hub.start_over.contents()[1]
        hub.store["entities"].clear()
        hub.store["numbers"].clear()
        self.assertEqual(hub.start_over.restore(backup.read(backup.write(*data))), 0)
        hub.on_event("esphome.fastcon_light_entity", told(NORTH, "oak_10", "10")["data"], 5)
        self.assertEqual(hub.store["numbers"], {})

    async def test_a_typed_number_stays_otherwise(self):
        """What the user typed for a bridge that was there all the time is not judged."""
        hub = home({"numbers": {"light.strip": 10}})
        hub.see_again()
        hub.on_event("esphome.fastcon_light_entity", told(NORTH, "oak_10", "10")["data"], 5)
        self.assertEqual(hub.store["numbers"], {"light.strip": 10})

    async def test_a_restore_judges_only_its_own_numbers(self):
        """Strip has a number that the bridge gives to Oak 10. That was so before the restore, so it stays, also when the bridge tells again."""
        tell = lambda hub: hub.on_event("esphome.fastcon_light_entity", told(NORTH, "oak_10", "10")["data"], 5)
        for numbers in ({}, {"light.oak_2": 2}, {"light.strip": 10}):                              # what is in the backup
            hub = home({"numbers": dict(numbers)})
            found = backup.read(backup.write(*hub.start_over.contents()[1]))
            hub.store["numbers"].clear()
            hub.store["numbers"]["light.strip"] = 10
            self.assertEqual(hub.start_over.restore(found), 0)
            tell(hub)
            self.assertEqual(hub.store["numbers"], {**numbers, "light.strip": 10})
        hub = home({"numbers": {"light.strip": 10}})
        data = hub.start_over.contents()[1]
        hub.store["entities"].clear()
        hub.store["numbers"].clear()
        self.assertEqual(hub.start_over.restore(backup.read(backup.write(*data))), 0)
        hub.store["numbers"]["light.strip"] = 11                                                   # typed after the restore: not from the backup any more
        hub.on_event("esphome.fastcon_light_entity", told(NORTH, "oak_10", "11")["data"], 5)
        self.assertEqual(hub.store["numbers"], {"light.strip": 11})

    async def test_restore_leaves_bluetooth_lights_alone(self):
        """Their numbers are in their IDs. A number for one can only be from another home."""
        raw = newer(FIXTURE)
        own_light(raw, "a1b2c3d4")
        hub = hubs.FixtureHub(Store(), raw, "garden")
        data = json.loads(backup.write(*hub.start_over.contents()[1]))
        data["saved"]["numbers"] = {"light.own": 5}
        self.assertEqual(hub.start_over.restore(backup.read(json.dumps(data))), 1)
        self.assertNotIn("light.own", hub.store["numbers"])

    async def test_the_log_says_which_of_the_two(self):
        """Also in the support bundle, which strips every word that it does not know."""
        for keep, words in ((True, "started over, the networks stay"), (False, "started over, the networks were removed")):
            hub = home()
            with self.assertLogs("lampui.start_over", "INFO") as logs:
                hub.start_over.clear(hub.start_over.contents()[0], keep)
            self.assertEqual(history.log_text(logs.records[-1]), words)

    async def test_the_whole_round(self):
        hub = home()
        before, sent, areas = hub.view(), len(hub.sent), len(hub.areas_sent)
        first = {n.id: n for n in hub.networks.all()}
        hub.told.add("ble_bridge_north")
        hub.asking["light.oak_1"] = hub.missed["light.oak_1"] = 5
        mark, contents = hub.start_over.contents()
        text = backup.write(*contents, "a good password")
        self.assertNotIn(KEY.hex(), text)
        hub.start_over.clear(mark, False)
        empty = hub.view()
        self.assertEqual((empty["lamps"], empty["bridges"], empty["shows"], empty["networks"], empty["canStop"], empty["orderSaved"]), ([], [], [], [], False, False))
        self.assertEqual((names(empty["found"]), empty["map"]["picture"]), ({NORTH, SOUTH}, None))
        self.assertEqual({k: v for k, v in hub.store.data.items() if v}, {"bridges": {NORTH: "removed", SOUTH: "removed"}})
        self.assertFalse(hub.asking or hub.told or hub.missed or hub.changes or hub.listed)
        self.assertEqual((len(hub.sent), len(hub.areas_sent)), (sent, areas))                    # nothing goes out
        hub.start_over.add([NORTH, SOUTH])
        await until(lambda: hub.store["reports"])
        self.assertTrue(all(READS.fullmatch(c.service) for c in hub.sent[sent:]), hub.sent[sent:])       # only the question to the bridges
        self.assertEqual(len(hub.sent) - sent, 3)
        back = hub.view()
        kept = ("id", "name", "area", "bridge", "members")
        self.assertEqual({tuple(map(str, (l[k] for k in kept))) for l in back["lamps"]}, {tuple(map(str, (l[k] for k in kept))) for l in before["lamps"]})
        self.assertFalse(back["orderSaved"])
        found = backup.read(text, "a good password")
        self.assertEqual(hub.start_over.summary(found)["networks"], [{"name": "Garden", "lamps": 2, "here": False, "differs": False}])
        self.assertEqual(hub.start_over.restore(found), 0)
        self.assertEqual(mine(hub), MINE)
        self.assertEqual({n.id: n for n in hub.networks.all()}, first)
        self.assertEqual(hub.picture.data, JPEG)
        self.assertEqual([l["id"] for l in hub.view()["lamps"]], [l["id"] for l in before["lamps"]])
        self.assertEqual(hub.view()["order"], before["order"])
        self.assertEqual(len(hub.sent) - sent, 3)

    async def test_the_networks_stay_if_asked(self):
        hub = home()
        first = hub.networks.all()
        hub.start_over.clear(hub.start_over.contents()[0], True)
        self.assertEqual(hub.networks.all(), first)

    async def test_only_with_a_backup_of_now(self):
        hub = home()
        earlier = hub.start_over.mark()
        hub.start_over = type(hub.start_over)(hub)                                                # a restart
        self.assertNotEqual(hub.start_over.mark(), earlier)                                       # so the mark cannot be used to try out keys
        for mark in ("", "0" * 64, earlier):
            with self.assertRaisesRegex(NotSaved, "Export it again"):
                hub.start_over.clear(mark, True)
        for change in (lambda: hub.store["numbers"].update({"light.oak_10": 10}), lambda: hub.networks.add("Shed"), hub.picture.remove):
            mark = hub.start_over.contents()[0]
            change()
            with self.assertRaisesRegex(NotSaved, "Export it again"):
                hub.start_over.clear(mark, True)
        mark = hub.start_over.contents()[0]
        hub.on_event("esphome.fastcon_link_stats", FIXTURE["events"][0]["data"], 5)               # what a bridge tells is no change
        hub.start_over.clear(mark, True)

    async def test_not_during_a_key_change_or_a_pairing(self):
        def key_change(hub):
            network = hub.networks.all()[0]
            hub.networks._networks[network.id] = networks.replace(network, change=Change(b"\1\2\3\4"))

        def pairing(hub):
            hub.networks.begin(Pending(hub.networks.all()[0].id, NORTH, 5, Lamp(7, "New", device_id="be284a000002", bridge=NORTH)))

        def damaged(hub):
            hub.networks.locked = "The file with the saved networks is damaged."
        for busy, text in ((key_change, "key of Garden is being changed"), (pairing, "searched or paired"), (damaged, "damaged")):
            hub = home()
            mark, contents = hub.start_over.contents()
            found = backup.read(backup.write(*contents))
            busy(hub)
            data = copy.deepcopy(hub.store.data)
            for step in (hub.start_over.contents, lambda: hub.start_over.clear(mark, True), lambda: hub.start_over.clear(mark, False), lambda: hub.start_over.restore(found)):
                with self.assertRaisesRegex(NotSaved, text):
                    step()
            self.assertEqual((hub.store.data, len(hub.networks.all()), hub.picture.data), (data, 1, JPEG))
            self.assertRegex(hub.view()["startOver"]["problem"], text)

    async def test_networks_that_make_lights_stay(self):
        """Without them the add-on would take its own lights out of Home Assistant (bluetooth_lamps.py)."""
        hub = home()
        self.assertFalse(hub.view()["startOver"]["ownLights"])
        with mock.patch.object(hub, "bluetooth", object()):
            self.assertTrue(hub.view()["startOver"]["ownLights"])
            with self.assertRaisesRegex(NotSaved, "Bluetooth lights need the networks"):
                hub.start_over.clear(hub.start_over.contents()[0], False)
        raw = newer(FIXTURE)
        own_light(raw, "a1b2c3d4")
        hub = hubs.FixtureHub(Store(), raw, "garden")                                             # the option is off now, the light is still there
        self.assertTrue(hub.view()["startOver"]["ownLights"])
        hub.start_over.clear(hub.start_over.contents()[0], True)
        self.assertTrue(hub.view()["startOver"]["ownLights"])

    async def test_all_or_nothing(self):
        for what in ("store", "picture", "networks"):
            for step in ("clear", "restore"):
                hub = home()
                mark, contents = hub.start_over.contents()
                found = backup.read(backup.write(*contents))
                if step == "restore":
                    hub.start_over.clear(mark, False)
                data, saved, jpeg = copy.deepcopy(hub.store.data), hub.networks.all(), hub.picture.data
                broken = {"store": mock.patch.object(hub.store, "save", side_effect=[False, True, True]), "networks": mock.patch.object(networks, "_out", side_effect=ValueError),
                          "picture": mock.patch.object(hub.picture, "remove" if step == "clear" else "save", side_effect=OSError)}[what]
                mark = hub.start_over.mark()
                with self.subTest(what=what, step=step), broken, mock.patch.object(hub.start_over, "mark", return_value=mark):
                    if what == "networks":
                        hub.networks.path = None
                        with mock.patch.object(hub.networks, "_save", side_effect=NotSaved("no")), self.assertRaises(NotSaved):
                            hub.start_over.clear(mark, False) if step == "clear" else hub.start_over.restore(found)
                    else:
                        with self.assertRaises(NotSaved):
                            hub.start_over.clear(mark, False) if step == "clear" else hub.start_over.restore(found)
                    self.assertEqual((hub.store.data, hub.networks.all(), hub.picture.data), (data, saved, jpeg))

    async def test_restore_adds_to_what_is_there(self):
        hub = home()
        found = backup.read(backup.write(*hub.start_over.contents()[1]))
        hub.store["numbers"].clear()
        hub.store["numbers"].update({"light.oak_1": 2, "light.oak_10": 10})                       # and the backup has 2 for Oak 2
        hub.store["order"][:] = ["light.porch", "light.oak_1"]
        self.assertEqual(hub.start_over.restore(found), 0)                                        # Oak 1 got its 1 first, so 2 is free again
        self.assertEqual(hub.store["numbers"], {"light.oak_1": 1, "light.oak_2": 2, "light.oak_10": 10})
        self.assertEqual(hub.store["order"], ["light.oak_2", "light.oak_1", "light.porch"])
        self.assertEqual(len(hub.networks.all()), 1)                                              # the same network is not there twice
        self.assertEqual(hub.networks.add_again([networks.Network("00000001", "Other name, same key", KEY)]), [])

    async def test_before_the_bridges_are_added(self):
        """What is about lights that are not there waits for them."""
        hub = home()
        mark, contents = hub.start_over.contents()
        found = backup.read(backup.write(*contents))
        hub.start_over.clear(mark, True)
        older = backup.Backup(found.tables, 0, found.networks, None)                              # of a version that did not say which bridges
        hub.start_over.restore(older)
        self.assertEqual((hub.view()["lamps"], hub.store["numbers"]), ([], MINE["numbers"]))
        hub.start_over.add([NORTH, SOUTH])
        self.assertEqual(hub.view()["lamps"][0]["typedNumber"], 1)

    def file(self, hub):
        return json.loads(backup.write(*hub.start_over.contents()[1]))

    async def test_an_import_adds_its_bridges(self):
        hub = home()
        data = self.file(hub)
        self.assertEqual(data["bridges"], [{"id": b, "name": hub.world.bridge_name(b), "mac": None, "node": hub.world.prefix[b]} for b in hub.world.bridges])
        hub.start_over.clear(hub.start_over.mark(), True)
        found = backup.read(json.dumps(data))
        self.assertEqual(hub.start_over.summary(found)["bridges"], {"here": [b["name"] for b in data["bridges"]], "missing": []})
        with mock.patch.object(hub, "read_reports", side_effect=hub.read_reports) as asked:
            self.assertEqual(hub.start_over.restore(found), 0)
        asked.assert_called_once()
        self.assertEqual((names(hub.view()["bridges"]), hub.view()["found"], hub.store["bridges"]), ({NORTH, SOUTH}, [], {NORTH: "added", SOUTH: "added"}))
        self.assertEqual(mine(hub), MINE)
        self.assertEqual(hub.start_over.summary(found)["bridges"]["missing"], [])                  # and once more: nothing changes
        hub.start_over.restore(found)
        self.assertEqual(hub.store["bridges"], {NORTH: "added", SOUTH: "added"})

    async def test_a_removed_bridge_comes_back_only_with_a_file_that_has_it(self):
        hub = home()
        with_both = self.file(hub)
        hub.start_over.remove(SOUTH)
        only_north = self.file(hub)
        self.assertEqual([b["id"] for b in only_north["bridges"]], [NORTH])
        hub.start_over.restore(backup.read(json.dumps(only_north)))
        self.assertEqual(hub.store["bridges"], {NORTH: "added", SOUTH: "removed"})
        hub.start_over.restore(backup.read(json.dumps({**with_both, "bridges": [], "saved": {**with_both["saved"], "bridges": {SOUTH: "added"}}})))      # the list counts
        self.assertEqual(hub.store["bridges"][SOUTH], "removed")
        hub.start_over.restore(backup.read(json.dumps(with_both)))
        self.assertEqual(hub.store["bridges"], {NORTH: "added", SOUTH: "added"})

    async def test_a_bridge_that_appears_later(self):
        """Its settings wait, also over a restart, and come once: what the user changes after that stays."""
        text = json.dumps(self.file(home({"numbers": {"light.oak_1": 1, "light.strip": 10, "light.oak_10": 10}})))

        def start(data, here):
            raw = newer(FIXTURE)
            raw["devices"] = [d for d in raw["devices"] if d["id"] != NORTH or here]
            raw["entities"] = [e for e in raw["entities"] if e.get("device_id") != NORTH or here]
            raw["settings"] = copy.deepcopy(data)
            return hubs.FixtureHub(Store(), raw, "garden")
        hub = start({"bridges": {SOUTH: "added"}}, False)
        found = backup.read(text)
        self.assertEqual(hub.start_over.summary(found)["bridges"], {"here": ["BLE Bridge South"], "missing": [found.bridges[NORTH]]})
        hub.start_over.restore(found)
        self.assertEqual((hub.store["bridges"], names(hub.view()["bridges"])), ({NORTH: "waiting", SOUTH: "added"}, {SOUTH}))
        self.assertIn(NORTH, [b["id"] for b in self.file(hub)["bridges"]])                         # not lost in the next file
        hub = start(hub.store.data, False)                                                         # a restart
        self.assertEqual(hub.store["bridges"][NORTH], "waiting")
        hub = start(hub.store.data, True)
        self.assertEqual((names(hub.view()["bridges"]), hub.view()["found"], hub.store["bridges"][NORTH]), ({NORTH, SOUTH}, [], "added"))
        self.assertEqual(hub.store["places"][NORTH], {"x": 0, "y": 1})
        self.assertEqual(sorted(hub.store["numbers"].values()), [1, 10])                           # two lights of one bridge never have the same
        hub.store["numbers"]["light.oak_1"], hub.store["places"][NORTH] = 7, {"x": 1, "y": 1}
        again = start(hub.store.data, True)
        self.assertEqual((again.store["numbers"]["light.oak_1"], again.store["places"][NORTH]), (7, {"x": 1, "y": 1}))

    async def test_an_added_bridge_that_is_away_during_the_export(self):
        """Export, reset and import: it still comes back when it appears."""
        here = home()
        everything = copy.deepcopy(here.store.data)
        hub = house(without=(NORTH,), settings={**everything, "bridges": {NORTH: "added", SOUTH: "added"}})
        data = self.file(hub)
        self.assertEqual([(b["id"], b["name"]) for b in data["bridges"]], [(NORTH, None), (SOUTH, "BLE Bridge South")])
        hub.start_over.clear(hub.start_over.mark(), True)
        found = backup.read(json.dumps(data))
        self.assertEqual(hub.start_over.summary(found)["bridges"], {"here": ["BLE Bridge South"], "missing": ["1 bridge"]})
        hub.start_over.restore(found)
        self.assertEqual(hub.store["bridges"], {NORTH: "waiting", SOUTH: "added"})
        hub = house(settings=hub.store.data)
        self.assertEqual((hub.store["bridges"], mine(hub)), ({NORTH: "added", SOUTH: "added"}, MINE))

    async def test_reset_also_forgets_a_bridge_that_waits(self):
        hub = home({"bridges": {NORTH: "added", "dev-away": "waiting"}})
        hub.start_over.clear(hub.start_over.mark(), True)
        self.assertEqual(hub.store["bridges"]["dev-away"], "removed")

    async def test_the_bridges_come_back_if_the_import_fails(self):
        hub = home()
        found = backup.read(json.dumps(self.file(hub)))
        hub.start_over.remove(SOUTH)
        for thing, step in ((hub.store, "save"), (hub.networks, "add_again"), (hub.picture, "save")):
            failing = mock.Mock(return_value=False) if thing is hub.store else mock.Mock(side_effect=NotSaved("no"))
            with mock.patch.object(thing, step, failing), self.assertRaises(NotSaved):
                hub.start_over.restore(found)
            self.assertEqual((hub.store["bridges"], names(hub.view()["bridges"]), hub.start_over.fresh), ({NORTH: "added", SOUTH: "removed"}, {NORTH}, set()))

    async def test_an_export_before_a_bridge_was_removed_is_outdated(self):
        hub = home()
        mark = hub.start_over.mark()
        hub.start_over.remove(SOUTH)
        with self.assertRaisesRegex(NotSaved, "outdated"):
            hub.start_over.clear(mark, True)


NEW = {NORTH: "dev-new-1", SOUTH: "dev-new-2"}
MACS = {NORTH: "02:00:00:00:00:0A", SOUTH: "02-00-00-00-00-0b"}
PLAIN = {b: re.sub("[:-]", "", m).lower() for b, m in MACS.items()}
OTHER = {"light.oak_1": "light.oak_2", "light.oak_2": "light.oak_1", "light.porch": "light.front_door"}       # Home Assistant gave them in another order


def house(new=None, lights=None, macs=MACS, without=(), settings=None, change=lambda raw: None, **more):
    """A Home Assistant with the two bridges. new, lights: {ID: ID here}, as after it was installed again. without: bridges that it does not have."""
    raw, new, lights = newer(FIXTURE), new or {}, lights or {}
    for device in raw["devices"]:
        if device["id"] in macs:
            device["connections"] = [["mac", macs[device["id"]]]]
    change(raw)
    raw["devices"] = [d for d in raw["devices"] if d["id"] not in without]
    raw["entities"] = [e for e in raw["entities"] if e.get("device_id") not in without]
    raw["events"] = [e for e in raw["events"] if e["data"].get("device_id") not in without]
    for row in raw["devices"]:
        row["id"] = new.get(row["id"], row["id"])
    for row in [*raw["entities"], *(e["data"] for e in raw["events"])]:
        row["device_id"] = new.get(row.get("device_id"), row.get("device_id"))
    for row in [*raw["entities"], *raw["states"]]:
        row["entity_id"] = lights.get(row["entity_id"], row["entity_id"])
    raw["settings"] = copy.deepcopy(settings or {})
    return hubs.FixtureHub(more.get("store") or Store(), raw, "garden", more.get("networks"))


class After010(unittest.IsolatedAsyncioTestCase):
    """The data of 0.1.0 with this version: nothing is lost, and all bridges and lamps are there without a question."""
    async def test_all_is_there(self):
        old = json.loads((base.HERE / "from_0_1_0.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as folder:
            paths = [pathlib.Path(folder) / f"{name}.json" for name in ("saved", "networks")]
            for path in paths:
                path.write_text(json.dumps(old[path.stem]), encoding="utf-8")
            with self.assertNoLogs("lampui", "WARNING"):
                store, saved = Store(paths[0]), Networks(paths[1])
            self.assertEqual({k: v for k, v in store.data.items() if v}, {k: v for k, v in old["saved"].items() if v})
            self.assertEqual(networks.saved_form(saved.all()), {**old["networks"], "pending": None})
            self.assertEqual(json.loads(paths[1].read_text(encoding="utf-8")), old["networks"])      # only read
            raw = newer(FIXTURE)
            del raw["settings"]
            view = hubs.FixtureHub(store, raw, "garden", saved).view()
        self.assertEqual((names(view["bridges"]), view["found"], view["askKeys"], view["networksProblem"]), ({NORTH, SOUTH}, [], [], None))
        self.assertEqual([(n["name"], len(n["lamps"]), len(n["removed"]), n["key"]) for n in view["networks"]], [("Garden", 5, 1, True), ("Tool shed", 2, 0, True)])
        self.assertEqual(view["order"], [i for i in old["saved"]["order"] if i in view["order"]])
        self.assertGreater(len(view["order"]), 5)
        porch = next(l for l in view["lamps"] if l["id"] == "light.porch")
        self.assertEqual({w["id"] for w in porch["ways"]}, {"light.porch", "light.switch_lamp"})            # still one lamp


class AfterTheBeta(unittest.IsolatedAsyncioTestCase):
    """The beta and the normal add-on are two installations. A network that both have is not replaced, so the page has to say when it is another."""
    async def read(self, change=None):
        beta, hub = home(), home()
        garden = hub.networks.all()[0]
        beta.networks.back_to([replace(garden, **(change or {}))])
        return hub, garden, backup.read(backup.write(*beta.start_over.contents()[1]))

    async def test_the_same_network(self):
        hub, _, found = await self.read()
        self.assertEqual(hub.start_over.summary(found)["networks"], [{"name": "Garden", "lamps": 2, "here": True, "differs": False}])

    async def test_only_another_id(self):
        """The same key is the same network."""
        hub, garden, found = await self.read({"id": "00000009"})
        self.assertNotEqual(garden.id, "00000009")
        self.assertEqual(hub.start_over.summary(found)["networks"], [{"name": "Garden", "lamps": 2, "here": True, "differs": False}])

    async def test_only_other_ids_of_the_bridges(self):
        """Home Assistant was installed again: a lamp is at the same bridge, which has another ID now."""
        found = backup.read(backup.write(*house(settings=MINE, networks=home().networks).start_over.contents()[1]))
        hub = house(NEW, OTHER)
        hub.start_over.restore(found)
        self.assertEqual({l.bridge for n in hub.networks.all() for l in n.lamps}, {NEW[NORTH], None})
        self.assertEqual({l.bridge for n in found.networks for l in n.lamps}, {NORTH, None})
        self.assertEqual([(n["here"], n["differs"]) for n in hub.start_over.summary(found)["networks"]], [(True, False)])

    async def test_the_version_of_the_app_that_made_it(self):
        hub, _, found = await self.read()
        self.assertEqual(hub.start_over.summary(found)["app"], version())
        data = json.loads(backup.write(*hub.start_over.contents()[1]))
        for other in (None, 5, "", "Something else 1.0", "LinkaBLE Hub add-on 1<b>", "LinkaBLE Hub add-on " + "1" * 31):
            self.assertIsNone(backup.read(json.dumps({**data, "created_by": other})).app)

    async def test_another_key_or_lamp_or_name(self):
        for change in ({"key": bytes.fromhex("0badf00d")}, {"name": "Yard"}, {"lamps": (Lamp(1, "Oak 1"),)}, {"id": "00000009", "name": "Yard"}):
            with self.subTest(change):
                hub, garden, found = await self.read(change)
                self.assertEqual([(n["here"], n["differs"]) for n in hub.start_over.summary(found)["networks"]], [(True, True)])
                hub.start_over.restore(found)
                self.assertEqual(hub.networks.all(), [garden])
                mark, _ = hub.start_over.contents()
                hub.start_over.clear(mark, False)                        # the way that BETA.md describes
                hub.start_over.restore(found)
                self.assertEqual(hub.networks.all(), [replace(garden, **change)])


class Fresh(unittest.IsolatedAsyncioTestCase):
    """An import after Home Assistant was installed again: every bridge and light has another ID there (identity.py)."""
    def setUp(self):
        self.before = house(settings=MINE, networks=home().networks)
        self.data = self.file(self.before)
        self.found = self.read()

    def file(self, hub):
        return json.loads(backup.write(*hub.start_over.contents()[1]))

    def read(self, **change):
        return backup.read(json.dumps({**self.data, **change}))

    def bridges(self, **change):
        return [{**b, **change} for b in self.data["bridges"]]

    def check(self, hub, north="dev-new-1", other=OTHER):
        """All that the user had set is there, at the same lamps."""
        whole = lambda i: {NORTH: north}.get(i, other.get(i, i))
        self.assertEqual(mine(hub), {
            **MINE, "order": list(map(whole, MINE["order"])), **{t: {whole(i): v for i, v in MINE[t].items()} for t in ("numbers", "kinds", "pins", "places", "ground", "moved")},
            "same": {"|".join(sorted(map(whole, k.split("|")))): v for k, v in MINE["same"].items()}})

    async def test_the_same_bridges_under_other_ids(self):
        self.assertEqual([(b["mac"], b["node"]) for b in self.data["bridges"]], [(PLAIN[NORTH], "ble_bridge_north"), (PLAIN[SOUTH], "ble_bridge_south")])
        hub = house(NEW, OTHER)
        self.assertEqual(hub.start_over.summary(self.found)["bridges"], {"here": [hub.world.bridge_name(b) for b in NEW.values()], "missing": []})
        self.assertEqual(hub.start_over.restore(self.found), 0)
        self.check(hub)
        self.assertEqual((hub.store["bridges"], hub.store["later"]), (dict.fromkeys(NEW.values(), "added"), {}))
        self.assertEqual({l["id"]: l["typedNumber"] for l in hub.view()["lamps"] if l["typedNumber"]}, {"light.oak_2": 1, "light.oak_1": 2})
        self.assertEqual({l.bridge for n in hub.networks.all() for l in n.lamps}, {"dev-new-1", None})
        again = self.file(hub)
        self.assertEqual({l["bridge"] for l in again["lights"].values()}, {*NEW.values()})

    async def test_the_address_counts_before_the_name(self):
        """The two bridges have changed their names since."""
        swapped = {"ble_bridge_north": "ble_bridge_south", "ble_bridge_south": "ble_bridge_north"}
        rows = [{**b, "node": swapped[b["node"]]} for b in self.data["bridges"]]
        hub = house(NEW, OTHER)
        hub.start_over.restore(self.read(bridges=rows))
        self.check(hub)

    async def test_the_id_counts_before_the_address(self):
        rows = [{**b, "mac": PLAIN[SOUTH if b["id"] == NORTH else NORTH]} for b in self.data["bridges"]]
        hub = house()
        hub.start_over.restore(self.read(bridges=rows))
        self.check(hub, NORTH, {})

    async def test_the_name_counts_only_if_one_bridge_has_it(self):
        hub = house(NEW, OTHER)
        hub.start_over.restore(self.read(bridges=self.bridges(mac=None)))
        self.check(hub)
        rows = self.bridges(mac=None, node="ble_bridge_north")                                     # twice in the file
        hub = house(NEW, OTHER)
        self.assertEqual(hub.start_over.summary(self.read(bridges=rows))["bridges"], {"here": [], "missing": [b["name"] for b in rows]})
        before = copy.deepcopy(hub.store["bridges"])
        hub.start_over.restore(self.read(bridges=rows))
        self.assertEqual(hub.store["bridges"], {**before, NORTH: "waiting", SOUTH: "waiting"})
        self.assertFalse({"light.oak_1", "light.oak_2"} & {*hub.store["numbers"], *hub.store["pins"], *hub.store["order"]})        # nobody gets the settings of another light

        def twins(raw):                                                                            # twice here
            raw["devices"].append({**next(d for d in raw["devices"] if d["id"] == NORTH), "id": "dev-twin", "connections": []})
            raw["entities"] += [{**e, "device_id": "dev-twin", "entity_id": f"{e['entity_id']}_twin"} for e in raw["entities"] if e.get("device_id") == NORTH]
        hub = house(NEW, OTHER, macs={}, change=twins)
        self.assertEqual([hub.world.prefix.get(b) for b in (NORTH, "dev-twin")], [None, None])       # nobody knows whose actions they are
        self.assertEqual(hub.start_over.summary(self.found)["bridges"]["missing"], [self.data["bridges"][0]["name"]])

    async def test_the_address_twice(self):
        hub = house(NEW, OTHER, macs=dict.fromkeys(MACS, MACS[NORTH]))
        self.assertEqual(hub.start_over.summary(self.read(bridges=self.bridges(node=None)))["bridges"]["here"], [])

    async def test_a_bridge_that_appears_later_under_another_id(self):
        store = Store()
        hub = house(NEW, OTHER, without=(NORTH,), store=store)
        self.assertEqual(hub.start_over.summary(self.found)["bridges"]["missing"], [self.data["bridges"][0]["name"]])
        hub.start_over.restore(self.found)
        self.assertEqual(hub.store["bridges"], {NORTH: "waiting", "dev-new-2": "added"})
        self.assertNotIn("light.oak_1", hub.store["numbers"])
        between, saved, networks = self.file(hub), copy.deepcopy(hub.store.data), hub.networks
        self.assertEqual([b for b in between["bridges"] if b["id"] == NORTH], [{"id": NORTH, "name": None, "mac": PLAIN[NORTH], "node": "ble_bridge_north"}])
        hub = house(NEW, OTHER, settings=saved, networks=networks)                                 # a restart, and the bridge is there
        self.check(hub)
        self.assertEqual((hub.store["bridges"], hub.store["later"]), ({"dev-new-1": "added", "dev-new-2": "added"}, {}))
        self.assertEqual({l.bridge for n in hub.networks.all() for l in n.lamps}, {"dev-new-1", None})
        hub = house(NEW, OTHER)
        hub.start_over.restore(backup.read(json.dumps(between)))                                   # the file from in between still has it all
        self.check(hub)

    async def test_a_missing_bridge_is_never_taken_for_one_that_is_there(self):
        """Only the board of North is here. By now it has the name that South had, or both had one name."""
        saved = home().networks
        saved.merge(saved.all()[0].id, KEY, [Lamp(31, "Gate", bridge=SOUTH)])
        data = self.file(house(settings={**MINE, "places": {SOUTH: {"x": 1, "y": 0}}}, networks=saved))
        for north in ({"node": "before"}, {}):
            rows = [{**b, "node": "ble_bridge_north", **(north if b["id"] == NORTH else {})} for b in data["bridges"]]
            hub = house(NEW, OTHER, without=(SOUTH,))
            hub.start_over.restore(backup.read(json.dumps({**data, "bridges": rows})))
            for again in range(3):
                self.assertEqual((hub.store["bridges"], hub.store["places"]), ({"dev-new-1": "added", SOUTH: "waiting"}, {SOUTH: {"x": 1, "y": 0}}), (north, again))
                self.assertEqual({l.number: l.bridge for l in hub.networks.all()[0].lamps}, {1: "dev-new-1", 2: None, 31: SOUTH})
                if again:                                                                          # the add-on starts again
                    store = Store()
                    store.load(copy.deepcopy(hub.store.data))
                    hub = house(NEW, OTHER, without=(SOUTH,), settings=store.data, networks=hub.networks)
                hub.see_again()
            hub = house(NEW, OTHER, settings=hub.store.data, networks=hub.networks)                # now South is there: its address tells
            self.assertEqual((hub.store["bridges"], hub.store["places"], hub.store["later"]), (dict.fromkeys(NEW.values(), "added"), {"dev-new-2": {"x": 1, "y": 0}}, {}))
            self.assertEqual(hub.networks.all()[0].lamp(31).bridge, "dev-new-2")

    async def test_a_recognized_bridge_that_goes_again(self):
        """Another board with its old name does not get what it has."""
        hub = house(NEW, OTHER, without=(SOUTH,))
        hub.start_over.restore(self.found)
        hub.see_again()
        self.assertEqual(sorted(hub.store["later"]), ["dev-new-1", SOUTH])
        hub = house({NORTH: "dev-other"}, macs={}, without=(SOUTH,), settings=hub.store.data, networks=hub.networks)
        self.assertEqual(hub.store["places"]["dev-new-1"], MINE["places"][NORTH])
        self.assertNotIn("dev-other", hub.store["places"])

    async def test_saved_networks_follow_their_bridges(self):
        """The networks were here before the import, still with the bridges of the Home Assistant before."""
        hub = house(NEW, OTHER, networks=home().networks)
        network = hub.networks.all()[0].id
        hub.store["keyed"][NORTH] = told = {"networks": [network], "firmware": [None, None], "left": []}
        self.assertNotIn(1, [n for n, x in hub.pairing.entries(hub.networks.get(network)) if x.bridge == "dev-new-1"])
        hub.start_over.restore(self.found)
        self.assertEqual({l.number: l.bridge for l in hub.networks.get(network).lamps}, {1: "dev-new-1", 2: None})
        for table in ("info", "stats", "reports", "entities", "numbers"):                          # only the network knows the number now
            hub.store[table].clear()
        self.assertIn(1, hub.pairing.used_at("dev-new-1"))
        self.assertEqual(hub.store["keyed"], {"dev-new-1": told})
        hub = house(NEW, OTHER, networks=home().networks)
        before, data = hub.networks.all(), copy.deepcopy(hub.store.data)
        with mock.patch.object(hub.networks, "add_again", side_effect=NotSaved("no")), self.assertRaises(NotSaved):
            hub.start_over.restore(self.found)
        self.assertEqual((hub.networks.all(), hub.store.data), (before, data))

    async def test_a_removed_lamp_and_a_key_that_changed_since(self):
        """Its key number stands for the new key by now. Sent to the bridge, the lamp would never answer."""
        at, other = f"slot:{NORTH}/40", f"slot:{NORTH}/41"
        row = lambda key, of=at: {"of": of, "name": "Old", "bridge": "North", "uid": None, "slot": {"type": "rgbw", "key": key, "name": "Old", "at": 5}}
        mine = home().networks
        found = backup.read(json.dumps(self.file(house(settings={**MINE, "removed": {at: row(1), other: row(1, other)}}, networks=mine))))
        keys = lambda hub: {k[-2:]: e["slot"]["key"] for k, e in hub.store["removed"].items()}
        network = found.networks[0]
        for here, want in (({}, 1), ({"key": b"\1\2\3\4"}, None), ({"flash": {NORTH: 2}}, None), ({"flash": {SOUTH: 2}}, 1)):
            hub = house(settings={"removed": {at: row(None)}}, networks=copy.copy(mine))
            hub.networks._networks = {network.id: networks.replace(network, **here)}
            hub.start_over.restore(found)
            self.assertEqual(keys(hub), {"40": None, "41": want}, here)                            # what is known here stays
        shed = networks.Network("a" * 8, "Shed", b"\5\6\7\x08", (Lamp(5, "Shed", bridge="dev-far"),))       # not at this bridge: its key may have changed
        found.networks.append(shed)
        hub = house(networks=copy.copy(mine))
        hub.networks._networks = {**mine._networks, shed.id: networks.replace(shed, key=b"\1\2\3\4")}
        hub.start_over.restore(found)
        self.assertEqual(keys(hub), {"40": 1, "41": 1})
        plum = networks.Network("b" * 8, "Plums", b"\5\6\7\x09", (Lamp(6, "Plum"),))                 # imported from BRMesh: it can be at this bridge
        hub = house(networks=copy.copy(mine))
        hub.networks._networks = {**mine._networks, plum.id: networks.replace(plum, key=b"\1\2\3\4")}
        hub.start_over.restore(networks.replace(found, networks=[network, plum]))
        self.assertEqual(keys(hub), {"40": None, "41": None})
        found.networks[0] = networks.replace(network, lamps=(), removed={})                        # nobody knows which network the lamp was in
        hub = house(networks=copy.copy(mine))
        hub.networks._networks = {**mine._networks, shed.id: networks.replace(shed, key=b"\1\2\3\4")}
        hub.start_over.restore(found)
        self.assertEqual(keys(hub), {"40": None, "41": None})
        hub = house(NEW, OTHER)                                                                    # a new Home Assistant: the key is the one of the file
        hub.start_over.restore(found)
        self.assertEqual(keys(hub), {"40": 1, "41": 1})

    async def test_what_the_user_set_meanwhile_stays(self):
        hub = house(NEW, OTHER, without=(NORTH,))
        hub.start_over.restore(self.found)
        saved = copy.deepcopy(hub.store.data)
        saved["numbers"]["light.oak_2"] = 77                                                       # Oak 1 in the file
        saved["places"]["dev-new-1"] = {"x": 1, "y": 1}
        hub = house(NEW, OTHER, settings=saved)
        self.assertEqual((hub.store["numbers"], hub.store["places"]["dev-new-1"]), ({"light.oak_2": 77, "light.oak_1": 2}, {"x": 1, "y": 1}))
        saved["bridges"]["dev-new-1"] = "removed"
        hub = house(NEW, OTHER, settings=saved)
        self.assertEqual((hub.store["bridges"], names(hub.view()["found"])), ({"dev-new-1": "removed", "dev-new-2": "added"}, {"dev-new-1"}))

    async def test_new_names_for_old_settings(self):
        tables = {**{k: type(v)() for k, v in EMPTY.items()}, "numbers": {"light.b": 2, "later:x/light.a": 1, "later:x/light.c": 3}, "order": ["later:x/light.a", "light.d", "light.b"]}
        identity.rename(tables, {"later:x/light.a": "light.b", "later:x/light.c": "light.c"})
        self.assertEqual((tables["numbers"], tables["order"]), ({"light.b": 2, "light.c": 3}, ["light.d", "light.b"]))        # what is there stays, also its place

    async def test_lights_that_fit_twice(self):
        there, known = self.before.start_over._everything(), {NORTH: NORTH}
        one = identity.light_facts(there, "light.oak_1")[1]
        rows = lambda *ids: {i: {"bridge": NORTH, "ref": one} for i in ids}
        self.assertEqual(identity.lights(rows("light.was_oak"), known, there), {"light.was_oak": "light.oak_1"})
        self.assertEqual(identity.lights(rows("light.was_oak", "light.too"), known, there), {})
        other = {"light.oak_1": {"bridge": NORTH, "ref": ["id", "0", "nobody"]}}                   # its ID is another light's by now
        self.assertEqual(identity.lights({**rows("light.was_oak"), **other}, known, there), {"light.was_oak": "light.oak_1"})

    async def test_its_lights_come_after_the_bridge(self):
        def no_lights(raw):
            raw["entities"] = [e for e in raw["entities"] if not (e.get("device_id") == NORTH and e["entity_id"].startswith("light."))]
        hub = house(NEW, OTHER, change=no_lights)
        self.assertRegex(" ".join(hub.start_over.summary(self.found)["bridges"]["missing"]), r"^\d+ lights$")
        hub.start_over.restore(self.found)
        self.assertNotIn("light.oak_1", hub.store["numbers"])
        hub = house(NEW, OTHER, settings=hub.store.data)
        self.check(hub)
        self.assertEqual(hub.store["later"], {})

    async def test_a_number_that_came_late_is_checked(self):
        data = self.file(house(settings={**MINE, "numbers": {"light.strip": 10}}))
        hub = house(NEW, OTHER, without=(NORTH,))
        hub.start_over.restore(backup.read(json.dumps(data)))
        hub = house(NEW, OTHER, settings=hub.store.data)
        hub.on_event("esphome.fastcon_light_entity", told("dev-new-1", "oak_10", "10")["data"], 5)
        self.assertEqual(hub.store["numbers"], {})

        def no_strip(raw):
            raw["entities"] = [e for e in raw["entities"] if e["entity_id"] != "light.strip"]
        hub = house(NEW, OTHER, change=no_strip)                                                   # the bridge was there, only the light comes late
        hub.start_over.restore(backup.read(json.dumps(data)))
        hub = house(NEW, OTHER, settings=hub.store.data)
        self.assertEqual(hub.store["numbers"], {})                                                 # the bridge has told that Oak 10 has the 10

    async def test_it_waits_for_a_key_change(self):
        """That has its own list of the bridges."""
        hub = house(NEW, OTHER, without=(NORTH,))
        hub.start_over.restore(self.found)
        network = hub.networks.all()[0]
        hub.networks._networks[network.id] = networks.replace(network, change=Change(b"\1\2\3\4"))
        hub = house(NEW, OTHER, settings=hub.store.data, networks=hub.networks)
        self.assertEqual(hub.store["bridges"][NORTH], "waiting")
        hub.networks._networks[network.id] = network
        hub.see_again()
        self.check(hub)

    async def test_the_same_home_assistant_keeps_its_ids(self):
        """A light that has another name at the bridge by now is still the same entity. One that is away comes back under its own ID."""
        def renamed(raw):
            next(e for e in raw["entities"] if e["entity_id"] == "light.oak_1")["unique_id"] = "made-up-light-big_oak"
            raw["entities"] = [e for e in raw["entities"] if e["entity_id"] != "light.oak_2"]
        hub = house(change=renamed)
        self.assertEqual(hub.start_over.summary(self.found)["bridges"]["missing"], [])
        hub.start_over.restore(self.found)
        self.check(hub, NORTH, {})

    async def test_a_light_that_was_gone_already(self):
        """Its ID can be that of another light in the new Home Assistant."""
        data = self.file(house(settings={**MINE, "numbers": {"light.front_door": 9}}))
        self.assertNotIn("light.front_door", data["lights"])
        hub = house(NEW, OTHER)
        hub.start_over.restore(backup.read(json.dumps(data)))
        self.assertNotIn("light.front_door", hub.store["numbers"])
        data = self.file(house(settings={"numbers": {"light.later": 9}}))                          # one that no light has here yet
        hub = house(NEW, OTHER)
        hub.start_over.restore(backup.read(json.dumps(data)))
        self.assertEqual(hub.store["numbers"], {"later:gone/light.later": 9})
        hub = house()                                                                              # the same Home Assistant
        hub.start_over.restore(backup.read(json.dumps(data)))
        self.assertEqual(hub.store["numbers"], {"light.later": 9})

    async def test_removed_lights_stay_removed(self):
        slot = {"type": "rgbw", "key": 0, "name": "Old", "at": 5}
        gone = {"light:light.oak_1": {"of": "light.oak_1", "name": "Oak 1", "bridge": "North", "uid": None},
                f"slot:{NORTH}/40": {"of": f"slot:{NORTH}/40", "name": "Old", "bridge": "North", "uid": None, "slot": slot}}
        before = house(settings={**MINE, "removed": gone})
        self.assertNotIn("light.oak_1", [l["id"] for l in before.view()["lamps"]])
        hub = house(NEW, OTHER)
        hub.start_over.restore(backup.read(json.dumps(self.file(before))))
        self.assertEqual({k: v["of"] for k, v in hub.store["removed"].items()}, {"light:light.oak_2": "light.oak_2", "slot:dev-new-1/40": "slot:dev-new-1/40"})
        lamps = [l["id"] for l in hub.view()["lamps"]]
        self.assertTrue("light.oak_1" in lamps and "light.oak_2" not in lamps)

    async def test_removed_lights_that_make_no_sense(self):
        """One wrong key must not break every page, now or after a restart."""
        row = {"of": "light.x", "name": "x", "bridge": "b", "uid": None}
        bad = ["slot:b/abc", "slot:b/²", "slot:b/٣", "slot:b/999", "slot:b/0", "slot:b/07", "slot:b/256", "slot:/5", "slot:5", f"saved:{'a' * 8}/x", "saved:a/0", "light:", "light:x", "light:light.A b", "x", "", "slot:b/5\n"]
        good = ["slot:b/1", "slot:b/255", "saved:a1b2c3d4/5", "light:light.x", "light:later:dev-x/light.x"]
        found = self.read(saved={**self.data["saved"], "removed": dict.fromkeys(bad + good, row)})
        self.assertEqual((sorted(found.tables["removed"]), found.bad), (sorted(good), len(bad)))
        hub = house()
        hub.start_over.restore(found)
        hub.view()
        store = Store()
        store.load({"removed": dict.fromkeys(bad + good, row)})
        self.assertEqual(sorted(store["removed"]), sorted(good))
        hub.store.data["removed"] = dict.fromkeys([k for k in bad if k], row)                      # and if one got in anyway
        hub.view()
        for wrong in ({"number": 5}, {"where": "b"}, {"number": 0, "where": "b"}, {"number": 256, "where": "b"}, {"number": 5, "where": 5}):
            store.load({"removed": {"light:light.x": {**row, **wrong}}})
            self.assertEqual(store["removed"], {}, wrong)
        self.assertEqual(self.read(lights={NORTH: {"bridge": NORTH, "ref": None}, "x": {"bridge": NORTH, "ref": None}}).bad, 2)      # only lights get other IDs

    async def test_how_many_removed_lights(self):
        row = {"of": "light.x", "name": "x", "bridge": "b", "uid": None}
        gone = {"slot:b/1": row, "light:light.x": row, "light:light.y": {**row, "of": "light.y"}}
        self.assertEqual(self.before.start_over.summary(self.read(saved={**self.data["saved"], "removed": gone}))["removed"], 2)

    async def test_lights_of_this_computer(self):
        """They are in Home Assistant only after the networks are."""
        network = "a1b2c3d4"
        before = house(change=lambda raw: own_light(raw, network), settings={"places": {"light.own": {"x": .5, "y": .5}}, "order": ["light.own"]})
        data = self.file(before)
        self.assertEqual(data["lights"]["light.own"], {"bridge": "", "ref": ["own", network, "30"]})
        hub = house(NEW)
        hub.start_over.restore(backup.read(json.dumps(data)))
        self.assertEqual(list(hub.store["later"]), [""])
        self.assertNotIn("light.own", hub.store["places"])

        def own(raw):
            own_light(raw, network)
            raw["entities"][-1].update(entity_id="light.shed_2", device_id="dev-own-2")
            raw["devices"][-1]["id"] = "dev-own-2"
        hub = house(NEW, change=own, settings=hub.store.data)
        self.assertEqual((hub.store["places"], hub.store["order"], hub.store["later"]), ({"light.shed_2": {"x": .5, "y": .5}}, ["light.shed_2"], {}))

    async def test_a_file_without_the_new_fields(self):
        """As before: only the IDs count."""
        old = {**{k: v for k, v in self.data.items() if k != "lights"}, "bridges": [{k: b[k] for k in ("id", "name")} for b in self.data["bridges"]]}
        found = backup.read(json.dumps(old))
        self.assertEqual((found.marks, found.lights, found.bad), ({}, {}, 0))
        hub = house()
        hub.start_over.restore(found)
        self.check(hub, NORTH, {})
        hub = house(NEW, OTHER)
        self.assertEqual(hub.start_over.summary(found)["bridges"]["missing"], [b["name"] for b in old["bridges"]])
        hub.start_over.restore(found)
        self.assertEqual((hub.store["numbers"], hub.store["later"]), (MINE["numbers"], {}))

    async def test_damaged_new_fields(self):
        rows = [{**self.data["bridges"][0], "mac": "0" * 12, "node": 5}, {**self.data["bridges"][1], "mac": ["x"], "node": "x" * 256}]
        found = self.read(bridges=rows)
        self.assertEqual(list(found.marks.values()), [{"mac": None, "node": None}] * 2)
        good = {"bridge": NORTH, "ref": ["id", "0", "oak_1"]}
        found = self.read(lights={"light.a": good, "light.b": {**good, "ref": "x"}, "light.c": {**good, "ref": ["id", "0"]}, "light.d": {**good, "ref": ["x", "0", "a"]}, "light.e": {**good, "bridge": []},
                                  "light.f": 5, "": good, "light.g": {"bridge": NORTH}, "light.h": {**good, "ref": None}, "light.i": {**good, "bridge": "dev-nobody"}})
        self.assertEqual((list(found.lights), found.bad), (["light.a", "light.h"], 7))
        with self.assertRaisesRegex(brmesh.ExportError, "damaged"):
            self.read(lights=[])
        with self.assertRaisesRegex(brmesh.ExportError, "too many"):
            self.read(lights={f"light.a{i}": good for i in range(backup.MAX_ENTRIES + 1)})
        loaded = Store()
        loaded.load({"later": {"a": {"mac": "x", "node": None, "lights": {}}, "b": {"mac": None, "node": None, "lights": {"light.a": 5}}, "c": {"mac": None, "node": None, "lights": {"light.a": None}}}})
        self.assertEqual(list(loaded["later"]), ["c"])

    async def test_all_or_nothing(self):
        for late in (False, True):
            hub = house(NEW, OTHER, without=(NORTH,) if late else ())
            data = copy.deepcopy(hub.store.data)
            with mock.patch.object(hub.networks, "add_again", side_effect=NotSaved("no")), self.assertRaises(NotSaved):
                hub.start_over.restore(self.found)
            self.assertEqual((hub.store.data, hub.networks.all()), (data, []))
        hub = house(NEW, OTHER, without=(NORTH,))
        hub.start_over.restore(self.found)
        full, networks = copy.deepcopy(hub.store.data), hub.networks
        with mock.patch.object(networks, "_save", side_effect=NotSaved("no")):                     # the networks cannot be saved when the bridge comes: all of it waits
            hub = house(NEW, OTHER, settings=full, networks=networks)
        self.assertEqual((hub.store["bridges"][NORTH], hub.store["later"]), ("waiting", full["later"]))
        hub.see_again()
        self.check(hub)

    async def test_who_gets_the_address(self):
        """The config has it. An export without keys, the support bundle and the log do not, also while the bridge is not there yet."""
        hub = house(NEW, OTHER, without=(NORTH,))
        with self.assertLogs("lampui", "DEBUG") as logs:
            logging.getLogger("lampui").debug("made up")
            hub.start_over.restore(self.found)
            hub.start_over.summary(self.found)
        there = self.before
        texts = [*logs.output, exporting.write(there.networks.all(), lambda b: None, keys=False), json.dumps(hub.view()), json.dumps(hub.start_over.summary(self.found))]
        known = support.known_secrets(hub)                                                         # what the bundle takes out
        self.assertTrue(all(known.inside(text) for text in (PLAIN[NORTH], MACS[NORTH], MACS[NORTH].replace(":", "-"), NORTH, "dev-new-2")))
        for text in texts:
            for mac in (*PLAIN.values(), *MACS.values()):
                self.assertNotIn(mac.lower(), text.lower())


class Saved(unittest.TestCase):
    def test_only_the_add_on_can_read_the_settings(self):
        """Also a file from an older version, and with a half-written one still there."""
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "saved.json"
            for p in (path, path.with_suffix(".new")):
                p.write_text("{}", encoding="utf-8")
                p.chmod(0o664)
            store = Store(path)
            store["numbers"]["light.oak_1"] = 7
            self.assertTrue(store.save())
            self.assertEqual((path.stat().st_mode & 0o777, os.listdir(folder)), (0o600, ["saved.json"]))
            self.assertEqual(Store(path)["numbers"], {"light.oak_1": 7})


class File(unittest.TestCase):
    def setUp(self):
        self.hub = home()
        self.text = backup.write(*self.hub.start_over.contents()[1])
        self.data = json.loads(self.text)

    def test_everything_is_in_it(self):
        self.assertEqual(self.data["saved"], self.hub.store.data)
        self.assertEqual(base64.b64decode(self.data["picture"]), JPEG)
        self.assertEqual(self.data["networks"]["networks"][0]["key"], KEY.hex())
        found = backup.read("\ufeff" + self.text)
        self.assertEqual((found.tables, found.bad, found.networks, found.picture), (MINE, 0, self.hub.networks.all(), (JPEG, 32, 16)))
        self.assertNotIn(KEY.hex(), repr(found))

    def test_which_servers_the_page_will_ask(self):
        """The user sees that before the map service is turned on again."""
        own = {"url": "https://maps.example.org/{z}/{x}/{y}.png", "credit": "Somebody"}
        for source, hosts in (({"preset": "osm"}, ["tile.openstreetmap.org"]), ({"preset": "usgs"}, ["basemap.nationalmap.gov", "imagery.nationalmap.gov"]),
                              (own, ["maps.example.org"]), (None, [])):
            found = backup.read(json.dumps({**self.data, "saved": {**self.data["saved"], "imagery": {"source": source} if source else {}}}))
            self.assertEqual(self.hub.start_over.summary(found)["source"], hosts)

    def test_limits(self):
        """A file that is far too large for a home must not make every page slow."""
        def saved(**tables):
            return json.dumps({**self.data, "saved": {**self.data["saved"], **tables}})
        most = backup.MAX_ENTRIES
        for table, entry in (("same", lambda i: (f"light.a|light.b{i}", "not")), ("numbers", lambda i: (f"light.a{i}", 1)), ("order", lambda i: f"light.a{i}")):
            kind = list if table == "order" else dict
            self.assertEqual(len(backup.read(saved(**{table: kind(map(entry, range(most)))})).tables[table]), most)
            with self.subTest(table), self.assertRaisesRegex(brmesh.ExportError, "too many entries"):
                backup.read(saved(**{table: kind(map(entry, range(most + 1)))}))
            self.hub.store.data[table] = kind(map(entry, range(most + 1)))
            with self.assertRaises(backup.TooLarge):                                               # nobody starts over with a file that cannot be read
                backup.write(self.hub.store.data, [], None, {})
            self.hub.store.data[table] = kind()
        good, bad = "x" * backup.MAX_ID, "x" * (backup.MAX_ID + 1)
        found = backup.read(saved(numbers={good: 1, bad: 1}, order=[good, bad], prefixes={NORTH: "x" * backup.MAX_VALUE, SOUTH: "x" * (backup.MAX_VALUE + 1)}))
        self.assertEqual((found.tables["numbers"], found.tables["order"], list(found.tables["prefixes"]), found.bad), ({good: 1}, [good], [NORTH], 3))
        with mock.patch.object(backup, "MAX_TEXT", len(self.text) - 1), self.assertRaises(backup.TooLarge):
            backup.write(*home().start_over.contents()[1])

    def test_from_a_newer_version(self):
        for newer_one in ({"version": 2}, {"networks": {**self.data["networks"], "version": networks.VERSION + 1, "networks": "something new"}}):
            with self.subTest(newer_one), self.assertRaisesRegex(brmesh.ExportError, "Update the app"):
                backup.read(json.dumps({**self.data, **newer_one}))

    def test_with_a_password(self):
        text = backup.write(*self.hub.start_over.contents()[1], "a good password")
        self.assertEqual(set(json.loads(text)), {"format", "version", "protected"})
        with self.assertRaises(backup.NeedsPassword):
            backup.read(text)
        with self.assertRaisesRegex(brmesh.ExportError, "wrong password"):
            backup.read(text, "another password")
        self.assertEqual(backup.read(text, "a good password").tables, MINE)
        for inside in ({**self.data, "version": 2}, json.loads(text), {**self.data, "protected": {}}, {"format": "else"}):
            with self.assertRaisesRegex(brmesh.ExportError, "damaged"):
                backup.read(json.dumps(exporting.locked(json.dumps(inside), "a good password", exporting.BACKUP, 1)), "a good password")
        box = json.loads(text)
        for swap in ({**box, "format": exporting.FORMAT}, {**box, "protected": {**box["protected"], "n": 2**30}}):       # never taken for something else, no huge cost
            with self.assertRaises(brmesh.ExportError):
                (exporting.parse if swap["format"] == exporting.FORMAT else backup.read)(json.dumps(swap), "a good password")

    def test_damaged_or_foreign(self):
        network = self.data["networks"]["networks"][0]

        def networks_with(**change):
            return {**self.data["networks"], "networks": [{**network, **change}]}
        change = {"key": "01020304", "at": 1, "lamps": {}, "bridges": {}, "backup": True, "back": False, "ending": False, "own": True, "made": False, "fresh": True}
        cut = self.text[:len(self.text) // 2]
        for text in ("", "x", "[]", "null", "5", "[" * 100_000, "{}", json.dumps({"format": "else", "version": 1})):
            with self.subTest(text[:20]), self.assertRaisesRegex(brmesh.ExportError, "not a config"):
                backup.read(text)
        with self.assertRaisesRegex(brmesh.ExportError, "damaged"):                                # the download was cut off
            backup.read(cut)
        for wrong in ({"version": 0}, {"version": True}, {"version": "1"}, {"version": 2}, {"saved": None}, {"saved": []}, {"networks": None}, {"networks": []}, {"networks": {}},
                      {"networks": networks_with(key="xyz")}, {"networks": networks_with(name="")}, {"networks": networks_with(name="a\nb")}, {"networks": networks_with(lamps=[{"number": 300}])},
                      {"networks": networks_with(more=1)}, {"networks": networks_with(change=change)}, {"networks": {**self.data["networks"], "version": 99}},
                      {"networks": {**self.data["networks"], "networks": [network, network]}}, {"networks": {**self.data["networks"], "networks": [network, {**network, "id": "00000001"}]}},
                      {"networks": {**self.data["networks"], "pending": {"network": network["id"], "bridge": NORTH, "until": 5, "move": False, "lamp": {
                          "number": 7, "name": "x", "light_type": None, "type": None, "device_id": "be284a000002", "groups": [], "bridge": NORTH}}}},
                      {"picture": 5}, {"picture": "%%%"}, {"picture": "é"}, {"picture": base64.b64encode(b"<svg/>").decode()}, {"protected": {}}, {"protected": None}):
            with self.subTest(str(wrong)[:60]), self.assertRaises(brmesh.ExportError) as error:
                backup.read(json.dumps({**self.data, **wrong}))
            self.assertNotIn(KEY.hex(), str(error.exception))

    def test_bad_entries_are_left_out(self):
        saved = {**self.data["saved"], "numbers": {"light.oak_1": 1, "light.a": 0, "light.b": "2"}, "places": "x", "imagery": {"source": {"url": "javascript:x", "credit": ""}},
                 "same": {"light.a|light.b": "maybe"}, "more": 5, "running": {"light.oak_1": 5}, "bridges": {NORTH: "removed"}}
        found = backup.read(json.dumps({**self.data, "saved": saved}))
        self.assertEqual((found.tables["numbers"], found.tables["places"], found.tables["imagery"], found.tables["same"], found.bad), ({"light.oak_1": 1}, {}, {}, {}, 5))
        self.assertEqual(set(found.tables), set(backup.MINE))

    def test_the_list_of_bridges(self):
        def read(**change):
            return backup.read(json.dumps({**{k: v for k, v in self.data.items() if k != "bridges"}, **change}))
        older = read()                                                                             # from before the list: the table of the store, without names
        self.assertEqual((older.bridges, self.hub.start_over.summary(older)["bridges"]["missing"]), ({NORTH: None, SOUTH: None}, []))
        away = read(saved={**self.data["saved"], "bridges": {NORTH: "removed", "dev-x": "added", "dev-y": "added", "dev-z": 5}})
        self.assertEqual((away.bridges, self.hub.start_over.summary(away)["bridges"]), ({"dev-x": None, "dev-y": None}, {"here": [], "missing": ["2 bridges"]}))
        self.assertEqual(read(saved={k: v for k, v in self.data["saved"].items() if k != "bridges"}).bridges, {})
        found = read(bridges=[{"id": "dev-x", "name": "Shed"}, {"id": "dev-y", "name": "a\nb"}, {"id": "dev-z", "name": "x" * 256}, {"id": ""}, {"id": 5}, "x", None, {"id": "x" * 601}])
        self.assertEqual((found.bridges, found.bad), ({"dev-x": "Shed", "dev-y": None, "dev-z": None}, 5))
        self.assertEqual(self.hub.start_over.summary(found)["bridges"]["missing"], ["Shed", "2 bridges"])
        for wrong in (None, {}, "x", 5):
            with self.assertRaisesRegex(brmesh.ExportError, "damaged"):
                read(bridges=wrong)
        with self.assertRaisesRegex(brmesh.ExportError, "too many"):
            read(bridges=[{"id": f"b{i}", "name": "x"} for i in range(backup.MAX_BRIDGES + 1)])
        with self.assertRaises(backup.TooLarge):
            backup.write(self.hub.store.data, [], None, dict.fromkeys(map(str, range(backup.MAX_BRIDGES + 1))))

    def test_each_file_in_its_place(self):
        export = exporting.write(self.hub.networks.all(), lambda b: None)
        with self.assertRaisesRegex(brmesh.ExportError, "not a config"):
            backup.read(export)
        with self.assertRaisesRegex(brmesh.ExportError, "Import config"):
            exporting.parse(self.text)


class Damaged(unittest.IsolatedAsyncioTestCase):
    async def test_start_over_then_restore(self):
        """The way the page names for a damaged file: a restore is refused until the user has started over, and works then."""
        source = home()
        mark, contents = source.start_over.contents()
        found = backup.read(backup.write(*contents))
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "networks.json"
            path.write_text("{broken")
            hub = home()
            with self.assertLogs("lampui", "WARNING"):
                hub.networks = Networks(path)
            self.assertEqual(hub.start_over.problem(), "The saved networks are damaged. Reset them, then import your config. Or restore this app in Home Assistant.")
            with self.assertRaisesRegex(NotSaved, "Reset them, then import"):
                hub.start_over.restore(found)
            self.assertEqual(path.read_text(), "{broken")
            hub.networks.start_over()
            self.assertIsNone(hub.start_over.problem())
            hub.start_over.restore(found)
            self.assertEqual([(n.name, n.key, n.lamps) for n in hub.networks.all()], [(n.name, n.key, n.lamps) for n in source.networks.all()])
            self.assertEqual([n.key for n in Networks(path).all()], [n.key for n in source.networks.all()])      # on the disk, too
            self.assertEqual([p.read_text() for p in pathlib.Path(folder).glob("*.unreadable-*")], ["{broken"])


class Requests(base.Web):
    """The same over the page's requests. The tests of the other class are not run again."""
    async def test_a_round(self):
        hub = home()
        client = await self.client(hub)

        async def post(path, data, status=200):
            with self.assertNoLogs("aiohttp"):
                answer = await self.post(client, path, data)
            self.assertEqual(answer.status, status, await answer.text())
            return answer, await answer.json()
        for password in ("short", "x" * 9, 5, "x" * 201):
            await post("backup/make", {"password": password}, 400)
        await post("backup/make", {"password": "x" * 200})
        with mock.patch.object(backup, "MAX_TEXT", 99):
            self.assertIn("too large", (await post("backup/make", {"password": None}, 400))[1]["error"])
            await post("backup/read", {"text": "x" * 99, "password": None}, 400)
            self.assertIn("too large", (await post("backup/read", {"text": "x" * 100, "password": None}, 400))[1]["error"])
        self.assertIn("Type the password", (await post("backup/read", {"text": "{}", "password": "x" * 201}, 400))[1]["error"])
        self.assertIn("Choose at least", (await post("bridges/add", {"bridges": [SOUTH] * 257}, 400))[1]["error"])
        with self.assertLogs("lampui", "INFO") as logs:
            answer, made = await post("backup/make", {"password": "a good password"})
            self.assertEqual(answer.headers["Cache-Control"], "no-store")
            for wrong in ({"mark": None, "keepNetworks": True}, {"mark": made["mark"], "keepNetworks": 1}, {"mark": made["mark"]}, {"mark": "x", "keepNetworks": True}):
                await post("start-over", wrong, 400)
            await post("start-over", {"mark": made["mark"], "keepNetworks": False})
            for wrong in ([], "x", [5], ["dev-plug"], None):
                await post("bridges/add", {"bridges": wrong}, 400)
            self.assertEqual((await post("bridges/add", {"bridges": [NORTH, SOUTH]}))[1], {"done": 2, "leftOut": 0})
            self.assertEqual((await post("backup/read", {"text": made["text"], "password": None}))[1], {"needsPassword": True})
            await post("backup/read", {"text": made["text"], "password": "wrong password"}, 400)
            await post("backup/read", {"text": "{}", "password": None}, 400)
            await post("backup/read", {"text": 5, "password": None}, 400)
            read = (await post("backup/read", {"text": made["text"], "password": "a good password"}))[1]
            self.assertNotIn(KEY.hex(), json.dumps(read))
            for wrong in ("0" * 32, 5, None):
                await post("backup/restore", {"ticket": wrong}, 400)
            await post("backup/restore", {"ticket": read["ticket"]})
            await post("backup/restore", {"ticket": read["ticket"]}, 400)                         # once
            await post("bridges/remove", {"bridge": SOUTH})
            await post("bridges/remove", {"bridge": SOUTH}, 400)
            await post("bridges/remove", {"bridge": 5}, 400)
        self.assertEqual(mine(hub), MINE)
        for secret in (KEY.hex(), "good password", "Oak", made["mark"]):
            self.assertNotIn(secret, "\n".join(logs.output))
        self.assertNotIn(KEY.hex(), json.dumps(hub.view()))


for name in dir(base.Web):
    if name.startswith("test_"):
        setattr(Requests, name, None)


class AtHome(unittest.IsolatedAsyncioTestCase):
    """With a Home Assistant that answers, and files."""
    asyncSetUp = base.Live.asyncSetUp

    async def hub(self, folder):
        hub = hubs.LiveHub(Store(folder / "saved.json"), str(self.server.make_url("/ws")), self.fake.TOKEN, "garden", Networks(folder / "networks.json"))
        hub.retry_s = 0.05
        hub.picture = picture.Picture(folder / "property.jpg")
        await hub.start()
        self.addAsyncCleanup(hub.stop)
        await until(lambda: hub.world)
        return hub

    def reads(self):
        return sorted(c["service"] for c in self.fake.commands if c["type"] == "call_service")

    async def test_survives_a_restart_and_changes_nothing_in_home_assistant(self):
        self.fake.raw["esphome_services"].update({f"ble_bridge_{s}_fastcon_lamp_report": {} for s in ("north", "south")})
        with tempfile.TemporaryDirectory() as folder:
            folder = pathlib.Path(folder)
            (folder / "saved.json").write_text(json.dumps({"numbers": {"light.oak_1": 1}}))        # from before there was a list
            hub = await self.hub(folder)
            self.assertEqual(names(hub.view()["bridges"]), {NORTH, SOUTH})
            await until(lambda: len(self.reads()) == 2)
            hub.networks.add("Garden", KEY, [Lamp(1, "Oak 1")])
            hub.picture.save(*picture.clean(JPEG))
            hub.start_over.clear(hub.start_over.contents()[0], False)
            self.assertEqual((hub.view()["bridges"], names(hub.view()["found"])), ([], {NORTH, SOUTH}))
            await hub.stop()
            self.assertFalse((folder / "property.jpg").exists())
            self.assertEqual(Networks(folder / "networks.json").all(), [])
            self.fake.commands.clear()
            hub = await self.hub(folder)
            self.assertEqual((hub.view()["bridges"], hub.view()["lamps"]), ([], []))
            await asyncio.sleep(0.1)
            self.assertEqual(self.reads(), [])                                                     # a found bridge gets nothing
            self.assertTrue(next(b for b in hub.view()["found"] if b["id"] == NORTH)["online"])
            state = next(s for s in self.fake.raw["states"] if s["entity_id"] == "light.oak_1")
            for i in (i for i in hub.world.found[NORTH]["entities"] if i in hub.world.states):
                await self.fake.fire("state_changed", {"entity_id": i, "old_state": None, "new_state": {**state, "entity_id": i, "state": "unavailable", "last_updated": "2027-01-01T00:00:00+00:00"}})
            await until(lambda: not next(b for b in hub.view()["found"] if b["id"] == NORTH)["online"])          # it is followed all the same
            hub.start_over.add([SOUTH])
            self.assertEqual({l["device"] for l in hub.view()["lamps"]}, {SOUTH})
            await until(lambda: self.reads() == ["ble_bridge_south_fastcon_lamp_report"])
            hub.start_over.remove(SOUTH)
            hub.start_over.add([SOUTH])
            await until(lambda: len(self.reads()) == 2)                                            # asked again after it was away
            self.assertEqual({c["type"] for c in self.fake.commands} - {"call_service"}, hubs.LiveHub.READS)


if __name__ == "__main__":
    unittest.main()
