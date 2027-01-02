# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Saved networks in a real browser: remove, rename, export and import again. Set SHOTS to a folder to get pictures."""
import json
import os
import pathlib
import unittest

from playwright.sync_api import expect

import test_browser
from test_browser import CONTRAST, EXPORT

PASSWORD = "a long made-up password"
ID1 = json.loads((pathlib.Path(__file__).parent / "fixture.json").read_text())["offering"][0]["device_id"]


class Networks(test_browser.Browser):
    """Only the tests below, not those of the parent."""
    def begin(self, **how):
        """The lamps of an export are saved, and their network is open."""
        page = self.open("#/import", **how)
        self.read(page, EXPORT)
        page.get_by_role("textbox", name="Name of the network").fill("Garden")
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("link", name="Show networks").click()
        expect(page.get_by_text("Key saved")).to_be_visible()
        self.shot(page, "networks")
        page.get_by_role("link", name="Garden").click()
        expect(page.get_by_role("heading", name="Garden")).to_be_visible()
        return page

    def read(self, page, text):
        page.get_by_label("Choose file").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": text.encode()})

    def look(self, page, name=None):
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 0)
        ratio, text = page.evaluate(CONTRAST)
        self.assertGreaterEqual(ratio, 4.5, text)
        self.shot(page, name)

    def shot(self, page, name):
        if name and os.environ.get("SHOTS"):
            scheme = page.evaluate("document.documentElement.dataset.theme")
            path = pathlib.Path(os.environ["SHOTS"]) / f"{name}-{page.viewport_size['width']}-{scheme}.png"
            page.screenshot(path=path, full_page=not page.locator("dialog").count())

    def confirm(self, page, text):
        button = page.get_by_role("dialog").get_by_role("button", name=text, exact=True)
        expect(button).to_be_enabled()
        button.click()

    def saved(self, page, *numbers):
        """The numbers in the list of lamps, once the page has drawn it."""
        expect(page.locator(".saved b")).to_have_text(numbers)

    def test_remove_several(self):
        for width, scheme in ((412, "dark"), (1400, "light"), (360, "light"), (1400, "dark"), (412, "light")):
            with self.subTest(width=width, scheme=scheme):
                page = self.begin(width=width, scheme=scheme)
                self.look(page, "network")
                self.requests.clear()
                page.get_by_role("checkbox", name="Oak 1, number 1").check()
                page.get_by_role("checkbox", name="Porch, number 3").check()
                self.look(page, "picked")
                page.get_by_role("button", name="Remove 2 lamps").click()
                dialog = page.get_by_role("dialog")
                for text in ("Oak 1, Porch", "They are not reset", "the BRMesh app and other bridges still reach them", "stay reserved"):
                    expect(dialog).to_contain_text(text)
                self.look(page, "remove")
                self.assertEqual(self.sent("networks/remove"), [])
                self.confirm(page, "Remove lamps")
                expect(dialog).to_contain_text("Delete these light_ids in ESPHome, then flash the bridge.")
                block = dialog.get_by_role("textbox").input_value()
                self.assertEqual(["light_id: 1" in block, "light_id: 3" in block, "light_id: 4" in block], [True, True, False])
                self.look(page, "delete-yaml")
                dialog.get_by_role("button", name="Close").click()
                expect(page.get_by_role("heading", name="Off the list")).to_be_visible()
                self.saved(page, "4")
                expect(page.get_by_role("button", name="Remove 2 lamps")).to_have_count(0)
                self.look(page, "removed")
                page.get_by_role("button", name="Put back: Oak 1").click()
                expect(page.locator(".saved b")).to_have_text(["1", "4"])
                page.get_by_role("button", name="Free number 3: Porch").click()
                expect(dialog).to_contain_text("Only if Porch was reset or thrown away.")
                self.look(page, "free")
                self.confirm(page, "Free the number")
                expect(page.get_by_text("Number 3 is freed. A light in Home Assistant still uses it.")).to_be_visible()
                self.look(page, "freed")
                expect(page.get_by_role("heading", name="Off the list")).to_have_count(0)
                self.assertEqual([len(self.sent(f"networks/{p}")) for p in ("remove", "put-back", "free")], [1, 1, 1])
                page.goto(self.url + "#/pair")
                page.get_by_role("textbox", name="Lamp number").fill("4")
                expect(page.get_by_text("In use. Try another.")).to_be_visible()
                page.get_by_role("textbox", name="Lamp number").fill("3")                # Porch in Home Assistant has it still
                expect(page.get_by_text("In use. Try another.")).to_be_visible()
                page.context.close()
                self.doCleanups()
                self.setUp()

    def test_why_a_freed_number_is_still_in_use(self):
        page, used = self.begin(width=360), {}
        page.route("**/api/networks/free", lambda route: route.fulfill(json={"done": 1, "used": used}))
        page.get_by_role("button", name="Remove <b>Gate</b>").click()
        self.confirm(page, "Remove lamp")
        page.get_by_role("dialog").get_by_role("button", name="Close").click()
        for why, text in (({}, "Number 4 is free."),
                          ({"why": "list", "names": []}, "Number 4 is free after the next search."),
                          ({"why": "network", "names": ["<i>Terrace</i>", "Shed"]}, "Number 4 is free here, but used in <i>Terrace</i>, Shed."),
                          ({"why": "doubt", "names": []}, "Number 4 is still in doubt."),
                          ({"why": "nobody", "names": []}, "Number 4 is freed.")):
            with self.subTest(text):
                used.clear()
                used.update({"4": why} if why else {})
                page.get_by_role("button", name="Free number 4: <b>Gate</b>").click()
                self.confirm(page, "Free the number")
                expect(page.get_by_text(text)).to_be_visible()
                self.look(page)

    def test_a_removed_number_is_in_use(self):
        page = self.begin()
        page.get_by_role("button", name="Remove <b>Gate</b>").click()
        self.confirm(page, "Remove lamp")
        page.get_by_role("dialog").get_by_role("button", name="Close").click()
        page.goto(self.url + "#/pair")
        page.get_by_role("textbox", name="Lamp number").fill("4")
        expect(page.get_by_text("In use. Try another.")).to_be_visible()
        expect(page.get_by_role("button", name="Search")).to_be_disabled()

    def test_the_card_on_the_page_of_the_lamp(self):
        for width, scheme in ((412, "dark"), (1400, "light"), (412, "light"), (1400, "dark"), (360, "light")):
            page = self.begin(width=width, scheme=scheme)
            page.goto(self.url + "#/lamp/light.porch")
            button = page.get_by_role("button", name="Remove Porch from Garden")
            test_browser.into_view(button)
            self.look(page)
            if os.environ.get("SHOTS"):
                button.locator("xpath=ancestor::section|ancestor::div[contains(@class,'card')]").last.screenshot(
                    path=pathlib.Path(os.environ["SHOTS"]) / f"lampcard-{width}-{scheme}.png")
            page.context.close()
            self.doCleanups()
            self.setUp()

    def test_from_the_page_of_the_lamp(self):
        page = self.begin()
        page.goto(self.url + "#/lamp/light.porch")
        expect(page.get_by_role("heading", name="Saved in a network")).to_be_visible()
        page.get_by_role("button", name="Rename Porch in Garden").click()
        page.get_by_role("dialog").get_by_role("textbox").fill("Front door")
        page.keyboard.press("Enter")
        expect(page.get_by_role("heading", name="Front door")).to_be_visible()
        test_browser.into_view(page.get_by_role("button", name="Remove Front door from Garden"))
        self.look(page)
        page.get_by_role("button", name="Remove Front door from Garden").click()
        self.confirm(page, "Remove lamp")
        page.get_by_role("dialog").get_by_role("button", name="Close").click()
        expect(page.get_by_text("Off the list. Delete it in ESPHome, too.", exact=False)).to_be_visible()
        self.look(page)
        page.get_by_role("button", name="Put back: Front door").click()
        expect(page.get_by_role("button", name="Remove Front door from Garden")).to_be_visible()
        page.goto(self.url + "#/lamp/light.oak_10")                          # nothing saved has its number
        expect(page.get_by_role("heading", name="Saved in a network")).to_have_count(0)

    def test_the_card_of_a_bluetooth_light(self):
        """Such a light says which network it is from. Another network with the same number has nothing to do with it."""
        page, said = self.begin(), {}

        def state(route):
            answer = route.fetch()
            data = answer.json()
            for lamp in (data.get("view") or {}).get("lamps", []):
                if lamp["id"] == "light.porch":
                    lamp.update(bluetooth=True, network=said["network"](data["view"]))
            route.fulfill(response=answer, json=data)
        page.route("**/api/state*", state)
        for network, seen in ((lambda data: data["networks"][0]["id"], 1), (lambda data: "0badc0de", 0)):
            said["network"] = network
            page.goto(self.url + "#/lamp/light.porch")
            page.reload()
            expect(page.get_by_role("heading", name="What this lamp is")).to_be_visible()
            expect(page.get_by_role("heading", name="Saved in a network")).to_have_count(seen)
        said["network"] = lambda data: data["networks"][0]["id"]
        page.reload()
        page.get_by_role("button", name="Remove Porch from Garden").click()
        self.confirm(page, "Remove lamp")
        page.get_by_role("dialog").get_by_role("button", name="Close").click()
        expect(page.get_by_text("Off the list", exact=True)).to_be_visible()
        page.unroute_all(behavior="wait")

    def test_rename_and_remove_the_network(self):
        page = self.begin(scheme="light")
        page.get_by_role("button", name="Rename the network").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_role("textbox").fill("  ")
        page.keyboard.press("Enter")
        expect(dialog).to_be_visible()                                       # no empty name
        dialog.get_by_role("textbox").fill("<i>Yard</i>")
        page.keyboard.press("Enter")
        expect(page.get_by_role("heading", name="<i>Yard</i>")).to_be_visible()
        page.get_by_role("button", name="Remove network").click()
        for text in ("Its key is deleted", "Remove it with 3 lamps", "Export it first", "Its lamps are not reset"):
            expect(dialog).to_contain_text(text)
        self.look(page, "remove-network")
        self.assertEqual(self.sent("networks/delete"), [])
        self.confirm(page, "Remove it with 3 lamps")
        expect(page.get_by_text("No networks yet")).to_be_visible()
        expect(page.get_by_role("link", name="Export")).to_have_count(0)

    def export(self, page, password=None, keys=True):
        page.goto(self.url + "#/export")
        if not keys:
            page.get_by_role("radio", name="Without keys").check()
        if password:
            page.get_by_role("checkbox", name="Protect with a password").check()
            page.get_by_label("Password, at least 10 characters").fill(password)
            self.look(page, "export-password")
            page.get_by_role("button", name="Export", exact=True).click()
            expect(page.get_by_text("The two passwords are not the same.")).to_be_visible()
            page.get_by_label("The same password again").fill(password)
        else:
            self.look(page, "export")
        with page.expect_download() as download:
            page.get_by_role("button", name="Export", exact=True).click()
        self.assertRegex(download.value.suggested_filename, r"^linkable-hub-config-\d+\.\d+\.\d+[0-9a-z.-]*-\d{4}-\d\d-\d\d\.json$" if keys else r"^linkable-hub-networks-\d{4}-\d\d-\d\d-no-keys\.json$")
        return pathlib.Path(download.value.path()).read_text()

    def test_the_key_on_request(self):
        for width, scheme in ((412, "dark"), (320, "light"), (1400, "dark")):
            with self.subTest(width=width, scheme=scheme):
                self.setUp()
                page = self.begin(width=width, scheme=scheme)
                page.context.grant_permissions(["clipboard-read", "clipboard-write"])
                self.assertEqual(self.sent("networks/key"), [])                                       # nobody asked yet
                self.assertNotIn("1234abcd", page.content())
                self.look(page, "key-hidden")
                page.get_by_role("button", name="Copy the key").click()
                expect(page.get_by_text("Key copied.")).to_be_visible()
                self.assertEqual(page.evaluate("navigator.clipboard.readText()"), "1234abcd")
                self.assertNotIn("1234abcd", page.content())                                          # copied, still not shown
                page.get_by_role("button", name="Show the key").click()
                expect(page.get_by_text("1234abcd", exact=True)).to_be_visible()
                self.look(page, "key-shown")
                page.get_by_role("button", name="Hide the key").click()
                expect(page.get_by_text("1234abcd", exact=True)).to_have_count(0)
                page.get_by_role("button", name="Show the key").click()
                expect(page.get_by_text("1234abcd", exact=True)).to_be_visible()
                here = page.evaluate("location.hash")
                page.get_by_role("link", name="Back").click()
                expect(page.get_by_role("heading", level=1)).to_have_text("Networks")
                page.evaluate("h => { location.hash = h; }", here)
                expect(page.get_by_role("button", name="Show the key")).to_be_visible()               # hidden again
                self.assertNotIn("1234abcd", page.content())
                expect(page.get_by_role("button", name="Type the key")).to_have_count(0)              # a saved one is not typed over
                page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error('no')); document.execCommand = () => false; }")
                page.get_by_role("button", name="Copy the key").click()
                expect(page.get_by_text("Not copied. Select the key yourself.")).to_be_visible()
                expect(page.get_by_text("1234abcd", exact=True)).to_be_visible()

    def test_type_a_key(self):
        for width, scheme in ((412, "dark"), (320, "light")):
            with self.subTest(width=width, scheme=scheme):
                self.setUp()
                page = self.begin(width=width, scheme=scheme)
                self.save_new(page, self.file("Shed", [(101, "Shed lamp")]))
                page.get_by_role("link", name="Shed").click()
                expect(page.get_by_text("None saved")).to_be_visible()
                self.look(page, "key-none")
                page.get_by_role("button", name="Type the key").click()
                box = page.get_by_role("dialog").get_by_role("textbox", name="Key")
                box.fill("0badf00")
                self.confirm(page, "Save")
                expect(page.get_by_role("dialog").get_by_role("alert")).to_contain_text("A key has 8 hex digits: 0-9 and a-f.")
                self.look(page, "key-typed")
                self.assertEqual(self.sent("networks/key-save"), [])
                box.fill("1234abcd")
                self.confirm(page, "Save")
                expect(page.get_by_text("Already saved as Garden.")).to_be_visible()
                self.assertIn("400", self.problems.pop())                                             # the browser notes the answer
                page.get_by_role("button", name="Type the key").click()
                box.fill("0BAD F00D")
                box.press("Enter")
                expect(page.get_by_text("Key saved.")).to_be_visible()
                page.get_by_role("button", name="Show the key").click()
                expect(page.get_by_text("0badf00d", exact=True)).to_be_visible()
                page.get_by_role("button", name="Lines for ESPHome").click()
                dialog = page.get_by_role("dialog")
                self.assertEqual(dialog.get_by_role("textbox", name="secrets.yaml").input_value(), 'fastcon_mesh_key: "0badf00d"')
                expect(dialog).to_contain_text("Another network's key there? Leave it. Changing it makes the bridge forget its other keys.")
                self.look(page, "key-lines")

    def test_export(self):
        for width, scheme in ((412, "dark"), (1400, "light"), (412, "light"), (1400, "dark"), (360, "dark")):
            page = self.begin(width=width, scheme=scheme)
            self.assertIn("1234abcd", self.export(page))
            self.assertNotIn("1234abcd", self.export(page, keys=False))
            page.goto(self.url + "#/networks")
            locked = self.export(page, password=PASSWORD)
            self.assertNotIn("1234abcd", locked)
            for method, url, data in self.requests:
                self.assertFalse(any(s in url for s in ("1234abcd", "password")), url)
                self.assertNotIn("1234abcd", (data or "") if "import" not in url else "")
            self.assertEqual(page.evaluate("JSON.stringify({...localStorage, ...sessionStorage})").find("1234abcd"), -1)
            page.goto(self.url + "#/networks")
            page.goto(self.url + "#/export")                                 # the password is forgotten
            page.get_by_role("checkbox", name="Protect with a password").check()
            self.assertEqual(page.get_by_label("Password, at least 10 characters").input_value(), "")
            page.context.close()
            self.doCleanups()
            self.setUp()

    def test_import_again(self):
        for width, scheme in ((412, "dark"), (1400, "light"), (1400, "dark"), (412, "light"), (360, "light")):
            page = self.begin(width=width, scheme=scheme)
            text = page.evaluate("""async password => {                    // the file of an older version, or of during a key change
              const {view} = await (await fetch('api/state')).json(), body = JSON.stringify({networks: view.networks.map(n => n.id), keys: true, password});
              return (await fetch('api/networks/export', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Lamp-Page': '1'}, body})).text();
            }""", PASSWORD)
            page.goto(self.url + "#/networks")
            page.get_by_role("link", name="Garden").click()
            for old, new in (("Porch", "Door"), ("Oak 1", "Oak one")):
                page.get_by_role("button", name=f"Rename {old}", exact=True).click()
                page.get_by_role("dialog").get_by_role("textbox").fill(new)
                page.get_by_role("dialog").get_by_role("button", name="Save").click()
                expect(page.locator(".saved")).to_contain_text(new)
            page.goto(self.url + "#/import")
            self.read(page, text)
            box = page.get_by_label("Password", exact=True)
            box.fill("not the password")
            page.get_by_role("button", name="Open", exact=True).click()
            expect(page.get_by_text("Wrong password, or the file was changed")).to_be_visible()
            self.assertIn("400", self.problems.pop())                        # the browser notes the answer
            self.look(page, "import-password")
            box.fill(PASSWORD)
            page.keyboard.press("Enter")
            door = page.get_by_role("group", name="Number 3")
            expect(door).to_contain_text("Same lamp. Different: the name.")
            self.assertTrue(door.get_by_role("radio", name="Keep Door").is_checked())     # nothing is replaced by itself
            expect(page.get_by_text("1 saved already")).to_be_visible()
            door.get_by_role("radio", name="Use the export: Porch").check()
            self.look(page, "conflict")
            page.get_by_role("button", name="Save", exact=True).click()
            expect(page.get_by_text("1 lamp changed.")).to_be_visible()
            page.get_by_role("link", name="Show networks").click()
            page.get_by_role("link", name="Garden").click()
            expect(page.locator(".saved")).to_contain_text("Porch")
            expect(page.locator(".saved")).to_contain_text("Oak one")
            self.assertEqual(self.sent("import/save")[-1]["take"], [3])
            page.context.close()
            self.doCleanups()
            self.setUp()


    def file(self, name, lamps, key=None, **more):
        """An export of this add-on with one network. lamps: [(number, name)]"""
        return json.dumps({"format": "linkable-hub-networks", "version": 1, "networks": [{"name": name, "key": key, "lamps": [
            {"number": n, "name": l, "type": 43169} for n, l in lamps], **more}]})

    def bring(self, page, text):
        page.goto(self.url + "#/networks")
        page.goto(self.url + "#/import")
        again = page.get_by_role("button", name="Choose another file")
        expect(again.or_(page.get_by_label("Choose file"))).to_be_visible()      # the page draws one of the two
        if again.count():
            again.click()
        self.read(page, text)

    def save_new(self, page, text):
        self.bring(page, text)
        page.get_by_role("button", name="Save", exact=True).click()
        page.get_by_role("link", name="Show networks").click()

    def test_ticks_do_not_stay(self):
        page = self.begin()
        page.get_by_role("checkbox", name="Oak 1, number 1").check()
        page.get_by_role("button", name="Remove Oak 1").click()              # with its own button, not the one for all ticked ones
        self.confirm(page, "Remove lamp")
        page.get_by_role("dialog").get_by_role("button", name="Close").click()
        page.get_by_role("button", name="Put back: Oak 1").click()
        expect(page.get_by_role("checkbox", name="Oak 1, number 1")).not_to_be_checked()
        page.get_by_role("checkbox", name="Oak 1, number 1").check()
        self.save_new(page, self.file("Shed", [(1, "Shed 1"), (2, "Shed 2")]))
        page.get_by_role("link", name="Garden").click()
        page.get_by_role("checkbox", name="Oak 1, number 1").check()
        shed = next(n["id"] for n in page.evaluate("fetch('api/state').then(r => r.json())")["view"]["networks"] if n["name"] == "Shed")
        page.evaluate("id => { location.hash = '#/network/' + id; }", shed)  # straight from one network to the other
        expect(page.get_by_role("heading", name="Shed", exact=True)).to_be_visible()
        expect(page.get_by_role("checkbox", name="Shed 1, number 1")).not_to_be_checked()

    def test_choices_are_for_one_network(self):
        page = self.begin()
        for name in ("Shed", "Barn"):
            self.save_new(page, self.file(name, [(1, f"{name} 1")]))
        self.bring(page, self.file("New", [(1, "Hedge")], key="0badf00d"))

        def target(old, new):
            page.get_by_role("button", name=old, exact=True).click()
            page.get_by_role("dialog").get_by_text(new, exact=True).click()
        target("Save as a new network", "Shed")
        page.get_by_role("radio", name="Replace Shed 1 with Hedge").check()
        target("Add to Shed", "Barn")
        expect(page.get_by_role("radio", name="Keep Barn 1, leave out Hedge")).to_be_checked()

    def test_the_choice_shows_what_differs(self):
        page = self.begin()
        self.bring(page, json.dumps({"format": "linkable-hub-networks", "version": 1, "networks": [{"name": "Garden", "key": "1234abcd", "groups": [{"number": 2, "name": "Path"}], "lamps": [
            {"number": 3, "name": "Porch", "type": 43169, "groups": [2]}, {"number": 9, "name": "Porch", "type": 43050}]}]}))
        three = page.get_by_role("group", name="Number 3")
        expect(three).to_contain_text("Color, cold and warm white (type 43050), no group")
        expect(three).to_contain_text("Color and white (type 43169), Path")

    def test_a_lamp_left_out_gives_no_number(self):
        page = self.begin()
        light = page.evaluate("fetch('api/state').then(r => r.json())")["view"]["lamps"]
        name = next(l["name"] for l in light if not l["number"] and sum(m["name"] == l["name"] for m in light) == 1 and l["kind"] != "group")
        self.save_new(page, self.file("Shed", [(101, "Shed lamp")]))
        self.bring(page, self.file("New", [(101, name)], key="0badf00d"))
        expect(page.get_by_text("Same name in Home Assistant")).to_be_visible()
        page.get_by_role("button", name="Save as a new network").click()
        page.get_by_role("dialog").get_by_text("Shed", exact=True).click()
        expect(page.get_by_text("Same name in Home Assistant")).to_have_count(0)
        page.get_by_role("radio", name="Replace Shed lamp with").check()
        expect(page.get_by_text("Same name in Home Assistant")).to_be_visible()
        expect(page.get_by_text("Shed lamp leaves the list.")).to_be_visible()

    def test_the_old_number_of_a_moved_lamp(self):
        """The user removed nothing here, so no text may say that."""
        def file(number, name):
            data = json.loads(self.file("Garden", [(number, name)], key="0badf00d"))
            data["networks"][0]["lamps"][0]["device_id"] = ID1
            return json.dumps(data)
        for width, scheme in ((412, "dark"), (1400, "light"), (360, "light")):
            page = self.open("#/import", width=width, scheme=scheme)
            self.read(page, file(3, "Porch"))
            page.get_by_role("button", name="Save", exact=True).click()
            self.bring(page, file(5, "Fence"))
            page.get_by_role("radio", name="Use number 5: Fence").check()
            page.get_by_role("button", name="Save", exact=True).click()
            page.get_by_role("link", name="Show networks").click()
            expect(page.get_by_text("1 lamp, 1 off the list")).to_be_visible()
            page.get_by_role("link", name="Garden").click()
            self.saved(page, "5")
            off = page.locator(".card", has=page.get_by_role("heading", name="Off the list"))
            expect(off).to_contain_text("Number 3, taken off")
            self.assertNotRegex(off.inner_text(), "(?i)remove")
            self.look(page, "moved")
            page.goto(self.url + "#/lamp/light.porch")                       # Home Assistant has a light with the old number
            here = page.locator(".card", has=page.get_by_role("heading", name="Saved in a network"))
            expect(here).to_contain_text("Off the list. Delete it in ESPHome, too.")
            self.assertNotRegex(here.inner_text(), "(?i)you remove")
            self.look(page)
            self.bring(page, self.file("Garden", [(3, "Gate")], key="0badf00d"))
            expect(page.get_by_role("group", name="Number 3")).to_contain_text("Porch may still have this number.")
            self.look(page, "moved-import")
            page.context.close()
            self.doCleanups()
            self.setUp()

    def test_a_number_in_doubt(self):
        """Freed, it may still be in use: the page says so, as the server told."""
        def used(route):
            answer = route.fetch()
            route.fulfill(response=answer, json={**answer.json(), "used": {"9": {"why": "light", "names": []}}})
        for width, scheme in ((412, "dark"), (1400, "light"), (412, "light"), (1400, "dark"), (360, "light")):
            page = self.open("#/import", width=width, scheme=scheme)
            self.read(page, self.file("Garden", [(1, "Gate")], key_saved=True, reserved=[{"reason": "pairing_unclear", "number": 9}]))
            expect(page.get_by_text("Not in this file")).to_be_visible()
            page.get_by_role("button", name="Save", exact=True).click()
            expect(page.get_by_text("1 new lamp.")).to_be_visible()
            self.bring(page, self.file("Garden", [(1, "Gate"), (9, "Fence")]))
            page.get_by_role("button", name="Save as a new network").click()
            page.get_by_role("dialog").get_by_text("Garden", exact=True).click()
            nine = page.get_by_role("group", name="Number 9")
            expect(nine).to_contain_text("Maybe another lamp's number.")
            expect(nine).to_contain_text("Number 9 stays in doubt.")
            self.look(page, "doubt-import")
            page.goto(self.url + "#/networks")
            page.get_by_role("link", name="Garden").click()
            self.look(page, "doubt")
            page.get_by_role("button", name="Free number 9").click()
            self.look(page, "doubt-free")
            page.route("**/api/networks/free", used)
            self.confirm(page, "Free the number")
            expect(page.get_by_text("Number 9 is freed. A light in Home Assistant still uses it.")).to_be_visible()
            expect(page.get_by_role("heading", name="Numbers in doubt")).to_have_count(0)
            page.context.close()
            self.doCleanups()
            self.setUp()


for name in dir(test_browser.Browser):       # what the parent tests is tested there
    if name.startswith("test_") and name not in vars(Networks):
        setattr(Networks, name, None)

if __name__ == "__main__":
    unittest.main()
