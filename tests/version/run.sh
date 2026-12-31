#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# One version everywhere (scripts/check_version.py), that check itself, and the scripts for betas and releases.
set -e
here=$(cd "$(dirname "$0")" && pwd)
python3 "$here/test_check_version.py"
python3 "$here/test_set_version.py"
python3 "$here/test_release_check.py"
python3 "$here/test_firmware_version.py"
python3 "$here/../../scripts/check_version.py"
