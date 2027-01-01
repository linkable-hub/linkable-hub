#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Installing firmware on a bridge, against a made-up bridge on this computer. All firmware, names and keys here are made up."""
import asyncio
import base64
import gc
import ipaddress
import json
import logging
import unittest
from dataclasses import replace
from unittest import mock

import test_addon as base
from fake_bridge import BUILT, SECRET_INSIDE, FakeBridge, factory, firmware
from newer import newer
from test_addon import FIXTURE, NORTH, SOUTH, hubs, until

from lampui import history, image, install, ota, server, support
from lampui.install import Install, may_contact, split
from lampui.networks import Change, Lamp, Networks, NotSaved
from lampui.pairing import Problem, Session
from lampui.store import Store

KEY = bytes(range(32))
TEXT_KEY = base64.b64encode(KEY).decode()
WORD = "made-up-ota-password"
BY_NAME = "ble-bridge-south" + ".local"
NEW = firmware()
OLD_BUILT = "2026-12-01 10:05:00 +0000"        # what fixture.json has


class Quick(Install):
    """The real one, but it may talk to this computer, and does not wait long."""
    POLL_S, GRACE_S, AWAY_S, WATCH_S = 0.01, 0.15, 0.4, 3
    _may_contact = staticmethod(lambda address: address.is_loopback)
    api_port = 1

    def who(self, address):
        return ota.who(address, self.api_port)


def home(change=None):
    raw = newer(FIXTURE)
    if change:
        change(raw)
    networks = Networks()
    networks.add("Garden", bytes.fromhex("a1b2c3d4"), [Lamp(1, "Oak 1", "rgbw", 43169, "be284a000001", (), NORTH)])
    hub = hubs.FixtureHub(Store(), raw, "garden", networks)
    hub.install = Quick(hub)
    return hub


def restart(hub, version="0.2.0-beta.4", built=BUILT, back=True, bridge=SOUTH, away_s=0.05):
    """What Home Assistant shows when the bridge starts again."""
    async def run():
        mine = [i for i in hub.world._own_entities(bridge) if i in hub.world.states]
        before = {i: hub.world.states[i]["state"] for i in mine}
        for i in mine:
            hub._set(i, "unavailable")
        if not back:
            return
        await asyncio.sleep(away_s)
        for i in mine:
            hub._set(i, version if i == "sensor.south_firmware" else before[i])
        await asyncio.sleep(0.05)                                                  # the registry comes later than the states
        hub.world.bridges[bridge]["sw_version"] = f"2026.12.3 ({built})"
    hub._later(run())


class Image(unittest.TestCase):
    def bad(self, data, text):
        with self.assertRaises(image.BadImage) as caught:
            image.read(data)
        self.assertIn(text, str(caught.exception))

    def test_what_it_says(self):
        about = image.read(NEW)
        self.assertEqual((about.node, about.chip, about.version, about.esphome, about.size), ("ble-bridge-south", "ESP32-C6", "0.2.0-beta.4", "2026.12.3", len(NEW)))
        self.assertEqual(hubs.world.World._built(BUILT), about.built)
        self.assertEqual(image.read(firmware(hashed=False)).node, "ble-bridge-south")
        self.assertEqual(image.read(NEW + b"signature" * 100).node, "ble-bridge-south")
        for number, name in image.CHIPS.items():
            self.assertEqual(image.read(firmware(chip=number)).chip, name)

    def test_a_version_only_when_there_is_no_doubt(self):
        for found, texts in (("0.1.0", {"version": "0.1.0"}), (None, {"version": None}), (None, {"version": "1.2.3", "extra": ("4.5.6",)}),
                             ("0.2.0-beta.4", {"version": "0.2.0-beta.4", "extra": ("4.5.6",)}), (None, {"version": "0.2.0-beta.4", "extra": ("0.2.0-beta.5",)}),
                             (None, {"version": None, "extra": ("5.5.6", "2026.12.3")})):            # ESP-IDF's and ESPHome's own
            self.assertEqual(image.read(firmware(**texts)).version, found, texts)
        self.assertIsNone(image.read(firmware(built=None)).built)
        self.assertIsNone(image.read(firmware(extra=("2026-12-21 08:00:00 +0000",))).built)      # two: the wrong one would do harm
        for before in (b"", b"\0", b"1325678", b"2026", b"\xff\x80", b"-"):
            self.assertEqual(image.read(firmware(before=before)).built, hubs.world.World._built(BUILT), before)
            self.assertEqual(image.read(firmware(before=before, extra=(BUILT,))).built, hubs.world.World._built(BUILT), before)
        self.assertIsNone(image.read(firmware(built="2026-99-99 08:00:00 +0000")).built)

    def test_what_is_no_firmware_for_a_bridge(self):
        self.bad(b"", "empty")
        self.bad(b"hello" * 1000, "not firmware")
        self.bad(factory(NEW), "factory file")
        self.bad(b"\xe9" + factory(NEW)[1:], "factory file")                       # chips whose boot loader is at the start
        self.bad(NEW[:32] + b"\0" + NEW[33:], "not firmware")
        self.bad(b"\xe8" + NEW[1:], "not firmware")
        self.bad(NEW[:12] + b"\x63\0" + NEW[14:], "does not know the chip")
        self.bad(bytes(image.MAX_BYTES + 1), "too large")
        self.bad(firmware(node=""), "does not say which bridge")
        self.bad(firmware(node="a b<script>"), "does not say which bridge")

    def test_cut_or_damaged(self):
        for length in (1, 23, 100, 287, 300, 5000, len(NEW) - 33, len(NEW) - 1):
            self.bad(NEW[:length], "not complete")
        self.bad(NEW[:20_000] + bytes([NEW[20_000] ^ 1]) + NEW[20_001:], "damaged")
        huge = bytearray(NEW)
        huge[28:32] = b"\xff\xff\xff\xff"                                          # a segment of 4 GB
        self.bad(bytes(huge), "not complete")


