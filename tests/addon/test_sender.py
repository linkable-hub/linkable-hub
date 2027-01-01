# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Which bridge sends a lamp's commands (lampui/sender.py): what the page gets, and what a choice does. Made-up homes, nothing is sent."""
import asyncio
import copy
import unittest
from unittest import mock

import test_addon as base                                                          # first: it finds the add-on
from aiohttp.test_utils import TestClient, TestServer
from lampui import hub as hubs, server
from lampui.store import Store, clean, good_entity
from newer import NORTH, SOUTH, entity, newer
from twin_home import WEST, twins

OAK, STEP, PORCH, GROUP = "light.oak_1", "light.step", "light.porch", "light.all_oaks"     # Step is at South, the others at North
NORTH_NAME, SOUTH_NAME = "North bridge", "BLE Bridge South"


def says(raw, light, route, why=""):
    for event in raw["events"]:
        if event["type"] == "esphome.fastcon_light_entity" and event["data"]["object_id"] == light.partition(".")[2]:
            event["data"].update(send_from=route, send_from_why=why)


def home(make=newer, change=None, action=True, tells=True):
    raw = make(copy.deepcopy(base.FIXTURE))
    if action:
        raw["esphome_services"].update({f"ble_bridge_{side}_fastcon_send_from": {} for side in ("north", "south")})
    if tells:
        for event in raw["events"]:
            if event["type"] == "esphome.fastcon_light_entity":
                data = event["data"]
                group, north = data["group"] == "true", data["device_id"] == NORTH
                data.update(send_from="this" if north and not group else "", send_from_why="group" if group and north else "" if north else "no_link")
    if change:
        change(raw)
    hub = hubs.FixtureHub(Store(), raw, "garden")
    hub.history.strict = True
    return hub


def entry(hub, lamp):
    return next(l for l in hub.view()["lamps"] if l["id"] == lamp)


def sender(hub, lamp):
    return entry(hub, lamp)["sender"]


def told(hub, lamp):
    """Which bridge the light's own bridge lets send."""
    return hub.world.reported(lamp, hub.store)["from"]


def sent(hub):
    return [(c.service.partition("bridge_")[2], c.data) for c in hub.sent if c.service.endswith("_send_from")]


