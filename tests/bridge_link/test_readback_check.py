#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Host test of components/bridge_link/readback_check.py: when the config check warns that nothing uses readback."""
import importlib.util
import pathlib

path = pathlib.Path(__file__).resolve().parents[2] / "components" / "bridge_link" / "readback_check.py"
spec = importlib.util.spec_from_file_location("readback_check", path)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

ON = {"platform": "fastcon", "state_from_replies": True}
OFF = {"platform": "fastcon", "state_from_replies": False}
OTHER = {"platform": "elk_bledom"}
CASES = [
    (None, True),
    ([], True),
    ([OTHER], True),
    ([OFF, OTHER], True),
    ([{"platform": "other", "state_from_replies": True}], True),
    ([ON], False),
    ([OTHER, OFF, ON], False),
]
for lights, warns in CASES:
    got = check.readback_warning(lights)
    assert (got is not None) == warns, (lights, got)
assert check.readback_warning(None, True) is None and check.readback_warning([OFF], True) is None  # on_lamp_report
assert "state_from_replies: true" in check.readback_warning([OFF])
print(f"readback warning: {len(CASES) + 2} cases ok")
