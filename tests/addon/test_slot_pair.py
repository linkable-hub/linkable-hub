# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of pairing a lamp into a lamp slot of the bridge (fastcon_slot_pair), so that its light has the name that was typed. All made up."""
import asyncio
import pathlib
import re
import unittest
from dataclasses import replace

import test_first_key as base
from lampui import calls, hub as hubs, pairing
from lampui.calls import NOBODY, PAIR, SLOT_PAIR, Call, Refused
from lampui.networks import Lamp, Networks
from lampui.pairing import Problem
from new_home import NORTH, new_home

ROOT = base.HERE.parent.parent
CPP = (ROOT / "components/fastcon/fastcon_lamp_slots.cpp").read_text(encoding="utf-8")
SENSOR = "sensor.north_slots"
until = base.test_addon.until


class Case(base.Case):
    async def ready(self, said="0/20", **how):
        """A home whose bridge has a key, and a network that is called Home."""
        hub = self.home(networks=Networks(), **how)
        made = await hub.first_key.give(NORTH, None)
        if said is not None and SENSOR in hub.world.states:
            hub._set(SENSOR, said)
        del hub.seen[:]
        return hub, made

    async def found(self, hub, network, number=1):
        session = hub.pairing.search(NORTH, network, number)
        await until(lambda: session.lamps)
        return session, next(iter(session.lamps))

    def join(self, hub, session, device, name="Oak", number=1, again=False):
        hub.pairing.join(session.id, session.lamps[device][0], number, name, again)

    async def pair(self, hub, network, name="Oak", number=1, again=False, end="done"):
        session, device = await self.found(hub, network, 99)
        self.join(hub, session, device, name, number, again)
        await until(lambda: session.state not in ("searching", "found", "joining"))
        self.assertEqual(session.state, end)
        return session, device

    def told(self, hub, action):
        return [c.data for c, _ in hub.seen if c.service == f"ble_bridge_north_{action}"]

    def says(self, hub):
        return hub.world.states[SENSOR]["state"]


class Pairing(Case):
    async def test_the_light_has_the_name(self):
        for name, light in (("Oak", "Oak"), ("Porch light", "Porch"), ("Light", "Light"), ("K\u00fcche", "K\u00fcche")):
            hub, home = await self.ready()
            session, device = await self.pair(hub, home, name)
            self.assertEqual(self.told(hub, SLOT_PAIR), [{"light_id": 1, "name": name, "seconds": pairing.JOIN_S, "device_id": device, "force": False}])
            self.assertEqual([d["device_id"] for d in self.told(hub, PAIR)], [NOBODY])          # the search stays what it was
            self.assertEqual((session.light, hub.view()["pair"]["session"]["light"]), (light, light))
            await until(lambda: hub.view()["lamps"])
            self.assertEqual([l["name"] for l in hub.view()["lamps"]], [light])
            self.assertEqual(self.says(hub), f'1/20; paired light 1 "{name}" as rgb; restarting soon')
            self.assertIsNone(hub.pairing.permit_name)

    async def test_the_old_way(self):
        """No free slot, no lamp slots, or a firmware that only makes a light called Lamp N."""
        for how, said, drop, light in (({}, "20/20", None, None), ({"slots": False}, None, None, None), ({}, "0/20", SLOT_PAIR, "Lamp 1")):
            hub, home = await self.ready(said, **how)
            hub.world.services = frozenset(s for s in hub.world.services if not drop or not s.endswith(drop))
            session, device = await self.pair(hub, home)
            self.assertEqual((self.told(hub, SLOT_PAIR), [d["device_id"] for d in self.told(hub, PAIR)]), ([], [NOBODY, device]))
            self.assertEqual(session.light, light)

    async def test_a_sensor_that_is_off(self):
        hub, home = await self.ready("unknown")
        del hub.world.sensors[NORTH][pairing.SLOTS]
        self.assertEqual((await self.pair(hub, home, "Oak light"))[0].light, "Oak")

    async def test_the_name_is_taken_meanwhile(self):
        """Then the bridge chooses one, and the page says which."""
        hub, home = await self.ready()
        hub._slot_names = lambda bridge, but=None: set() if not hub.told_it else {"oak"}
        hub.told_it = False
        session, device = await self.found(hub, home)
        self.join(hub, session, device)
        await until(lambda: self.told(hub, SLOT_PAIR))
        hub.told_it = True
        await until(lambda: session.state == "done")
        await until(lambda: hub.view()["lamps"])
        self.assertEqual((session.light, [l["name"] for l in hub.view()["lamps"]]), ("Lamp 1", ["Lamp 1"]))

    async def test_the_last_slot(self):
        """Afterwards all are in use, and the page still says where the lamp is."""
        hub, home = await self.ready("19/20")
        session, _ = await self.pair(hub, home)
        self.assertTrue(self.says(hub).startswith("20/20; paired"))
        self.assertEqual(session.light, "Oak")

    async def test_a_light_in_the_configuration(self):
        """That is the lamp's light already, so it gets no second one."""
        hub, home = await self.ready(lights=(base.OAK,))
        session, device = await self.found(hub, home, 2)
        hub.networks._networks[home] = replace(hub.networks.get(home), lamps=(Lamp(1, "Oak", device_id=device, bridge=NORTH),))
        self.join(hub, session, device, "Oak", 1, True)
        await until(lambda: session.state == "done")
        self.assertEqual((self.told(hub, SLOT_PAIR), len(self.told(hub, PAIR)), session.light), ([], 2, None))

    async def test_again_with_another_name(self):
        """It keeps its slot and its light."""
        hub, home = await self.ready()
        await self.pair(hub, home)
        await until(lambda: hub.view()["lamps"])
        before = [l["id"] for l in hub.view()["lamps"]]
        for name in ("Elm", "Elm"):                  # its own name is not taken
            session, _ = await self.pair(hub, home, name, 2, True)
            await until(lambda: [l["name"] for l in hub.view()["lamps"]] == ["Elm"])
        self.assertEqual([l["id"] for l in hub.view()["lamps"]], before)
        self.assertTrue(self.says(hub).startswith("1/20"))

    async def test_names_the_bridge_would_not_take(self):
        hub, home = await self.ready()
        await self.pair(hub, home)
        await until(lambda: hub.view()["lamps"])
        session = hub.pairing.search(NORTH, home, 2)
        await until(lambda: len(session.lamps) > 1)
        device = next(d for d in session.lamps if d != hub.networks.get(home).lamps[0].device_id)
        del hub.seen[:]
        for name, text in (("x" * 41, "too long"), ("\u00fc" * 21, "too long"), ("Heart \u2764\ufe0f", "can't take"), ("oak", "has this name"), ("OAK light", "has this name")):
            with self.assertRaisesRegex(Problem, text):
                self.join(hub, session, device, name, 2)
        self.assertIn(session.state, ("searching", "found"))          # the user can type another one
        self.assertIsNone(hub.networks.pending)
        self.assertEqual(hub.seen, [])
        self.join(hub, session, device, "x" * 40, 2)
        await until(lambda: session.state == "done")
        self.assertEqual(session.light, "x" * 40)


