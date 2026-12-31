#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Refuse anything that looks like a secret or personal data before it reaches the public repo.

  scripts/check_secrets.py                  scan every tracked file in the working tree
  scripts/check_secrets.py --history        also scan HEAD's history: added lines (merges too), commit messages,
                                            authors and committers
  scripts/check_secrets.py --range A..B     scan only those commits (the pre-push hook adds --no-tree)

Runs in CI (with gitleaks for generic secrets) and in the maintainer's pre-push hook. It covers what is specific to
this project: real Bluetooth addresses (colon, dash, 12-hex and byte-array forms), private IPv4 and all IPv6 addresses,
host names of a home network (*.local, *.lan, ...), Wi-Fi names, paths from someone's own machine, personal email
addresses, literal keys or passwords in ESPHome YAML (in Markdown only inside fenced code blocks), and files that must
never be committed (secrets, keys, captures, flash dumps).

Maintainers can add names that only exist on their own network (hostnames, domains) without publishing them: one
regular expression per line in the untracked file `.check_secrets_private` at the repo root, or newline-separated in
the environment variable CHECK_SECRETS_PRIVATE_NAMES (a CI secret). Without a list, as in a fork's pull request, that
part is skipped and the output says so; everything else is still checked. Findings print the file and line, never the
matched value. Exit status 1 when anything is found, 2 when a private-name pattern is not a valid regular expression.
"""
import argparse
import ipaddress
import os
import re
import subprocess
import sys

# Bluetooth addresses. Only the placeholders below may appear; a real address would identify someone's lamp.
ALLOWED_MACS = {
    '000000000000', '112233445566', 'FFFFFFFFFFFF', 'AABBCCDDEEFF',
    'BE284A000000', 'BE284A000001', 'BE284A00002A', 'BE284A0AB00C', 'BE284A00A016',
    # Synthetic addresses used by host tests (checked against real captures: none is a real lamp).
    'BE284A000002', 'BE284A000010', 'BE284A000011', 'BE284A000022', 'BE284A000033', 'BE284A000044',
    'BE284A000055', 'BE284A000100', 'BE284A000110', 'BE284A123456',
    '7E0404010001',  # a MELK frame written with colons in a parser test, not an address
}
MAC_SEP = re.compile(r'(?<![0-9A-Fa-f:-])((?:[0-9A-Fa-f]{2}([:-])){5}[0-9A-Fa-f]{2})(?![0-9A-Fa-f:-])')
# Without separators: the MELK vendor prefix anywhere, other addresses as a word of their own with digits and letters
# (one with digits only looks like any other number).
MAC_HEX12 = re.compile(r'(?<![0-9A-Fa-f])(BE284A[0-9A-F]{6})(?![0-9A-Fa-f])', re.IGNORECASE)
ANY_HEX12 = re.compile(r'(?<![0-9A-Za-z])(?:0x)?((?=[0-9]*[A-F])(?=[A-F]*[0-9])[0-9A-F]{12})(?![0-9A-Za-z])', re.IGNORECASE)
# Made-up bytes in the host tests.
ALLOWED_HEX12 = {'0A0B0C0D0E0F', '0011223344FD', '0011223344FE', '0011223344FF', 'A1B2C3D4E5F6', '2152BEEF0001',
                 '21ADBEEF0001', '21ADBEEF0002', 'DEADBEEF0001', 'DEADBEEF0002'}
MAC_BYTES = re.compile(r'0x(BE)\s*,\s*0x(28)\s*,\s*0x(4A)\s*,\s*0x([0-9A-F]{2})\s*,\s*0x([0-9A-F]{2})\s*,\s*'
                       r'0x([0-9A-F]{2})', re.IGNORECASE)


def mac_ok(hex12):
    h = hex12.upper()
    # Locally administered 02:00:00:xx:xx:xx is never a real vendor address: free to use in docs and tests.
    return h in ALLOWED_MACS or h.startswith('020000')


def hex12_ok(hex12):
    h = hex12.upper()
    # Three or more bytes of 00 or FF: a lamp's payload. Real addresses practically never look like that.
    plain = sum(h[i:i + 2] in ('00', 'FF') for i in range(0, 12, 2))
    return mac_ok(h) or h in ALLOWED_HEX12 or (plain >= 3 and not h.startswith('BE284A'))


PRIVATE_IP = re.compile(r'(?<![\d.])(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|'
                        r'172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?!\.?\d)')
# ESPHome fallback AP, generic examples, and the ingress proxy of Home Assistant's Supervisor (the same everywhere).
ALLOWED_IPS = {'192.168.4.1', '192.168.1.100', '10.0.0.1', '172.30.32.2'}

IPV6 = re.compile(r'(?<![0-9A-Za-z:.])((?:[0-9A-F]{1,4}:|::)[0-9A-F:]*:[0-9A-F:]*[0-9A-F]|[0-9A-F]{1,4}:[0-9A-F:]*::)'
                  r'(?![0-9A-Za-z:])', re.IGNORECASE)


def ipv6_is_private(text):
    """A real IPv6 address: global, unique local (fd..) or link-local (fe80::), but no documentation address."""
    try:
        a = ipaddress.IPv6Address(text)
    except ValueError:
        return False  # a time, a Bluetooth address, C++ ...
    return (int(a) >> 125 == 1 or int(a) >> 121 == 0xFC >> 1 or a.is_link_local) and \
        a not in ipaddress.IPv6Network('2001:db8::/32')


# Names that exist only in someone's own network.
LOCAL_HOST = re.compile(r'(?<![\w.%-])([a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*)\.(?:local|lan|internal|localdomain|home|home\.arpa)'
                        r'(?![\w(-]|\.\w)', re.IGNORECASE)
ALLOWED_HOSTS = {'homeassistant', 'esphome', 'example', 'bridge', 'my-bridge', 'your-bridge', 'ble-bridge'}

# A Wi-Fi name: `ssid:` in YAML, or ESPHome's log line "SSID: 'name'" (redacted there by ESPHome's own log option only).
YAML_SSID = re.compile(r'^\s*(?:-\s*)?(ssid|wifi_ssid|ap_ssid)\s*:\s*(.*?)\s*$', re.IGNORECASE)
LOG_SSID = re.compile(r'\bSSID:?\s*[\'"]([^\'"]+)[\'"]')
ALLOWED_SSIDS = {'MyWifi', 'MyWiFi', 'x', 'example', 'your-wifi', '...', '<name>', 'REDACTED'}

LOCAL_PATH = re.compile(r'/home/[a-z][a-z0-9_-]*(?=[/\s"\'`)]|$)|/Users/[^/\n]+/|/root/|'
                        r'[A-Za-z]:\\\\?Users\\\\?[^\\\n]+', re.IGNORECASE)
LOCAL_PATH_ALLOWED = re.compile(r'^(/home/(user|runner|you|username)|/Users/(you|username)/)$', re.IGNORECASE)

EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
EMAIL_OK = re.compile(r'(@users\.noreply\.github\.com|^noreply@github\.com|^noreply@anthropic\.com|@example\.(com|org|net)|'
                      r'^git@github\.com)$', re.IGNORECASE)
# Commits that were already public when somebody noticed. Only their author and committer are let through, nothing else.
KNOWN_COMMITS = {'060ca6f1b361b4bd1e1c24fca82b7ba4506ef3d5'}

# ESPHome YAML: secrets come from !secret; literal values are allowed only in the example secrets file and only as
# the published placeholders.
YAML_SECRET_KEY = re.compile(r'^\s*(?:-\s*)?(password|key|api_key|encryption_key|mesh_key|fastcon_mesh_key|'
                             r'ota_password|wifi_password|ap_password|link_key|bridge_link_key|token)\s*:\s*(.*?)\s*$', re.IGNORECASE)
PLACEHOLDER_VALUES = {'change-me-please', 'ZmFrZWZha2VmYWtlZmFrZWZha2VmYWtlZmFrZWZha2U=', '00000000',
                      'ZmFrZS1saW5rLWtleS1mYWtlLWxpbmsta2V5LWZha2U='}  # the last one: bridge_link_key
BLOCK_SCALARS = {'|', '>', '|-', '>-', '|+', '>+'}

# Files that must never be committed: secrets, keys, packet captures, flash dumps.
FORBIDDEN_FILES = re.compile(r'(^|/)(secrets\.ya?ml|\.env(\..*)?|[^/]*\.(pem|key|p12|pcap|pcapng|bin|elf)|'
                             r'btsnoop[^/]*|id_(rsa|ed25519|ecdsa|dsa)[^/]*|tmpcreds|Bitwarden\.txt|'
                             r'\.check_secrets_private)$', re.IGNORECASE)

# Third-party legal text, the scanner itself, and its test file (whose fixtures are deliberately bad).
SKIP_FILES = re.compile(r'^(LICENSES/|LICENSE$|components/fastcon/LICENSE$|tests/secrets/test_check_secrets\.py$|'
                        r'scripts/check_secrets\.py$)')


def git(*args):
    # Bytes, decoded by hand: text mode would turn a lone \r into a line break and shift line numbers.
    r = subprocess.run(['git', '-c', 'core.quotePath=false', *args], capture_output=True, check=True)
    return r.stdout.decode('utf-8', 'replace')


def lines(text):
    """Split on \\n only, as git counts lines (str.splitlines also splits on \\f, \\x1c-\\x1e, \\x85, \\u2028...)."""
    out = text.split('\n')
    if out and out[-1] == '':
        out.pop()
    return [line[:-1] if line.endswith('\r') else line for line in out]


def cr_lines(text):
    """Lines of a file as an editor shows them: \\r\\n, \\n and a lone \\r (old Mac files) each end a line."""
    return lines(text.replace('\r\n', '\n').replace('\r', '\n'))


C_ESCAPES = {'n': b'\n', 't': b'\t', 'r': b'\r', 'a': b'\a', 'b': b'\b', 'f': b'\f', 'v': b'\v', '\\': b'\\', '"': b'"'}


def unquote_path(p):
    """Undo git's C-style quoting of a path in a diff header (\"b/caf\\303\\251.md\")."""
    if not (len(p) >= 2 and p[0] == '"' and p[-1] == '"'):
        return p
    s, out, i = p[1:-1], bytearray(), 0
    while i < len(s):
        if s[i] == '\\' and i + 1 < len(s):
            n = s[i + 1]
            if n in '01234567':
                out.append(int(s[i + 1:i + 4], 8) & 0xFF)
                i += 4
                continue
            out += C_ESCAPES.get(n, n.encode('utf-8'))
            i += 2
        else:
            out += s[i].encode('utf-8')
            i += 1
    return out.decode('utf-8', 'replace')


