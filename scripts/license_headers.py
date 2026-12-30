#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Sets the license lines at the top of each file. Safe to run again, for example after merging an older branch.

  python3 scripts/license_headers.py            show what would change
  python3 scripts/license_headers.py --write    change it

The exit code is 1 if there is something to change without --write, or something for a person to check.

  - Code by this project's own authors:                      GPL-3.0-or-later
  - Code that builds on someone else's MIT code:             GPL-3.0-or-later AND MIT
  - examples/ and templates/ stay MIT and are not touched, and neither are the license texts.

A line such as "Copyright (c) 2026 Name (some-project, MIT)" says that the code was first published under MIT. The file
then keeps MIT in its tag, unless that person agreed to GPL-3.0-or-later for the code in this repo (AGREED). It also
keeps MIT when its header or its row in the CREDITS.md tables names an older author (OLDER). Where the two disagree on
who wrote a file, that is printed for a person to look at. Copyright lines are never changed, added, removed or moved.
Files without a license tag are covered by REUSE.toml.
"""
import argparse
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OURS, BOTH = "GPL-3.0-or-later", "GPL-3.0-or-later AND MIT"
OLDER = ("Dennis George", "brett-todd", "scross01", "christian881980-cpu")
AGREED = ("Zoft123",)   # only people who said yes to GPL-3.0-or-later for their MIT code in this repo
OTHERS = OLDER + ("Zoft123", "MajorMaxdom")
SKIP = ("examples/", "templates/", "LICENSES/", "LICENSE", "components/fastcon/LICENSE")
HEADER_LINES = 12
# REUSE-IgnoreStart
NOTICES = "MIT notices: components/fastcon/LICENSE."

MARK = r"[ \t]*(?://|#|/\*|\*|<!--|)[ \t]*"   # how a comment line starts in C++, Python, YAML, CSS and HTML
TAG = re.compile(rf"^({MARK})SPDX-License-Identifier: ([^\r\n]*?)([ \t]*(?:\*/|-->)?[ \t]*\r?\n?)$")
ANY_TAG = re.compile(r"SPDX-License-Identifier\s*:", re.IGNORECASE)
CONFLICT = re.compile(r"^(?:<{7}|>{7})(?: |\r?\n?$)")
COPYRIGHT = re.compile(rf"^{MARK}(?:Copyright\b.*\d{{4}}|SPDX-FileCopyrightText:)", re.IGNORECASE)
FROM_MIT = re.compile(r"\([^)]*\bMIT\b[^)]*\)")
AUTHOR = re.compile(r"\d{4}(?:[-, ]+\d{4})*,?[ \t]+(.*?)[ \t]*\(")
LICENSE_LINE = re.compile(rf"^({MARK})License: (?:LICENSE \([^)]*\)|MIT \(components/fastcon/LICENSE\))\."
                          r"(?: " + re.escape(NOTICES) + ")?")
FULL_NOTICES = re.compile(rf"^({MARK})Full notices: components/fastcon/LICENSE\.")
# REUSE-IgnoreEnd


def names_in(text):
    return {n for n in OTHERS if n in text}


def from_mit(copyright_line):
    """The line says that the code was first published under MIT."""
    return bool(FROM_MIT.search(copyright_line))


def keeps_mit(copyright_line):
    """The same, and its author is not known to have agreed to GPL-3.0-or-later."""
    author = AUTHOR.search(copyright_line)
    return from_mit(copyright_line) and not (author and author.group(1) in AGREED)


def credits_table(text, files):
    """{path: authors named in its row of the CREDITS.md tables}, for rows that name whole files."""
    out = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("|") or len(cells) != 2:
            continue
        for name in re.findall(r"`([^`]+\.\w+)`", cells[0]):
            for path in (f"components/fastcon/{name}", name, f"tests/fastcon/{name}"):
                if path in files:
                    out[path] = names_in(cells[1])
                    break
    return out


def rewrite(path, text, credited=None):
    """(new text, notes for a person). `credited`: the authors CREDITS.md names for this file, None if it has no row."""
    if path.startswith(SKIP[:3]) or path in SKIP:
        return text, []
    lines = text.splitlines(keepends=True)
    top = range(min(HEADER_LINES, len(lines)))
    if any(CONFLICT.match(lines[i]) for i in top):
        return text, [f"{path}: merge conflict in the header, not changed"]
    tags = [i for i in top if ANY_TAG.search(lines[i])]
    if not tags:
        return text, []
    if len(tags) > 1:
        return text, [f"{path}: more than one license tag, not changed"]
    if not TAG.match(lines[tags[0]]):
        return text, [f"{path}: license tag in a form this script can't read, not changed"]
    copyrights = [lines[i] for i in top if COPYRIGHT.match(lines[i])]
    notes = [] if copyrights else [f"{path}: license tag without a copyright line"]
    named = names_in("".join(copyrights))
    if credited is not None and credited != named:
        notes.append(f"{path}: the header names {', '.join(sorted(named)) or 'no other author'}, "
                     f"CREDITS.md names {', '.join(sorted(credited)) or 'no other author'}")
    prefix, old, end = TAG.match(lines[tags[0]]).groups()
    if old not in ("MIT", OURS, BOTH, "MIT AND GPL-3.0-or-later"):
        return text, notes + [f"{path}: unexpected license {old}, not changed"]
    older = (named | (credited or set())) & set(OLDER)
    new = BOTH if older or any(keeps_mit(c) for c in copyrights) else OURS
    # REUSE-IgnoreStart
    lines[tags[0]] = f"{prefix}SPDX-License-Identifier: {new}{end}"
    # REUSE-IgnoreEnd
    has_mit_origin = any(from_mit(c) for c in copyrights)
    for i in top:
        lines[i] = LICENSE_LINE.sub(rf"\1License: LICENSE ({OURS})." + (f" {NOTICES}" if has_mit_origin else ""), lines[i])
        lines[i] = FULL_NOTICES.sub(rf"\1{NOTICES}", lines[i])
    return "".join(lines), notes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--write", action="store_true", help="change the files")
    ap.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    listed = subprocess.run(["git", "-C", str(args.root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            check=True, capture_output=True, text=True).stdout.split("\0")
    files = {f for f in listed if f and (args.root / f).is_file() and not (args.root / f).is_symlink()}
    credits = args.root / "CREDITS.md"
    table = credits_table(credits.read_text(encoding="utf-8"), files) if credits.exists() else {}
    changed, notes = [], []
    for name in sorted(files):
        path = args.root / name
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            continue   # an image
        new, more = rewrite(name, text, table.get(name))
        notes += more
        if new != text:
            changed.append(name)
            if args.write:
                path.write_bytes(new.encode("utf-8"))
    for note in notes:
        print("please check:", note)
    for name in changed:
        print("changed:" if args.write else "needs new license lines:", name)
    if changed and not args.write:
        print("Run: python3 scripts/license_headers.py --write")
    return 1 if notes or (changed and not args.write) else 0


if __name__ == "__main__":
    sys.exit(main())
