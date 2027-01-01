# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Reads what a firmware file (firmware.ota.bin) says about itself, before any of it goes to a bridge.

The layout is the one of ESP-IDF: a header of 24 bytes, then segments, each with its address and length in front. The first segment starts with
esp_app_desc_t, where ESPHome puts the name of the node as the name of the project. The file holds the keys of the lamps and of the Wi-Fi: nothing
here logs or keeps any of it, and no message has more of it than the names and versions below.
"""
import hashlib
import re
import struct
from dataclasses import dataclass
from datetime import datetime

from . import order, version

MAX_BYTES = 8 * 1024 * 1024              # no ESP32 has room for more, and Home Assistant's way to an add-on takes 16 MB
MAGIC, APP_MAGIC = 0xE9, 0xABCD5432
HEADER, SEGMENT, ABOUT = 24, 8, 32       # bytes; ABOUT: where esp_app_desc_t starts
TABLE, TABLE_MAGIC = 0x8000, b"\xaa\x50"         # where a whole flash has its partition table
CHIPS = {0: "ESP32", 2: "ESP32-S2", 5: "ESP32-C3", 9: "ESP32-S3", 12: "ESP32-C2", 13: "ESP32-C6", 16: "ESP32-H2", 18: "ESP32-P4", 20: "ESP32-C61", 23: "ESP32-C5"}
FACTORY = "This is the factory file, which is only for the USB cable. Choose the OTA file: firmware.ota.bin."
NO_FIRMWARE = "This is not firmware for an ESP32 bridge. Choose the file firmware.ota.bin."
CUT = "This file is not complete. Download it again."


class BadImage(Exception):
    """The text is shown to the user."""


@dataclass(frozen=True)
class About:
    node: str                # the name of the bridge in ESPHome
    chip: str
    version: str | None      # of LinkaBLE Hub's firmware
    esphome: str | None
    built: int | None        # ms, as in the bridge's sw_version in Home Assistant
    size: int


def read(data):
    """About, or BadImage."""
    if len(data) > MAX_BYTES:
        raise BadImage(f"This file is too large for a bridge. At most {MAX_BYTES // 1024 // 1024} MB.")
    if not data:
        raise BadImage("This file is empty.")
    described = len(data) >= ABOUT + 256 and struct.unpack_from("<I", data, ABOUT)[0] == APP_MAGIC
    if not described and data[TABLE:TABLE + 2] == TABLE_MAGIC:
        raise BadImage(FACTORY)
    if data[0] != MAGIC:
        raise BadImage(NO_FIRMWARE)
    if len(data) < ABOUT + 256:
        raise BadImage(CUT)
    if not described:                    # a boot loader begins like an app
        raise BadImage(NO_FIRMWARE)
    chip = CHIPS.get(struct.unpack_from("<H", data, 12)[0])
    if chip is None:
        raise BadImage("The add-on does not know the chip that this file is for.")
    _whole(data)
    node = _text(data[ABOUT + 48:ABOUT + 80])
    if not node or not re.fullmatch(r"[A-Za-z0-9_-]{1,31}", node):
        raise BadImage("This file does not say which bridge it is for.")
    found = re.search(rb"ESPHome version (\d{4}\.\d{1,2}\.\d{1,2}[0-9a-z.-]{0,16}) compiled on", data)
    esphome = found[1].decode() if found else _text(data[ABOUT + 16:ABOUT + 48])
    esphome = esphome if esphome and re.fullmatch(r"\d{4}\.\d{1,2}\.\d{1,2}[0-9a-z.-]{0,16}", esphome) else None
    return About(node, chip, _ours(data, {esphome, _text(data[ABOUT + 112:ABOUT + 144]).lstrip("v")}), esphome, _built(data), len(data))


def _text(raw):
    return raw.split(b"\0")[0].decode("ascii", "replace")


def _whole(data):
    """Follows the segments to the end. After it: filling up to 16 bytes with a checksum, and the SHA-256 of all before it. A signature may follow."""
    at = HEADER
    for _ in range(data[1]):
        if at + SEGMENT > len(data):
            raise BadImage(CUT)
        at += SEGMENT + struct.unpack_from("<I", data, at + 4)[0]
        if at > len(data):
            raise BadImage(CUT)
    end = (at // 16 + 1) * 16
    hashed = data[23] == 1
    if end + 32 * hashed > len(data):
        raise BadImage(CUT)
    if hashed and hashlib.sha256(data[:end]).digest() != data[end:end + 32]:
        raise BadImage("This file is damaged. Download it again.")


def _ours(data, others):
    """The version of linkable_firmware is a text of its own in the image, without a name next to it. others: such texts that are something else.
    Any doubt: None."""
    found = {m[1].decode() for m in re.finditer(rb"(?<=\0)(\d{1,4}\.\d{1,4}\.\d{1,4}(?:-beta\.[1-9]\d{0,3})?)(?=\0)", data)} - others
    found = {v for v in found if order(v)}
    betas = {v for v in found if "-beta." in v}
    found = betas or found & {version()} or found            # no other part of ESPHome has such a name for its betas
    return found.pop() if len(found) == 1 else None


def _built(data):
    """ESPHome's text with the build time. Anything may stand right before it, also digits. Two different ones: None, because the wrong one would say
    that the bridge came back with other firmware."""
    found = set(re.findall(rb"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4})(?=\0)", data))
    try:
        return int(datetime.strptime(found.pop().decode(), "%Y-%m-%d %H:%M:%S %z").timestamp() * 1000) if len(found) == 1 else None
    except ValueError:
        return None