class Refusals(Case):
    """What the add-on does not know before: the bridge says it in its sensor, and starts nothing."""
    async def refuse(self, why, before="0/20", end="failed"):
        hub, home = await self.ready(before)

        def no(bridge, *_):
            hub._set(SENSOR, f"{before.partition(';')[0] if not why.startswith('all') else '20/20'}; Pairing refused: {why}")
            return False
        hub._slot_pair = no
        session, device = await self.pair(hub, home, end=end)
        self.assertEqual(len(self.told(hub, SLOT_PAIR)), 1)            # never twice
        self.assertIsNone(hub.networks.pending)
        return hub, session, [d["device_id"] for d in self.told(hub, PAIR)], device

    async def test_the_name(self):
        for why in ("another lamp has this name", "the name has characters that can't be seen", "the name is longer than 40 bytes"):
            for before in ("0/20", f"0/20; Pairing refused: {why}"):   # the same words again: Home Assistant tells no change
                _, session, others, _ = await self.refuse(why, before)
                self.assertEqual((session.why, others), ("name", [NOBODY]), why)

    async def test_no_slot_after_all(self):
        """Then it is paired like on a bridge without lamp slots."""
        for why in ("all 20 lamp slots are in use", "a light in the bridge's YAML has light ID 1"):
            _, session, others, device = await self.refuse(why, end="done")
            self.assertEqual(others, [NOBODY, device], why)
            self.assertEqual((session.slot, session.light), (False, None if why.startswith("all") else "Lamp 1"), why)

    async def test_anything_else(self):
        for why in ('light 1 is "Elm"; remove it first', "the bridge is already pairing", "see the bridge's log", "something new"):
            _, session, others, _ = await self.refuse(why)
            self.assertEqual((session.why, others), ("refused", [NOBODY]), why)

    async def test_the_words_of_the_firmware(self):
        for text in ("another lamp has this name", "the name has characters that can't be seen", "the name is longer than 40 bytes", "the name is empty",
                     " lamp slots are in use", "a light in the bridge's YAML has light ID ", "; remove it first", "the bridge is already pairing", "see the bridge's log", '"pairing light "', '"paired "'):
            self.assertIn(text, CPP)
        self.assertIn('*const WHAT = "Pairing"', CPP)
        self.assertIn('" refused: " + why', CPP)
        self.assertIn(f'name: "{pairing.SLOTS}"', (ROOT / "packages/fastcon_lamp_slots.yaml").read_text(encoding="utf-8"))
        self.assertIn(f"MAX_NAME = {calls.SLOT_NAME_MAX};", CPP + (ROOT / "components/fastcon/fastcon_lamp_slots.h").read_text(encoding="utf-8"))

    async def test_a_lost_answer(self):
        """The bridge got it or not: it is never sent twice, and what the sensors say counts."""
        for lost, end in (("after", ("done", "unknown", "failed")), ("before", ("failed",))):
            hub, home = await self.ready()
            hub.trouble = lambda call, lost=lost: lost if call.service.endswith(SLOT_PAIR) else None
            session, device = await self.found(hub, home)
            self.join(hub, session, device)
            await until(lambda: session.state not in ("searching", "found", "joining"))
            self.assertIn(session.state, end, lost)
            self.assertEqual((len(self.told(hub, SLOT_PAIR)), len(self.told(hub, PAIR))), (1, 1))

    async def test_a_restart_of_the_app(self):
        """The bridge goes on. What it calls the lamp counts, also if it chose another name."""
        for said, light in (('1/20; paired light 1 "Oak light" as rgb; restarting soon', "Oak"), ('1/20; paired light 1 "Lamp 1" as rgb', "Lamp 1"), ("1/20", "Oak"), ("20/20", None)):
            hub, home = await self.ready(said)
            lamp = Lamp(1, "Oak", device_id="2aad00000001", type=43169, bridge=NORTH)
            hub.networks.begin(pairing.Pending(home, NORTH, hub.pairing._ms() + 5000, lamp))
            hub._set("sensor.north_pairing", "off|1,2aad00000001,43169,ok;heard=9/3/1/0/0/0/0/0/0/0;")
            hub.pairing.resume()
            await until(lambda: hub.pairing.session.state == "done")
            self.assertEqual(hub.pairing.session.light, light, said)


