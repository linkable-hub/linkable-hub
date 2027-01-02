# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of getting the key that a bridge already has (bridge_keys.py). Keys, device IDs and lamps are made up."""
import asyncio
import copy
import json
import logging
import pathlib
import sys
import tempfile
import unittest
from dataclasses import replace
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "addon"))

from aiohttp import web                                             # noqa: E402
from aiohttp.test_utils import TestServer                           # noqa: E402

import test_addon                                                   # noqa: E402
from lampui import bridge_keys, hub as hubs, networks as store_file, support                # noqa: E402
from lampui.history import History                                  # noqa: E402
from lampui.networks import Change, Lamp, Networks, NotSaved, Pending, Unsure      # noqa: E402
from lampui.pairing import Problem, Session                         # noqa: E402
from lampui.store import Store                                      # noqa: E402
import test_one_lamp                                                # noqa: E402
import twin_home                                                    # noqa: E402
from newer import entity                                            # noqa: E402
from test_rekey import fixture                                      # noqa: E402

NORTH, SOUTH = test_addon.NORTH, test_addon.SOUTH
KEY, OTHER = "9f3ac15e", "c4d2817b"
OAK, PORCH, GATE = (1, "Oak", NORTH), (3, "Porch", NORTH), (4, "Gate", SOUTH)
ACTION = "fastcon_get_keys"
# A key as text, as bytes in an error or a dataclass, and that once more in JSON.
FORMS = (KEY, repr(bytes.fromhex(KEY))[2:-1].lower(), json.dumps(repr(bytes.fromhex(KEY)))[3:-2].lower(), ", ".join(map(str, bytes.fromhex(KEY))))


def says(*keys, placeholder=False):
    """What a bridge answers. keys: (number, key, its lamps)."""
    return {"keys": [{"number": n, "key": k, "active": i == 0, "lamps": list(lamps)} for i, (n, k, lamps) in enumerate(keys)], "placeholder": placeholder}


def home(answers=None, lights=(OAK, PORCH), able=(NORTH, SOUTH), change=None, networks=None, linked=False):
    raw = fixture(lights=lights)
    raw["esphome_services"].update({f"ble_bridge_{b[4:]}_{ACTION}": {} for b in able})
    raw["bridge_keys"] = {NORTH: says((1, KEY, (1, 3)))} if answers is None else answers
    if not linked:
        raw["entities"] = [e for e in raw["entities"] if "_link" not in e["entity_id"]]
    if change:
        change(raw)
    return hubs.FixtureHub(Store(), raw, "garden", networks or Networks())


class Reading(unittest.TestCase):
    def test_an_answer(self):
        keys, placeholder = bridge_keys.read(says((2, OTHER, (4,)), (1, KEY, ())))
        self.assertEqual(([(k.number, k.key.hex(), set(k.lamps)) for k in keys], placeholder), ([(1, KEY, set()), (2, OTHER, {4})], False))
        self.clean(repr(keys) + str(keys))
        self.assertEqual(bridge_keys.read(says(placeholder=True)), ([], True))

    def test_what_makes_no_sense(self):
        good = says((1, KEY, (1,)), (2, OTHER, (2,)))
        for wrong in (None, [], KEY, {}, {"keys": []}, {"keys": {}, "placeholder": False}, {**good, "placeholder": 1}, {"keys": good["keys"] * 3, "placeholder": False},
                      *({"keys": [{**good["keys"][0], **odd}, good["keys"][1]], "placeholder": False} for odd in (
                          {"number": 0}, {"number": 256}, {"number": True}, {"number": "1"}, {"number": 2}, {"key": OTHER}, {"key": "00000000"}, {"key": KEY.upper()}, {"key": KEY + "\n"},
                          {"key": KEY[:6]}, {"key": None}, {"lamps": None}, {"lamps": [0]}, {"lamps": [256]}, {"lamps": [True]}, {"lamps": ["1"]}, {"lamps": [2]}))):
            with self.assertRaises(Problem, msg=str(wrong)) as caught:
                bridge_keys.read(wrong)
            self.clean(str(caught.exception))

    def clean(self, text):
        for form in FORMS:
            self.assertNotIn(form, text.lower())


