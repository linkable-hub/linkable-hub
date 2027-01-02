# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of the pairing mode and of the lamps that offer themselves. Device IDs and lamps are made up."""
import copy
import pathlib
import sys
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "addon"))

import new_home                                                     # noqa: E402
import test_addon                                                   # noqa: E402
from lampui import hub as hubs                                      # noqa: E402
from lampui.calls import Allowed, Call, NotTaken, Refused, check    # noqa: E402
from lampui.pairing import Problem                                  # noqa: E402
from lampui.store import Store                                      # noqa: E402

NORTH, SOUTH = test_addon.NORTH, test_addon.SOUTH
NEW, KNOWN = "2aad00000001", "2aad00000002"
SENSOR = "sensor.north_offers"


def home(text=f"ask|7,{NEW},43169,-61,ask,;4,{KNOWN},43050,-70,paired,needs_light;", field="seconds"):
    raw = copy.deepcopy(test_addon.FIXTURE)
    raw["entities"].append({"entity_id": SENSOR, "original_name": "FastCon pairing offers", "name": None, "device_id": NORTH, "area_id": None,
                            "platform": "esphome", "disabled_by": None})
    stamp = {k: raw["states"][0][k] for k in ("last_changed", "last_updated", "last_reported")}
    raw["states"].append({"entity_id": SENSOR, "state": text, "attributes": {"friendly_name": "FastCon pairing offers"}, **stamp})
    for action in ("pairing_mode", "offer_accept", "offer_ignore"):
        raw["esphome_services"][f"ble_bridge_north_fastcon_{action}"] = {"fields": {"mode": {}, field: {}} if action == "pairing_mode" else {}}
    return hubs.FixtureHub(Store(), raw)


