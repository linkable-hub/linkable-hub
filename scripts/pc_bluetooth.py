#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zoft123
# SPDX-License-Identifier: GPL-3.0-or-later
"""Talk to BRMesh / FastCon lamps from a Windows PC's own Bluetooth adapter, without an ESP32.

  python scripts/pc_bluetooth.py ask 5 6            ask lamps 5 and 6 for their state
  python scripts/pc_bluetooth.py on 5               turn one lamp on (or: off 5)
  python scripts/pc_bluetooth.py color 5 255 0 0    red green blue, 0-255
  python scripts/pc_bluetooth.py white 5 255 0      warm cold, 0-255
  Add --brightness 1-127 to color and white.

The mesh key is read from --secrets secrets.yaml (fastcon_mesh_key or mesh_key) or from the environment variable
FASTCON_MESH_KEY. It is never printed. Only the lamps you name are addressed, and nothing stored in them is changed.

Needs Windows 10 or later, Python 3.10 or later and:
  pip install winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams
              winrt-Windows.Devices.Bluetooth winrt-Windows.Devices.Bluetooth.Advertisement

Tried with one Intel adapter, RGBCW lamps (type 43050) and, for `ask` only, RGBW lamps (type 43169).

Windows does not send the 3-byte flags field that phones put before the manufacturer data. The lamps then ignore the
frame, so three zero bytes go in front of it here, which puts it at the same place in the packet.
"""
import argparse
import collections
import os
import random
import re
import sys
import threading
import time

COMPANY_ID = 0xFFF0
HEADER_KEY = bytes.fromhex('5e367bc4')   # fixed, the same for every mesh
OLD_ADDRESS = bytes([0xC1, 0xC2, 0xC3])
WINDOWS_PADDING = bytes(3)


# --- frames (no Bluetooth needed) ---------------------------------------------------------------------------------

def _reverse8(b):
    return int(f'{b:08b}'[::-1], 2)


def _whiten(data, seed=0x25):
    s = [1] + [(seed >> i) & 1 for i in range(5, -1, -1)]
    out = bytearray()
    for c in data:
        a, b, d, e, f, g, h = s
        v8, v4, v, v0 = g ^ d, f ^ b, h ^ e, (h ^ e) ^ a
        out.append(c ^ ((v8 ^ h) << 7 | v0 << 6 | v4 << 5 | v8 << 4 | v << 3 | f << 2 | g << 1 | h))
        s = [v8 ^ h, v0, v4, v8, v8 ^ e, v0 ^ f, v4 ^ g]
    return bytes(out)


def _crc16(address, data):
    crc = 0xFFFF
    for b in [*reversed(address), *map(_reverse8, data)]:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return int(f'{crc:016b}'[::-1], 2) ^ 0xFFFF


def encrypt(kind, seq, key, payload):
    head = [(kind & 7) << 4 | 0x80, seq & 255, key[3]]   # 0x80: other lamps may pass it on
    head.append((sum(head) + sum(payload)) & 255)
    return bytes(a ^ b for a, b in zip(head, HEADER_KEY)) + bytes(v ^ key[i & 3] for i, v in enumerate(payload))


def command_frame(seq, key, command):
    """An on/off or state command (the older frame format)."""
    body = encrypt(5, seq, key, command + bytes(12 - len(command)))
    p = bytes(15) + bytes(map(_reverse8, [0x71, 0x0F, 0x55, *reversed(OLD_ADDRESS)])) + body
    return _whiten(p + _crc16(OLD_ADDRESS, body).to_bytes(2, 'little'))[15:]


def question_frame(seq, key, light_ids):
    """'What is your state?' (the newer frame format). A bitmap names the lamps, counted from the lowest ID."""
    first = min(light_ids)
    bitmap = bytearray(13)
    for i in light_ids:
        bitmap[(i - first) >> 3] |= 1 << ((i - first) & 7)
    return _whiten(bytes(15) + b'\xa5\x5a' + encrypt(5, seq, key, bytes([0, 0x40, 0, 0, first]) + bitmap))[15:]


def decode_reply(frame, key):
    """(light ID, state bytes) of a lamp's reply, or None for anything else."""
    if len(frame) != 24 or frame[:2] != b'\xa5\x5a':
        return None
    head = bytes(a ^ b for a, b in zip(frame[2:6], HEADER_KEY))
    p = bytes(v ^ key[i & 3] for i, v in enumerate(frame[6:]))
    size = p[2] >> 4
    if (sum(head[:3]) + sum(p)) & 255 != head[3] or (head[0] >> 4) & 7 != 4 or head[0] & 15 or 3 + size > len(p):
        return None
    return p[0], p[3:3 + size]


def describe(state):
    if len(state) < 6:
        return f'unexpected reply of {len(state)} bytes: {state.hex(" ")}'
    bri, blue, red, green, warm, cold = state[:6]
    return (f'{"on " if bri else "off"} brightness {bri}/127, red {red} green {green} blue {blue}, warm {warm} '
            f'cold {cold}   [{state.hex(" ")}]')


# --- Windows Bluetooth --------------------------------------------------------------------------------------------

