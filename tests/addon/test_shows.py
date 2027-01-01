#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Which show runs, pause and resume, and how long shows take: with bridges that tell it, with older ones, and with scripts."""
import copy
import json
import pathlib
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "addon"))
sys.path.insert(0, str(HERE))
from lampui import hub as hubs  # noqa: E402
from lampui.store import Store, clean  # noqa: E402
from newer import NORTH, SOUTH, newer  # noqa: E402

FIXTURE = json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))
NEWER = newer(FIXTURE)
DICE = f"light_show:{NORTH}:roll_the_dice"


def make(raw=NEWER, prefix="", services=()):
    raw = copy.deepcopy(raw)
    raw["esphome_services"].update({f"ble_bridge_{s}": {} for s in services})
    return hubs.FixtureHub(Store(), raw, prefix)


def row(hub, show_id, now=None):
    return next((s for s in hub.view(now)["shows"] if s["id"] == show_id), None)


def texts(hub):
    return [c.service.removeprefix("ble_bridge_") for c in hub.sent if c.domain == "esphome"]


class Shows(unittest.IsolatedAsyncioTestCase):
    def tell(self, hub, state, at, show="roll_the_dice", kind="light_show", bridge=NORTH, **more):
        hub.on_event(f"esphome.{kind}", {"device_id": bridge, "state": state, "show": show, "name": "Dice", "elapsed_s": "0", "length_s": "64",
                                         "until_stopped": "false", **more}, at)

    async def test_the_bridge_tells_its_shows(self):
        hub = make()
        view = hub.view()
        self.assertEqual(row(hub, DICE)["length"], {"s": 64, "by": "bridge", "untilStopped": False})
        self.assertEqual(row(hub, f"light_show:{NORTH}:chase")["length"], {"s": 600, "by": "bridge", "untilStopped": True})
        self.assertEqual(len([s for s in view["shows"] if s["id"].startswith("pick:")]), 9)
        self.assertTrue(all(s["length"] is None and not s["playing"] for s in view["shows"] if s["id"].startswith("pick:")))
        self.assertTrue(view["showsMissed"])                                  # the other shows are of a firmware that does not tell
        self.assertTrue(await hub.play(DICE))
        self.assertEqual((hub.sent[-1].service, hub.sent[-1].data), ("ble_bridge_north_light_show_start", {"show": "roll_the_dice", "seconds": 0, "light_ids": []}))
        self.assertTrue(row(hub, DICE)["playing"] and row(hub, DICE)["canPause"])
        await hub.stop_shows()
        self.assertFalse(row(hub, DICE)["playing"])
        self.assertFalse(await hub.play(f"light_show:{NORTH}:unheard_of"))
        await hub.stop()

    async def test_pause(self):
        hub = make()
        self.assertFalse(await hub.pause_show(DICE, True))                    # it does not run
        await hub.play(DICE)
        self.assertTrue(await hub.pause_show(DICE, False))                    # it plays already: no error, and nothing to send
        self.assertTrue(await hub.pause_show(DICE, True))
        self.assertTrue(row(hub, DICE)["pausedAt"])
        self.assertTrue(await hub.pause_show(DICE, True))
        self.assertTrue(await hub.pause_show(DICE, False))
        self.assertIsNone(row(hub, DICE)["pausedAt"])
        self.assertEqual(texts(hub), ["north_light_show_start", "north_light_show_pause", "north_light_show_resume"])
        await hub.stop()

    async def test_started_somewhere_else(self):
        hub, now = make(), hubs.now_ms()
        self.tell(hub, "playing", now, elapsed_s="10", length_s="20")
        show = row(hub, DICE, now)
        self.assertEqual((show["playing"], show["startedAt"], show["length"]["s"]), (True, now - 10_000, 20))     # on fewer lamps it is shorter
        self.tell(hub, "paused", now + 2000, elapsed_s="12")
        self.assertEqual((row(hub, DICE, now + 9000)["pausedAt"], row(hub, DICE, now + 9000)["startedAt"]), (now + 2000, now - 10_000))
        self.assertTrue(row(hub, DICE, now + 3_000_000)["playing"])           # a pause is no missed end
        self.assertFalse(row(hub, DICE, now + 3_620_000)["playing"])          # but it does not last longer than an hour
        self.tell(hub, "paused", now + 2000, elapsed_s="12")
        self.tell(hub, "playing", now + 60_000, elapsed_s="12")
        self.assertEqual(row(hub, DICE, now + 60_000)["startedAt"], now + 48_000)
        self.tell(hub, "restoring", now + 70_000)
        self.assertFalse(row(hub, DICE, now + 70_000)["playing"])
        # One whose end was missed is not shown for ever, and one of a bridge that is gone not at all.
        self.tell(hub, "playing", now)
        self.assertTrue(row(hub, DICE, now + 70_000)["playing"])
        self.assertFalse(row(hub, DICE, now + 90_000)["playing"])
        self.tell(hub, "playing", now)
        with mock.patch.object(type(hub.world), "online", lambda world, bridge: False):
            self.assertFalse(row(hub, DICE, now)["playing"])
        # One that is not in the list, and nonsense.
        self.tell(hub, "playing", now, show="secret_one")
        self.assertEqual(row(hub, f"light_show:{NORTH}:secret_one", now)["name"], "Dice")
        before = copy.deepcopy((hub.shows.runs, hub.shows.listed))
        for bad in ({"show": "../x"}, {"show": None}, {"show": 5}, {"state": "dancing"}, {"bridge": "nobody"}):
            self.tell(hub, **{"state": "playing", "at": now, **bad})
        self.assertEqual((hub.shows.runs, hub.shows.listed), before)
        self.tell(hub, "playing", now, elapsed_s="nan", length_s="-5")
        self.assertEqual((row(hub, DICE, now)["startedAt"], row(hub, DICE, now)["length"]["s"]), (now, 64))

    async def test_a_new_list_replaces_the_old_one(self):
        hub, now = make(), hubs.now_ms() + 60_000
        self.tell(hub, "listed", now, show="sunset")
        self.tell(hub, "off", now + 100, show="")
        self.assertEqual([s["key"] for s in hub.view()["shows"] if s["id"].startswith("light_show:")], ["sunset"])

    async def test_each_bridge_is_asked_once(self):
        hub = make()
        hub.shows.listed.clear()
        await hub.read_reports()
        self.assertEqual([t for t in texts(hub) if "show" in t], ["north_light_show_list"])
        self.assertIsNotNone(row(hub, DICE))
        await hub.read_reports()
        self.assertEqual(texts(hub).count("north_light_show_list"), 1)

    async def test_a_length_that_was_measured(self):
        """An older bridge tells only that the show is done."""
        hub, now = make(FIXTURE), hubs.now_ms()
        with mock.patch.object(hubs, "now_ms", lambda: now):
            await hub.play("pick:chases")
        show = row(hub, "pick:chases", now + 5000)
        self.assertEqual((show["playing"], show["startedAt"], show["length"], show["canPause"]), (True, now, None, False))
        hub.on_event("esphome.lamp_intro_done", {"device_id": SOUTH}, now + 9000)                    # another bridge
        self.assertTrue(row(hub, "pick:chases", now + 9000)["playing"])
        hub.on_event("esphome.lamp_intro_done", {"device_id": NORTH}, now + 70_200)
        self.assertEqual(row(hub, "pick:chases", now + 70_200)["length"], {"s": 70, "by": "last", "untilStopped": False})
        self.assertFalse(row(hub, "pick:chases", now + 70_200)["playing"])
        self.assertEqual(clean(json.loads(json.dumps(hub.store.data)))[0]["lengths"], {f"{NORTH}/chases": 70})
        # Neither a stopped show nor one that another has replaced counts.
        with mock.patch.object(hubs, "now_ms", lambda: now):
            await hub.play("pick:main")
            await hub.stop_shows()
            hub.on_event("esphome.lamp_intro_done", {"device_id": NORTH}, now + 20_000)
            await hub.play("pick:main")
        with mock.patch.object(hubs, "now_ms", lambda: now + 30_000):
            await hub.play("pick:chases")
        self.assertFalse(row(hub, "pick:main", now + 30_000)["playing"])
        self.assertEqual(hub.store["lengths"], {f"{NORTH}/chases": 70})
        # Nobody told the end: after the usual time it is not called running any more.
        self.assertFalse(row(hub, "pick:chases", now + 30_000 + 86_000)["playing"])
        await hub.stop()

    async def test_a_firmware_with_its_own_shows_can_tell_it_too(self):
        hub, now = make(FIXTURE, services=[f"{b}_lamp_show_{a}" for b in ("north", "south") for a in ("pause", "resume", "list")]), hubs.now_ms()
        self.assertFalse(hub.view()["showsMissed"])
        self.tell(hub, "listed", now, show="2", kind="lamp_show", length_s="70")
        self.assertEqual(row(hub, "pick:chases")["length"]["s"], 70)
        self.tell(hub, "playing", now, show="2", kind="lamp_show", length_s="70", elapsed_s="5")
        self.assertTrue(row(hub, "pick:chases")["canPause"])
        self.assertTrue(await hub.pause_show("pick:chases", True))
        self.assertEqual(texts(hub), ["north_lamp_show_pause"])
        self.tell(hub, "off", now, show="", kind="lamp_show")
        self.assertFalse(row(hub, "pick:chases")["playing"])
        self.tell(hub, "playing", now, show="99", kind="lamp_show")           # a number without a name here
        self.assertFalse(any(s["playing"] for s in hub.view()["shows"]))

    async def test_several_bridges(self):
        hub, now = make(services=[f"south_light_show_{a}" for a in ("start", "stop", "pause", "resume", "list")]), hubs.now_ms()
        self.tell(hub, "listed", now, bridge=SOUTH)
        names = {s["id"]: s["name"] for s in hub.view()["shows"]}
        self.assertNotEqual(names[DICE], names[f"light_show:{SOUTH}:roll_the_dice"])
        for bridge in (NORTH, SOUTH):
            self.assertIn(hub.world.bridge_name(bridge), names[f"light_show:{bridge}:roll_the_dice"])

    async def test_a_length_that_is_not_one(self):
        """What a show that was paused, or that another has cut short, took is not how long it takes."""
        hub, now = make(FIXTURE, services=[f"north_lamp_show_{a}" for a in ("pause", "resume", "list")]), hubs.now_ms()
        self.tell(hub, "playing", now, show="2", kind="lamp_show", length_s="0")
        hub.on_event("esphome.lamp_intro_done", {"device_id": NORTH}, now + 70_000)          # the bridge tells lengths itself
        self.assertEqual(hub.store["lengths"], {})
        hub = make(prefix="garden")
        sparkle = "script.garden_show_sparkle"
        for cut, kept in ((-1000, 50), (1, None), (49_000, None), (50_900, None), (51_500, 50)):        # ms after its start; it took 50 s
            start = now - 100_000
            hub.store["lengths"].clear()
            hub.shows.cut_at = start + cut
            hub.world.states[sparkle].update(state="off", last_changed=datetime.fromtimestamp((start + 50_000) / 1000, timezone.utc).isoformat())
            hub.world.states[sparkle]["attributes"]["last_triggered"] = datetime.fromtimestamp(start / 1000, timezone.utc).isoformat()
            hub.shows.script_ended(sparkle)
            self.assertEqual(hub.store["lengths"].get(sparkle), kept, cut)
        hub.shows.cut_at = 0
        await hub.play(sparkle)
        self.assertGreater(hub.shows.cut_at, now - 1)                         # starting one cuts short what runs
        hub.shows.cut_at = 0
        await hub.stop_shows()
        self.assertGreater(hub.shows.cut_at, now - 1)
        await hub.stop()

    async def test_scripts(self):
        hub = make(prefix="garden")
        ids = [s["id"] for s in hub.view()["shows"]]
        self.assertTrue(all(i.startswith("script.") for i in ids), ids)
        sparkle = "script.garden_show_sparkle"

        def run(seconds):
            """The script ran this long and has just ended."""
            at = datetime.now(timezone.utc).timestamp()
            hub.world.states[sparkle]["attributes"]["last_triggered"] = datetime.fromtimestamp(at - seconds, timezone.utc).isoformat()
            hub.world.states[sparkle]["state"] = "on"
            hub._set(sparkle, "off")
        await hub.play("script.garden_show_breathing")                        # Home Assistant knew its length: still there while it runs
        show = row(hub, "script.garden_show_breathing")
        self.assertEqual((show["playing"], show["length"]["s"]), (True, 30))
        await hub.stop_shows()
        hub.shows.cut_at = 0
        run(50)
        self.assertEqual(row(hub, sparkle)["length"], {"s": 50, "by": "last", "untilStopped": False})
        hub.shows.cut_at = hubs.now_ms() - 5000                               # stopped from here, in the middle
        run(20)
        self.assertEqual(row(hub, sparkle)["length"]["s"], 50)
        hub.store["lengths"].clear()
        self.assertIsNone(row(hub, sparkle)["length"])
        # Something that runs on a bridge without a script can be paused and stopped here too.
        self.tell(hub, "playing", hubs.now_ms())
        show = row(hub, DICE)
        self.assertEqual((show["playing"], show["canPause"], show["usable"]), (True, True, False))
        await hub.play(sparkle)
        self.assertIsNone(row(hub, DICE))                                     # most likely what the script plays
        await hub.stop()

    def scripts(self):
        """Both bridges tell and can pause, and the script runs since a second ago. What the bridges tell comes from the test alone."""
        hub = make(prefix="garden", services=[f"south_light_show_{a}" for a in ("start", "stop", "pause", "resume", "list")])
        hub._show = lambda call: None
        began = hubs.now_ms() - 1000
        state = hub.world.states["script.garden_show_sparkle"]
        state["state"], state["attributes"]["last_triggered"] = "on", datetime.fromtimestamp(began / 1000, timezone.utc).isoformat()
        return hub, began

    async def test_a_script_whose_show_the_bridge_tells(self):
        sparkle = "script.garden_show_sparkle"
        hub, began = self.scripts()
        self.assertFalse(row(hub, sparkle)["canPause"] or await hub.pause_show(sparkle, True))      # no bridge says that it plays
        self.tell(hub, "playing", began + 500, length_s="70")
        show = row(hub, sparkle, began + 500)
        self.assertEqual((show["canPause"], show["startedAt"], show["pausedAt"], show["length"]["s"]), (True, began + 500, None, 70))
        self.assertTrue(await hub.pause_show(sparkle, True))
        self.assertEqual(texts(hub)[-1], "north_light_show_pause")
        self.tell(hub, "paused", began + 9500, elapsed_s="9", length_s="70")
        self.assertEqual(row(hub, sparkle, began + 20_000)["pausedAt"], began + 9500)
        self.assertEqual(hub.shows.cut_at, began + 9500)                      # how long the script runs now is not the length of the show
        self.assertTrue(await hub.pause_show(sparkle, False))
        self.assertEqual(texts(hub)[-1], "north_light_show_resume")
        self.tell(hub, "playing", began + 200_000, elapsed_s="9", length_s="70")                    # after a long pause it is still this one
        show = row(hub, sparkle, began + 200_000)
        self.assertEqual((show["canPause"], show["startedAt"]), (True, began + 191_000))
        self.tell(hub, "off", began + 262_000)                                # the script has not ended yet: its own time would count the pause
        show = row(hub, sparkle, began + 263_000)
        self.assertEqual((show["playing"], show["canPause"], show["startedAt"], show["length"]), (True, False, None, None))
        await hub.stop()

    async def test_a_show_that_is_not_the_scripts(self):
        sparkle = "script.garden_show_sparkle"
        for what, late, can in (("with it", 1000, True), ("a little late", 14_000, True), ("long after it", 16_000, False), ("before it", -5_000, False)):
            hub, began = self.scripts()
            self.tell(hub, "playing", began + max(late, 0), elapsed_s=str(max(-late, 0) / 1000))
            show = row(hub, sparkle, began + 20_000)
            self.assertEqual((show["canPause"], show["startedAt"]), (can, began + late if can else began), what)
        # Played again, it began anew; without the actions for it, or with one of them, there is no pause.
        hub, began = self.scripts()
        self.tell(hub, "playing", began - 60_000)
        self.tell(hub, "playing", began + 100)
        self.assertTrue(row(hub, sparkle)["canPause"])
        self.tell(hub, "playing", began + 40_000, show="chase", elapsed_s="2")                      # another show on this bridge
        self.assertFalse(row(hub, sparkle, began + 40_000)["canPause"])
        self.tell(hub, "playing", began + 100)
        hub.world.services -= {"ble_bridge_north_light_show_resume"}
        self.assertFalse(row(hub, sparkle)["canPause"])
        # Two bridges, a bridge that does not tell, or two scripts: nobody knows.
        hub, began = self.scripts()
        for bridge in (NORTH, SOUTH):
            self.tell(hub, "playing", began, bridge=bridge)
        self.assertFalse(row(hub, sparkle)["canPause"])
        self.tell(hub, "off", began, bridge=SOUTH)
        self.assertTrue(row(hub, sparkle)["canPause"])
        hub.shows.runs[NORTH, "light_show"]["told"] = False
        self.assertFalse(row(hub, sparkle)["canPause"])
        hub.shows.runs[NORTH, "light_show"]["told"] = True
        breathing = hub.world.states["script.garden_show_breathing"]
        breathing["state"], breathing["attributes"]["last_triggered"] = "on", hub.world.states[sparkle]["attributes"]["last_triggered"]
        self.assertFalse(any(s["canPause"] for s in hub.view()["shows"]))
        breathing["state"] = "off"
        self.assertFalse(row(hub, sparkle, began + 100_000)["canPause"])      # 64 s long: its end was missed
        # The length that the bridge told is not kept as what the script took.
        self.tell(hub, "playing", began, length_s="600")
        hub.store["lengths"].clear()
        hub.shows.replaced(row(hub, sparkle), began + 2000)
        self.assertEqual(hub.store["lengths"], {})
        await hub.stop()


if __name__ == "__main__":
    unittest.main()
