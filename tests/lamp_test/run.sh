#!/bin/bash
# SPDX-FileCopyrightText: 2026 Chris Valentino
# SPDX-License-Identifier: GPL-3.0-or-later
# scripts/lamp_test.py against a fake Home Assistant, a fake bridge log and simulated lamps. No network but 127.0.0.1.
set -e
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "${HOME}/.cache"
OUT=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$OUT"' EXIT
(ulimit -v 4000000; TMPDIR="$OUT" timeout -k 5 300 python3 -I -B "$here/test_lamp_test.py")
