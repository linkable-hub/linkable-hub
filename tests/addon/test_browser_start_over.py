#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Starting over in a real browser: backup, empty page, bridges found, restore. SHOTS=folder saves pictures of it."""
import json
import os
import pathlib
import tempfile
import unittest

import test_browser as base
from playwright.sync_api import expect


class StartOver(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open, tearDown, sent = base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent
    message = getattr(base.Browser, "message", None)                     # open() uses it where the base class has it

    def setUp(self):
        self.serve(self.newer)

    def looks_right(self, page, name):
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0, name)
        ratio, text = page.evaluate(base.CONTRAST)
        self.assertGreaterEqual(ratio, 4.5, (name, text))
        small = page.evaluate("[...document.querySelectorAll('main button, main a, main label.tick')].filter(n => n.getBoundingClientRect().height < 44).map(n => n.textContent)")
        self.assertEqual(small, [], name)
        if os.environ.get("SHOTS"):
            page.screenshot(path=pathlib.Path(os.environ["SHOTS"]) / f"{name}.png", full_page=True)

    def answers(self, page):
        """The dialog does not take a click right after it opens, not even on Cancel."""
        page.get_by_role("dialog").locator("[aria-disabled]").wait_for(state="detached")

    def yes(self, page, text):
        page.get_by_role("dialog").get_by_role("button", name=text, exact=True).wait_for()
        self.answers(page)
        page.get_by_role("dialog").get_by_role("button", name=text, exact=True).click()

    def lights(self, page):
        page.evaluate("location.hash = '#/lights'")
        expect(page.get_by_role("heading", level=1)).to_have_text("Lights")
        page.locator("main .card, main table").first.wait_for()
        return page.locator("main h2, main h3").all_inner_texts()

    def test_the_whole_round(self):
        for scheme, width, password in (("dark", 412, True), ("light", 412, False), ("dark", 360, False)):
            with self.subTest(scheme=scheme, width=width), tempfile.TemporaryDirectory() as folder:
                self.serve(self.newer)
                shot = lambda name: self.looks_right(page, f"{name}-{scheme}-{width}")
                page = self.open("#/lights", width=width, scheme=scheme)
                before = self.lights(page)
                page.evaluate("location.hash = '#/bridges'")
                page.get_by_role("link", name="Backup and start over").click()
                clear = page.get_by_role("button", name="Start over")
                expect(clear).to_be_disabled()
                shot("1-backup")
                if password:
                    page.get_by_label("Protect the file with a password").check()
                    page.get_by_label("Password, at least").fill("a good password")
                    page.get_by_role("button", name="Save the backup").click()
                    expect(page.get_by_text("The two passwords are not the same.")).to_be_visible()
                    page.get_by_label("The same password again").fill("a good password")
                page.get_by_role("button", name="Save the backup").click()
                expect(page.get_by_role("dialog").get_by_text("Whoever has this file can control your lamps.")).to_be_visible()
                with page.expect_download() as download:
                    self.yes(page, "Save")
                self.assertRegex(download.value.suggested_filename, r"^linkable-hub-backup-\d{4}-\d\d-\d\d\.json$")
                file = pathlib.Path(folder) / "backup.json"
                download.value.save_as(file)
                self.assertEqual("protected" in json.loads(file.read_text(encoding="utf-8")), password)
                expect(clear).to_be_disabled()
                page.get_by_label("I have the backup file").check()
                expect(page.get_by_label("Keep the networks and their keys")).to_be_checked()
                clear.click()
                dialog = page.get_by_role("dialog")
                expect(dialog.get_by_text("Back when you add your bridges")).to_be_visible()
                expect(dialog.get_by_text("The networks and their keys stay.")).to_be_visible()
                if os.environ.get("SHOTS"):
                    page.wait_for_timeout(700)
                    page.screenshot(path=pathlib.Path(os.environ["SHOTS"]) / f"2-confirm-{scheme}-{width}.png")
                self.answers(page)
                dialog.get_by_role("button", name="Cancel").click()
                expect(dialog).to_have_count(0)
                self.assertEqual(self.sent("start-over"), [])
                clear.click()
                self.yes(page, "Start over")
                expect(page.get_by_role("heading", name="Bridges found")).to_be_visible()
                expect(page.locator(".card.bridge")).to_have_count(0)
                expect(page.get_by_role("button", name="Add Bridge")).to_have_count(0)
                expect(page.locator(".found .card")).to_have_count(2)
                page.evaluate("document.getElementById('toast').className = ''")
                shot("3-found")
                for tab in ("Lights", "Groups", "Effects", "Shows"):
                    page.get_by_role("navigation", name="Pages").get_by_role("link", name=tab).click()
                    expect(page.get_by_role("heading", level=1)).to_have_text(tab)
                    expect(page.get_by_text("No bridge is added yet.")).to_be_visible()
                    expect(page.locator("main .card")).to_have_count(0)
                    if tab == "Lights":
                        shot("4-empty")
                page.get_by_role("link", name="Add your bridges").click()
                page.locator(".found .card").first.get_by_role("button").click()
                expect(page.locator(".card.bridge")).to_have_count(1)
                expect(page.get_by_role("button", name="Add all")).to_have_count(0)
                page.locator(".found .card").first.get_by_role("button").click()
                expect(page.locator(".card.bridge")).to_have_count(2)
                expect(page.get_by_role("heading", name="Bridges found")).to_have_count(0)
                self.assertEqual(sorted(self.lights(page)), sorted(before))
                page.evaluate("location.hash = '#/bridges'")
                page.get_by_role("link", name="Restore a backup").click()
                page.locator("input[type=file]").set_input_files(file)
                if password:
                    page.get_by_label("Password").fill("wrong password")
                    page.get_by_role("button", name="Open").click()
                    expect(page.get_by_text("The password is wrong, or the file was changed.")).to_be_visible()
                    self.problems = [p for p in self.problems if "400" not in p]                    # the browser notes the refusal
                    page.get_by_label("Password").fill("a good password")
                    page.get_by_role("button", name="Open").click()
                expect(page.get_by_text("typed lamp number")).to_be_visible()
                expect(page.get_by_text("The map service, turned on again.")).to_have_count(0)
                page.evaluate("document.getElementById('toast').className = ''")
                shot("5-restore")
                page.get_by_role("button", name="Restore", exact=True).click()
                expect(page.get_by_text("Restored.", exact=True)).to_be_visible()
                self.assertEqual(self.lights(page), before)
                for path in ("light", "ask", "identify", "stats", "effects/start", "effects/stop", "shows/play", "shows/stop", "area"):
                    self.assertEqual(self.sent(path), [], path)
                page.context.close()

    def test_remove_one_and_add_all(self):
        page = self.open("#/bridges")
        first = page.locator(".card.bridge").first
        name = first.get_by_role("heading").inner_text()
        first.get_by_role("button", name=f"Details of {name}").click()
        page.get_by_role("button", name="Remove from this page").first.click()
        expect(page.get_by_role("dialog").get_by_text("Home Assistant, the bridge and the lamps stay as they are.")).to_be_visible()
        expect(page.get_by_role("dialog").get_by_text("it gets no new key.")).to_be_visible()
        self.yes(page, "Remove")
        expect(page.locator(".found").get_by_role("heading", name=name)).to_be_visible()
        expect(page.locator(".card.bridge")).to_have_count(1)
        expect(page.get_by_role("button", name="Add all")).to_have_count(0)
        expect(page.get_by_text("bridge added")).to_have_count(0)
        page.get_by_role("button", name=f"Add {name}").click()
        expect(page.locator(".card.bridge")).to_have_count(2)
        for bridge in page.evaluate("fetch('api/state').then(r => r.json()).then(a => a.view.bridges.map(b => b.id))"):
            page.evaluate("bridge => fetch('api/bridges/remove', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'}, body: JSON.stringify({bridge})})", bridge)
        page.get_by_role("button", name="Add all").click()
        expect(page.locator(".card.bridge")).to_have_count(2)
        self.assertEqual(len(self.sent("bridges/add")[-1]["bridges"]), 2)

    def test_what_the_page_says_before_it_restores(self):
        """The server of the map service, and not that a choice comes back which a bridge keeps itself."""
        saved = {"imagery": {"source": {"preset": "usgs"}}, "pins": {"light.oak_1": 5}, "order": ["light.oak_1"]}
        file = json.dumps({"format": "linkable-hub-backup", "version": 1, "created": "2026-01-31T12:00:00Z", "saved": saved, "networks": {"version": 4, "networks": [], "pending": None}, "picture": None})
        page = self.open("#/restore", width=360)
        page.locator("input[type=file]").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": file.encode()})
        expect(page.get_by_text("The map service, turned on again. The page then asks basemap.nationalmap.gov, imagery.nationalmap.gov")).to_be_visible()
        expect(page.get_by_text("1 choice of the light to use for a lamp")).to_be_visible()
        expect(page.get_by_text("chosen bridge")).to_have_count(0)
        self.looks_right(page, "6-map-service")

    def test_a_link_to_one_that_is_not_added(self):
        def prepare(sure, some):
            def answer(route):
                state = route.fetch().json()
                for b in (state.get("view") or {}).get("bridges", []):
                    if b["link"]:
                        b["link"].update(to=None, apart={"names": some, "sure": sure})
                route.fulfill(json=state)
            return lambda page: page.route("**/api/state*", answer)
        for sure, some, text in ((True, ["South"], "Linked to South, which is not added here."), (False, ["East", "South"], "Perhaps linked to East or South, not added here. It cannot pair a lamp until you add them."),
                                 (False, ["South"], "Perhaps linked to South, not added here. It cannot pair a lamp until you add that one.")):
            page = self.open("#/bridges", prepare=prepare(sure, some))
            page.get_by_role("button", name="Details of").first.click()
            expect(page.get_by_text(text)).to_be_visible()

    def test_a_file_that_is_no_backup(self):
        page = self.open("#/restore")
        page.locator("input[type=file]").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": b'{"format": "linkable-hub-backup", "version": 1, "saved": '})
        expect(page.get_by_text("This is not a backup of this add-on.")).to_be_visible()
        expect(page.get_by_role("button", name="Restore", exact=True)).to_have_count(0)
        expect(page.locator("input[type=file]")).to_be_enabled()
        self.problems = [p for p in self.problems if "400" not in p]

    def test_during_a_key_change(self):
        """The page says why, and offers nothing."""
        def prepare(page):
            def answer(route):
                state = route.fetch().json()
                if state.get("view"):
                    state["view"]["startOver"]["problem"] = "The key of Garden is being changed. Finish that first."
                route.fulfill(json=state)
            page.route("**/api/state*", answer)
        for where in ("#/start-over", "#/restore"):
            page = self.open(where, prepare=prepare)
            expect(page.get_by_text("The key of Garden is being changed.")).to_be_visible()
            expect(page.locator("main button")).to_have_count(0)


if __name__ == "__main__":
    unittest.main()