class Taking(unittest.IsolatedAsyncioTestCase):
    def take(self, hub, bridge=NORTH, **chosen):
        return hub.bridge_keys.take(bridge, {int(k[1:]): v for k, v in chosen.items()})

    def offered(self, hub):
        return [b["id"] for b in hub.bridge_keys.view()]

    def saved(self, hub):
        return [(n.name, n.key and n.key.hex(), [(l.number, l.name) for l in n.lamps]) for n in hub.networks.all()]

    async def refused(self, hub, text, bridge=NORTH, asked=0):
        before = self.saved(hub)
        with self.assertRaises((Problem, NotSaved)) as caught:
            await self.take(hub, bridge)
        self.assertIn(text, str(caught.exception))
        self.assertNotIn(KEY, str(caught.exception))
        self.assertEqual((len(hub.sent), self.saved(hub)), (asked, before))

    async def test_a_new_network(self):
        hub = home()
        self.assertEqual((hub.sent, sorted(self.offered(hub))), ([], [NORTH, SOUTH]))       # never by itself
        self.assertEqual(await self.take(hub), {"networks": [{"name": "North bridge", "what": "new", "lamps": 2}], "unclear": 0, "reserved": 0})
        self.assertEqual(self.saved(hub), [("North bridge", KEY, [(1, "Oak"), (3, "Porch")])])
        self.assertEqual({l.bridge for l in hub.networks.all()[0].lamps}, {NORTH})
        self.assertEqual([(c.domain, c.service, c.data) for c in hub.sent], [("esphome", f"ble_bridge_north_{ACTION}", {})])    # and nothing for a lamp
        self.assertEqual(self.offered(hub), [SOUTH])

    async def test_the_lamps_that_the_bridge_does_not_name(self):
        """It has one key, so they are on that."""
        hub = home({NORTH: says((1, KEY, ()))})
        await self.take(hub)
        self.assertEqual(self.saved(hub), [("North bridge", KEY, [(1, "Oak"), (3, "Porch")])])

    async def test_no_lamps(self):
        hub = home(lights=())
        self.assertEqual((await self.take(hub))["networks"], [{"name": "North bridge", "what": "new", "lamps": 0}])

    async def test_already_saved(self):
        hub = home()
        hub.networks.add("Garden", bytes.fromhex(KEY), [Lamp(9, "Plum")])
        self.assertEqual(await self.take(hub), {"networks": [{"name": "Garden", "what": "saved", "lamps": 2}], "unclear": 0, "reserved": 0})
        self.assertEqual(self.saved(hub), [("Garden", KEY, [(1, "Oak"), (3, "Porch"), (9, "Plum")])])
        self.assertEqual(self.offered(hub), [SOUTH])
        self.assertEqual(await self.take(hub), {"networks": [{"name": "Garden", "what": "saved", "lamps": 0}], "unclear": 0, "reserved": 0})

    async def test_what_is_saved_stays(self):
        """A lamp that is there, and a number that is not free."""
        plum = Lamp(1, "Plum", "rgbw", 43169, "2aad00000001", (2,), SOUTH)
        for key in (KEY, None):
            hub = home(lights=(OAK, PORCH, (5, "Hedge", NORTH), (6, "Step", NORTH)))
            garden = hub.networks.add("Garden", key and bytes.fromhex(key), [plum, Lamp(3, "Old porch", bridge=NORTH)], {2: "Path"}, unsure={5: Unsure("2aad00000005")})
            hub.networks.remove(garden, [3])
            before = hub.networks.get(garden)
            if not key:
                self.assertIn("ask", await self.take(hub))                                 # Plum belongs to another bridge
            self.assertEqual(await self.take(hub, k1=garden), {"networks": [{"name": "Garden", "what": "saved" if key else "filled", "lamps": 1}], "unclear": 0, "reserved": 2})
            after = hub.networks.get(garden)
            self.assertEqual((after.lamps[0], [l.number for l in after.lamps]), (plum, [1, 6]))
            self.assertEqual((after.removed, after.unsure, after.groups, after.key.hex()), (before.removed, before.unsure, before.groups, KEY))
            self.assertNotIn(NORTH, self.offered(hub))
            hub.networks.put_back(garden, [3])
            self.assertEqual(hub.networks.get(garden).lamp(3).name, "Old porch")

    async def test_another_bridge_pairs_into_that_network(self):
        hub = home()
        garden = hub.networks.add("Garden", bytes.fromhex(KEY))
        hub.networks.settle = lambda: None
        hub.networks.pending = Pending(garden, "dev-far", 1, Lamp(3, "Hedge"))
        await self.refused(hub, "A lamp is being paired here", asked=1)

    async def test_a_second_bridge_with_the_same_key(self):
        """Not linked: each one is asked when the user taps it."""
        hub = home({NORTH: says((1, KEY, ())), SOUTH: says((7, KEY, ()))}, lights=(OAK, PORCH, GATE, (1, "Oak again", SOUTH)))
        await self.take(hub)
        self.assertEqual(await self.take(hub, SOUTH), {"networks": [{"name": "North bridge", "what": "saved", "lamps": 1}], "unclear": 0, "reserved": 0})
        self.assertEqual([(l.number, l.name, l.bridge) for l in hub.networks.all()[0].lamps], [(1, "Oak", NORTH), (3, "Porch", NORTH), (4, "Gate", SOUTH)])
        self.assertEqual(self.offered(hub), [])

    async def test_a_new_lamp_brings_it_back(self):
        hub = home()
        await self.take(hub)
        hub.store["numbers"]["light.l3_north"] = 8                                         # Home Assistant has a lamp now that nobody saved
        self.assertIn(NORTH, self.offered(hub))
        self.assertEqual((await self.take(hub))["networks"], [{"name": "North bridge", "what": "saved", "lamps": 1}])
        self.assertNotIn(NORTH, self.offered(hub))

    async def test_new_firmware_brings_it_back(self):
        def version(hub, text):
            sensor = hub.world.sensors[NORTH].setdefault("LinkaBLE firmware", "sensor.made_up_version")
            hub.world.states[sensor] = {"entity_id": sensor, "state": text, "attributes": {}}
        hub = home()
        version(hub, "0.2.0-beta.5")
        await self.take(hub)
        store = Store()
        store.load(json.loads(json.dumps(hub.store.data)))                                 # also after a restart
        hub.store = store
        for text in ("unavailable", "unknown", "0.2.0-beta.5"):                            # nobody knows, or nothing new
            version(hub, text)
            self.assertNotIn(NORTH, self.offered(hub), text)
        built = hub.world.bridges[NORTH]["sw_version"]
        hub.world.bridges[NORTH]["sw_version"] = None
        self.assertNotIn(NORTH, self.offered(hub))
        for change in (lambda: version(hub, "0.2.0-beta.6"), lambda: hub.world.bridges[NORTH].update(sw_version=built.replace("10:00", "11:00"))):
            hub.world.bridges[NORTH]["sw_version"] = built
            change()
            self.assertIn(NORTH, self.offered(hub))
            hub.answers[NORTH] = says((1, OTHER, ()))
            await self.take(hub)
            self.assertNotIn(NORTH, self.offered(hub))
            built = hub.world.bridges[NORTH]["sw_version"]
        self.assertEqual([k for _, k, _ in self.saved(hub)], [KEY, OTHER])

    async def test_it_fills_in_the_key(self):
        hub = home()
        garden = hub.networks.add("Garden", None, [Lamp(1, "Plum", bridge=NORTH)])
        self.assertIn(NORTH, self.offered(hub))
        self.assertEqual(await self.take(hub), {"networks": [{"name": "Garden", "what": "filled", "lamps": 1}], "unclear": 0, "reserved": 0})
        self.assertEqual((self.saved(hub), hub.networks.all()[0].id), ([("Garden", KEY, [(1, "Plum"), (3, "Porch")])], garden))
        self.assertNotIn(NORTH, self.offered(hub))

    async def test_it_asks_where_it_cannot_know(self):
        """A network without a key, and nobody knows which bridge it belongs to."""
        for choice in ("network", "new"):
            hub = home()
            garden = hub.networks.add("Garden", None, [Lamp(1, "Plum")])
            self.assertEqual(await self.take(hub), {"ask": {"key": 1, "several": False, "new": True, "networks": [{"id": garden, "name": "Garden", "typed": False}]}})
            self.assertEqual(self.saved(hub), [("Garden", None, [(1, "Plum")])])
            self.assertIn("ask", await self.take(hub, k1="ffffffff"))                     # not one of the answers
            answer = await self.take(hub, k1=garden if choice == "network" else None)
            self.assertEqual([n["what"] for n in answer["networks"]], ["filled" if choice == "network" else "new"])
            self.assertEqual(len(self.saved(hub)), 1 if choice == "network" else 2)

    def typed(self, hub, key, *lamps, name="Garden"):
        """As when the user has typed the key of a network (post_key_save)."""
        network = hub.networks.add(name, bytes.fromhex(key), lamps)
        hub.store["typed"][network] = 1
        return network

    async def test_a_typed_key_that_is_right(self):
        hub = home({b: says((1, KEY, ())) for b in (NORTH, SOUTH)}, lights=(OAK, PORCH, GATE))
        self.typed(hub, KEY, Lamp(1, "Oak", bridge=NORTH), Lamp(3, "Porch", bridge=NORTH), Lamp(4, "Gate", bridge=SOUTH))
        self.assertEqual(sorted(self.offered(hub)), [NORTH, SOUTH])                       # nobody has confirmed it
        self.assertEqual((await self.take(hub))["networks"], [{"name": "Garden", "what": "saved", "lamps": 0}])
        self.assertEqual((self.offered(hub), hub.store["typed"]), ([], {}))               # one bridge is enough

    async def test_a_typed_key_that_is_wrong(self):
        hub = home()
        garden = self.typed(hub, OTHER, Lamp(1, "Oak", bridge=NORTH), Lamp(3, "Porch", bridge=NORTH))
        before = self.saved(hub)
        ask = {"ask": {"key": 1, "several": False, "new": False, "networks": [{"id": garden, "name": "Garden", "typed": True}]}}
        self.assertEqual(await self.take(hub), ask)
        self.assertEqual(await self.take(hub, k1=None), ask)                              # no second network with the same lamps
        self.assertEqual((self.saved(hub), sorted(self.offered(hub)), hub.store["typed"]), (before, [NORTH, SOUTH], {garden: 1}))
        self.assertEqual((await self.take(hub, k1=garden))["networks"], [{"name": "Garden", "what": "filled", "lamps": 0}])
        self.assertEqual((self.saved(hub), self.offered(hub), hub.store["typed"]), ([("Garden", KEY, before[0][2])], [SOUTH], {}))

    async def test_a_typed_key_of_imported_lamps(self):
        """Nobody knows which bridge they belong to. Only the same numbers make it worth a question."""
        for number, asks in ((1, True), (9, False)):
            hub = home()
            garden = self.typed(hub, OTHER, Lamp(number, "Plum"))
            answer = await self.take(hub)
            if asks:
                self.assertEqual(answer["ask"], {"key": 1, "several": False, "new": True, "networks": [{"id": garden, "name": "Garden", "typed": True}]})
                answer = await self.take(hub, k1=None)
            self.assertEqual([n["what"] for n in answer["networks"]], ["new"])
            self.assertEqual((self.saved(hub)[0], hub.store["typed"]), (("Garden", OTHER, [(number, "Plum")]), {garden: 1}))

    async def test_a_typed_key_besides_another_network(self):
        """The bridge has the typed key too, so it is right, and the other key is another network's."""
        for named in ((3,), ()):
            hub = home({NORTH: says((1, KEY, (1,)), (2, OTHER, named))})
            self.typed(hub, OTHER, Lamp(3, "Porch", bridge=NORTH))
            self.assertEqual([(n["name"], n["what"]) for n in (await self.take(hub))["networks"]], [("North bridge, key 1", "new"), ("Garden", "saved")])
            self.assertEqual(hub.store["typed"], {})

    async def test_a_typed_key_is_not_forgotten_after_an_answer(self):
        """The bridge has told its key before, or the key belongs to another network by now."""
        oak, porch = Lamp(1, "Oak", bridge=NORTH), Lamp(3, "Porch", bridge=NORTH)
        hub = home({b: says((1, KEY, ())) for b in (NORTH, SOUTH)}, lights=(OAK, PORCH, GATE))
        self.typed(hub, OTHER, oak, porch)
        await self.take(hub, SOUTH)
        self.assertEqual(await self.take(hub), {"networks": [{"name": "BLE Bridge South", "what": "saved", "lamps": 2}], "unclear": 0, "reserved": 0, "other": ["Garden"]})
        self.assertEqual(self.offered(hub), [NORTH])
        hub = home()                                                                       # two wrong ones at one bridge
        garden = self.typed(hub, OTHER, oak)
        self.typed(hub, "0badf00d", porch, name="Shed")
        self.assertEqual((await self.take(hub))["ask"]["new"], True)
        self.assertEqual((await self.take(hub, k1=garden))["other"], ["Shed"])
        self.assertIn(NORTH, self.offered(hub))
        hub = home()                                                                       # typed after the bridge was asked
        await self.take(hub)
        self.assertNotIn(NORTH, self.offered(hub))
        self.typed(hub, OTHER, Lamp(5, "Hedge", bridge=NORTH))
        self.assertIn(NORTH, self.offered(hub))

    async def test_a_typed_key_that_the_linked_bridge_has(self):
        hub = home({NORTH: says((1, KEY, ())), SOUTH: says((1, OTHER, ()))}, linked=True)
        self.typed(hub, OTHER, Lamp(1, "Plum"))
        self.assertEqual([n["what"] for n in (await self.take(hub))["networks"]], ["new"])                        # it is right, so no question
        self.assertEqual((self.saved(hub)[0], hub.store["typed"]), (("Garden", OTHER, [(1, "Plum")]), {}))

    async def test_a_network_of_another_bridge_is_not_asked_about(self):
        hub = home()
        hub.networks.add("Garden", None, [Lamp(4, "Gate", bridge=SOUTH)])
        self.assertEqual([n["what"] for n in (await self.take(hub))["networks"]], ["new"])
        self.assertEqual(self.saved(hub)[0], ("Garden", None, [(4, "Gate")]))

    async def test_several_keys(self):
        hub = home({NORTH: says((1, KEY, (1,)), (2, OTHER, (5,)))}, lights=(OAK, PORCH, (5, "Hedge", NORTH)))
        self.assertEqual(await self.take(hub), {"networks": [{"name": "North bridge, key 1", "what": "new", "lamps": 1}, {"name": "North bridge, key 2", "what": "new", "lamps": 1}],
                                                "unclear": 1, "reserved": 0})                                # Porch: nobody said which key it is on
        self.assertEqual(self.saved(hub), [("North bridge, key 1", KEY, [(1, "Oak")]), ("North bridge, key 2", OTHER, [(5, "Hedge")])])
        self.assertNotIn(NORTH, self.offered(hub))

    async def test_several_keys_and_networks_without_one(self):
        answers = {NORTH: says((1, KEY, (1,)), (2, OTHER, (5,)))}
        hub = home(answers)                                                                # sure: the bridge says which key these lamps are on
        hub.networks.add("Garden", None, [Lamp(5, "Hedge", bridge=NORTH)])
        self.assertEqual([(n["name"], n["what"]) for n in (await self.take(hub))["networks"]], [("North bridge, key 1", "new"), ("Garden", "filled")])
        self.assertEqual(next(k for name, k, _ in self.saved(hub) if name == "Garden"), OTHER)
        hub = home(answers)                                                                # not sure: it says nothing about one of them
        garden = hub.networks.add("Garden", None, [Lamp(5, "Hedge", bridge=NORTH), Lamp(6, "Step", bridge=NORTH)])
        self.assertEqual(await self.take(hub), {"ask": {"key": 1, "several": True, "new": True, "networks": [{"id": garden, "name": "Garden", "typed": False}]}})
        self.assertEqual((await self.take(hub, k1=None))["ask"]["key"], 2)
        self.assertEqual([n["what"] for n in (await self.take(hub, k1=None, k2=garden))["networks"]], ["new", "filled"])

    async def test_linked_bridges(self):
        """With the same key they give one network, with the lamps of both."""
        hub = home({b: says((1, KEY, ())) for b in (NORTH, SOUTH)}, lights=(OAK, PORCH, GATE), linked=True)
        self.assertEqual((await self.take(hub))["networks"], [{"name": "North bridge", "what": "new", "lamps": 3}])
        self.assertEqual([(l.number, l.bridge) for l in hub.networks.all()[0].lamps], [(1, NORTH), (3, NORTH), (4, SOUTH)])
        self.assertEqual(self.offered(hub), [])
        hub = home({NORTH: says((1, KEY, ())), SOUTH: says((1, OTHER, ()))}, lights=(OAK, PORCH, GATE), linked=True)      # another key
        self.assertEqual((await self.take(hub))["networks"], [{"name": "North bridge", "what": "new", "lamps": 2}])
        self.assertEqual(self.offered(hub), [SOUTH])
        hub = home({NORTH: says((1, KEY, ()))}, lights=(OAK, GATE), linked=True)            # the other one does not answer
        self.assertEqual((await self.take(hub))["networks"], [{"name": "North bridge", "what": "new", "lamps": 1}])
        self.assertEqual(self.offered(hub), [SOUTH])

    async def test_no_key(self):
        await self.refused(home({NORTH: says(placeholder=True)}), "no key of its own yet", asked=1)
        await self.refused(home({NORTH: says()}), "no key of its own yet", asked=1)
        await self.refused(home({NORTH: {"keys": [{"key": KEY}]}}), "", asked=1)
        hub = home({NORTH: says((2, KEY, (1,)), placeholder=True)})                         # a real one besides it: Porch may be on the other
        self.assertEqual(await self.take(hub), {"networks": [{"name": "North bridge", "what": "new", "lamps": 1}], "unclear": 1, "reserved": 0})

    async def test_when_it_is_not_asked(self):
        def changing(hub):
            n = hub.networks.add("Garden", bytes.fromhex(OTHER))
            hub.networks._networks[n] = replace(hub.networks.get(n), change=Change(bytes.fromhex("0badf00d")))

        def searching(bridge):
            def start(hub):
                hub.pairing.session = Session(bridge, None, 5)
            return start

        def unfinished(hub):
            hub.networks._networks["0badf00d"] = replace(hub.networks.get(hub.networks.add("Garden", None, [])), id="0badf00d")
            hub.networks.settle = lambda: None
            hub.networks.pending = Pending("0badf00d", NORTH, 1, Lamp(5, "Hedge"))
        for prepare, text in ((changing, "The key of Garden is being changed"), (searching(NORTH), "searching or pairing"), (unfinished, "searching or pairing"),
                              (lambda hub: setattr(hub.install, "job", mock.Mock(state="sending", bridge=NORTH)), "being updated"),
                              (lambda hub: setattr(hub.networks, "locked", "The saved networks are damaged."), "damaged")):
            with self.subTest(text):
                hub = home()
                prepare(hub)
                await self.refused(hub, text)
        hub = home(linked=True)
        searching(SOUTH)(hub)
        await self.refused(hub, "searching or pairing")
        await self.refused(home(able=()), "Update its firmware")
        await self.refused(home(), "", bridge="dev-plug")
        await self.refused(home(change=lambda raw: [s.update(state="unavailable") for s in raw["states"] if "north" in s["entity_id"]]), "offline")
        hub = home(change=lambda raw: [s.update(state="on|heard=5") for s in raw["states"] if s["entity_id"] == "sensor.north_pairing"])
        await self.refused(hub, "searching or pairing")

    async def test_what_changes_while_it_answers(self):
        hub = home()
        answer = hub._ask_keys

        async def slow(call):
            hub.pairing.session = Session(NORTH, None, 5)
            return await answer(call)
        hub._ask_keys = slow
        await self.refused(hub, "searching or pairing", asked=1)
        self.assertIsNone(hub.bridge_keys.permit)

    async def test_two_taps(self):
        hub = home()
        hub.held = asyncio.Event()
        answer = hub._ask_keys

        async def slow(call):
            await hub.held.wait()
            return await answer(call)
        hub._ask_keys = slow
        first = asyncio.create_task(self.take(hub))
        await asyncio.sleep(0)
        with self.assertRaisesRegex(Problem, "already"):
            await self.take(hub)
        hub.held.set()
        self.assertEqual((await first)["networks"][0]["what"], "new")

    async def test_all_or_nothing(self):
        hub = home({NORTH: says((1, KEY, (1,)), (2, OTHER, (3,)))})
        with mock.patch("lampui.networks.MAX_NETWORKS", 1):
            await self.refused(hub, "At most", asked=1)
        self.assertIn(NORTH, self.offered(hub))

    async def test_besides_the_placeholder_a_number_has_to_be_named(self):
        """One real key, but lamp 3 may be on the placeholder."""
        hub = home({NORTH: says((2, KEY, (1,)), placeholder=True)})
        garden = hub.networks.add("Garden", None, [Lamp(3, "Porch", bridge=NORTH)])
        self.assertEqual(await self.take(hub), {"ask": {"key": 2, "several": False, "new": True, "networks": [{"id": garden, "name": "Garden", "typed": False}]}})
        self.assertEqual(self.saved(hub), [("Garden", None, [(3, "Porch")])])
        hub = home({NORTH: says((2, KEY, (1,)), placeholder=True)})
        hub.networks.add("Garden", None, [Lamp(1, "Oak", bridge=NORTH)])                    # this one is named
        self.assertEqual((await self.take(hub))["networks"], [{"name": "Garden", "what": "filled", "lamps": 0}])

    async def test_a_network_of_two_bridges(self):
        """Not linked, and with other keys: nobody knows whose key it is."""
        answers, lights = {NORTH: says((1, KEY, ())), SOUTH: says((1, OTHER, ()))}, (OAK, PORCH, GATE)
        for name, lamps, unsure, removed in (
                ("Garden", [Lamp(1, "Oak", bridge=NORTH), Lamp(4, "Gate", bridge=SOUTH)], {}, ()),
                ("South net", [Lamp(4, "Gate", bridge=SOUTH), Lamp(5, "Hedge", bridge=SOUTH)], {6: Unsure("2aad00000006", NORTH)}, ()),
                ("Garden", [Lamp(1, "Oak", bridge=NORTH), Lamp(4, "Gate", bridge=SOUTH)], {}, (4,))):
            hub = home(answers, lights)
            net = hub.networks.add(name, None, lamps, unsure=unsure)
            if removed:
                hub.networks.remove(net, removed)
            before = self.saved(hub)
            self.assertEqual(await self.take(hub), {"ask": {"key": 1, "several": False, "new": True, "networks": [{"id": net, "name": name, "typed": False}]}})
            self.assertEqual(self.saved(hub), before)
        hub = home(answers, (OAK,))
        hub.networks.add("Garden", None, [Lamp(1, "Oak", bridge=NORTH), Lamp(4, "Gate", bridge="dev-gone")])      # Home Assistant does not know that bridge
        self.assertEqual((await self.take(hub))["networks"][0]["what"], "filled")

    async def test_a_bridge_with_the_old_key(self):
        """After a key change it was flashed with the old key, which nobody has any more."""
        for answer, number in ((says((1, OTHER, (1, 3))), 2), (says((1, OTHER, (1, 3))), None), (says((1, OTHER, (3,)), (2, KEY, (1,))), None)):
            for linked in (False, True):
                hub = home({NORTH: answer, SOUTH: answer}, linked=linked)
                garden = hub.networks.add("Garden", bytes.fromhex(KEY), [Lamp(1, "Oak", bridge=NORTH)])
                hub.networks._networks[garden] = replace(hub.networks.get(garden), flash={SOUTH if linked else NORTH: number})
                name = "BLE Bridge South" if linked else "North bridge"
                await self.refused(hub, "This bridge still has the old key of Garden. Put the new key in ESPHome first." if number else
                                   f"This may be the old key of Garden. If not, tap Done for {name} under Networks, Garden.", asked=1 + linked)
                self.assertEqual(hub.store["keyed"], {})
        hub = home({NORTH: says((1, OTHER, (3,)), (2, KEY, (1,)))})                         # it has the new one, and one of another network
        garden = hub.networks.add("Garden", bytes.fromhex(KEY), [Lamp(1, "Oak", bridge=NORTH)])
        hub.networks._networks[garden] = replace(hub.networks.get(garden), flash={NORTH: 2})
        self.assertEqual([n["what"] for n in (await self.take(hub))["networks"]], ["new", "saved"])

    async def test_the_linked_bridge_of_a_network_with_a_new_key(self):
        """It was never in that network. Its key is another one, and the only copy of it: nobody may be told to replace it."""
        def changed():
            hub = home({NORTH: says((1, KEY, (1, 3))), SOUTH: says((1, OTHER, (4,)))}, (OAK, PORCH, GATE), linked=True)
            garden = hub.networks.add("Garden", bytes.fromhex(KEY), [Lamp(1, "Oak", bridge=NORTH), Lamp(3, "Porch", bridge=NORTH)])
            hub.networks._networks[garden] = replace(hub.networks.get(garden), flash={NORTH: 2, SOUTH: None})
            return hub, garden
        hub, garden = changed()
        await self.refused(hub, "This may be the old key of Garden. If not, tap Done for BLE Bridge South under Networks, Garden.", bridge=SOUTH, asked=2)
        self.assertEqual(hub.store["keyed"], {})
        hub.networks.flashed(garden, SOUTH)
        self.assertEqual((await self.take(hub, SOUTH))["networks"], [{"name": "BLE Bridge South", "what": "new", "lamps": 1}])
        self.assertEqual(self.saved(hub), [("Garden", KEY, [(1, "Oak"), (3, "Porch")]), ("BLE Bridge South", OTHER, [(4, "Gate")])])
        hub, garden = changed()
        hub.networks.add("Patio", bytes.fromhex(OTHER))                                    # a network has it, so it is not the old one
        self.assertEqual((await self.take(hub, SOUTH))["networks"], [{"name": "Patio", "what": "saved", "lamps": 1}])

    async def test_what_is_sure_comes_first(self):
        hub = home({NORTH: says((1, OTHER, (1,))), SOUTH: says((1, OTHER, (4,)))}, (OAK, GATE), linked=True)
        garden = hub.networks.add("Garden", bytes.fromhex(KEY))
        hub.networks._networks[garden] = replace(hub.networks.get(garden), flash={NORTH: None, SOUTH: 2})
        await self.refused(hub, "This bridge still has the old key of Garden. Put the new key in ESPHome first.", asked=2)

    async def remove(self, hub, light):
        await hub.removal.remove(light, hub.there().ways(light))

    async def test_a_light_that_was_removed(self):
        """Home Assistant still has it, but the user does not want it here."""
        hub = home()
        await self.remove(hub, "light.l3_north")
        self.assertEqual(await self.take(hub), {"networks": [{"name": "North bridge", "what": "new", "lamps": 1}], "unclear": 0, "reserved": 0})
        self.assertEqual(self.saved(hub), [("North bridge", KEY, [(1, "Oak")])])
        self.assertEqual(self.offered(hub), [SOUTH])
        await hub.removal.add("light.l3_north")
        self.assertEqual(sorted(self.offered(hub)), [NORTH, SOUTH])
        self.assertEqual((await self.take(hub))["networks"], [{"name": "North bridge", "what": "saved", "lamps": 1}])
        self.assertEqual(self.saved(hub), [("North bridge", KEY, [(1, "Oak"), (3, "Porch")])])

    async def test_no_button_for_a_light_that_was_removed(self):
        hub = home()
        hub.networks.add("Garden", bytes.fromhex(KEY), [Lamp(1, "Oak", bridge=NORTH)])
        self.assertIn(NORTH, self.offered(hub))
        await self.remove(hub, "light.l3_north")
        self.assertNotIn(NORTH, self.offered(hub))
        await hub.removal.add("light.l3_north")
        self.assertIn(NORTH, self.offered(hub))

    async def test_a_removed_light_in_a_group_of_the_linked_bridge(self):
        def group(raw):
            next(e for e in raw["entities"] if e["entity_id"] == "light.l4_south")["unique_id"] = "made-up-light-gate"
            raw["events"].append(entity(SOUTH, "gate", "1,3"))
        hub = home({NORTH: says((1, KEY, (1, 3))), SOUTH: says((1, KEY, (1, 3)))}, (OAK, PORCH, GATE), change=group, linked=True)
        hub.store["numbers"].pop("light.l4_south")
        self.assertEqual(hub.world.kind("light.l4_south", hub.store), "group")
        await self.remove(hub, "light.l3_north")
        await self.take(hub)
        self.assertEqual(self.saved(hub), [("North bridge", KEY, [(1, "Oak")])])

    async def test_another_light_has_the_number_of_a_removed_one(self):
        """That one is on the page, so its lamp belongs to the network."""
        hub = home(lights=(OAK, PORCH, (5, "Hedge", NORTH)))
        await self.remove(hub, "light.l3_north")
        hub.store["numbers"]["light.l5_north"] = 3
        await self.take(hub)
        self.assertEqual(self.saved(hub), [("North bridge", KEY, [(1, "Oak"), (3, "Hedge")])])

    def pond(self, restart, store=None):
        """A home with lamp 30 in a lamp slot of North, and a group there that has it, too. restart: seconds until the bridge is back without the lamp."""
        patched = mock.patch.object(hubs.FixtureHub, "SLOT_RESTART_S", restart)
        patched.start()
        self.addCleanup(patched.stop)

        def change(raw):
            twin_home.slot(raw, NORTH, "light.pond", "Pond", 30)
            next(e for e in raw["events"] if e["data"].get("object_id") == "all_oaks")["data"]["light_ids"] += ",30"
            raw["esphome_services"][f"ble_bridge_north_{ACTION}"] = {}
            raw["bridge_keys"] = {NORTH: says((1, KEY, ()))}
            if store:
                raw["settings"] = copy.deepcopy(store.data)
        hub = test_one_lamp.home(change)
        self.assertEqual(30 in hub.bridge_keys._lights(NORTH), not store)
        return hub

    async def not_saved(self, hub):
        """Neither now nor once the light is gone, and its row keeps the number."""
        for _ in range(2):
            await self.take(hub)
            self.assertNotIn(30, [l.number for l in hub.networks.all()[0].lamps])
            self.assertIn(1, [l.number for l in hub.networks.all()[0].lamps])
            await test_addon.until(lambda: "light.pond" not in hub.world.lamps)
            self.assertEqual([(r["name"], r["number"]) for r in hub.view()["removedLights"]], [("Pond", 30)])

    async def test_a_removed_lamp_that_a_group_still_has(self):
        hub = self.pond(.02)
        await self.remove(hub, "light.pond")
        await test_addon.until(lambda: "light.pond" not in hub.world.lamps)
        await self.not_saved(hub)
        self.assertEqual(await hub.removal.add(f"slot:{NORTH}/30"), ["North bridge"])
        await test_addon.until(lambda: "light.pond" in hub.world.lamps)
        hub.view()
        self.assertIn(NORTH, self.offered(hub))
        await self.take(hub)
        self.assertIn((30, "Pond"), [(l.number, l.name) for l in hub.networks.all()[0].lamps])

    async def test_while_the_bridge_restarts_without_the_lamp(self):
        hub = self.pond(.3)
        await self.remove(hub, "light.pond")
        self.assertIn("light.pond", hub.world.lamps)
        await self.not_saved(hub)

    async def test_the_add_on_restarts_as_well(self):
        before = self.pond(9)
        await self.remove(before, "light.pond")
        hub = self.pond(9, before.store)
        self.assertIn("light.pond", hub.world.lamps)
        await self.take(hub)
        self.assertNotIn(30, [l.number for l in hub.networks.all()[0].lamps])

    async def test_removed_while_the_bridge_is_asked(self):
        hub = self.pond(.3)
        answer = hub._ask_keys

        async def slow(call):
            said = await answer(call)
            hub._ask_keys = answer
            await self.remove(hub, "light.pond")
            return said
        hub._ask_keys = slow
        await self.not_saved(hub)

    async def test_a_network_with_a_bridge_that_is_not_added(self):
        hub = home()
        garden = hub.networks.add("Garden", None, [Lamp(1, "Oak", bridge=NORTH), Lamp(4, "Gate", bridge=SOUTH)])
        hub.start_over.remove(SOUTH)
        self.assertEqual((await self.take(hub))["ask"]["networks"], [{"id": garden, "name": "Garden", "typed": False}])

    async def test_the_placeholder_at_the_linked_bridge(self):
        """It has the same key, but nobody knows which one its lamp is on."""
        hub = home({NORTH: says((1, KEY, (1,))), SOUTH: says((2, KEY, ()), placeholder=True)}, (OAK, GATE), linked=True)
        garden = hub.networks.add("Garden", None, [Lamp(4, "Gate", bridge=SOUTH)])
        self.assertEqual((await self.take(hub))["ask"]["networks"], [{"id": garden, "name": "Garden", "typed": False}])

    async def test_it_disappears_while_it_answers(self):
        hub = home()
        answer = hub._ask_keys

        async def slow(call):
            said = await answer(call)
            hub.start_over.remove(NORTH)
            return said
        hub._ask_keys = slow
        await self.refused(hub, "This bridge isn't connected.", asked=1)

    async def test_one_write(self):
        answer = {NORTH: says((1, KEY, (1,)), (2, OTHER, (3,)))}
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "networks.json"
            hub, write, writes = home(answer, networks=Networks(path)), store_file._write, []

            def full(*args):
                writes.append(args)
                if len(writes) > 1:
                    raise OSError
                write(*args)
            with mock.patch.object(store_file, "_write", full):
                self.assertEqual([n["what"] for n in (await self.take(hub))["networks"]], ["new", "new"])
            self.assertEqual((len(writes), len(Networks(path).all())), (1, 2))
            hub = home(answer, networks=Networks(pathlib.Path(folder) / "other.json"))
            with mock.patch.object(store_file, "_write", side_effect=OSError):
                await self.refused(hub, "Nothing changed", asked=1)
            self.assertEqual(hub.store["keyed"], {})
            self.assertIn(NORTH, self.offered(hub))

    async def test_another_bridge_goes_on_pairing(self):
        hub = home()
        patio = hub.networks.add("Patio", bytes.fromhex(OTHER))
        pending = Pending(patio, SOUTH, 10 ** 13, Lamp(5, "Hedge", device_id="2aad00000005"))
        hub.networks.begin(pending)
        self.assertEqual((await self.take(hub))["networks"][0]["what"], "new")
        self.assertEqual(hub.networks.pending, pending)

    async def test_the_linked_bridge_goes_while_this_one_answers(self):
        def gone(hub):
            hub.start_over.remove(SOUTH)

        def updated(hub):
            hub.install.job = mock.Mock(state="sending", bridge=SOUTH)
        for change in (gone, updated):
            hub = home({b: says((1, KEY, ())) for b in (NORTH, SOUTH)}, lights=(OAK, PORCH, GATE), linked=True)
            answer = hub._ask_keys

            async def slow(call):
                said = await answer(call)
                if "south" in call.service:
                    change(hub)
                return said
            hub._ask_keys = slow
            self.assertEqual((await self.take(hub))["networks"], [{"name": "North bridge", "what": "new", "lamps": 2}])
            self.assertEqual(set(hub.store["keyed"]), {NORTH})

    async def test_a_linked_bridge_that_is_updated_is_not_asked(self):
        hub = home({b: says((1, KEY, ())) for b in (NORTH, SOUTH)}, linked=True)
        hub.install.job = mock.Mock(state="sending", bridge=SOUTH)
        await self.take(hub)
        self.assertEqual([c.service for c in hub.sent], [f"ble_bridge_north_{ACTION}"])

    async def test_a_keyless_network_of_the_linked_bridge(self):
        lights = (OAK, PORCH, GATE)
        hub = home({NORTH: says((1, KEY, ())), SOUTH: says((1, OTHER, ()))}, lights, linked=True)      # it has another key, so this is not ours
        hub.networks.add("Garden", None, [Lamp(4, "Gate", bridge=SOUTH)])
        self.assertEqual((await self.take(hub))["networks"], [{"name": "North bridge", "what": "new", "lamps": 2}])
        self.assertEqual(self.saved(hub)[0], ("Garden", None, [(4, "Gate")]))
        hub = home({NORTH: says((1, KEY, ()))}, lights, linked=True)                        # it did not say
        garden = hub.networks.add("Garden", None, [Lamp(4, "Gate", bridge=SOUTH)])
        self.assertEqual((await self.take(hub))["ask"]["networks"], [{"id": garden, "name": "Garden", "typed": False}])
        hub = home({b: says((1, KEY, (1,)), (2, OTHER, (4,) if b == SOUTH else ())) for b in (NORTH, SOUTH)}, lights, linked=True)
        hub.networks.add("Garden", None, [Lamp(4, "Gate", bridge=SOUTH)])                   # the one that has this lamp says that it is on key 2
        self.assertEqual([n["what"] for n in (await self.take(hub))["networks"]], ["new", "filled"])

    async def test_one_network_for_two_keys(self):
        hub = home({NORTH: says((1, KEY, (1,)), (2, OTHER, (3,)))})
        garden = hub.networks.add("Garden", None, [Lamp(9, "Plum")])
        self.assertEqual([(n["name"], n["what"]) for n in (await self.take(hub, k1=garden, k2=garden))["networks"]], [("Garden", "filled"), ("North bridge, key 2", "new")])
        self.assertEqual([k for _, k, _ in self.saved(hub)], [KEY, OTHER])

    async def test_a_number_that_another_network_reserves(self):
        for how in ("removed", "unsure"):
            hub = home()
            patio = hub.networks.add("Patio", bytes.fromhex(OTHER), [Lamp(3, "Old porch", bridge=NORTH)] if how == "removed" else [], unsure={3: Unsure("2aad00000003", NORTH)} if how == "unsure" else None)
            if how == "removed":
                hub.networks.remove(patio, [3])
            self.assertEqual(await self.take(hub), {"networks": [{"name": "North bridge", "what": "new", "lamps": 1}], "unclear": 0, "reserved": 1})
            self.assertNotIn(NORTH, self.offered(hub))
        hub = home()
        hub.networks.add("Patio", bytes.fromhex(OTHER), unsure={3: Unsure("2aad00000003", SOUTH)})      # of another bridge
        self.assertEqual((await self.take(hub))["networks"][0]["lamps"], 2)

    async def test_a_lamp_that_is_saved_with_the_other_key(self):
        for keyless in (False, True):
            hub = home({NORTH: says((1, KEY, (1,)), (2, OTHER, (3,)))})
            garden = hub.networks.add("Garden", None if keyless else bytes.fromhex(KEY), [Lamp(1, "Oak"), Lamp(3, "Porch")])
            answer = await self.take(hub, k1=garden)
            self.assertEqual((answer["networks"][1]["lamps"], answer["unclear"], answer["reserved"]), (0, 1, 0))
            self.assertEqual(self.saved(hub)[1], ("North bridge, key 2", OTHER, []))

    async def test_two_networks_never_have_one_name(self):
        hub = home()
        for name in ("north bridge", "North bridge 2"):
            hub.networks.add(name)
        hub.networks.add("North bridge, key 2")
        self.assertEqual((await self.take(hub, k1=None))["networks"][0]["name"], "North bridge 3")
        hub = home({NORTH: says((1, KEY, (1,)), (2, OTHER, (3,)))})
        hub.networks.add("North bridge, key 2")
        self.assertEqual([n["name"] for n in (await self.take(hub, k1=None, k2=None))["networks"]], ["North bridge, key 1", "North bridge 2, key 2"])

    async def test_what_is_known_of_a_lamp(self):
        """Its type, its name from a light of its own, also at the linked bridge, and lamps that only a group has."""
        def group(raw):
            raw["entities"].append({"entity_id": "light.all", "original_name": "All", "name": None, "device_id": NORTH, "area_id": None, "platform": "esphome", "disabled_by": None,
                                    "unique_id": "made-up-light-all"})
            raw["states"].append({**next(s for s in raw["states"] if s["entity_id"] == "light.l1_north"), "entity_id": "light.all"})
            raw["events"].append(entity(NORTH, "all", "1,4,7"))
        hub = home({b: says((1, KEY, ())) for b in (NORTH, SOUTH)}, lights=(OAK, GATE), change=group, linked=True)
        hub.store["info"][f"{NORTH}/1"] = {"type": 43169, "version": None, "caps": None, "group": None, "at": 5}
        await self.take(hub)
        self.assertEqual([(l.number, l.name, l.bridge, l.type, l.light_type) for l in hub.networks.all()[0].lamps],
                         [(1, "Oak", NORTH, 43169, "rgbw"), (4, "Gate", SOUTH, None, None), (7, "Lamp 7", NORTH, None, None)])

    async def test_when_it_is_offered(self):
        self.assertEqual(self.offered(home(able=(SOUTH,))), [SOUTH])
        hub = home()
        hub.networks.add("Garden", bytes.fromhex(KEY), [Lamp(1, "Oak", bridge=NORTH), Lamp(3, "Porch")])      # it paired a lamp of this one, so it has the key
        self.assertEqual(self.offered(hub), [SOUTH])
        hub = home()
        await self.take(hub)
        hub.networks.delete(hub.networks.all()[0].id)                                      # the key is gone with it
        self.assertEqual(sorted(self.offered(hub)), [NORTH, SOUTH])
        hub.networks.locked = "no"
        self.assertEqual(self.offered(hub), [])


