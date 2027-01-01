#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests for scripts/set_version.py on a copy of this project's own files: a beta, a fix on main, the fix back in beta, a release."""
import contextlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from check_version import SINCE, SINCE_LINE, firmware_problems, marks, problems  # noqa: E402
from set_version import current, merge_log, merge_main, notes, set_version  # noqa: E402

os.environ |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
for who in ("AUTHOR", "COMMITTER"):
    os.environ |= {f"GIT_{who}_NAME": "Test", f"GIT_{who}_EMAIL": "test@users.noreply.github.com"}


def refused(call, *args):
    try:
        call(*args)
    except SystemExit as e:
        return str(e)
    raise AssertionError("not refused")


def merged(root, ref):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        return merge_main(root, ref), out.getvalue()


with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)
    # Starts at a made-up release, whatever this project's version is now.
    for path in (*marks("9.0.0"), SINCE):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text((ROOT / path).read_text(encoding="utf-8"), encoding="utf-8")
    log = root / "CHANGELOG.md"
    log.write_text("# Changelog\n\n## Unreleased\n\n### Added\n- Old.\n", encoding="utf-8")

    def git(*args):
        return subprocess.run(["git", "-C", d, *args], check=True, capture_output=True, text=True).stdout

    def commit(text):
        git("add", "-A")
        git("commit", "-qm", text)

    def add(line):
        log.write_text(log.read_text(encoding="utf-8").replace("## Unreleased\n", f"## Unreleased\n\n- {line}\n", 1), encoding="utf-8")

    git("init", "-q", "-b", "main")
    set_version(root, "9.0.0", "2026-01-01")
    assert problems(root, "v9.0.0", "main") == []
    commit("9.0.0")

    # The first beta. The name changes with it.
    git("checkout", "-qb", "beta")
    add("New lamp.")
    set_version(root, "9.1.0-beta.1", "2026-01-02")
    assert problems(root, "v9.1.0-beta.1", "beta") == [] and "main has releases only" in problems(root, branch="main")[0]
    assert "\nname: LinkaBLE Hub (beta)\n" in (root / "repository.yaml").read_text(encoding="utf-8")
    assert "@beta\n" in (root / "README.md").read_text(encoding="utf-8")
    assert all("linkable-hub%23beta)" in (root / path).read_text(encoding="utf-8") for path in ("README.md", "addon/DOCS.md"))
    assert notes(log.read_text(encoding="utf-8"), "9.1.0-beta.1") == "- New lamp."
    commit("beta 1")
    git("tag", "v9.1.0-beta.1")
    for older in ("9.1.0-beta.1", "9.0.1", "8.0.0"):
        assert "not newer" in refused(set_version, root, older, "2026-01-02")
    assert "not a version" in refused(set_version, root, "9.1", "2026-01-02")

    # An urgent fix on main, next to the version in a file that beta changed too.
    git("checkout", "-q", "main")
    assert "nothing to release" in refused(set_version, root, "9.0.1", "2026-01-03")
    config = root / "addon/config.yaml"
    config.write_text(config.read_text(encoding="utf-8").replace("ingress_port: 8099", "ingress_port: 8100"), encoding="utf-8")
    add("Urgent fix.")
    set_version(root, "9.0.1", "2026-01-03")
    assert problems(root, "v9.0.1", "main") == []
    commit("9.0.1")

    # Back into beta: no conflict, beta keeps its version and name and gets the fix and main's section.
    git("checkout", "-q", "beta")
    (root / "README.md").write_text("changed\n" + (root / "README.md").read_text(encoding="utf-8"), encoding="utf-8")
    assert "put away your changes" in refused(merge_main, root, "main")
    git("checkout", "-q", "README.md")
    status, said = merged(root, "main")
    assert status == 0, said
    assert problems(root, branch="beta") == [] and current(root) == "9.1.0-beta.1"
    assert "ingress_port: 8100" in config.read_text(encoding="utf-8")
    assert SINCE_LINE.search((root / SINCE).read_text(encoding="utf-8"))[2] == "9.1.0-beta.1"    # beta's own, without a conflict
    text = log.read_text(encoding="utf-8")
    assert [line for line in text.splitlines() if line.startswith(("## ", "- "))] == [
        "## Unreleased", "- New lamp.", "## 9.0.1 - 2026-01-03", "- Urgent fix.", "## 9.0.0 - 2026-01-01", "- Old."], text
    commit("main into beta")
    assert merged(root, "main")[0] == 0   # nothing new
    set_version(root, "9.1.0-beta.2", "2026-01-04")
    commit("beta 2")

    # The release: plain name on beta, then beta into main without a conflict, then the next beta.
    set_version(root, "9.1.0", "2026-01-05")
    assert "@v9.1.0\n" in (root / "README.md").read_text(encoding="utf-8")
    assert problems(root, "v9.1.0", "main") == [] and notes(log.read_text(encoding="utf-8"), "9.1.0") == "- New lamp."
    commit("9.1.0")
    git("checkout", "-q", "main")
    git("merge", "--no-ff", "-qm", "Release", "beta")
    assert problems(root, "v9.1.0", "main") == []
    git("checkout", "-q", "beta")
    assert merged(root, "main")[0] == 0
    commit("main into beta")
    set_version(root, "9.2.0-beta.1", "2026-01-06")
    assert problems(root, branch="beta") == []
    commit("next beta")

    # An entry that reached main without a release is named, not lost without a word.
    git("checkout", "-q", "main")
    add("Without a release.")
    commit("no release")
    git("checkout", "-q", "beta")
    status, said = merged(root, "main")
    assert status == 1 and "  - Without a release." in said and "New lamp." not in said, said
    add("Without a release.")
    commit("main into beta, line added by hand")
    status, said = merged(root, "main")
    assert status == 0, said

    # A real conflict stays for a human.
    (root / "README.md").write_text("beta's text\n", encoding="utf-8")
    commit("beta")
    git("checkout", "-q", "main")
    (root / "README.md").write_text("main's text\n", encoding="utf-8")
    commit("main")
    git("checkout", "-q", "beta")
    status, said = merged(root, "main")
    assert status == 1 and "README.md" in said and "config.yaml" not in said, said

