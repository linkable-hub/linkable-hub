#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# The workflows in .github/workflows: nothing left out, and actions pinned.
set -e
here=$(cd "$(dirname "$0")" && pwd)
python3 "$here/test_workflows.py"
