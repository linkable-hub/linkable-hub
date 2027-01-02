#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
# Host tests of the ready-made firmware: manifests, channels and the install page. Builds nothing.
set -e
cd "$(dirname "$0")"
mkdir -p "$HOME/.cache"
python3 -B -W error -m unittest test_firmware
bash -n ../../scripts/build_firmware.sh
bash -n ../../scripts/check_firmware.sh
bash -n ../../scripts/check_adoption.sh
