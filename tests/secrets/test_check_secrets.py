#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Each rule in scripts/check_secrets.py catches its case and lets the placeholders through."""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, 'scripts', 'check_secrets.py')
BASE = os.path.join(os.path.expanduser('~'), '.cache', 'linkable-hub-tests')
os.makedirs(BASE, exist_ok=True)
fails = 0


def run(files, email='someone@users.noreply.github.com', history=False, private='', message='x', untracked=None,
        then=None):
    d = tempfile.mkdtemp(dir=BASE)
    try:
        env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_COMMITTER_NAME='t', GIT_AUTHOR_EMAIL=email,
                   GIT_COMMITTER_EMAIL=email, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1',
                   CHECK_SECRETS_PRIVATE_NAMES=private)
        subprocess.run(['git', 'init', '-q', '-b', 'main', d], check=True, env=env)
        for name, text in files.items():
            p = os.path.join(d, name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, 'w', newline='', encoding='utf-8', errors='surrogateescape') as f:
                f.write(text)
        subprocess.run(['git', 'add', '-A'], cwd=d, check=True, env=env)
        subprocess.run(['git', 'commit', '-q', '-m', message], cwd=d, check=True, env=env)
        # More commits (a dict, or a list of dicts), so history differs from the tree; None deletes the file.
        for step in ([then] if isinstance(then, dict) else then or []):
            for name, text in step.items():
                if text is None:
                    os.remove(os.path.join(d, name))
                    continue
                with open(os.path.join(d, name), 'w', newline='') as f:
                    f.write(text)
            subprocess.run(['git', 'commit', '-q', '-am', 'y'], cwd=d, check=True, env=env)
        for name, text in (untracked or {}).items():  # e.g. .check_secrets_private, never committed
            with open(os.path.join(d, name), 'w') as f:
                f.write(text)
        args = [sys.executable, SCRIPT] + (['--history'] if history else [])
        r = subprocess.run(args, cwd=d, capture_output=True, text=True, env=env)
        return r.returncode, r.stdout, r.stderr
    finally:
        shutil.rmtree(d, ignore_errors=True)


def expect(name, files, found, **kw):
    global fails
    code, out, _ = run(files, **kw)
    ok = (code == 1) if found else (code == 0)
    if not ok:
        fails += 1
        print(f'FAIL {name}: exit {code}\n{out}')


def check(name, cond, detail=''):
    global fails
    if not cond:
        fails += 1
        print(f'FAIL {name}\n{detail}')


clean = {'a.md': 'BE:28:4A:00:00:01 and 192.168.4.1 and dev@users.noreply.github.com\n',
         'examples/secrets.example.yaml': 'wifi_password: "change-me-please"\nfastcon_mesh_key: "00000000"\n',
         'b.yaml': 'api:\n  encryption:\n    key: !secret api_key\nwifi:\n  password: !secret wifi_password\n'}
