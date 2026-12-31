#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 MajorMaxdom
# Copyright (c) 2026 Chris Valentino
"""scripts/brmesh_import.py on synthetic exports only (made-up keys, names and placeholder addresses).

Fixtures are built here by encrypting made-up JSON with the app's fixed key, like the app does.
"""
import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, 'scripts', 'brmesh_import.py')
BASE = os.path.join(os.path.expanduser('~'), '.cache', 'linkable-hub-tests')
os.makedirs(BASE, exist_ok=True)
WORK = tempfile.mkdtemp(dir=BASE)

KEY1 = '1234abcd'   # made-up mesh keys
KEY2 = '0badf00d'
ADDR = '02:00:00:00:00:01'  # placeholder Bluetooth address (locally administered)
fails = 0


def encrypt(text):
    p = padding.PKCS7(128).padder()
    data = p.update(text.encode()) + p.finalize()
    e = Cipher(algorithms.AES(b'brgdbrgdbrgdbrgd'), modes.CBC(b'0392039203920300')).encryptor()
    return base64.b64encode(e.update(data) + e.finalize()).decode()


def backup(key=KEY1, devices=None, radar=None, radar_key=None):
    d = {'Ctrlkey': key, 'BleDv': devices if devices is not None else [
        {'addr': 2, 'name': 'Porch', 'type': 43169, 'did': ADDR, 'groupId': 0, 'index': 1},
        {'addr': 1, 'name': 'Kitchen', 'type': 43050, 'did': '020000000002', 'groupId': 0, 'index': 0},
    ], 'Group': [{'groupId': 0, 'groupName': 'All'}], 'Scene': []}
    if radar is not None:
        d['Radar_Dv'] = radar
        d['R_Ctrlkey'] = radar_key
    return json.dumps(d)


def write(name, text, mode='w'):
    p = os.path.join(WORK, name)
    with open(p, mode) as f:
        f.write(text)
    return p


