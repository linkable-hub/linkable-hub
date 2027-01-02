# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of the add-on without a browser: the allow-list, the guards, what the page is told, and the Home Assistant side."""
import asyncio
import base64
import copy
import hashlib
import json
import logging
import pathlib
import re
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "addon"))

import aiohttp                                                      # noqa: E402
from aiohttp import web                                             # noqa: E402
from aiohttp.test_utils import TestClient, TestServer, unused_port  # noqa: E402

from lampui import __main__ as start, hub as hubs, server, version, world              # noqa: E402
from lampui.calls import BRIDGE_ACTIONS, LIGHT_FIELDS, Allowed, Call, Refused, check, check_ask   # noqa: E402
from lampui.networks import Lamp                                      # noqa: E402
from lampui.store import Store, clean                                      # noqa: E402
from new_home import says_name                                        # noqa: E402

FIXTURE = json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))
NORTH, SOUTH = "dev-north", "dev-south"
logging.getLogger("lampui").setLevel(logging.INFO)
logging.getLogger("lampui").addHandler(logging.NullHandler())
logging.getLogger("lampui").propagate = False
for noisy in ("aiohttp.access", "asyncio"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


def preview(change=None):
    raw = copy.deepcopy(FIXTURE)
    if change:
        change(raw)
    return hubs.FixtureHub(Store(), raw, "garden")


def by_name(view, name):
    return next(l for l in view["lamps"] if l["name"] == name)


class AllowList(unittest.TestCase):
    def setUp(self):
        self.allowed = preview().world.allowed()

    def ok(self, *call):
        check(Call(*call), self.allowed)

    def no(self, *call):
        with self.assertRaises(Refused, msg=str(call)):
            check(Call(*call), self.allowed)

    def test_every_needed_call(self):
        self.ok("light", "turn_on", {"entity_id": ["light.oak_1"]})
        self.ok("light", "turn_on", {"entity_id": ["light.oak_1"], "brightness": 9, "rgb_color": [0, 0, 255]})
        self.ok("light", "turn_on", {"entity_id": ["light.oak_1", "light.oak_2"], "white": 200})
        self.ok("light", "turn_off", {"entity_id": ["light.oak_1"]})
        self.ok("esphome", "ble_bridge_north_fastcon_query_state", {"light_ids": [1], "kind": 0})
        self.ok("esphome", "ble_bridge_south_fastcon_lamp_info", {"light_ids": [1]})
        self.ok("esphome", "ble_bridge_north_fastcon_lamp_identify", {"light_ids": [1], "times": 3})
        self.ok("esphome", "ble_bridge_north_fastcon_link_stats", {"light_ids": [1]})
        self.ok("esphome", "ble_bridge_north_lamp_show_pick", {"show": 8, "hold_s": 20})
        self.ok("esphome", "ble_bridge_north_lamp_show_stop", {"hold_s": 0})
        self.ok("script", "turn_on", {"entity_id": "script.garden_show_breathing"})
        self.ok("script", "turn_on", {"entity_id": "script.garden_show_stop"})

    def test_every_other_action_of_the_bridges(self):
        """Whatever Home Assistant offers for a bridge, only the listed actions pass, with any data. Pairing: test_networks.py."""
        others = [s for s in self.allowed.services if not any(s.endswith("_" + a) for a in BRIDGE_ACTIONS)]
        self.assertGreaterEqual(len(others), 18)
        for word in ("lamp_raw", "set_key", "use_key", "forget_key", "lamp_config", "set_light_kvno", "stats_reset", "echo_probe"):
            self.assertTrue(any(s.endswith(word) for s in others), word)
        for service in others:
            for data in ({}, {"light_ids": [1]}, {"light_ids": [1], "kind": 0}, {"key": "00"}, {"show": 1, "hold_s": 1}):
                self.no("esphome", service, data)

    def test_every_action_named_in_the_repo(self):
        """The same for the actions the packages of this repo define today."""
        text = "".join(p.read_text(encoding="utf-8") for p in (HERE.parent.parent / "packages").glob("*.yaml"))
        names = set(re.findall(r"-\s*action:\s*([a-z0-9_]+)\s*$", text, re.M))
        # The fixture has the real names, of bridges whose firmware is older: without these.
        newer = {"fastcon_lamp_report", "fastcon_timers_read", "fastcon_timer_set", "fastcon_timer_clear", *(f"light_show_{a}" for a in ("start", "stop", "pause", "resume", "list")),
                 "fastcon_pairing_mode", "fastcon_offer_accept", "fastcon_offer_ignore", "fastcon_offer_forget_ignored", "fastcon_send_from", "fastcon_get_keys"}
        newer |= {f"fastcon_slot_{a}" for a in ("pair", "add", "rename", "set_type", "list", "remove")}
        self.assertEqual({s.partition("_north_")[2] or s.partition("_south_")[2] for s in FIXTURE["esphome_services"]} | newer,
                         names | {"lamp_show_pick", "lamp_show_stop"})
        self.assertIn("fastcon_query_state", names)
        self.assertIn("fastcon_set_key", names)
        services = frozenset(f"ble_bridge_{n}" for n in names)
        allowed = Allowed(frozenset(), frozenset({"ble_bridge"}), frozenset(), services)
        good = {"fastcon_query_state": {"light_ids": [1], "kind": 0}, "fastcon_lamp_info": {"light_ids": [1]},
                "fastcon_link_stats": {"light_ids": [1]}, "fastcon_lamp_identify": {"light_ids": [1], "times": 1},
                "lamp_show_pick": {"show": 1, "hold_s": 1}, "lamp_show_stop": {"hold_s": 1}, "light_show_stop": {}, "light_show_start": {"show": "calm", "seconds": 0, "light_ids": []},
                "light_show_pause": {}, "light_show_resume": {}, "light_show_list": {}, "fastcon_lamp_report": {"light_ids": []},
                "fastcon_effect": {"light_ids": [1], "preset": "rg_color", "steps_hex": "", "speed": 50, "jump": False},
                "fastcon_pair_device": {"light_id": 1, "seconds": 60, "device_id": "0" * 12, "force": False}, "fastcon_stop_pairing": {},
                "fastcon_clear_pairing": {}, "fastcon_delivery_cancel": {"light_ids": [1]}, "fastcon_send_from": {"light_id": 1, "from": "other"},
                "fastcon_pairing_mode": {"mode": "ask", "seconds": 0}, "fastcon_offer_accept": {"lamp": "0" * 12, "light_id": 1, "name": ""},
                "fastcon_offer_ignore": {"lamp": "0" * 12}, "fastcon_slot_remove": {"light_id": 1}, "fastcon_slot_list": {},
                "fastcon_slot_add": {"light_id": 1, "name": "Pond", "light_type": "rgbcw", "key_number": 1}}
        for name in names - set(good):
            for data in good.values():
                with self.assertRaises(Refused, msg=name):
                    check(Call("esphome", f"ble_bridge_{name}", data), allowed)

    def test_the_list_itself(self):
        """Whoever makes the list longer has to change this test too."""
        self.assertEqual(set(BRIDGE_ACTIONS), {"fastcon_query_state", "fastcon_lamp_info", "fastcon_lamp_identify", "fastcon_link_stats",
                                               "fastcon_lamp_report", "fastcon_effect", "lamp_show_pick", "lamp_show_stop", "light_show_stop",
                                               "lamp_show_pause", "lamp_show_resume", "lamp_show_list", "light_show_start", "light_show_pause", "light_show_resume", "light_show_list",
                                               "fastcon_pair_device", "fastcon_stop_pairing", "fastcon_clear_pairing", "fastcon_delivery_cancel", "fastcon_send_from",
                                               "fastcon_pairing_mode", "fastcon_offer_accept", "fastcon_offer_ignore", "fastcon_slot_pair", "fastcon_slot_remove", "fastcon_slot_add", "fastcon_slot_list"})
        self.assertEqual(set(LIGHT_FIELDS), {"brightness", "white", "color_temp_kelvin", "rgb_color"})

    def test_only_what_exists(self):
        """A bridge without the action does not get the call, even if the action is on the list."""
        allowed = Allowed(frozenset(), frozenset({"ble_bridge"}), frozenset(), frozenset({"ble_bridge_fastcon_link_stats"}))
        check(Call("esphome", "ble_bridge_fastcon_link_stats", {"light_ids": [1]}), allowed)
        with self.assertRaises(Refused):
            check(Call("esphome", "ble_bridge_fastcon_lamp_info", {"light_ids": [1]}), allowed)

    def test_limits_of_numbers(self):
        blink, pick, stop = (f"ble_bridge_north_{a}" for a in ("fastcon_lamp_identify", "lamp_show_pick", "lamp_show_stop"))
        for times, good in ((0, False), (1, True), (5, True), (6, False), (True, False), ("3", False)):
            (self.ok if good else self.no)("esphome", blink, {"light_ids": [1], "times": times})
        for hold, good in ((-1, False), (0, True), (60, True), (61, False), (1.5, False)):
            (self.ok if good else self.no)("esphome", stop, {"hold_s": hold})
            (self.ok if good else self.no)("esphome", pick, {"show": 0, "hold_s": hold})

    def test_only_show_scripts_can_be_ended(self):
        self.ok("script", "turn_off", {"entity_id": "script.garden_show_breathing"})
        for script in ("script.garden_show_stop", "script.open_garage", "script.garden_disco_restore", "all", ["script.garden_show_breathing"]):
            self.no("script", "turn_off", {"entity_id": script})
        self.no("script", "turn_off", {})
        self.no("script", "toggle", {"entity_id": "script.garden_show_breathing"})

    def test_other_domains(self):
        for call in (("homeassistant", "restart", {}), ("switch", "turn_on", {"entity_id": "switch.north_restart"}),
                     ("button", "press", {"entity_id": "button.reset"}), ("update", "install", {}), ("hassio", "addon_start", {}),
                     ("esphome", "other_device_open", {}), ("shell_command", "x", {}), ("mqtt", "publish", {}), ("", "", {})):
            self.no(*call)

    def test_lights(self):
        one = ["light.oak_1"]
        for data in ({}, {"entity_id": []}, {"entity_id": "light.oak_1"}, {"entity_id": "all"}, {"entity_id": ["all"]}, {"entity_id": ["light.kitchen"]},
                     {"entity_id": one, "effect": "x"}, {"entity_id": one, "brightness": 0}, {"entity_id": one, "brightness": True},
                     {"entity_id": one, "brightness": 256}, {"entity_id": one, "rgb_color": [0, 0]}, {"entity_id": one, "rgb_color": [0, 0, 1.5]},
                     {"entity_id": one, "white": 5, "rgb_color": [1, 1, 1]}, {"entity_id": one, "white": 5, "brightness": 5},
                     {"entity_id": one, "area_id": "garden"}, {"entity_id": [["light.oak_1"]]}):
            self.no("light", "turn_on", data)
        self.no("light", "toggle", {"entity_id": one})
        self.no("light", "turn_off", {"entity_id": one, "transition": 1})

    def test_action_fields(self):
        query = "ble_bridge_north_fastcon_query_state"
        for data in ({"light_ids": [], "kind": 0}, {"light_ids": [0], "kind": 0}, {"light_ids": [256], "kind": 0}, {"light_ids": [1, 1], "kind": 0},
                     {"light_ids": ["1"], "kind": 0}, {"light_ids": list(range(1, 10)), "kind": 0}, {"light_ids": [1]}, {"light_ids": [1], "kind": 1},
                     {"light_ids": [1], "kind": False}, {"light_ids": [1], "kind": 0, "x": 1}):
            self.no("esphome", query, data)
        self.no("esphome", "ble_bridge_north_lamp_show_pick", {"show": 9, "hold_s": 20})
        self.no("esphome", "elsewhere_fastcon_query_state", {"light_ids": [1], "kind": 0})

    def test_scripts(self):
        for script in ("script.open_garage", "script.garden_disco_restore", "script.garden_show_unknown", ["script.garden_show_breathing"], "all"):
            self.no("script", "turn_on", {"entity_id": script})
        self.no("script", "garden_show_breathing", {})
        self.no("script", "turn_on", {"entity_id": "script.garden_show_breathing", "variables": {}})
        self.no("script", "reload", {})

    def test_the_hub_has_one_way_out(self):
        async def run():
            hub = preview()
            with self.assertRaises(Refused):
                await hub.call(Call("esphome", "ble_bridge_north_fastcon_set_key", {"key": "00"}))
            self.assertEqual(hub.sent, [])
        asyncio.run(run())
        source = (HERE.parent.parent / "addon/lampui/hub.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("self._send("), 1)
        self.assertEqual(source.count("self._ask_keys("), 1)                    # and one that brings an answer back: ask_keys()
        self.assertEqual((source.count('"call_service"'), source.count("return_response=True")), (2, 1))

    def test_only_one_action_answers(self):
        """And only for the bridge that is being asked right now."""
        keys = "ble_bridge_north_fastcon_get_keys"
        there = replace(self.allowed, services=self.allowed.services | {keys, "ble_bridge_south_fastcon_get_keys"})
        asking = replace(there, ask="ble_bridge_north")
        check_ask(Call("esphome", keys, {}), asking)
        for call, allowed in ((Call("esphome", keys, {}), there), (Call("esphome", keys, {}), replace(self.allowed, ask="ble_bridge_north")),
                              (Call("esphome", keys, {}), replace(asking, prefixes=())),
                              (Call("esphome", "ble_bridge_south_fastcon_get_keys", {}), asking), (Call("esphome", keys, {"x": 1}), asking), (Call("esphome", keys, None), asking),
                              (Call("script", keys, {}), asking), (Call("esphome", "ble_bridge_north_fastcon_link_stats", {}), asking),
                              (Call("light", "turn_on", {"entity_id": ["light.oak_1"]}), asking)):
            with self.assertRaises(Refused, msg=str(call)):
                check_ask(call, allowed)
        for allowed in (there, asking):                                    # not without its answer either
            with self.assertRaises(Refused):
                check(Call("esphome", keys, {}), allowed)


class View(unittest.TestCase):
    def setUp(self):
        self.hub = preview()
        self.view = self.hub.view()

    def test_only_lights_of_bridges(self):
        names = {l["name"] for l in self.view["lamps"]}
        self.assertEqual(len(names), 9)
        self.assertNotIn("Kitchen", names)
        self.assertEqual({b["name"] for b in self.view["bridges"]}, {"North bridge", "BLE Bridge South"})

    def test_nothing_secret_is_told(self):
        text = re.sub(r"\b\d{13}\b", "", json.dumps(self.view))           # a time may have any digits
        for word in ("SECRET", "4711", "FINGERPRINT", "key ring", "pairing"):
            self.assertNotIn(word, text)

    def test_types_from_pairing_come_without_the_device_id(self):
        """An ID may look like a type: only the type may come out."""
        self.assertEqual(self.hub.world.pairing_types(NORTH), {1: 43169, 2: 43168})
        self.assertEqual((by_name(self.view, "Oak 2")["about"]["type"], by_name(self.view, "Oak 2")["about"]["typeText"]), (43168, "Color"))

    def test_unknown_stays_unknown(self):
        lamp = by_name(self.view, "Porch")
        self.assertIsNone(lamp["number"])
        self.assertIsNone(lamp["rssi"])
        self.assertIsNone(lamp["heardAt"])
        self.assertEqual(lamp["askProblem"], "number")
        self.assertEqual(by_name(self.view, "Relay lamp")["status"], "unknown")
        self.assertIsNone(by_name(self.view, "Relay lamp")["shown"])
        self.assertIsNone(self.view["bridges"][1]["wifi"])

    def test_area_of_the_light_or_else_of_its_device(self):
        self.assertIsNone(by_name(self.view, "Relay lamp")["area"])                        # neither has one
        self.assertEqual(self.view["areas"], ["Driveway", "Garden"])                       # in use; the shed is only the bridge's
        self.hub.world.lamps["light.porch"]["area_id"] = None
        view = self.hub.view()
        self.assertEqual([(by_name(view, n)["area"], by_name(view, n)["areaOwn"]) for n in ("Porch", "Oak 1")], [("Shed", False), ("Garden", True)])
        self.assertEqual([a["name"] for a in view["allAreas"]], ["Driveway", "Garden", "Shed"])

    def test_signals(self):
        lamp = by_name(self.view, "Oak 1")
        self.assertEqual([s["rssi"] for s in lamp["signals"]], [[-60, -52, -49], [-90, -84, -80]])
        self.assertEqual([(s["answered"], s["queries"]) for s in lamp["signals"]], [(10, 10), (6, 10)])
        self.assertEqual(lamp["rssi"], -52)

    def test_states(self):
        self.assertEqual(by_name(self.view, "Oak 2")["said"]["color"], {"rgb": [0, 0, 255]})
        self.assertEqual(by_name(self.view, "Oak 2")["status"], "reported")
        self.assertEqual(by_name(self.view, "Oak 10")["status"], "no_answer")
        self.assertEqual(by_name(self.view, "Porch")["status"], "unconfirmed")
        self.assertEqual(by_name(self.view, "Hedge")["reach"], "unavailable")

    def test_bridges(self):
        north = self.view["bridges"][0]
        self.assertEqual((north["wifi"], north["link"]["up"], north["link"]["rssi"], north["link"]["to"]), (-58, True, -71, "BLE Bridge South"))
        self.assertEqual(north["esphome"], "2026.12.2")
        self.assertIsNotNone(north["built"])

    def test_shows(self):
        shows = {s["key"]: s for s in self.view["shows"]}
        self.assertEqual(set(shows), {"main", "breathing", "flashes", "sparkle", "roll_call"})
        self.assertEqual(shows["sparkle"]["text"], "Single lamps light up for a moment.")
        self.assertEqual(shows["breathing"]["length"], {"s": 30, "by": "last", "untilStopped": False})
        self.assertEqual((shows["breathing"]["name"], shows["breathing"]["text"]), ("Garden show: Breathing", None))    # its own words only

    def test_a_script_is_never_called_something_else(self):
        """A wrong prefix may find scripts that have nothing to do with lamps."""
        def rename(raw):
            for state in raw["states"]:
                if state["entity_id"] == "script.garden_show_breathing":
                    state["attributes"]["friendly_name"] = "Empty the pool"
        show = next(s for s in preview(rename).view()["shows"] if s["key"] == "breathing")
        self.assertEqual((show["name"], show["text"]), ("Empty the pool", None))

    def test_shows_of_the_bridge_without_scripts(self):
        hub = preview()
        hub.world.show_prefix = ""
        self.assertEqual(hub.view()["showsBy"], "bridge")
        self.assertEqual([s["key"] for s in hub.view()["shows"]],
                         ["main", "breathing", "chases", "laps", "gradients", "dice", "colors", "flashes", "rainbows"])

    def test_groups_are_not_in_the_order(self):
        self.assertNotIn("light.all_oaks", self.view["order"])
        self.assertEqual(by_name(self.view, "All oaks")["askProblem"], "group")

    def test_state_reply(self):
        self.assertEqual(world.decode_state("7FFF00000000"), {"on": True, "brightness": 255, "color": {"rgb": [0, 0, 255]}})
        self.assertEqual(world.decode_state("000000000000"), {"on": False, "brightness": None, "color": None})
        self.assertEqual(world.decode_state("40000000FFFF")["color"], {"white": True})
        self.assertEqual(world.decode_state("400000000000"), {"on": True, "brightness": 129, "color": None})       # no color, and not white either
        for bad in (None, "", "zz", "FF0000000000", "7F", 5):
            self.assertIsNone(world.decode_state(bad))

    def test_status_after_a_command(self):
        oak = "light.oak_2"

        def status(asked, said, shown, shown_at=1000, heard=None, silent=None, question=None, now=100_000, **more):
            return world.World._status(shown, shown_at, asked, said, heard, silent, question, now, **more)
        red = {"on": True, "brightness": 100, "color": {"rgb": [255, 0, 0]}}
        off = {"on": False, "brightness": None, "color": None}
        self.assertEqual(status({**red, "at": 1000}, None, red), "sent")
        self.assertEqual(status({**red, "at": 1000}, {**red, "at": 2000}, red), "confirmed")
        self.assertEqual(status({**red, "at": 1000}, {**off, "at": 2000}, red), "different")
        for near, verdict in ((4, "confirmed"), (10, "different")):                 # as strict as the bridge
            self.assertEqual(status({**red, "at": 1000}, {**red, "color": {"rgb": [255, near, 0]}, "at": 2000}, red), verdict)
        for level, verdict in ((104, "confirmed"), (107, "different")):             # 2 and 3 of 127 steps from 100
            self.assertEqual(status({**red, "at": 1000}, {**red, "brightness": level, "at": 2000}, red), verdict)
        white = {**red, "color": {"white": True}}
        self.assertEqual(status({**white, "at": 1000}, {**white, "color": None, "at": 2000}, white), "sent")       # no color, but no white either
        self.assertEqual(status({**red, "at": 1000}, None, off, shown_at=90_000), "unconfirmed")     # changed elsewhere since
        # Only what was asked for on the page and still counts may be called "what you asked for".
        holds = world.World._holds
        for verdict in ("confirmed", "different"):
            self.assertIs(holds({**red, "at": 1000}, red, 1000, verdict, {**(red if verdict == "confirmed" else off), "at": 2000}), True)
            self.assertIs(holds({**red, "at": 1000}, off, 1500, verdict, {**(red if verdict == "confirmed" else off), "at": 2000}), True)      # Home Assistant needs a moment
            for asked, shown, at in ((None, red, 1000), ({**red, "at": 1000}, off, 90_000), ({**red, "at": 1000}, None, None)):
                self.assertIs(holds(asked, shown, at, verdict, {**off, "at": 95_000}), False)
        self.assertIs(holds({**red, "at": 1000}, red, 90_000, "confirmed", None), True)
        self.assertIs(holds({**red, "at": 1000}, {**red, "color": None}, 90_000, "confirmed", None), True)     # no color to compare is no other color
        # Only "on" was asked for, and Home Assistant set a color since. That the lamp has another one is no news about "on".
        on, blue = {"on": True, "at": 1000}, {"on": True, "brightness": 26, "color": {"rgb": [0, 0, 255]}}
        self.assertIs(holds(on, blue, 90_000, "different", {**red, "at": 95_000}), False)
        self.assertIs(holds(on, blue, 90_000, "different", None), False)
        self.assertIs(holds(on, blue, 90_000, "different", {**off, "at": 95_000}), True)            # but off is
        self.assertIs(holds(on, blue, 90_000, "different", {**off, "at": 50_000}), False)           # not if it was off before the color came
        # Nothing came since the request: the same. Only an answer that contradicts it is about what was asked for.
        for said, about in (({**red, "at": 2000}, False), ({**off, "at": 2000}, True), ({**off, "at": 500}, False), (None, False)):
            self.assertIs(holds(on, blue, 1000, "different", said), about)
        self.assertIs(holds({**red, "at": 1000}, red, 1000, "different", {**red, "color": None, "at": 2000}), False)     # nothing to compare
        self.assertIs(holds(on, blue, 90_000, "confirmed", {**blue, "at": 95_000}), True)
        self.assertEqual(status(None, None, red, question=99_000), "asking")
        self.assertEqual(status(None, None, red, question=50_000), "unheard")                       # nobody says that a bridge listened
        self.assertEqual(status(None, None, red, question=50_000, listens=True), "no_answer")
        self.assertEqual(status(None, None, red, question=50_000, silent=58_000), "no_answer")
        self.assertEqual(status(None, None, red, question=50_000, silent=40_000, heard=45_000), "unheard")
        self.assertEqual(status(None, None, red, silent=40_000, heard=45_000), "unconfirmed")
        self.assertEqual(status({**red, "at": 60_000}, None, red, question=50_000, silent=55_000), "sent")
        self.assertEqual(status(None, None, red, question=50_000, heard=51_000), "answered")
        self.assertEqual(status(None, None, None), "unknown")
        # The bridge has started again (known: False) and has not heard the lamp since. Heard or commanded later: that counts.
        new = {"verdict": "unknown", "at": 90_000, "known": False}
        self.assertEqual(status(None, None, off, report=new), "not_heard")
        self.assertEqual(status(None, None, off, report={**new, "at": 90_000, "verdict": "different"}), "different")
        self.assertEqual(status(None, None, off, report={k: v for k, v in new.items() if k != "known"}), "unconfirmed")
        self.assertNotEqual(status(None, None, off, heard=95_000, report=new), "not_heard")
        self.assertNotEqual(status({**red, "at": 95_000}, None, red, report=new), "not_heard")
        self.assertIn(oak, self.hub.world.lamps)

    def test_differs_from_what(self):
        """Asked on the page: only "on". Home Assistant then sets blue, and the lamp answers that it is red: that is not what its bridge expects."""
        hub = preview()
        hub.store["asked"]["light.oak_1"] = {"on": True, "at": 1_000_000}
        state = hub.world.states["light.oak_1"]
        state.update(state="on", last_updated="1970-01-01T00:20:00+00:00")                  # 1200 s
        state["attributes"].update(brightness=26, rgb_color=[0, 0, 255], color_mode="rgb")
        hub.store["reports"][f"{NORTH}/1"] = {"verdict": "different", "at": 1_300_000, "heardAt": 1_300_000, "signal": None, "best": None, "by": "this", "known": True}
        for answer, holds in (({"on": True, "brightness": 255, "color": {"rgb": [255, 0, 0]}}, False), ({"on": False, "brightness": None, "color": None}, True)):
            hub.store["replies"]["light.oak_1"] = {**answer, "at": 1_300_000}
            lamp = by_name(hub.view(1_301_000), "Oak 1")
            self.assertEqual((lamp["status"], lamp["askedHolds"]), ("different", holds))
            state["last_updated"] = "1970-01-01T00:16:40+00:00"                             # nothing changed since the request: no difference
            lamp = by_name(hub.view(1_301_000), "Oak 1")
            self.assertEqual((lamp["status"], lamp["askedHolds"]), ("different", holds))
            state["last_updated"] = "1970-01-01T00:20:00+00:00"

    def test_no_answer_needs_a_bridge_that_listened(self):
        """Porch was asked and nothing came. Most bridges ask and do not listen, and then that says nothing."""
        def told(bridge, queries, answered, at, ago=-1):
            hub.on_event("esphome.fastcon_link_stats", {"device_id": bridge, "light_id": "1", "queries": str(queries), "answered": str(answered), "last_heard_ms": str(ago)}, at)

        def status(at):
            return by_name(hub.view(at), "Oak 1")["status"]
        hub = preview()
        hub.store.data.update(stats={}, replies={}, asked={}, reports={})
        told(NORTH, 5, 4, 1_000_000)
        told(SOUTH, 5, 4, 1_000_000)
        hub.asking["light.oak_1"] = 2_000_000
        self.assertEqual(status(2_001_000), "asking")
        told(NORTH, 5, 4, 2_010_000)                                         # the question is not in its count
        self.assertEqual(status(2_020_000), "unheard")
        told(NORTH, 6, 4, 2_030_000)
        self.assertEqual(status(2_031_000), "no_answer")
        self.assertEqual(by_name(hub.view(2_031_000), "Oak 1")["missed"], 1)
        told(NORTH, 6, 4, 2_040_000)                                         # that stays until something is heard
        self.assertEqual(status(2_041_000), "no_answer")
        told(NORTH, 8, 4, 2_045_000)
        self.assertEqual(by_name(hub.view(2_046_000), "Oak 1")["missed"], 3)
        told(NORTH, 9, 5, 2_050_000, ago=1000)
        self.assertEqual((status(2_051_000), by_name(hub.view(2_051_000), "Oak 1")["missed"]), ("answered", 0))
        told(SOUTH, 7, 4, 2_052_000)                                         # that one is too far away
        hub.asking.clear()
        self.assertEqual(status(2_053_000), "unconfirmed")
        told(NORTH, 1, 0, 9_000_000)                                         # it was restarted and counts from 0
        self.assertEqual(status(9_001_000), "no_answer")
        self.assertEqual(hub.store.data["stats"], clean(json.loads(json.dumps(hub.store.data)))[0]["stats"])

    def test_events_from_the_air(self):
        """Odd values change nothing and break nothing."""
        before = json.dumps(self.hub.store.data)
        for data in ({}, {"device_id": "other", "light_id": "1"}, {"device_id": NORTH, "light_id": "0"}, {"device_id": NORTH, "light_id": "nan"},
                     {"device_id": NORTH, "light_id": "999"}, {"device_id": NORTH, "light_id": None}, {"device_id": NORTH, "light_id": ["1"]},
                     {"device_id": [NORTH], "light_id": "1", "light": "1"}, {"device_id": {}, "light_id": "1", "light": "1"}, [NORTH], None):
            for kind in ("esphome.fastcon_link_stats", "esphome.fastcon_lamp_info", "esphome.bridge_link_reply"):
                self.hub.on_event(kind, data, 5)
        self.assertEqual(json.dumps(self.hub.store.data), before)
        self.hub.on_event("esphome.bridge_link_reply", {"device_id": NORTH, "light_id": "1", "kind": "0", "data": "00" * 6, "strong": "false"}, 5)
        self.assertNotIn("light.oak_1", self.hub.store["replies"])

    def test_which_bridges_are_linked(self):
        hub = preview()
        self.assertEqual(hub.world.network(NORTH), [NORTH, SOUTH])

        def four(raw):
            for other, copy_of in (("dev-east", NORTH), ("dev-west", SOUTH)):
                device = next(d for d in raw["devices"] if d["id"] == copy_of)
                raw["devices"].append({**device, "id": other, "name": other, "name_by_user": None})
                raw["entities"].append({"entity_id": f"binary_sensor.{other}", "original_name": "Bridge link", "name": None, "device_id": other,
                                        "area_id": None, "platform": "esphome", "disabled_by": None})
        hub = preview(four)
        for bridge in hub.world.bridges:
            self.assertEqual(hub.world.network(bridge), [bridge])
        self.assertTrue(all(b["link"]["to"] is None for b in hub.view()["bridges"]))
        # The same lamp number in the other pair is another lamp.
        hub.world.lamps["light.step"]["device_id"] = "dev-east"
        self.assertFalse(hub.world.number_taken("light.step", 1, hub.store))

        def two_primaries(raw):
            raw["esphome_services"] = {k.replace("bridge_link_wifi_pause", "bridge_link_query"): v for k, v in raw["esphome_services"].items()}
        self.assertEqual(preview(two_primaries).world.network(NORTH), [NORTH])

    def test_why_a_lamp_cannot_be_reached(self):
        hub = preview()
        del hub.world.states["light.step"]
        self.assertEqual(by_name(hub.view(), FIXTURE["entities"][5]["original_name"])["reach"], "missing")
        for entity in FIXTURE["entities"]:
            if entity["device_id"] == SOUTH and entity["entity_id"] in hub.world.states:
                hub.world.states[entity["entity_id"]]["state"] = "unavailable"
        self.assertEqual(by_name(hub.view(), "Hedge")["reach"], "offline")
        self.assertEqual(by_name(hub.view(), "Oak 1")["reach"], "ok")

    def test_odd_attributes_do_not_break_the_page(self):
        odd = [("rgb_color", [None, 1, 2]), ("rgb_color", 5), ("rgb_color", ["x", "y", "z"]), ("brightness", "bright"), ("brightness", float("nan")),
               ("brightness", 1e300), ("supported_color_modes", 7), ("supported_color_modes", [["rgb"], None]), ("color_mode", ["rgb"]),
               ("friendly_name", {"a": 1}), ("min_color_temp_kelvin", "x")]
        for name, value in odd:
            hub = preview()
            hub.world.states["light.oak_1"]["attributes"][name] = value
            view = hub.view()
            json.dumps(view, allow_nan=False)
            self.assertEqual((len(view["lamps"]), by_name(view, "Oak 2")["status"]), (9, "reported"), (name, value))
            self.assertEqual(by_name(view, "Oak 1")["number"], 1)            # only the odd value is lost

    def test_one_broken_lamp_or_bridge_costs_only_itself(self):
        hub = preview()
        real = hub.world.lamp_view
        with mock.patch.object(hub.world, "lamp_view", lambda i, *a: [][0] if i == "light.oak_1" else real(i, *a)), \
                mock.patch.object(hub.world, "bridge_view", side_effect=TypeError):
            view = hub.view()
        self.assertEqual((len(view["lamps"]), len(view["bridges"])), (9, 2))
        self.assertEqual({frozenset(l) for l in view["lamps"]}, {frozenset(l) for l in self.view["lamps"]})        # the same fields
        self.assertEqual({frozenset(b) for b in view["bridges"]}, {frozenset(b) for b in self.view["bridges"]})

    def test_choice_of_actions_when_the_name_does_not_match(self):
        def rename(raw):
            raw["devices"][0]["name"] = "Something else"
        hub = preview(rename)
        bridge = hub.view()["bridges"][0]
        self.assertIsNone(bridge["actions"])
        self.assertEqual(bridge["freeActions"], ["ble_bridge_north"])


class Web(unittest.IsolatedAsyncioTestCase):
    HEAD = {"X-Lamp-Page": "1"}

    async def client(self, hub, preview_mode=True, **kwargs):
        port = unused_port()
        client = TestClient(TestServer(server.make_app(hub, port if preview_mode else None), port=port, **kwargs))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def post(self, client, path, data, **kwargs):
        return await client.post(f"/api/{path}", json=data, headers=kwargs.pop("headers", self.HEAD), **kwargs)

    async def test_only_the_ingress_proxy(self):
        client = await self.client(preview(), preview_mode=False)
        for path in ("/", "/app.js", "/api/state", "/nothing"):
            answer = await client.get(path, headers={"X-Forwarded-For": server.INGRESS_PROXY, "X-Real-IP": server.INGRESS_PROXY,
                                                     "X-Ingress-Path": "/x"})
            self.assertEqual(answer.status, 403, path)
            self.assertNotIn("Oak", await answer.text())
        self.assertEqual((await self.post(client, "light", {})).status, 403)
        with mock.patch.object(server, "INGRESS_PROXY", "127.0.0.1"):       # as if this computer were the proxy
            self.assertEqual((await client.get("/api/state")).status, 200)

    async def test_preview_only_under_its_own_name(self):
        client = await self.client(preview())
        self.assertEqual((await client.get("/api/state")).status, 200)
        self.assertEqual((await client.get("/api/state", headers={"Host": f"evil.example:{client.port}"})).status, 403)

    async def test_other_pages_cannot_send(self):
        hub = preview()
        client = await self.client(hub)
        good = json.dumps({"lamps": ["light.oak_1"], "change": {"on": True}})
        for headers in ({}, {"Content-Type": "application/json"}, {"Content-Type": "text/plain", **self.HEAD},
                        {"Content-Type": "application/x-www-form-urlencoded", **self.HEAD},
                        {"Content-Type": "application/json", **self.HEAD, "Sec-Fetch-Site": "cross-site"},
                        {"Content-Type": "application/json", **self.HEAD, "Sec-Fetch-Site": "same-site"},
                        {"Content-Type": "application/json", **self.HEAD, "Origin": "null"}):
            self.assertEqual((await client.post("/api/light", data=good, headers=headers)).status, 403, headers)
        self.assertEqual(hub.sent, [])
        self.assertEqual((await client.options("/api/light", headers={"Origin": "http://evil.example"})).status, 403)
        self.assertEqual((await client.get("/api/light")).status, 405)
        self.assertEqual((await client.post("/api/light", data=good, headers={"Content-Type": "application/json", **self.HEAD})).status, 200)

    async def test_headers(self):
        client = await self.client(preview())
        inline = re.findall(r"<script>(.*?)</script>", await (await client.get("/")).text(), re.S)
        self.assertEqual(len(inline), 1)
        allowed = base64.b64encode(hashlib.sha256(inline[0].encode()).digest()).decode()
        for path in ("/", "/api/state", "/none"):
            headers = (await client.get(path)).headers
            self.assertEqual(set(headers["Content-Security-Policy"].split("; ")), {
                "default-src 'none'", f"script-src 'self' 'sha256-{allowed}'", "style-src 'self'", "img-src 'self' blob:", "connect-src 'self'", "frame-src 'self'", "base-uri 'none'",
                "form-action 'none'", "frame-ancestors 'self'"})
            self.assertEqual(headers["X-Frame-Options"], "SAMEORIGIN")
            self.assertNotIn("Access-Control-Allow-Origin", headers)
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

    async def test_a_surprise_still_has_the_headers(self):
        hub = preview()
        client = await self.client(hub)
        with mock.patch.object(hub, "view", side_effect=RuntimeError("Oak 1")), self.assertLogs("lampui", "ERROR") as logs:
            answer = await client.get("/api/state")
        self.assertEqual((answer.status, answer.headers["X-Frame-Options"]), (500, "SAMEORIGIN"))
        self.assertIn("Content-Security-Policy", answer.headers)
        self.assertNotIn("Oak", "\n".join(logs.output))

    async def test_files(self):
        client = await self.client(preview())
        self.assertEqual((await client.get("/")).status, 200)
        for path in ("/config.yaml", "/..%2fconfig.yaml", "/%2e%2e/config.yaml", "/lampui/hub.py", "/web/app.js", "/.git"):
            self.assertEqual((await client.get(path)).status, 404, path)

    async def test_wrong_requests(self):
        hub = preview()
        client = await self.client(hub)
        oak = ["light.oak_1"]
        for path, data in (("light", []), ("light", {}), ("light", {"lamps": oak}), ("light", {"lamps": [], "change": {"on": True}}),
                           ("light", {"lamps": ["light.kitchen"], "change": {"on": True}}), ("light", {"lamps": oak * 2, "change": {"on": True}}),
                           ("light", {"lamps": oak, "change": {"on": 1}}), ("light", {"lamps": oak, "change": {"on": False, "brightness": 5}}),
                           ("light", {"lamps": oak, "change": {"on": True, "brightness": 0}}), ("light", {"lamps": oak, "change": {"on": True, "effect": "x"}}),
                           ("light", {"lamps": oak, "change": {"on": True, "color": {"rgb": [1, 2]}}}), ("light", {"lamps": oak, "change": {"on": True, "color": []}}),
                           ("light", {"lamps": oak, "change": {"on": True}, "service": "toggle"}), ("ask", {"lamps": ["light.porch"]}),
                           ("ask", {"lamps": ["light.all_oaks"]}), ("shows/play", {"show": "script.open_garage"}), ("shows/play", {"show": 3}),
                           ("shows/stop", {"x": 1}), ("order", {"order": ["light.kitchen"]}), ("order", {"order": oak * 2}), ("order", {"order": None}),
                           ("lamp", {"lamp": "light.porch", "number": 1, "kind": None}), ("lamp", {"lamp": "light.porch", "number": 256, "kind": None}),
                           ("lamp", {"lamp": "light.porch", "number": True, "kind": None}), ("lamp", {"lamp": "light.porch", "number": 5, "kind": "x"}),
                           ("bridge", {"bridge": NORTH, "actions": "ble_bridge_south"}), ("bridge", {"bridge": "x", "actions": "y"}), ("bridge", {"bridge": [NORTH], "actions": "y"}),
                           ("bridge", {"bridge": NORTH, "actions": {}}), ("lamp", {"lamp": "light.porch", "number": None, "kind": []}),
                           ("lamp", {"lamp": ["x"], "number": None, "kind": None}), ("light", {"lamps": [["x"]], "change": {"on": True}})):
            self.assertEqual((await self.post(client, path, data)).status, 400, (path, data))
        self.assertEqual((await client.post("/api/light", data="{" , headers={**self.HEAD, "Content-Type": "application/json"})).status, 400)
        self.assertEqual((await client.post("/api/light", data="[" * 9000, headers={**self.HEAD, "Content-Type": "application/json"})).status, 400)
        self.assertEqual((await self.post(client, "light", {"lamps": ["x" * 70000]})).status, 413)
        self.assertEqual((await self.post(client, "raw", {})).status, 404)
        self.assertEqual(hub.sent, [])

    async def test_commands(self):
        hub = preview()
        client = await self.client(hub)

        async def send(path, data):
            hub.sent.clear()
            answer = await self.post(client, path, data)
            self.assertEqual(answer.status, 200, await answer.text())
            return await answer.json(), [(c.service, c.data) for c in hub.sent]
        _, sent = await send("light", {"lamps": ["light.oak_1"], "change": {"on": True, "brightness": 128}})
        self.assertEqual(sent, [("turn_on", {"entity_id": ["light.oak_1"], "brightness": 128})])
        self.assertEqual(by_name(hub.view(), "Oak 1")["status"], "sent")
        _, sent = await send("light", {"lamps": ["light.oak_1", "light.oak_2"], "change": {"on": True, "color": {"white": True}}})
        self.assertEqual([s[1]["white"] for s in sent], [128, 191])            # each keeps its brightness
        answer, sent = await send("light", {"lamps": ["light.oak_1", "light.step"], "change": {"on": True, "color": {"rgb": [1, 2, 3]}}})
        self.assertEqual((answer, sent[0][1]["entity_id"]), ({"done": 1, "left": 1}, ["light.oak_1"]))
        answer, sent = await send("ask", {"lamps": ["light.oak_1", "light.oak_2", "light.porch"]})
        self.assertEqual(answer, {"done": 2, "left": 1})
        self.assertEqual(sent, [(f"ble_bridge_{b}_fastcon_query_state", {"light_ids": [1, 2], "kind": 0}) for b in ("north", "south")])
        self.assertEqual(by_name(hub.view(), "Oak 1")["status"], "asking")
        _, sent = await send("identify", {"lamps": ["light.oak_1"]})
        self.assertEqual(sent, [("ble_bridge_north_fastcon_lamp_identify", {"light_ids": [1], "times": 3})])
        _, sent = await send("info", {"lamps": ["light.oak_1"]})
        self.assertEqual(len(sent), 2)
        _, sent = await send("shows/play", {"show": "script.garden_show_breathing"})
        self.assertEqual(sent, [("turn_on", {"entity_id": "script.garden_show_breathing"})])
        self.assertTrue(next(s for s in hub.view()["shows"] if s["key"] == "breathing")["playing"])
        _, sent = await send("shows/stop", {})
        self.assertEqual(sent, [("turn_on", {"entity_id": "script.garden_show_stop"}), ("ble_bridge_north_lamp_show_stop", {"hold_s": 0}),
                                ("ble_bridge_south_lamp_show_stop", {"hold_s": 0})])
        self.assertFalse(any(s["playing"] for s in hub.view()["shows"]))
        _, sent = await send("order", {"order": ["light.porch", "light.oak_1"]})
        self.assertEqual((sent, hub.view()["order"][:2]), ([], ["light.porch", "light.oak_1"]))
        await send("lamp", {"lamp": "light.porch", "number": 9, "kind": None})
        self.assertEqual(by_name(hub.view(), "Porch")["number"], 9)
        await send("lamp", {"lamp": "light.porch", "number": 9, "kind": "group"})
        self.assertIsNone(by_name(hub.view(), "Porch")["number"])

    async def test_many_lamps_go_in_parts(self):
        def many(raw):
            for i in range(40):
                raw["entities"].append({**raw["entities"][0], "entity_id": f"light.many_{i}", "original_name": f"Many {i}"})
                raw["states"].append({**raw["states"][0], "entity_id": f"light.many_{i}"})
                raw["settings"]["numbers"][f"light.many_{i}"] = 100 + i
        hub = preview(many)
        lamps = [f"light.many_{i}" for i in range(40)]
        await hub.set_lights(lamps, {"on": True})
        self.assertEqual([len(c.data["entity_id"]) for c in hub.sent], [16, 16, 8])
        hub.sent.clear()
        await hub.read_stats(lamps)
        self.assertEqual([len(c.data["light_ids"]) for c in hub.sent], [8] * 10)
        await hub.stop()

    async def test_too_many_lamps(self):
        def many(raw):
            for i in range(300):
                raw["entities"].append({**raw["entities"][0], "entity_id": f"light.many_{i}"})
        hub = preview(many)
        client = await self.client(hub)
        lamps = [f"light.many_{i}" for i in range(300)]
        answer = await self.post(client, "light", {"lamps": lamps, "change": {"on": True}})
        self.assertEqual((answer.status, (await answer.json())["error"]), (400, "At most 256 lights at once."))
        self.assertEqual((await self.post(client, "light", {"lamps": lamps[:256], "change": {"on": True}})).status, 200)
        self.assertEqual((await self.post(client, "order", {"order": lamps})).status, 200)        # an order has all of them

    async def test_not_more_blinking_than_the_bridge_takes(self):
        def many(raw):
            for i in range(40):
                raw["entities"].append({**raw["entities"][0], "entity_id": f"light.many_{i}"})
                raw["settings"]["numbers"][f"light.many_{i}"] = 100 + i
        hub = preview(many)
        client = await self.client(hub)
        lamps = [f"light.many_{i}" for i in range(40)]
        answer = await self.post(client, "identify", {"lamps": lamps[:33]})
        self.assertEqual(answer.status, 400)
        self.assertIn("32 lamps at a time", (await answer.json())["error"])
        self.assertEqual(hub.sent, [])                                                             # all or nothing
        self.assertEqual((await self.post(client, "identify", {"lamps": lamps[:24]})).status, 200)
        self.assertEqual((await self.post(client, "identify", {"lamps": lamps[24:33]})).status, 400)     # three jobs still wait
        self.assertEqual((await self.post(client, "identify", {"lamps": lamps[24:32]})).status, 200)
        with mock.patch.object(hubs, "now_ms", return_value=hubs.now_ms() + 4 * hubs.IDENTIFY_JOB_MS + 1000):
            self.assertEqual((await self.post(client, "identify", {"lamps": lamps[:32]})).status, 200)

    async def test_two_browsers_share_the_pace(self):
        hub = preview()
        hub.pause = 1.6                                                                            # 0.1 s for each lamp
        begin, times = asyncio.get_running_loop().time(), []
        real = hub._send

        async def send(call):
            times.append((asyncio.get_running_loop().time() - begin, call.service))
            await real(call)
        with mock.patch.object(hub, "_send", send):
            await asyncio.gather(hub.set_lights(["light.oak_1", "light.oak_2"], {"on": True}), hub.ask(["light.oak_1"]),
                                 hub.set_lights(["light.oak_10"], {"on": False}), hub.stop_shows())
        at = {name: t for t, name in reversed(times) if name != "turn_on"}
        self.assertGreaterEqual(at["ble_bridge_north_fastcon_query_state"], 0.19)
        self.assertGreaterEqual(at["turn_off"], 0.29)
        await hub.stop()

    async def test_stop_does_not_wait(self):
        hub = preview()
        async with hub.turn:
            hub.free_at = 1e12
            self.assertTrue(await asyncio.wait_for(hub.stop_shows(), 1))

    async def test_stop_without_a_stop_script(self):
        for how in ("missing", "unavailable"):
            hub = preview()
            await hub.play("script.garden_show_breathing")
            if how == "missing":
                del hub.world.states["script.garden_show_stop"]
            else:
                hub.world.states["script.garden_show_stop"]["state"] = "unavailable"
            hub.sent.clear()
            self.assertTrue(await hub.stop_shows())
            self.assertEqual({(c.service, c.data.get("entity_id")) for c in hub.sent if c.domain == "script"}, {
                ("turn_off", f"script.garden_{n}") for n in ("show_breathing", "show_flashes", "show_sparkle", "disco_show", "roll_call")})
            self.assertEqual(sum(c.domain == "esphome" for c in hub.sent), 2)
            self.assertFalse(any(s["playing"] for s in hub.view()["shows"]))
            await hub.stop()

    async def test_stop_tries_everything_and_tells_about_failure(self):
        hub = preview()
        del hub.world.states["script.garden_show_stop"]
        tried = []

        async def send(call):
            tried.append(call.service)
            raise hubs.NotReady
        with mock.patch.object(hub, "_send", send), self.assertRaises(hubs.NotReady):
            await hub.stop_shows()
        self.assertEqual(len(tried), 7)

    async def test_stop_tells_what_did_not_stop(self):
        """The bridges' own shows are stopped even when the script that stops fails, and the page hears what failed."""
        hub = preview()
        client = await self.client(hub)
        for broken, name in (("script", "script.garden_show_stop"), ("ble_bridge_south_lamp_show_stop", "BLE Bridge South")):
            tried = []

            async def send(call):
                tried.append(call.service)
                if broken in (call.domain, call.service):
                    raise hubs.NotReady
            with mock.patch.object(hub, "_send", send):
                answer = await self.post(client, "shows/stop", {})
            self.assertEqual(sorted(tried), ["ble_bridge_north_lamp_show_stop", "ble_bridge_south_lamp_show_stop", "turn_on"])
            self.assertEqual((answer.status, (await answer.json())["error"]),
                             (503, f"Not stopped: {name}. Try again."))

    async def test_stop_ends_light_shows_too(self):
        """The bridges with the light shows made from recordings have an action of their own to stop one."""
        def make(*actions):
            raw = copy.deepcopy(FIXTURE)
            for action in actions:
                raw["esphome_services"][f"ble_bridge_{action}"] = {}
            return hubs.FixtureHub(Store(), raw)

        def ended(hub):
            return [(c.service, c.data) for c in hub.sent if c.domain == "esphome"]
        old = [(f"ble_bridge_{b}_lamp_show_stop", {"hold_s": 0}) for b in ("north", "south")]
        hub = make("south_light_show_stop", "south_light_show_start")
        self.assertEqual(await hub.stop_shows(), "Stopped.")
        self.assertEqual(ended(hub), [*old, ("ble_bridge_south_light_show_stop", {})])
        for data in ({}, {"show": "Calm!", "seconds": 0, "light_ids": []}, {"show": "calm", "seconds": 5, "light_ids": []}, {"show": "calm", "seconds": 0, "light_ids": [1]}):
            with self.assertRaises(Refused):
                await hub.call(Call("esphome", "ble_bridge_south_light_show_start", data))
        with self.assertRaises(Refused):
            await hub.call(Call("esphome", "ble_bridge_south_light_show_stop", {"hold_s": 0}))

        async def send(call):
            if "_south_" in call.service:
                raise hubs.NotReady
        with mock.patch.object(hub, "_send", send), self.assertRaisesRegex(hubs.PartlyDone, "Not stopped: BLE Bridge South. Try"):
            await hub.stop_shows()                                           # named once
        # The only thing there is to stop shows with.
        hub = make("north_light_show_stop")
        hub.world.show_prefix, hub.world.services = "", frozenset({"ble_bridge_north_light_show_stop"})
        self.assertTrue(hub.view()["canStop"])
        await hub.stop_shows()
        self.assertEqual(ended(hub), [("ble_bridge_north_light_show_stop", {})])

    async def stop_with(self, trouble, offline=(), script=True):
        """(status, text) of Stop. trouble: domain or service -> "fails" or "hangs"."""
        hub = preview()
        if not script:
            hub.world.show_prefix = ""
        for entity in FIXTURE["entities"]:
            if entity["device_id"] in offline and entity["entity_id"] in hub.world.states:
                hub.world.states[entity["entity_id"]]["state"] = "unavailable"
        client = await self.client(hub)
        ended = []

        async def send(call):
            what = trouble.get(call.domain) or trouble.get(call.service)
            if what == "hangs":
                await asyncio.sleep(0.5)
                ended.append(call.service)
            elif what:
                raise hubs.NotReady
        begin = asyncio.get_running_loop().time()
        with mock.patch.object(hub, "_send", send), mock.patch.object(hubs, "STOP_WAIT_S", 0.2):
            answer = await self.post(client, "shows/stop", {})
            self.assertLess(asyncio.get_running_loop().time() - begin, 0.45)
            await asyncio.sleep(0.5)
        self.assertEqual(len(ended), list(trouble.values()).count("hangs"))                        # it was not given up
        self.assertEqual(hub.tasks, set())
        data = await answer.json()
        return answer.status, data.get("text") or data["error"]

    async def test_stop_with_a_bridge_that_is_offline(self):
        south, script = "ble_bridge_south_lamp_show_stop", "script"
        away = "BLE Bridge South could not be reached. Its own show may go on."
        self.assertEqual(await self.stop_with({}), (200, "Stopped."))
        self.assertEqual(await self.stop_with({}, [SOUTH]), (200, "Stopped."))                     # it took the call after all
        for trouble in ("fails", "hangs"):
            self.assertEqual(await self.stop_with({south: trouble}, [SOUTH]), (200, f"Stopped. {away}"))
        self.assertEqual(await self.stop_with({south: "fails", script: "fails"}, [SOUTH]),
                         (503, f"Not stopped: script.garden_show_stop. Try again. {away}"))
        self.assertEqual((await self.stop_with({"esphome": "fails"}, [NORTH, SOUTH], script=False))[0], 503)    # nothing was reached

    async def test_stop_with_two_bridges_of_the_same_name(self):
        hub = preview()
        for device in hub.world.bridges.values():
            device["name_by_user"] = "Bridge"

        async def send(call):
            if call.service == "ble_bridge_north_lamp_show_stop":
                raise hubs.NotReady
        with mock.patch.object(hub, "_send", send), self.assertRaisesRegex(hubs.PartlyDone, "Not stopped: Bridge. Try"):
            await hub.stop_shows()

    async def test_stop_does_not_wait_for_a_slow_answer(self):
        self.assertEqual(await self.stop_with({"ble_bridge_south_lamp_show_stop": "hangs"}),
                         (503, "No answer yet: BLE Bridge South. Still running? Try again."))
        self.assertEqual(await self.stop_with({"script": "fails", "ble_bridge_south_lamp_show_stop": "hangs"}),
                         (503, "Not stopped: script.garden_show_stop. Try again. "
                               "No answer yet: BLE Bridge South. Still running? Try again."))
        self.assertLessEqual(hubs.STOP_WAIT_S, 3)

    async def test_what_a_last_request_changes_is_saved_too(self):
        """It still runs when the add-on has saved for the first time."""
        with tempfile.TemporaryDirectory() as folder:
            hub, port = preview(), unused_port()
            hub.store.path = pathlib.Path(folder) / "saved.json"
            runner = web.AppRunner(server.make_app(hub, port), shutdown_timeout=server.SHUTDOWN_S)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", port).start()
            sent = asyncio.Event()

            async def send(call):
                sent.set()
                await asyncio.sleep(0.3)
            with mock.patch.object(hub, "_send", send):
                async with aiohttp.ClientSession(f"http://127.0.0.1:{port}") as page:
                    request = asyncio.create_task(page.post("/api/light", json={"lamps": ["light.oak_1"], "change": {"on": True}}, headers=self.HEAD))
                    await sent.wait()
                    await runner.cleanup()
                    self.assertEqual((await request).status, 200)
            self.assertIn("light.oak_1", Store(hub.store.path)["asked"])

    async def test_a_show_does_not_start_after_stop(self):
        """Stop comes in while the request for the show is still on its way."""
        hub = preview()
        client = await self.client(hub)
        head, rest = asyncio.Event(), asyncio.Event()

        async def slowly():
            yield b'{"show": '
            head.set()
            await rest.wait()
            yield b'"script.garden_show_breathing"}'
        play = asyncio.create_task(client.post("/api/shows/play", data=slowly(), headers={**self.HEAD, "Content-Type": "application/json"}))
        await head.wait()
        await asyncio.sleep(0.1)
        self.assertEqual((await self.post(client, "shows/stop", {})).status, 200)
        hub.sent.clear()
        rest.set()
        answer = await play
        self.assertEqual((answer.status, (await answer.json())["error"]), (409, "Stopped. The show was not started."))
        self.assertEqual(hub.sent, [])
        self.assertEqual((await self.post(client, "shows/play", {"show": "script.garden_show_breathing"})).status, 200)    # asked for afterwards

    async def test_home_assistant_goes_away_while_a_request_waits(self):
        for path, more in (("light", {"change": {"on": True, "color": {"white": True}}}), ("ask", {}), ("identify", {})):
            hub = preview()
            client = await self.client(hub)
            async with hub.turn:
                waiting = asyncio.create_task(self.post(client, path, {"lamps": ["light.oak_1"], **more}))
                await asyncio.sleep(0.1)
                hub.world = None
            self.assertEqual((await waiting).status, 503, path)
            self.assertEqual(hub.sent, [])

    async def test_a_lamp_changes_while_a_request_waits(self):
        """Its number is taken away, or Home Assistant does not know the light any more: only the other lamp is asked."""
        def no_number(hub):
            del hub.store["numbers"]["light.oak_1"]

        def gone(hub):
            del hub.world.lamps["light.oak_1"]
        for change in (no_number, gone):
            for path, more in (("light", {"change": {"on": True}}), ("ask", {}), ("identify", {})):
                if path == "light" and change is no_number:
                    continue
                hub = preview()
                client = await self.client(hub)
                async with hub.turn:
                    waiting = [asyncio.create_task(self.post(client, path, {"lamps": lamps, **more}))
                               for lamps in (["light.oak_1", "light.oak_2"], ["light.oak_1"])]
                    await asyncio.sleep(0.1)
                    change(hub)
                both, one = [await w for w in waiting]
                self.assertEqual((both.status, await both.json()), (200, {"done": 1, "left": 1}), path)
                self.assertEqual(one.status, 400)
                self.assertTrue(all(c.data.get("light_ids", [2]) == [2] for c in hub.sent), hub.sent)
                self.assertNotIn("light.oak_1", hub.asking)

    async def test_later_numbers_end_quietly_without_home_assistant(self):
        hub = preview()
        hub.world = None
        with mock.patch.object(hubs, "STATS_AFTER_ASK_S", (0,)), self.assertLogs("lampui", "INFO") as logs:
            hub._later(hub._stats_after_ask(["light.oak_1"]))
            await asyncio.gather(*hub.tasks)
        self.assertEqual(logs.output, ["INFO:lampui.hub:follow-up ended: NotTaken"])

    async def test_identify_counts_what_was_sent(self):
        """One of the two bridges does not have the action."""
        def older(raw):
            del raw["esphome_services"]["ble_bridge_south_fastcon_lamp_identify"]
            raw["settings"]["numbers"]["light.step"] = 44
        hub = preview(older)
        client = await self.client(hub)
        self.assertEqual(hub.world.lamps["light.step"]["device_id"], SOUTH)
        answer = await self.post(client, "identify", {"lamps": ["light.oak_1", "light.step"]})
        self.assertEqual(await answer.json(), {"done": 1, "left": 1})
        self.assertEqual([c.data["light_ids"] for c in hub.sent], [[1]])
        self.assertEqual((await self.post(client, "identify", {"lamps": ["light.step"]})).status, 400)

    async def test_identify_keeps_the_pace(self):
        hub = preview()
        hub.pause = 1.6                                                                            # 0.1 s for each lamp
        begin, times = asyncio.get_running_loop().time(), []

        async def send(call):
            times.append(asyncio.get_running_loop().time() - begin)
        with mock.patch.object(hub, "_send", send):
            await hub.identify(["light.oak_1", "light.oak_2"])
            await hub.identify(["light.oak_10"])
            await hub.set_lights(["light.oak_1"], {"on": True})
        self.assertLess(times[0], 0.1)
        self.assertGreaterEqual(times[1], 0.19)
        self.assertGreaterEqual(times[2], 0.29)

    async def test_bridge_whose_name_does_not_tell_its_actions(self):
        def rename(raw):
            raw["devices"][0]["name"] = "Something else"

        def rename_both(raw):
            rename(raw)
            raw["devices"][1]["name"] = "Another"
        hub = preview(rename)
        client = await self.client(hub)
        good = {"bridge": NORTH, "actions": "ble_bridge_north"}
        for wrong in ({**good, "bridge": "dev-unknown"}, {**good, "actions": "ble_bridge_south"}, {**good, "actions": "other"},
                      {"bridge": SOUTH, "actions": "ble_bridge_north"}):                           # the last one has its own already
            self.assertEqual((await self.post(client, "bridge", wrong)).status, 400, wrong)
        self.assertEqual((hub.store["prefixes"], hub.world.free_prefixes), ({}, ["ble_bridge_north"]))
        with mock.patch.object(hub.store, "save", wraps=hub.store.save) as save:
            self.assertEqual((await self.post(client, "bridge", good)).status, 200)
        save.assert_called_once()
        self.assertEqual(hub.store["prefixes"], {NORTH: "ble_bridge_north"})
        self.assertEqual(hub.view()["bridges"][0]["actions"], "ble_bridge_north")
        self.assertEqual((await self.post(client, "ask", {"lamps": ["light.oak_1"]})).status, 200)
        self.assertIn("ble_bridge_north_fastcon_query_state", [c.service for c in hub.sent])
        self.assertEqual((await self.post(client, "bridge", good)).status, 400)                    # it has them now

        hub = preview(rename_both)
        client = await self.client(hub)
        self.assertEqual(hub.view()["bridges"][1]["freeActions"], ["ble_bridge_north", "ble_bridge_south"])
        self.assertEqual((await self.post(client, "bridge", good)).status, 200)
        self.assertEqual(hub.view()["bridges"][1]["freeActions"], ["ble_bridge_south"])            # not to be given twice
        self.assertEqual((await self.post(client, "bridge", {"bridge": SOUTH, "actions": "ble_bridge_north"})).status, 400)

    async def test_a_script_that_is_not_available(self):
        hub = preview()
        hub.world.states["script.garden_show_breathing"]["state"] = "unavailable"
        self.assertFalse(next(s for s in hub.view()["shows"] if s["key"] == "breathing")["usable"])
        self.assertFalse(await hub.play("script.garden_show_breathing"))

    async def test_settings_that_cannot_be_saved(self):
        hub = preview()
        client = await self.client(hub)
        with mock.patch.object(hub.store, "save", return_value=False):
            answer = await self.post(client, "order", {"order": ["light.porch"]})
        self.assertEqual(answer.status, 507)
        self.assertIn("Not saved yet", (await answer.json())["error"])

    async def test_shows_of_the_bridge(self):
        hub = preview()
        hub.world.show_prefix = ""
        self.assertTrue(await hub.play("pick:chases"))
        await hub.stop_shows()
        self.assertEqual([(c.service, c.data) for c in hub.sent], [
            ("ble_bridge_north_lamp_show_pick", {"show": 2, "hold_s": 20}), ("ble_bridge_north_lamp_show_stop", {"hold_s": 0}),
            ("ble_bridge_south_lamp_show_stop", {"hold_s": 0})])


class FakeHomeAssistant:
    """Just enough of the WebSocket API."""
    TOKEN = "made-up-token"

    def __init__(self):
        self.commands, self.ws, self.subscribed, self.sockets = [], None, {}, 0
        self.raw = copy.deepcopy(FIXTURE)
        self.before_states = self.after_states = None
        self.silent = self.away = False
        self.results = {}                  # type of a command -> what makes its result
        self.stuck = asyncio.Event()       # set: it does not even say goodbye any more

    async def handler(self, request):
        if self.away:
            return web.Response(status=502)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required"})
        first = await ws.receive_json()
        if first != {"type": "auth", "access_token": self.TOKEN}:
            await ws.send_json({"type": "auth_invalid"})
            return ws
        await ws.send_json({"type": "auth_ok"})
        self.ws, self.sockets = ws, self.sockets + 1
        async for message in ws:
            command = message.json()
            self.commands.append(command)
            kind = command["type"]
            if kind == "get_states" and self.before_states:
                await self.before_states()
            if kind == "get_services" and self.after_states:
                await self.after_states()
            if kind == "call_service" and self.stuck.is_set():
                await asyncio.sleep(30)
            if kind == "call_service" and self.silent:
                continue
            result = {
                "get_states": self.raw["states"], "config/device_registry/list": self.raw["devices"], "config/entity_registry/list": self.raw["entities"],
                "config/area_registry/list": self.raw["areas"],
                "get_services": {"esphome": self.raw["esphome_services"], "script": self.raw["script_services"], "homeassistant": {"restart": {}}},
            }.get(kind) if kind not in self.results else self.results[kind](command)
            if kind == "subscribe_events":
                self.subscribed[command["event_type"]] = command["id"]
            await ws.send_json({"id": command["id"], "type": "result", "success": True, "result": result})
        return ws

    async def fire(self, kind, data):
        await self.ws.send_json({"id": self.subscribed[kind], "type": "event", "event": {"event_type": kind, "data": data}})


async def until(what):
    for _ in range(300):
        if what():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("waited too long")


class Live(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fake = FakeHomeAssistant()
        app = web.Application()
        app.router.add_get("/ws", self.fake.handler)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)

    async def hub(self, token=FakeHomeAssistant.TOKEN):
        hub = hubs.LiveHub(Store(), str(self.server.make_url("/ws")), token, "garden")
        hub.retry_s = 0.05
        hub.store.data["numbers"] = {"light.oak_1": 1, "light.oak_2": 2}
        await hub.start()
        self.addAsyncCleanup(hub.stop)
        return hub

    async def test_a_bridge_says_its_name(self):
        """After a flash the new sensor comes first, without a state. Then its actions are read anew."""
        next(d for d in self.fake.raw["devices"] if d["id"] == NORTH)["name"] = "Hall"
        sensor = says_name(self.fake.raw, NORTH, None)
        hub = await self.hub()
        await until(lambda: hub.world)
        self.assertNotIn(NORTH, hub.world.prefix)
        hub.stale.clear()
        state = {"entity_id": sensor, "state": "ble-bridge-north", "attributes": {}, "last_changed": "2027-01-01T10:00:00+00:00", "last_updated": "2027-01-01T10:00:00+00:00"}
        with mock.patch.object(hub.stale, "set", wraps=hub.stale.set) as again:
            await self.fake.fire("state_changed", {"entity_id": sensor, "old_state": None, "new_state": state})
            await until(lambda: hub.world.prefix.get(NORTH) == "ble_bridge_north")
            again.assert_called()
        self.assertEqual(hub.store["nodes"], {NORTH: "ble_bridge_north"})

    async def test_the_field_of_the_pairing_mode(self):
        """From what Home Assistant tells of the actions, of each bridge by itself."""
        for side, field in (("north", "seconds"), ("south", "minutes")):
            self.fake.raw["esphome_services"][f"ble_bridge_{side}_fastcon_pairing_mode"] = {"fields": {"mode": {"required": True}, field: {"required": True}}}
        hub = await self.hub()
        await until(lambda: hub.world)
        self.assertEqual(hub.world.in_minutes, {"ble_bridge_south_fastcon_pairing_mode"})

    async def test_an_old_offer_after_a_gap(self):
        """The bridge can have restarted meanwhile, so the same words can be about a lamp that was reset."""
        sensor = says_name(self.fake.raw, NORTH, "ask|1,2aad00000001,43169,-61,ask,;", original_name="FastCon pairing offers")
        hub = await self.hub()
        await until(lambda: hub.world)
        self.assertIn(sensor, hub.world.states)
        hub.offers.paired("2aad00000001")
        self.assertTrue(hub.offers.old)
        sockets = self.fake.sockets
        await self.fake.ws.close()
        await until(lambda: self.fake.sockets > sockets and hub.world)
        self.assertEqual(hub.offers.old, {})

    async def test_listening_and_pairing_are_told_apart(self):
        hub = await self.hub()
        await until(lambda: hub.world)
        sensor = hub.world.sensors[NORTH]["FastCon pairing"]
        state = next(s for s in self.fake.raw["states"] if s["entity_id"] == sensor)
        second = iter(range(10, 60))

        async def say(*texts, heard=True):
            for text in texts:
                state.update(state=text and f"{text}/9/0/0/0/0/0/0/0/0;", last_updated=f"2027-01-01T10:00:{next(second)}+00:00")
                if heard:
                    await self.fake.fire("state_changed", {"entity_id": sensor, "old_state": None, "new_state": dict(state)})
            if heard:
                await until(lambda: hub.world.states[sensor]["state"] == state["state"])
            return hub.pairing.bridge_problem(NORTH)
        self.assertIsNone(await say("off|heard=900", "on|heard=950"))
        self.assertEqual(await say("off|heard=960", "on|heard=0", "on|heard=40"), "busy")
        self.assertIsNone(await say("off|heard=70", "on|heard=80"))
        for before, after, problem in (("off|heard=900", "on|heard=950", "busy"), ("off|heard=0", "on|heard=50", "busy")):
            await say(before)
            await say(after, heard=False)
            sockets = self.fake.sockets
            await self.fake.ws.close()
            await until(lambda: self.fake.sockets > sockets and hub.world)
            self.assertEqual(hub.pairing.bridge_problem(NORTH), problem)
            await say("off|heard=960")

    async def test_reads_follows_and_sends(self):
        with self.assertLogs("lampui", "INFO") as logs:
            hub = await self.hub()
            await until(lambda: hub.world)
            self.assertEqual(len(hub.view()["lamps"]), 9)
            self.assertNotIn("light.kitchen", hub.world.states)
            self.assertEqual(set(hub.listed[NORTH]), {"Oak 10"})             # the list of silent lamps as it was, before anything changes
            state = copy.deepcopy(hub.world.states["light.oak_1"])
            await self.fake.fire("state_changed", {"entity_id": "light.oak_1", "old_state": None, "new_state": {**state, "state": "off"}})
            await until(lambda: by_name(hub.view(), "Oak 1")["shown"]["on"] is False)
            await self.fake.fire("state_changed", {"entity_id": "lock.front", "old_state": None, "new_state": {"entity_id": "lock.front", "state": "x"}})
            await self.fake.fire("esphome.fastcon_link_stats", FIXTURE["events"][0]["data"])
            await until(lambda: by_name(hub.view(), "Oak 1")["rssi"] == -52)
            self.assertNotIn("lock.front", hub.world.states)
            self.fake.commands.clear()
            await hub.set_lights(["light.oak_1"], {"on": True})
            sent = [c for c in self.fake.commands if c["type"] == "call_service"]
            self.assertEqual([(c["domain"], c["service"], c["service_data"]) for c in sent], [("light", "turn_on", {"entity_id": ["light.oak_1"]})])
        text = "\n".join(logs.output)
        for word in (self.fake.TOKEN, "SECRET", "Oak", "oak", "light_ids"):
            self.assertNotIn(word, text)

    async def test_only_the_listed_reads(self):
        hub = await self.hub()
        await until(lambda: hub.world)
        await asyncio.sleep(0.1)
        kinds = {c["type"] for c in self.fake.commands if c["type"] != "call_service"}
        self.assertEqual(kinds, hubs.LiveHub.READS)
        with self.assertRaises(Refused):
            await hub._read("auth/long_lived_access_token")

    async def test_shows_as_the_bridge_tells_them(self):
        self.fake.raw["esphome_services"].update({f"ble_bridge_north_light_show_{a}": {} for a in ("start", "stop", "pause", "resume", "list")})
        sparkle = "script.garden_show_sparkle"

        def asked():
            return sum(c["type"] == "call_service" and c["service"] == "ble_bridge_north_light_show_list" for c in self.fake.commands)

        def row():
            return next((s for s in hub.view()["shows"] if s["id"] == f"light_show:{NORTH}:dice"), None)
        hub = await self.hub()
        await until(lambda: hub.world and asked() == 1)
        event = {"device_id": NORTH, "state": "playing", "show": "dice", "name": "Dice", "elapsed_s": "3", "length_s": "60", "until_stopped": "false"}
        await self.fake.fire("esphome.light_show", event)
        await until(lambda: row())
        self.assertTrue(row()["playing"] and row()["canPause"])
        await self.fake.fire("esphome.light_show", {**event, "state": "off"})
        await until(lambda: row() is None)
        state = copy.deepcopy(hub.world.states[sparkle])
        state["attributes"]["last_triggered"] = "2026-12-01T13:00:00+00:00"
        for now, at in (("on", "13:00:00"), ("off", "13:00:42")):
            await self.fake.fire("state_changed", {"entity_id": sparkle, "old_state": None,
                                                   "new_state": {**state, "state": now, "last_changed": f"2026-12-01T{at}+00:00", "last_updated": f"2026-12-01T{at}+00:00"}})
        await until(lambda: hub.store["lengths"].get(sparkle) == 42)
        await self.fake.ws.close()                                              # what it told meanwhile was missed
        await until(lambda: self.fake.sockets == 2 and asked() == 2)

    async def test_comes_back(self):
        hub = await self.hub()
        await until(lambda: hub.world)
        await self.fake.ws.close()
        await until(lambda: self.fake.sockets == 2 and hub.world)

    async def test_new_lamp_appears(self):
        hub = await self.hub()
        await until(lambda: hub.world)
        self.fake.raw["entities"].append({**FIXTURE["entities"][0], "entity_id": "light.new", "original_name": "New"})
        await self.fake.fire("entity_registry_updated", {"action": "create"})
        await until(lambda: hub.world and "light.new" in hub.world.lamps)

    async def test_our_own_light_leaves_and_comes_back_for_another_lamp(self):
        hub = await self.hub()
        lamp = Lamp(30, "Shed", "rgbw", 43169)
        garden = hub.networks.add("Garden", None, [lamp])
        own = {"entity_id": "light.own", "platform": "mqtt", "device_id": "dev-own", "unique_id": f"linkable_hub_bluetooth_{garden}_30", "original_name": "Shed"}
        self.fake.raw["devices"].append({"id": "dev-own", "name": "Own"})
        for there in (True, False):
            await until(lambda: hub.world)
            (self.fake.raw["entities"].append if there else self.fake.raw["entities"].remove)(own)
            await self.fake.fire("entity_registry_updated", {"action": "update"})
            await until(lambda: hub.world and ("light.own" in hub.world.bluetooth) is there)
            if there:
                hub.store["replies"]["light.own"] = {"on": True, "brightness": 9, "color": None, "at": 5}
                hub.networks.remove(garden, [30])
            self.assertIn("light.own", hub.store["replies"])                     # it may still be the same lamp
        hub.networks.free(garden, [30])
        hub.forget_number(30, None, garden, freed=True)
        self.assertNotIn("light.own", hub.store["replies"])

    async def test_wrong_token(self):
        with self.assertLogs("lampui", "WARNING") as logs:
            hub = await self.hub("wrong-token")
            await asyncio.sleep(0.15)
        self.assertIsNone(hub.world)
        self.assertEqual(len(logs.output), 1)                                                      # said once, tried several times
        self.assertNotIn("wrong-token", "\n".join(logs.output))
        with self.assertRaises(hubs.NotReady):
            await hub.set_lights(["light.oak_1"], {"on": True})


    def changed(self, state, second):
        old = next(s for s in FIXTURE["states"] if s["entity_id"] == "light.oak_1")
        return {"entity_id": "light.oak_1", "old_state": None,
                "new_state": {**old, "state": state, "last_updated": f"2026-12-01T13:00:{second:02d}+00:00"}}

    async def test_a_change_while_the_states_are_read(self):
        """It comes after the states were taken, but before the add-on is done reading. Also while it reads them again later."""
        async def fire():
            await self.fake.fire("state_changed", self.changed("off", 5))
            await self.fake.fire("esphome.fastcon_link_stats", FIXTURE["events"][0]["data"])
        self.fake.after_states = fire
        hub = await self.hub()
        await until(lambda: hub.world)
        self.assertFalse(by_name(hub.view(), "Oak 1")["shown"]["on"])
        self.assertEqual(by_name(hub.view(), "Oak 1")["rssi"], -52)
        first = hub.world
        await self.fake.fire("service_registered", {})
        await until(lambda: hub.world is not first)
        self.assertFalse(by_name(hub.view(), "Oak 1")["shown"]["on"])

    async def test_an_older_change_does_not_win(self):
        next(s for s in self.fake.raw["states"] if s["entity_id"] == "light.oak_1")["last_updated"] = "2026-12-01T13:00:09+00:00"

        async def fire():
            await self.fake.fire("state_changed", self.changed("off", 5))
        self.fake.before_states = fire
        hub = await self.hub()
        await until(lambda: hub.world)
        self.assertTrue(by_name(hub.view(), "Oak 1")["shown"]["on"])

    async def test_ends_at_once_and_keeps_the_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            hub = await self.hub()
            hub.store.path = pathlib.Path(folder) / "saved.json"
            await until(lambda: hub.world)
            self.fake.silent = True                                       # Home Assistant takes the call and never answers
            waiting = asyncio.create_task(hub.read_stats(["light.oak_1"]))
            hub._later(hub.read_stats(["light.oak_1"]))
            await asyncio.sleep(0.1)
            hub.store["order"].append("light.oak_1")
            hub.store.dirty = True
            await asyncio.wait_for(hub.stop(), 2)
            self.assertEqual(Store(hub.store.path)["order"], ["light.oak_1"])
            with self.assertRaises(hubs.NotReady):                        # the request of a browser ends too, as a failure
                await asyncio.wait_for(waiting, 2)

    async def test_ends_with_open_requests(self):
        """The Supervisor gives it 10 seconds. One request hangs in Home Assistant, one waits for its turn, one never comes in."""
        for stuck, limit in ((False, 60), (True, 60), (False, server.SHUTDOWN_S)):
            with tempfile.TemporaryDirectory() as folder:
                hub = hubs.LiveHub(Store(pathlib.Path(folder) / "saved.json"), str(self.server.make_url("/ws")), self.fake.TOKEN, "garden")
                port = unused_port()
                runner = web.AppRunner(server.make_app(hub, port), shutdown_timeout=limit)
                await runner.setup()
                await web.TCPSite(runner, "127.0.0.1", port).start()
                await until(lambda: hub.world)
                hub.store["numbers"]["light.oak_1"] = 1
                self.fake.silent = True
                self.fake.stuck.set() if stuck else self.fake.stuck.clear()
                head = {**Web.HEAD, "Content-Type": "application/json"}
                async with aiohttp.ClientSession(f"http://127.0.0.1:{port}") as page:
                    async def send(data):
                        try:
                            async with page.post("/api/light", data=data, headers=head) as answer:
                                return answer.status
                        except aiohttp.ClientError:
                            return "cut"

                    async def never():
                        yield b"{"
                        await asyncio.sleep(60)
                    good = json.dumps({"lamps": ["light.oak_1"], "change": {"on": True}})
                    requests = [asyncio.create_task(send(good)) for _ in range(2)]
                    if limit < 60:
                        requests.append(asyncio.create_task(send(never())))
                    await asyncio.sleep(0.3)
                    hub.store["order"].append("light.oak_1")
                    hub.store.dirty = True
                    begin = asyncio.get_running_loop().time()
                    await asyncio.wait_for(runner.cleanup(), 9)
                    self.assertLess(asyncio.get_running_loop().time() - begin, 5)
                    self.assertEqual([await r for r in requests[:2]], [503, 503])
                    for request in requests:
                        request.cancel()
                self.assertEqual(Store(hub.store.path)["order"], ["light.oak_1"])

    async def test_saves_before_it_waits(self):
        hub = await self.hub()
        order = []

        async def slow():
            try:
                await asyncio.sleep(60)
            finally:
                order.append("task")
        hub.tasks.add(asyncio.create_task(slow()))
        await asyncio.sleep(0)
        hub.store.dirty = True
        with mock.patch.object(hub.store, "save", lambda: order.append("save") or setattr(hub.store, "dirty", False)):
            await hub.stop()
        self.assertEqual(order[0], "save")

    async def test_the_log_stays_short_while_home_assistant_restarts(self):
        with self.assertLogs("lampui", "WARNING") as logs:
            hub = await self.hub()
            await until(lambda: hub.world)
            self.fake.away = True
            await self.fake.ws.close()
            await asyncio.sleep(0.6)
        self.assertLessEqual(len(logs.output), 3)
        self.assertNotIn("Traceback", "\n".join(logs.output))

    async def test_a_closed_connection_instead_of_an_answer(self):
        async def handler(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.close()
            return ws
        app = web.Application()
        app.router.add_get("/ws", handler)
        away = TestServer(app)
        await away.start_server()
        self.addAsyncCleanup(away.close)
        hub = hubs.LiveHub(Store(), str(away.make_url("/ws")), "x")
        hub.retry_s = 0.02
        with self.assertLogs("lampui", "WARNING") as logs:
            await hub.start()
            await asyncio.sleep(0.4)
            await hub.stop()
        self.assertEqual(len(logs.output), 1)
        self.assertIn("NotReady", logs.output[0])


class Rest(unittest.TestCase):
    def test_version(self):
        self.assertRegex(version(), r"^\d+\.\d+\.\d+(-[a-z0-9.]+)?$")
        self.assertIn(f'"{version()}"', (HERE.parent.parent / "addon/config.yaml").read_text(encoding="utf-8"))

    def test_no_aiohttp_with_known_holes(self):
        """Releases before 3.14.4 have advisories (OSV, 2026-12-28)."""
        text = (HERE.parent.parent / "addon/requirements.txt").read_text(encoding="utf-8")
        found = re.search(r"^aiohttp==(\d+)\.(\d+)\.(\d+)$", text, re.M)
        self.assertGreaterEqual(tuple(map(int, found.groups())), (3, 14, 4))

    def test_rights_in_the_config(self):
        import yaml
        config = yaml.safe_load((HERE.parent.parent / "addon/config.yaml").read_text(encoding="utf-8"))
        self.assertEqual((config["slug"], config["ingress"], config["homeassistant_api"], config["panel_admin"]), ("linkable_hub", True, True, True))
        self.assertEqual((config["host_dbus"], config["services"], config["options"]["bluetooth"]), (True, ["mqtt:want"], False))
        for key in ("ports", "host_network", "devices", "uart", "usb", "udev", "privileged", "full_access", "map", "hassio_role", "auth_api", "docker_api", "apparmor"):
            self.assertNotIn(key, config)
        self.assertFalse(config["hassio_api"])

    def test_store(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "saved.json"
            store = Store(path)
            store["numbers"]["light.x"] = 4
            store.save()
            self.assertEqual(Store(path)["numbers"], {"light.x": 4})
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(Store(path)["numbers"], {})
            self.assertTrue(path.with_suffix(".unreadable").exists())

    def test_store_leaves_out_what_makes_no_sense(self):
        look = {"on": True, "brightness": 5, "color": {"rgb": [1, 2, 3]}, "at": 5}
        good = {"bridges": {"d": "added", "e": "removed"}, "order": ["light.a"], "numbers": {"light.a": 4}, "kinds": {"light.b": "group"}, "prefixes": {"d": "p"}, "partners": {"d": "e"},
                "stats": {"d/1": {"rssi": [-9, -8, -7], "heardAt": None, "queries": 1, "answered": 0, "rate": None, "at": 5}},
                "info": {"d/1": {"type": None, "version": "1", "caps": None, "group": 0, "at": 5}}, "replies": {"light.a": look},
                "asked": {"light.a": {"on": False, "at": 5}, "light.b": {**look, "color": {"white": True, "kelvin": 3000}}},
                "reports": {"d/1": {"verdict": "confirmed", "signal": -60, "best": None, "by": "this", "questions": 1, "answers": 0, "heardAt": None, "at": 5}}, "earlier": {"d/1": 4}, "places": {"light.a": {"x": .25, "y": 1}},
                "entities": {"d/a": {"group": True, "lights": [1, 2]}, "d/b": {"group": False, "lights": [3]}},
                "bluetooth": {"light.own": "linkable_hub_bluetooth_garden_5"},
                "running": {"light.a": {"preset": "r_jump", "speed": 5, "at": 5, "look": {"on": True, "brightness": 5, "color": None}}},
                "same": {"light.a|light.b": "same", "light.a|light.c": "not"}, "pins": {"light.a": 5}, "chosen": {"light.b": 5},
                "ground": {"light.a": {"lat": -40.5, "lon": 180}}, "moved": {"d": 5}, "imagery": {"source": {"preset": "usgs"}}, "lengths": {"d/main": 70},
                "removed": {"light:light.a": {"of": "light.a", "name": "A", "bridge": "B", "uid": None}, "slot:d/5": {"of": "light.b", "name": "", "bridge": "B", "uid": "x"}},
                "later": {"w": {"mac": "be284a000001", "node": "p", "lights": {"later:w/light.a": ["id", "0", "a"], "later:w/light.b": None}}},
                "nodes": {"d": "first_test"}, "keyed": {"d": {"networks": ["0123abcd", "89ef4567"], "firmware": ["2026.12.3 (x)", None], "left": [5]}}, "typed": {"0123abcd": 1},
                "first": {"d": {"network": "0123abcd", "has": True}, "e": {"network": "0123abcd", "has": False, "old": "89ef4567", "made": ["89ef4567"], "lost": [7]}}}
        store = Store()
        store.load(copy.deepcopy(good))
        self.assertEqual(store.data, good)                                       # nothing good is lost
        for key in good:
            for wrong in (None, 5, "x", [], {}, [5], {"light.a": None}, {"light.a": []}, {"light.a": {}}, {"light.a": {"on": 1, "at": 5}},
                          {"light.a": True}, {"light.a": 999}, {"light.a": {**look, "color": {"rgb": [None, 1, 2]}}},
                          {"light.a": {**look, "at": "now"}}, {"d/1": {**good["stats"]["d/1"], "rssi": 5}}):
                raw = copy.deepcopy(FIXTURE)
                raw["settings"] = {**raw["settings"], key: wrong}
                hub = hubs.FixtureHub(Store(), raw, "garden")
                self.assertEqual(len(hub.view()["lamps"]), 9, (key, wrong))
                self.assertFalse(any(l["name"].startswith("light.") for l in hub.view()["lamps"]), (key, wrong))   # none went blank
        odd = {"bridges": [None, True, "maybe", {}], "numbers": [0, 256, True, "4", None, 1.0], "kinds": ["pair", None, [], 1], "prefixes": [None, 1, []], "nodes": [None, 1, [], "", "a b", "A", "a-b", "x" * 64],
               "stats": [None, [], {}, {"at": 5}, {**good["stats"]["d/1"], "rssi": [1, 2]}, {**good["stats"]["d/1"], "queries": "many"}],
               "info": [None, {}, {**good["info"]["d/1"], "version": 5}, {**good["info"]["d/1"], "type": "x"}],
               "replies": [None, {}, {"on": True, "at": 5}, {**look, "brightness": 0}, {**look, "color": {"rgb": [None, 1, 2]}}],
               "asked": [None, {}, {"on": "yes", "at": 5}, {**look, "color": {"white": 1}}, {**look, "at": None}],
               "reports": [None, {}, {**good["reports"]["d/1"], "verdict": "fine"}, {**good["reports"]["d/1"], "signal": 5}, {**good["reports"]["d/1"], "by": 1}],
               "entities": [None, {}, {"group": False, "lights": [1, 2]}, {"group": True, "lights": []}, {"group": True, "lights": [0]},
                            {"group": True, "lights": [1, 1]}, {"group": 1, "lights": [1]}],
               "running": [None, {}, {**good["running"]["light.a"], "preset": "x"}, {**good["running"]["light.a"], "look": 5}],
               "same": [None, True, "maybe", {}], "pins": [None, -1, "now", True], "earlier": [None, -1, "now", {}], "places": [None, 5, {}, {"x": .5}, {"x": 1.1, "y": 0}, {"x": True, "y": 0}, {"x": .5, "y": .5, "z": 0}], "chosen": [None, -1, "now", {}],
               "ground": [None, {}, {"lat": 1}, {"lat": 86, "lon": 0}, {"lat": 0, "lon": 181}, {"lat": True, "lon": 0}, {"lat": "1", "lon": 0}, {"lat": float("nan"), "lon": 0}, {"lat": 0, "lon": 0, "z": 0}],
               "moved": [None, -1, "now", {}], "imagery": [None, "usgs", {}, {"preset": "none"}, {"preset": []}, {"url": "https://a.example/", "credit": "x"}, {"url": 5, "credit": "x"}],
               "lengths": [None, 0, "70", 7.5, True], "typed": [None, 0, 2, True, "1", {}],
               "first": [None, True, {}, {"network": "0123abcd"}, {"network": "0123ABCD", "has": True}, {"network": "0123abcd\n", "has": True}, {"network": "0123abcd", "has": 1}, {"network": None, "has": True},
                         *({"network": "0123abcd", "has": False, **odd} for odd in ({"old": None}, {"old": "x"}, {"old": "89ef4567", "has": True}, {"made": None}, {"made": ["x"]}, {"made": "89ef4567"}, {"lost": None}, {"lost": [0]}, {"lost": ["7"]}, {"x": 1}))],
               "keyed": [None, "", 5, {}, *({"networks": ["0123abcd"], "firmware": [None, None], "left": [], **odd} for odd in (
                   {"networks": []}, {"networks": "0123abcd"}, {"networks": ["0123ABCD"]}, {"networks": ["0123abcd\n"]}, {"networks": ["0123abcd"] * 5}, {"firmware": []}, {"firmware": [5, None]},
                   {"left": [0]}, {"left": None}, {"x": []}))]}
        for key, values in odd.items():
            for value in values:
                entry, kept = next(iter(good[key].items()))
                store.load({key: {"odd": value, entry: kept}, "order": [5, "light.a", None, "light.a"]})
                self.assertEqual((store[key], store["order"]), ({entry: kept}, ["light.a"]), (key, value))
        for whole in (None, 5, [], "x"):
            store.load(whole)
            self.assertEqual(store["numbers"], {})

    def test_store_tries_again(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(pathlib.Path(folder) / "saved.json")
            store["order"].append("light.a")
            with mock.patch("os.replace", side_effect=OSError("full")):
                self.assertFalse(store.save())
            self.assertTrue(store.dirty)
            self.assertTrue(store.save())
            self.assertFalse(store.dirty)
            self.assertEqual(Store(store.path)["order"], ["light.a"])

    def test_goes_on_as_an_ordinary_user(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(
                "os", getuid=mock.DEFAULT, chown=mock.DEFAULT, setgroups=mock.DEFAULT, setgid=mock.DEFAULT, setuid=mock.DEFAULT) as fake:
            order = mock.Mock()
            for name in ("setgroups", "setgid", "setuid"):
                order.attach_mock(fake[name], name)
            fake["getuid"].return_value = 0
            start.drop_rights(pathlib.Path(folder) / "lampui")
            self.assertEqual(order.mock_calls, [mock.call.setgroups([]), mock.call.setgid(1000), mock.call.setuid(1000)])
            fake["chown"].assert_called_once_with(pathlib.Path(folder) / "lampui", 1000, 1000)

    def test_start_in_home_assistant(self):
        seen = {}

        def run_app(app, **kwargs):
            import os
            seen.update(kwargs, app=app, environment=dict(os.environ))
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(start, "DATA", pathlib.Path(folder)), \
                mock.patch.object(start.web, "run_app", run_app), mock.patch("logging.basicConfig"), mock.patch.object(start, "drop_rights", wraps=start.drop_rights) as drop, \
                mock.patch.dict("os.environ", {"SUPERVISOR_TOKEN": "made-up-token"}):
            (pathlib.Path(folder) / "options.json").write_text('{"show_script_prefix": "garden"}', encoding="utf-8")
            start.main([])
            drop.assert_called_once()
        self.assertNotIn("SUPERVISOR_TOKEN", seen["environment"])
        self.assertEqual(seen["app"][server.HUB].show_prefix, "garden")
        self.assertLessEqual(seen["shutdown_timeout"], 3)
        with mock.patch.dict("os.environ", clear=True), self.assertRaises(SystemExit):
            start.main([])

    def test_page_has_no_html_from_text(self):
        for file in set((HERE.parent.parent / "addon/web").glob("*.js")) - {HERE.parent.parent / "addon/web/leaflet.js"}:       # test_satellite.py looks at that one
            for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "http://", "https://"):
                text = file.read_text(encoding="utf-8").replace("http://www.w3.org/2000/svg", "")
                if file.name == "add.js":                        # a link that the user can tap. The page itself loads nothing from there
                    text = text.replace('const SETUP = "https://github.com/linkable-hub/linkable-hub#quick-start";', "")
                self.assertNotIn(word, text, file.name)


if __name__ == "__main__":
    unittest.main()