class View(unittest.TestCase):
    def cannot(self, hub, lamp, why, now):
        got = sender(hub, lamp)
        self.assertEqual((got["can"], got["why"], got["now"]), (False, why, now))

    def test_two_linked_bridges(self):
        hub = home()
        names = {b["id"]: b["name"] for b in hub.view()["bridges"]}
        self.assertEqual((names[NORTH], names[SOUTH]), (NORTH_NAME, SOUTH_NAME))
        got = sender(hub, OAK)
        self.assertEqual({k: got[k] for k in ("now", "can", "why", "note")}, {"now": NORTH, "can": True, "why": None, "note": None})
        self.assertEqual([(c["id"], c["name"]) for c in got["choices"]], [(NORTH, NORTH_NAME), (SOUTH, SOUTH_NAME)])
        self.assertEqual(got["choices"][0]["signal"], -52)
        self.assertEqual(sender(home(change=lambda raw: says(raw, OAK, "other")), OAK)["now"], SOUTH)

    def test_the_link_is_down(self):
        def down(raw):
            next(s for s in raw["states"] if s["entity_id"] == "binary_sensor.north_link")["state"] = "off"
            says(raw, OAK, "other")
        got = sender(home(change=down), OAK)
        self.assertEqual((got["now"], got["can"], got["note"]), (SOUTH, True, "The link is down, so North bridge sends until it is back."))
        self.assertIsNone(sender(home(change=down), PORCH)["note"])                  # it sends itself anyway

    def test_why_not(self):
        self.cannot(home(action=False, tells=False), OAK, "North bridge needs newer firmware for this.", None)     # the YAML may say anything
        self.cannot(home(), STEP, "This light is at BLE Bridge South. Only a light at North bridge can use either bridge.", SOUTH)
        self.assertEqual(sender(home(), OAK)["by"], None)
        self.cannot(home(), GROUP, "Each lamp of a group has its own choice.", None)
        self.cannot(home(change=lambda raw: says(raw, OAK, "", "lamp_type")), OAK, "Lamps of this type can only be controlled from North bridge.", NORTH)
        self.cannot(home(change=lambda raw: says(raw, OAK, "", "no_link")), OAK, "North bridge is not set up to use a second bridge.", NORTH)
        self.cannot(home(tells=False), OAK, "North bridge doesn't offer this for this light.", None)
        self.cannot(home(change=lambda raw: says(raw, OAK, "auto")), OAK, "North bridge has told a choice that this add-on doesn't know. Update the add-on.", None)

        def offline(raw):
            own = {e["entity_id"] for e in raw["entities"] if e["device_id"] == NORTH}
            for state in raw["states"]:
                if state["entity_id"] in own:
                    state["state"] = "unavailable"
        self.cannot(home(change=offline), OAK, "North bridge is offline.", NORTH)

    def test_the_other_bridge_is_not_one_of_ours(self):
        """North lets a bridge send that the user has not added, or that nobody can name: the page must not say that North does."""
        def third(raw):
            says(raw, OAK, "other")
            link = next(e for e in raw["entities"] if e["device_id"] == NORTH and e["original_name"] == "Bridge link")
            raw["devices"].append({**next(d for d in raw["devices"] if d["id"] == SOUTH), "id": WEST, "name": "West", "name_by_user": None})
            raw["entities"].append({**link, "entity_id": "binary_sensor.west_link", "device_id": WEST, "unique_id": "west-link"})
            raw["states"].append({**next(s for s in raw["states"] if s["entity_id"] == link["entity_id"]), "entity_id": "binary_sensor.west_link"})

        def unadded(route, lights=True):
            def change(raw):
                says(raw, OAK, route)
                raw["settings"] = {**raw.get("settings", {}), "bridges": {SOUTH: "removed", NORTH: "added"}}
            return change
        hub = home(change=third)
        self.cannot(hub, OAK, "The add-on can't tell which bridge North bridge is linked to.", None)
        self.assertEqual(sender(hub, OAK)["by"], "the bridge linked to North bridge")
        self.assertEqual((sender(hub, PORCH)["now"], sender(hub, PORCH)["by"]), (NORTH, None))           # route "this": no doubt
        for route, now, by in (("other", None, SOUTH_NAME), ("this", NORTH, None)):
            hub = home(change=unadded(route))
            self.cannot(hub, OAK, f"Add {SOUTH_NAME} first.", now)
            self.assertEqual(sender(hub, OAK)["by"], by)
            self.assertIsNone(sender(hub, GROUP))

    def test_no_link(self):
        def unlinked(raw):
            raw["entities"] = [e for e in raw["entities"] if not (e["original_name"] or "").startswith("Bridge link")]
        self.cannot(home(change=unlinked), OAK, "North bridge is not linked to another bridge.", NORTH)

        def one_bridge(raw):
            unlinked(raw)
            raw["devices"] = [d for d in raw["devices"] if d["id"] == NORTH]
            raw["entities"] = [e for e in raw["entities"] if e["device_id"] == NORTH]
        self.assertIsNone(sender(home(change=one_bridge), OAK))

    def test_a_light_at_both_bridges(self):
        hub = home(twins)
        self.assertEqual(entry(hub, OAK)["used"], OAK)
        self.assertEqual((sender(hub, OAK)["now"], sender(hub, OAK)["can"]), (NORTH, True))
        hub.pin(OAK, "light.south_oak_1")
        self.assertEqual((sender(hub, OAK)["now"], sender(hub, OAK)["can"], sender(hub, OAK)["why"]), (SOUTH, True, None))
        self.assertTrue(sender(home(twins, action=False, tells=False), OAK)["can"])       # as before: by the light that is used

    def test_what_is_kept(self):
        old, new = {"group": False, "lights": [5]}, {"group": False, "lights": [5], "from": "other", "why": None}
        for good in (old, new, {**new, "from": None, "why": "lamp_type"}, {**new, "from": "this"}):
            self.assertTrue(good_entity(good))
        for bad in ({**new, "from": "auto"}, {**new, "from": 1}, {**new, "why": "x"}, {**new, "more": 1}, {"group": False}, {"lights": [5], "from": "this"}):
            self.assertFalse(good_entity(bad))
        self.assertEqual(clean({"entities": {"a": new, "b": {**new, "from": []}}})[0]["entities"], {"a": new})

    def test_odd_words_of_a_bridge(self):
        hub = home()
        for route, why in ((["other"], {}), (None, None), (5, 5), ("OTHER", "GROUP")):
            hub.on_event("esphome.fastcon_light_entity", {**entity(NORTH, "oak_1", "1")["data"], "send_from": route, "send_from_why": why}, hubs.now_ms())
            self.assertFalse(sender(hub, OAK)["can"])


