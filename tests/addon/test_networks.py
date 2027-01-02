# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of the networks store, the import and the pairing. Keys, device IDs and lamps are made up."""
import asyncio
import copy
import dataclasses
import json
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "addon"))

from aiohttp.test_utils import TestClient, TestServer, unused_port  # noqa: E402

import test_addon                                                   # noqa: E402  (its fixture, and quiet logs)
from lampui import hub as hubs, importers, networks as store_file, pairing, server, world        # noqa: E402
from lampui.calls import NOBODY, PAIR, Allowed, Call, NotReady, Refused, check            # noqa: E402
from lampui.networks import Lamp, Networks, NotSaved, Pending, Unsure       # noqa: E402
from lampui.store import Store                                      # noqa: E402

NORTH, SOUTH = test_addon.NORTH, test_addon.SOUTH
KEY, KEY2 = bytes.fromhex("1234abcd"), bytes.fromhex("0badf00d")
ID1, ID2, ID3 = (l["device_id"] for l in test_addon.FIXTURE["offering"])
OAK, PORCH = Lamp(1, "Oak 1", "rgbw", 43169, ID1, (2,)), Lamp(3, "Porch", "rgbcw", 43050, ID2)


def export(key="1234abcd", devices=None, groups=None):
    return json.dumps({"Ctrlkey": key, "Group": groups or [{"groupId": 0, "groupName": "All"}, {"groupId": 2, "groupName": "Path"}], "BleDv": devices or [
        {"addr": 1, "name": "Oak 1", "type": 43169, "did": ID1, "groupId": 2}, {"addr": 3, "name": "Porch", "type": 43050, "did": ID2, "groupId": 0},
        {"addr": 4, "name": "Gate", "type": 49999, "groupId": 2}, {"addr": 9, "name": "Pump", "type": 44181}]})


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "networks.json"

    def test_a_trial_writes_nothing(self):
        real = Networks(self.path)
        garden = real.add("Garden", KEY, [OAK])
        before, text, saved = real.all(), self.path.read_bytes(), self.path.stat()
        trial = real.trial()
        trial.merge(garden, KEY, [PORCH])
        trial.add("Shed", None, [Lamp(1, "Shed 1")])
        self.assertIsNone(trial.path)
        self.assertEqual((len(trial.all()), len(trial.get(garden).lamps)), (2, 2))
        self.assertEqual((real.all(), self.path.read_bytes(), self.path.stat().st_mtime_ns, self.path.stat().st_ino), (before, text, saved.st_mtime_ns, saved.st_ino))
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["networks.json"])

    def test_a_key_without_lamps(self):
        """For who has only the key: typed by the user, or told by a bridge. The lamps come later."""
        networks = Networks(self.path)
        garden = networks.keep_key(KEY, "Garden")
        self.assertEqual((networks.get(garden).key, networks.get(garden).lamps), (KEY, ()))
        self.assertEqual((networks.keep_key(KEY, "Again"), networks.keep_key(KEY, network_id=garden), len(networks.all())), (garden, garden, 1))
        shed = networks.add("Shed", None, [OAK])
        for wrong in (bytes(4), b"", b"123", b"12345", KEY.hex(), None):
            with self.assertRaisesRegex(NotSaved, "8 hex digits"):
                networks.keep_key(wrong, network_id=shed)
        with self.assertRaisesRegex(NotSaved, "Already saved as Garden"):
            networks.keep_key(KEY, network_id=shed)
        with self.assertRaisesRegex(NotSaved, "has a key already"):
            networks.keep_key(KEY2, network_id=garden)                                    # its lamps would keep the old one
        with self.assertRaises(NotSaved):
            networks.keep_key(KEY2, network_id="x")
        self.assertEqual(networks.keep_key(KEY2, network_id=shed), shed)
        networks.merge(garden, KEY, [PORCH])
        again = Networks(self.path)
        self.assertEqual([(n.name, n.key, [l.number for l in n.lamps]) for n in again.all()], [("Garden", KEY, [3]), ("Shed", KEY2, [1])])

    def test_a_new_key_is_known_too(self):
        networks = Networks(self.path)
        garden = networks.add("Garden", KEY, [OAK])
        networks.new_key(garden)
        self.assertEqual(networks.keep_key(networks.get(garden).change.key, "Found"), garden)

    def test_round_trip(self):
        one = Networks(self.path)
        garden = one.add("Garden", KEY, [PORCH, OAK], {2: "Path"})
        one.add("Shed", None, [Lamp(1, "Shed 1")])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["networks.json"])
        two = Networks(self.path)
        self.assertEqual(two.all(), one.all())
        self.assertEqual((two.get(garden).key, two.get(garden).lamps, two.get(garden).groups), (KEY, (OAK, PORCH), {2: "Path"}))
        self.assertEqual([n.lamp(1).name for n in two.all()], ["Oak 1", "Shed 1"])       # the same number in two networks
        self.assertEqual(json.loads(self.path.read_text())["version"], 4)

    def test_an_open_file_is_closed_to_others(self):
        Networks(self.path).add("Garden", KEY)
        self.path.chmod(0o644)
        Networks(self.path)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_a_failed_save_changes_nothing(self):
        networks = Networks(self.path)
        garden = networks.add("Garden", KEY, [OAK])
        before, text, revision = networks.all(), self.path.read_text(), networks.revision
        for broken in ("os.replace", "os.fsync"):
            with mock.patch(broken, side_effect=OSError("no space " + KEY.hex())):
                for change in (lambda: networks.add("B", KEY2), lambda: networks.merge(garden, KEY, [PORCH]),
                               lambda: networks.begin(Pending(garden, NORTH, 1, PORCH))):
                    with self.assertRaises(NotSaved) as err:
                        change()
                    self.assertNotIn(KEY.hex(), str(err.exception))
        self.assertEqual((networks.all(), self.path.read_text(), networks.revision, networks.pending), (before, text, revision, None))

    def test_a_damaged_file_is_kept(self):
        good = Networks(self.path)
        good.add("Garden", KEY, [OAK])
        whole = json.loads(self.path.read_text())
        self.path.unlink()

        def but(change):
            data = copy.deepcopy(whole)
            change(data["networks"][0])
            return json.dumps(data)
        for text in ("", "{", "[]", "null", "[" * 100000, '{"version": 0}', '{"version": true}', '{"version": 1}',
                     but(lambda n: n.update(key="1234abcd00")), but(lambda n: n.update(extra=1)), but(lambda n: n["lamps"][0].update(number=0)),
                     but(lambda n: n["lamps"][0].update(number=True)), but(lambda n: n["lamps"].append(n["lamps"][0])),
                     but(lambda n: n["lamps"][0].update(device_id="0" * 12)), but(lambda n: n.update(name="a\nb"))):
            with self.subTest(text=text[:60]):
                self.path.write_text(text)
                with self.assertLogs("lampui.networks") as logs:
                    networks = Networks(self.path)
                self.assertNotIn(KEY.hex(), "".join(logs.output))
                for _ in range(2):                                   # it stays like that, also after a restart
                    self.assertEqual((networks.all(), networks.damaged, self.path.read_text()), ([], True, text))
                    with self.assertRaisesRegex(NotSaved, "damaged"):
                        networks.add("New", KEY)
                    networks = Networks(self.path)
                with mock.patch("os.replace", side_effect=OSError), self.assertRaises(NotSaved):
                    networks.start_over()
                self.assertTrue(networks.locked)
                networks.start_over()
                self.assertEqual((networks.locked, self.path.exists()), (None, False))
                aside = list(self.path.parent.glob("*.unreadable-*"))
                self.assertEqual([p.read_text() for p in aside], [text])
                aside[0].unlink()
        networks.add("New", KEY)
        with self.assertRaises(NotSaved):                            # nothing is damaged now
            networks.start_over()
        self.assertEqual(len(Networks(self.path).all()), 1)

    def test_a_newer_file_stays_as_it_is(self):
        self.path.write_text('{"version": 5, "new": 1}')
        networks = Networks(self.path)
        with self.assertRaises(NotSaved):
            networks.add("Garden", KEY)
        with self.assertRaises(NotSaved):
            networks.start_over()
        self.assertEqual(self.path.read_text(), '{"version": 5, "new": 1}')

    def test_a_file_that_cannot_be_read_now_is_not_replaced(self):
        Networks(self.path).add("Garden", KEY)
        text = self.path.read_text()
        with mock.patch("pathlib.Path.read_text", side_effect=PermissionError):
            networks = Networks(self.path)
        with self.assertRaises(NotSaved):
            networks.add("Other", KEY2)
        self.assertEqual(self.path.read_text(), text)

    def test_a_read_only_disk(self):
        Networks(self.path).add("Garden", KEY)
        with mock.patch("os.chmod", side_effect=OSError(30, "read-only")), self.assertLogs("lampui.networks") as logs:
            networks = Networks(self.path)
        self.assertEqual(([n.name for n in networks.all()], networks.locked), (["Garden"], None))
        self.assertNotIn("cannot be read", "".join(logs.output))

    def test_the_key_and_the_ids_are_not_in_words(self):
        networks = Networks()
        garden = networks.add("Garden", KEY, [OAK])
        networks.begin(Pending(garden, NORTH, 1, PORCH))
        for text in (repr(networks.all()), repr(networks.pending), str(networks.get(garden))):
            for secret in (KEY.hex(), repr(KEY), ID1, ID2):
                self.assertNotIn(secret, text)

    def test_merge_adds_and_never_replaces(self):
        networks = Networks(self.path)
        garden = networks.add("Garden", None, [Lamp(1, "Oak 1"), Lamp(3, "Old lamp", "rgbw", 43169, ID3)], {2: "Mine"})
        stayed = networks.merge(garden, KEY, [OAK, PORCH, Lamp(4, "Gate")], {2: "Path", 5: "Yard"})
        now = networks.get(garden)
        self.assertEqual((stayed, now.key, now.groups), ([1, 3], KEY, {2: "Mine", 5: "Yard"}))
        self.assertEqual(now.lamp(1), OAK)                                     # the same lamp: what was missing is filled in
        self.assertEqual((now.lamp(3).name, now.lamp(3).device_id), ("Old lamp", ID3))
        self.assertEqual([l.number for l in now.lamps], [1, 3, 4])
        with self.assertRaises(NotSaved):
            networks.merge(garden, KEY2, [])
        with self.assertRaises(NotSaved):
            networks.add("Again", KEY)
        self.assertEqual(Networks(self.path).all(), networks.all())

    def test_no_merge_into_a_network_that_pairs(self):
        networks = Networks()
        garden = networks.add("Garden", KEY)
        networks.begin(Pending(garden, NORTH, 1, OAK))
        with self.assertRaises(NotSaved):
            networks.merge(garden, KEY, [Lamp(1, "Another")])

    def test_pairing_in_three_endings(self):
        for paired in (True, False, None):
            networks = Networks(self.path)
            garden, shed = networks.add("Garden", KEY, [OAK]), networks.add("Shed", KEY2, [PORCH])
            networks.begin(Pending(garden, NORTH, 5, Lamp(7, "Porch", "rgbcw", 43050, ID2)))
            self.assertEqual(Networks(self.path).pending.lamp.number, 7)       # there after a restart
            with self.assertRaises(NotSaved):
                networks.begin(Pending(garden, NORTH, 5, OAK))
            networks.end(paired)
            after = Networks(self.path)
            self.assertIsNone(after.pending)
            self.assertEqual([l.number for l in after.get(garden).lamps], [1, 7] if paired else [1])
            self.assertEqual([l.number for l in after.get(shed).lamps], [] if paired else [3])   # a lamp has one place
            self.assertEqual(after.get(garden).unsure, {7: Unsure(ID2, NORTH)} if paired is None else {})
            self.path.unlink()

    def test_a_file_of_version_1(self):
        lamp = {"number": 1, "name": "Oak 1", "light_type": "rgbw", "type": 43169, "device_id": ID1, "groups": [2]}
        self.path.write_text(json.dumps({"version": 1, "networks": [
            {"id": "00000001", "name": "Garden", "key": KEY.hex(), "lamps": [lamp], "groups": {"2": "Path"}, "unsure": {"8": ID2}}],
            "pending": {"network": "00000001", "bridge": NORTH, "until": 5, "lamp": {**lamp, "number": 9, "device_id": ID3}}}))
        networks = Networks(self.path)
        self.assertIsNone(networks.locked)
        garden, = networks.all()
        self.assertEqual((garden.lamps, garden.unsure), ((OAK,), {8: Unsure(ID2)}))
        networks.end(True)
        self.assertEqual((networks.all()[0].lamp(9).bridge, Networks(self.path).all()), (NORTH, networks.all()))

    def test_nothing_unreadable_is_written(self):
        networks = Networks(self.path)
        garden = networks.add("Garden", KEY, [OAK])
        text = self.path.read_text()
        for wrong in ({"type": 99999}, {"number": 256}, {"name": ""}, {"light_type": "x"}, {"device_id": "x"}, {"groups": (0,)}, {"bridge": ""}):
            lamp = dataclasses.replace(PORCH, **wrong)
            for change in (lambda: networks.begin(Pending(garden, NORTH, 1, lamp)), lambda: networks.begin(Pending("", NORTH, 1, lamp), "New"),
                           lambda: networks.add("New", KEY2, [lamp]), lambda: networks.merge(garden, KEY, [lamp])):
                if wrong == {"bridge": ""} and change.__code__.co_names[1:2] == ("begin",):
                    continue
                with self.assertRaises(NotSaved, msg=wrong):
                    change()
        for change in (lambda: networks.begin(Pending("00000000", NORTH, 1, PORCH)), lambda: networks.begin(Pending(garden, "", 1, PORCH)),
                       lambda: networks.begin(Pending(garden, NORTH, -1, PORCH)), lambda: networks.add("a\nb")):
            with self.assertRaises(NotSaved):
                change()
        with mock.patch.object(store_file, "MAX_FILE", len(text) + 10), self.assertRaises(NotSaved):
            networks.add("Far", KEY2)
        self.assertEqual((self.path.read_text(), networks.pending), (text, None))

    def test_an_end_that_cannot_be_saved_is_saved_later(self):
        networks = Networks(self.path)
        garden = networks.add("Garden", KEY)
        networks.begin(Pending(garden, NORTH, 5, PORCH))
        with mock.patch("os.replace", side_effect=OSError):
            for again in (lambda: networks.end(True), networks.settle, lambda: networks.begin(Pending(garden, NORTH, 5, OAK))):
                with self.assertRaises(NotSaved):
                    again()
        self.assertIsNotNone(networks.pending)
        networks.begin(Pending(garden, NORTH, 5, OAK))
        self.assertEqual([l.number for l in networks.get(garden).lamps], [3])
        self.assertEqual(networks.pending.lamp, OAK)
        networks.settle()                                                      # this one has not ended
        self.assertIsNotNone(networks.pending)

    def test_an_import_does_not_free_a_number_in_doubt(self):
        networks = Networks()
        garden = networks.add("Garden", KEY)
        networks.begin(Pending(garden, NORTH, 5, OAK))
        networks.end(None)
        networks.merge(garden, KEY, [Lamp(1, "Another", device_id=ID3)])
        self.assertEqual((networks.get(garden).unsure, networks.get(garden).lamps), ({1: Unsure(ID1, NORTH)}, ()))
        networks.merge(garden, KEY, [Lamp(1, "Another", device_id=ID3)], take=(1,))
        self.assertEqual((networks.get(garden).unsure, networks.get(garden).lamp(1).bridge), ({1: Unsure(ID1, NORTH)}, NORTH))
        self.assertIsNone(networks.free_doubt(garden, [1]))
        networks.merge(garden, KEY, [], unsure={1: Unsure(ID1)})
        self.assertEqual(networks.get(garden).unsure, {1: Unsure(ID1)})


