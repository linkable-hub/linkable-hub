#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
set -e
cd "$(dirname "$0")/../.."
python3 tests/secrets/test_check_secrets.py
