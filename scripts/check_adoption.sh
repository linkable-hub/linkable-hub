#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# Who may connect to the ready-made firmware, and how long: firmware/adoption.yaml in ESPHome for this computer, with a window of
# a few seconds and a network that can be away. And what the FastCon actions for keys, lamp slots and pairing do before there is a key for
# Home Assistant, with a key in the YAML, and without `encryption:`. Needs esphome (or ESPHOME=/path/to/esphome) and a C++ compiler.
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
"$PY" -B "$here/tests/firmware/adoption_actions.py" "$here/packages" "$tmp"
cp "$here/components/fastcon/fastcon_allowed.h" "$tmp/"
config() {   # name, what goes under api:, more packages
  cat > "$tmp/$1.yaml" <<Y
substitutions:
  adoption_window: 6s
esphome:
  name: $1
  includes: [stand_in.h, fastcon_allowed.h]
host:
logger:
external_components:
- source: {type: local, path: components}
  components: [network]
api:
  port: 16053
  reboot_timeout: 0s
$2
packages:
  actions: !include actions.yaml
$3
Y
}
config ready-made "" "  adoption: !include adoption.yaml"
config own-key "  encryption: {key: $("$PY" -c 'import base64; print(base64.b64encode(bytes(range(1, 33))).decode())')}" ""
config no-encryption "" ""
cd "$tmp"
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
for name in ready-made own-key no-encryption; do
  echo "== $name"
  (ulimit -v 16000000; timeout -k 5 600 "$E" compile "$name.yaml" > out.txt 2>&1) || { tail -40 out.txt; exit 1; }
  program=$(find "$tmp/.esphome/build/$name" -type f \( -name "$name" -o -name program \) -perm -u+x | head -1)
  HOME="$tmp" timeout -k 5 180 "$PY" -B "$here/tests/firmware/adoption.py" "$program" "$tmp" "$name"
done
