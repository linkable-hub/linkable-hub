# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The page for the support bundle in a real browser, also inside a frame like Home Assistant's. SHOTS=folder saves pictures of it."""
import os
import pathlib
import re
import unittest
from datetime import datetime, timedelta

import test_browser as base
from playwright.sync_api import expect


class Support(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    setUp, serve, open, tearDown, sent = base.Browser.setUp, base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent
    run, message = base.Browser.run, base.Browser.message

    def shown(self, page):
        page.get_by_role("button", name="Show the bundle").click()
        box = page.get_by_label("The support bundle")
        expect(box).to_be_visible()
        return box

    def shot(self, page, name):
        if os.environ.get("SHOTS"):
            page.screenshot(path=pathlib.Path(os.environ["SHOTS"]) / f"{name}.png", full_page=True)

    def test_fits_and_can_be_read(self):
        for scheme in ("dark", "light"):
            for width in (360, 412, 1400):
                with self.subTest(scheme=scheme, width=width):
                    page = self.open("#/support", width=width, scheme=scheme)
                    page.get_by_role("button", name="From … to …").click()
                    for step in ("choose", "result"):
                        if step == "result":
                            page.get_by_role("button", name="Last 24 hours").click()
                            self.shown(page)
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
                        self.assertTrue(page.evaluate("[...document.querySelectorAll('main .card')].every(c => [...c.querySelectorAll('*')].every(n => "
                                                      "n.getBoundingClientRect().right <= c.getBoundingClientRect().right + 1))"))
                        ratio, text = page.evaluate(base.CONTRAST)
                        self.assertGreaterEqual(ratio, 4.5, text)
                        small = page.evaluate("[...document.querySelectorAll('main button, main a, main input:not([type=checkbox])')].filter(n => n.getBoundingClientRect().height < 44).map(n => n.textContent)")
                        self.assertEqual(small, [])
                        self.shot(page, f"{step}-{scheme}-{width}")
                    page.context.close()

    def test_from_the_bridges_page_to_the_file(self):
        page = self.open("#/bridges")
        self.shot(page, "bridges-dark-412")
        page.get_by_role("link", name="Get help").click()
        expect(page.get_by_text("It has kept it since")).to_be_visible()
        expect(page.get_by_text("Write what happened in your post, not here. Do not put keys or passwords there.")).to_be_visible()
        expect(page.get_by_role("textbox")).to_have_count(0)
        page.evaluate("() => { window.said = []; new MutationObserver(() => window.said.push(document.getElementById('toast').textContent)).observe(document.querySelector('[role=status]'), {childList: true}); }")
        box = self.shown(page)
        heading = page.get_by_role("heading", name="This is all that goes in")
        expect(heading).to_be_in_viewport()
        expect(heading).to_be_focused()
        said = page.evaluate("window.said")
        self.assertEqual((said[0], said[-1]), ("Collecting…", "Ready. Read it before you post it."))
        text = box.input_value()
        self.assertNotIn("Oak", text)
        self.assertIsNotNone(box.get_attribute("readonly"))
        with page.expect_download() as download:
            page.get_by_role("link", name="Download").click()
        self.assertRegex(download.value.suggested_filename, r"^linkable-hub-support-[\d-]+\.txt$")
        self.assertEqual(pathlib.Path(download.value.path()).read_text(encoding="utf-8"), text)
        expect(page.get_by_role("heading", level=1)).to_have_text("Support bundle")

    def test_in_a_frame_like_home_assistant(self):
        """Download and Copy inside a frame of the same address, as in Home Assistant's own page. The phone apps cannot be tested here."""
        page = self.open("#/lights")
        host = self.url.removesuffix(base.PREFIX + "/")
        page.route(f"{host}/frame", lambda r: r.fulfill(content_type="text/html", body=f'<link rel="icon" href="data:,"><iframe src="{base.PREFIX}/#/support" style="width:100%;height:800px"></iframe>'))
        page.goto(f"{host}/frame")
        frame = page.frame_locator("iframe")
        frame.get_by_role("button", name="Show the bundle").click()
        box = frame.get_by_label("The support bundle")
        expect(box).to_be_visible()
        with page.expect_download() as download:
            frame.get_by_role("link", name="Download").click()
        self.assertEqual(pathlib.Path(download.value.path()).read_text(encoding="utf-8"), box.input_value())
        page.frames[1].evaluate("() => { document.addEventListener('copy', () => { window.copied = String(document.activeElement.value.slice(document.activeElement.selectionStart, document.activeElement.selectionEnd)); });"
                                "navigator.clipboard.writeText = () => Promise.reject(new Error('not allowed in a frame')); }")
        frame.get_by_role("button", name="Copy").click()
        expect(frame.get_by_text("Copied.", exact=True)).to_be_visible()
        self.assertEqual(page.frames[1].evaluate("window.copied"), box.input_value())

    def test_copy(self):
        page = self.open("#/support")
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        box = self.shown(page)
        page.get_by_role("button", name="Copy").click()
        expect(page.get_by_text("Copied.", exact=True)).to_be_visible()
        self.assertEqual(page.evaluate("navigator.clipboard.readText()"), box.input_value())
        page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error('no')); document.execCommand = () => false; }")
        page.get_by_role("button", name="Copy").click()
        expect(page.get_by_text("The text is selected: copy it yourself.")).to_be_visible()
        self.assertEqual(page.evaluate("(n => n.selectionEnd - n.selectionStart)(document.querySelector('.bundle'))"), len(box.input_value()))

    def test_what_is_shown_is_what_goes_out(self):
        """After any change the old text and its buttons are gone."""
        page = self.open("#/support")
        for change in (lambda: page.get_by_label("Include the names").check(), lambda: page.get_by_role("button", name="Last 15 minutes").click()):
            box = self.shown(page)
            change()
            expect(box).to_have_count(0)
            expect(page.get_by_role("link", name="Download")).to_have_count(0)
        self.assertIn('Lamp 1 "Oak 1"', self.shown(page).input_value())
        self.assertEqual([(s["last"], s["from"], s["to"], s["names"]) for s in self.sent("support/bundle")], [(3600, None, None, False), (3600, None, None, True), (900, None, None, True)])

    def test_what_is_left_out_follows_the_choice(self):
        page = self.open("#/support")
        expect(page.get_by_text("not by their names")).to_be_visible()
        self.assertIn("left out as well", self.shown(page).input_value())
        page.get_by_label("Include the names").check()
        expect(page.get_by_text("not by their names")).to_have_count(0)
        expect(page.get_by_text("You have added the names of lamps and bridges")).to_be_visible()
        self.assertNotIn("left out as well", self.shown(page).input_value())

    def test_a_file_that_is_gone(self):
        """For example after a restart of the add-on. The download itself would fail without a word."""
        page = self.open("#/support")
        self.shown(page)
        page.route("**/api/support/there", lambda r: r.fulfill(json={"there": False}))
        page.get_by_role("link", name="Download").click()
        expect(page.get_by_text("Make it again to download it.")).to_be_visible()
        expect(page.get_by_role("button", name="Make it again")).to_be_focused()
        expect(page.get_by_role("link", name="Download")).to_have_count(0)
        page.unroute("**/api/support/there")
        page.get_by_role("button", name="Make it again").click()
        with page.expect_download():
            page.get_by_role("link", name="Download").click()

    def test_no_file_if_something_private_is_in_it(self):
        """The reason stays on the page, and the file from before is not taken for the new one."""
        page = self.open("#/support")
        box = self.shown(page)
        reason = "It is private. Try it without the names."
        page.route("**/api/support/bundle", lambda r: r.fulfill(json={"refused": reason}))
        page.get_by_role("button", name="Show it again").click()
        expect(page.get_by_role("heading", name="No file was made")).to_be_focused()
        expect(box).to_have_count(0)
        for button in (page.get_by_role("link", name="Download"), page.get_by_role("button", name="Copy")):
            expect(button).to_have_count(0)
        page.wait_for_timeout(5500)                                      # longer than a message at the edge stays
        expect(page.get_by_text(reason)).to_be_visible()
        self.shot(page, "refused-dark-412")
        page.unroute("**/api/support/bundle")
        page.get_by_label("Include the names").check()
        expect(page.get_by_text(reason)).to_have_count(0)
        self.shown(page)
        expect(page.get_by_text("No file was made")).to_have_count(0)

    def test_now_is_in_the_time_from_and_to(self):
        """The field shows whole minutes; what just happened is in the last one."""
        page = self.open("#/bridges")
        page.goto(self.url + "#/support")
        page.get_by_role("button", name="From … to …").click()
        page.evaluate("fetch('api/light', {method: 'POST', body: '{}', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'}})")
        page.wait_for_timeout(300)
        self.assertIn("The page got error 400 for /api/light", self.shown(page).input_value())
        self.assertIn("400", self.problems.pop())                        # the browser says so as well, and that was wanted

    def test_from_and_to(self):
        page = self.open("#/support")
        page.get_by_role("button", name="From … to …").click()
        self.assertRegex(page.get_by_label("From", exact=True).input_value(), r"^\d{4}-\d\d-\d\dT\d\d:\d\d$")
        start = (datetime.now() - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M")
        end = (datetime.now() - timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M")
        page.get_by_label("From", exact=True).fill(end)
        page.get_by_label("To", exact=True).fill(start)
        page.get_by_role("button", name="Show the bundle").click()
        expect(page.get_by_text("The start must be before the end.")).to_be_visible()
        self.assertEqual(self.sent("support/bundle"), [])
        page.get_by_label("From", exact=True).fill(start)
        page.get_by_label("To", exact=True).fill(end)
        self.shown(page)
        expect(page.get_by_text("Nothing was kept of this time.")).to_be_visible()
        asked = self.sent("support/bundle")[-1]
        self.assertEqual(asked["to"] % 60000, 59999)
        self.assertIsNone(asked["last"])
        self.assertEqual([datetime.fromtimestamp(asked[k] / 1000).strftime("%Y-%m-%dT%H:%M") for k in ("from", "to")], [start, end])

    def test_a_long_one_is_for_download_only(self):
        page = self.open("#/support")
        page.route("**/api/support/bundle", lambda r: r.fulfill(json={"text": "line\n" * 30000, "bytes": 150000, "cut": 1234, "notes": ["The history begins at 2026-12-01 10:00:00. There is nothing from before."], "ticket": "t", "name": "a.txt"}))
        box = self.shown(page)
        expect(page.get_by_role("button", name="Copy")).to_be_disabled()
        expect(page.get_by_text("the oldest 1,234 events are left out")).to_be_visible()
        expect(page.get_by_text(re.compile(r"The history begins at Dec 1, 2026, \d+:00\s[AP]M\. There"))).to_be_visible()
        box.evaluate("n => { n.scrollTop = 5000; }")
        page.wait_for_timeout(200)
        page.evaluate("dispatchEvent(new Event('resize'))")                  # draws the page again
        page.wait_for_timeout(200)
        self.assertEqual(box.evaluate("n => n.scrollTop"), 5000)

    def test_without_home_assistant(self):
        page = self.open("#/lights")
        page.route("**/api/state*", lambda r: r.fulfill(json={"now": 1_800_000_000_000, "revision": "x", "view": {"ready": False, "preview": False, "networks": [], "networksProblem": None, "version": "1"}}))
        expect(page.get_by_text("The add-on has no connection to Home Assistant yet.")).to_be_visible()
        page.get_by_role("link", name="Something not working?").click()
        expect(page.get_by_role("button", name="Show the bundle")).to_be_visible()


if __name__ == "__main__":
    unittest.main()
