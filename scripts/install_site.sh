#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# Puts the install page and the firmware of one or both channels into a new folder. It publishes nothing.
#   scripts/install_site.sh <new folder> [release=<folder>] [beta=<folder>]    folders as scripts/build_firmware.sh makes them
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
site=${1:?folder}; shift
[ $# -gt 0 ] || { echo "which firmware? release=<folder> or beta=<folder>" >&2; exit 1; }
[ ! -e "$site" ] || { echo "$site exists already" >&2; exit 1; }
for c in "$@"; do
  case "$c" in release=?*|beta=?*) ;; *) echo "unknown channel: $c" >&2; exit 1 ;; esac
  (cd "${c#*=}" && sha256sum -c --quiet SHA256SUMS)
done
mkdir -p "$site/firmware"
cp -r "$here"/docs/install/. "$site/"
cp "$here/LICENSE" "$site/"
for c in "$@"; do
  to="$site/firmware/${c%%=*}"; mkdir "$to"
  cp "${c#*=}/SHA256SUMS" "$to/"
  while read -r _ file; do cp "${c#*=}/$file" "$to/"; done < "$to/SHA256SUMS"   # only what was checked
done
echo "Ready: $site"
