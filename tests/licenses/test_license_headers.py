#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests for scripts/license_headers.py."""
import contextlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
from license_headers import BOTH, OURS, credits_table, main, rewrite  # noqa: E402

# REUSE-IgnoreStart
CHRIS = "// Copyright (c) 2026 Chris Valentino\n"
DENNIS = "// Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)\n"
ZOFT = "// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)\n"
MAX = "// Copyright (c) 2026 MajorMaxdom\n"
CODE = "#pragma once\n// License: MIT is only a word here\nint x;\n"


def tag(license, mark="// "):
    return f"{mark}SPDX-License-Identifier: {license}\n"


def check(path, text, want, notes=0, credited=None):
    new, found = rewrite(path, text, credited)
    assert new == want, (path, new)
    assert len(found) == notes, found
    assert rewrite(path, new, credited)[0] == new, "a second run must change nothing"


# who wrote it decides the license; copyright lines keep their text and order
check("components/a.h", tag("MIT") + CHRIS + CODE, tag(OURS) + CHRIS + CODE)
check("components/a.h", tag("MIT") + ZOFT + MAX + CHRIS + CODE, tag(OURS) + ZOFT + MAX + CHRIS + CODE)
# the names are written out here, so that dropping one from the script is noticed
for name in ("Dennis George", "brett-todd", "scross01", "christian881980-cpu"):
    older = f"// Copyright (c) 2025 {name}\n"
    check("components/a.h", tag("MIT") + older + ZOFT + CHRIS + CODE, tag(BOTH) + older + ZOFT + CHRIS + CODE)
# someone else's MIT code keeps MIT, also when the script doesn't know the name; only Zoft123 agreed to the change
for who in ("2026 New Person", "2024-2026 New Person", "2026 Zoft1234", "2026 Zoft123, New Person", "2026 MajorMaxdom"):
    new = f"// Copyright (c) {who} (other-project, MIT)\n"
    check("components/a.h", tag("MIT") + new + CODE, tag(BOTH) + new + CODE)
    check("components/a.h", tag("MIT") + ZOFT + new + CHRIS + CODE, tag(BOTH) + ZOFT + new + CHRIS + CODE)
for new in ("// Copyright 2026 New Person (other-project, MIT)\n", "// SPDX-FileCopyrightText: 2026 New Person (x, MIT)\n",
            "// Copyright (c) New Person 2026 (x, MIT)\n", "// Copyright (c) 2026 New Person (x, MIT License): one table\n"):
    check("components/a.h", tag("MIT") + new + CODE, tag(BOTH) + new + CODE)
check("components/a.h", tag("MIT") + "// Copyright (c) 2026 New Person\n", tag(OURS) + "// Copyright (c) 2026 New Person\n")
# an older author's line merged in later, and a wrong tag, are both put right
check("components/a.h", tag(OURS) + DENNIS + CODE, tag(BOTH) + DENNIS + CODE)
check("components/a.h", tag(BOTH) + CHRIS + CODE, tag(OURS) + CHRIS + CODE)
check("components/a.h", tag("MIT AND GPL-3.0-or-later") + DENNIS + CODE, tag(BOTH) + DENNIS + CODE)
# the lines that point to the license texts
check("components/a.h", tag("MIT") + CHRIS + "// License: LICENSE (MIT). Provenance: CREDITS.md.\n" + CODE,
      tag(OURS) + CHRIS + f"// License: LICENSE ({OURS}). Provenance: CREDITS.md.\n" + CODE)
check("components/a.h", tag("MIT") + ZOFT + "// License: MIT (components/fastcon/LICENSE).\n" + CODE,
      tag(OURS) + ZOFT + f"// License: LICENSE ({OURS}). MIT notices: components/fastcon/LICENSE.\n" + CODE)
check("components/a.h", tag("MIT") + ZOFT + "// Full notices: components/fastcon/LICENSE. Provenance: CREDITS.md.\n",
      tag(OURS) + ZOFT + "// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.\n")
# other comment styles, a tag after the copyright lines, Windows line ends, no line end
check("scripts/a.py", "#!/usr/bin/env python3\n# SPDX-FileCopyrightText: 2026 Zoft123\n" + tag("MIT", "# "),
      "#!/usr/bin/env python3\n# SPDX-FileCopyrightText: 2026 Zoft123\n" + tag(OURS, "# "))
check("C.md", "<!--\nSPDX-FileCopyrightText: 2026 A\n" + tag("MIT", "") + "-->\n",
      "<!--\nSPDX-FileCopyrightText: 2026 A\n" + tag(OURS, "") + "-->\n")
check("a.h", (tag("MIT") + CHRIS).replace("\n", "\r\n"), (tag(OURS) + CHRIS).replace("\n", "\r\n"))
check("a.h", CHRIS + tag("MIT")[:-1], CHRIS + tag(OURS)[:-1])
# HTML and CSS
for start, end in (("<!-- ", " -->"), ("/* ", " */"), ("/* ", ""), (" * ", ""), ("   ", " */")):
    for old, name, want in (("MIT", "Chris Valentino", OURS), ("MIT", "New Person (x, MIT)", BOTH)):
        rest = f"{end}\n{start}Copyright (c) 2026 {name}{end}\nbody\n"
        check("a", f"{start}SPDX-License-Identifier: {old}{rest}", f"{start}SPDX-License-Identifier: {want}{rest}")