class Choose(unittest.IsolatedAsyncioTestCase):
    async def serve(self, hub):
        with mock.patch("lampui.server.make_guard", lambda *_: _open):
            client = TestClient(TestServer(server.make_app(hub, preview_port=1)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        mock.patch.object(hub.store, "save", return_value=True).start()
        self.addCleanup(mock.patch.stopall)

        async def post(path, **data):
            answer = await client.post(f"/api/{path}", json=data)
            return answer.status, (await answer.json()).get("error")
        return post

    async def test_there_and_back(self):
        hub = home()
        post = await self.serve(hub)
        self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=SOUTH), (200, None))
        self.assertEqual(sender(hub, OAK)["now"], SOUTH)
        self.assertEqual(sender(hub, PORCH)["now"], NORTH)
        self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=NORTH), (200, None))
        self.assertEqual(sender(hub, OAK)["now"], NORTH)
        self.assertEqual(sent(hub), [("north_fastcon_send_from", {"light_id": 1, "from": "other"}), ("north_fastcon_send_from", {"light_id": 1, "from": "this"})])
        self.assertEqual(len(hub.sent), 2)                 # and nothing to the lamp
        self.assertFalse(hub.store["pins"])

    async def test_what_is_refused(self):
        hub = home()
        post = await self.serve(hub)
        for lamp, bridge, error in ((OAK, WEST, "This lamp can't be controlled from that bridge."), (OAK, None, "This lamp can't be controlled from that bridge."),
                                    (OAK, [NORTH], "This lamp can't be controlled from that bridge."), ("light.nobody", NORTH, "Unknown lamp."),
                                    (STEP, NORTH, "This light is at BLE Bridge South. Only a light at North bridge can use either bridge."),
                                    (GROUP, SOUTH, "Each lamp of a group has its own choice.")):
            self.assertEqual(await post("lamp/sender", lamp=lamp, bridge=bridge), (400, error))
        self.assertEqual((await post("lamp/sender", lamp=OAK))[0], 400)
        self.assertFalse(hub.sent)

    async def test_only_the_word_of_the_bridge_counts(self):
        for answers, status, error, now in (([], 503, "North bridge has not confirmed it. Look again in a moment.", NORTH),
                                            (["this"], 503, "North bridge did not take it. Its log says why.", NORTH), (["this", "other"], 200, None, SOUTH)):
            hub = home()
            post = await self.serve(hub)

            def bridge(call):
                for route in answers:
                    hub.on_event("esphome.fastcon_light_entity", {**entity(NORTH, "oak_1", "1")["data"], "send_from": route, "send_from_why": ""}, hubs.now_ms())
            with mock.patch.object(hub, "_send_from", bridge), mock.patch.object(hubs, "ANSWER_WAIT_S", 0.3):
                self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=SOUTH), (status, error))
            self.assertEqual(sender(hub, OAK)["now"], now)

    async def test_a_light_at_both_bridges(self):
        """The add-on uses the light at the chosen bridge, and the light at the main bridge goes the same way, also from Home Assistant."""
        hub = home(twins)
        post = await self.serve(hub)
        self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=SOUTH), (200, None))
        self.assertEqual((entry(hub, OAK)["used"], entry(hub, OAK)["pinned"], sender(hub, OAK)["now"]), ("light.south_oak_1", "light.south_oak_1", SOUTH))
        self.assertEqual(sent(hub), [("north_fastcon_send_from", {"light_id": 1, "from": "other"})])
        # Automatic leaves nothing of the choice, at North either. Both ways to choose do the same.
        self.assertEqual(await post("way", lamp=OAK, way=None), (200, None))
        self.assertEqual((entry(hub, OAK)["pinned"], told(hub, OAK), sent(hub)[1:]), (None, "this", [("north_fastcon_send_from", {"light_id": 1, "from": "default"})]))
        self.assertEqual(await post("way", lamp=OAK, way="light.south_oak_1"), (200, None))
        self.assertEqual((entry(hub, OAK)["used"], told(hub, OAK), sender(hub, OAK)["now"]), ("light.south_oak_1", "other", SOUTH))
        self.assertEqual(await post("way", lamp=OAK, way=OAK), (200, None))
        self.assertEqual((entry(hub, OAK)["used"], told(hub, OAK), sender(hub, OAK)["now"]), (OAK, "this", NORTH))

    async def test_the_primary_is_offline(self):
        """The add-on's part is done and kept, and the page says what is not."""
        text = "North bridge is offline and keeps its own choice. Choose again when it is back."

        def offline(raw):
            own = {e["entity_id"] for e in raw["entities"] if e["device_id"] == NORTH}
            for state in raw["states"]:
                if state["entity_id"] in own:
                    state["state"] = "unavailable"
        hub = home(twins, offline)
        post = await self.serve(hub)
        self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=SOUTH), (503, text))
        self.assertEqual((entry(hub, OAK)["pinned"], told(hub, OAK), hub.sent), ("light.south_oak_1", "this", []))
        self.assertEqual(hub.store.save.call_count, 1)
        self.assertEqual(await post("way", lamp=OAK, way="light.south_oak_1"), (503, text))
        self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=NORTH), (200, None))              # it already does that
        self.assertEqual(await post("way", lamp=OAK, way=None), (503, text))
        self.assertEqual(entry(hub, OAK)["pinned"], None)

    async def test_an_old_report_does_not_confirm_automatic(self):
        """A report that was on its way when the bridge was asked says nothing of the answer."""
        for answers, status in (([[], []], 503), ([["this"], []], 200), ([[], ["this"]], 200)):     # after the first call, or only after the second one
            hub = home(twins)
            post = await self.serve(hub)
            self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=SOUTH), (200, None))

            def tell(route):
                hub.on_event("esphome.fastcon_light_entity", {**entity(NORTH, "oak_1", "1")["data"], "send_from": route, "send_from_why": ""}, hubs.now_ms())

            async def call(_, answers=iter(answers)):
                tell("other")                                                        # during the call
                for route in next(answers):
                    asyncio.get_running_loop().call_later(0.05, tell, route)
            with mock.patch.object(hub, "call", call), mock.patch.object(hubs, "ANSWER_WAIT_S", 0.4):
                self.assertEqual((await post("way", lamp=OAK, way=None))[0], status)
            self.assertEqual((entry(hub, OAK)["pinned"], told(hub, OAK)), ("light.south_oak_1", "other") if status == 503 else (None, "this"))

    async def test_automatic_where_the_yaml_says_other(self):
        """The bridge answers "other" then: that is no failure, and the page says who sends."""
        hub = home(twins)
        post = await self.serve(hub)
        self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=NORTH), (200, None))

        def bridge(call):
            self.assertEqual(call.data, {"light_id": 1, "from": "default"})
            hub.on_event("esphome.fastcon_light_entity", {**entity(NORTH, "oak_1", "1")["data"], "send_from": "other", "send_from_why": ""}, hubs.now_ms())
        with mock.patch.object(hub, "_send_from", bridge), mock.patch.object(hubs, "ANSWER_WAIT_S", 0.3):
            self.assertEqual(await post("way", lamp=OAK, way=None), (200, None))
        self.assertEqual((entry(hub, OAK)["pinned"], entry(hub, OAK)["used"], sender(hub, OAK)["now"]), (None, OAK, SOUTH))
        # A bridge that doesn't answer: the choice stays, as the page says.
        self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=SOUTH), (200, None))
        with mock.patch.object(hub, "_send_from", lambda call: None), mock.patch.object(hubs, "ANSWER_WAIT_S", 0.2):
            self.assertEqual((await post("way", lamp=OAK, way=None))[0], 503)
        self.assertEqual((entry(hub, OAK)["pinned"], sender(hub, OAK)["now"]), ("light.south_oak_1", SOUTH))

    async def test_only_bridges_that_can_be_chosen_are_offered(self):
        """Oak 2 has a light at North and at West. South has none, but North can let it send, if its firmware can."""
        for new in (True, False):
            hub = home(twins, action=new, tells=new)
            hub.store["same"]["light.oak_2|light.west_oak"] = "same"
            names = [c["id"] for c in sender(hub, "light.oak_2")["choices"]]
            self.assertCountEqual(names, [NORTH, SOUTH, WEST] if new else [NORTH, WEST])
            post = await self.serve(hub)
            for bridge in names:
                self.assertEqual(await post("lamp/sender", lamp="light.oak_2", bridge=bridge), (200, None))
                self.assertEqual(sender(hub, "light.oak_2")["now"], bridge if new or bridge == WEST else None)

    async def test_older_firmware_at_both_bridges(self):
        hub = home(twins, action=False, tells=False)
        post = await self.serve(hub)
        self.assertEqual(await post("lamp/sender", lamp=OAK, bridge=SOUTH), (200, None))
        self.assertEqual((entry(hub, OAK)["pinned"], hub.sent), ("light.south_oak_1", []))

    async def test_nothing_is_pinned_if_the_bridge_does_not_take_it(self):
        hub = home(twins)
        post = await self.serve(hub)
        with mock.patch.object(hub, "_send_from", lambda call: None), mock.patch.object(hubs, "ANSWER_WAIT_S", 0.2):
            self.assertEqual((await post("lamp/sender", lamp=OAK, bridge=SOUTH))[0], 503)
        self.assertFalse(hub.store["pins"])


@server.web.middleware
async def _open(request, handler):
    try:
        return await handler(request)
    except Exception as err:
        return server.trouble(err, request.path)


if __name__ == "__main__":
    unittest.main()
