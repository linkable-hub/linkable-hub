#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Checks that the project has one version, in every place that names it (list: marks()). A version is a release (1.2.3) or a
beta of the next one (1.2.3-beta.1). CHANGELOG.md: a release is its newest numbered section; a beta is newer than that and
has its entries under Unreleased. A beta calls itself "(beta)" in Home Assistant, a release doesn't.
FIRMWARE_SINCE in the add-on: see firmware_problems().
With --tag v1.2.3 (or 1.2.3) the tag must agree too. With --branch main a beta version is refused: main has releases only."""
import argparse
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSION_H = "components/fastcon/version.h"
SINCE = "addon/lampui/__init__.py"
SINCE_LINE = re.compile(r'^(FIRMWARE_SINCE = ")([^"]*)(")', re.M)
# What a bridge is built from. version.h itself changes with every version.
FIRMWARE = ("components", "packages", f":!{VERSION_H}", ":!*.md", ":!*/LICENSE*")
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:-beta\.([1-9]\d*))?")


def is_beta(version):
    return "-" in version


def order(version):
    """A sort key: 1.2.0-beta.1, 1.2.0-beta.2, 1.2.0."""
    a, b, c, beta = VERSION.fullmatch(version).groups()
    return int(a), int(b), int(c), beta is None, int(beta or 0)


def marks(version):
    """What differs between a beta and a release. File: (pattern, what the part between its two groups has to be)."""
    name = "LinkaBLE Hub (beta)" if is_beta(version) else "LinkaBLE Hub"
    pin = (r"(linkable-hub/linkable-hub@v)(?P<is>[\w.-]*\w)()", version)   # the firmware people are told to use
    # The button and the address that add the add-on: what somebody reads on the beta branch leads to the beta.
    button = (r"(repository_url=https%3A%2F%2Fgithub\.com%2Flinkable-hub%2Flinkable-hub)(?P<is>[^)\s]*)(\))", "%23beta" if is_beta(version) else "")
    return {
        VERSION_H: [(r'^([ \t]*#[ \t]*define[ \t]+FASTCON_VERSION[ \t]+")(?P<is>[^"]*)(")', version)],
        "addon/config.yaml": [(r'^(version: "?)(?P<is>[^"\s]*)("?)', version), (r"^(name: )(?P<is>.*)()$", name),
                              (r"^(panel_title: )(?P<is>.*)()$", name)],
        "repository.yaml": [(r"^(name: )(?P<is>.*)()$", name)],
        "README.md": [pin, button, (r"(\[Home Assistant add-on)(?P<is>[^\]]*)(\]\(addon/DOCS\.md#install\))", " (beta)" if is_beta(version) else "")],
        "addon/DOCS.md": [button, (r"(Add `https://github\.com/linkable-hub/linkable-hub)(?P<is>[^`]*)(`)", "#beta" if is_beta(version) else ""),
                          (r"(Pick \*\*)(?P<is>[^*]*)(\*\*, install it)", name)],
        "scripts/addon_import.py": [pin],
    }


def problems(root, tag=None, branch=None):
    out = []
    define = re.compile(r'^[ \t]*#[ \t]*define[ \t]+\w*VERSION[ \t]+"([^"]*)"', re.M)
    found = {p.relative_to(root).as_posix(): define.findall(p.read_text())
             for p in sorted(root.glob("components/**/*")) if p.suffix in (".h", ".cpp")}
    ours = found.pop(VERSION_H, [])
    if len(ours) != 1:
        return [f"{VERSION_H}: expected one version, found {len(ours)}"]
    ours = ours[0]
    out += [f"{name}: defines a version too ({', '.join(v)}); include version.h instead" for name, v in found.items() if v]
    if not VERSION.fullmatch(ours):
        return out + [f"{VERSION_H}: {ours} is not a version like 1.2.3 or 1.2.3-beta.1"]
    log = (root / "CHANGELOG.md").read_text()
    release = re.search(r"^## \[?v?(\d[^\s\]]*)", log, re.M)
    if release is None:
        out.append("CHANGELOG.md: no numbered release")
    elif not re.fullmatch(r"\d+\.\d+\.\d+", release[1]):
        out.append(f"CHANGELOG.md: {release[1]} is not a release like 1.2.3; the entries of a beta stay under Unreleased")
    elif is_beta(ours):
        if order(release[1]) >= order(ours):
            out.append(f"CHANGELOG.md: the newest release is {release[1]}, so {ours} is not a beta of the next one")
        if not re.search(r"^## Unreleased", log, re.M):
            out.append("CHANGELOG.md: no section Unreleased, which a beta needs")
    elif release[1] != ours:
        out.append(f"CHANGELOG.md: the newest release is {release[1]}, but {VERSION_H} says {ours}")
    for path, wanted in marks(ours).items():
        if path == VERSION_H or not (root / path).exists():
            continue
        text = (root / path).read_text(encoding="utf-8")
        for pattern, value in wanted:
            theirs = [m["is"] for m in re.finditer(pattern, text, re.M)]
            if set(theirs) != {value}:
                what = "version" if value == ours else "name"
                out.append(f"{path}: {what} {', '.join(sorted(set(theirs))) or None}, but {VERSION_H} says {ours}, so it should be {value or 'empty'}")
    if tag is not None and tag.removeprefix("v") != ours:
        out.append(f"tag {tag}: {VERSION_H} says {ours}")
    if branch == "main" and is_beta(ours):
        out.append(f"main has releases only, and {ours} is a beta. Run scripts/set_version.py {ours.split('-')[0]} on beta first")
    return out


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8")


def firmware_changed(root, since):
    """Whether the firmware here differs from the one of that version. None: its tag is not here, so nobody can say."""
    if git(root, "rev-parse", "-q", "--verify", f"v{since}^{{commit}}").returncode:
        return None
    return git(root, "diff", "--quiet", f"v{since}", "--", *FIRMWARE).returncode != 0


def firmware_problems(root):
    """FIRMWARE_SINCE is the newest version that changed the firmware: the add-on asks for a flash below it. Too old, and people miss a new
    firmware; too new, and they flash for nothing. Needs the tags. Checked until this version has its own tag; after that the next one counts."""
    ours = re.search(marks("0.0.0")[VERSION_H][0][0], (root / VERSION_H).read_text(encoding="utf-8"), re.M)["is"]
    found = SINCE_LINE.search((root / SINCE).read_text(encoding="utf-8"))
    if not found or not VERSION.fullmatch(found[2]) or order(found[2]) > order(ours):
        return [f"{SINCE}: FIRMWARE_SINCE has to be a version up to {ours}"]
    since, tags = found[2], [t[1:] for t in git(root, "tag", "--list", "v*").stdout.split() if VERSION.fullmatch(t[1:])]
    if ours in tags:
        return []
    if since != ours:
        changed = firmware_changed(root, since)
        return [f"{SINCE}: FIRMWARE_SINCE is {since}, but " + ("that tag is not here (git fetch --tags)" if changed is None else
                f"components/ or packages/ changed after it, so it should be {ours}")] if changed is not False else []
    before = max((t for t in tags if order(t) < order(ours)), key=order, default=None)
    if before and not firmware_changed(root, before):
        return [f"{SINCE}: the firmware is the same as in {before}, so FIRMWARE_SINCE should stay as it was there"]
    return []


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag")
    parser.add_argument("--branch", help="the branch this is on, or the one a pull request goes into")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    args = parser.parse_args()
    found = problems(args.root, args.tag, args.branch)
    if not found and git(args.root, "rev-parse", "--is-shallow-repository").stdout.strip() == "false":   # CI has no tags; release.yml has
        found = firmware_problems(args.root)
    for text in found:
        print(text, file=sys.stderr)
    if found:
        sys.exit(1)
    print("version: ok")