# FIRMWARE_SINCE: only a version with another firmware asks people to flash.
with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)
    code, sheet = root / "components/fastcon/a.cpp", root / "packages/a.yaml"
    for path in (*marks("9.0.0"), SINCE):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text((ROOT / path).read_text(encoding="utf-8"), encoding="utf-8")
    sheet.parent.mkdir()
    code.write_text("1\n")
    sheet.write_text("1\n")
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## Unreleased\n\n- New.\n")

    def git(*args):
        subprocess.run(["git", "-C", d, *args], check=True, capture_output=True)

    def since():
        return SINCE_LINE.search((root / SINCE).read_text(encoding="utf-8"))[2]

    def version(text, tag=True):
        git("add", "-A")
        set_version(root, text, "2026-01-01")
        found = firmware_problems(root)
        git("add", "-A")
        git("commit", "-qm", text)
        if tag:
            git("tag", f"v{text}")
        assert found == [] == firmware_problems(root), found
        return since()

    def put(text):
        file = root / SINCE
        file.write_text(SINCE_LINE.sub(lambda m: m[1] + text + m[3], file.read_text(encoding="utf-8")), encoding="utf-8")

    def problem(**how):
        with contextlib.redirect_stderr(io.StringIO()) as out:
            found = firmware_problems(root, **how)
        return found, out.getvalue()

    git("init", "-q", "-b", "beta")
    set_version(root, "9.0.0-beta.1", "2026-01-01")
    assert since() == "9.0.0-beta.1"                                    # nothing to compare with
    assert problem()[0] == [] and "the tags are not here (git fetch https://" in problem()[1]
    assert problem(release=True) == ([problem()[1].strip()], "")
    git("add", "-A")
    git("commit", "-qm", "beta 1")
    git("tag", "v9.0.0-beta.1")
    (root / "components/README.md").write_text("words\n")
    (root / "components/fastcon/LICENSE").write_text("more words\n")
    (root / "addon/new.py").write_text("1\n")
    assert version("9.0.0-beta.2") == "9.0.0-beta.1"                    # only the version, words and the add-on
    code.write_text("2\n")
    assert problem() == ([], "")                                        # work for the next version: beta.2 is out
    assert version("9.0.0-beta.3") == "9.0.0-beta.3"
    code.write_text("1\n")                                              # as in beta.2 again, but beta.3 is out and was another one
    assert version("9.0.0-beta.4", tag=False) == "9.0.0-beta.4"
    put("9.0.0-beta.2")
    assert "FIRMWARE_SINCE is 9.0.0-beta.2, but it should be 9.0.0-beta.4. Run scripts/set_version.py 9.0.0-beta.4" in firmware_problems(root)[0]

    # The same version again, before its tag: only this value changes.
    code.write_text("2\n")
    before = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "it should be 9.0.0-beta.3" in firmware_problems(root)[0]
    assert version("9.0.0-beta.4", tag=False) == "9.0.0-beta.3"
    new = root / "packages/new.yaml"
    new.write_text("1\n")                                               # not even known to git
    assert "it should be 9.0.0-beta.4" in firmware_problems(root)[0]
    set_version(root, "9.0.0-beta.4", "2026-01-01")
    assert since() == "9.0.0-beta.4" and (root / "CHANGELOG.md").read_text(encoding="utf-8") == before
    new.unlink()
    git("tag", "v10.0.0", "v9.0.0-beta.1")                              # a newer version, from another branch, is not the one before
    set_version(root, "9.0.0-beta.4", "2026-01-01")
    assert since() == "9.0.0-beta.3" and problem() == ([], "")
    assert version("9.0.0") == "9.0.0-beta.3"                           # the release has the firmware of its last beta
    log = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "not newer" in refused(set_version, root, "9.0.0", "2026-01-02")
    git("tag", "-d", "v9.0.0")
    set_version(root, "9.0.0", "2026-01-02")
    assert (root / "CHANGELOG.md").read_text(encoding="utf-8") == log   # one section, with its first date
    git("tag", "-d", "v9.0.0-beta.3")
    assert problem()[0] == [] and "the tag v9.0.0-beta.3 is not here" in problem()[1]
    assert problem(release=True) == ([problem()[1].strip()], "")
    for wrong in ("9.0.1", "soon", ""):
        put(wrong)
        assert "has to be a version up to 9.0.0" in firmware_problems(root)[0], wrong

assert merge_log("# C\n\n## 1.0.0\na\n", "# C\n\n## 1.0.0\nb\n", "# C\n\n## 1.0.0\nc\n") is None
print("set_version tests: ok")
