#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Test a bridge on your own FastCon / BRMesh lamps and write a report (docs/TESTING_ON_LAMPS.md).

  scripts/lamp_test.py --lamp 5=light.garden --log-command "esphome logs my-bridge.yaml" --check
  scripts/lamp_test.py --lamp 5=light.garden --log-command "esphome logs my-bridge.yaml" --tests colors
  scripts/lamp_test.py --check-report report.md

It talks to Home Assistant's REST API and reads the bridge's log through the command you give. HA_URL holds the address
of Home Assistant. The access token comes from HA_TOKEN or from a file you name (--token-file); it is never printed.

Tests (--tests, separated by commas):
  colors   sends colors and asks the lamp what it shows
  restart  restarts the bridge, then sends one new color as the first command (needs --restart-button)
  forward  do lamps pass on questions, and do they stop when told not to (needs `echo_watch: true` on the bridge)
  compare  only asks, changes nothing: answers, answer time and signal, for one bridge or, with --link-entity, for one
           bridge against two linked ones

The script never flashes a bridge, never addresses "all lamps", and can send only the actions listed in ACTIONS below.
Exit status: 0 done; 1 stopped early, a lamp is not known to be as before, or a report has a problem; 2 wrong use or no yes.
Linux and macOS only.
"""
import argparse
import contextlib
import functools
import http.client
import json
import os
import re
import shlex
import signal
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_secrets  # noqa: E402

TESTS = ('colors', 'restart', 'forward', 'compare')
# Everything this script may ask of the bridge. None of these changes a setting stored in a lamp.
ACTIONS = {'fastcon_lamp_set', 'fastcon_lamp_raw', 'fastcon_query_state', 'fastcon_echo_probe', 'fastcon_link_stats',
           'fastcon_link_stats_reset', 'fastcon_lamp_report', 'bridge_link_query'}
COLORS = {'red': (255, 0, 0), 'green': (0, 255, 0), 'blue': (0, 0, 255), 'yellow': (255, 255, 0)}
BRIGHTNESS = 100      # of 255: bright enough to see, not glaring
MAX_LAMPS = 8
TO_FILL_IN = '(fill in: what did you see the lamps do?)'

SCALE = 1.0           # the tests run faster; there is no option for it, because it also sets the pace of color changes
SETTLE = 3.5          # after a command: an answer in the first 3 s may be from before it. Also keeps colors slow
ANSWER_WAIT = 6       # one question: the bridge listens 4 s and asks up to twice more by itself
TRIES = 4             # questions before "no answer" (colors, restart)
PROBE_LISTEN = 12     # the bridge sums up a probe after about 10 s
BACK_WAIT = 120       # a restarted bridge must be back by then
HANDS_WAIT = 900      # somebody walks to a bridge and unplugs it or plugs it in
LINK_WAIT = 300       # the two bridges find each other again
CLEAR = 5             # forward: probes with a result, each way, before anything is concluded


class Stop(Exception):
    """Ends the run. Lamps are still put back if the bridge can be reached."""


class HaError(Exception):
    pass


def pause(seconds):
    time.sleep(seconds * SCALE)


def wait_for(check, seconds, step=0.2):
    end = time.monotonic() + seconds * SCALE
    while True:
        value = check()
        if value or time.monotonic() >= end:
            return value
        pause(step)


def say(text):
    # The terminal may be gone, or this runs in a signal handler in the middle of another print. Lamps matter more.
    with contextlib.suppress(OSError, ValueError, RuntimeError):
        print(text, file=sys.stderr, flush=True)


# --- Home Assistant ---

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # urllib would send the token along to the new address


class HomeAssistant:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip('/'), token
        self.opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))

    def request(self, path, body=None):
        req = urllib.request.Request(f'{self.url}/api/{path}', None if body is None else json.dumps(body).encode(),
                                     {'Authorization': 'Bearer ' + self.token, 'Content-Type': 'application/json'})
        # Messages hold no address and no answer text: people paste them.
        try:
            with self.opener.open(req, timeout=15) as r:
                return r.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            hint = {401: ' (is the token right?)', 404: ' (no such entity or action?)'}.get(e.code, '')
            raise HaError(f'Home Assistant answered {e.code}{hint}') from None
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise HaError(f'Home Assistant could not be reached ({type(e).__name__})') from None

    def get(self, path):
        try:
            return json.loads(self.request(path))
        except json.JSONDecodeError:
            raise HaError('the answer was not from Home Assistant\'s API') from None

    def state(self, entity):
        return self.get('states/' + entity)

    def call(self, domain, service, data):
        self.request(f'services/{domain}/{service}', data)

    def bridge_actions(self):
        for d in self.get('services'):
            if d['domain'] == 'esphome':
                return set(d['services'])
        return set()

    def render(self, *templates):
        """What Home Assistant makes of each template. Needs the token of an administrator."""
        return self.request('template', {'template': '|'.join('{{ %s }}' % t for t in templates)}).split('|')

    def version(self, entity):
        """(ESPHome version, board) as Home Assistant knows them, '' if not."""
        try:
            version, board = self.render(f"device_attr('{entity}','sw_version')", f"device_attr('{entity}','model')")
        except (HaError, ValueError):
            return '', ''
        m = re.match(r'\d{4}\.\d+\.\w+', version)
        return (m[0] if m else ''), (board if re.fullmatch(r'[\w .+-]{2,40}', board) and board != 'None' else '')

    def listen(self, event):
        """A list that fills with the data of these events while the script runs."""
        req = urllib.request.Request(f'{self.url}/api/stream?restrict={event}', None, {'Authorization': 'Bearer ' + self.token})
        found, ready = [], threading.Event()

        def read():
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError, http.client.HTTPException), \
                    self.opener.open(req, timeout=15) as stream:
                for line in stream:
                    if line.startswith(b'data: {'):
                        found.append(json.loads(line[6:])['data'])
                    ready.set()   # the first line is a ping: from here on nothing is missed
            ready.set()
        threading.Thread(target=read, daemon=True).start()
        ready.wait(15)
        return found


# --- the bridge's log ---

ANSI = re.compile(r'\x1b\[[0-9;]*m')
PATTERNS = (
    ('reply', re.compile(r'\bREPLY light=(\d+) kvno=(\d+) check=sum kind=0 \([^)]*\) data=((?:[0-9a-f]{2} ?){6}) *hdr')),
    ('query', re.compile(r'\bQUERY seq=\d+ lights=([\d,]+)\S* .*on air')),
    ('echo', re.compile(r'\bECHO-SUM light=(\d+) .*\bfwd=(\d) .*\bcopies=(\d+)(.*)')),
    ('echo_refused', re.compile(r'\becho_probe refused: (echo_watch is off)?')),
    ('link', re.compile(r'\bLINK light=(\d+) .*?\brssi=(?:(-?\d+)/(-?\d+)/(-?\d+)|-) ')),
    ('second_query', re.compile(r'\]: query [0-9a-f]{8} \(light \d+\): (\w+)')),
    ('second_reply', re.compile(r'\bReply from light (\d+), kind 0, (-?\d+) dBm, strong')),
)


class Log:
    """Runs the log command and keeps only the few values the tests need. Raw lines can hold Wi-Fi names and addresses, so
    they are never stored or shown."""

    def __init__(self, command):
        self.argv, self.proc, self.found, self.count = shlex.split(command), None, [], 0
        self.lock = threading.Lock()

    def start(self):
        self.stop()
        self.count = 0
        try:
            # Its own session, so that Ctrl-C reaches this script first and the lamps are put back.
            env = {**{k: v for k, v in os.environ.items() if k != 'HA_TOKEN'}, 'PYTHONUNBUFFERED': '1'}
            self.proc = subprocess.Popen(self.argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env,
                                         stdin=subprocess.DEVNULL, errors='replace', start_new_session=True)
        except OSError as e:
            raise Stop(f'the log command could not be started ({type(e).__name__})') from None
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        if not wait_for(lambda: self.count or self.proc.poll() is not None, 40) or self.proc.poll() is not None:
            raise Stop('the log command gave nothing or ended. Run it by hand and see what it says')
        pause(3)  # the connection to the bridge

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def _read(self, proc):
        for raw in proc.stdout:
            line = ANSI.sub('', raw)
            now = time.monotonic()
            for kind, pattern in PATTERNS:
                m = pattern.search(line)
                if m:
                    with self.lock:
                        self.found.append((now, kind, m.groups()))
                    break
            self.count += 1

    def since(self, t, kind, light=None):
        """[(time, values)] of this kind since t, of one lamp if `light` is given."""
        with self.lock:
            hits = [(w, v) for w, k, v in self.found if w >= t and k == kind]
        if light is None:
            return hits
        return [(w, v) for w, v in hits if str(light) in (v[0] or '').split(',')]

    def stop(self):
        if self.proc is None:
            return
        for sig in (signal.SIGTERM, signal.SIGKILL):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.proc.pid, sig)
            try:
                self.proc.wait(5)
                break
            except subprocess.TimeoutExpired:
                continue
        self.proc = None


# --- what a lamp says ---

class Reading:
    """A state answer: brightness on the lamp's 0..127 scale (0 = off), blue, red, green, warm, cold."""

    def __init__(self, values):
        self.key = int(values[1])
        self.level, self.blue, self.red, self.green, self.warm, self.cold = bytes.fromhex(values[2])
        self.rgb = (self.red, self.green, self.blue)

    @property
    def shows(self):
        """'off', the name of one of our colors, or '#rrggbb' ('white' if no color is lit)."""
        if self.level == 0:
            return 'off'
        for name, rgb in COLORS.items():
            if all(abs(a - b) <= 4 for a, b in zip(rgb, self.rgb)):
                return name
        return '#%02x%02x%02x' % self.rgb if any(self.rgb) else 'white'

    def same_light(self, other):
        if not self.level or not other.level:
            return self.level == other.level
        # Both whites count: warm and cold white look different. An RGBW lamp reports the same pair for any white.
        return abs(self.level - other.level) <= 2 and all(
            abs(a - b) <= 4 for a, b in zip((*self.rgb, self.warm, self.cold), (*other.rgb, other.warm, other.cold)))


