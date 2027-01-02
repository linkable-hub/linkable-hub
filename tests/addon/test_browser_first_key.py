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
from new_home import NORTH, SOUTH, new_home, says_name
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
                self.assertEqual(self.sent("bridges/setup"), [{"bridge": NORTH, "network": None, "lost": []}])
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

    @staticmethod
    def other_name(raw):
        next(d for d in raw["devices"] if d["id"] == NORTH).update(name="First key test", name_by_user=None)
        raw["esphome_services"].update({s.replace("ble_bridge_north", "old_board"): {} for s in [*raw["esphome_services"]] if "north" in s})

    def test_another_name_in_esphome(self):
        for width, scheme in LOOKS:
            with self.subTest(width=width, scheme=scheme):
                page, look = self.begin(change=self.other_name, says=False, width=width, scheme=scheme), f"{width}-{scheme}"
                expect(page.locator(".bridge .todo")).to_have_text(["No networkSet up"])                     # one thing to do, not two
                page.evaluate("location.hash = '#/add-light'")
                expect(page.get_by_text("First key test: no network")).to_be_visible()
                page.get_by_role("button", name="Set up First key test").click()
                dialog = page.get_by_role("dialog")
                expect(dialog.locator("h2, p, .option")).to_have_text(["Name in ESPHome", "Pick what “name:” says in the ESPHome configuration of First key test.", "ble-bridge-north", "old-board"])
                self.looks_right(page, f"22-name-{look}")
                dialog.get_by_role("button", name="ble-bridge-north").click()
                expect(dialog.get_by_role("heading", name="Set up")).to_be_visible()                       # and on it goes
                self.assertEqual(self.sent("bridge"), [{"bridge": NORTH, "actions": "ble_bridge_north"}])
                dialog.get_by_role("button", name="New network").click()
                expect(page.get_by_text("First key test is ready.")).to_be_visible()
                expect(page.get_by_role("button", name="Search")).to_be_enabled()
                self.end(page)

    def test_no_question_if_the_bridge_says_its_name(self):
        def change(raw):
            self.other_name(raw)
            says_name(raw, NORTH, "ble-bridge-north")
        page = self.begin(change=change, says=False)
        page.get_by_role("button", name="Set up First key test").click()
        page.get_by_role("dialog").get_by_role("button", name="New network").click()
        expect(page.get_by_text("First key test is ready.")).to_be_visible()
        self.assertEqual(self.sent("bridge"), [])

    def test_two_with_one_name(self):
        def change(raw):
            for device in (NORTH, SOUTH):
                says_name(raw, device, "ble-bridge-north")
        page = self.begin(change=change, bridges=(NORTH, SOUTH), says=False)
        expect(page.locator(".bridge").get_by_text("Two bridges have this name in ESPHome.")).to_have_count(2)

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

    def test_the_wrong_network(self):
        """It can be another one until the first lamp is paired: the pencil on the bridge's page."""
        def ask_once(route):                                                           # the bridge has the key for a lamp that nobody here knows
            route.fulfill(json={"lost": [7]})
        for width, scheme in LOOKS:
            with self.subTest(width=width, scheme=scheme):
                page, look = self.begin(width=width, scheme=scheme, bridges=(NORTH, SOUTH)), f"{width}-{scheme}"
                for name in ("North", "South"):
                    page.evaluate("location.hash = '#/bridges'")
                    page.get_by_role("button", name=re.compile(f"Set up .*{name}")).click()
                    page.get_by_role("dialog").get_by_role("button", name="New network").click()
                    expect(page.get_by_text(re.compile(f"{name}.* is ready"))).to_be_visible()
                page.evaluate("where => location.hash = where", f"#/bridge/{NORTH}")
                row, pencil, dialog = page.locator("dl.rows > div", has_text="Network"), page.get_by_role("button", name="Set network"), page.get_by_role("dialog")
                expect(row.locator("dd")).to_have_text("Home")
                self.one_line(page, "h1, .settings dl > div:nth-child(3) > *")
                self.looks_right(page, f"17-network-{look}")
                pencil.click()
                expect(dialog.get_by_role("heading", name="Network")).to_be_visible()
                self.assertEqual(dialog.locator(".option").evaluate_all("all => all.map(n => n.children[1].firstChild.textContent)"), ["Home 2", "New network", "I have BRMesh lamps"])      # not the one it has
                self.looks_right(page, f"18-other-network-{look}")
                page.route("**/api/bridges/network", ask_once, times=1)
                dialog.get_by_role("button", name="Home 2").click()
                expect(dialog.get_by_role("heading", name="Leave Home?")).to_be_visible()
                expect(dialog.get_by_text("North bridge loses lamp 7.")).to_be_visible()
                expect(page.locator("dialog [aria-disabled=true]")).to_have_count(0)
                self.looks_right(page, f"19-leave-{look}")
                dialog.get_by_role("button", name="Cancel").click()
                expect(row.locator("dd")).to_have_text("Home")
                pencil.click()
                dialog.get_by_role("button", name="Home 2").click()
                expect(row.locator("dd")).to_have_text("Home 2")
                self.looks_right(page, f"20-changed-{look}")
                self.assertEqual(page.evaluate("fetch('api/state').then(r => r.json()).then(s => s.view.networks.map(n => n.name))"), ["Home 2"])
                self.end(page)

    def test_lamps_the_user_gives_up(self):
        page, asked = self.begin(), []
        page.get_by_role("button", name="Set up North bridge").click()
        page.get_by_role("dialog").get_by_role("button", name="New network").click()
        expect(page).to_have_url(re.compile("#/add-light$"))
        page.route("**/api/bridges/network", lambda route: (asked.append(route.request.post_data_json), route.fulfill(json={"network": "x"} if len(asked) > 1 else {"lost": [7, 9]})))
        page.evaluate("where => location.hash = where", f"#/bridge/{NORTH}")
        page.get_by_role("button", name="Set network").click()
        page.get_by_role("dialog").get_by_role("button", name="New network").click()
        expect(page.get_by_text("North bridge loses lamps 7, 9.")).to_be_visible()
        expect(page.locator("dialog [aria-disabled=true]")).to_have_count(0)
        page.get_by_role("dialog").get_by_role("button", name="Leave").click()
        expect(page.get_by_text("Saved.")).to_be_visible()
        self.assertEqual([(a["bridge"], a["network"], a["lost"]) for a in asked], [(NORTH, None, []), (NORTH, None, [7, 9])])

    def test_a_lamp_without_a_light(self):
        """The bridge paired the lamp and then could not make a light for it: no promise of one."""
        def late(route):
            answer = route.fetch().json()
            if answer["view"]["pair"]["session"]:
                answer["view"]["pair"]["session"].update(state="done", light=None, name="Oak", why=None)
            route.fulfill(json=answer)
        page = self.begin()
        page.get_by_role("button", name="Set up North bridge").click()
        page.get_by_role("dialog").get_by_role("button", name="New network").click()
        page.get_by_role("button", name="Search").click()
        page.locator("button.found").first.wait_for()
        page.route("**/api/state*", late)
        page.reload()
        expect(page.get_by_text("One step is left")).to_be_visible()
        expect(page.get_by_text("The bridge restarts")).to_have_count(0)
        page.unroute_all(behavior="ignoreErrors")

    def test_an_offer_without_a_free_slot(self):
        """The bridge pairs such a lamp too, so the page says before that it gets no light. And it says when the name was not taken."""
        def full(raw):
            for entity, state in (("ring", "active=1 keys=1 lights=00000000"), ("slots", "20/20"), ("offers", "ask|7,2aad00000001,43169,-61,ask,;8,2aad00000002,43050,-70,paired,name;")):
                next(s for s in raw["states"] if s["entity_id"] == f"sensor.north_{entity}")["state"] = state
        for width, scheme in LOOKS:
            with self.subTest(width=width, scheme=scheme):
                page = self.begin(width=width, scheme=scheme, change=full)
                expect(page.get_by_text("The bridge did not take the name.")).to_be_visible()
                page.get_by_role("button", name="Add", exact=True).first.click()
                page.get_by_role("button", name="Pair this lamp").click()
                expect(page.get_by_role("dialog").get_by_text("No free lamp slot on the bridge.")).to_be_visible()
                self.looks_right(page, f"21-offer-full-{width}-{scheme}")
                self.end(page)

    def test_a_reset_lamp_that_has_its_slot(self):
        """All slots are in use, and one of them is its own."""
        def full(raw):
            for entity, state in (("ring", "active=1 keys=1 lights=00000000"), ("slots", "20/20"), ("offers", "ask|7,2aad00000001,43169,-61,ask,known;")):
                next(s for s in raw["states"] if s["entity_id"] == f"sensor.north_{entity}")["state"] = state

        def late(route):
            answer = route.fetch().json()
            for offer in answer.get("view", {}).get("offers", ()):  # no view: nothing changed since the last answer
                offer["lamps"][0]["slot"] = True
            route.fulfill(json=answer)
        page = self.begin(change=full)
        page.route("**/api/state*", late)
        page.reload()
        page.get_by_role("button", name="Add", exact=True).first.click()
        for number, shown in (("7", 0), ("8", 1)):
            page.get_by_label("Lamp number").fill(number)
            page.get_by_role("button", name="Pair this lamp").click()
            expect(page.get_by_role("dialog").get_by_text("If BRMesh has it, that app loses it.")).to_be_visible()
            expect(page.get_by_role("dialog").get_by_text("No free lamp slot on the bridge.")).to_have_count(shown)
            expect(page.locator("dialog [aria-disabled=true]")).to_have_count(0)
            page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
            expect(page.get_by_role("dialog")).to_have_count(0)
        page.unroute_all(behavior="ignoreErrors")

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
                self.assertEqual(self.sent("bridges/setup"), [{"bridge": NORTH, "network": None, "lost": []}])
                self.problems.clear()
                sent = []                                                             # a lamp was paired on the old key meanwhile
                page.route("**/api/bridges/setup", lambda route: (sent.append(route.request.post_data_json["lost"]), route.fulfill(json={"lost": [5], "from": "Home"} if len(sent) == 1 else {"network": "x"})))
                page.get_by_role("button", name="Check North bridge").click()
                expect(page.get_by_role("heading", name="Leave Home?")).to_be_visible()
                expect(page.get_by_text("North bridge loses lamp 5.")).to_be_visible()
                expect(page.locator("dialog [aria-disabled=true]")).to_have_count(0)
                page.get_by_role("dialog").get_by_role("button", name="Leave").click()
                expect(page.get_by_text("North bridge is ready.")).to_be_visible()
                self.assertEqual(sent, [[], [5]])
                page.unroute_all(behavior="ignoreErrors")
                self.end(page)


if __name__ == "__main__":
    unittest.main()
