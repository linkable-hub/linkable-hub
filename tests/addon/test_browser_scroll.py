# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The page is drawn anew with every update, in a real browser with a finger: nothing may move by itself. And how lamps and bridges get their places on the network map."""
import json
import pathlib
import re
import time
import unittest

import property_picture
import test_browser as base
from map_home import BRIDGES, GARDEN, HOUSE, home
from map_park import METERS, OWN, Service, park
from playwright.sync_api import expect

BENCH = "dev-bench"              # a bridge for tests: no lamps, no link
KINDS = {"no": "the diagram", "yes": "the user's picture", "satellite": "the satellite map"}
# What happens on the page, in its order: "draw", "scroll" and the touches. moved: where the heading of the table was, whenever that changed.
WATCH = """() => {
  window.events = []; window.moved = [];
  new MutationObserver(() => events.push('draw')).observe(document.getElementById('app'), {childList: true});
  for (const kind of ['touchstart', 'touchend', 'scroll']) addEventListener(kind, () => events.push(kind), true);
  const look = () => {
    const top = Math.round(document.querySelector('.map-list h2').getBoundingClientRect().top);
    if (top !== moved.at(-1)) moved.push(top);
    requestAnimationFrame(look);
  };
  look();
}"""
SIDEWAYS = "() => ['map-bridges', 'map-table'].map(k => document.querySelector(`[data-k=${k}]`).scrollLeft)"


def with_bench(raw):
    """The same home with the bridge BENCH."""
    raw["devices"].append({**raw["devices"][0], "id": BENCH, "name": "Test bridge"})
    for action in ("fastcon_query_state", "fastcon_link_stats"):
        raw["esphome_services"][f"test_bridge_{action}"] = {}
    for table in ("entities", "states"):
        raw[table].append({**raw[table][0], "entity_id": "sensor.test_bridge_wifi", **({"device_id": BENCH, "unique_id": "made-up-test-wifi"} if table == "entities" else {})})
    return raw


