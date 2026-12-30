# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Link keys that are no secret. No ESPHome imports, so tests/bridge_link can run it. Texts never contain the key."""
import base64
import os

# The placeholder of examples/secrets.example.yaml. Public, so anyone could use a link with it.
EXAMPLE_LINK_KEY = "ZmFrZS1saW5rLWtleS1mYWtlLWxpbmsta2V5LWZha2U="
# Set to 1 only to check or build the examples as they are (CI does); never for a bridge you use.
ALLOW_EXAMPLE_ENV = "LINKABLE_HUB_ALLOW_EXAMPLE_KEY"

MAKE_ONE = "Make one with `openssl rand -base64 32` and put it on both bridges."


def is_example(raw):
    return raw == base64.b64decode(EXAMPLE_LINK_KEY)


def example_allowed():
    return os.environ.get(ALLOW_EXAMPLE_ENV) == "1"


def guessable(raw):
    """Why these 32 bytes don't look random, or None. Random bytes practically never match any of these."""
    if all(32 <= b < 127 for b in raw):
        return "it is made of text"
    if len({(b - a) % 256 for a, b in zip(raw, raw[1:])}) <= 4:
        return "its bytes follow a pattern"
    if any(raw[n:] == raw[:-n] for n in range(1, len(raw) // 2 + 1)):
        return "it repeats itself"
    if len(set(raw)) < 16:
        return "it uses few different bytes"
    return None
