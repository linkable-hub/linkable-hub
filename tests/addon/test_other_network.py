# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of choosing another network for a bridge that was set up here (FirstKey.change). All made up."""
import json
import unittest
from dataclasses import replace
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer, unused_port

import test_first_key as base
from lampui import calls, first_key, rekey, server
from lampui.calls import Call, Refused
from lampui.networks import Lamp, NotSaved, Removed, Unsure
from lampui.pairing import Problem
from new_home import EMPTY, NORTH, SOUTH

ROOT = base.HERE.parent.parent
KEY, OTHER, RING, OAK, BOTH = base.KEY, base.OTHER, base.RING, base.OAK, base.BOTH
LAMPS = [Lamp(1, "Oak"), Lamp(2, "Elm")]
until = base.test_addon.until


class Case(base.Case):
    async def ready(self, bridges=(NORTH,), **how):
        """(home, the new network that North got, one with lamps that was imported after that)"""
        (self.folder / "networks.json").unlink(missing_ok=True)
        (self.folder / "settings.json").unlink(missing_ok=True)
        hub = self.home(bridges, **how)
        made = await hub.first_key.give(NORTH, None)
        garden = hub.networks.add("Garden", bytes.fromhex(KEY), LAMPS)
        del hub.seen[:]
        return hub, made, garden

    def steps(self, hub, bridge=NORTH):
        """What the bridge was told."""
        prefix = hub.world.prefix[bridge] + "_fastcon_"
        return [(c.service.removeprefix(prefix), c.data["kvno"]) for c, _ in hub.seen if c.service.startswith(prefix)]

    def free(self, hub, bridge=NORTH):
        return hub.view()["setNetworks"].get(bridge, {}).get("free")

    async def no(self, hub, text, *what, kind=Problem):
        before, first = len(hub.seen), json.dumps(hub.store["first"])
        with self.assertRaisesRegex(kind, text):
            await hub.first_key.change(*what)
        self.assertEqual((len(hub.seen), json.dumps(hub.store["first"]), hub.first_key.other, hub.first_key.using), (before, first, None, None))


