# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Effects that a lamp runs by itself: the presets of the bridges' action fastcon_effect (components/fastcon/fastcon_commands.cpp)."""
import re

# preset: (name on the page, how it changes, tried on a real lamp: docs/protocols/fastcon.md, "What works")
PRESETS = {
    "full_color": ("Rainbow", "fade", True),
    "rg_color": ("Red and green", "fade", True),
    "pr_color": ("Purple and red", "fade", False),
    "gb_color": ("Green and blue", "fade", False),
    "yr_color": ("Yellow and red", "fade", False),
    "bw_color": ("Blue and white", "fade", False),
    "gw_color": ("Green and white", "fade", False),
    "rw_color": ("Red and white", "fade", False),
    "jump_full_color": ("Rainbow", "jump", False),
    "rgb_jump": ("Red, green, blue", "jump", False),
    "yg_jump": ("Yellow and green", "jump", False),
    "pg_jump": ("Purple and green", "jump", False),
    "pb_jump": ("Purple and blue", "jump", False),
    "yp_jump": ("Yellow and purple", "jump", False),
    "rg_jump": ("Red and green", "jump", False),
    "rb_jump": ("Red and blue", "jump", False),
    "gb_jump": ("Green and blue", "jump", False),
    "r_jump": ("Red", "blink", False),
    "g_jump": ("Green", "blink", False),
    "b_jump": ("Blue", "blink", False),
    "rgb_white_jump": ("White", "blink", False),
}
SPEED_MAX = 101
# From this speed on even a fade is called fast. At 101 a step took about 0.2 s; the speeds between were not measured, so this is on the safe side.
FAST_FROM = 71
NO_EFFECT = ("None", "off")          # what ESPHome and Home Assistant call "no effect"
FLASHING = re.compile(r"flash|strobe|disco|lightning|warning|blink|jump", re.I)


def presets():
    """What the page needs to know of them."""
    return [{"key": key, "name": name, "how": how, "tried": tried} for key, (name, how, tried) in PRESETS.items()]


def fast(preset, speed):
    """Whether to warn of it. Lamps that jump or blink are always counted: nobody measured where it becomes harmless."""
    return PRESETS[preset][1] != "fade" or speed >= FAST_FROM


def own_effects(attributes):
    """The names of the effects a light offers by itself."""
    names = attributes.get("effect_list")
    good = [n for n in names if isinstance(n, str) and 0 < len(n) <= 100] if isinstance(names, (list, tuple)) else []
    return list(dict.fromkeys(good))[:200]
