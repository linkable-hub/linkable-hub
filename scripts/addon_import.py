#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Zoft123
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn the saved data of the ESP BLE Bridge add-on (Zoft123/ha-esp-ble-bridge) into configs for this firmware.

  python3 scripts/addon_import.py FILE                          print one config per ESP32 controller
  python3 scripts/addon_import.py FILE --out DIR                write DIR/<controller>.yaml instead
  python3 scripts/addon_import.py FILE --secrets secrets.yaml   also store the mesh key there

FILE is esp_ble_bridge_config.json from the add-on's Settings tab, "Download configuration" (add-on 0.60 and later;
with the groups from 0.64.2), or brmesh_state.json from its /data folder. It contains your mesh key: keep it private.

Each config keeps what Home Assistant and ESPHome know the controller by: its node name, the entity names, and the
secret names the add-on already uses in /config/esphome/secrets.yaml (wifi_ssid, wifi_password, api_encryption_key,
ota_password, mesh_key). The lamps keep their light IDs and mesh key, so none has to be paired again.

Not carried over, and said so in the output: groups this firmware can't express (lamps of different types, one lamp,
IDs too far apart), the add-on's scenes, and its Bluetooth timing settings. The mesh key is never printed.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from brmesh_import import MAX_FILE_BYTES, SecretsConflict, _clean_name, _int, _valid_key, write_secrets  # noqa: E402

SOURCE = 'github://linkable-hub/linkable-hub@v0.2.0-beta.2'
ALL_LIGHTS = 'All Lights'                       # the add-on's name for its all-lamps light
COLOR_KINDS = ('rgbcw', 'rgbw', 'rgb')
KINDS = COLOR_KINDS + ('cct', 'dimmable')
APP_GROUP_IDS = range(1, 193)                   # the app's own numbers for user groups (0 is "All")
GROUP_SPAN = 104                                # components/fastcon/light.py
RGBW_TYPE = 43169                               # the type a group light assumes by itself for rgbw


class StateError(Exception):
    """Input we cannot use. Messages never contain file contents."""


def slug(name):
    """The add-on's ESPHome node name for a controller (its controller_slug)."""
    return name.strip().lower().replace('_', '-').replace(' ', '-')


def q(text):
    return json.dumps(text, ensure_ascii=False)


def _list(value):
    return value if isinstance(value, list) else []


def load_state(text):
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise StateError('not JSON: is this the add-on\'s downloaded configuration?') from None
    if not isinstance(data, dict) or not isinstance(data.get('lights'), list) or 'controllers' not in data:
        raise StateError('this is not the add-on\'s downloaded configuration (no lights or controllers)')
    lights = {}
    for item in data['lights']:
        light_id = _int(item.get('light_id')) if isinstance(item, dict) else None
        if light_id is None or not 1 <= light_id <= 255:
            continue
        kind = item.get('kind') if item.get('kind') in KINDS else ('rgbcw' if item.get('supports_cwww') else 'rgbw')
        cwww = kind in COLOR_KINDS and bool(item.get('supports_cwww', kind == 'rgbcw'))
        lights[light_id] = {'id': light_id, 'name': _clean_name(item.get('name'), light_id), 'kind': kind,
                            'cwww': cwww, 'type_code': _int(item.get('type_code'))}
    controllers, seen = [], set()
    for c in _list(data['controllers']):
        name = c.get('name') if isinstance(c, dict) else None
        if not isinstance(name, str) or not re.fullmatch(r'[a-z0-9]([a-z0-9-]*[a-z0-9])?', slug(name)):
            raise StateError('a controller has a name that is not a valid ESPHome device name')
        if slug(name) in seen:
            raise StateError('two controllers have the same device name')
        seen.add(slug(name))
        controllers.append(c)
    groups = [g for g in _list(data.get('groups')) if isinstance(g, dict)]
    settings = data.get('settings') if isinstance(data.get('settings'), dict) else {}
    return {'key': _valid_key(data.get('mesh_key')), 'lights': lights, 'controllers': controllers, 'groups': groups,
            'has_groups': 'groups' in data, 'scenes': len(_list(data.get('scenes'))), 'settings': settings}


def named_lights(state, controller):
    """The controller's lamps with the entity names the add-on gave them (duplicates get their light ID)."""
    chosen = controller.get('light_ids')
    picked = [l for i, l in sorted(state['lights'].items()) if chosen is None or i in _list(chosen)]
    names = [l['name'].strip().lower() for l in picked]
    return [(l, f"{l['name']} ({l['id']})" if names.count(n) > 1 or n == ALL_LIGHTS.lower() else l['name'])
            for l, n in zip(picked, names)]


