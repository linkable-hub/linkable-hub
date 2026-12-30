# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""mesh_key accepts exactly 8 hex digits. Runs validate_hex_bytes alone, without ESPHome installed."""
import ast
import os
import pathlib
import types


class Invalid(Exception):
    pass


source = (pathlib.Path(__file__).parents[2] / "components/fastcon/fastcon_controller.py").read_text()
function = next(n for n in ast.parse(source).body if getattr(n, "name", "") == "validate_hex_bytes")
space = {"cv": types.SimpleNamespace(Invalid=Invalid), "os": os}
exec(compile(ast.Module([function], []), "fastcon_controller.py", "exec"), space)
validate = space["validate_hex_bytes"]

assert validate("1234abCD") == "1234abcd"
assert validate("12 34 ab cd") == "1234abcd"
os.environ.pop("LINKABLE_HUB_ALLOW_EXAMPLE_KEY", None)
for bad in ("00000000", "00 00 00 00", "0x1234ab", "-1234567", "+1234567", "1_234567", "1234567", "123456789", "1234567g", "", "\uff11" * 8, 12345678):
    try:
        validate(bad)
    except Invalid:
        continue
    raise SystemExit(f"accepted a mesh key that is not 8 hex digits or the placeholder: {bad!r}")
os.environ["LINKABLE_HUB_ALLOW_EXAMPLE_KEY"] = "1"
assert validate("00000000") == "00000000"
print("mesh_key: ALL OK")
