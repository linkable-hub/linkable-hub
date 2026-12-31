# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The satellite map's side in the add-on: which map service, where things are, and what nobody else gets to know."""
import base64
import copy
import hashlib
import json
import logging
import pathlib
import re
import sys
import unittest

from aiohttp.test_utils import TestClient, TestServer, unused_port

ADDON = pathlib.Path(__file__).resolve().parent.parent.parent / "addon"
sys.path.insert(0, str(ADDON))
from lampui import hub as hubs, imagery, netmap, server, support  # noqa: E402
from lampui.hub import FixtureHub, now_ms  # noqa: E402
from lampui.store import Store, clean  # noqa: E402
from map_home import GARAGE, GARDEN, HOUSE, home  # noqa: E402
from map_park import OWN, PARK, park  # noqa: E402

HERE = {"lat": PARK[0], "lon": PARK[1]}

HOME = "zone" + ".home"


class Sources(unittest.TestCase):
    def test_a_tile_address(self):
        self.assertEqual(imagery.custom("  HTTPS://Maps.Example:8443/t/{z}/{y}/{x}.jpg?key=aB1 ", " Some \n maps "), {"url": "https://maps.example:8443/t/{z}/{y}/{x}.jpg?key=aB1", "credit": "Some maps"})

    def test_a_wms_address(self):
        found = imagery.custom("https://maps.example/wms?map=a&LAYERS=photo,roads&Width=9&bbox=1,2&FORMAT=image/png&version=1.3.0&crs=EPSG:4326", "Maps")
        self.assertEqual(found["url"], "https://maps.example/wms?map=a&LAYERS=photo%2Croads&service=WMS&request=GetMap&version=1.1.1&srs=EPSG%3A3857&styles=&format=image%2Fpng"
                                       "&width={size}&height={size}&bbox={bbox}")
        self.assertTrue(imagery.good_source(found))
        self.assertFalse(imagery.good_source({**found, "url": found["url"] + "&x=1"}))         # nobody but custom() writes these

    def test_what_is_refused(self):
        for address in ("", "maps.example/{z}/{x}/{y}", "http://maps.example/{z}/{x}/{y}", "//maps.example/{z}/{x}/{y}", "https:///{z}/{x}/{y}", "https://a b.example/{z}/{x}/{y}", "https://u:p" "@maps.example/{z}/{x}/{y}",
                        "https://*.example/{z}/{x}/{y}", "https://maps.example;script-src/{z}/{x}/{y}", "https://maps.example,x/{z}/{x}/{y}", "https://[::1]/{z}/{x}/{y}", "https://maps.example:99999/{z}/{x}/{y}",
                        "https://maps.example:0/{z}/{x}/{y}", "https://maps.example:/{z}/{x}/{y}", "https://-a.example/{z}/{x}/{y}", "https://{s}.example/{z}/{x}/{y}", "https://maps.example/{z}/{x}", "https://maps.example/{z}/{x}/{y}/{y}", "https://maps.example/{z}/{x}/{y}/{k}",
                        "https://maps.example/{z}/{x}/{y}}", "https://maps.example/{z}/{x}/{y}'", "https://maps.example/{z}/{x}/{y}#a", "https://maps.example/{z}/{x}/{y}\n", "https://maps.example/{z}/{x}/\u00e4{y}",
                        "https://maps.example/wms", "https://maps.example/wms?layers=", "https://maps.example/?layers=a&bbox={bbox}", "https://maps.example/{z}/{x}/{y}" + "a" * 600, "javascript:{z}{x}{y}", None, 5):
            with self.subTest(address):
                if type(address) is str and address.endswith("\n"):
                    self.assertNotIn("\n", imagery.custom(address, "Maps")["url"])
                    continue
                with self.assertRaises(imagery.BadSource):
                    imagery.custom(address, "Maps")
        for credit in ("", "  ", "x" * 201, "a\0b", None):
            with self.subTest(credit), self.assertRaises(imagery.BadSource):
                imagery.custom(OWN["url"], credit)

    def test_the_frame_reaches_only_the_service(self):
        for source, hosts in (({"preset": "osm"}, "https://tile.openstreetmap.org"), ({"preset": "usgs"}, "https://basemap.nationalmap.gov https://imagery.nationalmap.gov"), (OWN, "https://tiles.example"),
                              (imagery.custom("https://a.example:8443/{z}/{x}/{y}", "A"), "https://a.example:8443")):
            policy = dict(p.partition(" ")[::2] for p in imagery.frame_policy(source).split("; "))
            script = re.search(r"<script>(.*?)</script>", imagery.FRAME, re.S)[1]
            self.assertEqual(policy, {"default-src": "'none'", "script-src": f"'sha256-{base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()}'", "connect-src": hosts,
                                      "base-uri": "'none'", "form-action": "'none'", "frame-ancestors": "'self'", **({} if source == {"preset": "osm"} else {"sandbox": "allow-scripts"})})

    def test_the_services_that_come_with_it(self):
        self.assertEqual(set(imagery.PRESETS), {"usgs", "osm"})
        for name, about in imagery.PRESETS.items():
            self.assertTrue(imagery.good_source({"preset": name}))
            self.assertTrue(about["credit"])
            for address, first, last in about["layers"]:
                self.assertTrue(address.startswith("https://") and first <= last < imagery.LEVELS)
                self.assertNotRegex(address, "(?i)arcgisonline|google|bing")

    def test_openstreetmap_as_its_rules_ask(self):
        about = imagery.view({"preset": "osm"})
        self.assertEqual((about["layers"], about["credit"], about["terms"]), ([["https://tile.openstreetmap.org/{z}/{x}/{y}.png", 0, 19]], "\u00a9 OpenStreetMap contributors", "https://www.openstreetmap.org/copyright"))
        self.assertTrue(about["named"])                                                      # without a Referer it sends pictures that say "blocked"
        self.assertEqual({c["id"]: c["named"] for c in imagery.choices()}, {"usgs": False, "osm": True})
        for host in ("tile.openstreetmap.org", "a.tile.openstreetmap.org", "B.tile.openstreetmap.org", "c.tile.openstreetmap.org", "tile.openstreetmap.org:443", "tile.openstreetmap.org:0443"):
            self.assertEqual(imagery.custom(f"https://{host}/{{z}}/{{x}}/{{y}}.png", "Me"), {"preset": "osm"}, host)
        self.assertEqual({c["id"]: c["hosts"] for c in imagery.choices()}, {"usgs": [], "osm": sorted(imagery.OSM)})     # the page says for these hosts, too, what they learn
        self.assertRegex(imagery.SCRIPT, r'fetch\(url, \{credentials: "omit", referrerPolicy: named \? "strict-origin" : "no-referrer", signal: ends\.signal\}\)')   # nothing that goes around the browser's cache

    def test_servers_at_home(self):
        """The user's own map server may be there. This computer, Home Assistant and its supervisor are never one."""
        for host in ("localhost:8123", "a.localhost", "127.0.0.1", "127.1", "2130706433", "0x7f.1", "0x7f000001", "0.0.0.0", "169.254.169.254", "172.30.32.2", str(imagery.SUPERVISOR[-2]), "224.0.0.1", "010.0.0.1", "1.2.3.4.5",
                     "supervisor", "hassio", "homeassistant", "homeassistant.local:8123", "core.local.hass.io"):
            with self.assertRaises(imagery.BadSource, msg=host):
                imagery.custom(f"https://{host}/{{z}}/{{x}}/{{y}}", "A")
        for host, near in (("192.168.1.100:8443", True), ("10.0.0.1", True), ("maps", True), ("bridge.local", True), ("maps.example", False), ("9.9.9.9", False)):
            self.assertEqual(imagery.view(imagery.custom(f"https://{host}/{{z}}/{{x}}/{{y}}", "A"))["near"], near, host)

    def test_leaflet_is_the_original(self):
        """From the npm package leaflet 1.9.4, unchanged."""
        for name, digest in {"leaflet.js": "db49d009c841f5ca34a888c96511ae936fd9f5533e90d8b2c4d57596f4e5641a", "leaflet.css": "a7837102824184820dfa198d1ebcd109ff6d0ff9a2672a074b9a1b4d147d04c6",
                             "leaflet.LICENSE": "53e8dc25862014e4324741ca18fbe3611e11d42ef69f59f86ea8c5389647d4cb"}.items():
            self.assertEqual(hashlib.sha256((ADDON / "web" / name).read_bytes()).hexdigest(), digest, name)


