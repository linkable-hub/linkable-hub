# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""A lamp number that goes to another lamp, or to none: nothing that was told or asked before may count for the next lamp.
And the numbers that newer bridge firmware tells count as taken. All lamps, keys and IDs are made up."""
import copy
import json
import unittest
from dataclasses import replace
from unittest import mock

from newer import NORTH, SOUTH, newer, report
import test_addon
import test_networks
from test_export import only_own
from test_networks import ID1, ID2, ID3, KEY, Bridge, export

from lampui import importers, pairing, world
from lampui.networks import Lamp, Removed, Unsure

OLD = Lamp(30, "Old", "rgbw", 43169, ID3, bridge=NORTH)
RUNS = {"preset": "rg_color", "speed": 50, "at": 5, "look": None}
TABLES, LIGHT_TABLES = ("reports", "stats", "info", "earlier"), ("replies", "asked")


def remember(hub, number=30, light="light.porch"):
    """What bridges and lamps have told of this number, on both bridges, and an effect that runs in its light."""
    store, look = hub.store, {"on": True, "brightness": 9, "color": None, "at": 5}
    store["numbers"][light] = number
    for bridge in (NORTH, SOUTH):
        hub.on_event("esphome.fastcon_lamp_report", report(bridge, number, "confirmed", age_s="1", signal="-50")["data"], 5)
        store["stats"][f"{bridge}/{number}"] = {"rssi": None, "heardAt": 5, "queries": 1, "answered": 1, "rate": 1, "at": 5}
        store["info"][f"{bridge}/{number}"] = {"type": 43169, "version": None, "caps": None, "group": None, "at": 5}
        store["earlier"][f"{bridge}/{number}"] = 4
    store["replies"][light] = store["asked"][light] = look
    hub.running[light] = RUNS
    hub.asking[light] = 5


def left(hub, number=30, light="light.porch"):
    """What of that is still there."""
    return ({f"{t} {b}" for t in TABLES for b in (NORTH, SOUTH) if f"{b}/{number}" in hub.store[t]}
            | {t for t in LIGHT_TABLES if light in hub.store[t]} | {"running"} & {light in hub.running and "running"} | {"asking"} & {light in hub.asking and "asking"})


class NewLamp(test_networks.Pair):
    """Only the tests below, not those of the parent."""
    async def test_paired_with_a_number_that_was_used_before(self):
        hub = self.bridge()
        await self.search()
        remember(hub)
        del hub.store["numbers"]["light.porch"]
        for table in TABLES:                                                     # these alone would keep the number taken
            for bridge in (NORTH, SOUTH):
                value = hub.store[table].pop(f"{bridge}/30")
                if table == "reports":
                    hub.store[table][f"{bridge}/30"] = {**value, "heardAt": None}
        self.assertIn("reports " + NORTH, left(hub))
        self.join()
        self.assertFalse({x for x in left(hub) if x.startswith("reports")})
        await self.reach("done")

    async def test_the_bridge_says_that_the_number_is_used(self):
        """By a light, by a group for a lamp without a light of its own, or by a lamp's answer."""
        hub = self.bridge()
        hub.on_event("esphome.fastcon_light_entity", {"device_id": NORTH, "object_id": "x", "group": "true", "light_ids": "40,41"}, 5)
        hub.world.lamps["light.porch"]["unique_id"] = "made-up-light-x"
        hub.on_event("esphome.fastcon_lamp_report", report(SOUTH, 42, "confirmed", age_s="1")["data"], 5000)
        hub.on_event("esphome.fastcon_lamp_report", report(SOUTH, 43, "no_answer")["data"], 5)
        for number in (40, 41, 42):
            with self.subTest(number), self.assertRaisesRegex(pairing.Problem, "in use"):
                hub.pairing.search(NORTH, self.garden, number)
        view = next(b for b in hub.view()["pair"]["bridges"] if b["id"] == NORTH)
        self.assertEqual({40, 41, 42, 43} & set(view["used"]), {40, 41, 42})
        self.assertNotIn("light.porch", hub.store["numbers"])
        await self.search(43)


    async def test_a_lamp_gets_a_new_number(self):
        """Nobody has the old one then. In another network, the number that the lamp has just got is not touched."""
        for old, stays in ((Lamp(5, "Old", "rgbw", 43169, ID1, bridge=NORTH), False), (Lamp(5, "Old", "rgbw", 43169, ID1), False),
                           (Lamp(5, "Old", "rgbw", 43169, ID2, bridge=NORTH), True)):
            with self.subTest(old=old):
                hub = self.bridge(lamps=[old])
                remember(hub, 5)
                del hub.store["numbers"]["light.porch"]
                await self.search()
                self.join(again=True)
                await self.reach("done")
                self.assertEqual(len({x for x in left(hub, 5) if " " in x}), 8 if stays else 0)
                self.assertEqual(hub.pairing.number_problem(NORTH, hub.networks.get(self.garden), 5) is None, not stays)

    async def test_a_lamp_moves_to_another_network_with_its_number(self):
        hub = self.bridge()
        hub.networks.add("Terrace", None, [Lamp(30, "Old", "rgbw", 43169, ID1)])
        await self.search(31)
        self.join(again=True)
        remember(hub)                                                            # told while it was being paired
        await self.reach("done")
        self.assertEqual(len({x for x in left(hub) if " " in x}), 8)

    async def test_a_pairing_that_failed_forgets_nothing_of_the_old_number(self):
        hub = self.bridge(lamps=[Lamp(5, "Old", "rgbw", 43169, ID1, bridge=NORTH)])
        remember(hub, 5)
        await self.search()
        hub.mode = "refuse"
        self.join(again=True)
        await self.reach("failed")
        self.assertEqual(len({x for x in left(hub, 5) if " " in x}), 8)


