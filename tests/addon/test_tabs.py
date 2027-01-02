# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Groups, effects, areas and what newer bridge firmware reports, without a browser."""
import asyncio
import copy
import json
import unittest
from dataclasses import replace
from unittest import mock

from newer import NORTH, SOUTH, entity, newer, report
from test_addon import FIXTURE, FakeHomeAssistant, Live, Web, by_name, hubs, preview, until, world

from lampui import server
from lampui.calls import AreaChange, BridgeChange, Call, NotReady, Refused, check, check_area, check_bridge
from lampui.effects import PRESETS, SPEED_MAX
from lampui.store import Store

EFFECT = {"light_ids": [1, 2], "preset": "rg_color", "steps_hex": "", "speed": 50, "jump": False}
NEWER = newer(FIXTURE)


def new_home(change=None):
    raw = copy.deepcopy(NEWER)
    if change:
        change(raw)
    return hubs.FixtureHub(Store(), raw, "garden")


def own_devices(raw):
    """Two lamps that are devices of their own below the North bridge (devices: in the YAML, name: None), one of them renamed in Home Assistant; a lamp that is
    not, on the same bridge, and the bridge's own light without a name. None has an area."""
    raw = copy.deepcopy(raw)
    like = next(r for r in raw["entities"] if r["entity_id"] == "light.oak_1")
    raw["devices"] += [{"id": f"dev-{n.lower()}", "name": n, "name_by_user": by_user, "area_id": None, "via_device_id": NORTH} for n, by_user in (("Mailbox", None), ("Gate", "Garden gate"))]
    raw["entities"] += [{**like, "area_id": None, "entity_id": f"light.{lamp}", "device_id": device, "original_name": name, "unique_id": f"02:00:00:00:00:01/{sub}/light/{name or ''}"}
                        for lamp, device, name, sub in (("mailbox", "dev-mailbox", None, 7), ("mailbox_lid", "dev-mailbox", "Lid", 7), ("gate", "dev-gate", None, 8),
                                                        ("plain", NORTH, "Plain", 0), ("bare", NORTH, None, 0))]
    return raw


class AllowList(unittest.TestCase):
    def setUp(self):
        self.allowed = new_home().world.allowed()

    def no(self, *call):
        with self.assertRaises(Refused, msg=str(call)):
            check(Call(*call), self.allowed)

    def test_effects_of_the_bridge(self):
        name = "ble_bridge_north_fastcon_effect"
        for preset in PRESETS:
            check(Call("esphome", name, {**EFFECT, "preset": preset}), self.allowed)
        for wrong in ({"light_ids": []}, {"light_ids": list(range(1, 10))}, {"preset": ""}, {"preset": "x"}, {"preset": ["rg_color"]}, {"steps_hex": "0700"},
                      {"steps_hex": None}, {"speed": 0}, {"speed": SPEED_MAX + 1}, {"speed": True}, {"jump": True}, {"jump": 0}, {"more": 1}):
            self.no("esphome", name, {**EFFECT, **wrong})
        self.no("esphome", name, {k: v for k, v in EFFECT.items() if k != "jump"})
        self.no("esphome", "ble_bridge_north_fastcon_effect_group", EFFECT)

    def test_presets_are_those_of_the_firmware(self):
        import pathlib, re
        text = (pathlib.Path(__file__).resolve().parents[2] / "components/fastcon/fastcon_commands.cpp").read_text(encoding="utf-8")
        found = re.findall(r'\{"([a-z_]+)", (true|false), \{(0x[^}]*)\}\}', text)
        self.assertEqual({name for name, _, _ in found}, set(PRESETS))
        for name, jump, steps in found:
            self.assertEqual(PRESETS[name][1], "fade" if jump == "false" else "blink" if "0x00" in steps else "jump", name)

    def test_effects_of_the_lights(self):
        one = ["light.strip"]
        for name in ("Scene: Ocean", "None"):
            check(Call("light", "turn_on", {"entity_id": one, "effect": name}), self.allowed)
        for data in ({"entity_id": one, "effect": "Scene: Other"}, {"entity_id": one, "effect": ["None"]}, {"entity_id": ["light.oak_1"], "effect": "None"},
                     {"entity_id": [*one, "light.oak_1"], "effect": "Scene: Ocean"}, {"entity_id": one, "effect": "Scene: Ocean", "brightness": 5}):
            self.no("light", "turn_on", data)
        self.no("light", "turn_off", {"entity_id": one, "effect": "None"})

    def test_reports_for_all_lamps_only(self):
        name = "ble_bridge_south_fastcon_lamp_report"
        check(Call("esphome", name, {"light_ids": []}), self.allowed)
        for data in ({}, {"light_ids": [1]}, {"light_ids": None}, {"light_ids": [], "x": 1}):
            self.no("esphome", name, data)
        with self.assertRaises(Refused):                                 # firmware without the action
            check(Call("esphome", name, {"light_ids": []}), preview().world.allowed())

    def test_the_area_of_a_light_and_nothing_else(self):
        self.assertEqual(check_area(AreaChange("light.oak_1", "shed"), self.allowed), {"entity_id": "light.oak_1", "area_id": "shed"})
        self.assertEqual(check_area(AreaChange("light.oak_1", None), self.allowed), {"entity_id": "light.oak_1", "area_id": None})
        for change in (AreaChange("light.kitchen", "shed"), AreaChange("lock.front", "shed"), AreaChange("light.oak_1", "attic"), AreaChange("light.oak_1", ""),
                       AreaChange("light.oak_1", ["shed"]), AreaChange(["light.oak_1"], "shed"), AreaChange(None, None)):
            with self.assertRaises(Refused, msg=change):
                check_area(change, self.allowed)
        self.no("config", "entity_registry/update", {"entity_id": "light.oak_1", "area_id": "shed"})

    def test_the_name_and_area_of_a_bridge_and_nothing_else(self):
        for field, value in (("name_by_user", "Shed"), ("name_by_user", None), ("name_by_user", "x" * 64), ("area_id", "shed"), ("area_id", None)):
            self.assertEqual(check_bridge(BridgeChange(NORTH, field, value), self.allowed), {"device_id": NORTH, field: value})
        for change in ((NORTH, "name_by_user", ""), (NORTH, "name_by_user", " x"), (NORTH, "name_by_user", "x" * 65), (NORTH, "name_by_user", "a\nb"), (NORTH, "name_by_user", 5),
                       (NORTH, "area_id", "attic"), (NORTH, "area_id", ["shed"]), (NORTH, "disabled_by", "user"), (NORTH, "labels", None), (NORTH, ["area_id"], "shed"),
                       ("dev-kitchen", "name_by_user", "x"), ("dev-kitchen", "area_id", "shed"), (None, "area_id", None), ([NORTH], "area_id", None)):
            with self.assertRaises(Refused, msg=change):
                check_bridge(BridgeChange(*change), self.allowed)
        own = replace(self.allowed, named=self.allowed.named - {NORTH})                          # this computer's Bluetooth: an area, but no name
        check_bridge(BridgeChange(NORTH, "area_id", "shed"), own)
        with self.assertRaises(Refused):
            check_bridge(BridgeChange(NORTH, "name_by_user", "x"), own)

    def test_a_button_only_while_its_bridge_is_being_restarted(self):
        button = {"entity_id": "button.north_restart"}
        self.no("button", "press", button)
        allowed = replace(self.allowed, restart="button.north_restart")
        check(Call("button", "press", button), allowed)
        for call in (("button", "turn_on", button), ("button", "press", {"entity_id": "button.north_factory_reset"}), ("button", "press", {"entity_id": ["button.north_restart"]}),
                     ("button", "press", {**button, "x": 1}), ("button", "press", {}), ("switch", "press", button)):
            with self.assertRaises(Refused, msg=call):
                check(Call(*call), allowed)

    def test_which_button_restarts_a_bridge(self):
        """ESPHome gives the buttons for a factory reset and the safe mode the same device class."""
        def button(name="Restart", icon="mdi:restart", kind="restart", registered=None, **more):
            def change(raw):
                raw["entities"] = [e for e in raw["entities"] if not e["entity_id"].startswith("button.")]
                for i, n in enumerate([name, *more.get("others", ())]):
                    raw["entities"].append({"entity_id": f"button.x{i}", "original_name": n, "name": None, "device_id": NORTH, "area_id": None, "platform": "esphome", "disabled_by": more.get("disabled")})
                    raw["states"].append({**raw["states"][0], "entity_id": f"button.x{i}", "state": "unknown", "attributes": {"device_class": kind, **({"icon": icon} if icon else {})}})
            return new_home(change).world
        self.assertEqual(new_home().world.restart_button(NORTH), "button.north_restart")
        for kind in ({}, {"icon": None}, {"name": "Reboot bridge"}):
            self.assertEqual(button(**kind).restart_button(NORTH), "button.x0", kind)
        for kind in ({"icon": "mdi:restart-alert"}, {"kind": "update"}, {"kind": None}, {"name": "Factory reset"}, {"name": "Restart in safe mode"}, {"name": "Restart and erase"}, {"name": "Bridge"},
                     {"name": None}, {"disabled": "user"}, {"others": ["Reboot"]}):
            self.assertIsNone(button(**kind).restart_button(NORTH), kind)
        self.assertEqual([b["restart"] for b in new_home().view()["bridges"]], [True, False])
        self.assertIsNone(new_home().world.restart_button(SOUTH))
        self.assertIsNone(new_home().world.restart_button("gone"))
        there = new_home().world
        with mock.patch.object(there, "own_radio", lambda b: True):
            self.assertIsNone(there.restart_button(NORTH))

    def test_a_blank_bridge_has_the_same_fields(self):
        there = new_home().world
        self.assertEqual(set(there._blank_bridge(NORTH)), set(there.bridge_view(NORTH)))

    def test_the_area_of_a_lamp_with_its_own_device(self):
        """Home Assistant takes none for a light without a name, so the device gets it. Never the bridge, which has other lamps."""
        raw = own_devices(NEWER)
        next(r for r in raw["entities"] if r["entity_id"] == "light.gate")["name"] = "Mine"       # named by the user: an ordinary light again
        allowed = hubs.FixtureHub(Store(), raw, "garden").world.allowed()
        self.assertEqual(allowed.devices, {("light.mailbox", "dev-mailbox")})
        for area in ("shed", None):
            self.assertEqual(check_area(AreaChange("light.mailbox", area), allowed), {"entity_id": "light.mailbox", "device_id": "dev-mailbox", "area_id": area})
            for lamp in ("light.gate", "light.mailbox_lid", "light.plain", "light.bare"):
                self.assertEqual(check_area(AreaChange(lamp, area), allowed), {"entity_id": lamp, "area_id": area})
        for change in (AreaChange("light.mailbox", "attic"), AreaChange("dev-mailbox", "shed")):
            with self.assertRaises(Refused, msg=change):
                check_area(change, allowed)


