#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests for scripts/check_version.py: every way the version strings can disagree."""
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from check_version import problems  # noqa: E402

LOG = "# Changelog\n\n## Unreleased\n\n## 1.2.0 - 2026-01-02\n\n## 1.1.0 - 2026-01-01\n"
HEADER = '#pragma once\n#define FASTCON_VERSION "1.2.0"\n'


def run(tag=None, **files):
    names = {"header": "components/fastcon/version.h", "other": "components/fastcon/a.cpp", "log": "CHANGELOG.md",
             "addon": "addon/config.yaml"}
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        (root / "components/fastcon").mkdir(parents=True)
        (root / "addon").mkdir()
        for key, text in {"header": HEADER, "log": LOG, **files}.items():
            (root / names[key]).write_text(text)
        return problems(root, tag)


assert run() == []
assert run(tag="v1.2.0") == [] and run(tag="1.2.0") == []
assert "tag v1.3.0" in run(tag="v1.3.0")[0]
assert "newest release is 1.2.0" in run(header=HEADER.replace("1.2.0", "1.1.0"))[0]
assert any("not a version" in p for p in run(header=HEADER.replace("1.2.0", "1.2.0-dev")))
assert "expected one" in run(header="#pragma once\n")[0]
assert "a.cpp: defines a version too (1.2.1)" in run(other='#ifndef X\n#  define FASTCON_VERSION "1.2.1"\n#endif\n')[0]
assert run(other='#include "version.h"\nlog(FASTCON_VERSION);\n') == []
assert run(addon='name: X\nversion: "1.2.0"\n') == []
assert "addon/config.yaml: version 1.1.0" in run(addon='version: "1.1.0"\n')[0]
assert "addon/config.yaml: version None" in run(addon="name: X\n")[0]
assert "no numbered release" in run(log="# Changelog\n\n## Unreleased\n")[0]
print("check_version tests: ok")
