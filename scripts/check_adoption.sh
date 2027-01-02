#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# Who may connect to the ready-made firmware, and how long: firmware/adoption.yaml in ESPHome for this computer, with a window of
# a few seconds and a network that can be away, and fastcon_get_keys from packages/fastcon_without_key.yaml with a made-up key. Needs esphome (or ESPHOME=/path/to/esphome) and a C++ compiler.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
E=$(command -v "${ESPHOME:-esphome}")
PY=$(head -1 "$E" | sed 's/^#! *//')   # the Python that ESPHome runs in
mkdir -p "$HOME/.cache"
tmp=$(mktemp -d "$HOME/.cache/linkable-adoption.XXXXXX"); trap 'rm -rf "${tmp:?}"' EXIT
cp "$here/firmware/adoption.yaml" "$tmp/"
# ESPHome on a computer thinks it is always connected. Here it isn't while there is a file named "away".
mkdir "$tmp/components"
cp -r "$("$PY" -c 'import esphome, os; print(os.path.dirname(esphome.__file__))')/components/network" "$tmp/components/"
grep -q 'return true;  // Assume it' "$tmp/components/network/util.h"
sed -i 's/return true;  \/\/ Assume it.*/return access("away", F_OK) != 0;/; s/^#pragma once/#pragma once\n#include <unistd.h>/' "$tmp/components/network/util.h"
# The action as it is in the package, with a stand-in for the component, which needs Bluetooth.
sed -n '/^  - action: fastcon_get_keys$/,/^  # Stores a key /p' "$here/packages/fastcon_without_key.yaml" | sed 's/id(fastcon_controller)/StandIn()/' > "$tmp/action.txt"
grep -q 'StandIn().keys_told' "$tmp/action.txt"
cat > "$tmp/stand_in.h" <<'C'
#pragma once
#include <string>
#include <vector>
struct Told { uint8_t number; bool active; std::string key; std::vector<uint8_t> lamps; };
struct StandIn { std::vector<Told> keys_told() { return {{1, true, "1a2b3c4d", {1, 2}}}; } };
C
cat > "$tmp/test.yaml" <<'Y'
substitutions:
  adoption_window: 6s
esphome:
  name: adoption-test
  includes: [stand_in.h]
host:
logger:
external_components:
- source: {type: local, path: components}
  components: [network]
api:
  port: 16053
  reboot_timeout: 0s
  actions:
@action@
packages:
  adoption: !include adoption.yaml
Y
sed -i -e "/^@action@$/{r $tmp/action.txt" -e 'd}' "$tmp/test.yaml"
cd "$tmp"
(ulimit -v 16000000; timeout -k 5 600 "$E" compile test.yaml > out.txt 2>&1) || { tail -40 out.txt; exit 1; }
program=$(find "$tmp/.esphome/build" -type f -name 'adoption-test' -perm -u+x | head -1)
[ -n "$program" ] || program=$(find "$tmp/.esphome/build" -type f -name program | head -1)
# Its clock counts from the start of the computer. A bridge counts from its own.
cat > clock.c <<'C'
#define _GNU_SOURCE
#include <dlfcn.h>
#include <time.h>
int clock_gettime(clockid_t clock, struct timespec *now) {
  static int (*real)(clockid_t, struct timespec *);
  static time_t start;
  if (!real) real = (int (*)(clockid_t, struct timespec *)) dlsym(RTLD_NEXT, "clock_gettime");
  int result = real(clock, now);
  if (clock == CLOCK_MONOTONIC) { if (!start) start = now->tv_sec; now->tv_sec -= start; }
  return result;
}
C
cc -shared -fPIC -o clock.so clock.c -ldl
HOME="$tmp" timeout -k 5 180 "$PY" -B "$here/tests/firmware/adoption.py" "$program" "$tmp"
