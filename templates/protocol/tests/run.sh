#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Chris Valentino
# Host tests for this protocol's frame builders. Lives in tests/<name>/, next to <name>_frames_test.cpp.
set -e
here=$(cd "$(dirname "$0")" && pwd); name=$(basename "$here"); comp="$here/../../components/$name"
mkdir -p "${HOME}/.cache"
tmp=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
(ulimit -v 4000000; g++ -std=c++17 -Wall -I"$comp" -o "$tmp/f" "$here/${name}_frames_test.cpp" && timeout -k 5 20 "$tmp/f")
echo "$name host tests passed"