class Import(unittest.TestCase):
    def test_reads_lamps_types_and_groups(self):
        mesh, = importers.read("\ufeff" + export())
        lamps = importers.lamps_of(mesh)
        self.assertEqual(importers.key_of(mesh), KEY)
        self.assertEqual([(l.number, l.name, l.light_type, l.groups) for l in lamps],
                         [(1, "Oak 1", "rgbw", (2,)), (3, "Porch", "rgbcw", ()), (4, "Gate", None, (2,))])
        self.assertEqual([(n, name) for n, name, _ in mesh["skipped"]], [(9, "Pump")])

    def test_what_is_read_can_be_saved(self):
        """Odd values from outside never end in a file that cannot be read again."""
        odd = [{"addr": a, "name": n, "type": t, "did": d, "groupId": g} for a, n, t, d, g in (
            (1, "x" * 500, 43169, "zz", 2), (2, "a\u2028b\nc", 10**20, 5, -1), (2, "twice", 43169, ID1, 2), (0, "zero", 43169, ID1, 1), (256, "big", 1, ID1, 1),
            (5, None, None, None, None), (6, {"a": 1}, "43169", [], "2"), (7, "\ud800", -5, "0" * 12, 300), (True, "bool", 43169, ID1, 2), (1.5, "half", 1, ID1, 2))]
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "n.json"
            networks = Networks(path)
            for mesh in importers.read(export(devices=odd, groups=[{"groupId": 2, "groupName": "g" * 300}, {"groupId": 999, "groupName": "x"}, 5])):
                networks.add(mesh["label"], importers.key_of(mesh), importers.lamps_of(mesh), mesh["groups"])
            self.assertTrue(networks.all()[0].lamps)
            self.assertEqual(Networks(path).all(), networks.all())

    def test_errors_do_not_repeat_the_text(self):
        for text in ("", "hello 1234abcd", "{", "[]", "[" * 200000, '{"Ctrlkey": "1234abcd", "BleDv": 5}', "<!DOCTYPE x><map/>"):
            try:
                importers.read(text)
            except importers.brmesh.ExportError as err:
                self.assertNotIn("1234abcd", str(err))

    def test_where_it_can_go(self):
        networks = Networks()
        mesh, = importers.read(export())
        self.assertEqual([t["id"] for t in importers.targets(networks, mesh)], [None])
        shed = networks.add("Shed", None, [Lamp(1, "Shed 1"), Lamp(3, "Porch")])
        networks.add("Far", KEY2)
        new, into = importers.targets(networks, mesh)
        self.assertEqual((new["id"], into["id"]), (None, shed))                 # a network with another key is not offered
        self.assertEqual(into["stays"], [{"number": 1, "kind": "other", "saved": "Shed 1", "savedNumber": 1, "fields": [], "effects": [["replaced", 1, "Shed 1"]],
                                          "savedAbout": "Kind not known, no group", "theirAbout": "Color and white, Path, ID ends in " + ID1[-4:]},
                                         {"number": 3, "kind": "same", "saved": "Porch", "savedNumber": 3, "fields": [], "effects": []}])
        same = networks.add("Garden", KEY)
        self.assertEqual([t["id"] for t in importers.targets(networks, mesh)], [same])

    def test_lights_with_the_same_number_or_name(self):
        hub = test_addon.preview()
        hub.store["numbers"]["light.oak_1"] = 1
        porch = [{"addr": 3, "name": "PORCH", "type": 43050}, {"addr": 1, "name": "Else", "type": 43169}]
        mesh, = importers.read(export(devices=porch))
        found = {(m["number"], m["light"], m["by"]) for m in importers.matches(hub.world, hub.store, mesh)}
        self.assertEqual(found, {(3, "light.porch", "name"), (1, "light.oak_1", "number")})
        twice, = importers.read(export(devices=porch + [{"addr": 6, "name": "Porch", "type": 43050}]))
        self.assertNotIn("name", [m["by"] for m in importers.matches(hub.world, hub.store, twice)])      # which one is not clear
        self.assertEqual(importers.matches(None, hub.store, mesh), [])

    def test_previews_end(self):
        waiting = importers.Waiting()
        tickets = [waiting.put([n]) for n in range(importers.KEEP + 1)]
        self.assertEqual([waiting.get(t) for t in tickets], [None, [1], [2], [3], [4]])
        self.assertIsNone(waiting.get(None))
        with mock.patch("time.monotonic", return_value=importers.time.monotonic() + importers.KEEP_S + 1):
            self.assertIsNone(waiting.get(tickets[-1]))

    def test_block_for_esphome(self):
        import yaml
        text = importers.block([OAK, Lamp(4, 'Gate "x": ${key}\\'), *(Lamp(5 + n, f"a{c}b") for n, c in enumerate("\ufffe\uffff\ufdd0\U0001fffe"))])
        self.assertNotIn(ID1, text)
        items = yaml.safe_load(text)
        items = items["light"] if isinstance(items, dict) else items
        self.assertEqual([(i["platform"], i["light_id"]) for i in items], [("fastcon", 1), *(("fastcon", n) for n in range(4, 9))])
        self.assertEqual({i["name"] for i in items[2:]}, {"a b"})
        self.assertNotIn("${", text)


