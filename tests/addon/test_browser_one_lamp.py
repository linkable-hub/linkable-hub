# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""One lamp that several bridges reach, in a real browser."""
import copy
import json
import pathlib
import unittest

import test_browser as base
from newer import entity
from playwright.sync_api import expect
from twin_home import twins

FIXTURE = json.loads((base.HERE / "fixture.json").read_text(encoding="utf-8"))
SMALL = "[...document.querySelectorAll('main button, main a.plain')].filter(n => n.getBoundingClientRect().height < 44).map(n => n.textContent)"
A, B, N, W = "light.oak_1", "light.south_oak_1", "light.oak_2", "light.west_oak"


class OneLamp(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open, tearDown, sent = base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent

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
        expect(page.locator(".members li")).to_have_count(3)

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
        self.assertEqual(self.sent("way"), [{"lamp": A, "way": B}, {"lamp": A, "way": None}])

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
        for text in ("Another bridge has", "Send commands through", "Not the same lamp", "Newest in"):
            expect(page.get_by_text(text)).to_have_count(0)


if __name__ == "__main__":
    unittest.main()
