#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Chris Valentino
# SPDX-License-Identifier: GPL-3.0-or-later
"""scripts/lamp_test.py with a fake Home Assistant (a small web server), a fake log (a program that prints a growing file)
and simulated lamps. The log lines have the form the firmware prints; nothing here talks to a real bridge or lamp."""
import contextlib
import http.server
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'scripts'))
import lamp_test as lt  # noqa: E402

SCALE = 0.03
lt.SCALE = SCALE
TOKEN = 'made-up-token-for-tests'
LIGHT, BUTTON, LINK = 'light.shed_corner', 'button.my_bridge_restart', 'binary_sensor.my_bridge_bridge_link'
P = 'my_bridge_'
TAIL = ('import os,sys,time\nif "HA_TOKEN" in os.environ: open(sys.argv[1]+".token","w")\nf=open(sys.argv[1])\nf.seek(0,2)\nprint("[C][wifi:1]: SSID: \'x\'",flush=True)\n'
        'while not os.path.exists(sys.argv[1]+".end"):\n l=f.readline()\n print(l,end="",flush=True) if l else time.sleep(0.005)\n')
fails = 0


def check(name, cond):
    global fails
    print(('ok   ' if cond else 'FAIL ') + name)
    fails += not cond


class World:
    """One home. `lamps`: light ID -> 6 state bytes, as in the firmware's REPLY line."""

    def __init__(self, folder, lamps=None, **faults):
        self.lamps = lamps or {5: bytes([0x32, 0, 255, 0, 0, 0])}   # red
        self.faults = faults
        self.path = os.path.join(folder, 'bridge.log')
        with open(self.path, 'w') as f:
            f.write('')
        for end in ('.end', '.token'):
            with contextlib.suppress(FileNotFoundError):
                os.remove(self.path + end)
        self.entity = {'state': 'on', 'last_changed': 'a', 'attributes': {
            'color_mode': 'rgbw', 'rgbw_color': [255, 0, 0, 0], 'brightness': 100, 'friendly_name': 'Shed corner'}}
        self.button = {'device_class': 'restart', 'friendly_name': 'My bridge Restart'}
        self.other = {'state': 'off', 'last_changed': 'a', 'attributes': {}}   # lamp 6
        self.events = [{'device_id': 'dev1', 'object_id': 'corner', 'group': 'true', 'light_ids': '5,6'},
                       {'device_id': 'dev1', 'object_id': 'shed_corner', 'group': 'false', 'light_ids': '5'}]
        self.streams, self.when, self.on_call = [], [], lambda service, n: None
        self.link, self.calls, self.auth, self.restarted, self.away = 'on', [], set(), False, False
        self.lock = threading.Lock()

    def log(self, *lines):
        with self.lock, open(self.path, 'a') as f:
            f.write(''.join('\x1b[0;32m[12:00:00][I][fastcon:1]: %s\x1b[0m\n' % x for x in lines))

    def later(self, seconds, what):
        t = threading.Timer(seconds * SCALE, what)
        t.daemon = True
        t.start()

    def reply(self, light):
        self.log(f'REPLY light={light} kvno=3 check=sum kind=0 (state) data={self.lamps[light].hex(" ")} hdr0=30 seq=9 group=0')

    def states(self):
        out = {LIGHT: self.entity, BUTTON: {'state': 'unknown', 'attributes': self.button},
               LINK: {'state': self.link, 'attributes': {}}}
        out['light.other_1'] = self.other
        if self.away:
            out[LIGHT] = {**self.entity, 'state': 'unavailable'}
        return out

    def actions(self):
        return [] if self.away else [P + a for a in lt.ACTIONS]

    def call(self, domain, service, d):
        self.calls.append((domain, service, d))
        f = self.faults
        self.when.append((time.monotonic(), service, self.away))
        self.on_call(service.removeprefix(P), sum(x[1] == service for x in self.calls))
        if domain == 'light':
            if d['entity_id'] == 'light.other_1':
                self.other['state'] = 'off'
                self.lamps[6] = b'\0' + self.lamps[6][1:]
            else:
                on = service == 'turn_on'
                self.entity['state'] = 'on' if on else 'off'
                if on and 'rgbw_color' in d:
                    r, g, b, w = d['rgbw_color']
                    self.lamps[5] = bytes([round(d['brightness'] * 127 / 255), b, r, g, w, w])
                elif not on:
                    self.lamps[5] = b'\0' + self.lamps[5][1:]
        elif domain == 'button':
            if f.get('button_dead'):
                return
            self.away = self.restarted = True

            def back():
                self.away = False
                self.entity['last_changed'] += 'b'
            if not f.get('never_back'):
                self.later(10, back)
        elif service == P + 'fastcon_lamp_set':
            light = d['light_ids'][0]
            if not f.get('deaf'):
                old = self.lamps[light]
                self.lamps[light] = b'\0' + old[1:] if not d['on'] else bytes(
                    [round(d['brightness'] * 127 / 255), d['blue'], d['red'], d['green'], d['warm'], d['cold']])
        elif service == P + 'fastcon_lamp_raw':
            if not (f.get('ignores_after_restart') and self.restarted):
                data = bytes.fromhex(d['data_hex'])
                self.lamps[d['light_ids'][0]] = bytes([data[0] & 0x7f]) + data[1:]
            self.restarted = False
        elif service == P + 'fastcon_query_state':
            light = d['light_ids'][0]
            if f.get('log_level_too_low'):
                return
            self.log(f'QUERY seq=7 lights={light} forward=1 attempt=1 on air')
            if not f.get('silent') and light not in f.get('silent_at_1', ()):
                self.later(0.5, lambda: self.reply(light))
        elif service == P + 'bridge_link_query':
            light = d['light_ids'][0]
            if f.get('link_refuses'):
                self.log('query 00000000 (light 0): refused, the last query is still waiting for its answer')
                return
            self.log('query 0000abcd (light 0): accepted')
            self.later(1, lambda: self.log(f'Reply from light {light}, kind 0, -61 dBm, strong'))
        elif service == P + 'fastcon_link_stats':
            if f.get('wrong_log'):
                return
            self.log(*(f'LINK light={n} queries=4 answered=3 rate=75% lat_ms=1/2/3 rssi=' +
                       ('-' if n in f.get('silent_at_1', ()) else '-78/-70/-61') + ' sources=1 replies=9' for n in d['light_ids']))
        elif service == P + 'fastcon_lamp_report':
            for e in self.events:
                for stream in self.streams:
                    stream.append(e)
        elif service == P + 'fastcon_echo_probe':
            if f.get('no_echo_watch'):
                self.log('echo_probe refused: echo_watch is off')
                return
            n = 7 if d['forward'] else 0
            end = ' listen_ended=1' if f.get('sum_too_early') else ''
            self.later(9, lambda: self.log(f'ECHO-SUM light={d["light_ids"][0]} kvno=3 kind=0 fwd={int(d["forward"])} seq=1 '
                                           f'copies={n} sources=1 rssi=-70..-60{end}'))


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, code, body, headers=()):
        raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        w = self.server.world
        w.auth.add(self.headers.get('Authorization'))
        if w.faults.get('redirect'):
            return self.answer(302, 'x', [('Location', w.faults['redirect'] + self.path)])
        if self.path == '/api/stream?restrict=esphome.fastcon_light_entity' and not w.faults.get('no_admin'):
            return self.stream(w)
        if self.path == '/api/services':
            return self.answer(200, [{'domain': 'esphome', 'services': {a: {} for a in w.actions()}}])
        s = w.states().get(self.path.removeprefix('/api/states/'))
        return self.answer(200, s) if s else self.answer(404, {})

    def stream(self, w):
        mine = []
        w.streams.append(mine)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'data: ping\n\n')
        self.wfile.flush()
        for _ in range(100):
            while mine:
                e = {'event_type': 'esphome.fastcon_light_entity', 'data': mine.pop(0)}
                self.wfile.write(b'data: ' + json.dumps(e).encode() + b'\n\n')
            self.wfile.flush()
            time.sleep(0.005)
        w.streams.remove(mine)
        self.close_connection = True

    def do_POST(self):
        w = self.server.world
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/api/template':
            if w.faults.get('no_admin'):
                return self.answer(401, {})
            known = {'sw_version': '2026.10.1 (Dec 1 2026)', 'model': 'esp32dev', BUTTON: w.faults.get('button_device', 'dev1')}
            return self.answer(200, re.sub(r"{{ \w+\('([^']+)'(?:,'(\w+)')?\) }}",
                                           lambda m: known.get(m[2] or m[1], 'dev1'), body['template']))
        _, _, _, domain, service = self.path.split('/')
        if domain == 'esphome' and service not in w.actions():
            return self.answer(400, {})
        w.call(domain, service, body)
        if w.faults.get('cut_off') and domain == 'light' and body['entity_id'] == LIGHT:
            self.send_response(200)
            self.send_header('Content-Length', '100')   # and then less: http.client.IncompleteRead
            self.end_headers()
            self.wfile.write(b'[')
            self.close_connection = True
            return None
        return self.answer(200, [])


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, *_):
        pass   # the script was interrupted in the middle of a request


