#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Removing a light and bringing it back: what leaves, what stays, and that no lamp ever gets a command for it. Made-up homes, nothing is sent."""
import copy
import dataclasses
import json
import re
import unittest
from unittest import mock

import test_addon as base                                                          # first: it finds the add-on
from test_addon import hubs, until
from test_one_lamp import A, B, N, NORTH, SOUTH, entry, home, ids, saved, turn_off_bridge, with_own
from twin_home import slot

from lampui import backup, calls, importers, removal
from lampui.calls import Allowed, Call, Refused, check
from lampui.networks import Change, Lamp, NotSaved, Pending
from lampui.pairing import Problem
from lampui.store import Store

POND, POND_SOUTH = "light.pond", "light.pond_south"
REMOVE = "ble_bridge_north_fastcon_slot_remove"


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
        self.assertEqual(entry(hub, N)["removal"], {"slot": [], "config": ["North bridge"], "network": [], "ways": [N], "problem": None})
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
        hub.removal.add(N)
        self.assertEqual({k: v for k, v in entry(hub, N).items() if k != "shownAt"}, {k: v for k, v in before.items() if k != "shownAt"})
        self.assertEqual((self.rows(hub), hub.store["removed"], hub.sent), ([], {}, []))
        with self.assertRaises(Problem):
            hub.removal.add(N)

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
        again.removal.add(N)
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
        hub.removal.add(A)
        self.assertEqual(sorted(hub.there().ways(A)), sorted([A, B]))

    async def test_not_a_group_and_not_a_light_that_is_gone(self):
        hub = home()
        self.assertIsNone(entry(hub, "light.all_oaks")["removal"])
        for light in ("light.all_oaks", "light.kitchen", B):
            with self.assertRaises(Problem):
                await hub.removal.remove(light, [light])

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
        hub.removal.add(light)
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
        hub.removal.add(lead)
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
        self.assertEqual(entry(hub, POND)["removal"], {"slot": ["North bridge"], "config": [], "network": [], "ways": [POND], "problem": None})
        self.assertEqual(await self.remove(hub, POND), ["North bridge"])
        self.assertEqual(hub.sent, [Call("esphome", REMOVE, {"light_id": 30})])             # nothing to the lamp: no light, no pairing, no reset
        self.assertEqual(entry(hub, POND)["removal"]["problem"], "Being removed. North bridge restarts.")
        with self.assertRaisesRegex(Problem, "Being removed"):
            await self.remove(hub, POND)
        await until(lambda: POND not in hub.world.lamps)
        self.assertEqual(len(hub.sent), 1)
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
        with self.assertRaises(Problem):
            hub.removal.add(row[0])
        hub.store["stats"][f"{NORTH}/30"] = {"rssi": None, "heardAt": 5, "queries": 1, "answered": 1, "rate": 1, "at": 5}
        hub.removal.free(row[0])
        self.assertEqual((self.rows(hub), 30 in hub.pairing.used_at(NORTH)), ([], False))
        for wrong in (row[0], "slot:x/5", f"light:{N}"):
            with self.assertRaises(Problem):
                hub.removal.free(wrong)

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
        self.assertEqual((self.rows(hub), networks.get(network).lamp(30).number), ([], 30))
        self.assertIn(30, hub.pairing.used_at(NORTH))

    async def test_the_number_that_the_bridge_told(self):
        """Not one that was typed: that could be another lamp."""
        hub = home(pond())
        hub.store["numbers"][POND] = 2
        await self.remove(hub, POND)
        self.assertEqual(hub.sent[0].data, {"light_id": 30})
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
        self.assertEqual(sorted(c.service for c in hub.sent), [REMOVE, REMOVE.replace("north", "south")])
        await until(lambda: not {POND, POND_SOUTH} & set(hub.world.lamps))

    async def test_one_of_two_bridges_does_not_take_it(self):
        """Then the page says which one has it still, and the number stays taken."""
        hub, send = home(pond(pond_south)), hubs.FixtureHub._send
        lead = hub.there().leader(POND)
        second = []

        async def once(self, call):
            second.append(call)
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
        self.assertEqual(len(hub.sent), 1)
        self.assertEqual({r[3] for r in self.rows(hub)}, {None, 2})
        hub.removal.add(lead)
        self.assertIn(N, hub.world.lamps)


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
        self.assertEqual((await self.post(client, "lights/add", {"id": N})).status, 200)
        self.assertIn(N, hub.world.lamps)


for name in dir(base.Web):
    if name.startswith("test_"):
        setattr(Requests, name, None)


if __name__ == "__main__":
    unittest.main()
