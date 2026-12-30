#!/bin/bash
# SPDX-FileCopyrightText: 2026 Zoft123
# SPDX-License-Identifier: GPL-3.0-or-later
# scripts/pc_bluetooth.py without Bluetooth: its frames must be the ones the firmware's own code builds.
set -e
here=$(cd "$(dirname "$0")" && pwd); SRC="$here/../../components/fastcon"
mkdir -p "${HOME}/.cache"
OUT=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$OUT"' EXIT
(ulimit -v 4000000; g++ -std=gnu++17 -Wall -Wextra $EXTRA_FLAGS -I"$here/../fastcon/stub" -I"$SRC" \
  "$here/frames.cpp" "$SRC/protocol.cpp" "$SRC/utils.cpp" -o "$OUT/frames")
python3 -I -B "$here/test_pc_bluetooth.py" "$OUT/frames"