# a tag the script can't read is reported, not skipped
for line in ("; SPDX-License-Identifier: MIT", "// SPDX-License-Identifier:MIT", "// spdx-license-identifier: MIT",
             "<p>SPDX-License-Identifier: MIT</p>"):
    check("a", line + "\n" + CHRIS, line + "\n" + CHRIS, notes=1)
# merge conflicts in the header
for text in ("<<<<<<< HEAD\n" + tag("MIT") + "=======\n" + tag(OURS) + ">>>>>>> main\n" + CHRIS,
             tag("MIT") + "<<<<<<< HEAD\n" + CHRIS, tag("MIT") + CHRIS + ">>>>>>> main\n"):
    check("a.h", text, text, notes=1)
# only the first 12 lines are the header
check("a.h", "//\n" * 10 + CHRIS + tag("MIT"), "//\n" * 10 + CHRIS + tag(OURS))
check("a.h", "//\n" * 11 + CHRIS + tag("MIT"), "//\n" * 11 + CHRIS + tag("MIT"))
# not touched: MIT on purpose, no tag, a tag further down, another license, two tags
for path in ("examples/a.yaml", "templates/protocol/template.h", "LICENSES/MIT.txt", "components/fastcon/LICENSE"):
    check(path, tag("MIT") + CHRIS, tag("MIT") + CHRIS)
check("a.h", CHRIS + CODE, CHRIS + CODE)
check("a.py", "x\n" * 20 + tag("MIT", "# "), "x\n" * 20 + tag("MIT", "# "))
check("a.h", tag("Apache-2.0") + CHRIS, tag("Apache-2.0") + CHRIS, notes=1)
check("a.h", tag("MIT") + tag("MIT") + CHRIS, tag("MIT") + tag("MIT") + CHRIS, notes=1)
check("a.h", tag("MIT"), tag(OURS), notes=1)
# header and CREDITS.md disagree: a note, and MIT stays in the tag if either one names an older author
check("a.h", tag("MIT") + CHRIS, tag(BOTH) + CHRIS, notes=1, credited={"Dennis George"})
check("a.h", tag("MIT") + DENNIS, tag(BOTH) + DENNIS, notes=1, credited=set())
check("a.h", tag("MIT") + DENNIS, tag(BOTH) + DENNIS, credited={"Dennis George"})

TABLE = """| File | Origin |
|---|---|
| `a.h`, `a.cpp` | Dennis George, extended by me |
| `tests/fastcon/b_test.cpp`, `c_test.cpp`, most of `stub/` | Zoft123 |
| Feature | Me | brett-todd wrote `a.h` |
"""
assert credits_table(TABLE, {"components/fastcon/a.h", "tests/fastcon/b_test.cpp", "tests/fastcon/c_test.cpp"}) == {
    "components/fastcon/a.h": {"Dennis George"}, "tests/fastcon/b_test.cpp": {"Zoft123"},
    "tests/fastcon/c_test.cpp": {"Zoft123"}}


def run(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        return main(list(args)), out.getvalue()


# the whole script: without --write it only reports; with it, a second run finds nothing
cache = pathlib.Path(os.environ.get("XDG_CACHE_HOME") or pathlib.Path.home() / ".cache")
cache.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(dir=cache) as d:
    subprocess.run(["git", "init", "-q", d], check=True)
    f = pathlib.Path(d) / "a.h"
    f.write_text(tag("MIT") + CHRIS + CODE)
    (pathlib.Path(d) / "logo.png").write_bytes(b"\x89PNG\xff\xfe")
    code, out = run("--root", d)
    assert code == 1 and "a.h" in out and f.read_text() == tag("MIT") + CHRIS + CODE
    assert run("--root", d, "--write")[0] == 0 and f.read_text() == tag(OURS) + CHRIS + CODE
    assert run("--root", d) == (0, "")
    # the license texts and symlinks are left alone
    root = pathlib.Path(d)
    (root / "LICENSES").mkdir()
    (root / "LICENSES" / "MIT.txt").write_text(tag("MIT") + CHRIS)
    outside = root / ".git" / "outside.h"   # git doesn't list it, so only the link leads there
    outside.write_text(tag("MIT") + CHRIS)
    (root / "link.h").symlink_to(outside)
    assert run("--root", d, "--write") == (0, "")
    assert outside.read_text() == (root / "LICENSES" / "MIT.txt").read_text() == tag("MIT") + CHRIS
    # anything to check gives exit code 1, with and without --write, also when nothing would change
    for bad in (tag(OURS) + tag(OURS) + CHRIS, tag(OURS) + CHRIS + "<<<<<<< HEAD\n", tag("Apache-2.0") + CHRIS,
                "; " + tag(OURS, "") + CHRIS, tag(OURS)):
        f.write_text(bad)
        for args in ((), ("--write",)):
            code, out = run("--root", d, *args)
            assert code == 1 and "please check: a.h" in out and f.read_text() == bad, (bad, args, out)
print("license header tests passed")
# REUSE-IgnoreEnd
