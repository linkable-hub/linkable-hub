#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""For maintainers: changes the project's version everywhere at once, and brings main back into beta.

  scripts/set_version.py 0.2.0-beta.1    a beta: also puts "(beta)" behind the name in Home Assistant
  scripts/set_version.py 0.2.0           a release: the plain name, and the changelog's Unreleased entries become its section
                                         The same version again, before its tag: only looks again if its firmware is a new one
  scripts/set_version.py --merge-main origin/main
                                         on beta: merges main, keeps beta's version and name, adds main's releases to the
                                         changelog. It doesn't commit; you look at the result first.

It only changes files in your clone. See "Releases" in CONTRIBUTING.md."""
import argparse
import datetime
import pathlib
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from check_version import ROOT, SINCE, SINCE_LINE, VERSION, VERSION_H, app_log_problems, firmware_since, is_beta, marks, order, problems, released  # noqa: E402

LOG = "CHANGELOG.md"


def put_marks(path, text, version):
    for pattern, value in marks(version).get(path, []):
        text = re.sub(pattern, lambda m: m[1] + value + m[3], text, flags=re.M)
    return text


def put_since(text, version):
    return SINCE_LINE.sub(lambda m: m[1] + version + m[3], text)


def current(root):
    return re.search(marks("0.0.0")[VERSION_H][0][0], (root / VERSION_H).read_text(encoding="utf-8"), re.M)["is"]


def sections(log):
    """The text before the first section, and the sections as (title, text) in their order. The title of a release is its number."""
    parts = re.split(r"^(?=## )", log, flags=re.M)
    return parts[0], [(re.match(r"## \[?v?([^\s\]]+)", p)[1], p) for p in parts[1:]]


def notes(log, version):
    """The changelog's entries for a version, without the heading. A beta has them under Unreleased."""
    title = "Unreleased" if is_beta(version) else version
    text = dict(sections(log)[1]).get(title, "")
    return text.partition("\n")[2].strip()


def set_version(root, version, today):
    if not VERSION.fullmatch(version):
        raise SystemExit(f"{version} is not a version like 1.2.3 or 1.2.3-beta.1")
    old = current(root)
    again = version == old and version not in released(root)
    if VERSION.fullmatch(old) and order(version) <= order(old) and not again:
        raise SystemExit(f"the version is {old} now, and {version} is not newer")
    log = (root / LOG).read_text(encoding="utf-8")
    if not notes(log, "0.0.0-beta.1") and not is_beta(version) and not again:
        raise SystemExit(f"{LOG}: nothing under Unreleased, so there is nothing to release")
    if again:
        pass   # the changelog has it already
    elif is_beta(version):
        if "Unreleased" not in dict(sections(log)[1]):
            log = re.sub(r"^(?=## )", "## Unreleased\n\n", log, count=1, flags=re.M)
    else:
        log = re.sub(r"^## Unreleased[^\n]*\n", f"## Unreleased\n\n## {version} - {today}\n", log, count=1, flags=re.M)
    (root / LOG).write_text(log, encoding="utf-8")
    file = root / SINCE     # the add-on asks people to flash only for a version that changed the firmware
    file.write_text(put_since(file.read_text(encoding="utf-8"), firmware_since(root, version)), encoding="utf-8")
    for path in marks(version):
        file = root / path
        if file.exists():
            file.write_text(put_marks(path, file.read_text(encoding="utf-8"), version), encoding="utf-8")


def merge_log(base, ours, theirs):
    """Beta's changelog with the releases that only main has, above beta's newest one. None: a section was changed on both sides."""
    head, mine = sections(ours)
    base, theirs = dict(sections(base)[1]), sections(theirs)[1]
    known = dict(mine)
    for title, text in theirs:
        if title in known and title != "Unreleased" and text.strip() not in (known[title].strip(), base.get(title, "").strip()):
            if known[title].strip() != base.get(title, "").strip():
                return None
            known[title] = text
    new = [(title, text) for title, text in theirs if title not in known]
    at = next((i for i, (title, _) in enumerate(mine) if title != "Unreleased"), len(mine))
    parts = [known[title] for title, _ in mine[:at]] + [text for _, text in new] + [known[title] for title, _ in mine[at:]]
    return head + "".join(p.rstrip("\n") + "\n\n" for p in parts).rstrip("\n") + "\n"


def left_behind(base, ours, theirs):
    """Entries under main's Unreleased that are new since the last merge and that beta doesn't have anywhere."""
    lines = [set(notes(log, "0.0.0-beta.1").splitlines()) for log in (base, theirs)]
    have = set(ours.splitlines()) | lines[0] | {""}
    return [line for line in notes(theirs, "0.0.0-beta.1").splitlines() if line not in have]


def git(root, *args, check=True):
    return subprocess.run(["git", "-C", str(root), *args], check=check, capture_output=True, text=True, encoding="utf-8")


def merge_main(root, ref):
    if git(root, "status", "--porcelain", "--untracked-files=no").stdout:
        raise SystemExit("commit or put away your changes first")
    version = current(root)
    base = git(root, "merge-base", "HEAD", ref).stdout.strip()
    result = git(root, "merge", "--no-commit", "--no-ff", ref, check=False)
    if git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode:
        print((result.stdout + result.stderr).strip())
        return result.returncode
    lost = []
    for path in [*marks(version), SINCE, LOG]:
        texts = [git(root, "show", f"{commit}:{path}", check=False) for commit in ("HEAD", base, "MERGE_HEAD")]
        if any(t.returncode for t in texts):
            continue   # not there on one side: git's own result stays
        ours, before, theirs = (t.stdout for t in texts)
        if path == LOG:
            lost = left_behind(before, ours, theirs)
            merged = merge_log(before, ours, theirs)
            if merged is None:
                continue
        else:   # with the same version on all sides only real changes are left to merge
            if path == SINCE and (mine := SINCE_LINE.search(ours)):
                before, theirs = (put_since(t, mine[2]) for t in (before, theirs))
            with tempfile.TemporaryDirectory() as folder:
                names = []
                for name, text in (("beta", ours), ("base", before), ("main", theirs)):
                    names.append(pathlib.Path(folder) / name)
                    names[-1].write_text(put_marks(path, text, version), encoding="utf-8")
                done = subprocess.run(["git", "merge-file", "-p", *map(str, names)], capture_output=True, text=True, encoding="utf-8")
            if done.returncode:
                continue
            merged = done.stdout
        (root / path).write_text(merged, encoding="utf-8")
        git(root, "add", path)
    left = git(root, "diff", "--name-only", "--diff-filter=U").stdout.split()
    if left:
        print("Merged, except: " + ", ".join(left) + ". Solve these by hand, then commit.")
    if lost:
        print(f"{LOG}: main has these lines under Unreleased and beta doesn't. Add them to beta's Unreleased by hand, then commit:")
        print("\n".join("  " + line for line in lost))
    if left or lost:
        return 1
    print(f"Merged {ref}, the version stays {version}. Look at it with 'git diff --cached', then commit.")
    print(f"If an entry in {LOG} is under Unreleased and also in one of main's releases, delete the one under Unreleased.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("version", nargs="?")
    what.add_argument("--merge-main", metavar="REF")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT)
    args = parser.parse_args()
    if args.merge_main:
        status = merge_main(args.root, args.merge_main)
    else:
        set_version(args.root, args.version, datetime.date.today().isoformat())
        print(f"version: {args.version}")
        status = 0
    found = problems(args.root) + app_log_problems(args.root) if status == 0 else []
    for text in found:
        print(text, file=sys.stderr)
    return 1 if found else status


if __name__ == "__main__":
    sys.exit(main())