class Reports(unittest.TestCase):
    def setUp(self):
        self.hub = new_home()
        self.view = self.hub.view()

    def test_numbers_from_the_bridge(self):
        oak, porch = by_name(self.view, "Oak 10"), by_name(self.view, "Porch")
        self.assertEqual((oak["number"], oak["typedNumber"], oak["toldNumber"], porch["number"]), (10, None, 10, 12))
        self.hub.store["numbers"]["light.oak_10"] = 99                    # what the user typed wins, and the page can tell the difference
        oak = by_name(self.hub.view(), "Oak 10")
        self.assertEqual((oak["number"], oak["typedNumber"], oak["toldNumber"]), (99, 99, 10))
        self.assertIsNone(by_name(self.view, "Shelf strip")["number"])

    def test_lamp_slots(self):
        """Lamps added without a new firmware: each light is on its own device below the bridge, and all are called "Light"."""
        raw = copy.deepcopy(NEWER)
        like = next(r for r in raw["entities"] if r["entity_id"] == "light.oak_1")
        for form in ("MAC/{}/light/Light", "MAC-light-light@{}"):
            devices = raw["devices"] + [{"id": f"sub{n}", "name": n, "via_device_id": NORTH, "area_id": "garden"} for n in ("Gate", "Shed")]
            entities = raw["entities"] + [{**like, "entity_id": f"light.{n.lower()}", "device_id": f"sub{n}", "area_id": None, "original_name": "Light",
                                           "unique_id": form.format(number)} for n, number in (("Gate", 4000000001), ("Shed", 12))]
            home = world.World(devices, entities, {}, raw["areas"], raw["esphome_services"])
            self.assertEqual((home.lamps["light.gate"]["device_id"], home.area("light.gate")), (NORTH, ("garden", False)))
            self.hub.world = home
            for number, lamp in ((4000000001, "40"), (12, "41")):
                self.hub.on_event("esphome.fastcon_light_entity", {"device_id": NORTH, "name": "Light", "object_id": "light", "sub_device": str(number),
                                                                   "group": "false", "light_ids": lamp}, 5)
            self.assertEqual([home.number(f"light.{n}", self.hub.store) for n in ("gate", "shed")], [40, 41])
            for wrong in ("x", "-1", "1/2", "12345678901"):
                self.hub.on_event("esphome.fastcon_light_entity", {"device_id": NORTH, "name": "Light", "object_id": "light", "sub_device": wrong,
                                                                   "group": "false", "light_ids": "50"}, 5)
            self.assertNotIn("50", str([v["lights"] for v in self.hub.store["entities"].values()]))

    def test_names_of_lamps_with_their_own_device(self):
        """Also while Home Assistant has no state of them."""
        raw = own_devices(NEWER)
        home = hubs.FixtureHub(Store(), raw, "garden").world
        self.assertEqual([home.lamp_name(f"light.{i}") for i in ("mailbox", "gate", "mailbox_lid", "plain", "bare")], ["Mailbox", "Garden gate", "Lid", "Plain", "light.bare"])
        for row in raw["entities"]:
            if row["entity_id"] in ("light.gate", "light.plain"):
                row["original_name"] = "Light"                           # a lamp slot: every lamp's light is called that
        home = hubs.FixtureHub(Store(), raw, "garden").world
        self.assertEqual([home.lamp_name(f"light.{i}") for i in ("gate", "plain")], ["Garden gate", "Light"])
        next(r for r in raw["entities"] if r["entity_id"] == "light.gate")["name"] = "Mine"
        self.assertEqual(hubs.FixtureHub(Store(), raw, "garden").world.lamp_name("light.gate"), "Mine")

    def test_groups(self):
        oaks, drive = by_name(self.view, "All oaks"), by_name(self.view, "Drive lights")
        self.assertEqual((oaks["kind"], oaks["number"], oaks["askProblem"]), ("group", None, None))
        self.assertEqual(oaks["members"], [{"number": 1, "id": "light.oak_1", "name": "Oak 1"}, {"number": 2, "id": "light.oak_2", "name": "Oak 2"},
                                           {"number": 10, "id": "light.oak_10", "name": "Oak 10"}])
        self.assertEqual((drive["kind"], drive["members"], drive["askProblem"]), ("group", None, "group"))
        self.assertNotIn("light.all_oaks", self.view["order"])
        self.hub.on_event("esphome.fastcon_light_entity", entity(NORTH, "all_oaks", "1,33")["data"], 5)
        self.assertEqual(by_name(self.hub.view(), "All oaks")["members"][1], {"number": 33, "id": None, "name": None})
        self.hub.store["kinds"]["light.all_oaks"] = "lamp"                # the user knows better
        self.assertIsNone(by_name(self.hub.view(), "All oaks")["members"])

    def test_verdicts(self):
        names = ("Oak 1", "Oak 2", "Oak 10", "Porch", "Shelf strip")
        self.assertEqual([by_name(self.view, n)["status"] for n in names], ["confirmed", "different", "no_answer", "no_answer", "unconfirmed"])
        self.assertEqual([s["verdict"] for s in by_name(self.view, "Oak 1")["signals"]], ["confirmed", "no_answer"])

    def test_a_verdict_ends_with_the_next_change(self):
        self.hub._set("light.oak_1", "on", brightness=9)
        later = hubs.now_ms() + 60_000
        with mock.patch.object(hubs, "now_ms", return_value=later):
            self.hub.world.states["light.oak_1"]["last_updated"] = hubs.datetime.fromtimestamp(later / 1000, hubs.timezone.utc).isoformat()
            self.assertEqual(by_name(self.hub.view(), "Oak 1")["status"], "unconfirmed")

    def told(self, verdict, at, device=NORTH, **more):
        self.hub.on_event("esphome.fastcon_lamp_report", report(device, 1, verdict, **more)["data"], at)

    def test_the_bridge_judges_a_command(self):
        now, white = hubs.now_ms(), {"on": True, "brightness": 255, "color": {"white": True}}
        self.hub._set("light.oak_1", "on", brightness=255, color_mode="white", rgb_color=None)
        self.hub.store["asked"]["light.oak_1"] = {**white, "at": now}
        zeros = {"on": "true", "brightness": "255", "red": "0", "green": "0", "blue": "0", "age_s": "0"}

        def status(after=1000):
            return by_name(self.hub.view(now + after + 100), "Oak 1")["status"]
        self.told("unknown", now + 2000, **zeros, warm="0", cold="0")                         # no color and no white: the bridge cannot tell, so nobody can
        self.assertEqual(status(2000), "sent")
        self.assertIsNone(by_name(self.hub.view(), "Oak 1")["said"]["color"])
        self.told("unknown", now + 2000, **zeros, warm="255", cold="255")
        self.assertEqual((status(2000), by_name(self.hub.view(), "Oak 1")["said"]["color"]), ("sent", {"white": True}))
        self.told("unknown", now + 2000, **{**zeros, "red": "9"})                             # not compared here either
        self.assertEqual(status(2000), "sent")
        self.told("asking", now + 3000)
        self.assertEqual((status(3000), status(60_000)), ("asking", "sent"))                  # not for ever
        self.told("confirmed", now + 4000, **zeros, warm="255", cold="255")
        self.assertEqual(status(4000), "confirmed")
        self.hub.store["reports"].clear()                                                    # the answer is here before the bridge's word on it
        self.hub.store["replies"]["light.oak_1"] = {"on": True, "brightness": 20, "color": None, "at": now + 2000}
        self.assertEqual(status(4000), "sent")

    def test_an_answer_from_right_before_a_command(self):
        now = hubs.now_ms()
        self.hub.world.services -= {"ble_bridge_north_fastcon_lamp_report"}                    # so that the page compares by itself
        self.hub.store["asked"]["light.oak_1"] = {"on": True, "brightness": 255, "color": {"rgb": [255, 0, 0]}, "at": now}
        self.hub.store["reports"].clear()
        self.told("different", now + 1500, on="true", brightness="20", red="255", green="0", blue="0", age_s="1")       # 1.9 s old
        self.assertLess(self.hub.store["replies"]["light.oak_1"]["at"], now)

    def test_two_bridges_do_not_agree(self):
        verdict = self.hub.world._verdict

        def row(name, heard, at):
            return {"verdict": name, "heardAt": heard, "at": at}
        for rows, wins in (([row("confirmed", 1000, 5000), row("different", 3000, 5000)], "different"),       # the newer answer
                           ([row("different", 3000, 5000), row("confirmed", 1000, 6000)], "different"),
                           ([row("confirmed", 1000, 2000), row("no_answer", None, 9000)], "confirmed"),       # the far bridge did not hear the same answer
                           ([row("confirmed", 1000, 2000), row("no_answer", None, 90_000)], "no_answer"),
                           ([row("unknown", None, 9000), row("no_answer", None, 2000)], "no_answer"), ([row("unknown", None, 5)], "unknown")):
            self.assertEqual(verdict(rows)["verdict"], wins, rows)
        self.assertIsNone(verdict([]))
        now = hubs.now_ms()                                                                  # a verdict on an older command does not hide the new one
        self.hub.store["asked"]["light.oak_1"] = {"on": True, "at": now}
        self.told("confirmed", now - 5000, device=SOUTH)
        self.told("no_answer", now + 5000)
        self.assertEqual(by_name(self.hub.view(now + 6000), "Oak 1")["status"], "sent")      # both heard the lamp a minute ago, and who asked is not told
        self.assertEqual(by_name(self.hub.view(now + 46 * 60_000), "Oak 1")["status"], "no_answer")

    def test_signal(self):
        oak, gate = by_name(self.view, "Oak 1"), next(l for l in self.view["lamps"] if l["number"] == 7)
        self.assertEqual((oak["rssi"], oak["signals"][0]["signal"], oak["signals"][0]["best"], oak["signals"][1]["signal"]), (-52, -52, -49, None))
        self.assertEqual((oak["signals"][0]["queries"], oak["signals"][0]["answered"]), (8, 6))
        self.assertEqual([s["signal"] for s in gate["signals"]], [None, -88])                # the other bridge heard it, so it is its signal
        self.assertIsNotNone(gate["heardAt"])
        self.assertAlmostEqual(self.view["now"] - oak["heardAt"], 65_000, delta=3000)
        self.assertIsNone(by_name(self.view, "Oak 10")["heardAt"])

    def test_what_the_lamp_said(self):
        said = by_name(self.view, "Oak 2")["said"]
        self.assertEqual((said["on"], said["brightness"], said["color"]), (True, 191, {"rgb": [255, 0, 0]}))
        white = next(l for l in self.view["lamps"] if l["number"] == 7)["said"]
        self.assertEqual(white["color"], {"white": True})

    def test_odd_events_change_nothing(self):
        before = json.dumps(self.hub.store.data)
        good, lights = report(NORTH, 1, "confirmed")["data"], entity(NORTH, "oak_1", "1")["data"]
        for wrong in ({"device_id": "other"}, {"light_id": "0"}, {"light_id": "x"}, {"verdict": "fine"}, {"verdict": None}, {"verdict": ["confirmed"]}):
            self.hub.on_event("esphome.fastcon_lamp_report", {**good, **wrong}, 5)
        for wrong in ({"device_id": "other"}, {"object_id": ""}, {"object_id": 5}, {"group": "yes"}, {"light_ids": ""}, {"light_ids": "1,2"}, {"light_ids": "x"},
                      {"light_ids": "256"}, {"light_ids": None}, {"light_ids": "\u00b2"}, {"group": "true", "light_ids": "1,1"}, {"group": "true", "light_ids": "1,,2"}):
            self.hub.on_event("esphome.fastcon_light_entity", {**lights, **wrong}, 5)
        self.assertEqual(json.dumps(self.hub.store.data), before)
        self.hub.on_event("esphome.fastcon_lamp_report", {**good, "signal": "loud", "signal_best": "4", "age_s": "-3", "questions": "nan"}, 5)
        self.assertEqual(self.hub.store["reports"][f"{NORTH}/1"], {
            "verdict": "confirmed", "signal": None, "best": None, "by": "this", "questions": None, "answers": 6, "heardAt": None, "at": 5})
        store = Store()
        store.load(self.hub.store.data)
        self.assertEqual(store.data, self.hub.store.data)                                    # all that is kept is also taken back

    def test_nothing_of_the_unique_ids(self):
        self.assertNotIn("made-up-light", json.dumps(self.view))

    def test_blank_lamp_has_the_same_fields(self):
        self.assertEqual(set(self.hub.world._blank_lamp("light.oak_1")), set(by_name(self.view, "Oak 1")))


