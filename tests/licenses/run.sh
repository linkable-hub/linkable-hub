#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# The license lines at the top of each file (scripts/license_headers.py), and that script itself.
set -e
here=$(cd "$(dirname "$0")" && pwd)
python3 "$here/test_license_headers.py"
python3 "$here/../../scripts/license_headers.py"
