# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Which firmware a bridge has, whether there is a newer one, and what waits for a new flash. Everything here is made up."""
import copy
import dataclasses
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "addon"))

import newer                                                        # noqa: E402
import test_addon                                                   # noqa: E402
from lampui import hub as hubs, support, version, world             # noqa: E402
from lampui.networks import Lamp, Networks                          # noqa: E402
from lampui.store import Store                                      # noqa: E402

NORTH, SOUTH = newer.NORTH, newer.SOUTH
SENSOR = "sensor.north_firmware"
KEY = bytes.fromhex("1234abcd")
NEW = Lamp(90, "Gate", "rgbw", 43169, "2aad00000001")


def home(change=None):
    raw = newer.newer(test_addon.FIXTURE)
    # These two never said which lamps they stand for. Without them, the add-on is sure: light.switch_lamp only goes on and off, so it is no FastCon lamp.
    silent = {"light.strip", "light.drive_group"}
    for rows in ("entities", "states"):
        raw[rows] = [r for r in raw[rows] if r["entity_id"] not in silent]
    if change:
        change(raw)
    return hubs.FixtureHub(Store(), raw, "garden")


def of(hub, bridge=NORTH):
    return next(b["firmware"] for b in hub.view()["bridges"] if b["id"] == bridge)


def row(raw, table, entity):
    return next(r for r in raw[table] if r["entity_id"] == entity)


def only(raw, gone):
    """Without this light."""
    for rows in ("entities", "states"):
        raw[rows] = [r for r in raw[rows] if r["entity_id"] != gone]


class Version(unittest.TestCase):
    def says(self, value, own="0.2.0-beta.2"):
        with mock.patch.object(world, "FIRMWARE_SINCE", own):
            return of(home(lambda raw: row(raw, "states", SENSOR).update(state=value)))

    def test_older_same_and_newer(self):
        for said, own, state in (("0.2.0-beta.2", "0.2.0-beta.2", "current"), ("0.2.0-beta.1", "0.2.0-beta.2", "update"), ("0.2.0-beta.2", "0.2.0-beta.10", "update"),
                                 ("0.2.0-beta.2", "0.2.0", "update"), ("0.9.0", "0.10.0", "update"), ("0.2.0", "0.2.0-beta.2", "current"), ("0.2.0", "0.2.0", "current"),
                                 ("0.3.0-beta.1", "0.2.0", "current")):
            self.assertEqual(self.says(said, own), {"version": said, "newest": version(), "state": state, "waiting": []}, (said, own))

    def test_no_guess(self):
        unknown = {"version": None, "newest": version(), "state": "unknown", "waiting": []}
        for value in ("unavailable", "unknown", "", "0.2", "v0.2.0", "0.2.0-dev", "<b>0.2.0</b>", "0.2.0\n"):
            self.assertEqual(self.says(value), unknown, value)

        def gone(raw):
            raw["entities"].remove(row(raw, "entities", SENSOR))
        for change in (gone, lambda raw: row(raw, "entities", SENSOR).update(disabled_by="user"), lambda raw: row(raw, "entities", SENSOR).update(platform="template"),
                       lambda raw: raw["states"].remove(row(raw, "states", SENSOR))):
            self.assertEqual(of(home(change)), unknown)
        self.assertEqual({b["firmware"]["state"] for b in test_addon.preview().view()["bridges"]}, {"unknown"})     # firmware from before this sensor

    def test_the_made_up_home(self):
        hub = home()
        self.assertEqual((of(hub)["state"], of(hub, SOUTH)["state"], of(hub, SOUTH)["version"]), ("current", "update", "0.1.0"))
        self.assertEqual(world.World._blank_bridge("x")["firmware"], {"version": None, "newest": version(), "state": "unknown", "waiting": []})

    def test_a_release_with_the_firmware_of_its_last_beta(self):
        with mock.patch.object(world, "version", lambda: "0.2.0"):
            for said, state in (("0.1.0", "update"), ("0.2.0-beta.1", "update"), ("0.2.0-beta.2", "current"), ("0.2.0", "current")):
                self.assertEqual(self.says(said, "0.2.0-beta.2"), {"version": said, "newest": "0.2.0", "state": state, "waiting": []})

    def test_the_sensor_alone_makes_a_bridge(self):
        """A config with lamps of the other protocol only has none of the other marks."""
        device = {"id": "d", "name": "Porch"}
        there = world.World([device], [{"platform": "esphome", "entity_id": "sensor.v", "device_id": "d", "original_name": "LinkaBLE firmware"}],
                            {"sensor.v": {"entity_id": "sensor.v", "state": "0.1.0", "attributes": {}}}, {}, set())
        self.assertEqual(there.bridge_view("d")["firmware"]["version"], "0.1.0")

    def test_not_for_the_radio_of_this_computer(self):
        hub = home()
        with mock.patch.object(world.World, "own_radio", lambda self, bridge: bridge == SOUTH):
            self.assertIsNone(of(hub, SOUTH))
            self.assertIsNotNone(of(hub, NORTH))

    def test_support_bundle(self):
        text = support.collect(home(), 0, 10 ** 10, False)()[0]
        self.assertIn(f"    LinkaBLE Hub firmware {version()} (nothing newer to flash)\n", text)
        self.assertIn("    LinkaBLE Hub firmware 0.1.0 (there is a newer one)\n", text)


