#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 MajorMaxdom
# SPDX-FileCopyrightText: 2025-2026 Chris Valentino
# SPDX-FileCopyrightText: 2026 Zoft123
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the BRMesh Android app's export and print a ready `light:` config for the fastcon component.

  python3 scripts/brmesh_import.py EXPORT_FILE                     print the light config
  python3 scripts/brmesh_import.py EXPORT_FILE --secrets secrets.yaml   also write the mesh key there
  python3 scripts/brmesh_import.py EXPORT_FILE --yaml              stdout carries only YAML (messages go to stderr)

EXPORT_FILE may be any of (detected automatically):
  - the app's backup from "Export" (a BRMESH_BACKUP... file: base64 text of AES-128-CBC encrypted JSON),
  - the text inside the app's "Share" QR code (the same encryption around "<json array>;<mesh key>"),
  - an already decrypted backup (JSON with Ctrlkey, BleDv, ...),
  - the app's shared_prefs/setting.xml (holds the mesh key only).

The mesh key is never printed. With --secrets it is written to that secrets.yaml as fastcon_mesh_key (a second mesh
in the same export gets fastcon_mesh_key_2, ...). An existing different value is only replaced with --force. A new
secrets file is created with mode 600. Bluetooth addresses and the app's device IDs are never printed, and error
messages never repeat the file's contents.

Needs the `cryptography` package (pip install cryptography); pycryptodome works too.

The reading itself is in addon/lampui/brmesh.py, which the add-on's import page uses too; run this from a copy of the repo.
Provenance: there, and in CREDITS.md.
"""
import argparse
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'addon'))
# _clean_name, _int and _valid_key are here for other importers in this folder.
from lampui.brmesh import (GROUP_SPAN, GROUP_TYPE_CODES, LIGHT_TYPES, MAX_FILE_BYTES, MAX_STORED_GROUP,  # noqa: E402,F401
                           OTHER_TYPES, ExportError, _int, _valid_key, clean_name as _clean_name, key_name, parse_export,
                           render_yaml)


def _secret_value(line_rest):
    v = line_rest.strip()
    if v[:1] in ('"', "'"):
        end = v.find(v[0], 1)
        return v[1:end] if end > 0 else v[1:]
    return v.split('#', 1)[0].strip()


class SecretsConflict(Exception):
    pass


def _atomic_write(path, data, mode):
    """Write data to path through a temp file in the same directory and os.replace (path is never a symlink)."""
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.secrets-', suffix='.tmp')
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


PLACEHOLDER = '00000000'  # in examples/secrets.example.yaml


def write_secrets(path, keys, force=False):
    """keys: {name: value}. Returns ({name: 'added'|'unchanged'|'replaced'}, info) where info has 'symlink' and
    'readable' (group/world-readable existing file). Never prints or logs values.

    A symlinked path is followed: the target file is rewritten in its own directory and the link kept."""
    info = {'symlink': os.path.islink(path), 'readable': False}
    real = os.path.realpath(path)
    exists = os.path.exists(real)
    lines = []
    mode = 0o600
    if exists:
        mode = os.stat(real).st_mode & 0o777
        info['readable'] = bool(mode & 0o077)
        with open(real, encoding='utf-8') as f:
            lines = f.read().splitlines(keepends=True)
    result, conflicts = {}, []
    for name, value in keys.items():
        pat = re.compile(r'^(?:' + re.escape(name) + r'|"' + re.escape(name) + r'"|\'' + re.escape(name) +
                         r'\')\s*:(.*)$')
        idx = next((i for i, l in enumerate(lines) if pat.match(l.rstrip('\r\n'))), None)
        new_line = f'{name}: "{value}"\n'
        if idx is None:
            if lines and not lines[-1].endswith('\n'):
                lines[-1] += '\n'
            lines.append(new_line)
            result[name] = 'added'
        elif _secret_value(pat.match(lines[idx].rstrip('\r\n')).group(1)).lower() == value.lower():
            result[name] = 'unchanged'
        elif force or _secret_value(pat.match(lines[idx].rstrip('\r\n')).group(1)) == PLACEHOLDER:
            lines[idx] = new_line
            result[name] = 'replaced'
        else:
            conflicts.append(name)
    if conflicts:
        raise SecretsConflict(conflicts)
    if any(v != 'unchanged' for v in result.values()):
        _atomic_write(real, ''.join(lines), mode)
    return result, info


def main(argv=None):
    ap = argparse.ArgumentParser(description='Print a fastcon light config from a BRMesh app export. '
                                             'The mesh key is never printed; use --secrets to store it.')
    ap.add_argument('export', help='BRMESH_BACKUP... file, Share QR text, decrypted JSON or setting.xml')
    ap.add_argument('--secrets', metavar='PATH', help='write the mesh key(s) to this secrets.yaml')
    ap.add_argument('--force', action='store_true', help='replace a different key already in --secrets')
    ap.add_argument('--yaml', action='store_true', help='only YAML on stdout; messages go to stderr')
    a = ap.parse_args(argv)
    msg_out = sys.stderr if a.yaml else sys.stdout

    def say(s):
        print(s, file=msg_out)

    try:
        with open(a.export, 'rb') as f:
            raw = f.read(MAX_FILE_BYTES + 1)
    except OSError as e:
        print(f'error: cannot read the export file ({e.strerror})', file=sys.stderr)
        return 1
    if len(raw) > MAX_FILE_BYTES:
        print('error: file too large for a BRMesh export', file=sys.stderr)
        return 1
    try:
        meshes = parse_export(raw.decode('utf-8-sig'))
    except UnicodeDecodeError:
        print('error: not a BRMesh export (not text)', file=sys.stderr)
        return 1
    except ExportError as e:
        print(f'error: {e}', file=sys.stderr)
        return 1

    if len(meshes) > 1:
        say(f'# This export holds {len(meshes)} meshes, each with its own key: '
            + ', '.join(f'{m["label"]} ({key_name(i)})' for i, m in enumerate(meshes)))
    keys = {}
    for i, m in enumerate(meshes):
        if m['key']:
            keys[key_name(i)] = m['key']
        elif m['key_present']:
            say(f'# {m["label"]}: the mesh key in the export is not 8 hex digits; not used')
        else:
            say(f'# {m["label"]}: no mesh key in the export')

    status = 0
    if keys and a.secrets:
        try:
            res, info = write_secrets(a.secrets, keys, a.force)
            via = ' (via symlink)' if info['symlink'] else ''
            for name, how in res.items():
                say(f'# mesh key {"already in" if how == "unchanged" else "written to"} {a.secrets}{via} ({name})')
            if info['readable']:
                print(f'warning: {a.secrets} can be read by other users; consider chmod 600', file=sys.stderr)
        except SecretsConflict as c:
            print(f'error: {a.secrets} already has a different value for {", ".join(c.args[0])}; '
                  f'nothing written (use --force to replace it)', file=sys.stderr)
            status = 2
        except OSError as e:
            print(f'error: cannot write {a.secrets} ({e.strerror})', file=sys.stderr)
            status = 2
        except UnicodeDecodeError:
            print(f'error: {a.secrets} is not UTF-8 text; nothing written', file=sys.stderr)
            status = 2
    elif keys:
        for name in keys:
            say(f'# mesh key found (not shown); use --secrets to write it as {name}')

    sys.stdout.write(render_yaml(meshes))
    return status


if __name__ == '__main__':
    sys.exit(main())
