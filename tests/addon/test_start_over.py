#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Added and found bridges, the full backup, starting over and restoring. Made-up bridges and lamps only."""
import asyncio
import base64
import copy
import json
import pathlib
import re
import tempfile
import unittest
from unittest import mock

import test_addon as base
import test_firmware
from newer import newer
from test_addon import FIXTURE, NORTH, SOUTH, hubs, until

from lampui import backup, brmesh, exporting, networks, picture, support
from lampui.networks import Change, Lamp, Networks, NotSaved, Pending, Removed
from lampui.pairing import Problem
from lampui.store import EMPTY, Store

KEY = bytes.fromhex("a1b2c3d4")
JPEG = b"\xff\xd8" + b"\xff\xc0\x00\x0b\x08\x00\x10\x00\x20\x01\x01\x11\x00" + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x12\x34" + b"\xff\xd9"
MINE = {"order": ["light.oak_2", "light.oak_1"], "numbers": {"light.oak_1": 1, "light.oak_2": 2}, "kinds": {"light.all_oaks": "group"},
        "same": {"light.oak_1|light.step": "not"}, "pins": {"light.oak_1": 5}, "places": {"light.oak_1": {"x": .5, "y": .25}, NORTH: {"x": 0, "y": 1}},
        "ground": {"light.oak_1": {"lat": 10.5, "lon": 20}}, "moved": {NORTH: 7}, "imagery": {"source": {"preset": "osm"}}, "prefixes": {}}
READS = re.compile(r"ble_bridge_(north|south)_fastcon_lamp_report")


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
        self.assertEqual((north["link"]["to"], north["link"]["apart"]), (None, next(d["name"] for d in FIXTURE["devices"] if d["id"] == SOUTH)))
        self.assertEqual(hub.pairing.bridge_problem(NORTH), "apart")
        with self.assertRaisesRegex(Problem, "linked to is not added"):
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
        with self.assertRaisesRegex(NotSaved, "key is being changed"):
            hub.start_over.remove(SOUTH)
        hub.start_over.remove(NORTH)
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


class Over(unittest.IsolatedAsyncioTestCase):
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
        self.assertEqual(len(hub.sent) - sent, 2)
        back = hub.view()
        kept = ("id", "name", "area", "bridge", "members")
        self.assertEqual({tuple(map(str, (l[k] for k in kept))) for l in back["lamps"]}, {tuple(map(str, (l[k] for k in kept))) for l in before["lamps"]})
        self.assertFalse(back["orderSaved"])
        found = backup.read(text, "a good password")
        self.assertEqual(hub.start_over.summary(found)["networks"], [{"name": "Garden", "lamps": 2, "here": False}])
        self.assertEqual(hub.start_over.restore(found), 0)
        self.assertEqual(mine(hub), MINE)
        self.assertEqual({n.id: n for n in hub.networks.all()}, first)
        self.assertEqual(hub.picture.data, JPEG)
        self.assertEqual([l["id"] for l in hub.view()["lamps"]], [l["id"] for l in before["lamps"]])
        self.assertEqual(hub.view()["order"], before["order"])
        self.assertEqual(len(hub.sent) - sent, 2)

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
            with self.assertRaisesRegex(NotSaved, "Make a new backup"):
                hub.start_over.clear(mark, True)
        for change in (lambda: hub.store["numbers"].update({"light.oak_10": 10}), lambda: hub.networks.add("Shed"), hub.picture.remove):
            mark = hub.start_over.contents()[0]
            change()
            with self.assertRaisesRegex(NotSaved, "Make a new backup"):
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
            with self.assertRaisesRegex(NotSaved, "must stay"):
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
        hub.store["numbers"].clear()
        hub.store["numbers"]["light.oak_10"] = 1
        self.assertEqual(hub.start_over.restore(found), 1)
        self.assertEqual(hub.store["numbers"], {"light.oak_10": 1, "light.oak_2": 2})
        self.assertEqual(hub.networks.add_again([networks.Network("00000001", "Other name, same key", KEY)]), [])

    async def test_before_the_bridges_are_added(self):
        """What is about lights that are not there waits for them."""
        hub = home()
        mark, contents = hub.start_over.contents()
        found = backup.read(backup.write(*contents))
        hub.start_over.clear(mark, True)
        self.assertEqual(hub.start_over.summary(found)["missing"], 3)
        hub.start_over.restore(found)
        self.assertEqual((hub.view()["lamps"], hub.store["numbers"]), ([], MINE["numbers"]))
        hub.start_over.add([NORTH, SOUTH])
        self.assertEqual(hub.view()["lamps"][0]["typedNumber"], 1)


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

    def test_with_a_password(self):
        text = backup.write(*self.hub.start_over.contents()[1], "a good password")
        self.assertEqual(set(json.loads(text)), {"format", "version", "protected"})
        with self.assertRaises(backup.NeedsPassword):
            backup.read(text)
        with self.assertRaisesRegex(brmesh.ExportError, "password is wrong"):
            backup.read(text, "another password")
        self.assertEqual(backup.read(text, "a good password").tables, MINE)
        for inside in ({**self.data, "version": 2}, json.loads(text), {"format": "else"}):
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
        for text in ("", "x", "[]", "null", "5", "[" * 100_000, cut, "{}", json.dumps({"format": "else", "version": 1})):
            with self.subTest(text[:20]), self.assertRaisesRegex(brmesh.ExportError, "not a backup"):
                backup.read(text)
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

    def test_each_file_in_its_place(self):
        export = exporting.write(self.hub.networks.all(), lambda b: None)
        with self.assertRaisesRegex(brmesh.ExportError, "Networks, Import"):
            backup.read(export)
        with self.assertRaisesRegex(brmesh.ExportError, "full backup"):
            exporting.parse(self.text)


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
        for password in ("short", 5, "x" * 201):
            await post("backup/make", {"password": password}, 400)
        with self.assertLogs("lampui", "INFO") as logs:
            answer, made = await post("backup/make", {"password": "a good password"})
            self.assertEqual(answer.headers["Cache-Control"], "no-store")
            for wrong in ({"mark": None, "keepNetworks": True}, {"mark": made["mark"], "keepNetworks": 1}, {"mark": made["mark"]}, {"mark": "x", "keepNetworks": True}):
                await post("start-over", wrong, 400)
            await post("start-over", {"mark": made["mark"], "keepNetworks": False})
            for wrong in ([], "x", [5], ["dev-plug"], None):
                await post("bridges/add", {"bridges": wrong}, 400)
            await post("bridges/add", {"bridges": [NORTH, SOUTH]})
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
