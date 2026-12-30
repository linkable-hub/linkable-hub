# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""FastCon lamps with the Bluetooth adapter of this computer: no ESP32 and no phone.

Thanks to Zoft123 (https://github.com/Zoft123), who showed first that an ordinary PC adapter can do this and shared the findings:
an advert of company 0xFFF0 works when three zero bytes stand before the 24-byte frame; the last two bytes of a lamp's
state are warm and cold white; passive scanning, also Home Assistant's own, is enough to hear the replies.
None of Zoft123's code is in here.

    frames.py    the bytes: commands, questions and replies. No input or output.
    bluez.py     the adapter: sends an advert and listens, through BlueZ on D-Bus.
    radio.py     what waits to be sent, and which goes next. Use this one: Radio(BlueZ()).
    __main__.py  python3 -m lampui.bluetooth: tries one lamp.

frames.py and radio.py know nothing of BlueZ, so another way to send needs only a class like the one in bluez.py.
This package knows single lamps, by number. It has no way to send to all lamps, to pair, or to change what a lamp stores.
"""
from .frames import Reply, State
from .radio import Radio

__all__ = ["Radio", "Reply", "State"]
