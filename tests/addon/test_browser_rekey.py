# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Changing the key of a network in a real browser, with the bridges and lamps of test_rekey.py. Set SHOTS to a folder to get pictures."""
import asyncio
import json
import pathlib
import re
import tempfile
import threading
import time
import unittest
from unittest import mock

from aiohttp import web
from playwright.sync_api import expect

import test_browser
import test_browser_networks
import test_rekey
from lampui import exporting, hub as hubs, pairing, rekey, server
from lampui.networks import Networks
from test_rekey import GATE, IDS, KEY, NORTH, OAK, OTHER, PORCH, SOUTH


class Rekey(test_browser.Browser):
    look, shot, confirm = (getattr(test_browser_networks.Networks, name) for name in ("look", "shot", "confirm"))

    def setUp(self):
        """The add-on runs in this program, so that a test can reach the bridges and lamps."""
        for module, name, value in ((pairing, "START_S", 1), (rekey, "READ_S", 0.5), (rekey, "SETTLE_S", 0.05), (rekey, "QUIET_S", 0.05), (rekey, "LISTEN_S", 1)):
            patch = mock.patch.object(module, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = pathlib.Path(folder.name) / "networks.json"
        self.loop = asyncio.new_event_loop()
        thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        thread.start()
        self.addCleanup(self.loop.close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.loop.call_soon_threadsafe, self.loop.stop)
        self.runner = None

    def run_there(self, job):
        async def go():
            result = job()
            return await result if asyncio.iscoroutine(result) else result
        return asyncio.run_coroutine_threadsafe(go(), self.loop).result(20)

    def home(self, lamps=(OAK, PORCH, GATE), raw=None, **more):
        networks = Networks(self.path)
        self.id = networks.add("Garden", bytes.fromhex(KEY), lamps, {2: "Path"}, **more)
        self.start(networks, raw)
        return self.hub

    def start(self, networks, raw=None):
        async def serve():
            self.hub = test_rekey.Home(networks, raw or test_rekey.fixture(lights=[(l.number, l.name, NORTH) for n in networks.all() for l in n.lamps]))
            self.hub.pairing.poll = 0.05
            port = test_browser.free_port()
            self.runner = web.AppRunner(server.make_app(self.hub, preview_port=port))
            await self.runner.setup()
            await web.TCPSite(self.runner, "127.0.0.1", port).start()
            test_browser.Prefix.target = port
        self.run_there(serve)
        self.addCleanup(self.stop)

    def stop(self):
        if self.runner:
            async def end():
                await self.hub.stop()
                await self.runner.cleanup()
            self.run_there(end)
            self.runner = None

    def restart(self):
        """The add-on starts again. The bridges and lamps stay as they are."""
        old = self.hub
        self.stop()
        self.start(Networks(self.path))

        def same():
            for name in ("rings", "lamps", "quiet", "offered", "mode", "says_key"):
                setattr(self.hub, name, getattr(old, name))
            for b in self.hub.rings:
                self.hub.tell_ring(b)
        self.run_there(same)

    def ready(self, bridges=(NORTH, SOUTH), **how):
        """The bridges have the new key."""
        self.home(**how)

        async def begin():
            self.hub.networks.new_key(self.id)
            self.copy()
            await self.hub.rekey.give(self.id, bridges)
        self.run_there(begin)

    def copy(self):
        self.hub.networks.exported([self.id])
        self.hub.networks.filed(self.id)

    def give(self, page):
        expect(self.button(page, "Give the new key")).to_be_disabled()
        page.get_by_role("radio", name="I excluded them and restarted").check()
        self.button(page, "Give the new key").click()

    def button(self, page, name, exact=True):
        return page.get_by_role("button", name=name, exact=exact)

    def lamp(self, page, name):
        return page.locator(".moves li", has=page.get_by_role("heading", name=name, exact=True))

    def begin_move(self, page, name):
        self.button(page, f"Move {name}").click()
        if page.get_by_role("dialog").get_by_role("heading", name=f"Bridge close to {name}?").count():
            page.get_by_role("dialog").get_by_role("button", name="North bridge").click()

    def move(self, page, name, number, shots=False, end="Continue"):
        self.begin_move(page, name)
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("witch it off and on fast")
        if shots:
            self.look(page, "4-move")
        self.run_there(lambda: self.hub.reset(number))
        self.confirm(page, "Search for the lamp")
        page.locator(".found").click()
        expect(dialog).to_contain_text(f"Is this {name}?")
        if shots:
            self.look(page, "5-found")
        self.confirm(page, "Yes, move it")
        expect(self.button(page, end)).to_be_visible(timeout=15000)
        if shots:
            self.look(page, "6-moved")
        self.button(page, end).click()

    def no_key(self, page):
        """No key came to the page, except in the two files."""
        keys = [k.hex() for n in Networks(self.path).all() for k in n.keys]
        self.assertTrue(keys)
        for text in (page.content(), page.evaluate("JSON.stringify([location.href, document.title, {...localStorage}, {...sessionStorage}])"), *(str(r) for r in self.requests)):
            for key in keys:
                self.assertNotIn(key, text)

    def test_the_whole_way(self):
        for width, scheme in ((412, "dark"), (1400, "light"), (412, "light"), (1400, "dark"), (320, "dark")):
            with self.subTest(width=width, scheme=scheme):
                self.home(lamps=[OAK, PORCH])
                page = self.open(f"#/network/{self.id}", width=width, scheme=scheme)
                page.get_by_role("link", name="Change the key").click()
                expect(page.get_by_text("Reset and pair 2 lamps again: 5 minutes each.")).to_be_visible()
                self.look(page, "1-start")
                self.button(page, "Make a new key").click()
                expect(page.get_by_role("heading", name="Save a copy first")).to_be_visible()
                self.look(page, "2-copy")
                self.button(page, "Save the file").click()
                with page.expect_download() as file:
                    self.confirm(page, "Save the file")
                saved = json.loads(pathlib.Path(file.value.path()).read_text())["networks"][0]
                new = self.run_there(lambda: self.hub.networks.get(self.id).change.key.hex())
                self.assertEqual((saved["key"], saved["key_change"]["key"]), (KEY, new))
                expect(self.button(page, "Save it again")).to_be_visible()
                self.look(page, "2-saved")
                self.button(page, "I have the file").click()
                expect(page.get_by_role("checkbox", name=re.compile("^North bridge"))).to_be_checked()
                page.get_by_role("checkbox", name=re.compile("^BLE Bridge South")).uncheck()
                expect(page.get_by_text(re.compile("^Choose .*, too, or it can't control moved lamps"))).to_be_visible()
                page.get_by_role("checkbox", name=re.compile("^BLE Bridge South")).check()
                self.button(page, "Show how").click()
                expect(page.get_by_role("textbox", name="Keep keys out of history")).to_have_value(re.compile("- call_service"))
                self.look(page, "3-history")
                self.button(page, "Close").click()
                self.look(page, "3-bridges")
                self.give(page)
                expect(page.get_by_role("heading", name="0 of 2 lamps on the new key")).to_be_visible()
                expect(page.get_by_text("Up to date", exact=True)).to_have_count(2)
                self.move(page, "Oak", 1, shots=True)
                expect(page.get_by_role("heading", name="1 of 2 lamps on the new key")).to_be_visible()
                expect(self.lamp(page, "Oak")).to_contain_text("Number 1. On the new key")
                expect(self.lamp(page, "Porch")).to_contain_text("Still on the old key")
                expect(self.button(page, "Move Oak")).to_have_count(0)
                self.look(page, "7-list")
                self.button(page, "Save a new file").click()
                with page.expect_download():
                    self.confirm(page, "Save the file")
                self.button(page, "Yes, I have it").click()
                expect(page.get_by_text("Your backup file is outdated")).to_have_count(0)
                self.no_key(page)
                self.move(page, "Porch", 3)
                expect(page.get_by_role("heading", name="Last step")).to_be_visible()
                self.look(page, "8-last")
                self.button(page, "Forget the old key").click()
                self.confirm(page, "Forget it")
                expect(page.get_by_role("heading", name="Lamps have the key")).to_be_visible()
                self.look(page, "9-configuration")
                self.assertEqual([sorted(r.keys) for r in self.hub.rings.values()], [[2], [2]])
                with page.expect_download() as file:
                    self.button(page, "Save the file").click()
                self.assertIn(f'\nfastcon_mesh_key: "{new}"\n', pathlib.Path(file.value.path()).read_text())
                self.no_key(page)
                page.get_by_role("link", name="Back").click()
                expect(page.get_by_role("link", name="New key: one step left")).to_be_visible()
                self.look(page, "10-network")
                page.get_by_role("link", name="New key: one step left").click()
                for name in ("BLE Bridge South", "North bridge"):
                    self.button(page, f"{name}: done").click()
                expect(self.button(page, "Make a new key")).to_be_enabled()
                page.context.close()
                self.doCleanups()
                self.assertEqual(self.problems, [])
                self.setUp()

    def test_the_key_of_a_bridge_that_was_left_out(self):
        """"Get the key from a bridge" can't tell whether it is the old one. The way out that it names is really there."""
        raw = test_rekey.fixture(lights=[(OAK.number, OAK.name, NORTH)])
        raw.setdefault("esphome_services", {})["ble_bridge_south_fastcon_get_keys"] = {}
        raw["bridge_keys"] = {SOUTH: {"keys": [{"number": 1, "key": "c4d2817b", "active": True, "lamps": []}], "placeholder": False}}
        self.home((OAK,), raw)
        networks = self.hub.networks
        self.run_there(lambda: networks._change(networks.get(self.id), flash={NORTH: 2, SOUTH: None}))
        page = self.open("#/networks")
        self.button(page, "Get the key from BLE Bridge South").click()
        expect(page.get_by_text("This may be the old key of Garden. If not, tap Done for BLE Bridge South under Networks, Garden.")).to_be_visible()
        page.get_by_role("link", name="Garden").click()
        page.get_by_role("link", name="New key: one step left").click()
        done = self.button(page, "BLE Bridge South: done")
        expect(done).to_have_text("Done")
        done.click()
        expect(done).to_have_count(0)
        page.evaluate("location.hash = '#/networks'")
        self.button(page, "Get the key from BLE Bridge South").click()
        expect(page.get_by_text("Added: BLE Bridge South")).to_be_visible()
        self.assertEqual([p for p in self.problems if "400" not in p], [])
        self.problems = []

    def test_a_lamp_that_is_not_heard(self):
        for width, scheme in ((412, "dark"), (1400, "light"), (320, "light")):
            with self.subTest(width=width):
                self.ready(lamps=[OAK, PORCH])
                self.hub.quiet.add(1)
                page = self.open(f"#/rekey/{self.id}", width=width, scheme=scheme)
                with mock.patch.object(pairing, "SPARE_S", 1 - pairing.JOIN_S), mock.patch.object(pairing, "GONE_S", 0.3):
                    self.move(page, "Oak", 1, end="Back to the list")
                expect(self.lamp(page, "Oak")).to_contain_text("Key not sure")
                self.look(page, "unclear")
                self.button(page, "Check Oak").click()
                expect(self.lamp(page, "Oak")).to_contain_text("Watch the lamp.")
                dialog = page.get_by_role("dialog")
                expect(dialog).to_contain_text("Did Oak blink?")
                self.look(page, "blinked")
                dialog.get_by_role("button", name="I am not sure").click()
                expect(page.get_by_text("Up to date", exact=True)).to_have_count(2)
                expect(self.lamp(page, "Oak")).to_contain_text("Key not sure")
                self.button(page, "Check Oak").click()
                dialog.get_by_role("button", name="No", exact=True).click()
                expect(dialog).to_contain_text("Now BLE Bridge South told it to blink.")
                self.look(page, "blinked-2")
                dialog.get_by_role("button", name="No", exact=True).click()
                expect(self.lamp(page, "Oak")).to_contain_text("Tried, not moved yet")
                self.button(page, "Check Oak").click()
                dialog.get_by_role("button", name="Yes, it blinked").click()
                expect(self.lamp(page, "Oak")).to_contain_text("On the new key: blinked")
                self.assertEqual([s["blinked"] for s in self.sent("rekey/said")], [False, False, True])
                page.context.close()
                self.doCleanups()
                self.setUp()

    def test_go_on_later(self):
        """Another window, the page closed, and a restart of the add-on."""
        self.ready(lamps=[OAK, PORCH])
        page = self.open(f"#/rekey/{self.id}")
        self.move(page, "Oak", 1)
        page.context.close()
        self.restart()
        page = self.open("#/networks")
        expect(page.get_by_text("key change not finished")).to_be_visible()
        page.get_by_role("link", name="Garden").click()
        page.get_by_role("link", name="Key change not finished 1 of 2 lamps on the new key").click()
        expect(self.lamp(page, "Oak")).to_contain_text("On the new key")
        other = page.context.new_page()
        other.goto(self.url + f"#/rekey/{self.id}")
        self.run_there(lambda: self.hub.reset(3))
        self.begin_move(page, "Porch")
        self.confirm(page, "Search for the lamp")
        expect(other.locator(".found")).to_be_visible()                      # both show the same
        other.goto(self.url + "#/pair")
        expect(other.get_by_role("heading", name="Porch is changing keys")).to_be_visible()
        other.get_by_role("link", name="Continue").click()
        self.button(other, "Stop the search").click()
        self.button(page, "Back to the list").click()
        expect(self.button(page, "Move Porch")).to_be_enabled()

    def test_another_lamp_answers(self):
        self.ready()
        page = self.open(f"#/rekey/{self.id}", width=320)
        self.run_there(lambda: (self.hub.reset(3), self.hub.offered.update({IDS[50]: (50, 43169)})))
        self.begin_move(page, "Oak")
        self.confirm(page, "Search for the lamp")
        found = page.locator(".found")
        expect(found).to_have_count(2)
        expect(found.filter(has_text="This is Porch, not Oak.")).to_be_disabled()
        self.look(page, "others")
        found.filter(has_text="New here").click()
        expect(page.get_by_role("dialog")).to_contain_text("Maybe a neighbor's.")
        self.confirm(page, "Yes, move it")
        expect(page.get_by_text("This is not Oak: another ID.")).to_be_visible()
        self.assertEqual(self.hub.lamps[50], None if 50 in self.hub.lamps and self.hub.lamps[50] is None else KEY)
        self.problems = [p for p in self.problems if "400" not in p]

    def test_bridges(self):
        for width, scheme in ((412, "dark"), (1400, "light"), (320, "light")):
            with self.subTest(width=width):
                self.ready(bridges=[NORTH], lamps=[OAK, PORCH])
                page = self.open(f"#/rekey/{self.id}", width=width, scheme=scheme)
                expect(page.get_by_text("BLE Bridge South can't control moved lamps.")).to_be_visible()
                self.button(page, "Give it the key").click()
                self.look(page, "missing")
                self.give(page)
                expect(page.get_by_text("Up to date", exact=True)).to_have_count(2)
                self.run_there(lambda: self.hub.offline(SOUTH))
                expect(self.button(page, "Leave out BLE Bridge South")).to_be_visible()
                self.move(page, "Oak", 1)
                self.run_there(lambda: self.hub.offline(SOUTH, False))
                self.button(page, "Update it: BLE Bridge South").click()
                expect(page.get_by_text("Up to date", exact=True)).to_have_count(2)
                self.run_there(lambda: self.hub.offline(SOUTH))
                self.move(page, "Porch", 3)
                self.button(page, "Forget the old key").click()
                self.confirm(page, "Forget it")
                expect(page.get_by_role("heading", name="Forgetting the old key")).to_be_visible()
                self.look(page, "forgetting")
                self.button(page, "Leave out BLE Bridge South").click()
                self.confirm(page, "Leave it out")
                self.button(page, "Try again").click()
                expect(page.get_by_text("BLE Bridge South: works only once flashed.")).to_be_visible()
                expect(page.get_by_text("In ESPHome, replace the old key under Secrets.")).to_be_visible()
                expect(page.get_by_text("replace only this network's old key")).to_have_count(0)
                page.context.close()
                self.doCleanups()
                self.setUp()

    def test_a_bridge_that_is_not_added(self):
        """The page names it before the bridges get the key and before the old one goes, and it can still be added in between."""
        for lamps, text in (((OAK, test_rekey.store_file.replace(PORCH, bridge=SOUTH)), " has lamps here, but is not added. Add it, or it gets no new key."), ((OAK,), " is not added. Does it control these lamps? Then add it, or it gets no new key.")):
            for width, scheme in ((412, "dark"), (1400, "light")):
                with self.subTest(text, width=width):
                    self.home(lamps)

                    def begin():
                        self.hub.start_over.remove(SOUTH)
                        self.hub.networks.new_key(self.id)
                        self.copy()
                    self.run_there(begin)
                    page = self.open(f"#/rekey/{self.id}", width=width, scheme=scheme)
                    says = page.locator("main").get_by_text(re.compile(f"^BLE Bridge South{re.escape(text)}$"))
                    expect(says).to_have_count(1)
                    expect(page.get_by_role("link", name="Add a bridge")).to_have_count(1)
                    self.look(page, "not-added")
                    self.give(page)
                    expect(page.get_by_text("Up to date", exact=True)).to_have_count(1)
                    expect(says).to_have_count(1)                                                 # now at the end

                    async def moved():
                        self.hub.networks.set_change(self.id, lamps={l.number: "said" for l in lamps})
                        await self.hub.rekey.update(self.id, NORTH)
                    self.run_there(moved)
                    self.button(page, "Forget the old key").click()
                    expect(page.get_by_role("dialog").get_by_text(text)).to_be_visible()
                    page.get_by_role("dialog").get_by_role("button", name="Forget it").and_(page.locator("[aria-disabled]")).wait_for(state="detached")
                    self.button(page, "Cancel").click()
                    self.run_there(lambda: self.hub.start_over.add([SOUTH]))
                    page.reload()
                    expect(says).to_have_count(0)
                    self.button(page, "Give it the key").click()
                    self.give(page)
                    expect(page.get_by_text("Up to date", exact=True)).to_have_count(2)
                    page.context.close()
                    self.doCleanups()
                    self.setUp()

    def test_a_bridge_that_nobody_expected(self):
        """It is not known to reach a lamp of the network, and can get the key all the same."""
        raw = test_rekey.fixture()
        raw["entities"] = [e for e in raw["entities"] if e["original_name"] != "Bridge link"]
        self.home([OAK], raw)

        async def begin():
            self.hub.networks.new_key(self.id)
            self.copy()
            await self.hub.rekey.give(self.id, [NORTH])
        self.run_there(begin)
        page = self.open(f"#/rekey/{self.id}")
        self.button(page, "Add another bridge").click()
        self.give(page)
        expect(page.get_by_text("Up to date", exact=True)).to_have_count(2)
        expect(self.button(page, "Add another bridge")).to_have_count(0)

    def test_no_bridge_can(self):
        for change, text in ((lambda raw: raw["esphome_services"].pop("ble_bridge_north_fastcon_set_light_kvno"), "Update its firmware"), (None, "Has four keys already")):
            raw = test_rekey.fixture(south=False)
            if change:
                change(raw)
            self.home(raw=raw)
            if not change:
                self.run_there(lambda: (self.hub.rings[NORTH].keys.update({2: OTHER, 3: "11111111", 4: "22222222"}), self.hub.tell_ring(NORTH)))
            page = self.open(f"#/rekey/{self.id}", width=320)
            expect(page.get_by_text(f"North bridge: {text}")).to_be_visible()
            expect(page.get_by_text("BLE Bridge South: Update its firmware")).to_be_visible()
            expect(self.button(page, "Make a new key")).to_be_disabled()
            self.look(page)
            page.context.close()
            self.doCleanups()
            self.setUp()

    def test_which_key_it_is(self):
        """The add-on finds that out. At the end the file says what to do with the lines of other networks."""
        self.home(raw=test_rekey.fixture(south=False), lamps=[OAK])

        def two():
            self.hub.rings[NORTH].keys = {1: OTHER, 2: KEY}
            self.hub.tell_ring(NORTH)
            self.hub.networks.new_key(self.id)
            self.copy()
        self.run_there(two)
        page = self.open(f"#/rekey/{self.id}", width=320)
        self.give(page)
        expect(page.get_by_role("heading", name="0 of 1 lamp on the new key")).to_be_visible()
        self.move(page, "Oak", 1)
        self.button(page, "Forget the old key").click()
        self.confirm(page, "Forget it")
        expect(page.get_by_text("In ESPHome, under Secrets, replace only this network's old key. The file says how to find it.")).to_be_visible()
        expect(page.get_by_text("replace the old key")).to_have_count(0)
        self.look(page, "several")
        with page.expect_download() as file:
            self.button(page, "Save the file").click()
        self.assertIn("fastcon_mesh_key_new: ", pathlib.Path(file.value.path()).read_text())
        self.assertEqual(set(self.hub.rings[NORTH].keys.values()), {OTHER, self.hub.lamps[1]})

    def test_a_key_that_belongs_to_no_saved_network(self):
        for width, scheme in ((412, "dark"), (412, "light"), (1400, "dark"), (1400, "light"), (320, "light")):
            with self.subTest(width=width, scheme=scheme):
                self.home(raw=test_rekey.fixture(south=False), lamps=[OAK])

                def two():
                    self.hub.rings[NORTH].keys = {1: OTHER, 2: KEY}
                    self.hub.tell_ring(NORTH)
                    self.hub.networks.new_key(self.id)
                    self.copy()
                self.run_there(two)
                page = self.open(f"#/rekey/{self.id}", width=width, scheme=scheme)
                warning = page.get_by_text("North bridge: unknown key. From another network? Import that first, or this bridge may lose its lamps.")
                expect(warning).to_be_visible()
                self.look(page, "strange-1")
                self.give(page)
                expect(page.get_by_text("Up to date", exact=True)).to_be_visible()
                expect(warning).to_be_visible()
                self.look(page, "strange-2")
                self.run_there(lambda: self.hub.networks.add("Shed", bytes.fromhex(OTHER), [test_rekey.Lamp(8, "Tool shed", bridge=NORTH)]))
                page.reload()
                expect(page.get_by_text("Up to date", exact=True)).to_be_visible()
                expect(warning).to_have_count(0)
                page.context.close()
                self.doCleanups()
                self.setUp()

    def test_a_step_that_takes_minutes(self):
        """The page waits as long as the add-on works, and says so."""
        self.home(raw=test_rekey.fixture(south=False), lamps=[OAK])

        def begin():
            self.hub.networks.new_key(self.id)
            self.copy()
            self.hub.rekey.doubt[NORTH] = time.monotonic() + 1000
        self.run_there(begin)
        for width, scheme in ((412, "dark"), (412, "light"), (1400, "dark"), (1400, "light"), (320, "light")):
            page = self.open(f"#/rekey/{self.id}", width=width, scheme=scheme)
            if width == 412 and scheme == "dark":
                first = page
                page.clock.install()
                self.give(page)
            expect(page.get_by_role("status").filter(has_text="Up to 3 minutes. You can close this page.")).to_be_visible(timeout=15000)
            self.look(page, "waits")
        first.clock.run_for(70000)
        first.wait_for_timeout(300)
        expect(first.get_by_text("The app did not answer.")).to_have_count(0)
        self.run_there(lambda: self.hub.rekey.doubt.update({NORTH: float("-inf")}))
        for page in (first, page):
            for _ in range(10):
                first.clock.run_for(2500)
                first.wait_for_timeout(200)
            expect(page.get_by_text("Up to date", exact=True)).to_be_visible(timeout=15000)
            expect(page.get_by_role("heading", name="Still working")).to_have_count(0)
        expect(self.button(first, "Move Oak")).to_be_enabled()

    def test_an_answer_that_is_lost(self):
        """A proxy gives up, or the add-on forgets the step. The buttons come back once nothing is working, and the page never says that it failed."""
        self.home(raw=test_rekey.fixture(south=False), lamps=[OAK])
        self.run_there(lambda: (self.hub.networks.new_key(self.id), self.copy()))
        page = self.open(f"#/rekey/{self.id}")
        self.run_there(lambda: self.hub.rekey.doubt.update({NORTH: time.monotonic() + 1000}))
        self.give(page)
        expect(page.get_by_role("heading", name="Still working")).to_be_visible(timeout=15000)
        self.run_there(lambda: self.hub.steps.clear())                       # as after a restart
        expect(page.get_by_text("Check on the page how far it got.")).to_be_visible()
        expect(self.button(page, "Update it: North bridge")).to_be_disabled()      # the add-on still works
        self.run_there(lambda: self.hub.rekey.doubt.update({NORTH: float("-inf")}))
        expect(page.get_by_text("Up to date", exact=True)).to_be_visible(timeout=15000)
        page.route("**/api/rekey/turn", lambda route: route.abort("connectionreset"), times=1)
        for _ in range(2):                                                   # the first one never arrives
            self.button(page, "Go back").click()
            self.confirm(page, "Go back")
            expect(page.get_by_text("The app did not answer.")).to_be_visible()
        expect(self.button(page, "Make a new key")).to_be_enabled(timeout=15000)
        self.problems = []

    def test_a_bridge_in_doubt_that_is_left_out(self):
        for width, scheme in ((412, "dark"), (412, "light"), (1400, "dark"), (1400, "light"), (320, "light")):
            with self.subTest(width=width, scheme=scheme):
                self.ready(lamps=[OAK])

                def doubt():
                    x = test_rekey.dataclass_replace(self.hub.networks.get(self.id).change.bridges[SOUTH], old=None, new=None, trial=(2,), was=1)
                    self.hub.networks.set_change(self.id, bridges={NORTH: self.hub.networks.get(self.id).change.bridges[NORTH], SOUTH: x})
                    self.hub.rekey.doubt[SOUTH] = time.monotonic() + 1000
                self.run_there(doubt)
                page = self.open(f"#/rekey/{self.id}", width=width, scheme=scheme)
                self.button(page, "Update it: BLE Bridge South").click()
                expect(page.get_by_role("heading", name="Still working")).to_be_visible(timeout=15000)
                expect(self.button(page, "Move Oak")).to_be_disabled()
                self.button(page, "Leave out BLE Bridge South").click()      # while it waits
                expect(page.get_by_text("It may keep the new key. Flash it before you use it again.")).to_be_visible()
                self.look(page, "doubt-out")
                self.confirm(page, "Leave it out")
                expect(page.get_by_text("Left out", exact=True)).to_be_visible()
                expect(page.get_by_role("heading", name="Still working")).to_have_count(0)
                expect(page.get_by_text("BLE Bridge South may keep the new key. Flash it before you use it again.").first).to_be_visible()
                self.look(page, "doubt-end")
                self.move(page, "Oak", 1)
                self.button(page, "Forget the old key").click()
                expect(page.get_by_role("dialog").get_by_text("BLE Bridge South may keep the new key. Flash it before you use it again.")).to_be_visible()
                self.confirm(page, "Forget it")
                expect(page.get_by_text("BLE Bridge South: works only once flashed.")).to_be_visible()
                self.problems = [p for p in self.problems if "400" not in p]
                page.context.close()
                self.doCleanups()
                self.setUp()

    def test_a_bridge_that_is_full(self):
        """It can be chosen, because it may have the key already. If not, the page says why it does not work."""
        self.home(raw=test_rekey.fixture(south=False))

        def full():
            self.hub.rings[NORTH].keys.update({2: OTHER, 3: "11111111", 4: "22222222"})
            self.hub.tell_ring(NORTH)
            self.hub.networks.new_key(self.id)
            self.copy()
        self.run_there(full)
        page = self.open(f"#/rekey/{self.id}", width=320)
        expect(page.get_by_text("maybe this one")).to_be_visible()
        page.get_by_role("radio", name="Keep the keys in the history").check()
        self.button(page, "Give the new key").click()
        expect(page.get_by_text("Has four keys already").last).to_be_visible(timeout=15000)
        self.assertEqual(self.hub.rings[NORTH].active, 1)
        self.problems = [p for p in self.problems if "400" not in p]

    def test_a_bridge_that_was_not_chosen(self):
        self.ready(bridges=[NORTH])
        page = self.open(f"#/rekey/{self.id}", width=320)
        self.button(page, "Give it the key").click()
        page.get_by_role("checkbox", name=re.compile("^BLE Bridge South")).uncheck()
        expect(page.get_by_text("BLE Bridge South can't control moved lamps.").last).to_be_visible()
        page.get_by_role("radio", name="I excluded them and restarted").check()
        expect(self.button(page, "Give the new key")).to_be_disabled()

    def test_a_lamp_answers_with_the_old_key(self):
        self.ready()
        self.run_there(lambda: self.hub.networks.set_change(self.id, lamps={1: "unclear"}))
        page = self.open(f"#/rekey/{self.id}")
        expect(page.get_by_text("Check each lamp first.")).to_be_visible()
        self.button(page, "Check Oak").click()
        expect(page.get_by_text("Oak answered with the old key: not moved.")).to_be_visible(timeout=15000)
        expect(self.lamp(page, "Oak")).to_contain_text("Still on the old key")
        expect(page.get_by_text("No lamp moved yet")).to_be_visible()

    def test_a_lamp_that_was_left_behind(self):
        self.ready(lamps=[OAK, PORCH])
        page = self.open(f"#/rekey/{self.id}", width=320)
        self.move(page, "Oak", 1)
        self.run_there(lambda: self.hub.rekey.finish(self.id, [3]))
        page.goto(self.url + f"#/network/{self.id}")
        expect(page.get_by_text("Has the old key. Reset and pair it again.")).to_be_visible()
        self.look(page)
        self.button(page, "Put back: Porch").click()
        expect(page.get_by_text("Porch is back, but still has the old key.")).to_be_visible()

    def test_give_up_by_name_with_the_keyboard(self):
        self.ready()
        page = self.open(f"#/rekey/{self.id}")
        self.move(page, "Oak", 1)
        button = self.button(page, "Give up 2 lamps")
        button.focus()
        page.keyboard.press("Enter")
        dialog = page.get_by_role("dialog")
        expect(dialog).to_contain_text("Porch, Gate: no control until reset and paired.")
        self.look(page, "give-up")
        expect(self.button(page, "Give up")).to_be_enabled()
        page.keyboard.press("Enter")                                         # Cancel has the focus
        expect(dialog).to_have_count(0)
        self.assertEqual(self.sent("rekey/finish"), [])
        button.click()
        self.confirm(page, "Give up")
        expect(dialog).to_contain_text("Can't be undone.")
        self.assertEqual(self.sent("rekey/finish"), [])
        self.confirm(page, "Forget it")
        expect(page.get_by_role("heading", name="Lamps have the key")).to_be_visible()
        self.assertEqual([s["give_up"] for s in self.sent("rekey/finish")], [[3, 4]])

    def test_go_back(self):
        self.ready(lamps=[OAK, PORCH])
        page = self.open(f"#/rekey/{self.id}")
        self.move(page, "Oak", 1)
        expect(page.get_by_text("Reset and pair 1 lamp again, without the BRMesh app.")).to_be_visible()
        self.button(page, "Go back").click()
        self.confirm(page, "Go back")
        expect(page.get_by_role("heading", name="1 of 2 lamps on the old key")).to_be_visible()
        expect(self.lamp(page, "Oak")).to_contain_text("Still on the new key")
        self.look(page, "back")
        self.move(page, "Oak", 1)
        self.button(page, "Forget the new key").click()
        self.confirm(page, "Forget it")
        expect(self.button(page, "Make a new key")).to_be_visible()
        self.assertEqual([r.keys for r in self.hub.rings.values()], [{1: KEY}, {1: KEY}])
        self.button(page, "Make a new key").click()
        self.button(page, "Throw away the new key").click()
        expect(self.button(page, "Make a new key")).to_be_visible()

    def test_a_file_from_the_middle(self):
        self.ready(lamps=[OAK, PORCH])
        page = self.open(f"#/rekey/{self.id}")
        self.move(page, "Oak", 1)
        text = self.run_there(lambda: exporting.write([self.hub.networks.get(self.id)], {}.get, True, None))
        page.context.close()
        self.stop()
        self.path.unlink()
        self.start(Networks(self.path), test_rekey.fixture())
        page = self.open("#/import", width=320)
        page.get_by_label("Choose file").set_input_files({"name": "x.json", "mimeType": "application/json", "buffer": text.encode()})
        expect(page.get_by_text("Key change not finished. Continue it after saving.")).to_be_visible()
        self.look(page)
        self.button(page, "Save").click()
        page.get_by_role("link", name="Show networks").click()
        page.get_by_role("link", name="Garden").click()
        page.get_by_role("link", name="Key change not finished").click()
        expect(page.get_by_role("heading", name="From a file")).to_be_visible()
        expect(self.button(page, "Throw away the new key")).to_have_count(0)
        self.look(page, "imported")
        self.give(page)
        expect(self.lamp(page, "Oak")).to_contain_text("New key, says the file")
        expect(self.lamp(page, "Porch")).to_contain_text("Key not sure")
        self.look(page, "imported-list")

    def test_asked_and_not_known(self):
        """Not about keys, but only here a test can reach the add-on: nobody says that a bridge listened, so there is no "No answer"."""
        self.home()
        self.run_there(lambda: self.hub.asking.update(dict.fromkeys(("light.l1_north", "light.l3_north"), hubs.now_ms() - 60_000)))
        for width, scheme in ((320, "dark"), (1400, "light")):
            page = self.open(width=width, scheme=scheme)
            expect(page.get_by_text("2 lamps asked, but maybe no bridge listens")).to_be_visible()
            expect(page.get_by_text("No answer")).to_have_count(0)
            self.look(page)
            page.goto(self.url + "#/lamp/light.l1_north")
            expect(page.get_by_text("Maybe no bridge listened.")).to_be_visible()
            page.context.close()

    def test_without_the_key(self):
        networks = Networks(self.path)
        self.id = networks.add("Shed", None, [OAK])
        self.start(networks, test_rekey.fixture())
        page = self.open(f"#/network/{self.id}")
        expect(page.get_by_role("link", name="Change the key")).to_have_count(0)
        page.goto(self.url + f"#/rekey/{self.id}")
        expect(page.get_by_text("No key saved yet")).to_be_visible()
        page.goto(self.url + "#/rekey/nobody")
        expect(page.get_by_text("This network is gone")).to_be_visible()


for name in dir(test_browser.Browser):       # what the parent tests is tested there
    if name.startswith("test_") and name not in vars(Rekey):
        setattr(Rekey, name, None)

if __name__ == "__main__":
    unittest.main()
