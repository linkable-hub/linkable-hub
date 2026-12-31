# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The user's own picture of the property, for the network map. It is private: it stays in the add-on's folder, and is never in a log or an export.

The page makes a new JPEG of what the user chose, so that nothing but the picture is left. Only that is read here, and the parts for a place, a camera's
name, a small preview, a comment and so on are dropped once more, also if somebody sends a file without the page. What is in the picture's own parts (its
tables and its packed data) is not checked: somebody who wants to hide bytes there can. The add-on never reads them, and gives them only to the page.
"""
import hashlib
import logging
import os
import pathlib
import re

LOG = logging.getLogger("lampui.picture")
MAX_BYTES = 4_000_000
MAX_SIDE = 4096
TABLES, FRAMES, SCAN, END = (0xC4, 0xDB, 0xDD), (0xC0, 0xC1, 0xC2), 0xDA, 0xD9
BESIDE = (*range(0xE0, 0xF0), 0xFE)         # EXIF, XMP, color profiles, comments and so on
NEXT = re.compile(rb"\xff[^\x00\xd0-\xd7]")  # where the packed picture data ends


class BadPicture(ValueError):
    """The text is shown to the user."""


def _need(good):
    if not good:
        raise BadPicture("This is not a picture that the add-on can use.")


def clean(data):
    """(the picture without anything beside it, its width, its height)"""
    if len(data) > MAX_BYTES:
        raise BadPicture("This picture is too large.")
    _need(data[:2] == b"\xff\xd8")
    kept, at, size, scans = [b"\xff\xd8"], 2, None, 0
    while True:
        _need(data[at:at + 1] == b"\xff")
        while data[at:at + 1] == b"\xff":
            at += 1
        _need(at < len(data))
        kind = data[at]
        if kind == END:
            _need(size and scans)
            return b"".join([*kept, b"\xff\xd9"]), *size           # what comes after the end is dropped, too
        length = int.from_bytes(data[at + 1:at + 3])
        end = at + 1 + length
        _need(length >= 2 and end <= len(data))
        part = b"\xff" + data[at:end]
        if kind in FRAMES:
            _need(size is None and length >= 8)
            size = int.from_bytes(part[7:9]), int.from_bytes(part[5:7])
            _need(all(0 < side <= MAX_SIDE for side in size))
        elif kind == SCAN:
            _need(size)
            scans += 1
            more = NEXT.search(data, end)
            _need(more)
            part, end = part + data[end:more.start()], more.start()
        else:
            _need(kind in TABLES or kind in BESIDE)
        if kind not in BESIDE:
            kept.append(part)
        at = end


class Picture:
    def __init__(self, path=None):
        """path None: keep it in memory only."""
        self.path, self.data, self.about = pathlib.Path(path) if path else None, None, None
        if self.path:
            try:
                self._new().unlink(missing_ok=True)      # it was stopped while it wrote this
                if self.path.exists() and self.path.stat().st_size <= MAX_BYTES:
                    self._take(self.path.read_bytes())
            except (OSError, BadPicture) as err:
                LOG.warning("the saved picture cannot be read: %s", type(err).__name__)

    def _new(self):
        return self.path.with_suffix(".new")

    def _take(self, data):
        self._put(*clean(data))

    def _put(self, found, width, height):
        self.data, self.about = found, {"rev": hashlib.sha256(found).hexdigest()[:16], "width": width, "height": height}

    def save(self, found, width, height):
        """What clean() returned. Raises OSError if it cannot be written; then the picture before stays."""
        if self.path:
            new = self._new()
            new.unlink(missing_ok=True)
            try:
                with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                    file.write(found)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(new, self.path)
            except OSError:
                new.unlink(missing_ok=True)
                raise
        self._put(found, width, height)

    def remove(self):
        if self.path:
            self._new().unlink(missing_ok=True)
            self.path.unlink(missing_ok=True)
        self.data = self.about = None