class Crypto(unittest.TestCase):
    def test_noise_as_others_do_it(self):
        """The same as the package noiseprotocol with these keys."""
        fixed = lambda start: ota.X25519PrivateKey.from_private_bytes(bytes(range(start, start + 32)))
        noise = ota.Noise(KEY, b"NoiseOTAInit-test")
        noise.own = fixed(32)
        self.assertEqual(noise.hello().hex(), "358072d6365880d1aeea329adf9121383851ed21a28e3b75e965d0d2cd1662542a7238e189f00ecc1640d3d8c5c82c56")
        out, into = noise.answer(bytes.fromhex("79a631eede1bf9c98f12032cdeadd0e7a079398fc786b88cc846ec89af85a51a391281c2d591bb17b9e5276ac1fedcad"))
        self.assertEqual([out.encrypt(b"one").hex(), out.encrypt(b"two").hex()], ["c0d385592f48c4319d82dd57125feb30dce062", "f14b15487d855a45cbacf69534a9d37ae2c941"])
        self.assertEqual(into.decrypt(bytes.fromhex("e763e667681f9c595e82cd164a24ebd84557aed8")), b"back")

    def test_a_key_or_a_password(self):
        self.assertEqual(ota.key_of(TEXT_KEY), KEY)
        for other in (None, "", WORD, "0" * 32, TEXT_KEY[:-4], "pässword"):
            self.assertIsNone(ota.key_of(other))