class Changing(Case):
    async def test_the_wrong_choice(self):
        """New network first, the BRMesh lamps later."""
        hub, made, garden = await self.ready()
        self.assertEqual(hub.view()["setNetworks"], {NORTH: {"id": made, "name": "Home", "free": True}})
        key = self.key(hub, made)
        with self.assertLogs("lampui", "INFO") as logs:
            self.assertEqual(await hub.first_key.change(NORTH, made, garden, []), {"network": garden})
        self.assertEqual([c.data for c, _ in hub.seen], [{"kvno": 2, "key_hex": KEY, "make_active": True}, {"kvno": 1}])
        self.assertEqual((self.steps(hub), hub.keys[NORTH]), ([("set_key", 2), ("forget_key", 1)], {2: KEY}))
        self.assertTrue(hub.ring().startswith("active=2 keys=2 "))
        self.assertEqual([n.id for n in hub.networks.all()], [garden])               # nobody needs the other one
        self.assertEqual(hub.networks.get(garden).lamps, tuple(LAMPS))
        self.assertEqual(hub.view()["setNetworks"], {NORTH: {"id": garden, "name": "Garden", "free": False}})
        self.assertEqual((hub.view()["setups"], hub.view()["askKeys"], hub.view()["pair"]["bridges"][0]["problem"]), ({}, [], None))
        self.assertTrue(hub.first_key.has(NORTH))
        for secret in (key, KEY):
            self.assertNotIn(secret, json.dumps(hub.view()) + "".join(logs.output) + repr(hub.first_key.__dict__) + json.dumps(hub.store.data))
        again = self.again(hub)                                                      # all of it is saved
        self.assertEqual(([n.id for n in again.networks.all()], again.first_key.networks()), ([garden], {NORTH: {"id": garden, "name": "Garden", "free": False}}))

    async def test_lights_of_the_configuration(self):
        """They are on the lowest key, and the bridge does not lose that while they have no number. That key stays saved: a lamp may have it."""
        for lights, numbers in (((OAK,), [1]), ((BOTH,), [1, 2])):
            hub, made, garden = await self.ready(lights=lights)
            await hub.first_key.change(NORTH, made, garden, [])
            self.assertEqual(self.steps(hub), [("set_key", 2), ("set_light_kvno", 2), ("forget_key", 1)])
            self.assertEqual((hub.keys[NORTH], hub.key_lights[NORTH]), ({2: KEY}, dict.fromkeys(numbers, 2)))
            self.assertEqual({n.id for n in hub.networks.all()}, {made, garden})

    def test_the_firmware_does_so(self):
        text = (ROOT / "components/fastcon/fastcon_keys.cpp").read_text(encoding="utf-8")
        for words in ("is the base key and known light", "is the active key", "is still on key", "Every other ID, listed, commanded or unknown, uses the BASE key"):
            self.assertIn(words, text)

    async def test_again_and_again(self):
        hub, made, _ = await self.ready()
        for number in (2, 3, 4, 5, 6):                                               # a bridge has room for four
            new = (await hub.first_key.change(NORTH, made, None, []))["network"]
            self.assertEqual((list(hub.keys[NORTH]), [n.name for n in hub.networks.all()][0]), ([number], "Garden"))
            self.assertIsNone(hub.networks.get(made))
            self.assertEqual(len(hub.networks.all()), 2)
            made = new

    async def test_two_bridges(self):
        """Each by itself. The network goes with the last one."""
        hub, made, garden = await self.ready((NORTH, SOUTH))
        await hub.first_key.give(SOUTH, made)
        hub.store["keyed"].clear()
        await hub.first_key.change(NORTH, made, garden, [])
        self.assertIsNotNone(hub.networks.get(made))
        self.assertEqual(hub.keys[SOUTH], {1: self.key(hub, made)})
        await hub.first_key.change(SOUTH, made, garden, [])
        self.assertIsNone(hub.networks.get(made))

    async def test_what_is_not_removed(self):
        """A network that is not from here, or that a bridge has told."""
        hub, made, garden = await self.ready((NORTH, SOUTH))
        hub.store["keyed"][SOUTH] = {"networks": [made], "firmware": [None, None], "left": []}
        await hub.first_key.change(NORTH, made, garden, [])
        self.assertIsNotNone(hub.networks.get(made))
        shed = hub.networks.add("Shed", bytes.fromhex(OTHER), [])
        await hub.first_key.give(SOUTH, shed)
        await hub.first_key.change(SOUTH, shed, garden, [])
        self.assertIsNotNone(hub.networks.get(shed))

    async def test_a_network_with_a_lamp_stays(self):
        """Nobody removes a key that a lamp may need."""
        oak = Lamp(1, "Oak", device_id="2aad00000001", bridge=NORTH)
        for what in ({"lamps": (oak,)}, {"unsure": {1: Unsure("2aad00000001", NORTH)}}, {"removed": {1: Removed(oak, 5)}}, {}):
            hub, made, garden = await self.ready()
            hub.networks._networks[made] = replace(hub.networks.get(made), **what)
            hub.store["first"].clear()
            hub.store["keyed"].clear()
            hub.first_key._clear(made)
            self.assertEqual(hub.networks.get(made) is None, not what, what)

    async def test_lamps_that_nobody_here_knows(self):
        hub, made, garden = await self.ready(lights=(OAK,))
        hub.key_lights[NORTH] = {7: 1, 9: 1}
        for said in ([], [7], [1, 7, 9]):
            self.assertEqual(await hub.first_key.change(NORTH, made, garden, said), {"lost": [7, 9]})
        self.assertEqual((hub.seen, self.free(hub)), ([], True))
        self.assertEqual(await hub.first_key.change(NORTH, made, garden, [7, 9]), {"network": garden})
        self.assertEqual((hub.keys[NORTH], hub.key_lights[NORTH]), ({2: KEY}, {1: 2, 7: 2, 9: 2}))
        self.assertIsNotNone(hub.networks.get(made))                                 # the key of those lamps

    async def test_when_it_is_not_offered(self):
        oak = Lamp(1, "Oak", device_id="2aad00000001", bridge=NORTH)
        for what in ({"lamps": (oak,)}, {"unsure": {1: Unsure("2aad00000001", NORTH)}}, {"removed": {1: Removed(oak, 5)}}):
            hub, made, garden = await self.ready()
            hub.networks._networks[made] = replace(hub.networks.get(made), **what)
            self.assertIs(self.free(hub), False, what)
            await self.no(hub, "has changed", NORTH, made, garden, [])
        for sensor, state, free in (("slots", "1/20; paired light 1", False), ("slots", "0/20; saved", True), ("slots", "unknown", True), ("ring", "active=1 keys=1,2 lights=00000000", False)):
            hub, made, garden = await self.ready()
            hub._set(f"sensor.north_{sensor}", state)
            self.assertIs(self.free(hub), free, state)
        hub.store["first"].clear()                                                   # this one has its key from elsewhere
        self.assertEqual(hub.view()["setNetworks"], {})

    async def test_a_lamp_in_a_slot(self):
        hub, made, garden = await self.ready()
        await hub._new_slot(NORTH, 5, "2aad00000001", "Elm", None)
        hub._set("sensor.north_slots", "unknown")
        self.assertIs(self.free(hub), False)
        hub, made, garden = await self.ready()
        hub.store["removed"][f"slot:{NORTH}/5"] = {"of": "light.x", "name": "", "bridge": "B", "uid": None}
        self.assertIs(self.free(hub), False)

    async def test_refusals(self):
        hub, made, garden = await self.ready((NORTH, SOUTH))
        bare = hub.networks.add("Porch", None, [])
        await self.no(hub, "has changed", NORTH, garden, None, [])                   # a page that is behind
        await self.no(hub, "has changed", NORTH, made, made, [])
        await self.no(hub, "has changed", SOUTH, made, garden, [])
        await self.no(hub, "not saved", NORTH, made, bare, [])
        await self.no(hub, "is gone", NORTH, made, "01234567", [])
        await self.no(hub, "isn't connected", "dev-gone", made, garden, [])
        hub.keys[NORTH] = {255: self.key(hub, made)}
        await self.no(hub, "used up its key numbers", NORTH, made, garden, [])
        hub.keys[NORTH] = {1: OTHER}                                                 # somebody flashed it
        await self.no(hub, "another key by now", NORTH, made, garden, [])
        hub.trouble = lambda call: "before"
        await self.no(hub, "Nothing changed", NORTH, made, garden, [])
        hub.trouble = lambda call: None
        hub.networks.new_key(garden)
        await self.no(hub, "is being changed", NORTH, made, None, [])

    async def test_set_up_is_not_the_way(self):
        """Nobody replaces a key with it."""
        hub, made, garden = await self.ready()
        for network in (None, made, garden):
            await self.refused(hub, "has a key already", network=network)


