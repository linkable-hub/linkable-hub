#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Checks that the project has one version: components/fastcon/version.h, the same as the newest numbered release in
CHANGELOG.md and in addon/config.yaml, and defined nowhere else. With --tag v1.2.3 (or 1.2.3) the tag must agree too."""
import argparse
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSION_H = "components/fastcon/version.h"


def problems(root, tag=None):
    out = []
    define = re.compile(r'^[ \t]*#[ \t]*define[ \t]+\w*VERSION[ \t]+"([^"]*)"', re.M)
    found = {p.relative_to(root).as_posix(): define.findall(p.read_text())
             for p in sorted(root.glob("components/**/*")) if p.suffix in (".h", ".cpp")}
    ours = found.pop(VERSION_H, [])
    if len(ours) != 1:
        return [f"{VERSION_H}: expected one version, found {len(ours)}"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", ours[0]):
        out.append(f"{VERSION_H}: {ours[0]} is not a version like 1.2.3")
    out += [f"{name}: defines a version too ({', '.join(v)}); include version.h instead" for name, v in found.items() if v]
    release = re.search(r"^## \[?v?(\d[^\s\]]*)", (root / "CHANGELOG.md").read_text(), re.M)
    if release is None:
        out.append("CHANGELOG.md: no numbered release")
    elif release[1] != ours[0]:
        out.append(f"CHANGELOG.md: the newest release is {release[1]}, but {VERSION_H} says {ours[0]}")
    addon = root / "addon/config.yaml"
    if addon.exists():
        theirs = re.search(r'^version: "?([^"\s]*)', addon.read_text(), re.M)
        if theirs is None or theirs[1] != ours[0]:
            out.append(f"addon/config.yaml: version {theirs and theirs[1]}, but {VERSION_H} says {ours[0]}")
    if tag is not None and tag.removeprefix("v") != ours[0]:
        out.append(f"tag {tag}: {VERSION_H} says {ours[0]}")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    args = parser.parse_args()
    found = problems(args.root, args.tag)
    for text in found:
        print(text, file=sys.stderr)
    if found:
        sys.exit(1)
    print("version: ok")
