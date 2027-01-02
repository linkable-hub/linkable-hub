# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The add-on behind the LinkaBLE Hub page: reads Home Assistant, sends a short list of allowed calls, serves the page."""
import functools
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
# From this version on the firmware is the same as in this add-on's version. A bridge with this one or a newer one has nothing to flash.
# scripts/set_version.py keeps it right, and scripts/check_version.py checks it.
FIRMWARE_SINCE = "0.2.0-beta.12"


@functools.cache
def version():
    """The version in config.yaml, the only place that has it."""
    found = re.search(r'^version:\s*"([^"]+)"', (ROOT / "config.yaml").read_text(encoding="utf-8"), re.M)
    if not found:
        raise RuntimeError("config.yaml has no version")
    return found[1]


def order(text):
    """A sort key for versions as scripts/check_version.py allows them: 0.2.0-beta.1, 0.2.0-beta.2, 0.2.0. None: not such a version."""
    found = re.fullmatch(r"(\d{1,4})\.(\d{1,4})\.(\d{1,4})(?:-beta\.([1-9]\d{0,3}))?", text, re.A) if isinstance(text, str) else None
    return (*map(int, found.groups()[:3]), found[4] is None, int(found[4] or 0)) if found else None