class Trouble(Case):
    async def test_whatever_is_lost(self):
        """Also after a restart of the app. The next try goes on, and there is one key in the end."""
        ways = [(step, how) for step in ("set_key", "set_light_kvno", "forget_key") for how in ("before", "after", "mute")] + [("get_keys", n) for n in (2, 3, 4, 5)]
        for step, how in ways:
            for restart in (False, True):
                hub, made, garden = await self.ready(lights=(OAK,))
                asked = []

                def trouble(call):
                    if not call.service.endswith(step) or step == "set_light_kvno" and how == "mute":
                        return None
                    asked.append(1)
                    hub.mute = how == "mute"
                    return len(asked) == how and "before" if step == "get_keys" else None if how == "mute" else how
                hub.trouble = trouble
                try:
                    await hub.first_key.change(NORTH, made, garden, [])
                except Problem as err:
                    self.assertIn("No answer yet", str(err), (step, how))
                    self.assertEqual(hub.view()["setups"], {NORTH: {"again": True}})
                    self.assertEqual((hub.view()["pair"]["bridges"][0]["problem"], hub.rekey.bridge_problem(NORTH)), ("nokey", "nokey"))
                    self.assertEqual((hub.view()["setNetworks"], hub.offers.able(NORTH)), ({}, False))
                    for network in (made, garden):
                        self.assertTrue(hub.first_key.uses(network))
                    await self.refused(hub, "is to get the key of Garden", network=made)
                else:
                    self.assertIn((step, how), (("set_key", "after"), ("set_light_kvno", "mute"), ("set_light_kvno", "after"), ("forget_key", "after")))
                hub.mute = False
                keys = hub.keys[NORTH]
                hub._set(hub.world.sensors[NORTH][RING], f"active={max(keys)} keys={','.join(map(str, sorted(keys)))} lights=00000000")
                hub.trouble = lambda call: None
                if restart:
                    hub = self.again(hub, lights=(OAK,))
                if hub.view()["setups"]:
                    self.assertEqual(await hub.first_key.give(NORTH, None), garden)
                self.assertEqual((hub.keys[NORTH], self.key(hub, garden)), ({2: KEY}, KEY), (step, how))
                self.assertEqual(hub.view()["setNetworks"][NORTH]["id"], garden)
                self.assertFalse(hub.first_key.uses(garden))
                self.assertIsNotNone(hub.networks.get(made))                         # Oak may have that key

    async def test_nothing_was_sent(self):
        """Then it is as before, and a network that was made for it is gone again."""
        hub, made, garden = await self.ready()
        first, keyed = json.dumps(hub.store["first"]), json.dumps(hub.store["keyed"])
        self.assertIn(NORTH, keyed)
        hub.trouble = lambda call: None if call.service.endswith("get_keys") else calls.NotTaken()
        for network in (garden, None):
            with self.assertRaises(calls.NotTaken):
                await hub.first_key.change(NORTH, made, network, [])
            self.assertEqual((json.dumps(hub.store["first"]), json.dumps(hub.store["keyed"]), self.free(hub)), (first, keyed, True))
            self.assertEqual({n.id for n in hub.networks.all()}, {made, garden})
        hub.trouble = lambda call: calls.NotTaken() if call.service.endswith("forget_key") else None
        with self.assertRaises(calls.NotTaken):
            await hub.first_key.change(NORTH, made, garden, [])
        self.assertEqual(hub.view()["setups"], {NORTH: {"again": True}})             # it has both keys

    async def test_without_home_assistant(self):
        """A network can be removed then too, but not one of these two."""
        hub, made, garden = await self.ready()
        hub.trouble = lambda call: "before" if call.service.endswith("set_key") else None
        with self.assertRaises(Problem):
            await hub.first_key.change(NORTH, made, garden, [])
        shed = hub.networks.add("Shed", bytes.fromhex(OTHER), [])
        for world in (hub.world, None):
            hub.world = world
            self.assertEqual([hub.first_key.uses(n) for n in (made, garden, shed)], [True, True, False])

    async def test_it_can_not_be_saved(self):
        hub, made, garden = await self.ready()
        with mock.patch.object(hub.store, "save", return_value=False):
            await self.no(hub, "bridge got nothing", NORTH, made, garden, [], kind=NotSaved)
        self.assertTrue(self.free(hub))

    async def test_the_bridge_is_erased_meanwhile(self):
        hub, made, garden = await self.ready()
        hub.trouble = lambda call: "before" if call.service.endswith("set_key") else None
        with self.assertRaises(Problem):
            await hub.first_key.change(NORTH, made, garden, [])
        hub.trouble = lambda call: None
        hub.keys.clear()
        hub._set(hub.world.sensors[NORTH][RING], EMPTY)
        self.assertEqual(await hub.first_key.give(NORTH, None), garden)
        self.assertEqual((hub.keys[NORTH], [n.id for n in hub.networks.all()]), ({1: KEY}, [garden]))

    async def test_the_bridge_is_gone_meanwhile(self):
        for step in ("set_key", "forget_key"):
            hub, made, garden = await self.ready()

            def gone(call):
                if call.service.endswith(step):
                    hub._set(hub.world.sensors[NORTH][RING], "unavailable")
                    return calls.NotTaken()
            hub.trouble = gone
            with self.assertRaises(calls.NotTaken):
                await hub.first_key.change(NORTH, made, garden, [])
            self.assertEqual(hub.store["first"][NORTH]["old"], made)                 # nobody knows, so it has to be checked

    async def test_erased_and_the_key_is_lost_too(self):
        """It still knows which network it was leaving, also after a restart."""
        for restart in (False, True):
            hub, made, garden = await self.ready()
            hub.trouble = lambda call: "before" if call.service.endswith("set_key") else None
            with self.assertRaises(Problem):
                await hub.first_key.change(NORTH, made, garden, [])
            hub.keys.clear()
            hub._set(hub.world.sensors[NORTH][RING], EMPTY)
            with self.assertRaises(Problem):
                await hub.first_key.give(NORTH, None)
            self.assertEqual(hub.store["first"][NORTH]["old"], made)
            hub.keys[NORTH] = {1: KEY}                                               # it came late
            hub._set(hub.world.sensors[NORTH][RING], "active=1 keys=1 lights=00000000")
            hub.trouble = lambda call: None
            if restart:
                hub = self.again(hub)
            self.assertEqual(await hub.first_key.give(NORTH, None), garden)
            self.assertEqual([n.id for n in hub.networks.all()], [garden])

    async def test_a_lamp_is_paired_between_two_tries(self):
        """Nobody has asked about that one. Nothing more happens before the user gives it up, and that is asked once."""
        for step in ("set_key", "forget_key"):
            for restart in (False, True):
                hub, made, garden = await self.ready()
                hub.key_lights[NORTH] = {7: 1}
                hub.trouble = lambda call: "before" if call.service.endswith(step) else None
                with self.assertRaises(Problem):
                    await hub.first_key.change(NORTH, made, garden, [7])
                hub.key_lights[NORTH][5] = 1
                hub.trouble = lambda call: None
                if restart:
                    hub = self.again(hub)
                del hub.seen[:]
                all5 = [5, 7] if step == "set_key" else [5]                          # 7 is on the new key by then
                for given in ((), (7,)):
                    with self.assertRaises(first_key.Strays) as asked:
                        await hub.first_key.give(NORTH, None, given)
                    self.assertEqual((asked.exception.numbers, hub.seen, hub.first_key.leaving(NORTH)), (all5, [], "Home"))
                hub.trouble = lambda call: "before" if call.service.endswith("forget_key") else None
                with self.assertRaises(Problem):
                    await hub.first_key.give(NORTH, None, all5)
                hub.trouble = lambda call: None
                self.assertEqual(await hub.first_key.give(NORTH, None), garden)
                self.assertEqual((hub.keys[NORTH], hub.key_lights[NORTH]), ({2: KEY}, {5: 2, 7: 2}))
                self.assertIsNotNone(hub.networks.get(made))                         # the key of lamps 5 and 7
                self.assertNotIn("lost", hub.store["first"][NORTH])

    async def test_a_lamp_is_paired_while_it_changes(self):
        """It is found before the next step, and the same question is asked as at the start."""
        for after, done in (("get_keys", []), ("set_key", ["set_key"]), ("set_light_kvno", ["set_key", "set_light_kvno"])):
            for new in (False, True):
                hub, made, garden = await self.ready(lights=(OAK,) if after == "set_light_kvno" else ())

                async def ask(call, real=hub._ask_keys):
                    answer = await real(call)
                    if after == "get_keys":
                        hub.key_lights.setdefault(NORTH, {}).setdefault(5, 1)        # right after the first question
                    return answer

                def paired(call):
                    if call.service.endswith(after):
                        hub.key_lights.setdefault(NORTH, {}).setdefault(5, 1)
                hub._ask_keys, hub.trouble = ask, paired
                first, count = json.dumps(hub.store["first"]), len(hub.networks.all())
                self.assertEqual(await hub.first_key.change(NORTH, made, None if new else garden, []), {"lost": [5]}, after)
                self.assertEqual([s for s, _ in self.steps(hub)], done)
                if not done:
                    self.assertEqual((json.dumps(hub.store["first"]), len(hub.networks.all())), (first, count))
                self.assertEqual(hub.key_lights[NORTH][5], 1)
                hub.trouble = lambda call: None
                self.assertEqual(await hub.first_key.change(NORTH, made, None if new else garden, []), {"lost": [5]})
                end = (await hub.first_key.change(NORTH, made, None if new else garden, [5]))["network"]
                self.assertEqual((hub.keys[NORTH], hub.key_lights[NORTH][5]), ({2: self.key(hub, end)}, 2))
                self.assertIsNotNone(hub.networks.get(made))

    async def test_a_step_that_the_bridge_did_not_do(self):
        """Its sensor says yes, and when it is asked it says no: that counts."""
        for step in ("set_key", "forget_key"):
            hub, made, garden = await self.ready()
            key, real = self.key(hub, made), hub._ask_keys
            done = []

            async def ask(call):
                keys = hub.keys[NORTH]
                if done:
                    hub.keys[NORTH] = {1: key} if step == "set_key" else {1: key, 2: KEY}
                try:
                    return await real(call)
                finally:
                    hub.keys[NORTH] = keys
            hub._ask_keys, hub.trouble = ask, lambda call: done.append(1) if call.service.endswith(step) else None
            with self.assertRaisesRegex(Problem, "No answer yet"):
                await hub.first_key.change(NORTH, made, garden, [])
            self.assertEqual(self.steps(hub)[-1][0], step)
            self.assertEqual(hub.store["first"][NORTH]["old"], made)

    async def test_another_key_meanwhile(self):
        hub, made, garden = await self.ready()
        hub.trouble = lambda call: "before" if call.service.endswith("set_key") else None
        with self.assertRaises(Problem):
            await hub.first_key.change(NORTH, made, garden, [])
        hub.trouble, hub.keys[NORTH] = (lambda call: None), {1: OTHER}
        del hub.seen[:]
        with self.assertRaisesRegex(Problem, "another key by now, and keeps it"):
            await hub.first_key.give(NORTH, None)
        self.assertEqual((hub.seen, hub.store["first"], [b["id"] for b in hub.view()["askKeys"]]), ([], {}, [NORTH]))

    async def test_a_quiet_bridge_is_in_doubt(self):
        """It answered nothing, and there was no error either: a call may still be on its way."""
        hub = self.home()
        hub.mute = True
        with self.assertRaisesRegex(Problem, "No answer yet"):
            await hub.first_key.give(NORTH, None)
        self.assertIsNotNone(hub.rekey.doubt.get(NORTH))
        hub, made, garden = await self.ready()
        hub.mute = True
        with self.assertRaisesRegex(Problem, "No answer yet"):
            await hub.first_key.change(NORTH, made, garden, [])
        self.assertIsNotNone(hub.rekey.doubt.get(NORTH))


