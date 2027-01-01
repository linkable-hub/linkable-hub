#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests for scripts/check_version.py: every way the version strings can disagree."""
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from check_version import app_log_problems, order, problems  # noqa: E402

LOG = "# Changelog\n\n## Unreleased\n\n## 1.2.0 - 2026-01-02\n\n## 1.1.0 - 2026-01-01\n"
HEADER = '#pragma once\n#define FASTCON_VERSION "1.2.0"\n'


def run(tag=None, branch=None, **files):
    names = {"header": "components/fastcon/version.h", "other": "components/fastcon/a.cpp", "log": "CHANGELOG.md",
             "addon": "addon/config.yaml", "repo": "repository.yaml", "readme": "README.md", "docs": "addon/DOCS.md"}
    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        (root / "components/fastcon").mkdir(parents=True)
        (root / "addon").mkdir()
        for key, text in {"header": HEADER, "log": LOG, **files}.items():
            (root / names[key]).write_text(text)
        return problems(root, tag, branch)


assert run() == []
assert run(tag="v1.2.0") == [] and run(tag="1.2.0") == []
assert "tag v1.3.0" in run(tag="v1.3.0")[0]
assert "newest release is 1.2.0" in run(header=HEADER.replace("1.2.0", "1.1.0"))[0]
assert any("not a version" in p for p in run(header=HEADER.replace("1.2.0", "1.2.0-dev")))
assert "expected one" in run(header="#pragma once\n")[0]
assert "a.cpp: defines a version too (1.2.1)" in run(other='#ifndef X\n#  define FASTCON_VERSION "1.2.1"\n#endif\n')[0]
assert run(other='#include "version.h"\nlog(FASTCON_VERSION);\n') == []
assert run(header="// words\n" + HEADER.replace("\n", "   // more\n")) == []
for more in ("#define FASTCON_RETRIES 3\n", "int x;\n", "#include <cstdint>\n"):
    assert "only the version may be here" in run(header=HEADER + more)[0], more
ADDON = 'name: LinkaBLE Hub\nversion: "1.2.0"\npanel_title: LinkaBLE Hub\n'
assert run(addon=ADDON) == []
assert "addon/config.yaml: version 1.1.0" in run(addon=ADDON.replace("1.2.0", "1.1.0"))[0]
assert "addon/config.yaml: version None" in run(addon=ADDON.replace("version", "other"))[0]
assert "addon/config.yaml: name LinkaBLE Hub (beta)" in run(addon=ADDON.replace("name: LinkaBLE Hub", "name: LinkaBLE Hub (beta)"))[0]
assert run(repo="name: LinkaBLE Hub\n") == []
assert "repository.yaml: name LinkaBLE Hub (beta)" in run(repo="name: LinkaBLE Hub (beta)\n")[0]
BUTTON = "[![Add](https://x/a.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Flinkable-hub%2Flinkable-hub)\n"
README = "- source: github://linkable-hub/linkable-hub@v1.2.0\nthe [Home Assistant add-on](addon/DOCS.md#install)\n" + BUTTON
DOCS = BUTTON + "2. Add `https://github.com/linkable-hub/linkable-hub`.\n3. Pick **LinkaBLE Hub**, install it\n"
assert run(readme=README, docs=DOCS) == []
assert "README.md: version v1.1.0" in run(readme=README.replace("1.2.0", "1.1.0"))[0]

# Betas
BETA = {"header": HEADER.replace("1.2.0", "1.3.0-beta.2"), "addon": ADDON.replace("1.2.0", "1.3.0-beta.2").replace("LinkaBLE Hub", "LinkaBLE Hub (beta)"),
        "repo": "name: LinkaBLE Hub (beta)\n", "readme": README.replace("@v1.2.0", "@beta").replace("linkable-hub)", "linkable-hub%23beta)").replace("add-on]", "add-on (beta)]"),
        "docs": DOCS.replace("linkable-hub)", "linkable-hub%23beta)").replace("linkable-hub`", "linkable-hub#beta`").replace("LinkaBLE Hub", "LinkaBLE Hub (beta)")}
