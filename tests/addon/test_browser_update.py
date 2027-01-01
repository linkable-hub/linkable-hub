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
    altered = base.Browser.altered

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
                expect(page.get_by_role("dialog").get_by_text("The bridge was found at ble-bridge-south" + ".local.")).to_be_visible()
                expect(page.get_by_role("dialog").get_by_text("The device at this address did not say its name")).to_have_count(0)
                expect(page.locator("[data-k=next]")).to_have_text("Continue")       # nothing goes on behind it
                page.get_by_role("dialog").locator("[aria-disabled]").wait_for(state="detached")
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
        expect(page.get_by_role("dialog").get_by_text("was found")).to_have_count(0)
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

    def ready(self, page, **kind):
        self.choose(page, firmware(**kind))
        expect(page.get_by_role("button", name="Continue")).to_be_visible()

    def slow(self, page, path):
        """Requests for path wait until the function that this gives back is called."""
        waiting = []
        page.route(f"**/api/{path}", lambda route: waiting.append(route))
        def go_on():
            waiting[0].continue_()
            page.unroute(f"**/api/{path}")
        return go_on

    def test_typing_goes_on_while_the_page_is_drawn_again(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        self.altered(page, lambda view: None)                                       # every answer is a new one
        self.ready(page)
        secret = page.get_by_label("Encryption key or OTA password")
        self.assertEqual(secret.get_attribute("type"), "password")
        for field in (page.get_by_label("Address of the bridge"), secret):
            field.fill("abcd")
            field.evaluate("n => { n.setSelectionRange(2, 2); n.old = true; }")
            page.wait_for_function("k => !document.querySelector(`[data-k=${k}]`).old", arg=field.get_attribute("data-k"), timeout=8000)
            page.keyboard.type("X")
            self.assertEqual(field.input_value(), "abXcd")

    def test_leaving_while_it_works(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        go_on = self.slow(page, "update/read")
        self.choose(page, firmware())
        expect(page.get_by_text("Reading…")).to_be_visible()
        expect(page.locator("input[type=file]")).to_be_disabled()
        page.evaluate("location.hash = '#/update/dev-north'")
        expect(page.get_by_role("heading", level=1)).to_have_text("North bridge")
        with page.expect_response("**/api/update/forget"):
            go_on()
        expect(page.get_by_text("Choose the file")).to_be_visible()
        expect(page.get_by_role("button", name="Continue")).to_have_count(0)
        page.evaluate(f"location.hash = '#/update/{SOUTH}'")
        self.ready(page)
        late = []                                                                    # here the answer is on its way, so the add-on has said yes
        page.route("**/api/update/check", lambda route: late.append((route, route.fetch())))
        page.get_by_role("button", name="Continue").click()
        expect(page.get_by_role("button", name="Looking for the bridge…")).to_be_disabled()
        expect(page.get_by_role("dialog")).to_have_count(0)                          # no question before the bridge was found
        page.evaluate("location.hash = '#/bridges'")
        expect(page.get_by_role("heading", level=1)).to_have_text("Bridges")
        self.assertTrue(late[0][1].ok)
        late[0][0].fulfill(response=late[0][1])
        page.wait_for_timeout(500)
        expect(page.get_by_role("dialog")).to_have_count(0)
        self.problems = [p for p in self.problems if "400" not in p]

    def test_what_was_typed(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        self.ready(page)
        page.get_by_label("Address of the bridge").fill("my-bridge")
        page.get_by_label("Encryption key or OTA password").fill("made-up")
        page.route("**/api/update/start", lambda route: route.fulfill(status=409, json={"error": "A light show is running. Stop it first."}))
        page.get_by_role("button", name="Continue").click()
        self.yes(page, "Install")
        expect(page.locator("#toast")).to_contain_text("A light show is running")
        expect(page.get_by_role("button", name="Continue")).to_be_enabled()
        self.assertEqual([page.get_by_label(n).input_value() for n in ("Address of the bridge", "Encryption key or OTA password")], ["my-bridge", "made-up"])
        page.unroute("**/api/update/start")
        page.get_by_role("button", name="Continue").click()
        self.yes(page, "Install")
        expect(page.get_by_role("heading", name="Installed", exact=True)).to_be_visible(timeout=20000)
        expect(page.get_by_text("Choose the file")).to_be_visible()
        self.ready(page)
        self.assertEqual([page.get_by_label(n).input_value() for n in ("Address of the bridge", "Encryption key or OTA password")], ["ble-bridge-south" + ".local", ""])
        self.problems = [p for p in self.problems if "409" not in p]

    def test_the_answer_to_the_start_is_lost(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        self.ready(page)
        page.get_by_label("Encryption key or OTA password").fill("made-up")
        def lost(route):
            route.fetch()                                                            # the add-on begins, the page hears nothing
            route.abort()
        page.route("**/api/update/start", lost)
        page.get_by_role("button", name="Continue").click()
        self.yes(page, "Install")
        expect(page.get_by_role("heading", name="Installed", exact=True)).to_be_visible(timeout=20000)
        expect(page.get_by_text("Choose the file")).to_be_visible()
        self.ready(page)
        self.assertEqual(page.get_by_label("Encryption key or OTA password").input_value(), "")
        self.problems = [p for p in self.problems if "ERR_FAILED" not in p]

    def test_an_install_on_another_bridge(self):
        self.home()
        page = self.open("#/update/dev-north")
        def other(view):
            view["install"] = {"id": "1", "bridge": SOUTH, "name": "BLE Bridge South", "state": "sending", "percent": 40, "text": None, "before": None, "active": True, "file": {"version": None}}
            view["installs"]["dev-north"]["problem"] = "New firmware is being installed on BLE Bridge South. Wait until that is done."
        self.altered(page, other)
        expect(page.get_by_text("New firmware is being installed on BLE Bridge South.")).to_be_visible(timeout=8000)
        expect(page.get_by_text("Sending the firmware…")).to_have_count(0)
        expect(page.locator("input[type=file]")).to_be_disabled()
        page.evaluate("location.hash = '#/bridges'")
        expect(page.locator(".bridge", has_text="North bridge").first.get_by_text("Installing firmware")).to_have_count(0)
        expect(page.locator(".bridge", has=page.get_by_role("heading", name="BLE Bridge South")).get_by_text("Installing firmware, 40%")).to_be_visible()

    def test_something_else_starts_after_the_file_was_read(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        self.ready(page)
        self.altered(page, lambda view: view["installs"][SOUTH].update(problem="A light show is running. Stop it first."))
        expect(page.get_by_text("A light show is running. Stop it first.")).to_be_visible(timeout=8000)
        expect(page.get_by_role("button", name="Continue")).to_be_disabled()
        expect(page.locator("input[type=file]")).to_be_disabled()

    def test_the_steps_for_device_builder(self):
        for newest, version, want, others in (("0.2.0", "0.2.0-beta.4", "has to be v0.2.0, in every place", 0), ("0.3.0-beta.1", "0.2.0", "has to be beta, in every place", 1), ("0.2.0", None, "has to be v0.2.0,", 0)):
            with self.subTest(newest=newest, version=version):
                self.home()
                page = self.open("#/bridges")
                self.altered(page, lambda view: next(b for b in view["bridges"] if b["id"] == SOUTH).update(firmware={"version": version, "newest": newest, "state": "update", "waiting": []}))
                expect(page.get_by_text(f"Firmware {newest} is available").first).to_be_visible(timeout=8000)
                page.evaluate(f"location.hash = '#/update/{SOUTH}'")
                expect(page.get_by_text(want)).to_be_visible()
                expect(page.get_by_text("refresh: 0s")).to_have_count(others)
                expect(page.get_by_text("add linkable_firmware to the components:")).to_have_count(int(version is None))
                self.looks_right(page, f"9-steps-{newest}-{version}")

    def test_when_nobody_can_tell(self):
        for now, before, text in (("0.2.0-beta.4", "0.2.0-beta.4", "it says 0.2.0-beta.4, as before."), ("0.2.0-beta.4", "0.1.0", "it says 0.2.0-beta.4."), (None, None, "it does not say its version.")):
            with self.subTest(now=now, before=before):
                self.home()
                page = self.open(f"#/update/{SOUTH}")
                def unsure(view):
                    view["install"] = {"id": "1", "bridge": SOUTH, "name": "BLE Bridge South", "state": "unsure", "percent": 100, "text": None, "before": before, "active": False, "file": {"version": "0.2.0-beta.4"}}
                    next(b for b in view["bridges"] if b["id"] == SOUTH)["firmware"]["version"] = now
                self.altered(page, unsure)
                expect(page.get_by_role("heading", name="The bridge is back")).to_be_visible(timeout=8000)
                expect(page.get_by_text("can't tell whether it runs the firmware from the file: " + text)).to_be_visible()

    def test_what_the_page_says_by_itself(self):
        self.home()
        page = self.open(f"#/update/{SOUTH}")
        self.choose(page, bytes(8 * 1024 * 1024 + 1))
        expect(page.locator("#toast")).to_contain_text("This file is too large for a bridge.")
        page.wait_for_timeout(300)
        self.assertEqual(self.sent("update/read"), [])                              # it does not even leave the browser
        self.ready(page, version=None)
        expect(page.get_by_text("The file does not say a LinkaBLE version.")).to_be_visible()
        self.ready(page)
        expect(page.get_by_text("The file does not say a LinkaBLE version.")).to_have_count(0)
        title, text = page.evaluate("[document.querySelector('.update h2'), document.querySelector('.update p')].map(n => { const s = getComputedStyle(n); return [parseFloat(s.fontSize), +s.fontWeight]; })")
        self.assertTrue(title[0] > text[0] and title[1] > text[1], (title, text))
        page.evaluate("location.hash = '#/bridges'")
        self.altered(page, lambda view: next(b for b in view["bridges"] if b["id"] == SOUTH).update(bluetooth=True))
        page.get_by_role("button", name="Details of BLE Bridge South").click()
        expect(page.get_by_text("The Bluetooth adapter of the computer")).to_be_visible(timeout=8000)
        expect(page.get_by_role("link", name="Install firmware")).to_have_count(0)
        page.evaluate(f"location.hash = '#/update/{SOUTH}'")
        expect(page.get_by_text("This bridge is not there any more.")).to_be_visible()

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
