# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The network map's data: what each bridge has measured of a lamp, and what must not be said."""
import asyncio
import base64
import json
import pathlib
import stat
import sys
import tempfile
import unittest
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer, unused_port

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "addon"))
from lampui import hub as hubs, netmap, picture, server, support  # noqa: E402
from lampui.calls import NotReady, Refused  # noqa: E402
from lampui.history import History  # noqa: E402
from lampui.hub import FixtureHub, now_ms  # noqa: E402
from lampui.store import Store, clean  # noqa: E402
from map_home import GARAGE, GARDEN, HOUSE, home  # noqa: E402
from property_picture import with_place  # noqa: E402


class Judging(unittest.TestCase):
    def test_quality(self):
        for asked, answered, rate, result in ((4, 4, 100, None), (5, 4, None, "good"), (5, 0, None, "none"), (100, 100, 79, "fair"), (100, 0, 80, "good"), (20, 10, 50, "fair"),
                                              (20, 10, 49, "poor"), (20, 1, 0, "none"), (None, None, None, None), (0, 0, None, None), (9, None, None, None)):
            with self.subTest(asked=asked, answered=answered, rate=rate):
                self.assertEqual(netmap.quality(asked, answered, rate), result)

    def test_only_through_other_lamps_needs_proof(self):
        for direct, relayed, result in (([1, 9], [9, 9], "direct"), ([0, 5], [1, 9], "relayed"), ([0, 4], [9, 9], None), ([0, 5], [0, 9], None), (None, [9, 9], None),
                                        ([0, 0], [9, 9], None), ([0, 9], None, None)):
            with self.subTest(direct=direct, relayed=relayed):
                self.assertEqual(netmap.route(direct, relayed), result)


