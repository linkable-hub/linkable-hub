#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Removing a light and bringing it back: what leaves, what stays, and that no lamp ever gets a command for it. Made-up homes, nothing is sent."""
import asyncio
import copy
import dataclasses
import json
import re
import time
import unittest
from unittest import mock

import test_addon as base                                                          # first: it finds the add-on
from test_addon import hubs, until
from test_one_lamp import A, B, N, NORTH, SOUTH, entry, home, ids, saved, turn_off_bridge, with_own
from twin_home import slot

from lampui import backup, calls, importers, removal
from lampui.calls import Allowed, Call, NotReady, NotTaken, Refused, check
from lampui.networks import Change, Lamp, NotSaved, Pending
from lampui.pairing import Problem
from lampui.store import ENTRY, Store

POND, POND_SOUTH = "light.pond", "light.pond_south"
REMOVE, LIST, ADD = (f"ble_bridge_north_fastcon_slot_{a}" for a in ("remove", "list", "add"))
SLOT = f"slot:{NORTH}/30"


def pond(*also, **more):
    def change(raw):
        slot(raw, NORTH, POND, "Pond", 30, **more)
        for other in also:
            other(raw)
    return change


def pond_south(raw):
    slot(raw, SOUTH, POND_SOUTH, "Pond south", 30, 4000000002)


class Base(unittest.IsolatedAsyncioTestCase):
    async def remove(self, hub, light):
        return await hub.removal.remove(light, hub.there().ways(light))

    def rows(self, hub):
        return [(r["id"], r["name"], r["bridge"], r["number"]) for r in hub.view()["removedLights"]]


class FromTheConfiguration(Base):
    async def test_it_leaves_the_app_everywhere(self):
        hub = home()
        before = hub.view()
        self.assertEqual(entry(hub, N)["removal"], {"slot": [], "config": ["North bridge"], "network": [], "again": True, "ways": [N], "problem": None})
        self.assertIn(N, [l["id"] for l in before["map"]["lamps"]])
        self.assertIn(N, str(before["questions"]))                                         # perhaps the same lamp as the one of West
        self.assertEqual(await self.remove(hub, N), [])
        self.assertEqual(hub.sent, [])                                                     # nobody was told anything
        after = hub.view()
        text = json.dumps({k: v for k, v in after.items() if k != "removedLights"})
        self.assertNotIn(f'"{N}"', text)
        self.assertEqual(after["questions"], [q for q in before["questions"] if N not in str(q)])
        self.assertEqual(next(b["lamps"] for b in after["bridges"] if b["id"] == NORTH), next(b["lamps"] for b in before["bridges"] if b["id"] == NORTH) - 1)
        self.assertEqual(entry(hub, "light.all_oaks")["members"][1], {"number": 2, "id": None, "name": None, "removed": True})
        self.assertNotIn("removed", entry(hub, "light.all_oaks")["members"][0])
        self.assertNotIn(N, hub.world.allowed().lights)
        self.assertEqual(self.rows(hub), [(N, "Oak 2", "North bridge", None)])
        with self.assertRaises(Refused):
            await hub.call(Call("light", "turn_on", {"entity_id": [N]}))

    async def test_its_number_is_not_free(self):
        hub = home()
        known = {b["id"]: b["used"] for b in hub.pairing.view()["bridges"]}
        for table in ("info", "stats", "reports"):                                         # so that only the light itself knows the number
            hub.store[table].clear()
        await self.remove(hub, "light.oak_10")
        self.assertIn(10, known[NORTH])
        self.assertIn(10, hub.pairing.used_at(NORTH))
        self.assertIn(10, hub.pairing.used_at(SOUTH))                                      # linked
        self.assertTrue(hub.has_light(10, {NORTH}))
        self.assertTrue(hub.world.number_taken("light.porch", 10, hub.store))
        networks, _ = saved((5, NORTH))
        self.assertIn("in use", hub.pairing.number_problem(NORTH, networks.all()[0], 10))

    async def test_no_hint_that_its_bridge_needs_a_flash(self):
        networks, _ = saved((2, NORTH), (1, NORTH))
        hub = home(networks=networks)
        lit = hub._lamps_with_a_light()
        await self.remove(hub, N)
        self.assertEqual(hub._lamps_with_a_light(), lit)

    async def test_an_import_does_not_offer_it(self):
        hub = home()
        mesh = {"lights": [{"light_id": 2, "name": "Oak 2"}]}
        self.assertIn(N, [m["light"] for m in importers.matches(hub.world, hub.store, mesh)])
        await self.remove(hub, N)
        self.assertNotIn(N, [m["light"] for m in importers.matches(hub.world, hub.store, mesh)])

    async def test_a_silent_lamp_that_was_removed_is_not_counted(self):
        hub = home()
        silent = [l["id"] for l in hub.view()["lamps"] if l["status"] == "no_answer"]
        self.assertIn("light.oak_10", silent)
        await self.remove(hub, "light.oak_10")
        self.assertEqual([l["id"] for l in hub.view()["lamps"] if l["status"] == "no_answer"], [i for i in silent if i != "light.oak_10"])

    async def test_it_comes_back_as_it_was(self):
        hub = home()
        hub.store["numbers"][N], hub.store["places"][N] = 44, {"x": .5, "y": .5}
        before = entry(hub, N)
        await self.remove(hub, N)
        await hub.removal.add(N)
        self.assertEqual({k: v for k, v in entry(hub, N).items() if k != "shownAt"}, {k: v for k, v in before.items() if k != "shownAt"})
        self.assertEqual((self.rows(hub), hub.store["removed"], hub.sent), ([], {}, []))
        with self.assertRaises(Problem):
            await hub.removal.add(N)

    async def test_it_stays_removed(self):
        """After a restart, after Home Assistant's own changes, and while its bridge is not added."""
        hub = home()
        await self.remove(hub, N)
        store = Store()
        store.load(copy.deepcopy(hub.store.data))

        def renamed(raw):
            next(r for r in raw["entities"] if r["entity_id"] == N)["entity_id"] = "light.other_name"
            next(s for s in raw["states"] if s["entity_id"] == N)["entity_id"] = "light.other_name"
            raw["settings"] = store.data
        again = home(renamed, store=store)
        self.assertNotIn("light.other_name", again.world.lamps)
        await again.removal.add(N)
        self.assertIn("light.other_name", again.world.lamps)
        hub.start_over.remove(NORTH)
        self.assertEqual(self.rows(hub), [])
        hub.start_over.add([NORTH])
        self.assertEqual((N in hub.world.lamps, self.rows(hub)), (False, [(N, "Oak 2", "North bridge", None)]))

    async def test_another_light_with_its_name(self):
        """Only the same light stays away: it is known by its unique ID. Home Assistant may write that one in its newer form from some day on."""
        def has(uid):
            def change(raw):
                next(r for r in raw["entities"] if r["entity_id"] == N)["unique_id"] = uid
            return change
        for before, after, gone in (("AA-light-oak_2", "AA-light-oak_2", True), ("AA-light-oak_2", "AA/0/light/Oak 2", True), ("AA-light-oak_2", "AA-light-shed", False),
                                    ("AA/0/light/Oak 2", "AA/0/light/Shed", False), (None, None, True), (None, "AA-light-oak_2", True)):
            hub = home(has(before))
            await self.remove(hub, N)

            def later(raw, after=after, hub=hub):
                has(after)(raw)
                raw["settings"] = copy.deepcopy(hub.store.data)
            self.assertEqual(N not in home(later).world.lamps, gone, (before, after))

    async def test_both_lights_of_one_lamp(self):
        """Linked bridges: nothing of the lamp stays behind, and both lights come back together."""
        hub = home()
        self.assertEqual(entry(hub, A)["removal"]["config"], ["North bridge", hub.world.bridge_name(SOUTH)])
        with self.assertRaises(Problem):                                                   # the page has shown only one of them
            await hub.removal.remove(A, [A])
        await self.remove(hub, A)
        self.assertFalse({A, B} & set(hub.world.lamps))
        self.assertEqual(self.rows(hub), [(A, "Oak 1", f"North bridge, {hub.world.bridge_name(SOUTH)}", None)])
        await hub.removal.add(A)
        self.assertEqual(sorted(hub.there().ways(A)), sorted([A, B]))

    async def test_not_a_group_and_not_a_light_that_is_gone(self):
        hub = home()
        self.assertIsNone(entry(hub, "light.all_oaks")["removal"])
        for light in ("light.all_oaks", "light.kitchen", B):
            with self.assertRaises(Problem):
                await hub.removal.remove(light, [light])

    async def without(self, hub, *lights, **more):
        """The same home after these lights were deleted from the configuration of their bridge."""
        def change(raw):
            raw["entities"] = [e for e in raw["entities"] if e["entity_id"] not in lights]
            raw["states"] = [s for s in raw["states"] if s["entity_id"] not in lights]
            raw["settings"] = copy.deepcopy(hub.store.data)
            raw["events"] = []
            for table in ("info", "stats", "reports", "entities", "earlier"):
                raw["settings"][table] = {}
        return home(change, **more)

    async def test_its_number_stays_taken_after_the_light_is_deleted(self):
        """The lamp still has it, until the user says that it does not."""
        light, key = "light.oak_10", "light:light.oak_10"
        hub = home()
        self.assertEqual(await self.remove(hub, light), [])
        self.assertEqual({k: hub.store["removed"][key][k] for k in ("number", "where")}, {"number": 10, "where": NORTH})
        with self.assertRaises(Problem):                                                   # still in Home Assistant: nothing to give free
            hub.removal.free(key)
        hub = await self.without(hub, light)
        self.assertEqual(hub.view()["removedLights"], [{"id": key, "name": "Oak 10", "bridge": "North bridge", "number": 10, "add": False, "problem": None}])
        self.assertTrue(10 in hub.pairing.used_at(NORTH) and 10 in hub.pairing.used_at(SOUTH))
        with self.assertRaises(Problem):
            await hub.removal.add(light)
        self.assertEqual(hub.removal.free(key), [])
        self.assertEqual((self.rows(hub), 10 in hub.pairing.used_at(NORTH)), ([], False))

    async def test_a_deleted_light_that_is_there_again(self):
        light = "light.oak_10"
        hub = home()
        await self.remove(hub, light)
        hub = await self.without(hub, light)
        self.assertEqual(len(self.rows(hub)), 1)
        hub.store["numbers"]["light.porch"] = 10                                           # a new light for the same lamp
        self.assertEqual((self.rows(hub), hub.store["removed"]), ([], {}))

    async def test_a_deleted_light_in_a_saved_network(self):
        """The network keeps the number, and gives it free on its own page."""
        hub = home()
        await self.remove(hub, "light.oak_10")
        networks, network = saved((10, NORTH))
        hub = await self.without(hub, "light.oak_10", networks=networks)
        self.assertEqual((self.rows(hub), 10 in hub.pairing.used_at(NORTH)), ([], True))
        hub.removal.freed(10, NORTH)
        self.assertEqual(hub.store["removed"], {})

    async def test_an_effect_on_it_is_ended_first(self):
        """Later nobody could stop it from the app."""
        for broken, words in ((None, None), (NotReady("no"), "could not be stopped")):
            hub = home()
            hub.running[N] = {"preset": "r_jump", "speed": 5, "at": 5, "look": {"on": True, "brightness": 5, "color": None}}
            if broken:
                with mock.patch.object(hub, "_send", side_effect=broken), self.assertRaisesRegex(Problem, words):
                    await self.remove(hub, N)
                self.assertEqual((N in hub.running, N in hub.world.lamps, hub.store["removed"]), (True, True, {}))
                continue
            await self.remove(hub, N)
            self.assertEqual(([c.domain for c in hub.sent], hub.sent[0].data["entity_id"], dict(hub.running)), (["light"], [N], {}))
        hub = home()
        hub.running[N] = {"preset": "r_jump", "speed": 5, "at": 5, "look": None}
        turn_off_bridge(hub, NORTH)                                                        # nobody can stop it, and the light can go all the same
        await self.remove(hub, N)
        self.assertEqual((hub.sent, dict(hub.running), N in hub.world.lamps), ([], {}, False))

    async def test_all_or_nothing(self):
        hub = home()
        with mock.patch.object(hub.store, "save", return_value=False), self.assertRaises(NotSaved):
            await self.remove(hub, N)
        self.assertEqual((N in hub.world.lamps, hub.store["removed"]), (True, {}))


