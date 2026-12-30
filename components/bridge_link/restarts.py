# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""What the config check says about ESPHome's automatic restarts. No ESPHome import: tests/bridge_link runs it."""

WIFI_SHORT_MS = 30 * 60 * 1000  # ESPHome's default is 15 minutes


def restart_warnings(role, api_ms, wifi_ms, has_ap=False):
    """Warnings for the reboot_timeout values (milliseconds, 0 = off, None = component not configured).

    has_ap: a fallback access point is configured; ESPHome then ignores the `wifi:` timeout.
    """
    out = []
    if api_ms:
        out.append(
            "this bridge restarts when Home Assistant is gone for a while, and the link drops with it. "
            "Set `reboot_timeout: 0s` under `api:`."
        )
    if wifi_ms is None:
        return out
    if has_ap:
        if role == "secondary":
            out.append(
                "ESPHome ignores `reboot_timeout` under `wifi:` when `ap:` is configured, so it does not bring back a "
                "secondary whose Wi-Fi is stuck. Remove `ap:`, or add the `interval:` from the docs (then ignore this)."
            )
        return out
    if wifi_ms == 0 and role == "secondary":
        out.append(
            "with `reboot_timeout: 0s` under `wifi:` nothing brings back a secondary whose Wi-Fi is stuck. "
            "Set a long one, such as `reboot_timeout: 1h`."
        )
    elif 0 < wifi_ms < WIFI_SHORT_MS:
        out.append(
            "this bridge restarts within 30 minutes without Wi-Fi, again and again, and the link drops each time. "
            "Set a longer `reboot_timeout: 1h` under `wifi:`."
        )
    return out