class Map(unittest.TestCase):
    def hub(self, **more):
        return FixtureHub(Store(), home(**more))

    def line(self, hub, name, bridge, now=None):
        view = hub.view(now)
        lead = next(l["id"] for l in view["lamps"] if l["name"] == name)
        return next((l for one in view["map"]["lamps"] if one["id"] == lead for l in one["lines"] if l["bridge"] == bridge), None)

    def test_a_line_for_each_bridge(self):
        hub = self.hub()
        found = hub.view()["map"]
        self.assertEqual((len(found["lamps"]), sum(len(l["lines"]) for l in found["lamps"])), (14, 18))
        self.assertEqual([[e["bridge"] for e in l["ends"]] for l in found["links"]], [[GARDEN, HOUSE]])
        self.assertEqual((found["links"][0]["up"], found["links"][0]["old"]), (True, False))
        pond = self.line(hub, "Pond", GARDEN)
        self.assertEqual({k: pond[k] for k in ("asked", "answered", "recent", "quality", "direct", "relayed", "route", "signal", "spread", "old")},
                         {"asked": 40, "answered": 36, "recent": 88, "quality": "good", "direct": [0, 8], "relayed": [36, 36], "route": "relayed", "signal": -73, "spread": [-80, -73, -69], "old": False})
        self.assertEqual(pond["replyMs"], [88, 230, 760])
        self.assertIsNone(self.line(hub, "Stairs", HOUSE)["quality"])
        self.assertEqual(self.line(hub, "Greenhouse", GARDEN)["quality"], "none")
        self.assertIsNone(self.line(hub, "Carport", GARAGE)["heardAt"])
        json.dumps(found)

    def test_a_linked_bridge_without_a_light(self):
        """It gets a line as soon as it knows something."""
        hub = self.hub()
        self.assertIsNone(self.line(hub, "Bedroom", GARDEN))
        hub.on_event("esphome.fastcon_link_stats", {"device_id": GARDEN, "light_id": "5", "queries": "0", "answered": "0", "rate": "-1", "rssi": "-", "last_heard_ms": "-1"}, now_ms())
        self.assertIsNone(self.line(hub, "Bedroom", GARDEN))
        hub.on_event("esphome.fastcon_link_stats", {"device_id": GARDEN, "light_id": "5", "queries": "2", "answered": "0", "rate": "0", "rssi": "-", "last_heard_ms": "-1"}, now_ms())
        line = self.line(hub, "Bedroom", GARDEN)
        self.assertEqual((line["light"], line["quality"], line["direct"]), (False, None, None))

    def stats(self, hub, bridge, number, **more):
        hub.on_event("esphome.fastcon_link_stats", {"device_id": bridge, "light_id": str(number), "queries": "0", "answered": "0", "rate": "-1", "rssi": "-", "last_heard_ms": "-1", **more}, now_ms())

    def report(self, hub, bridge, number, **more):
        hub.on_event("esphome.fastcon_lamp_report", {"device_id": bridge, "light_id": str(number), "verdict": "unknown", **more}, now_ms())

    def test_a_linked_bridge_that_only_heard_it(self):
        """That is enough for a line, also after its restart."""
        hub = self.hub()
        self.stats(hub, GARDEN, 5, last_heard_ms="5000")
        self.assertIsNotNone(self.line(hub, "Bedroom", GARDEN)["heardAt"])
        self.stats(hub, GARDEN, 5)
        line = self.line(hub, "Bedroom", GARDEN)
        self.assertEqual((line["asked"], line["heardAt"], line["signal"]), (0, None, None))
        self.assertAlmostEqual(now_ms() - line["earlier"], 5000, delta=2000)

    def test_a_bridge_that_was_restarted(self):
        """Its counts start again, but it did hear the lamp before."""
        hub = self.hub()
        before = self.line(hub, "Workbench", GARAGE)
        self.assertEqual((before["asked"], before["earlier"]), (22, None))
        for _ in range(2):                                       # it tells that every few minutes
            self.stats(hub, GARAGE, 12)
            line = self.line(hub, "Workbench", GARAGE)
            self.assertEqual((line["asked"], line["quality"], line["heardAt"], line["earlier"]), (0, None, None, before["heardAt"]))
            self.assertIs(line["restarted"], True)
        saved, bad = clean(json.loads(json.dumps(hub.store.data)))
        self.assertEqual((saved["earlier"], bad), ({f"{GARAGE}/12": before["heardAt"]}, 0))
        self.assertEqual(clean({"earlier": {"a/1": "yesterday"}})[0]["earlier"], {})
        self.stats(hub, GARAGE, 12, queries="1", answered="1", last_heard_ms="0")
        line = self.line(hub, "Workbench", GARAGE)
        self.assertEqual((line["earlier"], line["restarted"]), (None, False))
        self.assertIsNone(self.line(hub, "Carport", GARAGE)["earlier"])                      # really never

    def test_the_newest_time_is_kept(self):
        hub, key = self.hub(), f"{GARAGE}/12"
        self.stats(hub, GARAGE, 12)
        first = hub.store["earlier"][key]
        self.stats(hub, GARAGE, 12, last_heard_ms="1000")
        self.stats(hub, GARAGE, 12)
        newest = hub.store["earlier"][key]
        self.assertGreater(newest, first)
        self.stats(hub, GARAGE, 12, last_heard_ms="9000000")     # an older one does not replace it
        self.stats(hub, GARAGE, 12)
        self.assertEqual(hub.store["earlier"][key], newest)

    def test_a_restart_that_only_reports_tell_of(self):
        """The garden heard it, and the house said so. After that the house knows nothing any more."""
        hub = self.hub()
        self.report(hub, HOUSE, 5, verdict="confirmed", heard_by="other", age_s="60", signal="-70")
        heard = self.line(hub, "Bedroom", GARDEN)["heardAt"]
        self.report(hub, HOUSE, 5)
        line = self.line(hub, "Bedroom", GARDEN)
        self.assertEqual((line["heardAt"], line["earlier"]), (None, heard))
        self.assertNotIn(f"{HOUSE}/5", hub.store["earlier"])
        self.assertIs(line["restarted"], False)                  # no counts went back, so nobody says that
        for asked in ("3", "3", "4"):                            # nor when it goes on counting without an answer
            self.stats(hub, GARDEN, 5, queries=asked)
            line = self.line(hub, "Bedroom", GARDEN)
            self.assertEqual((line["earlier"], line["restarted"]), (heard, False))

    def test_reports_that_count_for_two_bridges_give_no_verdict(self):
        """The primary's reports also count the other bridge's questions. Those of a bridge alone are its own."""
        for bridge, number, name, quality in ((HOUSE, 5, "Bedroom", None), (GARAGE, 14, "Carport", "poor")):
            with self.subTest(name):
                hub = self.hub()
                hub.store["stats"].pop(f"{bridge}/{number}")
                hub.on_event("esphome.fastcon_lamp_report", {"device_id": bridge, "light_id": str(number), "verdict": "confirmed", "heard_by": "this", "questions": "20", "answers": "2",
                                                             "signal": "-60", "signal_best": "-55", "age_s": "5"}, now_ms())
                line = self.line(hub, name, bridge)
                self.assertEqual((line["quality"], line["signal"], line["spread"]), (quality, -60, None))

    def test_old_numbers(self):
        hub = self.hub(offline=[GARDEN])
        self.assertTrue(self.line(hub, "Pond", GARDEN)["old"])
        self.assertFalse(self.line(hub, "Terrace", HOUSE)["old"])
        later = now_ms() + 2 * 3_600_000
        self.assertTrue(self.line(hub, "Terrace", HOUSE, later)["old"])
        # A new report does not make old counts new. Without counts, the report is what there is.
        hub.on_event("esphome.fastcon_lamp_report", {"device_id": HOUSE, "light_id": "9", "verdict": "confirmed", "age_s": "1", "signal": "-70"}, later)
        self.assertTrue(self.line(hub, "Terrace", HOUSE, later)["old"])
        del hub.store["stats"][f"{HOUSE}/9"]
        self.assertFalse(self.line(hub, "Terrace", HOUSE, later)["old"])
        link = hub.view()["map"]["links"][0]
        self.assertEqual((link["old"], link["up"]), (True, True))
        self.assertEqual([e["bridge"] for e in link["ends"] if e["old"]], [GARDEN])

    def test_one_end_that_hears_nothing(self):
        hub = self.hub()
        hub._set(hub.world.sensors[HOUSE]["Bridge link"], "off")
        self.assertIs(hub.view()["map"]["links"][0]["up"], False)

    def test_an_end_that_is_offline(self):
        """What it said last does not count: not "down", and alone it is not enough for "up"."""
        hub = self.hub(offline=[GARDEN])
        hub._set(hub.world.sensors[HOUSE]["Bridge link"], "unavailable")
        self.assertIsNone(hub.view()["map"]["links"][0]["up"])

    def test_groups_are_not_on_the_map(self):
        hub = self.hub()
        lead = next(l["id"] for l in hub.view()["lamps"] if l["name"] == "Workbench")
        hub.store["kinds"][lead] = "group"
        self.assertNotIn(lead, [l["id"] for l in hub.view()["map"]["lamps"]])
        self.assertEqual(len(hub.view()["map"]["lamps"]), 13)

    def test_the_answer_of_a_bluetooth_lamp(self):
        """The add-on's own Bluetooth has no counts, so the time of the answer is all there is."""
        hub = self.hub()
        way = hub.view()["map"]["lamps"][0]["id"]
        bridge = hub.world.lamps[way]["device_id"]
        hub.store["replies"][way] = {"on": True, "brightness": 9, "color": None, "at": now_ms() + 5}
        said, before = hub.store["replies"][way]["at"], hub.view()["map"]["lamps"][0]["lines"]
        self.assertNotIn(said, [l["heardAt"] for l in before])
        hub.world.bluetooth[way] = "linkable_hub_bluetooth_garden_1"
        lines = netmap.lamp(hub.world, way, hub.store, now_ms())["lines"]
        self.assertEqual(next(l["heardAt"] for l in lines if l["bridge"] == bridge), said)

    def test_the_counts_are_kept_and_checked(self):
        hub = self.hub()
        saved, bad = clean(json.loads(json.dumps(hub.store.data)))
        self.assertEqual((saved["stats"], bad), (hub.store.data["stats"], 0))
        good = hub.store["stats"][f"{GARDEN}/8"]
        for wrong in ([1], [1, "2"], [-1, 2], "0/8", {}):
            self.assertEqual(clean({"stats": {"a/1": {**good, "direct": wrong}}})[0]["stats"], {})
        for text in ("9/8", "x", "-1/4", "", "1/2/3", None):
            hub.on_event("esphome.fastcon_link_stats", {"device_id": GARDEN, "light_id": "8", "queries": "9", "answered": "8", "direct": text}, now_ms())
            self.assertIsNone(hub.store["stats"][f"{GARDEN}/8"]["direct"])

    def test_board_and_firmware_are_kept_with_the_counts(self):
        hub = self.hub()
        kept = hub.store["stats"][f"{GARDEN}/8"]
        self.assertEqual((kept["board"], kept["firmware"], kept["queries"]), ("esp32-s3-devkitc-1", "2026.12.2 (2026-12-01 10:00:00 +0000)", 40))
        self.assertEqual(clean({"stats": {"a/1": {**kept, "board": 5}}})[0]["stats"], {})
        # Another board later: the old counts keep theirs until the bridge tells new ones. A device entry may say neither.
        hub.world.bridges[GARDEN].update(model=None, sw_version=None)
        self.assertEqual(hub.store["stats"][f"{GARDEN}/8"]["board"], "esp32-s3-devkitc-1")
        hub.on_event("esphome.fastcon_link_stats", {"device_id": GARDEN, "light_id": "8", "queries": "1", "answered": "1", "lat_ms": "90/140/600"}, now_ms())
        kept = hub.store["stats"][f"{GARDEN}/8"]
        self.assertEqual((kept["board"], kept["firmware"], kept["queries"]), (None, None, 1))
        self.assertEqual(kept["replyMs"], [90, 140, 600])
        self.assertEqual(clean({"stats": {"a/1": kept}})[1], 0)
        self.assertEqual(clean({"stats": {"a/1": {**kept, "replyMs": [1, 2]}}})[1], 1)

    def test_changes_of_the_bridge(self):
        """Only what the add-on did by itself in the last day counts, and it takes a few."""
        clock = [1_000_000]
        history = History(clock=lambda: clock[0], steady=lambda: clock[0])
        history.way("light.a", "x", "y", "signal")
        clock[0] += 25 * 3600
        for why in ("first", "pinned", "signal", "silent"):
            history.way("light.a", "x", "y", why)
        known = dict(history.ids)
        self.assertEqual((history.way_changes()("light.a"), history.way_changes()("light.b")), (2, 0))
        self.assertEqual(history.ids, known)                     # looking gives nothing a number
        hub = self.hub()
        lead = next(l["id"] for l in hub.view()["lamps"] if l["name"] == "Terrace")
        for count in range(1, 5):
            hub.history.way(lead, "x", "y", "signal")
            shown = next(l["changes"] for l in hub.view()["map"]["lamps"] if l["id"] == lead)
            self.assertEqual(shown, count if count >= netmap.CHANGES else None)

    def test_a_lamp_that_cannot_be_read_costs_only_itself(self):
        hub = self.hub()
        hub.store["stats"][f"{GARDEN}/8"] = {"heardAt": None, "at": "?"}
        with self.assertLogs("lampui.world", "WARNING"):
            lamps = hub.view()["map"]["lamps"]
        self.assertEqual([len(l["lines"]) for l in lamps].count(0), 1)