class FromANetwork(Base):
    async def test_this_computers_bluetooth(self):
        networks, network = saved((30, None))
        hub = home(with_own(network, 30), networks)
        light = f"light.own_{network}_30"
        self.assertEqual(entry(hub, light)["removal"]["network"], ["This computer"])
        await self.remove(hub, light)
        self.assertEqual((list(networks.get(network).removed), networks.get(network).lamps, hub.sent), ([30], (), []))      # its number is not free
        self.assertEqual(self.rows(hub), [(light, "Own 30", "This computer", None)])
        await hub.removal.add(light)
        self.assertEqual(([l.number for l in networks.get(network).lamps], dict(networks.get(network).removed), self.rows(hub)), ([30], {}, []))

    async def test_put_back_or_freed_on_the_page_of_the_network(self):
        for what in ("put_back", "free"):
            networks, network = saved((30, None))
            hub = home(with_own(network, 30), networks)
            await self.remove(hub, f"light.own_{network}_30")
            getattr(networks, what)(network, [30])
            self.assertEqual(self.rows(hub), [])

    async def test_with_a_light_at_a_bridge(self):
        networks, network = saved((1, NORTH))
        hub = home(with_own(network, 1), networks)
        lead = hub.there().leader(A)
        self.assertEqual({k: len(v) for k, v in entry(hub, lead)["removal"].items() if k in ("slot", "config", "network")}, {"slot": 0, "config": 2, "network": 1})
        with mock.patch.object(networks, "_save", side_effect=NotSaved("no")), self.assertRaises(NotSaved):
            await self.remove(hub, lead)
        self.assertEqual((hub.store["removed"], len(hub.world.ways(lead))), ({}, 3))       # all or nothing
        await self.remove(hub, lead)
        self.assertFalse({A, B} & set(hub.world.lamps))
        self.assertEqual(len(self.rows(hub)), 1)
        await hub.removal.add(lead)
        self.assertEqual((networks.get(network).lamp(1).number, A in hub.world.lamps), (1, True))

    async def test_not_while_a_lamp_is_paired(self):
        networks, network = saved((30, None))
        hub = home(with_own(network, 30), networks)
        networks.begin(Pending(network, NORTH, 5, Lamp(7, "New", device_id="be284a000002", bridge=NORTH)))
        self.assertIn("paired", entry(hub, f"light.own_{network}_30")["removal"]["problem"])
        hub = home(with_own(network, 30), saved((30, None))[0])
        light = next(i for i in hub.world.lamps if i.startswith("light.own_"))
        for its, free in ((hub.world.own_lamp(light)[0], False), ("another", True)):
            hub.pairing.session = mock.Mock(state="searching", bridge=NORTH, network=its)
            self.assertEqual(hub.removal._problem([light], 5) is None, free)

    async def test_all_networks_or_none(self):
        """Two saved networks: the second one cannot be saved."""
        networks, network = saved((30, None))
        hub, real = home(with_own(network, 30), networks), networks.remove

        def half(*args):
            real(*args)
            raise NotSaved("no")
        with mock.patch.object(networks, "remove", half), self.assertRaises(NotSaved):
            await self.remove(hub, f"light.own_{network}_30")
        self.assertEqual(([l.number for l in networks.get(network).lamps], hub.store["removed"]), ([30], {}))