def serve(world):
    server = Server(('127.0.0.1', 0), Handler)
    server.world = world
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f'http://127.0.0.1:{server.server_address[1]}'


started = []   # every log process of a run


class Popen(subprocess.Popen):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        started.append(self)


lt.subprocess = type('Sub', (), {**vars(subprocess), 'Popen': Popen})


def run(world, *argv, lamp=('5=' + LIGHT,), ok=('--ok-lamps', '--ok-restarts'), stderr=None):
    """(exit status, report, progress)"""
    server, url = serve(world)
    tail = os.path.join(os.path.dirname(world.path), 'tail.py')
    with open(tail, 'w') as f:
        f.write(TAIL)
    os.environ.update(HA_URL=url, HA_TOKEN=TOKEN)
    out, err = io.StringIO(), stderr or io.StringIO()
    started.clear()
    args = [x for one in lamp for x in ('--lamp', one)]
    sys.stdin = io.StringIO('')
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = lt.main([*args, '--log-command', f'{sys.executable} -I {tail} {world.path}', *ok, *argv])
        except SystemExit as e:
            code = e.code
    server.shutdown()
    server.server_close()
    text = out.getvalue() + err.getvalue()
    if any(q.poll() is None for q in started):
        check('no log process is left behind', False)
    if os.path.exists(world.path + '.token'):
        check('the log command does not get the token', False)
    if TOKEN in text or '127.0.0.1' in text:
        check('no token and no address in any output', False)
    return code, out.getvalue(), err.getvalue()


