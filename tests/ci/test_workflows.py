#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The host tests run in parts on GitHub. Together the parts have to be every test, and the checks that the branch rules wait
for have to exist under their names."""
import os
import pathlib
import re
import subprocess
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/addon"))
from browser_share import share  # noqa: E402

FILES = sorted((ROOT / ".github/workflows").glob("*.y*ml"))
CI = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))["jobs"]


def listed(part):
    return subprocess.run([ROOT / "tests/run.sh", "--part", part, "--list"], check=True, capture_output=True, text=True).stdout.splitlines()


class Workflows(unittest.TestCase):
    def test_the_parts_are_everything_once(self):
        parts = CI["host-tests-part"]["strategy"]["matrix"]["part"]
        together = [name for part in parts for name in listed(part)]
        self.assertEqual(sorted(together), sorted(listed("all")))
        folders = {p.parent.name for p in ROOT.glob("tests/*/run.sh")}
        self.assertEqual(folders - set(together), set())
        self.assertIn("tests/run.sh --part ${{ matrix.part }}", [s.get("run") for s in CI["host-tests-part"]["steps"]])

    def test_the_shares_are_everything_once(self):
        shares = [tuple(map(int, s.split("/"))) for s in CI["browser-tests"]["strategy"]["matrix"]["share"]]
        tests = list(range(100))
        self.assertEqual(sorted(t for number, of in shares for t in share(tests, number, of)), tests)
        self.assertRaises(SystemExit, share, tests, 4, 3)

    def test_every_add_on_test_file_runs(self):
        script = (ROOT / "tests/addon/run.sh").read_text(encoding="utf-8")
        for path in (ROOT / "tests/addon").glob("test_*.py"):
            self.assertIn(f'"$here/{path.name}"', script)

    def test_required_checks(self):
        self.assertLessEqual({"secrets", "licenses", "host-tests", "compile-pr"}, set(CI))
        self.assertEqual(set(CI["host-tests"]["needs"]), {"host-tests-part", "browser-tests"})
        self.assertEqual(CI["host-tests"]["if"], "always()")

    def test_scripts_may_be_run(self):
        """A workflow starts them by their path, so git has to know them as executable."""
        for path in FILES:
            for script in re.findall(r"run: *((?:tests|scripts)/\S+\.sh)", path.read_text(encoding="utf-8")):
                self.assertTrue(os.access(ROOT / script, os.X_OK), f"{path.name} starts {script}: git update-index --chmod=+x {script}")

    def test_the_version_check_gets_the_tags(self):
        """Without them it can't tell if the firmware changed (firmware_problems in scripts/check_version.py)."""
        for name, job, script in ("target", "target-branch", "check_version.py"), ("release", "check", "release_check.py ready"):
            steps = yaml.safe_load((ROOT / f".github/workflows/{name}.yml").read_text(encoding="utf-8"))["jobs"][job]["steps"]
            self.assertTrue(any(script in s.get("run", "") for s in steps), name)
            self.assertEqual([s.get("with") for s in steps if "actions/checkout" in s.get("uses", "")], [{"fetch-depth": 0}], name)

    def test_actions_are_pinned(self):
        for path in FILES:
            for used in re.findall(r"uses: *(\S+)", path.read_text(encoding="utf-8")):
                self.assertRegex(used, r"@[0-9a-f]{40}$", path.name)


if __name__ == "__main__":
    unittest.main()