class Secret(unittest.IsolatedAsyncioTestCase):
    async def test_the_key_is_only_in_the_saved_networks(self):
        for answer in (says((1, KEY, (1, 3))), says((1, KEY, (1,)), (2, KEY, (3,)))):       # the second one is refused
            with self.subTest(answer), tempfile.TemporaryDirectory() as folder, self.assertLogs(level="DEBUG") as logs:
                lampui = logging.getLogger("lampui")
                with mock.patch.object(lampui, "propagate", True), mock.patch.object(lampui, "level", logging.DEBUG):
                    store = Store(pathlib.Path(folder) / "settings.json")
                    hub = home({NORTH: answer}, networks=Networks(pathlib.Path(folder) / "networks.json"))
                    store.data, hub.store = hub.store.data, store
                    hub.history = History(folder)
                    hub.history.strict = True
                    hub.history.loaded(hub.world)
                    test = test_addon.Web()
                    client = await test_addon.Web.client(self, hub)
                    reply = await test_addon.Web.post(test, client, "networks/bridge-key", {"bridge": NORTH, "chosen": {}})
                    told = await reply.text()
                    self.assertEqual(reply.status, 200 if len(answer["keys"]) == 1 else 400, told)
                    told += await (await client.get("/api/state")).text() + json.dumps(hub.view()) + json.dumps(hub.steps)
                    now = int(hub.history.now())
                    told += "".join(support.collect(hub, now - 3600, now + 1, names)()[0] for names in (False, True))
                    store.dirty = True
                    store.save()
                    hub.history.end()
                told += "\n".join(logs.output) + "".join(body for _, body in hub.history.events)
                self.assertIn(ACTION, told)                                                # that it was asked is no secret
                files = {p.name: p.read_text(encoding="utf-8") for p in pathlib.Path(folder).iterdir()}
                self.assertLessEqual({"settings.json", "history.jsonl"}, set(files))
                self.assertEqual(KEY in files.pop("networks.json", ""), len(answer["keys"]) == 1)
                for form in FORMS:
                    self.assertNotIn(form, (told + "".join(files.values())).lower())

    async def test_requests_that_make_no_sense(self):
        hub = home()
        client = await test_addon.Web.client(self, hub)
        good = {"bridge": NORTH, "chosen": {}}
        for wrong in ({"bridge": 5}, {"chosen": None}, {"chosen": []}, {"chosen": {"0": None}}, {"chosen": {"x": None}}, {"chosen": {"1": 5}}, {"key": KEY}):
            answer = await test_addon.Web.post(test_addon.Web(), client, "networks/bridge-key", {**good, **wrong})
            self.assertEqual(answer.status, 400, wrong)
        self.assertEqual(hub.sent, [])