class PairingCalls(unittest.TestCase):
    def test_only_the_confirmed_lamp(self):
        prefix, good = "ble_bridge", {"light_id": 7, "seconds": 60, "device_id": ID1, "force": False}
        services = frozenset(f"{prefix}_{a}" for a in (PAIR, "fastcon_stop_pairing", "fastcon_clear_pairing", "fastcon_start_pairing"))

        def allowed(pair):
            return Allowed(frozenset(), frozenset({prefix}), frozenset(), services, pair=pair)
        check(Call("esphome", f"{prefix}_{PAIR}", good), allowed((prefix, 7, ID1)))
        for pair in (None, (prefix, 8, ID1), (prefix, 7, ID2), (prefix, 7, NOBODY), ("other", 7, ID1)):
            with self.assertRaises(Refused, msg=pair):
                check(Call("esphome", f"{prefix}_{PAIR}", good), allowed(pair))
        for change in ({"force": True}, {"force": 0}, {"force": None}, {"device_id": ""}, {"device_id": ID1.upper()}, {"device_id": ID1 + "\n"},
                       {"light_id": 0}, {"light_id": 256}, {"light_id": True}, {"seconds": 9}, {"seconds": 121}, {"seconds": 60.0}, {"more": 1}):
            data = {**good, **change}
            with self.assertRaises(Refused, msg=change):
                check(Call("esphome", f"{prefix}_{PAIR}", data), allowed((prefix, data["light_id"], data["device_id"])))
        with self.assertRaises(Refused):
            check(Call("esphome", f"{prefix}_{PAIR}", {k: v for k, v in good.items() if k != "force"}), allowed((prefix, 7, ID1)))
        for action in ("fastcon_stop_pairing", "fastcon_clear_pairing"):
            check(Call("esphome", f"{prefix}_{action}", {}), allowed(None))
            with self.assertRaises(Refused):
                check(Call("esphome", f"{prefix}_{action}", {"light_id": 1}), allowed(None))
        with self.assertRaises(Refused):
            check(Call("esphome", f"{prefix}_fastcon_start_pairing", {}), allowed((prefix, 7, ID1)))

    def test_no_permit_without_the_pairing(self):
        hub = test_addon.preview()
        with self.assertRaises(Refused):
            asyncio.run(hub.call(Call("esphome", f"ble_bridge_north_{PAIR}", {"light_id": 7, "seconds": 60, "device_id": ID1, "force": False})))
        self.assertEqual(hub.sent, [])


class Bridge(hubs.FixtureHub):
    """The preview, with a bridge that does what a test wants."""
    PAIR_STEP_S = 0.03

    def __init__(self, networks=None):
        super().__init__(Store(), test_addon.FIXTURE, "garden", networks)
        self.pairing.poll = 0.005
        self.mode, self.away = "normal", False

    async def _send(self, call):
        if self.away:
            raise NotReady()
        await super()._send(call)

    def tell(self, text, bridge=NORTH):
        self._set(self.world.sensors[bridge]["FastCon pairing"], text)

    def _pair(self, call):
        starts = call.service.endswith(PAIR)
        real = starts and call.data["device_id"] != NOBODY
        if self.mode == "silent" or (self.mode == "mute" and starts):
            return
        if self.mode == "refuse" and starts:
            self.tell("off|")
        elif self.mode == "old" and starts:
            self.tell("off|heard=9/3/2/0/0/0/0/0/0/0;")
            self.pairs += 1
            self.tell("on|heard=9/3/2/0/0/0/0/0/0/0;")
        elif self.mode == "empty":               # it hears nothing at all: no counts after the end
            self.pairs += 1
            self.tell("on|heard=0/0/0/0/0/0/0/0/0/0;" if starts else "off|")
        elif self.mode in ("wait", "quiet") and real:
            self.pairs += 1
            entry = f"{call.data['light_id']},{call.data['device_id']},43169,wait;" if self.mode == "wait" else ""
            self.tell(f"on|{entry}heard=9/3/1/0/0/0/0/0/0/0;")
        else:
            super()._pair(call)

    def called(self, action):
        return [c.data for c in self.sent if c.service.endswith(action)]


