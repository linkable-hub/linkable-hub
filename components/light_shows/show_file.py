# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Reads a light show file (docs/SHOWS.md), checks it, and packs it into the bytes the player reads (show_format.h).

A show file is plain data from someone you may not know: nothing in it is run, unknown words are refused, and the size,
the number of steps and every value have limits. Needs only PyYAML; used by ESPHome and by scripts/show_preview.py.
"""
import re
import struct
from pathlib import Path

import yaml

FORMAT = 1
FILE_BYTES_MAX = 16384
STEPS_MAX = 64
COLORS_MAX = 24
REPEAT_MAX = 1000
STEP_TIME = (100, 600000)  # ms
STEP_MS = (200, 60000)
NAME_MAX = 40
TEXT_MAX = 500
FLASH_MS = 1000  # there and back within this counts as a flash
CHASE_MS = 600  # a chase lights a lamp and darkens another in every step: faster is a flicker for whoever sees them all

PARTS = {"all": 0, "a": 1, "b": 2, "accent": 3}
COLORS = {
    "red": "#FF0000", "orange": "#FF7800", "yellow": "#FFDC00", "green": "#00FF00", "cyan": "#00FFFF",
    "blue": "#003CFF", "purple": "#C800FF", "pink": "#FF3C8C",
}
# Per kind of step: its number, then the fields it must have and may have.
STEPS = {
    "hold": (0, {"time"}, set()),
    "fade": (1, {"to", "time"}, {"color"}),
    "breathe": (2, {"low", "high", "period", "time"}, {"color"}),
    "chase": (3, {"level", "back_level", "step", "time"}, {"color", "back_color", "width"}),
    "spin": (4, {"turn", "time"}, {"level"}),
    "land": (5, {"turn", "time"}, {"level", "colors"}),
}
HEAD_NEEDED = {"format", "name", "steps"}
HEAD_MAY = {"version", "author", "description", "flashes", "repeat"}


class ShowError(ValueError):
    pass


class _Loader(yaml.SafeLoader):
    """Safe YAML without aliases (a tiny file could otherwise unfold into a huge one) and without double keys."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.events.AliasEvent):
            raise ShowError("YAML aliases (*name) are not allowed")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key, _ in node.value:
            if key.tag != "tag:yaml.org,2002:str" or key.value in seen:
                raise ShowError(f"line {key.start_mark.line + 1}: a name is used twice or is not plain text")
            seen.add(key.value)
        return super().construct_mapping(node, deep)


def _fields(where, data, needed, may):
    if not isinstance(data, dict):
        raise ShowError(f"{where}: expected fields such as 'name: value'")
    unknown = sorted(set(data) - needed - may)
    if unknown:
        raise ShowError(f"{where}: unknown field '{unknown[0][:40]}'")
    missing = sorted(needed - set(data))
    if missing:
        raise ShowError(f"{where}: '{missing[0]}' is missing")


def _int(where, value, low, high):
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ShowError(f"{where}: expected a whole number from {low} to {high}")
    return value


def _text(where, value, longest):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ShowError(f"{where}: expected text")
    try:
        value = str(value)
    except ValueError:  # Python refuses to write out a whole number with thousands of digits
        value = ""
    if not value.strip() or len(value) > longest or not value.replace("\n", " ").isprintable():
        raise ShowError(f"{where}: expected 1 to {longest} printable characters")
    return value


def _ms(where, value, limits):
    """'6s', '500ms', '2min', or a number of seconds."""
    ms = None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ms = value * 1000 if abs(value) <= limits[1] else None  # also not for nan and inf
    elif isinstance(value, str):
        m = re.fullmatch(r"([0-9]{1,7}(?:\.[0-9]{1,3})?) ?(ms|s|min)", value)
        if m:
            ms = float(m[1]) * {"ms": 1, "s": 1000, "min": 60000}[m[2]]
    if ms is None or not limits[0] <= round(ms) <= limits[1]:
        raise ShowError(f"{where}: expected a time from {limits[0]} ms to {limits[1] // 1000} s, such as 6s or 500ms")
    return round(ms)


def _color(where, value):
    """'white', a name, or '#RRGGBB' -> (kind, r, g, b); None -> as it is."""
    if value is None:
        return (0, 0, 0, 0)
    if value == "white":
        return (1, 0, 0, 0)
    if isinstance(value, str):
        hexed = COLORS.get(value, value)
        if re.fullmatch(r"#[0-9A-Fa-f]{6}", hexed):
            rgb = tuple(bytes.fromhex(hexed[1:]))
            if max(rgb) == 0:
                raise ShowError(f"{where}: black is not a color for a lamp; use a low level")
            return (2, *rgb)
    raise ShowError(f"{where}: expected white, {', '.join(COLORS)} or \"#RRGGBB\"")