def row(report, title, first):
    """The cells of the table row that starts with `first`, in the section `title`."""
    part = report.split('### ' + title + '\n', 1)[-1].split('\n### ', 1)[0]
    return next(([c.strip() for c in line.strip('|').split('|')] for line in part.splitlines()
                 if line.startswith('| ' + first)), None)


def to_lamps(w):
    """Every call except the two that only make the bridge print or tell what it knows."""
    return [(s, d) for _, s, d in w.calls if s not in (P + 'fastcon_link_stats', P + 'fastcon_lamp_report')]


def kill_at(w, service, *turns, sig=signal.SIGINT):
    w.on_call = lambda s, n: s == service and n in turns and os.kill(os.getpid(), sig)


def run_with_hands(w, *argv, gone=False):
    """A run with somebody who unplugs a bridge when asked, and plugs it in again (not the first one if `gone`)."""
    err, stop = io.StringIO(), threading.Event()

    def hands():
        at = 0
        while not stop.wait(0.005):
            text = err.getvalue()[at:]
            m = re.search(r'>>> (Unplug|Plug) the (\w+) bridge.*\n', text)
            if not m:
                continue
            at += m.end()
            out = m[1] == 'Unplug'
            if m[2].lower() == 'second':
                w.link = 'off' if out else 'on'
            elif out:
                w.away, w.link = True, 'unavailable'
            elif not gone:
                time.sleep(3 * SCALE)
                w.lamps[5], w.away = bytes([0x7f, 0, 0, 0, 9, 9]), False   # it starts and sets its lamp
                w.later(20, lambda: setattr(w, 'link', 'on'))
    t = threading.Thread(target=hands, daemon=True)
    t.start()
    try:
        return run(w, *argv, stderr=err)
    finally:
        stop.set()
        t.join()