class Radio:
    def __init__(self, key):
        try:
            from winrt.windows.devices.bluetooth import advertisement
            from winrt.windows.storage.streams import DataWriter
        except ImportError:
            raise SystemExit('error: needs Windows and the winrt packages; see the top of this file') from None
        self.ble, self.writer, self.key = advertisement, DataWriter, key
        self.seq, self.errors = random.randrange(1, 255), collections.Counter()
        self.replies, self.lock = collections.defaultdict(list), threading.Lock()
        self.watcher = advertisement.BluetoothLEAdvertisementWatcher()
        self.watcher.scanning_mode = advertisement.BluetoothLEScanningMode.PASSIVE
        self.watcher.add_received(self._received)

    def _received(self, _, event):
        for m in event.advertisement.manufacturer_data:
            reply = decode_reply(bytes(m.data), self.key) if m.company_id == COMPANY_ID else None
            if reply:
                with self.lock:
                    self.replies[reply[0]].append(reply[1])

    def send(self, frame, seconds):
        w = self.writer()
        w.write_bytes(WINDOWS_PADDING + frame)
        data = self.ble.BluetoothLEManufacturerData()
        data.company_id, data.data = COMPANY_ID, w.detach_buffer()
        ad = self.ble.BluetoothLEAdvertisement()
        ad.manufacturer_data.append(data)
        p = self.ble.BluetoothLEAdvertisementPublisher(ad)
        p.add_status_changed(lambda _, e: self.errors.update([int(e.error)] if int(e.error) else []))
        p.start()
        time.sleep(seconds)
        p.stop()
        time.sleep(0.1)

    def _next(self):
        self.seq = self.seq % 254 + 1
        return self.seq

    def command(self, command, times=3):
        for _ in range(times):
            self.send(command_frame(self._next(), self.key, command), 0.7)

    def ask(self, light_ids, rounds):
        """Ask until every lamp answered, at most `rounds` times."""
        with self.lock:
            self.replies.clear()
        self.watcher.start()
        try:
            for _ in range(rounds):
                self.send(question_frame(self._next(), self.key, light_ids), 0.8)
                with self.lock:
                    if all(self.replies.get(i) for i in light_ids):
                        break
            time.sleep(0.5)
        finally:
            self.watcher.stop()
        with self.lock:
            return {i: list(self.replies.get(i, [])) for i in light_ids}


# --- command line -------------------------------------------------------------------------------------------------

def read_key(path):
    text = os.environ.get('FASTCON_MESH_KEY', '')
    if path:
        try:
            with open(path, encoding='utf-8') as f:
                lines = f.read()
        except (OSError, UnicodeDecodeError):
            raise SystemExit('error: cannot read the secrets file') from None
        found = {k: v for k, v in re.findall(r'^(fastcon_mesh_key|mesh_key)\s*:\s*["\']?([^"\'#\s]*)', lines, re.M)}
        text = found.get('fastcon_mesh_key') or found.get('mesh_key') or ''
    if not re.fullmatch(r'[0-9a-fA-F]{8}', text):
        raise SystemExit('error: no mesh key of 8 hex digits; use --secrets or FASTCON_MESH_KEY')
    return bytes.fromhex(text)


def number(low, high):
    def check(text):
        value = int(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'must be {low} to {high}')
        return value
    return check


def main(argv=None):
    ap = argparse.ArgumentParser(description='Control and read BRMesh lamps with this PC\'s Bluetooth adapter.')
    ap.add_argument('--secrets', metavar='PATH', help='secrets.yaml that holds the mesh key')
    ap.add_argument('--rounds', type=number(1, 60), default=12, help='how often to ask at most (default 12)')
    sub = ap.add_subparsers(dest='action', required=True)
    lamp = number(1, 255)
    sub.add_parser('ask').add_argument('light_id', type=lamp, nargs='+')
    for name in ('on', 'off'):
        sub.add_parser(name).add_argument('light_id', type=lamp)
    for name, channels in (('color', ('red', 'green', 'blue')), ('white', ('warm', 'cold'))):
        p = sub.add_parser(name)
        p.add_argument('light_id', type=lamp)
        for c in channels:
            p.add_argument(c, type=number(0, 255))
        p.add_argument('--brightness', type=number(1, 127), default=127)
    a = ap.parse_args(argv)
    ids = sorted(set(a.light_id)) if a.action == 'ask' else [a.light_id]
    if ids[-1] - ids[0] > 103:
        ap.error('one question reaches light IDs up to 103 above the lowest')

    radio = Radio(read_key(a.secrets))
    if a.action != 'ask':
        radio.command(bytes([0x22, ids[0], 0 if a.action == 'off' else 0x80]), 2 if a.action in ('color', 'white') else 3)
    if a.action in ('color', 'white'):
        channels = [a.blue, a.red, a.green, 0, 0] if a.action == 'color' else [0, 0, 0, a.warm, a.cold]
        radio.command(bytes([0x72, ids[0], 0x80 | a.brightness, *channels]))
    if a.action != 'ask':
        time.sleep(1.5)
    answers = radio.ask(ids, a.rounds)
    for i, states in answers.items():
        print(f'lamp {i}: {describe(states[-1]) if states else "no answer (off at the wall, too far away, or missed it)"}')
    if radio.errors:
        print(f'warning: Windows reported Bluetooth errors {dict(radio.errors)}', file=sys.stderr)
    return 0 if all(answers.values()) else 1


if __name__ == '__main__':
    sys.exit(main())
