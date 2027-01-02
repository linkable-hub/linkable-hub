# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of the support bundle: what is kept, for how long, and above all what never gets out. All secrets here are made up."""
import ast
import asyncio
import copy
import json
import logging
import pathlib
import re
import tempfile
import threading
import time
import unittest
from datetime import datetime
from unittest import mock

import test_addon as base                                                          # first: it finds the add-on
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer, unused_port

from lampui import history as histories, hub as hubs, redact, server, support, version, world as worlds
from lampui.calls import BRIDGE_ACTIONS, Call
from lampui.history import History, between as history_between
from lampui.networks import Lamp, Network, Networks, Pending, Removed, Unsure
from lampui.store import Store
from lampui.twins import WHY

NORTH, SOUTH = base.NORTH, base.SOUTH
KEY, OTHER_KEY = bytes.fromhex("9f3ac15e"), bytes.fromhex("c4d2817b")
DEVICE, DOUBT, JOINING, GONE = "020000c7e95b", "020000d9f1a7", "020000e3c5b1", "020000b7d3a9"
MAC = "BE:28:4A:00:00:00"
WIFI, IP, HOST = "Blue Heron 5G", "192.0.2.77", "porch-node-be284a"
SECRETS = [KEY.hex(), OTHER_KEY.hex(), DEVICE, DOUBT, JOINING, GONE, MAC, WIFI, IP, HOST, "SECRET", "tok-made-up-77"]
NAMES = ["Oak", "Porch", "Hedge", "Gate", "Driveway", "North", "South", "Garden net", "Orchard", "Plum", "Quince", "Tinsel", "garden", "Ada", "Exampleton", "Relay"]


class Clock:
    def __init__(self, at=1_800_000_000.0):
        self.wall, self.run = at, 5000.0

    def pass_by(self, seconds):
        self.wall += seconds
        self.run += seconds

    def history(self, folder=None):
        history = History(folder, lambda: self.wall, lambda: self.run)
        history.strict = True
        return history


def kinds(history):
    return [json.loads(body)[0] for _, body in history.events]


def of_kind(history, kind):
    return [json.loads(body)[1:] for _, body in history.events if json.loads(body)[0] == kind]


def planted():
    """A home full of made-up secrets, in every place where one could come from."""
    def change(raw):
        raw["devices"][0].update(connections=[["mac", MAC]], configuration_url=f"http://{IP}/?token=tok-made-up-77", model=f"Board of {WIFI}", sw_version=f"{IP} (SECRET)")
        network = "WiFi SSID"  # the name ESPHome gives this sensor
        for n, (name, value) in enumerate(((network, WIFI), ("IP Address", IP), ("Hostname", HOST), ("MAC Address", MAC))):
            raw["entities"].append({**raw["entities"][-1], "platform": "esphome", "device_id": NORTH, "entity_id": f"sensor.planted_{n}", "original_name": name, "name": None})
            raw["states"].append({**copy.deepcopy(raw["states"][0]), "entity_id": f"sensor.planted_{n}", "state": value, "attributes": {}})
    hub = base.preview(change)
    hub.history.strict = True
    hub._token = "tok-made-up-77"
    hub.networks = Networks()
    lamps = (Lamp(1, "Plum", "rgbw", 43169, DEVICE, (3,)),)
    hub.networks._networks = {"aa": Network("aa", "Garden net", KEY, lamps, {3: "Orchard"}, {9: Unsure(DOUBT)}, {8: Removed(Lamp(8, "Tinsel", device_id=GONE), 5)}), "bb": Network("bb", "Quince", OTHER_KEY)}
    hub.networks.pending = Pending("aa", NORTH, 1, Lamp(4, "Tinsel", device_id=JOINING))
    return hub


def bundle(hub, seconds=3600, names=False):
    now = int(hub.history.now())
    return support.collect(hub, now - seconds, now + 1, names)()[0]