class Requests(Web):
    """Only the tests here: what the base class has runs in test_addon.py."""

    async def send(self, hub, client, path, data, status=200):
        hub.sent.clear()
        answer = await self.post(client, path, data)
        self.assertEqual(answer.status, status, await answer.text())
        return await answer.json(), [(c.service, c.data) for c in hub.sent]

    async def test_area(self):
        hub = new_home()
        client = await self.client(hub)
        await self.send(hub, client, "area", {"lamps": ["light.oak_1", "light.strip"], "area": "shed"})
        self.assertEqual(hub.areas_sent, [{"entity_id": i, "area_id": "shed"} for i in ("light.oak_1", "light.strip")])
        self.assertEqual((by_name(hub.view(), "Oak 1")["area"], by_name(hub.view(), "Oak 1")["areaOwn"]), ("Shed", True))
        self.assertNotIn("shed", json.dumps(hub.store.data))                                 # Home Assistant has it, the add-on does not
        await self.send(hub, client, "area", {"lamps": ["light.oak_1"], "area": None})
        self.assertFalse(by_name(hub.view(), "Oak 1")["areaOwn"])
        hub.areas_sent.clear()
        for data in ({"lamps": ["light.oak_1"], "area": "attic"}, {"lamps": ["light.oak_1"], "area": ["shed"]}, {"lamps": ["light.kitchen"], "area": "shed"},
                     {"lamps": [], "area": "shed"}, {"lamps": ["light.oak_1"]}, {"lamps": ["light.oak_1"], "area": "shed", "name": "x"}):
            await self.send(hub, client, "area", data, 400)
        self.assertEqual((hub.sent, hub.areas_sent), ([], []))

    async def test_name_and_area_of_a_bridge(self):
        hub = new_home()
        client = await self.client(hub)
        now = lambda: next(b for b in hub.view()["bridges"] if b["id"] == NORTH)
        for typed, kept in ((" Shed bridge ", "Shed bridge"), ("", None), ("BLE Bridge North", None), (None, None)):
            await self.send(hub, client, "bridges/name", {"bridge": NORTH, "name": typed})
            self.assertEqual(hub.bridges_sent.pop(), {"device_id": NORTH, "name_by_user": kept})
            self.assertEqual((now()["name"], now()["named"]), (kept or "BLE Bridge North", kept))
        self.assertEqual(hub.world.prefix[NORTH], "ble_bridge_north")                        # its actions keep their names
        lamp = next(i for i in hub.world.lamps if hub.world.lamps[i]["device_id"] == NORTH and not hub.world.lamps[i].get("area_id"))
        for area, name in (("drive", "Driveway"), (None, None)):
            await self.send(hub, client, "bridges/area", {"bridge": NORTH, "area": area})
            self.assertEqual(hub.bridges_sent.pop(), {"device_id": NORTH, "area_id": area})
            self.assertEqual((now()["areaId"], now()["area"], hub.world.area(lamp)), (area, name, (area, False)))
        for path, data in (("name", {"bridge": NORTH}), ("name", {"bridge": NORTH, "name": "x" * 65}), ("name", {"bridge": NORTH, "name": "a\nb"}), ("name", {"bridge": NORTH, "name": 5}),
                           ("name", {"bridge": "dev-kitchen", "name": "x"}), ("name", {"bridge": [NORTH], "name": "x"}), ("area", {"bridge": NORTH, "area": "attic"}),
                           ("area", {"bridge": NORTH, "area": ["shed"]}), ("area", {"bridge": "gone", "area": None})):
            await self.send(hub, client, f"bridges/{path}", data, 400)
        for typed, why in (("x" * 65, "A name has at most 64 letters."), ("Shed\u00a0room", "This name has characters that can't be used."),
                           ("\U0001f468\u200d\U0001f467 room", "This name has characters that can't be used.")):
            self.assertEqual((await self.send(hub, client, "bridges/name", {"bridge": NORTH, "name": typed}, 400))[0], {"error": why})
        self.assertEqual((hub.sent, hub.bridges_sent), ([], []))

    async def test_a_bridge_that_is_not_added_cannot_be_changed(self):
        hub = new_home()
        client = await self.client(hub)
        await self.send(hub, client, "bridges/remove", {"bridge": NORTH})
        self.assertIn("button.north_restart", hub.world.found[NORTH]["entities"])
        for path, more in (("name", {"name": "x"}), ("area", {"area": None}), ("restart", {})):
            await self.send(hub, client, f"bridges/{path}", {"bridge": NORTH, **more}, 400)
        with self.assertRaises(Refused):
            await hub.set_bridge(NORTH, "name_by_user", "x")
        self.assertEqual((hub.sent, hub.bridges_sent), ([], []))

    async def test_restart_of_a_bridge(self):
        hub = new_home()
        client = await self.client(hub)
        _, sent = await self.send(hub, client, "bridges/restart", {"bridge": NORTH})
        self.assertEqual(sent, [("press", {"entity_id": "button.north_restart"})])
        self.assertIsNone(hub.restarting)
        with self.assertRaises(Refused):                                                         # only from there
            await hub.call(Call("button", "press", {"entity_id": "button.north_restart"}))
        for bridge in (SOUTH, "gone", None):                                                     # the first one has no such button
            await self.send(hub, client, "bridges/restart", {"bridge": bridge}, 400)
        for problem in ("A light show is running. Stop it first.", "A lamp is being searched or paired. Finish that first."):
            with mock.patch.object(hub.install, "problem", lambda b: problem):
                self.assertEqual((await self.send(hub, client, "bridges/restart", {"bridge": NORTH}, 400)), ({"error": problem}, []))
        with mock.patch.object(hub.shows, "plays_at", lambda *_: True):
            await self.send(hub, client, "bridges/restart", {"bridge": NORTH}, 400)
        hub.restarting = "button.south_restart"
        await self.send(hub, client, "bridges/restart", {"bridge": NORTH}, 400)
        self.assertEqual((hub.restarting, hub.sent), ("button.south_restart", []))
        hub.restarting = None
        for online in (False, None):
            with mock.patch.object(type(hub.world), "online", lambda *_: online):
                self.assertEqual((await self.send(hub, client, "bridges/restart", {"bridge": NORTH}, 400)), ({"error": "This bridge is offline."}, []))
        hub.world.states["button.north_restart"]["state"] = "unavailable"
        self.assertEqual((await self.send(hub, client, "bridges/restart", {"bridge": NORTH}, 400)), ({"error": "This bridge is offline."}, []))

    async def test_the_permit_ends_when_a_restart_fails(self):
        hub = new_home()
        with mock.patch.object(hub, "_send", mock.AsyncMock(side_effect=NotReady)):
            with self.assertRaises(NotReady):
                await hub.restart_bridge(NORTH)
        self.assertIsNone(hub.restarting)

    async def test_area_of_lamps_with_their_own_device(self):
        hub = hubs.FixtureHub(Store(), own_devices(NEWER), "garden")
        client = await self.client(hub)
        shown = lambda i: next((l["areaId"], l["areaOwn"]) for l in hub.view()["lamps"] if l["id"] == f"light.{i}")
        hub.world.lamps["light.mailbox"]["area_id"] = "drive"            # from before the lamp had its own device
        before = {i: shown(i) for i in ("gate", "plain", "bare", "oak_1")}
        await self.send(hub, client, "area", {"lamps": ["light.mailbox"], "area": "shed"})
        self.assertEqual(hub.areas_sent, [{"entity_id": "light.mailbox", "device_id": "dev-mailbox", "area_id": "shed"}])
        self.assertEqual(shown("mailbox"), ("shed", True))
        self.assertEqual({i: shown(i) for i in before}, before)          # the other lamps of the bridge stay where they are
        self.assertEqual(shown("mailbox_lid"), ("shed", False))          # another light on the same device moves along
        self.assertIsNone(hub.world.lamps["light.mailbox"]["area_id"])   # and the lamp has no area of its own that hides it
        await self.send(hub, client, "area", {"lamps": ["light.mailbox"], "area": None})
        self.assertEqual(shown("mailbox"), (None, False))

    async def test_area_of_only_some(self):
        hub = new_home()
        client = await self.client(hub)
        with mock.patch.object(hub, "_send_area", side_effect=[None, hubs.NotReady]):
            answer, _ = await self.send(hub, client, "area", {"lamps": ["light.oak_1", "light.oak_2"], "area": "shed"}, 503)
        self.assertEqual(answer["error"], "Changed 1 of 2 lights. Try again.")
        self.assertEqual([by_name(hub.view(), n)["area"] for n in ("Oak 1", "Oak 2")], ["Shed", "Garden"])

        async def gone(_):
            del hub.world.areas["shed"]
        with mock.patch.object(hub, "_send_area", gone):                                     # somebody deletes it meanwhile
            answer, _ = await self.send(hub, client, "area", {"lamps": ["light.oak_1", "light.oak_2"], "area": "shed"}, 503)
        self.assertEqual(answer["error"], "Changed 1 of 2 lights. The area or a light is gone from Home Assistant.")

    async def test_effect_of_lamps_and_groups(self):
        hub = new_home()
        client = await self.client(hub)
        effect = {"preset": "rg_color", "speed": 50}
        answer, sent = await self.send(hub, client, "effects/start", {"lamps": ["light.oak_1", "light.all_oaks", "light.strip", "light.drive_group"], "effect": effect})
        self.assertEqual(answer, {"done": 2, "left": 2})
        self.assertEqual(sent, [("ble_bridge_north_fastcon_effect", {**EFFECT, "light_ids": [1, 2, 10]})])       # its own bridge only, each lamp once
        view = hub.view()
        for name in ("Oak 1", "Oak 2", "Oak 10", "All oaks"):
            self.assertEqual(by_name(view, name)["effect"]["name"], "Red and green", name)
        self.assertIsNone(by_name(view, "Porch")["effect"])
        _, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.oak_1", "light.oak_10", "light.all_oaks"]})
        self.assertEqual(sent, [("turn_on", {"entity_id": ["light.oak_1"], "brightness": 255, "rgb_color": [255, 0, 0]}),
                                ("turn_off", {"entity_id": ["light.oak_10"]}),
                                ("turn_on", {"entity_id": ["light.oak_2"], "brightness": 191, "rgb_color": [0, 0, 255]})])      # each its own look, and no group
        self.assertFalse(any(l["effect"] for l in hub.view()["lamps"]))

    def answers(self, hub, lamp, state, after=60, **attributes):
        """The lamp's own answer changes what Home Assistant shows, without any command (state_from_replies)."""
        light = hub.world.states[lamp]
        light["state"] = state
        light["attributes"].update(attributes)
        light["last_updated"] = hubs.datetime.fromtimestamp(hubs.time.time() + after, hubs.timezone.utc).isoformat()

    async def test_only_a_command_ends_what_is_said_of_an_effect(self):
        hub = new_home()
        await hub.start_effect(["light.oak_1", "light.oak_2"], "r_jump", 90, None)
        self.assertFalse(by_name(hub.view(), "Oak 1")["effect"]["changed"])
        await hub.set_lights(["light.oak_1"], {"on": True})
        self.assertIsNone(by_name(hub.view(), "Oak 1")["effect"])
        self.answers(hub, "light.oak_2", "on", rgb_color=[3, 0, 200])
        self.assertTrue(by_name(hub.view(), "Oak 2")["effect"]["changed"])
        for state in ("unavailable", "off", "on"):
            self.answers(hub, "light.oak_2", state)
            self.assertIsNotNone(by_name(hub.view(), "Oak 2")["effect"], state)

    async def test_stop_restores_the_look_from_the_start(self):
        for after in (3, 60):                                                                # an answer may come early as well
            hub = new_home()
            await hub.start_effect(["light.oak_2"], "r_jump", 90, None)
            self.answers(hub, "light.oak_2", "on", after, brightness=20, rgb_color=[90, 0, 0])   # answered in the middle of a flash
            hub.view()
            await hub.start_effect(["light.oak_2"], "g_jump", 90, None)                      # one after the other: still the look before the first
            hub.sent.clear()
            await hub.stop_effect(["light.oak_2"])
            self.assertEqual([(c.service, c.data) for c in hub.sent], [("turn_on", {"entity_id": ["light.oak_2"], "brightness": 191, "rgb_color": [0, 0, 255]})])
            self.assertEqual(hub.running, {})

    async def test_stop_restores_the_command_right_before_the_start(self):
        hub, news = new_home(), []
        with mock.patch.object(hub, "_set_light", lambda lamp, call: news.append(lamp)):     # Home Assistant shows it a little later
            await hub.set_lights(["light.oak_2"], {"on": True, "brightness": 9})
            await hub.start_effect(["light.oak_2"], "r_jump", 90, None)
            await hub.stop_effect(["light.oak_2"])
            self.assertEqual(hub.sent[-1].data, {"entity_id": ["light.oak_2"], "brightness": 9, "rgb_color": [0, 0, 255]})
            await hub.set_lights(["light.oak_2"], {"on": True, "brightness": 9})
            self.answers(hub, "light.oak_2", "on", 1, brightness=60)                         # somebody else was later
            await hub.start_effect(["light.oak_2"], "r_jump", 90, None)
            await hub.stop_effect(["light.oak_2"])
        self.assertEqual(hub.sent[-1].data["brightness"], 60)
        self.assertEqual(len(news), 4)

    async def test_an_effect_is_still_known_after_a_restart(self):
        hub = new_home()
        await hub.start_effect(["light.oak_2"], "r_jump", 90, None)
        self.assertTrue(hub.store.dirty)
        kept = json.loads(json.dumps(hub.store.data))
        after = new_home()
        after.store.load(kept)
        self.assertEqual(by_name(after.view(), "Oak 2")["effect"]["name"], "Red")
        self.answers(after, "light.oak_2", "on", brightness=20)
        await after.stop_effect(["light.oak_2"])
        self.assertEqual((after.sent[-1].service, after.sent[-1].data["brightness"]), ("turn_on", 191))
        good = kept["running"]["light.oak_2"]
        for wrong in ({"preset": "x"}, {"preset": ["r_jump"]}, {"speed": 0}, {"at": None}, {"look": {"on": 1}}, {"look": {"on": True, "at": 5}}, {"more": 1}):
            after.store.load({"running": {"light.oak_2": {**good, **wrong}}})
            self.assertEqual(after.running, {}, wrong)
        after.store.load({"running": {"light.oak_2": {**good, "look": None}}})
        self.assertEqual(len(after.running), 1)
        self.assertIsNone(by_name(after.view(hubs.now_ms() + 86_400_000), "Oak 2")["effect"])        # DOCS.md: a day
        self.assertEqual((after.running, after.store.dirty), ({}, True))

    async def test_stop_does_not_switch_on_a_lamp_that_nobody_knows(self):
        hub = new_home()
        client = await self.client(hub)
        hub.world.states["light.oak_2"].update(state="unknown", attributes={})
        answer, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.oak_2"]}, 503)
        self.assertEqual(sent, [])
        self.assertIn("Not known for Oak 2", answer["error"])
        answer, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.oak_1", "light.oak_2"]})
        self.assertEqual((answer["done"], [d["entity_id"] for _, d in sent]), (1, [["light.oak_1"]]))
        self.assertIn("Not known for Oak 2", answer["note"])
        await hub.start_effect(["light.oak_2"], "r_jump", 90, None)                          # here an effect must end, but not in white
        _, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.oak_2"]})
        self.assertEqual(sent, [("turn_off", {"entity_id": ["light.oak_2"]})])
        hub.world.states["light.strip"]["state"] = "unknown"
        self.assertIsNone(hub.world.no_effect("light.strip"))
        _, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.strip"]}, 503)
        self.assertEqual(sent, [])

    # Somebody switched a lamp off in Home Assistant, while the page still lists its effect.

    async def test_stop_does_not_switch_on_what_somebody_switched_off(self):
        before = new_home()
        await before.start_effect(["light.oak_2"], "r_jump", 90, None)
        off = ("turn_off", {"entity_id": ["light.oak_2"]})
        for lamps in (["light.oak_2"], ["light.oak_1", "light.oak_2"]):                      # Stop, and Stop all, after a restart
            hub = new_home()
            hub.store.load(json.loads(json.dumps(before.store.data)))
            client = await self.client(hub)
            self.answers(hub, "light.oak_2", "off")
            answer, sent = await self.send(hub, client, "effects/stop", {"lamps": lamps})
            self.assertEqual([c for c in sent if "light.oak_2" in c[1]["entity_id"]], [off])
            self.assertEqual((len(sent), answer["note"]), (len(lamps), "Oak 2 stays off."))
            self.assertEqual(hub.running, {})

    async def test_a_second_effect_on_a_lamp_that_was_switched_off(self):
        hub = new_home()
        await hub.start_effect(["light.oak_2"], "r_jump", 90, None)
        self.answers(hub, "light.oak_2", "off")
        await hub.start_effect(["light.oak_2"], "g_jump", 90, None)
        self.assertEqual(hub.running["light.oak_2"]["look"]["on"], False)
        self.answers(hub, "light.oak_2", "on", 61, brightness=191)                           # an answer in the middle of the second one
        await hub.stop_effect(["light.oak_2"])
        self.assertEqual(hub.sent[-1].service, "turn_off")

    async def test_an_off_from_before_the_start_does_not_count(self):
        hub = new_home()
        hub._set("light.oak_2", "off")
        self.answers(hub, "light.oak_2", "off", -5)
        with mock.patch.object(hub, "_set_light"):                                           # Home Assistant does not show the command yet
            await hub.set_lights(["light.oak_2"], {"on": True, "brightness": 9})
            await hub.start_effect(["light.oak_2"], "r_jump", 90, None)
            await hub.start_effect(["light.oak_2"], "g_jump", 90, None)
            _, note = await hub.stop_effect(["light.oak_2"])
        self.assertEqual((hub.sent[-1].service, hub.sent[-1].data["white"], note), ("turn_on", 9, ""))

    async def test_a_late_start_on_a_lamp_that_was_switched_off(self):
        for after in (60, 0):
            hub = new_home()
            go, send = asyncio.Event(), hub._send

            async def slow(call):
                if "effect" in call.service:
                    await go.wait()
                    raise asyncio.TimeoutError
                await send(call)
            with mock.patch.object(hub, "_send", slow):
                start = asyncio.create_task(hub.start_effect(["light.oak_2"], "r_jump", 90, None))
                await until(lambda: hub.running)
                await hub.stop_effect(["light.oak_2"])
                self.answers(hub, "light.oak_2", "off", after)
                await asyncio.sleep(0.02)
                go.set()
                with self.assertRaisesRegex(hubs.PartlyDone, "Stopped\\..*Oak 2 stays off"):
                    await asyncio.wait_for(start, 5)
            self.assertEqual([c.service for c in hub.sent if c.domain == "light"], ["turn_on", "turn_off"])

    async def test_a_group_that_was_switched_off(self):
        hub = self.with_33()
        client = await self.client(hub)
        await hub.start_effect(["light.all_oaks"], "r_jump", 90, None)
        for lamp in ("light.all_oaks", "light.oak_1", "light.oak_10"):
            self.answers(hub, lamp, "off")
        answer, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.all_oaks"]})
        self.assertEqual([s for s, _ in sent], ["turn_off"] * len(sent))
        self.assertEqual(sent[0][1]["entity_id"], ["light.all_oaks"])
        self.assertEqual({i for _, d in sent for i in d["entity_id"]}, {"light.all_oaks", "light.oak_1", "light.oak_10"})
        self.assertIn("All oaks, Oak 1 stay off.", answer["note"])
        self.assertEqual(hub.running, {})

    # A group with a lamp that has no light of its own: 33. Oak 10 is off.

    def with_33(self):
        hub = new_home()
        hub.on_event("esphome.fastcon_light_entity", entity(NORTH, "all_oaks", "1,10,33")["data"], 5)
        return hub

    async def test_stop_of_a_group_with_a_lamp_without_a_light(self):
        hub = self.with_33()
        client = await self.client(hub)
        await hub.start_effect(["light.all_oaks"], "rg_color", 50, None)
        answer, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.all_oaks"]})
        self.assertEqual([d["entity_id"] for _, d in sent], [["light.all_oaks"], ["light.oak_1"], ["light.oak_10"]])      # the group first
        self.assertEqual(sent[2][0], "turn_off")                                             # it was dark before, and is again
        self.assertEqual(answer["note"], "Check lamp 33 in All oaks: the look from before is not known.")
        self.assertEqual(hub.running, {})

    async def test_the_effect_of_a_group_ends_only_with_a_command_to_the_group(self):
        hub = self.with_33()
        await hub.start_effect(["light.all_oaks"], "r_jump", 90, None)
        await hub.set_lights(["light.oak_1", "light.oak_10"], {"on": True})
        self.answers(hub, "light.all_oaks", "on", brightness=3, rgb_color=[1, 2, 3])         # it shows what its last lamp got
        view = hub.view()
        self.assertEqual([bool(by_name(view, n)["effect"]) for n in ("Oak 1", "Oak 10", "All oaks")], [False, False, True])
        await hub.stop_effect(["light.oak_1", "light.oak_10"])
        self.assertIn("light.all_oaks", hub.running)
        await hub.set_lights(["light.all_oaks"], {"on": True})
        self.assertEqual(hub.running, {})

    async def test_stop_leaves_a_group_alone_that_runs_nothing(self):
        hub = self.with_33()
        client = await self.client(hub)
        answer, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.all_oaks"]})
        self.assertEqual([(s, d["entity_id"]) for s, d in sent], [("turn_on", ["light.oak_1"]), ("turn_off", ["light.oak_10"])])
        self.assertIn("Not sent to lamp 33 in All oaks", answer["note"])
        answer, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.drive_group"]}, 503)       # nobody told its lamps
        self.assertEqual(sent, [])
        self.assertIn("Not sent to Drive lights", answer["error"])
        answer, _ = await self.send(hub, client, "effects/stop", {"lamps": ["light.drive_group", "light.oak_1"]})
        self.assertEqual(answer["done"], 1)
        hub.on_event("esphome.fastcon_light_entity", entity(NORTH, "all_oaks", "1,10,33,34")["data"], 5)
        self.answers(hub, "light.all_oaks", "unavailable")                                   # it gets nothing, so this does not matter
        answer, _ = await self.send(hub, client, "effects/stop", {"lamps": ["light.all_oaks"]})
        self.assertIn("Not sent to lamps 33, 34 in All oaks", answer["note"])
        self.answers(hub, "light.oak_1", "unavailable")
        with self.assertRaisesRegex(hubs.PartlyDone, "^Not reachable: Oak 1. "):
            await hub.stop_effect(["light.oak_1"])

    async def test_a_lamp_that_the_group_switched_on_and_that_did_not_answer(self):
        hub = self.with_33()
        await hub.start_effect(["light.all_oaks"], "r_jump", 90, None)
        send = hub._send

        async def refuse(call):
            if call.data.get("entity_id") == ["light.oak_10"]:
                raise hubs.NotTaken
            await send(call)
        with mock.patch.object(hub, "_send", refuse), self.assertRaisesRegex(
                hubs.PartlyDone, "Not stopped: Oak 10. Try again. Maybe on now, but off before: Oak 10. Check lamp 33"):
            await hub.stop_effect(["light.all_oaks"])
        self.assertEqual(set(hub.running), {"light.oak_10"})
        hub.running["light.all_oaks"] = {**hub.running["light.oak_10"], "look": {"on": True, "brightness": 5, "color": None}}

        async def refuse_both(call):
            if call.data.get("entity_id") != ["light.oak_1"]:
                raise hubs.NotTaken
        with mock.patch.object(hub, "_send", refuse_both), self.assertRaises(hubs.PartlyDone) as told:
            await hub.stop_effect(["light.all_oaks"])
        self.assertNotIn("Off before", str(told.exception))                                  # the group's call had no effect
        del hub.running["light.all_oaks"]
        hub.sent.clear()
        await hub.stop_effect(["light.oak_10"])                                              # and the next one still knows that it was off
        self.assertEqual([(c.service, c.data["entity_id"]) for c in hub.sent], [("turn_off", ["light.oak_10"])])
        self.assertEqual(hub.running, {})

    async def slow_group(self, hub, answer=None, last=None):
        """Stop for the group, whose call gets its answer only after the others."""
        send, go = hub._send, asyncio.Event()

        async def slow(call):
            if call.domain == "light" and call.data["entity_id"] == ["light.all_oaks"]:
                await go.wait()
                await send(call)
                if answer:
                    raise answer
            elif go.is_set() and last:
                raise last
            else:
                await send(call)
        with mock.patch.object(hub, "_send", slow), mock.patch.object(hubs, "STOP_WAIT_S", 0.05):
            with self.assertRaisesRegex(hubs.PartlyDone, "No answer yet: All oaks"):
                await hub.stop_effect(["light.all_oaks"])
            self.assertEqual(set(hub.running), {"light.all_oaks"})
            yield
            go.set()
            await until(lambda: not hub.tasks)
        yield

    async def test_a_group_that_answers_after_its_lamps(self):
        for answer, last, left in ((None, None, set()), (asyncio.TimeoutError, None, {"light.all_oaks"}), (None, hubs.NotTaken, {"light.oak_1", "light.oak_10"})):
            hub = self.with_33()
            await hub.start_effect(["light.all_oaks"], "r_jump", 90, None)
            hub.sent.clear()
            async for _ in self.slow_group(hub, answer, last):
                pass
            sent = [(c.service, c.data["entity_id"][0]) for c in hub.sent]
            lamps = [("turn_on", "light.oak_1"), ("turn_off", "light.oak_10")]
            self.assertEqual(sent, [*lamps, ("turn_on", "light.all_oaks"), *([] if last else lamps)])       # once more, after the group
            self.assertEqual(set(hub.running), left)
            if not last:
                self.assertFalse(hub.world.look("light.oak_10")["on"])

    async def test_a_late_group_does_not_undo_a_newer_command(self):
        hub = self.with_33()
        await hub.start_effect(["light.all_oaks"], "r_jump", 90, None)
        steps = self.slow_group(hub)
        await anext(steps)
        await hub.set_lights(["light.oak_1"], {"on": True, "color": {"rgb": [1, 2, 3]}})
        await hub.start_effect(["light.oak_10"], "g_jump", 5, None)
        hub.sent.clear()
        async for _ in steps:
            pass
        self.assertEqual([c.data["entity_id"] for c in hub.sent], [["light.all_oaks"]])
        self.assertEqual({k: v["preset"] for k, v in hub.running.items()}, {"light.oak_10": "g_jump"})

    async def test_a_late_answer_to_stop_does_not_end_a_newer_effect(self):
        hub = new_home()
        await hub.start_effect(["light.oak_2"], "r_jump", 90, None)
        go, send = asyncio.Event(), hub._send

        async def slow(call):
            if call.domain == "light":
                await go.wait()
            await send(call)
        with mock.patch.object(hub, "_send", slow), mock.patch.object(hubs, "STOP_WAIT_S", 0.05):
            with self.assertRaises(hubs.PartlyDone):
                await hub.stop_effect(["light.oak_2"])
            await hub.start_effect(["light.oak_2"], "g_jump", 5, None)
            go.set()
            await until(lambda: not hub.tasks)
        self.assertEqual(by_name(hub.view(), "Oak 2")["effect"]["name"], "Green")
        self.assertNotIn("light.oak_2", hub.store["asked"])

    async def test_stop_while_a_start_has_no_answer(self):
        for end, stop_fails in ((None, False), (asyncio.TimeoutError, False), (asyncio.TimeoutError, True), (hubs.NotTaken, False)):
            hub = new_home()
            go, send, broken = asyncio.Event(), hub._send, []

            async def slow(call):
                if "effect" in call.service:
                    await go.wait()
                    if end:
                        raise end
                elif broken:
                    raise hubs.NotReady
                await send(call)
            with mock.patch.object(hub, "_send", slow):
                start = asyncio.create_task(hub.start_effect(["light.oak_1", "light.oak_2"], "r_jump", 90, None))
                await until(lambda: hub.running)
                await hub.stop_effect(["light.oak_2"])
                self.assertEqual(set(hub.running), {"light.oak_1"})
                self.answers(hub, "light.oak_2", "on", brightness=20)
                broken += [1] * stop_fails
                go.set()
                with self.assertRaisesRegex(*(hubs.NotTaken, "") if end is hubs.NotTaken else (hubs.PartlyDone, "Stopped\\.")) as told:
                    await asyncio.wait_for(start, 5)
            stops = [c.data for c in hub.sent if c.domain == "light"]
            look = {"entity_id": ["light.oak_2"], "brightness": 191, "rgb_color": [0, 0, 255]}
            self.assertEqual(stops, [look] * (1 if stop_fails or end is hubs.NotTaken else 2), end)
            self.assertEqual(set(hub.running), set() if end is hubs.NotTaken else {"light.oak_1", "light.oak_2"} if stop_fails else {"light.oak_1"})
            self.assertEqual("Press Stop again" in str(told.exception), stop_fails)
            self.assertEqual(hub.effect_stops, 1)                                            # it does not end what was asked for after it

    async def test_a_start_counts_from_before_its_text_came(self):
        hub = new_home()
        client = await self.client(hub)
        body = json.dumps({"lamps": ["light.oak_1"], "effect": {"preset": "r_jump", "speed": 5}}).encode()
        came, reading, read = asyncio.Event(), [], server.body

        async def slowly():
            yield body[:10]
            await came.wait()
            yield body[10:]

        def begins(*args):
            reading.append(1)
            return read(*args)
        with mock.patch.object(server, "body", begins):
            start = asyncio.create_task(client.post("/api/effects/start", data=slowly(), headers={**self.HEAD, "Content-Type": "application/json"}))
            await until(lambda: reading)
            await hub.stop_effect(["light.oak_1"])
            came.set()
            self.assertEqual((await start).status, 409)
        self.assertEqual(hub.running, {})

    async def test_stop_does_not_wait_and_ends_waiting_starts(self):
        hub = new_home()
        client = await self.client(hub)
        hub.free_at = hubs.time.monotonic() + 60
        await hub.turn.acquire()

        def let_go():
            hub.free_at = 0
            if hub.turn.locked():
                hub.turn.release()
        self.addCleanup(let_go)                                                              # else a failure here hangs
        oak = asyncio.create_task(self.post(client, "effects/start", {"lamps": ["light.all_oaks"], "effect": {"preset": "r_jump", "speed": 5}}))
        porch = asyncio.create_task(self.post(client, "effects/start", {"lamps": ["light.porch"], "effect": {"preset": "r_jump", "speed": 5}}))
        await until(lambda: len(hub.turn._waiters or ()) == 2)
        answer = await asyncio.wait_for(self.post(client, "effects/stop", {"lamps": ["light.oak_1"]}), 2)
        self.assertEqual((answer.status, [c.service for c in hub.sent]), (200, ["turn_on"]))
        hub.sent.clear()
        let_go()
        self.assertEqual(((await oak).status, (await (await oak).json())["error"]), (409, "Stopped. The effect was not started."))
        self.assertEqual((await porch).status, 200)                                          # nobody stopped that one
        self.assertEqual([c.data["light_ids"] for c in hub.sent], [[12]])

    def many(self, hub):
        """Ten lamps for one bridge: two parts of a start."""
        hub.on_event("esphome.fastcon_light_entity", entity(NORTH, "all_oaks", "1,2,10,31,32,33,34,35,36,37")["data"], 5)
        return ["light.oak_1", "light.all_oaks"]

    async def test_stop_in_the_middle_of_a_start(self):
        hub = new_home()
        lamps, seen, send = self.many(hub), [], hub._send

        async def stop_then(call):
            if "effect" in call.service and not seen:
                seen.append({i: by_name(hub.view(), n)["effect"] for i, n in (("a", "Oak 1"), ("b", "Oak 10"))})      # marked before it is sent
                await asyncio.wait_for(hub.stop_effect(["light.oak_1"]), 5)
            await send(call)
        with mock.patch.object(hub, "_send", stop_then), self.assertRaisesRegex(hubs.PartlyDone, "1 of 2 lights"):
            await hub.start_effect(lamps, "r_jump", 5, None)
        self.assertEqual((seen[0]["a"]["name"], seen[0]["b"]["name"]), ("Red", "Red"))
        self.assertEqual(len([c for c in hub.sent if "effect" in c.service]), 1)

    async def test_an_effect_without_an_answer_may_run(self):
        for error, runs in ((asyncio.TimeoutError, True), (hubs.NotReady, True), (hubs.NotTaken, False)):
            hub = new_home()
            with mock.patch.object(hub, "_send", side_effect=error), self.assertRaises(hubs.PartlyDone if runs else hubs.NotTaken):
                await hub.start_effect(["light.oak_1"], "r_jump", 5, None)
            self.assertEqual("light.oak_1" in hub.running, runs, error)

    async def test_stop_tells_who_did_not(self):
        hub = new_home()
        client = await self.client(hub)
        lamps = ["light.oak_1", "light.oak_2", "light.oak_10"]
        await hub.start_effect(lamps, "r_jump", 5, None)

        async def send(call):
            if "light.oak_2" in call.data["entity_id"]:
                raise hubs.NotTaken
            if "light.oak_10" in call.data["entity_id"]:
                await asyncio.sleep(0.4)
        with mock.patch.object(hub, "_send", send), mock.patch.object(hubs, "STOP_WAIT_S", 0.1):
            answer = await self.post(client, "effects/stop", {"lamps": lamps})
            self.assertEqual((answer.status, (await answer.json())["error"]), (
                503, "Not stopped: Oak 2. Try again. No answer yet: Oak 10. Still running? Try again."))
            self.assertEqual(set(hub.running), {"light.oak_2", "light.oak_10"})
            await until(lambda: set(hub.running) == {"light.oak_2"})                          # its answer came after all
            for lamp, text in (("light.oak_2", "Not stopped: Oak 2"), ("light.oak_10", "No answer yet: Oak 10")):
                with self.assertRaisesRegex(hubs.PartlyDone, text):
                    await hub.stop_effect(["light.oak_1", lamp])

    async def test_stop_of_a_lamp_that_is_not_reachable(self):
        hub = new_home()
        await hub.start_effect(["light.oak_1"], "r_jump", 5, None)
        hub.world.states["light.oak_1"]["state"] = "unavailable"
        with self.assertRaisesRegex(hubs.PartlyDone, "Not reachable: Oak 1"):
            await hub.stop_effect(["light.oak_1"])
        self.assertIn("light.oak_1", hub.running)

    async def test_stop_paces_only_a_long_list(self):
        def more(raw):
            old, state = (next(x for x in raw[k] if x["entity_id"] == "light.oak_1") for k in ("entities", "states"))
            raw["entities"] += [{**old, "entity_id": f"light.x{i}", "unique_id": f"x{i}"} for i in range(20)]
            raw["states"] += [{**state, "entity_id": f"light.x{i}"} for i in range(20)]
        hub, waits = new_home(more), []
        hub.pause = 1.5

        async def sleep(seconds):
            waits.append((round(seconds, 2), len(hub.sent)))
        with mock.patch.object(hubs.asyncio, "sleep", sleep):
            await hub.stop_effect([f"light.x{i}" for i in range(20)])
        self.assertEqual([len(c.data["entity_id"]) for c in hub.sent], [16, 4])
        self.assertEqual([s for s, _ in waits], [1.5])

    async def test_effect_of_a_light_itself(self):
        hub = new_home()
        client = await self.client(hub)
        lamps = ["light.strip", "light.oak_1"]
        strip = by_name(hub.view(), "Shelf strip")
        self.assertEqual((strip["effectBy"], strip["effect"], strip["effects"]), ("light", None, [
            {"name": "Scene: Sunrise"}, {"name": "Scene: Disco"}, {"name": "Scene: Ocean"}]))
        answer, sent = await self.send(hub, client, "effects/start", {"lamps": lamps, "effect": {"name": "Scene: Disco"}})
        self.assertEqual((answer, sent), ({"done": 1, "left": 1}, [("turn_on", {"entity_id": ["light.strip"], "effect": "Scene: Disco"})]))
        self.assertEqual(by_name(hub.view(), "Shelf strip")["effect"], {"name": "Scene: Disco", "at": None})
        _, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.strip"]})
        self.assertEqual(sent, [("turn_on", {"entity_id": ["light.strip"], "effect": "None"})])
        self.assertIsNone(by_name(hub.view(), "Shelf strip")["effect"])
        _, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.strip"]})       # Home Assistant may be wrong about it
        self.assertEqual(sent, [("turn_on", {"entity_id": ["light.strip"], "effect": "None"})])
        hub._set("light.strip", "off")
        _, sent = await self.send(hub, client, "effects/stop", {"lamps": ["light.strip"]})       # but a dark one stays dark
        self.assertEqual(sent, [("turn_off", {"entity_id": ["light.strip"]})])

    async def test_wrong_effects(self):
        hub = new_home()
        client = await self.client(hub)
        oak = ["light.oak_1"]
        for effect in (None, {}, "rg_color", {"preset": "rg_color"}, {"preset": "x", "speed": 5}, {"preset": "rg_color", "speed": 0}, {"preset": "rg_color", "speed": 102},
                       {"preset": "rg_color", "speed": "5"}, {"preset": ["rg_color"], "speed": 5}, {"name": "Scene: Ocean"}, {"name": None}, {"name": ["x"]},
                       {"preset": "rg_color", "speed": 5, "steps_hex": "07"}, {"name": "None", "preset": "rg_color", "speed": 5}):
            await self.send(hub, client, "effects/start", {"lamps": oak, "effect": effect}, 400)
        self.assertEqual(hub.sent, [])

    async def test_a_group_asks_and_blinks_its_lamps(self):
        hub = new_home()
        client = await self.client(hub)
        _, sent = await self.send(hub, client, "ask", {"lamps": ["light.all_oaks"]})
        self.assertEqual(sent[0], ("ble_bridge_north_fastcon_query_state", {"light_ids": [1, 2, 10], "kind": 0}))
        self.assertEqual(by_name(hub.view(), "Oak 10")["status"], "asking")
        await self.send(hub, client, "ask", {"lamps": ["light.drive_group"]}, 400)
        _, sent = await self.send(hub, client, "identify", {"lamps": ["light.all_oaks"]})
        self.assertEqual(sent, [("ble_bridge_north_fastcon_lamp_identify", {"light_ids": [1, 2, 10], "times": 3})])

    async def test_a_command_to_a_group_is_one_to_its_lamps(self):
        hub = new_home()
        await hub.set_lights(["light.all_oaks"], {"on": True, "color": {"rgb": [255, 0, 0]}, "brightness": 255})
        now = hubs.now_ms()
        self.assertEqual(by_name(hub.view(), "Oak 1")["status"], "sent")                    # the old verdict does not count any more
        hub.on_event("esphome.fastcon_lamp_report", report(NORTH, 1, "confirmed", on="true", brightness="255", red="255", green="0", blue="0", age_s="0")["data"], now + 10)
        self.assertEqual(by_name(hub.view(), "Oak 1")["status"], "confirmed")

    async def test_what_the_bridge_tells_is_not_stored_as_typed(self):
        hub = new_home()
        client = await self.client(hub)
        await self.send(hub, client, "lamp", {"lamp": "light.oak_10", "number": 10, "kind": "lamp"})
        self.assertNotIn("light.oak_10", {**hub.store["numbers"], **hub.store["kinds"]})
        await self.send(hub, client, "lamp", {"lamp": "light.oak_10", "number": 11, "kind": None})
        self.assertEqual(by_name(hub.view(), "Oak 10")["number"], 11)
        await self.send(hub, client, "lamp", {"lamp": "light.oak_10", "number": 12, "kind": None}, 400)       # the porch has it, says the bridge


