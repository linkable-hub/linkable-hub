# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests of the add-on's own Bluetooth: the bytes, the queue, BlueZ (a stand-in on a private D-Bus) and the lights in MQTT. No radio."""
import asyncio
import contextlib
import io
import json
import logging
import os
import pathlib
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "addon"))

import aiomqtt                                                             # noqa: E402
from aiohttp import web                                                    # noqa: E402
from aiohttp.test_utils import TestClient, TestServer, unused_port             # noqa: E402

from lampui import __main__ as start, bluetooth_lamps as lamps, hub as hubs, importers, server, world     # noqa: E402
from lampui.bluetooth import __main__ as tester, frames, radio as radios   # noqa: E402
from lampui.bluetooth.frames import Placement, State                       # noqa: E402
from lampui.bluetooth.radio import LinkError, Radio                        # noqa: E402
from lampui.networks import Lamp as SavedLamp, Networks                   # noqa: E402
from lampui.server import HUB                                              # noqa: E402
from lampui.store import Store                                             # noqa: E402

VECTORS = [line.split(" ") for line in (HERE / "fastcon_vectors.txt").read_text(encoding="utf-8").splitlines()]
KEY, OTHER_KEY = bytes.fromhex("11223344"), bytes.fromhex("a700ff5c")      # made up
RED = State(True, 255, (255, 0, 0))
logging.getLogger("lampui").setLevel(logging.DEBUG)
logging.getLogger("lampui").propagate = False
logging.getLogger("lampui").addHandler(logging.NullHandler())


def vectors(kind):
    found = [v[1:] for v in VECTORS if v[0] == kind]
    assert found
    return found


def reply_data(key, number, data, sequence=9, group=0, kind=0x60, first=0x40):
    payload = (bytes((number, group, kind)) + data).ljust(18, b"\0")
    head = bytes((first, sequence, key[3]))
    return b"\xa5\x5a" + frames._xor(head + bytes((sum(head + payload) & 0xFF,)), frames._HEADER_KEY) + frames._xor(payload, key)


def plain(data, placement):
    """What lamps see: the packet as it leaves the antenna on channel 37, read from where the frame starts."""
    zeros, start = placement.value
    return frames._xor(data[zeros:], frames._whitening(start + 24)[start:])


def steps_of(sent, key=KEY):
    """[(lamp or lamps, light data or "?")] of adverts."""
    found = []
    for data in sent:
        frame = plain(data, Placement.PADDED)
        if frame[:2] == b"\xa5\x5a":
            body = frames._xor(frame[6:], key)
            bits = int.from_bytes(body[5:], "little")
            found.append(([body[4] + i for i in range(104) if bits >> i & 1], "?"))
        else:
            body = frames._xor(frame[10:22], key)
            found.append((body[1], body[2:1 + (body[0] >> 4)].hex()))
    return found


class Frames(unittest.TestCase):
    def test_same_bytes_as_the_bridges(self):
        for key, lamp, sequence, data, frame in vectors("light"):
            made = frames.light_frame(bytes.fromhex(key), int(lamp), int(sequence), bytes.fromhex(data))
            self.assertEqual(frames.place(made, Placement.FLAGS).hex(), frame)

    def test_same_questions_as_the_bridges(self):
        for key, lamps, sequence, advert in vectors("question"):
            made = frames.question_frame(bytes.fromhex(key), [int(i) for i in lamps.split(",")], int(sequence))
            self.assertEqual("0201061bfff0ff" + frames.place(made, Placement.FLAGS).hex(), advert)

    def test_same_states_as_the_bridges(self):
        for what, brightness, red, green, blue, warm, data in vectors("state"):
            look = {"rgb": {"rgb": (int(red), int(green), int(blue))}, "white": {"white": True}, "warm": {"warm": int(warm) / 255}}[what]
            self.assertEqual(frames.light_steps(State(True, int(brightness), **look)), [b"\x80", bytes.fromhex(data)])

    def test_same_replies_as_the_bridges(self):
        for key, _, sequence, advert, lamp, data in vectors("reply"):
            reply = frames.read_reply(bytes.fromhex(advert), [OTHER_KEY, KEY])
            self.assertEqual((reply.key.hex(), reply.sequence, reply.number, reply.data.hex()), (key, int(sequence), int(lamp), data))

    def test_every_placement_gives_lamps_the_same_frame(self):
        """Worked out the long way: the advert as it stands in the packet, whitened by the adapter from the packet's first byte."""
        frame = frames.light_frame(KEY, 5, 1, b"\x80")
        for placement, front in ((Placement.PADDED, b""), (Placement.FLAGS, b"\x02\x01\x04"), (Placement.BARE, b"")):
            data = frames.place(frame, placement)
            advert = front + bytes((len(data) + 3, 0xFF, 0xF0, 0xFF)) + data
            self.assertLessEqual(len(advert), 31)
            packet = bytes(2 + 6) + advert
            self.assertTrue(frames._xor(packet, frames._whitening(len(packet))).endswith(frame), placement)
        # What Zoft123 found on a Windows PC: three zero bytes, then the frame every other sender uses.
        self.assertEqual(frames.place(frame, Placement.PADDED), bytes(3) + frames.place(frame, Placement.FLAGS))

    def test_steps(self):
        self.assertEqual(frames.light_steps(State(False)), [b"\x00"])
        self.assertEqual(frames.light_steps(State(True)), [b"\x80"])
        self.assertEqual(frames.light_steps(RED, power=False), [bytes.fromhex("ff00ff000000")])
        self.assertEqual(frames.light_steps(State(True, 128, one_tone=True)), [b"\xc0"])
        self.assertEqual(frames.light_steps(State(True, 1, one_tone=True)), [b"\x81"])

    def test_nothing_for_all_lamps(self):
        for number in (0, 255, 256, -1, True, "5", None, 1.0):
            with self.assertRaises(ValueError):
                frames.light_frame(KEY, number, 1, b"\x00")
            with self.assertRaises(ValueError):
                frames.question_frame(KEY, [number], 1)
        for numbers in ([], [1, 105], [5, 255]):
            with self.assertRaises(ValueError):
                frames.question_frame(KEY, numbers, 1)
        for data in (b"", b"\x3a\x00", bytes(5), bytes(7)):
            with self.assertRaises(ValueError):
                frames.light_frame(KEY, 5, 1, data)
        for number in range(1, 255):                                 # every frame is a command for one lamp: low half of the first byte 2
            body = frames._xor(frames.light_frame(KEY, number, 1, b"\x80")[10:22], KEY)
            self.assertEqual((body[0] & 0x0F, body[1]), (2, number))

    def test_wrong_states(self):
        for wrong in ({"brightness": 0}, {"brightness": 256}, {"brightness": 1.5}, {"brightness": True}, {"rgb": (1, 2)}, {"rgb": (1, 2, 256)},
                      {"rgb": (1, 2, "3")}, {"warm": 1.1}, {"warm": float("nan")}, {"white": True, "warm": 0.5}, {"white": True, "rgb": (1, 2, 3)}):
            with self.assertRaises(ValueError, msg=wrong):
                State(True, **wrong)
        with self.assertRaises(ValueError):
            State(1)

    def test_what_is_no_reply(self):
        data = bytes.fromhex("7f00ff000000")
        good = reply_data(KEY, 5, data)
        self.assertEqual(frames.read_reply(good, [KEY]).data, data)
        self.assertIsNone(frames.read_reply(good, []))
        self.assertIsNone(frames.read_reply(good, [OTHER_KEY]))
        self.assertIsNone(frames.read_reply(good[:-1], [KEY]))
        self.assertIsNone(frames.read_reply(good[:-1] + bytes((good[-1] ^ 1,)), [KEY]))
        self.assertIsNone(frames.read_reply(b"\xa5\x5b" + good[2:], [KEY]))
        for wrong in ({"first": 0x50}, {"first": 0x41}, {"kind": 0x61}, {"kind": 0x50}, {"group": 64}):
            self.assertIsNone(frames.read_reply(reply_data(KEY, 5, data, **wrong), [KEY]), wrong)
        self.assertIsNone(frames.read_reply(reply_data(KEY, 255, data), [KEY]))
        self.assertIsNone(frames.read_reply(reply_data(KEY, 5, b"\x80" + data[1:]), [KEY]))


class Clock:
    """Time that goes on only when somebody waits."""

    def __init__(self):
        self.now, self.sleepers = 100.0, []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        future = asyncio.get_running_loop().create_future()
        entry = (self.now + seconds, len(self.sleepers), future)
        self.sleepers.append(entry)
        try:
            await future
        finally:
            if entry in self.sleepers:
                self.sleepers.remove(entry)

    async def run(self, seconds):
        end = self.now + seconds
        while True:
            for _ in range(30):
                await asyncio.sleep(0)
            due = min((s for s in self.sleepers if s[0] <= end), default=None, key=lambda s: s[:2])
            if due is None:
                self.now = end
                return
            self.now = max(self.now, due[0])
            self.sleepers.remove(due)
            if not due[2].done():
                due[2].set_result(None)