BINARY_LINE = re.compile(r'^Binary files (?:/dev/null|"?a/.*?) and ("?b/.*|/dev/null) differ$')


def diff_path(raw):
    """Path after a/ or b/ in a diff header, '' for /dev/null.

    Git ends the header with a tab when the path has a space (quoted or not); a tab inside a name is always quoted.
    """
    if raw.endswith('\t'):
        raw = raw[:-1]
    raw = unquote_path(raw)
    return raw[2:] if raw.startswith(('a/', 'b/')) else ''


class BadPattern(Exception):
    pass


def private_names():
    """One compiled pattern per line; an invalid one raises BadPattern naming only its source and line."""
    pats = []
    sources = [('CHECK_SECRETS_PRIVATE_NAMES', os.environ.get('CHECK_SECRETS_PRIVATE_NAMES', ''))]
    path = os.path.join(git('rev-parse', '--show-toplevel').strip(), '.check_secrets_private')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            sources.append(('.check_secrets_private', f.read()))
    for label, src in sources:
        for n, line in enumerate(lines(src), 1):
            line = line.strip()
            if line and not line.startswith('#'):
                try:
                    pats.append(re.compile(line, re.IGNORECASE))
                except (re.error, OverflowError, ValueError, RecursionError):
                    # Never echo the pattern: it is private.
                    raise BadPattern(f'check_secrets: invalid private-name pattern on line {n} of {label}') from None
    return pats


