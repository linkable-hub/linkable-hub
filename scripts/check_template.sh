#!/bin/bash
# Proves the protocol template wires up: copies it into a temp project as a throwaway component
# "tplcheck", then runs `esphome config` (or `esphome compile` with --compile).
# Needs `esphome` on PATH (or ESPHOME=/path/to/esphome).
set -e
here=$(cd "$(dirname "$0")/.." && pwd)
E=${ESPHOME:-esphome}
mkdir -p "${HOME}/.cache"
tmp=$(mktemp -d "${HOME}/.cache/ble-bridge-tpl.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/components"
cp -r "$here/templates/protocol" "$tmp/components/tplcheck"
rm -rf "$tmp/components/tplcheck/tests" "$tmp/components/tplcheck/light.py"
cat > "$tmp/secrets.yaml" <<'Y'
wifi_ssid: "x"
wifi_password: "password123"
Y
cat > "$tmp/t.yaml" <<'Y'
esphome:
  name: tplcheck
esp32:
  board: esp32dev
  framework:
    type: esp-idf
wifi:
  ssid: !secret wifi_ssid
  password: !secret wifi_password
external_components:
- source:
    type: local
    path: components
  components: [tplcheck]
esp32_ble:
tplcheck:
Y
cd "$tmp"
if [ "$1" = "--compile" ]; then (ulimit -v 16000000; $E compile t.yaml); else $E config t.yaml > /dev/null; fi
echo "template wiring ok"
