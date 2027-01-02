# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of removing lamps, and of exporting networks and importing them again. Keys, device IDs and lamps are made up."""
import asyncio
import copy
import dataclasses
import json
import pathlib
import random
import tempfile
import time
import unittest
from unittest import mock

import test_networks
from test_networks import ID1, ID2, ID3, KEY, KEY2, NORTH, OAK, PORCH, SOUTH, Bridge, export

import test_addon
from lampui import exporting, importers
from lampui.networks import Lamp, Networks, NotSaved, Pending, Removed, Unsure, differences, which_bridge

PASSWORD = "a long made-up password"
AWAY = "bridge-of-another-home-assistant"
# Written with Node's crypto from docs/NETWORKS_FILE.md, not with this code: other programs must be able to do the same.
SAMPLE = {"format": "linkable-hub-networks", "version": 1, "protected": {
    "kdf": "scrypt", "n": 32768, "r": 8, "p": 3, "salt": "bWFkZS11cCBzYWx0IDE2Yg==", "cipher": "aes-256-gcm", "nonce": "bWFkZS11cCAxMiBi", "data":
    "nBtclgWt36cXDECY+MU0qlMX3XNEyuMwn/n7/U60/q6j9f8qMv0wfgO1Cl41aiykNeublWE0HyY5PF7bILSn+vy9fMSrI70Y8YMNXLI8HBygcBTLy+HUr0As5DE4GUxpDd+jKRYMhL2S"
    "K765cW0VG8g5FfriE+wQVgkDmMuXCQJJZElv00AmFh8MqGww9A0BwHk5kiXLoxy90TeRyPo2wCeBfQ2gyOeagRlaolPyXSN0s2agQ/AD14P4LN5r3U8FqvFmCqWBagQWtTYBamZIi1Vo"
    "dXlgc9bUcTN/Wyao37taSYjRFbl/uIKVgsoQAkXAA634bljDrVIw9etTS1F5xEUgmUb2RDJw60AuGlpNP5PUSLIV4pQ="}}
GATE = Lamp(4, "Gate")


def full(path=None):
    """Networks with everything a network can have."""
    networks = Networks(path)
    garden = networks.add("Garten \u00fc", KEY, [dataclasses.replace(OAK, groups=(2, 5), bridge=NORTH), PORCH, GATE], {2: "Path", 5: "Yard"},
                          unsure={9: Unsure(ID3, SOUTH), 3: Unsure(ID2)})
    networks.remove(garden, [4])
    networks.add("Shed", None, [Lamp(1, "Shed 1")])
    return networks, garden


def write(networks, **more):
    return exporting.write(networks.all(), {NORTH: "North bridge"}.get, **more)


def bring(networks, text, password=None, take=()):
    """What the import page does, for all networks of the file."""
    for mesh in importers.read(text, password):
        target = importers.targets(networks, mesh)[0]
        reserved = {"removed": mesh["removed"], "unsure": mesh["unsure"]}
        if target["id"] is None:
            networks.add(mesh["label"], importers.key_of(mesh), importers.lamps_of(mesh), mesh["groups"], wish=mesh["id"], **reserved)
        else:
            networks.merge(target["id"], importers.key_of(mesh), importers.lamps_of(mesh), mesh["groups"], take, **reserved)