class Waiting(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "networks.json"

    def waits(self, change=None, lamps=(NEW,), bridge=NORTH, after=None):
        self.path.unlink(missing_ok=True)
        self.hub = home(change)
        self.hub.networks = Networks(self.path)
        self.id = self.hub.networks.add("Garden", KEY, [dataclasses.replace(l, bridge=l.bridge or NORTH) for l in lamps])
        if after:
            after(self.hub)
        return of(self.hub, bridge)["waiting"]

    def test_a_new_key(self):
        self.assertEqual(self.waits(lamps=()), [])
        network = self.hub.networks.get(self.id)
        self.hub.networks._networks[self.id] = dataclasses.replace(network, flash={NORTH: 2, SOUTH: None})
        for bridge in (NORTH, SOUTH):
            reason, = of(self.hub, bridge)["waiting"]
            self.assertEqual((reason["kind"], reason["href"]), ("key", f"#/rekey/{self.id}"))
            self.assertIn("network Garden", reason["text"])
            self.assertIn("goes away when you say that you have flashed it", reason["text"])
        self.hub.networks._networks[self.id] = dataclasses.replace(network, flash={NORTH: 2}, change=object())     # the page of that change says what is next
        self.assertEqual(self.hub._flash_reasons(NORTH, set()), [])
        self.hub.networks._networks[self.id] = dataclasses.replace(network, flash={NORTH: 2, SOUTH: None})
        self.hub.networks.flashed(self.id, NORTH)
        self.assertEqual(of(self.hub)["waiting"], [])
        self.assertEqual(len(of(self.hub, SOUTH)["waiting"]), 1)

    def test_a_lamp_without_a_light(self):
        self.assertEqual(self.waits(), [{"kind": "lamp", "text": "Gate is paired, but this bridge has no light for it yet.", "href": f"#/network/{self.id}"}])
        self.assertEqual(of(self.hub, SOUTH)["waiting"], [])
        two, = self.waits(lamps=(NEW, dataclasses.replace(NEW, number=91, name="Shed", device_id="2aad00000002")))
        self.assertEqual(two["text"], "2 lamps are paired, but this bridge has no lights for them yet.")

    def test_only_what_is_sure(self):
        def slots(side):
            return lambda raw: raw["esphome_services"].update({f"ble_bridge_{side}_fastcon_slot_add": {}})

        def disabled(raw):
            raw["entities"].append({**row(raw, "entities", "light.oak_2"), "entity_id": "light.off", "original_name": "Off", "unique_id": "x-light-off", "disabled_by": "user"})

        def untold(raw):
            raw["events"] = [e for e in raw["events"] if e["data"].get("object_id") != "oak_2"]

        def offline(raw):
            for state in raw["states"]:
                if state["entity_id"] != "light.kitchen":
                    state["state"] = "unavailable"

        def alone(raw):                                 # the two bridges are not linked any more, so the other one is not asked if it is online
            raw["entities"] = [e for e in raw["entities"] if e.get("original_name") != "Bridge link"]

        def no_actions(raw):
            raw["esphome_services"] = {s: v for s, v in raw["esphome_services"].items() if not s.startswith("ble_bridge_north_")}

        def no_states(raw):                             # Home Assistant knows nothing of this bridge yet
            own = {e["entity_id"] for e in raw["entities"] if e.get("device_id") == NORTH}
            raw["states"] = [s for s in raw["states"] if s["entity_id"] not in own]

        def disabled_there(raw, device=SOUTH):
            alone(raw)
            raw["entities"].append({**row(raw, "entities", "light.step"), "entity_id": "light.off", "original_name": "Off", "unique_id": "x-light-off", "disabled_by": "user", "device_id": device})

        def disabled_sub_device(raw):
            raw["devices"].append({"id": "sub", "name": "Terrace", "via_device_id": SOUTH})
            disabled_there(raw, "sub")

        def disabled_bridge(raw):
            alone(raw)
            for entity in raw["entities"]:
                if entity.get("device_id") == SOUTH:
                    entity["disabled_by"] = "device"

        def untold_there(raw):
            alone(raw)
            raw["events"] = [e for e in raw["events"] if e["data"].get("object_id") != "step"]
        self.assertEqual(len(self.waits(alone)), 1)
        for name, change in {"no actions": no_actions, "no states": no_states, "disabled there": disabled_there, "disabled sub-device": disabled_sub_device,
                             "disabled bridge": disabled_bridge, "untold there": untold_there, "slots": slots("north"), "slots of the partner": slots("south"), "disabled": disabled, "untold": untold, "offline": offline}.items():
            self.assertEqual(self.waits(change), [], name)

    def test_a_lamp_with_a_light(self):
        for number in (1, 21):                          # a light of this bridge, and one of the other bridge
            self.assertEqual(self.waits(lamps=(dataclasses.replace(NEW, number=number),)), [])

        def typed(entity, number, kind=None):
            def after(hub):
                hub.store["numbers"][entity] = number
                if kind:
                    hub.store["kinds"][entity] = kind
            return after
        first = (dataclasses.replace(NEW, number=1),)
        for change in (typed("light.oak_1", 55), typed("light.oak_1", 55, "group")):        # what the bridge told counts, whatever the user says
            self.assertEqual(self.waits(lamps=first, change=lambda raw: only(raw, "light.all_oaks"), after=change), [])
        self.assertEqual(self.waits(after=typed("light.oak_1", 90)), [])                     # and so does what the user typed

        def own(hub):
            hub.store["bluetooth"]["light.gate"] = f"linkable_{self.id}_90"
        with mock.patch.object(hubs.world, "bluetooth_lamp", lambda text: (self.id, 90)):
            self.assertEqual(self.waits(after=own), [])

    def test_a_light_that_is_no_lamp(self):
        """A status LED never tells a lamp number. Everything that might be a lamp still counts."""
        def modes(*names):
            return lambda raw: row(raw, "states", "light.switch_lamp")["attributes"].update(supported_color_modes=list(names))
        self.assertEqual(len(self.waits(modes("onoff"))), 1)
        for names in ((), ("brightness",), ("rgb",), ("onoff", "rgb")):              # rgb: what a MELK light has, and a FastCon light can have
            self.assertEqual(self.waits(modes(*names)), [], names)
        self.assertEqual(self.waits(lambda raw: raw["states"].remove(row(raw, "states", "light.switch_lamp"))), [])

    def test_our_own_lights_tell_nothing(self):
        """The add-on has their numbers itself, so they are no reason to be unsure about the bridges."""
        hub = home()
        known = hub._lamps_with_a_light()
        self.assertLessEqual({1, 2, 10, 21}, known)
        hub.world.lamps["light.gate"] = {"entity_id": "light.gate", "device_id": "radio", "unique_id": "own"}
        self.assertIsNone(hub._lamps_with_a_light())
        hub.world.bluetooth["light.gate"] = "own"
        self.assertEqual(hub._lamps_with_a_light(), known)

    def test_the_bridge_paired_it_itself(self):
        def offers(text):
            def change(raw):
                sensor, state = row(raw, "entities", "sensor.north_ring"), row(raw, "states", "sensor.north_ring")
                raw["entities"].append({**sensor, "entity_id": "sensor.north_offers", "original_name": "FastCon pairing offers"})
                raw["states"].append({**copy.deepcopy(state), "entity_id": "sensor.north_offers", "state": text})
            return change
        self.assertEqual(self.waits(offers("ask|90,2aad00000009,43169,-61,paired,needs_light;"), ()),
                         [{"kind": "lamp", "text": "Lamp 90 is paired, but this bridge has no light for it yet.", "href": None}])
        for text in ("ask|90,2aad00000009,43169,-61,paired,;", "ask|90,2aad00000009,43169,-61,ask,needs_light;", "ask|1,2aad00000009,43169,-61,paired,needs_light;"):
            self.assertEqual(self.waits(offers(text), ()), [], text)
        self.assertEqual(len(self.waits(offers("ask|90,2aad00000001,43169,-61,paired,needs_light;"))), 1)      # the saved lamp, once


if __name__ == "__main__":
    unittest.main()
