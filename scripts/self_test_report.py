#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Check a pasted bridge self-test report (docs/SELF_TEST.md).

  scripts/self_test_report.py FILE      check every report block in FILE (a log copy or an issue body)
  scripts/self_test_report.py -         read from standard input

For each block between "---- LinkaBLE Hub self-test v1 ----" and "---- end ----" it strips ESPHome log prefixes,
recomputes the CRC-32 of the lines before the check line, and looks for things a report must never hold: a full
Bluetooth address or an IP address. It prints the block's protocol, outcome and summary, and the `self_test:` value
for devices/registry.yaml. A block in which no step was sent to the lamp gets no such value: it is intact, but it shows
nothing about the product. Exit status 0 when every block is intact, clean and has at least one sent step, 1 otherwise
(or when there is no block).

The CRC only shows the block was copied without changes. It is not a signature: anyone can write a block with a
valid check line. A maintainer still reads the block and the reporter's own description.
"""
import re
import sys
import zlib

BEGIN = "---- LinkaBLE Hub self-test v1 ----"
END = "---- end ----"
# "[12:34:56][I][bridge_self_test:210]: " and color codes, as `esphome logs` and the web log print them.
PREFIX = re.compile(r"^(?:\x1b\[[0-9;]*m)*(?:\[\d{2}:\d{2}:\d{2}(?:\.\d+)?\])?(?:\[[A-Z]\]\[[^\]]*\]:\s?)?")
ANSI = re.compile(r"\x1b\[[0-9;]*m")
FULL_MAC = re.compile(r"(?<![0-9A-Fa-f])([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f])")
# The same address written without separators ("be284a000001"): twelve hex digits standing alone.
BARE_MAC = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{12}(?![0-9A-Fa-f])")
IPV4 = re.compile(r"(?<![0-9.])(?:\d{1,3}\.){3}\d{1,3}(?![0-9.])")
KNOWN_KEYS = {
    "format", "firmware", "esphome", "chip", "protocol", "lamp", "lamp_type", "heartbeat", "heartbeat_version",
    "heartbeat_caps", "fastcon_component", "readback", "state_before", "advertised_name", "restore", "outcome",
    "summary",
}
STEP_KEY = re.compile(r"^step \d+ [a-z0-9]+$")
# sent= on step and restore lines: yes, no, or unknown (a step stopped before its result by a driver that can't tell).
SENT = re.compile(r"^sent=(yes|no|unknown) ")
# git describe's commit part ("-g" + hex) in the firmware line: a commit hash, not an address.
DESCRIBE_HASH = re.compile(r"-g[0-9a-f]+")


def clean(line):
    return ANSI.sub("", PREFIX.sub("", line.rstrip("\r\n"))).rstrip()


def blocks(text):
    """Yields the lines of each block, markers included, with log prefixes removed."""
    cur = None
    for raw in text.splitlines():
        line = clean(raw)
        if line == BEGIN:
            cur = [line]
        elif cur is not None:
            cur.append(line)
            if line == END:
                yield cur
                cur = None
    if cur is not None:
        yield cur  # unterminated: reported as such


def check_block(lines):
    """Returns (problems, info): problems is a list of strings (empty = good), info a dict."""
    problems, info = [], {}
    steps = sent = 0
    if lines[-1] != END:
        return ["the block has no end marker (cut off?)"], info
    body = lines[1:-1]
    if not body or not body[-1].startswith("check: crc32="):
        return ["the block has no check line"], info
    claimed = body[-1][len("check: crc32="):]
    payload = "".join(line + "\n" for line in body[:-1])
    computed = f"{zlib.crc32(payload.encode('ascii', 'replace')) & 0xFFFFFFFF:08x}"
    info["crc32"] = computed
    if claimed != computed:
        problems.append(f"check line says {claimed}, the lines give {computed}: the block was changed or cut")
    for line in body[:-1]:
        key, sep, value = line.partition(": ")
        if not sep:
            problems.append(f"not a 'key: value' line: {line!r}")
            continue
        if key not in KNOWN_KEYS and not STEP_KEY.match(key):
            problems.append(f"unknown line {key!r} (newer report format?)")
        if key in ("protocol", "outcome", "summary", "firmware"):
            info[key] = value
        if (key == "restore" or STEP_KEY.match(key)) and not SENT.match(value):
            problems.append(f"{key}: sent= must be yes, no or unknown")
        if STEP_KEY.match(key):
            steps += " result=skipped" not in value  # skipped: does not apply to this lamp (color on a white one)
            sent += value.startswith("sent=yes ")
        bare = DESCRIBE_HASH.sub("", value) if key == "firmware" else line
        if FULL_MAC.search(line) or BARE_MAC.search(bare):
            problems.append(f"a full Bluetooth address in: {key}")
        # A heartbeat version is "family.factory.ability2.ability1.build": five numbers, which IPV4's guards (no digit
        # or dot on either side) never match, so heartbeat_version lines are checked like every other line.
        if IPV4.search(line):
            problems.append(f"an IP address in: {key}")
    if not info.get("protocol"):
        problems.append("no protocol line")
    # Counted from the step lines, not the summary, which is only a repeat of them.
    info["steps"], info["sent"] = steps, sent
    if sent == 0:
        problems.append("no step was sent to the lamp: this report shows nothing about the product")
    return problems, info


def main(argv):
    if len(argv) != 2:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    text = sys.stdin.read() if argv[1] == "-" else open(argv[1], encoding="utf-8", errors="replace").read()
    found = list(blocks(text))
    if not found:
        print("no self-test report block found")
        return 1
    bad = 0
    for n, lines in enumerate(found, 1):
        problems, info = check_block(lines)
        print(f"block {n}: protocol {info.get('protocol', '?')}, firmware {info.get('firmware', '?')}, "
              f"outcome {info.get('outcome', '?')}")
        if "summary" in info:
            print(f"  {info['summary']}")
        for p in problems:
            print(f"  PROBLEM: {p}")
        if problems:
            bad += 1
        else:
            if info["sent"] < info["steps"]:
                print(f"  note: only {info['sent']} of {info['steps']} steps were sent")
            print(f"  ok; registry report field: self_test: \"{info['crc32']}\"")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
