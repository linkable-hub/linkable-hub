# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Plays Home Assistant for scripts/check_adoption.sh: adoption.py <program> <folder>. The window is 6 seconds there."""
import asyncio
import base64
import logging
import os
import pathlib
import subprocess
import sys

from aioesphomeapi import APIClient, APIConnectionError

logging.disable(logging.CRITICAL)   # refused connections are expected here
PROGRAM, FOLDER = sys.argv[1], pathlib.Path(sys.argv[2])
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


async def asks_for_keys(client):
    """What fastcon_get_keys answers."""
    services = (await client.list_entities_services())[1]
    action = next(s for s in services if s.name == "fastcon_get_keys")
    return await client.execute_service(action, {}, return_response=True, timeout=5)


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
    with Bridge():
        check(await soon(None), "a new bridge lets anybody in")
        await asyncio.sleep(WINDOW + 1)
        check(not await connects(None), "not added in time: it closes")
    with Bridge():
        check(await soon(None), "a restart opens it again")

        async def give(client):
            answer = await asks_for_keys(client)
            check(not answer.success and b"1a2b3c4d" not in answer.response_data and "no encryption key" in answer.error_message,
                  "before it has a key for Home Assistant, it doesn't tell the lamps' key")
            check(await client.noise_encryption_set_key(KEY.encode()), "it takes the key")
        await connects(None, give)
        check(await soon(KEY), "the key works")

        async def ask(client):
            answer = await asks_for_keys(client)
            check(answer.success and b"1a2b3c4d" in answer.response_data, "with it, Home Assistant gets the lamps' key")
        check(await connects(KEY, ask), "and the connection stays")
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
