# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The satellite map in a real browser, with a made-up map service (map_park.py)."""
import json
import pathlib
import unittest

import property_picture
import test_browser as base
import test_browser_one_lamp
from map_home import BRIDGES, GARDEN, HOUSE, crowd
from map_park import METERS, OWN, PARK, SERVICE, Service, named, park, scattered, spot
from playwright.sync_api import expect
from test_browser_one_lamp import SMALL

# Where the circles are in the window: {name: [x, y, radius]}
DOTS = """() => Object.fromEntries([...document.querySelectorAll('.over .node')].map(n => {
  const r = n.querySelector('.dot').getBoundingClientRect();
  return [n.querySelector('title').textContent, [r.x + r.width / 2, r.y + r.height / 2, r.width / 2]];
}))"""
OVER = """() => {
  const words = [...document.querySelectorAll('.over .name, .over .on-link, .over .pin')].map(n => [n.textContent, n.getBoundingClientRect()]);
  return words.flatMap(([a, p], i) => words.slice(i + 1).filter(([, q]) => p.x < q.right && q.x < p.right && p.y < q.bottom && q.y < p.bottom).map(([b]) => [a, b]));
}"""
# Every line ends in the middle of the circles it belongs to, wherever these are now.
LOOSE = """() => {
  const dots = [...document.querySelectorAll('.over .node .dot')].map(d => d.getBoundingClientRect()).map(r => [r.x + r.width / 2, r.y + r.height / 2, r.width / 2]);
  return [...document.querySelectorAll('.over .wire, .over .link')].filter(w => {
    const m = w.getScreenCTM(), ends = [0, w.getTotalLength()].map(at => w.getPointAtLength(at).matrixTransform(m));
    return !ends.every(p => dots.some(([x, y, r]) => Math.hypot(p.x - x, p.y - y) < 1));
  }).length;
}"""
# How far each line goes beyond the area around its two circles, if it is more than a little.
AWAY = """() => [...document.querySelectorAll('.over .wire, .over .link')].map(w => {
  const long = w.getTotalLength(), points = Array.from({length: 101}, (_, i) => w.getPointAtLength(long * i / 100)), [a, b] = [points[0], points[100]];
  return Math.round(Math.max(...points.map(p => Math.max(Math.min(a.x, b.x) - p.x, p.x - Math.max(a.x, b.x), Math.min(a.y, b.y) - p.y, p.y - Math.max(a.y, b.y)))));
}).filter(v => v > 56)"""
# Words that the edge of the map cuts, or that lie below its buttons.
CUT = """() => { const m = document.querySelector('.ground').getBoundingClientRect();
  return [...document.querySelectorAll('.over .name, .over .on-link')].filter(n => { const r = n.getBoundingClientRect();
    return r.right > m.x && r.x < m.right && r.bottom > m.y && r.y < m.bottom && (r.x < m.x || r.right > m.right || r.y < m.y || r.bottom > m.bottom)
      || [...document.querySelectorAll('.ground-tools button')].some(b => { const q = b.getBoundingClientRect(); return r.x < q.right && q.x < r.right && r.y < q.bottom && q.y < r.bottom; }); }).map(n => n.textContent); }"""
PINCH = """async ([from, to]) => {
  const box = document.querySelector('.ground'), r = box.getBoundingClientRect(), x = r.x + r.width / 2, y = r.y + r.height / 2;
  const at = d => [-1, 1].map((side, id) => new Touch({identifier: id, target: box, clientX: x + side * d, clientY: y}));
  const send = (kind, touches) => box.dispatchEvent(new TouchEvent(kind, {touches, targetTouches: touches, changedTouches: touches, bubbles: true, cancelable: true}));
  send('touchstart', at(from));
  for (let i = 1; i <= 8; i++) { send('touchmove', at(from + (to - from) * i / 8)); await new Promise(requestAnimationFrame); }
  window.middle = true;
  await new Promise(done => { window.go = done; });
  send('touchend', []);
}"""