class Requests(unittest.IsolatedAsyncioTestCase):
    HEAD = {"X-Lamp-Page": "1"}

    async def client(self, hub, preview=True):
        port = unused_port()
        client = TestClient(TestServer(server.make_app(hub, port if preview else None), port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def post(self, client, path, data, **headers):
        return (await client.post(f"/api/map/{path}", json=data, headers={**self.HEAD, **headers})).status

    async def test_off_until_it_is_turned_on(self):
        hub = FixtureHub(Store(), park(source=None, places={}))
        client = await self.client(hub)
        satellite = hub.view()["map"]["satellite"]
        self.assertEqual((satellite["source"], satellite["home"], satellite["placed"]), (None, None, 0))
        self.assertEqual([c["id"] for c in satellite["choices"]], ["usgs", "osm"])
        self.assertEqual((await client.get("/api/map/frame")).status, 404)
        self.assertEqual(await self.post(client, "spot", {"thing": GARDEN, "spot": HERE, "moved": False}), 400)
        self.assertEqual(await self.post(client, "source", {"source": {"preset": "usgs"}, "forget": False}), 200)
        satellite = hub.view()["map"]["satellite"]
        self.assertEqual((satellite["source"]["name"], satellite["home"]), ("U.S. Geological Survey", HERE))
        frame = await client.get("/api/map/frame")
        self.assertEqual((frame.status, frame.headers["Content-Security-Policy"], frame.headers["Referrer-Policy"], frame.headers["Cache-Control"], frame.headers["X-Frame-Options"]),
                         (200, imagery.frame_policy({"preset": "usgs"}), "no-referrer", "no-store", "SAMEORIGIN"))
        self.assertNotIn("nationalmap.gov", (await client.get("/")).headers["Content-Security-Policy"])

    async def test_the_source(self):
        hub = FixtureHub(Store(), park())
        client = await self.client(hub)
        self.assertEqual(hub.view()["map"]["satellite"]["source"], {"id": "own", "name": "tiles.example", "credit": OWN["credit"], "near": False, "layers": [[OWN["url"], 0, 19]], "boxes": None})
        for wrong in ({"preset": "none"}, {"preset": "ny"}, {"preset": "usgs", "url": "x"}, {}, 5, "usgs", [], {"url": "http://a.example/{z}/{x}/{y}", "credit": "A"}, {"url": 5, "credit": "A"}):
            self.assertEqual(await self.post(client, "source", {"source": wrong, "forget": False}), 400, wrong)
        self.assertEqual(await self.post(client, "source", {"source": None, "forget": 1}), 400)
        self.assertEqual(hub.store["imagery"], {"source": OWN})
        mine = {"url": "https://a.example/{z}/{x}/{y}", "credit": "A"}
        self.assertEqual(await self.post(client, "source", {"source": mine, "forget": False}), 200)
        self.assertEqual(clean(json.loads(json.dumps(hub.store.data)))[0]["imagery"], {"source": mine})
        self.assertEqual(await self.post(client, "source", {"source": None, "forget": False}), 200)
        self.assertEqual((hub.store["imagery"], len(hub.store["ground"])), ({}, 17))
        self.assertEqual(await self.post(client, "source", {"source": None, "forget": True}), 200)
        self.assertEqual((hub.store["ground"], hub.store["moved"]), ({}, {}))

    async def test_a_service_that_is_gone_turns_the_map_off_and_keeps_the_places(self):
        raw = park()
        raw["settings"]["imagery"] = {"source": {"preset": "ny"}}                # 0.2.0-beta.1 had it
        satellite = FixtureHub(Store(), raw).view()["map"]["satellite"]
        self.assertEqual((satellite["source"], satellite["placed"]), (None, 17))
        raw["settings"]["imagery"] = {"source": {"url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png", "credit": "OSM"}}     # typed in an earlier beta: the user hasn't read yet what it learns
        satellite = FixtureHub(Store(), raw).view()["map"]["satellite"]
        self.assertEqual((satellite["source"], satellite["placed"]), (None, 17))

    async def test_only_what_is_there_counts_as_placed(self):
        hub = FixtureHub(Store(), park())
        hub.store["ground"]["light.gone_1"] = hub.store["ground"]["a-bridge-that-is-gone"] = dict(HERE)
        self.assertEqual(hub.view()["map"]["satellite"]["placed"], 17)

    async def test_who_may(self):
        hub = FixtureHub(Store(), park())
        before, client = copy.deepcopy(hub.store.data), await self.client(hub)
        for path, data in (("source", {"source": None, "forget": True}), ("spot", {"thing": GARDEN, "spot": None, "moved": False})):
            for headers in ({"X-Lamp-Page": "0"}, {"Sec-Fetch-Site": "cross-site"}, {"Origin": "null"}, {"Content-Type": "text/plain"}):
                self.assertEqual(await self.post(client, path, data, **headers), 403, (path, headers))
        self.assertEqual((await client.get("/api/map/frame", headers={"Host": "evil.example"})).status, 403)
        self.assertEqual((await (await self.client(hub, preview=False)).get("/api/map/frame")).status, 403)
        self.assertEqual((hub.store["ground"], hub.store["imagery"]), (before["ground"], before["imagery"]))

    async def test_spots(self):
        hub = FixtureHub(Store(), park(places={}))
        client = await self.client(hub)
        first, other = "light.house_bridge_9", "light.garden_shed_bridge_9"                  # one lamp at two bridges
        self.assertEqual(await self.post(client, "spot", {"thing": first, "spot": HERE, "moved": False}), 200)
        self.assertEqual(await self.post(client, "spot", {"thing": other, "spot": {"lat": 40.123456789, "lon": -73}, "moved": False}), 200)
        self.assertEqual(hub.store["ground"], {other: {"lat": 40.1234568, "lon": -73}})
        self.assertEqual([l["ground"] for l in hub.view()["map"]["lamps"] if l["ground"]], [{"lat": 40.1234568, "lon": -73}])
        self.assertEqual(hub.store["places"], {})                                              # the picture is another matter
        for thing, spot, moved in ((GARDEN, {"lat": 86, "lon": 0}, False), (GARDEN, {"lat": 0, "lon": -181}, False), (GARDEN, {"lat": True, "lon": 0}, False), (GARDEN, {"lat": 0}, False), (GARDEN, 5, False),
                                   (GARDEN, {"lat": float("nan"), "lon": 0}, False), (GARDEN, HERE, 1), (GARDEN, None, True), (first, HERE, True), ("light.none", HERE, False), ([], None, False), (5, None, False)):
            self.assertEqual(await self.post(client, "spot", {"thing": thing, "spot": spot, "moved": moved}), 400, (thing, spot, moved))
        self.assertEqual(await self.post(client, "spot", {"thing": first, "spot": None, "moved": False}), 200)
        self.assertEqual((hub.store["ground"], hub.store["moved"]), ({}, {}))

    async def test_a_bridge_that_was_really_moved(self):
        hub = FixtureHub(Store(), park())
        client = await self.client(hub)

        def lines(bridge):
            return [w for l in hub.view()["map"]["lamps"] for w in l["lines"] if w["bridge"] == bridge]
        self.assertFalse(any(w["old"] for b in (HOUSE, GARDEN, GARAGE) for w in lines(b)))
        self.assertEqual(await self.post(client, "spot", {"thing": GARDEN, "spot": HERE, "moved": False}), 200)               # only the map was wrong
        self.assertFalse(any(w["old"] or w["moved"] for w in lines(GARDEN)))
        self.assertEqual(await self.post(client, "spot", {"thing": GARDEN, "spot": HERE, "moved": True}), 200)
        timed = [w for w in lines(GARDEN) if w["asked"] or w["heardAt"]]
        self.assertTrue(len(timed) > 3 and all(w["old"] and w["moved"] for w in timed))
        self.assertFalse(any(w["moved"] for w in lines(GARDEN) if w not in timed))             # nothing was measured, so nothing is from before
        self.assertFalse(any(w["old"] or w["moved"] for b in (HOUSE, GARAGE) for w in lines(b)))
        link, = hub.view()["map"]["links"]
        self.assertTrue(all(e["old"] and e["moved"] for e in link["ends"]))
        self.assertEqual(await self.post(client, "spot", {"thing": GARDEN, "spot": None, "moved": False}), 200)
        self.assertTrue(all(w["moved"] for w in lines(GARDEN) if w["asked"] or w["heardAt"]))                                # off the map, but it was moved all the same
        later = now_ms() + 60_000                                                              # what it counts from then on is about the new place
        hub.store["stats"][f"{GARDEN}/8"]["at"] = later
        by_number = {l["id"]: w for l in netmap.view(hub.world, hub.store, later)["lamps"] for w in l["lines"] if w["bridge"] == GARDEN}
        self.assertEqual((by_number["light.garden_shed_bridge_8"]["old"], by_number["light.garden_shed_bridge_10"]["old"]), (False, True))
        self.assertEqual(clean(json.loads(json.dumps(hub.store.data)))[0]["moved"], hub.store["moved"])

    async def test_heard_after_the_move(self):
        """A signal from the new place counts, the counts from the old one don't."""
        hub = FixtureHub(Store(), park())
        hub.moved(GARDEN)
        signal, later = hub.world._signal, now_ms() + 60_000
        hub.world._signal = lambda bridge, number, store: {**signal(bridge, number, store), **({"heardAt": later, "signal": -61} if (bridge, number) == (GARDEN, 8) else {})}
        line = netmap.line(hub.world, GARDEN, 8, hub.store, later)
        self.assertEqual([line[k] for k in ("moved", "old", "signal", "asked", "answered", "recent", "quality", "spread", "heardAt")], [False, False, -61, None, None, None, None, None, later])
        self.assertTrue(netmap.line(hub.world, GARDEN, 9, hub.store, later)["moved"])

    async def test_a_number_for_another_lamp(self):
        """The next lamp with this number is somewhere else."""
        hub = FixtureHub(Store(), park())
        hub._forget_at(9, [HOUSE, GARDEN])
        self.assertFalse({"light.house_bridge_9", "light.garden_shed_bridge_9"} & set(hub.store["ground"]))
        self.assertIn("light.house_bridge_1", hub.store["ground"])

    async def test_without_a_home(self):
        self.assertIsNone(FixtureHub(Store(), park(zone=None)).view()["map"]["satellite"]["home"])
        for wrong in ({}, {"latitude": "40", "longitude": 1}, {"latitude": 95, "longitude": 1}, {"latitude": None, "longitude": None}, {"latitude": 0, "longitude": 0}):
            self.assertIsNone(hubs.home_of([None, {"entity_id": HOME, "state": "0", "attributes": wrong}]))
        self.assertEqual(hubs.home_of([{"entity_id": "zone.work", "state": "0", "attributes": {"latitude": 1, "longitude": 1}}, {"entity_id": HOME, "state": "0", "attributes": {"latitude": 2, "longitude": 3}}]), {"lat": 2, "lon": 3})

    async def test_nobody_else_gets_to_know(self):
        """Neither the log nor a support bundle has the places, the service or its address with the user's key in it."""
        secret = {"url": "https://secret-maps.example/{z}/{x}/{y}?key=abc123", "credit": "Secret maps"}
        hub = FixtureHub(Store(), home())
        now = int(hub.history.now())
        before = support.collect(hub, now - 3600, now + 60, True)()[0]
        with self.assertLogs(level=logging.DEBUG) as log:
            logging.getLogger("lampui").debug("one line")
            client = await self.client(hub)
            await self.post(client, "source", {"source": secret, "forget": False})
            await self.post(client, "source", {"source": {**secret, "url": "https://secret-maps.example/"}, "forget": False})
            await self.post(client, "spot", {"thing": GARDEN, "spot": {"lat": 40.7654321, "lon": -73.7654321}, "moved": True})
            await self.post(client, "spot", {"thing": GARDEN, "spot": {"lat": 140.7654321, "lon": -73.7654321}, "moved": True})
            await client.get("/api/map/frame")
        hub.house = {"lat": 40.7654321, "lon": -73.7654321}
        after = support.collect(hub, now - 3600, now + 60, True)()[0]
        self.assertGreater(len(before), 500)
        for text in (after, "\n".join(log.output)):
            for word in ("7654321", "40.76", "secret", "Secret", "abc123"):
                self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
