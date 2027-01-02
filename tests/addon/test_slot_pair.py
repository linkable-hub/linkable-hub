# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of pairing a lamp into a lamp slot of the bridge (fastcon_slot_pair), so that its light has the name that was typed. All made up."""
import asyncio
import pathlib
import re
import time
import unittest
from dataclasses import replace
from unittest import mock

import test_first_key as base
from lampui import calls, hub as hubs, pairing
from lampui.calls import NOBODY, PAIR, SLOT_PAIR, Call, Refused
from lampui.networks import Lamp, Networks
from lampui.pairing import Problem
from new_home import NORTH, SOUTH, new_home

ROOT = base.HERE.parent.parent
CPP = (ROOT / "components/fastcon/fastcon_lamp_slots.cpp").read_text(encoding="utf-8")
SENSOR = "sensor.north_slots"
LIGHT_S = pairing.LIGHT_S          # the real one: the tests below use a shorter one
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

    async def test_it_pairs_while_its_sensor_has_the_old_words(self):
        """Its states are late. So it is stopped, and what it did counts, not what it refused once."""
        for late, entries, end, why in ((True, "", "failed", "quiet"), ("all", "", "failed", "quiet"), (True, "1,{},43169,wait;", "unknown", "wait"), (True, "1,{},43169,ok;", "done", None), (False, "", "failed", "name")):
            hub, home = await self.ready(f"0/20; Pairing refused: {'all 20 lamp slots are in use' if late == 'all' else 'another lamp has this name'}")
            hub._slot_pair = lambda *_: False                          # no news of its lamp slots
            session, device = await self.found(hub, home)
            stops = len(self.told(hub, "fastcon_stop_pairing"))

            def news(call):
                if late and call.service.endswith("stop_pairing") and len(self.told(hub, "fastcon_stop_pairing")) == stops:
                    asyncio.get_running_loop().call_later(0.03, hub._set, "sensor.north_pairing", f"on|{entries.format(device)}heard=9/3/1/0/0/0/0/0/0/0;")
                return None
            hub.trouble = news
            self.join(hub, session, device)
            await until(lambda: session.state not in ("searching", "found", "joining"))
            self.assertEqual((session.state, session.why, len(self.told(hub, PAIR))), (end, why, 1))
            self.assertGreater(len(self.told(hub, "fastcon_stop_pairing")), stops)

    async def test_paired_and_no_light(self):
        """The bridge finds out only after the pairing that it can't make a light: the page tells of the step in ESPHome."""
        for words in ("A slot light for the paired lamp refused: light 1: it is in a group light with another light_type", "A slot light for the paired lamp refused: light 1: all 20 lamp slots are in use",
                      "A slot light for the paired lamp refused: light 1: a light in the bridge's YAML has this light ID", "light 1 has no slot light: it is in a group light with another light_type",
                      '"Elm" is now light 1, a light in the YAML; remove light 4'):
            for named in (True, False):
                for wait in (0, 0.05):
                    hub, home = await self.ready()
                    if not named:
                        hub.world.services = frozenset(s for s in hub.world.services if not s.endswith(SLOT_PAIR))

                    def refuses(*_, words=words, wait=wait, hub=hub):
                        asyncio.get_running_loop().call_later(wait, hub._set, SENSOR, f"0/20; {words}")
                    hub._slot_paired = refuses
                    session, _ = await self.pair(hub, home)
                    self.assertEqual((session.light, hub.view()["pair"]["session"]["light"]), (None, None), (words, named, wait))
        hub, home = await self.ready("0/20; A slot light for the paired lamp refused: light 11: all 20 lamp slots are in use")
        self.assertEqual((await self.pair(hub, home))[0].light, "Oak")   # that was another lamp

    async def test_the_time_for_that(self):
        """The bridge needs a moment, and it restarts some seconds after the pairing, if it made a light."""
        self.assertEqual(LIGHT_S, 3)
        self.assertLess(LIGHT_S * 1000, int(re.search(r"RESTART_DELAY_MS = (\d+);", CPP)[1]))

    async def test_the_words_of_the_firmware(self):
        for text in ('*const WHAT = "A slot light for the paired lamp"', 'this->refuse_(WHAT, light + ": " + why)', '" has no slot light: "', '"\\" is now " + light + ", a light in the YAML; remove light "',
                     "it is in a group light with another light_type", "a light in the bridge's YAML has this light ID"):
            self.assertIn(text, CPP)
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