expect('placeholders pass', clean, False)
expect('real MAC', {'a.md': 'lamp at BE:28:4A:65:43:21\n'}, True)
expect('private IP', {'a.md': 'bridge at 10.1.2.3\n'}, True)
expect('private IP at the end of a sentence', {'a.md': 'The bridge is at 10.1.2.3.\n'}, True)
expect('five numbers are no address', {'a.md': 'version 10.1.2.3.4\n'}, False)
expect('192.168 IP', {'a.cpp': '// 192.168.50.7\n'}, True)
expect('private name from env', {'a.md': 'see host examplehost7\n'}, True, private='examplehost\\d')
expect('private name absent without list', {'a.md': 'see host examplehost7\n'}, False)
expect('vendor-prefix MAC with 00:00', {'a.md': 'BE:28:4A:00:00:7C\n'}, True)
expect('dash MAC', {'a.md': 'be-28-4a-65-43-21\n'}, True)
expect('12-hex MAC', {'a.md': 'Found lamp be284a654321, type 43169\n'}, True)
expect('byte-array MAC', {'a.cpp': 'uint8_t m[] = {0xBE, 0x28, 0x4A, 0x65, 0x43, 0x21};\n'}, True)
expect('placeholder 12-hex passes', {'a.md': 'be284a00a016 and 02:00:00:12:34:56\n'}, False)
expect('commit message', {'a.md': 'hi\n'}, True, history=True, message='x\n\nSigned-off-by: Al <al@gmail.com>')
expect('IP in commit message', {'a.md': 'hi\n'}, True, history=True, message='bridge at 10.4.5.6')
expect('yaml in markdown', {'a.md': '```yaml\nwifi:\n  password: hunter22\n```\n'}, True)
expect('block scalar secret', {'b.yaml': 'wifi:\n  password: >-\n    hunter22\n'}, True)
expect('capture file', {'cap/x.pcapng': 'x'}, True)
expect('secrets.yml', {'sub/secrets.yml': 'x: 1\n'}, True)
expect('home path without slash', {'a.md': 'cd /home/alice\n'}, True)
expect('ordinary yaml key passes', {'b.yaml': 'sensor:\n  key: sensor_name\n'}, False)
expect('home path', {'a.py': "open('/home/alice/x')\n"}, True)
expect('windows path', {'a.md': 'C:\\Users\\alice\\x\n'}, True)
expect('personal email in file', {'a.md': 'mail me: alice@gmail.com\n'}, True)
expect('literal yaml password', {'b.yaml': 'wifi:\n  password: "hunter22"\n'}, True)
expect('literal api key', {'b.yaml': 'api:\n  encryption:\n    key: "c2VjcmV0c2VjcmV0c2VjcmV0c2VjcmV0c2VjcmV0MTI="\n'}, True)
expect('literal mesh key', {'b.yaml': 'fastcon:\n  mesh_key: "1a2b3c4d"\n'}, True)
expect('non-placeholder in example', {'examples/secrets.example.yaml': 'wifi_password: "realpass1"\n'}, True)
expect('secrets.yaml committed', {'secrets.yaml': 'x: !secret y\n'}, True)
expect('personal author email', {'a.md': 'hi\n'}, True, email='alice@gmail.com', history=True)
expect('noreply author passes', {'a.md': 'hi\n'}, False, history=True)
expect("GitHub's own address passes (merge button)", {'a.md': 'hi\n'}, False, email='noreply@github.com', history=True)
expect('an address that only ends like it', {'a.md': 'hi\n'}, True, email='xnoreply@github.com', history=True)
expect('an address that only starts like it', {'a.md': 'hi\n'}, True, email='noreply@github.com.example.net', history=True)


def trial_merge():
    """A pull request in CI: an old bad commit, a clean last commit, and on top GitHub's trial merge, which carries
    the contributor's account email. --range with the last commit reports the old commit and not the merge."""
    d = tempfile.mkdtemp(dir=BASE)
    try:
        def git(*args, email='t@users.noreply.github.com'):
            env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_COMMITTER_NAME='t', GIT_AUTHOR_EMAIL=email,
                       GIT_COMMITTER_EMAIL='noreply@github.com', GIT_CONFIG_GLOBAL='/dev/null',
                       GIT_CONFIG_NOSYSTEM='1')
            return subprocess.run(['git', *args], cwd=d, check=True, env=env, capture_output=True, text=True).stdout.strip()

        git('init', '-q', '-b', 'main')
        git('commit', '-q', '--allow-empty', '-m', 'old', email='alice@gmail.com')
        old = git('rev-parse', 'HEAD')
        git('checkout', '-q', '-b', 'pr')
        git('commit', '-q', '--allow-empty', '-m', 'last')
        last = git('rev-parse', 'HEAD')
        git('checkout', '-q', 'main')
        git('merge', '-q', '--no-ff', '-m', 'trial', 'pr', email='bob@gmail.com')
        merge = git('rev-parse', 'HEAD')
        r = subprocess.run([sys.executable, SCRIPT, '--history', '--range', last], cwd=d, capture_output=True, text=True,
                           env=dict(os.environ, CHECK_SECRETS_PRIVATE_NAMES=''))
        return r.returncode, r.stdout, old[:10], merge[:10]
    finally:
        shutil.rmtree(d, ignore_errors=True)