class Upload(unittest.IsolatedAsyncioTestCase):
    async def send(self, bridge, secret=None, data=NEW):
        seen = []
        await asyncio.wait_for(ota.upload("127.0.0.1", bridge.port, data, secret, seen.append), 20)
        return seen

    async def fails(self, text, bridge, secret=None, sent=False):
        async with bridge:
            with self.assertRaises(ota.OtaError) as caught:
                await self.send(bridge, secret)
        self.assertIn(text, str(caught.exception))
        self.assertEqual(caught.exception.sent, sent)

    async def test_every_way_in(self):
        for name, secret, kind in (("open", None, {}), ("open, and the user typed one", WORD, {}), ("password", WORD, {"password": WORD}), ("older password", WORD, {"password": WORD, "md5": True}),
                                   ("key", TEXT_KEY, {"key": KEY, "required": True}), ("key offered", TEXT_KEY, {"key": KEY}), ("offered, not used", None, {"key": KEY}),
                                   ("old", None, {"old": True}), ("old, password", WORD, {"old": True, "password": WORD}), ("not packed", None, {"deflate": False}),
                                   ("key, not packed", TEXT_KEY, {"key": KEY, "deflate": False})):
            with self.subTest(name):
                async with FakeBridge(**kind) as bridge:
                    seen = await self.send(bridge, secret)
                    self.assertEqual(bridge.installed, NEW)
                    self.assertEqual(bridge.encrypted, secret == TEXT_KEY)
                    self.assertEqual(seen, sorted(seen))
                    self.assertEqual(seen[-1], 1)
                    for secret_text in (WORD.encode(), TEXT_KEY.encode(), KEY):
                        self.assertNotIn(secret_text, bridge.seen)
                    if bridge.encrypted:
                        self.assertNotIn(SECRET_INSIDE, bridge.seen)

    async def test_keys_and_passwords(self):
        await self.fails("did not take the key or password", FakeBridge(password=WORD), "wrong")
        await self.fails("did not take the key or password", FakeBridge(password=WORD, md5=True), "wrong")
        await self.fails("wants its OTA password", FakeBridge(password=WORD))
        await self.fails("only takes encrypted updates", FakeBridge(key=KEY, required=True))
        await self.fails("only takes encrypted updates", FakeBridge(key=KEY, required=True), WORD)
        await self.fails("did not take the key or password", FakeBridge(key=KEY), base64.b64encode(KEY[::-1]).decode())

    async def test_a_key_is_never_dropped(self):
        """Else whoever sits in between could take away the offer, and read the file."""
        bridge = FakeBridge()
        await self.fails("does not offer encrypted", bridge, TEXT_KEY)
        self.assertEqual(len(bridge.seen), 6)                                       # the hello and what this side can do

    async def test_what_the_bridge_says(self):
        for step, code, text in (("features", 0x95, "busy"), ("auth", 0x95, "busy"), ("prepare", 0x89, "not enough space"), ("prepare", 0x8A, "USB cable"), ("write", 0x83, "could not store"),
                                 ("end", 0x84, "refused this firmware"), ("end", 0x8B, "damaged"), ("end", 0x8D, "signed"), ("prepare", 0x77, "does not know"), ("prepare", 0xFF, "something went wrong"), ("write", 0x80, "not valid firmware"),
                                 ("prepare", 0x85, "start once more"), ("prepare", 0x8E, "kind of update"), ("end", 0x8F, "partition table"), ("end", 0x90, "half written"), ("end", 0x91, "boot loader"),
                                 ("end", 0x92, "half written"), ("end", 0x93, "downgrade protection")):
            for key in (None, KEY):
                with self.subTest(step=step, code=code, key=bool(key)):
                    await self.fails(text, FakeBridge(fail={step: code}, key=key), key and TEXT_KEY)

    async def test_a_lost_connection(self):
        for key in (None, KEY):
            await self.fails(ota.LOST, FakeBridge(drop=9000, deflate=False, key=key), key and TEXT_KEY)
            await self.fails(ota.LOST, FakeBridge(drop="end", key=key), key and TEXT_KEY, sent=True)       # it may have it

    async def test_nobody_there(self):
        with self.assertRaisesRegex(ota.OtaError, "takes no update there"):
            await ota.upload("127.0.0.1", base.unused_port(), NEW, None, print)
        for quiet, text in ((mock.AsyncMock(side_effect=OSError), "cannot be reached"), (mock.AsyncMock(side_effect=asyncio.TimeoutError), "cannot be reached")):
            with mock.patch.object(asyncio, "open_connection", quiet), self.assertRaisesRegex(ota.OtaError, text):
                await ota.upload("127.0.0.1", 1, NEW, None, print)
        async def says_nothing(reader, writer):
            await asyncio.sleep(1)
            writer.close()
        mute = await asyncio.start_server(says_nothing, "127.0.0.1", 0)
        with mock.patch.object(ota, "SETUP_S", 0.1), self.assertRaisesRegex(ota.OtaError, "broke"):
            await ota.upload("127.0.0.1", mute.sockets[0].getsockname()[1], NEW, None, print)
        mute.close()

    async def test_who(self):
        for kind in ({}, {"key": KEY}):
            async with FakeBridge(mac="02000000000a", **kind) as bridge:
                self.assertEqual(await ota.who("127.0.0.1", bridge.api_port), ("ble-bridge-south", "02000000000a"))
        async with FakeBridge(api=False) as bridge:
            self.assertIsNone(await ota.who("127.0.0.1", bridge.api_port))
        self.assertIsNone(await ota.who("127.0.0.1", base.unused_port()))