class After(Case):
    """Everything works with a bridge whose first key has the number 2."""
    async def moved(self):
        hub, made, _ = await self.ready()
        hub.networks.delete(hub.networks.all()[1].id)
        made = (await hub.first_key.change(NORTH, made, None, []))["network"]
        del hub.seen[:]
        return hub, made

    async def test_a_lamp_and_a_new_key(self):
        hub, made = await self.moved()
        session = hub.pairing.search(NORTH, made, 1)
        await until(lambda: session.lamps)
        device = next(iter(session.lamps))
        hub.pairing.join(session.id, session.lamps[device][0], 1, "Oak", False)
        await until(lambda: session.state == "done")
        await until(lambda: hub.view()["lamps"])
        self.assertIs(self.free(hub), False)
        hub.key_lights[NORTH] = {1: 2}                                               # the bridge notes it with the pairing
        hub.networks.new_key(made)
        hub.networks.exported([made])
        hub.networks.filed(made)
        await hub.rekey.give(made, [NORTH])
        self.assertEqual(sorted(hub.keys[NORTH]), [2, 3])
        hub.networks.set_change(made, lamps={1: "said"})
        with mock.patch.object(rekey, "LATE_S", 0):
            await hub.rekey.finish(made, [])
        self.assertEqual((list(hub.keys[NORTH]), hub.networks.get(made).flash), ([3], {}))
        self.assertEqual(hub.keys[NORTH][3], self.key(hub, made))

    async def test_get_the_key(self):
        hub, made = await self.moved()
        key = self.key(hub, made)
        hub.start_over.clear(hub.start_over.mark(), False)
        hub.start_over.add([NORTH])
        self.assertEqual((hub.networks.all(), [b["id"] for b in hub.view()["askKeys"]]), ([], [NORTH]))
        await hub.bridge_keys.take(NORTH, {})
        self.assertEqual([n.key.hex() for n in hub.networks.all()], [key])

    async def test_a_bridge_that_is_removed_and_added(self):
        hub, made, _ = await self.ready()
        with mock.patch.object(hub.store, "save", return_value=False), self.assertRaises(NotSaved):
            hub.start_over.remove(NORTH)
        self.assertTrue(hub.first_key.has(NORTH))
        hub.start_over.remove(NORTH)
        self.assertEqual(hub.store["first"], {})
        hub.start_over.add([NORTH])
        self.assertEqual((hub.view()["setNetworks"], hub.view()["setups"], hub.first_key.has(NORTH)), ({}, {}, False))
        hub, made, garden = await self.ready()                                       # but not what has not ended
        hub.trouble = lambda call: "after" if call.service.endswith("forget_key") else "before" if call.service.endswith("set_key") else None
        with self.assertRaises(Problem):
            await hub.first_key.change(NORTH, made, garden, [])
        hub.start_over.remove(NORTH)
        self.assertEqual(hub.store["first"][NORTH]["old"], made)