class Pair(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for name, value in {"START_S": 0.3, "SEARCH_S": 60, "JOIN_S": 60, "SPARE_S": 0.05, "GONE_S": 0.3}.items():
            patch = mock.patch.object(pairing, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def bridge(self, networks=None, lamps=()):
        self.hub = Bridge(networks)
        self.garden = self.hub.networks.add("Garden", KEY, lamps) if networks is None else self.hub.networks.all()[0].id
        self.addAsyncCleanup(self.hub.stop)
        return self.hub

    @property
    def session(self):
        return self.hub.view()["pair"]["session"]

    async def reach(self, *states):
        await test_addon.until(lambda: self.session and self.session["state"] in states)
        return self.session

    async def search(self, number=30, lamps=3):
        self.hub.pairing.search(NORTH, self.garden, number)
        await test_addon.until(lambda: len(self.session["lamps"]) >= lamps)
        return self.session

    def handle(self, device_id):
        return self.hub.pairing.session.lamps[device_id][0]

    async def stop(self):
        await self.hub.pairing.stop(self.session["id"], self.session["state"])

    def join(self, device_id=ID1, number=30, name="New lamp", again=False):
        self.hub.pairing.join(self.session["id"], self.handle(device_id), number, name, again)

    async def test_a_search_pairs_nobody(self):
        hub = self.bridge()
        session = await self.search()
        self.assertEqual(hub.called(PAIR), [{"light_id": 30, "seconds": 60, "device_id": NOBODY, "force": False}])
        self.assertEqual([(l["end"], l["typeText"]) for l in session["lamps"]], [("0001", "Color and white"), ("0002", "Color, cold and warm white"), ("0003", None)])
        self.assertIsNone(hub.networks.pending)
        self.assertEqual(hub.networks.get(self.garden).lamps, ())

    async def test_only_the_picked_lamp_is_paired(self):
        hub = self.bridge()
        await self.search()
        self.join()
        self.assertEqual(hub.networks.pending.lamp.device_id, ID1)
        session = await self.reach("done")
        self.assertEqual([c["device_id"] for c in hub.called(PAIR)], [NOBODY, ID1])
        self.assertTrue(all(c["force"] is False for c in hub.called(PAIR)))
        self.assertEqual(hub.networks.get(self.garden).lamps, (Lamp(30, "New lamp", "rgbw", 43169, ID1, bridge=NORTH),))
        self.assertIsNone(hub.networks.pending)
        self.assertTrue(hub.sent[-1].service.endswith("_stop_pairing"))         # the bridge does not go on
        await self.stop()
        self.assertIsNone(self.session)

    async def test_numbers_in_use(self):
        hub = self.bridge(lamps=[PORCH])
        hub.store["numbers"]["light.oak_1"] = 5
        for number, word in ((3, "Porch"), (5, "in use")):
            with self.assertRaisesRegex(pairing.Problem, word):
                hub.pairing.search(NORTH, self.garden, number)
        self.assertEqual(hub.sent, [])
        await self.search()
        for number in (3, 5):
            with self.assertRaises(pairing.Problem):
                self.join(number=number)
        self.assertEqual(len(hub.called(PAIR)), 1)

    async def test_a_lamp_in_use_needs_a_second_yes(self):
        hub = self.bridge(lamps=[PORCH])
        session = await self.search()
        self.assertEqual([l["known"][0]["name"] for l in session["lamps"] if l["known"]], ["Porch"])
        with self.assertRaisesRegex(pairing.Problem, "in use"):
            self.join(ID2)
        self.join(ID2, name="Porch two", again=True)
        await self.reach("done")
        self.assertEqual([(l.number, l.name) for l in hub.networks.get(self.garden).lamps], [(30, "Porch two")])

    async def test_a_lamp_may_keep_its_number(self):
        hub = self.bridge(lamps=[PORCH])
        await self.search()
        self.join(ID2, number=3, name="Porch", again=True)
        await self.reach("done")
        self.assertEqual([l.number for l in hub.networks.get(self.garden).lamps], [3])

    async def test_double_taps_and_two_browsers(self):
        hub = self.bridge()
        hub.pairing.search(NORTH, self.garden, 30)
        with self.assertRaises(pairing.Problem):
            hub.pairing.search(NORTH, self.garden, 30)
        await test_addon.until(lambda: self.session["lamps"])
        first, handle = self.session["id"], self.handle(ID1)
        self.join()
        for device_id in (ID1, ID2):
            with self.assertRaises(pairing.Problem):
                self.join(device_id, number=8)
        await self.reach("done")
        await self.stop()
        with self.assertRaises(pairing.Problem):                                 # an old page
            hub.pairing.join(first, handle, 9, "x", False)
        self.assertEqual([c["device_id"] for c in hub.called(PAIR)], [NOBODY, ID1])

    async def test_a_lamp_that_was_not_found(self):
        hub = self.bridge()
        await self.search()
        for handle in ("", ID1, "0001"):
            with self.assertRaises(pairing.Problem):
                hub.pairing.join(self.session["id"], handle, 30, "x", False)
        self.assertEqual(len(hub.called(PAIR)), 1)

    async def test_stop_in_the_search(self):
        hub = self.bridge()
        await self.search()
        await self.stop()
        self.assertEqual((self.session["state"], self.session["why"]), ("stopped", "search"))
        self.assertTrue(hub.sent[-1].service.endswith("_stop_pairing"))
        with self.assertRaises(pairing.Problem):
            self.join()

    async def test_endings(self):
        """mode of the bridge, stop pressed -> state, why, and what the store keeps for number 30"""
        for mode, press, state, why, unsure in (("quiet", True, "stopped", "stopped", {}), ("wait", True, "unknown", "stopped", {30: Unsure(ID1, NORTH)}),
                                                ("wait", False, "unknown", "wait", {30: Unsure(ID1, NORTH)}), ("quiet", False, "failed", "quiet", {}),
                                                ("refuse", False, "failed", "refused", {}), ("silent", False, "failed", "silent", {})):
            with self.subTest(mode=mode, press=press):
                hub = self.bridge()
                await self.search()
                hub.mode = mode
                with mock.patch.object(pairing, "SPARE_S", 0.05 if press else 0.1 - pairing.JOIN_S):
                    self.join()
                    if press:
                        await test_addon.until(lambda: hub.pairing.session.sent)
                        await asyncio.sleep(0.03)
                        await self.stop()
                    session = await self.reach("done", "failed", "stopped", "unknown")
                self.assertEqual((session["state"], session["why"]), (state, why))
                network = hub.networks.get(self.garden)
                self.assertEqual((network.lamps, network.unsure, hub.networks.pending), ((), unsure, None))

    async def test_a_number_without_a_clear_end_is_for_the_same_lamp(self):
        hub = self.bridge()
        hub.networks.begin(Pending(self.garden, NORTH, 1, Lamp(30, "x", device_id=ID1)))
        hub.networks.end(None)
        await self.search(30)
        with self.assertRaises(pairing.Problem):
            self.join(ID2, number=30)
        self.join(ID1, number=30)
        await self.reach("done")
        self.assertEqual(hub.networks.get(self.garden).unsure, {})

    async def test_the_connection_goes_away(self):
        hub = self.bridge()
        await self.search()
        hub.away = True
        self.join()
        self.assertEqual(((await self.reach("failed"))["why"], hub.networks.pending), ("connection", None))     # never sent
        hub.away = False
        await self.stop()
        await hub.pairing.end_other(NORTH)                                       # the bridge itself was still searching
        await self.search()
        hub.mode = "wait"
        self.join()
        await test_addon.until(lambda: hub.called(PAIR)[-1]["device_id"] == ID1)
        hub.away = True
        await self.stop()
        session = await self.reach("unknown")
        self.assertEqual(hub.networks.get(self.garden).unsure, {30: Unsure(ID1, NORTH)})
        self.assertEqual(session["number"], 30)

    async def test_search_with_older_firmware(self):
        hub = self.bridge()
        hub.mode = "old"
        with mock.patch.object(pairing, "SEARCH_S", 10):
            hub.pairing.search(NORTH, self.garden, 30)
            await test_addon.until(lambda: self.session["heard"])
            hub.tell("off|heard=9/3/2/0/0/0/0/0/0/0;")
            session = await self.reach("found")
        self.assertEqual((session["lamps"], session["heard"]), ([], True))

    async def test_a_search_that_does_not_start(self):
        for mode, why in (("silent", "silent"), ("refuse", "refused")):
            hub = self.bridge()
            hub.mode = mode
            hub.tell("off|1,020000000009,43169,ok;")
            hub.pairing.search(NORTH, self.garden, 30)
            self.assertEqual((await self.reach("failed"))["why"], why)

    async def test_the_time_is_limited(self):
        """A bridge that never ends by itself is told to stop."""
        hub = self.bridge()
        with mock.patch.object(pairing, "SPARE_S", 0.2 - pairing.SEARCH_S):
            hub.pairing.search(NORTH, self.garden, 30)
            await self.reach("found")
        self.assertTrue(hub.sent[-1].service.endswith("_stop_pairing"))

    async def test_a_bridge_that_is_busy(self):
        hub = self.bridge()
        hub.tell("on|")
        with self.assertRaisesRegex(pairing.Problem, "already"):
            hub.pairing.search(NORTH, self.garden, 30)
        self.assertEqual(hub.pairing.bridge_problem(NORTH), "busy")
        await hub.pairing.end_other(NORTH)
        self.assertIsNone(hub.pairing.bridge_problem(NORTH))
        with self.assertRaises(pairing.Problem):
            await hub.pairing.end_other(NORTH)
        self.assertEqual(len(hub.sent), 1)

    async def test_a_listen_is_not_pairing(self):
        """Firmware up to 0.2.0-beta.4 says "on" for both. The counts tell them apart: pairing starts at 0, a listen goes on from the last report."""
        def heard(n):
            return f"heard={n}/9/0/0/0/0/0/0/0/0;"
        old = f"30,{ID1},43169,wait;0,{ID2},43169,seen;"
        for what, before, reports, problem in (
                ("listens every minute", "off|" + heard(900), ["on|" + heard(900), "on|" + heard(990), "off|" + heard(999), "on|" + heard(1050)], None),
                ("the second listen after a restart", "unknown", ["on|" + heard(0), "on|" + heard(50), "off|" + heard(70), "on|" + heard(70)], None),
                ("an on whose start was missed", "unknown", ["on|" + heard(50)], "busy"),
                ("the first one can be pairing", "unknown", ["on|" + heard(0), "on|" + heard(50)], "busy"),
                ("the list of the last pairing is still there", f"off|{old}{heard(900)}", [f"on|{old}{heard(950)}"], None),
                ("away, and nobody knows what began meanwhile", "off|" + heard(900), ["unavailable", "unknown", "on|" + heard(50)], "busy"),
                ("away, with more counts than before", "off|" + heard(30), ["unavailable", "on|" + heard(200)], "busy"),
                ("away after the list was cleared", "off|", ["unavailable", "on|" + heard(50)], "busy"),
                ("nothing to go on from", "off|", ["on|" + heard(50)], "busy"),
                ("away while it paired", "off|", ["on|" + heard(0), "on|" + heard(500), "unavailable", "on|" + heard(40)], "busy"),
                ("the next listen after it was away", "off|" + heard(900), ["unavailable", "on|" + heard(50), "off|" + heard(70), "on|" + heard(80)], None),
                ("pairing", "off|" + heard(900), ["on|" + heard(0), "on|" + heard(50), "on|" + heard(950)], "busy"),
                ("pairing starts during a listen", "off|" + heard(900), ["on|" + heard(950), "on|" + heard(0), "on|" + heard(50)], "busy"),
                ("only the connection was away", "off|" + heard(900), ["on|" + heard(0), "on|" + heard(50), "unavailable", "on|" + heard(80)], "busy"),
                ("the first report is missing", "off|" + heard(900), ["on|" + heard(50)], "busy"),
                ("it has found a lamp", "off|", [f"on|0,{ID1},43169,seen;{heard(3)}"], "busy"),
                ("a listen after pairing", "off|", ["on|" + heard(0), "off|" + heard(70), "on|" + heard(80)], None)):
            with self.subTest(what):
                hub = self.bridge()
                for text in (before, *reports):
                    hub.tell(text)
                self.assertEqual(hub.pairing.bridge_problem(NORTH), problem)
                self.assertEqual(hub.install.problem(NORTH) is None, problem is None)
                if problem:
                    await hub.pairing.end_other(NORTH)
                else:
                    with self.assertRaises(pairing.Problem):
                        await hub.pairing.end_other(NORTH)
                    hub.pairing.search(NORTH, self.garden, 31)       # pairing ends the listen
                    await test_addon.until(lambda: hub.sent and hub.sent[-1].service.endswith(PAIR))
                    self.assertEqual(self.session["state"], "searching")

    async def test_an_on_whose_start_nobody_saw(self):
        hub = self.bridge()
        sensor, text = hub.world.sensors[NORTH]["FastCon pairing"], "heard={}/9/0/0/0/0/0/0/0/0;".format
        hub.pairing.noticed.clear()                      # the add-on has just started
        hub.tell("on|" + text(900))
        self.assertEqual(hub.pairing.bridge_problem(NORTH), "busy")
        hub.tell("off|" + text(950))
        hub.tell("on|" + text(990))
        self.assertIsNone(hub.pairing.bridge_problem(NORTH))
        for before, after in ((990, 1200), (990, 50), (0, 50)):       # Home Assistant was away
            hub.tell("off|" + (text(before) if before else ""))
            hub.pairing.missed()
            hub.tell("on|" + text(after))
            self.assertEqual(hub.pairing.bridge_problem(NORTH), "busy", (before, after))
        hub.tell("off|" + text(70))
        # Home Assistant's whole list can be older than what came meanwhile.
        hub.tell("on|" + text(90))
        late = {**hub.world.states[sensor], "state": "on|" + text(80), "last_updated": "2026-01-01T00:00:00+00:00"}
        hub._new_world({**hub.world.states, sensor: late})
        hub.tell("on|" + text(95))
        self.assertIsNone(hub.pairing.bridge_problem(NORTH))
        # After Home Assistant was away its clock can be earlier than before.
        hub.pairing.missed()
        hub._new_world({**hub.world.states, sensor: {**late, "state": "on|" + text(0)}})
        self.assertEqual(hub.pairing.bridge_problem(NORTH), "busy")
        # A bridge that is removed and comes back.
        hub.tell("off|" + text(900))
        with mock.patch.object(hub.world, "bridges", {}):
            hub.pairing.notice()
        self.assertEqual(hub.pairing.noticed, {})

    async def test_newer_firmware_says_on_for_pairing_only(self):
        counts = "heard={}/9/0/0/0/0/0/0/0/0;".format
        for firmware, problem in (("0.2.0-beta.5", "busy"), ("0.2.0", "busy"), ("0.2.0-beta.4", None), ("0.1.0", None), ("unavailable", None)):
            with self.subTest(firmware):
                hub = self.bridge()
                hub.world.sensors[NORTH][world.FIRMWARE] = "sensor.north_firmware"
                hub.world.states["sensor.north_firmware"] = {"entity_id": "sensor.north_firmware", "state": firmware, "attributes": {}}
                hub.tell("off|" + counts(30))
                hub.tell("on|" + counts(50))             # its start was missed
                self.assertEqual(hub.pairing.bridge_problem(NORTH), problem)

    async def test_restart_in_the_middle(self):
        for report, state in ((f"on|30,{ID1},43169,ok;", "done"), (f"off|30,{ID1},43169,ok;", "done"), (f"off|30,{ID1},43169,wait;", "unknown"),
                              (f"off|8,{ID1},43169,ok;", "unknown"), (f"off|30,{ID2},43169,ok;", "unknown"), ("off|", "unknown"), ("unavailable", "unknown")):
            with self.subTest(report=report):
                networks = Networks()
                garden = networks.add("Garden", KEY)
                networks.begin(Pending(garden, NORTH, hubs.now_ms() + 60000, Lamp(30, "New lamp", "rgbw", 43169, ID1)))
                hub = self.bridge(networks)
                hub.tell(report)
                hub.pairing.resume()
                with self.assertRaises(pairing.Problem):
                    hub.pairing.search(NORTH, garden, 9)
                self.assertEqual((await self.reach("done", "failed", "unknown"))["name"], "New lamp")
                self.assertEqual(self.session["state"], state)
                self.assertEqual(hub.called(PAIR), [])                           # nothing is paired again
                self.assertEqual([l.number for l in networks.get(garden).lamps], [30] if state == "done" else [])
                self.assertIsNone(networks.pending)

    async def test_nothing_is_sent_if_it_cannot_be_remembered(self):
        hub = self.bridge()
        await self.search()
        with mock.patch.object(hub.networks, "_save", side_effect=NotSaved("no")), self.assertRaises(NotSaved):
            self.join()
        self.assertEqual(self.session["state"], "searching")
        self.assertEqual(len(hub.called(PAIR)), 1)

    async def test_paired_but_not_saved(self):
        hub = self.bridge()
        await self.search()
        self.join()
        with mock.patch.object(hub.networks, "_save", side_effect=NotSaved("no")):
            session = await self.reach("done")
            self.assertEqual(session["why"], "unsaved")
            with self.assertRaisesRegex(pairing.Problem, "last pairing could not be saved"):
                hub.pairing.search(NORTH, self.garden, 31)
        with self.assertRaisesRegex(pairing.Problem, "New lamp"):                # there is space again: the lamp and its number are known
            hub.pairing.search(NORTH, self.garden, 30)
        await self.search(31)
        self.assertEqual([l.number for l in hub.networks.get(self.garden).lamps], [30])

    async def pair_first(self, network, ending=True, number=30, lamp=ID1, bridge=NORTH):
        self.hub.networks.begin(Pending(network, bridge, 1, Lamp(number, "First", device_id=lamp, bridge=bridge)))
        self.hub.networks.end(ending)

    def bridge_view(self, bridge=NORTH):
        return next(b for b in self.hub.view()["pair"]["bridges"] if b["id"] == bridge)

    async def test_a_number_goes_to_one_lamp_per_bridge(self):
        """Whichever network is chosen, at the bridge itself or at its partner, and after the bridge's own list is cleared."""
        for ending in (True, None):
            for first, then in ((NORTH, NORTH), (SOUTH, NORTH)):
                with self.subTest(ending=ending, first=first, then=then):
                    hub = self.bridge()
                    await self.pair_first(self.garden, ending, bridge=first)
                    shed = hub.networks.add("Shed", KEY2)
                    self.assertIn(30, hub.view()["pair"]["bridges"][[b["id"] for b in hub.view()["pair"]["bridges"]].index(then)]["used"])
                    for network, new in ((shed, ""), (None, "New")):
                        with self.assertRaisesRegex(pairing.Problem, "in use on this bridge"):
                            hub.pairing.search(then, network, 30, new)
                    hub.pairing.search(then, shed, 31)
                    await test_addon.until(lambda: self.session["lamps"])
                    with self.assertRaisesRegex(pairing.Problem, "in use on this bridge"):
                        self.join(ID2)
                    self.assertEqual(len(hub.called(PAIR)), 1)

    async def test_a_number_at_another_bridge_is_free(self):
        hub = self.bridge()
        await self.pair_first(self.garden, bridge="somewhere else")
        hub.pairing.search(NORTH, hub.networks.add("Shed", KEY2), 30)

    async def test_keeping_a_number_that_another_lamp_has_here(self):
        """An imported lamp may have a number that this bridge gave to a lamp of another network."""
        hub = self.bridge(lamps=[Lamp(30, "Oak", device_id=ID1)])
        await self.pair_first(hub.networks.add("Shed", KEY2), lamp=ID3)
        await self.search(31)
        with self.assertRaisesRegex(pairing.Problem, "in use on this bridge"):
            self.join(ID1, again=True)

    async def test_where_used_numbers_come_from(self):
        hub = self.bridge()
        before = hub.pairing.used_at(NORTH)
        self.assertEqual(before & set(range(200, 210)), set())
        south = hub.world.sensors[SOUTH]["FastCon pairing"] = "sensor.south_pairing"
        hub.world.states[south] = {"state": "off|", "attributes": {}}
        for bridge, text in ((NORTH, f"off|200,{ID1},43169,ok;201,{ID2},43169,wait;"), (SOUTH, f"off|202,{ID3},43169,ok;")):
            hub.tell(text, bridge)
        hub.store["info"].update({f"{NORTH}/203": {}, f"{SOUTH}/204": {}, "other/205": {}})
        hub.store["stats"].update({f"{NORTH}/206": {"heardAt": 5}, f"{SOUTH}/207": {"heardAt": 5}, f"{NORTH}/208": {"heardAt": None}, "other/209": {"heardAt": 5}})
        self.assertEqual(hub.pairing.used_at(NORTH) - before, {200, 201, 202, 203, 204, 206, 207})

    async def test_a_number_that_was_offered_is_in_use(self):
        hub = self.bridge()
        hub.tell(f"off|200,{ID1},43169,wait;201,{ID2},0,ok;202,{ID3},0,nofree;")
        self.assertEqual((hub.pairing.used_at(NORTH) & {200, 201, 202}, hub.world.pairing_types(NORTH)), ({200, 201}, {}))

    async def test_a_broken_pairing_sensor_is_skipped(self):
        hub = self.bridge()
        hub.tell(f"off|\u00b2,{ID1},43169,ok;200,{ID2},\u00b2,ok;{'9' * 5000},{ID3},1,ok;201,{ID3},43169,ok;")
        self.assertEqual(hub.world.pairing_types(NORTH), {201: 43169})

    async def test_a_removed_lamp_still_ties_its_bridge_to_the_network(self):
        """It is the only lamp that the bridge has paired there. Its number, and those of the lamps beside it, stay taken in every other network."""
        self.bridge(lamps=[Lamp(41, "Imported"), Lamp(42, "Old", device_id=ID1, bridge=NORTH)])
        networks = self.hub.networks
        shed = networks.get(networks.add("Shed", KEY2))
        for removed in (False, True):
            with self.subTest(removed=removed):
                if removed:
                    networks.remove(self.garden, [42])
                self.assertEqual(self.bridge_view()["elsewhere"], {})
                for bridge in (NORTH, SOUTH):                                    # partners
                    self.assertLessEqual({41, 42}, self.hub.pairing.used_at(bridge))
                    for number in (41, 42):
                        self.assertRegex(self.hub.pairing.number_problem(bridge, shed, number, ID2), "in use on this bridge")
        networks.free(self.garden, [42])                                         # now nothing says that the bridge reaches this network
        self.assertIsNone(self.hub.pairing.number_problem(NORTH, shed, 42, ID2))

    async def test_all_numbers_of_a_network_the_bridge_is_in(self):
        """Imported lamps do not say which bridge reaches them. One paired lamp tells it for its whole network."""
        for ending, first in ((True, NORTH), (None, NORTH), (True, SOUTH)):
            with self.subTest(ending=ending, first=first):
                hub = self.bridge(lamps=[Lamp(41, "Oak 41"), Lamp(42, "Oak 42", device_id=ID3)])
                shed = hub.networks.add("Shed", KEY2)
                self.assertEqual(self.bridge_view()["elsewhere"], {41: [self.garden], 42: [self.garden]})
                self.assertFalse({41, 42} & set(self.bridge_view()["used"]))
                hub.pairing.check_search(NORTH, shed, 41)                        # nobody knows: the page warns
                await self.pair_first(self.garden, ending, bridge=first)
                self.assertEqual(self.bridge_view()["elsewhere"], {})
                self.assertLessEqual({30, 41, 42}, set(self.bridge_view()["used"]))
                for number in (41, 42):
                    with self.assertRaisesRegex(pairing.Problem, "in use on this bridge"):
                        hub.pairing.search(NORTH, shed, number)
                await self.search(31)
                with self.assertRaisesRegex(pairing.Problem, "Oak 41"):
                    self.join(ID1, number=41)
                self.join(ID3, number=42, again=True)                            # its own number, also in such a network
                await self.reach("done")

    async def test_a_bridge_that_is_not_there_any_more(self):
        hub = self.bridge()
        await self.pair_first(self.garden, bridge="gone")
        self.assertEqual(self.bridge_view()["elsewhere"], {30: [self.garden]})
        await self.pair_first(self.garden, lamp=ID2, number=31, bridge=SOUTH)
        self.assertEqual(self.bridge_view()["elsewhere"], {})

    async def test_the_partner_is_remembered(self):
        hub = self.bridge()
        await self.pair_first(self.garden, bridge=SOUTH)
        self.assertIn(30, hub.pairing.used_at(NORTH))
        for bridge in (NORTH, SOUTH):                                            # the link's sensors are gone
            del hub.world.sensors[bridge]["Bridge link"]
        hub.world.linked.clear()
        self.assertIsNone(hub.world.partner(NORTH))
        self.assertIn(30, hub.pairing.used_at(NORTH))
        self.assertEqual(hub.store["partners"], {NORTH: SOUTH, SOUTH: NORTH})
        del hub.world.bridges[SOUTH]
        self.assertIn(30, hub.pairing.used_at(NORTH))

    async def test_only_lamps_that_were_seen_are_listed(self):
        hub = self.bridge()
        hub.mode = "old"
        hub.pairing.search(NORTH, self.garden, 30)
        await test_addon.until(lambda: self.session["heard"])
        hub.tell(f"on|7,{ID1},43169,ok;8,{ID2},43169,wait;0,{NOBODY},43169,seen;0,{ID3},99999,seen;heard=9/3/4/0/0/0/0/0/0/0;")
        await test_addon.until(lambda: self.session["lamps"])
        self.assertEqual(hub.pairing.session.lamps, {ID3: (self.handle(ID3), 0)})       # that type cannot be
        hub.mode = "normal"
        self.join(ID3)
        await self.reach("done")
        self.assertIsNone(hub.networks.get(self.garden).lamp(30).type)

    async def test_the_permit_ends_with_the_call(self):
        hub = self.bridge()
        await self.search()
        self.assertIsNone(hub.pairing.permit)
        hub.away = True
        with self.assertRaises(NotReady):
            await hub.pairing._call(NORTH, PAIR, light_id=30, seconds=60, device_id=ID1, force=False)
        self.assertIsNone(hub.pairing.permit)

    async def test_a_lamp_that_is_still_being_paired(self):
        hub = self.bridge()
        hub.networks.begin(Pending(self.garden, NORTH, 1, OAK))
        with self.assertRaisesRegex(pairing.Problem, "still being paired"):
            hub.pairing.search(NORTH, self.garden, 30)
        self.assertEqual((hub.sent, self.session), ([], None))

    async def test_the_list_is_gone_after_an_offer(self):
        """What the bridge says at the end, after an offer (wait), an answer of some lamp (quiet) or nothing. Somebody cleared the list, or it restarted."""
        for mode, last, state, why, unsure in (("wait", "off|", "unknown", "wait", {30: Unsure(ID1, NORTH)}), ("quiet", "off|", "unknown", "lost", {30: Unsure(ID1, NORTH)}),
                                               ("quiet", "off|heard=9/3/1/0/0/0/0/0/0/0;", "failed", "quiet", {}), ("wait", "unavailable", "unknown", "wait", {30: Unsure(ID1, NORTH)}),
                                               ("quiet", "unavailable", "unknown", "connection", {30: Unsure(ID1, NORTH)})):
            with self.subTest(mode=mode, last=last):
                hub = self.bridge()
                await self.search()
                hub.mode = mode
                with mock.patch.object(pairing, "SPARE_S", 0.2 - pairing.JOIN_S):
                    self.join()
                    await test_addon.until(lambda: hub.pairing.session.sent and hub.pairing.session.adverts)
                    hub.mode = "silent"
                    hub.tell(last)
                    session = await self.reach("done", "failed", "stopped", "unknown")
                self.assertEqual((session["state"], session["why"], hub.networks.get(self.garden).unsure), (state, why, unsure))

    async def test_a_joined_lamp_stays_joined(self):
        hub = self.bridge()
        await self.search()
        hub.mode = "wait"
        self.join()
        await test_addon.until(lambda: "wait" in hub.pairing.session.said)
        hub.mode = "silent"
        look = hub.pairing._look

        def gone_after(session):
            report = look(session)
            if "ok" in session.said and report["entries"]:
                hub.tell("off|")
            return report
        hub.pairing._look = gone_after
        hub.tell(f"on|30,{ID1},43169,ok;heard=9/3/1/0/0/0/0/0/0/0;")
        await self.reach("done")

    async def test_no_report_tells_that_the_bridge_did_not_answer(self):
        """The bridge took the order, and then nothing came from it any more."""
        hub = self.bridge()
        await self.search()
        hub.mode = "quiet"
        self.join()
        await test_addon.until(lambda: hub.pairing.session.sent and hub.pairing.session.ran)
        hub.mode = "silent"
        hub.tell("unavailable")
        await self.stop()
        self.assertEqual(((await self.reach("unknown"))["why"], hub.networks.get(self.garden).unsure), ("connection", {30: Unsure(ID1, NORTH)}))

    async def test_stop_before_the_lamp_is_named(self):
        """Stop is pressed while the bridge still clears its list: the order to pair is never sent."""
        hub = self.bridge()
        await self.search()
        hub.mode = "silent"
        with mock.patch.object(pairing, "START_S", 5):
            self.join()
            await test_addon.until(lambda: len(hub.called("_clear_pairing")) == 2)
            await self.stop()
            hub.mode = "normal"
            hub.tell("off|")
            session = await self.reach("done", "failed", "stopped", "unknown")
        self.assertEqual((session["state"], len(hub.called(PAIR))), ("stopped", 1))
        self.assertEqual((hub.networks.pending, hub.networks.get(self.garden).unsure), (None, {}))

    async def test_what_happens_between_two_looks(self):
        """All of these reports come at once, so that a look now and then sees only the last one."""
        none, some = "heard=0/0/0/0/0/0/0/0/0/0;", "heard=9/3/1/0/0/0/0/0/0/0;"
        unsure = {30: Unsure(ID1, NORTH)}
        for reports, state, why, kept in (
                ([f"on|30,{ID1},43169,wait;{some}", f"off|{some}"], "unknown", "wait", unsure),
                ([f"on|{some}", "off|", f"off|{some}"], "unknown", "lost", unsure),              # cleared, and used by somebody else
                ([f"on|{some}", f"on|{none}", f"off|{some}"], "unknown", "lost", unsure),
                (["unavailable", "off|"], "unknown", "lost", unsure), (["off|"], "unknown", "lost", unsure),
                (["unavailable", f"on|{none}", f"off|{some}"], "failed", "quiet", {}),           # only the connection was away
                ([f"off|{none}"], "failed", "quiet", {})):
            with self.subTest(reports=reports):
                hub = self.bridge()
                await self.search()
                hub.mode = "empty"
                self.join()
                await test_addon.until(lambda: hub.pairing.session.ran)
                hub.mode = "silent"
                for text in reports:
                    hub.tell(text)
                session = await self.reach("done", "failed", "stopped", "unknown")
                self.assertEqual((session["state"], session["why"], hub.networks.get(self.garden).unsure), (state, why, kept))

    async def test_away_before_it_said_that_it_runs(self):
        hub = self.bridge()
        await self.search()
        hub.mode = "mute"
        self.join()
        await test_addon.until(lambda: len(hub.called(PAIR)) == 2)
        self.assertFalse(hub.pairing.session.ran)
        for text in ("unavailable", "off|"):
            hub.tell(text)
        self.assertEqual((await self.reach("failed", "unknown"))["why"], "lost")

    async def test_stop_at_once_when_nothing_was_heard(self):
        """The bridge has no counts to show then. That is no lost list."""
        hub = self.bridge()
        await self.search()
        hub.mode = "empty"
        self.join()
        await test_addon.until(lambda: hub.pairing.session.ran)
        await self.stop()
        self.assertEqual(((await self.reach("stopped", "unknown"))["state"], hub.networks.get(self.garden).unsure), ("stopped", {}))

    async def test_events_of_home_assistant_are_looked_at_at_once(self):
        fixture = self.bridge()
        live = hubs.LiveHub(Store(), "", "", networks=fixture.networks)
        live.world = fixture.world
        session = live.pairing.session = pairing.Session(NORTH, self.garden, 30)
        session.state, session.lamp, session.sent = "joining", Lamp(30, "x", device_id=ID1), True
        for text in (f"on|30,{ID1},43169,wait;", "off|"):
            entity = fixture.world.sensors[NORTH]["FastCon pairing"]
            live._on_ha_event({"event_type": "state_changed", "data": {"entity_id": entity, "new_state": {"state": text, "attributes": {}}}})
        self.assertIn("wait", session.said)

    async def test_an_older_ok_of_the_same_lamp(self):
        """Somebody else paired it with that number after the search. After a restart that would look like the end of this pairing."""
        hub = self.bridge()
        await self.pair_first(self.garden, None)                                 # so the lamp may have number 30
        await self.search()
        hub.mode = "silent"
        for text, words in ((f"off|30,{ID1},43169,ok;", "already"), (f"off|30,{ID1},0,wait;", "already"), ("unavailable", "offline")):
            hub.tell(text)
            with self.assertRaisesRegex(pairing.Problem, words):
                self.join()
            self.assertIsNone(hub.networks.pending)

    async def test_a_page_that_is_behind_stops_nothing(self):
        hub = self.bridge()
        session = await self.search()
        hub.mode = "wait"
        self.join()
        for state in ("searching", "found", None):
            with self.assertRaisesRegex(pairing.Problem, "changed"):
                await hub.pairing.stop(session["id"], state)
        self.assertEqual((self.session["state"], self.session["stopping"]), ("joining", False))
        await self.stop()
        self.assertTrue(self.session["stopping"])

    async def test_a_new_network_only_with_its_first_lamp(self):
        hub = self.bridge()
        hub.mode = "silent"
        hub.pairing.search(NORTH, None, 30, "New")
        await self.reach("failed")
        self.assertEqual((len(hub.networks.all()), self.session["networkName"]), (1, "New"))
        hub.mode = "normal"
        await self.stop()
        hub.pairing.search(NORTH, None, 30, "New")
        await test_addon.until(lambda: self.session["lamps"])
        with mock.patch.object(hub.networks, "_save", side_effect=NotSaved("no")), self.assertRaises(NotSaved):
            self.join()
        self.assertIsNone(self.session["network"])
        self.join()
        self.assertEqual([n.name for n in hub.networks.all()], ["Garden", "New"])
        await self.reach("done")
        self.assertEqual([l.number for l in hub.networks.get(self.session["network"]).lamps], [30])
        await self.stop()
        with mock.patch.object(store_file, "MAX_NETWORKS", 2), self.assertRaisesRegex(NotSaved, "At most 2"):
            hub.pairing.search(NORTH, None, 31, "Third")

    async def test_no_search_without_the_saved_networks(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "networks.json"
            path.write_text("{")
            self.hub = hub = Bridge(Networks(path))
            self.addAsyncCleanup(hub.stop)
            self.assertEqual(hub.view()["networksProblem"], {"text": hub.networks.locked, "startOver": True})
            with self.assertRaisesRegex(pairing.Problem, "damaged"):
                hub.pairing.search(NORTH, None, 30, "New")
            self.assertEqual(hub.sent, [])
            hub.networks.start_over()
            self.assertIsNone(hub.view()["networksProblem"])
            hub.pairing.search(NORTH, None, 30, "New")

    async def test_ids_and_keys_stay_inside(self):
        with self.assertLogs("lampui", "DEBUG") as logs:
            hub = self.bridge(lamps=[PORCH])
            await self.search()
            searching = json.dumps(hub.view())
            self.join()
            await self.reach("done")
        for text in (searching, json.dumps(hub.view()), "\n".join(logs.output)):
            for secret in (KEY.hex(), ID1, ID2, ID3):
                self.assertNotIn(secret, text)


class Pages(test_addon.Web):
    """The requests of the three pages."""
    # Only the tests below, not those of the parent.
    async def read(self, client, text):
        return await self.post(client, "import/read", {"text": text, "password": None})

    async def test_import(self):
        hub = test_addon.preview()
        before = dict(hub.store["numbers"])
        client = await self.client(hub)
        answer = await self.read(client, export())
        told = await answer.text()
        self.assertEqual(answer.status, 200)
        self.assertEqual(hub.networks.all(), [])                                 # nothing before the yes
        data = json.loads(told)
        network = data["networks"][0]
        self.assertEqual((network["key"], network["groups"], [l["number"] for l in network["lamps"]], len(network["skipped"])), (True, ["Path"], [1, 3, 4], 1))
        save = {"ticket": data["ticket"], "network": 0, "target": None, "name": "Garden", "lights": ["light.porch", "light.kitchen"], "take": []}
        for wrong in ({"ticket": "x"}, {"ticket": []}, {"network": 1}, {"network": -1}, {"target": "x"}, {"target": []}, {"name": " "}, {"name": "x" * 201},
                      {"name": 5}, {"lights": "light.porch"}, {"lights": [1]}, {"take": [1]}, {"take": None}):
            self.assertEqual((await self.post(client, "import/save", {**save, **wrong})).status, 400, wrong)
        self.assertEqual(hub.networks.all(), [])
        answer = await self.post(client, "import/save", save)
        told += await answer.text()
        self.assertEqual(json.loads(told[told.rindex('{"network"'):])["numbers"], 1)
        self.assertEqual(hub.store["numbers"], {**before, "light.porch": 3})
        self.assertEqual((await self.post(client, "import/save", save)).status, 400)            # a double tap
        self.assertEqual(len(hub.networks.all()), 1)
        block = await (await self.post(client, "networks/block", {"network": hub.networks.all()[0].id, "number": None})).json()
        self.assertEqual(block["key"], f'fastcon_mesh_key: "{KEY.hex()}"\n')          # asked for; nothing else has it
        told += block["text"]
        told += await (await client.get("/api/state", headers=self.HEAD)).text()
        for secret in (KEY.hex(), KEY.hex().upper(), ID1, ID2):
            self.assertNotIn(secret, told)
        self.assertEqual(hub.sent, [])                                           # an import sends nothing to any lamp

        again = json.loads(await (await self.read(client, export())).text())
        self.assertEqual([(t["id"], len(t["stays"])) for t in again["networks"][0]["targets"]], [(hub.networks.all()[0].id, 3)])

    async def test_start_over(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "networks.json"
            path.write_text("{")
            hub = Bridge(Networks(path))
            self.addAsyncCleanup(hub.stop)
            client = await self.client(hub)
            view = (await (await client.get("/api/state", headers=self.HEAD)).json())["view"]
            self.assertTrue(view["networksProblem"]["startOver"])
            self.assertEqual((await self.post(client, "networks/start-over", {})).status, 200)
            self.assertEqual((await self.post(client, "networks/start-over", {})).status, 400)

    async def test_import_without_the_tick(self):
        hub = test_addon.preview()
        before = dict(hub.store["numbers"])
        client = await self.client(hub)
        ticket = (await (await self.read(client, export())).json())["ticket"]
        await self.post(client, "import/save", {"ticket": ticket, "network": 0, "target": None, "name": "Garden", "lights": [], "take": []})
        self.assertEqual(hub.store["numbers"], before)

    async def test_limits(self):
        client = await self.client(test_addon.preview())
        self.assertEqual((await self.read(client, "x" * (importers.MAX_TEXT + 1))).status, 400)
        self.assertEqual((await self.read(client, "x" * (2 * importers.MAX_TEXT + 1))).status, 413)
        self.assertEqual((await self.read(client, " " * 100000 + export())).status, 200)         # more than other requests may have
        for text in (5, None, "nonsense 1234abcd"):
            answer = await self.read(client, text)
            self.assertEqual(answer.status, 400)
            self.assertNotIn("1234abcd", await answer.text())
        for number in (77, "x"):
            self.assertEqual((await self.post(client, "networks/block", {"network": "x", "number": number})).status, 400)

    async def test_pairing(self):
        hub = Bridge()
        client = await self.client(hub)
        self.addAsyncCleanup(hub.stop)
        good = {"bridge": NORTH, "network": None, "newNetwork": "Garden", "number": 30}
        for wrong in ({"bridge": "x"}, {"bridge": []}, {"bridge": SOUTH}, {"network": "x"}, {"network": []}, {"newNetwork": ""}, {"number": 0}, {"number": "30"}, {"number": True}):
            self.assertEqual((await self.post(client, "pair/search", {**good, **wrong})).status, 400, wrong)
        self.assertEqual((hub.networks.all(), hub.sent), ([], []))
        answer = await (await self.post(client, "pair/search", good)).json()
        self.assertEqual((await self.post(client, "pair/search", {**good, "newNetwork": "Second"})).status, 400)
        self.assertEqual(hub.networks.all(), [])                                 # a search makes no network
        await test_addon.until(lambda: hub.pairing.session.lamps)
        join = {"session": answer["session"], "lamp": hub.pairing.session.lamps[ID1][0], "number": 30, "name": "New", "again": False}
        for wrong in ({"session": "x"}, {"session": None}, {"lamp": "x"}, {"lamp": 5}, {"number": 0}, {"name": ""}, {"again": 1}, {"force": True}):
            self.assertEqual((await self.post(client, "pair/join", {**join, **wrong})).status, 400, wrong)
        self.assertEqual((await self.post(client, "pair/join", join)).status, 200)
        self.assertEqual([n.name for n in hub.networks.all()], ["Garden"])
        self.assertEqual((await self.post(client, "pair/join", join)).status, 400)
        await test_addon.until(lambda: hub.pairing.session.state == "done")
        self.assertEqual((await self.post(client, "pair/stop", {"session": "x", "state": "done"})).status, 400)
        self.assertEqual((await self.post(client, "pair/stop", {"session": answer["session"], "state": "joining"})).status, 400)
        self.assertEqual((await self.post(client, "pair/stop", {"session": answer["session"], "state": "done"})).status, 200)
        self.assertEqual((await self.post(client, "pair/end", {"bridge": NORTH})).status, 400)


for name in dir(test_addon.Web):                 # what the parent tests is tested there
    if name.startswith("test_") and name not in vars(Pages):
        setattr(Pages, name, None)


if __name__ == "__main__":
    unittest.main()
