#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The checks of .github/workflows/release.yml. Prints what is wrong and ends with 1, or writes the release notes.

  release_check.py ready --version 0.2.0 --branch main --starter <user> --runs runs.json --notes notes.md
  release_check.py approved --version 0.2.0 --starter <user> --approvals approvals.json

A release needs two of the maintainers: the one who starts it and one who approves it. With breaking changes one of the two
must be the owner. A beta needs one maintainer. A changelog entry under the heading "### Breaking changes" makes it a
release with breaking changes."""
import argparse
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from check_version import ROOT, VERSION, firmware_problems, is_beta, problems  # noqa: E402
from set_version import notes  # noqa: E402

OWNER = "tofuweasel"
MAINTAINERS = (OWNER, "Zoft123", "MajorMaxdom")


def is_maintainer(user):
    return user.lower() in (m.lower() for m in MAINTAINERS)


def is_breaking(text):
    return re.search(r"^### Breaking", text, re.M | re.I) is not None


def ready(root, version, branch, commit, starter, runs):
    """What stands in the way before anyone is asked to approve. runs: the runs of ci.yml for this commit."""
    if not VERSION.fullmatch(version):
        return [f"{version!r} is not a version like 0.2.0 or 0.2.0-beta.1 (without a v)"]
    out = problems(root, version, branch)
    wanted = "beta" if is_beta(version) else "main"
    if branch != wanted:
        out.append(f"{version} is released from {wanted}, not from {branch}")
    if not is_maintainer(starter):
        out.append(f"{starter} is not one of the maintainers ({', '.join(MAINTAINERS)})")
    # A run for a pull request compiles less, so it doesn't count.
    full = [r for r in runs if r["head_sha"] == commit and r["head_branch"] == branch and r["event"] in ("push", "workflow_dispatch")]
    newest = max(full, key=lambda r: r["run_number"], default=None)
    if newest is None:
        out.append(f"no full test run (workflow CI) for {commit} on {branch}; start one by hand")
    elif newest["conclusion"] != "success":
        out.append(f"the newest test run for this commit is not successful ({newest['conclusion'] or newest['status']}): {newest['html_url']}")
    if not notes((root / "CHANGELOG.md").read_text(encoding="utf-8"), version):
        out.append(f"CHANGELOG.md: no entries for {version}")
    return out


def approved(version, starter, approvals, text):
    """What is missing among the people. approvals: GitHub's list of who approved this run."""
    if is_beta(version):
        return [] if is_maintainer(starter) else [f"{starter} is not one of the maintainers"]
    people = {starter.lower()} | {a["user"]["login"].lower() for a in approvals if a["state"] == "approved"
                                  and any(e["name"] == "release" for e in a["environments"])}
    out = []
    if len({p for p in people if is_maintainer(p)}) < 2:
        out.append("a release needs two maintainers: one starts it and another approves it. Is the environment 'release' set up with "
                   "required reviewers? See docs/BETA.md, For maintainers")
    if is_breaking(text) and OWNER.lower() not in people:
        out.append(f"this release has breaking changes, so {OWNER} has to start or approve it")
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("ready", "approved"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--starter", required=True)
    parser.add_argument("--branch", default="")
    parser.add_argument("--commit", default=os.environ.get("GITHUB_SHA", ""))
    parser.add_argument("--runs", type=pathlib.Path)
    parser.add_argument("--approvals", type=pathlib.Path)
    parser.add_argument("--notes", type=pathlib.Path, help="write the changelog's entries for this version here")
    args = parser.parse_args()
    text = notes((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), args.version)
    if args.step == "ready":
        found = ready(ROOT, args.version, args.branch, args.commit, args.starter, json.loads(args.runs.read_text())["workflow_runs"])
        found += firmware_problems(ROOT, release=True) if not found else []
    else:
        found = approved(args.version, args.starter, json.loads(args.approvals.read_text()), text)
    for line in found:
        print(line, file=sys.stderr)
    if found:
        return 1
    if args.notes:
        args.notes.write_text(text + "\n", encoding="utf-8")
    print(f"{args.version}: ok" + (", with breaking changes" if is_breaking(text) else ", no breaking changes listed in the changelog"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
