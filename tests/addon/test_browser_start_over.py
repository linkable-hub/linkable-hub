#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The config in a real browser: export, reset, bridges found, import; and removing lights and bridges. SHOTS=folder saves pictures of it."""
import json
import os
import pathlib
import re
import sys
import tempfile
import unittest

import test_browser as base
from playwright.sync_api import expect
from twin_home import NORTH, slot

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "addon"))
from lampui import version  # noqa: E402


class StartOver(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open, tearDown, sent = base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent
    run, message, altered = base.Browser.run, base.Browser.message, base.Browser.altered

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
                dialog = page.get_by_role("dialog")
                page.get_by_role("button", name="Reset app").click()                               # not without a file from now
                expect(dialog.get_by_text("Without it there is no way back.")).to_be_visible()
                expect(dialog.get_by_role("button", name="Reset app")).to_have_count(0)
                self.yes(page, "Export config")
                expect(page.get_by_role("heading", level=1)).to_have_text("Export config")
                shot("1-export")
                if password:
                    page.get_by_label("Protect with a password").check()
                    page.get_by_label("Password, at least").fill("a good password")
                    page.get_by_role("button", name="Export", exact=True).click()
                    expect(page.get_by_text("The two passwords are not the same.")).to_be_visible()
                    page.get_by_label("The same password again").fill("a good password")
                expect(page.get_by_text("Contains your lamp keys.")).to_be_visible()
                with page.expect_download() as download:
                    page.get_by_role("button", name="Export", exact=True).click()                  # no question: the line says it
                self.assertRegex(download.value.suggested_filename, rf"^linkable-hub-config-{re.escape(version())}-\d{{4}}-\d\d-\d\d\.json$")
                file = pathlib.Path(folder) / "config.json"
                download.value.save_as(file)
                self.assertEqual("protected" in json.loads(file.read_text(encoding="utf-8")), password)
                page.evaluate("location.hash = '#/bridges'")
                page.get_by_role("button", name="Reset app").click()
                expect(dialog.get_by_text("All bridges, lights, numbers and places are forgotten.")).to_be_visible()
                expect(dialog.get_by_label("Keep networks and keys")).to_be_checked()
                expect(dialog.get_by_role("button", name="Reset app")).to_be_disabled()
                if os.environ.get("SHOTS"):
                    page.wait_for_timeout(700)
                    page.screenshot(path=pathlib.Path(os.environ["SHOTS"]) / f"2-reset-{scheme}-{width}.png")
                self.answers(page)
                dialog.get_by_role("button", name="Cancel").click()
                expect(dialog).to_have_count(0)
                self.assertEqual(self.sent("start-over"), [])
                page.get_by_role("button", name="Reset app").click()
                dialog.get_by_label("I have the exported file").check()
                self.yes(page, "Reset app")
                expect(page.get_by_role("heading", name="Bridges found")).to_be_visible()
                expect(page.locator(".card.bridge")).to_have_count(0)
                expect(page.get_by_role("button", name="Add Bridge")).to_have_count(0)
                expect(page.locator(".found .card")).to_have_count(2)
                page.evaluate("document.getElementById('toast').className = ''")
                shot("3-found")
                for tab in ("Lights", "Groups", "Effects", "Shows"):
                    page.get_by_role("navigation", name="Pages").get_by_role("link", name=tab).click()
                    expect(page.get_by_role("heading", level=1)).to_have_text(tab)
                    expect(page.get_by_text("No bridges yet")).to_be_visible()
                    expect(page.locator("main .card")).to_have_count(0)
                    if tab == "Lights":
                        shot("4-empty")
                page.get_by_role("link", name="Add bridge").click()
                expect(page.get_by_role("heading", level=1)).to_have_text("Add bridge")
                shot("5-add-bridge")
                page.locator(".found .card").first.get_by_role("button").click()
                expect(page.locator(".found .card")).to_have_count(1)
                page.evaluate("location.hash = '#/bridges'")
                expect(page.locator(".card.bridge")).to_have_count(1)
                expect(page.get_by_role("button", name="Add all")).to_have_count(0)
                page.locator(".found .card").first.get_by_role("button").click()
                expect(page.locator(".card.bridge")).to_have_count(2)
                expect(page.get_by_role("heading", name="Bridges found")).to_have_count(0)
                self.assertEqual(sorted(self.lights(page)), sorted(before))
                page.evaluate("location.hash = '#/bridges'")
                page.get_by_role("link", name="Import").click()
                page.locator("input[type=file]").set_input_files(file)
                if password:
                    page.get_by_label("Password").fill("wrong password")
                    page.get_by_role("button", name="Open").click()
                    expect(page.get_by_text("Wrong password, or the file was changed")).to_be_visible()
                    self.problems = [p for p in self.problems if "400" not in p]                    # the browser notes the refusal
                    page.get_by_label("Password").fill("a good password")
                    page.get_by_role("button", name="Open").click()
                expect(page.get_by_text("typed lamp number")).to_be_visible()
                expect(page.get_by_text("map pictures from", exact=False)).to_have_count(0)
                page.evaluate("document.getElementById('toast').className = ''")
                shot("6-import")
                page.get_by_role("button", name="Import", exact=True).click()
                expect(page.get_by_text("Imported.", exact=True)).to_be_visible()
                self.assertEqual(self.lights(page), before)
                for path in ("light", "ask", "identify", "stats", "effects/start", "effects/stop", "shows/play", "shows/stop", "area"):
                    self.assertEqual(self.sent(path), [], path)
                page.context.close()

    def test_remove_one_and_add_all(self):
        page = self.open("#/bridges")
        first = page.locator(".card.bridge").first
        name = first.get_by_role("heading").inner_text()
        first.get_by_role("link", name=name).click()
        page.get_by_role("button", name="Remove bridge").click()
        expect(page.get_by_role("dialog").get_by_text("You can add it again.")).to_be_visible()
        expect(page.get_by_role("dialog").get_by_text("If you change the network's key, this bridge is left out.")).to_be_visible()
        expect(page.get_by_role("dialog").get_by_role("button", name="Remove")).to_have_class("plain bad")
        self.yes(page, "Remove")
        expect(page.get_by_role("heading", level=1)).to_have_text("Bridges")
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
        expect(page.get_by_text("Turns on map pictures from basemap.nationalmap.gov, imagery.nationalmap.gov")).to_be_visible()
        expect(page.get_by_text("1 light chosen for a lamp")).to_be_visible()
        expect(page.get_by_text("chosen bridge")).to_have_count(0)
        self.looks_right(page, "7-map-service")

    def test_a_link_to_one_that_is_not_added(self):
        def prepare(sure, some):
            def answer(route):
                state = route.fetch().json()
                for b in (state.get("view") or {}).get("bridges", []):
                    if b["link"]:
                        b["link"].update(to=None, apart={"names": some, "sure": sure})
                route.fulfill(json=state)
            return lambda page: page.route("**/api/state*", answer)
        for sure, some, text in ((True, ["South"], "Linked to South, which is not added here."), (False, ["East", "South"], "Perhaps linked to East or South. Add them before pairing."),
                                 (False, ["South"], "Perhaps linked to South. Add it before pairing.")):
            page = self.open("#/bridge/dev-north", prepare=prepare(sure, some))
            expect(page.get_by_text(text)).to_be_visible()

    def test_a_file_that_is_no_backup(self):
        page = self.open("#/restore")
        page.locator("input[type=file]").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": b'{"format": "linkable-hub-backup", "version": 1, "saved": '})
        expect(page.get_by_text("This file is damaged")).to_be_visible()
        expect(page.get_by_role("button", name="Import", exact=True)).to_have_count(0)
        expect(page.locator("input[type=file]")).to_be_enabled()
        self.problems = [p for p in self.problems if "400" not in p]

    def test_during_a_key_change(self):
        """Only the networks can be exported then, and the page says why. No config can be imported."""
        def prepare(page):
            def answer(route):
                state = route.fetch().json()
                if state.get("view"):
                    state["view"]["startOver"]["problem"] = "The key of Garden is being changed. Finish that first."
                route.fulfill(json=state)
            page.route("**/api/state*", answer)
        page = self.open("#/export", prepare=prepare)
        expect(page.get_by_text("The key of Garden is being changed.")).to_be_visible()
        if page.evaluate("fetch('api/state').then(r => r.json()).then(a => a.view.networks.length)"):
            expect(page.get_by_text("Networks with keys")).to_be_visible()
        expect(page.get_by_text("Everything", exact=True)).to_have_count(0)
        page = self.open("#/import", prepare=prepare)
        page.locator("input[type=file]").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": self.file(saved={"order": ["light.oak_1"]})})
        expect(page.get_by_text("The key of Garden is being changed.")).to_be_visible()
        expect(page.get_by_role("button", name="Import", exact=True)).to_be_disabled()
        page = self.open("#/bridges", prepare=prepare)
        page.get_by_role("button", name="Reset app").click()
        expect(page.get_by_text("The key of Garden is being changed.")).to_be_visible()
        expect(page.get_by_role("dialog")).to_have_count(0)

    @staticmethod
    def file(**more):
        return json.dumps({"format": "linkable-hub-backup", "version": 1, "created": "2026-01-31T12:00:00Z", "saved": {}, "networks": {"version": 4, "networks": [], "pending": None}, "picture": None, **more}).encode()

    def test_the_bridges_of_a_config(self):
        """Those that Home Assistant has are added, also one that has another ID there. The other one is named."""
        page = self.open("#/bridges", width=360)
        for bridge in page.evaluate("fetch('api/state').then(r => r.json()).then(a => a.view.bridges.map(b => b.id))"):
            page.evaluate("bridge => fetch('api/bridges/remove', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'}, body: JSON.stringify({bridge})})", bridge)
        page.evaluate("location.hash = '#/import'")
        page.locator("input[type=file]").set_input_files({"name": "x.json", "mimeType": "application/json",
                                                          "buffer": self.file(bridges=[{"id": "dev-south", "name": "Old name"}, {"id": "dev-before", "name": "Old", "mac": None, "node": "ble_bridge_north"},
                                                                              {"id": "dev-shed", "name": "Shed bridge"}],
                                                                     saved={"removed": {"slot:dev-south/40": {"of": "slot:dev-south/40", "name": "Old lamp", "bridge": "South", "uid": None}}})})
        expect(page.get_by_text("1 removed light stays hidden")).to_be_visible()
        expect(page.get_by_text("Bridges: BLE Bridge South, North bridge")).to_be_visible()
        expect(page.get_by_text("Not in Home Assistant yet: Shed bridge. Settings are kept for later.")).to_be_visible()
        self.looks_right(page, "8-bridges")
        page.get_by_role("button", name="Import", exact=True).click()
        expect(page.locator(".card.bridge")).to_have_count(2)
        expect(page.locator(".card.bridge").get_by_role("heading", name="BLE Bridge South")).to_be_visible()

    def test_a_network_that_differs(self):
        """It stays as it is here, so the page names it: after the beta it can lack a new key."""
        page = self.open("#/import", width=360)
        for name, says in (("Yard", "Network Yard with its key, 0 lamps"), ("Yard", "1 network here already, not changed"), ("New yard", "Not imported, different here: New yard.")):
            file = self.file(created_by="LinkaBLE Hub add-on 0.2.0-beta.11", saved={"kinds": {"light.all_oaks": "group"}}, networks={"version": 4, "pending": None, "networks": [{"id": "00000009", "name": name, "key": "0badf00d", "lamps": [], "groups": {}, "unsure": {}}]})
            page.locator("input[type=file]").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": file})
            expect(page.get_by_text(says)).to_be_visible()
            expect(page.get_by_role("heading", name="Config 0.2.0-beta.11 of 2026-01-31")).to_be_visible()
            expect(page.get_by_role("button", name="Reset app")).to_have_count(int(name != "Yard"))
            if name != "Yard":
                expect(page.get_by_text("not changed")).to_have_count(0)
                self.looks_right(page, "9-differs")
                page.get_by_role("button", name="Reset app").click()
                expect(page.get_by_role("dialog").get_by_role("button", name="Export config")).to_be_visible()      # not without a file from now
                expect(page.locator("dialog [aria-disabled=true]")).to_have_count(0)
                page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
                expect(page.get_by_text("To use the file's: Reset app, untick “Keep networks and keys”, then import.")).to_be_visible()
                self.altered(page, lambda view: view["startOver"].update(ownLights=True))             # the tick can't be taken away
                expect(page.get_by_text("To use the file's")).to_have_count(0)
                expect(page.get_by_role("button", name="Reset app")).to_have_count(0)
                expect(page.get_by_text(says)).to_be_visible()
            page.get_by_role("button", name="Import", exact=True).click()
            expect(page.locator(".card.bridge").first).to_be_visible()
            page.evaluate("location.hash = '#/import'")

    def test_old_addresses(self):
        """Bookmarks and links in old answers go on working."""
        for old, title in (("#/start-over", "Export config"), ("#/export", "Export config"), ("#/restore", "Import config"), ("#/import", "Import config"), ("#/networks", "Networks"),
                           ("#/pair", "Add light"), ("#/lamps", "Lights")):
            with self.subTest(old):
                page = self.open(old)
                expect(page.get_by_role("heading", level=1)).to_have_text(title)
                page.context.close()

    def test_remove_a_light_and_add_it_again(self):
        page = self.open("#/lamp/light.oak_10", width=320)
        name = page.get_by_role("heading", level=1).inner_text()
        page.get_by_role("button", name="Remove light").click()
        expect(page.get_by_role("dialog").get_by_text("It leaves this app. Home Assistant keeps it.")).to_be_visible()
        expect(page.get_by_role("dialog").get_by_role("button", name="Remove")).to_have_class("plain bad")
        self.yes(page, "Remove")
        expect(page.get_by_role("heading", level=1)).to_have_text("Lights")
        expect(page.get_by_text(f"{name} removed.")).to_be_visible()
        self.lights(page)
        expect(page.locator("main")).not_to_contain_text(name)
        page.get_by_role("link", name="Add light").click()
        expect(page.get_by_role("heading", name="Removed lights")).to_be_visible()
        page.evaluate("document.getElementById('toast').className = ''")
        self.looks_right(page, "9-add-light")
        page.get_by_role("button", name=f"Add {name}").click()
        expect(page.get_by_role("heading", name="Removed lights")).to_have_count(0)
        self.lights(page)
        expect(page.locator("main")).to_contain_text(name)
        self.assertEqual(self.sent("light"), [])

    def test_remove_from_a_lamp_slot_and_add_it_again(self):
        """The whole way, and nothing is sent to the lamp: only the bridge is told."""
        with tempfile.TemporaryDirectory() as folder:
            raw, file = json.loads(self.newer.read_text(encoding="utf-8")), pathlib.Path(folder) / "slot.json"
            slot(raw, NORTH, "light.pond", "Pond", 30)
            file.write_text(json.dumps(raw), encoding="utf-8")
            self.serve(file)
            page = self.open("#/lamp/light.pond", width=320)
            page.get_by_role("button", name="Remove light").click()
            for text in ("restarts. Its lamps don't react for about a minute.", "Home Assistant loses this light, too.",
                         "The lamp keeps its number and key. To bring it back as a new light: Add light, then Removed lights."):
                expect(page.get_by_role("dialog").get_by_text(text)).to_be_visible()
            self.looks_right(page, "10-remove-from-slot")
            self.yes(page, "Remove")
            expect(page.get_by_text("Pond leaves when")).to_be_visible()
            page.evaluate("location.hash = '#/add-light'")
            row = page.locator(".again li")
            expect(row.get_by_role("button", name="Add Pond")).to_be_enabled()                 # the bridge is back
            expect(row).to_contain_text("number 30")
            page.evaluate("document.getElementById('toast').className = ''")
            self.looks_right(page, "11-removed-from-slot")
            row.get_by_role("button", name="Add Pond").click()
            expect(page.get_by_text("Pond comes back when")).to_be_visible()
            expect(page.get_by_role("heading", name="Removed lights")).to_have_count(0)
            self.lights(page)
            expect(page.locator("main")).to_contain_text("Pond")
            self.assertEqual(self.sent("light"), [])

    def test_when_a_lamp_slot_cannot_be_changed(self):
        """What the pages say then. Older firmware can't bring the lamp back."""
        said = {"slot": ["North"], "config": [], "network": [], "again": False, "ways": ["light.oak_10"], "problem": None}
        rows = [{"id": "slot:x/30", "name": "Pond", "bridge": "North", "number": 30, "add": True, "problem": "North no longer has this lamp's key. Reset and pair it."},
                {"id": "slot:x/31", "name": "Gate", "bridge": "North", "number": 31, "add": False, "problem": None}]

        def prepare(page):
            def answer(route):
                state = route.fetch().json()
                for lamp in (state.get("view") or {}).get("lamps", []):
                    if lamp["id"] == "light.oak_10":
                        lamp["removal"] = said
                if state.get("view"):
                    state["view"]["removedLights"] = rows
                route.fulfill(json=state)
            page.route("**/api/state*", answer)
        page = self.open("#/lamp/light.oak_10", width=320, prepare=prepare)
        page.get_by_role("button", name="Remove light").click()
        expect(page.get_by_role("dialog").get_by_text("The lamp keeps its number and key. To add it again, reset and pair it.")).to_be_visible()
        said["problem"] = "North is offline."
        page = self.open("#/lamp/light.oak_10", width=320, prepare=prepare)
        expect(page.get_by_role("button", name="Remove light")).to_be_disabled()
        expect(page.get_by_text("North is offline.")).to_be_visible()
        page = self.open("#/add-light", width=320, prepare=prepare)
        expect(page.get_by_role("button", name="Add Pond")).to_be_disabled()
        expect(page.get_by_text("North no longer has this lamp's key. Reset and pair it.")).to_be_visible()
        expect(page.get_by_role("button", name="Free number 30 of Pond")).to_be_enabled()
        expect(page.get_by_role("button", name="Add Gate")).to_have_count(0)
        self.looks_right(page, "12-cannot-come-back")


if __name__ == "__main__":
    unittest.main()