class FromALampSlot(Base):
    async def asyncSetUp(self):
        patched = mock.patch.object(hubs.FixtureHub, "SLOT_RESTART_S", .3)
        patched.start()
        self.addCleanup(patched.stop)

    async def test_only_the_bridge_is_told(self):
        hub = home(pond())
        self.assertEqual(entry(hub, POND)["removal"], {"slot": ["North bridge"], "config": [], "network": [], "again": True, "ways": [POND], "problem": None})
        self.assertEqual(await self.remove(hub, POND), ["North bridge"])
        self.assertEqual(hub.sent, [Call("esphome", LIST), Call("esphome", REMOVE, {"light_id": 30})])      # nothing to the lamp: no light, no pairing, no reset
        self.assertEqual(entry(hub, POND)["removal"]["problem"], "Being removed. North bridge restarts.")
        with self.assertRaisesRegex(Problem, "Being removed"):
            await self.remove(hub, POND)
        await until(lambda: POND not in hub.world.lamps)
        self.assertEqual(len(hub.sent), 2)
        self.assertIsNone(hub.removal.permit)

    async def test_the_firmware_sends_nothing_to_the_lamp(self):
        """What the dialog says rests on this. Whoever changes remove_lamp() has to look at it again."""
        text = (base.HERE.parent.parent / "components/fastcon/fastcon_lamp_slots.cpp").read_text(encoding="utf-8")
        body = text.partition("bool FastconLampSlots::remove_lamp(int32_t light_id) {")[2].partition("\n}\n")[0]
        self.assertEqual(set(re.findall(r"controller_->(\w+)\(", body)), {"send_from_forget"})
        self.assertIn('say_("removed light "', body)
        self.assertIn('refuse_("Removing", "no slot has light "', body)

    async def test_its_number_stays_taken_until_it_is_given_free(self):
        hub = home(pond())
        await self.remove(hub, POND)
        await until(lambda: POND not in hub.world.lamps)
        row = (f"slot:{NORTH}/30", "Pond", "North bridge", 30)
        self.assertEqual(self.rows(hub), [row])
        self.assertIn(30, hub.pairing.used_at(NORTH))
        self.assertIn(30, hub.pairing.used_at(SOUTH))
        hub.store["stats"][f"{NORTH}/30"] = {"rssi": None, "heardAt": 5, "queries": 1, "answered": 1, "rate": 1, "at": 5}
        hub.removal.free(row[0])
        self.assertEqual((self.rows(hub), 30 in hub.pairing.used_at(NORTH)), ([], False))
        for wrong in (row[0], "slot:x/5", f"light:{N}"):
            with self.assertRaises(Problem):
                hub.removal.free(wrong)

    async def test_freed_while_its_bridge_is_not_there(self):
        """What other bridges have told of lamps with this number stays."""
        row = {"of": "slot:dev-away/30", "name": "Old", "bridge": "Away", "uid": None}
        hub = home(lambda raw: raw["settings"].update(removed={"slot:dev-away/30": row}))
        hub.store["stats"][f"{NORTH}/30"] = told = {"rssi": None, "heardAt": 5, "queries": 1, "answered": 1, "rate": 1, "at": 5}
        self.assertEqual(self.rows(hub), [])
        self.assertEqual((hub.removal.free("slot:dev-away/30"), hub.store["removed"], hub.store["stats"][f"{NORTH}/30"]), ([], {}, told))

    async def test_which_bridge_still_has_the_number(self):
        hub = home(pond(pond_south))
        await self.remove(hub, hub.there().leader(POND))
        await until(lambda: not {POND, POND_SOUTH} & set(hub.world.lamps))
        for bridge in (NORTH, SOUTH):                                                      # two rows, as if they had been removed one by one
            hub.store["removed"][f"slot:{bridge}/30"] = {"of": f"slot:{bridge}/30", "name": "Pond", "bridge": hub.world.bridge_name(bridge), "uid": None}
        self.assertEqual(hub.removal.free(SLOT), [hub.world.bridge_name(SOUTH)])
        self.assertIn(30, hub.pairing.used_at(NORTH))
        hub.store["numbers"]["light.porch"] = 30
        self.assertEqual(hub.removal.free(f"slot:{SOUTH}/30"), ["North bridge"])           # a light on the page has it
        hub.store["removed"]["light:light.old"] = {"of": "light.old", "name": "Old", "bridge": "North bridge", "uid": None, "number": 2, "where": NORTH}
        hub.world.every.pop(N)
        self.assertEqual(hub.removal.free("light:light.old"), ["North bridge"])            # only a group has it
        self.assertIn(2, hub.pairing.used_at(NORTH))

    async def test_the_answer_gets_lost(self):
        """The bridge has forgotten the lamp, and nobody heard it say so. The lamp still has its number."""
        for error, taken in ((asyncio.TimeoutError(), True), (NotReady("gone"), True), (NotTaken("no"), False)):
            hub = home(pond())
            real = hub._send

            async def send(call, error=error, taken=taken, hub=hub, real=real):
                if call.service != REMOVE:
                    return await real(call)
                self.assertIn(SLOT, hub.store["removed"])                                  # saved before the bridge is told
                if taken:
                    await real(call)
                raise error
            with mock.patch.object(hub, "_send", send), self.assertRaises(type(error)):
                await self.remove(hub, POND)
            hub.view()
            self.assertEqual((SLOT in hub.store["removed"], POND in hub.removal.leaving, 30 in hub.pairing.used_at(NORTH)), (taken, taken, True))
            if taken:
                await until(lambda hub=hub: POND not in hub.world.lamps)
                self.assertEqual([r[0] for r in self.rows(hub)], [SLOT])
                self.assertIn(30, hub.pairing.used_at(NORTH))
                self.assertIn("slot", hub.store["removed"][SLOT])                          # and it can come back

    async def test_a_no_leaves_an_earlier_entry_alone(self):
        hub = home(pond())
        before = {"of": SLOT, "name": "Before", "bridge": "North bridge", "uid": None}
        hub.store["removed"][SLOT] = before
        with mock.patch.object(hub, "_send", side_effect=NotTaken("no")), mock.patch.object(hub.removal, "_held", return_value=None), self.assertRaises(NotTaken):
            await self.remove(hub, POND)
        self.assertEqual(hub.store["removed"], {SLOT: before})

    async def test_nothing_is_told_if_the_number_cannot_be_saved(self):
        hub = home(pond())
        with mock.patch.object(hub.store, "save", return_value=False), self.assertRaisesRegex(NotSaved, "Nothing changed"):
            await self.remove(hub, POND)
        self.assertEqual(([c.service for c in hub.sent], hub.store["removed"], hub.removal.leaving), ([LIST], {}, {}))

    async def test_an_old_text_of_the_sensor_is_no_sign(self):
        """It still says that the lamp was added, because the bridge has said nothing since."""
        hub = home(pond())
        hub._set("sensor.north_slots", '1/20; added light 30 "Pond"')
        with mock.patch.object(removal, "ANSWER_S", .25), mock.patch.object(hub, "_slot_removed"):
            await self.remove(hub, POND)
        self.assertEqual((len(self.rows(hub)), entry(hub, POND)["removal"]["problem"]), (1, "Being removed. North bridge restarts."))

    async def test_added_again_by_hand(self):
        """Home Assistant never showed the light as gone: the row goes all the same, and it can be removed again."""
        for back in ("sensor", "registry"):
            hub = home(pond())
            await self.remove(hub, POND)
            self.assertEqual(len(self.rows(hub)), 1)
            if back == "sensor":
                hub._set("sensor.north_slots", '1/20; added light 30 "Pond"')
            else:
                hub.world.lamps[POND]["created_at"] = time.time() + 1
            self.assertEqual((self.rows(hub), hub.removal.leaving, entry(hub, POND)["removal"]["problem"]), ([], {}, None))

    async def test_free_keeps_what_another_light_has_told(self):
        hub = home(pond())
        await self.remove(hub, POND)
        await until(lambda: POND not in hub.world.lamps)
        key, hub.store["stats"][f"{NORTH}/30"] = f"slot:{NORTH}/30", {"rssi": None, "heardAt": 5, "queries": 1, "answered": 1, "rate": 1, "at": 5}
        row = hub.store["removed"][key]
        with mock.patch.object(hub, "sharing", return_value=["a saved network"]):
            hub.removal.free(key)
        self.assertIn(f"{NORTH}/30", hub.store["stats"])
        hub.store["removed"][key], hub.store["numbers"]["light.porch"] = row, 30
        hub.removal.free(key)
        self.assertIn(f"{NORTH}/30", hub.store["stats"])

    async def test_a_saved_network_keeps_the_number_by_itself(self):
        networks, network = saved((30, NORTH))
        hub = home(pond(), networks)
        await self.remove(hub, POND)
        await until(lambda: POND not in hub.world.lamps)
        self.assertEqual((self.rows(hub), networks.get(network).lamp(30).number), ([(SLOT, "Pond", "North bridge", None)], 30))      # no "Free number" here
        self.assertIn(30, hub.pairing.used_at(NORTH))

    async def test_the_number_that_the_bridge_told(self):
        """Not one that was typed: that could be another lamp."""
        hub = home(pond())
        hub.store["numbers"][POND] = 2
        await self.remove(hub, POND)
        self.assertEqual(hub.sent[-1].data, {"light_id": 30})
        hub = home(lambda raw: slot(raw, NORTH, POND, "Pond", None))
        hub.store["numbers"][POND] = 2
        self.assertEqual(entry(hub, POND)["removal"]["problem"], "North bridge has not told this lamp's number yet.")
        with self.assertRaises(Problem):
            await self.remove(hub, POND)
        self.assertEqual(hub.sent, [])

    async def blocked(self, hub, word):
        self.assertIn(word, entry(hub, POND)["removal"]["problem"])
        with self.assertRaisesRegex(Problem, word):
            await self.remove(hub, POND)
        self.assertEqual([c for c in hub.sent if c.service == REMOVE], [])
        self.assertIn(POND, hub.world.lamps)

    async def test_offline(self):
        hub = home(pond())
        turn_off_bridge(hub, NORTH)
        await self.blocked(hub, "offline")

    async def test_older_firmware(self):
        await self.blocked(home(pond(actions=("list", "add"))), "Update its firmware")

    async def test_offline_and_its_actions_are_gone(self):
        """Home Assistant drops them: then the light is still not taken for one of the configuration."""
        hub = home(pond(actions=()))
        turn_off_bridge(hub, NORTH)
        await self.blocked(hub, "offline")

    async def test_during_a_show(self):
        hub = home(pond())
        with mock.patch.object(hub.shows, "view", return_value=[{"playing": True, "bridge": SOUTH}]):
            self.assertIsNone(hub.removal._problem([POND], 5))
        for bridge in (NORTH, None):                                                       # None: a script, which may use any bridge
            with mock.patch.object(hub.shows, "view", return_value=[{"playing": True, "bridge": bridge}]), self.assertRaisesRegex(Problem, "show"):
                await self.remove(hub, POND)
        self.assertEqual(hub.sent, [])

    async def test_during_a_pairing(self):
        hub = home(pond())
        for state, free in (("searching", False), ("joining", False), ("found", True)):
            hub.pairing.session = mock.Mock(state=state, bridge=NORTH)
            self.assertEqual(hub.removal._problem([POND], 5) is None, free, state)
        hub.pairing.session = mock.Mock(state="searching", bridge=SOUTH)
        self.assertIsNone(hub.removal._problem([POND], 5))
        hub.pairing.session = None
        with mock.patch.object(hub.pairing, "bridge_problem", return_value="busy"):        # the bridge pairs by itself
            await self.blocked(hub, "pairing")
        networks, network = saved((1, NORTH))
        hub = home(pond(), networks)
        networks.begin(Pending(network, NORTH, 5, Lamp(7, "New", device_id="be284a000002", bridge=NORTH)))
        await self.blocked(hub, "pairing")

    async def test_during_an_install(self):
        hub = home(pond())
        with mock.patch.object(hub.install, "busy", side_effect=lambda b: "This bridge is being updated. Wait for that." if b == NORTH else None):
            await self.blocked(hub, "being updated")

    async def test_during_a_key_change(self):
        networks, network = saved((1, NORTH))
        hub = home(pond(), networks)
        networks._networks[network] = dataclasses.replace(networks.get(network), change=Change(key=b"1234"))
        self.assertIn("is being changed", hub.removal._problem([POND], 5))

    async def test_the_bridge_says_no(self):
        """A light of the configuration can look the same: a device of its own, and called "Light". Then it can only leave the app."""
        hub = home(pond())
        with mock.patch.object(removal, "ANSWER_S", .3), mock.patch.object(hub, "_slot_removed", lambda call: hub._set("sensor.north_slots", "0/20; Removing refused: no slot has light 30")), \
                self.assertRaisesRegex(Problem, "in no lamp slot"):
            await self.remove(hub, POND)
        self.assertEqual((self.rows(hub), hub.removal.leaving), ([], {}))
        self.assertEqual(entry(hub, POND)["removal"]["config"], ["North bridge"])
        self.assertEqual(await self.remove(hub, POND), [])
        self.assertEqual(self.rows(hub), [(POND, "Pond", "North bridge", None)])

    async def test_the_same_no_as_before(self):
        """Then the sensor does not change, and nothing was removed either."""
        hub = home(pond(says="0/20; Removing refused: no slot has light 30"))
        with mock.patch.object(removal, "ANSWER_S", .3), mock.patch.object(hub, "_slot_removed"), self.assertRaises(Problem):
            await self.remove(hub, POND)

    async def test_a_bridge_that_says_nothing(self):
        hub = home(pond(says=None))
        with mock.patch.object(removal, "ANSWER_S", .1):
            self.assertEqual(await self.remove(hub, POND), ["North bridge"])
        self.assertIn(POND, hub.removal.leaving)

    async def test_home_assistant_does_not_take_it(self):
        hub = home(pond())
        with mock.patch.object(hub, "_send", side_effect=calls.NotTaken), self.assertRaises(calls.NotTaken):
            await self.remove(hub, POND)
        self.assertEqual((self.rows(hub), hub.removal.leaving, hub.removal.permit), ([], {}, None))

    async def test_in_slots_of_two_linked_bridges(self):
        hub = home(pond(pond_south))
        lead = hub.there().leader(POND)
        self.assertEqual(len(entry(hub, lead)["removal"]["slot"]), 2)
        self.assertEqual(len(await self.remove(hub, lead)), 2)
        self.assertEqual(sorted(c.service for c in hub.sent if c.service.endswith("remove")), [REMOVE, REMOVE.replace("north", "south")])
        await until(lambda: not {POND, POND_SOUTH} & set(hub.world.lamps))

    async def test_one_of_two_bridges_does_not_take_it(self):
        """Then the page says which one has it still, and the number stays taken."""
        hub, send = home(pond(pond_south)), hubs.FixtureHub._send
        lead = hub.there().leader(POND)
        second = []

        async def once(self, call):
            second.extend([call] if call.service.endswith("remove") else [])
            if len(second) > 1:
                raise calls.NotTaken
            await send(self, call)
        with mock.patch.object(hubs.FixtureHub, "_send", once), self.assertRaisesRegex(Problem, "removes it.*did not take it"):
            await self.remove(hub, lead)
        self.assertEqual(len(hub.store["removed"]), 1)

    async def test_in_a_slot_and_in_the_configuration_of_the_linked_bridge(self):
        """The same lamp twice: one light goes, the other one leaves the app, and both are named before."""
        hub = home(lambda raw: slot(raw, SOUTH, POND_SOUTH, "Pond", 2, 4000000002))
        lead = hub.there().leader(N)
        said = entry(hub, lead)["removal"]
        self.assertEqual((said["slot"], said["config"]), ([hub.world.bridge_name(SOUTH)], ["North bridge"]))
        await self.remove(hub, lead)
        await until(lambda: not {N, POND_SOUTH} & set(hub.world.lamps))
        self.assertEqual(len(hub.sent), 2)
        self.assertEqual(self.rows(hub), [(f"slot:{SOUTH}/2", self.rows(hub)[0][1], f"{hub.world.bridge_name(SOUTH)}, North bridge", 2)])
        self.assertEqual(await hub.removal.add(f"slot:{SOUTH}/2"), [hub.world.bridge_name(SOUTH)])
        self.assertIn(N, hub.world.lamps)                                                  # at once: nobody has to restart for this one
        await until(lambda: POND_SOUTH in hub.world.lamps)
        self.assertEqual((self.rows(hub), hub.store["removed"]), ([], {}))


