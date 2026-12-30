#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# One version everywhere (scripts/check_version.py), and that check itself.
set -e
here=$(cd "$(dirname "$0")" && pwd)
python3 "$here/test_check_version.py"
python3 "$here/../../scripts/check_version.py"