def group_problem(members):
    if len(members) < 2:
        return 'a group light needs at least 2 lamps'
    if len({(l['kind'], l['cwww']) for l in members}) > 1:
        return 'its lamps are of different types; make a Home Assistant group of them instead'
    ids = [l['id'] for l in members]
    if max(ids) - min(ids) >= GROUP_SPAN:
        return f'its light IDs are more than {GROUP_SPAN - 1} apart; make two groups'
    return None


def _light_lines(name, light, members=None):
    out = ['- platform: fastcon', '  controller_id: fastcon_controller']
    if members is None:
        out.append(f"  light_id: {light['id']}")
    else:
        out.append(f"  light_ids: [{', '.join(str(l['id']) for l in members)}]")
    out += [f'  name: {q(name)}', f"  light_type: {light['kind']}"]
    if light['kind'] in COLOR_KINDS and light['cwww'] != (light['kind'] == 'rgbcw'):
        out.append(f"  supports_cwww: {str(light['cwww']).lower()}")
    if members is not None:
        codes = {l['type_code'] for l in members}
        code = codes.pop() if len(codes) == 1 else None
        if code and 0 < code <= 0xFFFF and (code != RGBW_TYPE or light['cwww'] or light['kind'] != 'rgbw'):
            out.append(f'  type_code: {code}')
    out += ['  default_transition_length: 0s', '  gamma_correct: 1.0']
    # Off, as it is by default. Only where the component can read the lamp's answers (components/fastcon/light.py).
    if members is None and light['kind'] in ('rgbw', 'rgbcw') and light['cwww'] == (light['kind'] == 'rgbcw'):
        out.append('  # state_from_replies: true')
    return out


def light_block(state, controller):
    """Returns (yaml lines, notes)."""
    out, notes = [], []
    pairs = named_lights(state, controller)
    own = {l['id'] for l, _ in pairs}
    taken = {n.lower() for _, n in pairs} | {ALL_LIGHTS.lower()}
    for light, name in pairs:
        out += _light_lines(name, light)
    for g in state['groups']:
        group_id = _int(g.get('group_id'))
        ids = sorted({i for i in map(_int, _list(g.get('light_ids'))) if i in state['lights']})
        if group_id not in APP_GROUP_IDS or not own & set(ids):
            continue
        # The add-on's names, so the entities keep theirs.
        base = _clean_name(g.get('name') or f'Group {group_id}', None)
        name, suffix = base, 'group'
        if name.lower() in taken:
            name, suffix = f'{base} (group)', f'group {group_id}'
        while name.lower() in taken:
            name = f'{base} ({suffix})'
            suffix += "'"
        taken.add(name.lower())
        members = [state['lights'][i] for i in ids]
        problem = group_problem(members)
        if problem:
            notes.append(f'group {q(name)} left out: {problem}')
        else:
            out += _light_lines(name, members[0], members)
    if len(pairs) > 1 and state['settings'].get('include_all_lights_entity', True):
        members = [l for l, _ in pairs]
        problem = group_problem(members)
        if problem:
            notes.append(f'{q(ALL_LIGHTS)} left out: {problem}')
        else:
            out += _light_lines(ALL_LIGHTS, members[0], members)
    return out, notes


def render(state, controller):
    """Returns (yaml text, notes)."""
    name = controller['name'].strip()
    node = slug(name)
    board = controller.get('board') or state['settings'].get('board') or 'esp32dev'
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', str(board)):
        raise StateError('a controller has an invalid board name')
    ip = controller.get('ip_address')
    if ip and not re.fullmatch(r'[A-Za-z0-9_.:-]+', str(ip)):
        raise StateError('a controller has an invalid address')
    lights, notes = light_block(state, controller)
    out = ['# From the ESP BLE Bridge add-on, by scripts/addon_import.py.',
           '# The next line keeps the add-on from overwriting this file.',
           '# manual_config: true']
    out += [f'# {n}' for n in notes]
    out += ['esphome:', f'  name: {node}', f'  friendly_name: {q(_clean_name(name, None))}', '',
            'esp32:', f'  board: {board}', '  framework:', '    type: esp-idf', '',
            'logger:', '  level: INFO', '',
            'api:', '  encryption:', '    key: !secret api_encryption_key', '',
            'ota:', '- platform: esphome', '  password: !secret ota_password', '',
            'wifi:', '  ssid: !secret wifi_ssid', '  password: !secret wifi_password',
            '  power_save_mode: none']
    if ip:
        out.append(f'  use_address: {q(str(ip))}')
    # A Wi-Fi name has at most 32 characters.
    out += ['  ap:', f'    ssid: {q(node[:23] + "-fallback")}', '    password: !secret ota_password', '',
            'captive_portal:', '']
    if state['settings'].get('enable_web_server'):
        out += ['web_server:', '  port: 80', '  version: 3', '']
    out += ['external_components:', f'- source: {SOURCE}', '  components: [fastcon, linkable_firmware]', '',
            'linkable_firmware:', '',
            'esp32_ble:', '',
            'fastcon:', '  id: fastcon_controller', '  mesh_key: !secret mesh_key', '  pairing_status:',
            '    name: "Pairing"', '']
    if lights:
        out += ['light:', *lights, '']
    else:
        notes.append('no lamps on this controller')
    # The add-on's diagnostic entities, under the same names.
    out += ['sensor:', '- platform: wifi_signal', '  name: "WiFi Signal"', '  update_interval: 60s',
            '- platform: uptime', '  name: "Uptime"', '  update_interval: 60s', '',
            'binary_sensor:', '- platform: status', '  name: "Status"', '',
            'text_sensor:', '- platform: wifi_info', '  ip_address:', '    name: "IP Address"',
            '- platform: version', '  name: "ESPHome Version"', '',
            'button:', '- platform: restart', '  name: "Restart"', '- platform: safe_mode', '  name: "Safe Mode Boot"']
    return '\n'.join(out) + '\n', notes


