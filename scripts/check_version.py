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
UPSTREAM = "https://github.com/linkable-hub/linkable-hub.git"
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
    # The firmware people are told to use. A beta is often not tagged, so there it is the branch.
    pin = (r"(linkable-hub/linkable-hub@)(?P<is>[\w.-]*\w)()", "beta" if is_beta(version) else f"v{version}")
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
        "firmware/bridge.yaml": [pin],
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
    code = (re.sub(r"//.*", "", line).strip() for line in (root / VERSION_H).read_text().splitlines())
    if any(line not in ("", "#pragma once") and not define.fullmatch(line) for line in code):
        out.append(f"{VERSION_H}: only the version may be here, because changes of this file don't count as new firmware")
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
                what = "version" if value in (ours, f"v{ours}", "beta") else "name"
                out.append(f"{path}: {what} {', '.join(sorted(set(theirs))) or None}, but {VERSION_H} says {ours}, so it should be {value or 'empty'}")
    if tag is not None and tag.removeprefix("v") != ours:
        out.append(f"tag {tag}: {VERSION_H} says {ours}")
    if branch == "main" and is_beta(ours):
        out.append(f"main has releases only, and {ours} is a beta. Run scripts/set_version.py {ours.split('-')[0]} on beta first")
    return out


def app_log_problems(root):
    """Home Assistant shows addon/CHANGELOG.md when it offers an update, so the newest entry there has to be this version, with a text."""
    path, config = root / "addon/CHANGELOG.md", root / "addon/config.yaml"
    if not config.exists():
        return []
    version = re.search(marks("0.0.0")["addon/config.yaml"][0][0], config.read_text(encoding="utf-8"), re.M)["is"]
    newest = re.search(r"^## (\S+)\n(.*?)(?=^## |\Z)", path.read_text(encoding="utf-8") if path.exists() else "", re.M | re.S)
    if newest and newest[1] == version and newest[2].strip():
        return []
    return [f"addon/CHANGELOG.md: write what is new in {version} for the people who use the app, under '## {version}' above the older ones"]


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8")


def released(root):
    """The versions that have a tag here."""
    return [t[1:] for t in git(root, "tag", "--list", "v*").stdout.split() if VERSION.fullmatch(t[1:])]


def firmware_since(root, version):
    """What FIRMWARE_SINCE has to be for this version: the first of the versions just before it that all have the firmware that is here now,
    also what is not committed yet. If the one before it has another firmware, or there is none: this version."""
    since = version
    for older in sorted((t for t in released(root) if order(t) < order(version)), key=order, reverse=True):
        if git(root, "diff", "--quiet", f"v{older}", "--", *FIRMWARE).returncode or git(root, "ls-files", "-o", "--exclude-standard", "--", *FIRMWARE).stdout:
            break
        since = older
    return since


def firmware_problems(root, release=False):
    """The add-on asks people to flash bridges below FIRMWARE_SINCE. Too old, and they miss a new firmware; too new, and they flash for nothing.
    Checked until this version has its own tag; after that the next one counts. Without the tags only a release is refused."""
    ours = re.search(marks("0.0.0")[VERSION_H][0][0], (root / VERSION_H).read_text(encoding="utf-8"), re.M)["is"]
    found, tags = SINCE_LINE.search((root / SINCE).read_text(encoding="utf-8")), released(root)
    if not found or not VERSION.fullmatch(found[2]) or order(found[2]) > order(ours):
        return [f"{SINCE}: FIRMWARE_SINCE has to be a version up to {ours}"]
    if ours in tags:
        return []
    if not tags or found[2] not in (ours, *tags):
        text = f"{SINCE}: FIRMWARE_SINCE was not compared, because {f'the tag v{found[2]} is' if tags else 'the tags are'} not here (git fetch {UPSTREAM} --tags)"
        if not release:
            print(text, file=sys.stderr)
        return [text] * release
    right = firmware_since(root, ours)
    return [f"{SINCE}: FIRMWARE_SINCE is {found[2]}, but it should be {right}. Run scripts/set_version.py {ours}"] if found[2] != right else []


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag")
    parser.add_argument("--branch", help="the branch this is on, or the one a pull request goes into")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    args = parser.parse_args()
    found = problems(args.root, args.tag, args.branch)
    if not found:
        found = firmware_problems(args.root) + app_log_problems(args.root)
    for text in found:
        print(text, file=sys.stderr)
    if found:
        sys.exit(1)
    print("version: ok")