code, out, old, merge = trial_merge()
check('--range with one commit reads all history before it', code == 1 and old in out, out)
check("--range leaves GitHub's trial merge out", merge not in out, out)
# L1: in Markdown the YAML secret-key rule applies only inside fenced code blocks.
expect('prose Token: passes', {'a.md': 'Token: the lamp replies with its state.\n'}, False)
expect('prose Password: passes', {'a.md': 'Password: see the HA docs\n- key: press the pair button\n'}, False)
expect('prose before and after a fence passes',
       {'a.md': 'Token: first\n\n```\nlight:\n  name: x\n```\n\nPassword: later prose\n'}, False)
expect('bare fence secret', {'a.md': 'Intro\n```\nwifi:\n  password: hunter22\n```\n'}, True)
expect('esphome fence secret', {'a.md': '```esphome\napi:\n  encryption:\n    key: "c2VjcmV0c2VjcmV0"\n```\n'}, True)
expect('tilde fence secret', {'a.md': '~~~yml\nwifi:\n  password: hunter22\n~~~\n'}, True)
expect('block scalar in fence', {'a.md': '```yaml\nwifi:\n  password: |\n    hunter22\n```\n'}, True)
expect('unclosed fence runs to end of file', {'a.md': 'Text\n```yaml\nx: 1\n\nToken: abc123secret\n'}, True)
expect('tilde does not close backtick fence', {'a.md': '```\n~~~\ntoken: abc123secret\n```\n'}, True)
expect('other rules still on prose lines', {'a.md': 'Token: lamp at BE:28:4A:65:43:21\n'}, True)
expect('yaml file still checks every line', {'b.yaml': 'token: abc123secret\n'}, True)
expect('fenced secret in history', {'a.md': '```yaml\nwifi:\n  password: hunter22\n```\n'}, True, history=True)
expect('fenced secret only in history', {'a.md': 'Intro\n```yaml\nwifi:\n  x: 1\n```\n'}, True, history=True,
       then={'a.md': 'Intro\n```yaml\nwifi:\n  password: hunter22\n```\n'})
expect('removed secret stays in history', {'a.md': '```yaml\npassword: hunter22\n```\n'}, True, history=True,
       then={'a.md': 'gone\n'})
expect('prose edit in history passes', {'a.md': 'Intro\n'}, False, history=True,
       then={'a.md': 'Intro\nToken: the lamp replies.\n```\nx: 1\n```\n'})
expect('prose in history passes', {'a.md': 'Token: the lamp replies.\n'}, False, history=True)

# L2: an invalid private-name pattern fails closed (exit 2) without echoing the pattern.
secret_pat = 'zq9made(up'
for label, kw in (('env', {'private': 'fakehost\\d\n' + secret_pat}),
                  ('file', {'untracked': {'.check_secrets_private': '# made-up\nfakehost\\d\n' + secret_pat + '\n'}})):
    code, out, err = run({'a.md': 'hi\n'}, **kw)
    where = 'line 2 of CHECK_SECRETS_PRIVATE_NAMES' if label == 'env' else 'line 3 of .check_secrets_private'
    check(f'bad pattern in {label} exits 2', code == 2, f'exit {code}\n{out}{err}')
    check(f'bad pattern in {label} names its line', f'invalid private-name pattern on {where}' in err, err)
    check(f'bad pattern in {label} not echoed', 'zq9made' not in out + err and 'Traceback' not in err, out + err)
expect('private name from file', {'a.md': 'see host fakehost7\n'}, True,
       untracked={'.check_secrets_private': 'fakehost\\d\n'})

