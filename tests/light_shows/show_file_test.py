# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Show files: what is accepted, what is refused and with which words, and the preview tool."""
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "components/light_shows"))
import show_file  # noqa: E402
from show_file import ShowError, parse  # noqa: E402

HEAD = "format: 1\nname: Test\nsteps:\n"
GOOD = HEAD + "- breathe: {low: 20, high: 100, period: 4s, time: 20s}\n"


def steps(*lines, head=""):
    return head + HEAD + "".join(f"- {line}\n" for line in lines)


class ShowFiles(unittest.TestCase):
    def refused(self, text, words):
        with self.assertRaises(ShowError) as caught:
            parse(text)
        self.assertIn(words, str(caught.exception))

    def test_samples(self):
        files = sorted(p.stem for p in (ROOT / "components/light_shows/shows").glob("*.yaml"))
        self.assertEqual(files, ["breathing", "chase", "roll_the_dice"])
        for name in files:
            show = show_file.load(ROOT / f"components/light_shows/shows/{name}.yaml")
            self.assertFalse(show["flashes"], name)
            self.assertIsNone(show_file.flashes(show["steps"]), name)

    def test_bytes(self):
        # The layout of show_format.h; tests/light_shows/player_test.cpp reads the same bytes.
        self.assertEqual(parse(GOOD)["data"].hex(),
                         "4c53" "01" "00" "0100" "01" "00" "02006414" "00000000" "00000000" "0100" "a00f" "204e0000" "0000")
        two = parse(steps("land: {turn: 1s, time: 3s, colors: [red, '#010203']}", "fade: {to: 50, color: white, time: 1500ms}\n  lamps: b"))
        self.assertEqual(two["data"][:14].hex(), "4c53" "01" "00" "0100" "02" "02" "ff0000" "010203")
        self.assertEqual(two["steps"][1]["part"], 2)
        self.assertEqual(two["steps"][1]["time"], 1500)

    def test_header(self):
        self.refused("", "not a show file")
        self.refused("- 1", "not a show file")
        self.refused(b"\xff\xfe\x00", "not a text file")
        self.refused("format: 1\nname: [", "not valid YAML")
        self.refused(GOOD.replace("format: 1", "format: 2"), "format must be 1")
        self.refused(GOOD.replace("format: 1", "format: true"), "format must be 1")
        self.refused(GOOD.replace("format: 1\n", ""), "format must be 1")
        self.refused(GOOD.replace("name: Test\n", ""), "'name' is missing")
        self.refused(GOOD.replace("Test", "x" * 41), "name: expected 1 to 40")
        self.refused(GOOD.replace("Test", '"a\\nb"'), "one line")
        self.refused(GOOD.replace("Test", '"a\\x07"'), "printable")
        self.refused("lamps: [1, 2]\n" + GOOD, "unknown field 'lamps'")
        self.refused("lambda: 'return 1;'\n" + GOOD, "unknown field 'lambda'")
        self.refused("repeat: 1001\n" + GOOD, "repeat")
        self.refused("repeat: -1\n" + GOOD, "repeat")
        self.refused("flashes: 1\n" + GOOD, "flashes must be true or false")
        self.refused("format: 1\nname: x\nsteps: []", "1 to 64")
        self.refused(steps(*["hold: {time: 2s}"] * 65), "1 to 64")
        self.assertEqual(len(parse(steps(*["hold: {time: 2s}"] * 64))["steps"]), 64)

    def test_plain_data_only(self):
        self.refused(GOOD + "x: &a [1]\ny: *a\n", "aliases")
        self.refused(GOOD + "name: again\n", "used twice")
        self.refused(steps("hold: {time: 2s, time: 3s}"), "used twice")
        self.refused(GOOD + "1: 2\n", "not plain text")
        for tag in ("!!python/object/apply:os.system ['true']", "!lambda 'x'", "!include x.yaml", "!secret x"):
            self.refused(GOOD.replace("Test", tag), "not valid YAML")
        self.refused(GOOD + "description: " + "[" * 5000, "not")
        with tempfile.NamedTemporaryFile(suffix=".yaml", dir=Path.home() / ".cache") as f:
            f.write(GOOD.encode() + b"#" * show_file.FILE_BYTES_MAX)
            f.flush()
            with self.assertRaises(ShowError):
                show_file.load(f.name)

    def test_steps(self):
        self.refused(steps("strobe: {time: 2s}"), "expected one of")
        self.refused(steps("hold: {time: 2s}\n  fade: {to: 1, time: 2s}"), "expected one of")
        self.refused(steps("hold: 2s"), "expected fields")
        self.refused(steps("hold: {}"), "'time' is missing")
        self.refused(steps("hold: {time: 2s, id: 5}"), "unknown field 'id'")
        self.refused(steps("hold: {time: 2s}\n  lamps: [3, 4]"), "lamps is one of")
        self.refused(steps("hold: {time: 2s}\n  lamps: 3"), "lamps is one of")
        for time in ("50ms", "601s", "11min", "-1s", ".inf", ".nan", "2h", "true", "[1]", "''"):
            self.refused(steps(f"hold: {{time: {time}}}"), "expected a time")
        self.assertEqual(parse(steps("hold: {time: 2.5}"))["steps"][0]["time"], 2500)
        # Numbers that Python can't multiply as a float or write out: refused like any other, not a crash.
        for huge in ("0x" + "F" * 9000, "-0x" + "F" * 9000, "9" * 9000, "1.0e+308", "-1.0e+308"):
            self.refused(steps(f"hold: {{time: {huge}}}"), "not a show file" if huge[0] == "9" else "expected a time")
            for text in (GOOD.replace("Test", huge), GOOD + f"version: {huge}\n", GOOD + f"repeat: {huge}\n",
                         GOOD.replace("format: 1", f"format: {huge}"), GOOD.replace("low: 20", f"low: {huge}")):
                try:
                    parse(text)
                except ShowError:
                    pass
        self.refused(GOOD.replace("Test", "0x" + "F" * 9000), "name: expected 1 to 40")
        self.refused(GOOD + "version: 0x" + "F" * 9000 + "\n", "version: expected 1 to")
        for level in ("0", "101", "50.5", "true", "'50'"):
            self.refused(steps(f"fade: {{to: {level}, time: 2s}}"), "whole number from 1 to 100")
        for color in ("mauve", "'#12345'", "'#000000'", "[1, 2, 3]", "7"):
            self.refused(steps(f"fade: {{to: 50, time: 2s, color: {color}}}"), "color")
        self.refused(steps("breathe: {low: 50, high: 50, period: 4s, time: 9s}"), "low must be below high")
        self.refused(steps("breathe: {low: 5, high: 50, period: 100ms, time: 9s}"), "expected a time from 200 ms")
        self.refused(steps("chase: {level: 50, back_level: 5, step: 1s, time: 9s, width: 0}"), "width")
        self.refused(steps("land: {turn: 2s, time: 9s, colors: []}"), "1 to 24")
        self.refused(steps("land: {turn: 2s, time: 9s, colors: [white]}"), "white")
        many = "land: {turn: 2s, time: 9s, colors: [" + ", ".join(["red"] * 13) + "]}"
        self.refused(steps(many, many), "more than 24 colors")

    def test_flashes_need_the_flag(self):
        for fast in (["breathe: {low: 5, high: 100, period: 900ms, time: 9s}"], ["spin: {turn: 500ms, time: 9s}"],
                     ["chase: {level: 100, back_level: 5, step: 500ms, time: 9s}"],
                     ["fade: {to: 100, time: 300ms}", "fade: {to: 1, time: 300ms}"],
                     ["fade: {to: 100, time: 300ms}", "hold: {time: 9s}", "fade: {to: 1, time: 300ms}"]):
            self.refused(steps(*fast), "flashes: true")
            self.assertEqual(parse(steps(*fast, head="flashes: true\n"))["data"][3], 1)
        parse(steps("chase: {level: 100, back_level: 5, step: 600ms, time: 9s}"))
        parse(steps("fade: {to: 100, time: 300ms}", "hold: {time: 9s}"))

    def test_documented(self):
        doc = (ROOT / "docs/SHOWS.md").read_text(encoding="utf-8")
        for word in [*show_file.STEPS, *show_file.COLORS, *show_file.HEAD_MAY, *show_file.HEAD_NEEDED,
                     *(f for s in show_file.STEPS.values() for f in s[1] | s[2])]:
            self.assertIn(f"`{word}`", doc)
        examples = re.findall(r"```yaml\n(format: 1\n.*?)```", doc, re.S)
        self.assertTrue(examples)
        for text in examples:
            parse(text)

    def test_preview(self):
        tool = [sys.executable, "-B", str(ROOT / "scripts/show_preview.py")]
        with tempfile.TemporaryDirectory(prefix="show-test.", dir=Path.home() / ".cache") as tmp:
            for name in ("breathing", "chase", "roll_the_dice"):
                svg = Path(tmp) / "out.svg"
                out = subprocess.run([*tool, name, "--lamps", "5", "--seconds", "40", "--svg", str(svg)], check=True,
                                     capture_output=True, text=True, timeout=200).stdout
                self.assertLessEqual(int(re.search(r"(\d+) in the busiest second", out)[1]), 20)
                per_lamp, together = re.search(r"limit 2\): ([\d.]+) in one lamp, ([\d.]+) in all", out).groups()
                # A lamp that runs through the colors gets brighter more often than any one color does: at most 1 a second
                # in each color, 1.5 in brightness.
                self.assertLessEqual(float(per_lamp), 1.5 if name == "roll_the_dice" else 1.0, name)
                self.assertLessEqual(float(together), 2.0, name)
                self.assertNotIn("behind the file", out, name)
                self.assertEqual(svg.read_text().count("lamp 5<"), 1)
            bad = Path(tmp) / "bad.yaml"
            bad.write_text("format: 1\n")
            done = subprocess.run([*tool, str(bad)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 1)
            self.assertIn("is missing", done.stderr)


if __name__ == "__main__":
    unittest.main()
