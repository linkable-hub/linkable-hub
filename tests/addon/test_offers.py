# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of the pairing mode and of the lamps that offer themselves. Device IDs and lamps are made up."""
import copy
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "addon"))

import test_addon                                                   # noqa: E402
from lampui import hub as hubs                                      # noqa: E402
from lampui.calls import Allowed, Call, Refused, check              # noqa: E402
from lampui.pairing import Problem                                  # noqa: E402
from lampui.store import Store                                      # noqa: E402

NORTH, SOUTH = test_addon.NORTH, test_addon.SOUTH
NEW, KNOWN = "2aad00000001", "2aad00000002"
SENSOR = "sensor.north_offers"


def home(text=f"ask|7,{NEW},43169,-61,ask,;4,{KNOWN},43050,-70,paired,needs_light;"):
    raw = copy.deepcopy(test_addon.FIXTURE)
    raw["entities"].append({"entity_id": SENSOR, "original_name": "FastCon pairing offers", "name": None, "device_id": NORTH, "area_id": None,
                            "platform": "esphome", "disabled_by": None})
    stamp = {k: raw["states"][0][k] for k in ("last_changed", "last_updated", "last_reported")}
    raw["states"].append({"entity_id": SENSOR, "state": text, "attributes": {"friendly_name": "FastCon pairing offers"}, **stamp})
    for action in ("pairing_mode", "offer_accept", "offer_ignore"):
        raw["esphome_services"][f"ble_bridge_north_fastcon_{action}"] = {"fields": {}}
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
        for wrong in ({"mode": "x", "minutes": 0}, {"mode": "ask", "minutes": 5}, {"mode": "auto", "minutes": 1441}, {"mode": "auto", "minutes": True}):
            self.assertIn((await self.post(client, "offer/mode", {"bridge": NORTH, **wrong})).status, (400, 409), wrong)
        self.assertEqual(hub.sent, [])
        self.assertEqual((await self.post(client, "offer/accept", good)).status, 200)
        self.assertEqual((hub.sent[-1].service, hub.sent[-1].data), ("ble_bridge_north_fastcon_offer_accept", {"lamp": NEW, "light_id": 7, "name": "Porch"}))
        self.assertIn((await self.post(client, "offer/accept", good)).status, (400, 409))       # it is paired now
        self.assertEqual((await self.post(client, "offer/mode", {"bridge": NORTH, "mode": "auto", "minutes": 10})).status, 200)
        self.assertEqual(hub.offers.view()[0]["mode"], "timed")

    async def test_not_while_its_partner_is_not_added(self):
        """The numbers of the other bridge are not known then."""
        hub = home()
        hub.start_over.remove(SOUTH)
        with self.assertRaisesRegex(Problem, "linked to one that is not added"):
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
