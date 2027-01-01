# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""One lamp that several bridges reach, and the network map, in a real browser."""
import base64
import copy
import itertools
import json
import pathlib
import random
import re
import time
import unittest

import property_picture
import test_browser as base
from map_home import BRIDGES, GARAGE, GARDEN, HOUSE, crowd, home
from newer import entity
from playwright.sync_api import expect
from twin_home import twins

FIXTURE = json.loads((base.HERE / "fixture.json").read_text(encoding="utf-8"))
SMALL = "[...document.querySelectorAll('main button, main a.plain')].filter(n => n.getBoundingClientRect().height < 44).map(n => n.textContent)"
A, B, N, W = "light.oak_1", "light.south_oak_1", "light.oak_2", "light.west_oak"


class OneLamp(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open, tearDown, sent = base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent
    run, message = base.Browser.run, base.Browser.message

    def setUp(self):
        self.home()

    def home(self, change=None):
        raw = twins(copy.deepcopy(FIXTURE))
        if change:
            change(raw)
        path = pathlib.Path(self.newer).with_name("twins.json")
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(path)

    def many(self, raw):
        """Oak 10 at the West bridge too: with two numbers alike there is one answer for both."""
        row, state = (next(r for r in raw[t] if r["entity_id"] == W) for t in ("entities", "states"))
        raw["entities"].append({**row, "entity_id": "light.west_oak_ten", "unique_id": "made-up-light-west_oak_ten", "original_name": "Old oak ten"})
        raw["states"].append({**state, "entity_id": "light.west_oak_ten"})
        raw["events"].append(entity("dev-west", "west_oak_ten", "10"))

    def test_fits_and_can_be_read(self):
        self.home(self.many)
        for scheme in ("dark", "light"):
            for width in (320, 412, 1400):
                for where in ("#/lights", "#/same", f"#/lamp/{A}"):
                    with self.subTest(scheme=scheme, width=width, page=where):
                        page = self.open(where, width=width, scheme=scheme)
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
                        ratio, text = page.evaluate(base.CONTRAST)
                        self.assertGreaterEqual(ratio, 4.5, text)
                        self.assertEqual(page.evaluate(SMALL), [])
                        page.context.close()

    def test_one_entry(self):
        page = self.open(view="normal")
        expect(page.get_by_role("link", name="Oak 1", exact=True)).to_have_count(1)
        expect(page.get_by_role("link", name="Oak 1 south", exact=True)).to_have_count(0)
        page.get_by_role("button", name="Oak 1: Off", exact=True).click()
        self.assertEqual(self.sent("light"), [{"lamps": [A], "change": {"on": False}}])
        page.goto(self.url + "#/lamp/light.all_oaks")
        expect(page.locator(".card", has=page.get_by_role("heading", name="Its lamps")).get_by_role("listitem")).to_have_count(3)

    def test_the_lamp_page(self):
        page = self.open(f"#/lamp/{A}")
        ways = page.get_by_role("region", name="2 bridges reach this lamp")
        expect(ways.get_by_role("heading", level=3)).to_have_text(["North bridgeIn use", "BLE Bridge South"])
        expect(ways.get_by_text("-52 dBm")).to_be_visible()
        expect(page.get_by_role("heading", name="Signal at each bridge")).to_have_count(0)
        ways.get_by_role("button", name="Choose the bridge").click()
        page.get_by_role("dialog").get_by_role("button", name="BLE Bridge South").click()
        expect(ways.get_by_role("heading", level=3)).to_have_text(["North bridge", "BLE Bridge SouthIn use"])
        expect(ways.get_by_role("button", name="Choose the bridge")).to_be_focused()
        ways.get_by_role("button", name="Choose the bridge").click()
        expect(page.get_by_role("dialog").get_by_role("button", name="BLE Bridge South")).to_have_attribute("aria-pressed", "true")
        page.get_by_role("dialog").get_by_role("button", name="Automatic").click()
        expect(ways.get_by_text("Automatic")).to_be_visible()
        page.wait_for_timeout(300)
        self.assertEqual((self.sent("lamp/sender"), self.sent("way")), ([{"lamp": A, "bridge": "dev-south"}], [{"lamp": A, "way": None}]))

    def linked(self, route, tells=True, pin=None):
        """Oak 1 has a light at North and at South, and North can let South send."""
        def change(raw):
            raw["esphome_services"]["ble_bridge_north_fastcon_send_from"] = {}
            if tells:
                raw["events"].append({**(told := entity("dev-north", "oak_1", "1")), "ago_s": 1, "data": {**told["data"], "send_from": route, "send_from_why": ""}})
            if pin:
                raw["settings"] = {**raw.get("settings", {}), "pins": {pin: 1700000000000}}
        self.home(change)

    def test_lamp_page_and_map_agree(self):
        """Automatic uses North's light, but North lets South send: every place says South. With a choice too, and where nobody tells."""
        for route, tells, pin, now in (("other", True, None, "BLE Bridge South"), ("this", True, None, "North bridge"), ("other", True, A, "BLE Bridge South"),
                                       ("", False, None, "North bridge")):
            with self.subTest(route=route, pin=pin):
                self.linked(route, tells, pin)
                page = self.open(f"#/lamp/{A}")
                ways = page.get_by_role("region", name="2 bridges reach this lamp")
                expect(ways.get_by_role("heading", level=3)).to_have_text([n + "In use" * (n == now) for n in ("North bridge", "BLE Bridge South")])
                expect(ways.locator("dl")).to_contain_text(now if pin else f"Automaticnow {now}")
                page.goto(self.url + "#/map")
                page.locator("svg.map").get_by_role("button", name="Oak 1").first.click()
                why = ", because you chose it" if pin else ". That is set on North bridge" if route == "other" else ". The add-on chose it"
                expect(page.get_by_text(f"Sent by {now}{why}.")).to_be_visible()
                page.context.close()

    def test_automatic_takes_back_what_the_bridge_was_told(self):
        """The way the page really goes. test_sender.py has what the two requests do: both bridges are set, and "Automatic" leaves nothing behind.
        A bridge that works is kept for a while, so South still sends right afterwards, and the page says so."""
        self.linked("this")
        for where, button in ((f"#/lamp/{A}", "Choose the bridge"), ("#/map", None)):
            with self.subTest(page=where):
                page = self.open(where)
                if not button:
                    page.locator("svg.map").get_by_role("button", name="Oak 1").first.click()

                def pick(name):
                    page.get_by_role("button", name=button or re.compile("^(Choose|Change) bridge$")).click()
                    page.get_by_role("dialog", name="Send commands from").get_by_role("button", name=name).click()

                def server():
                    lamp = next(l for l in page.evaluate("fetch('api/state').then(r => r.json())")["view"]["lamps"] if l["id"] == A)
                    return lamp["pinned"], lamp["used"], lamp["sender"]["now"]
                pick("BLE Bridge South")
                expect(page.get_by_text("Changing to")).to_have_count(0)
                expect(page.get_by_text("now North bridge")).to_have_count(0)
                expect(page.get_by_text("The add-on chose it")).to_have_count(0)
                self.assertEqual(server(), (B, B, "dev-south"))
                pick("Automatic")
                expect(page.get_by_text("now BLE Bridge South" if button else "Sent by BLE Bridge South. The add-on chose it.")).to_be_visible()
                self.assertEqual(server(), (None, B, "dev-south"))
                self.assertEqual((self.sent("lamp/sender"), self.sent("way")), ([{"lamp": A, "bridge": "dev-south"}], [{"lamp": A, "way": None}]))
                page.context.close()

    def test_the_page_goes_on_while_a_bridge_is_told(self):
        """The bridge can take seconds to answer: what is pressed meanwhile shows at once."""
        self.linked("this")
        for bridge, path in (("BLE Bridge South", "lamp/sender"), ("Automatic", "way")):
            with self.subTest(bridge=bridge):
                page, held = self.open(f"#/lamp/{A}"), []
                page.route(f"**/api/{path}", lambda route: held.append(route))
                page.get_by_role("button", name="On", exact=True).click()
                expect(page.locator(".card.now")).to_contain_text("On")
                page.get_by_role("button", name="Choose the bridge").click()
                page.get_by_role("dialog").get_by_role("button", name=bridge).click()
                expect(page.get_by_text(f"Changing to {bridge}. This takes a few seconds.")).to_be_visible()
                page.get_by_role("button", name="Off", exact=True).click()
                expect(page.locator(".card.now .sum b")).to_have_text("Off")
                self.assertEqual(len(held), 1)
                held[0].fulfill(json={"done": 1})
                expect(page.get_by_text("Changing to")).to_have_count(0)
                page.context.close()

    def test_nothing_moves_while_a_bridge_is_told(self):
        """Somebody who is about to press a control must not hit another one."""
        self.linked("this")
        where = "[...document.querySelectorAll('main button, main a, main input, main h2')].map(n => [n.textContent, Math.round(n.getBoundingClientRect().top)])"
        for address, open_ in ((f"#/lamp/{A}", "Choose the bridge"), ("#/map", "Choose bridge")):
            with self.subTest(page=address):
                page, held = self.open(address, width=360), []
                page.route("**/api/lamp/sender", lambda route: held.append(route))
                if address == "#/map":
                    page.locator("svg.map").get_by_role("button", name="Oak 1").first.click()
                button = page.get_by_role("button", name=open_)
                expect(button).to_be_visible()
                page.evaluate("document.fonts.ready.then(() => 0)")
                before, at = page.evaluate(where), button.bounding_box()
                button.click()
                page.get_by_role("dialog", name="Send commands from").get_by_role("button", name="BLE Bridge South").click()
                expect(page.locator("#toast.shown")).to_have_text("Changing to BLE Bridge South. This takes a few seconds.")
                expect(page.get_by_text("Changing to")).to_have_count(1)
                self.assertEqual((page.evaluate(where), button.bounding_box()), (before, at))
                held[0].fulfill(json={"done": 1})
                expect(page.get_by_text("Changing to")).to_have_count(0)
                page.context.close()

    def test_two_bridges_with_one_name(self):
        """Only one of them sends."""
        def alike(raw):
            for device in raw["devices"]:
                if device["id"] in ("dev-north", "dev-south"):
                    device.update(name="Bridge", name_by_user=None)
        self.home(alike)
        page = self.open(f"#/lamp/{A}")
        ways = page.get_by_role("region", name="2 bridges reach this lamp")
        expect(ways.get_by_role("heading", level=3)).to_have_text(["BridgeIn use", "Bridge"])

    def test_sent_by_a_bridge_that_is_not_added(self):
        def change(raw):
            raw["esphome_services"]["ble_bridge_north_fastcon_send_from"] = {}
            raw["events"].append({**(told := entity("dev-north", "oak_1", "1")), "ago_s": 1, "data": {**told["data"], "send_from": "other", "send_from_why": ""}})
            raw["settings"] = {**raw.get("settings", {}), "bridges": {"dev-south": "removed", "dev-north": "added"}}
        self.home(change)
        page = self.open(f"#/lamp/{A}", width=360)
        what = page.locator(".card", has=page.get_by_role("heading", name="What this lamp is"))
        expect(what).to_contain_text("Sent byBLE Bridge SouthWho sends can't be chosen. Add BLE Bridge South first.")
        page.goto(self.url + "#/map")
        page.locator("svg.map").get_by_role("button", name="Oak 1").first.click()
        for text in ("Sent by BLE Bridge South.", "Add BLE Bridge South first."):
            expect(page.get_by_text(text, exact=True)).to_be_visible()

    def test_a_failure_after_the_page_was_left(self):
        self.linked("this")
        page, held = self.open(f"#/lamp/{A}"), []
        page.route("**/api/lamp/sender", lambda route: held.append(route))
        page.get_by_role("button", name="Choose the bridge").click()
        page.get_by_role("dialog").get_by_role("button", name="BLE Bridge South").click()
        page.evaluate("location.hash = '#/lights'")
        expect(page.get_by_role("link", name="Oak 1", exact=True)).to_be_visible()
        held[0].fulfill(status=503, json={"error": "North bridge has not confirmed it."})
        expect(page.locator("#toast.shown")).to_have_text("North bridge has not confirmed it.")
        page.evaluate(f"location.hash = '#/lamp/{A}'")
        ways = page.get_by_role("region", name="2 bridges reach this lamp")
        expect(ways.locator(".bad")).to_have_text("North bridge has not confirmed it.")
        expect(ways.get_by_text("now North bridge")).to_be_visible()
        page.evaluate("location.hash = '#/lights'")
        expect(ways).to_have_count(0)
        page.evaluate(f"location.hash = '#/lamp/{A}'")                                   # seen, so it is gone
        expect(ways).to_be_visible()
        expect(ways.locator(".bad")).to_have_count(0)
        self.problems = [p for p in self.problems if "503" not in p]

    def test_the_address_of_the_other_light(self):
        page = self.open(f"#/lamp/{B}")
        expect(page.get_by_role("heading", level=1)).to_have_text("Oak 1")
        page.get_by_role("button", name="Off", exact=True).click()
        page.wait_for_timeout(200)
        self.assertEqual(self.sent("light")[0]["lamps"], [A])

    def test_a_chosen_bridge_that_is_offline(self):
        def change(raw):
            raw["settings"] = {**raw.get("settings", {}), "pins": {B: 1700000000000}}
            for state in raw["states"]:
                if any(r["entity_id"] == state["entity_id"] and r["device_id"] == "dev-south" for r in raw["entities"]):
                    state["state"] = "unavailable"
        self.home(change)
        page = self.open(f"#/lamp/{A}")
        expect(page.get_by_text("BLE Bridge South can't reach the lamp now. Until it can, commands go through North bridge.")).to_be_visible()
        expect(page.get_by_role("button", name="On", exact=True)).to_be_enabled()

    def test_not_the_same_and_undo(self):
        page = self.open(f"#/lamp/{A}")
        page.get_by_role("button", name="Details of BLE Bridge South").click()
        page.get_by_role("button", name="Not the same lamp: ").click()
        asks = page.get_by_role("dialog", name="Take this lamp apart?")
        expect(asks.get_by_text("The add-on is sure that Oak 1 (North bridge) and Oak 1 south (BLE Bridge South) are one lamp")).to_be_visible()
        page.wait_for_timeout(900)
        asks.get_by_role("button", name="Cancel").click()
        expect(page.get_by_role("heading", name="2 bridges reach this lamp")).to_be_visible()
        self.assertEqual(self.sent("same"), [{"pairs": [[B, A]], "same": False}])
        page.get_by_role("button", name="Not the same lamp: ").click()
        page.wait_for_timeout(900)
        page.get_by_role("button", name="Take apart").click()
        expect(page.get_by_role("heading", name="Signal at each bridge")).to_be_visible()
        expect(page.get_by_text("You said so.")).to_be_visible()
        page.get_by_role("button", name="Undo: not the same lamp").click()
        expect(page.get_by_role("heading", name="2 bridges reach this lamp")).to_be_visible()
        self.assertEqual([(d["same"], d.get("confirm")) for d in self.sent("same")], [(False, None), (False, None), (False, [A, B]), (None, None)])
        self.problems = [p for p in self.problems if "409" not in p]                    # the browser notes that the add-on asked first

    def test_a_double_tap_asks_once(self):
        page = self.open(f"#/lamp/{A}")
        page.get_by_role("button", name="Details of BLE Bridge South").click()
        page.get_by_role("button", name="Not the same lamp: ").evaluate("b => { b.click(); b.click(); }")
        expect(page.get_by_role("dialog")).to_have_count(1)
        page.wait_for_timeout(900)
        self.assertEqual(len(self.sent("same")), 2)
        expect(page.get_by_role("dialog")).to_have_count(1)
        page.get_by_role("dialog").get_by_role("button", name="Cancel").click()
        expect(page.get_by_role("dialog")).to_have_count(0)
        page.wait_for_timeout(300)
        page.get_by_role("button", name="Not the same lamp: ").click()                  # and it can ask again
        expect(page.get_by_role("dialog", name="Take this lamp apart?")).to_have_count(1)
        self.problems = [p for p in self.problems if "409" not in p]

    def shelf(self, raw):
        row, state = (next(r for r in raw[t] if r["entity_id"] == B) for t in ("entities", "states"))
        raw["entities"].append({**row, "entity_id": "light.south_shelf", "unique_id": "made-up-light-south_shelf", "original_name": "Shelf"})
        raw["states"].append({**state, "entity_id": "light.south_shelf", "attributes": {**state["attributes"], "friendly_name": "Shelf"}})

    def test_an_import_that_joins_two_lights(self):
        """The tick is off, and the add-on asks before it saves."""
        text = json.dumps({"Ctrlkey": "0badf00d", "Group": [{"groupId": 0, "groupName": "All"}], "BleDv": [{"addr": 2, "name": "Shelf", "type": 43169}]})
        self.home(self.shelf)
        for width, scheme in ((320, "light"), (412, "dark")):
            page = self.open("#/import", width=width, scheme=scheme)
            page.get_by_label("Choose the file").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": text.encode()})
            tick = page.get_by_role("checkbox", name="Shelf: number 2 Becomes one lamp with Oak 2 (North bridge).")
            expect(tick).not_to_be_checked()
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
            ratio, shown = page.evaluate(base.CONTRAST)
            self.assertGreaterEqual(ratio, 4.5, shown)
        tick.check()
        page.get_by_role("button", name="Save", exact=True).click()
        asks = page.get_by_role("dialog", name="The same lamp?")
        expect(asks.get_by_text("With number 2, Shelf (BLE Bridge South) is the same lamp as Oak 2 (North bridge)")).to_be_visible()
        page.wait_for_timeout(900)
        asks.get_by_role("button", name="Cancel").click()
        expect(tick).to_be_checked()
        page.get_by_role("button", name="Save", exact=True).click()
        page.wait_for_timeout(900)
        asks.get_by_role("button", name="The same lamp", exact=True).click()
        expect(page.get_by_text("1 new lamp. 1 light got a lamp number.")).to_be_visible()
        self.assertEqual([d.get("confirm") for d in self.sent("import/save")], [None, None, [N, "light.south_shelf"]])
        page.goto(self.url + f"#/lamp/{N}")
        expect(page.get_by_role("heading", name="2 bridges reach this lamp")).to_be_visible()
        self.problems = [p for p in self.problems if "409" not in p]

    def test_the_number_at_one_bridge(self):
        """Each bridge has its own number for the lamp. A wrong one is corrected there, and a number that joins two lamps asks first."""
        page = self.open(f"#/lamp/{A}")
        ways = page.get_by_role("region", name="2 bridges reach this lamp")
        expect(page.get_by_role("button", name="Set lamp number", exact=True)).to_have_count(0)
        ways.get_by_role("button", name="Details of BLE Bridge South").click()
        ways.get_by_role("button", name="Set lamp number, BLE Bridge South").click()
        page.get_by_role("spinbutton").fill("5")
        page.get_by_role("button", name="Save").click()
        expect(page.get_by_role("heading", name="Signal at each bridge")).to_be_visible()
        page.goto(self.url + f"#/lamp/{B}")
        expect(page.get_by_text("The bridge says 1.")).to_be_visible()
        page.get_by_role("button", name="Set lamp number", exact=True).click()
        page.get_by_role("spinbutton").fill("1")
        page.get_by_role("button", name="Save").click()
        asks = page.get_by_role("dialog", name="The same lamp as Oak 1?")
        expect(asks.get_by_text("With number 1, Oak 1 south (BLE Bridge South) is the same lamp as Oak 1 (North bridge)")).to_be_visible()
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
        page.wait_for_timeout(900)
        page.get_by_role("button", name="The same lamp", exact=True).click()
        expect(ways).to_be_visible()
        self.assertEqual([(d["lamp"], d["number"], d.get("confirm")) for d in self.sent("lamp")], [(B, 5, None), (B, 1, None), (B, 1, [A, B])])
        self.problems = [p for p in self.problems if "409" not in p]

    def test_areas_that_differ(self):
        def change(raw):
            next(r for r in raw["entities"] if r["entity_id"] == A)["area_id"] = raw["areas"][0]["area_id"]
            next(r for r in raw["entities"] if r["entity_id"] == B)["area_id"] = raw["areas"][1]["area_id"]
            self.areas = [a["name"] for a in raw["areas"]]
        self.home(change)
        page = self.open(f"#/lamp/{A}")
        for name, bridge in zip(self.areas, ("North bridge", "BLE Bridge South")):
            expect(page.get_by_text(f"{name} at {bridge}")).to_be_visible()
        page.get_by_role("button", name="Set area").click()
        expect(page.locator("dialog [aria-pressed=true]")).to_have_count(0)
        page.get_by_role("dialog").get_by_role("button", name=self.areas[1], exact=True).click()
        expect(page.get_by_text("Set one area to use it for all.")).to_have_count(0)
        self.assertEqual(self.sent("area")[0]["lamps"], [A])

    def test_the_question_by_keyboard(self):
        page = self.open()
        expect(page.get_by_text("2 lamps may be listed twice.")).to_be_visible()
        page.get_by_role("link", name="Check").focus()
        page.keyboard.press("Enter")
        expect(page.get_by_role("heading", level=1)).to_have_text("Listed twice?")
        expect(page.get_by_role("heading", level=1)).to_be_focused()
        page.get_by_role("button", name="These are the same lamp: Oak 2 and Old oak").focus()
        page.keyboard.press("Enter")
        expect(page.get_by_role("button", name="These are the same lamp")).to_have_count(1)
        expect(page.get_by_role("button", name="These are the same lamp")).to_be_focused()              # the next question
        page.get_by_role("button", name="Not the same lamp").focus()
        page.keyboard.press("Enter")
        expect(page.get_by_text("Nothing to check.")).to_be_visible()
        expect(page.get_by_role("heading", level=1)).to_be_focused()
        page.get_by_role("link", name="Back").click()
        expect(page.get_by_text("listed twice")).to_have_count(0)
        expect(page.get_by_role("link", name="Old oak", exact=True)).to_have_count(0)
        expect(page.get_by_role("link", name="Shelf strip", exact=True)).to_have_count(2)
        self.assertEqual([d["same"] for d in self.sent("same")], [True, False])

    def test_one_answer_for_all(self):
        self.home(self.many)
        page = self.open("#/same")
        page.get_by_role("button", name="All 2 with the same number are the same").click()
        page.wait_for_timeout(900)
        page.get_by_role("button", name="All are the same", exact=True).click()
        expect(page.get_by_role("button", name="These are the same lamp")).to_have_count(1)              # the one with only a name
        self.assertEqual([(len(d["pairs"]), d["same"]) for d in self.sent("same")], [(2, True)])

    def test_the_user_knows_better(self):
        """No question about it, but the user can still say it."""
        page = self.open("#/lamp/light.strip")
        page.get_by_role("button", name="Another bridge has this lamp too").click()
        page.get_by_role("dialog").get_by_role("button", name="Old oak").click()
        expect(page.get_by_role("heading", name="2 bridges reach this lamp")).to_be_visible()
        page.get_by_role("button", name="Details of ").last.click()
        expect(page.get_by_text("because you said so")).to_be_visible()

    def test_a_home_with_one_bridge(self):
        def change(raw):
            raw["devices"] = [d for d in raw["devices"] if d["id"] not in ("dev-south", "dev-west")]
            raw["entities"] = [e for e in raw["entities"] if e["device_id"] not in ("dev-south", "dev-west")]
            raw["events"] = [e for e in raw["events"] if e["data"]["device_id"] == "dev-north"]
        self.home(change)
        page = self.open()
        expect(page.get_by_text("twice")).to_have_count(0)
        page.goto(self.url + f"#/lamp/{A}")
        expect(page.get_by_role("heading", name="Signal at each bridge")).to_be_visible()
        for text in ("Another bridge has", "Send commands from", "Not the same lamp", "Newest in"):
            expect(page.get_by_text(text)).to_have_count(0)


class NetworkMap(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open_page, tearDown, sent = base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent
    run, message = base.Browser.run, base.Browser.message

    def home(self, change=None, **more):
        path, raw = pathlib.Path(self.newer).with_name("map.json"), home(**more)
        if change:
            change(raw["events"])
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(path)

    def open(self, where="#/map", **more):
        page = self.open_page(where, **more)
        expect(page.locator("svg.map")).to_be_visible()
        return page

    @staticmethod
    def node(page, name):
        return page.locator("svg.map").get_by_role("button", name=name)

    def test_fits_and_can_be_read(self):
        self.home(pins=[(HOUSE, 9)])
        for scheme, width, bridge in ((s, w, b) for s in ("dark", "light") for w in (320, 390, 1400) for b in ("All bridges", "House bridge")):
                with self.subTest(scheme=scheme, width=width, bridge=bridge):
                    page = self.open(width=width, scheme=scheme)
                    page.get_by_role("button", name=bridge, exact=True).click()
                    self.node(page, "Terrace").click()
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
                    ratio, text = page.evaluate(base.CONTRAST)
                    self.assertGreaterEqual(ratio, 4.5, text)
                    self.assertEqual(page.evaluate(SMALL), [])
                    self.assertEqual(page.evaluate(self.OVER), [])
                    page.context.close()

    def test_the_map(self):
        self.home()
        page = self.open_page("#/bridges")
        page.get_by_role("link", name="Network map").click()
        expect(page.locator("svg.map")).to_be_visible()
        self.assertEqual(page.locator("svg.map circle").count(), 17)                    # 14 lamps and 3 bridges
        self.assertEqual(page.locator("svg.map .wire").count(), 18)
        before = page.locator("svg.map").inner_html()
        page.reload()
        expect(page.locator("svg.map")).to_be_visible()
        self.assertEqual(page.locator("svg.map").inner_html(), before)                  # the same data, the same picture
        node = self.node(page, "Pond")
        node.focus()
        page.keyboard.press("Enter")
        panel = page.get_by_role("region", name="Pond")
        expect(panel.get_by_text("It answers only when other lamps may pass the question on.")).to_be_visible()
        expect(panel.get_by_text("0 of 8 answered")).to_be_visible()
        expect(panel.get_by_text("230 ms on average, 88 to 760 ms")).to_have_count(1)
        expect(node).to_be_focused()
        self.assertGreater(base.box_of(panel)["y"], base.box_of(node)["y"] + base.box_of(node)["height"])       # not behind the panel
        page.keyboard.press("Escape")
        expect(panel).to_have_count(0)
        page.locator("svg.map .line", has=page.locator("title", has_text="Terrace, House bridge")).locator(".reach").dispatch_event("click")
        expect(page.get_by_role("region", name="Terrace").get_by_role("heading", level=3)).to_have_text(["House bridge", "Garden shed bridge"])
        self.node(page, "Link between").dispatch_event("click")
        expect(page.get_by_role("region", name="Bridge link").get_by_text("-73 dBm")).to_be_visible()
        row = page.get_by_role("row", name="Greenhouse")
        expect(row.get_by_text("No answer")).to_have_count(1)
        expect(row.get_by_text("0% of last 16")).to_have_count(1)

    # No words lie on others, and none leave the drawing.
    OVER = """() => {
      const words = [...document.querySelectorAll('.map .name, .map .asked, .map .part-name, .map .on-link')].map(n => [n.textContent, n.getBBox()]), box = document.querySelector('.map').viewBox.baseVal;
      const over = words.flatMap(([a, p], i) => words.slice(i + 1).filter(([, q]) => p.x < q.x + q.width && q.x < p.x + p.width && p.y < q.y + q.height && q.y < p.y + p.height).map(([b]) => [a, b]));
      return [...over, ...words.filter(([, p]) => p.x < 0 || p.x + p.width > box.width || p.y + p.height > box.y + box.height).map(([a]) => a)];
    }"""

    # Every line keeps away from the circles it does not belong to: else it looks like a line between two lamps.
    THROUGH = """() => {
      const circles = [...document.querySelectorAll('.map .node > .dot')].map(c => ({x: +c.getAttribute('cx'), y: +c.getAttribute('cy'), r: +c.getAttribute('r')}));
      return [...document.querySelectorAll('.map .wire')].flatMap(w => {
        const long = w.getTotalLength(), steps = Math.ceil(long), points = Array.from({length: steps + 1}, (_, i) => w.getPointAtLength(long * i / steps)), far = (c, p) => Math.hypot(c.x - p.x, c.y - p.y) - c.r;
        const own = circles.filter(c => Math.abs(far(c, points[0])) < 1 || Math.abs(far(c, points[steps])) < 1);
        const near = circles.filter(c => !own.includes(c) && points.some(p => far(c, p) < 2.5));
        return own.length === 2 && !near.length ? [] : [w.parentNode.querySelector('title').textContent];
      });
    }"""

    def test_no_line_goes_through_another_lamp(self):
        for offline in ((), (GARDEN,)):
            self.home(offline=offline)
            for width in (320, 390, 768, 1280):
                page = self.open(width=width)
                for bridge in ("All bridges", "House bridge", "Garden shed bridge"):
                    with self.subTest(offline=offline, width=width, bridge=bridge):
                        page.get_by_role("button", name=bridge, exact=True).click()
                        self.assertEqual(page.evaluate(self.THROUGH), [])
                page.context.close()

    def test_the_result_can_be_read_in_the_table(self):
        self.home()
        page = self.open(width=390)
        box = base.box_of(page.locator(".table-box"))
        cell = page.locator("td.words", has_text="Not measured enough").first.evaluate("n => { const r = document.createRange(); r.selectNodeContents(n); return r.getBoundingClientRect().right; }")
        self.assertLessEqual(cell, box["x"] + box["width"])

    def test_one_bridge_only(self):
        self.home(pins=[(GARDEN, 9)])
        page = self.open()
        names, house = "[...document.querySelectorAll('.map .node > title')].map(n => n.textContent)", page.get_by_role("button", name="House bridge", exact=True)
        house.click()
        expect(house).to_have_attribute("aria-pressed", "true")
        expect(page.locator("svg.map .hub")).to_have_count(1)
        # 8 lamps that it heard, and 3 that only the linked bridge has. The garage has no link, so its lamps are left out.
        self.assertEqual(page.locator("svg.map .wire").count(), 8)
        expect(page.get_by_text("Never heard by this bridge: 3 lamps")).to_be_visible()
        expect(page.get_by_text("3 lamps of other bridges are not shown.")).to_be_visible()
        self.assertEqual({"Pond", "Greenhouse", "Fence, gate side"} - set(page.evaluate(names)), set())
        self.assertNotIn("Workbench", page.evaluate(names))
        # Terrace and Pond have other numbers at the garden's bridge. None of them is here.
        self.node(page, "Terrace").click()
        panel = page.get_by_role("region", name="Terrace")
        expect(panel.get_by_role("heading", level=3)).to_have_text(["House bridge"])
        expect(panel.get_by_text("3 of 8 answered")).to_be_visible()
        expect(page.locator("svg.map .pin")).to_have_count(0)
        table = page.locator("tbody")
        expect(table.locator("tr")).to_have_count(11)
        expect(table.get_by_text("Garden shed bridge")).to_have_count(0)
        expect(table.get_by_role("row", name="Pond")).to_contain_text("Never heard")
        expect(table.get_by_role("row", name="Pond")).not_to_contain_text("dBm")
        # A bridge that asked and never got an answer, and one that never asked.
        page.get_by_role("button", name="Garden shed bridge", exact=True).click()
        expect(page.get_by_role("region", name="Terrace")).to_have_count(0)
        expect(self.node(page, "Greenhouse")).to_contain_text("Asked 24 times")
        self.node(page, "Greenhouse").click()
        expect(page.get_by_text("It asked 24 times and got no answer.")).to_be_visible()
        page.get_by_role("button", name="Garage", exact=True).click()
        expect(self.node(page, "Carport")).to_contain_text("Not asked")
        self.node(page, "Garage, bridge").click()
        expect(page.get_by_role("region", name="Garage").get_by_text("esp32-s3-devkitc-1")).to_be_visible()
        expect(page.get_by_role("region", name="Garage").get_by_text("2026.12.2")).to_be_visible()
        page.get_by_role("button", name="All bridges").click()
        self.assertEqual(page.locator("svg.map .wire").count(), 18)

    def test_choosing_a_bridge(self):
        self.home()
        page = self.open()
        expect(page.locator("svg.map .pin")).to_have_count(0)
        self.node(page, "Terrace").click()
        page.get_by_role("button", name="Choose bridge").click()
        page.get_by_role("dialog").get_by_role("button", name="House bridge").click()
        expect(page.locator("svg.map .pin")).to_have_count(1)
        expect(page.get_by_text("Sent by House bridge, because you chose it.")).to_be_visible()
        page.get_by_role("button", name="Change bridge").click()
        page.get_by_role("dialog").get_by_role("button", name="Automatic").click()
        expect(page.locator("svg.map .pin")).to_have_count(0)
        self.assertEqual(([d["bridge"] for d in self.sent("lamp/sender")], [d["way"] for d in self.sent("way")]), ([HOUSE], [None]))

    def test_no_empty_line_with_older_firmware(self):
        """Its bridge doesn't tell who sends: then nothing stands there, not an empty paragraph either."""
        self.home()
        page = self.open()
        self.node(page, "Bedroom").click()
        expect(page.get_by_role("link", name="Open lamp")).to_be_visible()
        expect(page.get_by_text("Sent by")).to_have_count(0)
        self.assertEqual(page.evaluate("[...document.querySelectorAll('p')].filter(p => !p.textContent.trim()).length"), 0)

    def test_choosing_for_a_light_at_one_bridge(self):
        """Its bridge lets the other end of the link send. The same words as on the lamp's page."""
        raw = home()
        raw["esphome_services"]["house_bridge_fastcon_send_from"] = {}
        raw["events"] += [{**e, "data": {**e["data"], "send_from": "this", "send_from_why": ""}} for e in (entity(HOUSE, "house_bridge_5", "5"),)]
        path = pathlib.Path(self.newer).with_name("map.json")
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(path)
        page = self.open()
        self.node(page, "Bedroom").click()
        expect(page.get_by_text("Sent by House bridge.")).to_be_visible()
        page.get_by_role("button", name="Choose bridge").click()
        dialog = page.get_by_role("dialog", name="Send commands from")
        expect(dialog.get_by_role("button", name="House bridge")).to_contain_text("-69 dBm")
        dialog.get_by_role("button", name="Garden shed bridge").click()
        expect(page.get_by_text("Sent by Garden shed bridge.")).to_be_visible()
        self.assertEqual(self.sent("lamp/sender"), [{"lamp": "light.house_bridge_5", "bridge": GARDEN}])
        page.keyboard.press("Escape")
        self.node(page, "Pond").click()                    # its light is at the other end
        expect(page.get_by_text("This light is at Garden shed bridge. Only a light at House bridge can use either bridge.")).to_be_visible()
        expect(page.get_by_role("button", name="Choose bridge")).to_have_count(0)

    def test_a_bridge_that_is_offline(self):
        self.home(offline=[GARDEN], pins=[(GARDEN, 9)])
        page = self.open()
        self.assertEqual(page.locator("svg.map .wire.old").count(), 7)
        self.node(page, "Terrace").click()
        expect(page.get_by_text("Garden shed bridge can't reach the lamp now. Until it can, commands go through House bridge.")).to_be_visible()
        expect(page.get_by_text("The bridge is offline. This is what it said before.")).to_be_visible()

    def test_measuring_can_be_stopped(self):
        self.home()
        page = self.open()
        page.get_by_role("button", name="Measure now").click()
        page.get_by_role("dialog").get_by_role("button", name="Ask each lamp once").click()
        expect(page.get_by_text("Question 1 of 14")).to_be_visible()
        expect(page.get_by_text("Question 2 of 14")).to_be_visible(timeout=9000)
        page.get_by_role("button", name="Stop", exact=True).click()
        expect(page.get_by_role("button", name="Measure now")).to_be_visible()
        self.assertEqual([len(d["lamps"]) for d in self.sent("ask")], [1, 1])
        page.get_by_role("button", name="Measure now").click()
        page.get_by_role("dialog").get_by_role("button", name="Ask each lamp once").click()
        expect(page.get_by_text("Question 1 of 14")).to_be_visible()
        page.get_by_role("link", name="Back").click()                                  # so does leaving
        page.wait_for_timeout(6500)
        self.assertEqual(len(self.sent("ask")), 3)

    @staticmethod
    def counts(bridge, number, **more):
        """An event that comes after those of the made-up home. Without more: the bridge has just started."""
        return {"type": "esphome.fastcon_link_stats", "ago_s": 5, "data": {"device_id": bridge, "light_id": str(number), "queries": "0", "answered": "0", "rate": "-1", "rssi": "-", "last_heard_ms": "-1", **more}}

    def test_a_question_that_fails(self):
        """The other lamps still get theirs, one at a time, and the page says how many failed."""
        self.home()
        page, asked = self.open(), []

        def answer(route):
            asked.append((time.monotonic(), route.request.post_data_json["lamps"]))
            if len(asked) == 1:
                route.fulfill(status=503, json={"error": "Home Assistant did not take it. Try again."})
            else:
                route.continue_()
        page.route("**/api/ask", answer)
        page.get_by_role("button", name="Garage", exact=True).click()
        page.get_by_role("button", name="Measure now").click()
        page.get_by_role("dialog").get_by_role("button", name="Ask each lamp once").click()
        expect(page.get_by_text("Question 3 of 3")).to_be_visible(timeout=20000)
        expect(page.get_by_text("1 of 3 questions did not go out.").first).to_be_visible(timeout=12000)
        expect(page.get_by_role("button", name="Measure now")).to_be_visible()
        self.assertEqual(len({lamps[0] for _, lamps in asked}), 3)
        for (one, _), (two, _) in zip(asked, asked[1:]):
            self.assertGreater(two - one, 5.8)                                         # a bridge listens for 5 s
        self.assertTrue(self.problems and all("503" in p for p in self.problems), self.problems)
        self.problems = []

    def test_three_failures_in_a_row_end_it(self):
        self.home()
        page = self.open()
        page.route("**/api/ask", lambda route: route.fulfill(status=503, json={"error": "Home Assistant did not take it. Try again."}))
        page.get_by_role("button", name="Measure now").click()
        page.get_by_role("dialog").get_by_role("button", name="Ask each lamp once").click()
        expect(page.get_by_text("Stopped, because 3 questions in a row did not go out.").first).to_be_visible(timeout=20000)
        expect(page.get_by_role("button", name="Measure now")).to_be_visible()
        self.assertEqual(len(self.sent("ask")), 3)
        self.problems = []

    def test_failures_that_are_not_in_a_row(self):
        self.home()
        page, asked = self.open(), []

        def answer(route):
            asked.append(1)
            good = len(asked) == 3
            route.fulfill(status=200 if good else 503, json={"done": 1} if good else {"error": "Home Assistant did not take it. Try again."})
        page.route("**/api/ask", answer)
        page.clock.install()
        page.get_by_role("button", name="Measure now").click()
        page.get_by_role("dialog").get_by_role("button", name="Ask each lamp once").click()
        for number in range(1, 7):                               # two, then one that goes out, then three
            expect(page.get_by_text(f"Question {number} of 14")).to_be_visible()
            while len(asked) < number:
                page.wait_for_timeout(50)
            page.wait_for_timeout(200)                           # its answer
            if number < 6:
                page.clock.run_for(6500)
        expect(page.get_by_text("Stopped, because 3 questions in a row did not go out.").first).to_be_visible()
        self.assertEqual(len(asked), 6)
        self.problems = []

    def test_heard_once_without_a_restart(self):
        """Only the house's reports told of it, and they say something else now."""
        def report(ago, **more):
            return {"type": "esphome.fastcon_lamp_report", "ago_s": ago, "data": {"device_id": HOUSE, "light_id": "5", "verdict": "confirmed", "signal": "-70", **more}}
        self.home(change=lambda events: events.extend([report(10, heard_by="other", age_s="60"), report(5, heard_by="this", age_s="5")]))
        page = self.open()
        page.get_by_role("button", name="Garden shed bridge", exact=True).click()
        self.node(page, "Bedroom").click()
        expect(page.get_by_role("region", name="Bedroom")).to_contain_text("Last heard 1 min ago. That is not in the bridge's current counts.")
        expect(page.get_by_role("row", name="Bedroom")).to_contain_text("Not in its current counts")
        expect(page.get_by_text("started")).to_have_count(0)

    def crowded(self, count, even, seed, places=False):
        path, raw = pathlib.Path(self.newer).with_name("map.json"), home(lamps=crowd(count, even, seed))
        if places:
            dice = random.Random(seed)
            raw["settings"]["places"] = {**{b: {"x": x, "y": .5} for b, x in zip(BRIDGES, (.3, .5, .8))},
                                         **{e["entity_id"]: {"x": round(dice.uniform(.03, .97), 4), "y": round(dice.uniform(.03, .97), 4)} for e in raw["entities"] if e["entity_id"].startswith("light.")}}
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(path)

    def test_lines_in_a_crowded_home(self):
        for count, even, seed in itertools.product((30, 40, 60), (True, False), (1, 2, 3)):
            self.crowded(count, even, seed)
            page = self.open(width=320)
            for width in (320, 390, 1280):
                with self.subTest(count=count, even=even, seed=seed, width=width):
                    page.set_viewport_size({"width": width, "height": 900})
                    expect(page.locator("svg.map")).to_have_js_property("viewBox.baseVal.width", width - 24)
                    self.assertGreater(page.locator("svg.map .wire").count(), count)
                    self.assertEqual(page.evaluate(self.THROUGH), [])
            self.doCleanups()                                                          # or 18 servers run at the end

    def test_a_tap_finds_no_lines_anew(self):
        """That takes the longest, and nothing has moved."""
        self.crowded(60, False, 1, places=True)
        page = self.open()
        self.choose(page, property_picture.photo(self.browser))
        page.get_by_role("button", name="Done").click()
        page.evaluate("() => { const hypot = Math.hypot; window.steps = 0; Math.hypot = (...v) => { window.steps++; return hypot(...v); }; }")
        for kind in ("On my picture", "Diagram"):
            with self.subTest(kind):
                page.get_by_role("button", name=kind).click()
                page.evaluate("window.steps = 0")
                self.node(page, "Lamp 5").first.dispatch_event("click")
                expect(page.get_by_role("region", name="Lamp 5")).to_be_visible()
                self.assertEqual(page.evaluate("window.steps"), 0)
                self.assertEqual(page.evaluate(self.OVER), [])
                page.keyboard.press("Escape")
                page.set_viewport_size({"width": 400 if kind == "Diagram" else 380, "height": 900})
                page.wait_for_function("() => window.steps > 1000")                         # now everything has another place
                self.assertEqual(page.evaluate(self.OVER), [])

    def test_the_lines_kept_from_before(self):
        """They count only for the same places and the same lamps."""
        self.home()
        self.assertEqual(self.open().evaluate("""async () => {
          const {wayFinder} = await import(new URL("map.js", location.href.split("#")[0]));
          const at = (...rows) => new Map(rows.map(([id, x, y]) => [id, {x, y, r: 16}])), box = [0, 0, 400, 400];
          const way = (circles, among) => wayFinder(circles, new Set(among), box)("lamp", "bridge");
          const home = () => at(["lamp", 50, 200], ["bridge", 350, 200], ["other", 200, 200]), first = way(home(), ["lamp", "bridge"]);
          const same = way(home(), ["lamp", "bridge"]) === first;
          const round = way(home(), ["lamp", "bridge", "other"]), moved = way(at(["lamp", 50, 100], ["bridge", 350, 200], ["other", 200, 200]), ["lamp", "bridge", "other"]);
          return [same, round.d !== first.d, moved.d !== round.d, way(home(), ["lamp", "bridge"]).d === first.d];
        }"""), [True] * 4)

    def test_a_name_that_must_be_there(self):
        """A bridge's name, and that of the tapped lamp, also when other names have all four spots around it."""
        self.home()
        self.assertEqual(self.open().evaluate("""async () => {
          const {freeLabels} = await import(new URL("map.js", location.href.split("#")[0]));
          const names = (width, height, places, must) => {
            const circles = new Map(places.map(([x, y], i) => [`${i}`, {x, y, r: 16}]));
            const found = freeLabels(places.map((_, i) => ({id: `${i}`, lines: ["Name of a lamp"], font: "13px sans-serif", must})), circles, new Set(circles.keys()), [], [0, 0, width, height]);
            const boxes = [...found.values()].map(f => f.box);
            return [boxes.length, boxes.every(b => b[0] >= 0 && b[1] >= 0 && b[2] <= width && b[3] <= height),
              boxes.every((a, i) => boxes.every((b, j) => i >= j || a[2] <= b[0] || b[2] <= a[0] || a[3] <= b[1] || b[3] <= a[1]))];
          };
          const heap = n => Array(n).fill([200, 200]);
          return [names(400, 400, heap(4), true), names(400, 400, heap(6), true), names(400, 400, heap(6), false)[0] < 6, names(130, 40, [[65, 20], [65, 20], [65, 20]], true).slice(0, 2)];
        }"""), [[4, True, True], [6, True, True], True, [3, True]])

    def test_only_one_measurement_at_a_time(self):
        self.home(offline=[GARAGE])
        page = self.open()
        self.node(page, "Terrace").click()
        page.get_by_role("button", name="Ask 5 times").evaluate("b => { b.click(); b.click(); }")
        expect(page.get_by_text("Question 1 of 5")).to_be_visible()
        page.wait_for_timeout(1500)
        self.assertEqual(len(self.sent("ask")), 1)
        page.keyboard.press("Escape")                                                  # the panel can be over the button
        page.get_by_role("button", name="Stop", exact=True).click()
        # The garage's three lamps can't be reached, so nobody asks them.
        page.get_by_role("button", name="Measure now").click()
        page.get_by_role("dialog").get_by_role("button", name="Ask each lamp once").click()
        expect(page.get_by_text("Question 1 of 11")).to_be_visible()

    def test_a_bridge_that_was_restarted(self):
        """It forgets what it heard. That is not the same as never."""
        self.home(change=lambda events: events.append(self.counts(GARAGE, 12)))
        page = self.open()
        row = page.get_by_role("row", name="Workbench")
        expect(row).to_contain_text("Not heard since the bridge started")
        expect(row).to_contain_text("6 min ago")
        self.node(page, "Workbench").click()
        expect(page.get_by_text("6 min ago, before the bridge started again")).to_be_visible()
        page.get_by_role("button", name="Garage", exact=True).click()
        expect(page.get_by_text("No answer in its counts: 2 lamps")).to_be_visible()
        expect(self.node(page, "Workbench")).to_contain_text("Heard 6 min ago")
        expect(self.node(page, "Carport")).to_contain_text("Not asked")
        expect(page.get_by_role("row", name="Carport")).to_contain_text("Never heard")
        expect(page.get_by_role("row", name="Workbench")).not_to_contain_text("Never heard")
        self.node(page, "Workbench").click()
        expect(page.get_by_text("Last heard 6 min ago. Since then the bridge has started again")).to_be_visible()
        expect(page.get_by_text("has never heard this lamp")).to_have_count(0)
        self.node(page, "Garage, bridge").click()
        expect(page.get_by_role("region", name="Garage").get_by_text("2 lamps")).to_be_visible()                # heard so far

    def test_the_verdict_and_its_number(self):
        """Both are about the last 16 questions."""
        self.home(change=lambda events: events.append(self.counts(GARAGE, 12, queries="60", answered="50", rate="0", rssi="-60/-55/-50", last_heard_ms="900000")))
        page = self.open()
        row = page.get_by_role("row", name="Workbench")
        expect(row).to_contain_text("No answer")
        expect(row).to_contain_text("0% of last 16")
        expect(row).not_to_contain_text("50 of 60")
        self.assertIn("No answer, 0% of last 16 questions answered", page.locator("svg.map title", has_text="Workbench, Garage").text_content())
        expect(page.get_by_role("row", name="Stairs")).to_contain_text("3 of 3")
        self.node(page, "Workbench").click()
        expect(page.get_by_role("region", name="Workbench")).to_contain_text("All questions asked60Of these answered50Last 16 questions0% answered")

    def test_hears_best_leaves_out_old_numbers(self):
        def change(events):
            next(e for e in events if e["data"]["device_id"] == GARAGE and e["data"]["light_id"] == "12")["ago_s"] = 3 * 3600
        self.home(change=change)
        page = self.open()
        self.node(page, "Garage, bridge").click()
        panel = page.get_by_role("region", name="Garage")
        expect(panel).to_contain_text("Heard so far2 lamps")
        expect(panel).to_contain_text("Hears best1 lamp")

    def test_never_heard_needs_all_three(self):
        self.home()
        page = self.open()
        seen = """async line => (await import(new URL('map.js', location.href.split('#')[0]))).seenBy('a', [{lines: [{bridge: 'a', answered: 0, heardAt: null, signal: null, ...line}]}], [])[0].unheard"""
        for line, unheard in (({}, True), ({"answered": None}, True), ({"answered": 1}, False), ({"heardAt": 5}, False), ({"signal": -70}, False)):
            with self.subTest(line=line):
                self.assertIs(page.evaluate(seen, line), unheard)

    # -- the user's own picture --

    def placed(self, **more):
        """The map with the made-up property. more: as for home()."""
        path = pathlib.Path(self.newer).with_name("map.json")
        raw = home(**more)
        raw["settings"]["places"] = {bridge if number is None else f"light.{BRIDGES[bridge][0]}_{number}": {"x": x, "y": y} for (bridge, number), (x, y) in property_picture.SPOTS.items()}
        path.write_text(json.dumps(raw), encoding="utf-8")
        self.serve(path)

    @staticmethod
    def choose(page, data, name="property.jpg"):
        page.locator("input[type=file]").set_input_files({"name": name, "mimeType": "image/jpeg", "buffer": data})

    def stored(self, page):
        return bytes(page.evaluate("async () => [...new Uint8Array(await (await fetch('api/map/picture')).arrayBuffer())]"))

    def where(self, page, name):
        """The middle of its circle on the picture, from 0 to 1."""
        return page.evaluate("""name => {
          const p = document.querySelector('.photo img').getBoundingClientRect(), n = [...document.querySelectorAll('.map .node')].find(n => n.querySelector('title').textContent === name);
          const r = n.querySelector('.dot').getBoundingClientRect();
          return [(r.x + r.width / 2 - p.x) / p.width, (r.y + r.height / 2 - p.y) / p.height];
        }""", name)

    def near(self, page, name, x, y, by=.006):
        expect(page.locator(".photo img")).to_be_visible()
        for _ in range(30):
            found = self.where(page, name)
            if max(abs(found[0] - x), abs(found[1] - y)) <= by:
                return
            page.wait_for_timeout(100)
        self.fail((name, found, (x, y)))

    def test_a_picture_is_made_new_before_it_is_sent(self):
        self.home()
        page = self.open()
        jpeg, place = property_picture.photo(self.browser), b"49.0001 N, made-up place"
        for kind, data in (("camera", property_picture.with_place(jpeg, place, turned=True)), ("png", property_picture.photo(self.browser, "png")), ("webp", property_picture.photo(self.browser, "webp"))):
            with self.subTest(kind):
                self.choose(page, data)
                expect(page.get_by_text("17 left")).to_be_visible()
                expect(page.locator(".photo img")).to_have_js_property("complete", True)
                sent = base64.b64decode(self.sent("map/picture")[-1]["picture"])
                self.assertNotIn(place, sent)                                          # already before it leaves the browser
                self.assertNotIn(b"Exif", sent)
                stored = self.stored(page)
                self.assertNotIn(place, stored)
                size = page.locator(".photo img").evaluate("i => i.decode().then(() => [i.naturalWidth, i.naturalHeight])")
                self.assertEqual(size, [900, 1200] if kind == "camera" else [1200, 900])          # the right way up
                page.get_by_role("button", name="Remove picture").click()
                page.get_by_role("dialog").get_by_role("button", name="Remove").click(delay=0, timeout=5000)
                expect(page.locator(".photo")).to_have_count(0)
        count = len(self.sent("map/picture"))
        for data in (b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', b"GIF89a" + bytes(50)):
            self.choose(page, data)
            expect(page.locator("#toast")).to_have_text("Choose a PNG, JPEG or WebP picture.")
            page.evaluate("document.getElementById('toast').textContent = ''")
        self.choose(page, jpeg[:200])
        expect(page.locator("#toast")).to_have_text("Your browser can't read this picture.")
        self.assertEqual(len(self.sent("map/picture")), count)

    def test_placing(self):
        self.home()
        for width in (390, 1280):
            with self.subTest(width=width):
                page = self.open(width=width)
                self.choose(page, property_picture.photo(self.browser))
                expect(page.get_by_text("17 left")).to_be_visible()
                box = lambda: base.box_of(page.locator(".photo img"))          # noqa: E731
                # A tap on the lamp, and one on its place. Then it is the next one's turn.
                self.node(page, "Bedroom").click()
                expect(page.get_by_text("Tap where Bedroom is.")).to_be_visible()
                page.evaluate("scrollTo(0, 0)")
                here = box()
                page.mouse.click(here["x"] + here["width"] * .25, here["y"] + here["height"] * .5)
                self.near(page, "Bedroom", .25, .5)
                expect(page.get_by_text("Tap where Carport is.")).to_be_visible()
                # With the mouse or a finger.
                page.wait_for_timeout(500)                                             # until it is saved: that draws the page anew
                base.into_view(self.node(page, "Pond"))
                dot, here = base.box_of(self.node(page, "Pond").locator(".dot")), box()
                page.mouse.move(dot["x"] + dot["width"] / 2, dot["y"] + dot["height"] / 2)
                page.mouse.down()
                page.mouse.move(here["x"] + here["width"] * .5, here["y"] + here["height"] * .8, steps=5)
                page.mouse.up()
                self.near(page, "Pond", .5, .8)
                # With the keyboard, also beyond the edge.
                node = self.node(page, "House bridge")
                node.focus()
                page.keyboard.press("ArrowUp")
                self.near(page, "House bridge", .5, .5)
                expect(node).to_be_focused()
                for key in ("ArrowLeft", "Shift+ArrowLeft", "ArrowDown"):
                    page.keyboard.press(key)
                self.near(page, "House bridge", .44, .51)
                expect(page.get_by_text("14 left")).to_have_count(0)                  # the bridge is still picked
                page.wait_for_timeout(900)
                self.assertEqual(self.sent("map/place")[-1], {"thing": HOUSE, "place": {"x": .44, "y": .51}})
                self.assertLessEqual(len([d for d in self.sent("map/place") if d["thing"] == HOUSE]), 2 if width == 390 else 8)      # not for every key
                for _ in range(12):
                    page.keyboard.press("Shift+ArrowUp")
                page.wait_for_timeout(900)
                self.assertEqual(self.sent("map/place")[-1], {"thing": HOUSE, "place": {"x": .44, "y": 0}})
                for _ in range(10):
                    page.keyboard.press("Shift+ArrowDown")
                page.keyboard.press("ArrowDown")
                self.near(page, "House bridge", .44, .51)
                # A finger that drags does not scroll the page.
                self.assertFalse(node.evaluate("n => n.dispatchEvent(new Event('touchmove', {cancelable: true, bubbles: true}))"))
                page.get_by_role("button", name="Done").click()
                expect(page.get_by_text("Not on the picture yet: 2 bridges, 12 lamps")).to_be_visible()
                self.assertEqual(page.locator("svg.map .wire").count(), 1)            # only between things that have a place
                page.reload()
                self.near(page, "Bedroom", .25, .5)
                page.get_by_role("button", name="Place lamps").click()
                self.node(page, "Bedroom").click()
                page.get_by_role("button", name="Take it off the picture").click()
                expect(page.get_by_text("15 left")).to_be_visible()
                page.keyboard.press("Escape")
                expect(page.get_by_role("button", name="Done")).to_have_count(0)
                page.get_by_role("button", name="Diagram").click()
                expect(page.locator(".photo")).to_have_count(0)
                self.assertEqual(page.locator("svg.map .wire").count(), 18)
                page.get_by_role("button", name="Remove picture").click()
                page.get_by_role("dialog").get_by_role("button", name="Remove").click()
                expect(page.get_by_role("button", name="On my picture")).to_have_count(0)
                expect(page.get_by_text("Choose a picture")).to_be_visible()
                page.context.close()

    def test_the_map_on_the_picture(self):
        self.placed()
        page = self.open(width=1280)
        self.choose(page, property_picture.photo(self.browser))
        page.get_by_role("button", name="Done").click()
        page.context.close()
        for scheme in ("dark", "light"):
            for width in (320, 390, 1280):
                with self.subTest(scheme=scheme, width=width):
                    page = self.open(width=width, scheme=scheme)
                    self.near(page, "Pond", .67, .25)
                    self.assertEqual(page.locator("svg.map .wire").count(), 18)
                    self.assertEqual(page.evaluate(self.THROUGH), [])
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
                    self.assertEqual(page.evaluate(SMALL), [])
                    self.assertEqual(page.evaluate(self.OVER), [])
                    self.assertEqual(page.locator(".map .on-link").all_text_contents(), ["Linked, -73 dBm"] if width == 1280 else [])       # the names matter more
                    page.get_by_role("button", name="Garden shed bridge", exact=True).click()
                    self.assertEqual(page.locator("svg.map .hub").count(), 1)
                    self.assertEqual(page.evaluate(self.THROUGH), [])
                    self.node(page, "Pond").click()
                    expect(page.get_by_role("region", name="Pond").get_by_text("-73 dBm on average")).to_be_visible()
                    self.assertEqual(page.evaluate(self.OVER), [])
                    page.context.close()
        self.assertEqual({u for _, u, _ in self.requests if not u.startswith(self.url)}, set())          # nothing goes anywhere else

    def test_where_a_lamp_stands(self):
        self.home()
        page = self.open()
        home_of = """async ([lines, before]) => (await import(new URL('map.js', location.href.split('#')[0]))).homeOf({lines}, before)"""
        line = {"old": False, "answered": 9, "quality": "good", "light": True}
        a, b = {**line, "bridge": "a", "signal": -70}, {**line, "bridge": "b", "signal": -67}
        for lines, before, home_bridge in (([a, b], None, "b"), ([b, a], None, "b"), ([a, b], "a", "a"), ([{**a, "signal": -73}, b], "a", "b"),
                                           ([a, {**b, "old": True}], "b", "a"), ([{**a, "signal": None, "answered": 0}, b], "a", "b")):
            with self.subTest(before=before, lines=lines):
                self.assertEqual(page.evaluate(home_of, [lines, before]), home_bridge)


if __name__ == "__main__":
    unittest.main()
