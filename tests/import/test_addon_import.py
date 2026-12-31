#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zoft123
# SPDX-License-Identifier: GPL-3.0-or-later
"""scripts/addon_import.py on made-up add-on data (invented key, names and placeholder address)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, 'scripts', 'addon_import.py')
WORK = tempfile.mkdtemp()
KEY = '1234abcd'
fails = 0


def check(name, cond, detail=''):
    global fails
    print(('ok   ' if cond else 'FAIL ') + name + ('' if cond else f' {detail}'))
    fails += not cond


def lamp(i, name, kind='rgbw', code=43169, **more):
    return dict({'light_id': i, 'name': name, 'kind': kind, 'type_code': code, 'supports_cwww': kind == 'rgbcw',
                 'color_interlock': True, 'did': '020000000001'}, **more)


def state(**more):
    return dict({'version': 2, 'mesh_key': KEY, 'lights': [
        lamp(1, 'Porch'), lamp(2, 'Porch'), lamp(3, 'Hall', 'rgbcw', 43050), lamp(4, 'Stairs', 'rgbcw', 43050),
        lamp(200, 'Shed')], 'controllers': [{'name': 'Front Bridge', 'light_ids': None}], 'groups': [
        {'group_id': 0, 'name': 'All', 'light_ids': [1, 2, 3, 4, 200]},
        {'group_id': 1, 'name': 'Porch lamps', 'light_ids': [2, 1]},
        {'group_id': 2, 'name': 'Hall', 'light_ids': [3, 4]},
        {'group_id': 3, 'name': 'Mixed', 'light_ids': [1, 3]},
        {'group_id': 4, 'name': 'Far', 'light_ids': [1, 200]},
        {'group_id': 5, 'name': 'Alone', 'light_ids': [1]}], 'scenes': [], 'settings': {}}, **more)


def run(data, *args):
    p = os.path.join(WORK, 'state.json')
    with open(p, 'w', encoding='utf-8') as f:
        f.write(data if isinstance(data, str) else json.dumps(data))
    r = subprocess.run([sys.executable, '-I', SCRIPT, p, *args], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout, r.stderr


try:
    rc, out, err = run(state())
    check('runs', rc == 0, err)
    check('mesh key and device IDs never shown', KEY not in out + err and '020000000001' not in out + err)
    check('node name and friendly name kept', '  name: front-bridge\n  friendly_name: "Front Bridge"\n' in out)
    check('the add-on leaves the file alone', '\n# manual_config: true\n' in out)
    check('the add-on\'s secret names are used', all(f'!secret {s}' in out for s in (
        'mesh_key', 'api_encryption_key', 'ota_password', 'wifi_ssid', 'wifi_password')))
    check('the firmware tells its version', '\n  components: [fastcon, linkable_firmware]\n\nlinkable_firmware:\n' in out)
    check('duplicate names get the light ID, as in the add-on', 'name: "Porch (1)"' in out and 'name: "Porch (2)"' in out)
    check('color_interlock is not written', 'color_interlock' not in out)
    check('following the replies is offered for the lamps, not switched on', out.count('  # state_from_replies: true') == out.count('  light_id: ')
          and '\n  state_from_replies' not in out)
    check('RGBW group', 'light_ids: [1, 2]\n  name: "Porch lamps"\n  light_type: rgbw\n  default' in out)
    check('RGBCW group has its type, and a free name',
          'light_ids: [3, 4]\n  name: "Hall (group)"\n  light_type: rgbcw\n  type_code: 43050\n' in out)
    check('groups the firmware refuses are left out and named',
          all(f'group "{n}" left out' in err and f'# group "{n}" left out' in out for n in ('Mixed', 'Far', 'Alone'))
          and out.count('light_ids:') == 2)
    check('the app\'s "All" group is not a group light', 'name: "All"' not in out)
    check('All Lights left out for mixed types', '"All Lights" left out' in err)

    rc, out, _ = run(state(lights=[lamp(1, 'A'), lamp(2, 'B')], groups=[]))
    check('All Lights as a group light', 'light_ids: [1, 2]\n  name: "All Lights"' in out)
    rc, out, _ = run(state(lights=[lamp(1, 'A'), lamp(2, 'B')], groups=[],
                           settings={'include_all_lights_entity': False}))
    check('All Lights only if the add-on had it', 'All Lights' not in out)
    rc, out, _ = run(state(controllers=[{'name': 'One', 'light_ids': [1]}, {'name': 'Two', 'light_ids': [3, 4]}]))
    one, two = out.split('---\n')
    check('each controller gets its own lamps', 'light_id: 1\n' in one and 'light_id: 3' not in one
          and 'light_id: 3' in two and 'light_id: 1\n' not in two)
    rc, out, _ = run(state(lights=[lamp(1, 'A', 'rgb', 43168, supports_cwww=True), {'light_id': 2, 'name': 'B'},
                                   lamp(300, 'C'), 'x'], groups=[]))
    check('replies only for types that support it', '# state_from_replies' not in out.split('light_id: 2\n')[0])
    check('odd entries', rc == 0 and 'supports_cwww: true' in out and 'light_type: rgbw' in out and '300' not in out)
    rc, out, _ = run(state(lights=[lamp(1, 'x"\n- platform: evil ${a}')], groups=[]))
    check('a name can not break out of its string', '\n- platform: evil' not in out and '${' not in out)

    rc, out, _ = run(state(lights=[lamp(1, 'all lights'), lamp(2, 'B')],
                           groups=[{'group_id': 1, 'name': 'All Lights', 'light_ids': [1, 2]}]))
    check('a lamp and a group named like All Lights get other names', all(out.count(f'name: "{n}"') == 1 for n in (
        'all lights (1)', 'All Lights (group)', 'All Lights')))
    rc, out, err = run(state(lights=[lamp(i, f'L{i}') for i in (0, 1, 104, 255, 256)], groups=[
        {'group_id': 1, 'name': 'Widest', 'light_ids': [1, 104, 256]}, {'group_id': 192, 'name': 'Last', 'light_ids': [1, 104]},
        {'group_id': 193, 'name': 'Sensor', 'light_ids': [1, 104]}]))
    check('light IDs 1 to 255', [l for l in out.splitlines() if 'light_id:' in l] == [
        f'  light_id: {i}' for i in (1, 104, 255)])
    check('a group can span 104 IDs', 'light_ids: [1, 104]\n  name: "Widest"' in out)
    check('app groups 1 to 192', 'name: "Last"' in out and 'Sensor' not in out + err)
    check('All Lights left out when the IDs are too far apart', '"All Lights" left out: its light IDs' in err)
    rc, out, _ = run(state(lights=[lamp(1, 'A'), lamp(105, 'B')], groups=[]))
    check('105 IDs are too many', 'light_ids:' not in out)
    rc, out, _ = run(state(controllers=[{'name': 'a' * 31}]))
    ssid = out.split('ssid: "')[1].split('"')[0]
    check('the fallback Wi-Fi name fits', len(ssid) == 32 and ssid.endswith('-fallback'), ssid)

    download = state()
    del download['version'], download['groups']
    rc, out, err = run(download)
    check('the downloaded configuration works, and missing groups are mentioned', rc == 0 and 'light_id: 1' in out
          and 'this file has no groups' in err)
    check('no such message when there are groups', 'this file has no groups' not in run(state())[2])

    for what, bad in (('no JSON', 'nope'), ('other JSON', '{"a": 1}'), ('a list', '[]'),
                      ('a bad controller name', state(controllers=[{'name': '../x'}])),
                      ('a bad board', state(controllers=[{'name': 'a', 'board': 'x\ny: 1'}])),
                      ('no controllers', state(controllers=[]))):
        rc, out, err = run(bad)
        check(f'{what} is refused without a traceback', rc == 1 and not out and 'Traceback' not in err, err)

    d, sec = os.path.join(WORK, 'out'), os.path.join(WORK, 'secrets.yaml')
    rc, out, err = run(state(), '--out', d, '--secrets', sec)
    path = os.path.join(d, 'front-bridge.yaml')
    check('--out writes the file, --secrets the key', rc == 0 and os.path.exists(path)
          and open(sec).read() == f'mesh_key: "{KEY}"\n' and KEY not in out + err + open(path).read(), err)
    with open(path, 'w') as f:
        f.write('mine')
    rc, _, err = run(state(), '--out', d)
    check('an existing file is kept', rc == 2 and open(path).read() == 'mine')
    rc, _, _ = run(state(), '--out', d, '--force')
    check('--force replaces it', rc == 0 and 'front-bridge' in open(path).read())
    rc, _, err = run(state(mesh_key='0badf00d'), '--secrets', sec)
    check('a different key is kept', rc == 2 and KEY in open(sec).read() and KEY not in err)
    rc, _, err = run(state(mesh_key='', scenes=[{}], settings={'adv_repeats': 5}))
    check('missing key, scenes and timing are mentioned', rc == 0 and all(
        t in err for t in ('no valid mesh key', '1 scene(s)', 'timing')))
finally:
    shutil.rmtree(WORK, ignore_errors=True)
sys.exit(1 if fails else 0)
