# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Plays Home Assistant for scripts/check_adoption.sh: adoption.py <program> <folder> <config>. The window is 6 seconds there."""
import asyncio
import base64
import logging
import os
import pathlib
import re
import subprocess
import sys

from aioesphomeapi import APIClient, APIConnectionError, UserServiceArgType as Arg

logging.disable(logging.CRITICAL)   # refused connections are expected here
PROGRAM, FOLDER, CONFIG = sys.argv[1], pathlib.Path(sys.argv[2]), sys.argv[3]
AWAY, LOG = FOLDER / "away", FOLDER / "log.txt"
KEY = base64.b64encode(bytes(range(1, 33))).decode()
WINDOW = 6


class Bridge:
    def __enter__(self):
        self.log = LOG.open("w")
        self.process = subprocess.Popen([PROGRAM], cwd=FOLDER, stdout=self.log, stderr=subprocess.STDOUT,
                                        env={**os.environ, "LD_PRELOAD": str(FOLDER / "clock.so")})
        return self

    def __exit__(self, *_):
        self.process.kill()
        self.process.wait()
        self.log.close()


async def connects(key, then=None):
    """Whether the bridge answers somebody with this key, or with none."""
    client = APIClient("127.0.0.1", 16053, None, noise_psk=key)
    try:
        await asyncio.wait_for(client.connect(login=True), 5)
        await client.device_info()
        if then:
            await then(client)
        return True
    except (APIConnectionError, asyncio.TimeoutError, OSError):
        return False
    finally:
        try:
            await client.disconnect(force=True)
        except (APIConnectionError, OSError):
            pass


VALUES = {Arg.BOOL: True, Arg.INT: 1, Arg.STRING: "x", Arg.INT_ARRAY: [1]}


async def use_all(client):
    """Calls every action for keys, lamp slots and pairing, and the select. Returns the answer with the keys, what there was and what was done."""
    entities, services = await client.list_entities_services()
    before = len(LOG.read_text())
    for s in services:
        if s.name != "fastcon_get_keys":
            await client.execute_service(s, {a.name: VALUES[a.type] for a in s.args})
    client.select_command(next(e for e in entities if type(e).__name__ == "SelectInfo").key, "Ask first")
    answer = await client.execute_service(next(s for s in services if s.name == "fastcon_get_keys"), {}, return_response=True, timeout=5)
    await asyncio.sleep(0.5)
    done = set(re.findall(r"DID (\w+)", LOG.read_text()[before:]))
    return answer, {s.name for s in services} - {"fastcon_get_keys"} | {"select"}, done


async def refused(client):
    answer, _, done = await use_all(client)
    check(not answer.success and b"1a2b3c4d" not in answer.response_data and "no encryption key" in answer.error_message, "it doesn't tell the lamps' key")
    check(not done, f"no change of keys, lamp slots or pairing {sorted(done) or ''}")


async def works(client):
    answer, there, done = await use_all(client)
    check(answer.success and b"1a2b3c4d" in answer.response_data, "it tells the lamps' key")
    check(len(there) > 12 and done == there, f"all {len(there)} ways to change keys, lamp slots and pairing work {sorted(there - done) or ''}")


async def soon(key):
    for _ in range(20):
        if await connects(key):
            return True
        await asyncio.sleep(0.2)
    return False


def check(ok, what):
    print("ok" if ok else "FAILED", "-", what)
    if not ok:
        print(LOG.read_text(errors="replace")[-3000:])
        sys.exit(1)


async def main():
    if CONFIG != "ready-made":
        key = KEY if CONFIG == "own-key" else None
        with Bridge():
            check(await soon(key), "it answers")
            check(await connects(key, works), "and the connection stays")
        return
    with Bridge():
        check(await soon(None), "a new bridge lets anybody in")
        await asyncio.sleep(WINDOW + 1)
        check(not await connects(None), "not added in time: it closes")
    with Bridge():
        check(await soon(None), "a restart opens it again")

        async def give(client):
            await refused(client)
            check(await client.noise_encryption_set_key(KEY.encode()), "it takes the key")
        await connects(None, give)
        check(await soon(KEY), "the key works")
        check(await connects(KEY, works), "and the connection stays")
        check(not await connects(None), "without it nobody gets in")
        await asyncio.sleep(WINDOW + 1)
        check(await connects(KEY), "added: it doesn't close")
    AWAY.touch()
    with Bridge() as bridge:
        await asyncio.sleep(WINDOW + 3)
        AWAY.unlink()
        check(await soon(KEY), "added, and the network comes after the window: Home Assistant gets in")
        check(not await connects(None), "and nobody else")
        check(bridge.process.poll() is None, "it didn't restart for that")

        async def take(client):
            await client.noise_encryption_set_key(b"")
        await connects(KEY, take)
        for _ in range(50):
            if bridge.process.poll() is not None:
                break
            await asyncio.sleep(0.1)
        check(bridge.process.poll() is not None, "removed from Home Assistant: it restarts")
    with Bridge():
        check(await soon(None), "then it waits to be added again")
        await asyncio.sleep(WINDOW + 1)
        check(not await connects(None), "but not for longer than the window")
    AWAY.touch()
    with Bridge():
        await asyncio.sleep(WINDOW + 3)
        AWAY.unlink()
        check(not await soon(None), "not added, and the network comes after the window: closed")


asyncio.run(main())