# Review round 1: fences under list items, in blockquotes, tab-indented "closers", fence length, line splitting.
listed = '1. Step\n\n    ```yaml\n    password: hunter22\n    ```\n'
quoted = '> ```yaml\n> wifi:\n>   password: hunter22\n> ```\n'
expect('fence under a list item', {'a.md': listed}, True)
expect('fence under a list item, history only', {'a.md': listed}, True, history=True, then={'a.md': 'gone\n'})
expect('fence in a blockquote', {'a.md': quoted}, True)
expect('fence in a blockquote, history only', {'a.md': quoted}, True, history=True, then={'a.md': 'gone\n'})
expect('tab-indented closer does not close', {'a.md': '```yaml\n\t```\npassword: hunter22\n```\n'}, True)
expect('shorter run does not close a longer fence', {'a.md': '````md\n```\npassword: hunter22\n````\n'}, True)
expect('form feed does not shift history lines', {'a.md': 'a\x0cb\n```yaml\npassword: hunter22\n```\n'}, True,
       history=True, then={'a.md': 'gone\n'})
expect('block scalar key at fence end does not leak into the next fence',
       {'a.md': '```yaml\npassword: |\n```\n\nSome prose.\n\n```yaml\nname: lamp\n```\n'}, False)
expect('indented closer under a list item ends the fence',
       {'a.md': '1. Step\n\n    ```yaml\n    name: x\n    ```\n\nToken: the lamp replies.\n'}, False)

# Paths git quotes or tab-terminates in diff headers, and non-ASCII names in the tree.
expect('md path with a space, history only', {'my doc.md': '```yaml\npassword: hunter22\n```\n'}, True,
       history=True, then={'my doc.md': 'gone\n'})
expect('yaml path with a space, history only', {'my conf.yaml': 'token: abc123secret\n'}, True, history=True,
       then={'my conf.yaml': 'x: 1\n'})
expect('non-ASCII md path, history only', {'caf\u00e9.md': '```yaml\npassword: hunter22\n```\n'}, True,
       history=True, then={'caf\u00e9.md': 'gone\n'})
expect('quoted md path (double quote in name), history only', {'say "hi".md': '```yaml\npassword: hunter22\n```\n'},
       True, history=True, then={'say "hi".md': 'gone\n'})
expect('non-ASCII yaml path in tree', {'caf\u00e9.yaml': 'token: abc123secret\n'}, True)
expect('non-ASCII forbidden file, history only', {'caf\u00e9.pem': 'x\n', 'a.md': 'hi\n'}, True, history=True,
       then={'caf\u00e9.pem': None})
expect('forbidden binary with a space, history only', {'my dump.bin': '\x00\x01\n', 'a.md': 'hi\n'}, True,
       history=True, then={'my dump.bin': None})


# Review round 2: inline-code openers, CR-only files, " and " in binary names, content lines that look like headers.
inline = '```x``` is inline\ntext\n```\npassword: hunter22\n```\n'
expect('inline code line does not open a fence', {'a.md': inline}, True)
expect('inline code line does not open a fence, history only', {'a.md': inline}, True, history=True,
       then={'a.md': 'gone\n'})
expect('tilde opener may have a backtick in its info string', {'a.md': '~~~ yaml `x`\npassword: hunter22\n~~~\n'}, True)
expect('CR-only yaml file', {'c.yaml': 'wifi:\r  password: hunter22\r'}, True)
expect('CR-only md file with a fence', {'a.md': 'Intro\r```yaml\rpassword: hunter22\r```\r'}, True)
expect('CR-only prose md passes', {'a.md': 'Token: the lamp replies.\rPassword: see the docs\r'}, False)
expect('CR-only yaml file, history only', {'c.yaml': 'wifi:\r  password: hunter22\r'}, True, history=True,
       then={'c.yaml': 'x: 1\n'})
expect('CR-only md fence, history only', {'a.md': 'Intro\r```yaml\rpassword: hunter22\r```\r'}, True,
       history=True, then={'a.md': 'gone\n'})