class OneBridgeFails(unittest.IsolatedAsyncioTestCase):
    """The question and the counts still reach the others."""
    async def asyncSetUp(self):
        later = hubs.STATS_AFTER_ASK_S
        hubs.STATS_AFTER_ASK_S = ()
        self.addCleanup(setattr, hubs, "STATS_AFTER_ASK_S", later)

    def hub(self, offline=(), fails=(), error=NotReady):
        hub = FixtureHub(Store(), home(offline=offline))
        self.tried, send = [], hub._send

        async def one(call):
            self.tried.append(call.service)
            if any(call.service.startswith(f"{p}_fastcon") for p in fails):
                raise error
            await send(call)
        hub._send = one
        return hub

    @staticmethod
    def lamp(hub, name):
        return next(l["id"] for l in hub.view()["lamps"] if l["name"] == name)

    async def test_an_offline_bridge_is_left_out(self):
        for offline, other in ((GARDEN, "house_bridge"), (HOUSE, "garden_shed_bridge")):
            with self.subTest(offline=offline):
                hub = self.hub([offline])
                terrace = self.lamp(hub, "Terrace")
                self.assertTrue(await hub.ask([terrace]))
                self.assertEqual(self.tried, [f"{other}_fastcon_query_state"])
                self.tried.clear()
                await hub.read_stats([l["id"] for l in hub.view()["lamps"]])
                self.assertEqual(set(self.tried), {f"{other}_fastcon_link_stats", "garage_fastcon_link_stats"})

    async def test_a_bridge_that_nobody_knows_to_be_online_is_asked(self):
        hub = self.hub()
        terrace = self.lamp(hub, "Terrace")
        online = hub.world.online
        hub.world.online = lambda b: None if b == HOUSE else online(b)
        self.assertTrue(await hub.ask([terrace]))
        self.assertEqual(set(self.tried), {"house_bridge_fastcon_query_state", "garden_shed_bridge_fastcon_query_state"})

    async def test_the_own_bluetooth_took_it(self):
        """Then it is no failure that no bridge did."""
        hub = self.hub(fails=["house_bridge", "garden_shed_bridge"])
        terrace = self.lamp(hub, "Terrace")
        hub._ask_bluetooth = lambda lamps: [terrace]
        with self.assertLogs("lampui.hub", "WARNING"):
            self.assertEqual(await hub.ask([terrace]), [terrace])
        self.assertIn(terrace, hub.asking)

    async def test_each_bridge_fails_on_its_own(self):
        for fails, other, error in (("house_bridge", "garden_shed_bridge", NotReady), ("garden_shed_bridge", "house_bridge", asyncio.TimeoutError)):
            with self.subTest(fails=fails):
                hub = self.hub(fails=[fails], error=error)
                terrace, everything = self.lamp(hub, "Terrace"), [l["id"] for l in hub.view()["lamps"]]
                with self.assertLogs("lampui.hub", "WARNING"):
                    self.assertTrue(await hub.ask([terrace]))
                    self.assertEqual({c.service for c in hub.sent}, {f"{other}_fastcon_query_state"})
                    hub.sent.clear()
                    await hub.read_stats(everything)
                self.assertEqual({c.service for c in hub.sent}, {f"{other}_fastcon_link_stats", "garage_fastcon_link_stats"})

    async def test_no_bridge_took_it(self):
        for offline, fails, error, raised in (([GARDEN, HOUSE], [], NotReady, NotReady), ([GARDEN], ["house_bridge"], NotReady, NotReady),
                                              ([], ["house_bridge", "garden_shed_bridge"], asyncio.TimeoutError, asyncio.TimeoutError)):
            with self.subTest(offline=offline, fails=fails):
                hub = self.hub(offline, fails, error)
                terrace = self.lamp(hub, "Terrace")
                with self.assertRaises(raised):
                    await hub.ask([terrace])
                self.assertEqual((hub.sent, hub.asking), ([], {}))

    async def test_only_the_lamps_that_were_asked_count(self):
        hub = self.hub(fails=["garage"])
        terrace, bench = self.lamp(hub, "Terrace"), self.lamp(hub, "Workbench")
        with self.assertLogs("lampui.hub", "WARNING"):
            done = await hub.ask([terrace, bench])
        self.assertEqual({hub.world.leader(i) for i in done}, {terrace})
        self.assertNotIn(bench, hub.asking)

    async def test_a_bridge_that_failed_is_left_alone(self):
        """The linked bridges have more numbers than fit in one call."""
        hub = self.hub(fails=["house_bridge"])
        with self.assertLogs("lampui.hub", "WARNING"):
            await hub.read_stats([l["id"] for l in hub.view()["lamps"]])
        self.assertEqual([self.tried.count(f"{p}_fastcon_link_stats") for p in ("house_bridge", "garden_shed_bridge", "garage")], [1, 2, 1])

    async def test_a_call_that_is_not_on_the_list_is_no_such_failure(self):
        hub = self.hub(fails=["house_bridge"], error=Refused)
        with self.assertRaises(Refused):
            await hub.ask([self.lamp(hub, "Terrace")])