def big_home():
    """60 lamps that are in Home Assistant and in a saved network, and as much history as there can be."""
    def change(raw):
        for n in range(60):
            lamp = f"light.many_{n}"
            raw["entities"].append({**copy.deepcopy(raw["entities"][0]), "entity_id": lamp, "original_name": f"Many {n}", "name": None})
            raw["states"].append({**copy.deepcopy(raw["states"][0]), "entity_id": lamp})
    hub = base.preview(change)
    lamps = tuple(Lamp(n + 1, f"Many {n}", "rgbw", 43169, f"020000{n * 7 + 0xa10000:06x}", (3,)) for n in range(60))
    hub.networks = Networks()
    hub.networks._networks = {"aa": Network("aa", "Garden net", KEY, lamps, {3: "Orchard"}, {})}
    clock = Clock(time.time() - histories.KEEP_S)
    hub.history = history = clock.history()
    history.loaded(hub.world)
    for n in range(histories.KEEP_S // 60):
        clock.pass_by(60)
        history.add("light", [[1, [1, 2, 3]]], True, 9, "color", "ok", 50)
        history.add("state", 1, [1, 2, 3], "on", 9, "color")
        history.add("log", "info", "hub", "no connection to Home Assistant (closed)")
        history.add("verdict", 1, n % 60 + 1, "confirmed")
        for lamp in range(1, 5):
            history.add("delivery", 1, lamp, "failed", "no_reply", 3)
        if n % 5 == 0:
            history.add("heard", 1, 300, [[lamp, 5, 4, -70, 1] for lamp in range(1, 61)])
    return hub


class Secrets(unittest.TestCase):
    def setUp(self):
        self.known = redact.Known([KEY, bytes.fromhex(DEVICE)], ["tok-made-up-77", IP], [WIFI, "Oak"])

    def test_known_secrets_are_found(self):
        for raw in (KEY, bytes.fromhex(DEVICE)):
            for some in (raw, raw[::-1]):
                for sep in ("", ":", "-", " "):
                    text = some.hex(sep) if sep else some.hex()
                    for way in (text, text.upper()):
                        self.assertTrue(self.known.inside(f"see {way} here"), way)
        self.assertTrue(self.known.inside(f"x{IP}y"))
        self.assertTrue(self.known.inside("TOK-made-up-77"))
        self.assertFalse(self.known.inside("2026-12-01 10:00:00  Bridge 1 Lamp 7: answered, 192.0.2 oak"))
        self.assertFalse(redact.Known([bytes(4), b"abc"], [""]).inside("00000000 616263"))

    def test_names(self):
        for good in ("Oak 1", "Porch", "Lampe über der Tür", "Bridge 2", "Zimmer 3.1", "Garden: left", "Baum-1-2", "facade", "7", "Oak-Tree", "Kellertreppenbeleuchtung", "Kellertreppenbeleuchtung 12"):
            self.assertEqual(self.known.name(good), f'"{good}"')
        for bad in (WIFI, "my blue-heron 5g", KEY.hex(), "x 9F:3A:C1:5E", "0x9f, 0x3a, 0xc1, 0x5e", KEY[::-1].hex(" "), DEVICE, "node-c7e95b", "node c7:e9:5b", IP, "ip 192-0-2-9", "192.0.2.7:80", "Oak",
                    MAC, MAC.replace(":", "-"), "\uff19f3ac15e", "9f\u200b3ac15e", "lamp 1234abcd", "2001:db8::1", "2001:db8:1:2:3:4:5:6", "ann@home", "http://x", "www.example.com", "bridge.local", "Ab1" * 9, "x" * 30 + "7"):
            self.assertEqual(self.known.name(bad), redact.LEFT_OUT, repr(bad))

    def test_all_of_a_name_is_looked_at_before_it_is_cut(self):
        for at in range(40, 80):
            for secret in (KEY.hex(), MAC, IP, WIFI):
                self.assertEqual(self.known.name("yz " * (at // 3) + "x" * (at % 3) + secret), redact.LEFT_OUT)
        self.assertEqual(self.known.name("yz " * 40), '"' + ("yz " * 40)[:redact.MAX_NAME] + '"')
        self.assertEqual(self.known.name("yz " * 400), redact.LEFT_OUT)
        self.assertEqual(self.known.name("a\nb\u202e  c"), '"a b c"')

    def test_a_name_is_looked_at_once(self):
        with mock.patch.object(redact, "tidy", wraps=redact.tidy) as tidy:
            for _ in range(5):
                self.known.name("Porch")
        self.assertLessEqual(tidy.call_count, 2)


class Bundle(unittest.IsolatedAsyncioTestCase):
    def nothing_private(self, text, names=False):
        flat = re.sub(r"[\W_]", "", text).casefold()
        for secret in SECRETS:
            self.assertNotIn(re.sub(r"[\W_]", "", secret).casefold(), flat, secret)
        for name in () if names else NAMES:
            self.assertNotRegex(text, rf"(?i)(?<![a-z]){name}(?![a-z])")
        self.assertNotRegex(text, r"(?:light|sensor|script)\.[a-z]")

    async def test_no_planted_secret_gets_out(self):
        hub = planted()
        names = " ".join(NAMES)
        poison = f"{WIFI} {IP} {MAC} {DEVICE} {KEY.hex()} tok-made-up-77 SECRET {names}"
        hub.history.begin(version())
        self.addAsyncCleanup(asyncio.to_thread, hub.history.end)
        # Events of a bridge, with a secret in each field.
        for kind in (*hubs.LiveHub.EVENTS, *histories.EVENTS, "esphome.fastcon_lamp_report"):
            for field in ("event", "state", "reason", "attempts", "result", "command", "id", "type", "version", "caps", "group", "queries", "answered", "rssi", "verdict", "data", "strong", "kind", "rate"):
                hub.on_event(kind, {"device_id": NORTH, "light_id": "1", "light": "1", field: poison}, hubs.now_ms())
        good = {"device_id": NORTH, "light_id": "1", "light": "1", "event": "failed", "result": "refused", "verdict": "different", "queries": "5", "answered": "4", "type": "43169"}
        for kind in (*histories.EVENTS, "esphome.fastcon_lamp_report", "esphome.fastcon_lamp_info", "esphome.fastcon_link_stats"):
            hub.on_event(kind, {**good, "reason": poison, "id": poison, "state": poison, "version": poison, "rssi": poison, "extra": poison}, hubs.now_ms())
        # Errors with a secret in their text, from all kinds of calls.
        await hub.set_lights(["light.oak_1", "light.porch"], {"on": True, "brightness": 9})
        await hub.play("script.garden_show_breathing")
        with mock.patch.object(hub, "_send", side_effect=KeyError(poison)):
            with self.assertRaises(Exception):
                await hub.ask(["light.oak_1"])
        # The add-on's own log, in ways it does not write today.
        log = logging.getLogger("lampui.hub")
        log.warning("something odd: %s", poison)
        log.warning("%s and %d and %s", OSError(poison), 5, {"a": poison})
        log.error("broken %d", poison)
        try:
            raise ValueError(poison)
        except ValueError:
            log.exception("with its text")
        logging.getLogger(f"lampui.{HOST}").warning("odd name")
        # A state that is not one, and a connection that says strange things.
        hub.world.states["light.oak_1"]["state"] = poison
        hub.history.changed(hub.world, "light.oak_1")
        hub.history.connected(poison)
        hub.history.loaded(hub.world)
        text = bundle(hub)
        self.nothing_private(text)
        self.nothing_private(bundle(hub, names=True), names=True)
        self.assertIn("something odd: …", text)
        self.assertIn("chip other", text)
        self.assertIn("ESPHome not known", text)
        self.assertIn("delivery failed", text)
        self.nothing_private("\n".join(body for _, body in hub.history.events))            # not kept in the first place

    async def test_no_file_if_a_known_secret_is_in_it(self):
        """As if a line of the bundle had been written by mistake. Every secret that the add-on knows, in every part."""
        hub = planted()
        hub.history.add("stop")
        for secret in (KEY.hex(), OTHER_KEY.hex(":"), DEVICE, DOUBT.upper(), GONE, bytes.fromhex(JOINING)[::-1].hex(), MAC, MAC.replace(":", ""), IP, "tok-made-up-77", NORTH):
            for place in ("bridge_lines", "lamp_lines", "settings_lines", "now_lines", "event_lines"):
                with mock.patch.object(support, place, return_value=[f"x {secret}"]), self.assertRaises(support.Private):
                    bundle(hub)
            with mock.patch.object(support, "line", return_value=f"x {secret}"), self.assertRaises(support.Private) as caught:
                bundle(hub)
            self.assertNotIn(secret, str(caught.exception))
        self.assertIn("Summary", bundle(hub))

    def test_ordinary_values_of_sensors_are_no_secrets(self):
        """A bridge has other sensors too. If their values counted as secrets, there would be no file by accident."""
        hub = planted()
        with mock.patch.object(hub.world, "_sensor", lambda *_: ("12345678", None)):
            self.assertFalse(support.known_secrets(hub).inside("12345678"))
        with mock.patch.object(hub.world, "_sensor", lambda *_: ("0.0.0.0", None)):
            self.assertFalse(support.known_secrets(hub).inside("0.0.0.0"))

    def test_chip(self):
        for model, wanted in (("esp32-c6-devkitc-1", "ESP32-C6"), ("ESP32-S3-DevKitC", "ESP32-S3"), ("esp32dev", "ESP32"), ("esp32_c61", "ESP32-C61"), ("nodemcuv2 esp8266", "ESP8266"),
                              ("m5stack-porch-node", "other"), ("esp32-annas-house", "ESP32"), ("", "not known"), (None, "not known"), (5, "other")):
            self.assertEqual(support.chip(model), wanted)

    def test_names_only_if_asked(self):
        hub = planted()
        self.assertIn('Bridge 1 Lamp 1 "Oak 1": ', bundle(hub, names=True))
        self.assertIn('Bridge 1 "North bridge": ', bundle(hub, names=True))
        self.assertIn("The user has added the names", bundle(hub, names=True))
        self.assertNotIn("Driveway", bundle(hub, names=True))
        self.assertNotIn("left out as well", bundle(hub, names=True))
        self.assertIn("left out as well", bundle(hub))
        self.assertNotIn("Oak 1", bundle(hub))
        for name in ("yz " * 20 + MAC, f"At {IP}", f"a {WIFI}"):         # the first one is cut in the middle of the address
            hub.world.lamps["light.oak_1"]["name"] = name
            text = bundle(hub, names=True)
            self.assertIn("Bridge 1 Lamp 1 (name left out): ", text)
            self.nothing_private(text, names=True)
            self.assertNotIn("BE:28", text)
        hub.world.lamps["light.oak_1"].update(name=None, original_name=None)
        hub.world.states["light.oak_1"]["attributes"].pop("friendly_name", None)
        self.assertIn("Bridge 1 Lamp 1: ", bundle(hub, names=True))       # its entity ID is no name

    def test_names_of_lamps_and_bridges_only(self):
        """Rooms, networks, groups, shows and persons are not added with them."""
        hub = planted()
        group = next(i for i in hub.world.lamps if i != "light.oak_1")
        hub.store["kinds"][group] = "group"
        name = hub.world.lamps[group]["name"] = "Pergola"
        text = bundle(hub, names=True)
        self.assertIn("Group light 1: ", text)
        for word in (name, "Garden net", "Orchard", "Quince", "Plum", "Tinsel", *(str(a) for a in hub.world.areas.values()), *(str(s["name"]) for s in hub.world.shows() if s["script"])):
            self.assertNotIn(word, text)

    def test_contents(self):
        text = bundle(planted())
        for part in ("LinkaBLE Hub support bundle\n", f"add-on {version()}", "\nSummary\n", "\nBridges\n", "ESPHome 2026.12.2, built 2026-12-01, chip ESP32-C6",
                     "LinkaBLE Hub firmware version not known: the bridge does not tell", "\nLamps and lights\n", "type 43169 (Color and white)", "10 of 10 questions answered at Bridge 1", "Option show_script_prefix: set", "Saved networks: 2",
                     "Network 1: 1 lamp, mesh key saved: yes", "All times are UTC", "ESPHome log of the bridges", "\nEvents ("):
            self.assertIn(part, text)

    def test_without_home_assistant(self):
        hub = hubs.Hub(Store(), "garden")
        text = bundle(hub)
        self.assertIn("it knows no bridges and lamps", text)
        hub = planted()
        hub.history.world, hub.world = hub.world, None
        self.assertIn("as they were last", bundle(hub))

    def test_every_kind_of_event_has_words(self):
        labels = support.Labels(planted())
        events = {"start": ["0.2.0"], "stop": [], "clock": [-90], "skip": ["log", 5], "ha": [None, 1, 2], "bridge": [1, False], "link": [1, None], "silent": [1, 2],
                             "light": [[[1, [1, 2, 99]]], True, 5, "color", "NotReady", 5], "act": [1, "lamp_show_pick", [], 3, "ok", 5],
                  "effect": [1, [1, 2], "rg_color", 60, "ok", 5], "area": [1, 2, "NotReady", 5], "setting": [1, "restart", "ok", 5], "script": ["own", False, "ok", 1], "state": [99, [99], "gone", None, None],
                             "heard": [1, 300, [[1, 5, 4, -70, 1], [2, None, None, -60, 0]]], "info": [1, 2, 43169, "1.2"], "verdict": [1, 2, "no_answer"], "delivery": [1, 2, "failed", "no_reply", 3],
                             "linked": [1, 2, "no_answer"], "log": ["info", "hub", "x"], "error": ["/api/light", 503], "way": [1, None, 2, "first"], "same": [1, 2, False]}
        self.assertEqual(set(events), set(histories.GOOD))
        for what in ("name_by_user", "area_id", "restart"):
            self.assertIn("Bridge 1: ", support.line("setting", [1, what, "ok", 5], labels))
        self.assertLessEqual({"act", "effect", "area", "setting", "light"}, set(support.SKIPPED))
        for kind, values in events.items():
            self.assertTrue(histories.fits(kind, values), kind)
            self.assertGreater(len(support.line(kind, values, labels)), 10)
        self.assertEqual(support.line("heard", [1, 300, [[1, 5, 4, -70, 1], [2, None, None, -60, 0]]], labels), "Bridge 1 counted (lamp: answers of questions, signal): 1: 4 of 5 -70 dBm passed on 1; 2: -60 dBm")
        for action in BRIDGE_ACTIONS:
            self.assertIn(action, support.ACTS)
        self.assertEqual(set(histories.REASONS), set(support.REASONS))
        self.assertEqual(set(WHY), set(support.WAYS))
        self.assertEqual(set(histories.VERDICTS), set(support.VERDICTS))

    async def test_effects_and_areas(self):
        """An effect of the add-on by its fixed name. One that a light offers itself has a name of somebody else, and an area is a room."""
        hub = planted()
        hub.world.states["light.porch"]["attributes"]["effect_list"] = ["Hedge", "None"]
        await hub.start_effect(["light.oak_1", "light.oak_2"], "rg_color", 60, None)
        await hub.start_effect(["light.porch"], None, None, "Hedge")
        await hub.set_area(["light.oak_1"], next(iter(hub.world.areas)))
        with mock.patch.object(hub, "_send_area", side_effect=hubs.NotReady), self.assertRaises(hubs.NotReady):
            await hub.set_area(["light.oak_1"], None)
        text = bundle(hub)
        self.nothing_private(text)
        for part in ("Bridge 1: started an effect on Lamps 1, 2: Red and green (fade), speed 60: ok", "effect started by the add-on: Red and green (fade), speed 60", "an effect of its own runs", ", effect to ",
                     "Bridge 1 Lamp 1: the area in Home Assistant was set: ok", "the area in Home Assistant was set: Home Assistant did not take it", "4 commands (1 failed)"):
            self.assertIn(part, text)

    def test_what_a_newer_bridge_tells(self):
        """A lamp's number and a group's lamps, which the user has not typed."""
        hub = planted()
        name = hub.world.lamps["light.porch"]["name"] = "Pergola"
        for lamp, told in (("porch", {"group": "true", "light_ids": "1,2,3,33"}), ("oak_1", {"group": "false", "light_ids": "44"})):
            hub.world.lamps[f"light.{lamp}"]["unique_id"] = f"made-up-light-{lamp}"
            hub.on_event("esphome.fastcon_light_entity", {"device_id": hub.world.lamps[f"light.{lamp}"]["device_id"], "object_id": lamp, **told}, 5)
        hub.store["numbers"].pop("light.oak_1")
        text = bundle(hub, names=True)
        self.assertRegex(text, r"Group light \d: \w+, .*stands for Lamps 1-3, 33")
        self.assertIn('Bridge 1 Lamp 44 "Oak 1": ', text)
        self.assertNotIn(name, text)
        self.assertIn("groups: 2", text)

    def test_lamps_without_an_esp32(self):
        """The device of the add-on's own lights is no bridge."""
        def change(raw):
            raw["devices"].append({"id": "dev-own", "name": "Quince", "identifiers": [["mqtt", "linkable_hub_bluetooth"]]})
            raw["entities"].append({"entity_id": "light.own_oak", "platform": "mqtt", "device_id": "dev-own", "unique_id": "linkable_hub_bluetooth_garden_5", "original_name": "Oak"})
            raw["states"].append({**copy.deepcopy(raw["states"][0]), "entity_id": "light.own_oak", "state": "on"})
            raw["devices"].append({"id": "dev-own-2", "name": "Orchard"})
            raw["entities"].append({**raw["entities"][-1], "entity_id": "light.own_elm", "device_id": "dev-own-2", "unique_id": "linkable_hub_bluetooth_orchard_5", "original_name": "Elm"})
        hub = base.preview(change)
        self.assertIn("Option bluetooth: off", bundle(hub))
        hub.bluetooth = object()
        text = bundle(hub)
        self.nothing_private(text)
        for part in ("Now: 2 of 2 bridges online, 11 lights", ": 2 bridges, 11 lights", "  This computer's Bluetooth: online\n    1 light, without an ESP32\n", "This computer's Bluetooth Lamp 5: on", "This computer's Bluetooth, network 2 Lamp 5: ", "Option bluetooth: on"):
            self.assertIn(part, text)
        self.assertNotIn("Bridge 3", text)
        labels = support.Labels(hub)
        self.assertEqual([labels.bridge(n) for n in (999, 1000)], ["Bridge 3", "Bridge 4"])      # bridges that are gone

    def test_large_history(self):
        clock = Clock()
        hub = base.preview()
        hub.history = history = clock.history()
        history.loaded(hub.world)
        for n in range(26000):
            clock.pass_by(5)
            history.add("log", "info", "hub", f"line number {n} " + "wide " * 20)
        self.assertLessEqual(history.bytes, histories.MAX_BYTES)
        text, cut, notes = support.collect(hub, int(clock.wall) - 2 * 86400, int(clock.wall), False)()
        self.assertLessEqual(len(text.encode()), support.MAX_BUNDLE)
        self.assertGreater(len(text.encode()), support.MAX_BUNDLE * 0.9)
        self.assertGreater(cut, 0)
        self.assertIn(f"the oldest {cut} events of this time are left out", text)
        self.assertIn("line number 25999 ", text)
        self.assertIn("The history begins at", notes[0])
        self.assertEqual(text.count("Add-on log"), int(re.search(r"Events \((\d+)\)", text)[1]))

    def test_time_frame(self):
        clock = Clock()
        hub = base.preview()
        hub.history = history = clock.history()
        for n in range(10):
            history.add("log", "info", "hub", f"number {n}")
            clock.pass_by(60)
        at = int(clock.wall)
        text = support.collect(hub, at - 300, at - 120, False)()[0]
        self.assertEqual(re.findall(r"hub: number (\d)", text), ["5", "6", "7", "8"])
        self.assertEqual(support.collect(hub, at - 300, at, False)()[2], [])
        self.assertIn("The history begins at", support.collect(hub, at - 3000, at, False)()[2][0])
        self.assertIn("Nothing was kept of this time", support.collect(hub, at - 3000, at - 2000, False)()[2][0])


class Keeping(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.clock = pathlib.Path(folder.name), Clock()

    def head(self, folder):
        return json.loads((folder / "history.jsonl").read_text(encoding="utf-8").split("\n")[0])

    def lines(self):
        return [json.loads(line) for line in (self.folder / "history.jsonl").read_text(encoding="utf-8").splitlines()]

    def text(self):
        return "".join(f.read_text(encoding="utf-8") for f in self.folder.iterdir())

    def test_survives_a_restart(self):
        history = self.clock.history(self.folder)
        history.begin("0.2.0")
        history.loaded(base.preview().world)
        number = history.number(NORTH)
        self.clock.pass_by(100)
        history.end()
        history.end()                                                    # the server says it twice
        self.clock.pass_by(600)
        again = self.clock.history(self.folder)
        again.begin("0.2.0")
        again.end()
        self.assertEqual((kinds(again).count("start"), kinds(again).count("stop"), again.number(NORTH)), (2, 2, number))
        self.assertEqual(histories.pauses(again.copy()), [(int(self.clock.wall) - 600, int(self.clock.wall), True)])
        for path in self.folder.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        for word in ("oak", "Oak", "dev-", "north", "light."):
            self.assertNotIn(word, self.text())

    def test_nothing_else_can_be_kept(self):
        for event in (["start", "Oak 1"], ["log", "info", "hub", "a\nb"], ["state", 1, ["Oak"], "on", None, None], ["act", 1, "oak", [], None, "ok", 1], ["Oak"]):
            with self.assertRaises(ValueError):
                self.clock.history().add(*event)
        history = History()                                              # outside of the tests such a call is only left out
        history.refused(mock.Mock(canonical="/api/Oak"), 500)
        self.assertEqual(kinds(history), [])

    def test_the_list_of_numbers_differs_from_home_to_home(self):
        """Otherwise somebody could try likely names until one fits."""
        lists = []
        for folder in ("a", "b"):
            (self.folder / folder).mkdir()
            history = self.clock.history(self.folder / folder)
            history.number("light.oak_1")
            history.save()
            lists.append(self.head(self.folder / folder)["ids"])
        self.assertNotEqual(*lists)

    async def test_saved_now_and_then(self):
        hub = hubs.LiveHub(Store(), "", "", history=self.clock.history(self.folder))
        hub.history.add("stop")
        self.clock.pass_by(histories.SAVE_EVERY_S)
        real, threads = hub.history._write_new, []
        hub.history._write_new = lambda text: (threads.append(threading.current_thread()), real(text))
        with mock.patch("asyncio.sleep", side_effect=[None, asyncio.CancelledError]), self.assertRaises(asyncio.CancelledError):
            await hub._save_now_and_then()
        self.assertEqual(kinds(self.clock.history(self.folder)), ["stop"])
        self.assertNotIn(threading.main_thread(), threads)      # a slow card must not hold up the lamps
        self.assertEqual(len(threads), 1)

    def test_gaps_are_told(self):
        pauses = [(1000, 2000, True), (3000, 4000, False), (5000, 5002, True)]
        self.assertEqual(support.gaps(pauses, 2000, 3000, 0), [])
        self.assertEqual(support.gaps(pauses, 4100, 9000, 0), [])
        self.assertIn("did not run from", support.gaps(pauses, 1500, 1600, 0)[0])                 # nothing but the pause
        told = support.gaps(pauses, 0, 9000, 0)
        self.assertEqual([("did not run" in t, "without a warning" in t) for t in told], [(True, False), (False, True)])
        self.assertIn("nobody knows when", told[1])                      # a quiet home saves nothing for hours, so there is nothing to go by
        self.assertNotRegex(told[1], r"\d+ min")

    def test_power_cut_and_damage(self):
        history = self.clock.history(self.folder)
        history.begin("0.2.0")
        self.addCleanup(history.end)
        history.save()
        with open(self.folder / "history.jsonl", "ab") as file:
            file.write(b'[5,["log","info","hub","half')
        self.clock.pass_by(50)
        again = self.clock.history(self.folder)
        self.assertEqual(kinds(again), ["start"])
        again.add("stop")
        again.save()
        self.assertEqual(kinds(self.clock.history(self.folder)), ["start", "stop"])
        head = json.dumps(self.head(self.folder)).encode() + b"\n"
        (self.folder / "history.jsonl").write_bytes(head + b"\xff\x00[[[[" * 1000 + b'\n[1,["log","info","hub","\\n"]]\n[1,"start"]\n{}\n5\n[1,["nothing"]]\n[1,[["a"]]]\n[1,[]]\n')
        self.assertEqual(kinds(self.clock.history(self.folder)), [])

    def test_edited_file_cannot_bring_in_text(self):
        """Whoever changes the file gets nothing into the bundle but what could have been there anyway."""
        history = self.clock.history(self.folder)
        history.number(NORTH)
        history.save()
        at, head = int(self.clock.wall), json.dumps(self.head(self.folder))
        bad = [["start", "Oak 1"], ["log", "info", "Oak", "x"], ["log", "info", "hub", "a\nb"], ["error", "/api/Oak", 500], ["act", 1, "oak", [], None, "ok", 1], ["act", 1, "lamp_show_stop", [], None, "Oak", 1],
               ["state", 1, ["Oak"], "on", None, None], ["state", 1, [1], "Oak", None, None], ["bridge", True, True], ["bridge", 1, 1], ["info", 1, 1, 1, "Oak"], ["ha", "Oak", 1, 1], ["heard", 1, 1, [["Oak", 1, 1, 1, 1]]],
               ["light", [["Oak", [1]]], True, 1, None, "ok", 1], ["script", "Oak", True, "ok", 1], ["skip", "Oak", 1], ["clock", "Oak"], ["delivery", 1, 1, "failed", "Oak", 1], ["linked", 1, 1, "Oak"], ["verdict", 1, 1, "Oak"]]
        (self.folder / "history.jsonl").write_text(head + "\n" + "".join(json.dumps([at, e]) + "\n" for e in bad), encoding="utf-8")
        self.assertEqual(kinds(self.clock.history(self.folder)), [])

    def test_the_list_of_numbers_and_the_events_are_one_file(self):
        """So a power cut cannot leave the one without the other. A new number is in the file before the event that needs it."""
        history = self.clock.history(self.folder)
        history.add("bridge", history.number(NORTH), True)
        history.save()
        history.add("bridge", history.number(SOUTH), True)
        history.save()
        self.assertEqual([p.name for p in self.folder.iterdir()], ["history.jsonl"])
        raw = (self.folder / "history.jsonl").read_bytes()
        for upto in range(raw.index(b"\n") + 1, len(raw)):               # the power goes while the second part is written
            (self.folder / "history.jsonl").write_bytes(raw[:upto])
            again = self.clock.history(self.folder)
            self.assertEqual(again.number(NORTH), 1)
            had = len(again.events)
            again.add("stop")
            again.save()
            self.assertEqual(len(self.clock.history(self.folder).events), had + 1)      # the next line did not become a part of the broken one
            self.assertTrue(all(v[0] <= len(again.ids) for v in of_kind(again, "bridge")))
        for head in (b"", b"{}", b'{"salt": "x", "ids": []}', b'{"ids": []}', b"5"):
            (self.folder / "history.jsonl").write_bytes(head + raw[raw.index(b"\n"):])
            again = self.clock.history(self.folder)                      # without the list, old events would be told of the wrong lamps
            self.assertEqual((kinds(again), again.ids), ([], {}))

    def test_files_of_the_test_version_are_cleared(self):
        for name in ("history.old.jsonl", "history.ids.json", "saved.json"):
            (self.folder / name).write_text("{}", encoding="utf-8")
        self.clock.history(self.folder)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["saved.json"])

    def test_a_new_file_replaces_the_old_one_when_it_is_safe(self):
        history, done = self.clock.history(self.folder), []
        history.add("stop")
        with mock.patch("os.fsync", side_effect=lambda _: done.append("sync")), mock.patch("os.replace", side_effect=lambda *_: done.append("replace")):
            history.save()
        self.assertEqual(done, ["sync", "replace", "sync"])

    def test_nothing_in_the_file_is_older_than_it_may_be(self):
        """In a quiet home the file never gets large, so its size does not clear it."""
        history, writes, news, path = self.clock.history(self.folder), 0, 0, self.folder / "history.jsonl"
        history.begin("0.2.0")
        self.addCleanup(history.end)
        for n in range(8 * 24 * 6):                                      # 8 days, an event every 4 hours
            self.clock.pass_by(600)
            if n % 24 == 0:
                history.add("bridge", 1, True)
            write = history.tick()
            if write:
                old = path.stat().st_ino if path.exists() else None
                write()
                writes, news = writes + 1, news + (path.stat().st_ino != old)
            if path.exists():
                self.assertGreaterEqual(min([l[0] for l in self.lines()[1:]], default=1e12), int(self.clock.wall) - histories.KEEP_S - 1200)
        self.assertLess(writes, 8 * 24 / 4 + 20)
        self.assertLess(news, 8 * 24 / 8)
        self.assertGreaterEqual(len(history.events), histories.KEEP_S // (4 * 3600) - 1)              # memory has all of it
        self.clock.pass_by(histories.KEEP_S)                             # the add-on was off for long
        again = self.clock.history(self.folder)
        again.begin("0.2.0")
        self.addCleanup(again.end)
        self.assertEqual([l[1][0] for l in self.lines() if type(l) is list], ["start"])

    def test_writing_in_a_thread(self):
        """What happens while the card is slow is not lost, and a late write does not undo a newer one."""
        history = self.clock.history(self.folder)
        history.add("bridge", 1, True)
        self.clock.pass_by(histories.SAVE_EVERY_S)
        late = history.tick()
        history.add("bridge", 1, False)
        history.end()
        late()
        self.assertEqual([l[1][0] for l in self.lines()[1:]], ["bridge", "bridge", "stop"])
        history.add("bridge", 1, True)
        history.save()
        self.assertEqual([l[1][0] for l in self.lines()[1:]], ["bridge", "bridge", "stop", "bridge"])

    def test_loading_is_quick(self):
        at = int(self.clock.wall)
        events = [["clock", 60], ["start", "0.2.0"]] * 30000
        (self.folder / "history.jsonl").write_text('{"salt": "0123456789abcdef", "ids": []}\n' + "".join(json.dumps([at, e]) + "\n" for e in events), encoding="utf-8")
        begun = time.process_time()
        self.assertEqual(len(self.clock.history(self.folder).events), 60000)
        self.assertLess(time.process_time() - begun, 3)

    def test_bounded_on_disk_and_in_memory(self):
        history = self.clock.history(self.folder)
        saves, news = [], []
        real, history._write_new = history._write_new, lambda text: (news.append(len(text)), real(text))
        for n in range(30000):
            self.clock.pass_by(7)
            history.add("log", "info", "hub", "x" * 150)
            write = history.tick()
            if write:
                saves.append(1)
                write()
        size = sum(f.stat().st_size for f in self.folder.iterdir())
        self.assertLessEqual(size, histories.MAX_BYTES + 10_000)
        self.assertGreater(size, histories.MAX_BYTES * 0.4)
        self.assertLess(len(news), 20)                                                             # a new one has room for a while
        self.assertLessEqual(history.bytes, histories.MAX_BYTES)
        self.assertAlmostEqual(history.since, history.events[0][0], delta=10)
        self.assertLess(len(saves), 30000 * 7 / histories.SAVE_EVERY_S + 60)                       # an SD card likes few and large writes
        again = self.clock.history(self.folder)
        self.assertGreater(len(again.events), 5000)

    def test_age_and_what_is_covered(self):
        history = self.clock.history(self.folder)
        history.add("bridge", 1, True)
        self.clock.pass_by(histories.KEEP_S - 60)
        history.add("bridge", 1, False)
        self.assertEqual(len(history.events), 2)
        self.clock.pass_by(120)
        history.tick()()
        self.assertEqual(kinds(history), ["bridge"])
        self.assertEqual(history.since, int(self.clock.wall) - histories.KEEP_S - 60)              # quiet time after it is covered too
        self.assertEqual(len(self.clock.history(self.folder).events), 1)

    def test_the_clock_is_set(self):
        """A small computer without a battery starts in the past and gets the time from the network a little later."""
        real = self.clock.wall
        old = self.clock.history(self.folder)
        old.add("bridge", 1, True)
        old.save()
        self.clock.wall = real - 10_000_000
        history = self.clock.history(self.folder)
        history.begin("0.2.0")
        self.addCleanup(history.end)
        self.clock.pass_by(30)
        history.add("bridge", 1, False)
        self.clock.wall += 10_000_000
        self.clock.pass_by(30)
        history.add("bridge", 1, True)
        history.save()
        wanted = [int(real), int(real), int(real) + 30, int(real) + 60, int(real) + 60]
        self.assertEqual(kinds(history), ["bridge", "start", "bridge", "clock", "bridge"])
        for some in (history, self.clock.history(self.folder)):
            for at, want in zip([at for at, _ in some.events], wanted):
                self.assertAlmostEqual(at, want, delta=1)
        self.clock.wall -= 3600
        history.add("bridge", 1, False)
        self.assertEqual([at for at, _ in history.events][1:], sorted(at for at, _ in list(history.events)[1:]))
        self.assertTrue(history.hurry)                                   # the times in the file are wrong until it is written anew
        self.clock.pass_by(histories.SAVE_EVERY_S)
        history.tick()()
        self.assertEqual([at for at, _ in self.clock.history(self.folder).events], [at for at, _ in history.events])
        self.assertIn("The clock was set back by 60 min", support.line("clock", of_kind(history, "clock")[-1], support.Labels(base.preview())))

    def test_flood(self):
        history = self.clock.history()
        for _ in range(500):
            history.add("bridge", 1, True)
        self.assertEqual(len(history.events), histories.PER_MINUTE)
        self.clock.pass_by(60)
        history.tick()
        self.assertEqual(of_kind(history, "skip"), [["bridge", 500 - histories.PER_MINUTE]])

    def test_a_clock_that_jumps_about_is_bounded_too(self):
        history = self.clock.history()
        history.tick()
        for n in range(1000):
            self.clock.wall += 90 if n % 2 else -90
            self.clock.pass_by(0.01)
            history.add("bridge", 1, True)
        self.assertEqual((kinds(history).count("clock"), kinds(history).count("bridge")), (histories.PER_MINUTE, histories.PER_MINUTE))

    def test_disk_trouble_does_not_stop_anything(self):
        history = self.clock.history(self.folder / "not there")
        history.add("stop")
        with self.assertLogs("lampui.history", "WARNING") as logs:
            history.save()
            history.add("stop")
            history.save()
        self.assertEqual((len(logs.output), history.trouble), (1, True))
        self.assertNotIn(str(self.folder), logs.output[0])
        for _ in range(12000):
            self.clock.pass_by(2)
            history.add("log", "info", "hub", "x" * 150)
        with self.assertNoLogs("lampui.history"):
            history.save()
        self.assertLessEqual(history.waiting_bytes, histories.MAX_BYTES // 2)

    def test_trouble_with_the_history_stays_there(self):
        history = History()
        with mock.patch.object(history, "add", side_effect=KeyError):
            history.connected("2026.12.3")
            self.assertIsNone(history.loaded(base.preview().world))
            self.assertIsNone(history.heard("esphome.fastcon_link_stats", NORTH, 1, None))
        self.assertFalse(history.heard("esphome.fastcon_lamp_report", NORTH, 1, {"verdict": []}))

    def test_changes_together_are_one_event(self):
        history, hub = self.clock.history(), base.preview()
        history.loaded(hub.world)
        self.assertNotIn("state", kinds(history))                       # what was there at the start is no change
        for lamp in ("light.oak_1", "light.oak_2"):
            hub.world.states[lamp] = {**hub.world.states[lamp], "state": "off", "attributes": {}}
            history.changed(hub.world, lamp)
            history.changed(hub.world, lamp)
        history.close_open()
        self.assertEqual(of_kind(history, "state"), [[history.number(NORTH), sorted(history.number(f"light.oak_{n}") for n in (1, 2)), "off", None, None]])

    def test_counts_are_added_up(self):
        history = self.clock.history()

        def stats(asked, answered, rssi="-80/-70/-60"):
            history.heard("esphome.fastcon_link_stats", NORTH, 7, {"queries": str(asked), "answered": str(answered), "rssi": rssi})
        stats(100, 90)                                                   # since when? nobody knows
        stats(103, 92)
        stats(105, 93, "-")
        stats(2, 1)                                                      # the bridge has started again
        history.close_open()
        self.assertEqual(of_kind(history, "heard"), [[1, 0, [[7, 7, 4, -70, 0]]]])
        stats(2, 1)
        history.close_open()
        self.assertEqual(len(of_kind(history, "heard")), 1)

    def test_every_log_line_of_the_addon_is_fixed_text(self):
        """The handler keeps the sentence of a log line as it is. So no value may be a part of it: only "%s" and the like."""
        seen = 0
        for path in (base.HERE.parent.parent / "addon/lampui").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "LOG":
                    seen += 1
                    self.assertIsInstance(node.args[0], ast.Constant, f"{path.name}:{node.lineno}")
        self.assertGreater(seen, 15)

    def test_log_values(self):
        def text(msg, *args):
            return histories.log_text(logging.LogRecord("lampui.hub", 30, "", 1, msg, args, None))
        self.assertEqual(text("no connection (%s); every %g s", "ClientConnectorError", 5), "no connection (ClientConnectorError); every 5 s")
        self.assertEqual(text("%s: %s", "/api/light", "KeyError at post_light:12"), "…: KeyError at post_light:12")
        self.assertEqual(text("%s %s", "KeyError at Oak 1", "Oak"), "… …")
        self.assertEqual(text("%d", 2671427934), "%d")
        self.assertEqual(text("Home Assistant refused %s", "get_states"), "Home Assistant refused get_states")
        self.assertEqual(text("Bluetooth cannot be used: %s", "The Bluetooth adapter hci0 is switched off."), "Bluetooth cannot be used: The Bluetooth adapter hci0 is switched off.")
        self.assertEqual(text("Bluetooth cannot be used: %s", "The Bluetooth adapter Oak is switched off."), "Bluetooth cannot be used: …")

    def test_what_is_wrong_with_bluetooth_is_said(self):
        """Its fixed sentences are of no use as "…", so all of them are on the list."""
        seen = set()
        for name in ("bluetooth/bluez.py", "bluetooth_lamps.py"):
            for node in ast.walk(ast.parse((base.HERE.parent.parent / "addon/lampui" / name).read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in ("LinkError", "_say") and isinstance(node.args[0], ast.Constant) and node.args[0].value:
                    seen.add(node.args[0].value)
        seen = {t for t in seen if "padded" not in t}                     # only for a trial by hand
        self.assertGreater(len(seen), 8)
        self.assertLessEqual(seen, histories.LOG_WORDS)


class Pages(unittest.IsolatedAsyncioTestCase):
    HEAD = {"X-Lamp-Page": "1"}

    async def client(self, hub):
        port = unused_port()
        client = TestClient(TestServer(server.make_app(hub, port), port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def ask(self, client, **change):
        now = int(time.time() * 1000)
        data = {"from": now - 900_000, "to": now + 5000, "last": None, "names": False, **change}
        return await client.post("/api/support/bundle", json=data, headers=self.HEAD)

    async def test_the_download_is_what_was_shown(self):
        client = await self.client(planted())
        client.server.app[server.HUB].world.lamps["light.oak_1"]["name"] = "Caf\u00e9 \u4e2d"
        response = await self.ask(client, names=True)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        answer = await response.json()
        self.assertIn("Caf\u00e9 \u4e2d", answer["text"])
        file = await client.get(f"/api/support/file/{answer['ticket']}")
        self.assertEqual((file.status, (await file.read()).decode()), (200, answer["text"]))
        self.assertEqual(file.headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertRegex(file.headers["Content-Disposition"], r'^attachment; filename="linkable-hub-support-\d{4}-\d\d-\d\d-\d{4}\.txt"$')
        self.assertEqual((file.headers["Cache-Control"], file.headers["X-Content-Type-Options"]), ("no-store", "nosniff"))
        self.assertEqual((answer["bytes"], answer["cut"]), (len(answer["text"].encode()), 0))

    async def test_only_the_last_few_can_be_downloaded(self):
        client = await self.client(planted())
        tickets = [(await (await self.ask(client)).json())["ticket"] for _ in range(support.MAX_WAITING + 1)]
        status = [(await client.get(f"/api/support/file/{t}")).status for t in (*tickets, "nothing")]
        self.assertEqual(status, [404, *[200] * support.MAX_WAITING, 404])
        clock = Clock()
        waiting = support.Waiting(lambda: clock.run)
        waiting.put("t", b"a", "b")
        clock.pass_by(3599)
        self.assertEqual(waiting.get("t"), (b"a", "b"))
        clock.pass_by(1)
        self.assertEqual(waiting.get("t"), (None, None))
        for ticket, wanted in ((tickets[0], False), (tickets[-1], True), (5, False)):
            answer = await client.post("/api/support/there", json={"ticket": ticket}, headers=self.HEAD)
            self.assertEqual(await answer.json(), {"there": wanted})

    async def test_the_clock_of_the_addon_ends_the_time(self):
        """A phone may be minutes off, and a click on "Last hour" means now."""
        hub = planted()
        client = await self.client(hub)
        for off in (-4_000_000, 4_000_000):
            hub.history.add("bridge", 1, False)
            answer = await (await self.ask(client, last=900, **{"from": off, "to": off})).json()
            self.assertIn("Bridge 1: offline", answer["text"])
            self.assertIn("(15 min)", answer["text"])
            self.assertLess(abs(time.time() - datetime.strptime(re.search(r"Time .* to (.*) UTC", answer["text"])[1] + "+0000", "%Y-%m-%d %H:%M:%S%z").timestamp()), 5)

    async def test_a_secret_in_the_file_is_told(self):
        hub = planted()
        client = await self.client(hub)
        with mock.patch.object(support, "settings_lines", return_value=[KEY.hex()]), self.assertLogs("lampui.support", "ERROR") as logs:
            answer = await self.ask(client)
            with_names = (await (await self.ask(client, names=True)).json())["refused"]
        answer = await answer.json()
        self.assertEqual(list(answer), ["refused"])                      # no text, and nothing to download
        text = answer["refused"] + with_names
        self.assertIn("Not made", text)
        self.assertEqual(["without names" in t for t in (answer["refused"], with_names)], [False, True])
        self.assertNotIn(KEY.hex(), text + "".join(logs.output))

    async def test_a_large_bundle_does_not_hold_up_the_lamps(self):
        """60 lamps and three days. A Raspberry Pi is several times slower than the computer this runs on, so the limits are far below what a person notices."""
        hub = big_home()
        hub.history.clock, hub.history.steady, hub.history.offset = time.time, time.monotonic, None
        self.assertGreater(hub.history.bytes, histories.MAX_BYTES * 0.8)
        client = await self.client(hub)
        asyncio.get_running_loop().set_debug(False)

        async def once():
            stalls, done = [], False

            async def watch():
                while not done:
                    begun = time.perf_counter()
                    await asyncio.sleep(0.002)
                    stalls.append(time.perf_counter() - begun - 0.002)
            watching, now, begun = asyncio.create_task(watch()), int(time.time() * 1000), time.perf_counter()
            raw = await (await self.ask(client, **{"from": now - 3 * 86400_000, "to": now + 5000}, names=True)).read()
            took, done = time.perf_counter() - begun, True
            await watching
            return max(stalls), took, raw
        stall, took, raw = min([await once() for _ in range(3)])         # other programs run here too
        answer = json.loads(raw)
        print(f"\n  bundle of {answer['bytes'] / 1e6:.2f} MB, {answer['text'].count(chr(10))} lines: {took:.2f} s, longest stall {1000 * stall:.0f} ms")
        self.assertGreater(answer["bytes"], 1_000_000)
        self.assertLess(took, 2)
        self.assertLess(stall, 0.1)

    async def test_the_slow_part_is_in_a_thread_and_one_at_a_time(self):
        hub = planted()
        client, real, inside, most, threads = await self.client(hub), history_between, [], [], set()

        def slow(*args):
            inside.append(1)
            most.append(len(inside))
            threads.add(threading.current_thread())
            time.sleep(0.05)
            inside.pop()
            return real(*args)
        with mock.patch.object(histories, "between", slow):
            await asyncio.gather(*(self.ask(client) for _ in range(4)))
        self.assertEqual(most, [1] * 4)
        self.assertNotIn(threading.main_thread(), threads)

    async def test_bad_requests(self):
        client, now = await self.client(planted()), int(time.time() * 1000)
        for change in ({"from": "x"}, {"from": True}, {"to": None}, {"from": -1}, {"from": now + 9_000_000, "to": now + 9_900_000}, {"from": now, "to": now - 1}, {"last": 5}, {"last": True}, {"last": "900"}, {"names": 1}, {"more": 1}):
            self.assertEqual((await self.ask(client, **change)).status, 400, change)
        self.assertEqual((await client.post("/api/support/bundle", json={})).status, 403)

    def test_the_times_are_compared_before_they_are_rounded(self):
        for start, end in ((5000, 4999), (5001, 5001), (5999, 5001)):        # within a second, and across its edge
            with self.assertRaises(support.BadBundle):
                support.read_request({"from": start, "to": end, "last": None, "names": False}, 10)
        self.assertEqual(support.read_request({"from": 5001, "to": 5002, "last": None, "names": False}, 10), (5, 6, False))

    async def test_works_without_home_assistant(self):
        hub = hubs.Hub(Store())
        client = await self.client(hub)
        self.assertEqual((await self.ask(client)).status, 200)
        info = await (await client.post("/api/support/info", json={}, headers=self.HEAD)).json()
        self.assertEqual((info["days"], info["saved"]), (3, False))

    async def test_errors_of_the_page_are_kept_without_details(self):
        hub = planted()
        client = await self.client(hub)
        await client.post("/api/light", json={"Oak": 1}, headers=self.HEAD)
        await client.get("/api/Oak")
        await client.get("/api/support/file/Oak")
        self.assertEqual(of_kind(hub.history, "error"), [["/api/light", 400], ["/api/support/file", 404]])
        self.assertIn("The page got error 400 for /api/light", (await (await self.ask(client)).json())["text"])


class Live(unittest.IsolatedAsyncioTestCase):
    async def test_with_home_assistant(self):
        class WithVersion(base.FakeHomeAssistant):
            async def handler(self, request):
                real = web.WebSocketResponse.send_json

                async def send(ws, data, **more):
                    await real(ws, {**data, "ha_version": "2026.12.3"} if data.get("type") == "auth_ok" else data, **more)
                with mock.patch.object(web.WebSocketResponse, "send_json", send):
                    return await super().handler(request)
        fake, app = WithVersion(), web.Application()
        app.router.add_get("/ws", fake.handler)
        ha = TestServer(app)
        await ha.start_server()
        self.addAsyncCleanup(ha.close)
        with tempfile.TemporaryDirectory() as folder:
            hub = hubs.LiveHub(Store(), str(ha.make_url("/ws")), fake.TOKEN, "garden", history=History(folder))
            hub.retry_s, hub.history.strict = 0.05, True
            hub.store["numbers"]["light.oak_1"] = 1
            port = unused_port()
            client = TestClient(TestServer(server.make_app(hub, port), port=port))
            await client.start_server()
            await base.until(lambda: hub.world)
            self.assertIn("esphome.fastcon_delivery", fake.subscribed)
            await fake.fire("esphome.fastcon_delivery", {"device_id": NORTH, "light_id": "1", "event": "failed", "reason": "no_reply", "attempts": "4"})
            await fake.fire("esphome.bridge_link_result", {"device_id": NORTH, "light_id": "1", "result": "accepted"})
            state = copy.deepcopy(hub.world.states["light.oak_1"])
            await fake.fire("state_changed", {"entity_id": "light.oak_1", "new_state": {**state, "state": "off", "attributes": {}}})
            await base.until(lambda: hub.world.states["light.oak_1"]["state"] == "off")
            await hub.set_lights(["light.oak_1"], {"on": True})
            await fake.ws.close()
            await base.until(lambda: fake.sockets == 2 and hub.world)
            text = bundle(hub)
            await client.close()
            for part in ("Connected to Home Assistant 2026.12.3: 2 bridges, 9 lights", "Bridge 1 Lamp 1: delivery failed, no reply, tried 4 times", "Home Assistant shows Bridge 1 Lamp 1: off",
                         "Command on to Bridge 1 Lamp 1: ok", "Add-on log, warning, hub: no connection to Home Assistant (closed)"):
                self.assertIn(part, text)
            self.assertNotIn("accepted", text)
            saved = "".join(p.read_text(encoding="utf-8") for p in pathlib.Path(folder).iterdir())
            self.assertIn('["stop"]', saved)
            for word in ("oak", "Oak", "dev-", fake.TOKEN, "SECRET"):
                self.assertNotIn(word, saved + text)


if __name__ == "__main__":
    unittest.main()