class FakeLink:
    adapter, placements, on_data = "hci0", (Placement.PADDED,), None

    def __init__(self, clock):
        self.clock, self.sent, self.times, self.scans, self.trouble, self.closed = clock, [], [], [], None, False
        self.hook, self.cannot_listen, self.breaks = None, None, []

    async def check(self):
        if self.trouble:
            raise LinkError(self.trouble)

    async def send(self, data):
        await self.check()
        if self.breaks:
            raise self.breaks.pop(0)
        self.sent.append(data)
        self.times.append(self.clock())
        if self.hook:
            self.hook(data)
        await self.clock.sleep(0.08)

    async def listen(self, on):
        if on and self.cannot_listen:
            raise LinkError(self.cannot_listen)
        if [on] != self.scans[-1:]:
            self.scans.append(on)

    async def close(self):
        self.closed = True


class Queue(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = Clock()
        self.link = FakeLink(self.clock)
        self.radio = Radio(self.link, self.clock, self.clock.sleep)
        self.addAsyncCleanup(self.radio.stop)

    def commands(self):
        return [s for s in steps_of(self.link.sent) if s[1] != "?"]

    def questions(self):
        return [s[0] for s in steps_of(self.link.sent) if s[1] == "?"]

    async def test_a_command(self):
        self.radio.send_light(KEY, 5, RED)
        self.assertTrue(self.radio.busy(KEY, 5))
        await self.clock.run(10)
        self.assertEqual(self.commands(), [(5, "80"), (5, "ff00ff000000")] * 3)         # power first, and all of it again
        self.assertEqual(len(set(self.link.sent[:6])), 2)                               # the same frames again
        self.assertGreaterEqual(self.link.times[2] - self.link.times[1], radios.SPACING_S)
        self.assertEqual(self.questions(), [[5]] * 3)                                   # then the question, until somebody answers
        self.assertGreaterEqual(self.link.times[6] - self.link.times[5], radios.ASK_AFTER_S)
        self.assertGreaterEqual(self.link.times[7] - self.link.times[6], radios.ANSWER_S)
        self.assertEqual(len(set(self.link.sent[6:])), 3)                               # each with a sequence number of its own
        self.assertEqual(self.link.scans, [True, False])
        self.assertFalse(self.radio.busy(KEY, 5))
        self.radio.send_light(KEY, 5, State(True, 128, (0, 0, 255)))
        await self.clock.run(1)
        self.assertEqual(self.commands()[6:], [(5, "c0ff00000000")] * 3)                # it is on: no power command
        self.radio.send_light(KEY, 5, State(False))
        await self.clock.run(1)
        self.assertEqual(self.commands()[9:], [(5, "00")] * 3)
        self.radio.send_light(KEY, 5, RED)
        await self.clock.run(1)
        self.assertEqual(self.commands()[12:14], [(5, "80"), (5, "ff00ff000000")])

    async def test_the_newest_wins(self):
        for level in range(1, 200):
            self.radio.send_light(KEY, 5, State(True, level, (255, 0, 0)))
        await self.clock.run(0.2)
        self.radio.send_light(KEY, 5, State(False))
        await self.clock.run(1.5)
        sent = self.commands()
        self.assertLess(len(sent), 7)
        self.assertEqual({s[1] for s in sent[:-3]}, {"80", "e300ff000000"})
        self.assertEqual(sent[-3:], [(5, "00")] * 3)

    async def test_power_is_not_lost_when_replaced(self):
        """A newer color must not cut the power command short: a lamp that missed the first would stay off."""
        self.radio.send_light(KEY, 5, RED)
        await self.clock.run(0.1)
        self.radio.send_light(KEY, 5, State(True, 10, (0, 255, 0)))
        await self.clock.run(1.5)
        self.assertEqual([s[1] for s in self.commands()].count("80"), 3)

    async def test_lamps_take_turns(self):
        for lamp in (1, 2, 3):
            self.radio.send_light(KEY, lamp, State(False))
        await self.clock.run(0.75)
        self.assertEqual([s[0] for s in self.commands()][:6], [1, 2, 3, 1, 2, 3])

    async def test_two_places_for_one_frame(self):
        self.link.placements = (Placement.FLAGS, Placement.BARE)
        self.radio.send_light(KEY, 5, State(False))
        await self.clock.run(1)
        self.assertEqual([plain(d, p) for d, p in zip(self.link.sent[:2], self.link.placements)],
                         [plain(self.link.sent[0], Placement.FLAGS)] * 2)
        self.assertEqual({len(d) for d in self.link.sent}, {24})

    async def test_sequence_numbers(self):
        with mock.patch("random.randint", return_value=253) as start:
            self.radio = Radio(self.link, self.clock, self.clock.sleep)
            start.assert_called_once_with(1, 254)
        self.assertEqual([self.radio._next_sequence() for _ in range(4)], [253, 254, 1, 2])

    async def test_an_answer(self):
        heard, data = [], bytes.fromhex("7f00ff000000")
        end = self.radio.listen(heard.append)
        self.link.hook = lambda sent: [self.link.on_data(reply_data(KEY, 5, data)) for _ in range(17)]
        asked = asyncio.ensure_future(self.radio.ask(KEY, [5, 6]))
        await self.clock.run(10)
        answers = await asked
        self.assertEqual((answers[5].data, answers[6]), (data, None))
        self.assertEqual(self.questions(), [[5, 6], [6], [6]])
        self.assertEqual(len(heard), 1)
        end()
        self.link.hook = None
        self.radio.send_light(KEY, 5, State(True, 9, (255, 0, 0)))
        await self.clock.run(1)
        self.assertNotIn((5, "80"), self.commands())                 # the lamp said it is on
        self.link.on_data(reply_data(KEY, 5, bytes(6), sequence=11))
        self.assertEqual(len(heard), 1)
        self.radio.send_light(KEY, 5, RED)
        await self.clock.run(1)
        self.assertIn((5, "80"), self.commands())                    # and now that it is off

    async def test_an_answer_from_before_the_command(self):
        heard = []
        self.radio.listen(heard.append)
        self.radio.send_light(KEY, 5, State(False))
        await self.clock.run(0.1)
        old = reply_data(KEY, 5, bytes.fromhex("7f00ff000000"))
        self.link.on_data(old)
        await self.clock.run(1.5)
        self.link.on_data(old)                                       # its later copies, after the command
        self.assertEqual(heard, [])

    async def test_a_question_waits_for_the_command(self):
        asked = asyncio.ensure_future(self.radio.ask(KEY, [5]))
        self.radio.send_light(KEY, 5, State(False))
        await self.clock.run(0.7)
        self.assertEqual(self.questions(), [])
        await self.clock.run(10)
        self.assertEqual(self.questions(), [[5]] * 3)
        self.assertEqual(await asked, {5: None})

    async def test_many_lamps_and_two_keys(self):
        asked = [asyncio.ensure_future(self.radio.ask(KEY, [1, 2, 3, 4, 5, 6, 7, 8, 9, 200])),
                 asyncio.ensure_future(self.radio.ask(OTHER_KEY, [1]))]
        await self.clock.run(0.5)
        frames_sent = [plain(d, Placement.PADDED) for d in self.link.sent]
        self.assertEqual(len(frames_sent), 4)
        self.assertEqual([s[0] for s in steps_of(self.link.sent[:3])], [[1, 2, 3, 4, 5, 6, 7, 8], [9], [200]])
        self.assertEqual(steps_of(self.link.sent[3:], OTHER_KEY)[0][0], [1])
        await self.clock.run(20)
        await asyncio.gather(*asked)

    async def test_without_bluetooth(self):
        self.link.trouble = "It is off."
        self.assertFalse(await self.radio.available())
        self.assertEqual(self.radio.problem, "It is off.")
        with self.assertNoLogs("lampui", "WARNING"):                 # said once is enough
            self.radio.send_light(KEY, 5, RED)
            await self.clock.run(12)
        self.link.trouble = None
        await self.clock.run(6)
        self.assertIn((5, "ff00ff000000"), self.commands())          # the latest state goes out when it works again
        self.assertIsNone(self.radio.problem)
        self.link.trouble, self.link.sent = "It is off.", []
        asked = asyncio.ensure_future(self.radio.ask(KEY, [5]))
        self.radio.send_light(KEY, 5, State(False))
        await self.clock.run(60)
        self.assertEqual(await asked, {5: None})
        self.link.trouble = None
        await self.clock.run(60)
        self.assertEqual(self.commands(), [])                        # but not when nobody expects it any more

    async def test_a_surprise_does_not_end_the_queue(self):
        with mock.patch.object(frames, "light_frame", side_effect=RuntimeError(KEY.hex())), self.assertLogs("lampui", "ERROR") as logs:
            asked = asyncio.ensure_future(self.radio.ask(KEY, [5]))
            self.radio.send_light(KEY, 5, RED)
            await self.clock.run(1)
        self.assertNotIn(KEY.hex(), "".join(logs.output))
        await self.clock.run(20)
        self.assertEqual(await asked, {5: None})
        self.radio.send_light(KEY, 6, State(False))
        await self.clock.run(3)
        self.assertIn((6, "00"), self.commands())

    async def test_a_surprise_loses_no_command(self):
        self.link.breaks = [RuntimeError("x")]
        with self.assertLogs("lampui", "ERROR"):
            for lamp in (5, 6, 7):
                self.radio.send_light(KEY, lamp, State(False))
            await self.clock.run(3)
        self.assertEqual({s[0] for s in self.commands()}, {6, 7})    # one lamp's trouble does not hold up the others
        await self.clock.run(5)
        self.assertEqual([s for s in self.commands() if s[0] == 5], [(5, "00")] * 3)

    async def test_surprises_with_questions(self):
        self.link.breaks = [RuntimeError("x")] * 50
        with self.assertLogs("lampui", "ERROR"):
            asked = asyncio.ensure_future(self.radio.ask(KEY, [5]))
            await self.clock.run(10)
        self.assertTrue(asked.done())
        self.assertEqual(await asked, {5: None})

    async def test_commands_go_out_without_ears(self):
        self.link.cannot_listen = "No scan today."
        asked = asyncio.ensure_future(self.radio.ask(KEY, [9]))
        await self.clock.run(0.01)
        self.radio.send_light(KEY, 5, State(False))
        await self.clock.run(0.6)
        self.assertEqual(self.commands(), [(5, "00")] * 3)
        self.assertEqual((self.radio.problem, self.radio.deaf), (None, "No scan today."))
        await self.clock.run(10)
        self.assertEqual(await asked, {9: None})
        self.assertEqual(self.questions(), [])
        self.link.cannot_listen = None
        asked = asyncio.ensure_future(self.radio.ask(KEY, [9]))
        await self.clock.run(10)
        await asked
        self.assertIsNone(self.radio.deaf)

    async def test_the_scan_ends_after_trouble_too(self):
        asked = asyncio.ensure_future(self.radio.ask(KEY, [5]))
        await self.clock.run(0.5)
        self.assertEqual(self.link.scans, [True])
        self.link.trouble = "It is off."
        await self.clock.run(60)
        self.assertEqual(await asked, {5: None})
        self.assertEqual(self.link.scans, [True, False])

    async def test_a_lamp_that_was_off_after_all(self):
        """Somebody switched it off by hand: it ignores a color, says so, and gets the power command."""
        heard = []
        self.radio.listen(heard.append)
        self.radio._lit[(KEY, 5)] = True
        self.radio.send_light(KEY, 5, RED)
        await self.clock.run(1.7)
        self.assertEqual(self.commands(), [(5, "ff00ff000000")] * 3)
        self.assertEqual(self.questions(), [[5]])
        self.link.on_data(reply_data(KEY, 5, bytes(6)))
        await self.clock.run(2)
        self.assertEqual(self.commands()[3:], [(5, "80"), (5, "ff00ff000000")] * 3)
        self.assertEqual(heard, [])
        self.link.on_data(reply_data(KEY, 5, bytes(6), sequence=10))
        await self.clock.run(10)
        self.assertEqual((len(self.commands()), len(heard)), (9, 1))         # once only; now it is told as it is

    async def test_a_newer_command_ends_the_second_try(self):
        self.radio._lit[(KEY, 5)] = True
        self.radio.send_light(KEY, 5, RED)
        await self.clock.run(1.7)
        self.radio.send_light(KEY, 5, State(False))
        self.link.trouble = "It is off."
        await self.clock.run(40)                                     # so long that the new command is given up
        self.link.trouble = None
        before = len(self.link.sent)
        self.link.on_data(reply_data(KEY, 5, bytes(6)))
        await self.clock.run(5)
        self.assertEqual(len(self.link.sent), before)

    async def test_replaced_while_it_is_sent(self):
        for turn in (1, 3):                                          # in the first repeat, and in the last
            self.link.sent = []
            self.link.hook = lambda data: len(self.link.sent) == turn and self.radio.send_light(KEY, 5, State(False))
            self.radio._lit[(KEY, 5)] = True
            self.radio.send_light(KEY, 5, RED)
            await self.clock.run(1.5)
            self.assertEqual(self.commands(), [(5, "ff00ff000000")] * turn + [(5, "00")] * 3)

    async def test_on_only_after_all_power_commands(self):
        self.radio.send_light(KEY, 5, RED)
        await self.clock.run(0.45)
        self.assertEqual([s[1] for s in self.commands()].count("80"), 2)
        self.assertFalse(self.radio._lit.get((KEY, 5)))
        await self.clock.run(1)
        self.assertTrue(self.radio._lit[(KEY, 5)])

    async def test_a_reply_is_news_again_later(self):
        heard = []
        self.radio.know(KEY)
        self.radio.listen(heard.append)
        for lamp in range(1, 20):
            self.link.on_data(reply_data(KEY, lamp, bytes(6)))
        await self.clock.run(radios.SAME_REPLY_S + 1)
        self.link.on_data(reply_data(KEY, 5, bytes(6)))
        self.assertEqual((len(heard), len(self.radio._seen)), (20, 1))

    async def test_the_key_stays_inside(self):
        for call in (lambda: self.radio.send_light(b"\x11\x22\x33", 5, RED), lambda: self.radio.send_light(KEY, 255, RED),
                     lambda: self.radio.send_light(KEY.hex(), 5, RED)):
            with self.assertRaises(ValueError) as caught:
                call()
            self.assertNotIn("1122", str(caught.exception))
        self.assertEqual(self.radio._commands, {})
        reply = frames.read_reply(reply_data(KEY, 5, bytes(6)), [KEY])
        self.assertNotIn(repr(KEY)[2:-1], repr(reply))
        with self.assertRaises(ValueError):
            await self.radio.ask(KEY, [5, 255])

    async def test_stop_answers_everybody(self):
        asked = asyncio.ensure_future(self.radio.ask(KEY, [5]))
        await self.clock.run(0.01)
        await self.radio.stop()
        self.assertEqual(await asked, {5: None})
        self.assertTrue(self.link.closed)


BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><listen>unix:path={path}</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/><allow user="*"/></policy></busconfig>"""


class FakeBlueZ:
    """The part of bluetoothd that the add-on uses, as its sources describe it. `air` is what a scanner would see."""
    PATH = "/org/bluez/hci0"

    def __init__(self, device_class=0x1C010C, monitors=True, powered=True):
        from dbus_fast import Variant
        self.V = Variant
        self.adapter = {"Powered": Variant("b", powered), "Class": Variant("u", device_class), "Discovering": Variant("b", False)}
        self.monitors, self.advertiser = monitors, True
        self.air, self.intervals, self.calls, self.active, self.least_ms, self.free = [], [], [], {}, 20, 5
        self.monitored, self.refuse, self.others, self.more = [], {}, 0, {}
        self.bus, self.tasks, self.on_register = None, set(), lambda: None
        self.silent, self.before_reply = set(), {}

    async def start(self, address):
        from dbus_fast.aio import MessageBus
        self.bus = await MessageBus(bus_address=address).connect()
        self.bus.add_message_handler(self.on_message)
        await self.bus.request_name("org.bluez")
        from dbus_fast import Message
        await self.bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus", interface="org.freedesktop.DBus",
                                    member="AddMatch", signature="s", body=["type='signal',member='InterfacesAdded'"]))

    def objects(self):
        found = {"org.bluez.Adapter1": self.adapter}
        if self.advertiser:
            found["org.bluez.LEAdvertisingManager1"] = {}
        if self.monitors:
            found["org.bluez.AdvertisementMonitorManager1"] = {}
        return {"/org/bluez": {}, self.PATH: found, **self.more}

    def on_message(self, message):
        from dbus_fast import Message, MessageType
        if message.message_type == MessageType.SIGNAL and message.member == "InterfacesAdded" and message.path in self.monitored:
            properties = message.body[1].get("org.bluez.AdvertisementMonitor1")
            if properties and message.body[0] == message.path:     # BlueZ only looks at signals of the registered path
                self.calls.append(("patterns", properties["Type"].value, properties["Patterns"].value))
        if message.message_type != MessageType.METHOD_CALL or message.interface in (
                "org.freedesktop.DBus.Peer", "org.freedesktop.DBus.Introspectable"):
            return None
        name = message.member
        if message.interface != "org.freedesktop.DBus.Properties":
            self.calls.append((name, *message.body))
        if name in self.before_reply:
            self.before_reply.pop(name)()
        if name in self.refuse:
            return Message.new_error(message, f"org.bluez.Error.{self.refuse[name]}", "words of BlueZ")
        if name == "GetManagedObjects":
            return Message.new_method_return(message, "a{oa{sa{sv}}}", [self.objects()])
        if name == "Get":
            return Message.new_method_return(message, "v", [self.V("y", self.others + len(self.active) if message.body[1] == "ActiveInstances" else self.free)])
        if name == "RegisterAdvertisement":
            task = asyncio.ensure_future(self.register(message))
            self.tasks.add(task)
            return True
        if name == "UnregisterAdvertisement":
            if self.active.pop(message.body[0], None) is None:
                return Message.new_error(message, "org.bluez.Error.DoesNotExist", "")
        if name == "RegisterMonitor":
            if message.body[0] in self.monitored:
                return Message.new_error(message, "org.bluez.Error.AlreadyExists", "")
            self.monitored.append(message.body[0])
        if name == "UnregisterMonitor":
            if message.body[0] not in self.monitored:
                return Message.new_error(message, "org.bluez.Error.DoesNotExist", "")
            self.monitored.remove(message.body[0])
        if name == "StartDiscovery":
            self.adapter["Discovering"] = self.V("b", True)
        return True if name in self.silent else Message.new_method_return(message)      # True: done, but nobody is told

    async def register(self, message):
        from dbus_fast import Message
        reply = await self.bus.call(Message(destination=message.sender, path=message.body[0], interface="org.freedesktop.DBus.Properties",
                                            member="GetAll", signature="s", body=["org.bluez.LEAdvertisement1"]))
        properties = {k: v.value for k, v in reply.body[0].items()}
        assert set(properties) == {"Type", "ManufacturerData", "MinInterval", "MaxInterval"} and properties["Type"] == "broadcast"
        self.intervals.append((properties["MinInterval"], properties["MaxInterval"]))
        if properties["MinInterval"] < self.least_ms:
            await self.bus.send(Message.new_error(message, "org.bluez.Error.Failed", ""))
            return
        (company, data), = properties["ManufacturerData"].items()
        flags = b"" if self.dual else b"\x02\x01\x04"                 # the kernel
        self.air.append(flags + bytes((len(data.value) + 3, 0xFF)) + company.to_bytes(2, "little") + data.value)
        self.active[message.body[0]] = True
        self.on_register()
        await self.bus.send(Message.new_method_return(message))

    @property
    def dual(self):
        return bool(self.adapter["Class"].value) or getattr(self, "dual_without_class", False)

    async def signal(self, path, interface, member, signature, body):
        from dbus_fast import Message
        await self.bus.send(Message.new_signal(path, interface, member, signature, body))

    async def changed(self, path, interface, **properties):
        await self.signal(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as", [interface, properties, []])

    async def hear(self, data, new=False, company=0xFFF0, path=None):
        found = {"ManufacturerData": self.V("a{qv}", {company: self.V("ay", data)}), "RSSI": self.V("n", -60)}
        path = path or f"{self.PATH}/dev_02_00_00_00_00_05"
        if new:
            await self.signal("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}", [path, {"org.bluez.Device1": found}])
        else:
            await self.changed(path, "org.bluez.Device1", **found)

    def seen_by_lamps(self):
        """What the adapter's own whitening leaves of the packets, for a lamp that hears channel 37."""
        found = []
        for advert in self.air:
            assert len(advert) <= 31, advert.hex()
            packet = bytes(8) + advert
            found.append(frames._xor(packet, frames._whitening(len(packet)))[-24:])
        return found


@unittest.skipUnless(shutil.which("dbus-daemon") or os.environ.get("CI"), "no dbus-daemon")
class OverBlueZ(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cache = pathlib.Path.home() / ".cache"
        cache.mkdir(exist_ok=True)
        self.folder = tempfile.TemporaryDirectory(prefix="lh-dbus-", dir=cache)
        self.addCleanup(self.folder.cleanup)
        socket, config = f"{self.folder.name}/bus", pathlib.Path(self.folder.name) / "bus.conf"
        config.write_text(BUS_CONFIG.format(path=socket), encoding="utf-8")
        self.daemon = subprocess.Popen(["dbus-daemon", "--nofork", f"--config-file={config}", "--print-address"], stdout=subprocess.PIPE)
        self.addCleanup(self.end_daemon)
        self.daemon.stdout.readline()
        self.address = f"unix:path={socket}"
        self.links = []

    async def asyncTearDown(self):
        for link in self.links:
            await link.close()
        await asyncio.sleep(0.01)

    def end_daemon(self):
        self.daemon.kill()
        self.daemon.wait()
        self.daemon.stdout.close()

    async def bluez(self, **options):
        fake = FakeBlueZ(**options)
        await fake.start(self.address)
        self.addCleanup(lambda: fake.bus.connected and fake.bus.disconnect())
        return fake

    def link(self, **options):
        from lampui.bluetooth.bluez import BlueZ
        link = BlueZ(bus_address=self.address, **options)
        self.links.append(link)
        return link

    @staticmethod
    async def until(test):
        for _ in range(300):
            if test():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("it did not come")

    async def test_frames_land_right_on_every_adapter(self):
        """Classic Bluetooth on, only Bluetooth LE, and classic without a class: a lamp gets the plain frame each time."""
        frame = frames.light_frame(KEY, 5, 1, b"\x80")
        for device_class, dual, places in ((0x1C010C, True, 1), (0, False, 2), (0, True, 2)):
            fake, link = await self.bluez(device_class=device_class), self.link()
            fake.dual_without_class = dual
            await link.check()
            self.assertEqual(len(link.placements), places)
            for placement in link.placements:
                await link.send(frames.place(frame, placement))
            self.assertEqual(fake.seen_by_lamps().count(frame), 1)
            self.assertEqual(fake.active, {})
            await link.close()
            fake.bus.disconnect()
            await asyncio.sleep(0.05)

    async def test_intervals_an_old_adapter_takes(self):
        fake, link = await self.bluez(), self.link()
        fake.least_ms = 100
        for _ in range(2):
            await link.send(bytes(27))
        self.assertEqual(fake.intervals, [(30, 50), (100, 150), (100, 150)])
        self.assertEqual(len(fake.air), 2)

    async def test_it_never_touches_the_adapter(self):
        fake, link = await self.bluez(monitors=False), self.link()
        await link.send(bytes(27))
        await link.listen(True)
        await link.listen(False)
        self.assertEqual({c[0] for c in fake.calls}, {"GetManagedObjects", "RegisterAdvertisement", "UnregisterAdvertisement", "SetDiscoveryFilter",
                                                      "StartDiscovery", "StopDiscovery"})     # above all no Set

    async def test_hears_with_a_passive_scan(self):
        fake, link, heard = await self.bluez(), self.link(), []
        link.on_data = heard.append
        data = reply_data(KEY, 5, bytes(6))
        await link.listen(True)
        await self.until(lambda: any(c[0] == "patterns" for c in fake.calls))
        self.assertIn(("patterns", "or_patterns", [(0, 0xFF, b"\xf0\xff")]), fake.calls)
        self.assertNotIn("StartDiscovery", [c[0] for c in fake.calls])
        await fake.hear(data, new=True)
        await fake.hear(data)
        await fake.hear(data, company=0x004C)
        await fake.hear(data[:9])
        await fake.hear(data, path="/org/bluez/hci1/dev_02_00_00_00_00_05", new=True)
        await fake.hear(b"\x01" * 24)
        await self.until(lambda: len(heard) >= 3)
        self.assertEqual(heard, [data, data, b"\x01" * 24])
        await link.listen(False)
        self.assertEqual(fake.calls[-1][0], "UnregisterMonitor")
        await fake.hear(data)
        await link.check()
        await asyncio.sleep(0.05)
        self.assertEqual(len(heard), 3)

    async def test_leaves_somebody_elses_scan_alone(self):
        fake = await self.bluez()
        fake.adapter["Discovering"] = fake.V("b", True)
        link, heard = self.link(), []
        link.on_data = heard.append
        await link.listen(True)
        await fake.hear(bytes(24))
        await self.until(lambda: heard)
        await link.listen(False)
        self.assertEqual({c[0] for c in fake.calls}, {"GetManagedObjects"})

    async def test_scans_actively_if_passive_is_refused(self):
        fake, link = await self.bluez(), self.link()
        fake.refuse["RegisterMonitor"] = "NotSupported"
        await link.listen(True)
        self.assertEqual([c[0] for c in fake.calls][-3:], ["RegisterMonitor", "SetDiscoveryFilter", "StartDiscovery"])

    async def test_a_turn_between_other_adverts(self):
        fake, link = await self.bluez(), self.link()
        fake.others = 1
        took = []
        with mock.patch("lampui.bluetooth.bluez.TURN_S", 0.2):
            for fake.others in (1, 3, 100):
                before = asyncio.get_running_loop().time()
                await link.send(bytes(27))
                took.append(asyncio.get_running_loop().time() - before)
        for time, least in zip(took, (0.2, 0.6, 0.8)):
            self.assertGreaterEqual(time, least)
        self.assertLess(took[0], 0.6)
        self.assertLess(took[2], 5)                                  # does not wait for a hundred turns
        fake.free = 0
        with self.assertRaisesRegex(LinkError, "Other programs"):
            await link.send(bytes(27))

    async def test_what_can_be_wrong(self):
        from lampui.bluetooth.bluez import BlueZ
        with self.assertRaisesRegex(LinkError, "D-Bus cannot be reached"):
            await BlueZ(bus_address=f"unix:path={self.folder.name}/none").check()
        link = self.link()
        with self.assertRaisesRegex(LinkError, "No Bluetooth service"):
            await link.check()
        fake = await self.bluez(powered=False)
        with self.assertRaisesRegex(LinkError, "hci0 is switched off"):
            await link.check()
        await fake.changed(fake.PATH, "org.bluez.Adapter1", Powered=fake.V("b", True))
        for _ in range(100):
            with contextlib.suppress(LinkError):
                await link.check()
                break
            await asyncio.sleep(0.01)
        await link.send(bytes(27))
        fake.refuse["RegisterAdvertisement"] = "NotPermitted"
        with self.assertRaisesRegex(LinkError, r"refused \(NotPermitted\)") as caught:
            await link.send(bytes(27))
        self.assertNotIn("words of BlueZ", str(caught.exception))
        with self.assertRaisesRegex(LinkError, "no Bluetooth adapter hci7"):
            await self.link(adapter="hci7").check()
        fake.advertiser = False
        with self.assertRaisesRegex(LinkError, "cannot send adverts"):
            await self.link().check()

    async def test_bluez_starts_again(self):
        fake, link = await self.bluez(), self.link()
        await link.send(bytes(27))
        fake.bus.disconnect()
        await self.until(lambda: link.adapter is None)
        with self.assertRaises(LinkError):
            await link.send(bytes(27))
        fake = await self.bluez()
        await link.send(bytes(27))
        self.assertEqual(len(fake.air), 1)

    @staticmethod
    def rules(link):
        """The match rules the link has at the D-Bus, as a list that keeps itself up to date."""
        rules, match = [], link._match

        async def spy(member, rule):
            if member == "AddMatch":
                rules.append(rule)
            await match(member, rule)
            if member == "RemoveMatch":
                rules.remove(rule)
        link._match = spy
        return rules

    async def restarted(self, fake, link):
        fake.bus.disconnect()
        await self.until(lambda: link.adapter is None)
        self.assertEqual(list(link._bus._path_exports), [])
        return await self.bluez()

    async def test_bluez_starts_again_during_a_scan(self):
        fake, link, heard = await self.bluez(), self.link(), []
        link.on_data, rules = heard.append, self.rules(link)
        await link.listen(True)
        count = len(rules)
        for _ in range(2):
            fake = await self.restarted(fake, link)
            await link.listen(True)
            await self.until(lambda: any(c[0] == "patterns" for c in fake.calls))
            self.assertNotIn("StartDiscovery", [c[0] for c in fake.calls])
            self.assertEqual(len(rules), count)
        await fake.hear(bytes(24))
        await self.until(lambda: heard)
        self.assertEqual(len(heard), 1)
        await link.listen(False)
        self.assertEqual((fake.monitored, len(rules)), ([], count - 1))

    async def test_a_monitor_that_was_left_over(self):
        from lampui.bluetooth import bluez
        fake, link = await self.bluez(), self.link()
        fake.monitored.append("/linkable_hub/monitor")
        await link.check()
        link._bus.export("/linkable_hub/monitor", bluez._Monitor())
        await link.listen(True)
        await self.until(lambda: any(c[0] == "patterns" for c in fake.calls))
        self.assertNotIn("StartDiscovery", [c[0] for c in fake.calls])

    async def test_the_adapter_goes_and_comes_during_a_scan(self):
        fake, link = await self.bluez(), self.link()
        await link.listen(True)
        await fake.signal("/", "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved", "oas", [fake.PATH, ["org.bluez.Adapter1"]])
        await self.until(lambda: link.adapter is None)
        fake.monitored.clear()
        fake.calls.clear()
        await link.listen(True)
        await self.until(lambda: any(c[0] == "patterns" for c in fake.calls))

    async def test_bluez_starts_again_during_a_send(self):
        fake, link = await self.bluez(), self.link()
        radio = Radio(link)
        self.addAsyncCleanup(radio.stop)
        fake.on_register = lambda: asyncio.get_running_loop().call_later(0.03, fake.bus.disconnect)      # while the advert is on the air
        with mock.patch.object(radios, "RETRY_S", 0.1), mock.patch.object(radios, "SPACING_S", 0.01), self.assertNoLogs("lampui", "ERROR"):
            for lamp in (5, 6):
                radio.send_light(KEY, lamp, State(False))
            await self.until(lambda: radio.problem)
            fake = await self.bluez()
            await self.until(lambda: len(fake.air) >= 6)
        self.assertEqual({s[0] for s in steps_of([a[4:] for a in fake.air[:6]])}, {5, 6})
        self.assertFalse([p for p in link._bus._path_exports if "advert" in p and p.rpartition("/")[2] != f"advert{link._adverts}"])

    async def test_nothing_stays_after_an_advert(self):
        fake, link = await self.bluez(), self.link()
        await link.send(bytes(27))
        fake.refuse["UnregisterAdvertisement"] = "Failed"
        with self.assertRaises(LinkError):
            await link.send(bytes(27))
        fake.refuse = {"RegisterAdvertisement": "Failed"}
        with self.assertRaises(LinkError):
            await link.send(bytes(27))
        self.assertEqual(list(link._bus._path_exports), [])

    async def test_a_scan_that_cannot_start(self):
        fake, link = await self.bluez(), self.link()
        rules = self.rules(link)
        await link.check()
        count = len(rules)
        fake.refuse = {"RegisterMonitor": "Failed", "StartDiscovery": "InProgress"}
        for _ in range(3):
            with self.assertRaises(LinkError):
                await link.listen(True)
        self.assertEqual(len(rules), count)
        fake.refuse = {}
        await link.listen(True)
        self.assertEqual(fake.monitored, ["/linkable_hub/monitor"])

    async def test_a_scan_that_starts_too_late(self):
        """BlueZ does not answer in time, but starts the scan. Leaving the D-Bus is what ends it."""
        for monitors, name in ((True, "RegisterMonitor"), (False, "StartDiscovery")):
            fake, link = await self.bluez(monitors=monitors), self.link()
            await link.check()
            bus, fake.silent = link._bus, {name}
            with mock.patch("lampui.bluetooth.bluez.CALL_S", 0.1), self.assertRaisesRegex(LinkError, "does not answer"):
                await link.listen(True)
            self.assertIn(name, [c[0] for c in fake.calls])
            await asyncio.wait_for(bus.wait_for_disconnect(), 2)
            fake.silent, fake.monitored = set(), []                  # BlueZ forgets who has left
            await link.listen(True)
            await link.close()
            fake.bus.disconnect()
            await asyncio.sleep(0.05)

    async def test_a_start_of_a_scan_is_called_off(self):
        """The add-on stops while BlueZ has not answered yet. It may still start the scan, so we leave the D-Bus."""
        for monitors, name in ((True, "RegisterMonitor"), (False, "StartDiscovery")):
            fake, link = await self.bluez(monitors=monitors), self.link()
            await link.check()
            bus, fake.silent = link._bus, {name}
            start = asyncio.ensure_future(link.listen(True))
            await self.until(lambda: name in [c[0] for c in fake.calls])
            start.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await start
            self.assertIsNone(link._scan)
            await asyncio.wait_for(bus.wait_for_disconnect(), 2)
            fake.silent, fake.monitored = set(), []
            await link.listen(True)                                  # and it comes back
            await link.close()
            fake.bus.disconnect()
            await asyncio.sleep(0.05)

    async def test_a_scan_that_does_not_end(self):
        for monitors, name in ((True, "UnregisterMonitor"), (False, "StopDiscovery")):
            fake, link = await self.bluez(monitors=monitors), self.link()
            await link.listen(True)
            bus, fake.silent = link._bus, {name}
            with mock.patch("lampui.bluetooth.bluez.CALL_S", 0.1):
                await link.listen(False)
            self.assertIn(name, [c[0] for c in fake.calls])
            await asyncio.wait_for(bus.wait_for_disconnect(), 2)
            await link.check()                                       # and it comes back
            await link.close()
            fake.bus.disconnect()
            await asyncio.sleep(0.05)

    async def test_the_adapter_goes_while_a_scan_starts(self):
        from dbus_fast import Message
        for monitors, name in ((True, "RegisterMonitor"), (False, "StartDiscovery")):
            fake, link = await self.bluez(monitors=monitors), self.link()
            await link.check()
            gone = Message.new_signal("/", "org.freedesktop.DBus.ObjectManager", "InterfacesRemoved", "oas", [fake.PATH, ["org.bluez.Adapter1"]])
            fake.before_reply[name] = lambda: fake.bus.send(gone)
            with self.assertRaisesRegex(LinkError, "has just gone"):
                await link.listen(True)
            self.assertIsNone(link._scan)
            await link.close()
            fake.bus.disconnect()
            await asyncio.sleep(0.05)

    async def test_the_adapter_is_announced_while_we_look(self):
        fake, link = await self.bluez(), self.link()
        match, lost = link._match, link._lost
        seen = asyncio.Event()

        async def slow(member, rule):
            if member == "AddMatch" and rule.endswith(f"path='{fake.PATH}'") and not seen.is_set():
                link._lost = lambda: (lost(), seen.set())
                await fake.signal("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}", [fake.PATH, fake.objects()[fake.PATH]])
                await asyncio.wait_for(seen.wait(), 2)
            await match(member, rule)
        link._match = slow
        with self.assertRaisesRegex(LinkError, "has just changed"):
            await link.check()
        await link.check()
        await fake.changed(fake.PATH, "org.bluez.Adapter1", Powered=fake.V("b", False))
        await self.until(lambda: not link._property("org.bluez.Adapter1", "Powered"))       # its changes are heard

    async def test_the_scan_ends_with_the_adapter_off(self):
        fake, link = await self.bluez(), self.link()
        await link.listen(True)
        await fake.changed(fake.PATH, "org.bluez.Adapter1", Powered=fake.V("b", False))
        await self.until(lambda: not link._property("org.bluez.Adapter1", "Powered"))
        await link.listen(False)
        self.assertEqual(fake.monitored, [])

    async def test_the_owner_of_the_scan_stops(self):
        fake = await self.bluez()
        fake.adapter["Discovering"] = fake.V("b", True)
        link = self.link()
        rules = self.rules(link)
        for _ in range(2):
            await link.listen(True)
        self.assertEqual(fake.monitored, [])
        count = len(rules)
        await fake.changed(fake.PATH, "org.bluez.Adapter1", Discovering=fake.V("b", False))
        await self.until(lambda: not link._property("org.bluez.Adapter1", "Discovering"))
        for _ in range(2):
            await link.listen(True)
        self.assertEqual((fake.monitored, len(rules)), (["/linkable_hub/monitor"], count))

    async def test_which_adapter(self):
        fake = await self.bluez(powered=False)
        fake.more = {"/org/bluez/hci1": {"org.bluez.Adapter1": {**fake.adapter, "Powered": fake.V("b", True)}, "org.bluez.LEAdvertisingManager1": {}}}
        link = self.link()
        await link.check()
        self.assertEqual(link.adapter, "hci1")                       # the one that is on
        better, fake.more = fake.more, {}
        link = self.link()
        with self.assertRaisesRegex(LinkError, "hci0 is switched off"):
            await link.check()
        fake.more = better                                           # plugged in later
        await fake.signal("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}", ["/org/bluez/hci1", better["/org/bluez/hci1"]])
        await self.until(lambda: link.adapter is None)
        await link.check()
        self.assertEqual(link.adapter, "hci1")

    async def test_no_long_advert_without_a_class(self):
        fake, out = await self.bluez(device_class=0), io.StringIO()
        with contextlib.redirect_stdout(out):
            code = await tester.try_lamp(Radio(self.link(placement=Placement.PADDED)), KEY, tester.arguments(["5", "off", "--placement", "padded"]))
        self.assertEqual((code, fake.air), (2, []))
        self.assertIn("does not fit this adapter", out.getvalue())

    async def test_the_tester_without_ears(self):
        fake, out = await self.bluez(), io.StringIO()
        fake.refuse = {"RegisterMonitor": "Failed", "StartDiscovery": "Failed"}
        with contextlib.redirect_stdout(out), mock.patch.object(radios, "ANSWER_S", 0.05):
            code = await tester.try_lamp(Radio(self.link()), KEY, tester.arguments(["5", "ask"]))
        self.assertEqual(code, 2)
        self.assertIn("could not be heard: The Bluetooth service refused (Failed)", out.getvalue())

    async def test_the_tester(self):
        fake = await self.bluez()
        answer = reply_data(KEY, 5, bytes.fromhex("7f00ff000000"))

        async def lamp():
            while not any(f[:2] == b"\xa5\x5a" for f in fake.seen_by_lamps()):
                await asyncio.sleep(0.02)
            await fake.hear(answer)
        out, lamp = io.StringIO(), asyncio.ensure_future(lamp())
        with contextlib.redirect_stdout(out):
            code = await tester.try_lamp(Radio(self.link()), KEY, tester.arguments(["5", "on", "--color", "ff0000"]))
        await lamp
        self.assertEqual(code, 0)
        self.assertIn("The lamp answered: on, brightness 127 of 127, red 255, green 0, blue 0", out.getvalue())
        self.assertIn("Adapter hci0, place in the advert: padded", out.getvalue())
        self.assertNotIn(KEY.hex(), out.getvalue())
        self.assertEqual([s for s in steps_of([a[4:] for a in fake.air])][:2], [(5, "80"), (5, "ff00ff000000")])
        fake.active.clear()                                          # BlueZ does that when somebody leaves
        with contextlib.redirect_stdout(out), mock.patch.object(radios, "ANSWER_S", 0.05):
            self.assertEqual(await tester.try_lamp(Radio(self.link()), KEY, tester.arguments(["5", "ask"])), 1)
        self.assertIn("No answer heard", out.getvalue())
        with contextlib.redirect_stdout(out):
            self.assertEqual(await tester.try_lamp(Radio(self.link(adapter="hci9")), KEY, tester.arguments(["5", "ask"])), 2)


class Tester(unittest.TestCase):
    def test_what_it_takes(self):
        for wrong in (["255", "on"], ["0", "off"], ["5"], ["5", "reset"], ["5", "on", "--color", "red"], ["5", "on", "--white", "--warm", "1"],
                      ["5", "on", "--brightness", "0"], ["5", "on", "--brightness", "9"], ["all", "on"], ["5", "6", "on"], ["5", "on", "--key", "11223344"]):
            with self.assertRaises(SystemExit, msg=wrong), contextlib.redirect_stderr(io.StringIO()):
                tester.arguments(wrong)
        self.assertEqual(tester.arguments(["5", "on", "--brightness", "9", "--color", "#0000ff"]).state, State(True, 9, (0, 0, 255)))
        self.assertIsNone(tester.arguments(["5", "ask"]).state)

    def test_the_key_comes_from_standard_input(self):
        with mock.patch("sys.stdin", io.StringIO("11223344\n")):
            self.assertEqual(tester.read_key(), KEY)
        with mock.patch("sys.stdin", io.StringIO("1122334\n")), self.assertRaises(SystemExit) as caught:
            tester.read_key()
        self.assertNotIn("112233", str(caught.exception))


class FakeMqtt:
    """A broker with one client: keeps what is retained."""

    def __init__(self):
        self.retained, self.log, self.queue, self.options, self.topics = {}, [], None, None, []

    def client(self, *args, **options):
        self.options = args, options
        return self

    async def __aenter__(self):
        self.queue = asyncio.Queue()
        return self

    async def __aexit__(self, *_):
        return None

    async def subscribe(self, topics):
        self.topics = topics
        for topic, payload in list(self.retained.items()):
            self.come(topic, payload, True)

    async def publish(self, topic, payload, qos=0, retain=False):
        payload = payload.encode() if isinstance(payload, str) else payload
        assert retain
        self.log.append((topic, payload))
        if payload:
            self.retained[topic] = payload
        else:
            self.retained.pop(topic, None)

    def come(self, topic, payload, retain=False):
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        self.queue.put_nowait(mock.Mock(topic=topic, payload=payload, retain=retain))

    @property
    async def messages(self):
        while True:
            message = await self.queue.get()
            if message is None:
                raise aiomqtt.MqttError("gone")
            yield message

    def said(self, topic):
        return json.loads(self.retained[topic])


class FakeRadio:
    def __init__(self):
        self.sent, self.asked, self.callback, self.works, self.problem, self.stopped = [], [], None, True, None, False

    async def available(self):
        return self.works

    def know(self, key):
        pass

    def send_light(self, key, number, state):
        self.sent.append((key, number, state))

    async def ask(self, key, numbers):
        self.asked.append((key, numbers))

    def listen(self, callback):
        self.callback = callback

    async def stop(self):
        self.stopped = True

    def say(self, number, data, key=KEY):
        self.callback(frames.Reply(key, number, 1, bytes.fromhex(data)))


OAK, ELM = lamps.Lamp("garden", KEY, 5, "Oak", 43169, "Garden"), lamps.Lamp("garden", KEY, 6, "Elm", 43050, "Garden")
SET, STATE, CONFIG = "linkable_hub/bluetooth/garden/5/set", "linkable_hub/bluetooth/garden/5/state", "homeassistant/light/linkable_hub_bluetooth_garden_5/config"


class InMqtt(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.broker, self.radio, self.found, self.replies = FakeMqtt(), FakeRadio(), [OAK, ELM], []
        self.asked = []

        async def service(request):
            self.asked.append(request.headers.get("Authorization"))
            return web.json_response(self.answer[1], status=self.answer[0])
        self.answer = 200, {"result": "ok", "data": {"host": "core-mosquitto", "port": 1883, "ssl": False, "username": "u", "password": "made-up"}}
        app = web.Application()
        app.router.add_get("/services/mqtt", service)
        self.supervisor = TestServer(app)
        await self.supervisor.start_server()
        self.addAsyncCleanup(self.supervisor.close)
        for patch in (mock.patch.object(lamps, "SERVICE", str(self.supervisor.make_url("/services/mqtt"))), mock.patch.object(lamps, "LOOK_S", 0.02),
                      mock.patch.object(lamps, "RETRY_S", 0.02), mock.patch.object(aiomqtt, "Client", self.broker.client)):
            patch.start()
            self.addCleanup(patch.stop)
        self.make()

    def make(self):
        self.lamps = lamps.BluetoothLamps(self.radio, "made-up-token", lambda: self.found, lambda *a: self.replies.append(a))
        self.addAsyncCleanup(self.lamps.stop)

    async def begin(self):
        self.lamps.start()
        await OverBlueZ.until(lambda: lamps.STATUS in self.broker.retained)

    async def test_home_assistant_is_told(self):
        await self.begin()
        self.assertEqual(self.asked, ["Bearer made-up-token"])
        self.assertEqual(self.broker.options[0], ("core-mosquitto", 1883))
        options = self.broker.options[1]
        self.assertEqual((options["will"].topic, options["will"].payload, options["will"].retain), (lamps.STATUS, "offline", True))
        self.assertEqual((options["username"], options["password"], options["tls_context"]), ("u", "made-up", None))
        config = self.broker.said(CONFIG)
        self.assertEqual((config["name"], config["supported_color_modes"], config["command_topic"]), ("Oak", ["rgb", "white"], SET))
        self.assertEqual(world.bluetooth_lamp(config["unique_id"]), ("garden", 5))
        elm = self.broker.said(CONFIG.replace("_5/", "_6/"))
        self.assertEqual((elm["supported_color_modes"], elm["color_temp_kelvin"]), (["rgb", "color_temp"], True))
        self.assertEqual(elm["device"], config["device"])
        self.assertEqual(self.broker.retained[lamps.STATUS], b"online")
        said = repr(self.broker.log)
        for secret in (KEY.hex(), repr(KEY)[2:-1], "made-up"):
            self.assertNotIn(secret, said)
        self.assertNotIn(repr(KEY)[2:-1], repr(OAK))
        count = len(self.broker.log)
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.broker.log), count)                # said once
        self.radio.works = False
        await OverBlueZ.until(lambda: self.broker.retained[lamps.STATUS] == b"offline")

    async def test_commands(self):
        await self.begin()
        for command, state, shown in (
                ({"state": "ON"}, State(True), {"state": "ON"}),
                ({"state": "ON", "brightness": 128}, State(True, 128, white=True), {"state": "ON", "brightness": 128, "color_mode": "white"}),
                ({"state": "ON", "color": {"r": 255, "g": 9, "b": 0}}, State(True, 128, (255, 9, 0)),
                 {"state": "ON", "brightness": 128, "color_mode": "rgb", "color": {"r": 255, "g": 9, "b": 0}}),
                ({"state": "ON", "brightness": 0}, State(True, 1, (255, 9, 0)),
                 {"state": "ON", "brightness": 1, "color_mode": "rgb", "color": {"r": 255, "g": 9, "b": 0}}),
                ({"state": "OFF"}, State(False), {"state": "OFF"}),
                ({"state": "ON"}, State(True, 1, (255, 9, 0)),
                 {"state": "ON", "brightness": 1, "color_mode": "rgb", "color": {"r": 255, "g": 9, "b": 0}}),
                ({"state": "ON", "white": 200}, State(True, 200, white=True), {"state": "ON", "brightness": 200, "color_mode": "white"})):
            before = len(self.radio.sent)
            self.broker.come(SET, command)
            await OverBlueZ.until(lambda: len(self.radio.sent) > before and self.broker.retained.get(STATE) == json.dumps(shown).encode())
            self.assertEqual(self.radio.sent[-1], (KEY, 5, state), command)
        self.broker.come(SET.replace("/5/", "/6/"), {"state": "ON", "color_temp": 6500})
        await OverBlueZ.until(lambda: self.radio.sent[-1][1] == 6)
        self.assertEqual(self.radio.sent[-1][2], State(True, 255, warm=0.0))

    def test_every_kind_of_lamp(self):
        for kind, modes, state in ((None, ["rgb", "white"], State(True, 9, white=True)), (43168, ["rgb"], State(True, 9, (85, 85, 85))),
                                   (43050, ["rgb", "color_temp"], State(True, 9, warm=0.5)), (43051, ["color_temp"], State(True, 9, warm=0.5)),
                                   (43049, ["brightness"], State(True, 9, one_tone=True)), (1, ["rgb", "white"], State(True, 9, white=True))):
            lamp = lamps.Lamp("n", KEY, 1, "x", kind)
            look = lamps.merged(None, lamps.read_command(b'{"state": "ON", "brightness": 9}', modes), modes)
            self.assertEqual((lamp.modes, lamps.state_of(look, modes)), (modes, state))

    async def test_what_is_left_out(self):
        await self.begin()
        for payload in (b"", b"{", b"5", b"[" * 3000, b"\xff", {"state": "on"}, {"state": "ON", "brightness": 300}, {"state": "ON", "brightness": True},
                        {"state": "ON", "brightness": float("nan")}, {"state": "ON", "color": [1]}, {"state": "ON", "color": {"r": 1}}, {"state": "ON", "white": "x"}):
            self.broker.come(SET, payload)
        self.broker.come(SET, {"state": "ON", "x": "y" * 5000})
        self.broker.come(SET, {"state": "OFF"}, True)                # an old one the broker kept
        for number in ("255", "7", "all", "0", "5x"):
            self.broker.come(SET.replace("/5/", f"/{number}/"), {"state": "OFF"})
        self.broker.come(SET.replace("garden", "elsewhere"), {"state": "OFF"})
        self.broker.come(SET.replace("/5/", "/6/"), {"state": "OFF"})
        await OverBlueZ.until(lambda: self.radio.sent)
        self.assertEqual(self.radio.sent, [(KEY, 6, State(False))])

    async def test_what_lamps_say(self):
        await self.begin()
        self.broker.come(SET, {"state": "ON", "brightness": 200, "color": {"r": 255, "g": 0, "b": 0}})
        await OverBlueZ.until(lambda: self.radio.sent)
        self.radio.say(5, "6400ff000000")
        self.assertEqual(self.lamps.looks[OAK.id]["brightness"], 200)       # the same step: 200 stays 200
        self.radio.say(5, "10ff00000000")
        await OverBlueZ.until(lambda: self.broker.said(STATE).get("color") == {"r": 0, "g": 0, "b": 255})
        self.assertEqual(self.broker.said(STATE)["brightness"], 32)
        self.radio.say(5, "7f000000ffff")
        await OverBlueZ.until(lambda: self.broker.said(STATE).get("color_mode") == "white")
        self.radio.say(5, "00000000ffff")
        await OverBlueZ.until(lambda: self.broker.said(STATE) == {"state": "OFF"})
        self.assertEqual([r[0] for r in self.replies], [OAK.id] * 4)
        self.radio.say(5, "7f000000ffff", OTHER_KEY)
        self.radio.say(9, "7f000000ffff")
        self.assertEqual(len(self.replies), 4)

    async def test_lamps_come_and_go(self):
        old = CONFIG.replace("_5/", "_44/")
        self.broker.retained.update({old: b"{}", "homeassistant/light/somebody_else/config": b"{}"})
        self.found = None
        await self.begin()
        await asyncio.sleep(0.05)
        self.assertIn(old, self.broker.retained)                     # nobody knows the lamps yet: nothing is taken away
        self.lamps._client.come(old, b"{}", True)
        self.found = [OAK, lamps.Lamp("garden", KEY, 255, "All"), lamps.Lamp("Garden!", KEY, 1, "x"), lamps.Lamp("garden", KEY[:3], 1, "x")]
        await OverBlueZ.until(lambda: CONFIG in self.broker.retained)
        self.assertEqual(list(self.lamps.lamps), [OAK.id])
        self.lamps._client.come(old, b"{}", True)
        await OverBlueZ.until(lambda: old not in self.broker.retained)
        self.assertIn("homeassistant/light/somebody_else/config", self.broker.retained)
        self.found = []
        await OverBlueZ.until(lambda: CONFIG not in self.broker.retained)
        self.assertNotIn(STATE, self.broker.retained)

    async def test_the_lamps_of_the_saved_networks(self):
        networks = Networks()
        garden = networks.add("Garden", KEY, [SavedLamp(5, "Oak", type=43169), SavedLamp(6, "Elm", type=43050), SavedLamp(255, "All")])
        networks.add("No key", None, [SavedLamp(5, "Shed")])
        self.lamps = lamps.BluetoothLamps(self.radio, "made-up-token", lambda: lamps.saved_lamps(networks))
        self.addAsyncCleanup(self.lamps.stop)
        await self.begin()
        configs = [f"homeassistant/light/linkable_hub_bluetooth_{garden}_{n}/config" for n in (5, 6)]
        self.assertEqual(sorted(t for t in self.broker.retained if t.endswith("/config")), sorted(configs))
        self.assertEqual((self.broker.said(configs[0])["name"], self.broker.said(configs[0])["device"]["name"]), ("Oak", "LinkaBLE Hub Garden"))
        self.broker.come(f"linkable_hub/bluetooth/{garden}/6/set", {"state": "OFF"})
        await OverBlueZ.until(lambda: self.radio.sent == [(KEY, 6, State(False))])
        networks.locked = "damaged"                                  # nobody can tell, so no light goes
        with mock.patch.object(networks, "_networks", {}):
            await asyncio.sleep(0.1)
            self.assertIn(configs[0], self.broker.retained)
        networks.locked = None
        networks.remove(garden, [5])
        await OverBlueZ.until(lambda: configs[0] not in self.broker.retained)
        self.assertIn(configs[1], self.broker.retained)
        networks.delete(garden)
        await OverBlueZ.until(lambda: configs[1] not in self.broker.retained)
        self.assertNotIn(KEY.hex(), repr(self.broker.log))

    async def test_the_color_survives_a_restart(self):
        self.broker.retained[STATE] = b'{"state": "ON", "brightness": 50, "color_mode": "rgb", "color": {"r": 1, "g": 2, "b": 3}}'
        await self.begin()
        await OverBlueZ.until(lambda: self.lamps.looks)
        self.assertEqual(self.radio.sent, [])
        self.broker.come(SET, {"state": "ON", "brightness": 60})
        await OverBlueZ.until(lambda: self.radio.sent)
        self.assertEqual(self.radio.sent, [(KEY, 5, State(True, 60, (1, 2, 3)))])

    async def test_a_broker_with_tls(self):
        self.answer[1]["data"]["ssl"] = True
        await self.begin()
        context = self.broker.options[1]["tls_context"]
        self.assertEqual((context.verify_mode, context.check_hostname), (ssl.CERT_REQUIRED, True))

    async def test_a_surprise_tells_no_secret(self):
        with mock.patch.object(aiomqtt, "Client", side_effect=RuntimeError("made-up")), self.assertLogs("lampui", "WARNING") as logs:
            self.lamps.start()
            await OverBlueZ.until(lambda: len(self.asked) > 1)
        self.assertIn("the MQTT side stumbled: RuntimeError", logs.output[0])
        self.assertNotIn("made-up", "".join(logs.output))

    def test_warm_and_cold_in_a_reply(self):
        """The four replies are Zoft123's, from a real lamp of type 43050."""
        def heard(data, lamp=ELM, old=None):
            return lamps.heard(frames.Reply(KEY, 6, 1, bytes.fromhex(data)), lamp, old)
        for data, look in (("7f000000ff00", {"on": True, "brightness": 255, "kelvin": 2700}), ("7f00000000ff", {"on": True, "brightness": 255, "kelvin": 6500}),
                           ("7f00000040bf", {"on": True, "brightness": 255, "kelvin": 5546}), ("28000000ff00", {"on": True, "brightness": 80, "kelvin": 2700}),
                           ("7f0000ff0000", {"on": True, "brightness": 255, "rgb": (0, 255, 0)}), ("7f0000000000", {"on": True, "brightness": 255}),
                           ("00000000ff00", {"on": False})):
            self.assertEqual(heard(data), look, data)
        for kelvin in range(2700, 6501, 7):                          # what was asked for does not drift
            old = {"on": True, "brightness": 200, "kelvin": kelvin}
            sent = frames.light_steps(lamps.state_of(old, ELM.modes))[1]
            self.assertEqual(heard(bytes((sent[0] & 0x7F, *sent[1:])).hex(), old=old), old)
        for unknown in (45856, 43051):                               # not checked on a lamp
            self.assertEqual(heard("7f000000ff00", lamps.Lamp("garden", KEY, 6, "Elm", unknown)), {"on": True, "brightness": 255})

    async def test_without_a_broker_and_back(self):
        self.answer = 400, {"result": "error"}
        with self.assertLogs("lampui", "WARNING") as logs:
            self.lamps.start()
            await OverBlueZ.until(lambda: len(self.asked) > 3)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("no MQTT broker", logs.output[0])
        self.answer = 200, {"data": {"host": "core-mosquitto", "port": 1883}}
        await OverBlueZ.until(lambda: CONFIG in self.broker.retained)
        self.broker.retained.clear()
        self.broker.queue.put_nowait(None)                           # the connection breaks
        await OverBlueZ.until(lambda: CONFIG in self.broker.retained and lamps.STATUS in self.broker.retained)

    async def test_the_end(self):
        await self.begin()
        await self.lamps.stop()
        self.assertEqual(self.broker.retained[lamps.STATUS], b"offline")
        self.assertTrue(self.radio.stopped)


class OnThePage(unittest.IsolatedAsyncioTestCase):
    def hub(self):
        raw = json.loads((HERE / "fixture.json").read_text(encoding="utf-8"))
        raw["devices"].append({"id": "dev-own", "name": "LinkaBLE Hub Garden", "sw_version": "0.2.0-dev"})
        raw["entities"] += [
            {"entity_id": "light.own_oak", "platform": "mqtt", "device_id": "dev-own", "unique_id": OAK.id, "original_name": "Own oak"},
            {"entity_id": "light.own_elm", "platform": "mqtt", "device_id": "dev-own", "unique_id": ELM.id, "original_name": "Own elm"},
            {"entity_id": "light.not_ours", "platform": "mqtt", "device_id": "dev-own", "unique_id": "zigbee_5", "original_name": "Other"},
            {"entity_id": "light.all", "platform": "mqtt", "device_id": "dev-own", "unique_id": "linkable_hub_bluetooth_garden_255"}]
        raw["states"].append({"entity_id": "light.own_oak", "state": "on", "attributes": {
            "supported_color_modes": ["rgb", "white"], "color_mode": "rgb", "rgb_color": [255, 0, 0], "brightness": 255}})
        hub = hubs.FixtureHub(Store(), raw, "garden")
        hub.bluetooth = lamps.BluetoothLamps(FakeRadio(), "", on_reply=hub.on_bluetooth_reply)
        hub.bluetooth.lamps = {OAK.id: OAK}
        return hub

    async def test_a_lamp_like_the_others(self):
        hub = self.hub()
        self.addAsyncCleanup(hub.stop)
        lamp = next(i for i in hub.view()["lamps"] if i["id"] == "light.own_oak")
        self.assertEqual((lamp["name"], lamp["number"], lamp["askProblem"], lamp["bluetooth"], lamp["reach"]), ("Own oak", 5, None, True, "ok"))
        self.assertFalse({"light.not_ours", "light.all"} & set(hub.world.lamps))
        bridge = next(b for b in hub.view()["bridges"] if b["id"] == "dev-own")
        self.assertEqual((bridge["bluetooth"], bridge["actions"], bridge["esphome"], bridge["lamps"], bridge["online"]), (True, "bluetooth", None, 2, True))
        await hub.set_lights(["light.own_oak"], {"on": False})
        self.assertEqual(hub.sent[-1].data, {"entity_id": ["light.own_oak"]})
        self.assertEqual(await hub.ask(["light.own_oak"]), ["light.own_oak"])
        await asyncio.sleep(0)
        self.assertEqual(hub.bluetooth.radio.asked, [(KEY, [5])])
        self.assertEqual(await hub.identify(["light.own_oak"]), [])
        hub.on_bluetooth_reply(OAK.id, frames.Reply(KEY, 5, 1, bytes(6)))
        self.assertIn("light.own_oak", hub.store["replies"])
        self.assertEqual(next(i for i in hub.view()["lamps"] if i["id"] == "light.own_oak")["status"], "confirmed")
        self.assertNotIn(KEY.hex(), json.dumps(hub.view()))

    async def test_its_number_and_device_are_fixed(self):
        hub, port = self.hub(), unused_port()
        client = TestClient(TestServer(server.make_app(hub, port), port=port))
        await client.start_server()
        self.addAsyncCleanup(client.close)

        async def post(path, **data):
            return (await client.post(f"/api/{path}", json=data, headers={server.GUARD: "1"})).status
        self.assertEqual([hub.world.number_taken("light.own_elm", n, hub.store) for n in (5, 6, 7)], [True, False, False])
        for number in (6, 7):
            self.assertEqual(await post("lamp", lamp="light.own_oak", number=number, kind=None), 400)
        self.assertEqual(await post("lamp", lamp="light.own_oak", number=5, kind="lamp"), 200)
        hub.world.free_prefixes = ["spare"]
        self.assertEqual(await post("bridge", bridge="dev-own", actions="spare"), 400)
        self.assertEqual((hub.world.free_prefixes, "dev-own" in hub.world.prefix), (["spare"], False))

    async def test_beside_pairing_and_import(self):
        """It cannot pair, and its lights are saved lamps already: an import has nothing to give them."""
        hub = self.hub()
        view = hub.view()
        self.assertIn("dev-own", hub.world.bridges)
        self.assertNotIn("dev-own", [b["id"] for b in view["pair"]["bridges"]])
        self.assertEqual({i["id"]: i["network"] for i in view["lamps"] if i["network"]}, {"light.own_oak": "garden", "light.own_elm": "garden"})
        mesh = {"lights": [{"light_id": 5, "name": "Own oak"}, {"light_id": 7, "name": "Own elm"}]}
        self.assertEqual([m for m in importers.matches(hub.world, hub.store, mesh) if m["light"] in hub.world.bluetooth], [])

    async def test_starts_and_stops_with_the_add_on(self):
        hub = hubs.LiveHub(Store(), "ws://127.0.0.1:9/ws", "made-up-token")
        hub._run = lambda: asyncio.sleep(0)
        hub.bluetooth = mock.Mock(stop=mock.AsyncMock())
        await hub.start()
        hub.bluetooth.start.assert_called_once_with()
        hub.bluetooth.stop.assert_not_awaited()
        await hub.stop()
        hub.bluetooth.stop.assert_awaited_once_with()

    async def test_only_with_the_option(self):
        for options, loaded in (({}, False), ({"bluetooth": False}, False), ({"bluetooth": "yes"}, False), ({"bluetooth": True}, True)):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(start, "DATA", pathlib.Path(folder)), \
                    mock.patch.object(start.web, "run_app") as run, mock.patch("logging.basicConfig"), mock.patch.object(start, "drop_rights"), \
                    mock.patch.dict("os.environ", {"SUPERVISOR_TOKEN": "made-up-token"}):
                (pathlib.Path(folder) / "options.json").write_text(json.dumps(options), encoding="utf-8")
                start.main([])
            hub = run.call_args.args[0][HUB]
            self.assertEqual(hub.bluetooth is not None, loaded, options)
            if loaded:
                hub.networks = Networks()
                hub.networks.add("Garden", KEY, [SavedLamp(5, "Oak")])
                self.assertEqual([(i.key, i.number, i.name) for i in hub.bluetooth.source()], [(KEY, 5, "Oak")])

    def test_without_the_option_nothing_is_loaded(self):
        code = "import sys, lampui.__main__; print([m for m in ('dbus_fast', 'aiomqtt', 'paho', 'lampui.bluetooth') if m in sys.modules])"
        said = subprocess.run([sys.executable, "-c", code], cwd=HERE.parent.parent / "addon", capture_output=True, text=True, check=True, timeout=30)
        self.assertEqual(said.stdout.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
