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
        self.assertFalse(await hub.pause_show(DICE, False))
        self.assertTrue(await hub.pause_show(DICE, True))
        self.assertTrue(row(hub, DICE)["pausedAt"])
        self.assertFalse(await hub.pause_show(DICE, True))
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


if __name__ == "__main__":
    unittest.main()
