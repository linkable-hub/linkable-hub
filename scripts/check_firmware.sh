#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# `esphome config` on the ready-made firmware (docs/INSTALL.md): every image, what may not be in it, and a bridge taken over
# into ESPHome. Compiles nothing. Needs esphome (or ESPHOME=/path/to/esphome) and git.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
E=${ESPHOME:-esphome}
mkdir -p "$HOME/.cache"
tmp=$(mktemp -d "$HOME/.cache/linkable-check.XXXXXX"); trap 'rm -rf "${tmp:?}"' EXIT
mkdir "$tmp/repo" "$tmp/own"
cp -r "$here/components" "$here/packages" "$here/firmware" "$tmp/repo/"
config() { (ulimit -v 16000000; timeout -k 5 300 "$E" "$@" > "$tmp/out.txt" 2>&1) || { cat "$tmp/out.txt"; exit 1; }; }
has() { grep -qE -- "$1" "$tmp/out.txt" || { echo "missing: $1" >&2; exit 1; }; }
hasnt() { if grep -nE -- "$1" "$tmp/out.txt"; then echo "may not be there: $1" >&2; exit 1; fi; }

cd "$tmp/repo/firmware"
for f in esp32*.yaml; do
  i=${f%.yaml}
  echo "== $i"
  config -s image "$i" -s version 1.2.3 -s channel release -s ref v1.2.3 config factory.yaml
  has '^  name_add_mac_suffix: true'
  has '^  flash_size: 4MB'
  has '^    ap_timeout: 0s'
  has '^  timeout: 30min'
  has '^  reboot_timeout: 6h'
  has 'set_source_provisioned'   # a bridge with a key never closes: scripts/check_adoption.sh
  has "source: https://[^ ]*/firmware/release/$i\.json"
  has "package_import_url: github://linkable-hub/linkable-hub/firmware/$i\.yaml@v1\.2\.3"
  hasnt 'password:|mesh_key:|^ +key: [^!]|platform: esphome$|port: 3232'
done

echo "== taken over into ESPHome"
# What ESPHome writes for an imported bridge, with GitHub replaced by this clone.
ref=$(sed -n 's/^  linkable_source: .*@//p' bridge.yaml)
git -C "$tmp/repo" init -q -b "$ref"
git -C "$tmp/repo" add -A
git -C "$tmp/repo" -c user.name=x -c user.email=x@example.com commit -qm x
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="url.file://$tmp/repo.insteadOf" GIT_CONFIG_VALUE_0=https://github.com/linkable-hub/linkable-hub.git
cd "$tmp/own"
cat > bridge.yaml <<Y
substitutions:
  name: linkable-hub-a1b2c3
  friendly_name: LinkaBLE Hub a1b2c3
packages:
  linkable-hub.bridge: github://linkable-hub/linkable-hub/firmware/esp32s3.yaml@$ref
esphome:
  name: \${name}
  name_add_mac_suffix: false
  friendly_name: \${friendly_name}
api:
  encryption:
    key: $(head -c 32 /dev/zero | tr '\0' x | base64)
wifi:
  ssid: example
  password: example-password
Y
config config bridge.yaml
has '^  name: linkable-hub-a1b2c3'
has 'url: https://github.com/linkable-hub/linkable-hub.git'
has '^  flash_size: 4MB'
has 'platform: esphome$'
has 'action: fastcon_set_key'
hasnt '^update:'   # the next ready-made firmware would replace the own one
echo "the ready-made firmware is fine"
