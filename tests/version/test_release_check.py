#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests for scripts/release_check.py: who and what can stop a release."""
import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import release_check  # noqa: E402
from release_check import MAINTAINERS, approved, is_breaking, ready  # noqa: E402

OWNER, SECOND, THIRD = MAINTAINERS
SHA = "a" * 40


def ci(**changes):
    return {"head_sha": SHA, "head_branch": "main", "event": "push", "run_number": 5, "conclusion": "success", "status": "completed",
            "html_url": "https://example.com/run", **changes}


def check(version="1.2.0", branch="main", starter=OWNER, runs=(ci(),), ours="1.2.0", log="## Unreleased\n\n## 1.2.0 - 2026-01-02\n- New.\n\n## 1.1.0\n- Old.\n"):
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        (root / "components/fastcon").mkdir(parents=True)
        (root / "components/fastcon/version.h").write_text(f'#define FASTCON_VERSION "{ours}"\n')
        (root / "CHANGELOG.md").write_text("# Changelog\n\n" + log)
        return ready(root, version, branch, SHA, starter, list(runs))


assert check() == [] and check(starter=THIRD.lower()) == []
assert "not a version" in check("v1.2.0")[0] and "not a version" in check("1.2.0; true")[0]
assert "tag 1.3.0" in check("1.3.0")[0]
assert "not from feature" in check(branch="feature", runs=[ci(head_branch="feature")])[0]
assert "not one of the maintainers" in check(starter="someone")[0]
assert "no full test run" in check(runs=[])[0]
assert "no full test run" in check(runs=[ci(event="pull_request")])[0]
assert "no full test run" in check(runs=[ci(head_sha="b" * 40)])[0]
assert "not successful (failure)" in check(runs=[ci(), ci(run_number=6, conclusion="failure")])[0]
assert "not successful (in_progress)" in check(runs=[ci(conclusion=None, status="in_progress")])[0]
assert check(runs=[ci(conclusion="failure"), ci(run_number=6, event="workflow_dispatch")]) == []
assert "no entries" in check(log="## Unreleased\n\n## 1.2.0 - 2026-01-02\n\n## 1.1.0\n- Old.\n")[0]
beta = {"version": "1.3.0-beta.1", "ours": "1.3.0-beta.1", "branch": "beta", "runs": [ci(head_branch="beta")]}
assert "no entries" in check(**beta)[0]
beta["log"] = "## Unreleased\n- Next.\n\n## 1.2.0\n- New.\n"
assert check(**beta) == []
assert any("released from beta" in p for p in check(**{**beta, "branch": "main", "runs": [ci()]}))


def yes(user, state="approved", where="release"):
    return {"state": state, "user": {"login": user}, "environments": [{"name": where}]}


assert approved("1.2.0", OWNER, [yes(SECOND)], "") == [] and approved("1.2.0", THIRD, [yes(SECOND.lower())], "") == []
for nobody in ([], [yes(OWNER)], [yes("someone")], [yes(SECOND, "rejected")], [yes(SECOND, where="beta")]):
    assert "two maintainers" in approved("1.2.0", OWNER, nobody, "")[0], nobody
BREAKING = "### Breaking changes\n- An option is gone.\n"
assert is_breaking("- x\n\n" + BREAKING) and not is_breaking("### Fixed\n- Breaking news.\n")
assert "has breaking changes" in approved("1.2.0", THIRD, [yes(SECOND)], BREAKING)[0]
assert approved("1.2.0", THIRD, [yes(OWNER)], BREAKING) == [] and approved("1.2.0", OWNER, [yes(SECOND)], BREAKING) == []
assert approved("1.3.0-beta.1", THIRD, [], BREAKING) == [] and approved("1.3.0-beta.1", "someone", [], "") != []
# The step "ready" also looks at FIRMWARE_SINCE, and there the older tags have to be.
with tempfile.TemporaryDirectory() as d:
    root = release_check.ROOT = pathlib.Path(d)
    for path, text in {"components/fastcon/version.h": '#define FASTCON_VERSION "1.2.0"\n', "addon/lampui/__init__.py": 'FIRMWARE_SINCE = "1.2.0"\n',
                       "CHANGELOG.md": "# Changelog\n\n## 1.2.0 - 2026-01-02\n- New.\n", "runs.json": json.dumps({"workflow_runs": [ci()]})}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)

    def step():
        sys.argv = ["release_check.py", "ready", "--version", "1.2.0", "--branch", "main", "--commit", SHA, "--starter", OWNER, "--runs", str(root / "runs.json")]
        with contextlib.redirect_stderr(io.StringIO()) as said, contextlib.redirect_stdout(io.StringIO()):
            return release_check.main(), said.getvalue()

    status, said = step()
    assert status == 1 and "the tags are not here" in said, said
    for command in ("init -q", "add -A", "-c user.name=Test -c user.email=test@users.noreply.github.com commit -qm x", "tag v1.1.0"):
        subprocess.run(["git", "-C", d, *command.split()], check=True)
    status, said = step()
    assert status == 1 and "it should be 1.1.0" in said, said
    (root / "addon/lampui/__init__.py").write_text('FIRMWARE_SINCE = "1.1.0"\n')
    assert step() == (0, "")
print("release_check tests: ok")
