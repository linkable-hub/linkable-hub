#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zoft123
# SPDX-License-Identifier: GPL-3.0-or-later
"""scripts/pc_bluetooth.py: frames compared with the firmware's (argument: the program built from frames.cpp), reading
replies, the key and the command line. Random made-up keys, no Bluetooth."""
import contextlib
import io
import os
import random
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import pc_bluetooth as pc  # noqa: E402

fails = 0
rnd = random.Random(20261229)


def check(name, cond):
    global fails
    print(('ok   ' if cond else 'FAIL ') + name)
    fails += not cond


def firmware(jobs, high=0):
    text = ''.join(f'{kind} {t} {high} {seq} {key.hex()} {payload.hex()}\n' for kind, t, seq, key, payload in jobs)
    out = subprocess.run([sys.argv[1]], input=text, capture_output=True, text=True, timeout=60, check=True).stdout
    return [bytes.fromhex(line) for line in out.split()]


def refused(call, *args, code=None):
    """True if it exits with a message and without a traceback; `code`: only with this exit code."""
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            call(*args)
    except SystemExit as e:
        return e.code == code if code else e.code not in (0, None)
    return False


jobs, mine = [], []
for _ in range(500):
    key, seq, command = rnd.randbytes(4), rnd.randrange(1, 255), rnd.randbytes(rnd.randint(3, 12))
    jobs.append(('short', 5, seq, key, command.ljust(12, b'\0')))
    mine.append(pc.command_frame(seq, key, command))
theirs = firmware(jobs)
check('500 command frames are the firmware\'s', len(theirs) == 500 and theirs == mine)

jobs, mine = [], []
for _ in range(500):
    key, seq, first = rnd.randbytes(4), rnd.randrange(1, 255), rnd.randint(1, 255)
    ids = {first, *(rnd.randint(first, min(255, first + 103)) for _ in range(rnd.randint(0, 20)))}
    bitmap = sum(1 << (i - first) for i in ids).to_bytes(13, 'little')
    jobs.append(('long', 5, seq, key, bytes([0, 0x40, 0, 0, first]) + bitmap))
    mine.append(pc.question_frame(seq, key, list(ids)))
theirs = firmware(jobs)
check('500 questions are the firmware\'s', len(theirs) == 500 and theirs == mine)

key, state = bytes.fromhex('1234abcd'), bytes.fromhex('28000000ff00')
reply = b'\xa5\x5a' + firmware([('body', 4, 7, key, bytes([19, 0, 0x60]) + state + bytes(9))])[0]
check('a reply is read', pc.decode_reply(reply, key) == (19, state))
check('a reply for another key is ignored', pc.decode_reply(reply, bytes.fromhex('1234abce')) is None)
check('any changed byte is noticed', all(
    pc.decode_reply(reply[:i] + bytes([reply[i] ^ 1]) + reply[i + 1:], key) is None for i in range(len(reply))))
check('cut off, too long and empty frames are ignored', all(
    pc.decode_reply(f, key) is None for f in (reply[:-1], reply + b'\0', b'')))
check('a question is not taken for a reply', pc.decode_reply(
    b'\xa5\x5a' + firmware([('body', 5, 7, key, bytes([19, 0, 0x60]) + state + bytes(9))])[0], key) is None)
far = b'\xa5\x5a' + firmware([('body', 4, 7, key, bytes([19, 0, 0x60]) + state + bytes(9))], high=1)[0]
check('a reply of lamp 275 is not taken for lamp 19', pc.decode_reply(far, key) is None)
check('the state in words', pc.describe(state).startswith('on  brightness 40/127, red 0 green 0 blue 0, warm 255 cold 0 ')
      and pc.describe(bytes([0]) + state[1:]).startswith('off ') and 'unexpected' in pc.describe(b'\1'))

with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, 'secrets.yaml')

    def key_from(text):
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return pc.read_key(path)
    os.environ.pop('FASTCON_MESH_KEY', None)
    check('key from secrets.yaml, quoted or not', key_from('wifi_ssid: "x"\nfastcon_mesh_key: "1234abcd"  # mine\n') == key
          and key_from("mesh_key: 1234ABCD\n") == key)
    check('fastcon_mesh_key comes first', key_from('mesh_key: "00000001"\nfastcon_mesh_key: "1234abcd"\n') == key)
    check('no key or a bad one is refused', refused(key_from, 'a: 1\n') and refused(key_from, 'mesh_key: "123"\n')
          and refused(pc.read_key, None) and refused(pc.read_key, os.path.join(d, 'none')))
    os.environ['FASTCON_MESH_KEY'] = '1234abcd'
    check('key from the environment', pc.read_key(None) == key)

# Exit code 2 is the command line's own; a missing Bluetooth package ends with 1.
check('values out of range are refused before anything is sent', all(refused(pc.main, a.split(), code=2) for a in (
    'on 0', 'on 256', 'white 5 256 0', 'color 5 0 0 -1', 'white 5 1 1 --brightness 0', 'white 5 1 1 --brightness 128',
    'ask', 'ask 1 105')))


class FakeRadio(pc.Radio):
    """Keeps the frames instead of sending them; every lamp answers."""
    def __init__(self, key):
        self.key, self.seq, self.errors, self.sent = key, 10, {}, []
        radios.append(self)

    def send(self, frame, seconds):
        self.sent.append(frame)

    def ask(self, light_ids, rounds):
        return {i: [state] for i in light_ids}


radios, pc.Radio, pc.time.sleep = [], FakeRadio, lambda seconds: None
for line, commands in (
        ('on 5', ['220580'] * 3),
        ('off 5', ['220500'] * 3),
        ('color 5 1 2 3', ['220580'] * 2 + ['7205ff0301020000'] * 3),   # brightness, blue, red, green, warm, cold
        ('white 5 1 2 --brightness 40', ['220580'] * 2 + ['7205a80000000102'] * 3)):
    with contextlib.redirect_stdout(io.StringIO()):
        code = pc.main(line.split())
    check(f'"{line}" sends the right bytes', code == 0 and radios[-1].sent == firmware(
        [('short', 5, 11 + n, key, bytes.fromhex(c).ljust(12, b'\0')) for n, c in enumerate(commands)]))
sys.exit(1 if fails else 0)