def more_tests(world):
    """Interruptions, broken answers, and a setup that is not what it seems."""
    both, red = ('5=' + LIGHT, '6=light.other_1'), bytes([0x32, 0, 255, 0, 0, 0])

    def two(**k):
        return world(lamps={5: red, 6: bytes(6)}, **k)
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        w = two()
        kill_at(w, 'fastcon_lamp_set', 2, sig=sig)   # lamp 5 is changed, lamp 6 just now
        code, rep, _ = run(w, '--rounds', '2', lamp=both)
        check(f'{sig.name}: every lamp is put back', code == 1 and w.lamps[5] == red and not w.lamps[6][0] and 'stopped by hand' in rep
              and [row(rep, 'Put back as before', x)[1] for x in ('lamp 5', 'lamp 6')] == ['yes', 'yes'])
    w = two()
    kill_at(w, 'fastcon_lamp_set', 2)
    first = w.on_call
    w.on_call = lambda s, n: (first(s, n), s == 'turn_on' and os.kill(os.getpid(), signal.SIGINT))
    code, rep, err = run(w, '--rounds', '2', lamp=both)
    check('one more Ctrl-C while lamps are put back only warns', w.lamps[5] == red and not w.lamps[6][0] and 'Press again to give up' in err
          and row(rep, 'Put back as before', 'lamp 6')[1] == 'yes')
    w = two()
    kill_at(w, 'fastcon_lamp_set', 2)
    second = w.on_call
    w.on_call = lambda s, n: (second(s, n), s == 'turn_on' and (os.kill(os.getpid(), signal.SIGINT), time.sleep(0.05),
                                                               os.kill(os.getpid(), signal.SIGINT)))
    code, rep, err = run(w, '--rounds', '2', lamp=both)
    check('after giving up the report says that the lamps are not as before', code == 1 and
          [row(rep, 'Put back as before', x)[1] for x in ('lamp 5', 'lamp 6')] == ['NO', 'NO'])

    class Closed(io.StringIO):
        broken = False

        def write(self, text):
            if self.broken:
                raise OSError(5, 'closed')
            return super().write(text)
    w, screen, path = world(), Closed(), os.path.join(os.path.dirname(world().path), 'hup.md')

    def hangup(service, n):
        if service == 'fastcon_lamp_set' and n == 1:
            screen.broken = True
            os.kill(os.getpid(), signal.SIGHUP)
    w.on_call = hangup
    code, _, _ = run(w, '--rounds', '2', '--report', path, stderr=screen)
    with open(path) as f:
        check('a closed terminal: the lamp is put back and the report written', code == 1 and w.lamps == {5: red}
              and row(f.read(), 'Put back as before', 'lamp 5')[1] == 'yes')

    w = two(cut_off=True)
    code, rep, err = run(w, '--rounds', '1', lamp=both)
    check('a broken answer for one lamp: the other is still put back', code == 1 and 'could not be reached (Inc' in err and not w.lamps[6][0] and
          [row(rep, 'Put back as before', x)[1] for x in ('lamp 5', 'lamp 6')] == ['NO', 'yes'])
    real = lt.Reading.same_light
    lt.Reading.same_light = lambda *_: 1 / 0
    w = two()
    code, rep, _ = run(w, '--rounds', '1', lamp=both)
    lt.Reading.same_light = real
    check('any error while putting back: the next lamp has its turn, and there is a report', code == 1 and
          not w.lamps[6][0] and '### Put back as before' in rep)

    code, _, err = run(world(wrong_log=True), '--check')
    check('--check: a log that does not show this bridge is not ready', code == 1 and 'Ready' not in err and 'log of this' in err)
    w = world()
    w.on_call = lambda s, n: s == 'fastcon_lamp_set' and n == 1 and open(w.path + '.end', 'w').close()
    code, rep, _ = run(w, '--rounds', '5')
    check('the log command ends: the run stops and says so', code == 1 and 'the log command ended' in rep
          and int(row(rep, 'Colors sent and read back', 'lamp 5')[1]) <= 1 and w.lamps == {5: red})
    for change, text in (({'group': 'true', 'light_ids': '5,6'}, 'group light for several'), ({'light_ids': '7'}, 'not the light of lamp 5'),
                         ({'device_id': 'dev2'}, 'another bridge')):
        w = world()
        w.events = [{**w.events[1], **change}]
        code, _, err = run(w)
        check(f'refuses a light that is {text}', code == 1 and text in err and not to_lamps(w))
    for w in (world(no_admin=True), world()):
        w.events = []
        code, _, err = run(w, '--rounds', '1')
        check('a light that could not be checked is said', code == 0 and 'Could not check that this is the light' in err)
    code, _, err = run(world(), '--check')
    check('a light that was checked raises no doubt', code == 0 and 'Could not check' not in err)
    args = lt.parse_args(['--lamp', '5=' + LIGHT, '--log-command', 'x', '--tests', 'compare'])
    check('the question names the lamp\'s light and what happens', LIGHT in lt.question(args) and 'changes no light' in lt.question(args)
          and 'colors' not in lt.question(args))
    for action, ids in (('fastcon_pair', [5]), ('fastcon_lamp_set', [])):
        ha = type('Ha', (), {'call': lambda *a: ha.calls.append(a), 'calls': []})()
        b = lt.Bridge(ha, None, 'x', [])
        b.need_log = False
        try:
            b.act(action, {'light_ids': ids})
        except lt.Stop:
            pass
        check(f'refuses {action} for {ids}', not ha.calls)

    # Everything here is made up, and split so that this file has no such text itself.
    for text in ('eyJ' + 'hbGciOiJIUzI1NiJ9.eyJpc3MiOiJhIn0.c2ln' + 'bmF0dXJl', 'mesh key 1a2b' + '3c4d', 'the key is 0x1A2B' + '3C4D.', '0x1a2b' + '3c4d',
                 'key: 1a 2b' + ' 3c 4d', '0123456789abcdef' * 2, 'key 12345' + '678', 'c2VjcmV0c2VjcmV0c2VjcmV0' + 'c2VjcmV0c2VjcmV0MTI=',
                 'it is 10.1.' + '2.3.', 'at 8.8.' + '4.4, I think', 'at BE:28:4A:' + '12:99:77: ok', 'be 28 4a ' + '12 99 77', 'BE_28_4A_' + '12_99_77',
                 'be28.4a12' + '.9977', '1234567' + '89012', 'home.duck' + 'dns.org', 'abc.ui.nabu' + '.casa', TOKEN):
        check(f'report check finds: {text[:12]}...', lt.problems(text, (), TOKEN))
    for text in ('- Firmware (version or commit, as given): v0.1.0-12-gabcdef0', '- ESPHome: 2026.10.1', 'Red came twice, 9 of 10 at 2 m.',
                 'commit 899b42807ba19edeb836aaf1ee6d1f431651174f', 'see https://github.com/some-one/linkable-hub/issues/12',
                 '| lamp 5 | -78/-70/-61 | -61/-61/-61 |', 'It is monkey business: 12 lamps'):
        check(f'report check lets through: {text[:30]}', not lt.problems(text, (), TOKEN))


