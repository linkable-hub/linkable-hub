# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The page in a real browser, with made-up lamps. Needs Playwright for Python and its Chromium; CHROMIUM may name another one."""
import contextlib
import http.client
import http.server
import io
import json
import os
import pathlib
import re
import socket
import subprocess
import tempfile
import threading
import time
import unittest

from playwright.sync_api import Error, expect, sync_playwright

from newer import newer

HERE = pathlib.Path(__file__).resolve().parent
ADDON = HERE.parent.parent / "addon"
PREFIX = "/api/hassio_ingress/made-up"
PAGES = {"lights": "#/lights", "groups": "#/groups", "effects": "#/effects", "lamp": "#/lamp/light.oak_1", "unknown lamp": "#/lamp/light.switch_lamp", "group": "#/lamp/light.all_oaks",
         "warm": "#/lamp/light.porch", "html": "#/lamp/light.evil", "shows": "#/shows", "order": "#/order", "bridges": "#/bridges", "bridge": "#/bridge/dev-north",
         "networks": "#/networks", "import": "#/import", "pair": "#/pair"}
EXPORT = json.dumps({"Ctrlkey": "1234abcd", "Group": [{"groupId": 0, "groupName": "All"}, {"groupId": 2, "groupName": "Path"}], "BleDv": [
    {"addr": 1, "name": "Oak 1", "type": 43169, "did": "2aad00000009", "groupId": 2}, {"addr": 3, "name": "Porch", "type": 43050, "did": "2aad00000002"},
    {"addr": 4, "name": "<b>Gate</b> with a name that is longer than the page is wide", "type": 49999}, {"addr": 9, "name": "Pump", "type": 44181}]})

# The lowest contrast of any text on the page, with the text it belongs to.
CONTRAST = """() => {
  const canvas = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const read = c => { canvas.clearRect(0,0,1,1); canvas.fillStyle = c; canvas.fillRect(0,0,1,1); const d = canvas.getImageData(0,0,1,1).data; return [d[0],d[1],d[2],d[3]/255]; };
  const over = (a, b) => [0,1,2].map(i => a[i]*a[3] + b[i]*(1-a[3])).concat(1);
  const lum = c => [.2126,.7152,.0722].reduce((s,w,i) => { const v=c[i]/255; return s + w*(v<=.04045 ? v/12.92 : ((v+.055)/1.055)**2.4); }, 0);
  const under = n => { const own = read(getComputedStyle(n).backgroundColor); return own[3] === 1 || !n.parentElement ? own : over(own, under(n.parentElement)); };
  let worst = [99, ''];
  for (const n of document.querySelectorAll('body *')) {
    if (![...n.childNodes].some(c => c.nodeType === 3 && c.data.trim()) || !n.getClientRects().length) continue;
    if (n.closest('button:disabled, .hidden, [aria-disabled=true]') || getComputedStyle(n).visibility === 'hidden') continue;
    const bg = under(n), a = lum(over(read(getComputedStyle(n).color), bg)), b = lum(bg);
    const ratio = (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
    if (ratio < worst[0]) worst = [ratio, n.textContent.trim().slice(0,40)];
  }
  return worst;
}"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def steadily(action):
    """What a locator does at once fails while the page is drawn again: the element was found, and is gone. A click tries again by itself; this does it for the others."""
    end = time.monotonic() + 8
    while True:
        try:
            found = action()
            if found is not None or time.monotonic() > end:
                return found
        except Error as err:
            if "not attached" not in str(err) or time.monotonic() > end:
                raise
        time.sleep(0.05)


def into_view(locator):
    steadily(lambda: locator.scroll_into_view_if_needed() or True)


def box_of(locator):
    return steadily(locator.bounding_box)


class Prefix(http.server.BaseHTTPRequestHandler):
    """Puts the page under a path of its own, like Home Assistant's ingress."""
    target = 0

    def do_GET(self):
        self.pass_on(None)

    def do_POST(self):
        self.pass_on(self.rfile.read(int(self.headers["Content-Length"])))

    def pass_on(self, body):
        if not self.path.startswith(PREFIX + "/"):
            self.send_error(404)
            return
        out = http.client.HTTPConnection("127.0.0.1", self.target)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "connection")}
        out.request(self.command, self.path.removeprefix(PREFIX), body, headers)
        answer = out.getresponse()
        data = answer.read()
        out.close()
        self.send_response(answer.status)
        for name, value in answer.getheaders():
            if name.lower() not in ("content-length", "date", "server"):
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:       # the page was closed
            pass

    def log_message(self, *_):
        pass


class Proxy(http.server.ThreadingHTTPServer):
    request_queue_size = 128          # the usual 5 is few for a browser that loads all files of the page at once