class AllowList(Case):
    def call(self, **data):
        return Call("esphome", f"ble_bridge_north_{SLOT_PAIR}", {"light_id": 7, "name": "Oak", "seconds": 60, "device_id": "2aad00000001", "force": False, **data})

    async def test_only_the_confirmed_lamp(self):
        hub, _ = await self.ready()
        good = self.call()
        with self.assertRaises(Refused):
            await hub.call(good)                                       # nobody confirmed it
        hub.pairing.permit = ("ble_bridge_north", 7, "2aad00000001")
        with self.assertRaises(Refused):
            await hub.call(good)                                       # confirmed for the other action only
        hub.pairing.permit_name = "Oak"
        for wrong in ({"light_id": 8}, {"name": "Elm"}, {"name": "oak"}, {"device_id": "2aad00000002"}, {"force": True}, {"force": 0}, {"seconds": 9}, {"seconds": 121}, {"more": 1}):
            with self.assertRaises(Refused, msg=wrong):
                await hub.call(self.call(**wrong))
        for name in ("", " Oak", "x" * 41, "a\nb", "a\ufe0fb", 5):     # not even if the add-on wanted it
            hub.pairing.permit_name = name
            with self.assertRaises(Refused, msg=name):
                await hub.call(self.call(name=name))
        hub.pairing.permit, hub.pairing.permit_name = ("ble_bridge_north", 7, NOBODY), "Oak"
        with self.assertRaises(Refused):
            await hub.call(self.call(device_id=NOBODY))                # a search has no name
        self.assertEqual(hub.seen, [])
        hub.pairing.permit = ("ble_bridge_north", 7, "2aad00000001")
        await hub.call(good)
        self.assertEqual(self.told(hub, SLOT_PAIR), [good.data])

    def test_names_as_the_firmware_checks_them(self):
        """Every character that the bridge refuses."""
        table = CPP[CPP.index("UNSEEN[][2]"):]
        ranges = re.findall(r"\{0x(\w+), 0x(\w+)\}", table[:table.index("};")])
        self.assertGreater(len(ranges), 15)
        for first, last in ranges:
            for c in {int(first, 16), int(last, 16)}:
                self.assertFalse(calls.slot_name(f"a{chr(c)}b"), hex(c))
        for name in ("Oak", "K\u00fcche 2", "\U0001f384 Tree", "x" * 40):
            self.assertTrue(calls.slot_name(name), name)

    def test_the_log_has_no_device_id(self):
        with self.assertLogs("lampui", "INFO") as logs:
            asyncio.run(hubs.FixtureHub(base.Store(), new_home(base.test_addon.FIXTURE), "garden", Networks())._send(self.call()))
        self.assertNotIn("2aad00000001", "".join(logs.output))


if __name__ == "__main__":
    unittest.main()
