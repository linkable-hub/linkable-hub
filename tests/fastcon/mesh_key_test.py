# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""mesh_key accepts exactly 8 hex digits. No key is fine, its number alone is not.

Runs the two functions alone, without ESPHome installed."""
import ast
import os
import pathlib
import types


class Invalid(Exception):
    def __init__(self, message, path=None):
        super().__init__(message)


source = (pathlib.Path(__file__).parents[2] / "components/fastcon/fastcon_controller.py").read_text()
functions = [n for n in ast.parse(source).body if getattr(n, "name", "") in ("validate_hex_bytes", "_key_number")]
space = {"cv": types.SimpleNamespace(Invalid=Invalid), "os": os, "CONF_MESH_KEY": "mesh_key", "CONF_MESH_KEY_KVNO": "mesh_key_kvno"}
exec(compile(ast.Module(functions, []), "fastcon_controller.py", "exec"), space)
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
try:
    validate("00000000")
except Invalid as e:
    assert "If you have no key yet, leave the mesh_key line out" in str(e)
for fine in ({}, {"mesh_key": "1234abcd"}, {"mesh_key": "1234abcd", "mesh_key_kvno": 2}):
    assert space["_key_number"](fine) == fine
try:
    space["_key_number"]({"mesh_key_kvno": 2})
except Invalid as e:
    assert str(e) == "mesh_key_kvno is the number of mesh_key: leave it out too if you have no key yet"
else:
    raise SystemExit("accepted mesh_key_kvno without mesh_key")
os.environ["LINKABLE_HUB_ALLOW_EXAMPLE_KEY"] = "1"
assert validate("00000000") == "00000000"
print("mesh_key: ALL OK")
