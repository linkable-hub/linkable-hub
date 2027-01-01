# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The requests of install.py."""
import asyncio
import base64
import binascii

from aiohttp import web

from . import image
from .server import BadRequest, body, fields, large, ready

MAX_BODY = image.MAX_BYTES * 4 // 3 + 4096       # the file as base64
MAX_SECRET, MAX_ADDRESS = 128, 260
STORED = {"Cache-Control": "no-store"}


async def post_read(request):
    """{"bridge", "file": firmware.ota.bin in base64}. Says what it is. It is kept in memory for a while, and nothing is sent yet."""
    try:
        raw = await large(request, MAX_BODY)
    except web.HTTPRequestEntityTooLarge:
        raise BadRequest(f"This file is too large for a bridge. At most {image.MAX_BYTES // 1024 // 1024} MB.") from None
    data = await asyncio.to_thread(fields, raw, "bridge", "file")
    if type(data["bridge"]) is not str or type(data["file"]) is not str or not data["file"].isascii():
        raise BadRequest("Unexpected fields.")
    try:
        contents = await asyncio.to_thread(base64.b64decode, data["file"], validate=True)
    except binascii.Error:
        raise BadRequest("Unexpected fields.") from None
    install = ready(request).install
    file = install.read(data["bridge"], contents)
    return web.json_response({"ticket": file.ticket, **install.told(file.bridge, file.about, install.says(file.bridge)[0])}, headers=STORED)


async def post_check(request):
    """{"ticket", "address": a name or an IP address, maybe with a port}. sure: the device there said that it is this bridge."""
    data = await body(request, "ticket", "address")
    if type(data["address"]) is not str or not 0 < len(data["address"].strip()) <= MAX_ADDRESS:
        raise BadRequest("Type the address of the bridge.")
    return web.json_response({"sure": await ready(request).install.check(data["ticket"], data["address"])})


async def post_start(request):
    """{"ticket", "secret": the encryption key, the password or null}. Answers at once; the state tells how it goes."""
    data = await body(request, "ticket", "secret")
    secret = data["secret"]
    if secret is not None and (type(secret) is not str or len(secret) > MAX_SECRET):
        raise BadRequest("This is too long for a key or password.")
    return web.json_response({"install": ready(request).install.start(data["ticket"], secret or None)})


async def post_forget(request):
    """The user does not want this file after all."""
    await body(request)
    ready(request).install.forget()
    return web.json_response({"done": 1})


async def post_done(request):
    await body(request)
    ready(request).install.done()
    return web.json_response({"done": 1})


ROUTES = {"update/read": post_read, "update/check": post_check, "update/start": post_start, "update/forget": post_forget, "update/done": post_done}