class BackInItsLampSlot(Base):
    asyncSetUp = FromALampSlot.asyncSetUp

    async def gone(self, change=None, networks=None):
        hub = home(change or pond(), networks)
        await self.remove(hub, POND)
        await until(lambda: POND not in hub.world.lamps)
        hub.sent.clear()
        return hub

    def row(self, hub):
        return next(r for r in hub.view()["removedLights"] if r["id"] == SLOT)

    async def refused(self, hub, word):
        """The row says it, and so does the answer. The bridge gets nothing."""
        self.assertIn(word, self.row(hub)["problem"])
        with self.assertRaisesRegex(Problem, word):
            await hub.removal.add(SLOT)
        self.assertEqual(([c for c in hub.sent if c.service == ADD], hub.removal.again, hub.removal.coming), ([], None, {}))

    async def says(self, hub, text, word):
        """What the bridge answers, and what the user reads then."""
        with mock.patch.object(removal, "ANSWER_S", .3), mock.patch.object(hub, "_slot_added", lambda call: hub._set("sensor.north_slots", text)), \
                self.assertRaisesRegex(Problem, word):
            await hub.removal.add(SLOT)
        self.assertEqual((self.row(hub)["add"], hub.removal.again, hub.removal.coming), (True, None, {}))

    async def test_without_a_reset(self):
        """What the slot held goes back to the bridge as it was, and the lamp gets nothing."""
        hub = await self.gone()
        self.assertEqual({**hub.store["removed"][SLOT]["slot"], "at": 0}, {"type": "rgbcw", "key": hub.world.key_ring(NORTH)["active"], "name": "Pond", "at": 0})
        self.assertEqual(self.row(hub), {"id": SLOT, "name": "Pond", "bridge": "North bridge", "number": 30, "add": True, "problem": None})
        self.assertEqual(await hub.removal.add(SLOT), ["North bridge"])
        self.assertEqual(hub.sent, [Call("esphome", ADD, {"light_id": 30, "name": "Pond", "light_type": "rgbcw", "key_number": hub.world.key_ring(NORTH)["active"]})])
        self.assertIn(30, hub.pairing.used_at(NORTH))                                      # also until the light is there
        await self.refused_again(hub)
        await until(lambda: POND in hub.world.lamps)
        self.assertEqual((self.rows(hub), hub.store["removed"], hub.removal.coming, hub.removal.again), ([], {}, {}, None))
        self.assertIsNone(entry(hub, POND)["removal"]["problem"])                          # and it can be removed again
        self.assertEqual(await self.remove(hub, POND), ["North bridge"])

    async def refused_again(self, hub):
        self.assertEqual(self.row(hub)["problem"], "North bridge restarts.")
        for what in (hub.removal.add(SLOT), None):
            with self.assertRaises(Problem):
                await what if what else hub.removal.free(SLOT)
        self.assertEqual(len(hub.sent), 1)

    async def test_the_firmware_sends_nothing_to_the_lamp(self):
        """Without this, Add would not be allowed here. Whoever changes add_() has to look at it again."""
        text = (base.HERE.parent.parent / "components/fastcon/fastcon_lamp_slots.cpp").read_text(encoding="utf-8")
        body = text.partition("bool FastconLampSlots::add_(int32_t light_id,")[2].partition("\n}\n")[0]
        self.assertEqual(set(re.findall(r"controller_->(\w+)\(", body)), {"has_key", "set_light_kvno", "assigned_kvno", "base_kvno", "send_from_forget"})
        for said in ('say_("added light " + std::to_string(light_id) + " \\"', '"light " + std::to_string(light_id) + " is \\""', '"key " + std::to_string(key_number) + " is not stored"',
                     '"all " + std::to_string', ' + " refused: "', '"another lamp has this name"'):
            self.assertIn(said, text)
        self.assertIn(f'event: {removal.EVENT}\n', (base.HERE.parent.parent / "packages/fastcon_lamp_slots.yaml").read_text(encoding="utf-8"))

    async def test_while_the_light_still_leaves(self):
        hub = home(pond())
        await self.remove(hub, POND)
        await self.refused(hub, "North bridge restarts")
        store = Store()                                                                    # the add-on restarts meanwhile
        store.load(copy.deepcopy(hub.store.data))

        def saved_before(raw):
            pond()(raw)
            raw["settings"] = copy.deepcopy(store.data)
        again = home(saved_before)
        self.assertEqual(self.row(again)["problem"], "North bridge restarts.")
        store["removed"][SLOT]["slot"]["at"] = 5                                           # long ago: the bridge has kept it
        self.assertEqual(self.rows(home(saved_before)), [])

    async def test_what_remove_waits_for(self):
        hub = await self.gone()
        for patch, word in ((mock.patch.object(hub.install, "busy", side_effect=lambda b: "This bridge is being updated." if b == NORTH else None), "being updated"),
                            (mock.patch.object(hub.shows, "plays_at", side_effect=lambda b, now: b == NORTH), "show"),
                            (mock.patch.object(hub.pairing, "bridge_problem", return_value="busy"), "pairing")):
            with patch:
                await self.refused(hub, word)
        turn_off_bridge(hub, NORTH)
        await self.refused(hub, "offline")
        networks, network = saved((1, NORTH))
        hub = await self.gone(networks=networks)
        networks._networks[network] = dataclasses.replace(networks.get(network), change=Change(key=b"1234"))
        await self.refused(hub, "is being changed")
        networks._networks[network] = dataclasses.replace(networks.get(network), change=None)
        networks.begin(Pending(network, NORTH, 5, Lamp(7, "New", device_id="be284a000002", bridge=NORTH)))
        await self.refused(hub, "pairing")

    async def test_its_number_is_taken(self):
        hub = await self.gone()
        hub.store["numbers"]["light.porch"] = 30
        await self.refused(hub, "Number 30 is another light's now.")

    async def test_no_slot_is_free(self):
        hub = await self.gone()
        hub._set("sensor.north_slots", "20/20")
        await self.refused(hub, "All lamp slots of North bridge are in use.")

    async def test_its_key_is_gone(self):
        hub = await self.gone()
        hub.store["removed"][SLOT]["slot"]["key"] = 99
        await self.refused(hub, "no longer has this lamp's key")

    async def test_the_key_of_its_network_was_changed(self):
        """Also if the number of the key stands for another one now: the flash with a new key keeps it."""
        active = (await self.gone()).world.key_ring(NORTH)["active"]
        for bridges, moved, key in (({NORTH: (active, 2)}, set(), None), ({NORTH: (None, None)}, {30}, None), ({NORTH: (active, 2)}, {30}, 2), ({NORTH: (active + 1, 3)}, set(), active),
                                    ({SOUTH: (None, None)}, set(), active)):
            hub = await self.gone()
            hub.store.dirty = False
            hub.removal.key_changed(bridges, moved)
            self.assertEqual((hub.store["removed"][SLOT]["slot"]["key"], hub.store.dirty), (key, key != active), (bridges, moved))
            if key is None:
                await self.refused(hub, "no longer has this lamp's key")
                hub.removal.free(SLOT)
                self.assertEqual(self.rows(hub), [])

    async def test_its_bridge_took_no_part_in_the_change_and_is_flashed(self):
        """Its old key had the number that the new one has now. Sent to the bridge, the lamp would never answer."""
        for bridge, want in ((NORTH, None), (SOUTH, 1)):
            hub = await self.gone()
            self.assertEqual(hub.store["removed"][SLOT]["slot"]["key"], 1)
            hub.store.dirty = False
            hub.removal.flashed(bridge, None)
            self.assertEqual((hub.store["removed"][SLOT]["slot"]["key"], hub.store.dirty), (want, want is None))
        hub.removal.flashed(NORTH, None)
        await self.refused(hub, "no longer has this lamp's key")

    async def test_what_the_bridge_refuses(self):
        hub = await self.gone()
        for text, word in (('light 30 is "Shed"', "Number 30 is another"), ("light 30: a light in the bridge's YAML has this light ID", "Number 30 is another"), ("key 1 is not stored", "no longer has"),
                           ("all 20 lamp slots are in use", "All lamp slots"), ("another lamp has this name", "has this name"), ("something new", "did not add it")):
            await self.says(hub, f"1/20; Adding refused: {text}", word)
        with mock.patch.object(removal, "ANSWER_S", .3), mock.patch.object(hub, "_slot_added"), self.assertRaisesRegex(Problem, "did not add it"):      # the same answer again: no change
            await hub.removal.add(SLOT)

    async def test_it_was_there_already(self):
        hub = await self.gone()
        with mock.patch.object(hub, "_slot_added", lambda call: hub._set("sensor.north_slots", '1/20; Adding refused: light 30 is "Pond"')):
            self.assertEqual(await hub.removal.add(SLOT), ["North bridge"])

    async def test_the_name(self):
        """The one that the app shows, if the bridge takes it. Else the one that it had there."""
        for name, sent in (("Pond by the gate", "Pond by the gate"), ("é" * 21, "Pond"), ("a\u200bb", "Pond"), (" ", "Pond")):
            hub = await self.gone()
            hub.store["removed"][SLOT]["name"] = name
            await hub.removal.add(SLOT)
            self.assertEqual([c.data["name"] for c in hub.sent], [sent], name)
        hub, taken = await self.gone(), []
        hub.store["removed"][SLOT]["name"] = "Shed"

        def added(call, real=hub._slot_added):
            taken.append(call.data["name"])
            hub._set("sensor.north_slots", "1/20; Adding refused: another lamp has this name") if call.data["name"] == "Shed" else real(call)
        with mock.patch.object(hub, "_slot_added", added):
            await hub.removal.add(SLOT)
        self.assertEqual(taken, ["Shed", "Pond"])

    async def test_a_bridge_without_the_sensor(self):
        """Then it is asked what its slots hold."""
        for held, good in (([(POND, 30)], True), ([("light.oak_1", 3)], False), ([], False)):
            hub = await self.gone(pond(says=None))
            with mock.patch.object(removal, "ANSWER_S", .2), mock.patch.object(hub, "_slot_added"), mock.patch.object(hub, "_in_slots", return_value=held), \
                    mock.patch.object(hub.world, "lamp_name", return_value="Pond"):
                if good:
                    self.assertEqual(await hub.removal.add(SLOT), ["North bridge"])
                else:
                    with self.assertRaisesRegex(Problem, "did not add it"):
                        await hub.removal.add(SLOT)
            self.assertEqual(SLOT in hub.removal.coming, good)

    async def test_nothing_is_removed_if_it_cannot_be_remembered(self):
        hub = home(pond())
        for broken in (mock.patch.object(hub, "_slot_list"), mock.patch.object(hub.removal, "heard", side_effect=lambda data: type(hub.removal).heard(hub.removal, {**data, "used": "2"}))):
            with broken, mock.patch.object(removal, "ANSWER_S", .2), self.assertRaisesRegex(Problem, "did not answer"):
                await self.remove(hub, POND)
        self.assertEqual(([c.service for c in hub.sent if c.service != LIST], self.rows(hub), hub.removal.asked), ([], [], None))

    async def test_two_bridges_tell_at_once(self):
        """The event does not say which bridge: two lamps with one number are no answer."""
        hub = home(pond())

        def both(call):
            for name in ("Pond", "Shed"):
                hub.on_event(removal.EVENT, {"light_id": "30", "key_number": "1", "light_type": "rgb", "name": name, "device_id": "be284a000011", "used": "1"}, 5)
        with mock.patch.object(hub, "_slot_list", both), self.assertRaisesRegex(Problem, "did not answer"):
            await self.remove(hub, POND)
        self.assertNotIn("be284a000011", json.dumps(hub.store.data))

    async def test_another_bridge_answers(self):
        """Its slot has the same number. What it holds must not be remembered as the lamp of this bridge."""
        for name, key, good in (("Pond", "1", True), ("pond  Light", "1", True), ("Shed", "1", False), ("Shed", "9", False)):
            hub = home(pond())
            tell = lambda call, hub=hub, name=name, key=key: hub.on_event(removal.EVENT, {"light_id": "30", "key_number": key, "light_type": "rgb", "name": name, "used": "1"}, 5)
            with mock.patch.object(hub, "_slot_list", tell):
                if good:
                    await self.remove(hub, POND)
                    self.assertEqual(hub.store["removed"][SLOT]["slot"]["name"], name)
                else:
                    with self.assertRaisesRegex(Problem, "did not answer"):
                        await self.remove(hub, POND)
                    self.assertEqual((hub.store["removed"], [c.service for c in hub.sent]), ({}, [LIST]))

    async def test_its_key_is_not_in_the_bridge_any_more(self):
        """After the flash with a new key the slot still has the old number. The lamp can leave, and only comes back with a reset."""
        hub = home(pond())
        ring = {"active": 1, "keys": [1], "lights": None}
        tell = lambda call: hub.on_event(removal.EVENT, {"light_id": "30", "key_number": "2", "light_type": "rgb", "name": "Pond", "used": "1"}, 5)
        with mock.patch.object(type(hub.world), "key_ring", return_value=ring), mock.patch.object(hub, "_slot_list", tell):
            self.assertEqual(await self.remove(hub, POND), ["North bridge"])
            self.assertEqual([c.service for c in hub.sent], [LIST, REMOVE])
            self.assertEqual({**hub.store["removed"][SLOT]["slot"], "at": 0}, {"type": "rgb", "key": None, "name": "Pond", "at": 0})
            await until(lambda: POND not in hub.world.lamps)
            await self.refused(hub, "no longer has this lamp's key")
            hub.store["removed"][SLOT]["slot"]["key"] = 1                                  # added back, and the bridge only says that its slot has it
            with mock.patch.object(removal, "ANSWER_S", .2), mock.patch.object(hub, "_slot_added"):
                self.assertEqual(await hub.removal.add(SLOT), ["North bridge"])

    async def test_an_old_answer_is_none(self):
        """The bridge says nothing new, and its sensor still has what it said before."""
        said = lambda why: f"1/20; Adding refused: {why}"
        for old, held, word in (('1/20; added light 30 "Pond"; restarting soon', [], "did not add it"), (said('light 30 is "Pond"'), [], "did not add it"), (said('light 30 is "Shed"'), [], "did not add it"),
                                (said('light 30 is "Shed"'), ["Shed"], "Number 30 is another"), (said("key 1 is not stored"), [], "no longer has"),
                                (said('light 30 is "Pond"'), ["Pond"], None), (said("key 1 is not stored"), ["Pond"], None)):
            hub = await self.gone()
            hub._set("sensor.north_slots", old)
            tell = lambda call, hub=hub, held=held: hub.on_event(removal.EVENT, {"light_id": "30" if held else "0", "key_number": "1", "light_type": "rgb", "name": "".join(held), "used": str(len(held))}, 5)
            with mock.patch.object(removal, "ANSWER_S", .2), mock.patch.object(hub, "_slot_added"), mock.patch.object(hub, "_slot_list", tell):
                if word:
                    with self.assertRaisesRegex(Problem, word):
                        await hub.removal.add(SLOT)
                else:
                    await hub.removal.add(SLOT)
            self.assertEqual(SLOT in hub.removal.coming, word is None, (old, held))

    async def test_what_a_bridge_may_tell(self):
        hub = home(pond())
        good = {"light_id": "30", "key_number": "1", "light_type": "rgb", "name": "Pond", "used": "1"}
        hub.on_event(removal.EVENT, good, 5)                                               # nobody has asked
        self.assertIsNone(hub.removal.asked)
        for wrong in (None, [], {}, {**good, "light_id": "x"}, {**good, "light_id": "300"}, {**good, "key_number": "256"}, {**good, "light_type": ["rgb"]}, {**good, "name": None}, {**good, "name": "x" * 301}):
            hub.removal.asked = {"number": 30, "told": set(), "whole": False, "held": []}
            hub.on_event(removal.EVENT, wrong, 5)
            self.assertEqual(hub.removal.asked["held"], [], wrong)

    async def test_firmware_that_can_only_remove(self):
        hub = home(pond(actions=("remove",)))
        self.assertFalse(entry(hub, POND)["removal"]["again"])
        await self.remove(hub, POND)
        self.assertEqual(hub.sent, [Call("esphome", REMOVE, {"light_id": 30})])
        await until(lambda: POND not in hub.world.lamps)
        self.assertEqual((self.row(hub)["add"], self.row(hub)["number"]), (False, 30))
        with self.assertRaises(Problem):
            await hub.removal.add(SLOT)

    async def test_at_two_linked_bridges(self):
        hub = home(pond(pond_south))
        await self.remove(hub, hub.there().leader(POND))
        await until(lambda: not {POND, POND_SOUTH} & set(hub.world.lamps))
        rows = hub.view()["removedLights"]
        self.assertEqual((len(rows), rows[0]["number"]), (1, 30))
        real, south = hub._slot_added, hub.world.bridge_name(SOUTH)
        first = "north" if rows[0]["id"] == SLOT else "south"

        def one(call):
            real(call) if f"_{first}_" in call.service else hub._set(f"sensor.{'south' if first == 'north' else 'north'}_slots", "1/20; Adding refused: all 20 lamp slots are in use")
        with mock.patch.object(hub, "_slot_added", one), self.assertRaisesRegex(Problem, "adds it. All lamp slots of"):
            await hub.removal.add(rows[0]["id"])
        await until(lambda: len({POND, POND_SOUTH} & set(hub.world.lamps)) == 1)
        rows = hub.view()["removedLights"]
        self.assertEqual((len(rows), rows[0]["bridge"]), (1, south if first == "north" else "North bridge"))
        await hub.removal.add(rows[0]["id"])
        await until(lambda: {POND, POND_SOUTH} <= set(hub.world.lamps))
        self.assertEqual(hub.view()["removedLights"], [])
        await self.remove(hub, hub.there().leader(POND))
        await until(lambda: not {POND, POND_SOUTH} & set(hub.world.lamps))
        hub.removal.free(hub.view()["removedLights"][0]["id"])                             # one number, so both at once
        self.assertEqual(hub.store["removed"], {})

    async def test_another_lamp_with_the_same_light_id_in_home_assistant(self):
        """"light.pond" can be the next lamp: then these are two, not one."""
        hub = await self.gone()
        hub.store["removed"][f"slot:{NORTH}/31"] = {**copy.deepcopy(hub.store["removed"][SLOT]), "of": f"slot:{NORTH}/31"}
        self.assertEqual(hub.store["removed"][SLOT]["of"], SLOT)
        self.assertEqual([r[3] for r in self.rows(hub)], [30, 31])
        hub.removal.free(SLOT)
        self.assertEqual([r[3] for r in self.rows(hub)], [31])

    async def test_freed_on_the_page_of_its_network(self):
        networks, network = saved((30, NORTH))
        hub = await self.gone(networks=networks)
        hub.removal.freed(30, None)
        hub.removal.freed(31, NORTH)
        self.assertEqual(len(self.rows(hub)), 1)
        hub.removal.freed(30, NORTH)
        self.assertEqual(hub.store["removed"], {})

    async def test_what_is_saved(self):
        good = {"of": SLOT, "name": "Pond", "bridge": "North", "uid": None, "slot": {"type": "rgb", "key": 1, "name": "Pond", "at": 5}}
        for entry_, fine in ((good, True), ({k: v for k, v in good.items() if k != "slot"}, True), ({**good, "slot": {**good["slot"], "key": None}}, True), ({**good, "slot": None}, False),
                             ({**good, "slot": {**good["slot"], "key": 256}}, False), ({**good, "slot": {**good["slot"], "type": "laser"}}, False), ({**good, "slot": {**good["slot"], "more": 1}}, False)):
            self.assertEqual(ENTRY["removed"](entry_), fine, entry_)


