#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Plays a light show file without lamps (docs/SHOWS.md): checks it, runs the bridge's own player on made-up lamps, says
how many commands and flashes a second it needs, and draws a timeline.

    scripts/show_preview.py my_show.yaml                     the numbers
    scripts/show_preview.py my_show.yaml --svg my_show.svg   and a picture: one row per lamp, time from left to right
    scripts/show_preview.py my_show.yaml --lamps 12 --seconds 90

Needs PyYAML and g++. Nothing is sent anywhere. Exit code 1: the file is not a good show.
"""
import argparse
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "components/light_shows"))
import show_file  # noqa: E402

PHASES = {1: "fades down", 2: "white", 3: "fades up", 4: "the show", 5: "fades out", 6: "lamps given back"}


def play(packed, lamps, seconds):
    """Compiles and runs show_preview.cpp. Returns (changes, frames, phases, numbers)."""
    cache = Path.home() / ".cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="show-preview.", dir=cache) as tmp:
        exe = Path(tmp) / "show_preview"
        subprocess.run(["g++", "-std=gnu++17", "-O1", f"-I{ROOT / 'components/light_shows'}", f"-I{ROOT / 'tests/light_shows'}",
                        str(ROOT / "scripts/show_preview.cpp"), str(ROOT / "components/light_shows/show_player.cpp"), "-o", str(exe)],
                       check=True, timeout=300)
        out = subprocess.run([str(exe), str(lamps), str(seconds)], input=packed.hex(), capture_output=True, text=True,
                             check=True, timeout=300).stdout
    changes, frames, phases, numbers = [], [], [], {}
    for line in out.splitlines():
        kind, *f = line.split(" ")
        if kind == "c":
            changes.append(tuple(map(int, f)))
        elif kind == "f":
            frames.append(int(f[0]))
        elif kind == "p":
            phases.append((int(f[0]), int(f[1])))
        else:
            numbers[f[0]] = float(f[1])
    return changes, frames, phases, numbers


def svg(show, lamps, changes, frames, phases, length):
    left, top, row, bar_h = 60, 56, 18, 50
    scale = min(0.06, 6000 / length)  # px per ms
    width, rows_end = left + length * scale + 20, top + lamps * row
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{rows_end + bar_h + 50}" '
           'font-family="sans-serif" font-size="11" fill="#ddd">',
           '<rect width="100%" height="100%" fill="#161616"/>',
           f'<text x="{left}" y="18" font-size="14">{escape(show["name"])}</text>']
    for at, phase in phases:
        if phase in PHASES:
            x = left + at * scale
            out.append(f'<path d="M{x:.1f} {top - 6}V{rows_end}" stroke="#666" stroke-dasharray="2 3"/>')
            if phase in (1, 4, 5):
                out.append(f'<text x="{x + 3:.1f}" y="{top - 10}">{PHASES[phase]}</text>')
    now = {}
    for at, lamp, *rgb in [*changes, *((length, i, 0, 0, 0) for i in range(lamps))]:
        if lamp in now:
            since, old = now[lamp]
            color = "#" + "".join(f"{round(v * 2.55):02x}" for v in old)
            out.append(f'<rect x="{left + since * scale:.2f}" y="{top + lamp * row + 1}" width="{(at - since) * scale + 0.3:.2f}" '
                       f'height="{row - 3}" fill="{color}"/>')
        now[lamp] = (at, rgb)
    for i in range(lamps):
        out.append(f'<text x="6" y="{top + i * row + 12}">lamp {i + 1}</text>')
    base = rows_end + bar_h + 12
    for second in range(length // 1000 + 1):
        n = sum(second * 1000 <= f < (second + 1) * 1000 for f in frames)
        h, x = n * bar_h / 25, left + second * 1000 * scale
        out.append(f'<rect x="{x:.1f}" y="{base - h:.1f}" width="{1000 * scale - 1:.1f}" height="{h:.1f}" fill="#5b8dd6"/>')
        if second % 5 == 0:
            out.append(f'<text x="{x:.1f}" y="{base + 14}">{second} s</text>')
    out.append(f'<text x="6" y="{base - 26}">commands</text><text x="6" y="{base - 12}">a second</text></svg>')
    return "\n".join(out)


def main():
    p = argparse.ArgumentParser(description="Plays a light show file without lamps (docs/SHOWS.md).")
    p.add_argument("show", help="a show file, or the name of a show that comes with the firmware")
    p.add_argument("--lamps", type=int, default=8, help="how many made-up lamps (1 to 64, default 8)")
    p.add_argument("--seconds", type=int, default=60, help="end it after this time (default 60)")
    p.add_argument("--svg", help="write the timeline to this file")
    a = p.parse_args()
    if not 1 <= a.lamps <= 64 or not 10 <= a.seconds <= 3600:
        p.error("--lamps is 1 to 64 and --seconds 10 to 3600")
    path = ROOT / "components/light_shows/shows" / f"{a.show}.yaml"
    try:
        show = show_file.load(path if a.show.isidentifier() and path.is_file() else a.show)
    except (show_file.ShowError, OSError) as err:
        print(f"{a.show}: {err}", file=sys.stderr)
        return 1
    changes, frames, phases, n = play(show["data"], a.lamps, a.seconds)
    print(f"{show['name']}: {len(show['steps'])} steps, {len(show['data'])} bytes on the bridge"
          + (", marked as a show with flashes" if show["flashes"] else ""))
    print(f"{a.lamps} lamps, {n['length_ms'] / 1000:.1f} s with start and end: {n['commands']:.0f} commands, "
          f"{n['busiest_second']:.0f} in the busiest second, {n['play_rate']:.1f} a second in the show itself")
    print(f"flashes a second (limit 2): {n['flashes_lamp']:.1f} in one lamp, {n['flashes_together']:.1f} in all lamps together")
    if n["behind_ms"] > 400:
        why = "the flash limit held it back" if n["held_back"] else "too many commands"
        print(f"a lamp was up to {n['behind_ms'] / 1000:.1f} s behind the file ({why}): slower steps, or the same for more lamps, look better")
    if a.svg:
        Path(a.svg).write_text(svg(show, a.lamps, changes, frames, phases, int(n["length_ms"])), encoding="utf-8")
        print(f"timeline: {a.svg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
