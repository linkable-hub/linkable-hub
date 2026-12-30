# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The secrets that the add-on knows, for the support bundle. It is written from fixed words and numbers (support.py), so none can be in it. Two things
are left to do here: a name of a lamp or bridge, if the user wants names, is used only if it holds nothing private (name()), and before a file goes
out, a plain search makes sure that no secret is in it (inside()). Nothing is repaired: a file with a hit is not made at all.
"""
import re
import unicodedata

LEFT_OUT = "(name left out)"
MAX_NAME = 64
# In a name: addresses, keys, links, email. Too eager for other text, but a name that is left out by mistake does no harm.
PRIVATE = re.compile(r"(?:[0-9a-f]{2}[:. _-]){3,}[0-9a-f]{2}|\d{1,3}(?:[._-]\d{1,3}){3}|::|(?:[0-9a-f]{1,4}:){3}|(?=[a-f]*\d)[0-9a-f]{8}|"
                     r"@|//|\bwww\.|\.(?:local|lan|home|internal|arpa)\b|(?<!\S)(?=\S*\d)\S{24}", re.I)


def tidy(text):
    """One line, and one way to write each character: no invisible ones between two letters, no wide digits."""
    text = " ".join(unicodedata.normalize("NFKC", text).split())
    return "".join(c for c in text if unicodedata.category(c)[0] != "C")


def flat(text):
    """Letters and digits only, so that "9F:3A", "0x9f, 0x3a" and "9f 3a" are the same."""
    return "".join(c for c in tidy(text).casefold().replace("0x", "") if c.isalnum())


class Known:
    def __init__(self, keys=(), words=(), networks=()):
        """keys: bytes of mesh keys and Bluetooth addresses. words: tokens, IDs, IP addresses. networks: names of the Wi-Fi."""
        ways, self._flat = {w.casefold() for w in words if len(w) >= 4}, {flat(w) for w in (*words, *networks)}
        for raw in keys:
            if len(raw) >= 4 and any(raw):
                for some in (raw, raw[::-1]):
                    ways |= {some.hex(sep) if sep else some.hex() for sep in ("", ":", "-", " ")}
                    self._flat.add(some.hex())
                if len(raw) == 6:                # the end of an address is often a part of a bridge's name
                    self._flat.add(raw[3:].hex())
        self.ways = sorted(ways)
        self._names = {}

    def inside(self, text):
        """Whether one of them is in this text."""
        text = text.casefold()
        return any(way in text for way in self.ways)

    def name(self, text):
        """The name as it goes into the file. All of it is looked at before it is cut."""
        if text not in self._names:
            clean, bare = tidy(text), flat(text)
            private = len(text) > 1000 or PRIVATE.search(clean) or any(w == bare or len(w) >= 4 and w in bare for w in self._flat if w)
            self._names[text] = LEFT_OUT if private else f'"{clean[:MAX_NAME]}"'
        return self._names[text]