class AllowList(unittest.TestCase):
    def test_only_the_lamp_that_was_confirmed(self):
        def allowed(slot):
            return Allowed(frozenset(), frozenset({"a", "b"}), frozenset(), frozenset({"a_fastcon_slot_remove", "b_fastcon_slot_remove"}), slot=slot)
        good = Call("esphome", "a_fastcon_slot_remove", {"light_id": 5})
        check(good, allowed(("a", 5)))
        for slot_, call in ((None, good), (("b", 5), good), (("a", 6), good), (("a", 5), Call("esphome", "b_fastcon_slot_remove", {"light_id": 5})),
                            (("a", 0), Call("esphome", "a_fastcon_slot_remove", {"light_id": 0})), (("a", 5), Call("esphome", "a_fastcon_slot_remove", {"light_id": 5, "reset": True})),
                            (("a", True), Call("esphome", "a_fastcon_slot_remove", {"light_id": True}))):
            with self.assertRaises(Refused):
                check(call, allowed(slot_))


class AllowListAgain(unittest.TestCase):
    def test_only_the_lamp_that_comes_back(self):
        good = Call("esphome", "a_fastcon_slot_add", {"light_id": 5, "name": "Pond", "light_type": "rgb", "key_number": 1})
        for again, call, fine in ((good, good, True), (None, good, False), *((good, dataclasses.replace(good, data={**good.data, **more}), False) for more in
                                  ({"light_id": 6}, {"name": "Shed"}, {"key_number": 2}, {"light_type": "cct"}, {"reset": True})),
                                  *((bad, bad, False) for bad in (dataclasses.replace(good, data={**good.data, **more}) for more in
                                    ({"light_id": 0}, {"name": ""}, {"name": "x" * 41}, {"name": "a\nb"}, {"light_type": "laser"}, {"light_type": []}, {"key_number": 256}, {"key_number": True})))):
            allowed = Allowed(frozenset(), frozenset({"a"}), frozenset(), frozenset({"a_fastcon_slot_add"}), again=again)
            if fine:
                check(call, allowed)
            else:
                with self.assertRaises(Refused, msg=str(call)):
                    check(call, allowed)