class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.proxy = Proxy(("127.0.0.1", 0), Prefix)
        threading.Thread(target=cls.proxy.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.proxy.server_close)
        cls.addClassCleanup(cls.proxy.shutdown)
        cls.url = f"http://127.0.0.1:{cls.proxy.server_port}{PREFIX}/"
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.newer = pathlib.Path(folder.name) / "newer.json"
        cls.newer.write_text(json.dumps(newer(json.loads((HERE / "fixture.json").read_text(encoding="utf-8")))), encoding="utf-8")
        cls.play = sync_playwright().start()
        cls.addClassCleanup(cls.play.stop)
        cls.browser = cls.play.chromium.launch(executable_path=os.environ.get("CHROMIUM") or None)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        """Every test starts with the same lamps."""
        self.serve(HERE / "fixture.json")

    def serve(self, fixture, prefix="garden"):
        port = free_port()
        server = subprocess.Popen([os.environ.get("ADDON_PYTHON", "python3"), "-m", "lampui", "--fixture", str(fixture),
                                       "--show-prefix", prefix, "--port", str(port)], cwd=ADDON, stderr=subprocess.DEVNULL)
        self.addCleanup(server.wait)
        self.addCleanup(server.terminate)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                break
            except OSError:
                time.sleep(0.1)
        Prefix.target = port

    def open(self, where="#/lights", width=412, height=915, scheme="dark", view=None, touch=False, prepare=None, timeout=8000):
        context = self.browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme, has_touch=touch)
        close = context.close

        def leave():
            """A test that answers the page's requests itself may be in the middle of one. Its error would end in the next test."""
            try:
                for some in (*context.pages, *(context,) * bool(context.pages)):          # without pages it is closed already
                    some.unroute_all(behavior="ignoreErrors")
            finally:
                close()
        context.close = leave
        self.addCleanup(context.close)
        page = context.new_page()
        page.set_default_timeout(8000)
        # Chromium drops what it is loading, also from this computer, when a network interface comes or goes: a container that starts is enough.
        # The page then loads itself again (index.html), so only the message is left out here. run() prints it if the test fails.
        self.problems = []
        self.requests = []
        page.on("console", self.message)
        page.on("pageerror", lambda e: self.problems.append(str(e)))
        page.on("request", lambda r: self.requests.append((r.method, r.url, r.post_data)))
        if view:
            page.add_init_script(f"localStorage.setItem('lampui-view', '{view}')")
        if prepare:
            prepare(page)
        page.goto(self.url + where)
        try:
            page.wait_for_selector("main .card, main table, main .empty", timeout=timeout)
        except Error as err:
            raise AssertionError(f"No page after {len(self.requests)} requests, messages {self.problems}") from err
        return page

    def message(self, m):
        if "ERR_NETWORK_CHANGED" in m.text:
            self.network_changed.append(f"{m.text} {(m.location or {}).get('url', '')}")
        elif m.type in ("error", "warning"):
            self.problems.append(m.text)

    def run(self, result=None):
        """Prints what the browser dropped because the network changed, if the test fails: that may be the reason."""
        self.problems, self.network_changed, result = [], [], result if result is not None else self.defaultTestResult()
        bad = len(result.failures) + len(result.errors)
        unittest.TestCase.run(self, result)
        if len(result.failures) + len(result.errors) > bad:
            for line in self.network_changed:
                print(f"{unittest.TestCase.id(self)}: {line}", flush=True)
        return result

    def tearDown(self):
        self.assertEqual(self.problems, [])

    def sent(self, path):
        return [json.loads(d) for m, u, d in self.requests if m == "POST" and u.endswith("/api/" + path)]

    def dropped(self, name, times, more=None):
        """Opens the page while this file gets lost so many times."""
        def prepare(page):
            page.route(f"**/{name}", lambda route: route.abort("connectionreset"), times=times)
            if more:
                more(page)
        page = self.open(prepare=prepare, timeout=20000)
        self.assertEqual({re.sub(r".*(ERR_\w+).*", r"\1", p) for p in self.problems}, {"ERR_CONNECTION_RESET"} if self.problems else set())
        self.problems = []
        expect(page.locator(".bottom")).to_have_css("position", "sticky", timeout=20000)     # with its style; the page may take that long to try again
        self.assertEqual(len([u for _, u, _ in self.requests if u.endswith("/" + name)]), times + 1)
        page.wait_for_function("sessionStorage.getItem('lampui-tries') === null")       # the next time it does not wait longer than now
        return page

    def test_a_changed_network_is_printed_when_a_test_fails(self):
        class Message:
            type, text, location = "error", "Failed to load resource: net::ERR_NETWORK_CHANGED", {"url": "http://127.0.0.1/app.js"}

        class Made(Browser):
            setUp, problems = unittest.TestCase.setUp, ()
            tearDown = unittest.TestCase.tearDown

            def fails(self):
                self.message(Message)
                self.fail("on purpose")

            def is_fine(self):
                self.message(Message)
        for name, printed in (("fails", f"{Made.__qualname__}.fails: {Message.text} http://127.0.0.1/app.js"), ("is_fine", "")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                result = Made(name).run(unittest.TestResult())
            self.assertEqual(len(result.failures), int(bool(printed)))
            self.assertTrue(out.getvalue().strip().endswith(printed) and bool(out.getvalue()) == bool(printed), out.getvalue())

    def test_a_lost_file_does_not_stop_the_page(self):
        for name in ("app.js", "text.js", "style.css"):
            with self.subTest(name):
                self.dropped(name, 1).context.close()

    def test_a_file_lost_three_times(self):
        began = time.monotonic()
        self.dropped("app.js", 3)
        self.assertGreater(time.monotonic() - began, 6)                                 # it waits longer each time: 1, 2 and 4 seconds

    def test_a_lost_file_and_then_no_add_on(self):
        """It does not leave the page before the add-on answers: the browser's own error page would stay."""
        away = []

        def more(page):
            page.route(self.url, lambda route: (away.append(1), route.abort("connectionreset")) if route.request.resource_type == "fetch" and not away
                       else route.continue_())
        self.dropped("text.js", 1, more)
        self.assertEqual(away, [1])

    def test_no_sideways_scrolling_and_contrast(self):
        for scheme in ("dark", "light"):
            for width in (412, 360, 320, 840, 1400):
                for name, where in PAGES.items():
                    for view in ("compact", "normal", "roomy", "table") if name == "lights" else (None,):
                        with self.subTest(scheme=scheme, width=width, page=name, view=view):
                            page = self.open(where, width=width, scheme=scheme, view=view)
                            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
                            ratio, text = page.evaluate(CONTRAST)
                            self.assertGreaterEqual(ratio, 4.5, text)
                            self.assertEqual(self.problems, [])
                            page.context.close()

    def test_name_with_html_is_text(self):
        for where, view in (("#/lights", "normal"), ("#/lights", "table"), ("#/lamp/light.evil", None), ("#/order", None)):
            page = self.open(where, view=view, width=1280)
            expect(page.get_by_text("<img src=x onerror=window.pwned=1><b>Gate</b>").first).to_be_visible()
            self.assertEqual(page.locator("img, main h1 b, .name b, .stick b").count(), 0)
            self.assertIsNone(page.evaluate("window.pwned ?? null"))

    def test_on_and_off(self):
        page = self.open(view="normal")
        row = page.locator(".lamp", has=page.get_by_role("link", name="Oak 10", exact=True))
        row.get_by_role("button", name="Oak 10: On").click()
        expect(row).to_contain_text("On, 100%")
        row.get_by_role("button", name="Oak 10: Off").click()
        expect(row.locator(".line b").first).to_have_text("Off")
        self.assertEqual(self.sent("light"), [{"lamps": ["light.oak_10"], "change": {"on": v}} for v in (True, False)])
        expect(page.get_by_role("button", name="Hedge: On")).to_be_disabled()

    def test_search_filter_sort(self):
        page = self.open(view="normal")
        names = page.locator(".lamp .name")
        self.assertLess([*names.all_inner_texts()].index("Oak 2"), [*names.all_inner_texts()].index("Oak 10"))
        page.get_by_role("button", name="Search").click()
        page.keyboard.type("oak 1", delay=60)
        expect(names).to_have_count(2)
        page.get_by_role("searchbox").fill("nothing like it")
        expect(page.get_by_text("No match")).to_be_visible()
        page.get_by_role("searchbox").fill("")
        page.get_by_role("button", name="Off", exact=True).click()
        self.assertEqual(sorted(names.all_inner_texts()), ["Oak 10", "Porch"])
        page.get_by_role("button", name="Off", exact=True).click()
        page.get_by_role("button", name="Area", exact=True).click()
        page.get_by_role("dialog").get_by_role("button", name="Driveway").click()
        expect(names).to_have_count(2)
        page.get_by_role("button", name="Driveway").click()
        page.get_by_role("dialog").get_by_role("button", name="All areas").click()
        page.get_by_role("button", name="Sort: Name").click()
        page.get_by_role("dialog").get_by_role("button", name="State").click()
        self.assertEqual(names.first.inner_text(), "Oak 1")

    def test_select_several(self):
        page = self.open(view="normal")
        page.get_by_role("button", name="Select lamps").click()
        page.get_by_role("button", name="Select all").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("8 selected")        # without the group
        page.get_by_role("button", name="Select none").click()
        page.get_by_text("Oak 1", exact=True).click()
        page.get_by_role("checkbox", name="Select Oak 2").check()
        page.get_by_role("button", name="Color").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("2 lamps")
        page.get_by_role("button", name="Green").click()
        expect(page.get_by_role("status")).to_contain_text("Sent to 2 lights.")
        self.assertEqual(self.sent("light"), [{"lamps": ["light.oak_1", "light.oak_2"], "change": {"on": True, "color": {"rgb": [0, 255, 0]}}}])
        page.get_by_role("link", name="Back").click()
        page.keyboard.press("Escape")
        expect(page.get_by_role("heading", level=1)).to_have_text("Lights")

    def test_table(self):
        page = self.open(width=1280)
        expect(page.get_by_role("table")).to_be_visible()                               # the default on a wide screen
        page.get_by_role("button", name="Number", exact=True).click()
        expect(page.locator("th[aria-sort=ascending]")).to_have_text("Number")
        page.get_by_role("button", name="Number", exact=True).click()
        expect(page.locator("th[aria-sort=descending]")).to_have_text("Number")
        page.get_by_role("checkbox", name="Select Oak 1", exact=True).check()
        expect(page.get_by_role("heading", level=1)).to_have_text("1 selected")

    def test_no_table_on_a_phone(self):
        for width, there in ((412, False), (699, False), (701, True)):
            page = self.open(view="table", width=width)                                 # chosen earlier, in a wider window
            expect(page.get_by_role("table")).to_have_count(int(there))
            page.get_by_role("button", name="View: ").click()
            view = page.get_by_role("dialog", name="View")
            expect(view.get_by_role("button", name="Compact")).to_be_visible()
            expect(view.get_by_role("button", name="Table")).to_have_count(int(there))
            page.context.close()
        expect(self.open(width=412).locator(".lamp").first).to_be_visible()             # cards without a choice

    def test_lamp_page(self):
        page = self.open("#/lamp/light.oak_1")
        main = page.locator("main")
        expect(main.get_by_text("10 of 10 questions")).to_have_count(0)                 # behind the arrow
        for bridge in page.get_by_role("button", name=re.compile("^Details of ")).all():
            bridge.click()
        for text in ("Color and white", "43169", "1.2", "10 of 10 questions", "6 of 10 questions", "-52 dBm", "-60 to -49 dBm", "Strong", "Weak"):
            expect(main.get_by_text(text).first).to_be_visible()
        page.get_by_role("button", name="25%").click()
        expect(main).to_contain_text("On, 25%")
        slider = page.get_by_role("slider", name="Brightness")
        slider.focus()
        for _ in range(5):
            page.keyboard.press("ArrowRight")
        expect(main).to_contain_text("On, 30%")
        self.assertEqual([c["change"].get("brightness") for c in self.sent("light")], [64, 77])      # one command for five steps
        page.get_by_role("button", name="Blue").click()
        expect(page.get_by_role("button", name="Blue")).to_have_attribute("aria-pressed", "true")
        page.get_by_role("button", name="White light").click()
        expect(main).to_contain_text("On, 30%, White")
        page.get_by_role("button", name="0%", exact=True).click()
        self.assertEqual(self.sent("light")[-1]["change"], {"on": False})
        page.get_by_role("button", name="Ask lamp", exact=True).click()
        expect(main).to_contain_text("Asking the lamp…")

    def change_elsewhere(self, page, lamp, brightness):
        page.evaluate("([lamp, brightness]) => fetch('api/light', {method: 'POST', headers: {'Content-Type': 'application/json', "
                      "'X-Lamp-Page': '1'}, body: JSON.stringify({lamps: [lamp], change: {on: true, brightness}})})", [lamp, brightness])

    def test_slider_back_to_where_it_was(self):
        """No change event comes then. The page must go on showing what is new."""
        for end, new in (("mouse", 10), ("cancel", 20), ("blur", 30)):
            page = self.open("#/lamp/light.oak_1")
            slider = page.get_by_role("slider", name="Brightness")
            slider.evaluate("n => n.scrollIntoView({block: 'center'})")
            slider.evaluate("n => { window.changes = 0; n.addEventListener('change', () => window.changes++); }")
            start, box = int(slider.input_value()), box_of(slider)
            y = box["y"] + box["height"] / 2
            if end == "mouse":
                x = box["x"] + 12 + (box["width"] - 24) * start / 100                       # 12: about half the knob
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x + (60 if start < 50 else -60), y, steps=4)
                self.assertNotEqual(int(slider.input_value()), start)
                for step in range(-20, 21):
                    page.mouse.move(x + step, y)
                    if int(slider.input_value()) == start:
                        break
                self.assertEqual(int(slider.input_value()), start)
                page.mouse.up()
            else:
                slider.evaluate("(n, end) => { n.focus(); n.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true})); n.value = 90; "
                                "n.dispatchEvent(new Event('input')); if (end === 'blur') n.blur(); "
                                "else n.dispatchEvent(new PointerEvent('pointercancel', {bubbles: true})); }", end)
            self.assertEqual(page.evaluate("window.changes"), 0)
            self.change_elsewhere(page, "light.oak_1", round(new * 2.55))
            expect(page.locator("main")).to_contain_text(f"On, {new}%")
            self.assertEqual(slider.input_value(), str(new))
            self.assertEqual(len(self.sent("light")), 1)                                 # only the one from elsewhere
            page.context.close()

    def held(self, page, path):
        """Keeps requests from arriving. Returns what lets them go."""
        waiting, hold = [], [True]
        page.route(f"**/api/{path}", lambda route: waiting.append(route) if hold else route.continue_())

        def go():
            hold.clear()                  # the route itself stays: taking it away makes requests hang now and then
            for route in waiting:
                try:
                    route.continue_()
                except Error:             # the page gave it up
                    pass
            page.wait_for_timeout(1500)
        return go

    def test_stop_overtakes(self):
        """What was asked for before Stop does not start after it: not the show whose request hangs, nor the one behind it."""
        page = self.open("#/shows")
        go = self.held(page, "shows/play")
        page.get_by_role("button", name="Play Garden show: Breathing").click()
        page.get_by_role("button", name="Play Garden show: Sparkle").click()
        page.wait_for_timeout(1000)                                                     # a double tap on Play does not stop it
        with page.expect_response("**/api/shows/stop") as answer:
            page.get_by_role("button", name="Stop Garden show: Breathing").click()      # it can be stopped although it did not start yet
        self.assertEqual(answer.value.status, 200)
        expect(page.get_by_role("status")).to_have_text("Stopped.")                     # now: it goes away after 5 s
        go()
        self.assertEqual(len(self.sent("shows/play")), 1)
        expect(page.locator(".playing")).to_have_count(0)
        page.wait_for_timeout(1000)
        page.get_by_role("button", name="Play Garden show: Sparkle").click()             # asked for afterwards
        expect(page.locator(".playing")).to_contain_text("Sparkle")
        self.problems = [p for p in self.problems if "ERR_ABORTED" not in p]

    def test_the_toast_is_not_in_the_way_of_stop(self):
        for width, height in ((412, 915), (1280, 800)):
            page = self.open("#/shows", width=width, height=height)
            page.get_by_role("button", name="Play Garden show: Breathing").click()
            toast = page.get_by_role("status")
            expect(toast).to_have_text("Sent.")
            expect(page.locator(".playing")).to_have_count(1)                           # drawn anew after the toast came
            page.wait_for_timeout(1000)                                                 # Stop is where Play was
            box, over = box_of(page.get_by_role("button", name="Stop Garden show: Breathing")), box_of(toast)
            spot = over["x"] + over["width"] / 2, over["y"] + over["height"] / 2
            self.assertNotEqual(page.evaluate("([x, y]) => document.elementFromPoint(x, y).id", spot), "toast")
            page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
            expect(toast).to_have_text("Stopped.")
            self.assertEqual(len(self.sent("shows/stop")), 1)
            page.context.close()

    def test_stop_says_at_once_that_it_heard(self):
        page = self.open("#/shows")
        go = self.held(page, "shows/stop")
        page.get_by_role("button", name="Stop all", exact=True).click()
        expect(page.get_by_role("status")).to_have_text("Stopping…")
        go()
        expect(page.get_by_role("status")).to_have_text("Stopped.")

    def test_stop_drops_a_show_that_waits_for_another_request(self):
        page = self.open("#/lights", view="normal")
        go = self.held(page, "light")
        page.get_by_role("button", name="Oak 10: On").click()
        page.get_by_role("link", name="Shows").click()
        page.get_by_role("button", name="Play Garden show: Breathing").click()
        expect(page.locator(".playing")).to_contain_text("Starting…")
        page.wait_for_timeout(1000)
        with page.expect_response("**/api/shows/stop"):
            page.get_by_role("button", name="Stop Garden show: Breathing").click()
        go()
        self.assertEqual([u.rpartition("/api/")[2] for m, u, _ in self.requests if m == "POST"], ["light", "shows/stop"])
        expect(page.locator(".playing")).to_have_count(0)

    def late_state(self, page, which):
        """Keeps back the first answer about the state for which which(url, answer) is true. Returns the list it comes into, with its route."""
        late = []

        def handle(route):
            if late:
                route.continue_()
                return
            answer = route.fetch()                # as it is now, so that it is old when it arrives
            if which(route.request.url, answer.json()):
                late.extend((route, answer))
            else:
                route.fulfill(response=answer)
        page.route("**/api/state?*", handle)
        return late

    def test_a_command_does_not_wait_for_the_state(self):
        page = self.open("#/shows")
        late = self.late_state(page, lambda url, answer: url.endswith("have="))                 # asked for after a command
        with page.expect_response("**/api/shows/play"):
            page.get_by_role("button", name="Play Garden show: Breathing").click()
        while len(late) < 2:
            page.wait_for_timeout(50)
        with page.expect_response("**/api/shows/play", timeout=3000) as answer:         # it took 10 s
            page.get_by_role("button", name="Play Garden show: Sparkle").click()
        self.assertEqual(answer.value.status, 200)
        expect(page.locator(".playing")).to_contain_text("Sparkle", timeout=3000)
        self.assertIn("Breathing", late[1].text())
        late[0].fulfill(response=late[1])                                               # old news
        page.wait_for_timeout(500)
        expect(page.locator(".playing")).to_contain_text("Sparkle")
        expect(page.locator(".playing")).to_have_count(1)

    def test_a_late_state_changes_nothing(self):
        for lost, old, new in ((False, 10, 20), (True, 30, 40)):                        # the lamp keeps its state between the two
            with self.subTest(lost=lost):
                page = self.open("#/lamp/light.oak_1")
                late = self.late_state(page, lambda url, answer: answer.get("view"))
                self.change_elsewhere(page, "light.oak_1", round(old * 2.55))
                while len(late) < 2:
                    page.wait_for_timeout(50)                                           # the answer with the old state
                self.change_elsewhere(page, "light.oak_1", round(new * 2.55))
                expect(page.locator("main")).to_contain_text(f"On, {new}%")
                late[0].abort() if lost else late[0].fulfill(response=late[1])
                for _ in range(10):
                    page.wait_for_timeout(50)
                    self.assertIn(f"On, {new}%", page.locator("main").inner_text())
                    self.assertEqual(page.get_by_text("The app does not answer").count(), 0)
                self.problems = [p for p in self.problems if "ERR_FAILED" not in p]
                page.context.close()

    def offers(self, text, name=None):
        """The same lamps, with a bridge that says this about new lamps. name: for both bridges."""
        raw = json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))
        for device in raw["devices"][:2]:
            device["name_by_user"] = name or device["name_by_user"]
        raw["entities"].append({"entity_id": "sensor.offers", "original_name": "FastCon pairing offers", "name": None, "device_id": "dev-north", "area_id": None,
                                "platform": "esphome", "disabled_by": None})
        raw["states"].append({**raw["states"][0], "entity_id": "sensor.offers", "state": text, "attributes": {"friendly_name": "FastCon pairing offers"}})
        for action in ("pairing_mode", "offer_accept", "offer_ignore"):
            raw["esphome_services"][f"ble_bridge_north_fastcon_{action}"] = {"fields": {}}
        older = text.startswith(("auto", "timed:auto"))
        raw["esphome_services"]["ble_bridge_north_fastcon_pairing_mode"]["fields"] = {"mode": {}, "minutes" if older else "seconds": {}}
        path = self.newer.parent / "offers.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(path)

    def test_offers_without_a_number_or_a_known_reason(self):
        self.offers("ask|0,2aad00000001,43169,-61,paired,;0,2aad00000002,43050,-70,pairing,;7,2aad00000003,43050,-70,ask,constructor;"
                    "8,2aad00000004,43050,-70,ask,weak;")
        page = self.open("#/bridges")
        cards = page.locator(".offer")
        expect(cards.locator("h2")).to_have_text(["A lamp is paired", "Pairing a lamp", "New lamp found", "New lamp found"])
        expect(cards.nth(2).locator("p")).to_have_count(1)                              # no reason that it does not know
        expect(cards.nth(3)).to_contain_text("Weak signal")

    def test_a_long_bridge_name_without_spaces(self):
        self.offers("ask|7,2aad00000001,43169,-61,ask,;8,2aad00000002,43050,-70,paired,no_slot;", "Bridge" * 25)
        for width in (320, 412, 1400):
            for name, where in PAGES.items():
                with self.subTest(width=width, page=name):
                    page = self.open(where, width=width)
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
                    page.context.close()

    def test_a_button_stays_while_it_is_pressed(self):
        for how in ("mouse", "key"):
            page = self.open("#/shows")
            stop = page.get_by_role("button", name="Stop all", exact=True)
            node = stop.element_handle()
            if how == "mouse":
                stop.hover()
                page.mouse.down()
            else:
                stop.focus()
                page.keyboard.down("Space")
            self.change_elsewhere(page, "light.oak_1", 30)
            for _ in range(2):                                                          # the second one has the news for sure
                page.wait_for_event("requestfinished", lambda r: "/api/state" in r.url)
            page.wait_for_timeout(200)
            self.assertTrue(node.evaluate("n => n.isConnected"), how)
            with page.expect_response("**/api/shows/stop"):
                page.mouse.up() if how == "mouse" else page.keyboard.up("Space")
            page.wait_for_function("n => !n.isConnected", arg=node)                     # and now the news are drawn
            page.context.close()

    def test_a_lost_finger_does_not_stop_the_page(self):
        for end, wait, new in (("window.dispatchEvent(new Event('blur'))", 5000, 10), ("0", 14000, 20)):
            page = self.open("#/lamp/light.oak_1")
            page.evaluate("document.body.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true, pointerId: 7}))")
            self.change_elsewhere(page, "light.oak_1", round(new * 2.55))
            page.wait_for_timeout(2500)
            expect(page.locator("main")).not_to_contain_text(f"On, {new}%")
            page.evaluate(end)
            expect(page.locator("main")).to_contain_text(f"On, {new}%", timeout=wait)
            page.context.close()

    def test_leaving_in_the_middle_of_a_drag(self):
        page = self.open("#/order", height=420)
        box = box_of(page.locator(".handle").nth(0))
        page.mouse.move(box["x"] + 20, box["y"] + 20)
        page.mouse.down()
        page.mouse.move(box["x"] + 20, 410, steps=4)
        page.wait_for_function("scrollY > 0")
        page.evaluate("location.hash = '#/lights'")
        page.wait_for_selector(".lamp")
        page.wait_for_timeout(100)
        self.assertGreater(page.evaluate("document.documentElement.scrollHeight - innerHeight"), 200)     # there is room to scroll
        at = page.evaluate("scrollY")
        page.wait_for_timeout(400)
        self.assertEqual(page.evaluate("scrollY"), at)
        page.mouse.up()
        self.assertEqual(self.sent("order"), [])

    def test_number_is_typed_by_the_user(self):
        page = self.open("#/lamp/light.step")
        expect(page.get_by_role("button", name="Set lamp number")).to_be_visible()
        expect(page.locator("main")).to_contain_text("Set its number below first.")
        expect(page.get_by_role("button", name="Ask lamp")).to_have_count(0)
        page.get_by_role("button", name="Set lamp number").click()
        page.get_by_role("spinbutton").fill("44")
        page.get_by_role("button", name="Save").click()
        expect(page.get_by_role("button", name="Ask lamp")).to_be_enabled()
        page.goto(self.url + "#/lamp/light.switch_lamp")                                # at the same bridge
        expect(page.get_by_role("heading", level=1)).to_have_text("Relay lamp")
        page.get_by_role("button", name="Set lamp number").click()
        page.get_by_role("spinbutton").fill("44")
        page.keyboard.press("Enter")
        expect(page.get_by_role("status")).to_have_text("Another lamp has this number.")
        self.problems = [p for p in self.problems if "400" not in p]                    # the browser notes the refused request

    @staticmethod
    def signs(show):
        """What its buttons do. They have no words of their own."""
        return [b.get_attribute("title") for b in show.get_by_role("button").all()]

    def test_a_strip_shows_what_a_show_looks_like(self):
        self.serve(self.newer, "")
        page = self.open("#/shows", width=320)
        for name in ("Main show", "Rainbows", "Roll the Dice"):
            show = page.locator(".show", has=page.get_by_role("heading", name=name))
            expect(show.locator(".film > span")).to_have_count(8)
            play, film = box_of(show.get_by_role("button")), box_of(show.locator(".film"))
            self.assertGreaterEqual(film["y"], play["y"] + play["height"])                 # a row of its own
            self.assertGreater(film["width"], 250)
            self.assertTrue(all("gradient" in v for v in show.locator(".film > span").evaluate_all("all => all.map(n => getComputedStyle(n).backgroundImage)")))
        expect(page.locator(".show p").filter(has_text=re.compile(r"(\S+\s+){3}"))).to_have_count(0)     # no sentences
        self.altered(page, lambda view: view["shows"].append({**view["shows"][0], "id": "script.mine", "key": "constructor", "name": "Mine"}))
        expect(page.locator(".show", has_text="Mine")).to_be_visible()
        expect(page.locator(".show", has_text="Mine").locator(".film")).to_have_count(0)      # one that the app does not know

    def test_shows(self):
        page = self.open("#/shows")
        page.get_by_role("button", name="Play Garden show: Breathing").click()
        show = page.locator(".show", has_text="Breathing")
        expect(show).to_contain_text("0:02 / 0:30")                     # it counts
        expect(show.get_by_role("progressbar")).to_have_count(1)
        self.assertEqual(self.signs(show), ["Stop"])        # a script cannot be paused
        expect(page.get_by_role("button", name="Stop all", exact=True)).to_have_count(0)    # the one for shows that nobody sees
        show.get_by_role("button").click()
        expect(page.locator(".playing")).to_have_count(0)
        self.assertEqual(self.signs(show), ["Play"])
        expect(page.get_by_role("button", name="Stop all", exact=True)).to_be_visible()
        expect(page.locator(".show", has_text="Sparkle")).not_to_contain_text("not known")

    def test_pause_and_resume(self):
        self.serve(self.newer, "")
        for width in (320, 412, 1280):
            page = self.open("#/shows", width=width)
            show = page.locator(".show", has_text="Roll the Dice")
            expect(show).to_contain_text("1:04")
            expect(page.locator(".show", has_text="Chase").last).to_contain_text("Until stopped")
            expect(page.get_by_role("button", name="Play Rainbows")).to_be_visible()
            self.assertNotIn("ength", page.locator("main").inner_text())
            page.get_by_role("button", name="Play Roll the Dice").click()
            expect(show).to_contain_text(re.compile("0:0[1-4] / 1:04"))
            self.assertEqual(self.signs(show), ["Pause", "Stop"])
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
            page.wait_for_timeout(1000)
            page.get_by_role("button", name="Pause Roll the Dice").click()
            expect(show).to_contain_text("Paused 0:0")
            self.assertEqual(self.signs(show), ["Resume", "Stop"])
            held = show.inner_text()
            page.wait_for_timeout(2500)
            self.assertEqual(show.inner_text(), held)
            page.get_by_role("button", name="Resume Roll the Dice").click()
            expect(show.get_by_role("button", name="Pause")).to_be_visible()
            page.get_by_role("button", name="Stop Roll the Dice").click()
            expect(page.locator(".playing")).to_have_count(0)
            page.context.close()

    def test_a_double_tap_does_not_undo_itself(self):
        paths = {"play": "shows/play", "stop": "shows/stop", "pause": "shows/pause", "resume": "shows/resume"}
        for raw, prefix, name in ((HERE / "fixture.json", "garden", "Garden show: Breathing"), (self.newer, "", "Roll the Dice")):
            self.serve(raw, prefix)
            for gap in (120, 300, 700):
                page = self.open("#/shows")
                for what in ("play", "pause", "resume", "stop") if prefix == "" else ("play", "stop"):
                    button = page.get_by_role("button", name=f"{what.capitalize()} {name}")
                    expect(button).to_be_visible()
                    page.wait_for_timeout(1100)
                    button.evaluate("n => n.scrollIntoView({block: 'center'})")
                    box = box_of(button)
                    spot = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
                    before = len(self.requests)
                    page.mouse.click(*spot)
                    page.wait_for_timeout(gap)
                    page.mouse.click(*spot)
                    page.wait_for_timeout(600)
                    sent = {u.rpartition("/api/")[2] for m, u, _ in self.requests[before:] if m == "POST"}
                    self.assertEqual(sent, {paths[what]}, (name, gap))
                page.context.close()

    def test_a_show_that_the_bridge_tells_late_or_never(self):
        self.serve(self.newer, "")
        page = self.open("#/shows")
        page.route("**/api/shows/play", lambda route: route.fulfill(json={"done": 1}))  # the bridge refuses, which nobody hears
        page.get_by_role("button", name="Play Roll the Dice").click()
        show = page.locator(".show", has_text="Roll the Dice")
        page.wait_for_timeout(4000)
        expect(show).to_contain_text("Starting…")
        expect(show.get_by_role("button", name="Stop")).to_be_visible()
        expect(page.get_by_role("status")).to_have_text("The bridge did not confirm the show.")
        expect(show.get_by_role("button", name="Play")).to_be_visible()
        page.wait_for_timeout(1000)
        page.get_by_role("button", name="Play Roll the Dice").click()                   # Stop ends the waiting
        page.wait_for_timeout(1000)
        expect(show).to_contain_text("Starting…")
        show.get_by_role("button", name="Stop").click()
        expect(page.locator(".playing")).to_have_count(0)
        page.wait_for_timeout(1000)
        page.get_by_role("button", name="Play Chase", exact=True).click()                           # the next show of the same bridge takes its place
        page.get_by_role("button", name="Play Roll the Dice").click()
        expect(page.locator(".playing h2")).to_have_text(["Roll the Dice"])
        page.get_by_role("button", name="Play Breathing").click()                       # of another player: both are starting
        expect(page.locator(".playing .end").first).to_have_text("Stop all")
        page.unroute("**/api/shows/play")
        page.wait_for_timeout(1000)
        page.locator(".playing .end").first.click()
        expect(page.locator(".playing")).to_have_count(0)
        page.wait_for_timeout(1000)
        page.evaluate("window.said = []; new MutationObserver(() => said.push(document.getElementById('toast').textContent)).observe(document.getElementById('toast'), {childList: true, subtree: true, characterData: true})")
        page.get_by_role("button", name="Play Roll the Dice").click()                   # one that starts as it should: no such message
        page.wait_for_timeout(7000)
        self.assertNotIn("The bridge did not confirm", " ".join(page.evaluate("said")))
        self.assertIn("Sent.", page.evaluate("said"))

    def test_stop_says_when_it_ends_more_than_one(self):
        self.serve(self.newer, "")
        page = self.open("#/shows")
        page.get_by_role("button", name="Play Roll the Dice").click()
        expect(page.locator(".playing").get_by_role("button", name="Stop")).to_have_attribute("title", "Stop")
        page.get_by_role("button", name="Play Breathing").click()
        expect(page.locator(".playing")).to_have_count(2)
        expect(page.locator(".playing .end")).to_have_text(["Stop all", "Stop all"])
        page.wait_for_timeout(1000)
        page.locator(".playing .end").first.click()
        expect(page.locator(".playing")).to_have_count(0)

    def test_order(self):
        page = self.open("#/order")
        expect(page.get_by_text("Shows don't use this order yet.")).to_be_visible()
        names = page.locator(".order .name")
        first, second, third = names.all_inner_texts()[:3]
        down = page.get_by_role("button", name=f"Move {first} down")
        down.focus()
        page.keyboard.press("Enter")
        self.assertEqual(names.all_inner_texts()[:2], [second, first])
        self.assertIn(first, page.evaluate("document.activeElement.getAttribute('aria-label')"))      # the focus moves along
        page.wait_for_timeout(300)
        a, b = box_of(page.locator(".handle").nth(0)), box_of(page.locator(".order li").nth(2))
        page.mouse.move(a["x"] + 20, a["y"] + 20)
        page.mouse.down()
        page.mouse.move(a["x"] + 20, b["y"] + b["height"] - 4, steps=8)
        page.mouse.up()
        self.assertEqual(names.all_inner_texts()[:3], [first, third, second])
        page.wait_for_timeout(300)
        page.reload()
        self.assertEqual(names.all_inner_texts()[:3] if names.first.wait_for() is None else None, [first, third, second])
        page.get_by_role("button", name="Back to the order by name").click()
        expect(names.first).to_have_text(first)

    def test_bridges(self):
        page = self.open("#/bridges")
        north = page.locator(".bridge", has_text="North bridge").first
        expect(north.locator(".line")).to_have_text(re.compile(r"^Online\d+ lightsWi-Fi StrongLink Medium$"))
        expect(north.get_by_text("Online", exact=True)).to_have_count(1)                   # for screen readers; the green dot says it to the others
        expect(north.get_by_text("2026.12.2")).to_have_count(0)
        expect(north.get_by_role("button")).to_have_count(0)                               # nothing unfolds: the whole card is the link
        box = box_of(north)
        page.mouse.click(box["x"] + box["width"] - 20, box["y"] + box["height"] - 6)
        expect(page.get_by_role("heading", level=1)).to_have_text("North bridge")
        expect(page.get_by_role("heading", level=1)).to_be_focused()
        more = page.get_by_role("button", name="Show the details")
        for shown in (1, 0):
            more.click()
            expect(more).to_have_attribute("aria-expanded", "true" if shown else "false")
            for text in ("-58 dBm", "-71 dBm", "2026.12.2", "Built on", "1,200 sent, 1,188 received"):
                expect(page.get_by_text(text)).to_have_count(shown)
        page.get_by_role("link", name="Back").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Bridges")

    def test_the_settings_of_a_bridge(self):
        page = self.open("#/bridge/dev-north")
        row = lambda name: page.locator(".settings .rows > div", has=page.locator("dt", has_text=re.compile(f"^{name}$")))
        name, title = page.get_by_role("dialog").get_by_role("textbox", name="Name"), page.get_by_role("heading", level=1)
        for typed, shown in (("  Shed bridge ", "Shed bridge"), ("", "BLE Bridge North")):      # an empty one: the name it came with
            page.get_by_role("button", name="Set name").click()
            expect(name).to_have_attribute("placeholder", "BLE Bridge North")
            name.fill(typed)
            name.press("Enter")
            expect(title).to_have_text(shown)
            expect(row("Name")).to_contain_text(shown)
        self.assertEqual(self.sent("bridges/name"), [{"bridge": "dev-north", "name": "Shed bridge"}, {"bridge": "dev-north", "name": None}])
        page.get_by_role("button", name="Set name").click()
        page.get_by_role("dialog").get_by_role("button", name="Save").click()                   # nothing was changed
        self.assertEqual(len(self.sent("bridges/name")), 2)
        expect(row("Area")).to_contain_text("Shed")
        page.get_by_role("button", name="Set area").click()
        page.get_by_role("dialog").get_by_role("button", name="No area").click()
        expect(row("Area")).to_contain_text("No area")
        self.assertEqual(self.sent("bridges/area"), [{"bridge": "dev-north", "area": None}])
        expect(row("New lamps")).to_have_count(0)                                               # this firmware has no such setting

    def test_the_restart_of_a_bridge(self):
        page = self.open("#/bridge/dev-north")
        restart = page.locator("main").get_by_role("button", name="Restart")
        restart.click()
        dialog = page.get_by_role("dialog", name="Restart North bridge?")
        dialog.locator("[aria-disabled]").wait_for(state="detached")
        dialog.get_by_role("button", name="Cancel").click()
        self.assertEqual(self.sent("bridges/restart"), [])
        restart.click()
        dialog.locator("[aria-disabled]").wait_for(state="detached")
        dialog.get_by_role("button", name="Restart").click()
        expect(page.locator("#toast")).to_have_text("North bridge restarts.")
        self.assertEqual(self.sent("bridges/restart"), [{"bridge": "dev-north"}])
        self.altered(page, lambda view: view["installs"]["dev-north"].update(problem="A light show is running. Stop it first."))
        expect(restart).to_be_disabled()
        expect(page.get_by_text("A light show is running. Stop it first.")).to_be_visible()
        self.altered(page, lambda view: [b.update(online=False) for b in view["bridges"]])
        expect(page.locator(".settings").get_by_text("Offline")).to_be_visible()
        expect(restart).to_be_disabled()
        page.goto(self.url + "#/bridge/dev-south")                                              # it has no such button
        expect(page.get_by_role("heading", level=1)).to_have_text("BLE Bridge South")
        expect(restart).to_have_count(0)

    def test_from_a_bridge_to_its_lights_and_back(self):
        self.serve(self.newer)
        page = self.open("#/bridge/dev-north")
        page.get_by_role("link", name="BLE Bridge South").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("BLE Bridge South")
        page.get_by_role("link", name="Hedge").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Hedge")
        page.get_by_role("link", name="Back").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("BLE Bridge South")
        page.goto(self.url + "#/bridge/dev-north")
        expect(page.get_by_role("link", name="All oaks")).to_have_count(0)                      # many: behind the arrow
        page.get_by_role("button", name="Show the lights").click()
        page.get_by_role("link", name="All oaks").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("All oaks")
        page.get_by_role("link", name="Back").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("North bridge")
        page.goto(self.url + "#/bridge/gone")
        expect(page.get_by_text("This bridge is gone")).to_be_visible()

    def test_the_firmware_of_a_bridge(self):
        self.serve(self.newer)
        page = self.open("#/bridge/dev-north")
        card = page.locator(".firmware")
        expect(card.get_by_text("Up to date")).to_be_visible()
        expect(page.get_by_text(re.compile("Update|Install firmware|available"))).to_have_count(0)
        card.get_by_role("link", name="Install from file").click()
        expect(page.get_by_role("heading", name="From a file")).to_be_visible()
        expect(page.get_by_text("Newest")).to_have_count(0)
        expect(page.get_by_role("heading", name="With ESPHome Device Builder")).to_have_count(0)
        page.get_by_role("link", name="Back").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("North bridge")
        page.goto(self.url + "#/bridge/dev-south")
        expect(card.get_by_text("Up to date")).to_have_count(0)
        expect(card.get_by_role("link", name="Install from file")).to_have_count(0)
        card.get_by_role("link", name="Update").click()
        expect(page.get_by_role("heading", name="With ESPHome Device Builder")).to_be_visible()

    def test_a_bridge_with_an_unknown_firmware_version(self):
        raw = json.loads(self.newer.read_text(encoding="utf-8"))
        told = [s for s in raw["states"] if s["attributes"].get("friendly_name", "").endswith("LinkaBLE firmware")]
        self.assertTrue(told)
        for state in told:
            state["state"] = "unknown"
        path = self.newer.parent / "unknown.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(path)
        page = self.open("#/bridge/dev-north")
        card = page.locator(".firmware")
        expect(card).to_contain_text("Not known yet")
        expect(card.get_by_text("Up to date")).to_have_count(0)
        expect(card.get_by_role("link", name="Update")).to_have_count(0)
        expect(card.get_by_role("link", name="Install from file")).to_be_visible()

    def test_new_lamps_in_the_settings_of_a_bridge(self):
        self.offers("ask|")
        page = self.open("#/bridge/dev-north")
        expect(page.locator(".settings .rows > div", has_text="New lamps")).to_contain_text("Ask first")
        page.get_by_role("button", name="Set new lamps").click()
        page.get_by_role("dialog", name="Pair new lamps").get_by_role("button", name="Never").click()
        expect(page.locator(".settings")).to_contain_text("Never")
        self.assertEqual(self.sent("offer/mode"), [{"bridge": "dev-north", "mode": "never"}])

    def test_automatic_pairing_of_new_lamps(self):
        self.offers("never|")
        page = self.open("#/bridge/dev-north", width=360)
        row = page.locator(".settings .rows > div", has_text="New lamps")
        page.get_by_role("button", name="Set new lamps").click()
        options = page.get_by_role("dialog", name="Pair new lamps").locator(".option")
        expect(options).to_have_text(["Never", "Ask first", "AutomaticFor 5 minutes"])
        options.nth(2).click()
        expect(row).to_contain_text("Automatic5 min left, then “Never”")
        page.reload()
        expect(row).to_contain_text("5 min left, then “Never”")                         # the add-on knows when it was
        self.assertEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
        if os.environ.get("SHOTS"):
            page.screenshot(path=pathlib.Path(os.environ["SHOTS"]) / "offers-automatic.png")
        row.get_by_role("button", name="Start again").click()
        expect(row).to_contain_text("5 min left")
        row.get_by_role("button", name="Stop").click()
        expect(row.locator("dd")).to_have_text("Never")
        self.assertEqual([s["mode"] for s in self.sent("offer/mode")], ["auto", "auto", "never"])

    def test_stop_goes_back_to_what_comes_after_it(self):
        """Also if that is automatic without an end, of older firmware: then it asks first."""
        for says in ("timed:ask|", "timed:auto|"):
            with self.subTest(says):
                self.offers(says)
                page = self.open("#/bridge/dev-north")
                page.get_by_role("button", name="Stop", exact=True).click()
                expect(page.locator(".settings .rows > div", has_text="New lamps").locator("dd")).to_have_text("Ask first")
                self.assertEqual(self.sent("offer/mode")[-1]["mode"], "ask")

    def test_automatic_pairing_that_was_not_started_here(self):
        self.offers("timed:ask|")
        page = self.open("#/bridge/dev-north")
        expect(page.locator(".settings")).to_contain_text("Automatic5 min at most, then “Ask first”")
        self.offers("auto|")                                                            # older firmware, without an end
        page = self.open("#/bridge/dev-north")
        row = page.locator(".settings .rows > div", has_text="New lamps")
        expect(row.locator("dd")).to_have_text("Automatic, no end")
        page.get_by_role("button", name="Set new lamps").click()
        expect(page.locator(".option[aria-pressed=true]")).to_have_count(0)
        page.locator(".option", has_text="Automatic").click()
        expect(row).to_contain_text("5 min left, then “Ask first”")

    def test_the_bluetooth_of_the_computer(self):
        page = self.open("#/bridge/dev-north")
        self.altered(page, lambda view: [(b.update(bluetooth=True, firmware=None, restart=False, link=None), view["installs"].pop(b["id"], None)) for b in view["bridges"]])
        expect(page.get_by_text("Bluetooth of the Home Assistant computer")).to_be_visible()
        expect(page.get_by_role("button", name="Set area")).to_be_visible()
        for role, name in (("button", "Set name"), ("button", "Restart"), ("heading", "Firmware"), ("link", "Install from file")):
            expect(page.get_by_role(role, name=name)).to_have_count(0)

    def test_what_a_bridge_needs(self):
        says = {"dev-north": {"version": "0.2.0-beta.1", "newest": "0.2.0", "state": "update", "waiting": [{"kind": "key", "text": "New key: flash this bridge", "href": "#/networks"},
                {"kind": "lamp", "text": "Gate has no light", "href": None}, {"kind": "lamp", "text": "Shed has no light", "href": None}]},
                "dev-south": {"version": None, "newest": "0.2.0", "state": "unknown", "waiting": []}}

        def firmware(view):
            for b in view["bridges"]:
                b["firmware"] = says.get(b["id"])
        page = self.open("#/bridges")
        self.altered(page, firmware)
        north, others = page.locator(".bridge", has_text="North bridge").first, page.locator(".bridge").filter(has_not_text="North bridge")
        expect(north.locator(".todo")).to_have_text(["New key: flash this bridge", "Gate has no light", "Shed has no light", "Firmware 0.2.0 is availableUpdate"])
        marks = north.locator(".todo").evaluate_all("all => all.map(e => e.dataset.k)")
        self.assertEqual(len(set(marks)), 4, marks)
        expect(others.locator(".line", has_text="Wi-Fi")).to_have_count(0)                  # what nobody knows is no news
        north.get_by_role("link", name="North bridge").click()
        expect(page.locator(".todo")).to_have_text(["New key: flash this bridge", "Gate has no light", "Shed has no light"])       # the update is further below
        expect(page.locator(".firmware .rows > div")).to_have_text(["Version0.2.0-beta.1", "Available0.2.0"])
        page.get_by_role("link", name="New key: flash this bridge").click()
        expect(page.get_by_role("heading", name="Networks")).to_be_visible()

    def test_a_bridge_in_trouble(self):
        def trouble(view):
            north = next(b for b in view["bridges"] if b["id"] == "dev-north")
            north.update(online=False, wifi=None, actions=None, freeActions=["north_bridge"], firmware={"version": "9" * 200, "state": "update", "waiting": [{"kind": "key"}]})
            north["link"].update(up=False)
        page = self.open("#/bridges")
        self.altered(page, trouble)
        north = page.locator(".bridge", has_text="North bridge").first
        expect(north.get_by_text("Offline", exact=True)).to_have_class("status bad")      # a clipped ".hidden" one would count as visible
        expect(north.locator(".dot")).to_have_class("dot bad")
        expect(north.locator(".line")).to_have_text(re.compile(r"^Offline\d+ lights$"))           # offline says it all
        self.altered(page, lambda view: (trouble(view), [b.update(online=True) for b in view["bridges"]]))
        expect(north.locator(".line .status.bad")).to_have_text("Link down")
        expect(north.locator("a.todo")).to_have_text(["Newer firmware is availableUpdate", "Its name in ESPHome is not known."])
        self.assertEqual(page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"), 0)
        north.get_by_role("link", name="Its name in ESPHome").click()
        page.get_by_role("button", name="Choose").click()
        expect(page.get_by_role("dialog").locator("h2, p, .option")).to_have_text(["Name in ESPHome", "Pick what “name:” says in the ESPHome configuration of North bridge.", "north-bridge"])

    def test_keyboard_only(self):
        page = self.open(view="normal")
        seen = []
        for _ in range(80):
            page.keyboard.press("Tab")
            seen.append(page.evaluate("document.activeElement.getAttribute('aria-label') || document.activeElement.textContent"))
            if seen[-1] == "Oak 1":
                break
        self.assertEqual(seen[-1], "Oak 1")
        self.assertNotEqual(page.evaluate("getComputedStyle(document.activeElement, '::after').outlineStyle"), "none")
        page.keyboard.press("Enter")
        expect(page.get_by_role("heading", level=1)).to_have_text("Oak 1")
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate("document.activeElement !== document.body"))

    def test_focus_and_text_stay_when_news_arrive(self):
        page = self.open(view="normal")
        page.get_by_role("button", name="Search").click()
        page.keyboard.type("oak")
        page.evaluate("fetch('api/light', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'}, "
                      "body: JSON.stringify({lamps: ['light.oak_2'], change: {on: true, brightness: 10}})})")
        expect(page.locator(".lamp", has_text="Oak 2")).to_contain_text("On, 4%")
        page.keyboard.type(" 2")
        self.assertEqual(page.get_by_role("searchbox").input_value(), "oak 2")

    def look(self, page):
        """What test_no_sideways_scrolling_and_contrast asks of the pages, for a step that has no address of its own."""
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
        ratio, text = page.evaluate(CONTRAST)
        self.assertGreaterEqual(ratio, 4.5, text)

    def import_lamps(self, page):
        page.get_by_role("textbox", name="Or paste BRMesh QR text").fill(EXPORT)
        page.get_by_role("button", name="Read", exact=True).click()
        expect(page.get_by_role("button", name="Save", exact=True)).to_be_visible()

    def test_import(self):
        for scheme in ("dark", "light"):
            page = self.open("#/import", width=320, scheme=scheme)
            expect(page.get_by_role("button", name="Read", exact=True)).to_be_disabled()            # nothing to read yet
            if scheme == "light":
                page.get_by_label("Choose file").set_input_files({"name": "BRMESH_BACKUP1.json", "mimeType": "text/plain", "buffer": EXPORT.encode()})
            else:
                self.import_lamps(page)
            expect(page.get_by_text("<b>Gate</b>", exact=False).first).to_be_visible()
            expect(page.get_by_text("Pump: ", exact=False)).to_be_visible()
            self.look(page)
            if scheme == "light":                # the same export again: it goes to the network that is there
                expect(page.get_by_text("3 saved already")).to_be_visible()
                continue
            page.get_by_role("textbox", name="Name of the network").fill("Garden")
            self.assertTrue(page.get_by_role("checkbox", name="Porch: number 3").is_checked())
            page.get_by_role("button", name="Save", exact=True).click()
            expect(page.get_by_text("3 new lamps. 1 light numbered.")).to_be_visible()
            page.get_by_role("button", name="Lines for ESPHome").click()
            dialog = page.get_by_role("dialog")
            self.assertIn("light_id: 4", dialog.get_by_role("textbox", name="Lines for ESPHome").input_value())
            self.assertEqual(dialog.get_by_role("textbox", name="secrets.yaml").input_value(), 'fastcon_mesh_key: "1234abcd"')
            self.look(page)
            page.get_by_role("button", name="Close").click()
            page.get_by_role("link", name="Show networks").click()
            expect(page.get_by_text("Key saved")).to_be_visible()
            self.look(page)
            self.assertEqual(page.evaluate("JSON.stringify({...localStorage, ...sessionStorage})").find("1234abcd"), -1)

    def test_pair_one_lamp(self):
        page = self.open("#/import")
        self.import_lamps(page)
        page.get_by_role("button", name="Save", exact=True).click()
        page.goto(self.url + "#/pair")
        page.get_by_role("textbox", name="Lamp number").fill("3")
        expect(page.get_by_text("In use. Try another.")).to_be_visible()
        expect(page.get_by_role("button", name="Search")).to_be_disabled()
        page.get_by_role("textbox", name="Lamp number").fill("30")
        page.get_by_role("button", name="Search").dblclick()
        page.locator(".found", has_text="0002").click()
        page.get_by_role("textbox", name="Name").press_sequentially("New porch lamp", delay=120)     # the page is drawn anew meanwhile
        self.assertEqual(page.get_by_role("textbox", name="Name").input_value(), "New porch lamp")
        self.look(page)
        page.get_by_role("button", name="Pair this lamp").click()
        dialog = page.get_by_role("dialog")
        for text in ("as number 30?", "Is it yours? Turn your lamp off and search again. If it's still listed, it isn't.", "ID ending in",
                     "If BRMesh has it, that app loses it.", "Turn the lamp off, confirm, then turn it on."):
            expect(dialog).to_contain_text(text)
        expect(dialog.get_by_role("button", name="Pair this lamp")).to_be_enabled()
        self.look(page)
        dialog.get_by_role("button", name="Cancel").click()
        self.assertEqual(self.sent("pair/join"), [])
        page.get_by_role("button", name="Pair this lamp").click()
        dialog.get_by_role("button", name="Pair this lamp").click()
        expect(dialog).to_contain_text("Saved as Porch, number 3, in Lights.")
        self.assertEqual(self.sent("pair/join"), [])
        dialog.get_by_role("button", name="Pair it anyway").click()
        expect(page.get_by_role("button", name="Stop", exact=True)).to_be_visible()
        self.look(page)
        expect(page.get_by_role("heading", name="Paired", exact=True)).to_be_visible()
        expect(page.get_by_text("flash the bridge", exact=False)).to_be_visible()
        self.look(page)
        self.assertEqual(len(self.sent("pair/search")), 1)
        self.assertEqual([(j["number"], j["again"]) for j in self.sent("pair/join")], [(30, True)])
        self.assertFalse(any("2aad00000002" in (d or "") for m, u, d in self.requests if "/pair/" in u))
        page.get_by_role("button", name="Lines for ESPHome").click()
        self.assertIn("light_id: 30", page.get_by_role("dialog").get_by_role("textbox", name="Lines for ESPHome").input_value())

    def test_stop_a_search_by_keyboard(self):
        page = self.open("#/pair", width=320, scheme="light")
        page.get_by_role("textbox", name="Name of the network").fill("Garden")
        page.get_by_role("button", name="Search").focus()
        page.keyboard.press("Enter")
        page.locator(".found").first.wait_for()
        self.look(page)
        expect(page.get_by_text("Is it yours? Turn your lamp off and search again", exact=False)).to_be_visible()
        page.get_by_role("button", name="Stop the search").focus()
        page.keyboard.press("Enter")
        expect(page.get_by_text("No lamp was changed.")).to_be_visible()
        self.assertEqual([s["state"] for s in self.sent("pair/stop")], ["searching"])         # so that a page that is behind stops nothing else
        shown, stop, warn = page.evaluate("""async () => { const {icon} = await import(new URL("util.js", document.baseURI));
            return [document.querySelector("main .head svg").innerHTML, icon("stop").innerHTML, icon("warn").innerHTML]; }""")
        self.assertEqual((shown, shown == warn), (stop, False))

    def pick(self, page, end):
        page.goto(self.url + "#/pair")
        page.get_by_role("textbox", name="Lamp number").fill("30")
        page.get_by_role("button", name="Search").click()
        page.locator(".found", has_text=end).click()
        page.get_by_role("textbox", name="Name").fill("New")
        button = page.get_by_role("button", name="Pair this lamp")
        into_view(button)
        return button

    def middle(self, button):
        box = box_of(button)
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def aligned(self, page, end):
        """Picks a lamp, and scrolls so that "Pair this lamp" is where the dialog will have its yes. Returns the dialog, that button and the place."""
        button = self.pick(page, end)
        button.click()
        dialog = page.get_by_role("dialog")
        yes = dialog.get_by_role("button", name="Pair this lamp")
        expect(yes).to_be_enabled()
        x, y = self.middle(yes)
        dialog.get_by_role("button", name="Cancel").click()
        # Room to scroll, and no Stop at the bottom, as after the end of the search.
        page.evaluate("""() => { const sheet = new CSSStyleSheet(); sheet.replaceSync("#app { margin: 900px 0 } .bottom { visibility: hidden }");
            document.adoptedStyleSheets = [sheet]; }""")
        page.evaluate("d => scrollBy(0, d)", self.middle(button)[1] - y)
        self.assertTrue(page.evaluate("([x, y]) => document.elementFromPoint(x, y).textContent.includes('Pair this lamp')", [x, y]))
        return dialog, yes, x, y

    def test_a_second_click_soon_after_confirms_nothing(self):
        page = self.open("#/pair")
        page.get_by_role("textbox", name="Name of the network").fill("Garden")
        dialog, yes, x, y = self.aligned(page, "0001")
        for wait in (150, 350):
            page.mouse.click(x, y)
            page.wait_for_timeout(wait)
            page.mouse.click(x, y)
            self.assertEqual(yes.get_attribute("aria-disabled"), "true", "the second click came too late for this test")
            expect(yes).to_be_enabled()
            expect(dialog).to_have_count(1)
            self.assertEqual(self.sent("pair/join"), [])
            dialog.get_by_role("button", name="Cancel").click()
        page.mouse.click(x, y)
        expect(yes).to_be_enabled()
        page.mouse.click(x, y)                                                   # after that time it counts
        expect(page.get_by_role("heading", name="Paired", exact=True)).to_be_visible()
        self.assertEqual(len(self.sent("pair/join")), 1)

    def test_a_second_tap_on_a_slow_phone_confirms_nothing(self):
        """The page is busy for 900 ms before or after it has drawn the dialog, so it gets to the second tap when the time from the opening is long over."""
        page = self.open("#/pair", touch=True)
        page.get_by_role("textbox", name="Name of the network").fill("Garden")
        dialog, yes, x, y = self.aligned(page, "0001")
        page.evaluate("""() => {
          const show = HTMLDialogElement.prototype.showModal;
          HTMLDialogElement.prototype.showModal = function() {
            show.call(this);
            const work = () => { const end = performance.now() + 900; while (performance.now() < end); };
            busyAfter ? setTimeout(work, busyAfter) : queueMicrotask(work);
          };
          window.clicks = [];
          addEventListener("click", e => clicks.push([e.timeStamp, performance.now(), e.target.textContent]), true);
        }""")
        phone = page.context.new_cdp_session(page)
        for busy_after, wait in ((0, 150), (0, 350), (0, 700), (60, 150), (60, 350)):
            page.evaluate("after => { clicks.length = 0; window.busyAfter = after; }", busy_after)
            start = time.time()
            for later in (0, wait):              # sending may wait for the busy page, so the time of the finger is told
                time.sleep(max(0, start + later / 1000 - time.time()))
                for kind, points in (("touchStart", [{"x": x, "y": y}]), ("touchEnd", [])):
                    phone.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points, "timestamp": start + later / 1000})
            page.wait_for_function("clicks.length === 2")
            (first, _, _), (second, handled, target) = page.evaluate("clicks")
            self.assertLess(second - first, 850, "the second tap came too late for this test")
            self.assertGreater(handled - first, 850)
            self.assertEqual(target, "Pair this lamp")
            expect(yes).to_be_enabled()
            expect(dialog).to_have_count(1)
            self.assertEqual(self.sent("pair/join"), [])
            dialog.get_by_role("button", name="Cancel").click()
        page.touchscreen.tap(x, y)
        expect(yes).to_be_enabled()
        yes.tap()
        expect(page.get_by_role("heading", name="Paired", exact=True)).to_be_visible()

    def test_a_double_click_confirms_nothing(self):
        """The dialog opens under the pointer: its own button is exactly where "Pair this lamp" was clicked."""
        page = self.open("#/import")
        self.import_lamps(page)
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("link", name="Show networks").wait_for()
        for width, height in ((412, 740), (360, 640), (1280, 800)):
            with self.subTest(width=width):
                page = self.open("#/pair", width=width, height=height)
                dialog, yes, x, y = self.aligned(page, "0002")
                page.mouse.click(x, y, click_count=2)
                page.wait_for_timeout(200)
                self.assertEqual(self.sent("pair/join"), [])
                expect(dialog).to_have_count(1)
                expect(yes).to_be_enabled()
                yes.click(click_count=2)
                anyway = dialog.get_by_role("button", name="Pair it anyway")
                expect(dialog).to_contain_text("Saved as Porch, number 3, in Lights.")
                expect(anyway).to_be_enabled()
                self.look(page)
                self.assertLess(self.middle(anyway)[0], self.middle(dialog.get_by_role("button", name="Cancel"))[0])
                page.mouse.click(x, self.middle(anyway)[1])                      # the same side again is Cancel
                expect(dialog).to_have_count(0)
                self.assertEqual(self.sent("pair/join"), [])
                page.evaluate("document.adoptedStyleSheets = []")
                page.get_by_role("button", name="Stop the search").click()
                page.get_by_role("button", name="Try again").click()
                expect(page.get_by_role("button", name="Search")).to_be_visible()

    def test_enter_too_early_confirms_nothing(self):
        page = self.open("#/pair")
        page.get_by_role("textbox", name="Name of the network").fill("Garden")
        self.pick(page, "0001").focus()
        for _ in range(4):                                                       # held down: the browser repeats it
            page.keyboard.down("Enter")
        page.keyboard.up("Enter")
        yes = page.get_by_role("dialog").get_by_role("button", name="Pair this lamp")
        yes.focus()
        self.assertEqual(yes.get_attribute("aria-disabled"), "true")
        page.keyboard.press("Enter")
        page.keyboard.press(" ")
        page.keyboard.down("Enter")
        expect(yes).to_be_enabled()
        page.keyboard.down("Enter")                                              # still held when the dialog begins to listen
        page.keyboard.up("Enter")
        self.assertEqual(self.sent("pair/join"), [])
        page.keyboard.press("Enter")
        expect(page.get_by_role("heading", name="Paired", exact=True)).to_be_visible()
        self.assertEqual([j["again"] for j in self.sent("pair/join")], [False])

    def test_a_number_in_a_network_with_an_unknown_bridge(self):
        """Lamps from an import: the page does not suggest their numbers for another network, and warns if one is typed."""
        page = self.open("#/import")
        self.import_lamps(page)
        while (ticked := page.get_by_role("checkbox", checked=True)).count():    # no light gets a number here: only the network has it
            ticked.first.uncheck()
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("link", name="Show networks").wait_for()
        page = self.open("#/pair", width=320)
        page.get_by_role("button", name="Network").click()
        page.get_by_role("button", name="A new network").click()
        page.get_by_role("textbox", name="Name of the network").fill("Shed")
        number, warning = page.get_by_role("textbox", name="Lamp number"), page.get_by_text("is also used in Lights", exact=False)
        first = number.input_value()
        self.assertNotIn(first, ("", "3", "4"))
        expect(warning).to_have_count(0)
        self.assertEqual([n for n in range(1, int(first)) if n in (3, 4)], [3, 4])               # it has gone past them
        number.fill("4")
        expect(warning).to_be_visible()
        self.look(page)
        page.get_by_role("button", name="Search").click()
        page.locator(".found", has_text="0001").click()
        expect(warning).to_be_visible()
        page.get_by_role("textbox", name="Lamp number").fill("30")
        expect(warning).to_have_count(0)

    def test_an_unclear_end_that_could_not_be_saved(self):
        page = self.open("#/pair")
        why = "wait"

        def state(route):
            answer = route.fetch()
            data = answer.json()
            if data.get("view"):
                data["view"]["pair"]["session"] = {"id": "x", "state": "unknown", "why": why, "bridge": "dev-north", "bridgeName": "North bridge", "network": None,
                                                   "networkName": "Garden", "number": 30, "name": "x", "until": 0, "stopping": False, "heard": True, "lamps": []}
            route.fulfill(response=answer, json=data)
        page.route("**/api/state*", state)
        write = page.get_by_text("Write down the number: 30.", exact=False)
        for why, times in (("wait", 0), ("unsaved", 1)):                # only if nobody else knows the number
            page.reload()
            expect(page.get_by_text("To be sure, reset the lamp and pair it again with number 30.")).to_be_visible()
            expect(write).to_have_count(times)
        page.unroute_all(behavior="wait")

    def test_only_plain_digits_are_a_number(self):
        page = self.open("#/pair")
        page.get_by_role("textbox", name="Name of the network").fill("Garden")
        number, search = page.get_by_role("textbox", name="Lamp number"), page.get_by_role("button", name="Search")
        for text, good in (("30", True), ("1e2", False), ("0x9", False), ("0", False), ("256", False), ("+9", False), ("9.0", False), ("255", True)):
            number.fill(text)
            (expect(search).to_be_enabled if good else expect(search).to_be_disabled)()

    def test_a_damaged_file(self):
        damaged = {"text": "The saved networks are damaged. Reset them, then import your config. Or restore this app in Home Assistant.", "startOver": True}

        def state(route):
            answer = route.fetch()
            data = answer.json()
            if data.get("view") and damaged:
                data["view"]["networksProblem"] = damaged
            route.fulfill(response=answer, json=data)
        for where in ("#/networks", "#/import", "#/pair"):
            page = self.open(where, width=320)
            page.route("**/api/state*", state)
            page.reload()
            expect(page.locator("main")).to_contain_text("Saved networks are damagedReset the networks, then import your config. Or restore this app in Home Assistant.")
            for name in ("Search", "Read", "Import", "Pair a lamp"):
                self.assertEqual(page.locator("main").get_by_role("button", name=name, exact=True).count() + page.locator("main").get_by_role("link", name=name, exact=True).count(), 0)
            self.look(page)
            if where != "#/pair":            # an answer that is still on its way would end in the next test
                page.unroute_all(behavior="wait")
        page.route("**/api/networks/start-over", lambda route: route.fulfill(json={"done": 1}))
        page.get_by_role("button", name="Reset networks").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("All networks, keys and lamps are forgotten here. The damaged file is kept.")
        self.look(page)
        dialog.get_by_role("button", name="Reset").click()
        expect(dialog).to_have_count(0)
        self.assertEqual(self.sent("networks/start-over"), [{}])
        page.unroute_all(behavior="wait")

    def test_a_script_that_does_not_load(self):
        page = self.open()
        expect(page.get_by_text("The page did not load completely.")).to_have_count(0)
        # After many tries the page waits a minute for the next one, so it does not load itself again while the link is looked at.
        page.evaluate("sessionStorage.setItem('lampui-tries', 9)")
        page.route("**/text.js", lambda route: route.abort())
        page.reload()
        late = page.get_by_text("The page did not load completely.")
        self.assertFalse(late.is_visible())                                      # a slow start is no failure
        expect(late).to_be_visible(timeout=20000)
        self.look(page)
        lost = []
        page.unroute("**/text.js")
        page.route("**/text.js", lambda route: (lost.append(1), route.abort()), times=1)      # lost once more
        page.get_by_role("link", name="Try again").click()
        page.wait_for_selector("main .card", timeout=20000)                       # it began to count anew, and did not wait a minute again
        self.assertEqual(lost, [1])
        self.assertTrue(self.problems)
        self.problems.clear()

    def test_view(self):
        page = self.open(width=1400)
        view = page.get_by_role("group", name="View")
        for name in ("Compact", "Roomy"):
            button = view.get_by_role("button", name=name)
            button.focus()
            page.keyboard.press("Enter")
            expect(page.locator(f".cards.{name.lower()}")).to_be_visible()
            expect(button).to_have_attribute("aria-pressed", "true")
            expect(button).to_be_focused()
            expect(view.locator("[aria-pressed=true]")).to_have_count(1)
            expect(page.get_by_role("dialog")).to_have_count(0)
        page = self.open(width=360)                                                     # one button, so that the title has room
        for name in ("Compact", "Roomy"):
            page.get_by_role("button", name="View: ").click()
            page.get_by_role("dialog", name="View").get_by_role("button", name=name).click()
            expect(page.locator(f".cards.{name.lower()}")).to_be_visible()
            expect(page.get_by_role("button", name=f"View: {name}")).to_be_visible()

    def test_titles_stay_on_one_line(self):
        """Also with the larger text that many phones are set to."""
        for width in (320, 360, 412):
            for zoom in (100, 130):
                context = self.browser.new_context(viewport={"width": width, "height": 800}, is_mobile=True, has_touch=True)
                self.addCleanup(context.close)
                page = context.new_page()
                page.add_init_script(f"addEventListener('DOMContentLoaded', () => document.documentElement.style.setProperty('-webkit-text-size-adjust', '{zoom}%'))")
                for where in ("lights", "groups", "effects", "shows", "bridges"):
                    with self.subTest(width=width, zoom=zoom, page=where):
                        page.goto(f"{self.url}#/{where}")
                        expect(page.get_by_role("heading", level=1)).to_have_text(where.capitalize())
                        lines = page.evaluate("""() => { const h = document.querySelector("h1"), r = document.createRange(); r.selectNodeContents(h);
                          return [new Set([...r.getClientRects()].map(b => Math.round(b.top))).size, h.scrollWidth - h.clientWidth, document.documentElement.scrollWidth - innerWidth]; }""")
                        self.assertEqual(lines, [1, 0, 0])
                for name in ("dev-north", "dev-south"):                                     # usual names of bridges
                    with self.subTest(width=width, zoom=zoom, page=name):
                        page.goto(f"{self.url}#/bridge/{name}")
                        expect(page.get_by_role("heading", level=1)).to_have_text(re.compile("ridge"))
                        self.assertEqual(page.evaluate("""() => { const h = document.querySelector("h1"), r = document.createRange(); r.selectNodeContents(h);
                          return [new Set([...r.getClientRects()].map(b => Math.round(b.top))).size, document.documentElement.scrollWidth - innerWidth]; }"""), [1, 0])

    def test_filters_are_inline_where_there_is_room(self):
        page = self.open(width=1400, view="normal")
        page.get_by_role("group", name="Area").get_by_role("button", name="Driveway").click()
        expect(page.locator(".lamp .name")).to_have_count(2)
        page.get_by_role("group", name="Area").get_by_role("button", name="All").click()
        page.get_by_role("group", name="Sort").get_by_role("button", name="State").click()
        expect(page.locator(".lamp .name").first).to_have_text("Oak 1")
        page.get_by_role("group", name="State").get_by_role("button", name="Off", exact=True).click()
        self.assertEqual(sorted(page.locator(".lamp .name").all_inner_texts()), ["Oak 10", "Porch"])
        expect(page.get_by_role("dialog")).to_have_count(0)

    def test_titles_of_running_shows_stay_on_one_line(self):
        self.serve(self.newer, "")
        for width in (320, 360, 412):
            context = self.browser.new_context(viewport={"width": width, "height": 800}, is_mobile=True, has_touch=True)
            self.addCleanup(context.close)
            page = context.new_page()
            page.add_init_script("addEventListener('DOMContentLoaded', () => document.documentElement.style.setProperty('-webkit-text-size-adjust', '130%'))")
            self.altered(page, lambda view: [s.update(playing=True, canPause=True, startedAt=1) for s in view["shows"]])
            page.goto(self.url + "#/shows")
            expect(page.get_by_role("button", name="Stop Main show")).to_be_visible()
            for name in ("Main show", "Roll the Dice"):
                lines = page.get_by_role("heading", name=name).evaluate("n => { const r = document.createRange(); r.selectNodeContents(n); return new Set([...r.getClientRects()].map(b => Math.round(b.top))).size; }")
                self.assertEqual(lines, 1, (name, width))
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)

    def test_five_tabs(self):
        for width in (360, 1400):
            page = self.open("#/lamps", width=width, height=740)                        # an old address
            expect(page.get_by_role("heading", level=1)).to_have_text("Lights")
            tabs = page.get_by_role("navigation", name="Pages").get_by_role("link")
            self.assertEqual([t.strip() for t in tabs.all_inner_texts()], ["Lights", "Groups", "Effects", "Shows", "Bridges"])
            boxes = [box_of(t) for t in tabs.all()]
            self.assertTrue(all(b["x"] >= 0 and b["x"] + b["width"] <= width for b in boxes), boxes)
            self.assertTrue(all(a["x"] + a["width"] <= b["x"] + 0.5 for a, b in zip(boxes, boxes[1:])), boxes)
            self.assertTrue(all(t.evaluate("n => n.scrollWidth <= n.clientWidth") for t in tabs.all()))
            self.assertEqual(boxes[0]["y"] < 200, width == 1400)                        # above the page, or below it
            icon, text = box_of(tabs.first.locator(".blob")), boxes[0]             # icon and text side by side, or one above the other
            self.assertEqual(abs(icon["y"] + icon["height"] / 2 - text["y"] - text["height"] / 2) < 6, width == 1400)
            for name in ("Groups", "Effects", "Shows", "Bridges"):
                tabs.filter(has_text=name).click()
                expect(page.get_by_role("heading", level=1)).to_have_text(name)
                expect(tabs.filter(has_text=name)).to_have_attribute("aria-current", "page")
            page.context.close()

    def test_groups(self):
        self.serve(self.newer)
        page = self.open("#/lights", view="normal")
        expect(page.locator(".lamp .name", has_text="All oaks")).to_have_count(0)
        page.get_by_role("link", name="Groups").click()
        oaks, drive = page.locator(".group", has_text="All oaks"), page.locator(".group", has_text="Drive lights")
        expect(oaks).not_to_contain_text("confirmed")
        expect(oaks.get_by_role("listitem")).to_have_count(0)                           # its lamps are behind the arrow
        oaks.get_by_role("button", name="Lamps of All oaks").click()
        expect(oaks.get_by_role("listitem")).to_have_text(["1Oak 1On, 100%", "2Oak 2On, 75%Lamp differs", "10Oak 10Off"])
        expect(oaks.get_by_role("button", name="Lamps of All oaks")).to_be_focused()
        drive.get_by_role("button", name="Lamps of Drive lights").click()
        expect(drive).to_contain_text("Lamps not known yet")
        for state, online, text in (("current", True, "Lamps not known."), ("unknown", True, "Lamps not known. Update the bridge."), ("unknown", False, "Lamps not known.")):
            def bridge(view):                                                                  # only old firmware is a reason to update
                group = next(l for l in view["lamps"] if l["name"] == "Drive lights")
                next(b for b in view["bridges"] if b["id"] == group["device"]).update(online=online, firmware={"version": None, "newest": "1.0.0", "state": state, "waiting": []})
            self.altered(page, bridge)
            expect(drive.locator("p.quiet").first).to_have_text(text)
        expect(oaks.get_by_role("button", name="All oaks: On")).to_have_attribute("aria-pressed", "true")
        expect(drive).not_to_contain_text("confirmed")
        expect(oaks.locator(".who")).to_have_text("3 lamps: Oak 1, Oak 2, Oak 10")
        expect(drive).to_contain_text("Lamps not known yet")
        oaks.get_by_role("button", name="All oaks: Off").click()
        expect(oaks.locator(".line b")).to_have_text("Off")
        page.get_by_role("link", name="All oaks").click()
        page.get_by_role("button", name="50%").click()
        page.get_by_role("button", name="Blue").click()
        expect(page.get_by_role("button", name="Blue")).to_have_attribute("aria-pressed", "true")
        self.assertEqual([c["lamps"] for c in self.sent("light")], [["light.all_oaks"]] * 3)
        expect(page.get_by_role("link", name="Groups")).to_have_attribute("aria-current", "page")
        page.get_by_role("link", name="Oak 2").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Oak 2")

    def test_the_lamps_of_a_group_stay_on_one_line(self):
        self.serve(self.newer)
        for width in (320, 360, 412, 1400):
            page = self.open("#/groups", width=width)
            line = page.locator(".group", has_text="All oaks").locator(".who")
            expect(line).to_have_text("3 lamps: Oak 1, Oak 2, Oak 10")
            self.assertLess(box_of(line)["height"], 24)
            self.assertEqual(line.evaluate("n => getComputedStyle(n).textOverflow"), "ellipsis")
            page.context.close()

    def test_a_group_and_what_its_lamps_do(self):
        self.serve(self.newer)
        page = self.open("#/lamp/light.all_oaks")
        lamps = page.locator(".card", has=page.get_by_role("heading", name="Its lamps")).get_by_role("listitem")
        expect(lamps).to_have_text(["1Oak 1On, 100%", "2Oak 2On, 75%Lamp differs", "10Oak 10Off"])

        def away(view):
            self.lamp(view, "All oaks").update(reach="unavailable", shown=None)
            self.lamp(view, "Oak 1").update(status="no_answer")
            self.lamp(view, "Oak 2").update(reach="offline")
        self.altered(page, away)
        expect(lamps).to_have_text(["1Oak 1On, 100%", "2Oak 2Bridge offline", "10Oak 10Off"])
        expect(page.locator(".now")).to_contain_text("Unavailable, but its bridge is online.")
        level = page.get_by_role("slider", name="Brightness")
        expect(page.locator(".level")).to_have_text("Not known yet")
        expect(level).to_have_attribute("aria-valuetext", "Not known yet")
        for name in ("On", "Off"):
            expect(page.locator(".now").get_by_role("button", name=name, exact=True)).to_have_attribute("aria-pressed", "false")
        level.press("ArrowRight")
        expect(page.locator(".level")).to_have_text("51%")

    def test_on_and_off_show_only_what_is_known(self):
        self.serve(self.newer)
        page = self.open("#/lights", view="normal")
        on, off = (page.get_by_role("button", name=f"Oak 10: {text}") for text in ("On", "Off"))
        effect = {"name": "Rainbow", "at": 1, "changed": False}
        dark = {"on": False, "brightness": None, "color": None}
        for change, pressed in (({"shown": None}, (False, False)), ({"shown": dark}, (False, True)), ({"shown": {**dark, "on": True}}, (True, False)),
                                # An effect sent to a group: Home Assistant still shows this lamp as off. Later somebody turned it off.
                                ({"shown": dark, "effect": effect}, (False, False)), ({"shown": dark, "effect": {**effect, "changed": True}}, (False, True))):
            self.altered(page, lambda view: self.lamp(view, "Oak 10").update(change))        # noqa: B023: used before the next one
            for button, there in zip((on, off), pressed):
                expect(button).to_have_attribute("aria-pressed", str(there).lower())
        self.altered(page, lambda view: self.lamp(view, "Oak 10").update(shown=dark, effect=effect))
        page.goto(self.url + "#/lamp/light.oak_10")
        expect(page.locator(".now")).to_contain_text("Effect: Rainbow")
        expect(page.locator(".now").get_by_role("button", name="Off", exact=True)).to_have_attribute("aria-pressed", "false")

    def test_signal_for_a_screen_reader(self):
        page = self.open("#/lamp/light.oak_1")

        def told(signal):
            self.altered(page, lambda view: self.lamp(view, "Oak 1").update(rssi=signal))
        for signal, text in ((-52, "Strong"), (-70, "Medium"), (-90, "Weak")):
            told(signal)
            expect(page.locator(".now .signal")).to_have_text(text)
        page.goto(self.url + "#/lamp/light.porch")
        self.altered(page, lambda view: self.lamp(view, "Porch").update(signals=[]))
        expect(page.locator(".hears .signal")).to_have_text("Signal not known")

    def test_the_view_buttons_are_big_enough(self):
        for width in (320, 360, 412, 1400):
            page = self.open(width=width)
            for button in page.get_by_role("group", name="View").get_by_role("button").all() if width == 1400 else page.locator(".top .icon-button").all():
                box = box_of(button)
                self.assertGreaterEqual(min(box["width"], box["height"]), 44 if width < 840 else 40, width)
            page.context.close()

    def test_three_groups_take_less_than_half_a_phone(self):
        self.serve(self.newer)
        page = self.open("#/groups")

        def three(view):
            oaks, drive = self.lamp(view, "All oaks"), self.lamp(view, "Drive lights")
            drive.update(area="Shed", areaOwn=False)                                    # only the area of its bridge
            view["lamps"].append({**oaks, "id": "light.more", "name": "More oaks"})
        self.altered(page, three)
        expect(page.locator(".group")).to_have_count(3)
        self.assertLess(page.locator(".group").last.evaluate("n => n.getBoundingClientRect().bottom"), 915 / 2)
        page.get_by_role("button", name="Lamps of Drive lights").click()
        expect(page.locator(".group", has_text="Drive lights")).not_to_contain_text("Shed")
        page.get_by_role("button", name="Lamps of All oaks").click()
        expect(page.locator(".group", has_text="All oaks")).to_contain_text("Area: Garden")

    def test_confirmed_says_by_what(self):
        """The bridge compares the lamp with what it sent itself. That is not always what was asked for on this page."""
        self.serve(self.newer)
        page = self.open("#/lamp/light.oak_1")
        main = page.locator("main")
        expect(main).to_contain_text("The lamp matches its bridge.")
        page.get_by_role("button", name="Details", exact=True).click()
        expect(main).to_contain_text("Nothing asked yet")
        expect(main).not_to_contain_text("you asked for")
        self.altered(page, lambda view: self.lamp(view, "Oak 1").update(asked={"on": True, "brightness": 255, "at": 1}, askedHolds=True))
        expect(main).to_contain_text("The lamp confirmed this.")
        expect(main).to_contain_text("You asked")
        self.altered(page, lambda view: self.lamp(view, "Oak 1").update(asked={"on": False, "at": 1}, askedHolds=False))     # something else came since
        expect(main).to_contain_text("The lamp matches its bridge.")

    def test_what_differs_is_open_at_once(self):
        self.serve(self.newer)
        page = self.open("#/lamp/light.oak_2")
        expect(page.locator("main")).to_contain_text("The lamp differs from its bridge.")
        expect(page.locator("dl", has_text="Lamp said")).to_contain_text("Home Assistant shows")
        # The question changes what is known, and nothing moves away from under the finger.
        before = box_of(page.get_by_role("slider", name="Brightness"))["y"]
        page.get_by_role("button", name="Ask lamp", exact=True).click()
        expect(page.locator("main")).to_contain_text("Asking the lamp…")
        expect(page.locator("dl", has_text="Lamp said")).to_be_visible()
        self.assertLess(abs(box_of(page.get_by_role("slider", name="Brightness"))["y"] - before), 30)       # the sentence may be a line shorter
        page.get_by_role("button", name="Details", exact=True).click()
        expect(page.locator("dl", has_text="Lamp said")).to_have_count(0)
        self.altered(page, lambda view: self.lamp(view, "Oak 2").update(status="different"))
        expect(page.locator("main")).to_contain_text("The lamp differs from its bridge.")
        expect(page.locator("dl", has_text="Lamp said")).to_have_count(0)               # closed by the user

    def test_sent_by(self):
        self.serve(self.newer)
        page = self.open("#/lamp/light.oak_1")
        what = page.locator(".card", has=page.get_by_role("heading", name="What this lamp is"))
        expect(what.locator("dt", has_text="Bridge")).to_have_count(1)
        expect(what).not_to_contain_text("Sent by")
        sender = {"now": "dev-north", "can": True, "why": None, "note": None, "choices": [
            {"id": "dev-north", "name": "North bridge", "signal": -52}, {"id": "dev-south", "name": "BLE Bridge South", "signal": None}]}

        def told(**change):
            self.altered(page, lambda view: self.lamp(view, "Oak 1").update(sender={**sender, **change}))
        told()
        held = []
        page.route("**/api/lamp/sender", lambda route: held.append(route))
        now = what.get_by_role("button", name="Sent by North bridge. Change")

        def pick(name):
            now.click()
            page.get_by_role("dialog", name="Send commands from").get_by_role("button", name=name).click()
        now.click()
        expect(page.get_by_role("dialog").get_by_role("button", name="North bridge")).to_contain_text("Strong, -52 dBm")
        page.get_by_role("dialog").get_by_role("button", name="North bridge").click()   # nothing changes, so nothing is sent
        pick("BLE Bridge South")
        toast = page.locator("#toast")
        expect(toast).to_have_text("Changing to BLE Bridge South…")
        expect(page.get_by_text("Changing to")).to_have_count(1)                       # said once
        expect(now).to_have_attribute("aria-disabled", "true")
        now.click(force=True)                                                           # not twice
        expect(page.get_by_role("dialog")).to_have_count(0)
        page.get_by_role("button", name="Off", exact=True).click()                      # does not wait for it
        page.wait_for_timeout(300)
        self.assertEqual(len(self.sent("light")), 1)
        held[0].fulfill(status=503, json={"error": "North bridge did not confirm it."})
        expect(what.locator(".bad")).to_have_text("North bridge did not confirm it.")
        expect(toast).to_have_text("")
        expect(page.get_by_role("alert")).to_have_text("North bridge did not confirm it.")
        pick("BLE Bridge South")
        expect(what.locator(".bad")).to_have_count(0)
        told(now="dev-south", note="Link down: North bridge sends until it is back.")
        held[1].fulfill(json={"done": 1})
        expect(what.get_by_role("button", name="Sent by BLE Bridge South. Change")).to_be_visible()
        expect(what).to_contain_text("Link down: North bridge sends until it is back.")
        expect(toast).to_have_text("")
        self.assertEqual(self.sent("lamp/sender"), [{"lamp": "light.oak_1", "bridge": "dev-south"}] * 2)
        told(now=None, can=False, why="North bridge needs newer firmware.")     # nobody tells who sends, so the page does not say it either
        expect(what).to_contain_text("BridgeNorth bridgeNorth bridge needs newer firmware.")
        expect(what).not_to_contain_text("Sent by")
        told(now=None, by="the bridge linked to North bridge", can=False, why="Unknown which bridge North bridge is linked to.")
        expect(what).to_contain_text("Sent byThe bridge linked to North bridgeUnknown which bridge North bridge is linked to.")
        self.problems = [p for p in self.problems if "503" not in p]                    # the browser notes the failed request

    def test_sent_by_with_large_text(self):
        """A narrow phone with larger text: the bridge's whole name can be read, and nothing sticks out."""
        self.serve(self.newer)
        page = self.open("#/lamp/light.oak_1", width=320)
        choices = [{"id": "dev-north", "name": "North bridge behind the garden shed", "signal": -52}, {"id": "dev-south", "name": "BLE Bridge South", "signal": None}]
        self.altered(page, lambda view: self.lamp(view, "Oak 1").update(sender={"now": "dev-north", "can": True, "why": None, "note": None, "choices": choices}))
        page.evaluate("document.documentElement.style.fontSize = '130%'")
        button = page.get_by_role("button", name="Sent by North bridge behind the garden shed. Change")
        expect(button).to_be_visible()
        self.assertEqual(button.evaluate("n => [n, ...n.querySelectorAll('span')].filter(e => e.scrollWidth > e.clientWidth + 1 && e.clientWidth || getComputedStyle(e).textOverflow === 'ellipsis').length"), 0)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)

    def test_choosing_lamps_for_an_effect_makes_room(self):
        self.serve(self.newer)
        page = self.open("#/effects")
        some = page.get_by_role("button", name=re.compile(r"^\d+ lamps"))
        expect(some).to_have_attribute("aria-expanded", "false")
        expect(page.get_by_role("button", name="Porch", exact=True)).to_have_count(0)
        page.get_by_role("button", name="All oaks").click()                             # one group is mostly the whole choice
        expect(page.get_by_role("heading", name="Lamps: All oaks")).to_be_visible()
        change = page.get_by_role("button", name="Change the lamps")
        expect(change).to_be_focused()
        self.assertLess(page.get_by_role("group", name="Fading").evaluate("n => n.getBoundingClientRect().top"), 915 / 2)
        change.click()
        self.singles(page)
        for name in ("Porch", "Oak 1", "Oak 2"):
            page.get_by_role("button", name=name, exact=True).click()
        expect(some).to_have_text(re.compile("3 chosen$"))
        page.get_by_role("button", name="Done, 4 chosen").click()
        expect(page.locator(".chosen h2")).to_contain_text("2 more")
        page.get_by_role("group", name="Fading").get_by_role("button", name="Rainbow").click()
        for name in ("Start", "Stop"):                                                  # both within reach, wherever the page is
            self.assertTrue(page.get_by_role("button", name=name, exact=True).evaluate("n => { const r = n.getBoundingClientRect(); return r.top > 0 && r.bottom < innerHeight; }"))

    @staticmethod
    def singles(page):
        """On the page Effects: shows the lamps below the groups."""
        page.get_by_role("button", name=re.compile(r"^\d+ lamps")).click()

    def test_effects(self):
        self.serve(self.newer)
        page = self.open("#/effects")
        page.get_by_role("button", name="About effects").click()
        expect(page.get_by_role("dialog")).to_contain_text("An effect runs inside each lamp")
        page.get_by_role("button", name="Close").click()
        page.get_by_role("button", name="All oaks").click()
        fading = page.get_by_role("group", name="Fading").get_by_role("button", name="Rainbow")
        fading.click()
        expect(page.get_by_role("button", name="Start")).to_be_visible()
        expect(page.locator(".stop .line-of")).to_have_text("SpeedSlowFast50")
        page.get_by_role("slider", name="Speed").fill("30")
        page.wait_for_timeout(500)                                                      # the slider waits a moment for more steps
        page.get_by_role("group", name="Blinking on and off").get_by_role("button", name="Red").click()
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
        self.assertGreaterEqual(page.evaluate(CONTRAST)[0], 4.5)
        fading.click()
        page.get_by_role("button", name="Start").click()
        expect(page.locator(".members")).to_contain_text("Oak 10")
        self.assertEqual(self.sent("effects/start"), [{"lamps": ["light.all_oaks"], "effect": {"preset": "full_color", "speed": 30}}])
        page.get_by_role("button", name="Stop", exact=True).click()
        expect(page.locator(".members")).to_have_count(0)
        self.assertIn("light.all_oaks", self.sent("effects/stop")[0]["lamps"])
        page.get_by_role("button", name="Change the lamps").click()
        page.get_by_role("button", name="All oaks").click()
        self.singles(page)
        page.get_by_role("button", name="Shelf strip").click()                          # it has effects of its own, and only those
        expect(page.get_by_role("group", name="Fading")).to_have_count(0)
        page.get_by_role("button", name="Scene: Disco").click()
        page.get_by_role("button", name="Start").click()
        expect(page.locator(".members")).to_contain_text("Scene: Disco")

    def test_a_long_name_in_what_was_started(self):
        self.serve(self.newer)
        for width in (320, 412):
            page = self.open("#/effects", width=width)
            self.altered(page, lambda view: self.lamp(view, "Oak 1").update(name="Lamp_" * 20, effect={"name": "Rainbow", "at": 1, "changed": True}))
            expect(page.locator(".members")).to_contain_text("Lamp_Lamp_")
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
            page.context.close()

    def altered(self, page, change):
        """From now on the page gets another state than the server has."""
        def answer(route):
            response = route.fetch(url=route.request.url.split("?")[0])
            data = response.json()
            change(data["view"])
            data["revision"] = str(time.monotonic())
            route.fulfill(response=response, json=data)
        page.unroute("**/api/state*")
        page.route("**/api/state*", answer)

    @staticmethod
    def lamp(view, name):
        return next(l for l in view["lamps"] if l["name"] == name)

    def test_effect_of_the_light_itself(self):
        self.serve(self.newer)
        page = self.open("#/effects")
        self.singles(page)
        page.get_by_role("group", name="Lights", exact=True).get_by_role("button", name="Shelf strip").click()
        page.get_by_role("group", name="Built in").get_by_role("button", name="Scene: Disco").click()
        page.get_by_role("button", name="Start").click()                                # starts on the first press
        expect(page.locator(".card", has=page.get_by_role("heading", name="Started here"))).to_contain_text("Shelf strip")
        self.assertEqual(len(self.sent("effects/start")), 1)
        page.goto(self.url + "#/lamp/light.strip")                                      # a new brightness would not end this one
        expect(page.locator("main")).to_contain_text("A new color ends it.")
        page.get_by_role("button", name="Stop effect").click()
        expect(page.get_by_role("button", name="Stop effect")).to_have_count(0)
        self.assertEqual(self.sent("effects/stop"), [{"lamps": ["light.strip"]}])

    def test_stop_after_a_reload(self):
        self.serve(self.newer)
        page = self.open("#/effects")
        self.singles(page)
        page.get_by_role("button", name="Oak 2", exact=True).click()
        page.get_by_role("group", name="Fading").get_by_role("button", name="Rainbow").click()
        page.get_by_role("button", name="Start").click()
        expect(page.locator(".members")).to_contain_text("Oak 2")
        expect(page.get_by_role("button", name="Stop", exact=True)).to_be_visible()
        page.reload()
        self.singles(page)
        page.get_by_role("button", name="Porch", exact=True).click()                    # nothing else is picked any more
        page.get_by_role("button", name="Stop all (2 lights)", exact=True).click()
        expect(page.locator(".members")).to_have_count(0)
        self.assertEqual(self.sent("effects/stop"), [{"lamps": ["light.oak_2", "light.porch"]}])
        page.goto(self.url + "#/lamp/light.oak_1")
        expect(page.get_by_role("button", name="Stop effect")).to_have_count(0)

    def test_lamps_stay_chosen_while_the_bridge_is_away(self):
        self.serve(self.newer)
        page = self.open("#/effects")
        self.singles(page)
        page.get_by_role("button", name="Shelf strip").click()
        page.get_by_role("button", name="Scene: Ocean").click()

        def away(view):
            self.lamp(view, "Shelf strip").update(reach="unavailable", effects=[], effectBy=None)
        self.altered(page, away)
        chip = page.get_by_role("button", name="Shelf strip (not reachable)")
        expect(chip).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_role("button", name="Start")).to_have_count(0)
        self.altered(page, lambda view: None)
        expect(page.get_by_role("button", name="Shelf strip", exact=True)).to_have_attribute("aria-pressed", "true")
        expect(page.get_by_role("button", name="Start")).to_be_visible()
        expect(page.get_by_role("button", name="Scene: Ocean")).to_have_attribute("aria-pressed", "true")

    def test_stop_of_an_effect_overtakes(self):
        self.serve(self.newer)
        page = self.open("#/effects")
        held, porch = [], page.get_by_role("button", name="Porch", exact=True)
        page.route("**/api/effects/start", lambda route: held.append(route))                                 # the start for the porch gets no answer yet
        self.singles(page)
        porch.click()
        page.get_by_role("group", name="Blinking on and off").get_by_role("button", name="Red").click()
        page.get_by_role("button", name="Start").click()
        page.get_by_role("button", name="All oaks").click()
        porch.click()
        page.get_by_role("button", name="Start").click()                                                     # so this one waits in the page
        page.get_by_role("button", name="Stop", exact=True).click()
        expect(page.locator("#toast")).to_have_text(re.compile("^Stop sent to"))
        self.assertEqual(len(self.sent("effects/stop")), 1)
        held[0].continue_()
        expect(page.locator(".members")).to_contain_text("Porch")
        page.wait_for_timeout(300)
        self.assertEqual([s["lamps"] for s in self.sent("effects/start")], [["light.porch"]])                # and is never sent

    def test_stop_for_a_group_counts_for_its_lamps_and_the_other_way_round(self):
        self.serve(self.newer)
        for start, stop in (("All oaks", "Oak 1"), ("Oak 1", "All oaks")):
            with self.subTest(start=start):
                page = self.open("#/effects")
                held = []
                page.route("**/api/effects/start", lambda route: held.append(route))
                chip = {name: page.get_by_role("button", name=name, exact=True) for name in ("Porch", start, stop)}
                self.singles(page)
                chip["Porch"].click()
                page.get_by_role("group", name="Fading").get_by_role("button", name="Rainbow").click()
                page.get_by_role("button", name="Start").click()                                             # no answer yet, so the next one waits
                chip[start].click()
                chip["Porch"].click()
                page.get_by_role("button", name="Start").click()
                chip[stop].click()
                chip[start].click()
                page.get_by_role("button", name="Stop", exact=True).click()
                expect(page.locator("#toast")).to_have_text(re.compile("^Stop sent to"))
                held[0].continue_()
                expect(page.locator(".members")).to_contain_text("Porch")
                page.wait_for_timeout(300)
                self.assertEqual([s["lamps"] for s in self.sent("effects/start")], [["light.porch"]])
                page.get_by_role("button", name=re.compile("^Stop")).last.click()                            # for the next round
                expect(page.locator(".members")).to_have_count(0)
                page.context.close()

    def test_what_stop_could_not_do_is_said(self):
        self.serve(self.newer)
        page = self.open("#/lamp/light.oak_2")

        def other(view):
            self.lamp(view, "Oak 2")["effect"] = {"name": "Red", "at": view["bridges"][0].get("at") or 1, "changed": True}
        self.altered(page, other)
        expect(page.locator("main")).to_contain_text("Changed since.")
        page.goto(self.url + "#/effects")
        expect(page.locator(".members")).to_contain_text("changed since")
        note = "Check lamp 33 in All oaks and lamp 34 in All oaks: the look from before is not known."
        page.route("**/api/effects/stop", lambda route: route.fulfill(json={"done": 2, "note": note}))
        page.get_by_role("button", name=re.compile("^Stop")).last.click()
        expect(page.locator("#toast")).to_have_text(f"Stop sent to 2 lights. {note}")
        page.wait_for_timeout(5300)
        expect(page.locator("#toast")).to_have_class("shown")                                                # long enough to read it

    def test_area_filter_ends_with_its_area(self):
        page = self.open(width=1400, view="normal")
        page.get_by_role("group", name="Area").get_by_role("button", name="Driveway").click()
        expect(page.locator(".lamp")).to_have_count(2)

        def gone(view):
            view["areas"].remove("Driveway")
            for lamp in view["lamps"]:
                lamp["area"] = None if lamp["area"] == "Driveway" else lamp["area"]
        self.altered(page, gone)
        expect(page.locator(".lamp")).to_have_count(sum(l != "group" for l in page.evaluate("fetch('api/state').then(r => r.json()).then(a => a.view.lamps.map(l => l.kind))")))
        expect(page.get_by_role("group", name="Area").get_by_role("button", name="All")).to_have_attribute("aria-pressed", "true")

    def test_titles_are_not_cut(self):
        self.serve(self.newer)
        for width in (320, 360, 412):
            page = self.open(width=width)
            for name in ("lights", "groups", "effects", "shows", "bridges", "bridge", "lamp", "group"):
                page.goto(self.url + PAGES[name])
                self.assertTrue(page.evaluate("(() => { const n = document.querySelector('h1'), r = document.createRange(); r.selectNodeContents(n); "
                                              "return n.scrollWidth <= n.clientWidth && n.scrollHeight <= n.clientHeight + 2 && r.getClientRects().length === 1; })()"), (width, name))
            self.altered(page, lambda view: self.lamp(view, "Oak 2").update(name="Reading lamp by the kitchen window"))
            page.goto(self.url + "#/lamp/light.oak_2")
            expect(page.locator("h1")).to_have_text("Reading lamp by the kitchen window")
            self.assertTrue(page.evaluate("(n => n.scrollWidth <= n.clientWidth && n.scrollHeight <= n.clientHeight + 2)(document.querySelector('h1'))"), width)
            page.context.close()

    def test_back_to_the_group(self):
        self.serve(self.newer)
        page = self.open("#/lamp/light.all_oaks")
        page.get_by_role("link", name="Oak 2").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Oak 2")
        page.get_by_role("link", name="Back").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("All oaks")
        page.goto(self.url + "#/lamp/light.oak_2/light.gone")                           # not a group that is there
        page.get_by_role("link", name="Back").click()
        expect(page.get_by_role("heading", level=1)).to_have_text("Lights")

    def without_signals(self):
        raw = json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))
        raw["events"] = [e for e in raw["events"] if e["type"] not in ("esphome.fastcon_link_stats", "esphome.bridge_link_reply")]
        path = self.newer.with_name("silent.json")
        path.write_text(json.dumps(raw), encoding="utf-8")
        return path

    def test_the_list_says_only_what_matters(self):
        """Name, state and area. A warning only if something is wrong: how sure a state is, signals and when a lamp was heard are on its own page."""
        for fixture in (self.newer, self.without_signals()):
            self.serve(fixture)
            for width, view in ((1400, "table"), (412, "normal"), (412, "roomy"), (412, "compact")):
                page = self.open(width=width, view=view)
                expect(page.locator("main .signal")).to_have_count(0)
                said = page.locator("main").inner_text()
                for text in ("Confirmed", "Reported", "Sent", "No answer", "Not heard", "Heard", "ignal", "didn't answer", "query_listen", *(() if view == "table" else ("No area",))):      # a table says it to screen readers
                    self.assertNotIn(text, said, view)
                row = page.locator("tr, .lamp", has=page.get_by_role("link", name="Oak 2", exact=True))
                self.altered(page, lambda view: self.lamp(view, "Oak 2").update(status="different"))
                expect(row.locator(".status.bad")).to_have_text("Lamp differs")
                self.altered(page, lambda view: self.lamp(view, "Oak 2").update(reach="offline"))
                expect(row.locator(".status.bad")).to_have_text("Bridge offline")
                page.context.close()

    def test_area_goes_to_home_assistant(self):
        self.serve(self.newer)
        page = self.open("#/lamp/light.hedge")
        page.get_by_role("button", name="Set area").click()
        page.get_by_role("dialog").get_by_role("button", name="Shed").click()
        expect(page.get_by_role("status")).to_have_text("Saved in Home Assistant.")
        expect(page.locator("dl", has_text="Stands for")).to_contain_text("Shed")
        page.goto(self.url + "#/lights")
        page.get_by_role("button", name="Select lamps").click()
        page.get_by_role("checkbox", name="Select Oak 1", exact=True).check()
        page.get_by_role("checkbox", name="Select Porch").check()
        page.get_by_role("button", name="Area", exact=True).last.click()
        page.get_by_role("dialog").get_by_role("button", name="Shed").click()
        expect(page.locator(".lamp", has_text="Porch")).to_contain_text("Shed")
        self.assertEqual([sorted(c["lamps"]) for c in self.sent("area")], [["light.hedge"], ["light.oak_1", "light.porch"]])

    def test_a_typed_number_wins_and_a_difference_is_shown(self):
        self.serve(self.newer)
        page = self.open("#/lamp/light.oak_10")
        number = page.locator("dl", has_text="Lamp number")
        expect(number).to_contain_text("from the bridge")
        page.get_by_role("button", name="Set lamp number").click()
        page.get_by_role("spinbutton").fill("44")
        page.get_by_role("button", name="Save").click()
        expect(number).to_contain_text("typed by you")
        expect(number).to_contain_text("The bridge says 10.")

    def test_everything_stays_under_the_path(self):
        page = self.open()
        page.get_by_role("link", name="Shows").click()
        page.wait_for_timeout(2500)
        self.assertTrue(all(re.match(re.escape(self.url), u) for _, u, _ in self.requests), self.requests)


if __name__ == "__main__":
    unittest.main()
