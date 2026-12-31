#!/bin/bash
# Runs every protocol's host tests (tests/<protocol>/run.sh) and the registry check.
# With --part <name> only one part of them, so that CI can run the parts side by side:
#   addon, links (the slow ones of the bridges), rest (everything that no other part names, so a new folder is never left out)
# --list shows what would run.
set -eo pipefail
mkdir -p "${HOME}/.cache"
here=$(cd "$(dirname "$0")" && pwd)
links="bridge_link lamp_test"
part=all; list=
while [ $# -gt 0 ]; do case "$1" in
  --part) part=$2; shift 2 || { echo "--part needs a name" >&2; exit 2; } ;;
  --list) list=1; shift ;;
  *) echo "unknown option $1" >&2; exit 2 ;;
esac; done
case "$part" in all|addon|links|rest) ;; *) echo "unknown part '$part'" >&2; exit 2 ;; esac
for r in "$here"/*/run.sh; do
  name=$(basename "$(dirname "$r")")
  case " $links " in *" $name "*) in=links ;; *) in=rest ;; esac
  [ "$name" != addon ] || in=addon
  [ "$part" = all ] || [ "$part" = "$in" ] || continue
  if [ -n "$list" ]; then echo "$name"; continue; fi
  echo "== $r"; bash "$r"
done
if [ "$part" = all ] || [ "$part" = rest ]; then
  if [ -n "$list" ]; then echo "template, registry table, secrets"; exit; fi
  # The template must keep compiling and passing so it stays a trustworthy starting point.
  tmpl=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$tmpl"' EXIT
  t="$here/../templates/protocol"
  (ulimit -v 4000000; g++ -std=c++17 -Wall -I"$t" -o "$tmpl/t" "$t/tests/template_frames_test.cpp" && timeout -k 5 20 "$tmpl/t")
  python3 "$here/../scripts/registry_table.py" --check
  (cd "$here/.." && python3 scripts/check_secrets.py)
fi
[ -n "$list" ] || echo "all tests passed$([ "$part" = all ] || echo " (part: $part)")"
