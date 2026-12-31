# SPDX-FileCopyrightText: 2025-2026 Chris Valentino
# SPDX-FileCopyrightText: 2026 Zoft123
# SPDX-FileCopyrightText: 2026 MajorMaxdom
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads the BRMesh Android app's export: networks ("meshes") with their key, lamps and groups, and the `light:` block for them.

scripts/brmesh_import.py is the command line for this. The add-on's import page uses it too, through importers.py.
The text comes from outside: it is checked strictly, and error messages never repeat any of it.

Needs the `cryptography` package; pycryptodome works too.

Provenance (see CREDITS.md):
  - tofuweasel (2025-12, his BRMeshPro importers import_config.py / import_via_ha.py and the firmware's
    backup reader): decryption of the Export file (base64, AES-128-CBC with the app's fixed key and IV, PKCS7) and
    the backup fields (Ctrlkey / meshKey, BleDv with addr, name, type).
  - Zoft123 (MIT, ha-esp-ble-bridge rootfs/app/brmesh_export.py, 2026): the Share QR format and its type index,
    setting.xml (ctrlKey), the second "radar" mesh (Radar_Dv / R_Ctrlkey), the device ID and group fields (did, groupId,
    Group with groupId and groupName), and the device type tables LIGHT_TYPES / OTHER_TYPES, copied below.
"""
import base64
import binascii
import collections
import json
import re
import unicodedata
import xml.etree.ElementTree as ET

# --- tofuweasel: the fixed AES key and IV of the app's export format, needed to read your own export. Found by
# studying the app (CREDITS.md). It is the same for every user and is not anyone's mesh key.
AES_KEY = b'brgdbrgdbrgdbrgd'
AES_IV = b'0392039203920300'

MAX_FILE_BYTES = 4 * 1024 * 1024  # a real export is a few kB
MAX_DEVICES = 2000                # in one list; a mesh has 255 light IDs, the rest are sockets, remotes and the like
MAX_GROUP_ID = 255                # a lamp stores its group in one byte
MAX_LIGHT_ID = 255                # light_id range of the fastcon light platform (extended IDs not supported)
CONTROLLER_ID = 'fastcon_controller'
# Limits of a group light in components/fastcon/light.py (tests/import checks them): the IDs one command can span, the
# highest group number, and the device type that light_type stands for without type_code.
GROUP_SPAN = 104
MAX_STORED_GROUP = 252
GROUP_TYPE_CODES = {'rgbw': 43169}

# --- Zoft123 (MIT): device type tables ----------------------------------------------------------------
# Values are this project's light_type names. The same IDs as components/fastcon/fastcon_types.h (tests/import checks
# it). Only 43169 has been seen on a real lamp; the others are unverified.
LIGHT_TYPES = {
    **dict.fromkeys((43050, 43709, 44235, 44483, 44493, 44935), 'rgbcw'),
    43169: 'rgbw',
    43168: 'rgb',
    **dict.fromkeys((43051, 43745, 43754, 44495, 44838, 45544, 45546, 45548, 45550, 45552), 'cct'),
    **dict.fromkeys((43049, 43759, 44060, 44601, 44876, 45543, 45545, 45547, 45549, 45551, 45559, 45655, 45776),
                    'dimmable'),
    # tofuweasel: these four are only in the vendor app's tables (seen in app analysis), not in Zoft123's.
    45856: 'rgbcw', 45855: 'dimmable', 45852: 'cct', 45854: 'cct',
}
OTHER_TYPES = {
    'socket/relay': {44181, 45124, 45485, 45495, 44180, 44167, 44164, 44165, 44166, 43474, 45746, 43525, 44624,
                     43463, 43462, 44063, 43680, 45399, 45401, 45402, 45733, 45767, 44606, 44607},
    'curtain': {43499, 44113, 44112, 44243, 44111, 44724, 44726, 44725, 45153, 45610},
    'panel/remote': {43473, 43472, 43461, 43733, 43734, 43459, 43518, 44199, 45764, 44211, 43981},
    'sensor': {43505, 43516, 43791, 45659, 43808, 44207, 43951, 44571, 45652, 44603, 44895, 44880, 44274},
    'gateway/AC': {43500, 45106, 10058, 44939, 21028, 45525, 44602, 21025, 43756, 43919},
}
# The Share QR code stores the type as an index.
SHARE_TYPE_INDEX = {0: 43050, 1: 43169, 2: 43168, 3: 43051, 4: 43049, 5: 44601}
# --- end of Zoft123's tables -----------------------------------------------------------------------------------

# Unknown light type: offer every channel (as Zoft123's importer does), so nothing the lamp has is hidden in Home
# Assistant; the user narrows it after checking docs/FEATURE_MATRIX.md.
DEFAULT_LIGHT_TYPE = 'rgbcw'

# Names come from the user's app; keep addresses out of the output even if someone typed one into a name.
_MAC_IN_TEXT = re.compile(r'(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}|(?<![0-9A-Fa-f])[0-9A-Fa-f]{12}(?![0-9A-Fa-f])')
_IP_IN_TEXT = re.compile(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])')


class ExportError(Exception):
    """Input we cannot read. Messages never contain file contents."""


# --- decryption (tofuweasel's decrypt_backup, with the padding checked) ------------------------------------

def _aes_cbc_decrypt(raw):
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError:
        try:
            from Crypto.Cipher import AES  # pycryptodome
        except ImportError:
            raise ExportError("needs the 'cryptography' Python package: pip install cryptography "
                               "(pycryptodome works too)") from None
        return AES.new(AES_KEY, AES.MODE_CBC, AES_IV).decrypt(raw)
    d = Cipher(algorithms.AES(AES_KEY), modes.CBC(AES_IV)).decryptor()
    return d.update(raw) + d.finalize()


def decrypt_backup(text):
    """base64 -> AES-128-CBC (app key/IV) -> PKCS7 -> UTF-8 text."""
    try:
        raw = base64.b64decode(re.sub(r'\s+', '', text), validate=True)
    except (binascii.Error, ValueError):
        raise ExportError('not a BRMesh export: neither JSON, XML nor base64 text') from None
    if not raw or len(raw) % 16:
        raise ExportError('not a BRMesh export: wrong length for the app encryption')
    padded = _aes_cbc_decrypt(raw)
    n = padded[-1]
    if not 1 <= n <= 16 or padded[-n:] != bytes([n]) * n:
        raise ExportError('could not decrypt: is this an export from the BRMesh app?')
    try:
        return padded[:-n].decode('utf-8')
    except UnicodeDecodeError:
        raise ExportError('could not decrypt: is this an export from the BRMesh app?') from None


# --- parsing ---------------------------------------------------------------------------------------------------

def _valid_key(key):
    if isinstance(key, str) and re.fullmatch(r'[0-9a-fA-F]{8}', key.strip()):
        return key.strip().lower()
    return None


def _int(v):
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return None


def _family(type_code):
    for family, codes in OTHER_TYPES.items():
        if type_code in codes:
            return family
    return None


def _bad_char(c):
    # Controls, formats, surrogates, line and paragraph separators, and code points that are no characters (U+FFFE and
    # the like; YAML does not allow all of them).
    return unicodedata.category(c) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') or ord(c) & 0xFFFE == 0xFFFE or 0xFDD0 <= ord(c) <= 0xFDEF


def clean_name(name, light_id):
    # YAML also breaks lines at U+0085, U+2028 and U+2029: drop every control, format and line/paragraph separator
    # character so a name can never leave its quoted string or comment. `${` would be an ESPHome substitution.
    name = ''.join(' ' if _bad_char(c) else c for c in str(name)) if name is not None else ''
    name = name.replace('${', '$ {').strip()
    name = _IP_IN_TEXT.sub('(address removed)', _MAC_IN_TEXT.sub('(address removed)', name))[:64]
    return name or (f'BRMesh light {light_id}' if light_id is not None else 'Unnamed device')


def _device_id(value):
    """The app's `did` as 12 lowercase hex digits, or None. The app writes it with or without colons."""
    text = re.sub(r'[:-]', '', value).lower() if isinstance(value, str) else ''
    return text if re.fullmatch(r'[0-9a-f]{12}', text) and text.strip('0') else None


def _groups(items):
    """Zoft123: Group is a list of {groupId, groupName}. Group 0 is "All", which means no group."""
    groups = {}
    for g in items[:MAX_DEVICES] if isinstance(items, list) else []:
        number = _int(g.get('groupId')) if isinstance(g, dict) else None
        if number is not None and 1 <= number <= MAX_GROUP_ID and number not in groups:
            name = clean_name(g.get('groupName'), None)
            groups[number] = f'Group {number}' if name == 'Unnamed device' else name
    return groups


def _mesh(label, key_raw, devices, groups=None):
    """devices: list of (light_id, name, type_code, device_id, group). Returns lights + skipped lists."""
    if len(devices) > MAX_DEVICES:
        raise ExportError('too many devices for a BRMesh export')
    lights, skipped, seen, groups = [], [], set(), dict(groups or {})
    for addr, name, type_code, device_id, group in devices:
        addr, type_code, group = _int(addr), _int(type_code), _int(group)
        name = clean_name(name, addr)
        family = _family(type_code)
        if family:
            skipped.append((addr, name, f'{family}, not a light'))
        elif addr is None or addr < 1:
            skipped.append((addr, name, 'no light ID'))
        elif addr > MAX_LIGHT_ID:
            skipped.append((addr, name, f'light ID above {MAX_LIGHT_ID} is not supported yet'))
        elif addr in seen:
            skipped.append((addr, name, 'duplicate light ID'))
        else:
            seen.add(addr)
            lights.append({'light_id': addr, 'name': name, 'type_code': type_code,
                           'light_type': LIGHT_TYPES.get(type_code), 'device_id': _device_id(device_id),
                           'group': group if group is not None and 1 <= group <= MAX_GROUP_ID else None})
    used = {l['group'] for l in lights} - {None}
    return {'label': label, 'key': _valid_key(key_raw), 'key_present': key_raw not in (None, ''),
            'lights': lights, 'skipped': skipped, 'groups': {n: groups.get(n, f'Group {n}') for n in sorted(used)}}


def _backup_groups(data, mesh):
    """The app's groups with their lamps that became lights: [{number, name, lights, complete}]. 0 is the app's "All".
    complete is False if the app has something in the group that is not one of those lights."""
    by_id = {l['light_id']: l for l in mesh['lights']}
    members, in_app = {}, set()
    for d in data.get('BleDv') if isinstance(data.get('BleDv'), list) else []:
        if not isinstance(d, dict):
            continue
        addr, number = _int(d.get('addr')), _int(d.get('groupId'))
        in_app.add((number, addr))
        if addr in by_id:
            # A light ID that is in the file twice counts once, with its first group.
            members.setdefault(addr, number)
    # An ID that is in two groups doesn't tell which device stored which number: neither group is complete then.
    in_groups = collections.Counter(addr for _, addr in in_app)
    groups, seen = [], set()
    for g in data.get('Group')[:MAX_DEVICES] if isinstance(data.get('Group'), list) else []:
        number = _int(g.get('groupId')) if isinstance(g, dict) else None
        if number is None or number < 1 or number in seen:
            continue
        seen.add(number)
        name = clean_name(g.get('groupName'), None) if g.get('groupName') else f'Group {number}'
        groups.append({'number': number, 'name': name,
                       'lights': [by_id[i] for i in sorted(members) if members[i] == number],
                       'complete': all(a in members and in_groups[a] == 1 for n, a in in_app if n == number)})
    return groups


def _backup_devices(items):
    out = []
    for d in items if isinstance(items, list) else []:
        if isinstance(d, dict):
            out.append((d.get('addr'), d.get('name'), d.get('type'), d.get('did'), d.get('groupId')))
    out.sort(key=lambda t: (_int(t[0]) is None, _int(t[0]) or 0))
    return out


def _from_backup(data):
    # tofuweasel: Ctrlkey (meshKey in older decoded files) and BleDv; Zoft123: the second (radar) mesh.
    groups = _groups(data.get('Group'))
    meshes = [_mesh('Lights', data.get('Ctrlkey', data.get('meshKey')), _backup_devices(data.get('BleDv')), groups),
              _mesh('Radar lights', data.get('R_Ctrlkey'), _backup_devices(data.get('Radar_Dv')))]
    meshes[0]['group_lights'] = _backup_groups(data, meshes[0])
    return [m for i, m in enumerate(meshes) if i == 0 or m['lights'] or m['skipped'] or m['key_present']]


def _from_share(text):
    # Zoft123 (MIT): "<json array of {a, d, n, t, v}>;<mesh key>", t is SHARE_TYPE_INDEX. It holds no groups.
    array_text, sep, key = text.rpartition(';')
    if not sep:
        array_text, key = text, None
    try:
        items = json.loads(array_text)
    except (ValueError, RecursionError):  # also huge integers (int digit limit) and deep nesting
        raise ExportError('could not read the Share QR text') from None
    if not isinstance(items, list):
        raise ExportError('could not read the Share QR text')
    devs = [(d.get('a'), d.get('n'), SHARE_TYPE_INDEX.get(_int(d.get('t'))), d.get('d'), None)
            for d in items if isinstance(d, dict)]
    return [_mesh('Shared lights', key, devs)]


def _from_prefs_xml(text):
    # Zoft123 (MIT): the app's shared_prefs/setting.xml holds only the key (ctrlKey).
    if '<!' in text.replace('<!--', ''):  # a document type can define entities that grow without end; the app writes none
        raise ExportError('could not read the XML file')
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ExportError('could not read the XML file') from None
    values = {e.get('name'): (e.text or e.get('value')) for e in root}
    return [_mesh('Mesh key', values.get('ctrlKey'), [])]


def parse_export(content):
    """Return a list of meshes: {label, key, key_present, lights, skipped, groups}.

    key: 8 hex digits or None. lights: [{light_id, name, type_code, light_type, device_id, group}], where everything but
    the light ID and name may be None. skipped: [(light ID or None, name, reason)]. groups: {number: name}, those a
    light is in. A backup's first mesh also has group_lights, the groups as render_yaml writes them (_backup_groups)."""
    text = content.strip()
    if not text:
        raise ExportError('the file is empty')
    if text.startswith('<'):
        meshes = _from_prefs_xml(text)
    else:
        if not text.startswith(('{', '[')):
            text = decrypt_backup(text).strip()
        if text.startswith('['):
            meshes = _from_share(text)
        else:
            try:
                data = json.loads(text)
            except (ValueError, RecursionError):  # also huge integers (int digit limit) and deep nesting
                raise ExportError('could not read the JSON data') from None
            if not isinstance(data, dict) or not any(k in data for k in ('Ctrlkey', 'meshKey', 'BleDv', 'R_Ctrlkey',
                                                                           'Radar_Dv')):
                raise ExportError('this JSON is not a BRMesh backup (no Ctrlkey or BleDv)')
            meshes = _from_backup(data)
    if not any(m['key_present'] or m['lights'] or m['skipped'] for m in meshes):
        raise ExportError('no mesh key or devices found in the file')
    return meshes


# --- output ----------------------------------------------------------------------------------------------------

def key_name(index):
    return 'fastcon_mesh_key' if index == 0 else f'fastcon_mesh_key_{index + 1}'


def _group_problem(group):
    """Why this group can't be one light entity; empty if it can."""
    lights = group['lights']
    if group['number'] > MAX_STORED_GROUP:
        return 'this number is reserved in the app'
    if len(lights) < 2:
        return 'needs at least 2 lights'
    if len({l['light_type'] or DEFAULT_LIGHT_TYPE for l in lights}) > 1:
        return 'its lights have different types'
    if len({l['type_code'] for l in lights}) > 1:
        return 'its lights have different device types'
    if lights[-1]['light_id'] - lights[0]['light_id'] >= GROUP_SPAN:
        return f'its light IDs are more than {GROUP_SPAN - 1} apart'
    return ''


def _render_groups(mesh):
    out = []
    names = {l['name'].lower() for l in mesh['lights']}
    for g in mesh.get('group_lights', []):
        problem = _group_problem(g)
        if problem:
            out.append(f'# group {g["number"]} left out: {json.dumps(g["name"], ensure_ascii=False)}: {problem}')
            continue
        name, n = g['name'], 2
        if name.lower() in names:
            name = f'{g["name"]} (group)'
        while name.lower() in names:  # ESPHome refuses two lights with one name
            name, n = f'{g["name"]} (group {n})', n + 1
        names.add(name.lower())
        first = g['lights'][0]
        light_type = first['light_type'] or DEFAULT_LIGHT_TYPE
        out.append('- platform: fastcon')
        out.append(f'  controller_id: {CONTROLLER_ID}')
        out.append(f'  light_ids: [{", ".join(str(l["light_id"]) for l in g["lights"])}]')
        if g['complete']:
            out.append(f'  stored_group: {g["number"]}  # its number in the app; remove this line once you pair these lamps again')
        else:  # the stored group would also switch the devices that are not in light_ids
            out.append(f'  # no stored_group: group {g["number"]} in the app also has a device that is not in this list')
        out.append(f'  name: {json.dumps(name, ensure_ascii=False)}')
        out.append(f'  light_type: {light_type}')
        if first['type_code'] is not None and GROUP_TYPE_CODES.get(light_type) != first['type_code']:
            out.append(f'  type_code: {first["type_code"]}')
        out.append('  default_transition_length: 0s')
        out.append('  gamma_correct: 1.0')
    if out:
        out.insert(0, '# The groups from the app, each one light that switches its lamps with one command')
    return out


# Lamps whose answers the component can read (components/fastcon/light.py). Off, as it is by default, but easy to find.
STATE_REPLY_LIGHT_TYPES = ('rgbw', 'rgbcw')


def render_yaml(meshes):
    out = []
    multi = len(meshes) > 1
    main_ids = {l['light_id'] for l in meshes[0]['lights']} if meshes else set()
    out.append('light:')
    any_light = False
    for i, m in enumerate(meshes):
        if multi:
            out.append(f'# Mesh {i + 1} of {len(meshes)} ({m["label"]}), key name {key_name(i)}')
            if i > 0:
                out.append(f'#   One bridge, one controller: load this key into the key ring with fastcon_set_key '
                           f'(kvno {i + 1}) and')
                out.append(f'#   mark these lights with fastcon_set_light_kvno(light_ids, {i + 1}); see '
                           f'docs/protocols/fastcon.md "Mesh key and key ring".')
        for l in m['lights']:
            clash = i > 0 and l['light_id'] in main_ids
            p = '# ' if clash else ''
            if clash:
                out.append(f'# light ID {l["light_id"]} is also used in mesh 1; left out (one ID per bridge)')
            if l['light_type'] is None:
                t = 'unknown' if l['type_code'] is None else str(l['type_code'])
                out.append(f'# type {t} unknown, check docs/FEATURE_MATRIX.md')
            out.append(f'{p}- platform: fastcon')
            out.append(f'{p}  controller_id: {CONTROLLER_ID}')
            out.append(f'{p}  light_id: {l["light_id"]}')
            out.append(f'{p}  name: {json.dumps(l["name"], ensure_ascii=False)}')
            out.append(f'{p}  light_type: {l["light_type"] or DEFAULT_LIGHT_TYPE}')
            out.append(f'{p}  default_transition_length: 0s')
            out.append(f'{p}  gamma_correct: 1.0')
            if l['light_type'] in STATE_REPLY_LIGHT_TYPES:
                out.append(f'{p}  # state_from_replies: true')
            any_light = any_light or not clash
        out += _render_groups(m)
        for addr, name, reason in m['skipped']:
            idtxt = f'light ID {addr}' if addr is not None else 'no light ID'
            out.append(f'# skipped: {json.dumps(name, ensure_ascii=False)} ({idtxt}): {reason}')
    if not any_light:
        out[0] = '# light: (no lights in this export)'
    return '\n'.join(out) + '\n'