def bundle(hub):
    now = int(hub.history.now())
    return support.collect(hub, now - 3600, now + 1, True)()[0]


def part(kind, data):
    return bytes([0xFF, kind]) + (len(data) + 2).to_bytes(2) + data


def frame(width, height, kind=0xC0):
    return part(kind, b"\x08" + height.to_bytes(2) + width.to_bytes(2) + b"\x01\x01\x11\x00")


SCANS = part(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x12\xff\x00\x34\xff\xd0\x56"
JPEG = b"\xff\xd8" + part(0xDB, bytes(65)) + frame(40, 30) + part(0xC4, bytes(20)) + SCANS + b"\xff\xd9"         # its parts are right; there is nothing to see
SECRET = b"49.0001 N, made-up place"


class Pictures(unittest.TestCase):
    def test_a_picture_that_is_too_large(self):
        with self.assertRaisesRegex(picture.BadPicture, "too large"):
            picture.clean(JPEG + bytes(picture.MAX_BYTES))                       # also if only what comes after it is

    def test_only_the_picture_is_kept(self):
        self.assertEqual(picture.clean(JPEG), (JPEG, 40, 30))
        beside = b"".join(part(kind, b"xx" + SECRET) for kind in (0xE0, 0xE1, 0xE2, 0xED, 0xEE, 0xFE))
        for dirty in (with_place(JPEG, SECRET), JPEG[:2] + beside + JPEG[2:], JPEG[:-2] + beside + b"\xff\xff\xd9" + SECRET, JPEG + JPEG):
            self.assertEqual(picture.clean(dirty)[0], JPEG)
        several = JPEG[:-2] + part(0xC4, bytes(20)) + SCANS + b"\xff\xd9"
        self.assertEqual(picture.clean(several)[0], several)

    def test_what_is_refused(self):
        start, end = b"\xff\xd8", SCANS + b"\xff\xd9"
        for name, data in {"nothing": b"", "text": b"<svg onload=alert(1)>", "png": b"\x89PNG\r\n\x1a\n" + bytes(99), "webp": b"RIFF\x00\x00\x00\x00WEBP", "gif": b"GIF89a",
                           "no size": start + end, "no data": start + frame(9, 9) + b"\xff\xd9", "wide": start + frame(4097, 9) + end, "high": start + frame(9, 4097) + end, "flat": start + frame(9, 0) + end,
                           "two sizes": start + frame(9, 9) * 2 + end, "other kind": start + frame(9, 9, 0xC3) + end, "unknown part": start + part(0xF0, SECRET) + JPEG[2:],
                           "short part": start + b"\xff\xe1\x00\x01" + JPEG[2:], "large": JPEG[:-2] + bytes(picture.MAX_BYTES)}.items():
            with self.subTest(name), self.assertRaises(picture.BadPicture):
                picture.clean(data)
        for cut in range(len(JPEG)):
            with self.subTest(cut=cut), self.assertRaises(picture.BadPicture):
                picture.clean(JPEG[:cut])

    def test_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "property.jpg"
            own = picture.Picture(path)
            self.assertIsNone(own.about)
            own.save(*picture.clean(JPEG))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            again = picture.Picture(path)
            self.assertEqual((again.data, again.about), (JPEG, own.about))
            with mock.patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
                own.save(b"new", 1, 1)
            self.assertEqual((own.data, [p.name for p in pathlib.Path(folder).iterdir()]), (JPEG, ["property.jpg"]))
            own.remove()
            self.assertEqual((own.about, list(pathlib.Path(folder).iterdir())), (None, []))
            # It was stopped between writing and replacing.
            left = path.with_name("property.new")
            path.write_bytes(JPEG)
            left.write_bytes(JPEG)
            again = picture.Picture(path)
            self.assertEqual((again.data, left.exists()), (JPEG, False))
            left.write_bytes(JPEG)
            again.remove()
            self.assertEqual(list(pathlib.Path(folder).iterdir()), [])
            left.write_bytes(JPEG)
            self.assertIsNone(picture.Picture(path).about)                       # nor without a picture before it
            self.assertFalse(left.exists())
            path.write_bytes(b"broken")
            with self.assertLogs("lampui.picture", "WARNING") as log:
                self.assertIsNone(picture.Picture(path).about)
            self.assertNotIn(folder, "".join(log.output))


class PictureRequests(unittest.IsolatedAsyncioTestCase):
    HEAD = {"X-Lamp-Page": "1"}

    async def client(self, hub, preview=True):
        port = unused_port()
        client = TestClient(TestServer(server.make_app(hub, port if preview else None), port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def post(self, client, path, data, **headers):
        answer = await client.post(f"/api/map/{path}", json=data, headers={**self.HEAD, **headers})
        return answer.status

    async def test_the_picture(self):
        hub = FixtureHub(Store(), home())
        client = await self.client(hub)
        self.assertEqual((await client.get("/api/map/picture")).status, 404)
        text = base64.b64encode(with_place(JPEG, SECRET)).decode()
        self.assertEqual(await self.post(client, "picture", {"picture": text}), 200)
        answer = await client.get("/api/map/picture")
        self.assertEqual((await answer.read(), answer.content_type, answer.headers["Cache-Control"], answer.headers["X-Content-Type-Options"]), (JPEG, "image/jpeg", "no-store", "nosniff"))
        self.assertEqual({k: hub.view()["map"]["picture"][k] for k in ("width", "height")}, {"width": 40, "height": 30})
        for wrong, status in ((base64.b64encode(b"<svg>").decode(), 400), ("no base64!", 400), ("\u00e4", 400), (5, 400), ({}, 400), ("A" * 2 * picture.MAX_BYTES, 413)):
            self.assertEqual(await self.post(client, "picture", {"picture": wrong}), status)
        self.assertEqual(hub.picture.data, JPEG)
        self.assertEqual(await self.post(client, "place", {"thing": GARDEN, "place": {"x": .5, "y": .25}}), 200)
        self.assertEqual(await self.post(client, "picture", {"picture": None}), 200)
        self.assertEqual((hub.view()["map"]["picture"], hub.store["places"], (await client.get("/api/map/picture")).status), (None, {}, 404))

    async def test_who_may(self):
        """The same guard as for every other request that changes something."""
        hub = FixtureHub(Store(), home())
        hub.picture.save(*picture.clean(JPEG))
        client = await self.client(hub)
        for path, data in (("picture", {"picture": None}), ("place", {"thing": GARDEN, "place": {"x": 0, "y": 0}})):
            for headers in ({"X-Lamp-Page": "0"}, {"Sec-Fetch-Site": "cross-site"}, {"Origin": "null"}, {"Content-Type": "text/plain"}):
                self.assertEqual(await self.post(client, path, data, **headers), 403, (path, headers))
        self.assertEqual((await client.get("/api/map/picture", headers={"Host": "evil.example"})).status, 403)
        outside = await self.client(hub, preview=False)              # not through Home Assistant
        self.assertEqual((await outside.get("/api/map/picture")).status, 403)
        self.assertEqual(await self.post(outside, "picture", {"picture": None}), 403)
        self.assertEqual((hub.picture.data, hub.store["places"]), (JPEG, {}))

    async def test_places(self):
        hub = FixtureHub(Store(), home())
        client = await self.client(hub)
        for place in ({"x": .5, "y": .5}, None):
            self.assertEqual(await self.post(client, "place", {"thing": GARDEN, "place": place}), 400)         # on what?
        self.assertEqual(hub.store["places"], {})
        hub.picture.save(*picture.clean(JPEG))
        other = "light.garden_shed_bridge_9"                          # the same lamp at another bridge
        self.assertEqual(await self.post(client, "place", {"thing": other, "place": {"x": .123456, "y": 1}}), 200)
        self.assertEqual(await self.post(client, "place", {"thing": GARDEN, "place": {"x": 0, "y": 0}}), 200)
        view = hub.view()["map"]
        self.assertEqual([l["spot"] for l in view["lamps"] if l["spot"]], [{"x": .1235, "y": 1}])
        self.assertEqual(view["spots"], {HOUSE: None, GARDEN: {"x": 0, "y": 0}, GARAGE: None})
        self.assertEqual(clean(json.loads(json.dumps(hub.store.data)))[0]["places"], hub.store["places"])
        for thing, place in ((GARDEN, {"x": 1.01, "y": 0}), (GARDEN, {"x": -.1, "y": 0}), (GARDEN, {"x": True, "y": 0}), (GARDEN, {"x": "1", "y": 0}), (GARDEN, {"x": 0}), (GARDEN, 5), (GARDEN, float("nan")),
                             (GARDEN, {"x": float("nan"), "y": 0}), ("light.none", {"x": 0, "y": 0}), (5, None), ([], None)):
            self.assertEqual(await self.post(client, "place", {"thing": thing, "place": place}), 400, (thing, place))
        self.assertEqual(clean({"places": {"a": {"x": 2, "y": 0}, "b": {"x": 1, "y": 0}}})[0]["places"], {"b": {"x": 1, "y": 0}})
        self.assertEqual(await self.post(client, "place", {"thing": other, "place": None}), 200)
        self.assertEqual(set(hub.store["places"]), {GARDEN})

    async def test_a_full_card(self):
        with tempfile.TemporaryDirectory() as folder:
            hub = FixtureHub(Store(), home())
            hub.picture = picture.Picture(pathlib.Path(folder) / "property.jpg")
            client = await self.client(hub)
            with mock.patch("os.fsync", side_effect=OSError("/secret/path")), self.assertLogs("lampui.server", "WARNING") as log:
                self.assertEqual(await self.post(client, "picture", {"picture": base64.b64encode(JPEG).decode()}), 507)
            self.assertNotIn("secret", "".join(log.output))
            self.assertIsNone(hub.picture.about)

    async def test_not_in_a_support_bundle(self):
        hub = FixtureHub(Store(), home())
        before = bundle(hub)
        hub.picture.save(*picture.clean(JPEG))
        hub.place(GARDEN, {"x": .4321, "y": .8765})
        after = bundle(hub)
        self.assertNotIn("4321", after)
        self.assertNotIn("property", after)
        self.assertEqual(len(before.splitlines()), len(after.splitlines()))


if __name__ == "__main__":
    unittest.main()
