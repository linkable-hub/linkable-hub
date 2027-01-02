#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Getting the key that a bridge already has, in a real browser. SHOTS=folder saves pictures of it."""
import json
import os
import pathlib
import unittest

import test_browser as base
from playwright.sync_api import expect

NORTH, SOUTH = "dev-north", "dev-south"
KEY, OTHER = "9f3ac15e", "c4d2817b"
LONG = "A bridge in the garden house with a name that is longer than the page is wide"


def says(*keys, placeholder=False):
    return {"keys": [{"number": n, "key": k, "active": i == 0, "lamps": lamps} for i, (n, k, lamps) in enumerate(keys)], "placeholder": placeholder}


class BridgeKeys(unittest.TestCase):
    setUpClass = classmethod(base.Browser.setUpClass.__func__)
    serve, open, tearDown, sent, message = base.Browser.serve, base.Browser.open, base.Browser.tearDown, base.Browser.sent, base.Browser.message

    def begin(self, answers, able=("north", "south"), name=None, **how):
        raw = json.loads(self.newer.read_text(encoding="utf-8"))
        raw["esphome_services"].update({f"ble_bridge_{side}_fastcon_get_keys": {} for side in able})
        raw["bridge_keys"] = answers
        if name:
            next(d for d in raw["devices"] if d["id"] == NORTH)["name_by_user"] = name
        made = self.newer.with_name("keys.json")
        made.write_text(json.dumps(raw), encoding="utf-8")
        self.network_changed = []
        self.serve(made)
        return self.open("#/networks", **how)

    def looks_right(self, page, name):
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0, name)
        ratio, text = page.evaluate(base.CONTRAST)
        self.assertGreaterEqual(ratio, 4.5, (name, text))
        small = page.evaluate("[...document.querySelectorAll('main button, main a, dialog button')].filter(n => n.getBoundingClientRect().height < 44).map(n => n.textContent)")
        self.assertEqual(small, [], name)
        if os.environ.get("SHOTS"):
            page.screenshot(path=pathlib.Path(os.environ["SHOTS"]) / f"{name}.png", full_page=not page.locator("dialog").count())

    def no_key_in(self, page):
        """Neither on the page nor in what the add-on tells it."""
        told = page.content() + page.evaluate("fetch('api/state').then(r => r.text())") + json.dumps([d for _, _, d in self.requests])
        self.assertNotIn(KEY, told.lower())

    def test_one_tap(self):
        for width, scheme in ((412, "dark"), (360, "light"), (1400, "light"), (1400, "dark")):
            with self.subTest(width=width, scheme=scheme):
                page = self.begin({NORTH: says((1, KEY, [])), SOUTH: says((1, KEY, []))}, width=width, scheme=scheme, name=LONG)
                row = page.get_by_role("button", name=f"Get the key from {LONG}")
                expect(row).to_be_visible()
                self.looks_right(page, f"1-row-{width}-{scheme}")
                self.assertEqual(self.sent("networks/bridge-key"), [])
                row.click()
                expect(page.get_by_text(f"Added: {LONG[:20]}")).to_be_visible()
                self.looks_right(page, f"2-added-{width}-{scheme}")
                self.assertEqual(self.sent("networks/bridge-key"), [{"bridge": NORTH, "chosen": {}}])
                expect(page.get_by_role("link", name=LONG[:20])).to_be_visible()
                expect(page.get_by_role("button", name="Get the key from")).to_have_count(0)      # the linked bridge has the same key
                self.no_key_in(page)
                page.context.close()
                self.doCleanups()

    def test_it_asks_once(self):
        page = self.begin({NORTH: says((1, KEY, []))})
        page.evaluate("location.hash = '#/import'")
        page.get_by_label("Choose file").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": json.dumps({
            "BleDv": [{"addr": 40, "name": "Plum", "type": 43169}]}).encode()})
        page.get_by_role("textbox", name="Name of the network").fill("Garden")
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("link", name="Show networks").click()
        page.get_by_role("button", name="Get the key from North bridge").click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_role("heading", name="Save as")).to_be_visible()
        expect(dialog.get_by_role("button", name="A new network")).to_be_visible()
        self.looks_right(page, "3-ask")
        dialog.get_by_role("button", name="Garden").click()
        expect(page.get_by_text("Key saved: Garden. 5 lamps added to Garden", exact=True)).to_be_visible()
        self.assertEqual([list(s["chosen"]) for s in self.sent("networks/bridge-key")], [[], ["1"]])
        self.no_key_in(page)
        expect(page.get_by_role("button", name="Get the key from North bridge")).to_have_count(0)
        page.evaluate("""fetch('api/networks/bridge-key', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'},
            body: JSON.stringify({bridge: 'dev-north', chosen: {}})}).then(r => r.json()).then(a => window.again = a)""")
        page.wait_for_function("window.again")
        self.assertEqual(page.evaluate("again"), {"networks": [{"name": "Garden", "what": "saved", "lamps": 0}], "unclear": 0, "reserved": 0})

    def test_a_typed_key_that_is_wrong(self):
        page = self.begin({NORTH: says((1, KEY, []))}, width=360)
        post = """async ([path, data]) => (await fetch('api/' + path, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'}, body: JSON.stringify(data)})).json()"""
        page.evaluate("location.hash = '#/import'")
        page.get_by_label("Choose file").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": json.dumps({
            "BleDv": [{"addr": 1, "name": "Plum", "type": 43169}]}).encode()})
        page.get_by_role("textbox", name="Name of the network").fill("Garden")
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("link", name="Show networks").click()
        network = page.evaluate("fetch('api/state').then(r => r.json()).then(s => s.view.networks[0].id)")
        page.evaluate(post, ["networks/key-save", {"network": network, "key": OTHER}])
        button, dialog = page.get_by_role("button", name="Get the key from North bridge"), page.get_by_role("dialog")
        button.click()
        expect(dialog.get_by_role("heading", name="Save as")).to_be_visible()             # nobody knows whether the lamp is at this bridge
        expect(dialog.get_by_role("button", name="A new network")).to_be_visible()
        self.looks_right(page, "5-perhaps")
        dialog.get_by_role("button", name="Cancel").click()
        expect(button).to_be_visible()
        sure = {"ask": {"key": 1, "several": False, "new": False, "networks": [{"id": network, "name": "Garden", "typed": True}]}}
        page.route("**/api/networks/bridge-key", lambda route: route.fulfill(json=sure), times=1)
        button.click()                                                                     # as when this bridge has paired it
        expect(dialog.get_by_role("heading", name="Garden has another key")).to_be_visible()
        expect(dialog.get_by_role("button", name="Use the key of this bridge")).to_be_visible()
        expect(dialog.get_by_role("button", name="A new network")).to_have_count(0)
        self.looks_right(page, "6-wrong")
        dialog.get_by_role("button", name="Cancel").click()
        page.route("**/api/networks/bridge-key", lambda route: route.fulfill(json={"networks": [{"name": "Shed", "what": "saved", "lamps": 0}], "unclear": 0, "reserved": 0, "other": ["Garden"]}), times=1)
        button.click()
        expect(page.get_by_text("Already saved: Shed. Garden has another key", exact=True)).to_be_visible()
        button.click()
        dialog.get_by_role("button", name="Garden Replaces its key").click()
        expect(page.get_by_text("Key saved: Garden.")).to_be_visible()
        expect(button).to_have_count(0)
        self.assertEqual(page.evaluate(post, ["networks/key", {"network": network}])["key"], KEY)

    def test_a_removed_lamp_stays_away(self):
        page = self.begin({SOUTH: says((1, KEY, []))})
        page.get_by_role("button", name="Get the key from BLE Bridge South").click()
        expect(page.get_by_text("Added: BLE Bridge South,")).to_be_visible()
        page.evaluate("""async () => { const post = (path, data) => fetch('api/' + path, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'}, body: JSON.stringify(data)});
            const n = (await (await fetch('api/state')).json()).view.networks[0]; await post('networks/remove', {network: n.id, numbers: [n.lamps[0].number]}); }""")
        page.evaluate("bridge => fetch('api/networks/bridge-key', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'}, body: JSON.stringify({bridge, chosen: {}})}).then(r => r.json()).then(a => window.again = a)", SOUTH)
        page.wait_for_function("window.again")
        self.assertEqual(page.evaluate("[again.networks[0].what, again.networks[0].lamps, again.unclear, again.reserved]"), ["saved", 0, 0, 1])      # the removed one stays away

    def test_a_new_network_instead(self):
        page = self.begin({NORTH: says((1, KEY, [1]), (2, OTHER, [2]))})
        page.get_by_role("button", name="Get the key from North bridge").click()
        expect(page.get_by_text("Added: North bridge, key 1, 1 lamp. Added: North bridge, key 2, 1 lamp. 3 lamps left out: key not clear", exact=True)).to_be_visible()
        self.looks_right(page, "4-two")

    def test_no_answer(self):
        page = self.begin({SOUTH: says(placeholder=True)})
        page.get_by_role("button", name="Get the key from North bridge").click()
        expect(page.get_by_text("Home Assistant did not take it. Try again.")).to_be_visible()
        page.get_by_role("button", name="Get the key from BLE Bridge South").click()
        expect(page.get_by_text("This bridge has no key of its own yet.")).to_be_visible()
        expect(page.get_by_role("button", name="Get the key from")).to_have_count(2)
        self.problems = [p for p in self.problems if "400" not in p and "50" not in p]                # the browser notes each refusal

    def test_a_bridge_that_cannot(self):
        page = self.begin({}, able=())
        expect(page.get_by_role("button", name="Get the key from")).to_have_count(0)


if __name__ == "__main__":
    unittest.main()
