# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The version of LinkaBLE Hub that this code belongs to. Without ESPHome, so that tests/version can use it."""
import pathlib
import re

# Read while the firmware is made: a firmware without FastCon doesn't get this file itself.
VERSION_H = pathlib.Path(__file__).resolve().parent.parent / "fastcon" / "version.h"


def version(path=VERSION_H):
    found = re.search(r'^#define FASTCON_VERSION "([^"]+)"', path.read_text(encoding="utf-8"), re.M)
    if not found:
        raise ValueError(f"no version in {path.name}")
    return found[1]