class Offer(Case):
    """A lamp that offers itself (fastcon_offer_accept). The bridge pairs it also with a name it does not take, and without a free lamp slot."""
    async def offer(self, said="0/20"):
        hub, home = await self.ready(said)
        hub._set("sensor.north_offers", "ask|7,2aad00000001,43169,-61,ask,;")
        return hub, hub.offers.view()[0]

    async def test_the_name_is_checked_before(self):
        hub, seen = await self.offer()
        await hub._new_slot(NORTH, 5, "2aad00000002", "Oak", None)
        lamp = seen["lamps"][0]["handle"]
        for name, text in (("\u00fc" * 21, "too long"), ("Heart \u2764\ufe0f", "can't take"), ("oak light", "has this name")):
            with self.assertRaisesRegex(Problem, text):
                await hub.offers.accept(NORTH, lamp, 7, name)
        self.assertEqual(hub.seen, [])
        await hub.offers.accept(NORTH, lamp, 7, " Elm ")
        self.assertEqual(self.told(hub, "fastcon_offer_accept"), [{"lamp": "2aad00000001", "light_id": 7, "name": "Elm"}])

    async def test_a_reset_lamp_keeps_its_own_name(self):
        """It was paired through an offer, so no network here has it. The bridge offers it with its number, and its slot has the name."""
        for said, name in (("1/20", "Porch"), ("20/20", "Porch"), ("20/20", "Lamp 7")):
            hub, seen = await self.offer(said)
            await hub._new_slot(NORTH, 7, "2aad00000001", name, None)
            await hub._new_slot(NORTH, 5, "2aad00000002", "Oak", None)
            hub._set("sensor.north_slots", said)
            lamp = hub.offers.view()[0]["lamps"][0]
            self.assertIs(lamp["slot"], True)
            for other in ("Oak", "\u00fc" * 21):                                     # it gets this name, so it has to be a good one also when all slots are in use
                with self.assertRaises(Problem):
                    await hub.offers.accept(NORTH, lamp["handle"], 7, other)
            if said == "1/20":
                with self.assertRaisesRegex(Problem, "has this name"):                  # a second slot, and the first one has the name still
                    await hub.offers.accept(NORTH, lamp["handle"], 8, name)
            await hub.offers.accept(NORTH, lamp["handle"], 7, name)
            self.assertEqual(self.told(hub, "fastcon_offer_accept"), [{"lamp": "2aad00000001", "light_id": 7, "name": name}])
            self.assertEqual([(l["state"], l["reason"]) for l in hub.offers.view()[0]["lamps"]], [("paired", "")])
        hub, seen = await self.offer("20/20")                                        # with another number it gets no light, so the name does not matter
        await hub._new_slot(NORTH, 7, "2aad00000001", "Porch", None)
        hub._set("sensor.north_slots", "20/20")
        await hub.offers.accept(NORTH, seen["lamps"][0]["handle"], 8, "\u00fc" * 21)
        self.assertEqual([l["reason"] for l in hub.offers.view()[0]["lamps"]], ["no_slot"])
        hub, seen = await self.offer()
        self.assertIs(seen["lamps"][0]["slot"], False)

    async def test_the_number_that_was_typed(self):
        hub, seen = await self.offer()
        await hub.offers.accept(NORTH, seen["lamps"][0]["handle"], 8, "Elm")
        self.assertEqual(self.told(hub, "fastcon_offer_accept"), [{"lamp": "2aad00000001", "light_id": 8, "name": "Elm"}])

    async def test_no_free_slot(self):
        """The page says so before, and the name does not matter."""
        for said, full in (("20/20; saved", True), ("19/20", False), ("unknown", False)):
            hub, seen = await self.offer(said)
            self.assertIs(seen["full"], full, said)
        hub, seen = await self.offer("20/20")
        await hub.offers.accept(NORTH, seen["lamps"][0]["handle"], 7, "\u00fc" * 21)
        self.assertEqual([(l["state"], l["reason"]) for l in hub.offers.view()[0]["lamps"]], [("paired", "no_slot")])

    async def test_not_without_a_key(self):
        hub, seen = await self.offer()
        hub._set("sensor.north_ring", "active=0 keys=0 lights=00000000")
        with self.assertRaisesRegex(Problem, "not waiting"):
            await hub.offers.accept(NORTH, seen["lamps"][0]["handle"], 7, "Elm")


