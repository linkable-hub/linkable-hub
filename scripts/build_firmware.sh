#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# Builds the ready-made firmware (docs/INSTALL.md) into build/firmware/ (ignored by git). It publishes nothing.
#   scripts/build_firmware.sh [image ...]    images: firmware/esp32*.yaml, all without arguments
#   scripts/build_firmware.sh --manifests    only checks the images that are there and writes their manifests
# Needs esphome (or ESPHOME=/path/to/esphome) and python3. RUN=<command> goes in front of each compile.
# SITE=http://... : bridges look for updates there instead of on our page, to try updates (docs/INSTALL.md).
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
E=${ESPHOME:-esphome}
out="$here/build/firmware"
work=${LINKABLE_BUILD_CACHE:-$HOME/.cache/linkable-firmware}
version=$(sed -n 's/^#define FASTCON_VERSION "\(.*\)"/\1/p' "$here/components/fastcon/version.h")
[ -n "$version" ] || { echo "no version in components/fastcon/version.h" >&2; exit 1; }
# The same rule as in scripts/check_version.py: a beta is the branch, a release its tag.
case "$version" in *-*) channel=beta; ref=beta ;; *) channel=release; ref="v$version" ;; esac

images=(esp32 esp32s3 esp32s3-uart esp32c3 esp32c3-uart)
if [ "${1:-}" = --manifests ]; then images=(); elif [ $# -gt 0 ]; then images=("$@"); fi
for i in "${images[@]}"; do
  case "$i" in esp32*) ;; *) echo "unknown image: $i" >&2; exit 1 ;; esac
  [ -f "$here/firmware/$i.yaml" ] || { echo "unknown image: $i" >&2; exit 1; }
done
mkdir -p "$out" "$work/firmware"
# In a copy, so nobody's own secrets.yaml can end up in a public image.
rm -rf "${work:?}/components" "${work:?}/packages"
cp -r "$here/components" "$here/packages" "$work/"
rm -f "${work:?}/packages/secrets.yaml" "${work:?}/firmware/secrets.yaml"
cp "$here"/firmware/*.yaml "$work/firmware/"
for i in "${images[@]}"; do
  echo "== $i $version"
  built="$work/firmware/.esphome/build/$i/build"
  rm -f "${built:?}/firmware.factory.bin" "${built:?}/firmware.ota.bin"   # else a failed build could hand out old ones
  (cd "$work/firmware"; ulimit -v 16000000
   ${RUN:-} "$E" -s image "$i" -s version "$version" -s channel "$channel" -s ref "$ref" ${SITE:+-s site "$SITE"} compile factory.yaml)
  cp "$built/firmware.factory.bin" "$out/$i.factory.bin"
  cp "$built/firmware.ota.bin" "$out/$i.ota.bin"
done
python3 -I "$here/scripts/firmware_manifest.py" "$out" "$version"