class AllowList(Case):
    async def test_only_the_step_that_is_due(self):
        hub, made, garden = await self.ready((NORTH, SOUTH))
        await hub.first_key.give(SOUTH, made)
        del hub.seen[:]

        def call(action, side="north", **data):
            return Call("esphome", f"ble_bridge_{side}_fastcon_{action}", data)

        async def no(wanted, sent=None):
            hub.first_key.other = NORTH, wanted
            with self.assertRaises(Refused, msg=(wanted.service, wanted.data)):
                await hub.call(sent or wanted)
        good = call("set_key", kvno=2, key_hex=KEY, make_active=True)
        await no(good)                                                               # this bridge is not leaving a network
        hub.store["first"][NORTH] = {"network": garden, "has": False}                # a first key that has not ended
        await no(good)
        hub.store["first"][NORTH] = {"network": garden, "has": False, "old": made}
        for data in ({"kvno": 1}, {"kvno": 3}, {"key_hex": OTHER}, {"make_active": False}):
            await no(call("set_key", **{**good.data, **data}))
            await no(good, call("set_key", **{**good.data, **data}))
        await no(good, call("set_key", "south", **good.data))
        await no(call("forget_key", kvno=1))                                         # the only one it has
        await no(call("use_key", kvno=1))
        await no(call("verify_key", light_ids=[1], kvno=1, listen_seconds=5))
        self.assertEqual(hub.seen, [])
        hub.first_key.other = NORTH, good
        await hub.call(good)
        await no(call("forget_key", kvno=2))
        await no(call("forget_key", kvno=7))
        await no(call("set_light_kvno", light_ids=[1], kvno=1))
        await no(call("set_light_kvno", light_ids=[1], kvno=2), call("set_light_kvno", light_ids=[1, 2], kvno=2))
        for step in (call("set_light_kvno", light_ids=[1], kvno=2), call("forget_key", kvno=1)):
            hub.first_key.other = NORTH, step
            await hub.call(step)
        hub.store["first"][NORTH] = {"network": garden, "has": True}
        await no(good)
        self.assertEqual(self.steps(hub), [("set_key", 2), ("set_light_kvno", 2), ("forget_key", 1)])


