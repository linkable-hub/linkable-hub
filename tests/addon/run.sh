#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# Tests of the add-on. The browser part runs when Playwright is there: PLAYWRIGHT_PYTHON names a Python that has it.
# With CI set it must be there, unless BROWSER_TESTS=skip says that it is left out on purpose. BROWSER_TESTS=2/3 runs only the
# second third of the browser tests and nothing else (browser_share.py).
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd)
export PYTHONDONTWRITEBYTECODE=1
if ! python3 -c 'import aiohttp, aiomqtt, cryptography, dbus_fast, yaml' 2>/dev/null; then
  [ -z "$CI" ] || { echo "a package of the add-on is missing"; exit 1; }
  echo "add-on tests skipped: python3 lacks a package (pip install -r addon/requirements.txt pyyaml)"; exit 0
fi
browser=${PLAYWRIGHT_PYTHON:-python3}
case "$BROWSER_TESTS" in */*)
  timeout -k 5 900 "$browser" "$here/browser_share.py" "$BROWSER_TESTS"; exit ;;
esac
timeout -k 5 120 python3 "$here/test_addon.py"
timeout -k 5 120 python3 "$here/test_networks.py"
timeout -k 5 120 python3 "$here/test_bridge_keys.py"
timeout -k 5 120 python3 "$here/test_first_key.py"
timeout -k 5 120 python3 "$here/test_other_network.py"
timeout -k 5 120 python3 "$here/test_slot_pair.py"
timeout -k 5 120 python3 "$here/test_export.py"
timeout -k 5 120 python3 "$here/test_tabs.py"
timeout -k 5 120 python3 "$here/test_shows.py"
timeout -k 5 120 python3 "$here/test_numbers.py"
timeout -k 5 120 python3 "$here/test_one_lamp.py"
timeout -k 5 120 python3 "$here/test_sender.py"
timeout -k 5 120 python3 "$here/test_map.py"
timeout -k 5 120 python3 "$here/test_satellite.py"
timeout -k 5 120 python3 "$here/test_bluetooth.py"
timeout -k 5 120 python3 "$here/test_offers.py"
timeout -k 5 120 python3 "$here/test_firmware.py"
timeout -k 5 120 python3 "$here/test_support.py"
timeout -k 5 120 python3 "$here/test_start_over.py"
timeout -k 5 120 python3 "$here/test_removal.py"
timeout -k 5 120 python3 "$here/test_install.py"
timeout -k 5 60 python3 "$here/test_short_text.py"
timeout -k 5 300 python3 "$here/test_rekey.py"  # takes about 2 minutes
if [ "$BROWSER_TESTS" = skip ]; then
  echo "browser tests left out on purpose (BROWSER_TESTS=skip)"
elif "$browser" -c 'import playwright' 2>/dev/null; then
  timeout -k 5 600 "$browser" "$here/test_browser.py"
  timeout -k 5 600 "$browser" "$here/test_browser_networks.py"
  timeout -k 5 300 "$browser" "$here/test_browser_bridge_keys.py"
  timeout -k 5 300 "$browser" "$here/test_browser_first_key.py"
  timeout -k 5 300 "$browser" "$here/test_browser_support.py"
  timeout -k 5 450 "$browser" "$here/test_browser_one_lamp.py"
  timeout -k 5 600 "$browser" "$here/test_browser_rekey.py"
  timeout -k 5 450 "$browser" "$here/test_browser_satellite.py"
  timeout -k 5 300 "$browser" "$here/test_browser_start_over.py"
  timeout -k 5 300 "$browser" "$here/test_browser_update.py"
  timeout -k 5 450 "$browser" "$here/test_browser_scroll.py"
else
  [ -z "$CI" ] || { echo "the browser tests cannot run: no Playwright for Python"; exit 1; }
  echo "!!!! BROWSER TESTS NOT RUN: $browser has no Playwright. Set PLAYWRIGHT_PYTHON to a Python that has it. !!!!" >&2
fi