class InTheFile(Base):
    async def test_a_config_keeps_what_was_removed(self):
        hub = home()
        mark = hub.start_over.mark()
        await self.remove(hub, N)
        self.assertNotEqual(hub.start_over.mark(), mark)
        found = backup.read(backup.write(*hub.start_over.contents()[1]))
        other = home()
        other.start_over.restore(found)
        self.assertNotIn(N, other.world.lamps)
        self.assertEqual(self.rows(other), self.rows(hub))
        hub.start_over.clear(hub.start_over.mark(), True)
        self.assertEqual(hub.store["removed"], {})


class Requests(base.Web):
    async def test_over_the_page(self):
        hub = home()
        client = await self.client(hub)
        for path, data in (("lights/remove", {"id": N}), ("lights/remove", {"id": 5, "ways": [N]}), ("lights/remove", {"id": N, "ways": N}), ("lights/remove", {"id": N, "ways": []}),
                           ("lights/remove", {"id": [], "ways": [[]]}), ("lights/add", {"id": N}), ("lights/add", {"id": []}), ("lights/free", {"id": None}), ("lights/free", {"id": "slot:x/1"})):
            self.assertEqual((await self.post(client, path, data)).status, 400, (path, data))
        answer = await self.post(client, "lights/remove", {"id": N, "ways": [N]})
        self.assertEqual((answer.status, await answer.json()), (200, {"done": 1, "restarts": []}))
        answer = await self.post(client, "lights/add", {"id": N})
        self.assertEqual((answer.status, await answer.json()), (200, {"done": 1, "restarts": []}))
        self.assertIn(N, hub.world.lamps)

    async def test_a_number_that_a_removed_light_has(self):
        hub = home()
        client = await self.client(hub)
        await hub.removal.remove("light.oak_10", ["light.oak_10"])
        for number, text in ((10, "A removed light has this number: Oak 10."), (2, "Another lamp has this number.")):
            answer = await self.post(client, "lamp", {"lamp": "light.porch", "number": number, "kind": None})
            self.assertEqual((answer.status, (await answer.json())["error"]), (400, text))

    async def test_free_says_who_keeps_the_number(self):
        hub = home()
        client = await self.client(hub)
        for bridge in (NORTH, SOUTH):
            hub.store["removed"][f"slot:{bridge}/30"] = {"of": f"slot:{bridge}/30", "name": "Pond", "bridge": hub.world.bridge_name(bridge), "uid": None}
        answers = [await (await self.post(client, "lights/free", {"id": f"slot:{b}/30"})).json() for b in (NORTH, SOUTH)]
        self.assertEqual(answers, [{"done": 1, "kept": [hub.world.bridge_name(SOUTH)]}, {"done": 1, "kept": []}])


for name in dir(base.Web):
    if name.startswith("test_"):
        setattr(Requests, name, None)


if __name__ == "__main__":
    unittest.main()