class NewerHomeAssistant(FakeHomeAssistant):
    def __init__(self):
        super().__init__()
        self.raw = copy.deepcopy(NEWER)


class LiveTabs(Live):
    async def asyncSetUp(self):
        with mock.patch("test_addon.FakeHomeAssistant", NewerHomeAssistant):
            await super().asyncSetUp()

    def calls(self, end):
        return [c["service_data"] for c in self.fake.commands if c["type"] == "call_service" and c["service"].endswith(end)]

    async def test_asks_each_bridge_once_for_its_reports(self):
        hub = await self.hub()
        await until(lambda: len(self.calls("fastcon_lamp_report")) == 2)
        first = hub.world
        await self.fake.fire("service_registered", {})
        await until(lambda: hub.world is not first)
        await asyncio.sleep(0.1)
        self.assertEqual(self.calls("fastcon_lamp_report"), [{"light_ids": []}] * 2)
        await self.fake.ws.close()                                       # and again after it was away: what was told meanwhile is lost
        await until(lambda: len(self.calls("fastcon_lamp_report")) == 4)

    async def test_older_firmware_is_not_asked(self):
        for name in [n for n in self.fake.raw["esphome_services"] if n.endswith("lamp_report")]:
            del self.fake.raw["esphome_services"][name]
        hub = await self.hub()
        await until(lambda: hub.world)
        await asyncio.sleep(0.1)
        self.assertEqual(self.calls("fastcon_lamp_report"), [])

    async def test_events_arrive_and_outlast_a_reload(self):
        hub = await self.hub()
        await until(lambda: hub.world)
        await self.fake.fire("esphome.fastcon_light_entity", entity(NORTH, "all_oaks", "1,2")["data"])
        await self.fake.fire("esphome.fastcon_lamp_report", report(SOUTH, 1, "confirmed", signal="-61", age_s="4")["data"])
        await until(lambda: by_name(hub.view(), "Oak 1")["rssi"] == -61)
        first = hub.world
        await self.fake.fire("entity_registry_updated", {})
        await until(lambda: hub.world is not first)
        self.assertEqual([m["number"] for m in by_name(hub.view(), "All oaks")["members"]], [1, 2])

    async def test_the_area_goes_to_home_assistant(self):
        hub = await self.hub()
        await until(lambda: hub.world)
        self.fake.commands.clear()
        await hub.set_area(["light.oak_1"], "shed")
        sent = [{k: v for k, v in c.items() if k != "id"} for c in self.fake.commands if c["type"].startswith("config/entity_registry/up")]
        self.assertEqual(sent, [{"type": "config/entity_registry/update", "entity_id": "light.oak_1", "area_id": "shed"}])
        for lamp, area in (("light.kitchen", "shed"), ("light.oak_1", "attic")):
            with self.assertRaises(Refused):
                await hub.set_area([lamp], area)
        with self.assertRaises(Refused):
            await hub._read("config/entity_registry/update")
        self.assertEqual(len([c for c in self.fake.commands if "update" in c["type"]]), 1)

    async def test_the_area_of_a_lamp_with_its_own_device(self):
        self.fake.raw = own_devices(self.fake.raw)
        next(r for r in self.fake.raw["entities"] if r["entity_id"] == "light.gate")["area_id"] = "drive"       # one from before, which would hide the new one
        hub = await self.hub()
        await until(lambda: hub.world)
        self.fake.commands.clear()
        await hub.set_area(["light.mailbox", "light.gate", "light.plain"], "shed")
        device, entity = "config/device_registry/update", "config/entity_registry/update"
        self.assertEqual([{k: v for k, v in c.items() if k != "id"} for c in self.fake.commands if c["type"] in (device, entity)], [
            {"type": device, "device_id": "dev-mailbox", "area_id": "shed"},
            {"type": device, "device_id": "dev-gate", "area_id": "shed"}, {"type": entity, "entity_id": "light.gate", "area_id": None},
            {"type": entity, "entity_id": "light.plain", "area_id": "shed"}])
        self.assertEqual({hub.world.area(f"light.{i}") for i in ("mailbox", "gate", "plain")}, {("shed", True)})

    async def test_name_area_and_restart_of_a_bridge_go_to_home_assistant(self):
        hub = await self.hub()
        await until(lambda: hub.world)
        self.fake.commands.clear()
        await hub.set_bridge(NORTH, "name_by_user", "Shed bridge")
        await hub.set_bridge(NORTH, "area_id", None)
        await hub.restart_bridge(NORTH)
        device = {"type": "config/device_registry/update", "device_id": NORTH}
        self.assertEqual([{k: v for k, v in c.items() if k != "id"} for c in self.fake.commands if "update" in c["type"] or c.get("domain") == "button"], [
            {**device, "name_by_user": "Shed bridge"}, {**device, "area_id": None},
            {"type": "call_service", "domain": "button", "service": "press", "service_data": {"entity_id": "button.north_restart"}}])
        with self.assertRaises(Refused):
            await hub._read("config/device_registry/update")

    async def test_an_area_set_in_home_assistant_appears(self):
        hub = await self.hub()
        await until(lambda: hub.world)
        self.fake.raw["areas"].append({"area_id": "attic", "name": "Attic"})
        next(e for e in self.fake.raw["entities"] if e["entity_id"] == "light.oak_1")["area_id"] = "attic"
        await self.fake.fire("entity_registry_updated", {"action": "update"})
        await until(lambda: hub.world and by_name(hub.view(), "Oak 1")["area"] == "Attic")


def load_tests(loader, _tests, _pattern):
    """Only what is written in this file, not what the classes above inherit."""
    suite = unittest.TestSuite()
    for case in (AllowList, Reports, Requests, LiveTabs):
        suite.addTests(case(name) for name in vars(case) if name.startswith("test_"))
    return suite


if __name__ == "__main__":
    unittest.main()