class Address(unittest.IsolatedAsyncioTestCase):
    def test_only_the_home_network(self):
        at = lambda *parts: ipaddress.ip_address(bytes(parts))
        mapped = lambda *parts: ipaddress.ip_address((0xFFFF << 32) + int.from_bytes(bytes(parts), "big"))
        for good in (mapped(10, 1, 2, 3), mapped(192, 168, 1, 2), at(10, 1, 2, 3), at(172, 16, 0, 9), at(172, 31, 255, 9), at(192, 168, 1, 2), ipaddress.ip_address((0xFD << 120) + 5)):
            self.assertTrue(may_contact(good), good)
        for bad in (mapped(8, 8, 8, 8), mapped(169, 254, 169, 254), at(127, 0, 0, 1), at(0, 0, 0, 0), at(169, 254, 169, 254), at(172, 30, 32, 2), at(172, 30, 33, 9), at(172, 30, 232, 1), at(172, 32, 0, 1), at(192, 0, 2, 1), at(8, 8, 8, 8),
                    at(224, 0, 0, 251), at(255, 255, 255, 255), at(100, 64, 0, 1), ipaddress.ip_address(1), ipaddress.ip_address((0xFE80 << 112) + 1), ipaddress.ip_address((0x2001 << 112) + 1),
                    ipaddress.ip_address((0xFFFF << 32) + (127 << 24) + 1), ipaddress.ip_address((0xFFFF << 32) + (172 << 24) + (30 << 16) + (32 << 8) + 2)):
            self.assertFalse(may_contact(bad), bad)

    def test_what_is_typed(self):
        self.assertEqual(split(" my-bridge.local "), ("my-bridge.local", 3232))
        self.assertEqual(split("192.0.2.7:8266"), ("192.0.2.7", 8266))
        self.assertEqual(split(str(ipaddress.ip_address(1))), (str(ipaddress.ip_address(1)), 3232))
        self.assertEqual(split(f"[{ipaddress.ip_address(1)}]:99"), (str(ipaddress.ip_address(1)), 99))
        for bad in ("", "http://my-bridge.local", "my-bridge.local/x", "a b", "my-bridge.local:0", "my-bridge.local:99999", "user@north", "-", "x" * 300, "my-bridge.local:12:13", "a\nb"):
            with self.assertRaises(Problem, msg=bad):
                split(bad)

    async def test_looked_up_once(self):
        """What is checked is what gets the connection: the name may mean something else a moment later."""
        hub = home()
        hub.install._may_contact = may_contact
        answers = iter([[(2, 1, 6, "", ("192.0.2.1", 3232)), (2, 1, 6, "", (str(ipaddress.ip_address((10 << 24) + 7)), 3232))], [(2, 1, 6, "", ("127.0.0.1", 3232))]])
        sent = []
        hub.install.who = mock.AsyncMock(return_value=("ble-bridge-south", None))
        hub.install.upload = lambda address, *more: sent.append(address) or asyncio.sleep(0)
        with mock.patch.object(asyncio.get_running_loop(), "getaddrinfo", mock.AsyncMock(side_effect=lambda *a, **k: next(answers))):
            file = hub.install.read(SOUTH, NEW)
            await hub.install.check(file.ticket, "my-bridge.local")
            hub.install.start(file.ticket, None)
            await until(lambda: sent)
            self.assertEqual(sent, [str(ipaddress.ip_address((10 << 24) + 7))])
            await hub.stop()
            hub = home()
            hub.install._may_contact = may_contact
            file = hub.install.read(SOUTH, NEW)
            with self.assertRaisesRegex(Problem, "not in your home network"):
                await hub.install.check(file.ticket, "my-bridge.local")

    async def test_where_the_page_starts(self):
        for url, address, link in (("http://192.0.2.9:80", "192.0.2.9", None), ("homeassistant://app/5c53de3b_esphome", BY_NAME, "/app/5c53de3b_esphome"),
                                   ("homeassistant://hassio/ingress/5c53de3b_esphome", BY_NAME, "/hassio/ingress/5c53de3b_esphome"),
                                   ("homeassistant://app/../../x", BY_NAME, None), ("javascript:alert(1)", BY_NAME, None), (None, BY_NAME, None)):
            hub = home(lambda raw: raw["devices"][[d["id"] for d in raw["devices"]].index(SOUTH)].update(configuration_url=url))
            at = hub.view()["installs"][SOUTH]
            self.assertEqual((at["address"], at["builder"]), (address, link))


