#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The version that a bridge tells (components/linkable_firmware) and the add-on's own are the same one, and are compared alike."""
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "addon"), str(ROOT / "components/linkable_firmware")]
import check_version  # noqa: E402
import lampui  # noqa: E402
import release  # noqa: E402

assert release.version() == lampui.version(), f"the bridges would say {release.version()}, but the add-on is {lampui.version()}"
assert lampui.order(lampui.version()) is not None

# From the folder alone, as external_components gets it, and never a guess.
with tempfile.TemporaryDirectory() as d:
    file = pathlib.Path(d) / "version.h"
    file.write_text('// #define FASTCON_VERSION "9.9.9"\n#define FASTCON_VERSION "1.2.3-beta.4"\n')
    assert release.version(file) == "1.2.3-beta.4"
    for spoil in (lambda: file.write_text("#pragma once\n"), file.unlink):
        spoil()
        try:
            release.version(file)
        except (OSError, ValueError):
            continue
        raise AssertionError("a version out of nowhere")

GOOD = ["0.1.0", "0.1.9", "0.1.10", "0.2.0-beta.1", "0.2.0-beta.2", "0.2.0-beta.10", "0.2.0", "0.2.1-beta.1", "0.10.0", "1.0.0"]
assert sorted(reversed(GOOD), key=lampui.order) == sorted(reversed(GOOD), key=check_version.order) == GOOD
for wrong in ("", "0.2", "v0.2.0", "0.2.0-beta", "0.2.0-beta.0", "0.2.0-rc.1", "0.2.0-dev", "0.2.0 ", "0.2.0\n", "0.2.0-beta.1-3-gabc", "unknown", "٠.٢.٠", None, 1):
    assert lampui.order(wrong) is None, wrong
print("firmware version tests: ok")
