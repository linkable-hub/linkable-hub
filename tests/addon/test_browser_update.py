#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Installing firmware in a real browser, with the preview's made-up bridge. SHOTS=folder saves pictures of it."""
import json
import os
import pathlib
import re
import tempfile
import unittest

import test_browser as base
from fake_bridge import factory, firmware
from newer import SOUTH, newer
from playwright.sync_api import expect

BUILDER = "homeassistant://app/5c53de3b_esphome"


class Update(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open, sent, message, tearDown = base.Browser.serve, base.Browser.open, base.Browser.sent, base.Browser.message, base.Browser.tearDown

    def setUp(self):
        self.problems, self.network_changed = [], []

    def home(self, builder=None, **plan):
        raw = newer(json.loads((base.HERE / "fixture.json").read_text(encoding="utf-8")))
        raw["install"] = plan
        next(d for d in raw["devices"] if d["id"] == SOUTH)["configuration_url"] = builder
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        file = pathlib.Path(folder.name) / "home.json"
        file.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(file)

    def looks_right(self, page, name):
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0, name)
        ratio, text = page.evaluate(base.CONTRAST)
        self.assertGreaterEqual(ratio, 4.5, (name, text))
        small = page.evaluate("[...document.querySelectorAll('main button, main a, main label.file')].filter(n => n.getBoundingClientRect().height < 44).map(n => n.textContent)")
        self.assertEqual(small, [], name)
        if os.environ.get("SHOTS"):
            page.screenshot(path=pathlib.Path(os.environ["SHOTS"]) / f"{name}.png", full_page=True)

    def choose(self, page, data):
        page.locator("input[type=file]").set_input_files({"name": "firmware.ota.bin", "mimeType": "application/octet-stream", "buffer": data})

    def yes(self, page, text):
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("button", name=text, exact=True).wait_for()
        dialog.locator("[aria-disabled]").wait_for(state="detached")
        dialog.get_by_role("button", name=text, exact=True).click()

    def fill(self, page, secret=""):
        expect(page.get_by_text("File: ble-bridge-south, LinkaBLE 0.2.0-beta.4, ESPHome 2026.12.3")).to_be_visible()
        page.get_by_label("Encryption key or OTA password").fill(secret)
        page.get_by_role("button", name="Continue").click()

    def test_from_the_notice_to_the_end(self):
        for scheme, width in (("dark", 412), ("light", 412), ("dark", 360)):
            with self.subTest(scheme=scheme, width=width):
                self.home(BUILDER, password="made-up")
                shot = lambda name: self.looks_right(page, f"{name}-{scheme}-{width}")
                page = self.open("#/bridges", width=width, scheme=scheme)
                shot("1-bridges")
                page.get_by_role("link", name=re.compile("is available Update")).click()
                expect(page.get_by_role("heading", level=1)).to_have_text("BLE Bridge South")
                link = page.get_by_role("link", name="Open ESPHome Device Builder")
                self.assertEqual((link.get_attribute("href"), link.get_attribute("target")), ("/app/5c53de3b_esphome", "_top"))
                expect(page.get_by_text("refresh: 0s")).to_be_visible()
                shot("2-two-ways")
                self.choose(page, firmware(size=300_000))
                expect(page.get_by_label("Address of the bridge")).to_have_value("ble-bridge-south" + ".local")
                page.get_by_label("Encryption key or OTA password").fill("made-up")
                shot("3-file")
                page.get_by_role("button", name="Continue").click()
                expect(page.get_by_role("dialog").get_by_text("the lamps of this bridge can't be controlled")).to_be_visible()
                expect(page.get_by_role("dialog").get_by_text("The device at this address did not say its name")).to_have_count(0)
                if os.environ.get("SHOTS"):
                    page.screenshot(path=pathlib.Path(os.environ["SHOTS"]) / f"4-confirm-{scheme}-{width}.png")
                self.yes(page, "Install")
                expect(page.get_by_role("heading", name="Sending the firmware…")).to_be_visible()
                expect(page.get_by_text(re.compile(r"^[1-9]\d?%$"))).to_be_visible()
                shot("5-sending")
                page.reload()                                                        # in the middle: the add-on goes on, and the page shows it again
                expect(page.get_by_role("heading", name="Sending the firmware…")).to_be_visible()
                expect(page.locator("input[type=file]")).to_have_count(0)
                page.evaluate("location.hash = '#/bridges'")
                expect(page.locator(".todo", has_text=re.compile(r"Installing firmware"))).to_be_visible()
                page.locator(".todo", has_text="Installing firmware").click()
                expect(page.get_by_role("heading", name="Waiting for the bridge to start again…")).to_be_visible(timeout=12000)
                shot("6-restarting")
                expect(page.get_by_role("heading", name="Installed", exact=True)).to_be_visible(timeout=12000)
                expect(page.get_by_text("BLE Bridge South is back with the new firmware 0.2.0-beta.4.")).to_be_visible()
                shot("7-installed")
                self.assertEqual([s["secret"] for s in self.sent("update/start")], ["made-up"])
                self.assertEqual(page.evaluate("JSON.stringify([{...localStorage}, {...sessionStorage}])").count("made-up"), 0)
                page.get_by_role("button", name="OK").click()
                expect(page.get_by_role("heading", name="Installed", exact=True)).to_have_count(0)
                page.evaluate("location.hash = '#/bridges'")
                expect(page.get_by_text("is available")).to_have_count(0)

    def test_how_else_it_ends(self):
        for plan, secret, title, text in (({"end": "other"}, "", "Not installed", "but not with the firmware from the file"),
                                          ({"end": "lost"}, "", "The bridge did not come back", "Unplug it, wait 10 seconds"),
                                          ({"password": "made-up"}, "wrong", "Not installed", "did not take the key or password")):
            with self.subTest(title=title, text=text):
                self.home(**plan)
                page = self.open(f"#/update/{SOUTH}")
                expect(page.get_by_text("Home Assistant knows of no Device Builder")).to_be_visible()
                self.choose(page, firmware(size=100_000))
                self.fill(page, secret)
                self.yes(page, "Install")
                expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible(timeout=20000)
                expect(page.get_by_text(text)).to_be_visible()
                self.looks_right(page, f"8-{plan.get('end', 'password')}")
                expect(page.locator("input[type=file]")).to_have_count(1)           # it can be tried again

    def test_files_that_do_not_fit(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        for data, text in ((factory(firmware()), "This is the factory file"), (firmware(node="garden-shed"), "This file is for another bridge: garden-shed."), (b"hello", "not firmware"),
                           (firmware()[:-100], "not complete"), (bytes(8 * 1024 * 1024 + 1), "too large")):
            self.choose(page, data)
            expect(page.locator("#toast")).to_contain_text(text)
            expect(page.get_by_role("button", name="Continue")).to_have_count(0)
        self.problems = [p for p in self.problems if "400" not in p]
        self.assertEqual(self.sent("update/start"), [])

    def test_the_address(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        self.choose(page, firmware())
        page.get_by_label("Address of the bridge").fill("other")
        self.fill(page)
        expect(page.locator("#toast")).to_contain_text("There is another device at this address.")
        page.get_by_label("Address of the bridge").fill("quiet")
        page.get_by_role("button", name="Continue").click()
        expect(page.get_by_role("dialog").get_by_text("did not say its name")).to_be_visible()
        page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
        self.assertEqual(self.sent("update/start"), [])
        self.assertEqual(page.get_by_label("Address of the bridge").input_value(), "quiet")
        page.evaluate("location.hash = '#/bridges'")
        page.evaluate(f"location.hash = '#/update/{SOUTH}'")
        expect(page.get_by_role("button", name="Continue")).to_have_count(0)         # forgotten
        page.wait_for_timeout(300)
        self.assertEqual(len(self.sent("update/forget")), 1)
        self.problems = [p for p in self.problems if "400" not in p]

    def test_without_a_notice_and_an_older_file(self):
        self.home()
        page = self.open("#/bridges")
        page.get_by_role("button", name="Details of North bridge").click()
        page.get_by_role("link", name="Install firmware").click()
        self.choose(page, firmware(node="ble-bridge-north", version="0.1.0", chip=9))
        expect(page.get_by_text("Older than now")).to_be_visible()
        page.get_by_role("button", name="Continue").click()
        expect(page.get_by_role("dialog").get_by_text("This is an older version than the one that runs now")).to_be_visible()

    def test_the_add_on_starts_again_in_the_middle(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        self.choose(page, firmware(size=100_000))
        self.fill(page)
        self.yes(page, "Install")
        expect(page.get_by_role("heading", name="Sending the firmware…")).to_be_visible()
        self.home()                                                                   # another one, which knows nothing of it
        expect(page.get_by_role("heading", name="The add-on was restarted")).to_be_visible(timeout=10000)


if __name__ == "__main__":
    unittest.main()