class OldOffer(Case):
    """The bridge goes on listing the offer of a lamp that was paired through the search, until it restarts (fastcon_pairing_mode.cpp, session_())."""
    OFFERS = "sensor.north_offers"

    def shown(self, hub, bridge=NORTH):
        return [l["end"] for o in hub.view()["offers"] if o["bridge"] == bridge for l in o["lamps"]]

    async def paired(self, state="ask,", end="done"):
        """Two lamps offer themselves, and the first one is paired."""
        hub, home = await self.ready(bridges=(NORTH, SOUTH))
        device, other = (l["device_id"] for l in hub.offering[:2])
        offers = f"ask|1,{device},43169,-61,{state};2,{other},43169,-70,ask,;"
        for sensor in (self.OFFERS, "sensor.south_offers"):
            hub._set(sensor, offers)
        handle = hub.view()["offers"][0]["lamps"][0]["handle"]
        self.assertEqual(self.shown(hub), [device[-4:], other[-4:]])
        session, _ = await self.found(hub, home, 99)
        self.join(hub, session, device)
        self.assertEqual(self.shown(hub), [other[-4:]])                       # while it is being paired, too
        await until(lambda: session.state != "joining")
        self.assertEqual(session.state, end)
        return hub, home, offers, device, other, handle

    async def test_it_is_no_new_lamp(self):
        for state in ("ask,", "unsure,no_answer", "failed,stopped", "ask,known"):
            hub, _, offers, device, other, handle = await self.paired(state)
            hub.offers.handles[NORTH, device] = handle                            # as before any page has asked again
            with self.assertRaisesRegex(Problem, "not waiting"):
                await hub.offers.accept(NORTH, handle, 1, "Elm")
            for bridge in (NORTH, SOUTH):                                         # both have heard it
                self.assertEqual(self.shown(hub, bridge), [other[-4:]])
            hub._set(self.OFFERS, offers.replace("-61", "-55").replace("ask|", "timed:ask|"))         # the same offer still
            hub.see_again()
            self.assertEqual(self.shown(hub), [other[-4:]])
            hub.seen.clear()
            for answer in (hub.offers.accept(NORTH, handle, 1, "Elm"), hub.offers.ignore(NORTH, handle)):    # from a page that is behind
                with self.assertRaisesRegex(Problem, "not waiting"):
                    await answer
            self.assertEqual(hub.seen, [])

    async def test_reset_soon_after(self):
        """Its answers keep the old offer going at the bridge, so it never ends and never looks different."""
        hub, _, offers, device, other, _ = await self.paired()
        now = time.monotonic()
        for minutes, shown in ((10, [other[-4:]]), (29, [other[-4:]]), (32, [device[-4:], other[-4:]])):
            hub._set(self.OFFERS, offers.replace("-61", str(-50 - minutes)))
            with mock.patch("lampui.offers.time.monotonic", return_value=now + minutes * 60):
                hub.see_again()
                self.assertEqual(self.shown(hub), shown, minutes)
                self.assertEqual(self.shown(hub, SOUTH), shown, minutes)
                if minutes == 32:
                    handle = next(l["handle"] for o in hub.view()["offers"] if o["bridge"] == NORTH for l in o["lamps"] if l["end"] == device[-4:])
                    self.assertEqual(hub.offers._find(NORTH, handle)[1], device)

    async def test_a_lamp_that_was_reset_later(self):
        """It is offered anew: after a restart of the bridge, after its old offer has ended, or as something else."""
        for between, now in (("unavailable", None), ("unknown", None), ("ask|", None), (None, ("ask,", "ask,known")), (None, ("1,", "3,"))):
            hub, _, offers, device, other, _ = await self.paired()
            if between:
                hub._set(self.OFFERS, between)
            hub._set(self.OFFERS, offers.replace(*now, 1) if now else offers)
            self.assertEqual(self.shown(hub), [device[-4:], other[-4:]], (between, now))

    async def test_after_a_gap(self):
        hub, _, _, device, other, _ = await self.paired()
        hub.offers.missed()
        self.assertEqual(self.shown(hub), [device[-4:], other[-4:]])

    async def test_a_lamp_that_was_removed(self):
        hub, home, _, device, other, _ = await self.paired()
        hub.networks.remove(home, [1])
        self.assertEqual(self.shown(hub), [device[-4:], other[-4:]])

    async def test_other_lamps_stay(self):
        """One that is saved and was reset, and one that the bridge itself has paired."""
        hub, home, offers, device, other, _ = await self.paired()
        hub._set(self.OFFERS, "ask|")
        hub._set(self.OFFERS, offers)                                             # the first one was reset, and now the second one is paired
        hub._set("sensor.south_offers", f"ask|2,{other},43169,-61,paired,;")
        session, _ = await self.found(hub, home, 99)
        self.join(hub, session, other, "Elm", 2)
        await until(lambda: session.state != "joining")
        self.assertEqual(session.state, "done")
        self.assertEqual((self.shown(hub), self.shown(hub, SOUTH)), ([device[-4:]], [other[-4:]]))

    async def test_a_saved_lamp_that_was_not_paired_again(self):
        hub, home, offers, device, other, _ = await self.paired()
        hub._set(self.OFFERS, "ask|")
        hub._set(self.OFFERS, offers)
        session, _ = await self.found(hub, home, 99)
        self.join(hub, session, device, "Oak", 1, True)
        await hub.pairing.stop(session.id, session.state)
        await until(lambda: session.state != "joining")
        self.assertNotEqual(session.state, "done")
        self.assertEqual(self.shown(hub), [device[-4:], other[-4:]])

    async def test_it_was_not_paired(self):
        hub, home = await self.ready()
        device = hub.offering[0]["device_id"]
        hub._set(self.OFFERS, f"ask|1,{device},43169,-61,ask,;")
        session, _ = await self.found(hub, home, 99)
        self.join(hub, session, device)
        await hub.pairing.stop(session.id, session.state)
        await until(lambda: session.state != "joining")
        self.assertNotEqual(session.state, "done")
        self.assertEqual(self.shown(hub), [device[-4:]])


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
