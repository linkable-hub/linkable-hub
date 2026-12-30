# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""What the config check says about `readback:`. No ESPHome import: tests/bridge_link runs it."""


def readback_warning(lights, reports=False):
    """A warning when nothing takes the answers, else None. lights: the validated `light:` entries, or None. reports:
    fastcon has on_lamp_report."""
    if reports:
        return None
    for light in lights or []:
        if light.get("platform") == "fastcon" and light.get("state_from_replies"):
            return None
    return (
        "`readback:` asks the lamps for their state, but nothing uses the answers. "
        "Set `state_from_replies: true` on the lights that should, or use `on_lamp_report`."
    )
