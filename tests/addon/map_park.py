# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The made-up home of map_home.py on a satellite map: at Bethesda Terrace in Central Park, New York, where nobody lives. The map service is made up, too."""
import math
import random
import re
import struct
import zlib

from map_home import BRIDGES, GARAGE, GARDEN, HOUSE, home

PARK = 40.7741, -73.9708                                # latitude, longitude
SERVICE = "https://tiles.example"
OWN = {"url": SERVICE + "/{z}/{x}/{y}.png", "credit": "Made-up pictures"}
# (bridge, lamp number or None): meters to the east and to the north
METERS = {(HOUSE, None): (0, 0), (GARDEN, None): (38, 30), (GARAGE, None): (-40, -14), (HOUSE, 1): (4, -12), (HOUSE, 2): (-8, -4), (HOUSE, 3): (3, 5), (HOUSE, 4): (9, -5), (HOUSE, 5): (-7, 8),
          (HOUSE, 6): (5, 1), (HOUSE, 7): (22, 48), (GARDEN, 8): (50, 18), (HOUSE, 9): (16, -14), (GARDEN, 10): (62, 44), (GARDEN, 11): (30, 40), (GARAGE, 12): (-46, -10), (GARAGE, 13): (-34, -30), (GARAGE, 14): (-50, -22)}


def spot(east, north):
    return {"lat": round(PARK[0] + north / 111_050, 7), "lon": round(PARK[1] + east / 84_430, 7)}


def named(bridge, number):
    return f"light.{BRIDGES[bridge][0]}_{number}" if number else bridge


def park(source=OWN, places=METERS, zone=PARK, **more):
    """source None: the map is off. places: as METERS. zone None: Home Assistant does not say where the home is."""
    raw = home(**more)
    if source:
        raw["settings"]["imagery"] = {"source": source}
    raw["settings"]["ground"] = {named(*thing): spot(*at) for thing, at in places.items()}
    if zone:
        raw["states"].append({**raw["states"][0], "entity_id": "zone" + ".home", "state": "0", "attributes": {"latitude": zone[0], "longitude": zone[1], "radius": 100}})
    return raw


def scattered(count, seed, near=25):
    """METERS for a crowd() of so many lamps, all within so many meters, and one meter or more apart."""
    dice, found = random.Random(seed), {(b, None): (x, 0) for b, x in zip(BRIDGES, (-near / 2, 0, near / 2))}
    for n in range(1, count + 1):
        at = None
        while at is None or any(math.dist(at, other) < 1 for other in found.values()):
            at = dice.uniform(-near, near), dice.uniform(-near, near)
        found |= {(b, n): at for b in BRIDGES}
    return found


def tile(shade, flat=False):
    """A PNG of 16 x 16 pixels: a pattern in one color, or that color alone."""
    rows = b"".join(b"\0" + bytes(v for x in range(16) for v in (shade, 90 if flat or (x // 4 + y // 4) % 2 else 130, 60)) for y in range(16))

    def part(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(rows)) + part(b"IEND", b"")


class Service:
    """The made-up map service, inside the browser of the test: nothing goes to the internet. asked: [(zoom, x, y)], heads: what the browser sent with it."""

    def __init__(self, page):
        self.asked, self.heads, self.how = [], [], "good"
        page.context.route(re.compile(r"^https://"), self.answer)

    def answer(self, route):
        found = re.fullmatch(re.escape(SERVICE) + r"/(\d+)/(-?\d+)/(-?\d+)\.png", route.request.url)
        self.asked.append(tuple(map(int, found.groups())) if found else route.request.url)
        self.heads.append(route.request.all_headers())
        if self.how == "away":
            route.abort("internetdisconnected")
        elif self.how == "none":
            route.fulfill(status=404, headers={"Access-Control-Allow-Origin": "*"}, body="no")
        else:
            shade = 60 + (self.asked[-1][1] * 7 + self.asked[-1][2] * 13) % 60 if found else 80
            route.fulfill(status=200, headers={"Access-Control-Allow-Origin": "*"}, content_type="image/png", body=tile(shade, self.how == "flat"))