class Lamp:
    def __init__(self, light, entity):
        self.light, self.entity = light, entity
        self.before = self.entity_before = None  # the lamp's own answer, and Home Assistant's state
        self.may_show = set()                    # what it can be showing now, as far as we know
        self.touched = False
        self.restored = 'not needed'

    def touch(self):
        """Before the first command that changes it: until it is put back and checked, it is not."""
        self.touched, self.restored = True, 'NO'


def pick_color(may_show, turn):
    """A color the lamp can't be showing already, or it would seem to have taken a command that it missed."""
    names = list(COLORS)
    names = names[turn % len(names):] + names[:turn % len(names)]
    return next((n for n in names if n not in may_show), None)


class Bridge:
    def __init__(self, ha, log, device, lamps):
        self.ha, self.log, self.device, self.lamps = ha, log, device, lamps
        self.need_log, self.unplugged = True, False

    def act(self, action, data):
        if action not in ACTIONS or not data.get('light_ids', [1]):   # an empty list means every lamp
            raise Stop('the script tried an action that is not allowed')
        self.log_must_run()
        self.ha.call('esphome', f'{self.device}_{action}', data)

    def online(self):
        try:
            return self.ha.state(self.lamps[0].entity)['state'] != 'unavailable'
        except HaError:
            return False

    def log_must_run(self):
        if self.need_log and not self.log.running():
            raise Stop('the log command ended, so nothing can be read back any more')

    def must_be_online(self):
        self.log_must_run()
        if not self.online():
            raise Stop('the bridge or Home Assistant is offline')

    def set(self, light, on, brightness=-1, rgb=(-1, -1, -1), white=(-1, -1)):
        self.act('fastcon_lamp_set', {'light_ids': [light], 'on': on, 'brightness': brightness, 'red': rgb[0],
                                      'green': rgb[1], 'blue': rgb[2], 'warm': white[0], 'cold': white[1]})

    def ask(self, light):
        """(Reading or None, was the question sent at all)"""
        asked = False
        for _ in range(TRIES):
            t = time.monotonic()
            self.act('fastcon_query_state', {'light_ids': [light], 'kind': 0})
            hit = wait_for(lambda: self.log.since(t, 'reply', light), ANSWER_WAIT)
            asked = asked or bool(hit or self.log.since(t, 'query', light))
            if hit:
                return Reading(hit[-1][1]), True
        self.must_be_online()
        return None, asked


def judge(lamp, wanted, reading, asked):
    """Result of a color command, kept apart: taken, other color, no answer, not asked, unproven."""
    possible = set(lamp.may_show)
    if reading is None:
        lamp.may_show = possible | {wanted}
        return 'no answer' if asked else 'not asked'
    lamp.may_show = {reading.shows}
    if reading.shows != wanted:
        return 'other color'
    return 'unproven' if wanted in possible else 'taken'


# --- the tests ---