class Offers(test_addon.Web):
    def test_view(self):
        hub = home()
        one, = hub.offers.view()
        self.assertEqual((one["bridge"], one["able"], one["mode"], one["after"]), (NORTH, True, "ask", None))
        new, known = one["lamps"]
        self.assertEqual((new["number"], new["end"], new["signal"], new["waits"]), (7, "0001", -61, True))
        self.assertEqual((known["state"], known["waits"]), ("paired", False))
        self.assertNotIn(NEW, repr(hub.offers.view()))
        self.assertEqual(hub.offers.view()[0]["lamps"][0]["handle"], new["handle"])
        self.assertEqual(home("timed:never|").offers.view()[0]["after"], "never")
        self.assertEqual(home("nonsense").offers.view()[0]["mode"], None)
        self.assertEqual(home(f"ask|7,{NEW},43169,-61,<b>,;x;").offers.view()[0]["lamps"], [])

    def test_a_bridge_without_it(self):
        self.assertEqual(test_addon.preview().offers.view(), [])

    async def test_requests(self):
        hub = home()
        client = await self.client(hub)
        text = await (await client.get("/api/state")).text()
        self.assertIn('"offers"', text)
        self.assertNotIn(NEW, text)
        lamp = hub.offers.view()[0]["lamps"][0]["handle"]
        good = {"bridge": NORTH, "lamp": lamp, "number": 7, "name": "Porch"}
        used = min(hub.pairing.used_at(NORTH) - {7})
        for wrong in ({"lamp": "x"}, {"lamp": NEW}, {"lamp": 1}, {"number": 0}, {"number": 256}, {"number": used}, {"name": " "}, {"bridge": SOUTH}, {"bridge": None}):
            self.assertIn((await self.post(client, "offer/accept", {**good, **wrong})).status, (400, 409), wrong)
        for wrong in ({"mode": "x"}, {"mode": None}, {"mode": "auto", "minutes": 0}, {"mode": "auto", "seconds": 300}, {}):
            self.assertIn((await self.post(client, "offer/mode", {"bridge": NORTH, **wrong})).status, (400, 409), wrong)
        self.assertEqual(hub.sent, [])
        self.assertEqual((await self.post(client, "offer/accept", good)).status, 200)
        self.assertEqual((hub.sent[-1].service, hub.sent[-1].data), ("ble_bridge_north_fastcon_offer_accept", {"lamp": NEW, "light_id": 7, "name": "Porch"}))
        self.assertIn((await self.post(client, "offer/accept", good)).status, (400, 409))       # it is paired now
        self.assertEqual((await self.post(client, "offer/mode", {"bridge": NORTH, "mode": "auto"})).status, 200)
        one, = hub.offers.view()
        self.assertEqual((one["mode"], one["after"], one["left"]), ("timed", "ask", 5))

    def sent(self, hub):
        return [c.data for c in hub.sent if c.service == "ble_bridge_north_fastcon_pairing_mode"]

    async def test_the_field_that_the_firmware_has(self):
        for field, five in (("seconds", 300), ("minutes", 5)):
            hub = home("never|", field)
            for mode in ("ask", "auto", "never"):
                await hub.offers.set_mode(NORTH, mode)
            self.assertEqual(self.sent(hub), [{"mode": "ask", field: 0}, {"mode": "auto", field: five}, {"mode": "never", field: 0}])

    async def test_two_bridges_with_different_firmware(self):
        """Home Assistant refuses the other field for every mode, and so does the made-up house."""
        raw = copy.deepcopy(test_addon.FIXTURE)
        for side, bridge, field in (("north", NORTH, "seconds"), ("south", SOUTH, "minutes")):
            new_home.says_name(raw, bridge, "ask|", f"sensor.{side}_offers", original_name="FastCon pairing offers")
            raw["esphome_services"].update({f"ble_bridge_{side}_fastcon_{a}": {} for a in ("offer_accept", "offer_ignore")})
            raw["esphome_services"][f"ble_bridge_{side}_fastcon_pairing_mode"] = {"fields": {"mode": {}, field: {}}}
        hub = hubs.FixtureHub(Store(), raw)
        for mode, seconds, minutes in (("never", 0, 0), ("auto", 300, 5), ("ask", 0, 0)):
            hub.sent.clear()
            await hub.offers.set_mode(NORTH, mode)
            await hub.offers.set_mode(SOUTH, mode)
            self.assertEqual([(c.service.split("_")[2], c.data) for c in hub.sent], [("north", {"mode": mode, "seconds": seconds}), ("south", {"mode": mode, "minutes": minutes})])
            self.assertEqual([o["mode"] for o in hub.offers.view()], ["timed" if mode == "auto" else mode] * 2)
        for bridge, wrong in ((NORTH, "minutes"), (SOUTH, "seconds")):
            with self.assertRaises(NotTaken):
                await hub.offers._call(bridge, "fastcon_pairing_mode", mode="never", **{wrong: 0})

    async def test_older_firmware_without_an_end(self):
        """It is shown, and goes away with any choice: automatic would go back to it after 5 minutes."""
        for text, mode, after in (("auto|", "auto", None), ("timed:auto|", "timed", "auto")):
            hub = home(text, "minutes")
            one, = hub.offers.view()
            self.assertEqual((one["mode"], one["after"], one["left"]), (mode, after, None))
            await hub.offers.set_mode(NORTH, "auto")
            self.assertEqual(self.sent(hub), [{"mode": "ask", "minutes": 0}, {"mode": "auto", "minutes": 5}])
            one, = hub.offers.view()
            self.assertEqual((one["mode"], one["after"], one["left"]), ("timed", "ask", 5))

    async def test_the_time_left(self):
        """Only of what was started here, and as long as it is surely the same."""
        now = [1000.0]
        with mock.patch("lampui.offers.time.monotonic", lambda: now[0]):
            def left():
                return hub.offers.view()[0]["left"]

            hub = home("never|")
            hub._set(SENSOR, "timed:never|")
            self.assertIsNone(left())                                        # started in Home Assistant
            await hub.offers.set_mode(NORTH, "auto")
            for at, minutes in ((0, 5), (1, 5), (61, 4), (299, 1), (300.2, 1), (314, 1), (315, None), (400, None)):
                now[0] = 1000 + at
                self.assertEqual(left(), minutes, at)
            await hub.offers.set_mode(NORTH, "auto")                         # five new ones
            self.assertEqual(left(), 5)
            now[0] += 130
            hub._set(SENSOR, "unavailable")                                  # the bridge restarts for a new light, and goes on
            self.assertIsNone(left())
            hub._set(SENSOR, "timed:never|")
            self.assertEqual(left(), 3)                                      # not five again
            hub._set(SENSOR, "never|")                                       # ended there, and started again there
            hub._set(SENSOR, "timed:never|")
            self.assertIsNone(left())
            await hub.offers.set_mode(NORTH, "auto")
            await hub.offers.set_mode(NORTH, "ask")
            hub._set(SENSOR, "timed:ask|")
            self.assertIsNone(left())
            await hub.offers.set_mode(NORTH, "auto")
            hub.offers.missed()
            self.assertIsNone(left())

    async def test_a_late_word_of_the_bridge(self):
        """What it said before the start arrives after it: that does not end the run."""
        hub = home("timed:ask|")
        with mock.patch.object(hub, "_offer"):
            await hub.offers.set_mode(NORTH, "auto")
        hub._set(SENSOR, "ask|")
        hub._set(SENSOR, "timed:ask|")
        self.assertEqual(hub.offers.view()[0]["left"], 5)

    async def test_stopped_before_the_bridge_said_that_it_runs(self):
        hub = home("ask|")
        with mock.patch.object(hub, "_offer"):
            await hub.offers.set_mode(NORTH, "auto")
            await hub.offers.set_mode(NORTH, "ask")
        hub._set(SENSOR, "timed:ask|")                                       # started in Home Assistant
        self.assertIsNone(hub.offers.view()[0]["left"])

    async def test_a_start_that_failed(self):
        hub = home("ask|")
        with mock.patch.object(hub, "call", side_effect=Refused("x")), self.assertRaises(Refused):
            await hub.offers.set_mode(NORTH, "auto")
        hub._set(SENSOR, "timed:ask|")
        self.assertIsNone(hub.offers.view()[0]["left"])

    def test_never_without_an_end(self):
        action = "b_fastcon_pairing_mode"
        allowed = Allowed(lights=frozenset(), prefixes=frozenset({"b"}), scripts=frozenset(), services=frozenset({action}))
        for data in ({"mode": "auto", "seconds": 300}, {"mode": "auto", "minutes": 5}, {"mode": "ask", "seconds": 0}, {"mode": "never", "minutes": 0}):
            check(Call("esphome", action, data), allowed)
        for data in ({"mode": "auto", "minutes": 0}, {"mode": "auto", "seconds": 0}, {"mode": "auto", "minutes": 6}, {"mode": "auto", "seconds": 301}, {"mode": "auto", "seconds": -1},
                     {"mode": "auto", "seconds": True}, {"mode": "ask", "seconds": 1}, {"mode": "never", "minutes": 1}, {"mode": "auto"}, {"mode": "auto", "seconds": 300, "minutes": 5}):
            with self.assertRaises(Refused, msg=data):
                check(Call("esphome", action, data), allowed)

    async def test_not_while_its_partner_is_not_added(self):
        """The numbers of the other bridge are not known then."""
        hub = home()
        hub.start_over.remove(SOUTH)
        with self.assertRaisesRegex(Problem, "Add the bridge it is linked to"):
            await hub.offers.accept(NORTH, hub.offers.view()[0]["lamps"][0]["handle"], 7, "Porch")
        self.assertEqual(hub.sent, [])

    async def test_ignore(self):
        hub = home()
        client = await self.client(hub)
        lamp = hub.offers.view()[0]["lamps"][0]["handle"]
        self.assertEqual((await self.post(client, "offer/ignore", {"bridge": NORTH, "lamp": lamp})).status, 200)
        self.assertEqual(hub.sent[-1].data, {"lamp": NEW})
        self.assertEqual([l["end"] for l in hub.offers.view()[0]["lamps"]], ["0002"])

    def test_only_the_lamp_that_was_answered(self):
        action = "b_fastcon_offer_accept"
        call = Call("esphome", action, {"lamp": NEW, "light_id": 7, "name": "Porch"})
        allowed = {"lights": frozenset(), "prefixes": frozenset({"b"}), "scripts": frozenset(), "services": frozenset({action})}
        check(call, Allowed(**allowed, offer=("b", NEW)))
        for offer in (None, ("b", KNOWN), ("c", NEW)):
            with self.assertRaises(Refused):
                check(call, Allowed(**allowed, offer=offer))


for name in [n for n in dir(test_addon.Web) if n.startswith("test_")]:
    setattr(Offers, name, None)                                     # those run in test_addon.py

if __name__ == "__main__":
    unittest.main()
