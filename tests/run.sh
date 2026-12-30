#!/bin/bash
# Runs every protocol's host tests (tests/<protocol>/run.sh) and the registry check.
set -eo pipefail
mkdir -p "${HOME}/.cache"
here=$(cd "$(dirname "$0")" && pwd)
for r in "$here"/*/run.sh; do echo "== $r"; bash "$r"; done
# The template must keep compiling and passing so it stays a trustworthy starting point.
tmpl=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$tmpl"' EXIT
t="$here/../templates/protocol"
(ulimit -v 4000000; g++ -std=c++17 -Wall -I"$t" -o "$tmpl/t" "$t/tests/template_frames_test.cpp" && timeout -k 5 20 "$tmpl/t")
python3 "$here/../scripts/registry_table.py" --check
(cd "$here/.." && python3 scripts/check_secrets.py)
echo "all tests passed"