class Request(Case):
    async def test_over_http(self):
        hub, made, garden = await self.ready()
        port = unused_port()
        client = TestClient(TestServer(server.make_app(hub, port), port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)

        async def post(path, data):
            answer = await client.post(f"/api/{path}", json=data, headers={server.GUARD: "1"})
            return answer.status, await answer.json()
        good = {"bridge": NORTH, "from": made, "network": garden, "lost": []}
        for wrong in ({}, {**good, "from": None}, {**good, "lost": None}, {**good, "lost": ["7"]}, {**good, "lost": [0]}, {**good, "network": 5}, {**good, "key": KEY}):
            self.assertEqual((await post("bridges/network", wrong))[0], 400, wrong)
        hub.key_lights[NORTH] = {7: 1}
        self.assertEqual(await post("bridges/network", good), (200, {"lost": [7]}))
        self.assertEqual(hub.seen, [])
        hub.trouble = lambda call: "before" if call.service.endswith("forget_key") else None
        self.assertIn("No answer yet", str(await post("bridges/network", {**good, "lost": [7]})))
        for network in (made, garden):
            self.assertIn("is getting this key", str(await post("networks/delete", {"network": network, "mark": hub.network_mark(network)})))
        hub.trouble = lambda call: None
        hub.key_lights[NORTH][5] = 1
        self.assertEqual(await post("bridges/setup", {"bridge": NORTH, "network": None, "lost": []}), (200, {"lost": [5], "from": "Home"}))
        self.assertEqual(await post("bridges/setup", {"bridge": NORTH, "network": None, "lost": [5]}), (200, {"network": garden}))
        self.assertEqual(hub.keys[NORTH], {2: KEY})


if __name__ == "__main__":
    unittest.main()
