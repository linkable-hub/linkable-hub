#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The public example key is recognized, guessable keys are named as such, and random ones pass."""
import base64
import os
import random
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "components", "bridge_link"))
import key_check as k  # noqa: E402

with open(os.path.join(ROOT, "examples", "secrets.example.yaml"), encoding="utf-8") as f:
    example = re.search(r'^bridge_link_key: "([^"]+)"', f.read(), re.M).group(1)
assert k.is_example(base64.b64decode(example)), "the key in secrets.example.yaml must be the one that is refused"
assert not k.is_example(bytes(range(32)))

for env, allowed in ((None, False), ("", False), ("0", False), ("1", True)):
    os.environ.pop(k.ALLOW_EXAMPLE_ENV, None)
    if env is not None:
        os.environ[k.ALLOW_EXAMPLE_ENV] = env
    assert k.example_allowed() is allowed, env

for raw, why in (
    (b"correct horse battery staple 123", "text"),
    (b"0123456789abcdef0123456789abcdef", "text"),
    (bytes(range(32)), "pattern"),
    (bytes(range(200, 168, -1)), "pattern"),
    (bytes(i * 7 % 256 for i in range(32)), "pattern"),
    (bytes([3, 200, 17, 99, 250, 41, 8, 133, 77, 190, 5, 222, 61, 148, 30, 255] * 2), "repeats"),
    (bytes([1, 2, 3, 200, 9, 50, 70, 130, 1, 9, 3, 70, 2, 2, 50, 200, 130, 1, 1, 9] + [3, 50, 70, 2, 9, 1] * 2), "few"),
):
    assert len(raw) == 32 and why in (k.guessable(raw) or ""), (why, k.guessable(raw))

rng = random.Random(1)
for _ in range(200000):
    assert k.guessable(rng.randbytes(32)) is None
print("link key check: ok")
