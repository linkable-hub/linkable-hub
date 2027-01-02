#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The first setup of a bridge without a key, in a real browser. SHOTS=folder saves pictures of it, at two widths and in both color schemes."""
import json
import os
import pathlib
import re
import unittest

import test_browser as base
from new_home import NORTH, SOUTH, new_home
from playwright.sync_api import expect

OAK, GROUP = (NORTH, "light.oak", "Oak", 1), (NORTH, "light.both", "Both", (1, 2))
SHOTS = os.environ.get("SHOTS")
LOOKS = [(412, "dark"), (320, "light"), (412, "light"), (320, "dark")] if SHOTS else [(412, "dark"), (320, "light")]
# As with larger text in the phone's settings.
BIGGER = "addEventListener('DOMContentLoaded', () => document.documentElement.style.setProperty('-webkit-text-size-adjust', '130%'))"


class Phone:
    """Opens pages as a phone does: only there larger text takes effect."""
    def __init__(self, browser):
        self.browser = browser

    def new_context(self, **how):
        return self.browser.new_context(**how, is_mobile=True)


class FirstKey(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    setUp = lambda self: setattr(self, "browser", Phone(type(self).browser))                                                     # noqa: E731
    serve, open, tearDown, sent, message = (getattr(base.Browser, n) for n in ("serve", "open", "tearDown", "sent", "message"))

    def looks_right(self, page, name):
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0, name)
        ratio, text = page.evaluate(base.CONTRAST)
        self.assertGreaterEqual(ratio, 4.5, (name, text))
        self.assertEqual(page.evaluate("getComputedStyle(document.documentElement).webkitTextSizeAdjust"), "130%")
        small = page.evaluate("""[...document.querySelectorAll('main button, main a, dialog button')].filter(n => getComputedStyle(n, '::after').position !== 'absolute' && n.getClientRects().length && n.getBoundingClientRect().height < 44)
            .map(n => n.textContent || n.className)""")                       # of those the whole card is the link
        self.assertEqual(small, [], name)
        if SHOTS:
            page.wait_for_timeout(300)
            page.screenshot(path=pathlib.Path(SHOTS) / f"{name}.png", full_page=not page.locator("dialog").count())

    def begin(self, where="#/bridges", change=None, width=412, scheme="dark", **how):
        raw = new_home(json.loads((base.HERE / "fixture.json").read_text(encoding="utf-8")), **how)
        if change:
            change(raw)
        made = self.newer.with_name("new.json")
        made.write_text(json.dumps(raw), encoding="utf-8")
        self.network_changed = []
        self.serve(made, prefix="")
        page = self.open(where, width=width, scheme=scheme, prepare=lambda page: page.add_init_script(BIGGER))
        return page

    def end(self, page):
        page.context.close()
        self.doCleanups()

    def one_line(self, page, where=".todo span, .todo button, h1"):
        self.assertEqual(page.evaluate("""where => [...document.querySelectorAll(where)].filter(n => n.getClientRects().length).filter(n => {
            const r = document.createRange(); r.selectNodeContents(n); return new Set([...r.getClientRects()].map(b => Math.round(b.bottom / 8))).size > 1; }).map(n => n.textContent)""", where), [])

    def test_from_the_box_to_a_light(self):
        for width, scheme in LOOKS:
            with self.subTest(width=width, scheme=scheme):
                page, look = self.begin(width=width, scheme=scheme), f"{width}-{scheme}"
                expect(page.get_by_text("No network", exact=True)).to_have_count(1)
                self.one_line(page)
                self.looks_right(page, f"01-bridges-{look}")
                page.get_by_role("link", name="North bridge").click()
                expect(page.get_by_text("No network", exact=True)).to_have_count(1)
                self.one_line(page)
                self.looks_right(page, f"02-bridge-{look}")
                page.evaluate("location.hash = '#/add-light'")
                expect(page.get_by_text("North bridge: no network")).to_be_visible()
                expect(page.get_by_role("button", name="Search")).to_have_count(0)
                self.looks_right(page, f"03-add-light-{look}")
                page.evaluate("location.hash = '#/bridges'")
                page.get_by_role("button", name="Set up North bridge").click()
                dialog = page.get_by_role("dialog")
                expect(dialog.get_by_role("heading", name="Set up")).to_be_visible()
                expect(dialog.locator(".option")).to_have_count(2)
                expect(dialog.get_by_role("button", name="I have BRMesh lamps")).to_be_visible()
                self.looks_right(page, f"04-choose-{look}")
                dialog.get_by_role("button", name="New network").click()
                expect(page).to_have_url(re.compile("#/add-light$"))
                expect(page.get_by_text("North bridge is ready.")).to_be_visible()
                self.assertEqual(self.sent("bridges/setup"), [{"bridge": NORTH, "network": None}])
                expect(page.get_by_role("button", name="Search")).to_be_enabled()
                self.looks_right(page, f"05-add-light-ready-{look}")
                page.get_by_role("button", name="Search").click()
                page.locator("button.found").first.click()
                page.get_by_role("textbox", name="Name", exact=True).fill("Oak")
                badge, text, arrow = (page.locator(f"button.found:first-of-type > {part}").first.bounding_box() for part in (".badge", "div", "svg:last-child"))
                for part in (badge, arrow):                                            # in one row
                    self.assertLess(abs(part["y"] + part["height"] / 2 - text["y"] - text["height"] / 2), 3)
                self.assertTrue(badge["x"] + badge["width"] <= text["x"] and text["x"] + text["width"] <= arrow["x"])
                self.looks_right(page, f"06-found-{look}")
                page.get_by_role("button", name="Pair this lamp").click()
                sure = page.get_by_role("dialog").get_by_role("button", name="Pair this lamp")
                expect(page.locator("dialog [aria-disabled=true]")).to_have_count(0)
                sure.click()
                expect(page.get_by_text("The bridge restarts. Then “Oak” is under Lights.")).to_be_visible(timeout=20000)
                expect(page.get_by_text("ESPHome")).to_have_count(0)
                self.looks_right(page, f"07-paired-{look}")
                page.locator("main").get_by_role("link", name="Lights", exact=True).click()
                expect(page.get_by_text("Oak", exact=True).first).to_be_visible(timeout=20000)
                self.looks_right(page, f"08-lights-{look}")
                page.evaluate("location.hash = '#/networks'")
                expect(page.locator("main").get_by_role("link", name="Home")).to_be_visible()
                self.looks_right(page, f"09-networks-{look}")
                self.end(page)

    def test_the_second_bridge_gets_the_same_network(self):
        for width, scheme in LOOKS:
            with self.subTest(width=width, scheme=scheme):
                page = self.begin(width=width, scheme=scheme, bridges=(NORTH, SOUTH))
                page.get_by_role("button", name="Set up North bridge").click()
                page.get_by_role("dialog").get_by_role("button", name="New network").click()
                expect(page.get_by_text("North bridge is ready.")).to_be_visible()
                expect(page.get_by_text("South: no network")).to_be_visible()          # on the page of a new lamp too
                self.looks_right(page, f"10-second-add-light-{width}-{scheme}")
                page.get_by_role("button", name=re.compile("Set up .*South")).click()
                dialog = page.get_by_role("dialog")
                self.looks_right(page, f"11-second-choose-{width}-{scheme}")
                dialog.get_by_role("button", name="Home").click()
                expect(page.get_by_text("no network")).to_have_count(0)
                sent = self.sent("bridges/setup")
                self.assertEqual([s["bridge"] for s in sent], [NORTH, SOUTH])
                self.assertEqual(page.evaluate("fetch('api/state').then(r => r.json()).then(s => s.view.networks.map(n => n.id))"), [sent[1]["network"]])
                self.end(page)

    def test_brmesh_lamps(self):
        page = self.begin()
        page.get_by_role("button", name="Set up North bridge").click()
        page.get_by_role("dialog").get_by_role("button", name="I have BRMesh lamps").click()
        expect(page).to_have_url(re.compile("#/import$"))
        self.assertEqual(self.sent("bridges/setup"), [])

    def test_controls_are_off(self):
        def show(raw):
            raw["script_services"] = {"garden_show": {}}
        for width, scheme in LOOKS:
            with self.subTest(width=width, scheme=scheme):
                page, look = self.begin("#/lights", width=width, scheme=scheme, lights=(OAK, GROUP), change=show), f"{width}-{scheme}"
                expect(page.get_by_text("No network", exact=True).first).to_be_visible()
                self.assertEqual(page.evaluate("[...document.querySelectorAll('main [role=switch], main input[type=checkbox], main .power button')].filter(n => !n.disabled).map(n => n.outerHTML)"), [])
                self.looks_right(page, f"12-lights-{look}")
                for path, name in (("lamp/light.oak", "13-light"), ("lamp/light.both", "14-group"), ("groups", "14-groups"), ("shows", "15-shows")):
                    page.evaluate("where => location.hash = where", f"#/{path}")
                    expect(page.locator("main").get_by_text("No network", exact=True).first).to_be_visible()
                    expect(page.locator("main input[type=range]")).to_have_count(0)
                    self.looks_right(page, f"{name}-{look}")
                page.evaluate("location.hash = '#/effects'")
                page.wait_for_selector("main .card, main .empty")
                self.looks_right(page, f"15-effects-{look}")
                self.end(page)

    def test_no_clear_answer(self):
        """The bridge has a key by now and nobody knows whether it is the right one: one button, nothing to choose."""
        def begun(raw):
            next(s for s in raw["states"] if s["entity_id"] == "sensor.north_ring")["state"] = "active=1 keys=1 lights=00000000"

        def again(route):
            answer = route.fetch(url=route.request.url.partition("?")[0]).json()
            answer["view"]["setups"] = {NORTH: {"again": True}}
            route.fulfill(json=answer)
        for width, scheme in LOOKS:
            with self.subTest(width=width, scheme=scheme):
                page = self.begin(width=width, scheme=scheme, change=begun)
                page.route("**/api/state?*", again)
                page.reload()
                expect(page.get_by_text("Not confirmed", exact=True)).to_be_visible()
                self.one_line(page)
                self.looks_right(page, f"16-check-{width}-{scheme}")
                page.get_by_role("button", name="Check North bridge").click()
                expect(page.get_by_role("dialog")).to_have_count(0)
                expect(page.get_by_text("This bridge has a key already.")).to_be_visible()
                self.assertEqual(self.sent("bridges/setup"), [{"bridge": NORTH, "network": None}])
                self.problems.clear()
                page.unroute_all(behavior="ignoreErrors")
                self.end(page)


if __name__ == "__main__":
    unittest.main()
