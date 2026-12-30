# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tries one lamp with this computer's Bluetooth adapter, and tells whether the lamp answered.

    python3 -m lampui.bluetooth 5 on --color ff8000
    python3 -m lampui.bluetooth 5 ask

It asks for the mesh key (8 hex digits) without showing it. In a script, give it on standard input. It is not taken from the command
line, where other programs could read it."""
import argparse
import asyncio
import getpass
import re
import sys

from . import frames
from .radio import LinkError, Radio


def arguments(argv):
    parser = argparse.ArgumentParser(prog="python3 -m lampui.bluetooth", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lamp", type=int, help="the lamp's number, 1 to 254")
    parser.add_argument("do", choices=("on", "off", "ask"))
    parser.add_argument("--brightness", type=int, help="1 to 255, together with one of the next four")
    look = parser.add_mutually_exclusive_group()
    look.add_argument("--color", help="as in web pages: ff8000 is orange")
    look.add_argument("--white", action="store_true", help="for color-and-white lamps")
    look.add_argument("--warm", type=float, help="for lamps with warm and cold white: 0 (cold) to 1 (warm)")
    look.add_argument("--one-tone", action="store_true", help="for lamps with one white and no color")
    parser.add_argument("--adapter", help="for example hci1 (default: the first that is on)")
    parser.add_argument("--placement", choices=[p.name.lower() for p in frames.Placement],
                        help="where the frame stands in the advert (default: what fits the adapter; see bluetooth/bluez.py)")
    args = parser.parse_args(argv)
    try:
        frames.check_number(args.lamp)
        if args.color is not None and not re.fullmatch(r"#?[0-9a-fA-F]{6}", args.color):
            raise ValueError("a color is 6 hex digits")
        if args.brightness is not None and not (args.color or args.white or args.warm is not None or args.one_tone):
            raise ValueError("--brightness needs --color, --white, --warm or --one-tone")
        rgb = tuple(bytes.fromhex(args.color.lstrip("#"))) if args.color else None
        level = 255 if args.brightness is None else args.brightness
        args.state = None if args.do == "ask" else frames.State(args.do == "on", level, rgb, args.white, args.warm, args.one_tone)
    except ValueError as err:
        parser.error(str(err))
    return args


def read_key():
    text = getpass.getpass("Mesh key: ") if sys.stdin.isatty() else sys.stdin.readline()
    if not re.fullmatch(r"[0-9a-fA-F]{8}", text.strip()):
        sys.exit("A mesh key is 8 hex digits.")
    return bytes.fromhex(text.strip())


async def try_lamp(radio, key, args):
    """Returns the exit code: 0 the lamp answered, 1 no answer, 2 Bluetooth does not work."""
    link = radio.link
    try:
        if not await radio.available():
            print(radio.problem)
            return 2
        print(f"Adapter {link.adapter}, place in the advert: {', '.join(p.name.lower() for p in link.placements)}")
        if args.state:
            radio.send_light(key, args.lamp, args.state)
        reply = (await radio.ask(key, [args.lamp]))[args.lamp]
        if radio.problem:
            print(radio.problem)
            return 2
        print("Sent to lamp", args.lamp)
        if reply is None and radio.deaf:
            print("An answer could not be heard:", radio.deaf)
            return 2
        if reply is None:
            print("No answer heard. Look at the lamp: it may have done it all the same.")
            return 1
        level, blue, red, green, warm, cold = reply.data
        print(f"The lamp answered: {'on' if level else 'off'}, brightness {level} of 127, red {red}, green {green}, blue {blue}, "
              f"warm {warm}, cold {cold}")
        return 0
    finally:
        await radio.stop()


def main(argv=None):
    args = arguments(argv)
    try:
        from .bluez import BlueZ
    except ImportError:
        sys.exit("dbus-fast is missing: pip install -r requirements.txt")
    key = read_key()
    placement = frames.Placement[args.placement.upper()] if args.placement else None

    async def run():
        return await try_lamp(Radio(BlueZ(args.adapter, placement)), key, args)
    try:
        return asyncio.run(run())
    except LinkError as err:
        sys.exit(str(err))


if __name__ == "__main__":
    sys.exit(main())