class Remove(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "networks.json"
        self.networks = Networks(self.path)
        self.garden = self.networks.add("Garden", KEY, [OAK, PORCH, GATE], {2: "Path"})

    @property
    def now(self):
        return Networks(self.path).get(self.garden)          # what is in the file

    def test_remove_and_put_back(self):
        before = self.now
        self.assertEqual(self.networks.remove(self.garden, [3, 1]), [OAK, PORCH])
        self.assertEqual((self.now.lamps, sorted(self.now.removed)), ((GATE,), [1, 3]))
        self.networks.put_back(self.garden, [1, 3])
        self.assertEqual(self.now, before)

    def test_free(self):
        self.networks.remove(self.garden, [1, 3])
        self.networks.free(self.garden, [3])
        self.assertEqual(sorted(self.now.removed), [1])
        for change in (self.networks.free, self.networks.put_back):
            with self.assertRaises(NotSaved):
                change(self.garden, [3])
        self.assertEqual(sorted(self.now.removed), [1])

    def test_all_or_nothing(self):
        text = self.path.read_text()
        for change in (lambda: self.networks.remove(self.garden, [1, 77]), lambda: self.networks.remove("x", [1]),
                       lambda: self.networks.rename_lamp(self.garden, 77, "New"), lambda: self.networks.delete("x")):
            with self.assertRaises(NotSaved):
                change()
        self.assertEqual(self.path.read_text(), text)

    def test_rename(self):
        self.networks.rename(self.garden, "Yard")
        self.networks.rename_lamp(self.garden, 3, "Door")
        self.assertEqual((self.now.name, self.now.lamp(3)), ("Yard", dataclasses.replace(PORCH, name="Door")))

    def test_delete(self):
        self.networks.add("Shed", KEY2)
        self.networks.delete(self.garden)
        self.assertEqual([n.name for n in Networks(self.path).all()], ["Shed"])

    def test_nothing_changes_while_a_lamp_is_being_paired(self):
        self.networks.remove(self.garden, [4])
        self.networks.begin(Pending(self.garden, NORTH, 1, Lamp(8, "New", device_id=ID3)))
        text = self.path.read_text()
        for change in (lambda: self.networks.remove(self.garden, [1]), lambda: self.networks.put_back(self.garden, [4]), lambda: self.networks.free(self.garden, [4]),
                       lambda: self.networks.delete(self.garden), lambda: self.networks.rename(self.garden, "X")):
            with self.assertRaises(NotSaved):
                change()
        self.assertEqual(self.path.read_text(), text)

    def test_paired_again_it_is_not_removed_any_more(self):
        shed = self.networks.add("Shed", KEY2)
        self.networks.remove(self.garden, [1, 3])
        self.networks.begin(Pending(shed, NORTH, 1, dataclasses.replace(OAK, number=8, groups=())))
        self.networks.end(True)
        self.assertEqual(sorted(self.now.removed), [3])

    def test_a_file_that_makes_no_sense(self):
        self.networks.remove(self.garden, [3])
        whole = json.loads(self.path.read_text())

        def lamp(n):
            return n["removed"]["3"]["lamp"]
        for change in (lambda n: lamp(n).update(number=4), lambda n: n["removed"]["3"].update(at=-1), lambda n: n.update(removed=[1]),
                       lambda n: n["lamps"].append(lamp(n)), lambda n: n["removed"].update({"0": n["removed"]["3"]})):
            data = copy.deepcopy(whole)
            change(data["networks"][0])
            self.path.write_text(json.dumps(data))
            with self.assertLogs("lampui.networks"):
                self.assertTrue(Networks(self.path).damaged)

    def test_a_file_of_version_2(self):
        data = json.loads(self.path.read_text())
        data["version"] = 2
        del data["networks"][0]["removed"]
        self.path.write_text(json.dumps(data))
        self.assertEqual(self.now, self.networks.get(self.garden))


class Reserved(test_networks.Pair):
    """A removed lamp still has its number when lamps are paired."""
    def problem(self, number, device_id=None, bridge=NORTH):
        return self.hub.pairing.number_problem(bridge, self.hub.networks.get(self.garden), number, device_id)

    async def test_the_number_is_not_given_away(self):
        self.bridge(lamps=[Lamp(30, "Old", device_id=ID1, bridge=NORTH), Lamp(31, "Older")])
        self.hub.networks.remove(self.garden, [30, 31])
        for number, device_id in ((30, None), (30, ID2), (31, None), (31, ID2)):
            self.assertRegex(self.problem(number, device_id), "may still be used by")
        self.assertIsNone(self.problem(30, ID1))                             # the same lamp may have it again
        self.assertIn(30, self.hub.pairing.used_at(NORTH))
        other = self.hub.networks.get(self.hub.networks.add("Shed", KEY2))   # the bridge has given it away, whatever the network
        self.assertIsNotNone(self.hub.pairing.number_problem(NORTH, other, 30))
        self.hub.networks.free(self.garden, [30, 31])
        self.assertIsNone(self.problem(30, ID2))
        self.assertIsNone(self.problem(31))

    async def test_a_search_says_that_it_was_removed(self):
        self.bridge(lamps=[Lamp(31, "Old", device_id=ID1)])
        self.hub.networks.remove(self.garden, [31])
        lamp = (await self.search())["lamps"][0]
        self.assertEqual((lamp["known"], lamp["removed"]), ([], [{"id": self.garden, "network": "Garden", "number": 31, "name": "Old"}]))


    async def test_an_import_does_not_take_a_number_from_its_bridge(self):
        """The bridge that has given a number away keeps it, whatever a file says about it."""
        away = [Lamp(39, "New", device_id=ID3, bridge=AWAY)]
        for how, lamps in (("doubt", []), ("lamp", [Lamp(39, "Old", device_id=ID1, bridge=NORTH)]), ("removed", [Lamp(39, "Old", device_id=ID1, bridge=NORTH)])):
            with self.subTest(how):
                self.bridge(lamps=lamps)
                networks = self.hub.networks
                if how == "doubt":
                    networks.begin(Pending(self.garden, NORTH, 5, Lamp(39, "Old", device_id=ID1)))
                    networks.end(None)
                elif how == "removed":
                    networks.remove(self.garden, [39])
                other = networks.get(networks.add("Shed", KEY2))
                networks.merge(self.garden, None, away, take=(39,), bridges=self.hub.bridges())
                self.assertEqual(networks.get(self.garden).lamp(39).name, "New")
                self.assertIsNotNone(self.hub.pairing.number_problem(NORTH, other, 39, ID2))

    async def test_a_doubt_without_a_device_id(self):
        """From a file without the keys: nobody knows which lamp it is, so none gets the number."""
        self.bridge()
        self.hub.networks.merge(self.garden, None, [], unsure={39: Unsure(None)})
        for device_id in (None, ID1):
            self.assertRegex(self.problem(39, device_id), "half-paired lamp")
        self.hub.networks.free_doubt(self.garden, [39])
        self.assertIsNone(self.problem(39, ID1))

    async def test_a_doubt_from_a_file_beside_a_lamp(self):
        """The number stays the saved lamp's, also when that one is off the list: the file knows nothing about it."""
        for removed in (False, True):
            for wall in (ID1, None):
                with self.subTest(removed=removed, wall=wall):
                    self.bridge(lamps=[Lamp(45, "Wall", device_id=wall)])
                    if removed:
                        self.hub.networks.remove(self.garden, [45])
                    before = self.problem(45, ID2, SOUTH)
                    self.assertIn("Wall", before)
                    self.hub.networks.merge(self.garden, None, [], unsure={45: Unsure(ID2)}, bridges=self.hub.bridges())
                    self.assertEqual(self.hub.networks.get(self.garden).unsure, {45: Unsure(ID2)})
                    self.assertEqual(self.problem(45, ID2, SOUTH), before)

    async def test_a_file_does_not_say_whose_doubt_it_is(self):
        self.bridge()
        networks = self.hub.networks
        networks.merge(self.garden, None, [], unsure={39: Unsure(None, NORTH), 40: Unsure(None)})
        networks.merge(self.garden, None, [], unsure={39: Unsure(ID2, SOUTH), 40: Unsure(ID2, SOUTH)}, bridges=self.hub.bridges())
        self.assertEqual(networks.get(self.garden).unsure, {39: Unsure(None, NORTH), 40: Unsure(None, SOUTH)})
        for number in (39, 40):
            self.assertRegex(self.problem(number, ID2), "half-paired lamp")

    async def test_a_doubt_beside_a_lamp_keeps_its_bridge(self):
        for lamp, bridge, left in ((None, NORTH, {}), (AWAY, NORTH, {}), (SOUTH, SOUTH, {39: Unsure(ID1, NORTH)})):      # the last: two bridges may have given it away
            with self.subTest(lamp=lamp):
                self.bridge(lamps=[Lamp(39, "Old", device_id=ID3, bridge=lamp)])
                networks = self.hub.networks
                networks.merge(self.garden, None, [], unsure={39: Unsure(ID1, NORTH)})
                other = networks.get(networks.add("Shed", KEY2))
                networks.merge(self.garden, None, [Lamp(39, "New", device_id=ID1)], take=(39,), bridges=self.hub.bridges())
                self.assertEqual((networks.get(self.garden).lamp(39), networks.get(self.garden).unsure), (Lamp(39, "New", device_id=ID1, bridge=bridge), left))
                self.assertIsNotNone(self.hub.pairing.number_problem(NORTH, other, 39, ID2))

    async def test_a_doubt_with_a_bridge_nobody_knows(self):
        """The lamp in doubt has the number now. An unknown bridge cannot have given it away a second time."""
        for how in ("lamp", "removed"):
            for connected, left in ((True, {}), (False, {39: Unsure(ID1, AWAY)})):
                with self.subTest(how=how, connected=connected):
                    self.bridge(lamps=[Lamp(39, "Old", device_id=ID3, bridge=SOUTH)])
                    networks = self.hub.networks
                    networks.merge(self.garden, None, [], unsure={39: Unsure(ID1, AWAY)})
                    if how == "removed":
                        networks.remove(self.garden, [39])
                    networks.merge(self.garden, None, [Lamp(39, "New", device_id=ID1)], take=(39,), bridges=self.hub.bridges() if connected else ())
                    self.assertEqual(networks.get(self.garden).unsure, left)
                    self.assertEqual(networks.get(self.garden).lamp(39).bridge, SOUTH)
                    self.assertIsNotNone(self.problem(39, ID2))

    async def test_a_doubt_that_stays_is_announced(self):
        """With the lamp that is in doubt, and the effects that the page shows for it."""
        doubt, new = ("doubt", 39, ""), Lamp(39, "New", device_id=ID1)
        for how, lamp, bridge, kind, effects in (
                ("lamp", Lamp(39, "Old", device_id=ID3, bridge=SOUTH), NORTH, "other", (("replaced", 39, "Old"), doubt)),
                ("lamp", Lamp(39, "Old", device_id=ID3, bridge=NORTH), NORTH, "other", (("replaced", 39, "Old"),)),
                ("lamp", Lamp(39, "Old", device_id=ID3, bridge=SOUTH), AWAY, "other", (("replaced", 39, "Old"),)),
                ("removed", Lamp(39, "Old", device_id=ID3, bridge=SOUTH), NORTH, "removed", (("unlisted", 39, "Old"), doubt)),
                ("removed", Lamp(39, "Old", device_id=ID1, bridge=SOUTH), NORTH, "removed", (doubt,)),
                ("lamp", Lamp(39, "Old", device_id=ID1, bridge=SOUTH), NORTH, "changed", (doubt,)),
                ("lamp", Lamp(39, "New", device_id=ID1, bridge=SOUTH), NORTH, "same", ())):
            with self.subTest(how=how, lamp=lamp, bridge=bridge):
                self.bridge(lamps=[lamp])
                networks, bridges = self.hub.networks, self.hub.bridges()
                networks._networks[self.garden] = dataclasses.replace(networks.get(self.garden), unsure={39: Unsure(ID1, bridge)})
                if how == "removed":
                    networks.remove(self.garden, [39])
                found, = differences(networks.get(self.garden), [new], bridges)
                self.assertEqual((found.kind, found.effects), (kind, effects))
                mesh = {"lights": [], "lamps": [new], "key": None, "id": self.garden, "groups": {}, "label": "x"}
                self.assertEqual(importers.targets(networks, mesh, bridges)[0]["stays"][0]["effects"], [list(e) for e in effects])
                networks.merge(self.garden, None, [new], take=(39,), bridges=bridges)
                if kind != "same":
                    self.assertEqual(39 in networks.get(self.garden).unsure, doubt in effects)

    async def test_no_import_frees_a_number(self):
        """Made-up networks and files: whoever may not have a number before the import may not have it after, except the lamp that it saves there. That one may
        have it in the second network too: it is the same lamp."""
        dice, self.freed = random.Random(7), [0, 0]
        numbers, devices, places = (39, 40, 41), (None, ID1, ID2, ID3), (None, NORTH, SOUTH, AWAY)

        def entries(device_ids):                                             # each device ID once, as in a real network
            left = [i for i in device_ids if i]
            dice.shuffle(left)
            return {n: Lamp(n, dice.choice(("Wall", "Fence")), device_id=left.pop() if left and dice.random() < .7 else None, bridge=dice.choice(places))
                    for n in numbers if dice.random() < .5}

        def doubts():
            return {n: Unsure(dice.choice(devices), dice.choice(places)) for n in numbers if dice.random() < .4}
        for turn in range(400):
            self.bridge()
            if turn % 2:                                                     # two bridges with networks of their own, else they are partners
                self.hub.world.network = lambda b: [b]
            networks, bridges = self.hub.networks, self.hub.bridges()
            here, there = entries(devices), entries(devices)
            off = {n: Removed(here.pop(n), 1) for n in list(here) if dice.random() < .4}
            gone = {n: Removed(there.pop(n), 1) for n in list(there) if dice.random() < .3}
            garden = networks.add("Garden 2", None, here.values(), unsure=doubts(), removed=off)
            shed = networks.add("Shed", KEY2, entries(devices).values() if turn % 3 else ())

            def problems():
                return {(i, n, d, b): self.hub.pairing.number_problem(b, networks.get(i), n, d) for i in (garden, shed) for n in numbers for d in devices for b in (NORTH, SOUTH)}
            before, old, file, take = problems(), networks.get(garden), doubts(), tuple(n for n in numbers if dice.random() < .5)
            networks.merge(garden, None, list(there.values()), None, take, removed=gone, unsure=file, bridges=bridges)
            new = networks.get(garden)
            for (i, n, d, b), text in problems().items():
                if before[i, n, d, b] and not text:
                    empty = not (old.lamp(n) or n in old.removed or n in old.unsure)
                    saved = [new.lamp(n), n in new.removed and new.removed[n].lamp] + [new.unsure.get(n)] * empty
                    self.assertTrue(d and d in [x.device_id for x in saved if x], (turn, n, d, b, before[i, n, d, b], old, new))
                    self.freed[i == garden] += 1
        self.assertGreater(min(self.freed), 0)                               # else it looked at nothing


class File(unittest.TestCase):
    def test_which_bridge(self):
        for here, theirs, right in ((NORTH, SOUTH, NORTH), (NORTH, AWAY, NORTH), (NORTH, None, NORTH), (AWAY, SOUTH, SOUTH), (None, SOUTH, SOUTH), (None, AWAY, AWAY), (AWAY, None, AWAY)):
            self.assertEqual(which_bridge(here, theirs, {NORTH, SOUTH}), right)

    def test_everything_that_goes_away_is_named(self):
        fence = Lamp(5, "Fence", device_id=ID3)
        for lamps, gone, kind, effects, after in (
                ([Lamp(7, "Fence", device_id=ID3), Lamp(5, "Wall", device_id=ID1)], [5], "moved", (("unlisted", 5, "Wall"), ("reserved", 7, "Fence")), [7]),
                ([Lamp(7, "Fence", device_id=ID3), Lamp(5, "Wall", device_id=ID1)], [], "other", (("replaced", 5, "Wall"), ("reserved", 7, "Fence")), [7]),
                ([Lamp(7, "Fence", device_id=ID3), Lamp(5, "Wall", device_id=ID1)], [5, 7], "removed", (("unlisted", 5, "Wall"), ("reserved", 7, "Fence")), [7]),
                ([Lamp(7, "Fence", device_id=ID3), Lamp(5, "Fence")], [], "other", (("replaced", 5, "Fence"), ("reserved", 7, "Fence")), [7])):
            with self.subTest(kind=kind, gone=gone):
                networks = Networks()
                garden = networks.add("Garden", KEY, lamps)
                if gone:
                    networks.remove(garden, gone)
                found, = differences(networks.get(garden), [fence])
                self.assertEqual((found.kind, found.effects), (kind, effects))
                before = networks.all()
                networks.merge(garden, KEY, [fence])
                self.assertEqual(networks.all(), before)
                networks.merge(garden, KEY, [fence], take=(5,))
                self.assertEqual((networks.get(garden).lamps, sorted(networks.get(garden).removed)), ((fence,), after))
                with self.assertRaisesRegex(NotSaved, "in the list already"):
                    networks.put_back(garden, [7])

    def test_reserved_there_and_in_use_here_with_another_number(self):
        networks = Networks()
        garden = networks.add("Garden", KEY, [Lamp(5, "Fence", device_id=ID3), Lamp(6, "Wall", device_id=ID1)])
        networks.merge(garden, KEY, [], removed={55: Removed(Lamp(55, "Fence", device_id=ID3), 1), 5: Removed(Lamp(5, "Fence", device_id=ID3), 1)},
                       unsure={56: Unsure(ID1), 6: Unsure(ID1)})
        self.assertEqual((sorted(networks.get(garden).removed), sorted(networks.get(garden).unsure)), ([55], [56]))

    def test_a_file_that_another_program_has_written(self):
        mesh, = importers.read(json.dumps(SAMPLE), PASSWORD)
        self.assertEqual((mesh["label"], mesh["key"], mesh["lamps"]), ("Garden", KEY.hex(), [Lamp(1, "Porch", "rgbw", 43169)]))
        locked = json.loads(write(Networks(), password=PASSWORD))["protected"]
        self.assertEqual({k: v for k, v in locked.items() if k not in ("salt", "nonce", "data")}, {k: v for k, v in SAMPLE["protected"].items() if k not in ("salt", "nonce", "data")})

    def test_no_addresses_in_the_names_without_the_keys(self):
        address = ":".join(["02"] + ["00"] * 5)
        networks = Networks()
        networks.add(f"Net {address}", KEY, [Lamp(1, f"Lamp {address}", bridge=NORTH)], {1: f"Group {address}"})
        text = exporting.write(networks.all(), {NORTH: f"Bridge {address}"}.get, keys=False)
        self.assertNotIn(address, text)
        self.assertEqual(text.count("(address removed)"), 4)
        self.assertEqual(exporting.write(networks.all(), {NORTH: f"Bridge {address}"}.get).count(address), 4)

    def test_no_keys_in_the_names_without_the_keys(self):
        key, pairs = KEY.hex(), [KEY.hex()[i:i + 2] for i in range(0, 8, 2)]
        ways = [key, key.upper(), " ".join(pairs), ":".join(pairs).upper(), "-".join(pairs), f"{key[:4]} {key[4:]}"]
        for way in ways:
            with self.subTest(way):
                networks = Networks()
                networks.add(f"Net {way}", KEY, [Lamp(1, f"Lamp ({way})", bridge=NORTH), Lamp(2, "Off", bridge=NORTH)], {1: f"Group {way}"})
                networks.add(f"Shed, not {way}", KEY2)                       # another network's name can have it too
                networks.rename_lamp(networks.all()[0].id, 2, f"Off {way}")
                networks.remove(networks.all()[0].id, [2])
                text = exporting.write(networks.all(), {NORTH: f"Bridge {way}"}.get, keys=False)
                self.assertNotIn(way, text)
                self.assertEqual(text.count("(key removed)"), 7)             # both lamps name the bridge
                self.assertEqual(json.loads(text)["networks"][0]["lamps"][0]["name"], "Lamp ((key removed))")
                self.assertIn(f"Lamp ({way})", exporting.write(networks.all(), {}.get))
        networks = Networks()
        networks.add("No key 0", None, [Lamp(1, "Path 1")])
        self.assertNotIn("(key removed)", exporting.write(networks.all(), {}.get, keys=False))

    def test_a_key_of_a_network_that_is_not_in_the_file(self):
        text = exporting.write(self.one(f"Not {KEY2.hex()}"), {}.get, keys=False, secret=[KEY2])
        self.assertNotIn(KEY2.hex(), text)
        self.assertIn("Not (key removed)", text)

    def one(self, name):
        networks = Networks()
        networks.add("Garden", KEY, [Lamp(1, name)])
        return networks.all()

    def test_a_key_in_an_address(self):
        """The whole address goes, not only the key in it."""
        for digits in (f"{KEY.hex()}5566", f"02{KEY.hex()}66", f"0200{KEY.hex()}", f"0{KEY.hex()}556"):
            pairs = [digits[i:i + 2] for i in range(0, 12, 2)]
            for way in (digits, ":".join(pairs).upper(), "-".join(pairs), " ".join(pairs)):
                with self.subTest(way):
                    name = json.loads(exporting.write(self.one(f"Lamp {way}!"), {}.get, keys=False))["networks"][0]["lamps"][0]["name"]
                    self.assertEqual(name, "Lamp (address removed)!")
        name = json.loads(exporting.write(self.one(f"{KEY.hex()} and 12 34"), {}.get, keys=False))["networks"][0]["lamps"][0]["name"]
        self.assertEqual(name, "(key removed) and 12 34")

    def test_too_many_lamps(self):
        networks = Networks()
        for i in range(9):
            networks.add(f"Net {i}", None, [Lamp(n, "x") for n in range(1, 256)])
        with self.assertRaises(exporting.TooLarge):                          # what can be written can be read again
            write(networks)
        most, spare = networks.all()[:7], 2000 - 7 * 255                     # one of each kind counts
        off = {n: Removed(Lamp(n, "x"), 1) for n in range(1, 101)}
        for more, fits in ((0, True), (1, False)):
            last = dataclasses.replace(most[0], id="0" * 8, lamps=tuple(Lamp(101 + n, "x") for n in range(spare - 150 + more)), removed=off,
                                       unsure={n: Unsure(None) for n in range(1, 51)})
            if fits:
                full_file = exporting.write([*most, last], {}.get)
                self.assertEqual(len(importers.read(full_file)), 8)
            else:
                with self.assertRaises(exporting.TooLarge):
                    exporting.write([*most, last], {}.get)
        data = json.loads(full_file)
        data["networks"][-1]["lamps"].append({**data["networks"][-1]["lamps"][0], "number": 255})
        with self.assertRaisesRegex(importers.brmesh.ExportError, "too large"):
            importers.read(json.dumps(data))
        data = json.loads(exporting.write(networks.all()[:7], {}.get))
        self.assertEqual(len(importers.read(json.dumps(data))), 7)
        data["networks"] += [{**n, "id": f"{i:08d}"} for i, n in enumerate(data["networks"][:2])]
        with self.assertRaisesRegex(importers.brmesh.ExportError, "too large"):
            importers.read(json.dumps(data))
        data["networks"] = [{**data["networks"][0], "id": f"{i:08d}", "lamps": []} for i in range(1, 34)]
        with self.assertRaisesRegex(importers.brmesh.ExportError, "too large"):
            importers.read(json.dumps(data))
        data["networks"].pop()
        self.assertEqual(len(importers.read(json.dumps(data))), 32)
        with mock.patch.object(exporting, "MAX_ENTRIES", 2), self.assertRaisesRegex(importers.brmesh.ExportError, "too large"):
            importers.read(export())

    def test_export_start_empty_import_equal(self):
        for password in (None, PASSWORD):
            networks, _ = full()
            again = Networks()
            bring(again, write(networks, password=password), password)
            self.assertEqual(again.all(), networks.all())

    def test_the_same_file_twice_changes_nothing(self):
        networks, garden = full()
        text, before, revision = write(networks), networks.all(), networks.revision
        bring(networks, text)
        self.assertEqual((networks.all(), networks.revision), (before, revision))
        fresh = Networks()                                                   # also one whose key is not known, and one without the keys
        for text in (text, write(networks, keys=False)):
            for _ in range(2):
                bring(fresh, text)
                self.assertEqual(fresh.all(), before)

    def test_the_same_key_is_the_same_network(self):
        networks, _ = full()
        here = Networks()
        mine = here.add("Mine", KEY, [Lamp(8, "Fence")])
        bring(here, write(networks))
        self.assertEqual(([l.number for l in here.get(mine).lamps], here.get(mine).name, len(here.all())), ([1, 3, 8], "Mine", 2))
        self.assertEqual((sorted(here.get(mine).removed), sorted(here.get(mine).unsure)), ([4], [9]))

    def test_the_same_id_with_another_key_is_another_network(self):
        networks, garden = full()
        here = Networks()
        here.add("Other", KEY2, wish=garden)
        bring(here, write(networks))
        self.assertEqual(([n.key for n in here.all()], len({n.id for n in here.all()})), ([KEY2, KEY, None], 3))

    def test_what_differs(self):
        networks = Networks()
        garden = networks.add("Garden", KEY, [OAK, PORCH, Lamp(5, "Fence", device_id=ID3), Lamp(6, "Wall"), Lamp(7, "Tree")])
        networks.remove(garden, [7])
        network = networks.get(garden)
        found = differences(network, [OAK, dataclasses.replace(PORCH, name="Door", type=43169), Lamp(6, "Roof"), Lamp(9, "Fence", device_id=ID3), Lamp(7, "Bush"), Lamp(10, "New")])
        self.assertEqual([(d.number, d.kind, d.saved.name, d.fields) for d in found], [
            (1, "same", "Oak 1", ()), (3, "changed", "Porch", ("name", "type")), (6, "other", "Wall", ()), (9, "moved", "Fence", ()), (7, "removed", "Tree", ())])

    def test_nothing_is_replaced_unless_the_user_says_so(self):
        theirs = [dataclasses.replace(PORCH, name="Door"), Lamp(6, "Roof"), Lamp(9, "Fence", device_id=ID3), Lamp(7, "Tree"), Lamp(10, "New")]
        for take, names, removed in (
                ((), {3: "Porch", 5: "Fence", 6: "Wall", 10: "New"}, [7]), ((3,), {3: "Door", 5: "Fence", 6: "Wall", 10: "New"}, [7]),
                ((6,), {3: "Porch", 5: "Fence", 6: "Roof", 10: "New"}, [7]), ((9,), {3: "Porch", 9: "Fence", 6: "Wall", 10: "New"}, [5, 7]),
                ((7,), {3: "Porch", 5: "Fence", 6: "Wall", 7: "Tree", 10: "New"}, [])):
            with self.subTest(take=take):
                networks = Networks()
                garden = networks.add("Garden", KEY, [PORCH, Lamp(5, "Fence", device_id=ID3), Lamp(6, "Wall", bridge=NORTH), Lamp(7, "Tree")])
                networks.remove(garden, [7])
                stayed = networks.merge(garden, KEY, theirs, take=take)
                now = networks.get(garden)
                self.assertEqual(({l.number: l.name for l in now.lamps}, sorted(now.removed)), (names, removed))
                self.assertEqual(set(stayed), {3, 6, 9, 7} - set(take))
                self.assertEqual(now.lamp(6).bridge, NORTH)                  # that bridge has given the number away

    def test_two_lamps_that_changed_places(self):
        networks = Networks()
        garden = networks.add("Garden", KEY, [OAK, PORCH])
        networks.merge(garden, KEY, [dataclasses.replace(OAK, number=3), dataclasses.replace(PORCH, number=1)], take=(1, 3))
        self.assertEqual([(l.number, l.name) for l in networks.get(garden).lamps], [(1, "Porch"), (3, "Oak 1")])

    def test_removed_there_but_not_here(self):
        """What the file calls removed never takes a lamp off the list here."""
        networks, garden = full()
        text = write(networks)
        networks.put_back(garden, [4])
        before = networks.all()
        bring(networks, text)
        self.assertEqual(networks.all(), before)

    def test_without_the_keys(self):
        networks, garden = full()
        text = write(networks, keys=False)
        for secret in (KEY.hex(), ID1, ID2, ID3, NORTH, SOUTH):
            self.assertNotIn(secret, text)
        data = json.loads(text)
        self.assertEqual([(n["key_saved"], "key" in n) for n in data["networks"]], [(True, False), (False, False)])
        self.assertEqual(data["networks"][0]["lamps"][0]["bridge"], {"name": "North bridge"})
        meshes = importers.read(text)
        self.assertEqual([(m["key"], m["key_present"], m["key_left_out"]) for m in meshes], [(None, False, True), (None, False, False)])
        self.assertEqual(sorted(meshes[0]["unsure"]), [3, 9])                # nobody knows for which lamp, but the numbers may be in use

    def test_with_a_password_nothing_can_be_read(self):
        lamp, mesh, group = "Made-up lamp behind the shed", "Made-up network by the pond", "Made-up group at the fence"      # base64 can't hold these, but "Oak" by chance
        networks, garden = full()
        networks.add(mesh, KEY2, [dataclasses.replace(PORCH, name=lamp, groups=(1,))], {1: group})
        secrets = (KEY.hex(), KEY2.hex(), ID1, lamp, mesh, group, PASSWORD, garden)
        plain, text = write(networks), write(networks, password=PASSWORD)
        for secret in secrets:
            self.assertEqual(secret in plain, secret != PASSWORD)                # they are in there without a password
            self.assertNotIn(secret, text)
        self.assertNotEqual(text, write(networks, password=PASSWORD))        # another salt every time
        with self.assertRaises(exporting.NeedsPassword):
            importers.read(text)
        for wrong in ("", "not the password", PASSWORD + " "):
            with self.assertRaisesRegex(importers.brmesh.ExportError, "wrong password"):
                importers.read(text, wrong)
        composed, apart = "gar\u00e7on made up", "garc\u0327on made up"       # the same password from two keyboards
        self.assertEqual(len(importers.read(write(networks, password=composed), apart)), 3)

    def test_a_changed_protected_file(self):
        networks, _ = full()
        whole = json.loads(write(networks, password=PASSWORD))
        with mock.patch.object(exporting, "_cipher", wraps=exporting._cipher) as cipher:
            for name, values in {"n": (2**30, 2, True, "x"), "r": (9, 10**9), "p": (1, 10**6), "kdf": ("none", None), "cipher": ("none",), "salt": ("", 5, "!", "AAAA"),
                                 "nonce": ("AAAA", None), "data": ("", "AAAA", 5, [])}.items():
                for value in values:
                    data = copy.deepcopy(whole)
                    data["protected"][name] = value
                    with self.assertRaises(importers.brmesh.ExportError, msg=(name, value)):
                        importers.read(json.dumps(data), PASSWORD)
            self.assertEqual(cipher.call_count, 0)                           # numbers from outside never reach the slow part
        for box in (None, [], "x"):
            with self.assertRaises(importers.brmesh.ExportError):
                importers.read(json.dumps({**whole, "protected": box}), PASSWORD)
        locked = exporting.locked(json.dumps(whole), PASSWORD)              # one inside the other
        with self.assertRaisesRegex(importers.brmesh.ExportError, "damaged"):
            importers.read(json.dumps(locked), PASSWORD)

    def test_hostile_files(self):
        networks, _ = full()
        whole = json.loads(write(networks))

        def but(change):
            data = copy.deepcopy(whole)
            change(data, data["networks"][0])
            return json.dumps(data)

        def lamp(**what):
            return lambda _, n: n["lamps"][0].update(what)
        for text in (but(lambda d, n: d.update(version=0)), but(lambda d, n: d.update(version=True)), but(lambda d, n: d.update(version="1")), but(lambda d, n: d.pop("version")),
                     but(lambda d, n: d.update(networks=[])), but(lambda d, n: d.update(networks={})), but(lambda d, n: d.update(networks=[5])),
                     but(lambda d, n: d["networks"].append({**n, "id": "00000001"})), but(lambda d, n: d["networks"].append({**n, "key": None})),
                     but(lambda d, n: n.update(key="1234abcd00")), but(lambda d, n: n.update(key=5)), but(lambda d, n: n.update(id="../x")), but(lambda d, n: n.update(name=None)),
                     but(lambda d, n: n.update(lamps=None)), but(lambda d, n: n["lamps"].append(n["lamps"][0])), but(lambda d, n: n.update(lamps=[None])),
                     but(lamp(number=0)), but(lamp(number=256)), but(lamp(number=True)), but(lamp(number=1.0)), but(lamp(number=10**400 // 10**396 * 10**9)), but(lamp(name=5)),
                     but(lamp(type=-1)), but(lamp(type=65536)), but(lamp(light_type="x")), but(lamp(light_type=[])), but(lamp(device_id="x")), but(lamp(device_id="0" * 12)),
                     but(lamp(groups=[0])), but(lamp(groups=[1] * 256)), but(lamp(groups={})), but(lamp(bridge="x")), but(lamp(bridge={"id": ""})), but(lamp(bridge={"id": "x" * 256})),
                     but(lambda d, n: n.update(groups=[{"number": 1}])), but(lambda d, n: n.update(groups=[{"number": 1, "name": "x"}] * 256)),
                     but(lambda d, n: n["reserved"][0].update(number=1)), but(lambda d, n: n["reserved"][0].update(removed_at=10**15)), but(lambda d, n: n["reserved"].append(n["reserved"][0])),
                     but(lambda d, n: n["reserved"][0].update(reason="x")), but(lambda d, n: n["reserved"][0].update(reason=[])), but(lambda d, n: n.update(reserved=[{}] * 511))):
            with self.assertRaises(importers.brmesh.ExportError, msg=text[:200]) as err:
                importers.read(text)
            self.assertRegex(str(err.exception), "damaged")
            self.assertNotIn(KEY.hex(), str(err.exception))
        with self.assertRaisesRegex(importers.brmesh.ExportError, "newer app version"):
            importers.read(but(lambda d, n: d.update(version=2)))
        nested = '{"format": "linkable-hub-networks", "version": 1, "networks": ' + "[" * 200000 + "]" * 200000 + "}"
        with self.assertRaises(importers.brmesh.ExportError):
            importers.read(nested)
        self.assertEqual(len(importers.read(but(lambda d, n: (d.update(later=1), n.update(later={}), lamp(later=[])(d, n))))), 2)      # something added later is fine

    def test_names_from_outside_are_cleaned(self):
        networks, _ = full()
        data = json.loads(write(networks))
        data["networks"][0]["lamps"][0]["name"] = "a\u2028b\nc${x}" + "y" * 100
        data["networks"][0]["name"] = "\u202e"
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "n.json"
            bring(Networks(path), json.dumps(data))
            lamp = Networks(path).all()[0].lamp(1)                           # it could be saved and read again
        self.assertEqual((lamp.name[:10], len(lamp.name)), ("a b c$ {x}", 64))

    def test_a_name_that_ends_at_the_limit_stays_the_same(self):
        networks = Networks()
        networks.add("x", KEY, [Lamp(1, "a" * 63 + " ")])
        text, before = write(networks), networks.all()
        bring(networks, text)
        self.assertEqual(networks.all(), before)

    def test_too_large(self):
        networks, _ = full()
        for password in (None, PASSWORD):
            with mock.patch.object(exporting, "MAX_TEXT", len(write(networks)) - 1), self.assertRaises(exporting.TooLarge):
                write(networks, password=password)

    def test_other_files_still_reach_their_reader(self):
        self.assertEqual(importers.read(export())[0]["key"], KEY.hex())
        with self.assertRaisesRegex(importers.brmesh.ExportError, "BRMesh"):
            importers.read("{}")


class Requests(test_addon.Web):
    """Only the tests below, not those of the parent."""
    async def begin(self):
        self.hub = Bridge()
        self.addAsyncCleanup(self.hub.stop)
        self.garden = self.hub.networks.add("Garden", KEY, [OAK, PORCH, GATE], {2: "Path"})
        return await self.client(self.hub)

    async def test_the_download(self):
        client = await self.begin()
        good = {"networks": [self.garden], "keys": True, "password": None}
        with self.assertLogs("lampui", "INFO") as logs:
            answer = await self.post(client, "networks/export", good)
            locked = await self.post(client, "networks/export", {**good, "password": PASSWORD})
        for a in (answer, locked):
            self.assertEqual((a.status, a.headers["Cache-Control"], a.headers["X-Content-Type-Options"]), (200, "no-store", "nosniff"))
            self.assertRegex(a.headers["Content-Disposition"], r'^attachment; filename="linkable-hub-networks-\d{4}-\d\d-\d\d\.json"$')
        self.assertIn(KEY.hex(), await answer.text())
        self.assertNotIn(KEY.hex(), await locked.text())
        for secret in (KEY.hex(), ID1, PASSWORD, "Garden"):
            self.assertNotIn(secret, "".join(logs.output))
        self.assertEqual((await client.get("/api/state", headers=self.HEAD)).headers["Cache-Control"], "no-cache")
        self.assertEqual((await client.get("/api/networks/export", headers=self.HEAD)).status, 405)
        answer = await client.post("/api/networks/export", json=good)        # without the page's own header
        self.assertEqual(answer.status, 403)
        self.assertNotIn(KEY.hex(), await answer.text())
        for wrong in ({"networks": []}, {"networks": None}, {"networks": ["x"]}, {"networks": [self.garden] * 2}, {"networks": [[]]}, {"keys": 1}, {"password": ""}, {"password": "short"},
                      {"password": "x" * 201}, {"password": 5}, {"more": 1}):
            self.assertEqual((await self.post(client, "networks/export", {**good, **wrong})).status, 400, wrong)

    async def test_show_and_type_a_key(self):
        """Only the answer to the one question has the key: not the state of the page, not the log, not an address."""
        client, networks = await self.begin(), self.hub.networks
        shed = networks.add("Shed", None, [Lamp(1, "Shed 1")])
        with self.assertLogs("lampui", "DEBUG") as logs:
            answer = await self.post(client, "networks/key", {"network": self.garden})
            self.assertEqual((answer.status, answer.headers["Cache-Control"], await answer.json()), (200, "no-store", {"key": KEY.hex(), "newKey": None}))
            self.assertEqual((await client.get(f"/api/networks/key?network={self.garden}", headers=self.HEAD)).status, 405)
            self.assertEqual((await client.post("/api/networks/key", json={"network": self.garden})).status, 403)           # without the page's own header
            for wrong in ({"network": shed}, {"network": "x"}, {"network": None}, {"network": []}, {}, {"network": self.garden, "more": 1}):
                self.assertEqual((await self.post(client, "networks/key", wrong)).status, 400, wrong)
            good = {"network": shed, "key": KEY2.hex().upper()}
            for wrong in ({"key": "00000000"}, {"key": KEY.hex()}, {"key": KEY2.hex()[1:]}, {"key": KEY2.hex() + "0"}, {"key": KEY2.hex() + "\n"}, {"key": "0badf00g"}, {"key": "٠badf00d"},
                          {"key": 5}, {"key": None}, {"network": "x"}, {"network": []}, {"network": self.garden}, {"more": 1}):
                answer = await self.post(client, "networks/key-save", {**good, **wrong})
                self.assertEqual(answer.status, 400, wrong)
                self.assertNotIn(KEY2.hex(), (await answer.text()).lower())
            self.assertEqual((networks.get(shed).key, networks.get(self.garden).key), (None, KEY))
            self.assertEqual((await self.post(client, "networks/key-save", good)).status, 200)
            self.assertEqual((networks.get(shed).key, self.hub.store["typed"]), (KEY2, {shed: 1}))
            self.hub.store["typed"].clear()                                                                     # a bridge has confirmed it
            self.assertEqual(((await self.post(client, "networks/key-save", good)).status, self.hub.store["typed"]), (200, {}))
            self.assertEqual((await self.post(client, "networks/key-save", {**good, "key": "11223344"})).status, 400)        # never typed over
            networks.new_key(self.garden)
            new = networks.get(self.garden).change.key.hex()
            self.assertEqual(await (await self.post(client, "networks/key", {"network": self.garden})).json(), {"key": KEY.hex(), "newKey": new})
            state = await (await client.get("/api/state", headers=self.HEAD)).text()
        for key in (KEY.hex(), KEY2.hex(), new):
            self.assertNotIn(key, state)
            self.assertNotIn(key, "".join(logs.output).lower())

    async def test_the_line_for_secrets(self):
        client, networks = await self.begin(), self.hub.networks
        async def block(number=None, network=self.garden):
            answer = await self.post(client, "networks/block", {"network": network, "number": number})
            self.assertEqual(answer.headers["Cache-Control"], "no-store")
            data = await answer.json()
            self.assertNotIn(KEY.hex(), data["text"])
            return data["key"], data["several"]
        line = f'fastcon_mesh_key: "{KEY.hex()}"\n'
        self.assertEqual([await block(), await block(3)], [(line, False)] * 2)
        shed = networks.add("Shed", None, [Lamp(1, "Shed 1")])
        self.assertEqual([await block(), await block(network=shed)], [(line, True), (None, True)])                 # a network without a saved key has one all the same
        networks.keep_key(KEY2, network_id=shed)
        self.assertEqual(await block(), (line, True))
        networks.delete(shed)
        for keys, flash, several in (([1], {}, False), ([1, 2], {}, True), ([2], {NORTH: 2}, False), ([1, 2], {NORTH: 2}, True), ([1, 2], {NORTH: None}, False)):      # what the bridge says of its keys
            networks._networks[self.garden] = dataclasses.replace(networks.get(self.garden), flash=flash)
            with mock.patch.object(self.hub.world, "key_ring", lambda b, keys=keys: {"keys": keys, "active": keys[0]} if b == NORTH else None):
                answer = await (await self.post(client, "networks/block", {"network": self.garden, "number": None})).json()
            self.assertEqual((answer["several"], answer["replace"]), (several, bool(flash)))
        networks._networks[self.garden] = dataclasses.replace(networks.get(self.garden), flash={})
        networks.add("Shed", KEY2, [Lamp(1, "Shed 1")])
        networks.remove(self.garden, [3])
        self.assertEqual(await block(3), (None, True))                                 # what to delete from a configuration needs no key
        networks.new_key(self.garden)
        self.assertEqual(await block(), (None, True))                                  # the bridges get the new one at the end

    async def test_without_the_keys_no_key_of_any_network(self):
        client = await self.begin()
        self.hub.networks.add("Shed", KEY2)
        self.hub.networks.rename_lamp(self.garden, 3, f"Porch, not {KEY2.hex()}")
        answer = await self.post(client, "networks/export", {"networks": [self.garden], "keys": False, "password": None})
        self.assertIn("Porch, not (key removed)", await answer.text())

    async def test_import_beside_a_doubt(self):
        """The bridges that Home Assistant knows count when the page asks and when it saves."""
        client, networks = await self.begin(), self.hub.networks
        file = Networks()
        file.add("Garden", KEY, [Lamp(39, "New", device_id=ID2)])
        for bridge, effects in ((AWAY, [["replaced", 39, "Old"]]), (NORTH, [["replaced", 39, "Old"], ["doubt", 39, ""]])):
            with self.subTest(bridge=bridge):
                networks._networks[self.garden] = dataclasses.replace(networks.get(self.garden), lamps=(Lamp(39, "Old", bridge=SOUTH),), unsure={39: Unsure(ID2, bridge)})
                read = await (await self.post(client, "import/read", {"text": write(file), "password": None})).json()
                self.assertEqual(read["networks"][0]["targets"][0]["stays"][0]["effects"], effects)
                answer = await self.post(client, "import/save", {"ticket": read["ticket"], "network": 0, "target": self.garden, "name": "", "lights": [], "take": [39]})
                self.assertEqual(answer.status, 200)
                self.assertEqual((networks.get(self.garden).lamp(39).name, 39 in networks.get(self.garden).unsure), ("New", bridge == NORTH))

    async def test_changes(self):
        client, networks = await self.begin(), self.hub.networks
        n = {"network": self.garden}
        answer = await (await self.post(client, "networks/remove", {**n, "numbers": [3, 4]})).json()
        self.assertEqual((answer["done"], "light_id: 3" in answer["text"], "light_id: 1" in answer["text"]), (2, True, False))
        view = (await (await client.get("/api/state", headers=self.HEAD)).json())["view"]["networks"][0]
        self.assertEqual(([l["number"] for l in view["lamps"]], [(l["number"], l["name"]) for l in view["removed"]]), ([1], [(3, "Porch"), (4, "Gate")]))
        block = await (await self.post(client, "networks/block", {**n, "number": 3})).json()
        self.assertIn("light_id: 3", block["text"])
        self.assertNotIn("light_id: 3", (await (await self.post(client, "networks/block", {**n, "number": None})).json())["text"])
        self.assertEqual((await self.post(client, "networks/put-back", {**n, "numbers": [4]})).status, 200)
        with mock.patch.object(self.hub.removal, "freed") as freed:
            self.assertEqual((await self.post(client, "networks/free", {**n, "numbers": [3], "doubt": False})).status, 200)
        self.assertEqual([c.args[0] for c in freed.call_args_list], [3])
        self.assertEqual((await self.post(client, "networks/rename", {**n, "number": 4, "name": " Door "})).status, 200)
        self.assertEqual((await self.post(client, "networks/rename", {**n, "number": None, "name": "Yard"})).status, 200)
        now = networks.get(self.garden)
        self.assertEqual((now.name, [l.name for l in now.lamps], now.removed), ("Yard", ["Oak 1", "Door"], {}))
        for path, data in (("remove", {"numbers": []}), ("remove", {"numbers": [1, 1]}), ("remove", {"numbers": [1, "1"]}), ("remove", {"numbers": 1}), ("remove", {"numbers": [True]}),
                           ("remove", {"numbers": [77]}), ("free", {"numbers": [1], "doubt": False}), ("free", {"numbers": [1], "doubt": True}), ("free", {"numbers": [1], "doubt": 0}), ("put-back", {"numbers": [1]}), ("rename", {"number": 1, "name": " "}),
                           ("rename", {"number": 77, "name": "x"}), ("delete", {"mark": "x"}), ("delete", {"mark": None}), ("delete", {"mark": view["mark"]})):
            self.assertEqual((await self.post(client, f"networks/{path}", {**n, **data})).status, 400, (path, data))
        for path, data in (("remove", {"numbers": [1]}), ("delete", {"mark": view["mark"]}), ("rename", {"number": None, "name": "x"})):
            for network in ("x", None, []):
                self.assertEqual((await self.post(client, f"networks/{path}", {"network": network, **data})).status, 400)
        self.assertEqual(networks.get(self.garden), now)
        self.assertEqual((await self.post(client, "networks/delete", {**n, "mark": self.hub.network_mark(self.garden)})).status, 200)
        self.assertEqual((networks.all(), self.hub.sent), ([], []))          # and nothing was sent to anyone

    async def test_not_while_it_is_searched(self):
        client = await self.begin()
        self.hub.pairing.search(NORTH, self.garden, 30)
        for path, data in (("remove", {"numbers": [1]}), ("delete", {"mark": self.hub.network_mark(self.garden)})):
            self.assertEqual((await self.post(client, f"networks/{path}", {"network": self.garden, **data})).status, 400)
        self.assertEqual(len(self.hub.networks.get(self.garden).lamps), 3)

    async def test_import_again(self):
        client, networks = await self.begin(), self.hub.networks
        text = write(networks, password=PASSWORD)
        read = {"text": text, "password": None}
        self.assertEqual(await (await self.post(client, "import/read", read)).json(), {"needsPassword": True})
        answer = await self.post(client, "import/read", {**read, "password": "not the password"})
        self.assertEqual((answer.status, "Wrong password" in (await answer.json())["error"]), (400, True))
        self.assertEqual((await self.post(client, "import/read", {**read, "password": 5})).status, 400)
        networks.rename_lamp(self.garden, 3, "Door")
        answer = await self.post(client, "import/read", {**read, "password": PASSWORD})
        told = await answer.text()
        for secret in (KEY.hex(), ID1, ID2, PASSWORD):
            self.assertNotIn(secret, told)
        data = json.loads(told)
        save = {"ticket": data["ticket"], "network": 0, "target": self.garden, "name": "", "lights": [], "take": [3]}
        self.assertEqual([(s["number"], s["kind"]) for s in data["networks"][0]["targets"][0]["stays"]], [(1, "same"), (3, "changed"), (4, "same")])
        networks.rename_lamp(self.garden, 3, "Gate post")                    # not what the user decided about
        self.assertEqual((await self.post(client, "import/save", save)).status, 400)
        networks.rename_lamp(self.garden, 3, "Door")
        self.assertEqual((await self.post(client, "import/save", {**save, "take": [77]})).status, 400)
        self.assertEqual((await self.post(client, "import/save", save)).status, 200)
        self.assertEqual(networks.get(self.garden).lamp(3), PORCH)


    async def test_no_export_while_a_lamp_is_being_paired(self):
        client = await self.begin()
        shed = self.hub.networks.add("Shed", KEY2)
        self.hub.networks.begin(Pending(self.garden, NORTH, 1, Lamp(8, "New", device_id=ID3)))
        self.assertEqual([(await self.post(client, "networks/export", {"networks": [n], "keys": True, "password": None})).status for n in (self.garden, shed)], [400, 200])

    async def test_delete_only_what_was_shown(self):
        client = await self.begin()
        mark = self.hub.network_mark(self.garden)
        self.hub.networks.remove(self.garden, [1])
        self.hub.networks.merge(self.garden, None, [Lamp(9, "New")])         # as many lamps as before, but others
        self.assertEqual((await self.post(client, "networks/delete", {"network": self.garden, "mark": mark})).status, 400)
        self.assertEqual(len(self.hub.networks.all()), 1)

    async def test_a_doubt_is_freed(self):
        client = await self.begin()
        self.hub.networks.merge(self.garden, None, [], unsure={9: Unsure(ID3)})
        self.assertEqual((await self.post(client, "networks/free", {"network": self.garden, "numbers": [9], "doubt": True})).status, 200)
        self.assertEqual(self.hub.networks.get(self.garden).unsure, {})

    async def import_(self, client, text, take, lights=()):
        data = await (await self.post(client, "import/read", {"text": text, "password": None})).json()
        answer = await self.post(client, "import/save", {"ticket": data["ticket"], "network": 0, "target": self.garden, "name": "", "lights": list(lights), "take": take})
        self.assertEqual(answer.status, 200)
        return data["networks"][0], await answer.json()

    async def test_what_the_answer_counts(self):
        client = await self.begin()
        theirs = Networks()
        theirs.add("Garden", KEY, [OAK, dataclasses.replace(PORCH, name="Door"), Lamp(9, "New")])
        _, answer = await self.import_(client, write(theirs), [3])
        self.assertEqual((answer["lamps"], answer["changed"], answer["stayed"]), (1, 1, [1]))

    async def test_no_number_for_a_lamp_that_was_left_out(self):
        client = await self.begin()
        self.hub.networks.merge(self.garden, None, [Lamp(100, "Hedge", device_id=ID3)])
        light = next(i for i in self.hub.world.lamps if i not in self.hub.store["numbers"] and self.hub.store["kinds"].get(i) != "group"
                     and sum(self.hub.world.lamp_name(j) == self.hub.world.lamp_name(i) for j in self.hub.world.lamps) == 1)
        theirs = Networks()
        theirs.add("Garden", KEY, [Lamp(101, self.hub.world.lamp_name(light), device_id=ID3)])
        shown, answer = await self.import_(client, write(theirs), [], [light])
        self.assertEqual(([(m["light"], m["by"]) for m in shown["matches"]], answer["numbers"], self.hub.store["numbers"].get(light)), ([(light, "name")], 0, None))
        _, answer = await self.import_(client, write(theirs), [101], [light])
        self.assertEqual((answer["numbers"], self.hub.store["numbers"].get(light)), (1, 101))

    async def test_a_large_file_does_not_stop_the_add_on(self):
        client = await self.begin()
        self.hub.networks = Networks()
        for i in range(31):
            self.hub.networks.add(f"Net {i}", None, [Lamp(n, "x", device_id=f"02{i:04d}{n:06d}") for n in range(1, 256)])
        theirs = Networks()
        for i in range(32):
            theirs.add(f"Net {i}", None, [Lamp(n, "y", device_id=f"04{i:04d}{n:06d}") for n in range(1, 63)])
        longest, last, over = 0, time.monotonic(), False

        async def watch():
            nonlocal longest, last
            while not over:
                await asyncio.sleep(0.01)
                longest, last = max(longest, time.monotonic() - last), time.monotonic()
        watching = asyncio.create_task(watch())
        self.assertEqual((await self.post(client, "import/read", {"text": write(theirs), "password": None})).status, 200)
        over = True
        await watching
        print("longest wait", round(longest, 2))
        self.assertLess(longest, 2)


def only_own(cls, parent):
    for name in dir(parent):
        if name.startswith("test_") and name not in vars(cls):
            setattr(cls, name, None)


only_own(Requests, test_addon.Web)
only_own(Reserved, test_networks.Pair)

if __name__ == "__main__":
    unittest.main()