class Satellite(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open_page, tearDown, sent = base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent
    node, THROUGH = staticmethod(test_browser_one_lamp.NetworkMap.node), test_browser_one_lamp.NetworkMap.THROUGH.replace("far(c, points[0])", "far(c, points[0]) + c.r").replace("far(c, points[steps])", "far(c, points[steps]) + c.r")

    def home(self, **more):
        path = pathlib.Path(self.newer).with_name("park.json")
        path.write_text(json.dumps(park(**more)), encoding="utf-8")
        self.serve(path)

    def open(self, kind="satellite", how="good", **more):
        def prepare(page):
            self.service = Service(page)
            self.service.how = how
            page.add_init_script(f"if (parent === window && !localStorage.getItem('lampui-map-photo')) localStorage.setItem('lampui-map-photo', '{kind}')")
        page = self.open_page("#/map", prepare=prepare, **more)
        if kind == "satellite":
            self.ready(page)
        return page

    @staticmethod
    def ready(page):
        page.wait_for_function("() => document.querySelector('.over') && !document.querySelector('.leaflet-zoom-anim')")

    @staticmethod
    def middle(page):
        box = page.locator(".ground").bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def zoom(self, page, name, times=1):
        for _ in range(times):
            page.get_by_role("button", name=name).click()
            page.wait_for_timeout(400)
            self.ready(page)

    def test_off_until_the_user_turns_it_on(self):
        self.home(source=None, places={})
        page = self.open(kind="no")
        page.get_by_role("button", name="Satellite or street map", exact=True).click()
        expect(page.get_by_text("The map pictures come from U.S. Geological Survey. That service learns your internet address and where your home is, because the map opens there.")).to_be_visible()
        page.wait_for_timeout(500)
        self.assertEqual((self.service.asked, [u for _, u, _ in self.requests if "leaflet" in u or "frame" in u]), ([], []))
        page.get_by_label("Address").fill(OWN["url"])
        page.get_by_label("Whose pictures these are").fill(OWN["credit"])
        page.get_by_label("Whose pictures these are").press("Tab")
        expect(page.get_by_text("The map pictures come from tiles.example. That service learns")).to_be_visible()
        page.get_by_role("button", name="Turn on").last.click()
        self.ready(page)
        expect(page.get_by_text("Made-up pictures")).to_be_visible()                          # whose pictures, on the map
        expect(page.locator(".ground img")).not_to_have_count(0)
        page.wait_for_function("() => [...document.querySelectorAll('.ground img')].every(i => i.complete && i.naturalWidth)")
        page.get_by_role("button", name="Done").click()
        page.get_by_role("button", name="Turn off").click()                                    # nothing is placed, so there is nothing to ask
        expect(page.get_by_role("button", name="Turn on")).to_have_count(3)
        expect(page.locator("iframe")).to_have_count(0)
        asked = len(self.service.asked)
        page.wait_for_timeout(500)
        self.assertEqual(len(self.service.asked), asked)

    def test_what_the_service_gets_to_know(self):
        self.home()
        page = self.open()
        page.wait_for_function("() => document.querySelector('.ground img')?.naturalWidth")
        self.assertTrue(self.service.asked and all(type(a) is tuple for a in self.service.asked))
        self.assertEqual(page.locator("iframe").get_attribute("sandbox"), "allow-scripts")
        for head in self.service.heads:
            self.assertEqual(head.get("origin"), "null")                                       # not where Home Assistant is
            self.assertFalse({"referer", "cookie", "authorization"} & set(head))
        # The page itself can't ask anybody, nor can the frame ask somebody else.
        for frame, address in ((page.main_frame, SERVICE + "/1/1/1.png"), (page.frames[1], "https://other.example/1/1/1.png")):
            self.assertEqual(frame.evaluate("a => fetch(a).then(() => 'reached', () => 'blocked')", address), "blocked")
        self.assertNotIn("https://other.example/1/1/1.png", self.service.asked)
        self.assertTrue(self.problems and all("Content Security Policy" in p or "violates" in p for p in self.problems), self.problems)
        self.problems = []

    def test_panning_and_zooming(self):
        self.home()
        page = self.open(width=1280)
        before, (x, y) = page.evaluate(DOTS), self.middle(page)
        self.assertEqual(len(before), 17)
        page.mouse.move(x, y + 90)
        page.mouse.down()
        page.mouse.move(x - 100, y + 40, steps=6)
        during = page.evaluate(DOTS)
        self.assertEqual(page.evaluate(LOOSE), 0)
        page.wait_for_timeout(300)                                                             # it does not slide on
        page.mouse.up()
        for name, (a, b, r) in during.items():
            self.assertAlmostEqual(a, before[name][0] - 100, delta=1.5)
            self.assertAlmostEqual(b, before[name][1] - 50, delta=1.5)
        expect(page.locator(".sheet")).to_have_count(0)
        page.wait_for_timeout(300)
        first = page.evaluate(DOTS)
        page.mouse.move(x, y)
        page.mouse.wheel(0, -120)
        page.wait_for_timeout(700)
        self.ready(page)
        closer = page.evaluate(DOTS)
        for name, (a, b, r) in closer.items():                                                 # what is under the mouse stays there, the circles keep their size
            self.assertAlmostEqual(a, x + 2 * (first[name][0] - x), delta=2)
            self.assertAlmostEqual(b, y + 2 * (first[name][1] - y), delta=2)
            self.assertAlmostEqual(r, first[name][2], delta=.1)
        self.assertEqual(page.evaluate(LOOSE), 0)
        self.zoom(page, "Zoom out", 2)
        farther = page.evaluate(DOTS)
        self.assertAlmostEqual(farther["Pond"][0] - farther["Garage"][0], (first["Pond"][0] - first["Garage"][0]) / 2, delta=2)
        page.get_by_role("button", name="Show everything").click()
        page.wait_for_timeout(700)
        self.assertEqual({k: [round(v) for v in d] for k, d in page.evaluate(DOTS).items()}, {k: [round(v) for v in d] for k, d in before.items()})
        page.locator(".ground").focus()
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(500)
        self.assertLess(page.evaluate(DOTS)["Pond"][0], before["Pond"][0] - 50)

    def test_pinching(self):
        """The lines stay at the lamps and the circles keep their size while the fingers move, too."""
        self.home()
        page = self.open(touch=True)
        before = page.evaluate(DOTS)
        page.evaluate(f"v => {{ ({PINCH})(v); }}", [60, 105])
        page.wait_for_function("() => window.middle")
        now = page.evaluate(DOTS)
        far = [(d["Pond"][0] - d["Garage"][0]) for d in (before, now)]
        self.assertGreater(far[1] / far[0], 1.4)
        for name, (_, _, r) in now.items():
            self.assertAlmostEqual(r, before[name][2], delta=.3)
        self.assertEqual(page.evaluate(LOOSE), 0)
        page.evaluate("window.go()")
        page.wait_for_timeout(700)
        self.ready(page)
        self.assertEqual(page.evaluate(LOOSE), 0)
        after = page.evaluate(DOTS)
        self.assertAlmostEqual((after["Pond"][0] - after["Garage"][0]) / far[0], 2, delta=.1)
        self.assertGreater(page.locator(".ground").evaluate("n => getComputedStyle(n).touchAction === 'none'"), 0)

    def test_the_same_as_on_the_other_views(self):
        self.home(pins=[(HOUSE, 9)])
        page = self.open(width=1280)
        self.assertEqual((page.locator(".over .wire").count(), page.locator(".over .link").count(), page.locator(".over .pin").count(), page.locator(".over .cross").count()), (18, 1, 1, 1))
        self.assertEqual(page.evaluate(OVER), [])
        self.node(page, "Terrace").click()
        expect(page.get_by_role("region", name="Terrace").get_by_role("heading", level=3)).to_have_text(["Garden shed bridge", "House bridge"])
        page.keyboard.press("Escape")
        expect(page.locator(".sheet")).to_have_count(0)
        page.mouse.click(*page.locator(".over .line", has=page.locator("title", has_text="Pond, Garden shed bridge")).locator(".reach").evaluate(
            "w => { const p = w.getPointAtLength(w.getTotalLength() / 2).matrixTransform(w.getScreenCTM()); return [p.x, p.y]; }"))
        expect(page.get_by_role("region", name="Pond")).to_be_visible()
        page.get_by_role("button", name="Close").click()
        page.get_by_role("button", name="Garage", exact=True).click()
        expect(page.locator(".over .hub")).to_have_count(1)
        self.assertEqual(len(page.evaluate(DOTS)), 4)
        page.get_by_role("button", name="Measure now").click()
        page.get_by_role("dialog").get_by_role("button", name="Ask each lamp once").click()
        expect(page.get_by_text("Question 1 of 3")).to_be_visible()
        page.get_by_role("button", name="Stop", exact=True).click()
        page.get_by_role("button", name="Diagram").click()
        expect(page.locator(".ground")).to_have_count(0)
        page.get_by_role("button", name="Map", exact=True).click()
        self.ready(page)
        self.assertEqual(page.evaluate(LOOSE), 0)

    def test_openstreetmap(self):
        self.home(source=None, places={})
        page = self.open(kind="no", width=320)
        page.get_by_role("button", name="Satellite or street map").click()
        expect(page.get_by_text("It also learns the address at which you open Home Assistant: its rules ask for that.")).to_have_count(1)      # the other service doesn't
        for typed, count in (("https://tiles.example/{z}/{x}/{y}", 1), ("https://A.tile.openstreetmap.org/{z}/{x}/{y}.png", 2)):
            page.get_by_label("Address").fill(typed)
            expect(page.get_by_text("It also learns the address at which you open Home Assistant: its rules ask for that.")).to_have_count(count)
        self.home(source={"preset": "osm"})
        page = self.open(width=320, how="flat")                                              # a field or the sea has one color
        page.wait_for_function("() => document.querySelector('.ground img')?.naturalWidth")
        expect(page.get_by_role("button", name="Street map")).to_be_visible()
        expect(page.get_by_role("heading", name="Street map")).to_be_visible()
        expect(page.get_by_text("It also learns the address at which you open Home Assistant")).to_be_visible()
        expect(page.get_by_text("has no picture of this area")).to_have_count(0)
        self.assertIsNone(page.locator("iframe").get_attribute("sandbox"))
        credit = page.get_by_role("link", name="\u00a9 OpenStreetMap contributors")
        expect(credit).to_have_attribute("href", "https://www.openstreetmap.org/copyright")
        self.assertTrue(self.service.asked)
        for url, head in zip(self.service.asked, self.service.heads):
            self.assertRegex(url, r"^https://tile\.openstreetmap\.org/\d+/\d+/\d+\.png$")
            self.assertEqual(head.get("referer"), page.evaluate("location.origin + '/'"))          # the server, never the page
            self.assertFalse({"cookie", "authorization"} & set(head))
        ratio, text = page.evaluate(base.CONTRAST)
        self.assertGreaterEqual(ratio, 4.5, text)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)

    def test_fits_and_can_be_read(self):
        self.home()
        for scheme in ("dark", "light"):
            for width in (320, 390, 1400):
                with self.subTest(scheme=scheme, width=width):
                    page = self.open(width=width, scheme=scheme)
                    for name in (None, "Place lamps", "Done", "Other map service"):
                        if name:
                            page.get_by_role("button", name=name).click()
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
                        ratio, text = page.evaluate(base.CONTRAST)
                        self.assertGreaterEqual(ratio, 4.5, text)
                        self.assertEqual(page.evaluate(SMALL), [])
                    page.context.close()

    def test_a_crowd_at_several_zoom_levels(self):
        for count, seed in ((30, 1), (60, 2)):
            self.home(lamps=crowd(count, False, seed), places=scattered(count, seed))
            for width in (390, 1280):
                page = self.open(width=width)
                self.zoom(page, "Zoom out")
                close = []
                for level in range(5):
                    with self.subTest(count=count, width=width, level=level):
                        self.assertEqual([page.evaluate(what) for what in (AWAY, CUT, OVER, LOOSE)], [[], [], [], 0])
                        dots = list(page.evaluate(DOTS).values())
                        self.assertEqual(len(dots), count + 3)
                        close.append(sum((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 < (a[2] + b[2]) ** 2 for i, a in enumerate(dots) for b in dots[:i]))
                        if level == 4:
                            self.assertEqual(page.evaluate(self.THROUGH), [])
                    self.zoom(page, "Zoom in")
                self.assertGreater(close[0], 3 * close[-1])                                    # they come apart
                page.context.close()

    def test_lamps_close_together(self):
        """No line leaves the home and comes back, however much the circles lie on each other. No name is cut."""
        for places in (METERS, {k: (x / 4, y / 4) for k, (x, y) in METERS.items()}):
            self.home(places=places)
            page = self.open(width=412)
            self.zoom(page, "Zoom out", 3)
            for level in range(7):
                with self.subTest(level=level, close=places is not METERS):
                    self.assertEqual([page.evaluate(what) for what in (AWAY, CUT, OVER, LOOSE)], [[], [], [], 0])
                self.zoom(page, "Zoom in")
            page.locator(".ground").focus()
            for key in ("ArrowRight", "ArrowDown", "ArrowDown", "ArrowRight"):
                page.keyboard.press(key)
                page.wait_for_timeout(500)
                self.assertEqual([page.evaluate(what) for what in (AWAY, CUT, OVER, LOOSE)], [[], [], [], 0])
            page.context.close()

    def test_closer_than_the_pictures(self):
        """Beyond the sharpest level the last ones are enlarged."""
        self.home()
        page = self.open()
        self.zoom(page, "Zoom in", 5)
        page.wait_for_function("() => [...document.querySelectorAll('.ground img')].some(i => i.naturalWidth && i.getBoundingClientRect().width > 1000)")
        self.assertEqual(max(z for z, _, _ in self.service.asked), 19)

    def test_bridges_first(self):
        self.home(places={})
        page = self.open()
        expect(page.get_by_role("heading", name="Place your bridges")).to_be_visible()
        expect(page.locator(".waiting .node")).to_have_count(3)                                # the lamps come later
        expect(page.get_by_text("Where your home is comes from your Home Assistant settings.")).to_be_visible()
        self.assertGreaterEqual(min(z for z, _, _ in self.service.asked), 19)                  # it starts at the home, close
        x, y = self.middle(page)
        for i, name in enumerate(("House bridge", "Garden shed bridge", "Garage")):
            expect(page.get_by_text(f"Tap where {name} is. {i} of 3 placed.")).to_be_visible()
            self.assertEqual(self.middle(page), (x, y))                                        # the map stays under the finger
            page.mouse.click(x - 80 + 60 * i, y)
            page.wait_for_timeout(400)                                                         # or two taps are one double tap
        expect(page.get_by_role("heading", name="Place your lamps")).to_be_visible()
        expect(page.locator(".waiting .node")).to_have_count(14)
        sent = self.sent("map/spot")
        self.assertEqual([(d["thing"], d["moved"]) for d in sent], [(b, False) for b in BRIDGES])
        self.assertAlmostEqual(sent[1]["spot"]["lat"], PARK[0], delta=2e-5)
        self.assertAlmostEqual((sent[2]["spot"]["lon"] - sent[0]["spot"]["lon"]) * 84_430, 120 * .226, delta=1)          # meters: 120 pixels at zoom 19
        expect(page.get_by_text("Tap where Bedroom is. 0 of 14 placed.")).to_be_visible()
        page.get_by_role("button", name="Skip").click()
        expect(page.get_by_text("Tap where Carport is. 0 of 14 placed.")).to_be_visible()
        self.node(page, "Pond").dispatch_event("keydown", {"key": "Enter"})
        expect(page.get_by_text("Tap where Pond is.")).to_be_visible()
        page.get_by_role("button", name="Done").click()
        expect(page.get_by_role("heading", name="Place your")).to_have_count(0)

    def test_dragging(self):
        self.home(places={k: v for k, v in METERS.items() if k != (GARDEN, 8)})
        page = self.open(width=1280, height=1000)
        page.get_by_role("button", name="Place lamps").click()
        self.assertEqual(page.locator(".over .wire").count(), 0)
        x, y = self.middle(page)

        def drag(name, to):
            box = None
            while not box:                                                                     # none while the page is drawn again
                box = self.node(page, name).locator(".dot").bounding_box()
            page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.mouse.move(*to, steps=5)
            page.mouse.up()
            page.wait_for_timeout(300)
        before = page.evaluate(DOTS)
        self.node(page, "Pond").scroll_into_view_if_needed()
        x, y = self.middle(page)
        drag("Pond", (x + 40, y + 200))                                                        # from below the map onto it
        self.assertEqual(self.sent("map/spot")[-1]["thing"], named(GARDEN, 8))
        dots = page.evaluate(DOTS)
        x, y = self.middle(page)                                                               # the page became shorter and scrolled
        self.assertAlmostEqual(dots["Pond"][0], x + 40, delta=2)
        self.assertAlmostEqual(dots["Pond"][1], y + 200, delta=2)
        self.assertAlmostEqual(dots["Terrace"][0], before["Terrace"][0], delta=1)              # the map stayed where it was
        drag("Terrace", (x, y + 150))
        self.assertAlmostEqual(page.evaluate(DOTS)["Terrace"][0], x, delta=2)
        count = len(self.sent("map/spot"))
        drag("Terrace", (5, y))                                                                # beside the map
        self.assertEqual(len(self.sent("map/spot")), count)
        self.assertAlmostEqual(page.evaluate(DOTS)["Terrace"][0], x, delta=2)
        node = self.node(page, "Stairs")
        node.focus()
        for _ in range(3):
            page.keyboard.press("ArrowLeft")
        expect(node).to_be_focused()
        page.wait_for_timeout(1600)
        self.assertEqual(len(self.sent("map/spot")), count + 1)
        page.get_by_role("button", name="Take it off the map").click()
        expect(page.locator(".waiting .node")).to_have_count(1)

    def test_a_placed_bridge_that_moves(self):
        self.home()
        page = self.open(width=1280, height=1000)

        def drag():
            box = self.node(page, "Garden shed bridge").locator(".dot").bounding_box()
            page.mouse.move(box["x"] + 24, box["y"] + 24)
            page.mouse.down()
            page.mouse.move(box["x"] + 24, box["y"] + 74, steps=5)
            page.mouse.up()
            return page.get_by_role("dialog", name="Did you move the bridge itself, or only correct the map?")
        page.get_by_role("button", name="Place lamps").click()
        before = page.evaluate(DOTS)["Garden shed bridge"]
        drag().get_by_role("button", name="Cancel").click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        page.wait_for_timeout(200)
        self.assertEqual((page.evaluate(DOTS)["Garden shed bridge"], self.sent("map/spot")), (before, []))
        drag().get_by_role("button", name="I only corrected the map").click()
        page.wait_for_timeout(300)
        page.get_by_role("button", name="Done").click()
        self.assertEqual(page.locator(".over .wire.old").count(), 0)
        page.get_by_role("button", name="Place lamps").click()
        drag().get_by_role("button", name="I moved Garden shed bridge").click()
        page.wait_for_timeout(300)
        page.get_by_role("button", name="Done").click()
        self.assertEqual([d["moved"] for d in self.sent("map/spot")], [False, True])
        self.assertEqual(page.locator(".over .wire.old").count(), 7)
        self.node(page, "Pond").click()
        expect(page.get_by_text("These numbers are from before the bridge was moved.")).to_be_visible()

    def test_a_placed_bridge_and_the_arrow_keys(self):
        """One question, when the user goes on to something else, however long the pauses are. Escape keeps the new place."""
        self.home()
        page = self.open(width=1280, height=1000)
        page.get_by_role("button", name="Place lamps").click()
        question = page.get_by_role("dialog", name="Did you move the bridge itself, or only correct the map?")

        def step():
            node = self.node(page, "Garden shed bridge")
            node.focus()
            start = page.evaluate(DOTS)["Garden shed bridge"][0]
            for _ in range(3):
                page.keyboard.press("ArrowLeft")
                page.wait_for_timeout(1400)
                expect(question).to_have_count(0)
            expect(node).to_be_focused()
            self.assertAlmostEqual(page.evaluate(DOTS)["Garden shed bridge"][0], start - 18, delta=1)
        count = len(self.sent("map/spot"))
        step()
        self.assertEqual(len(self.sent("map/spot")), count)
        page.keyboard.press("Tab")
        question.get_by_role("button", name="I moved Garden shed bridge").click()
        page.wait_for_timeout(300)
        step()
        at = page.evaluate(DOTS)["Garden shed bridge"][0]
        page.get_by_role("button", name="Done").click()
        expect(question).to_be_visible()
        page.keyboard.press("Escape")
        expect(page.get_by_text("Saved as a correction of the map.")).to_be_visible()
        self.assertAlmostEqual(page.evaluate(DOTS)["Garden shed bridge"][0], at, delta=1)
        self.assertEqual([d["moved"] for d in self.sent("map/spot")[count:]], [True, False])

    def test_too_far_away_to_place(self):
        self.home(places={}, zone=None)
        page = self.open()
        expect(page.get_by_text("Home Assistant doesn't say where your home is.")).to_be_visible()
        page.mouse.click(*self.middle(page))
        expect(page.get_by_text("Zoom in first, until you see your house.")).to_be_visible()
        self.node(page, "House bridge").dispatch_event("keydown", {"key": "ArrowLeft"})
        page.wait_for_timeout(1500)
        self.assertEqual(self.sent("map/spot"), [])

    def test_the_map_stays_under_the_finger_without_a_home(self):
        self.home(places={}, zone=None)
        page = self.open()
        self.zoom(page, "Zoom in", 14)
        at = self.middle(page)
        page.mouse.click(at[0] - 60, at[1] - 40)
        expect(page.get_by_text("1 of 3 placed.")).to_be_visible()
        self.assertEqual(self.middle(page), at)
        expect(page.get_by_text("Home Assistant doesn't say where your home is.")).to_be_visible()

    def test_no_pictures(self):
        self.home()
        for how, text in (("away", "No pictures come from tiles.example."), ("none", "tiles.example has no picture of this area."), ("flat", "tiles.example has no picture of this area.")):
            with self.subTest(how):
                page = self.open(how=how)
                expect(page.get_by_text(text)).to_be_visible()
                self.node(page, "Driveway").click()                                            # the lamps are still there
                expect(page.get_by_role("region", name="Driveway")).to_be_visible()
                page.keyboard.press("Escape")
                if how == "away":
                    self.service.how = "good"
                    page.get_by_role("button", name="Try again").click()
                    expect(page.get_by_text(text)).to_have_count(0)
                    page.wait_for_function("() => document.querySelector('.ground img')?.naturalWidth")
                self.problems = [p for p in self.problems if "Failed to load resource" not in p]
                self.assertEqual(self.problems, [])
                page.context.close()

    def test_turning_it_off(self):
        self.home()
        page = self.open()
        page.get_by_role("button", name="Turn off").click()
        page.get_by_role("dialog").get_by_role("button", name="Keep the places").click()
        expect(page.get_by_role("button", name="Turn on")).to_have_count(3)
        page.get_by_label("Address").fill("http" + OWN["url"][5:])
        page.get_by_label("Whose pictures these are").fill("Me")
        page.get_by_role("button", name="Turn on").last.click()
        expect(page.get_by_text("The address has to start with https://.")).to_be_visible()
        page.get_by_label("Address").fill(OWN["url"])
        page.get_by_role("button", name="Turn on").last.click()
        self.ready(page)
        self.assertEqual(len(page.evaluate(DOTS)), 17)
        page.get_by_role("button", name="Turn off").click()
        page.get_by_role("dialog").get_by_role("button", name="Forget the places, too").click()
        expect(page.get_by_role("button", name="Turn on")).to_have_count(3)
        self.assertEqual([(d["source"], d["forget"]) for d in self.sent("map/source") if not d["source"]], [(None, False), (None, True)])
        self.problems = [p for p in self.problems if "400" not in p]

    def test_beside_a_picture(self):
        """All three views, each with its own places."""
        self.home()
        page = self.open(kind="no")
        test_browser_one_lamp.NetworkMap.choose(page, property_picture.photo(self.browser))
        page.get_by_role("button", name="Done").click()
        chips = page.get_by_role("group", name="Kind of map").get_by_role("button")
        expect(chips).to_have_text(["On my picture", "Diagram", "Map"])
        expect(chips.first).to_have_attribute("aria-pressed", "true")
        chips.last.click()
        self.ready(page)
        self.assertEqual(len(page.evaluate(DOTS)), 17)
        page.reload()
        self.ready(page)
        expect(chips.last).to_have_attribute("aria-pressed", "true")
        self.assertEqual(spot(0, 0), {"lat": PARK[0], "lon": PARK[1]})


if __name__ == "__main__":
    unittest.main()
