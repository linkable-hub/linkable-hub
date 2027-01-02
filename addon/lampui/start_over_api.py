# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The requests of start_over.py."""
import asyncio
import logging

from aiohttp import web

from . import backup, brmesh
from .exporting import MAX_PASSWORD, MIN_PASSWORD
from .importers import Waiting
from .server import HUB, BadRequest, body, fields, large, light_ids, ready

LOG = logging.getLogger("lampui.start_over")
BACKUPS = web.AppKey("backups", Waiting)         # read and not restored yet. In memory only: they hold keys
STORED = {"Cache-Control": "no-store"}


def _text(value):
    if type(value) is not str or not value.isascii():
        raise BadRequest("Unexpected fields.")
    return value


async def post_add(request):
    """{"bridges": [IDs of found bridges]}"""
    wanted = (await body(request, "bridges"))["bridges"]
    if type(wanted) is not list or not 0 < len(wanted) <= 256 or not all(type(b) is str for b in wanted):
        raise BadRequest("Choose at least one bridge.")
    left_out = ready(request).start_over.add(wanted)
    return web.json_response({"done": len(wanted), "leftOut": left_out})


async def post_remove(request):
    bridge = (await body(request, "bridge"))["bridge"]
    if type(bridge) is not str:
        raise BadRequest("Choose a bridge.")
    ready(request).start_over.remove(bridge)
    return web.json_response({"done": 1})


async def post_light_remove(request):
    """{"id": the lamp, "ways": all its lights, as the page has shown them}. Answers with the bridges that restart."""
    data = await body(request, "id", "ways")
    if type(data["id"]) is not str or not light_ids(data["ways"]):
        raise BadRequest("Choose a light.")
    return web.json_response({"done": 1, "restarts": await ready(request).removal.remove(data["id"], data["ways"])})


async def _row(request):
    """{"id": of a row of the removed lights}"""
    wanted = (await body(request, "id"))["id"]
    if type(wanted) is not str:
        raise BadRequest("Choose a light.")
    return wanted


async def post_light_add(request):
    """Answers with the bridges that restart."""
    wanted = await _row(request)
    return web.json_response({"done": 1, "restarts": await ready(request).removal.add(wanted)})


async def post_light_free(request):
    """kept: the bridges where something still has this number."""
    wanted = await _row(request)
    return web.json_response({"done": 1, "kept": ready(request).removal.free(wanted)})


async def post_make(request):
    """{"password": text or null}. Answers with the file, and the mark that a start over wants."""
    password = (await body(request, "password"))["password"]
    if password is not None and (type(password) is not str or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD):
        raise BadRequest(f"The password needs {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    mark, contents = ready(request).start_over.contents()
    try:
        text = await asyncio.to_thread(backup.write, *contents, password)
    except backup.TooLarge:
        raise BadRequest("This is too large for one file.") from None
    LOG.info("exported the config")
    return web.json_response({"mark": mark, "text": text}, headers=STORED)


async def post_clear(request):
    """{"mark": of the backup, "keepNetworks": bool}"""
    data = await body(request, "mark", "keepNetworks")
    if type(data["keepNetworks"]) is not bool:
        raise BadRequest("Unexpected fields.")
    ready(request).start_over.clear(_text(data["mark"]), data["keepNetworks"])
    return web.json_response({"done": 1})


async def post_read(request):
    """{"text": the file, "password": text or null}. Says what is in it. Nothing is saved yet."""
    raw = await large(request, 2 * backup.MAX_TEXT)
    data = await asyncio.to_thread(fields, raw, "text", "password")
    text, password = data["text"], data["password"]
    if type(text) is not str or len(text) > backup.MAX_TEXT:
        raise BadRequest("This file is too large.")
    if password is not None and (type(password) is not str or len(password) > MAX_PASSWORD):
        raise BadRequest("Type the password of the file.")
    try:
        found = await asyncio.to_thread(backup.read, text, password)
    except backup.NeedsPassword:
        return web.json_response({"needsPassword": True})
    except brmesh.ExportError as err:
        said = str(err)
        raise BadRequest(f"{said[0].upper()}{said[1:]}.") from None
    return web.json_response({"ticket": request.app[BACKUPS].put(found), **ready(request).start_over.summary(found)}, headers=STORED)


async def post_restore(request):
    ticket = (await body(request, "ticket"))["ticket"]
    found = request.app[BACKUPS].get(ticket)
    if found is None:
        raise BadRequest("The file was closed. Choose it again.")
    left_out = ready(request).start_over.restore(found)
    request.app[BACKUPS].done(ticket)
    return web.json_response({"done": 1, "leftOut": left_out})


ROUTES = {"bridges/add": post_add, "bridges/remove": post_remove, "lights/remove": post_light_remove, "lights/add": post_light_add, "lights/free": post_light_free,
          "backup/make": post_make, "backup/read": post_read, "backup/restore": post_restore,
          "start-over": post_clear}