MD_PREFIX = re.compile(r'^[ \t>]*')  # indentation (list items) and blockquote markers
FENCE_RUN = re.compile(r'^(`{3,}|~{3,})')
BLOCKQUOTE = re.compile(r'^[ \t]*(?:>[ \t]?)+')


def fenced_lines(text):
    """Line numbers (1-based) inside Markdown fenced code blocks; an unclosed fence runs to the end of the file.

    Deliberately generous (fail closed): any line whose text after indentation and/or '>' starts with ``` or ~~~
    opens a fence, also under list items and in blockquotes, except a backtick run whose info string has a backtick
    (inline code such as ```x```, as in CommonMark). A closer needs the same character, at least the same length,
    nothing after it, and no more than 3 columns more indentation than the opener (tabs count as 4).

    Numbers are git's lines (split on \\n). A lone \\r inside a git line also ends a Markdown line: the git line counts
    as fenced if any of its parts is.
    """
    inside, fence, width = set(), None, 0
    for i, gline in enumerate(lines(text), 1):
        for line in gline.split('\r'):
            m = MD_PREFIX.match(line)
            w, rest = len(m.group(0).expandtabs(4)), line[m.end():]
            if fence is None:
                f = FENCE_RUN.match(rest)
                if f and not (f.group(1)[0] == '`' and '`' in rest[f.end():]):
                    fence, width = f.group(1), w
                continue
            s = rest.rstrip(' \t')
            if s and set(s) == {fence[0]} and len(s) >= len(fence) and w <= width + 3:
                fence = None
                continue
            inside.add(i)
    return inside


