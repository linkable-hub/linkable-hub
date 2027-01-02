# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The request of bridge_keys.py."""
import re

from aiohttp import web

from .network_api import _step, _text
from .server import BadRequest, body, ready


async def post_bridge_key(request):
    """{"bridge", "chosen": {"1": ID of a network without a key, or null for a new one}}. No key is in the answer."""
    data = await body(request, "bridge", "chosen")
    bridge, chosen = _text(data["bridge"]), data["chosen"]
    if type(chosen) is not dict or not all(re.fullmatch(r"[1-9][0-9]{0,2}", k) and (v is None or type(v) is str) for k, v in chosen.items()):
        raise BadRequest("Unexpected fields.")
    return await _step(request, ready(request).bridge_keys.take(bridge, {int(k): v for k, v in chosen.items()}))


ROUTES = {"networks/bridge-key": post_bridge_key}