class Requests(test_addon.Web):
    """Only the tests below, not those of the parent."""
    async def begin(self, *lamps, **reserved):
        self.hub = Bridge()
        self.addAsyncCleanup(self.hub.stop)
        self.garden = self.hub.networks.add("Garden", KEY, lamps, **reserved)
        return await self.client(self.hub)

    async def test_a_number_is_freed(self):
        for doubt in (False, True):
            with self.subTest(doubt=doubt):
                client = await self.begin(*[] if doubt else [OLD], unsure={30: Unsure(ID3, NORTH)} if doubt else None)
                remember(self.hub)
                remember(self.hub, 10, "light.oak_10")
                others = left(self.hub, 10, "light.oak_10")
                self.assertEqual(len(others), 12)
                if not doubt:
                    await self.post(client, "networks/remove", {"network": self.garden, "numbers": [30]})
                self.assertEqual(len(left(self.hub)), 12)                        # it still has the number
                answer = await self.post(client, "networks/free", {"network": self.garden, "numbers": [30], "doubt": doubt})
                self.assertEqual((answer.status, left(self.hub)), (200, set()))
                self.assertEqual(left(self.hub, 10, "light.oak_10"), others)

    async def test_a_number_is_freed_without_home_assistant(self):
        client = await self.begin(OLD)
        remember(self.hub)
        self.hub.networks.remove(self.garden, [30])
        self.hub.world = None
        self.assertEqual((await self.post(client, "networks/free", {"network": self.garden, "numbers": [30], "doubt": False})).status, 200)
        self.assertNotIn(f"reports {NORTH}", left(self.hub))

    async def free(self, client, number=30, doubt=False):
        """The page's answer to why the number is still in use."""
        if not doubt:
            self.hub.networks.remove(self.garden, [number])
        answer = await self.post(client, "networks/free", {"network": self.garden, "numbers": [number], "doubt": doubt})
        self.assertEqual(answer.status, 200)
        return (await answer.json())["used"].get(str(number))

    def problem(self, number=30, bridge=NORTH):
        return self.hub.pairing.number_problem(bridge, self.hub.networks.get(self.garden), number)

    async def test_a_number_is_freed_and_nobody_knows_the_bridge(self):
        """Of an imported lamp, or one whose bridge is in another Home Assistant or gone."""
        for bridge in (None, "dev-elsewhere"):
            for away in (False, True):
                with self.subTest(bridge=bridge, away=away):
                    client = await self.begin(replace(OLD, bridge=bridge))
                    remember(self.hub)
                    remember(self.hub, 3, "light.oak_1")
                    there = self.hub.world
                    if away:
                        self.hub.world = None
                    else:
                        del self.hub.store["numbers"]["light.porch"]
                    self.assertEqual(await self.free(client), {"why": "nobody", "names": []} if away else None)
                    self.assertFalse({x for x in left(self.hub) if " " in x})
                    self.assertEqual(len(left(self.hub, 3, "light.oak_1")), 12)
                    self.hub.world = there
                    self.hub.store["numbers"].pop("light.porch", None)
                    self.assertIsNone(self.problem())

    async def test_a_light_without_a_known_bridge(self):
        client = await self.begin(replace(OLD, bridge=None))
        remember(self.hub)
        self.assertEqual(await self.free(client), {"why": "light", "names": []})
        self.assertEqual(left(self.hub), set())
        self.assertRegex(self.problem(), "in use on this bridge")

    async def test_another_network_has_the_number_too(self):
        """Nobody can tell whose data it is, so it stays, and the page says where the number is in use."""
        for ours, theirs in ((None, None), (None, NORTH), (NORTH, NORTH), (NORTH, SOUTH)):
            for how in ("lamps", "removed", "unsure"):
                with self.subTest(ours=ours, theirs=theirs, how=how):
                    client = await self.begin(replace(OLD, bridge=ours))
                    other = Lamp(30, "Fern", "rgbw", 43169, ID1, bridge=theirs)
                    self.hub.networks.add("Terrace", None, **{how: {"lamps": [other], "removed": {30: Removed(other, 5)}, "unsure": {30: Unsure(ID1, theirs)}}[how]})
                    remember(self.hub)
                    self.assertEqual(await self.free(client), {"why": "network", "names": ["Terrace"]})
                    self.assertEqual(len(left(self.hub)), 12)

    async def test_another_network_that_these_bridges_do_not_use(self):
        client = await self.begin(OLD)
        self.hub.networks.add("Terrace", None, [Lamp(30, "Fern", "rgbw", 43169, ID1)])
        remember(self.hub)
        del self.hub.store["numbers"]["light.porch"]
        self.assertIsNone(await self.free(client))
        self.assertFalse({x for x in left(self.hub) if " " in x})

    async def test_the_partner_is_remembered(self):
        """Without the link's sensor nobody can tell the partner any more. Other bridges keep what they told."""
        for partner in (SOUTH, None):
            with self.subTest(partner=partner):
                client = await self.begin(OLD)
                remember(self.hub)
                self.hub.store["partners"].clear()
                if partner:
                    self.hub.store["partners"][NORTH] = partner
                with mock.patch.object(world.World, "partner", return_value=None):
                    await self.free(client)
                    self.assertEqual({x for x in left(self.hub) if SOUTH in x}, set() if partner else {f"{t} {SOUTH}" for t in TABLES})
                self.assertFalse({x for x in left(self.hub) if NORTH in x})

    async def test_the_bridge_still_names_the_number(self):
        client = await self.begin(OLD)
        self.hub.tell(f"off|30,{ID3},43169,ok;")
        self.assertIn(30, self.hub.world.pairing_numbers(NORTH))
        self.assertEqual(await self.free(client), {"why": "list", "names": []})
        self.assertRegex(self.problem(), "in use on this bridge")
        self.hub.tell("off|")                                                    # the next search empties the list
        self.assertIsNone(self.problem())

    async def test_a_doubt_about_the_number_of_a_listed_lamp(self):
        client = await self.begin(OLD, unsure={30: Unsure(ID1, NORTH)})
        remember(self.hub)
        await self.free(client, doubt=True)
        self.assertEqual(len(left(self.hub)), 12)
        self.assertEqual(self.hub.networks.get(self.garden).unsure, {})

    async def test_a_lamp_whose_number_is_in_doubt_too(self):
        client = await self.begin(OLD, unsure={30: Unsure(ID1, NORTH)})
        remember(self.hub)
        self.assertEqual(await self.free(client), {"why": "doubt", "names": []})
        await self.free(client, doubt=True)
        self.assertEqual(left(self.hub), set())

    async def test_a_network_is_deleted(self):
        """A light that Home Assistant still has keeps its data: the lamp was not reset."""
        for light, bridge in ((True, NORTH), (False, NORTH), (False, None)):
            with self.subTest(light=light, bridge=bridge):
                client = await self.begin(replace(OLD, bridge=bridge))
                remember(self.hub)
                if not light:
                    del self.hub.store["numbers"]["light.porch"]
                mark = self.hub.network_mark(self.garden)
                self.assertEqual((await self.post(client, "networks/delete", {"network": self.garden, "mark": mark})).status, 200)
                self.assertEqual(len({x for x in left(self.hub) if " " in x}), 8 if light else 0)
                self.assertEqual("running" in left(self.hub), True)

    async def test_a_network_is_deleted_and_another_has_the_number(self):
        client = await self.begin(OLD)
        self.hub.networks.add("Terrace", None, [replace(OLD, device_id=ID1)])
        remember(self.hub)
        del self.hub.store["numbers"]["light.porch"]
        await self.post(client, "networks/delete", {"network": self.garden, "mark": self.hub.network_mark(self.garden)})
        self.assertEqual(len({x for x in left(self.hub) if " " in x}), 8)

    def own(self, number=30, network=None):
        """A light of this computer's Bluetooth comes into Home Assistant."""
        hub, network = self.hub, network or self.garden
        name, there = f"light.own_{network}_{number}", hub.world
        there.lamps[name] = {"entity_id": name, "device_id": f"dev-{network}", "unique_id": f"{world.BLUETOOTH}_{network}_{number}"}
        there.bluetooth[name] = there.lamps[name]["unique_id"]
        there.bridges[f"dev-{network}"], there.sensors[f"dev-{network}"] = {"id": f"dev-{network}", "name": "Own"}, {}
        hub._know_own_lights()
        return name

    def told(self, name):
        look = {"on": True, "brightness": 9, "color": None, "at": 5}
        self.hub.store["replies"][name] = self.hub.store["asked"][name] = look
        self.hub.running[name], self.hub.asking[name] = RUNS, 5

    async def test_the_light_of_a_freed_bluetooth_lamp(self):
        """It has left Home Assistant before, which is the usual order, or nobody can see Home Assistant right now."""
        everything = {*LIGHT_TABLES, "running", "asking"}
        for when in ("there", "gone", "disconnected", "restarted"):
            with self.subTest(when=when):
                client = await self.begin(replace(OLD, bridge=None))
                terrace = self.hub.networks.add("Terrace", None, [Lamp(30, "Fern", "rgbw", 43169, ID1)])
                own, other, near = self.own(), self.own(network=terrace), self.own(31)
                for name in (own, other, near):
                    self.told(name)
                if when != "there":
                    for table in (self.hub.world.lamps, self.hub.world.bluetooth):
                        del table[own]
                    self.hub._know_own_lights()
                if when == "disconnected":
                    self.hub.world = None
                if when == "restarted":
                    self.hub.store.load(json.loads(json.dumps(self.hub.store.data)))
                await self.free(client)
                self.assertEqual({t for t in left(self.hub, 30, own) if " " not in t}, set())
                for name in (other, near):
                    self.assertEqual({t for t in left(self.hub, 30, name) if " " not in t}, everything)

    async def test_a_bluetooth_light_of_no_saved_network(self):
        """One that is about to leave Home Assistant. It is not the light of a bridge, whichever that is."""
        client = await self.begin(replace(OLD, bridge=None))
        own = self.own(network="abcdabcd")
        self.told(own)
        self.assertIsNone(await self.free(client))
        self.assertEqual(len({t for t in left(self.hub, 30, own) if " " not in t}), 4)

    async def test_what_the_bluetooth_lamp_showed(self):
        """The light of the next lamp has the same unique ID, and may come before anybody has seen the old one go."""
        client = await self.begin(replace(OLD, bridge=None))
        unique_id = f"{world.BLUETOOTH}_{self.garden}_30"
        self.hub.bluetooth = mock.Mock(looks={unique_id: {"on": True}, "other": {"on": True}}, stop=mock.AsyncMock())
        await self.free(client)
        self.assertEqual(self.hub.bluetooth.looks, {"other": {"on": True}})

    async def test_a_light_that_is_not_our_own_any_more(self):
        await self.begin()
        name = self.own()
        del self.hub.world.bluetooth[name]
        self.hub._know_own_lights()
        self.assertEqual(self.hub.store["bluetooth"], {})

    async def test_a_group_ends_with_its_last_lamp(self):
        client = await self.begin(OLD)
        remember(self.hub)
        self.hub.on_event("esphome.fastcon_light_entity", {"device_id": NORTH, "object_id": "all", "group": "true", "light_ids": "30"}, 5)
        self.hub.world.lamps["light.all_oaks"]["unique_id"] = "made-up-light-all"
        self.hub.running["light.all_oaks"] = RUNS
        self.hub.networks.remove(self.garden, [30])
        await self.post(client, "networks/free", {"network": self.garden, "numbers": [30], "doubt": False})
        self.assertEqual(self.hub.running, {})

    async def test_the_number_of_a_light_is_changed(self):
        client = await self.begin()
        remember(self.hub)
        same = {"lamp": "light.porch", "number": 30, "kind": "lamp"}
        await self.post(client, "lamp", same)
        self.assertEqual(len(left(self.hub)), 12)
        await self.post(client, "lamp", {**same, "number": 31})
        self.assertEqual({t for t in left(self.hub) if " " not in t}, set())
        self.assertIn(f"reports {NORTH}", left(self.hub))                        # that is about lamp 30, whatever this light is

    async def test_an_import_gives_the_number_to_another_lamp(self):
        for device_id, gone in ((ID1, True), (ID2, False)):
            with self.subTest(gone=gone):
                client = await self.begin(Lamp(3, "Shed", "rgbcw", 43050, device_id, bridge=NORTH))
                remember(self.hub, 3)
                read = await (await self.post(client, "import/read", {"text": export(devices=[{"addr": 3, "name": "Porch", "type": 43050, "did": ID2}]), "password": None})).json()
                answer = await self.post(client, "import/save", {"ticket": read["ticket"], "network": 0, "target": self.garden, "name": "", "lights": [], "take": [3]})
                self.assertEqual((answer.status, self.hub.networks.get(self.garden).lamp(3).name), (200, "Porch"))
                self.assertEqual(len(left(self.hub, 3)), 0 if gone else 12)

    async def bring(self, before, new, take=True, **reserved):
        """An import of lamp 3 over what is saved there. Returns how much is still known."""
        client = await self.begin(*before, **reserved)
        remember(self.hub, 3)
        read = await (await self.post(client, "import/read", {"text": export(devices=[{"addr": 3, "type": 43050, **new}]), "password": None})).json()
        stays = [s["number"] for s in next(t for t in read["networks"][0]["targets"] if t["id"] == self.garden)["stays"]]
        answer = await self.post(client, "import/save", {"ticket": read["ticket"], "network": 0, "target": self.garden, "name": "", "lights": [], "take": [n for n in stays if take]})
        self.assertEqual(answer.status, 200)
        return len(left(self.hub, 3))

    async def test_an_import_without_device_ids(self):
        """The same decision as in the preview: without two device IDs the names count."""
        def shed(device_id=None, name="Shed"):
            return Lamp(3, name, "rgbcw", 43050, device_id, bridge=NORTH)
        porch, known, same = {"name": "Porch"}, {"name": "Porch", "did": ID2}, {"name": "Shed", "did": ID2}
        for text, before, new, gone in (("no ID at all", shed(), porch, True), ("only the new one has one", shed(), known, True),
                                        ("only the old one has one", shed(ID1), porch, True), ("it is the same", shed(), {"name": "Shed"}, False),
                                        ("it is the same, now with an ID", shed(), same, False)):
            for how in ("lamps", "removed"):
                if how == "removed" and not gone:
                    continue
                with self.subTest(text, how=how):
                    left_over = await self.bring([before], new) if how == "lamps" else await self.bring([], new, removed={3: Removed(before, 5)})
                    self.assertEqual(left_over, 0 if gone else 12)
        with self.subTest("the user keeps the old one"):
            self.assertEqual(await self.bring([shed()], porch, take=False), 12)

    async def test_an_import_puts_a_removed_lamp_back(self):
        old = Lamp(3, "Shed", "rgbcw", 43050, ID2, bridge=NORTH)
        self.assertEqual(await self.bring([], {"name": "Porch", "did": ID2}, removed={3: Removed(old, 5)}), 12)
        self.assertEqual(await self.bring([], {"name": "Porch", "did": ID1}, removed={3: Removed(old, 5)}), 0)

    async def test_an_import_on_a_number_in_doubt(self):
        for device_id, gone in ((ID2, False), (ID1, True), (None, True)):
            with self.subTest(device_id=device_id):
                self.assertEqual(await self.bring([], {"name": "Porch", "did": ID2}, unsure={3: Unsure(device_id, NORTH)}), 0 if gone else 12)

    def test_newer_ids_of_the_lights(self):
        """Home Assistant's newer IDs hold the name of a light and not its object ID. The same is known with both."""
        def known(change=lambda row, event: None):
            raw = newer(test_addon.FIXTURE)
            events = {e["data"]["object_id"]: e["data"] for e in raw["events"] if e["type"] == "esphome.fastcon_light_entity"}
            for row in raw["entities"]:
                own = str(row.get("unique_id")).partition("-light-")[2]
                if own in events:
                    change(row, events[own])
            hub = test_addon.hubs.FixtureHub(test_addon.Store(), raw, "garden")
            return {i: (hub.world.number(i, hub.store), hub.world.kind(i, hub.store), hub.world.members(i, hub.store)) for i in hub.world.lamps}

        def rename(row, event):
            event["name"] = f"Lämp / {event['object_id']}-light-"
            row["unique_id"] = f"02:00:00:00:00:01/0/light/{event['name']}"
        before = known()
        self.assertTrue(any(number for number, _, _ in before.values()) and any(members for _, _, members in before.values()))
        self.assertEqual(known(rename), before)

    # Made-up lights with Home Assistant's newer IDs: (entity ID, ID, device, name in the registry)
    MAC = "02:00:00:00:00:01"

    def lights(self, *rows, more=()):
        """A hub with these lights only, on the North bridge and its made-up sub-device "Porch box"."""
        raw = copy.deepcopy(test_addon.FIXTURE)
        row = next(r for r in raw["entities"] if r["entity_id"] == "light.oak_1")
        raw["devices"].append({"id": "dev-box", "name": "Porch box", "name_by_user": None, "area_id": "drive", "via_device_id": NORTH})
        raw["devices"].append({"id": "dev-far", "name": "Not of a bridge", "name_by_user": None, "area_id": None, "via_device_id": "dev-hub"})
        raw["entities"] = [r for r in raw["entities"] if not r["entity_id"].startswith("light.")] + [
            {**row, "entity_id": f"light.{entity}", "unique_id": unique, "device_id": device, "original_name": name, "area_id": None, **extra} for entity, unique, device, name, extra in rows]
        raw["settings"], raw["events"] = {**raw["settings"], "numbers": {}, "kinds": {}}, []
        return test_addon.hubs.FixtureHub(test_addon.Store(), raw, "garden")

    @staticmethod
    def tell(hub, number, name, object_id, **more):
        hub.on_event("esphome.fastcon_light_entity", {"device_id": NORTH, "name": name, "object_id": object_id, "group": "false", "light_ids": str(number), **more}, 5)

    def numbers_of(self, hub):
        return {i.partition(".")[2]: hub.world.number(i, hub.store) for i in hub.world.lamps}

    def test_a_name_and_an_object_id_alike(self):
        """The object ID of one light is the name of another. The order in which the bridge tells them must not matter."""
        rows = [("one", f"{self.MAC}/0/light/Garden Light", NORTH, "Garden Light", {}), ("two", f"{self.MAC}/0/light/garden_light", NORTH, "garden_light", {})]
        for order in (1, -1):
            hub = self.lights(*rows)
            for number, name, object_id in [(1, "Garden Light", "garden_light"), (2, "garden_light", "garden_light_2")][::order]:
                self.tell(hub, number, name, object_id)
            self.assertEqual(self.numbers_of(hub), {"one": 1, "two": 2})

    def test_a_light_without_a_name(self):
        """name: None. It has the name of its device, and nothing at the end of its ID."""
        hub = self.lights(("bare", f"{self.MAC}/0/light/", NORTH, None, {}), ("box", f"{self.MAC}/77/light/", "dev-box", None, {}))
        self.assertEqual(self.numbers_of(hub), {"bare": None, "box": None})
        self.tell(hub, 5, "BLE Bridge North", "ble_bridge_north", sub_device="0")
        self.tell(hub, 6, "Porch box", "porch_box", sub_device="77")
        self.assertEqual(self.numbers_of(hub), {"bare": 5, "box": 6})

    def test_lights_on_sub_devices(self):
        rows = [("main", f"{self.MAC}/0/light/Light", NORTH, "Light", {}), ("sub", f"{self.MAC}/77/light/Light", "dev-box", "Light", {}),
                ("lone", f"{self.MAC}/77/light/Lone", "dev-box", "Lone", {}), ("far", f"{self.MAC}/9/light/Far", "dev-far", "Far", {})]
        hub = self.lights(*rows)
        self.assertEqual(set(self.numbers_of(hub)), {"main", "sub", "lone"})
        view = {l["id"]: l for l in hub.view()["lamps"]}
        self.assertEqual((view["light.sub"]["bridge"], view["light.sub"]["areaId"], view["light.main"]["areaId"]), ("North bridge", "drive", "shed"))
        # Firmware that does not say the sub-device: of two with one name nobody knows which is meant.
        for number, name in ((1, "Light"), (2, "Light"), (3, "Lone")):
            self.tell(hub, number, name, name.lower())
        self.assertEqual(self.numbers_of(hub), {"main": None, "sub": None, "lone": 3})
        for number, name, sub in ((1, "Light", "0"), (2, "Light", "77"), (3, "Lone", "77")):
            self.tell(hub, number, name, name.lower(), sub_device=sub)
        self.assertEqual(self.numbers_of(hub), {"main": 1, "sub": 2, "lone": 3})
        # The older IDs of Home Assistant.
        hub = self.lights(("main", "020000000001-light-light", NORTH, "Light", {}), ("sub", "020000000001-light-light@77", "dev-box", "Light", {}))
        for number, sub in ((1, "0"), (2, "77")):
            self.tell(hub, number, "Light", "light", sub_device=sub)
        self.assertEqual(self.numbers_of(hub), {"main": 1, "sub": 2})

    def test_a_renamed_light_leaves_nothing_behind(self):
        """In the store, so the old name can be given to another lamp. What an older version of the add-on saved counts until the bridge has told it anew."""
        hub = self.lights(("new", f"{self.MAC}/0/light/New", NORTH, "New", {}), ("off", f"{self.MAC}/0/light/Off", NORTH, "Off", {"disabled_by": "user"}))
        entry = {"group": False, "lights": [4]}
        hub.store["entities"].update({f"{NORTH}/New": entry, "dev-away/Old": entry})
        self.assertEqual(self.numbers_of(hub), {"new": 4})
        for number, name in ((5, "Old"), (5, "New"), (6, "Off")):
            self.tell(hub, number, name, name.lower(), sub_device="0")
        hub.store.dirty = False
        hub._forget_old_names()
        self.assertEqual(self.numbers_of(hub), {"new": 5})
        self.assertEqual(set(hub.store["entities"]), {f"{NORTH}/New", f"{NORTH}/name/0/New", f"{NORTH}/name/0/Off", "dev-away/Old"})
        self.assertTrue(hub.store.dirty)

    def test_a_light_whose_number_the_bridge_tells(self):
        """The import matches it by that number and never stores a number for it."""
        raw = newer(test_addon.FIXTURE)
        hub = test_addon.hubs.FixtureHub(test_addon.Store(), raw, "garden")
        mesh, = importers.read(export(devices=[{"addr": 12, "name": "x", "type": 43050}, {"addr": 5, "name": "Oak 10", "type": 43169}]), None)
        self.assertEqual([(m["number"], m["light"], m["by"]) for m in importers.matches(hub.world, hub.store, mesh)], [(12, "light.porch", "number")])


only_own(Requests, test_addon.Web)
only_own(NewLamp, test_networks.Pair)

if __name__ == "__main__":
    unittest.main()