def table(head, rows):
    return ['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)] + \
        ['| ' + ' | '.join(str(c) for c in r) + ' |' for r in rows]


RESULTS = ('taken', 'other color', 'no answer', 'not asked', 'unproven')
EXPLAIN = ('"Other color": it answered, but shows something else. "Not asked": no question to the lamp was seen in the '
           'log, so this says nothing about the lamp. "Unproven": it may have shown that color already.')


def count_rows(results):
    return [[f'lamp {light}', len(got)] + [got.count(r) for r in RESULTS] for light, got in results.items()]


def test_colors(bridge, args, report):
    results = {lamp.light: [] for lamp in bridge.lamps}
    report.append(['Colors sent and read back',
                   lambda: table(('Lamp', 'Colors sent', *RESULTS), count_rows(results)) + ['', EXPLAIN]])
    for turn in range(args.rounds):
        for lamp in bridge.lamps:
            color = pick_color(lamp.may_show, turn) or list(COLORS)[turn % len(COLORS)]
            lamp.touch()
            bridge.set(lamp.light, True, BRIGHTNESS, COLORS[color], (0, 0))
            pause(SETTLE)
            reading, asked = bridge.ask(lamp.light)
            result = judge(lamp, color, reading, asked)
            results[lamp.light].append(result)
            say(f'  lamp {lamp.light}: {color}: {result}' + (f' ({reading.shows})' if result == 'other color' else ''))


def restart(bridge, args):
    entity = bridge.lamps[0].entity
    before = bridge.ha.state(entity)
    pressed = time.monotonic()
    bridge.ha.call('button', 'press', {'entity_id': args.restart_button})
    gone = []

    def back():
        try:
            now = bridge.ha.state(entity)
        except HaError:
            return False
        if now['state'] == 'unavailable':
            gone.append(True)
            return False
        # last_changed also shows a short absence between two looks.
        return bool(gone) or now.get('last_changed') != before.get('last_changed')

    if not wait_for(back, BACK_WAIT, 0.3):
        if gone:
            raise Stop('the bridge did not come back after the restart. Look at it before you go on')
        raise Stop('no restart was seen after pressing the button. Is it the restart button of this bridge?')
    return time.monotonic() - pressed


def test_restart(bridge, args, report):
    results = {lamp.light: [] for lamp in bridge.lamps}
    old = {lamp.light: 0 for lamp in bridge.lamps}
    skipped = {lamp.light: 0 for lamp in bridge.lamps}

    def lines():
        rows = [r + [old[k], skipped[k]] for r, k in zip(count_rows(results), results)]
        return table(('Lamp', 'Restarts', *RESULTS, 'of "other color": still the old one', 'left out'), rows) + [
            '', 'After each restart one new color was the first command. "Left out": no answer before the restart, so '
            'the bridge was not restarted. ' + EXPLAIN]
    report.append(['First command after a restart', lines])
    for turn in range(args.restarts):
        for lamp in bridge.lamps:   # one lamp per restart: only one command can be the first
            reading, _ = bridge.ask(lamp.light)
            if reading is not None and reading.level == 0:
                lamp.touch()
                bridge.set(lamp.light, True, BRIGHTNESS, COLORS[list(COLORS)[turn % len(COLORS)]], (0, 0))
                pause(SETTLE)
                reading, _ = bridge.ask(lamp.light)
            if reading is None or reading.level == 0:
                skipped[lamp.light] += 1
                say(f'  lamp {lamp.light}: no usable answer before the restart, so no restart')
                continue
            shown = reading.shows
            lamp.may_show = {shown}
            color = pick_color(lamp.may_show, turn + 1)
            say(f'  lamp {lamp.light} shows {shown}: restarting the bridge, then {color}')
            bridge.log.stop()   # its connection would only have to time out
            bridge.need_log = False
            restart(bridge, args)
            r, g, b = COLORS[color]
            data = '%02x%02x%02x%02x0000' % (0x80 | round(BRIGHTNESS * 127 / 255), b, r, g)
            lamp.touch()

            def send():   # Home Assistant knows the bridge's actions again a moment after its entities
                try:
                    bridge.act('fastcon_lamp_raw', {'light_ids': [lamp.light], 'data_hex': data, 'power_on': False})
                    return True
                except HaError:
                    return False
            if not wait_for(send, 20, 0.5):
                raise Stop('the bridge came back but took no command')
            bridge.log.start()
            bridge.need_log = True
            pause(SETTLE)
            reading, asked = bridge.ask(lamp.light)
            result = judge(lamp, color, reading, asked)
            results[lamp.light].append(result)
            old[lamp.light] += result == 'other color' and reading.shows == shown
            say(f'  lamp {lamp.light}: {color}: {result}')


def forward_verdict(seen):
    with_flag, without = ([c for c in seen[f] if c is not None] for f in (1, 0))
    if min(len(with_flag), len(without)) < CLEAR:
        return f'Too few to tell: it takes at least {CLEAR} probes with a result each way.'
    on, off = sum(map(bool, with_flag)), sum(map(bool, without))
    if not on and not off:
        return 'Nothing proven: no copy was heard even when passing on was allowed.'
    if on >= 0.8 * len(with_flag) and not off:
        return 'The lamps in range passed probes on when allowed, and none was heard when not.'
    if off >= 0.8 * len(without):
        return 'Copies were heard although the flag said "don\'t pass on".'
    return 'Too few to tell: there is no clear difference between the two.'


def test_forward(bridge, args, report):
    seen = {1: [], 0: []}   # per probe: copies, or None if the bridge gave no usable sum

    def lines():
        rows = [('allowed' if f else 'not allowed', len(v), sum(bool(c) for c in v), sum(c or 0 for c in v),
                 sum(c is None for c in v)) for f, v in seen.items()]
        return table(('Passing on', 'Probes', 'heard again', 'copies', 'no result'), rows) + ['', forward_verdict(seen)]

    key = next((lamp.before.key for lamp in bridge.lamps if lamp.before), None)
    if key is None:
        return 'forward: the key number is not known, because no lamp answered'
    for i in range(args.probes * 2):
        flag = 1 - i % 2   # in turns, so that a change in the surroundings hits both
        t = time.monotonic()
        bridge.act('fastcon_echo_probe', {'light_ids': [args.unused_id], 'kvno': key, 'forward': bool(flag),
                                          'listen_seconds': PROBE_LISTEN})
        pause(2)
        refused = bridge.log.since(t, 'echo_refused')
        if refused:
            return 'forward: `echo_watch` is off on the bridge' if refused[0][1][0] else 'forward: the bridge refused the probe'
        if not i:
            report.append(['Forward flag', lines])
        pause(PROBE_LISTEN)
        sums = [v for _, v in bridge.log.since(t, 'echo', args.unused_id) if int(v[1]) == flag]
        copies = sum(int(v[2]) for v in sums)
        # "listen_ended=1": later copies were not looked for, so 0 proves nothing.
        seen[flag].append(copies if copies or any('listen_ended' not in v[3] for v in sums) else None)
        say(f'  passing on {"allowed" if flag else "not allowed"}: {copies} copies'
            + (' (no result)' if seen[flag][-1] is None else ''))
    bridge.must_be_online()
    return None


# --- one bridge against two linked ones ---

ONE, TWO = 'one bridge', 'two linked'


class Question:
    def __init__(self, setup, outcome, seconds=None, heard=(False, False), signal2=None):
        self.setup, self.outcome, self.seconds, self.heard, self.signal2 = setup, outcome, seconds, heard, signal2


def ask_setup(bridge, args, light, setup):
    two = setup == TWO

    def offline():
        try:
            return not bridge.online() or (two and bridge.ha.state(args.link_entity)['state'] != 'on')
        except HaError:
            return True
    if offline():
        return Question(setup, 'offline')
    t = time.monotonic()
    try:
        bridge.act('fastcon_query_state', {'light_ids': [light], 'kind': 0})
        if two:
            bridge.act('bridge_link_query', {'light_ids': [light]})
    except HaError:
        return Question(setup, 'offline' if offline() else 'not asked')
    pause(ANSWER_WAIT)   # always the whole time, or the slower bridge would seem to hear less
    bridge.log_must_run()
    first = bridge.log.since(t, 'reply', light)
    second = bridge.log.since(t, 'second_reply', light) if two else []
    asked = bridge.log.since(t, 'query', light) and (
        not two or any(v[0] == 'accepted' for _, v in bridge.log.since(t, 'second_query')))
    if offline():
        return Question(setup, 'offline')
    if not asked:   # with two bridges both must have taken the question; one alone is the other setup
        return Question(setup, 'not asked')
    times = [w for w, _ in first + second]
    signals = [int(v[1]) for _, v in second if int(v[1])]
    return Question(setup, 'answer' if times else 'no answer', min(times) - t if times else None,
                    (bool(first), bool(second)), signals)


def compare_lines(got, signal1):
    rows, heard = [], []
    for light, questions in got.items():
        for setup in dict.fromkeys(q.setup for q in questions):
            mine = [q for q in questions if q.setup == setup]
            n = {o: sum(q.outcome == o for q in mine) for o in ('answer', 'no answer', 'not asked', 'offline')}
            asked = n['answer'] + n['no answer']
            times = [q.seconds for q in mine if q.seconds is not None]
            rows.append([f'lamp {light}', setup, f'{n["answer"]} of {asked}',
                         f'{statistics.median(times):.1f} s' if times else '-', f'{max(times):.1f} s' if times else '-',
                         n['no answer'], n['not asked'], n['offline']])
            valid = [q for q in mine if q.outcome in ('answer', 'no answer')]
            heard.append([f'lamp {light}', setup, f'{sum(q.heard[0] for q in valid)} of {asked}',
                          f'{sum(q.heard[1] for q in valid)} of {asked}' if setup == TWO else '-'])
    out = table(('Lamp', 'Setup', 'Answers heard', 'Time (median)', 'Time (slowest)', 'no answer', 'not asked',
                 'bridge offline'), rows)
    if any(h[3] != '-' for h in heard):
        out += ['', 'Which bridge heard an answer:', ''] + table(('Lamp', 'Setup', 'bridge 1', 'bridge 2'), heard)
    signals = []
    for light, questions in got.items():
        second = [s for q in questions for s in q.signal2 or []]
        signals.append([f'lamp {light}', '{}/{}/{}'.format(*signal1[light]) if light in signal1 else 'not known',
                        f'{min(second)}/{round(statistics.mean(second))}/{max(second)}' if second else '-'])
    return out + ['', 'Signal of the answers in dBm (weakest/average/strongest; closer to 0 is stronger):', ''] + \
        table(('Lamp', 'at bridge 1', 'at bridge 2'), signals) + [
            '', '"x of N": N is the questions that every bridge of the setup accepted. An accepted question can still get lost on '
            'air. Small differences can be chance: 9 of 10 against 10 of 10 says nothing. With two bridges a lamp is also '
            'asked twice.']


def compare_phase(bridge, args, report, title, setups):
    got, signal1 = {lamp.light: [] for lamp in bridge.lamps}, {}
    report.append([title, lambda: compare_lines(got, signal1)])
    bridge.act('fastcon_link_stats_reset', {})
    for turn in range(args.questions):
        for lamp in bridge.lamps:
            for setup in setups if turn % 2 == 0 else setups[::-1]:
                q = ask_setup(bridge, args, lamp.light, setup)
                got[lamp.light].append(q)
                say(f'  lamp {lamp.light}, {setup}: {q.outcome}'
                    + (f', {q.seconds:.1f} s' if q.seconds is not None else ''))
                pause(SETTLE)   # late answers must not count for the next question
    t = time.monotonic()
    with contextlib.suppress(HaError):
        bridge.act('fastcon_link_stats', {'light_ids': [lamp.light for lamp in bridge.lamps]})
        wait_for(lambda: len(bridge.log.since(t, 'link')) >= len(bridge.lamps), 5)
        for _, v in bridge.log.since(t, 'link'):
            if int(v[0]) in got and v[1]:
                signal1[int(v[0])] = v[1:]


def test_compare(bridge, args, report):
    if not args.link_entity:
        compare_phase(bridge, args, report, 'Answers and signal, one bridge', [ONE])
        return
    def link(want, limit):
        def look():
            with contextlib.suppress(HaError):   # a hiccup in a long wait
                return bridge.ha.state(args.link_entity)['state'] == want
        return wait_for(look, limit, 1)
    if bridge.ha.state(args.link_entity)['state'] != 'on':
        raise Stop('the two bridges are not linked right now')
    compare_phase(bridge, args, report, 'One bridge against two linked', [ONE, TWO])
    if args.dropout in ('second', 'both'):
        say('>>> Unplug the SECOND bridge now. The link shows as down after about 45 seconds; then I go on.')
        if not link('off', HANDS_WAIT):
            raise Stop('the link did not go down, so the part without the second bridge was not measured')
        compare_phase(bridge, args, report, 'Second bridge unplugged', [ONE])
        say('>>> Plug the second bridge in again. I go on once the two are linked.')
        if not link('on', HANDS_WAIT):
            raise Stop('the link did not come back after the second bridge was plugged in')
        compare_phase(bridge, args, report, 'Second bridge plugged in again', [ONE, TWO])
    if args.dropout in ('first', 'both'):
        drop_first(bridge, args, report)
        compare_phase(bridge, args, report, 'First bridge plugged in again', [ONE, TWO])


def drop_first(bridge, args, report):
    """The first bridge is the only one Home Assistant talks to: while it is away nothing works. So what counts is how long it
    takes until everything is back."""
    entity, times = bridge.lamps[0].entity, {}

    def state(want_gone):
        try:
            return (bridge.ha.state(entity)['state'] == 'unavailable') == want_gone
        except HaError:   # Home Assistant itself is away: that says nothing about the bridge
            return False

    def lines():
        shown = [(name, f'{times[k]:.0f} s' if k in times else 'not seen') for k, name in (
            ('back', 'bridge back in Home Assistant'), ('answer', 'first answer from a lamp'), ('link', 'two bridges linked again'))]
        return ['Without the first bridge the lamps can\'t be controlled or measured: the second one doesn\'t take over.', ''] + \
            table(('What came back', 'Time'), shown) + [
                '', 'Counted from the moment the script asked to plug it in, so the time your hands took is in it.']
    for lamp in bridge.lamps:   # a bridge that starts may set its lamps, so they are put back at the end
        lamp.touch()
    bridge.unplugged = True
    say('>>> Unplug the FIRST bridge now and stay next to it. Home Assistant notices after up to 2 minutes; then I tell you to '
        'plug it in again.')
    if not wait_for(lambda: state(True), HANDS_WAIT, 1):
        bridge.unplugged = False
        raise Stop('the first bridge did not go offline, so its dropout was not measured')
    report.append(['First bridge unplugged', lines])
    bridge.log.stop()
    start = time.monotonic()
    say('>>> Plug the first bridge in again NOW. The time is running.')
    if not wait_for(lambda: state(False), HANDS_WAIT, 1):
        raise Stop('the first bridge did not come back after it was unplugged')
    times['back'] = time.monotonic() - start
    bridge.unplugged = False
    bridge.log.start()
    end = time.monotonic() + LINK_WAIT * SCALE
    while len(times) < 3 and time.monotonic() < end:
        for lamp in bridge.lamps:
            t = time.monotonic()

            def look():
                if 'link' not in times and bridge.ha.state(args.link_entity)['state'] == 'on':
                    times['link'] = time.monotonic() - start
                hit = bridge.log.since(t, 'reply', lamp.light)
                if hit:
                    times.setdefault('answer', hit[0][0] - start)
                return len(times) == 3 or hit
            with contextlib.suppress(HaError):   # its actions come back a moment after its lights
                if 'answer' not in times:
                    bridge.act('fastcon_query_state', {'light_ids': [lamp.light], 'kind': 0})
                wait_for(look, ANSWER_WAIT, 0.5)
        pause(1)
    say('  ' + ', '.join(f'{k}: {v:.0f} s' for k, v in times.items()))
    if 'link' not in times:
        raise Stop('the link did not come back after the first bridge was plugged in')


# --- before and after ---

def entity_call(state):
    """The light service call that brings back a state Home Assistant reported, or None."""
    a = state.get('attributes', {})
    if state['state'] == 'off':
        return 'turn_off', {}
    if state['state'] != 'on':
        return None
    data = {'brightness': a['brightness']} if a.get('brightness') else {}
    field = {'rgb': 'rgb_color', 'rgbw': 'rgbw_color', 'rgbww': 'rgbww_color', 'color_temp': 'color_temp_kelvin',
             'hs': 'hs_color', 'xy': 'xy_color'}.get(a.get('color_mode'))
    if field and a.get(field) is not None:
        data[field] = a[field]
    return 'turn_on', data


def remember(bridge, will_change):
    for lamp in bridge.lamps:
        lamp.entity_before = bridge.ha.state(lamp.entity)
        lamp.before, _ = bridge.ask(lamp.light)
        lamp.may_show = {lamp.before.shows} if lamp.before else set(COLORS)
        say(f'  lamp {lamp.light} now: ' + (lamp.before.shows if lamp.before else 'no answer'))
        if will_change and lamp.before is None and entity_call(lamp.entity_before) is None:
            raise Stop(f'nothing is known about lamp {lamp.light}, so it could not be put back afterwards')


def restore(bridge):
    """Puts back every lamp we changed: first through its Home Assistant light, so that the two agree, then, if the lamp says
    something else than before the test, directly. True if every lamp says it is as before."""
    bridge.need_log = False
    if bridge.unplugged and not bridge.online():
        say('>>> Plug the first bridge in again: without it the lamps can\'t be put back.')
    wait_for(bridge.online, HANDS_WAIT if bridge.unplugged else 30, 1)
    if not bridge.log.running():
        with contextlib.suppress(Stop):
            bridge.log.start()
    pause(SETTLE)   # the last color change may be a moment ago
    for lamp in bridge.lamps:
        if not lamp.touched:
            continue
        try:
            if not wait_for(bridge.online, 5, 1):   # Home Assistant takes commands for a light that is offline, too
                raise Stop('offline')
            call = entity_call(lamp.entity_before)
            if call:
                bridge.ha.call('light', call[0], {'entity_id': lamp.entity, **call[1]})
                pause(SETTLE)
            reading = bridge.ask(lamp.light)[0] if lamp.before and call else None
            if lamp.before and (reading is None or not reading.same_light(lamp.before)):
                b = lamp.before
                bridge.set(lamp.light, b.level > 0, *(() if b.level == 0 else
                                                      (round(b.level * 255 / 127), b.rgb, (b.warm, b.cold))))
                pause(SETTLE)
                reading = bridge.ask(lamp.light)[0]
            if lamp.before is None:
                lamp.restored = 'sent, not checked (no answer before the test)'
            elif reading is None:
                lamp.restored = 'sent, no answer'
            elif reading.same_light(lamp.before):
                lamp.restored = 'yes'
        except Exception as e:   # whatever it was: the other lamps still need their turn
            say(f'  lamp {lamp.light}: {e if isinstance(e, (HaError, Stop)) else type(e).__name__}')
        say(f'  lamp {lamp.light} put back: {lamp.restored}')
    return all(lamp.restored in ('yes', 'not needed') for lamp in bridge.lamps)


# --- the report ---

HEX = r'(?<![0-9a-z])%s(?![0-9a-z])'
FOUR_BYTES = HEX % r'(?:0x)?[0-9a-f]{2}(?:[ :,_-]*(?:0x)?[0-9a-f]{2}){3}'
# Stricter than check_secrets.py, which also has to let source code through.
REPORT_RULES = [(re.compile(p, re.IGNORECASE), what) for p, what in (
    (HEX % r'(?:0x)?[0-9a-f]{2}([ :_.-])(?:[0-9a-f]{2}\1){4}[0-9a-f]{2}', 'a Bluetooth address'),
    (HEX % r'[0-9a-f]{4}([.:-])[0-9a-f]{4}\1[0-9a-f]{4}', 'a Bluetooth address'),
    (HEX % r'(?:0x)?[0-9a-f]{12}', '12 hex digits that could be a Bluetooth address'),
    (r'key.{0,40}?' + FOUR_BYTES + '|' + FOUR_BYTES + r'.{0,40}?key|' + HEX % '0x[0-9a-f]{8}', 'what could be a mesh key'),
    (HEX % '(?:0x)?(?:[0-9a-f]{32}|[0-9a-f]{64})', 'what could be a key'),
    (r'eyJ[\w-]{15,}', 'an access token'),
    (r'(?<!\d)(?<!\d\.)(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)|https?://(?!github\.com/)', 'an address'),
    (r'\.(?:duckdns\.org|nabu\.casa|ddns\.net|no-ip\.(?:com|org|biz)|myfritz\.net)\b', 'an address'))]
LONG_KEY = re.compile(r'[A-Za-z0-9+/]{20,}={1,2}|(?=[\w+/-]*[a-z])(?=[\w+/-]*[A-Z])(?=[\w+/-]*\d)[\w+/-]{32,}')


@functools.lru_cache(None)
def private_names():
    """The maintainer's own list, if there is one. Outside a git clone there is none."""
    try:
        return check_secrets.private_names()
    except (OSError, subprocess.CalledProcessError, check_secrets.BadPattern):
        return []


def problems(line, names=(), token=''):
    sc = check_secrets.Scanner(private_names())
    sc.line('line', 1, line, yaml_like=False)
    out = [o.split(': ', 1)[1] for o in sc.out] + [what for pattern, what in REPORT_RULES if pattern.search(line)]
    if LONG_KEY.search(re.sub(r'https://github\.com/\S*', '', line)):
        out.append('what could be a key')
    if token and token in line:
        out.append('your access token')
    for name in names:
        if len(name) > 3 and re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', line, re.IGNORECASE):
            out.append('a name from your own setup')
    return list(dict.fromkeys(out))


def own_names(args, lamps):
    raw = [args.device, args.restart_button, args.link_entity, re.sub(r'^\w+://|[:/].*$', '', args.url)]
    for lamp in lamps:
        raw += [lamp.entity, (lamp.entity_before or {}).get('attributes', {}).get('friendly_name')]
    names = set()
    for n in filter(None, raw):
        n = str(n)
        names |= {n, n.split('.', 1)[-1], n.split('.', 1)[-1].replace('_', ' '), n.split('.', 1)[-1].replace('_', '-')}
    return names


def build_report(args, info, lamps, sections, missing, stopped):
    names = own_names(args, lamps)

    def safe(text):   # the only parts that somebody typed or named; everything else is ours
        bad = problems(text, names, args.token)
        return f'(removed: {", ".join(bad)})' if bad else text
    out = ['## Lamp test report', '',
           f'- Firmware (version or commit, as given): {safe(args.firmware or "not given")}',
           f'- ESPHome: {safe(info[0] or "not known")}', f'- Board: {safe(info[1] or "not known")}',
           f'- Lamp type number: {args.lamp_type or "not known"}',
           f'- Bridges: {"two linked" if args.link_entity else "one"}', f'- Lamps tested: {len(lamps)}']
    if stopped:
        out += ['', f'**Stopped early:** {stopped}. The numbers below are what was measured until then.']
    for title, lines in sections:
        out += ['', f'### {title}', ''] + lines()
    out += ['', '### Put back as before', ''] + table(('Lamp', 'Put back'), [(f'lamp {p.light}', p.restored) for p in lamps])
    out += ['', '### Not tested', ''] + [f'- {m}' for m in missing]
    return '\n'.join(out + ['', '### Seen with my own eyes', '', TO_FILL_IN, ''])


def write_report(path, text):
    """True if it went where it was meant to go. If that fails it still ends up somewhere."""
    spare = time.strftime('lamp-report-%Y%m%d-%H%M%S.md')
    for target in [path, None, spare] if path else [None, spare]:
        try:
            if target is None:
                print(text, flush=True)
            else:
                with open(target, 'x', encoding='utf-8') as f:
                    f.write(text)
                say(f'Report written to {target}. Fill in what you saw, then check it with --check-report.')
            return target == path
        except (OSError, ValueError):
            say('The report could not be written there.' if target else 'The report could not be printed.')
    return False


def check_report(path):
    try:
        with open(path, encoding='utf-8') as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        print(f'could not read the report ({type(e).__name__})')
        return 1
    bad = [(n, p) for n, line in enumerate(text.splitlines(), 1) for p in problems(line, (), os.environ.get('HA_TOKEN', '').strip())]
    if TO_FILL_IN in text:
        bad.append((text[:text.index(TO_FILL_IN)].count('\n') + 1, 'what you saw is not filled in'))
    for n, p in bad:
        print(f'line {n}: {p}')
    print('Not ready to post.' if bad else 'No address or key that I know the form of. Read it once more yourself. I can\'t '
          'recognize: names of people, places, lamps, computers and Wi-Fi networks; passwords; your own internet domain; a key '
          'that is written in an unusual way or in pictures.')
    return 1 if bad else 0


# --- command line ---

def allowed(flag, question):
    """The person's yes: typed here, or given to whoever runs the script, who then sets the flag."""
    if flag:
        return True
    if not sys.stdin.isatty():
        return False
    print(question + ' Type yes: ', end='', file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() == 'yes'


def number(low, high):
    def parse(text):
        n = int(text)
        if not low <= n <= high:
            raise argparse.ArgumentTypeError(f'{low} to {high}')
        return n
    return parse


def parse_args(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--lamp', action='append', default=[], metavar='ID=light.NAME',
                    help=f"the lamp's light ID and its own light in Home Assistant. Again for more lamps, up to {MAX_LAMPS}")
    ap.add_argument('--log-command', default=os.environ.get('LAMP_TEST_LOG_COMMAND'),
                    help='prints the log of the (first) bridge, for example "esphome logs my-bridge.yaml"')
    ap.add_argument('--device', help='the start of its action names, for example my_bridge (default: found if there is one)')
    ap.add_argument('--token-file', help='a file with nothing but the Home Assistant token (default: HA_TOKEN)')
    ap.add_argument('--tests', default='colors', help='colors, restart, forward, compare (default: colors)')
    ap.add_argument('--rounds', type=number(1, 20), default=6, help='colors per lamp (default 6)')
    ap.add_argument('--restarts', type=number(1, 10), default=3, help='restarts per lamp (default 3)')
    ap.add_argument('--restart-button', metavar='button.NAME', help="the bridge's restart button in Home Assistant")
    ap.add_argument('--probes', type=number(1, 10), default=6,
                    help=f'forward: probes each way (default 6; it takes {CLEAR} with a result)')
    ap.add_argument('--unused-id', type=number(1, 255), default=200,
                    help='forward: a light ID that NO lamp has (default 200)')
    ap.add_argument('--questions', type=number(1, 50), default=10,
                    help='compare: questions per lamp and setup (default 10)')
    ap.add_argument('--link-entity', metavar='binary_sensor.NAME',
                    help='compare: "Bridge link" of the first of two linked bridges')
    ap.add_argument('--dropout', nargs='?', const='both', choices=('second', 'first', 'both'),
                    help='compare: also while you unplug the second bridge, then the first (default: both, one after the other)')
    ap.add_argument('--firmware', help='version or commit that runs on the bridge')
    ap.add_argument('--lamp-type', type=number(1, 65535), help='type number, for example 43169')
    ap.add_argument('--report', help='write the report to this new file (default: print it)')
    ap.add_argument('--check', action='store_true', help='only check the setup; nothing is sent to a lamp')
    ap.add_argument('--check-report', metavar='FILE', help='check a finished report before you post it')
    ap.add_argument('--ok-lamps', action='store_true', help='the person agreed to test exactly these lamps now')
    ap.add_argument('--ok-restarts', action='store_true', help='the person agreed to restarts of this bridge now')
    args = ap.parse_args(argv)
    if args.check_report:
        return args
    args.url = os.environ.get('HA_URL', '')
    args.tests = [t.strip() for t in args.tests.split(',') if t.strip()]
    lamps = []
    for text in args.lamp:
        m = re.fullmatch(r'(\d{1,3})=(light\.[a-z0-9_]+)', text)
        if not m or not 1 <= int(m[1]) <= 255:
            ap.error('--lamp needs a light ID from 1 to 255 and its light, for example 5=light.garden')
        lamps.append(Lamp(int(m[1]), m[2]))
    args.lamps = lamps
    checks = (
        (not re.fullmatch(r'https?://[^/@\s]+/?', args.url), 'set HA_URL, for example http://homeassistant.local:8123'),
        (not lamps, 'name at least one lamp with --lamp. There is no "all lamps"'),
        (len(lamps) > MAX_LAMPS, f'at most {MAX_LAMPS} lamps'),
        (min(len({p.light for p in lamps}), len({p.entity for p in lamps})) < len(lamps),
         'each lamp once, with its own light'),
        (not args.log_command, 'give --log-command: without the log nothing can be read back'),
        (not args.tests or set(args.tests) - set(TESTS), '--tests knows ' + ', '.join(TESTS)),
        ('restart' in args.tests and not args.restart_button, 'the restart test needs --restart-button'),
        (args.restart_button and not re.fullmatch(r'button\.[a-z0-9_]+', args.restart_button),
         '--restart-button needs a button.NAME'),
        (args.link_entity and not re.fullmatch(r'binary_sensor\.[a-z0-9_]+', args.link_entity),
         '--link-entity needs a binary_sensor.NAME'),
        (args.link_entity and 'compare' not in args.tests, '--link-entity belongs to --tests compare'),
        (args.dropout and not args.link_entity, '--dropout needs --link-entity'),
        ('forward' in args.tests and args.unused_id in {p.light for p in lamps},
         '--unused-id must be an ID that no lamp has'),
        (args.device and not re.fullmatch(r'[a-z0-9_]+', args.device), '--device: small letters, digits and _'),
        (args.report and os.path.exists(args.report), 'the report file exists already'),
    )
    for wrong, text in checks:
        if wrong:
            ap.error(text)
    if args.token_file:
        try:
            with open(args.token_file, encoding='utf-8') as f:
                args.token = f.read().strip()
        except (OSError, UnicodeDecodeError) as e:
            ap.error(f'the token file could not be read ({type(e).__name__})')
    else:
        args.token = os.environ.get('HA_TOKEN', '').strip()
    if not re.fullmatch(r'[\x21-\x7e]+', args.token):
        ap.error('no usable token: set HA_TOKEN, or name a file that holds only the token with --token-file')
    return args


def find_device(ha, wanted):
    actions = ha.bridge_actions()
    found = sorted(a[:-len('_fastcon_lamp_set')] for a in actions if a.endswith('_fastcon_lamp_set'))
    if wanted in found or (not wanted and len(found) == 1):
        return wanted or found[0], actions
    raise Stop('no FastCon bridge found in Home Assistant' if not found else
               'say which bridge with --device: ' + ', '.join(found))


SENDS = {'colors': 'their colors change every few seconds', 'restart': 'one color change after each restart',
         'forward': 'asks light ID {unused}, which NO lamp may have; changes no light',
         'compare': 'only asks; changes no light'}


def question(args):
    names = ', '.join(f'{p.light} ({p.entity})' for p in args.lamps)
    text = f'Use lamp {names} now? ' + '; '.join(f'{t}: {SENDS[t].format(unused=args.unused_id)}' for t in args.tests) + '.'
    if args.dropout in ('first', 'both'):
        text += ' After the first bridge was unplugged, the lamps are set to what they show now.'
    return text


def slug(name):
    return re.sub(r'[^a-z0-9]+', '_', str(name or '').lower()).strip('_')


def check_lights(bridge, args, states):
    """Is each named light that lamp alone, and on this bridge? The bridge says which lamps each of its lights has. The answer
    has the names from its YAML, so a light renamed in Home Assistant can't be told, and then the person has to know."""
    ha, unsure = bridge.ha, [lamp.entity for lamp in args.lamps]
    try:
        devices = ha.render(*(f"device_id('{lamp.entity}')" for lamp in args.lamps))
        found = ha.listen('esphome.fastcon_light_entity')
        bridge.act('fastcon_lamp_report', {'light_ids': [lamp.light for lamp in args.lamps]})
    except HaError:
        devices, found = [], []
    seen = [0, time.monotonic()]

    def quiet():   # up to 20 lights a second come in
        if len(found) != seen[0]:
            seen[:] = len(found), time.monotonic()
        return found and time.monotonic() - seen[1] > 1.5 * SCALE
    if devices:
        wait_for(quiet, 8)
    if found and not {d.strip() for d in devices} <= {e.get('device_id') for e in found}:
        raise Stop('a lamp\'s light belongs to another bridge than --device')
    for lamp in args.lamps:
        names = (lamp.entity.split('.')[1], slug(states[lamp.light].get('attributes', {}).get('friendly_name')))
        fits = [e for e in found if any(('_' + n).endswith('_' + str(e.get('object_id'))) for n in names)]
        if not fits:
            continue
        best = max(fits, key=lambda e: len(e['object_id']))   # "back_garden" is not "garden"
        if best.get('group') == 'true':
            raise Stop(f'{lamp.entity} is a group light for several lamps. Name the light of lamp {lamp.light} alone')
        if best.get('light_ids') != str(lamp.light):
            raise Stop(f'{lamp.entity} is not the light of lamp {lamp.light}')
        unsure.remove(lamp.entity)
    if unsure:
        say('Could not check that this is the light of that one lamp, not of a group: ' + ', '.join(unsure)
            + '. Look it up before you say yes, or other lamps change too.')


def check_log(bridge):
    """The log must show what this bridge does. The numbers it prints here are its own; nothing goes to a lamp."""
    bridge.log.start()
    wanted = {str(lamp.light) for lamp in bridge.lamps}
    for _ in range(3):
        t = time.monotonic()
        bridge.act('fastcon_link_stats', {'light_ids': [lamp.light for lamp in bridge.lamps]})
        if wait_for(lambda: wanted <= {v[0] for _, v in bridge.log.since(t, 'link')}, 8):
            return
    raise Stop('the log command runs, but what the bridge just printed is not in it. Is it the log of this bridge, with log '
               'level INFO or DEBUG?')


def check_setup(ha, args, actions):
    """What can be known without the log. Raises Stop when a test can't work. Returns the states of the lights."""
    states = {}
    for lamp in args.lamps:
        state = states[lamp.light] = ha.state(lamp.entity)
        if state['state'] == 'unavailable':
            raise Stop(f'the light of lamp {lamp.light} is unavailable: is the bridge online?')
        if state.get('attributes', {}).get('entity_id'):
            raise Stop(f'the light of lamp {lamp.light} is a Home Assistant group. Name the lamp\'s own light')
    need = {'forward': ['fastcon_echo_probe'],
            'compare': ['fastcon_link_stats_reset'] + (['bridge_link_query'] if args.link_entity else [])}
    for test in args.tests:
        for a in need.get(test, []) + ['fastcon_query_state', 'fastcon_lamp_raw', 'fastcon_link_stats']:
            if f'{args.device}_{a}' not in actions:
                raise Stop(f'{test}: this bridge has no action {a}. Is it up to date?')
    if args.link_entity:
        ha.state(args.link_entity)
    if args.restart_button:
        a = ha.state(args.restart_button).get('attributes', {})
        # ESPHome's factory reset and safe mode buttons have the device class "restart" too.
        text = f'{args.restart_button} {a.get("friendly_name", "")} {a.get("icon", "")}'.lower()
        if a.get('device_class') != 'restart' or re.search(r'factory|safe|reset|restart-alert', text):
            raise Stop('--restart-button is not a plain ESPHome restart button. A factory reset would erase settings')
        try:
            devices = {d.strip() for d in ha.render(f"device_id('{args.restart_button}')",
                                                    *(f"device_id('{p.entity}')" for p in args.lamps))}
        except HaError as e:
            raise Stop(f'could not check that the restart button belongs to this bridge: {e}. That needs the token of an '
                       'administrator') from None
        if len(devices) != 1 or devices & {'', 'None'}:
            raise Stop('--restart-button does not belong to the bridge of these lamps')
    return states


class Signals:
    """Ctrl-C, a kill or a closed terminal. The first ends the tests. While lamps are put back, one more only warns and the next
    gives up. After that nothing stops the report."""

    def __init__(self, lamps):
        self.lamps, self.phase = lamps, 'test'
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if signal.getsignal(sig) is not signal.SIG_IGN:   # ignored: started with nohup
                signal.signal(sig, self)

    def __call__(self, sig, _frame):
        if self.phase == 'test':
            self.phase = 'restore'
            raise KeyboardInterrupt
        if sig == signal.SIGHUP:   # a closing terminal can send several
            return
        if self.phase == 'restore':
            self.phase = 'warned'
            if any(p.touched for p in self.lamps):
                say('Still putting lamps back. Press again to give up; then they stay as they are.')
        elif self.phase == 'warned':
            self.phase = 'done'
            raise KeyboardInterrupt


def main(argv=None):
    args = parse_args(argv)
    if args.check_report:
        return check_report(args.check_report)
    signals, log = Signals(args.lamps), Log(args.log_command)
    try:
        return run(args, Bridge(HomeAssistant(args.url, args.token), log, args.device, args.lamps), signals)
    finally:
        signals.phase = 'done'
        log.stop()


def run(args, bridge, signals):
    lamps = args.lamps
    try:
        args.device, actions = find_device(bridge.ha, args.device)
        bridge.device = args.device
        states = check_setup(bridge.ha, args, actions)
        check_log(bridge)
        check_lights(bridge, args, states)
        info = bridge.ha.version(lamps[0].entity)
        if args.check:
            say('Ready: Home Assistant, the lamps\' lights, the actions and the log work. Nothing was sent to a lamp.')
            return 0
        if not allowed(args.ok_lamps, question(args)):
            say('Not started: ask the person whether these lamps may be tested now, then use --ok-lamps.')
            return 2
        if 'restart' in args.tests and not allowed(
                args.ok_restarts, f'Restart the bridge with {args.restart_button}, up to {args.restarts * len(lamps)} times?'):
            say('Not started: ask the person whether the bridge may be restarted now, then use --ok-restarts.')
            return 2
    except (HaError, Stop) as e:
        say(f'Not started: {e}')
        return 1
    except KeyboardInterrupt:
        say('Stopped before anything was changed.')
        return 1
    except Exception as e:
        say(f'Not started: unexpected answer ({type(e).__name__})')
        return 1
    sections, missing, done, stopped, ok = [], [], [], None, True
    try:
        try:
            say('Asking the lamps what they show now')
            remember(bridge, bool({'colors', 'restart'} & set(args.tests) or args.dropout in ('first', 'both')))
            for name in TESTS:
                if name not in args.tests:
                    continue
                say(f'Test: {name}')
                reason = {'colors': test_colors, 'restart': test_restart, 'forward': test_forward,
                          'compare': test_compare}[name](bridge, args, sections)
                if reason:
                    missing.append(reason)
                    say(f'  not tested: {reason}')
                done.append(name)
        except (HaError, Stop) as e:
            stopped = str(e)
        except Exception as e:
            stopped = f'unexpected error ({type(e).__name__})'
        finally:
            signals.phase = 'restore'
    except KeyboardInterrupt:
        stopped = 'stopped by hand'
    if stopped:
        say(f'Stopped: {stopped}')
    if any(p.touched for p in lamps):
        try:
            say('Putting the lamps back')
            ok = restore(bridge)
        except KeyboardInterrupt:
            ok = False
    signals.phase = 'done'
    if not ok:
        say('Not every lamp is known to be as before. Look at them, and set them yourself if needed.')
    missing += [f'{t}: ' + ('not finished' if t in args.tests else 'not run') for t in TESTS if t not in done]
    if 'compare' in done and args.dropout != 'both':
        missing += [f'dropout of the {b} bridge' for b in ('second', 'first') if b != args.dropout] if args.link_entity \
            else ['two linked bridges']
    cut = 'compare' in done and args.dropout in ('first', 'both')
    missing += ['restart after a power cut'] * (not cut) + ['other lamp types', 'days of running']
    written = write_report(args.report, build_report(args, info, lamps, sections, missing, stopped))
    return 0 if ok and written and not stopped else 1


if __name__ == '__main__':
    sys.exit(main())
