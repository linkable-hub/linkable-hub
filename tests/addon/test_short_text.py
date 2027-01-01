# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The pages show controls and state, not a manual: no text in addon/web or addon/lampui has more than MAX words. Long help belongs in
addon/DOCS.md.

A text is one string of the source, with "a" + "b" taken together; what ${...} or {...} puts in counts as one word. So this does not see a long
text that is split over several elements or strings, such as a list or two paragraphs. In Python it is every string but docstrings and log lines:
what a page shows comes from errors, tables and constants alike."""
import ast
import pathlib
import re
import unittest

ADDON = pathlib.Path(__file__).resolve().parents[2] / "addon"
WEB, LAMPUI = ADDON / "web", ADDON / "lampui"
MAX = 20
# What may be longer, by its first words, and why.
ALLOWED = {
    # no text of a page
    "\nconst MOST = 8000000;": "a script for the browser",
    # files that the user saves, with comments
    "# The new mesh key for your ESP32 bridges.": "new-mesh-key.txt", "# A bridge of yours has keys of other networks too.": "new-mesh-key.txt",
    "# Put this line into ESPHome's secrets.yaml,": "new-mesh-key.txt",
    # the support bundle, for whoever reads it
    "What is in here, and what is not": "support bundle", "The user has added the names of lamps": "support bundle",
    "  Lamps that several bridges reach:": "support bundle", "  In this time:": "support bundle", "  The file would be too large:": "support bundle",
}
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


def python_strings(src):
    """The same of a Python module, without docstrings and log lines; {...} is a \\0 in its text."""
    out = []

    def text(node):
        """What a string expression says, or None if it is none."""
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.JoinedStr):
            return "".join(v.value if isinstance(v, ast.Constant) else "\0" for v in node.values)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = text(node.left), text(node.right)
            return None if left is None and right is None else ("\0" if left is None else left) + ("\0" if right is None else right)
        return None

    def others(node):
        """What is inside a text and is no part of it: the code of {...} and of what a + adds."""
        if isinstance(node, ast.BinOp):
            return [x for part in (node.left, node.right) for x in (others(part) if text(part) is not None else [part])]
        return [v for v in node.values if not isinstance(v, ast.Constant)] if isinstance(node, ast.JoinedStr) else []

    def walk(node):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and getattr(node.func.value, "id", None) == "LOG":
            return
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return
        found = text(node)
        if found is not None:
            out.append((node.lineno, found))
        for child in others(node) if found is not None else ast.iter_child_nodes(node):
            walk(child)

    walk(ast.parse(src))
    return out


def texts():
    """[(path, line, text)] of everything that may be on a page."""
    for path in sorted(WEB.glob("*.js")):
        if not path.name.startswith("leaflet"):
            yield from ((path, *found) for found in strings(path.read_text(encoding="utf-8")))
    for path in sorted(LAMPUI.rglob("*.py")):
        yield from ((path, *found) for found in python_strings(path.read_text(encoding="utf-8")))


class ShortText(unittest.TestCase):
    def test_no_long_text(self):
        seen, long = set(), []
        for path, line, text in texts():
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

    def test_it_finds_python_texts(self):
        source = '''"""not this"""
TABLE = {1: "one two " "three", 2: "four " + name + " five"}
def f(x):
    """nor this"""
    LOG.warning("nor that %s", x)
    raise NotSaved(f"six {x} seven" if x else "eight")'''
        self.assertEqual([text for _, text in python_strings(source)], ["one two three", "four \0 five", "six \0 seven", "eight"])
        found = [text for path in LAMPUI.glob("*.py") for _, text in python_strings(path.read_text(encoding="utf-8"))]
        for text in ("Wrong key or password. Check the bridge's configuration.", "The saved networks are not damaged."):       # a constant, an error
            self.assertIn(text, found)


if __name__ == "__main__":
    unittest.main()