class Maps(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open_page, tearDown, sent = base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent
    run, message = base.Browser.run, base.Browser.message

    def home(self, raw):
        path = pathlib.Path(self.newer).with_name("scroll.json")
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(path)

    def open(self, kind="no", updates=True, lamps=True, **more):
        """updates: every answer of the add-on is a new one, so the page is drawn anew every two seconds."""
        def prepare(page):
            self.service = Service(page)
            page.add_init_script(f"if (parent === window && !localStorage.getItem('lampui-map-photo')) localStorage.setItem('lampui-map-photo', '{kind}')")
            if updates:
                page.route("**/api/state**", lambda route: route.continue_(url=re.sub("have=.*", "have=", route.request.url)))
        page = self.open_page("#/map", prepare=prepare, touch=True, **more)
        if kind == "yes":
            page.locator("[data-k=photo-file]").set_input_files({"name": "p.jpg", "mimeType": "image/jpeg", "buffer": property_picture.photo(self.browser)})
            page.get_by_role("button", name="Done").click()
        if kind == "satellite":
            page.wait_for_selector(".over .node")
        expect(page.locator(".map-list" if lamps else "svg.map")).to_be_visible()
        return page


class Scrolling(Maps):
    def full(self):
        raw = park()
        raw["settings"]["places"] = {b if n is None else f"light.{BRIDGES[b][0]}_{n}": {"x": x, "y": y} for (b, n), (x, y) in property_picture.SPOTS.items()}
        self.home(raw)

    def drawn(self, page, times=2, timeout=12000):
        before = page.evaluate("events.filter(e => e === 'draw').length")
        page.wait_for_function("n => events.filter(e => e === 'draw').length >= n", arg=before + times, timeout=timeout)

    def touch(self, page):
        """A finger: down(x, y), to(x, y) and up()."""
        cdp = page.context.new_cdp_session(page)

        class Finger:
            @staticmethod
            def send(kind, *at):
                cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": at[0], "y": at[1]}] if at else []})

            def down(self, x, y):
                self.at = x, y
                self.send("touchStart", x, y)

            def to(self, x, y, ms=3000):
                """Slowly, so that updates come meanwhile."""
                steps, (a, b) = ms // 50, self.at
                for i in range(1, steps + 1):
                    self.send("touchMove", a + (x - a) * i / steps, b + (y - b) * i / steps)
                    page.wait_for_timeout(50)
                self.at = x, y

            def up(self):
                self.send("touchEnd")
        return Finger()

    def not_drawn(self, page):
        """Nothing is drawn while the finger is down, and what has waited comes afterwards."""
        page.wait_for_timeout(100)
        events = page.evaluate("events")                                           # "touchend" is missing if the page under the finger was replaced
        self.assertNotIn("draw", events[events.index("touchstart"):events.index("touchend") if "touchend" in events else None])
        self.drawn(page, 1, 4000)                                                  # soon, and not only when a lost finger is given up

    def test_an_update_moves_nothing(self):
        self.full()
        for kind, name in KINDS.items():
            page = self.open(kind)
            page.evaluate(WATCH)
            end = page.evaluate("document.documentElement.scrollHeight - innerHeight")
            page.evaluate("document.querySelector('[data-k=map-bridges]').scrollLeft = 30; document.querySelector('[data-k=map-table]').scrollLeft = 70")
            for y in (150, 700, end - 200, end):                                   # the map is in sight, half of it, and above the window
                with self.subTest(name, y=y):
                    page.evaluate("y => scrollTo(0, y)", y)
                    page.wait_for_timeout(300)
                    page.evaluate("moved.length = 0")
                    self.drawn(page)
                    self.assertEqual(page.evaluate("scrollY"), y)
                    self.assertEqual(len(page.evaluate("moved")), 1, page.evaluate("moved"))
                    self.assertEqual(page.evaluate(SIDEWAYS), [30, 70])
            page.context.close()

    def test_a_finger_that_scrolls(self):
        self.full()
        for kind, name in KINDS.items():
            with self.subTest(name):
                page = self.open(kind)
                page.evaluate(WATCH)
                finger = self.touch(page)
                finger.down(30, 820)
                finger.to(30, 320)
                page.wait_for_timeout(2500)                                        # it rests, and is still down
                finger.to(30, 220, 500)
                finger.up()
                self.assertGreater(page.evaluate("scrollY"), 500)
                self.not_drawn(page)
                self.assertEqual(page.evaluate("moved"), sorted(page.evaluate("moved"), reverse=True))       # only ever in the direction of the finger
                page.context.close()

    def test_a_finger_that_scrolls_sideways(self):
        self.full()
        page = self.open()
        page.evaluate(WATCH)
        for at, key in enumerate(("map-bridges", "map-table")):
            with self.subTest(key):
                row = page.locator(f"[data-k={key}]")
                row.evaluate("n => scrollBy(0, n.getBoundingClientRect().top - 300)")
                page.wait_for_timeout(400)
                page.evaluate("events.length = 0")
                most, y = row.evaluate("n => n.scrollWidth - n.clientWidth"), page.evaluate("scrollY")
                self.assertGreater(most, 40)
                finger = self.touch(page)
                finger.down(380, base.box_of(row)["y"] + 24)
                finger.to(380 - 20 - most, finger.at[1])
                finger.up()
                self.not_drawn(page)
                self.assertGreater(page.evaluate(SIDEWAYS)[at], most - 20)
                self.assertEqual(page.evaluate("scrollY"), y)

    def test_momentum(self):
        self.full()
        page = self.open()
        page.evaluate(WATCH)
        # An update in the middle of it: this asks for one in every frame.
        page.evaluate("addEventListener('scroll', () => dispatchEvent(new Event('resize')))")
        finger = self.touch(page)
        finger.down(30, 800)
        for y in range(760, 300, -40):
            finger.send("touchMove", 30, y)
            time.sleep(.008)
        finger.up()
        page.wait_for_function("events.includes('touchend')")
        self.drawn(page, 1)
        page.wait_for_timeout(600)
        events = page.evaluate("events")
        after = events[events.index("touchend"):]
        self.assertGreater(after.index("draw"), 5, "drawn before the momentum had ended")
        self.assertNotIn("draw", events[:len(events) - 1 - events[::-1].index("scroll")])

    def test_a_finger_on_the_satellite_map(self):
        self.full()
        page = self.open("satellite")
        page.evaluate(WATCH)
        box = base.box_of(page.locator(".ground"))
        where = "() => [...document.querySelectorAll('.over .hub .dot')].map(n => n.getBoundingClientRect()).map(r => [r.x, r.y])"
        page.get_by_role("button", name="Zoom in").click()
        page.wait_for_timeout(800)
        page.evaluate("events.length = 0")
        before = page.evaluate(where)
        finger = self.touch(page)
        x, y = box["x"] + 20, box["y"] + box["height"] - 60
        finger.down(x, y)
        finger.to(x + 90, y - 60)
        page.wait_for_timeout(500)                                                 # no momentum
        finger.up()
        self.not_drawn(page)
        page.wait_for_timeout(500)
        after = page.evaluate(where)
        for (a, b), (c, d) in zip(before, after):
            self.assertLess(abs(c - a - 90) + abs(d - b + 60), 25)
        self.drawn(page)
        for (a, b), (c, d) in zip(after, page.evaluate(where)):
            self.assertLess(abs(c - a) + abs(d - b), 1.5)

    def test_what_gets_longer_above(self):
        """While lamps are asked there is a card instead of the button, and a long name takes one more line."""
        front = {HOUSE: (40, 40, 100, "-58/-51/-47", 1, "8/8", "32/32")}
        self.home(home(lamps={1: ("Front", front), 2: ("The very old oak tree at the end of the path", front)}))
        page = self.open()
        page.evaluate(WATCH)
        page.get_by_role("button", name="Measure now").click()
        page.get_by_role("dialog").get_by_role("button", name="Ask each lamp once").click()
        expect(page.get_by_text("Question 1 of 2")).to_be_visible()
        page.evaluate("scrollBy(0, document.querySelector('.map-list').getBoundingClientRect().top - 120)")
        page.wait_for_timeout(400)
        self.assertGreater(page.evaluate("document.querySelector('.map-list').getBoundingClientRect().bottom"), 200)
        page.evaluate("moved.length = 0")
        expect(page.get_by_text("Question 2 of 2")).to_have_count(1, timeout=9000)
        expect(page.get_by_role("button", name="Measure now")).to_have_count(1, timeout=9000)
        page.wait_for_timeout(300)
        moved = page.evaluate("moved")
        self.assertLessEqual(max(moved) - min(moved), 1, moved)                    # half a pixel is rounded


class Opening(Maps):
    def test_what_was_tapped_stays(self):
        """The card above is under the top bar, and what opens in it must not go up out of the window."""
        self.serve(self.newer)
        page = self.open_page("#/lamp/light.oak_1", touch=True)
        details = page.get_by_role("button", name="Details").first
        for _ in range(2):                                                         # it opens, and closes
            details.evaluate("n => scrollBy(0, n.getBoundingClientRect().top - 80)")
            page.wait_for_timeout(500)
            before = base.box_of(details)["y"]
            self.assertLess(abs(before - 80), 30)
            details.click()
            page.wait_for_timeout(400)
            self.assertLess(abs(base.box_of(details)["y"] - before), 2)
            page.wait_for_timeout(2500)                                            # also with the next update


class Placing(Maps):
    def node(self, page, name):
        return page.locator("svg.map").get_by_role("button", name=name)

    def test_from_the_diagram_to_a_picture(self):
        self.home(with_bench(home()))
        page = self.open(updates=False)
        button = page.get_by_role("button", name="Place lamps and bridges")
        self.assertLess(base.box_of(button)["y"], 300)                             # in sight without scrolling
        button.click()
        with page.expect_file_chooser() as chooser:
            page.get_by_role("dialog").get_by_role("button", name="A picture of my own").click()
        chooser.value.set_files({"name": "p.jpg", "mimeType": "image/jpeg", "buffer": property_picture.photo(self.browser)})
        expect(page.get_by_text("18 left")).to_be_visible()
        expect(page.get_by_text("Not on the picture yet: 4 bridges, 14 lamps")).to_be_visible()
        self.place(page, page.locator(".photo img"), "Test bridge")
        self.assertEqual(self.sent("map/place")[-1]["thing"], BENCH)
        expect(page.get_by_text("Not on the picture yet: 3 bridges, 14 lamps")).to_be_visible()
        # Later from the diagram again: now there is a picture.
        page.get_by_role("button", name="Done").click()
        page.get_by_role("button", name="Diagram").click()
        page.get_by_role("button", name="Place lamps and bridges").click()
        page.get_by_role("dialog").get_by_role("button", name="My picture").click()
        expect(page.get_by_text("17 left")).to_be_visible()

    def place(self, page, ground, name):
        node = self.node(page, name)
        base.into_view(node)
        node.click()
        expect(page.get_by_text(f"Tap where {name} is.")).to_be_visible()
        page.evaluate("scrollTo(0, 0)")
        page.wait_for_timeout(300)
        box = base.box_of(ground)
        page.touchscreen.tap(box["x"] + box["width"] * .3, box["y"] + box["height"] * .7)
        page.wait_for_timeout(800)

    def test_a_bridge_alone_on_the_satellite_map(self):
        self.home(with_bench(park(places={k: v for k, v in METERS.items() if k != (GARDEN, 8)})))
        page = self.open(updates=False)
        page.get_by_role("button", name="Place lamps and bridges").click()
        page.get_by_role("dialog").get_by_role("button", name=re.compile("^Map")).click()
        expect(page.get_by_text("Place your bridges first")).to_be_visible()
        expect(page.get_by_text("Tap where Test bridge is.")).to_be_visible()
        expect(page.get_by_text("Not on the map yet: 1 bridge")).to_be_visible()
        page.wait_for_timeout(500)
        box = base.box_of(page.locator(".ground"))
        page.touchscreen.tap(box["x"] + 40, box["y"] + box["height"] - 50)
        expect(page.get_by_text("Tap where Pond is.")).to_be_visible()
        expect(page.get_by_text("Not on the map yet: 1 lamp")).to_be_visible()
        page.wait_for_timeout(500)
        self.assertEqual([d["thing"] for d in self.sent("map/spot")], [BENCH])

    def test_without_a_map_service(self):
        self.home(with_bench(park(source=None, places={})))
        page = self.open(updates=False)
        page.get_by_role("button", name="Place lamps and bridges").click()
        page.get_by_role("dialog").get_by_role("button", name="Satellite or street map").click()
        expect(page.get_by_role("button", name="Place lamps and bridges")).to_have_count(0)       # first a service
        page.get_by_label("Address", exact=True).fill(OWN["url"])
        page.get_by_label("Whose pictures these are").fill(OWN["credit"])
        page.locator("[data-k=source-own]").click()
        expect(page.get_by_text("Place your bridges first")).to_be_visible()

    def test_only_a_bridge(self):
        raw = with_bench(home(lamps={}))
        self.home(raw)
        page = self.open(updates=False, lamps=False)
        expect(self.node(page, "Test bridge")).to_be_visible()
        expect(page.get_by_text("No lamps yet, only bridges.")).to_be_visible()
        expect(page.get_by_text("All numbers")).to_have_count(0)
        page.goto(self.url + "#/bridges")
        expect(page.get_by_role("link", name="Network map")).to_be_visible()
        page.goto(self.url + "#/map")
        expect(page.get_by_role("button", name="Place lamps and bridges")).to_be_visible()

    def test_fits_on_a_phone(self):
        self.home(with_bench(home()))
        for width in (320, 412):
            page = self.open(updates=False, width=width)
            page.get_by_role("button", name="Place lamps and bridges").click()
            page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
            page.locator("[data-k=photo-file]").set_input_files({"name": "p.jpg", "mimeType": "image/jpeg", "buffer": property_picture.photo(self.browser)})
            title = page.get_by_text("Not on the picture yet")
            expect(title).to_be_visible()
            box = base.box_of(title)
            self.assertGreaterEqual(box["x"], 0)
            self.assertLessEqual(box["x"] + box["width"], width)
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
            page.get_by_role("button", name="Remove picture").click()
            page.get_by_role("dialog").get_by_role("button", name="Remove").click()
            expect(page.locator(".photo")).to_have_count(0)
            page.context.close()


if __name__ == "__main__":
    unittest.main()