class Scanner:
    def __init__(self, private=None):
        self.out = []
        self.private = private_names() if private is None else private
        if private is None and not self.private:
            text = ('no private-name list loaded, so the check for the maintainer\'s own names was SKIPPED (normal in a '
                    'fork). Everything else is checked.')
            print(f'check_secrets: {text}', file=sys.stderr)
            if os.environ.get('GITHUB_ACTIONS') == 'true':
                print(f'::warning title=Private names not checked::{text}')  # shown on the run's summary page
        self.yaml_pending = None  # (where, key) when a secret key used a block scalar on the previous line

    def line(self, path, lineno, text, yaml_like=None):
        where = f'{path}:{lineno}'
        out = self.out
        for m in MAC_SEP.finditer(text):
            if not mac_ok(re.sub(r'[:-]', '', m.group(1))):
                out.append(f'{where}: Bluetooth address that is not a placeholder')
        for m in MAC_HEX12.finditer(text):
            if not mac_ok(m.group(1)):
                out.append(f'{where}: Bluetooth address that is not a placeholder')
        for m in ANY_HEX12.finditer(text):
            if not hex12_ok(m.group(1)) and not m.group(1).upper().startswith('BE284A'):
                out.append(f'{where}: 12 hex digits that could be a Bluetooth address')
        for m in MAC_BYTES.finditer(text):
            if not mac_ok(''.join(m.groups())):
                out.append(f'{where}: Bluetooth address that is not a placeholder')
        for m in PRIVATE_IP.finditer(text):
            if m.group(1) not in ALLOWED_IPS:
                out.append(f'{where}: private network address')
        if any(ipv6_is_private(m.group(1)) for m in IPV6.finditer(text)):
            out.append(f'{where}: IPv6 address')
        if any(m.group(1).lower() not in ALLOWED_HOSTS for m in LOCAL_HOST.finditer(text)):
            out.append(f'{where}: host name of a home network')
        if any(m.group(1) not in ALLOWED_SSIDS for m in LOG_SSID.finditer(text)):
            out.append(f'{where}: Wi-Fi name')
        if any(p.search(text) for p in self.private):
            out.append(f'{where}: name from the maintainer\'s private list')
        for m in LOCAL_PATH.finditer(text):
            if not LOCAL_PATH_ALLOWED.match(m.group(0)):
                out.append(f'{where}: path from someone\'s own machine')
        for m in EMAIL.finditer(text):
            if not EMAIL_OK.search(m.group(0)):
                out.append(f'{where}: email address (use a GitHub noreply address)')
        # Markdown callers pass yaml_like for fenced lines only; prose such as "Token: ..." is not YAML.
        if yaml_like is None:
            yaml_like = path.endswith(('.yaml', '.yml'))
        if yaml_like:
            # A fence inside a Markdown blockquote: check the YAML without the '>' markers.
            self._yaml(path, where, BLOCKQUOTE.sub('', text) if path.endswith('.md') else text)
        else:
            self.yaml_pending = None

    def _yaml(self, path, where, text):
        if self.yaml_pending:
            pwhere, key = self.yaml_pending
            self.yaml_pending = None
            if text.strip() and not text.strip().startswith(('!secret', '#')):
                self.out.append(f'{pwhere}: literal {key} in YAML (use !secret)')
        m = YAML_SSID.match(text)
        if m:
            value = re.sub(r'(\s+|(?<=["\']))#.*$', '', m.group(2)).strip()
            if value and not value.startswith(('!', '$')) and value.strip('"\'') not in ALLOWED_SSIDS:
                self.out.append(f'{where}: Wi-Fi name in YAML (use !secret)')
            return
        m = YAML_SECRET_KEY.match(text)
        if not m:
            return
        key = m.group(1)
        value = re.sub(r'(\s+|(?<=["\']))#.*$', '', m.group(2)).strip()
        if value in BLOCK_SCALARS:
            self.yaml_pending = (where, key)
            return
        literal = not (value == '' or value.startswith(('!secret', '!lambda', '${'))
                       or value.lower() in ('true', 'false', 'null', '~'))
        if not literal:
            return
        if path.endswith('secrets.example.yaml') and value.strip('"\'') in PLACEHOLDER_VALUES:
            return
        # `key: some_name` in ordinary YAML maps (not a secret) is fine; quoted or key-shaped values are not.
        if key.lower() == 'key' and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', value) and len(value) < 24:
            return
        self.out.append(f'{where}: literal {key} in YAML (use !secret)')