class Installing(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.lines = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = lambda record: self.lines.extend((record.getMessage(), str(history.log_text(record))))
        logging.getLogger("lampui").addHandler(handler)
        self.addCleanup(logging.getLogger("lampui").removeHandler, handler)

    async def begin(self, hub, bridge, secret=None, data=NEW):
        hub.install.api_port = bridge.api_port
        file = hub.install.read(SOUTH, data)
        await hub.install.check(file.ticket, f"127.0.0.1:{bridge.port}")
        hub.install.start(file.ticket, secret)
        return hub.install.job

    async def ends(self, hub, job, state):
        await until(lambda: job.state == state or job.state not in install.ACTIVE_STATES + ("lost",))
        self.assertEqual((job.state, job.text if state != "failed" else None), (state, None))
        self.assertFalse(hub.install.active())

    async def test_installed(self):
        for secret, kind in ((None, {}), (WORD, {"password": WORD}), (TEXT_KEY, {"key": KEY, "required": True})):
            hub = home()
            async with FakeBridge(**kind) as bridge:
                bridge.on_install = lambda _: restart(hub)
                job = await self.begin(hub, bridge, secret)
                self.assertTrue(hub.view()["install"]["active"])
                await self.ends(hub, job, "installed")
                self.assertEqual(bridge.installed, NEW)
                self.assertEqual(hub.view()["install"]["file"]["version"], "0.2.0-beta.4")
                hub.install.done()
                self.assertIsNone(hub.view()["install"])

    async def test_back_with_the_old_one(self):
        hub = home()
        async with FakeBridge() as bridge:
            bridge.on_install = lambda _: restart(hub, "0.1.0", OLD_BUILT)
            await self.ends(hub, await self.begin(hub, bridge), "other")

    async def test_the_same_again(self):
        """Built at the same time: only that it started again tells that it was taken."""
        hub = home()
        same = firmware(built=OLD_BUILT)
        async with FakeBridge() as bridge:
            bridge.on_install = lambda _: restart(hub, built=OLD_BUILT)
            await self.ends(hub, await self.begin(hub, bridge, data=same), "installed")

    async def test_the_same_and_never_seen_to_go(self):
        hub = home()
        async with FakeBridge() as bridge:
            await self.ends(hub, await self.begin(hub, bridge, data=firmware(built=OLD_BUILT)), "unsure")

    async def test_the_file_goes_as_soon_as_it_was_sent(self):
        hub = home()
        async with FakeBridge() as bridge:
            bridge.on_install = lambda _: restart(hub, back=False)
            hub.install.api_port = bridge.api_port
            file = hub.install.read(SOUTH, NEW)
            await hub.install.check(file.ticket, f"127.0.0.1:{bridge.port}")
            hub.install.start(file.ticket, WORD)
            await until(lambda: hub.install.job.state == "restarting")
            self.assertEqual((file.data, hub.install.file, hub.install.hidden()), (b"", None, []))

    async def test_never_seen_to_go_takes_longer(self):
        """Home Assistant may notice late that the bridge has gone. So what it says at first is from before."""
        hub = home()
        async with FakeBridge() as bridge:
            hub.install.GRACE_S = 0.3
            job = await self.begin(hub, bridge)
            await until(lambda: job.state == "restarting")
            start = asyncio.get_running_loop().time()
            await self.ends(hub, job, "other")
            self.assertGreaterEqual(asyncio.get_running_loop().time() - start, 0.55)

    async def test_the_same_version_without_a_build_time(self):
        """It may also have gone back to the one before, which says the same."""
        hub = home()
        hub._set("sensor.south_firmware", "0.2.0-beta.4")
        async with FakeBridge() as bridge:
            bridge.on_install = lambda _: restart(hub)
            job = await self.begin(hub, bridge, data=firmware(built=None))
            await self.ends(hub, job, "unsure")
            self.assertEqual(hub.view()["install"]["before"], "0.2.0-beta.4")

    async def test_it_can_not_tell(self):
        hub = home()
        async with FakeBridge() as bridge:
            bridge.on_install = lambda _: restart(hub, built="?")
            await self.ends(hub, await self.begin(hub, bridge, data=firmware(version=None, built=None)), "unsure")

    async def test_never_back_and_then_it_is(self):
        hub = home()
        async with FakeBridge() as bridge:
            bridge.on_install = lambda _: restart(hub, back=False)
            job = await self.begin(hub, bridge)
            await self.ends(hub, job, "lost")
            hub.world.bridges[SOUTH]["sw_version"] = f"2026.12.3 ({BUILT})"
            hub._set("sensor.south_firmware", "0.2.0-beta.4")
            await until(lambda: job.state == "installed")

    async def test_home_assistant_goes_away_meanwhile(self):
        hub = home()
        async with FakeBridge() as bridge:
            there = hub.world
            def gone(_):
                hub.world = None
            bridge.on_install = gone
            job = await self.begin(hub, bridge)
            await until(lambda: hub.world is None and job.state == "restarting")
            self.assertEqual(hub.view()["install"]["state"], "restarting")
            await asyncio.sleep(0.1)
            there.bridges[SOUTH]["sw_version"] = f"2026.12.3 ({BUILT})"
            hub.world = there
            await self.ends(hub, job, "installed")

    async def test_failed(self):
        for text, secret, kind in (("did not take the key or password", "wrong", {"password": WORD}), ("broke", None, {"drop": 9000, "deflate": False}),
                                   ("not enough space", None, {"fail": {"prepare": 0x89}})):
            hub = home()
            async with FakeBridge(**kind) as bridge:
                job = await self.begin(hub, bridge, secret)
                await self.ends(hub, job, "failed")
                self.assertIn(text, job.text)
                self.assertIn("The bridge keeps the firmware it has.", job.text)
                self.assertIsNone(bridge.installed)

    async def test_lost_at_the_very_end(self):
        """It may have taken the firmware: so look, and do not say that nothing happened."""
        hub = home()
        async with FakeBridge(drop="end") as bridge:
            bridge.on_install = lambda _: restart(hub)
            await self.ends(hub, await self.begin(hub, bridge), "installed")

    async def test_only_for_this_bridge(self):
        hub = home()
        for name in ("ble-bridge-north", "ble-bridge-south2", "ble-bridge"):
            with self.assertRaisesRegex(Problem, "for another bridge"):
                hub.install.read(SOUTH, firmware(node=name))
            self.assertIsNone(hub.install.file)
        with self.assertRaisesRegex(Problem, "for an ESP32-S3, and this bridge is an ESP32-C6"):
            hub.install.read(SOUTH, firmware(chip=9))
        with self.assertRaisesRegex(Problem, "factory"):
            hub.install.read(SOUTH, factory(NEW))

    async def test_another_device_at_the_address(self):
        def change(raw):
            next(d for d in raw["devices"] if d["id"] == SOUTH)["connections"] = [["mac", "02:00:00:00:00:0a"]]
        for who, good in (("ble-bridge-north", False), ("ble-bridge-south", True), ("ble-bridge-south-00000a", True), ("ble-bridge-south-00000b", False)):
            hub = home(change)
            async with FakeBridge(name=who, mac="02000000000a") as bridge:
                if good:
                    await self.begin(hub, bridge)
                    await until(lambda: bridge.installed)
                else:
                    with self.assertRaisesRegex(Problem, "another device"):
                        await self.begin(hub, bridge)
                    self.assertEqual(bridge.connections, 0)
            await hub.stop()
        hub = home(change)
        async with FakeBridge(mac="02000000000b") as bridge:             # the same name, and another board
            with self.assertRaisesRegex(Problem, "another device"):
                await self.begin(hub, bridge)
            with self.assertRaisesRegex(Problem, "Check the address first"):
                hub.install.start(hub.install.file.ticket, None)
            self.assertEqual(bridge.connections, 0)

    async def test_it_changes_after_the_check(self):
        hub = home()
        async with FakeBridge() as bridge:
            hub.install.api_port = bridge.api_port
            file = hub.install.read(SOUTH, NEW)
            self.assertTrue(await hub.install.check(file.ticket, f"127.0.0.1:{bridge.port}"))
            bridge.name = "ble-bridge-north"
            hub.install.start(file.ticket, None)
            job = hub.install.job
            await self.ends(hub, job, "failed")
            self.assertIn("another device", job.text)
            self.assertEqual(bridge.connections, 0)

    async def test_no_answer_who_it_is(self):
        """In safe mode a bridge has no API. Then the user is asked, if Home Assistant knows the name; else there is no way."""
        hub = home()
        async with FakeBridge(api=False) as bridge:
            hub.install.api_port = bridge.api_port
            file = hub.install.read(SOUTH, NEW)
            self.assertFalse(await hub.install.check(file.ticket, f"127.0.0.1:{bridge.port}"))
            hub.world.prefix.pop(SOUTH)
            with self.assertRaisesRegex(Problem, "does not say which bridge"):
                await hub.install.check(file.ticket, f"127.0.0.1:{bridge.port}")

    async def test_not_while_something_else_runs(self):
        def refused(hub, text):
            with self.assertRaisesRegex(Problem, text):
                hub.install.read(SOUTH, NEW)
        hub = home()
        hub.pairing.session = Session(NORTH, None, 9)
        hub.pairing.session.state = "searching"
        refused(hub, "searched or paired")
        hub = home()
        network = hub.networks.all()[0]
        hub.networks._networks[network.id] = replace(network, change=Change(b"\1\2\3\4"))
        refused(hub, "is being changed")
        hub = home()
        hub.shows.runs[SOUTH, "light_show"] = {"show": "chase", "name": "Chase", "startedAt": hubs.now_ms(), "beganAt": hubs.now_ms(), "pausedAt": None, "length": None, "told": True}
        refused(hub, "light show")
        hub.shows.runs[NORTH, "light_show"] = hub.shows.runs.pop((SOUTH, "light_show"))
        if not any(s["script"] and s["playing"] for s in hub.shows.view(hubs.now_ms())):
            hub.install.read(SOUTH, NEW)                                            # at another bridge it does not matter
        with self.assertRaisesRegex(Problem, "light show"):
            hub.install._check(NORTH)
        for where, refuses in ((SOUTH, True), (None, True), (NORTH, False)):         # a show that only the list of shows knows of, such as a script
            hub = home()
            with mock.patch.object(hub.shows, "view", lambda now: [{"playing": True, "bridge": where}, {"playing": False, "bridge": SOUTH}]):
                self.assertEqual(hub.install.problem(SOUTH), "A light show is running. Stop it first." if refuses else None)
        hub = home()
        hub.install.job = install.Job(NORTH, "North", image.read(NEW), (None, None), "sending")
        refused(hub, "being installed on North")

    async def test_the_others_wait(self):
        hub = home()
        hub.install.job = install.Job(NORTH, "North", image.read(NEW), (None, None), "sending")
        for job in (lambda: hub.pairing._check_bridge(NORTH), lambda: hub.rekey._check_bridge(NORTH), lambda: hub.install.check_show({"bridge": NORTH}), lambda: hub.install.check_show({"bridge": None})):
            with self.assertRaisesRegex(Problem, "being installed"):
                job()
        with self.assertRaisesRegex(NotSaved, "being installed"):
            hub.start_over.remove(NORTH)
        with self.assertRaisesRegex(Problem, "being installed"):
            await hub.offers._call(NORTH, "fastcon_pairing_mode")
        show = next(s for s in hub.shows.view(hubs.now_ms()) if s["usable"])
        with self.assertRaisesRegex(Problem, "being installed"):
            await hub.play(show["id"])
        self.assertEqual(hub.sent, [])
        self.assertIn("being installed", hub.start_over.problem())
        self.assertIsNone(hub.install.busy(SOUTH))
        hub.install.check_show({"bridge": SOUTH})

    async def test_a_new_address_has_to_be_checked(self):
        """After one that was wrong, the one before must not be used."""
        hub = home()
        async with FakeBridge() as bridge:
            hub.install.api_port = bridge.api_port
            file = hub.install.read(SOUTH, NEW)
            await hub.install.check(file.ticket, f"127.0.0.1:{bridge.port}")
            with self.assertRaises(Problem):
                await hub.install.check(file.ticket, "192.0.2.1")
            with self.assertRaisesRegex(Problem, "Check the address first"):
                hub.install.start(file.ticket, None)
            self.assertEqual(bridge.connections, 0)

    async def test_what_is_half_written_is_not_called_unchanged(self):
        hub = home()
        async with FakeBridge(fail={"end": 0x90}) as bridge:
            job = await self.begin(hub, bridge)
            await self.ends(hub, job, "failed")
            self.assertNotIn("The bridge keeps", job.text)

    async def test_a_file_does_not_stay(self):
        hub = home()
        with mock.patch.object(asyncio.get_running_loop(), "call_later") as later:
            hub.install.read(SOUTH, NEW)
        self.assertEqual(later.call_args.args[0], 15 * 60)                          # as addon/DOCS.md says
        with mock.patch.object(install, "KEEP_S", 0.02):
            file = hub.install.read(SOUTH, NEW)
            await until(lambda: hub.install.file is None)
        with self.assertRaisesRegex(Problem, "not open any more"):
            await hub.install.check(file.ticket, "x")
        first = hub.install.read(SOUTH, NEW)
        hub.install.read(SOUTH, NEW)
        for ticket in (first.ticket, "", None, 5, "é"):
            with self.assertRaisesRegex(Problem, "not open any more"):
                hub.install.start(ticket, None)

    async def test_the_add_on_ends_in_the_middle(self):
        hub = home()
        async with FakeBridge(deflate=False) as bridge:
            hold = asyncio.Event()
            whole = firmware(size=3_000_000)
            real = ota.Link.send
            async def slow(link, data):
                await real(link, data)
                if len(data) == ota.BLOCK:
                    hold.set()
                    await asyncio.sleep(0.01)
            with mock.patch.object(ota.Link, "send", slow):
                job = await self.begin(hub, bridge, WORD, whole)
                await hold.wait()
                await hub.stop()
            self.assertIsNone(bridge.installed)
            self.assertIsNone(hub.install.job)
            self.assertEqual(job.secret, ())
            self.assertEqual(hub.store.save() and hub.install.hidden(), [])

    async def test_no_secret_gets_out(self):
        """Not into the log, the state, the store, the history, the support bundle or a message, and not kept in memory."""
        for secret, kind in ((WORD, {"password": WORD}), (WORD + "x", {"password": WORD}), (TEXT_KEY, {"key": KEY}), (WORD, {"drop": 9000, "deflate": False})):
            hub = home()
            async with FakeBridge(**kind) as bridge:
                bridge.on_install = lambda _: restart(hub)
                said = []
                job = await self.begin(hub, bridge, secret)
                self.assertEqual(hub.install.hidden(), [secret, "127.0.0.1"])
                self.assertTrue(all(support.known_secrets(hub).inside(f"x {word} y") for word in (secret, "127.0.0.1")))
                while job.state in install.ACTIVE_STATES:
                    said.append(json.dumps(hub.view(), default=str) + repr(job))
                    await asyncio.sleep(0.01)
                report = support.collect(hub, hubs.now_ms() // 1000 - 600, hubs.now_ms() // 1000 + 1, True)()
                everything = "\n".join([*said, *self.lines, repr(report), repr(hub.store.data), repr(vars(hub.history)), str(job.text), repr(job)])
                for word in (WORD, TEXT_KEY, SECRET_INSIDE.decode()):
                    self.assertNotIn(word, everything)
                self.assertNotIn("127.0.0.1", "\n".join([*self.lines, repr(report), str(job.text)]))
                self.assertEqual(hub.install.hidden(), [])
            del said
        gc.collect()
        kept = [o for o in gc.get_objects() if isinstance(o, install.File) and o.data]
        self.assertEqual(kept, [])
        self.assertIn("installing firmware on a bridge", self.lines)
        self.assertTrue({"the install of firmware ended: installed", "the install of firmware ended: failed"} <= set(self.lines), self.lines)

    async def test_the_preview_contacts_nobody(self):
        hub = hubs.FixtureHub(Store(), newer(FIXTURE), "garden")
        hub.install.STEP_S = 0.001
        never = mock.AsyncMock(side_effect=AssertionError)
        with mock.patch.object(asyncio, "open_connection", never), mock.patch.object(asyncio.get_running_loop(), "getaddrinfo", never):
            file = hub.install.read(SOUTH, NEW)
            self.assertTrue(await hub.install.check(file.ticket, "my-bridge.local"))
            hub.install.start(file.ticket, None)
            await until(lambda: not hub.install.active())
        self.assertEqual(hub.install.job.state, "installed")
        self.assertEqual(hub.world.bridge_view(SOUTH)["firmware"]["version"], "0.2.0-beta.4")
        never.assert_not_called()


class Requests(unittest.IsolatedAsyncioTestCase):
    client, post, HEAD = base.Web.client, base.Web.post, base.Web.HEAD

    async def test_the_whole_way(self):
        hub = home()
        client = await self.client(hub)
        async with FakeBridge(password=WORD) as bridge:
            hub.install.api_port = bridge.api_port
            bridge.on_install = lambda _: restart(hub)
            answer = await self.post(client, "update/read", {"bridge": SOUTH, "file": base64.b64encode(NEW).decode()})
            told = await answer.json()
            self.assertEqual((answer.status, answer.headers["Cache-Control"]), (200, "no-store"))
            self.assertEqual({k: v for k, v in told.items() if k != "ticket"}, {"node": "ble-bridge-south", "version": "0.2.0-beta.4", "esphome": "2026.12.3", "chip": "ESP32-C6", "older": False, "same": False})
            answer = await self.post(client, "update/check", {"ticket": told["ticket"], "address": f"127.0.0.1:{bridge.port}"})
            self.assertEqual(await answer.json(), {"sure": True})
            answer = await self.post(client, "update/start", {"ticket": told["ticket"], "secret": WORD})
            self.assertEqual(answer.status, 200)
            await until(lambda: not hub.install.active())
            view = (await (await client.get("/api/state")).json())["view"]
            self.assertEqual((view["install"]["state"], view["install"]["bridge"]), ("installed", SOUTH))
            self.assertEqual((await self.post(client, "update/done", {})).status, 200)
            self.assertIsNone(hub.install.job)

    async def test_an_older_one_is_marked(self):
        hub = home()
        for version, older, same in (("0.1.0", True, False), (base.version(), False, True), (None, False, False)):
            about = image.read(firmware(version=version))
            told = hub.install.told(NORTH, about, hub.install.says(NORTH)[0])
            self.assertEqual((told["older"], told["same"]), (older, same), version)

    async def test_what_is_refused(self):
        hub = home()
        client = await self.client(hub)
        good = base64.b64encode(NEW).decode()
        for path, data in (("update/read", {"bridge": SOUTH}), ("update/read", {"bridge": SOUTH, "file": "?"}), ("update/read", {"bridge": SOUTH, "file": "é"}), ("update/read", {"bridge": 5, "file": good}),
                           ("update/read", {"bridge": "nobody", "file": good}), ("update/read", {"bridge": SOUTH, "file": good, "force": True}), ("update/check", {"ticket": "x", "address": "a"}),
                           ("update/check", {"ticket": "x", "address": ""}), ("update/check", {"ticket": "x", "address": ["a"]}), ("update/start", {"ticket": "x", "secret": None}),
                           ("update/start", {"ticket": "x", "secret": 5}), ("update/start", {"ticket": "x", "secret": "x" * 129}), ("update/forget", {"x": 1}), ("update/done", {"x": 1})):
            self.assertEqual((await self.post(client, path, data)).status, 400, (path, data if len(str(data)) < 99 else ""))
        answer = await self.post(client, "update/read", {"bridge": SOUTH, "file": "A" * (image.MAX_BYTES * 4 // 3 + 9000)})
        self.assertEqual((answer.status, "too large" in (await answer.json())["error"]), (400, True))
        self.assertIsNone(hub.install.file)

    async def test_only_from_the_page_itself(self):
        hub = home()
        client = await self.client(hub)
        data = json.dumps({"bridge": SOUTH, "file": base64.b64encode(NEW).decode()})
        for path in ("read", "check", "start", "forget", "done"):
            for headers in ({"Content-Type": "application/json"}, {"Content-Type": "text/plain", **self.HEAD}, {"Content-Type": "application/json", **self.HEAD, "Sec-Fetch-Site": "cross-site"},
                            {"Content-Type": "application/json", **self.HEAD, "Origin": "null"}):
                self.assertEqual((await client.post(f"/api/update/{path}", data=data, headers=headers)).status, 403, (path, headers))
            self.assertEqual((await client.get(f"/api/update/{path}")).status, 405)
        self.assertIsNone(hub.install.file)
        client = await self.client(hub, preview_mode=False)
        self.assertEqual((await self.post(client, "update/read", {"bridge": SOUTH, "file": ""})).status, 403)


if __name__ == "__main__":
    unittest.main()