class Live(unittest.IsolatedAsyncioTestCase):
    """Over Home Assistant's WebSocket."""
    async def asyncSetUp(self):
        self.fake = fake = test_addon.FakeHomeAssistant()
        fake.raw["esphome_services"][f"ble_bridge_north_{ACTION}"] = {}
        self.answer = {"context": {"id": "made-up"}, "response": says((1, KEY, (1,)))}
        app = web.Application()
        app.router.add_get("/ws", fake.handler)
        self.server = TestServer(app)
        await self.server.start_server()
        self.addAsyncCleanup(self.server.close)
        fake.results = {"call_service": lambda command: self.answer if command.get("return_response") else {"context": {"id": "made-up"}}}
        self.hub = hubs.LiveHub(Store(), str(self.server.make_url("/ws")), fake.TOKEN, "garden", Networks())
        await self.hub.start()
        self.addAsyncCleanup(self.hub.stop)
        await test_addon.until(lambda: self.hub.world)

    def calls(self):
        return [{k: v for k, v in c.items() if k != "id"} for c in self.fake.commands if c["type"] == "call_service"]

    async def test_it_brings_the_answer(self):
        self.assertEqual([c for c in self.calls() if ACTION in c["service"] or "return_response" in c], [])     # not at the start
        self.assertEqual((await self.hub.bridge_keys.take(NORTH, {}))["networks"][0]["what"], "new")
        self.assertEqual([c for c in self.calls() if "return_response" in c],
                         [{"type": "call_service", "domain": "esphome", "service": f"ble_bridge_north_{ACTION}", "service_data": {}, "return_response": True}])
        self.assertEqual(self.hub.networks.all()[0].key.hex(), KEY)

    async def test_no_answer(self):
        for answer in (None, {}, {"response": None}, {"response": {}}):
            self.answer = answer
            with self.assertRaises(Problem):
                await self.hub.bridge_keys.take(NORTH, {})
        self.assertEqual(self.hub.networks.all(), [])


if __name__ == "__main__":
    unittest.main()