def scan_tree(sc):
    for path in git('ls-files', '-z').split('\0'):
        if not path:
            continue
        if FORBIDDEN_FILES.search(path):
            sc.out.append(f'{path}: this kind of file must never be committed')
            continue
        if SKIP_FILES.search(path):
            continue
        try:
            with open(path, encoding='utf-8', errors='strict', newline='') as f:
                text = f.read()
        except UnicodeDecodeError:
            print(f'note: {path}: not a text file, not checked; look at it yourself', file=sys.stderr)
            continue
        except (IsADirectoryError, FileNotFoundError):
            continue  # symlinks to directories
        sc.yaml_pending = None
        text = '\n'.join(cr_lines(text))  # a CR-only file is many lines, not one
        fenced = fenced_lines(text) if path.endswith('.md') else None
        for i, line in enumerate(lines(text), 1):
            sc.line(path, i, line, yaml_like=(i in fenced) if fenced is not None else None)


def scan_history(sc, rev_range):
    revs = [rev_range] if rev_range else ['HEAD']
    # Commit metadata and messages (trailers such as Signed-off-by included).
    log = git('log', '--format=%x1e%H%x1f%ae%x1f%ce%x1f%B', *revs)
    for rec in log.split('\x1e')[1:]:
        sha, author, committer, body = rec.split('\x1f', 3)
        c = sha[:10]
        for who, addr in (('author', author), ('committer', committer)):
            if not EMAIL_OK.search(addr) and sha not in KNOWN_COMMITS:
                sc.out.append(f'commit {c}: {who} email is not a noreply address')
        for i, line in enumerate(lines(body), 1):
            sc.line(f'commit {c} message', i, line, yaml_like=False)
    # Added lines, including what a merge commit brought in (against its first parent).
    commit, full, path, lineno, header = '', '', '', 0, False
    fence_cache = {}

    def md_fenced(lineno):
        # Fences can open outside the hunk, so read the whole file as of that commit.
        k = (full, path)
        if k not in fence_cache:
            try:
                fence_cache[k] = fenced_lines(git('show', f'{full}:{path}'))
            except subprocess.CalledProcessError:
                fence_cache[k] = None  # unreadable: treat every line as fenced (fail closed)
        f = fence_cache[k]
        return True if f is None else lineno in f
    diff = git('log', '--format=@@commit %H', '-p', '--no-color', '--unified=0', '--diff-merges=first-parent',
               *revs)
    for line in lines(diff):
        if line.startswith('@@commit '):
            full = line.split()[1]
            commit = full[:10]
        elif line.startswith('diff --git '):
            header, path = True, ''
            sc.yaml_pending = None
        elif header and line.startswith('+++ '):
            path = diff_path(line[4:])
            if path and FORBIDDEN_FILES.search(path):
                sc.out.append(f'commit {commit} {path}: this kind of file must never be committed')
        elif header and line.startswith('Binary files '):
            # "Binary files a/x and b/x differ"; names may contain " and ", so split at the b/ side.
            m = BINARY_LINE.match(line)
            p = diff_path(m.group(1)) if m else ''
            if p and FORBIDDEN_FILES.search(p):
                sc.out.append(f'commit {commit} {p}: this kind of file must never be committed')
        elif line.startswith('@@ '):
            header = False
            m = re.search(r'\+(\d+)', line)
            lineno = int(m.group(1)) if m else 0
        elif line.startswith('+') and path and not SKIP_FILES.search(path):
            # git counts lines on \\n only; a lone \\r still ends a line for YAML and Markdown, so scan each part.
            yaml_like = md_fenced(lineno) if path.endswith('.md') else None
            for part in line[1:].split('\r'):
                sc.line(f'commit {commit} {path}', lineno, part, yaml_like=yaml_like)
            lineno += 1


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--history', action='store_true', help="also scan HEAD's history")
    ap.add_argument('--range', help='scan the commits in this range (e.g. origin/main..HEAD)')
    ap.add_argument('--no-tree', action='store_true', help='skip the working tree (used by the pre-push hook)')
    a = ap.parse_args()
    try:
        sc = Scanner()
    except BadPattern as e:
        print(e, file=sys.stderr)
        return 2
    if not a.no_tree:
        scan_tree(sc)
    if a.history or a.range:
        try:
            scan_history(sc, a.range)
        except subprocess.CalledProcessError as e:
            err = e.stderr.decode('utf-8', 'replace').strip()
            print(f'check_secrets: git could not read {a.range or "HEAD"}: {err}')
            return 1
    out = list(dict.fromkeys(sc.out))
    for o in out:
        print(o)
    skipped = '' if sc.private else ' (private names not checked)'
    print((f'check_secrets: {len(out)} finding(s)' if out else 'check_secrets: clean') + skipped)
    return 1 if out else 0


if __name__ == '__main__':
    sys.exit(main())
