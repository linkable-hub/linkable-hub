# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The add-on behind the LinkaBLE Hub page: reads Home Assistant, sends a short list of allowed calls, serves the page."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent


def version():
    """The version in config.yaml, the only place that has it."""
    found = re.search(r'^version:\s*"([^"]+)"', (ROOT / "config.yaml").read_text(encoding="utf-8"), re.M)
    if not found:
        raise RuntimeError("config.yaml has no version")
    return found[1]