def main():
    folder = tempfile.mkdtemp()

    def world(**k):
        return World(folder, **k)
    # Colors
    w = world()
    before = dict(w.lamps)
    code, rep, _ = run(w, '--tests', 'colors', '--rounds', '5', '--firmware', 'v0.1.0-3-gabc1234')
    check('colors: all taken', code == 0 and row(rep, 'Colors sent and read back', 'lamp 5') == ['lamp 5', '5', '5', '0', '0', '0', '0'])
    check('colors: the lamp is as before', w.lamps == before and row(rep, 'Put back as before', 'lamp 5')[1] == 'yes')
    sent = [(d['red'], d['green'], d['blue']) for _, s, d in w.calls if s.endswith('lamp_set')]
    check('colors: never the color it shows already', sent[0] != (255, 0, 0) and all(a != b for a, b in zip(sent, sent[1:])))
    check('report: ESPHome version, board and firmware', '2026.10.1' in rep and 'esp32dev' in rep and 'gabc1234' in rep)
    check('report: tests that did not run are listed', '- restart: not run' in rep and '- forward: not run' in rep)
    check('the token goes to Home Assistant only as a header', w.auth == {'Bearer ' + TOKEN})
    check('one lamp only, and only allowed actions', all(
        (dom == 'esphome' and s.removeprefix(P) in lt.ACTIONS and d.get('light_ids', [5]) == [5])
        or (dom == 'light' and d['entity_id'] == LIGHT) for dom, s, d in w.calls))

    code, rep, _ = run(world(deaf=True), '--rounds', '2')
    check('colors: a lamp that misses commands is "other color"', row(rep, 'Colors sent and read back', 'lamp 5')[2:4] == ['0', '2'])
    code, rep, _ = run(world(silent=True), '--rounds', '2')
    check('colors: silent is "no answer"', row(rep, 'Colors sent and read back', 'lamp 5')[4] == '2'
          and 'not checked' in row(rep, 'Put back as before', 'lamp 5')[1] and code == 1)
    code, rep, _ = run(world(log_level_too_low=True), '--rounds', '1')
    check('colors: no question in the log is "not asked"', row(rep, 'Colors sent and read back', 'lamp 5')[4:6] == ['0', '1'])

    w = world(lamps={5: bytes([0, 0, 255, 0, 0, 0])})
    w.entity.update(state='off')
    code, rep, _ = run(w, '--rounds', '1')
    check('a lamp that was off is off again', w.lamps[5][0] == 0 and w.entity['state'] == 'off' and code == 0)
    w = world(lamps={5: bytes([0x20, 9, 8, 7, 0, 0])})   # changed by an app: Home Assistant says red
    code, rep, _ = run(w, '--rounds', '1')
    check('restore: what the lamp said wins over Home Assistant', w.lamps[5] == bytes([0x20, 9, 8, 7, 0, 0]) and code == 0)

    # "taken" must prove something
    lamp = lt.Lamp(5, LIGHT)
    lamp.may_show = {'red', 'green'}
    green = lt.Reading(('5', '1', '32 00 00 ff 00 00'))
    check('a color it may have shown already is "unproven"', lt.judge(lamp, 'green', green, True) == 'unproven')
    check('after an answer the state is known', lamp.may_show == {'green'} and lt.judge(lamp, 'green', None, True) == 'no answer')
    check('pick_color avoids every possible color', lt.pick_color({'red', 'blue'}, 0) == 'green' and lt.pick_color(set(lt.COLORS), 1) is None)
    check('warm and cold white are different light', not lt.Reading(('5', '1', '7f 00 00 00 ff 00')).same_light(
        lt.Reading(('5', '1', '7f 00 00 00 00 ff'))))

    more_tests(world)

    # Restart
    T = 'First command after a restart'
    w = world()
    code, rep, _ = run(w, '--tests', 'restart', '--restarts', '2', '--restart-button', BUTTON)
    check('restart: taken', code == 0 and row(rep, T, 'lamp 5')[:4] == ['lamp 5', '2', '2', '0'])
    names = [s for _, s, _ in w.calls]
    check('restart: the color is the first command', all(names[i + 1] == P + 'fastcon_lamp_raw'
                                                         for i, s in enumerate(names) if s == 'press') and names.count('press') == 2)
    code, rep, _ = run(world(ignores_after_restart=True), '--tests', 'restart', '--restarts', '2', '--restart-button', BUTTON)
    check('restart: ignored is seen, with the old color', row(rep, T, 'lamp 5')[2:] == ['0', '2', '0', '0', '0', '2', '0'])
    w = world(silent=True)
    code, rep, _ = run(w, '--tests', 'restart', '--restarts', '2', '--restart-button', BUTTON)
    check('restart: no restart without a known color before', 'press' not in [s for _, s, _ in w.calls] and row(rep, T, 'lamp 5')[-1] == '2')
    w = world(never_back=True)
    code, rep, err = run(w, '--tests', 'colors,restart', '--rounds', '1', '--restarts', '3',
                         '--restart-button', BUTTON)
    check('restart: stops when the bridge stays away', code == 1 and [s for _, s, _ in w.calls].count('press') == 1
          and 'did not come back' in rep and not [1 for _, s, away in w.when if away and s.startswith('turn_')] and row(rep, 'Put back as before', 'lamp 5')[1] == 'NO')
    w = world(lamps={5: bytes([0, 0, 0, 0, 0, 0])})
    w.entity.update(state='off')
    code, rep, _ = run(w, '--tests', 'restart', '--restarts', '1', '--restart-button', BUTTON)
    names = [s for s, _ in to_lamps(w)]
    check('restart: a lamp that is off is switched on first, and off at the end', row(rep, T, 'lamp 5')[2] == '1' and code == 0
          and P + 'fastcon_lamp_set' in names[:names.index('press')] and w.lamps[5][0] == 0)
    for faults, text in (({'button_device': 'dev2'}, 'does not belong'), ({'no_admin': True}, 'administrator')):
        w = world(**faults)
        code, _, err = run(w, '--tests', 'restart', '--restart-button', BUTTON)
        check(f'restart: the button must be on the lamp\'s bridge ({text})', code == 1 and text in err and not to_lamps(w))
    code, rep, _ = run(world(button_dead=True), '--tests', 'restart', '--restart-button', BUTTON)
    check('restart: a button that restarts nothing is noticed', code == 1 and 'no restart was seen' in rep)
    for change in ({'device_class': None}, {'friendly_name': 'Factory reset'}, {'icon': 'mdi:restart-alert'}):
        w = world()
        w.button.update(change)
        code, _, err = run(w, '--tests', 'restart', '--restart-button', BUTTON)
        check(f'restart: refuses a button with {change}', code == 1 and not to_lamps(w) and 'factory reset' in err)

    # Forward flag
    F = 'Forward flag'
    code, rep, _ = run(world(), '--tests', 'forward', '--probes', '5')
    check('forward: counts copies each way', row(rep, F, 'allowed') == ['allowed', '5', '5', '35', '0']
          and row(rep, F, 'not allowed') == ['not allowed', '5', '0', '0', '0'] and 'none was heard when not' in rep)
    code, rep, _ = run(world(sum_too_early=True), '--tests', 'forward', '--probes', '1')
    check('forward: a sum cut short is no zero', row(rep, F, 'not allowed')[-1] == '1' and 'Too few to tell' in rep)
    for copies, text in (([1, 0] * 4 + [0, 0], 'none was heard when not'), ([1, 0] * 3 + [0, 0] * 2, 'no clear difference'),
                         ([1, 0] * 4 + [1, 1], 'no clear difference'), ([1, 1] * 5, 'Copies were heard although'),
                         ([0, 0] * 5, 'Nothing proven'), ([1, 0] * 4, 'Too few to tell: it takes')):
        check(f'forward: verdict "{text}" for {copies}', text in lt.forward_verdict({1: copies[::2], 0: copies[1::2]}))
    code, rep, _ = run(world(no_echo_watch=True), '--tests', 'forward')
    check('forward: without echo_watch it is not tested', '- forward: `echo_watch` is off' in rep and '### Forward flag' not in rep)

    # Compare
    C = 'One bridge against two linked'
    w = world(lamps={5: bytes([50, 0, 255, 0, 0, 0]), 6: bytes(6)}, silent_at_1=(6,))
    args = ('--tests', 'compare', '--questions', '3', '--link-entity', LINK, )
    code, rep, _ = run(w, *args, lamp=('5=' + LIGHT, '6=light.other_1'))
    part = rep.split('### ' + C)[1]
    check('compare: answers per setup', '| lamp 5 | one bridge | 3 of 3 |' in part and '| lamp 5 | two linked | 3 of 3 |' in part
          and '| lamp 6 | one bridge | 0 of 3 | - | - | 3 | 0 | 0 |' in part and '| lamp 6 | two linked | 3 of 3 |' in part)
    check('compare: which bridge heard it', '| lamp 6 | two linked | 0 of 3 | 3 of 3 |' in part)
    check('compare: signal per bridge', '| lamp 5 | -78/-70/-61 | -61/-61/-61 |' in part and '| lamp 6 | not known | -61/-61/-61 |' in part)
    check('compare: changes no lamp', not [1 for d, s, _ in w.calls if d == 'light' or 'lamp_set' in s or 'lamp_raw' in s])
    asks = [s.removeprefix(P) for _, s, d in w.calls if d.get('light_ids') == [5] and s.endswith('query') or
            s.endswith('query_state') and d['light_ids'] == [5]][1:]
    check('compare: setups take turns, the order swaps', asks == [
        'fastcon_query_state', 'fastcon_query_state', 'bridge_link_query',
        'fastcon_query_state', 'bridge_link_query', 'fastcon_query_state',
        'fastcon_query_state', 'fastcon_query_state', 'bridge_link_query'])
    names = [s for _, s, _ in w.when]
    gaps = [t for t, s, _ in w.when[names.index(P + 'fastcon_link_stats_reset'):] if s == P + 'fastcon_query_state']
    check('compare: late answers get no chance to count for the next question',
          min(b - a for a, b in zip(gaps, gaps[1:])) >= (lt.ANSWER_WAIT + lt.SETTLE) * SCALE * 0.98)
    code, rep, _ = run(world(link_refuses=True), *args)
    check('compare: a refused question is "not asked"', '| lamp 5 | two linked | 0 of 0 | - | - | 0 | 3 | 0 |' in rep)
    code, rep, _ = run(world(), '--tests', 'compare', '--questions', '2')
    check('compare: works with one bridge', '| lamp 5 | one bridge | 2 of 2 |' in rep and '- two linked bridges' in rep)

    for value, title in (('second', 'Second bridge plugged in again'), ('first', 'First bridge plugged in again'), (None, 'First bridge plugged in again')):
        w = world()
        code, rep, err = run_with_hands(w, *args, '--dropout', *([value] if value else []))
        part = rep.split('### Second bridge unplugged')[-1].split('\n### ')[0]
        check(f'dropout {value}: measured to the end', code == 0 and '### ' + title in rep
              and ('Second bridge unplugged' in rep) == (value != 'first') and ('First bridge unplugged' in rep) == (value != 'second'))
        if value != 'first':
            check('dropout: one bridge alone while the second is away', '| one bridge | 3 of 3 |' in part and 'two linked' not in part)
        if value != 'second':
            check('dropout: how long each thing took, and the lamp is as before', all(
                re.fullmatch(r'\d+ s', row(rep, 'First bridge unplugged', x)[1]) for x in ('bridge back', 'first answer', 'two bridges'))
                and row(rep, 'Put back as before', 'lamp 5')[1] == 'yes' and w.lamps[5] == bytes([0x32, 0, 255, 0, 0, 0]))
            check('dropout: nothing is sent while the first bridge is away', not [1 for _, _, away in w.when if away])
    hands_wait, lt.HANDS_WAIT = lt.HANDS_WAIT, 60
    code, rep, err = run_with_hands(world(), '--tests', 'colors,compare', '--rounds', '1', *args[2:], '--dropout', 'first', gone=True)
    check('dropout: a first bridge that stays away ends the run, with a report', code == 1 and 'did not come back after it was' in rep
          and row(rep, 'Put back as before', 'lamp 5')[1] == 'NO' and 'Plug the first bridge in again: without' in err)
    lt.HANDS_WAIT = hands_wait
    bridge = lt.Bridge(None, None, 'x', [lt.Lamp(5, LIGHT)])
    bridge.online = lambda: False
    check('compare: an offline bridge is not "no answer"', lt.ask_setup(bridge, None, 5, lt.ONE).outcome == 'offline')

    # Asking first, and what is refused
    for ok, tests in (((), 'colors'), (('--ok-lamps',), 'restart')):
        w = world()
        code, _, err = run(w, '--tests', tests, '--restart-button', BUTTON, ok=ok)
        check(f'nothing is sent without a yes ({tests})', code == 2 and not to_lamps(w) and 'ask the person' in err)
    w = world()
    code, _, err = run(w, '--check', ok=())
    check('--check sends nothing', code == 0 and not to_lamps(w) and 'Ready' in err)
    for text, lamps, extra in (('no lamp', (), ()), ('light ID 0', ('0=' + LIGHT,), ()), ('an unknown test', ('5=' + LIGHT,), ('--tests', 'pairing')),
                               ('a lamp as unused ID', ('5=' + LIGHT,), ('--tests', 'forward', '--unused-id', '5'))):
        w = world()
        check('refuses ' + text, run(w, *extra, lamp=lamps)[0] == 2 and not to_lamps(w))
    w = world()
    w.entity['attributes']['entity_id'] = ['light.a', 'light.b']
    check('refuses a Home Assistant group as a lamp', run(w)[0] == 1 and not to_lamps(w))
    other = world()
    server, url = serve(other)
    code, _, _ = run(world(redirect=url))
    server.shutdown()
    server.server_close()
    check('the token does not follow a redirect', code == 1 and not other.auth)

    # The report
    for typed in ('Shed corner', 'my-bridge', 'at 10.1.' + '2.3.', 'x' + TOKEN):
        code, rep, _ = run(world(), '--rounds', '1', '--firmware', typed)
        check(f'report: "{typed[:9]}" is removed', '(removed: ' in rep and not re.search(r'(?i)shed|my.bridge|10\.1\.2', rep))
    path = os.path.join(folder, 'r.md')
    code, _, _ = run(world(), '--rounds', '1', '--report', path)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        open_problem = lt.main(['--check-report', path])
        with open(path) as f:
            text = f.read().replace(lt.TO_FILL_IN, 'Every color came.')
        with open(path, 'w') as f:
            f.write(text)
        fine = lt.main(['--check-report', path])
        with open(path, 'a') as f:
            f.write('see BE:28:4A:' + '12:99:77\n')
        address = lt.main(['--check-report', path])
    check('--check-report: unfinished, fine, with an address', (open_problem, fine, address) == (1, 0, 1)
          and 'Bluetooth address' in out.getvalue())
    print(f'{fails} failed' if fails else 'lamp_test: all passed')
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main())