expect('CRLF line numbers unchanged', {'a.md': 'x\r\ny\r\n'}, False)
expect('binary name with " and ", history only', {'x and y.bin': '\x00\x01\n', 'a.md': 'hi\n'}, True,
       history=True, then={'x and y.bin': None})
expect('content line "++ b/..." is content, not a header', {'c.yaml': 'x: 1\n'}, True, history=True,
       then=[{'c.yaml': 'x: 1\n++ b/notes.txt\ntoken: abc123secret\n'}, {'c.yaml': 'x: 1\n'}])
expect('content line "++ b/..." in a clean change passes', {'c.yaml': 'x: 1\n'}, False, history=True,
       then={'c.yaml': 'x: 1\n++ b/notes.txt\ny: 2\n'})


def fail_closed_on_unreadable_file():
    """If git cannot show the file at that commit, every added Markdown line counts as fenced."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('check_secrets_under_test', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    d = tempfile.mkdtemp(dir=BASE)
    cwd, saved = os.getcwd(), dict(os.environ)
    try:
        os.environ.update(GIT_AUTHOR_NAME='t', GIT_COMMITTER_NAME='t', GIT_AUTHOR_EMAIL='t@users.noreply.github.com',
                          GIT_COMMITTER_EMAIL='t@users.noreply.github.com', GIT_CONFIG_GLOBAL='/dev/null',
                          GIT_CONFIG_NOSYSTEM='1', CHECK_SECRETS_PRIVATE_NAMES='fakehost\\d')
        subprocess.run(['git', 'init', '-q', '-b', 'main', d], check=True)
        os.chdir(d)
        with open('a.md', 'w') as f:
            f.write('Token: abc123secret\n')
        subprocess.run(['git', 'add', '-A'], check=True)
        subprocess.run(['git', 'commit', '-q', '-m', 'x'], check=True)
        real = mod.git

        def git(*args):
            if args[0] == 'show':
                raise subprocess.CalledProcessError(128, ['git', *args])
            return real(*args)
        mod.git = git
        sc = mod.Scanner()
        mod.scan_history(sc, None)
        return any('literal token' in o.lower() for o in sc.out)
    finally:
        os.chdir(cwd)
        os.environ.clear()
        os.environ.update(saved)
        shutil.rmtree(d, ignore_errors=True)


check('unreadable file at a commit is treated as fenced', fail_closed_on_unreadable_file())

code, out, err = run({'a.md': 'hi\n'}, private='zq{4294967296}')
check('overflowing pattern exits 2', code == 2 and 'invalid private-name pattern on line 1 of' in err,
      f'exit {code}\n{out}{err}')
check('overflowing pattern not echoed', 'zq' not in out + err and 'Traceback' not in err, out + err)

# L3: a note when no private-name list is loaded; exit status unaffected.
code, out, err = run({'a.md': 'hi\n'})
check('no-list note', code == 0 and 'check_secrets: no private-name list loaded' in err, f'exit {code}\n{err}')
code, out, err = run({'a.md': 'hi\n'}, private='fakehost\\d')
check('no note with a list', code == 0 and 'no private-name list' not in err, f'exit {code}\n{err}')
check('skipped part named', 'SKIPPED' not in err and '(private names not checked)' not in out)
code, out, err = run({'a.md': 'hi\n'})
check('skipped part named', code == 0 and 'SKIPPED' in err and 'clean (private names not checked)' in out, out + err)
os.environ['GITHUB_ACTIONS'] = 'true'
code, out, _ = run({'a.md': 'hi\n'})
check('skipped part is a warning in CI, not a failure', code == 0 and out.startswith('::warning '), out)
del os.environ['GITHUB_ACTIONS']

# Generic 12-hex addresses, IPv6, host names and Wi-Fi names. All made up.
for name, text in {
        'generic 12-hex': 'lamp a4c138526b7e found', '12-hex upper case': 'A4C138526B7E',
        '12-hex with 0x': 'addr = 0xA4C138526B7E;', '12-hex in an entity ID': 'light.lamp_a4c138526b7e',
        'link-local IPv6': 'at fe80::a6c1:38ff:fe52:6b7e%eth0', 'unique local IPv6': 'http://[fd12:3456:789a::7]/',
        'global IPv6': 'from 2600:1700:4a2:9::1f', 'full IPv6': '2600:1700:04a2:0009:0000:0000:0000:001f',
        'IPv6 prefix': 'route 2600:1700:4a2::/48',
        '.local host': 'ping porch-esp.local', '.lan host': 'http://nas.lan:8080/x', '.home.arpa host': 'a.b.home.arpa',
        '.internal host': 'see git.corp.internal.', 'Wi-Fi name in a log': "[C][wifi:1]:   SSID: 'Hillside 5G'"}.items():
    expect(name, {'a.md': text + '\n'}, True)
    expect(name + ', history only', {'a.md': text + '\n'}, True, history=True, then={'a.md': 'gone\n'})
expect('Wi-Fi name in yaml', {'b.yaml': 'wifi:\n  ssid: "Hillside 5G"\n'}, True)
expect('Wi-Fi name in a network list', {'b.yaml': 'wifi:\n  networks:\n  - ssid: Hillside\n'}, True)
expect('Wi-Fi name in the example secrets', {'examples/secrets.example.yaml': 'wifi_ssid: "Hillside 5G"\n'}, True)
for name, text in {
        'git hash': 'bee97b965336a78fc14f8ade991a2e6fa66c75b8', 'short hash': 'commit bee97b9653',
        '12 digits': '202601021530', '12 letters': 'abcdefabcdef', 'payload': 'ff0000ff0000 and 81000000ff00',
        'longer payload': 'a4c138526b7e00', 'documentation IPv6': '2001:db8::1', 'loopback': '::1 and ::',
        'time': 'at 12:34:56 and 2026:10', 'C++ scope': 'std::string fd::x, cafe::y', 'version': '2026.10.1',
        'example hosts': 'http://homeassistant.local:8123 and bridge.local', 'method call': 'this.local(x) a.home()',
        'file names': 'a.local.yaml, secrets.local_x', 'prose': 'set the SSID: it is in secrets.yaml'}.items():
    expect(name + ' passes', {'a.md': text + '\n'}, False)
expect('ssid from a secret passes', {'b.yaml': 'wifi:\n  ssid: !secret wifi_ssid  # yours\n  ap:\n    ssid: ${name}\n'}, False)
expect('placeholder Wi-Fi name passes', {'examples/secrets.example.yaml': 'wifi_ssid: "MyWifi"\n'}, False)
code, out, err = run({'photo.dat': '\udcff\udcfe'})  # bytes ff fe: not UTF-8
check('a file it cannot read is named', code == 0 and 'photo.dat: not a text file' in err, f'exit {code}\n{err}')

# A known commit: its addresses pass, its message is still read, and another commit's address is still found.
spec = importlib.util.spec_from_file_location('check_secrets', SCRIPT)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


class Found:
    def __init__(self):
        self.out, self.read = [], []

    def line(self, where, *_, **__):
        self.read.append(where)


known, other, found = next(iter(tool.KNOWN_COMMITS)), 'f' * 40, Found()
records = ''.join(f'\x1e{sha}\x1falice@gmail.com\x1fnoreply@github.com\x1fmessage\n' for sha in (known, other))
tool.git = lambda *args: records if '--format=%x1e%H%x1f%ae%x1f%ce%x1f%B' in args else ''
tool.scan_history(found, '')
check('only the known commit passes', found.out == [f'commit {other[:10]}: author email is not a noreply address'], str(found.out))
check('its message is still read', f'commit {known[:10]} message' in found.read, str(found.read))
print('secret check tests: ' + ('all ok' if fails == 0 else f'{fails} failed'))
sys.exit(1 if fails else 0)
