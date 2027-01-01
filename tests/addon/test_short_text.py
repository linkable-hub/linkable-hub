# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The pages show controls and state, not a manual: no text in addon/web has more than MAX words. Long help belongs in addon/DOCS.md.

A text is one string of the source, with "a" + "b" taken together; what ${...} puts in counts as one word."""
import pathlib
import re
import unittest

WEB = pathlib.Path(__file__).resolve().parents[2] / "addon" / "web"
MAX = 20
# What may be longer, by its first words, and why.
ALLOWED = {}
STOPS = "(,=:[!&|?{};+"           # after one of these a slash begins a regular expression


def words(text):
    return len(re.findall(r"[^\s]*[A-Za-z\0][^\s]*", text))


def strings(src):
    """[(line, text)] of every string in a module; ${...} is a \\0 in its text."""
    out = []

    def code(i, inside):
        """Reads from i to the end, or, inside ${...}, to its brace. Returns where it stopped."""
        depth, before, last = 0, "", None                # last: the string that a + goes on with
        while i < len(src):
            c = src[i]
            if c.isspace():
                i += 1
            elif src.startswith("//", i):
                i = src.find("\n", i) if "\n" in src[i:] else len(src)
            elif src.startswith("/*", i):
                i = src.index("*/", i) + 2
            elif inside and c == "}" and not depth:
                return i + 1
            elif c in "\"'`":
                line = src.count("\n", 0, i) + 1
                i, text = quoted(i)
                if before == "+" and last is not None:
                    out[last] = (out[last][0], out[last][1] + text)
                else:
                    out.append((line, text))
                    last = len(out) - 1
                before = "text"
            elif c == "/" and (not before or before in STOPS or before in ("=>", "return")):
                i, before = regular(i), "regular"
            elif word := re.match(r"[\w$]+", src[i:]):
                before, last = word[0], None
                i += len(before)
            else:
                sign = "=>" if src.startswith("=>", i) else c
                depth += (sign == "{") - (sign == "}")
                if sign != "+" or before != "text":
                    last = None
                before = sign
                i += len(sign)
        return i

    def quoted(i):
        end, text = src[i], ""
        i += 1
        while src[i] != end:
            if src[i] == "\\":
                text += " " if src[i + 1] == "n" else src[i + 1]
                i += 2
            elif end == "`" and src.startswith("${", i):
                text += "\0"
                i = code(i + 2, True)
            else:
                text += src[i]
                i += 1
        return i + 1, text

    def regular(i):
        i, group = i + 1, False
        while src[i] != "/" or group:
            group = src[i] == "[" or group and src[i] != "]"
            i += 2 if src[i] == "\\" else 1
        return i + 1

    code(0, False)
    return out


class ShortText(unittest.TestCase):
    def test_no_long_text(self):
        seen, long = set(), []
        for path in sorted(WEB.glob("*.js")):
            if path.name.startswith("leaflet"):
                continue
            for line, text in strings(path.read_text(encoding="utf-8")):
                if words(text) <= MAX:
                    continue
                known = next((start for start in ALLOWED if text.startswith(start)), None)
                if known:
                    seen.add(known)
                else:
                    long.append(f"{path.name}:{line}: {words(text)} words: {text!r}")
        self.assertEqual(long, [], "Shorten it, or put the explanation into addon/DOCS.md")
        self.assertEqual(set(ALLOWED) - seen, set(), "no longer needed in ALLOWED")

    def test_it_finds_texts(self):
        source = '''const a = /["'`]/, b = x / 2; // "not this one"
          h("p", null, "one two " + "three", `four ${some ? "five six" : `seven ${y}`} eight`, 'nine\\'s'); /* "nor this" */'''
        self.assertEqual(sorted(text for _, text in strings(source)), sorted(["p", "one two three", "four \0 eight", "five six", "seven \0", "nine's"]))
        self.assertEqual(words("four \0 eight, 5 – Ok."), 4)
        self.assertGreater(sum(words(text) for path in WEB.glob("*.js") for _, text in strings(path.read_text(encoding="utf-8"))), 2000)


if __name__ == "__main__":
    unittest.main()
