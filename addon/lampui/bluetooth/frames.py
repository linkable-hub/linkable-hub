# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""FastCon frames as bytes (docs/protocols/fastcon.md). The same bytes as components/fastcon makes: tests/addon compares them.

Where the frame lands
---------------------
Lamps don't read Bluetooth adverts. They read the raw bits on advertising channel 37, on which the adapter has laid Bluetooth's
"whitening" (a fixed stream of bits that starts with the packet). So a frame is whitened beforehand with the same stream, and the two
cancel out. That only works if we know at which byte of the packet the frame starts:

    2 header + 6 address + what stands before our data + 4 (length, type ff, company f0 ff) + our data

An ESP32 and the phone app put 3 bytes of Flags in front, so the frame starts at byte 15. The frames of this protocol are always whitened
for 15. BlueZ puts nothing in front of an advert, except that the kernel adds Flags when the adapter has only Bluetooth LE:

    PADDED      nothing in front, 3 zero bytes before the frame: byte 15. Fills all 31 bytes. Like Zoft123's on Windows.
    FLAGS       the kernel adds Flags: byte 15 without zero bytes (with them it would be 34 bytes, too long).
    BARE        nothing in front and no zero bytes: byte 12, and whitened for 12.

bluez.py tells which one fits. How BlueZ and the kernel build the advert: docs/protocols/fastcon.md, "From an ordinary Bluetooth adapter".
"""
import enum
from dataclasses import dataclass, field

COMPANY = 0xFFF0
FRAME_LEN = 24
LAMPS = range(1, 255)                      # 255 is left out on purpose
QUESTION_SPAN = 104                        # one question can name lamps this far apart
_HEADER_KEY = bytes((0x5E, 0x36, 0x7B, 0xC4))
_ADDRESS = bytes((0xC1, 0xC2, 0xC3))
_COMMAND, _REPLY = 5, 4                    # frame types
POWER_ON, _OFF = b"\x80", b"\x00"


class Placement(enum.Enum):
    """(zero bytes before the frame, byte of the packet at which the frame starts)"""
    PADDED = 3, 15
    FLAGS = 0, 15
    BARE = 0, 12


@dataclass(frozen=True)
class State:
    """What a lamp should show. Without a color, `rgb`, `white` and `warm` are left out: the lamp then only gets the power command."""
    on: bool
    brightness: int = 255                  # 1..255
    rgb: tuple | None = None               # (red, green, blue), 0..255 each
    white: bool = False                    # the white of color-and-white lamps
    warm: float | None = None              # lamps with warm and cold white: 0 = cold .. 1 = warm
    one_tone: bool = False                 # lamps with one white only: they take the brightness and nothing else

    def __post_init__(self):
        if type(self.on) is not bool or type(self.brightness) is not int or not 1 <= self.brightness <= 255:
            raise ValueError("brightness is a whole number from 1 to 255")
        if self.rgb is not None and (len(self.rgb) != 3 or not all(type(c) is int and 0 <= c <= 255 for c in self.rgb)):
            raise ValueError("rgb is three whole numbers from 0 to 255")
        if self.warm is not None and not 0 <= self.warm <= 1:
            raise ValueError("warm is a number from 0 to 1")
        if (self.rgb is not None) + bool(self.white) + (self.warm is not None) > 1:
            raise ValueError("choose one of rgb, white and warm")


@dataclass(frozen=True)
class Reply:
    """What a lamp said about itself."""
    key: bytes = field(repr=False)
    number: int
    sequence: int
    data: bytes                            # brightness 0..127 (0 = off), blue, red, green, warm, cold

    @property
    def on(self):
        return self.data[0] > 0


def check_key(key):
    if type(key) is not bytes or len(key) != 4:
        raise ValueError("a mesh key is 4 bytes")    # never say which
    return key


def check_number(number):
    if type(number) is not int or number not in LAMPS:
        raise ValueError("a lamp number is a whole number from 1 to 254")
    return number


# -- the pieces --------------------------------------------------------------------------------------------------------

def _xor(data, key):
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def _mirrored(data):
    return bytes(int(f"{b:08b}"[::-1], 2) for b in data)


def _crc(data):
    """CRC-16/X-25"""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0x8408 if crc & 1 else 0)
    return crc ^ 0xFFFF


def _whitening(length):
    """Bluetooth's whitening stream of channel 37, from the first byte of the packet: x^7 + x^4 + 1, lowest bit of a byte first."""
    register = [1, *(37 >> bit & 1 for bit in range(5, -1, -1))]
    stream = bytearray(length)
    for i in range(length * 8):
        out = register[6]
        stream[i // 8] |= out << i % 8
        register = [out, *register[:6]]
        register[4] ^= out
    return bytes(stream)


_STREAM = _whitening(15 + FRAME_LEN)


def _body(key, sequence, payload):
    """Header and payload of a command that lamps pass on to each other."""
    head = [0x80 | _COMMAND << 4, sequence, key[3]]
    return _xor(bytes((*head, sum((*head, *payload)) & 0xFF)), _HEADER_KEY) + _xor(payload, key)


# -- what can be sent --------------------------------------------------------------------------------------------------

def light_steps(state, power=True):
    """The data of the commands for this state, in order.

    Lamps that are off ignore a color: they need the power command first (found by scross01). It resets a lamp that is on, so leave it
    out then (power=False)."""
    if not state.on:
        return [_OFF]
    head = 0x80 | max(1, (state.brightness * 127 * 2 + 255) // 510)      # rounded
    if state.one_tone:
        return [bytes((head,))]
    if state.rgb is not None and any(state.rgb):
        red, green, blue = state.rgb
        look = bytes((head, blue, red, green, 0, 0))
    elif state.warm is not None:
        warm = int(255 * state.warm + 0.5)
        look = bytes((head, 0, 0, 0, warm, 255 - warm))
    elif state.white:
        look = bytes((head, 0, 0, 0, 127, 127))
    elif state.rgb is not None:                                          # black: the white of color lamps, as the bridges do
        look = bytes((head, 85, 85, 85, 0, 0))
    else:
        return [POWER_ON]
    return [POWER_ON, look] if power else [look]


def light_frame(key, number, sequence, data):
    """One step of light_steps() for one lamp."""
    check_key(key), check_number(number)
    if len(data) not in (1, 6):
        raise ValueError("not a light command")
    payload = bytes(((len(data) + 1) << 4 | 2, number, *data)).ljust(12, b"\0")
    body = _mirrored(_ADDRESS[::-1]) + _body(key, sequence, payload)
    # The CRC counts the address and the body as they stand here.
    return _mirrored(b"\x71\x0f\x55") + body + _crc(body).to_bytes(2, "little")


def question_frame(key, numbers, sequence):
    """Asks these lamps for their state. They have to be less than QUESTION_SPAN apart."""
    check_key(key)
    numbers = sorted({check_number(n) for n in numbers})
    if not numbers or numbers[-1] - numbers[0] >= QUESTION_SPAN:
        raise ValueError("no lamps, or too far apart")
    chosen = sum(1 << n - numbers[0] for n in numbers)
    payload = bytes((0, 0x40, 0, 0, numbers[0])) + chosen.to_bytes(QUESTION_SPAN // 8, "little")
    return b"\xa5\x5a" + _body(key, sequence, payload)


def place(frame, placement):
    """The data after the company number: the frame whitened for where it lands."""
    zeros, start = placement.value
    return bytes(zeros) + _xor(frame, _STREAM[start:start + FRAME_LEN])


# -- what can be heard -------------------------------------------------------------------------------------------------

def read_reply(data, keys):
    """The state reply in the data after company number 0xFFF0, or None. Replies are not whitened: a scanner sees them as they are."""
    if len(data) != FRAME_LEN or data[:2] != b"\xa5\x5a":
        return None
    first, sequence, check, total = _xor(data[2:6], _HEADER_KEY)
    if first >> 4 & 7 != _REPLY or first & 0x0F:
        return None
    for key in keys:
        payload = _xor(data[6:], key)
        if (first + sequence + check + sum(payload)) & 0xFF != total:
            continue
        number, group, what = payload[:3]
        if number in LAMPS and group < 64 and what == 0x60 and payload[3] < 128:      # 6 bytes of kind 0, the state
            return Reply(key, number, sequence, payload[3:9])
    return None
