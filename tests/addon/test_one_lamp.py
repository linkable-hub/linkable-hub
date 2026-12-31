# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""One lamp, one entry: lights of several bridges that are the same lamp, and the bridge that is used. Made-up homes, nothing is sent."""
import asyncio
import copy
import json
import logging
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import test_addon as base                                                          # first: it finds the add-on
from aiohttp.test_utils import TestClient, TestServer
from lampui import exporting, hub as hubs, server, support, twins as rules
from lampui.networks import Lamp, Networks, Unsure
from lampui.store import Store
from newer import entity as told, report
from twin_home import NORTH, SOUTH, WEST, twins

MIN = 60_000
OWN = "dev-own"
KEY = bytes.fromhex("5aa5c33c")
A, B = "light.oak_1", "light.south_oak_1"              # number 1 at the two linked bridges
N, W = "light.oak_2", "light.west_oak"                 # number 2 at two bridges without a link
SHELF = "light.south_shelf"


def home(change=None, networks=None, store=None):
    raw = twins(base.FIXTURE)
    if change:
        change(raw)
    hub = hubs.FixtureHub(store or Store(), raw, "garden", networks)
    hub.history.strict = True
    return hub


def entry(hub, lamp, now=None):
    return next((l for l in hub.view(now)["lamps"] if l["id"] == lamp), None)


def ids(hub):
    return [l["id"] for l in hub.view()["lamps"]]


def saved(*lamps, key=KEY, name="Garden"):
    """A saved network with these (number, bridge) in it."""
    networks = Networks()
    return networks, networks.add(name, key, [Lamp(n, f"Lamp {n}", None, None, None, (), bridge) for n, bridge in lamps])


def with_own(network, *numbers):
    """The add-on's own Bluetooth lights for these numbers of a saved network."""
    def change(raw):
        device = f"{OWN}-{network}"
        raw["devices"].append({"id": device, "name": "This computer", "name_by_user": None, "model": None, "sw_version": None, "area_id": None})
        like = next(s for s in raw["states"] if s["entity_id"] == A)
        for n in numbers:
            light = f"light.own_{network}_{n}"
            raw["entities"].append({"entity_id": light, "platform": "mqtt", "device_id": device, "unique_id": f"linkable_hub_bluetooth_{network}_{n}",
                                    "original_name": f"Own {n}", "name": None, "area_id": None, "disabled_by": None})
            raw["states"].append({**copy.deepcopy(like), "entity_id": light})
    return change


def both(*changes):
    return lambda raw: [c(raw) for c in changes]


def lights(hub):
    return [(c.service, c.data["entity_id"]) for c in hub.sent if c.domain == "light"]


def cancels(hub):
    return [(c.service.removesuffix("_fastcon_delivery_cancel"), c.data["light_ids"]) for c in hub.sent if c.service.endswith("_delivery_cancel")]


def agree(hub, pairs, same):
    """Says yes to the question."""
    try:
        return hub.say_same(pairs, same)
    except hubs.AskFirst as err:
        return hub.say_same(pairs, same, err.lights)


def shelf(raw):
    """South has a light "Shelf" and tells no number for it."""
    row, state = (next(r for r in raw[t] if r["entity_id"] == B) for t in ("entities", "states"))
    raw["entities"].append({**row, "entity_id": SHELF, "original_name": "Shelf", "unique_id": "made-up-light-south_shelf"})
    raw["states"].append({**copy.deepcopy(state), "entity_id": SHELF, "attributes": {**state["attributes"], "friendly_name": "Shelf"}})


def turn_off_bridge(hub, bridge, online=False):
    for light in hub.world._own_entities(bridge):
        if light in hub.world.states:
            hub._set(light, "off" if online else "unavailable")


def tells(hub, bridge, number, verdict, ago_s=0, now=None, **more):
    event = report(bridge, number, verdict, **more)
    hub.on_event(event["type"], event["data"], (now or hubs.now_ms()) - ago_s * 1000)


RED = dict(on="true", brightness="255", red="255", green="0", blue="0")
BLUE = dict(on="true", brightness="255", red="0", green="0", blue="255")


