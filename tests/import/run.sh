#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# The importers (scripts/brmesh_import.py, scripts/addon_import.py) on made-up data. Needs python3-cryptography.
set -e
cd "$(dirname "$0")"
python3 -I -B test_brmesh_import.py
python3 -I -B test_addon_import.py