assert run(**BETA) == [] and run(tag="v1.3.0-beta.2", branch="beta", **BETA) == []
assert "main has releases only" in run(branch="main", **BETA)[0]
# A beta is often not tagged, so people are sent to the branch; a release names its tag, never a branch.
assert "README.md: version v1.3.0-beta.2" in run(**{**BETA, "readme": BETA["readme"].replace("@beta", "@v1.3.0-beta.2")})[0]
assert "should be v1.2.0" in run(readme=README.replace("@v1.2.0", "@beta"))[0]
# The button adds what the page is about: the beta on beta, the release on main.
for key, there, back in (("readme", "%23beta", ""), ("readme", " (beta)", ""), ("docs", "%23beta", ""), ("docs", "#beta", "")):
    assert len(run(**{**BETA, key: BETA[key].replace(there, back)})) == 1, (key, there)
assert len(run(readme=README.replace("linkable-hub)", "linkable-hub%23beta)"))) == 1 and "should be empty" in run(docs=DOCS.replace("linkable-hub`", "linkable-hub#beta`"))[0]
assert run(branch="main") == []
assert "should be LinkaBLE Hub (beta)" in run(**{**BETA, "repo": "name: LinkaBLE Hub\n"})[0]
assert "not a beta of the next one" in run(**BETA, log=LOG.replace("1.2.0", "1.3.0"))[0]
assert "no section Unreleased" in run(**BETA, log=LOG.replace("## Unreleased\n", ""))[0]
assert "stay under Unreleased" in run(**BETA, log=LOG.replace("1.2.0", "1.3.0-beta.2"))[0]
for wrong in ("1.3.0-beta", "1.3.0-beta.0", "1.3.0-rc.1", "1.3", "1.3.0-beta.1.2"):
    assert "not a version" in run(header=HEADER.replace("1.2.0", wrong))[0], wrong
assert sorted(["1.3.0", "1.3.0-beta.10", "1.2.9", "1.3.0-beta.2"], key=order) == ["1.2.9", "1.3.0-beta.2", "1.3.0-beta.10", "1.3.0"]
assert "no numbered release" in run(log="# Changelog\n\n## Unreleased\n")[0]

# The app's own changelog, which Home Assistant shows with an update
with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)
    (root / "addon").mkdir()
    assert app_log_problems(root) == []      # no add-on here
    (root / "addon/config.yaml").write_text(BETA["addon"])
    assert "what is new in 1.3.0-beta.2" in app_log_problems(root)[0]
    for text, good in (("# New\n\n## 1.3.0-beta.2\n\n- A map.\n\n## 1.2.0\n- Old.\n", True), ("## 1.3.0-beta.2\n- Last.", True), ("## 1.3.0-beta.1\n- Old.\n", False),
                       ("## 1.2.0\n- Old.\n\n## 1.3.0-beta.2\n- Below.\n", False), ("## 1.3.0-beta.2\n\n## 1.2.0\n- Old.\n", False), ("## 1.3.0\n- Other.\n", False)):
        (root / "addon/CHANGELOG.md").write_text(text)
        assert (app_log_problems(root) == []) == good, text
# ... and both scripts look at it. Only with a made-up project: this one has its entry.
import subprocess  # noqa: E402

SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
with tempfile.TemporaryDirectory() as d:
    root = pathlib.Path(d)
    for path, text in (("components/fastcon/version.h", HEADER), ("CHANGELOG.md", LOG.replace("## Unreleased\n", "## Unreleased\n\n- New.\n")), ("addon/config.yaml", ADDON),
                       ("addon/lampui/__init__.py", 'FIRMWARE_SINCE = "1.2.0"\n')):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    for call in (["check_version.py"], ["set_version.py", "1.3.0-beta.1"]):
        ran = subprocess.run([sys.executable, str(SCRIPTS / call[0]), *call[1:], "--root", d], capture_output=True, text=True)
        assert ran.returncode == 1 and "addon/CHANGELOG.md: write what is new" in ran.stderr, (call, ran)
print("check_version tests: ok")