def _step(where, raw, colors):
    if not isinstance(raw, dict) or len(set(raw) & set(STEPS)) != 1:
        raise ShowError(f"{where}: expected one of {', '.join(STEPS)}")
    kind = next(k for k in STEPS if k in raw)
    _fields(where, raw, {kind}, {"lamps"})
    part = raw.get("lamps", "all")
    if not isinstance(part, str) or part not in PARTS:
        raise ShowError(f"{where}: lamps is one of {', '.join(PARTS)}")
    op, needed, may = STEPS[kind]
    f = raw[kind]
    where = f"{where} ({kind})"
    _fields(where, f, needed, may)

    def percent(name, default=None):
        return _int(f"{where} {name}", f[name], 1, 100) if name in f else default

    s = {
        "kind": kind, "op": op, "part": PARTS[part], "level": 0, "low": 0, "color": _color(f"{where} color", f.get("color")),
        "back": _color(f"{where} back_color", f.get("back_color")), "width": 1, "ms": 0,
        "time": _ms(f"{where} time", f["time"], STEP_TIME), "first_color": 0, "colors": 0,
    }
    if kind == "fade":
        s["level"] = percent("to")
    elif kind == "breathe":
        s["level"], s["low"] = percent("high"), percent("low")
        s["ms"] = _ms(f"{where} period", f["period"], STEP_MS)
        if s["low"] >= s["level"]:
            raise ShowError(f"{where}: low must be below high")
    elif kind == "chase":
        s["level"], s["low"] = percent("level"), percent("back_level")
        s["ms"] = _ms(f"{where} step", f["step"], STEP_MS)
        s["width"] = _int(f"{where} width", f.get("width", 1), 1, 64)
    elif kind in ("spin", "land"):
        s["level"] = percent("level", 0)
        s["ms"] = _ms(f"{where} turn", f["turn"], STEP_MS)
        if "colors" in f:
            listed = f["colors"]
            if not isinstance(listed, list) or not 1 <= len(listed) <= COLORS_MAX:
                raise ShowError(f"{where}: colors is a list of 1 to {COLORS_MAX} colors")
            s["first_color"], s["colors"] = len(colors), len(listed)
            for value in listed:
                c = _color(f"{where} colors", value)
                if c[0] != 2:
                    raise ShowError(f"{where}: white can't be in colors, because lamps may not mix it with color")
                colors.append(c[1:])
            if len(colors) > COLORS_MAX:
                raise ShowError(f"more than {COLORS_MAX} colors in all lists together")
    return s


def flashes(steps):
    """Why this show counts as one with flashes, or None. The player checks the real light again, whatever this says."""
    short = 0
    for n, s in enumerate(steps * 2):  # twice: the last step is followed by the first
        where = f"step {n % len(steps) + 1}"
        if s["kind"] == "chase" and s["ms"] < CHASE_MS:
            return f"{where} runs faster than one lamp in {CHASE_MS} ms"
        if s["kind"] in ("breathe", "spin", "land") and s["ms"] < FLASH_MS:
            return f"{where} changes the light and back in less than a second"
        # Steps that end within a second of each other can add up to one.
        short = short + s["time"] if s["time"] < FLASH_MS else 0
        if s["time"] < FLASH_MS and short > s["time"]:
            return f"{where} and the step before it are both shorter than a second"
    return None


def load(path):
    """Reads and checks a show file. Returns its fields, with the packed bytes as 'data'."""
    raw = Path(path).read_bytes()
    if len(raw) > FILE_BYTES_MAX:
        raise ShowError(f"the file is larger than {FILE_BYTES_MAX} bytes")
    return parse(raw)


def parse(raw):
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        data = yaml.load(text, Loader=_Loader)  # noqa: S506 (a SafeLoader)
    except UnicodeDecodeError as err:
        raise ShowError("not a text file") from err
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        raise ShowError("not valid YAML" + (f" (line {mark.line + 1})" if mark else "")) from err
    except (RecursionError, ValueError) as err:
        if isinstance(err, ShowError):
            raise
        raise ShowError("not a show file") from err
    if not isinstance(data, dict):
        raise ShowError("not a show file")
    if data.get("format") != FORMAT or isinstance(data["format"], bool):
        raise ShowError(f"format must be {FORMAT}: another number needs another version of this firmware")
    _fields("show", data, HEAD_NEEDED, HEAD_MAY)
    if not isinstance(data.get("flashes", False), bool):
        raise ShowError("flashes must be true or false")
    if not isinstance(data["steps"], list) or not 1 <= len(data["steps"]) <= STEPS_MAX:
        raise ShowError(f"steps: expected a list of 1 to {STEPS_MAX} steps")
    out = {
        "name": _text("name", data["name"], NAME_MAX),
        "flashes": data.get("flashes", False),
        "repeat": _int("repeat", data.get("repeat", 1), 0, REPEAT_MAX),
    }
    if "\n" in out["name"]:
        raise ShowError("name: one line only")
    for key in ("version", "author", "description"):
        out[key] = _text(key, data[key], TEXT_MAX) if key in data else ""
    colors = []
    steps = [_step(f"step {i + 1}", s, colors) for i, s in enumerate(data["steps"])]
    why = flashes(steps)
    if why and not out["flashes"]:
        raise ShowError(f"{why}: that is a flash, so the show needs 'flashes: true'")
    out["steps"] = steps
    out["data"] = pack(out, colors)
    return out


def pack(show, colors):
    out = struct.pack("<2sBBHBB", b"LS", FORMAT, 1 if show["flashes"] else 0, show["repeat"], len(show["steps"]), len(colors))
    for c in colors:
        out += bytes(c)
    for s in show["steps"]:
        out += struct.pack("<4B4B4B2BHI2B", s["op"], s["part"], s["level"], s["low"], *s["color"], *s["back"],
                           s["width"], 0, s["ms"], s["time"], s["first_color"], s["colors"])
    return out