class SameLamp(unittest.TestCase):
    """What makes two lights one lamp: only what is sure."""

    def test_linked_bridges_and_the_same_number(self):
        hub = home()
        self.assertNotIn(B, ids(hub))
        self.assertEqual([(w["id"], w["why"]) for w in entry(hub, A)["ways"]], [(A, None), (B, "link")])
        self.assertEqual(hub.world.leader(B), A)

    def test_the_number_the_bridge_tells_keeps_lamps_apart_too(self):
        """Typed 2 here, told 7 by the bridge: the user can't put it together with Oak 2, because one of both is wrong."""
        hub = home()
        event = told(WEST, "west_oak", "7")
        hub.on_event(event["type"], event["data"], 0)
        hub.store["numbers"][W] = 2
        self.assertEqual(hub.there().twins._known(W), {2, 7})
        self.assertEqual(hub.say_same([(N, W)], True), [(N, W)])

    def test_the_link_is_down(self):
        """For hours, or its sensor says nothing: the bridges are still the same two."""
        for state in ("off", "unavailable", "unknown"):
            hub = home()
            hub.say_same([(A, B)], None)
            for bridge in (NORTH, SOUTH):
                hub.world.states.setdefault(hub.world.sensors[bridge]["Bridge link"], {"attributes": {}})["state"] = state
            self.assertEqual([w["id"] for w in entry(hub, A)["ways"]], [A, B], state)

    def test_a_linked_bridge_without_lights(self):
        """It only helps the other one. There is nothing to put together, to ask or to choose."""
        def change(raw):
            gone = {e["entity_id"] for e in raw["entities"] if e["device_id"] in (SOUTH, WEST) and e["entity_id"].startswith("light.")}
            raw["entities"] = [e for e in raw["entities"] if e["entity_id"] not in gone]
            raw["states"] = [s for s in raw["states"] if s["entity_id"] not in gone]
        hub = home(change)
        self.assertTrue(hub.world.has_link(SOUTH))
        view = hub.view()
        self.assertEqual((view["severalBridges"], view["questions"], [l["id"] for l in view["lamps"] if l["ways"]]), (False, [], []))

    def test_a_number_alone_is_a_question(self):
        """Two mesh networks can both have a lamp 2."""
        hub = home()
        self.assertEqual((entry(hub, N)["ways"], entry(hub, W)["ways"]), ([], []))
        self.assertEqual([({l["id"] for l in q["lights"]}, q["why"]) for q in hub.view()["questions"]],
                         [({N, W}, "number"), ({"light.strip", "light.west_strip"}, "name")])

    def test_the_same_saved_network(self):
        networks, garden = saved((2, NORTH))
        hub = home(with_own(garden, 2, 9), networks)
        own = f"light.own_{garden}_2"
        self.assertEqual([(w["id"], w["why"], w["bluetooth"]) for w in entry(hub, N)["ways"]], [(N, None, False), (own, "network", True)])
        self.assertEqual(entry(hub, N)["network"], garden)
        self.assertIn(f"light.own_{garden}_9", ids(hub))                    # nobody has paired that one with a bridge
        self.assertNotIn({N, own}, [{l["id"] for l in q["lights"]} for q in hub.view()["questions"]])

    def test_paired_by_the_linked_bridge(self):
        networks, garden = saved((1, SOUTH))
        hub = home(with_own(garden, 1), networks)
        self.assertEqual([w["id"] for w in entry(hub, A)["ways"]], [A, B, f"light.own_{garden}_1"])

    def test_two_networks_with_the_same_number(self):
        """North has paired its lamp 2 in one network, this computer reaches the lamp 2 of another one."""
        networks, garden = saved((2, NORTH))
        other = networks.add("Barn", bytes.fromhex("01020304"), [Lamp(2, "Beam", None, None, None, (), WEST)])
        hub = home(with_own(other, 2), networks)
        own = f"light.own_{other}_2"
        self.assertEqual(entry(hub, N)["ways"], [])
        self.assertEqual([w["id"] for w in entry(hub, W)["ways"]], [W, own])
        self.assertEqual(hub.view()["questions"], [])                                  # nobody has to ask: these are surely two lamps
        self.assertNotEqual(garden, other)

    def test_an_imported_lamp_is_a_question(self):
        networks, garden = saved((2, None), (10, NORTH))
        hub = home(with_own(garden, 2), networks)
        self.assertEqual(entry(hub, N)["ways"], [])
        self.assertIn({N, f"light.own_{garden}_2"}, [{l["id"] for l in q["lights"]} for q in hub.view()["questions"]])

    def test_a_pairing_without_a_clear_end_is_not_sure(self):
        networks, garden = saved((2, NORTH))
        network = networks.get(garden)
        network.unsure[2] = Unsure("0011223344ff", NORTH)
        hub = home(with_own(garden, 2), networks)
        self.assertEqual(entry(hub, N)["ways"], [])

    def test_a_removed_lamp_is_not_sure(self):
        networks, garden = saved((2, NORTH))
        networks.remove(garden, [2])
        self.assertEqual(entry(home(with_own(garden, 2), networks), N)["ways"], [])

    def test_a_typed_number_the_bridge_denies_is_not_sure(self):
        hub = home()
        hub.store["numbers"]["light.step"] = 2                  # South says 21
        self.assertEqual(entry(hub, N)["ways"], [])
        hub.store["numbers"]["light.step"] = 21
        self.assertEqual(entry(hub, "light.step")["ways"], [])

    def test_never_two_lights_of_one_bridge(self):
        def change(raw):
            row = next(r for r in raw["entities"] if r["entity_id"] == N)
            raw["entities"].append({**row, "entity_id": "light.copy", "unique_id": "made-up-light-copy", "original_name": "Copy"})
            raw["events"].append(base_entity(NORTH, "copy", "1"))
        from newer import entity as base_entity
        hub = home(change)
        self.assertIn("light.copy", ids(hub))
        self.assertIn(A, ids(hub))
        for lamp in hub.view()["lamps"]:
            devices = [hub.world.lamps[w["id"]]["device_id"] for w in lamp["ways"]]
            self.assertEqual(len(devices), len(set(devices)), lamp["id"])

    def test_a_group_never_goes_with_anything(self):
        """A bridge tells who is in a group, not its number: nobody can be sure that two groups are the same."""
        def change(raw):
            row = next(r for r in raw["entities"] if r["entity_id"] == "light.all_oaks")
            raw["entities"].append({**row, "entity_id": "light.west_group", "device_id": SOUTH, "unique_id": "made-up-light-west_group"})
            from newer import entity
            raw["events"].append(entity(SOUTH, "west_group", "1,2,10"))
        hub = home(change)
        self.assertTrue({"light.all_oaks", "light.west_group"} <= set(ids(hub)))
        self.assertFalse(any("light.west_group" in [l["id"] for l in q["lights"]] for q in hub.view()["questions"]))

    def test_the_entry_is_everywhere_the_same(self):
        hub = home()
        hub.store["order"][:] = [B, N, A]
        view = hub.view()
        self.assertEqual(view["order"][:2], [A, N])
        self.assertNotIn(B, view["order"])
        group = entry(hub, "light.all_oaks")
        self.assertEqual([m["id"] for m in group["members"]], [A, N, "light.oak_10"])

    def test_the_key_is_nowhere(self):
        networks, garden = saved((2, NORTH))
        hub = home(with_own(garden, 2), networks)
        text = json.dumps(hub.view()) + json.dumps(hub.store.data) + support.collect(hub, hubs.now_ms() // 1000 - 900, hubs.now_ms() // 1000, False)()[0]
        self.assertNotIn(KEY.hex(), text.lower())


class UserSays(unittest.TestCase):
    def test_same_and_back(self):
        hub = home()
        self.assertEqual(hub.say_same([(N, W)], True), [])
        self.assertEqual([(w["id"], w["why"]) for w in entry(hub, N)["ways"]], [(N, None), (W, "user")])
        self.assertNotIn(W, ids(hub))
        hub.say_same([(W, N)], None)
        self.assertIn(W, ids(hub))
        self.assertEqual((hub.store["same"], len(hub.view()["questions"])), ({}, 2))

    def test_not_the_same(self):
        hub = home()
        hub.say_same([(N, W)], False)
        self.assertEqual([q["why"] for q in hub.view()["questions"]], ["name"])          # not asked again
        self.assertEqual([([l["id"] for l in x["lamps"]], x["pairs"]) for x in entry(hub, N)["notSame"]], [([W], [[N, W]])])
        self.assertEqual([x["lamps"][0]["id"] for x in entry(hub, W)["notSame"]], [N])

    def test_not_the_same_counts_more_than_the_link(self):
        hub = home()
        with self.assertRaises(hubs.AskFirst) as asks:
            hub.say_same([(A, B)], False)
        self.assertIn("Oak 1 (North bridge) and Oak 1 south (BLE Bridge South) are one lamp: the two bridges are linked", asks.exception.lines[0])
        self.assertEqual((hub.store["same"], len(entry(hub, A)["ways"])), ({}, 2))         # nothing happens without a yes
        agree(hub, [(A, B)], False)
        self.assertEqual((entry(hub, A)["ways"], entry(hub, B)["ways"]), ([], []))
        hub.say_same([(A, B)], None)
        self.assertEqual(len(entry(hub, A)["ways"]), 2)

    def test_what_cannot_be(self):
        """Different numbers, or a lamp that is together with another light of the same bridge."""
        hub = home()
        self.assertEqual(hub.say_same([(N, "light.step")], True), [(N, "light.step")])
        self.assertEqual(hub.store["same"], {})
        hub.say_same([(N, W)], False)
        self.assertTrue(hub.say_same([("light.strip", W), ("light.strip", "light.west_strip")], True))
        self.assertEqual(hub.store["same"], {rules.pair(N, W): "not"})                   # as before

    def test_a_yes_that_takes_a_sure_lamp_apart(self):
        """Another light of South is said to be Oak 1. Then South's own number 1 can't be it any more."""
        hub = home(lambda raw: [raw["events"].remove(e) for e in list(raw["events"]) if e["data"].get("object_id") == "step"])
        hub.store["numbers"].pop("light.step", None)
        with self.assertRaises(hubs.AskFirst):
            hub.say_same([(A, "light.step")], True)
        self.assertEqual([w["id"] for w in entry(hub, A)["ways"]], [A, B])
        self.assertEqual(agree(hub, [(A, "light.step")], True), [])
        self.assertEqual([w["id"] for w in entry(hub, A)["ways"]], [A, "light.step"])

    def test_what_the_user_said_needs_no_second_yes(self):
        hub = home()
        hub.say_same([(N, W)], True)
        hub.say_same([(N, W)], False)
        self.assertEqual(entry(hub, N)["ways"], [])

    def test_different_numbers_never_stay_together(self):
        """Also the number that the bridge says counts: the light of the bridge controls that one, whatever was typed."""
        hub = home()
        hub.say_same([(N, W)], True)
        hub.store["numbers"][N] = 77
        self.assertEqual((entry(hub, N)["ways"], entry(hub, W)["ways"]), ([], []))
        self.assertEqual(hub.say_same([(N, W)], True), [(N, W)])
        del hub.store["numbers"][N]
        self.assertEqual(len(entry(hub, N)["ways"]), 2)

    def three(self):
        networks, garden = saved((1, SOUTH))
        return home(with_own(garden, 1), networks), f"light.own_{garden}_1"

    def test_undo_of_a_split_with_three_ways(self):
        """Each light can be the one that was taken out; what was one lamp comes back whole, from every page."""
        for out in range(3):
            hub, own = self.three()
            ways = [A, B, own]
            one = ways.pop(out)
            agree(hub, [(one, w) for w in ways], False)
            self.assertEqual(sorted(w["id"] for l in (entry(hub, one), entry(hub, hub.world.leader(ways[0]))) for w in l["ways"]), sorted(ways), out)
            for lamp in {hub.world.leader(w) for w in (A, B, own)}:
                rows = entry(hub, lamp)["notSame"]
                self.assertEqual((len(rows), sorted(map(sorted, rows[0]["pairs"]))), (1, sorted(sorted((one, w)) for w in ways)), (out, lamp))
                self.assertNotIn(lamp, [l["id"] for l in rows[0]["lamps"]])
            hub.say_same(rows[0]["pairs"], None)
            self.assertEqual((len(entry(hub, A)["ways"]), hub.store["same"]), (3, {}))

    def test_undo_when_all_three_are_apart(self):
        hub, own = self.three()
        agree(hub, [(A, B), (A, own), (B, own)], False)
        rows = entry(hub, A)["notSame"]
        self.assertEqual([{l["id"] for l in r["lamps"]} for r in rows], [{B, own}])
        hub.say_same(rows[0]["pairs"], None)
        self.assertEqual(len(entry(hub, A)["ways"]), 3)

    def test_undo_leaves_other_answers(self):
        """That N is not W has nothing to do with the split of the lamp."""
        networks, garden = saved((2, NORTH))
        hub, own = home(with_own(garden, 2), networks), f"light.own_{garden}_2"
        hub.say_same([(N, W)], False)
        agree(hub, [(N, own)], False)
        rows = entry(hub, N)["notSame"]
        self.assertEqual({tuple(l["id"] for l in r["lamps"]): len(r["pairs"]) for r in rows}, {(W,): 1, (own,): 1})
        hub.say_same(next(r for r in rows if r["lamps"][0]["id"] == own)["pairs"], None)
        self.assertEqual((len(entry(hub, N)["ways"]), hub.store["same"]), (2, {rules.pair(N, W): "not"}))

    def test_a_restart_keeps_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "saved.json"
            hub = home(lambda raw: raw.pop("settings"), store=Store(path))
            hub.store["numbers"].update({N: 2})
            hub.say_same([(N, W)], True)
            hub.pin(N, W)
            hub.there()
            hub.store.save()
            again = home(lambda raw: raw.pop("settings"), store=Store(path))
            self.assertEqual((len(entry(again, N)["ways"]), entry(again, N)["used"], entry(again, N)["pinned"]), (2, W, W))


class Speed(unittest.TestCase):
    """The page asks every two seconds, and most of the time nothing has changed."""

    def test_twins_are_built_only_after_a_change(self):
        networks, garden = saved((2, NORTH))
        hub = home(with_own(garden, 2), networks)
        hub.view()
        with mock.patch.object(rules, "Twins", wraps=rules.Twins) as built, mock.patch.object(hub.world, "pair_up", wraps=hub.world.pair_up) as asked, \
                mock.patch.object(hub.pairing, "_reach", wraps=hub.pairing._reach) as near:
            hub.view()
            hub._set(B, "off")
            hub.view()
            self.assertEqual((built.call_count, asked.call_count), (0, 2))
            self.assertLessEqual(near.call_count, 2 * 4 * len(hub.world.bridges))                   # by bridge, not by lamp
            for some in ([A, N], [A]):
                hub.through(some)
            self.assertEqual(built.call_count, 0)
            hub.store["numbers"]["light.step"] = 9
            hub.view()
            self.assertEqual(built.call_count, 1)

    def test_every_change_counts(self):
        """Whatever the twins come from: afterwards they are the same as new ones."""
        networks, garden = saved((2, NORTH), (77, None))
        hub = home(with_own(garden, 2, 77), networks)
        own = f"light.own_{garden}_2"
        event = told(SOUTH, "south_oak_1", "3")

        def pair_it():
            networks.get(garden).unsure[2] = Unsure("0011223344ff", NORTH)
        for change, ways in ((lambda: hub.store["numbers"].update({B: 7}), (1, 2)), (lambda: hub.store["numbers"].pop(B), (2, 2)),
                             (lambda: hub.store["kinds"].update({B: "group"}), (1, 2)), (lambda: hub.store["kinds"].pop(B), (2, 2)),
                             (lambda: hub.on_event(event["type"], event["data"], 0), (1, 2)), (lambda: hub.store["same"].update({rules.pair(N, own): "not"}), (1, 1)),
                             (lambda: hub.store["same"].clear(), (1, 2)), (pair_it, (1, 1)), (lambda: networks.get(garden).unsure.clear(), (1, 2)),
                             (lambda: networks.remove(garden, [2]), (1, 1))):
            change()
            there = hub.there()
            self.assertEqual((len(there.ways(A)), len(there.ways(N))), ways)
            fresh = rules.Twins(there, hub.store, networks.all())
            self.assertEqual((there.twins.leader, there.twins.ways, there.twins.why), (fresh.leader, fresh.ways, fresh.why))

    def look(self, hub):
        there = hub.there()
        fresh = rules.Twins(there, hub.store, hub.networks.all())
        self.assertEqual((there.twins.leader, there.twins.ways, there.twins.paired), (fresh.leader, fresh.ways, fresh.paired))
        return there.twins

    def test_a_removed_lamp_counts(self):
        """A removed lamp still tells that its bridge has the key: West is in another network then."""
        networks = Networks()
        garden, shed = networks.add("Garden", KEY, [Lamp(2, "Oak 2", None, None, None, (), NORTH)]), networks.add(
            "Shed", bytes.fromhex("0badf00d"), [Lamp(9, "Lamp 9", None, None, None, (), WEST), Lamp(8, "Lamp 8")])
        hub = home(None, networks)
        self.assertEqual(self.look(hub).paired[WEST], {shed})
        networks.remove(shed, [9])
        self.assertEqual(self.look(hub).paired[WEST], {shed})
        networks.free(shed, [9])
        self.assertEqual(self.look(hub).paired[WEST], set())
        self.assertEqual(self.look(hub).paired[NORTH], {garden})

    def test_the_bridge_of_a_lamp_counts(self):
        """The same lamp and number, but another bridge has paired it."""
        networks, garden = saved((2, NORTH))
        hub, own = home(with_own(garden, 2), networks), f"light.own_{garden}_2"
        self.assertEqual(self.look(hub).ways[N], [N, own])
        network = networks.get(garden)
        networks._change(network, lamps=(replace(network.lamps[0], bridge=WEST),))
        self.assertEqual(self.look(hub).ways[W], [W, own])

    def test_the_oldest_state_of_a_bridge(self):
        """Two are kept, because a light is not compared with itself: it may be the oldest one."""
        hub = home()
        there, own = hub.world, hub.world._own_entities(SOUTH)
        times = {e: f"2026-12-01T10:{at:02}:00+00:00" for at, e in enumerate(e for e in [B, *(o for o in own if o != B)] if e in there.states)}
        for e, at in times.items():
            there.states[e].update(last_changed=at, last_updated=at)
        self.assertEqual([e for _, e in there._oldest(SOUTH)], list(times)[:2])
        there.states[B]["last_updated"] = "2026-12-01T10:00:30+00:00"                             # before all others: that is no news
        self.assertIsNone(there.changed_at(B))
        there.states[B]["last_updated"] = "2026-12-01T12:00:00+00:00"
        self.assertIsNotNone(there.changed_at(B))

    def test_the_actions_of_a_bridge_tell_the_link(self):
        hub = home()
        self.assertEqual(len(entry(hub, A)["ways"]), 2)
        hub.world.prefix[SOUTH] = hub.world.prefix[NORTH]                                         # two in the same role: nobody can say who is linked
        self.assertEqual(entry(hub, A)["ways"], [])


class Choice(unittest.TestCase):
    """choose() alone. The times are made up."""
    NOW = 100 * rules.HOUR_MS

    def pick(self, *ways, current=None, since=0, pinned=None):
        return rules.choose([rules.Way(*w) for w in ways], self.NOW, current, since, pinned)

    def test_the_first_time(self):
        now = self.NOW
        self.assertEqual(self.pick(("a", False, False, now, -40), ("b", True, True, None, None)), ("b", "first"))
        self.assertEqual(self.pick(("a", True, True, now, -40), ("b", True, False, None, None)), ("b", "first"))
        self.assertEqual(self.pick(("a", True, False, now - rules.HOUR_MS, -40), ("b", True, False, now, -90)), ("b", "first"))
        self.assertEqual(self.pick(("a", True, False, now, -70), ("b", True, False, now, -60)), ("b", "first"))
        self.assertEqual(self.pick(("a", True), ("b", True)), ("a", "first"))

    def test_left_at_once_if_it_does_not_work(self):
        now = self.NOW
        self.assertEqual(self.pick(("a", False, False, now, -40), ("b", True, False, now, -90), current="a", since=now), ("b", "offline"))
        self.assertEqual(self.pick(("a", True, True, now, -40), ("b", True, False, now, -90), current="a", since=now), ("b", "silent"))
        self.assertEqual(self.pick(("a", True, True, now, -40), ("b", False, False, now, -40), current="a", since=0), ("a", None))
        self.assertEqual(self.pick(("a", True, True, now, -40), ("b", True, True, now, -30), current="a", since=now), ("a", None))

    def test_a_signal_has_to_be_much_better_and_not_too_soon(self):
        now, long_ago = self.NOW, self.NOW - rules.HOLD_MS
        two = lambda x, y: (("a", True, False, now, x), ("b", True, False, now, y))                    # noqa: E731
        self.assertEqual(self.pick(*two(-70, -61), current="a", since=long_ago), ("a", None))
        self.assertEqual(self.pick(*two(-70, -60), current="a", since=long_ago), ("b", "signal"))
        self.assertEqual(self.pick(*two(-70, -40), current="a", since=long_ago + 1), ("a", None))
        self.assertEqual(self.pick(*two(None, -40), current="a", since=long_ago), ("a", None))         # not known is not worse

    def test_heard_lately(self):
        now = self.NOW
        old = now - rules.RECENT_MS - 1
        self.assertEqual(self.pick(("a", True, False, old, -50), ("b", True, False, now, -80), current="a"), ("b", "unheard"))
        self.assertEqual(self.pick(("a", True, False, old, -50), ("b", True, False, now - rules.RECENT_MS, -40), current="a"), ("a", None))   # as good as the same time
        self.assertEqual(self.pick(("a", True, False, None, None), ("b", True, False, now, -80), current="a"), ("b", "unheard"))
        self.assertEqual(self.pick(("a", True, False, now, -80), ("b", True, False, old, -40), current="a"), ("a", None))

    def test_flapping_signal(self):
        """The signals change by 20 dB every minute for a day: at most one change in ten minutes, none if it is only noise."""
        def run(swing):
            used, since, changes = "a", 0, 0
            for minute in range(1440):
                now, up = self.NOW + minute * MIN, minute % 2
                ways = [rules.Way("a", True, False, now, -70 + swing * up), rules.Way("b", True, False, now, -70 + swing * (1 - up))]
                new, _ = rules.choose(ways, now, used, since)
                if new != used:
                    used, since, changes = new, now, changes + 1
            return changes
        self.assertEqual(run(9), 0)
        self.assertLessEqual(run(20), 144)

    def test_pinned(self):
        now = self.NOW
        ways = ("a", True, False, now, -40), ("b", True, True, None, -90)
        self.assertEqual(self.pick(*ways, current="a", since=now, pinned="b"), ("b", "pinned"))
        self.assertEqual(self.pick(*ways, current="b", since=0, pinned="b"), ("b", None))
        self.assertEqual(self.pick(("a", True), ("b", False), current="b", pinned="b"), ("a", "offline"))
        self.assertEqual(self.pick(("a", True), ("b", True), current="a", since=now, pinned="b"), ("b", "pinned"))    # it is back


class Commands(unittest.IsolatedAsyncioTestCase):
    async def test_one_bridge_gets_it(self):
        hub = home()
        await hub.set_lights([A], {"on": True, "color": {"rgb": [0, 0, 255]}})
        self.assertEqual(lights(hub), [("turn_on", [A])])
        self.assertEqual(cancels(hub), [("ble_bridge_south", [1])])                    # and the other one stops to resend, before it
        self.assertEqual([c.service for c in hub.sent][0], "ble_bridge_south_fastcon_delivery_cancel")
        await hub.set_lights([A], {"on": False})
        self.assertEqual(len(cancels(hub)), 1)                                          # not for every step of a slider

    async def test_bridge_goes_offline_in_the_middle(self):
        """It goes while the command waits for its turn, and once more while Home Assistant does not answer."""
        hub = home()
        await hub.turn.acquire()
        task = asyncio.create_task(hub.set_lights([A, N], {"on": False}))
        await asyncio.sleep(0)
        turn_off_bridge(hub, NORTH)
        hub.turn.release()
        await task
        self.assertEqual(lights(hub)[0][1][0], B)
        self.assertEqual((entry(hub, A)["used"], entry(hub, A)["reach"]), (B, "ok"))

    async def test_bridge_goes_while_the_other_one_is_told_to_stop(self):
        hub = home()

        async def quiet(*_):
            turn_off_bridge(hub, NORTH)
        with mock.patch.object(hub, "_quiet", quiet):
            await hub.set_lights([A], {"on": False})
        self.assertEqual(lights(hub), [("turn_off", [B])])

    async def test_home_assistant_does_not_take_it(self):
        hub = home()
        with mock.patch.object(hub, "_send", side_effect=hubs.NotTaken), self.assertRaises(hubs.NotTaken):
            await hub.set_lights([A], {"on": False})
        await hub.set_lights([A], {"on": False})
        self.assertEqual(lights(hub), [("turn_off", [B])])                             # the next command, not the same one again
        self.assertNotIn(N, hub.missed)

    async def test_back_and_forth(self):
        """A bridge that returns does not take over at once, and each change stops the resending at the other."""
        hub = home()
        await hub.set_lights([A], {"on": True})
        turn_off_bridge(hub, NORTH)
        await hub.set_lights([A], {"on": False})
        self.assertEqual(cancels(hub), [("ble_bridge_south", [1])])                    # North cannot be told: it is offline
        turn_off_bridge(hub, NORTH, online=True)
        self.assertEqual(entry(hub, A)["used"], B)
        await hub.set_lights([A], {"on": True})
        self.assertEqual(cancels(hub)[-1], ("ble_bridge_north", [1]))
        hub.pin(A, A)
        await hub.set_lights([A], {"on": False})
        self.assertEqual((lights(hub)[-1], cancels(hub)[-1]), (("turn_off", [A]), ("ble_bridge_south", [1])))

    async def test_an_effect_begins_after_the_others_stopped(self):
        hub = home()
        await hub.start_effect([A], "rg_color", 60, None)
        self.assertEqual([c.service for c in hub.sent], ["ble_bridge_south_fastcon_delivery_cancel", "ble_bridge_north_fastcon_effect"])

    async def test_stop_tells_the_others_too(self):
        hub = home()
        await hub.start_effect([A], "rg_color", 60, None)
        hub.sent.clear()
        hub.quieted.clear()
        await hub.stop_effect([A])
        await asyncio.sleep(0)
        self.assertEqual(cancels(hub), [("ble_bridge_south", [1])])

    async def test_effect_when_the_bridge_goes_meanwhile(self):
        """It goes while the others are told to stop. The rest of the call stays as it is."""
        def change(raw):
            for state in raw["states"]:
                if state["entity_id"] in (A, B, N):
                    state["attributes"]["effect_list"] = ["None", "Rainbow"]
        for name in (None, "Rainbow"):
            hub = home(change if name else None)
            real, once = hub._quiet, []

            async def quiet(there, lamps):
                await real(there, lamps)
                if not once:
                    once.append(1)
                    hub.world.states[A]["state"] = "unavailable"
            with mock.patch.object(hub, "_quiet", quiet):
                done = await hub.start_effect([A, N], None if name else "rg_color", 60, name)
            self.assertEqual(sorted(done), sorted([B, N]))
            if name:
                self.assertEqual(lights(hub), [("turn_on", [N]), ("turn_on", [B])])
            else:
                self.assertEqual([(c.service, c.data["light_ids"]) for c in hub.sent if c.service.endswith("_effect")],
                                 [("ble_bridge_north_fastcon_effect", [2]), ("ble_bridge_south_fastcon_effect", [1])])
                self.assertEqual(sorted(hub.running), sorted([B, N]))

    async def test_effect_that_does_not_get_through(self):
        """The next command takes the other bridge, as after a light command."""
        for error, raised in ((hubs.NotTaken, hubs.NotTaken), (hubs.NotReady, hubs.PartlyDone), (OSError, hubs.PartlyDone)):
            hub = home()
            real = hub._send

            async def send(call):
                if call.service.endswith("_effect"):
                    raise error
                await real(call)
            with mock.patch.object(hub, "_send", send), self.assertRaises(raised):
                await hub.start_effect([A], "rg_color", 60, None)
            self.assertEqual(entry(hub, A)["used"], B, error)
            await hub.start_effect([A], "rg_color", 60, None)
            self.assertEqual(hub.sent[-1].service, "ble_bridge_south_fastcon_effect")
            hub.pin(A, A)
            await hub.start_effect([A], "rg_jump", 60, None)
            self.assertEqual((hub.sent[-1].service, hub.missed), ("ble_bridge_north_fastcon_effect", {}))      # it works again

    async def test_a_cancel_that_fails_is_tried_again(self):
        hub = home()
        real, fails = hub._send, [True]

        async def send(call):
            if call.service.endswith("_delivery_cancel") and fails:
                raise hubs.NotTaken
            await real(call)
        with mock.patch.object(hub, "_send", send):
            await hub.set_lights([A], {"on": True})
            self.assertEqual((cancels(hub), hub.quieted), ([], {}))
            fails.clear()
            for on in (False, True):
                await hub.set_lights([A], {"on": on})
        self.assertEqual(cancels(hub), [("ble_bridge_south", [1])])

    async def test_somebody_else_uses_the_other_light(self):
        """An automation switches South's light: South may resend that now, so it is told again."""
        hub = home()
        await hub.set_lights([A], {"on": True})
        hub._set(B, "on" if hub.world.states[B]["state"] == "off" else "off")
        await hub.set_lights([A], {"on": False})
        self.assertEqual(len(cancels(hub)), 2)

    async def test_somebody_else_uses_the_group_of_the_other_bridge(self):
        """The group light of South commands the lamp too."""
        def change(raw):
            row, state = (next(r for r in raw[t] if r["entity_id"] == "light.all_oaks") for t in ("entities", "states"))
            raw["entities"].append({**row, "entity_id": "light.south_all", "device_id": SOUTH, "unique_id": "made-up-light-south_all", "original_name": "South all"})
            raw["states"].append({**copy.deepcopy(state), "entity_id": "light.south_all"})
            raw["events"].append(told(SOUTH, "south_all", "1,12"))
        hub = home(change)
        self.assertEqual(hub.world.kind("light.south_all", hub.store), "group")
        await hub.set_lights([A], {"on": True})
        hub._set("light.south_all", "on" if hub.world.states["light.south_all"]["state"] == "off" else "off")
        await hub.set_lights([A], {"on": False})
        self.assertEqual(cancels(hub), [("ble_bridge_south", [1])] * 2)

    async def test_a_slow_cancel(self):
        """The command waits three seconds at most. What comes later counts, but not if the other light got something new meanwhile."""
        for woken in (False, True):
            hub = home()
            real, answer = hub._send, asyncio.Event()

            async def send(call):
                if call.service.endswith("_delivery_cancel") and not answer.is_set():
                    hub.sent.append(call)
                    await answer.wait()
                    return
                await real(call)
            self.assertEqual(hubs.QUIET_WAIT_S, 3)
            with mock.patch.object(hub, "_send", send), mock.patch.object(hubs, "QUIET_WAIT_S", 0.05):
                await asyncio.wait_for(hub.set_lights([A], {"on": True}), 2)
                self.assertEqual(len(lights(hub)), 1)
                await hub.set_lights([A], {"on": False})
                self.assertEqual((len(cancels(hub)), hub.quieted), (1, {}))             # it is on its way: not once more
                if woken:
                    hub._set(B, "on" if hub.world.states[B]["state"] == "off" else "off")
                answer.set()
                await asyncio.gather(*hub.tasks)
                await hub.set_lights([A], {"on": True})
            self.assertEqual(len(cancels(hub)), 2 if woken else 1)

    async def test_a_group_and_its_lamp_in_different_calls(self):
        """The group comes in another block of 16, or needs another brightness for white: still one bridge for both."""
        def change(raw):
            row, state = (next(r for r in raw[t] if r["entity_id"] == "light.oak_10") for t in ("entities", "states"))
            for n in range(100, 118):
                raw["entities"].append({**row, "entity_id": f"light.more_{n}", "unique_id": f"made-up-light-more_{n}", "original_name": f"More {n}"})
                raw["states"].append({**copy.deepcopy(state), "entity_id": f"light.more_{n}"})
                raw["events"].append(told(NORTH, f"more_{n}", str(n)))
        hub = home(change)
        hub.pin(A, B)
        await hub.set_lights([A, *(f"light.more_{n}" for n in range(100, 118)), "light.all_oaks"], {"on": False})
        self.assertNotIn(B, [i for _, some in lights(hub) for i in some])
        hub.sent.clear()
        hub._set("light.all_oaks", "on", brightness=200)
        hub._set(A, "on", brightness=30)
        await hub.set_lights([A, "light.all_oaks"], {"on": True, "color": {"white": True}})
        self.assertEqual(sorted(some for _, some in lights(hub)), [["light.all_oaks"], [A]])

    async def test_no_answer_through_it(self):
        hub = home()
        now = hubs.now_ms()
        tells(hub, SOUTH, 1, "confirmed", signal="-80", age_s="60", **RED)
        self.assertEqual(entry(hub, A)["used"], A)
        await hub.set_lights([A], {"on": False})
        tells(hub, NORTH, 1, "no_answer", signal="-52", age_s="60", now=now + 5000)
        self.assertEqual(entry(hub, A, now + 6000)["used"], B)
        tells(hub, NORTH, 1, "confirmed", signal="-52", age_s="0", now=now + 9000, on="false")
        self.assertEqual(entry(hub, A, now + 10_000)["used"], B)                       # it works too, but nothing is gained by going back at once
        tells(hub, SOUTH, 1, "confirmed", signal="-80", age_s="0", now=now + 11 * MIN, on="false")
        self.assertEqual(entry(hub, A, now + 11 * MIN)["used"], A)                     # 28 dB better, and long enough

    def linked_home(self, listed="none", joined=True):
        """(hub, start): nothing is known of the lamps but North's list, which names those that South got no answer from. joined: South has
        a light for Oak 1 too."""
        def change(raw):
            next(s for s in raw["states"] if s["entity_id"] == "sensor.north_silent")["state"] = listed
            if not joined:
                raw["entities"] = [e for e in raw["entities"] if e["entity_id"] != B]
        hub = home(change)
        self.assertEqual((hub.world._role(NORTH), hub.world._role(SOUTH)), ("primary", "secondary"))
        hub.store.data.update(stats={}, replies={}, asked={}, reports={})
        return hub, hubs.now_ms() + 600 * MIN

    @staticmethod
    def lists(hub, value, at):
        hub.world.states["sensor.north_silent"].update(state=value, last_changed=datetime.fromtimestamp(at / 1000, timezone.utc).isoformat())
        hub._look_at_lists()

    @staticmethod
    def counts(hub, bridge, queries, answered, at, ago_ms=-1):
        hub.on_event("esphome.fastcon_link_stats", {"device_id": bridge, "light_id": "1", "queries": str(queries), "answered": str(answered),
                                                    "last_heard_ms": str(ago_ms)}, at)

    def test_the_other_bridge_is_too_far_away(self):
        """North hears the lamp now and then. South never does, so it comes back into North's list again and again."""
        for joined, name in ((True, "Oak 1"), (True, "light 1"), (False, "Oak 1")):
            for pinned in (None, A, B)[:3 if joined else 1]:
                with self.subTest(joined=joined, name=name, pinned=pinned):
                    hub, start = self.linked_home("none", joined)
                    if pinned:
                        hub.pin(A, pinned)
                    for minute in (0, 20, 40):
                        tells(hub, NORTH, 1, "unknown", age_s="0", now=start + minute * MIN)
                        self.lists(hub, "none", start + minute * MIN)
                        self.lists(hub, name, start + (minute + 10) * MIN)              # three questions of South later
                        self.assertEqual(entry(hub, A, start + (minute + 11) * MIN)["status"], "unconfirmed")
                        self.lists(hub, f"{name}, Oak 7", start + (minute + 12) * MIN)
                        self.assertEqual(entry(hub, A, start + (minute + 13) * MIN)["status"], "unconfirmed")
                    self.assertEqual(entry(hub, A, start + 84 * MIN)["status"], "unconfirmed")
                    self.assertEqual(entry(hub, A, start + 86 * MIN)["status"], "no_answer")        # not lately any more: nobody hears it
                    tells(hub, NORTH, 1, "unknown", age_s="0", now=start + 90 * MIN)
                    self.assertEqual(entry(hub, A, start + 91 * MIN)["status"], "unconfirmed")

    def test_a_silent_lamp_with_a_comma_in_its_name(self):
        hub, start = self.linked_home("none", False)
        hub.world.lamps[A]["original_name"] = "Fence, gate side"
        self.lists(hub, "Oak 7, Fence, gate side, light 9", start)
        self.assertEqual(hub.world.silent_names(NORTH)[0], {"Oak 7", "Fence, gate side", "light 9"})
        self.lists(hub, "Fence", start)                             # another lamp
        self.assertEqual(hub.world.silent_names(NORTH)[0], {"Fence"})

    async def test_the_reports_count_the_questions_of_the_other_bridge(self):
        """North heard the lamp itself. South then asked and heard nothing, and North's report says "no_answer"."""
        for joined in (True, False):
            with self.subTest(joined=joined):
                hub, start = self.linked_home(joined=joined)
                self.assertEqual(entry(hub, A)["used"], A)
                tells(hub, NORTH, 1, "confirmed", age_s="0", now=start, **RED)
                for minute in (8, 30):
                    tells(hub, NORTH, 1, "no_answer", age_s=str(minute * 60), now=start + minute * MIN)
                    lamp = entry(hub, A, start + minute * MIN + 1000)
                    self.assertNotEqual(lamp["status"], "no_answer")
                    self.assertEqual(lamp["used"], A)                                   # and commands stay with North
                tells(hub, NORTH, 1, "no_answer", age_s="3000", now=start + 50 * MIN)
                lamp = entry(hub, A, start + 51 * MIN)
                self.assertEqual((lamp["status"], lamp["used"]), ("no_answer", B if joined else A))      # no bridge hears it: the other one may try

    async def test_the_answer_from_before_still_confirms(self):
        """The bridge's word for the command is gone with its newer "no_answer": then the answer is compared here."""
        for joined in (True, False):
            with self.subTest(joined=joined):
                hub, start = self.linked_home(joined=joined)
                await hub.set_lights([A], {"on": True, "color": {"rgb": [255, 0, 0]}})
                hub.store["asked"][A]["at"] = start
                hub._set(A, "on", brightness=255, rgb_color=[255, 0, 0])
                tells(hub, NORTH, 1, "confirmed", age_s="0", now=start + 10_000, **RED)
                self.assertEqual(entry(hub, A, start + 11_000)["status"], "confirmed")
                tells(hub, NORTH, 1, "no_answer", age_s="600", now=start + 10 * MIN + 10_000)
                self.assertEqual(entry(hub, A, start + 11 * MIN)["status"], "confirmed")

    def test_restart_with_the_lamp_in_the_list(self):
        """The add-on starts and finds the lamp listed. Only when North heard it matters, not since when the list has it."""
        for heard_ago, after_list, want in ((10, False, "unconfirmed"), (10, True, "unconfirmed"), (30, False, "unconfirmed"), (60, False, "no_answer"),
                                            (60, True, "no_answer"), (None, False, "no_answer")):
            with self.subTest(heard_ago=heard_ago, after_list=after_list):
                hub, start = self.linked_home("Oak 1")
                self.assertEqual(set(hub.listed[NORTH]), {"Oak 1"})                     # the first look, while loading
                if heard_ago:
                    tells(hub, NORTH, 1, "unknown", age_s="0", now=start - heard_ago * MIN)
                hub.listed.clear()
                self.lists(hub, "Oak 1", start - ((heard_ago or 0) + (5 if after_list else -5)) * MIN)
                self.assertEqual(entry(hub, A, start)["status"], want)

    def test_restart_with_a_dead_lamp_that_only_the_other_bridge_heard(self):
        """South heard it ten minutes ago, then three times not. Its own old answer does not speak against its own silence."""
        for by_report in (True, False):
            with self.subTest(by_report=by_report):
                hub, start = self.linked_home("Oak 1")
                if by_report:
                    tells(hub, NORTH, 1, "unknown", age_s="0", heard_by="other", now=start - 10 * MIN)
                else:
                    self.counts(hub, SOUTH, 5, 5, start - 10 * MIN, 0)
                hub.listed.clear()
                self.lists(hub, "Oak 1", start - 5 * MIN)
                self.assertEqual(entry(hub, A, start)["status"], "no_answer")
                self.lists(hub, "Oak 1", start - 12 * MIN)                              # heard after that: the list is about to change
                self.assertEqual(entry(hub, A, start)["status"], "unconfirmed")

    def test_heard_long_ago(self):
        """Whoever heard it more than 45 minutes ago, and in whatever order with the list: nobody hears it now."""
        for bridge, by in ((NORTH, "counts"), (SOUTH, "counts"), (SOUTH, "report"), (None, "report"), (SOUTH, "link")):
            with self.subTest(bridge=bridge, by=by):
                hub, start = self.linked_home()
                if bridge is None:                                                      # a third linked bridge: nobody can tell whose partner is whose
                    hub.world.partner = lambda device_id: None
                if by == "counts":
                    self.counts(hub, bridge, 5, 5, start - 50 * MIN, 0)
                elif by == "link":
                    passed_on = next(e for e in base.FIXTURE["events"] if e["type"] == "esphome.bridge_link_reply")["data"]
                    hub.on_event("esphome.bridge_link_reply", {**passed_on, "light_id": "1"}, start - 50 * MIN)
                    self.assertTrue(hub.store["replies"])
                else:
                    tells(hub, NORTH, 1, "unknown", age_s="0", heard_by="other", now=start - 50 * MIN)
                self.lists(hub, "Oak 1", start - 55 * MIN)
                self.assertEqual(entry(hub, A, start)["status"], "no_answer")

    def test_who_heard_an_answer(self):
        """What the link passes on was heard by South, whichever bridge has the light. The add-on's own Bluetooth is one more ear."""
        data = next(e for e in base.FIXTURE["events"] if e["type"] == "esphome.bridge_link_reply")["data"]["data"]
        for gone in (None, A, B):
            with self.subTest(gone=gone):
                hub, start = self.linked_home()
                if gone:
                    hub = home(lambda raw: raw.update(entities=[e for e in raw["entities"] if e["entity_id"] != gone]))
                    hub.store.data.update(stats={}, replies={}, asked={}, reports={})
                light = B if gone == A else A
                hub.on_event("esphome.bridge_link_reply", {"device_id": NORTH, "light_id": "1", "light": "1", "strong": "true", "kind": "0", "data": data}, start - 10 * MIN)
                self.assertEqual(hub.store["replies"][light]["at"], start - 10 * MIN)
                self.lists(hub, "Oak 1 south" if gone == A else "Oak 1", start - 5 * MIN)
                self.assertEqual(entry(hub, light, start)["status"], "no_answer")
                if not gone:
                    hub.world.bluetooth[A] = "linkable_hub_bluetooth_made-up_1"
                    self.assertEqual(hub.world._silence({A: 1}, A, hub.store, start), (None, True))
        # North's own answer is not South's, though it is kept as the lamp's answer too.
        hub, start = self.linked_home()
        tells(hub, NORTH, 1, "unknown", age_s="0", now=start - 10 * MIN, **RED)
        self.counts(hub, NORTH, 5, 5, start - 9 * MIN, 60_000)
        self.counts(hub, NORTH, 6, 5, start - MIN, 9 * 60_000)
        self.assertEqual(entry(hub, A, start)["status"], "no_answer")

    def test_a_command_before_the_lamp_was_listed(self):
        hub, start = self.linked_home()
        hub.store["asked"][A] = {"on": hub.world.look(A)["on"], "at": start}
        self.assertEqual(entry(hub, A, start + MIN)["status"], "sent")
        self.lists(hub, "Oak 1", start + MIN)
        self.assertEqual(entry(hub, A, start + 2 * MIN)["status"], "no_answer")

    def test_no_bridge_hears_it(self):
        """North heard it ten minutes ago, but has asked since and got nothing. So it does not hear it now, and South does not either."""
        hub, start = self.linked_home()
        self.counts(hub, NORTH, 5, 5, start - 10 * MIN, 1000)
        self.lists(hub, "Oak 1", start - 5 * MIN)
        self.assertEqual(entry(hub, A, start)["status"], "unconfirmed")
        self.counts(hub, NORTH, 6, 5, start - MIN, 9 * MIN + 1000)
        self.assertEqual(entry(hub, A, start)["status"], "no_answer")
        self.lists(hub, "none", start)
        self.assertEqual(entry(hub, A, start + 1000)["status"], "no_answer")            # its own question counts without the list too

    def test_each_bridge_asks_for_itself(self):
        """The same rule for a bridge's own questions, whichever of the two is too far away."""
        for far, near, joined in ((NORTH, SOUTH, True), (SOUTH, NORTH, True), (NORTH, SOUTH, False)):
            with self.subTest(far=far, joined=joined):
                hub, start = self.linked_home(joined=joined)
                self.counts(hub, near, 5, 5, start, 0)
                self.counts(hub, far, 3, 0, start + MIN)
                self.counts(hub, far, 4, 0, start + 10 * MIN)
                self.assertEqual(entry(hub, A, start + 11 * MIN)["status"], "unconfirmed")
                self.assertEqual(entry(hub, A, start + 46 * MIN)["status"], "no_answer")

    def test_a_report_of_the_secondary_is_about_itself(self):
        """South asks only for itself. After its own "no_answer" its older hearing is no sign of life."""
        hub, start = self.linked_home()
        tells(hub, SOUTH, 1, "no_answer", age_s="600", now=start)
        self.assertEqual(entry(hub, A, start + 1000)["status"], "no_answer")
        tells(hub, NORTH, 1, "unknown", age_s="0", now=start + 2000)
        self.assertEqual(entry(hub, A, start + 3000)["status"], "unconfirmed")

    def test_a_list_that_is_cut_off(self):
        """Home Assistant takes 255 characters. A lamp that leaves the visible part and comes back was silent all the time."""
        hub, start = self.linked_home()
        at = [start + n * MIN for n in range(9)]
        self.lists(hub, "Oak 1, Oak 2", at[1])
        self.lists(hub, "Oak 7, Oak 1, ...", at[2])
        self.assertEqual({n: hub.listed[NORTH][n] for n in ("Oak 1", "Oak 2", "Oak 7")}, {"Oak 1": at[1], "Oak 2": at[1], "Oak 7": at[2]})
        self.lists(hub, "Oak 1, Oak 2, Oak 3", at[3])
        self.assertEqual(hub.listed[NORTH], {"Oak 1": at[1], "Oak 2": at[1], "Oak 3": 0})   # Oak 3: perhaps cut off before
        self.lists(hub, "Oak 1, Oak 4", at[4])
        self.assertEqual(hub.listed[NORTH], {"Oak 1": at[1], "Oak 4": at[4]})
        # A command is not unanswered because the lamp is shown in the list again.
        hub, start = self.linked_home("Oak 7, ...")
        hub.store["asked"][A] = {"on": hub.world.look(A)["on"], "at": start}
        self.lists(hub, "Oak 7, Oak 1", start + 2000)
        self.assertEqual(entry(hub, A, start + 6000)["status"], "sent")
        hub.store["asked"].clear()
        self.assertEqual(entry(hub, A, start + 6000)["status"], "no_answer")

    def test_whose_list_counts(self):
        """That of the used bridge and its partner. Another lamp's name does not count, nor another bridge's list."""
        hub, start = self.linked_home("Oak 10, light 11")
        self.assertEqual(entry(hub, A, start)["status"], "unconfirmed")
        self.lists(hub, "Oak 1", start)
        hub.world.lamps[B]["original_name"] = "Oak 2"                                   # South's name for it is no name in North's list
        for pinned in (A, B):
            hub.pin(A, pinned)
            self.assertEqual(entry(hub, A, start + MIN)["status"], "no_answer")
        self.lists(hub, "Oak 2", start)
        self.assertEqual(entry(hub, A, start + MIN)["status"], "unconfirmed")
        hub, start = self.linked_home("Oak 2")
        hub.say_same([(N, W)], True)
        hub.pin(N, W)                                                                   # a bridge without a link to North
        self.assertEqual(entry(hub, N, start)["used"], W)
        self.assertEqual(entry(hub, N, start)["status"], "unconfirmed")
        hub.pin(N, N)
        self.assertEqual(entry(hub, N, start)["status"], "no_answer")

    def test_the_list_is_followed_live(self):
        """Home Assistant tells each change of the list. The time that counts is the one when the lamp came into it."""
        hub, seen = hubs.LiveHub(Store(), "", ""), home()
        hub.world = seen.world
        hub._look_at_lists()
        state = copy.deepcopy(hub.world.states["sensor.north_silent"])
        for value, minute in (("Oak 10, Oak 1", 1), ("Oak 1", 2), ("bridge link down", 3), ("Oak 1, Oak 2", 4)):
            at = f"2030-01-01T00:0{minute}:00+00:00"
            hub._apply("state_changed", {"entity_id": state["entity_id"], "new_state": {**state, "state": value, "last_changed": at, "last_updated": at}}, 0)
        start = datetime(2030, 1, 1, tzinfo=timezone.utc).timestamp() * 1000
        self.assertEqual(hub.listed[NORTH], {"Oak 1": start + MIN, "Oak 2": start + 4 * MIN})

    async def test_a_group_and_its_lamp(self):
        """Both are chosen: the lamp goes through the group's bridge, so that not two bridges send it the same."""
        hub = home()
        hub.pin(A, B)
        await hub.set_lights(["light.all_oaks", A], {"on": True})
        self.assertEqual(lights(hub), [("turn_on", ["light.all_oaks", A])])
        await hub.start_effect(["light.all_oaks", A], "rg_color", 60, None)
        self.assertEqual({c.service for c in hub.sent if c.service.endswith("_effect")}, {"ble_bridge_north_fastcon_effect"})
        hub.sent.clear()
        await hub.set_lights([A], {"on": True})
        self.assertEqual(lights(hub), [("turn_on", [B])])

    async def test_questions_go_to_every_bridge(self):
        hub = home()
        hub.say_same([(N, W)], True)
        await hub.ask([N])
        self.assertEqual({c.service for c in hub.sent}, {f"ble_bridge_{b}_fastcon_query_state" for b in ("north", "south", "west")})
        hub.sent.clear()
        await hub.identify([N])
        self.assertEqual([c.service for c in hub.sent], ["ble_bridge_north_fastcon_lamp_identify"])
        for task in hub.tasks:
            task.cancel()

    async def test_effect_through_the_chosen_bridge_and_back(self):
        hub = home()
        hub.pin(A, B)
        await hub.start_effect([A], "rg_color", 60, None)
        self.assertEqual((list(hub.running), hub.sent[-1].service), ([B], "ble_bridge_south_fastcon_effect"))
        self.assertEqual(entry(hub, A)["effect"]["name"], hubs.world.effects.PRESETS["rg_color"][0])
        hub.pin(A, None)
        hub.pin(A, A)                                             # Stop still goes to the one that runs it
        await hub.stop_effect([A])
        self.assertEqual(lights(hub)[-1][1], [B])
        self.assertEqual(hub.running, {})
        look = hub.world.look(B)
        self.assertEqual((look["on"], look["color"]), (True, {"rgb": [255, 0, 0]}))

    async def test_effect_and_its_bridge_goes(self):
        hub = home()
        await hub.start_effect([A], "rg_color", 60, None)
        turn_off_bridge(hub, NORTH)
        self.assertTrue(entry(hub, A)["effect"])
        hub.store.dirty = False
        self.assertEqual((hub._stop_through(hub.there(), [A]), list(hub.running), hub.store.dirty), ([B], [B], True))
        await hub.stop_effect([A])
        self.assertEqual((lights(hub)[-1][1], hub.running, entry(hub, A)["effect"]), ([B], {}, None))

    async def test_a_command_through_the_other_bridge_ends_the_effect(self):
        hub = home()
        await hub.start_effect([A], "rg_color", 60, None)
        hub.pin(A, B)
        await hub.set_lights([A], {"on": False})
        self.assertEqual((hub.running, entry(hub, A)["effect"]), ({}, None))

    async def test_an_effect_that_is_refused_changes_nothing(self):
        hub = home()
        await hub.start_effect([A], "rg_color", 60, None)
        before = copy.deepcopy(hub.running)
        hub.pin(A, B)
        with mock.patch.object(hub, "_send", side_effect=hubs.NotTaken), self.assertRaises(hubs.NotTaken):
            await hub.start_effect([A], "rg_jump", 60, None)
        self.assertEqual(hub.running, before)

    async def test_effect_by_the_bridge_that_can(self):
        hub = home(lambda raw: raw["esphome_services"].pop("ble_bridge_north_fastcon_effect"))
        self.assertEqual(entry(hub, A)["effectBy"], "bridge")
        await hub.start_effect([A], "rg_color", 60, None)
        self.assertEqual(hub.sent[-1].service, "ble_bridge_south_fastcon_effect")

    async def test_stop_for_a_group_whose_lamp_runs_elsewhere(self):
        hub = home()
        hub.pin(A, B)
        await hub.start_effect([A], "rg_color", 60, None)
        await hub.stop_effect(["light.all_oaks"])
        self.assertIn(B, [i for _, some in lights(hub) for i in some])
        self.assertEqual(hub.running, {})

    async def test_one_bridge_and_no_change(self):
        """A home with one bridge: nothing new is sent, kept or asked."""
        def change(raw):
            raw["devices"] = [d for d in raw["devices"] if d["id"] not in (SOUTH, WEST)]
            raw["entities"] = [e for e in raw["entities"] if e["device_id"] not in (SOUTH, WEST)]
            raw["events"] = [e for e in raw["events"] if e["data"]["device_id"] == NORTH]
        hub = home(change)
        lamps = [l["id"] for l in hub.view()["lamps"] if l["kind"] != "group"]
        await hub.set_lights(lamps, {"on": True})
        await hub.start_effect(["light.all_oaks"], "rg_color", 60, None)
        await hub.stop_effect(["light.all_oaks"])
        view = hub.view()
        self.assertEqual(cancels(hub), [])
        self.assertEqual((view["questions"], view["severalBridges"]), ([], False))
        self.assertTrue(all((l["ways"], l["notSame"], l["used"], l["pinned"]) == ([], [], l["id"], None) for l in view["lamps"]))
        self.assertEqual((hub.store["same"], hub.store["pins"], hub.store["chosen"], hub.missed, hub.quieted), ({}, {}, {}, {}, {}))
        self.assertNotIn("several bridges", bundle(hub))


class State(unittest.IsolatedAsyncioTestCase):
    """One lamp has one state."""

    async def test_the_newest_real_change_wins(self):
        hub = home()
        hub._set(B, "off")
        self.assertEqual(entry(hub, A)["shown"]["on"], False)
        hub._set(A, "on", brightness=99)
        self.assertEqual(entry(hub, A)["shown"]["brightness"], 99)

    async def test_a_bridge_that_restarts_says_nothing_new(self):
        """South comes back with an old state and a newer time. The lamp did not change."""
        hub = home()
        await hub.set_lights([A], {"on": True, "color": {"rgb": [255, 0, 0]}})
        turn_off_bridge(hub, SOUTH)
        self.assertEqual(entry(hub, A)["shown"]["on"], True)
        turn_off_bridge(hub, SOUTH, online=True)
        lamp = entry(hub, A)
        self.assertEqual((lamp["shown"]["on"], lamp["used"]), (True, A))

    async def test_home_assistant_restarts(self):
        """All states get the same new time. What was asked last counts."""
        hub = home()
        await hub.set_lights([A], {"on": True})
        hub.changes.clear()
        later = datetime.fromtimestamp(hubs.now_ms() / 1000 + 600, timezone.utc).isoformat()
        for state in hub.world.states.values():
            state.update(last_changed=later, last_updated=later)
        hub.world.states[B]["state"] = "off"
        self.assertEqual(entry(hub, A)["shown"]["on"], True)

    async def test_both_answers_disagree(self):
        """North asked for red. South hears "blue" later than North heard "red": the newest answer counts, and nobody says confirmed."""
        hub = home()
        now = hubs.now_ms()
        await hub.set_lights([A], {"on": True, "color": {"rgb": [255, 0, 0]}})
        tells(hub, NORTH, 1, "confirmed", signal="-52", age_s="0", now=now + 2000, **RED)
        self.assertEqual(entry(hub, A, now + 2500)["status"], "confirmed")
        tells(hub, SOUTH, 1, "confirmed", signal="-80", age_s="0", now=now + 8000, **BLUE)      # as South had asked long ago
        lamp = entry(hub, A, now + 9000)
        self.assertEqual((lamp["status"], lamp["said"]["color"]), ("different", {"rgb": [0, 0, 255]}))
        self.assertEqual((lamp["shown"]["color"], lamp["shownBy"]), ({"rgb": [0, 0, 255]}, "lamp"))

    async def test_an_older_answer_confirms_nothing(self):
        hub = home()
        now = hubs.now_ms()
        tells(hub, SOUTH, 1, "confirmed", signal="-80", age_s="60", now=now - 1000, **RED)
        await hub.set_lights([A], {"on": True, "color": {"rgb": [255, 0, 0]}})
        tells(hub, SOUTH, 1, "confirmed", signal="-80", age_s="61", now=hubs.now_ms() + 1000, **RED)
        self.assertEqual(entry(hub, A, now + 3000)["status"], "sent")

    async def test_what_the_same_bridge_said_before_the_command(self):
        for verdict in ("confirmed", "no_answer", "different"):
            hub = home()
            tells(hub, NORTH, 1, verdict, signal="-52", age_s="0", now=hubs.now_ms() - 2000, **RED)
            await hub.set_lights([A], {"on": True, "color": {"rgb": [0, 0, 255]}})
            self.assertEqual(entry(hub, A)["status"], "sent", verdict)

    async def test_the_other_bridge_hears_the_answer(self):
        """The one that sent it hears nothing. The lamp did answer, so this is no "no answer"."""
        hub = home()
        now = hubs.now_ms()
        await hub.set_lights([A], {"on": True, "brightness": 255, "color": {"rgb": [255, 0, 0]}})
        tells(hub, SOUTH, 1, "different", signal="-80", age_s="0", now=now + 4000, **RED)       # different from what South had sent once
        tells(hub, NORTH, 1, "no_answer", now=now + 9000)
        self.assertEqual(entry(hub, A, now + 10_000)["status"], "confirmed")

    async def test_an_older_bridge_does_not_judge(self):
        """North's firmware tells no verdict, so the lamp's answer is compared here. With one that does, that is left to the bridge."""
        for judges in (False, True):
            hub = home(None if judges else lambda raw: raw["esphome_services"].pop("ble_bridge_north_fastcon_lamp_report"))
            await hub.set_lights([A], {"on": True, "brightness": 255, "color": {"rgb": [255, 0, 0]}})
            now = hubs.now_ms()
            hub.store["replies"][A] = {"on": True, "brightness": 255, "color": {"rgb": [255, 0, 0]}, "at": now + 1000}
            self.assertEqual(entry(hub, A, now + 2000)["status"], "sent" if judges else "confirmed")

    async def test_confirmed_only_next_to_what_was_confirmed(self):
        """Two seconds after red was sent through North and confirmed there, somebody makes the lamp blue through South."""
        hub = home()
        now = hubs.now_ms()
        await hub.set_lights([A], {"on": True, "color": {"rgb": [255, 0, 0]}})
        tells(hub, NORTH, 1, "confirmed", signal="-52", age_s="0", now=now + 1000, **RED)
        self.assertEqual(entry(hub, A, now + 1500)["status"], "confirmed")
        at = datetime.fromtimestamp((now + 2000) / 1000, timezone.utc).isoformat()
        hub.world.states[B].update(state="on", last_updated=at, last_changed=at)
        hub.world.states[B]["attributes"].update(brightness=255, color_mode="rgb", rgb_color=[0, 0, 255])
        hub.changes[B] = now + 2000
        lamp = entry(hub, A, now + 2500)
        self.assertEqual((lamp["shown"]["color"], lamp["status"]), ({"rgb": [0, 0, 255]}, "unconfirmed"))
        tells(hub, NORTH, 1, "confirmed", signal="-52", age_s="2", now=now + 3000, **RED)          # told later, but heard before
        self.assertEqual(entry(hub, A, now + 3500)["status"], "unconfirmed")

    async def test_the_light_that_got_the_command_has_its_time(self):
        """Home Assistant still shows a step of before, a second after the command. That is no news."""
        hub = home()
        now = hubs.now_ms()
        hub._set(A, "off")
        hub.store["asked"][A] = {"on": True, "at": now - 1000}
        self.assertEqual(entry(hub, A, now + 200)["status"], "sent")

    async def test_signal_and_last_heard(self):
        hub = home()
        now = hubs.now_ms()
        tells(hub, SOUTH, 1, "confirmed", signal="-80", signal_best="-77", age_s="0", now=now, **RED)
        lamp = entry(hub, A, now + 1000)
        self.assertEqual((lamp["rssi"], [w["signal"] for w in lamp["ways"]]), (-52, [-52, -80]))
        self.assertEqual(lamp["heardAt"], lamp["ways"][1]["heardAt"])
        self.assertGreater(lamp["heardAt"], lamp["ways"][0]["heardAt"])


class Numbers(unittest.IsolatedAsyncioTestCase):
    async def test_a_number_that_gets_another_lamp(self):
        """What the user said about the old lamp, and how it was reached, is forgotten with it."""
        hub = home()
        hub.say_same([(N, W)], True)
        hub.pin(N, W)
        hub.place(W, {"x": .5, "y": .5})
        hub.place(A, {"x": .1, "y": .1})
        hub.forget_number(2, NORTH, "x")
        self.assertEqual((hub.store["same"], hub.store["pins"], set(hub.store["places"])), ({}, {}, {A}))
        self.assertIn(W, ids(hub))

    async def test_numbers_in_use_of_the_whole_network(self):
        """The lamp of this computer's Bluetooth is Oak 2 of North: so North is in that network, and all its numbers are taken there."""
        networks, garden = saved((2, None), (77, None))
        hub = home(with_own(garden, 2, 77), networks)
        self.assertNotIn(77, hub.pairing.used_at(NORTH))
        hub.say_same([(N, f"light.own_{garden}_2")], True)
        self.assertIn(77, hub.pairing.used_at(NORTH))
        self.assertNotIn(77, hub.pairing.elsewhere(NORTH))
        self.assertNotIn(77, hub.pairing.used_at(WEST))

    async def test_the_linked_bridge_may_have_the_same_number(self):
        hub = home()
        self.assertTrue(hub.world.number_taken("light.switch_lamp", 21, hub.store))     # South has it itself
        self.assertFalse(hub.world.number_taken("light.switch_lamp", 2, hub.store))     # North's lamp 2 is the same lamp


def bundle(hub):
    now = hubs.now_ms() // 1000
    return support.collect(hub, now - 900, now + 1, False)()[0]


class Bundle(unittest.IsolatedAsyncioTestCase):
    async def test_words(self):
        hub = home()
        hub.view()
        hub.say_same([(N, W)], True)
        hub.pin(N, W)
        await hub.set_lights([A], {"on": True})
        text = bundle(hub)
        for part in ("the same lamp as Bridge 1 Lamp 1 (linked bridges, same number)", "Bridge 2 Lamp 1: on", "the same lamp as Bridge 1 Lamp 2 (the user said so), used for commands, chosen by the user",
                     "The user about Bridge 1 Lamp 2 and Bridge 3 Lamp 2: one lamp", "Bridge 1 Lamp 2 is reached through Bridge 3 Lamp 2, before through Bridge 1 Lamp 2: chosen by the user",
                     "Lamps that several bridges reach: 3", "Bridge 2: told to stop resending to Lamp 1: ok"):
            self.assertIn(part, text)
        for name in ("Oak", "oak", "Porch", "West", "South bridge", "strip"):
            self.assertNotIn(name, text)


class Web(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.hub = home()
        with mock.patch("lampui.server.make_guard", lambda *_: _open):
            self.client = TestClient(TestServer(server.make_app(self.hub, preview_port=1)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def post(self, path, **data):
        answer = await self.client.post(f"/api/{path}", json=data)
        return answer.status, await answer.json()

    async def test_same(self):
        self.assertEqual((await self.post("same", pairs=[[N, W]], same=True))[0], 200)
        self.assertEqual(self.hub.store["same"], {rules.pair(N, W): "same"})
        self.assertEqual((await self.post("same", pairs=[[N, W]], same=None))[0], 200)
        self.assertEqual(self.hub.store["same"], {})
        for wrong in ({"pairs": [], "same": True}, {"pairs": [[N]], "same": True}, {"pairs": [[N, N]], "same": True}, {"pairs": [[N, "light.oak_10"]], "same": True},
                      {"pairs": [[N, "light.nobody"]], "same": True}, {"pairs": [[N, W]], "same": 1}, {"pairs": [[N, W]], "same": "same"}, {"pairs": N, "same": True},
                      {"pairs": [["light.all_oaks", W]], "same": True}, {"pairs": [[N, "light.step"]], "same": True}, {"pairs": [[N, [W]]], "same": True}):
            self.assertEqual((await self.post("same", **wrong))[0], 400, wrong)
        self.assertEqual(self.hub.store["same"], {})

    async def test_way(self):
        self.assertEqual((await self.post("way", lamp=A, way=B))[0], 200)
        self.assertEqual(entry(self.hub, A)["used"], B)
        self.assertEqual((await self.post("way", lamp=A, way=None))[0], 200)
        self.assertEqual((self.hub.store["pins"], entry(self.hub, A)["pinned"]), ({}, None))
        for wrong in ({"lamp": A, "way": W}, {"lamp": A, "way": 5}, {"lamp": "light.nobody", "way": None}, {"lamp": A, "way": [B]}):
            self.assertEqual((await self.post("way", **wrong))[0], 400, wrong)

    async def test_the_number_of_one_light(self):
        """South's number was wrong and made it one lamp with Oak 1. Only South's is changed, whoever leads."""
        self.assertEqual((await self.post("lamp", lamp=B, number=5, kind=None))[0], 200)
        self.assertEqual((self.hub.store["numbers"].get(A), self.hub.store["numbers"][B]), (1, 5))
        self.assertEqual((entry(self.hub, A)["ways"], entry(self.hub, A)["number"]), ([], 1))
        status, answer = await self.post("lamp", lamp=B, number=None, kind=None)            # as the bridge says: that puts them together again
        self.assertEqual((status, answer["ask"]["title"]), (409, "The same lamp as Oak 1?"))
        self.assertIn("With number 1, Oak 1 south (BLE Bridge South) is the same lamp as Oak 1 (North bridge): the two bridges are linked", answer["ask"]["lines"][0])
        self.assertEqual(self.hub.store["numbers"][B], 5)
        self.assertEqual((await self.post("lamp", lamp=B, number=None, kind=None, confirm=[A, B]))[0], 200)
        self.assertEqual([(w["id"], w["number"], w["typedNumber"], w["toldNumber"]) for w in entry(self.hub, A)["ways"]], [(A, 1, 1, 1), (B, 1, None, 1)])
        self.assertEqual((await self.post("lamp", lamp=B, number=None, kind="group"))[0], 200)
        self.assertEqual((self.hub.store["kinds"].get(A), self.hub.store["kinds"][B]), (None, "group"))
        for wrong in (1, None, "yes", True, [5]):
            self.assertEqual((await self.post("lamp", lamp=B, number=None, kind=None, confirm=wrong))[0], 400)
        self.assertEqual((await self.post("lamp", lamp="light.nobody", number=None, kind=None))[0], 400)
        self.assertEqual((await self.post("way", lamp=A, way=None, confirm=[]))[0], 400)

    async def test_a_number_that_joins_through_a_saved_network(self):
        lamp = self.hub.networks
        garden = lamp.add("Garden", KEY, [Lamp(77, "Lamp 77", None, None, None, (), WEST)])
        self.hub = home(with_own(garden, 77), lamp)
        await self.client.close()
        with mock.patch("lampui.server.make_guard", lambda *_: _open):
            self.client = TestClient(TestServer(server.make_app(self.hub, preview_port=1)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        strip = "light.west_strip"
        status, answer = await self.post("lamp", lamp=strip, number=77, kind=None)
        self.assertEqual((status, strip in self.hub.store["numbers"]), (409, False))
        self.assertIn("both reach the same number in the same saved network", answer["ask"]["lines"][0])
        self.assertEqual((await self.post("lamp", lamp=strip, number=77, kind=None, confirm=answer["ask"]["lights"]))[0], 200)
        self.assertEqual(len(entry(self.hub, strip)["ways"]), 2)
        self.assertEqual((await self.post("lamp", lamp="light.strip", number=78, kind=None))[0], 200)       # nothing to join

    async def test_what_a_light_stands_for_can_join_too(self):
        """South's light was called a group. As one lamp it has number 1 again."""
        for kind in ("lamp", None):
            self.hub.store["kinds"][B] = "group"
            status, answer = await self.post("lamp", lamp=B, number=None, kind=kind)
            self.assertEqual((status, answer["ask"]["lights"], self.hub.store["kinds"][B]), (409, [A, B], "group"), kind)
            self.assertEqual((await self.post("lamp", lamp=B, number=None, kind=kind, confirm=[A, B]))[0], 200)
            self.assertEqual(len(entry(self.hub, A)["ways"]), 2)

    async def test_a_yes_counts_only_for_its_question(self):
        """Another light has come to Oak 1 since the question was shown."""
        self.hub.store["numbers"][B] = 5
        _, answer = await self.post("lamp", lamp=B, number=None, kind=None)
        self.hub.store["numbers"][W] = 1
        event = told(WEST, "west_oak", "1")
        self.hub.on_event(event["type"], event["data"], 0)
        self.assertEqual(agree(self.hub, [(A, W)], True), [])
        status, again = await self.post("lamp", lamp=B, number=None, kind=None, confirm=answer["ask"]["lights"])
        self.assertEqual((status, answer["ask"]["lights"], again["ask"]["lights"], self.hub.store["numbers"][B]), (409, [A, B], [A, B, W], 5))
        self.assertEqual((await self.post("lamp", lamp=B, number=None, kind=None, confirm=[A, B, W, N]))[0], 409)
        self.assertEqual((await self.post("lamp", lamp=B, number=None, kind=None, confirm=again["ask"]["lights"]))[0], 200)

    async def read(self, hub, *lamps, text=None):
        """The preview of an export with these (number, name), or of this text, and what the page sends to save it as it is."""
        self.hub = hub
        await self.client.close()
        with mock.patch("lampui.server.make_guard", lambda *_: _open):
            self.client = TestClient(TestServer(server.make_app(hub, preview_port=1)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        text = text or json.dumps({"Ctrlkey": "0badf00d", "Group": [{"groupId": 0, "groupName": "All"}], "BleDv": [{"addr": n, "name": name, "type": 43169} for n, name in lamps]})
        _, answer = await self.post("import/read", text=text, password=None)
        network = answer["networks"][0]
        return network["matches"], {"ticket": answer["ticket"], "network": 0, "target": network["targets"][0]["id"], "name": "Other", "take": [],
                                    "lights": [m["light"] for m in network["matches"] if m["by"] == "name"]}

    async def test_an_import_asks_before_it_joins(self):
        """The export is of another network. Its "Shelf" has number 2, and so has Oak 2 at the linked bridge."""
        for networks in (None, saved((2, NORTH))[0]):
            hub = home(shelf, networks)
            before = [n.name for n in hub.networks.all()], dict(hub.store["numbers"])
            matches, save = await self.read(hub, (2, "Shelf"), (33, "Lamp 33"))
            self.assertEqual({m["light"]: m["joins"] for m in matches}, {N: None, W: None, SHELF: "Oak 2 (North bridge)"})
            for wrong in ([], [SHELF], [N, SHELF, W]):
                status, answer = await self.post("import/save", **save, confirm=wrong)
                self.assertEqual((status, answer["ask"]["lights"], answer["ask"]["title"]), (409, [N, SHELF], "The same lamp?"))
                self.assertIn("With number 2, Shelf (BLE Bridge South) is the same lamp as Oak 2 (North bridge): ", answer["ask"]["lines"][0])
                self.assertEqual(([n.name for n in hub.networks.all()], hub.store["numbers"]), before)                # nothing is saved yet
                self.assertEqual(entry(hub, N)["ways"], [])
            self.assertEqual((await self.post("import/save", **save, confirm=True))[0], 400)
            status, answer = await self.post("import/save", **save, confirm=[N, SHELF])
            self.assertEqual((status, answer["numbers"], hub.store["numbers"][SHELF], len(hub.networks.all())), (200, 1, 2, len(before[0]) + 1))
            self.assertEqual([w["id"] for w in entry(hub, N)["ways"]], [N, SHELF])

    async def test_an_import_without_that_tick(self):
        hub = home(shelf)
        _, save = await self.read(hub, (2, "Shelf"))
        status, answer = await self.post("import/save", **{**save, "lights": []})
        self.assertEqual((status, answer["numbers"], SHELF in hub.store["numbers"], entry(hub, N)["ways"]), (200, 0, False, []))

    async def test_an_import_with_a_light_that_joins_nothing(self):
        hub = home(shelf)
        matches, save = await self.read(hub, (34, "Shelf"))
        self.assertEqual([(m["light"], m["joins"]) for m in matches], [(SHELF, None)])
        self.assertEqual((await self.post("import/save", **save))[1]["numbers"], 1)

    async def test_an_import_that_joins_by_the_network_it_brings(self):
        """The file tells which bridge has paired the lamp. Only with it, the light and this computer's Bluetooth are surely one lamp."""
        file, networks = Networks(), Networks()
        file.add("Garden", KEY, [Lamp(40, "Shelf", bridge=SOUTH)])
        garden = networks.add("Garden", KEY, [Lamp(40, "Shelf")])
        own = f"light.own_{garden}_40"
        matches, save = await self.read(home(both(shelf, with_own(garden, 40)), networks), text=exporting.write(file.all(), lambda _: None))
        self.assertEqual((save["target"], next(m["joins"] for m in matches if m["light"] == SHELF)), (garden, "Own 40 (This computer)"))
        status, answer = await self.post("import/save", **save)
        self.assertEqual((status, answer["ask"]["lights"], networks.get(garden).lamps[0].bridge), (409, sorted([own, SHELF]), None))      # it was only tried
        self.assertEqual((await self.post("import/save", **save, confirm=answer["ask"]["lights"]))[0], 200)
        self.assertEqual((len(entry(self.hub, SHELF)["ways"]), networks.get(garden).lamps[0].bridge), (2, SOUTH))

    async def test_an_import_that_replaces_a_lamp_forgets_what_was_said(self):
        """Oak 2 and Shelf were not the same lamp. Now the file's Shelf takes Oak 2's number, and that answer goes with Oak 2."""
        ids = "2aad00000009", "2aad00000002"
        for bridge in (NORTH, None):
            networks = Networks()
            garden = networks.add("Garden", KEY, [Lamp(2, "Oak 2", None, None, ids[0], (), bridge)])
            hub = home(shelf, networks)
            hub.say_same([(N, SHELF)], False)
            hub.say_same([(N, W)], False)
            marks = dict(hub.store["same"])
            file = json.dumps({"Ctrlkey": KEY.hex(), "Group": [{"groupId": 0, "groupName": "All"}], "BleDv": [{"addr": 2, "name": "Shelf", "type": 43169, "did": ids[1]}]})
            matches, save = await self.read(hub, text=file)
            self.assertEqual((save["target"], next(m["joins"] for m in matches if m["light"] == SHELF)), (garden, "Oak 2 (North bridge)"))
            status, answer = await self.post("import/save", **{**save, "take": [2]})
            self.assertEqual((status, answer["ask"]["lights"], hub.store["same"], networks.get(garden).lamps[0].name), (409, [N, SHELF], marks, "Oak 2"))
            status, _ = await self.post("import/save", **{**save, "take": [2]}, confirm=[N, SHELF])
            self.assertEqual((status, [w["id"] for w in entry(hub, N)["ways"]], networks.get(garden).lamps[0].name), (200, [N, SHELF], "Shelf"))

    async def test_an_import_keeps_what_was_said_about_others(self):
        """Another saved network has number 2 too and nobody knows which bridge, so nothing about the lights is forgotten."""
        networks = Networks()
        networks.add("Garden", KEY, [Lamp(2, "Oak 2", None, None, "2aad00000009")])
        networks.add("Shed", bytes.fromhex("0badf00d"), [Lamp(2, "Other")])
        hub = home(shelf, networks)
        hub.say_same([(N, SHELF)], False)
        file = json.dumps({"Ctrlkey": KEY.hex(), "Group": [{"groupId": 0, "groupName": "All"}], "BleDv": [{"addr": 2, "name": "Shelf", "type": 43169, "did": "2aad00000002"}]})
        matches, save = await self.read(hub, text=file)
        self.assertIsNone(next(m["joins"] for m in matches if m["light"] == SHELF))
        self.assertEqual((await self.post("import/save", **{**save, "take": [2]}))[0], 200)
        self.assertEqual((hub.store["same"], entry(hub, N)["ways"]), ({rules.pair(N, SHELF): "not"}, []))

    async def test_an_answer_that_needs_a_yes(self):
        status, answer = await self.post("same", pairs=[[A, B]], same=False)
        self.assertEqual((status, set(answer["ask"]), self.hub.store["same"]), (409, {"title", "lines", "yes", "lights"}, {}))
        self.assertEqual((await self.post("same", pairs=[[A, B]], same=False, confirm=[A, B]))[0], 200)
        self.assertEqual(self.hub.store["same"], {rules.pair(A, B): "not"})
        self.assertEqual((await self.post("same", pairs=[[A, B]], same=None))[0], 200)

    async def test_the_area_of_all_lights(self):
        area = next(iter(self.hub.world.areas))
        self.assertEqual(await self.post("area", lamps=[B, N], area=area), (200, {"done": 2}))
        self.assertEqual({f["entity_id"] for f in self.hub.areas_sent}, {A, B, N})
        self.assertEqual({w["areaId"] for w in entry(self.hub, A)["ways"]}, {area})
        await self.post("same", pairs=[[A, B]], same=False, confirm=[A, B])
        self.assertEqual([entry(self.hub, i)["areaId"] for i in (A, B)], [area, area])              # both keep it

    async def test_an_area_that_only_some_lights_got(self):
        area, real = next(iter(self.hub.world.areas)), self.hub._send_area

        async def send(fields):
            if fields["entity_id"] == B:
                raise hubs.NotReady
            await real(fields)
        with mock.patch.object(self.hub, "_send_area", send):
            with self.assertRaises(hubs.PartlyDone) as one:
                await self.hub.set_area([A], area)
            with self.assertRaises(hubs.PartlyDone) as two:
                await self.hub.set_area([N, A], area)
        self.assertEqual(str(one.exception), "Oak 1 has the new area at North bridge, but not at BLE Bridge South. Try again.")
        self.assertEqual(str(two.exception), "Only 1 of 2 lamps were changed. Oak 1 has the new area at North bridge, but not at BLE Bridge South. Try again.")

    async def test_an_old_address_of_the_lamp(self):
        """Another window may still know it as the light of the other bridge."""
        status, answer = await self.post("light", lamps=[B, A], change={"on": False})
        self.assertEqual((status, answer, lights(self.hub)), (200, {"done": 1, "left": 0}, [("turn_off", [A])]))
        self.assertEqual((await self.post("order", order=[B, N]))[0], 200)
        self.assertEqual(self.hub.view()["order"][:2], [A, N])

    async def test_counts(self):
        status, answer = await self.post("stats", lamps=[A])
        self.assertEqual((status, answer), (200, {"done": 1, "left": 0}))


@server.web.middleware
async def _open(request, handler):
    try:
        return await handler(request)
    except server.BadRequest as err:
        return server.error(400, str(err))
    except hubs.AskFirst as err:
        return server.ask_first(err)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    unittest.main()