def run(*args):
    r = subprocess.run([sys.executable, '-I', SCRIPT, *args], capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout, r.stderr


def check(name, cond, detail=''):
    global fails
    if cond:
        print(f'ok   {name}')
    else:
        fails += 1
        print(f'FAIL {name} {detail}')


def no_key(name, out, err, keys=(KEY1, KEY2)):
    both = (out + err).lower()
    check(f'{name}: key never printed', not any(k in both for k in keys))
    check(f'{name}: no address printed', '02:00:00' not in both and '020000000002' not in both)


try:
    # 1. Encrypted backup from Export.
    p = write('BRMESH_BACKUP20990101000000.json', encrypt(backup()))
    rc, out, err = run(p)
    check('backup: exit 0', rc == 0, err)
    check('backup: light 1 rgbcw', 'light_id: 1\n  name: "Kitchen"\n  light_type: rgbcw' in out, out)
    check('backup: light 2 rgbw', 'light_id: 2\n  name: "Porch"\n  light_type: rgbw' in out, out)
    check('backup: sorted by light ID', out.index('light_id: 1') < out.index('light_id: 2'))
    check('backup: fixed fields', out.count('controller_id: fastcon_controller') == 2
          and out.count('default_transition_length: 0s') == 2 and out.count('gamma_correct: 1.0') == 2)
    check('backup: following the replies is offered, not switched on', out.count('  # state_from_replies: true') == 2
          and '\n  state_from_replies' not in out, out)
    check('backup: key hint', 'mesh key found (not shown); use --secrets' in out)
    no_key('backup', out, err)

    # 2. Share QR text.
    share = json.dumps([{'a': 5, 'n': 'Desk', 't': 1, 'd': ADDR, 'v': '1'},
                        {'a': 6, 'n': 'Hall', 't': 3, 'd': ADDR}]) + ';' + KEY1
    rc, out, err = run(write('qr.txt', encrypt(share) + '\n'))
    check('qr: exit 0', rc == 0, err)
    check('qr: replies only for types that support it', out.count('# state_from_replies') == len(
        [l for l in out.splitlines() if l.strip() in ('light_type: rgbw', 'light_type: rgbcw')]), out)
    check('qr: types from index', 'light_id: 5\n  name: "Desk"\n  light_type: rgbw' in out
          and 'light_id: 6\n  name: "Hall"\n  light_type: cct' in out, out)
    check('qr: key found', 'mesh key found' in out)
    no_key('qr', out, err)

    # 3. Already decrypted backup (with a UTF-8 BOM).
    rc, out, err = run(write('decoded.json', '\ufeff' + backup()))
    check('decrypted json: exit 0 and lights', rc == 0 and 'light_id: 2' in out, err)
    no_key('decrypted json', out, err)
    old = json.dumps({'meshKey': KEY1, 'BleDv': [{'addr': 8, 'name': 'Old', 'type': 43169}]})
    rc, out, err = run(write('old-decoded.json', old))
    check('decoded meshKey: key and light', rc == 0 and 'mesh key found' in out and 'light_id: 8' in out, out + err)

    # 4. setting.xml: key only.
    xml = f'<?xml version="1.0" encoding="utf-8"?>\n<map>\n<string name="ctrlKey">{KEY1}</string>\n</map>\n'
    sec = os.path.join(WORK, 'xml-secrets.yaml')
    rc, out, err = run(write('setting.xml', xml), '--secrets', sec)
    check('xml: exit 0', rc == 0, err)
    check('xml: no lights', '# light: (no lights in this export)' in out, out)
    check('xml: written', f'mesh key written to {sec}' in out)
    no_key('xml', out, err)

    # 5. Two meshes; radar light 1 clashes with the main mesh.
    radar = [{'addr': 1, 'name': 'Radar A', 'type': 43050}, {'addr': 9, 'name': 'Radar B', 'type': 43168}]
    p = write('multi.txt', encrypt(backup(radar=radar, radar_key=KEY2)))
    rc, out, err = run(p)
    check('multi: says two meshes', 'holds 2 meshes' in out and 'fastcon_mesh_key_2' in out, out)
    check('multi: radar light printed', '  light_id: 9\n  name: "Radar B"\n  light_type: rgb' in out, out)
    check('multi: clash commented', '# light ID 1 is also used in mesh 1' in out and '#   light_id: 1' in out, out)
    check('multi: key ring hint', 'fastcon_set_light_kvno(light_ids, 2)' in out)
    sec = os.path.join(WORK, 'multi-secrets.yaml')
    rc, out, err = run(p, '--secrets', sec)
    txt = open(sec).read()
    check('multi: both keys written', f'fastcon_mesh_key: "{KEY1}"' in txt and f'fastcon_mesh_key_2: "{KEY2}"' in txt)
    no_key('multi', out, err)

    # 6. Unknown light type and a skipped socket, a duplicate ID and an ID above 255.
    devs = [{'addr': 3, 'name': 'Odd lamp', 'type': 49999}, {'addr': 4, 'name': 'Plug', 'type': 44181},
            {'addr': 3, 'name': 'Twin', 'type': 43050}, {'addr': 300, 'name': 'Far', 'type': 43050},
            {'addr': 7, 'name': f'Lamp {ADDR} at 10.0.0.1', 'type': 43050}]
    rc, out, err = run(write('mixed.txt', encrypt(backup(devices=devs))))
    check('unknown: comment', '# type 49999 unknown, check docs/FEATURE_MATRIX.md' in out, out)
    check('unknown: default rgbcw', 'name: "Odd lamp"\n  light_type: rgbcw\n' in out, out)
    check('socket: skipped', '# skipped: "Plug" (light ID 4): socket/relay, not a light' in out, out)
    check('socket: not a light entry', 'light_id: 4' not in out)
    check('duplicate: skipped', '# skipped: "Twin" (light ID 3): duplicate light ID' in out, out)
    check('above 255: skipped', '# skipped: "Far" (light ID 300)' in out and 'light_id: 300' not in out, out)
    check('address in name removed', '10.0.0.1' not in out and '(address removed)' in out, out)
    no_key('mixed', out, err)

    # 7. secrets.yaml: create 600, keep other lines, no overwrite without --force.
    p = write('b.txt', encrypt(backup()))
    sec = os.path.join(WORK, 'secrets.yaml')
    rc, out, err = run(p, '--secrets', sec)
    check('secrets: created', rc == 0 and f'mesh key written to {sec}' in out, err)
    check('secrets: mode 600', stat.S_IMODE(os.stat(sec).st_mode) == 0o600, oct(os.stat(sec).st_mode))
    check('secrets: content', open(sec).read() == f'fastcon_mesh_key: "{KEY1}"\n')
    no_key('secrets', out, err)
    rc, out, err = run(p, '--secrets', sec)
    check('secrets: same key unchanged', rc == 0 and 'already in' in out, out + err)
    sec2 = write('other-secrets.yaml', 'wifi_ssid: "x"\nfastcon_mesh_key: "00000001"  # old\napi_key: "y"')
    os.chmod(sec2, 0o640)
    rc, out, err = run(p, '--secrets', sec2)
    check('secrets: refuses different key', rc == 2 and 'use --force' in err
          and '00000001' in open(sec2).read(), out + err)
    check('secrets: refusal names no value', '00000001' not in out + err)
    check('secrets: still prints config on refusal', 'light_id: 1' in out)
    no_key('secrets refuse', out, err)
    rc, out, err = run(p, '--secrets', sec2, '--force')
    txt = open(sec2).read()
    check('secrets: --force replaces, keeps other lines',
          rc == 0 and txt == f'wifi_ssid: "x"\nfastcon_mesh_key: "{KEY1}"\napi_key: "y"', repr(txt))
    check('secrets: --force keeps mode', stat.S_IMODE(os.stat(sec2).st_mode) == 0o640)
    no_key('secrets force', out, err)
    sec0 = write('example-secrets.yaml', 'wifi_ssid: "x"\nfastcon_mesh_key: "00000000"\n')
    rc, out, err = run(p, '--secrets', sec0)
    check('secrets: the example placeholder is replaced without --force',
          rc == 0 and open(sec0).read() == f'wifi_ssid: "x"\nfastcon_mesh_key: "{KEY1}"\n', out + err)
    sec3 = write('append-secrets.yaml', 'wifi_ssid: "x"')
    rc, out, err = run(p, '--secrets', sec3)
    check('secrets: appended after last line', open(sec3).read() == f'wifi_ssid: "x"\nfastcon_mesh_key: "{KEY1}"\n')

    # 7b. secrets.yaml edge cases.
    sec4 = write('case-secrets.yaml', f'fastcon_mesh_key: "{KEY1.upper()}"\n')
    before = os.stat(sec4).st_ino
    rc, out, err = run(p, '--secrets', sec4)
    check('secrets: existing key compared case-insensitively', rc == 0 and 'already in' in out
          and os.stat(sec4).st_ino == before, out + err)
    sec5 = write('quoted-secrets.yaml', f'"fastcon_mesh_key": "{KEY1}"\nother: 1\n')
    rc, out, err = run(p, '--secrets', sec5)
    check('secrets: quoted key name matched', rc == 0 and 'already in' in out
          and open(sec5).read().count('fastcon_mesh_key') == 1, out + err)
    sec6 = write('squoted-secrets.yaml', "'fastcon_mesh_key': '00000001'\n")
    rc, out, err = run(p, '--secrets', sec6)
    check('secrets: single-quoted key name conflicts, no duplicate', rc == 2
          and open(sec6).read().count('fastcon_mesh_key') == 1, out + err)
    # Atomic replace: the file is a new inode (an in-place write would keep it), mode kept.
    sec7 = write('atomic-secrets.yaml', 'wifi_ssid: "x"\n')
    os.chmod(sec7, 0o600)
    ino = os.stat(sec7).st_ino
    rc, out, err = run(p, '--secrets', sec7)
    check('secrets: written via temp file + rename', rc == 0 and os.stat(sec7).st_ino != ino
          and stat.S_IMODE(os.stat(sec7).st_mode) == 0o600, out + err)
    check('secrets: no temp files left', not [f for f in os.listdir(WORK) if f.startswith('.secrets-')])
    check('secrets: 600 file gives no warning', 'warning' not in err, err)
    # Group-readable existing file: warning on stderr, no key.
    sec8 = write('readable-secrets.yaml', 'wifi_ssid: "x"\n')
    os.chmod(sec8, 0o644)
    rc, out, err = run(p, '--secrets', sec8)
    check('secrets: readable file warned', rc == 0 and 'can be read by other users' in err, err)
    no_key('secrets readable', out, err)
    # Symlink: the target is updated, the link stays a link.
    target_dir = os.path.join(WORK, 'real')
    os.makedirs(target_dir)
    target = os.path.join(target_dir, 'secrets.yaml')
    with open(target, 'w') as f:
        f.write('wifi_ssid: "x"\n')
    os.chmod(target, 0o600)
    link = os.path.join(WORK, 'link-secrets.yaml')
    os.symlink(target, link)
    rc, out, err = run(p, '--secrets', link)
    check('secrets: symlink kept', os.path.islink(link) and os.path.realpath(link) == target, out + err)
    check('secrets: symlink target written', f'fastcon_mesh_key: "{KEY1}"' in open(target).read()
          and stat.S_IMODE(os.stat(target).st_mode) == 0o600)
    check('secrets: says via symlink', '(via symlink)' in out, out)
    check('secrets: temp file in target dir cleaned', not [f for f in os.listdir(target_dir) if f != 'secrets.yaml'])
    # Not UTF-8: clean error, file untouched.
    sec9 = write('latin1-secrets.yaml', b'wifi_ssid: "caf\xe9"\n', 'wb')
    rc, out, err = run(p, '--secrets', sec9)
    check('secrets: non-UTF-8 refused cleanly', rc == 2 and 'not UTF-8' in err and 'Traceback' not in err, err)
    # A new file is created through the same atomic path with mode 600.
    sec10 = os.path.join(WORK, 'new', 'secrets.yaml')
    os.makedirs(os.path.dirname(sec10))
    rc, out, err = run(p, '--secrets', sec10)
    check('secrets: new file mode 600 (atomic)', rc == 0 and stat.S_IMODE(os.stat(sec10).st_mode) == 0o600
          and os.listdir(os.path.dirname(sec10)) == ['secrets.yaml'])

    # 7c. Lamp names cannot inject YAML or ESPHome substitutions.
    evil = ['plug\u2028injected_top_level: true #', 'lamp\u2029injected_b: 1', 'x\u0085injected_c: 2',
            'y\x9binjected_d', 'z\u200b\ufeffw', 'sub ${wifi_password}', 'q\r\ninjected_e: 3']
    devs = [{'addr': 30 + i, 'name': n, 'type': 43050} for i, n in enumerate(evil)]
    devs.append({'addr': 40, 'name': 'plug\u2028injected_f: true #', 'type': 44181})
    rc, out, err = run(write('evil.txt', encrypt(backup(devices=devs))))
    try:
        import yaml
        doc = yaml.safe_load(out)
        check('names: only light at top level', isinstance(doc, dict) and list(doc) == ['light']
              and len(doc['light']) == len(evil), out)
    except ImportError:
        print('skip names YAML parse (PyYAML missing)')
    check('names: no separators left', not any(c in out for c in '\u2028\u2029\u0085\x9b\u200b\ufeff'), repr(out))
    check('names: no substitution', '${' not in out, out)

    # 7f. The app's groups become group lights.
    def dev(addr, group, typ=43169, name=None):
        return {'addr': addr, 'name': name or f'Lamp {addr}', 'type': typ, 'groupId': group}
    devs = [dev(2, 1), dev(1, 1), dev(3, 2, name='Hall'), dev(4, 2), dev(5, 3), dev(6, 4), dev(7, 4, 43050),
            dev(8, 5), dev(200, 5), dev(9, 6, 43050), dev(10, 6, 43050), dev(11, 253), dev(12, 253), dev(13, 0),
            dev(14, 7), dev(15, 7, 44181)]
    data = json.loads(backup(devices=devs))
    data['Group'] = [{'groupId': i, 'groupName': n} for i, n in enumerate(
        ['All', 'Ceiling', 'hall', 'One', 'Mixed', 'Wide', 'Sub ${x}', 'With plug'])]
    data['Group'] += [{'groupId': 253, 'groupName': 'Temp'}, {'groupId': 1, 'groupName': 'Again'}, 'odd', {'groupId': 'x'}]
    rc, out, err = run(write('groups.txt', encrypt(json.dumps(data))), '--yaml')
    check('groups: exit 0', rc == 0 and 'Traceback' not in err, err)
    check('groups: ids, number and name', 'light_ids: [1, 2]\n  stored_group: 1 ' in out and 'name: "Ceiling"' in out, out)
    check('groups: name of a lamp gets a suffix', 'name: "hall (group)"' in out, out)
    check('groups: type_code only where needed', out.count('type_code: 43050') == 1 and 'type_code: 43169' not in out, out)
    for number, why in ((3, 'at least 2'), (4, 'different types'), (5, 'more than 103 apart'), (7, 'at least 2'),
                        (253, 'reserved')):
        check(f'groups: {number} left out', re.search(rf'# group {number} left out: .*{why}', out) is not None, out)
    check('groups: no "All", no duplicate', '"All"' not in out and 'Again' not in out and out.count('light_ids:') == 3, out)
    check('groups: no substitution', '${' not in out, out)
    try:
        import yaml
        entries = yaml.safe_load(out)['light']
        check('groups: valid YAML, unique names', len({e['name'].lower() for e in entries}) == len(entries), out)
    except ImportError:
        print('skip groups YAML parse (PyYAML missing)')
    # A device of the group that did not become one of its lights would follow stored_group unseen: no stored_group then.
    for what, extra, complete in (('skipped lamp', dev(300, 1), False), ('plug', dev(20, 1, 44181), False),
                                  ('no light ID', dev(None, 1), False), ('ID also in another group', dev(3, 1), False),
                                  ('ID first in another group', dev(2, 2), False),
                                  ('same lamp twice', dev(2, 1), True), ('group number as text', dev(300, '1'), False), ('skipped lamp elsewhere', dev(300, 2), True)):
        data = json.loads(backup(devices=[dev(1, 1), dev(2, 1), dev(3, 2), extra]))
        data['Group'] = [{'groupId': 1, 'groupName': 'Ceiling'}, {'groupId': 2, 'groupName': 'Hall'}]
        rc, out, err = run(write('part.txt', encrypt(json.dumps(data))), '--yaml')
        check(f'groups, {what}: still a group light', rc == 0 and 'light_ids: [1, 2]\n' in out, out)
        check(f'groups, {what}: stored_group only for the exact group',
              ('  stored_group: 1 ' in out, 'no stored_group: group 1 ' in out) == (complete, not complete), out)
    rc, out, err = run(write('nogroups.txt', encrypt(backup())))
    check('groups: none printed without lamps in one', 'light_ids' not in out and '# The groups' not in out, out)

    # 7d. Odd JSON numbers: clean errors.
    for name, text in {'bignum.json': '{"Ctrlkey": "x", "BleDv": [{"addr": ' + '9' * 5000 + '}]}',
                       'inf.json': '{"Ctrlkey": "x", "BleDv": [{"addr": 1e999, "type": NaN}]}',
                       'deep.json': '[' * 100000}.items():
        rc, out, err = run(write(name, text))
        check(f'odd json {name}: no traceback', rc in (0, 1) and 'Traceback' not in err, err[-300:])

    # 7e. PKCS7 padding is checked: bad padding is refused even though stripping 5 bytes would leave valid JSON.
    e = Cipher(algorithms.AES(b'brgdbrgdbrgdbrgd'), modes.CBC(b'0392039203920300')).encryptor()
    bad = base64.b64encode(e.update(b'{"Ctrlkey":"1234abcd","BleDv":[]}' + b' ' * 10 + b'AAAA\x05') + e.finalize()).decode()
    rc, out, err = run(write('badpad.txt', bad))
    check('padding: bad PKCS7 refused', rc == 1 and 'could not decrypt' in err, out + err)

    # 8. --yaml: stdout parses as YAML with only the light list; messages on stderr.
    rc, out, err = run(p, '--yaml')
    try:
        import yaml
        doc = yaml.safe_load(out)
        check('--yaml: valid YAML', isinstance(doc, dict) and len(doc['light']) == 2
              and doc['light'][0]['light_id'] == 1, out)
    except ImportError:
        print('skip --yaml parse (PyYAML missing)')
    check('--yaml: messages on stderr', 'mesh key found' in err and 'mesh key found' not in out)

    # 9. Garbage and wrong input: clean error, exit 1, no contents echoed.
    cases = {
        'garbage.txt': 'SECRETWORD not base64 at all !!!',
        'wronglen.txt': base64.b64encode(b'SECRETWORD123').decode(),
        'wrongkey.txt': base64.b64encode(b'SECRETWORD123456' * 2).decode(),
        'empty.txt': '   ',
        'otherjson.json': '{"SECRETWORD": 1}',
        'badjson.json': '{"Ctrlkey": SECRETWORD',
        'badxml.xml': '<map><SECRETWORD',
    }
    for name, text in cases.items():
        rc, out, err = run(write(name, text))
        check(f'garbage {name}: exit 1 with error', rc == 1 and err.startswith('error: ') and out == '', out + err)
        check(f'garbage {name}: contents not echoed', 'SECRETWORD' not in out + err and 'Traceback' not in err)
    rc, out, err = run(write('binary.bin', b'\xff\xfe\x00SECRETWORD', 'wb'))
    check('garbage binary: exit 1', rc == 1 and 'SECRETWORD' not in err, err)
    rc, out, err = run(os.path.join(WORK, 'missing.txt'))
    check('missing file: exit 1', rc == 1 and err.startswith('error: '), err)
    # 10. The importer and the firmware give every device type the same light_type, and no other device is a light.
    sys.path.insert(0, os.path.dirname(SCRIPT))
    import brmesh_import
    with open(os.path.join(os.path.dirname(SCRIPT), '../components/fastcon/fastcon_types.h')) as f:
        header = f.read()
    names = {'RGBCW': 'rgbcw', 'RGBW': 'rgbw', 'RGB': 'rgb', 'W': 'dimmable', 'CW': 'cct'}
    firmware = {int(i): names[cls] for cls, ids in re.findall(r'\b(\w+)_IDS\[\] = \{([^}]*)\}', header)
                for i in ids.split(',')}
    differ = sorted(set(firmware.items()) ^ set(brmesh_import.LIGHT_TYPES.items()))
    check('type IDs: same as fastcon_types.h', not differ, str(differ))
    others = set().union(*brmesh_import.OTHER_TYPES.values())
    check('type IDs: no light is also another device', not others & set(firmware), str(others & set(firmware)))
    # 11. The importer's limits for group lights are those of light.py.
    with open(os.path.join(os.path.dirname(SCRIPT), '../components/fastcon/light.py')) as f:
        light_py = f.read()
    check('group limits: same as light.py',
          f'GROUP_SPAN = {brmesh_import.GROUP_SPAN}\n' in light_py
          and f'CONF_STORED_GROUP): cv.int_range(min=1, max={brmesh_import.MAX_STORED_GROUP})' in light_py
          and 'GROUP_TYPE_CODES = {"rgbw": %d}' % brmesh_import.GROUP_TYPE_CODES['rgbw'] in light_py)

    # 12. What the add-on takes from it as well: device IDs and groups.
    read = brmesh_import.parse_export
    share = json.dumps([{'a': 5, 'n': 'Desk', 't': 1, 'd': '02:00:00:AA:00:01'}]) + ';' + KEY1
    mesh = read(encrypt(share))[0]
    check('share: device ID, no groups', mesh['lights'][0]['device_id'] == '020000aa0001' and mesh['lights'][0]['group'] is None
          and mesh['groups'] == {}, str(mesh['lights']))
    text = json.dumps({'Ctrlkey': KEY1, 'Group': [{'groupId': 0, 'groupName': 'All'}, {'groupId': 3, 'groupName': 'Path'}, 'x',
                                                  {'groupId': 3, 'groupName': 'Again'}, {'groupId': 9, 'groupName': 'Empty'}],
                       'BleDv': [{'addr': 1, 'name': 'A', 'groupId': 3, 'did': '000000000000'}, {'addr': 2, 'name': 'B', 'groupId': 0},
                                 {'addr': 3, 'name': 'C', 'groupId': 4, 'did': 5}, {'addr': 4, 'name': 'D', 'groupId': 300}]})
    mesh = read(text)[0]
    check('backup: groups', [l['group'] for l in mesh['lights']] == [3, None, 4, None]
          and mesh['groups'] == {3: 'Path', 4: 'Group 4'}, str(mesh['groups']))
    check('backup: odd device IDs left out', all(l['device_id'] is None for l in mesh['lights']))

    # 13. Input made to do harm.
    def refused(text):
        try:
            read(text)
        except brmesh_import.ExportError as e:
            return 'SECRETWORD' not in str(e)
        return False
    check('xml: no document type', refused('<!DOCTYPE m [<!ENTITY a "SECRETWORD">]><map><string name="ctrlKey">&a;</string></map>')
          and refused('<?xml version="1.0"?><!-- x --><!ENTITY a "b"><map/>'))
    many = [{'addr': i % 255 + 1, 'name': 'x', 'type': 43050} for i in range(2001)]
    check('too many devices refused', refused(json.dumps({'Ctrlkey': KEY1, 'BleDv': many})))
    name = read('{"Ctrlkey": "1234abcd", "BleDv": [{"addr": 1, "name": "a\\ud800b"}]}')[0]['lights'][0]['name']
    check('names: half a character left out', name == 'a b', repr(name))

    # 14. Other scripts use these three.
    clean, whole, valid = brmesh_import._clean_name, brmesh_import._int, brmesh_import._valid_key
    check('helpers: names', [clean(*x) for x in ((None, 4), ('', None), (' a\nb\u2028c ', 1), ('${x}', 1), (ADDR, 1), ('x' * 70, 1), (7, 1))]
          == ['BRMesh light 4', 'Unnamed device', 'a b c', '$ {x}', '(address removed)', 'x' * 64, '7'])
    check('helpers: numbers', [whole(x) for x in (5, '5', ' 7 ', True, None, 'x', float('inf'), 2.9)] == [5, 5, 7, None, None, None, None, 2])
    check('helpers: keys', [valid(x) for x in (' 1234ABCD ', KEY2, '1234abc', '1234abcg', 5, None)] == ['1234abcd', KEY2, None, None, None, None])
finally:
    shutil.rmtree(WORK, ignore_errors=True)

if fails:
    print(f'{fails} check(s) failed')
    sys.exit(1)
print('brmesh_import tests passed')
