#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Host test of components/bridge_link/restarts.py: which reboot_timeout values the config check warns about."""
import importlib.util
import pathlib

path = pathlib.Path(__file__).resolve().parents[2] / "components" / "bridge_link" / "restarts.py"
spec = importlib.util.spec_from_file_location("restarts", path)
restarts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restarts)

MIN = 60 * 1000
DEFAULT = 15 * MIN  # ESPHome, api and wifi
# (role, api, wifi[, fallback access point]) -> components named in the warnings
CASES = {
    ("secondary", DEFAULT, DEFAULT): ["api", "wifi"],
    ("primary", DEFAULT, DEFAULT): ["api", "wifi"],
    ("secondary", 0, DEFAULT): ["wifi"],
    ("primary", 0, DEFAULT): ["wifi"],
    ("secondary", 0, 0): ["wifi"],
    ("primary", 0, 0): [],
    ("secondary", 0, 30 * MIN - 1): ["wifi"],
    ("secondary", 0, 30 * MIN): [],
    ("primary", 0, 30 * MIN): [],
    ("secondary", 0, 60 * MIN): [],
    ("primary", 0, 60 * MIN): [],
    ("secondary", 60 * MIN, 60 * MIN): ["api"],
    ("secondary", None, None): [],
    ("secondary", 0, 60 * MIN, True): ["wifi"],
    ("secondary", 0, 0, True): ["wifi"],
    ("secondary", DEFAULT, DEFAULT, True): ["api", "wifi"],
    ("primary", 0, DEFAULT, True): [],
}
for case, want in CASES.items():
    got = restarts.restart_warnings(*case)
    named = [next(n for n in ("api", "wifi") if f"`{n}:`" in text) for text in got]
    assert named == want, (case, got)
assert "stuck" in restarts.restart_warnings("secondary", 0, 0)[0]
assert "ap:" in restarts.restart_warnings("secondary", 0, 60 * MIN, True)[0]
print(f"restart warnings: {len(CASES)} cases ok")