def main(argv=None):
    ap = argparse.ArgumentParser(description='Make configs for this firmware from the ESP BLE Bridge add-on\'s saved '
                                             'data. The mesh key is never printed.')
    ap.add_argument('state', help='the add-on\'s downloaded configuration, or its brmesh_state.json')
    ap.add_argument('--out', metavar='DIR', help='write one <controller>.yaml per controller into this folder')
    ap.add_argument('--secrets', metavar='PATH', help='write the mesh key to this secrets.yaml as mesh_key')
    ap.add_argument('--force', action='store_true', help='replace existing files in --out and a different mesh_key')
    a = ap.parse_args(argv)

    def say(text):
        print(text, file=sys.stderr)

    try:
        with open(a.state, 'rb') as f:
            raw = f.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise StateError('file too large for the add-on\'s configuration')
        state = load_state(raw.decode('utf-8-sig'))
        if not state['controllers']:
            raise StateError('the add-on has no controllers; use scripts/brmesh_import.py with the BRMesh app\'s export')
        files = [(slug(c['name']) + '.yaml', *render(state, c)) for c in state['controllers']]
    except OSError as e:
        say(f'error: cannot read the file ({e.strerror})')
        return 1
    except UnicodeDecodeError:
        say('error: not the add-on\'s configuration (not text)')
        return 1
    except StateError as e:
        say(f'error: {e}')
        return 1

    if a.out:
        existing = [n for n, _, _ in files if os.path.exists(os.path.join(a.out, n))]
        if existing and not a.force:
            say(f'error: {", ".join(existing)} already in {a.out}; nothing written (use --force to replace)')
            return 2
    if a.secrets and state['key']:
        try:
            write_secrets(a.secrets, {'mesh_key': state['key']}, a.force)
            say(f'mesh key stored in {a.secrets} (mesh_key)')
        except SecretsConflict:
            say(f'error: {a.secrets} already has a different mesh_key; nothing written (use --force to replace it)')
            return 2
        except (OSError, UnicodeDecodeError):
            say(f'error: cannot write {a.secrets}')
            return 2
    elif not state['key']:
        say('warning: no valid mesh key in this file; set mesh_key in secrets.yaml yourself')

    for i, (name, text, notes) in enumerate(files):
        if a.out:
            try:
                os.makedirs(a.out, exist_ok=True)
                with open(os.path.join(a.out, name), 'w', encoding='utf-8', newline='\n') as f:
                    f.write(text)
            except OSError as e:
                say(f'error: cannot write {name} ({e.strerror})')
                return 2
            say(f'wrote {name}')
        else:
            sys.stdout.write(('---\n' if i else '') + f'# File: {name}\n' + text)
        for n in notes:
            say(f'  {name}: {n}')
    if not state['has_groups']:
        say('this file has no groups: if you use groups from the BRMesh app, update the add-on to 0.64.2 and download '
            'the configuration again')
    if state['scenes']:
        say(f'{state["scenes"]} scene(s) of the add-on are not carried over; make them again as Home Assistant scenes')
    s = state['settings']
    if [s.get(k, d) for k, d in (('adv_interval_min', 32), ('adv_interval_max', 40), ('adv_duration', 40),
                                 ('adv_repeats', 3))] != [32, 40, 40, 3]:
        say('your changed Bluetooth timing settings are not carried over; this firmware starts with its own defaults')
    return 0


if __name__ == '__main__':
    sys.exit(main())
