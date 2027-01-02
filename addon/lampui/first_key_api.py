# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The requests of first_key.py."""
from .network_api import _step, _text
from .server import BadRequest, body, ready, whole


async def post_setup(request):
    """{"bridge", "network": ID of a saved one, or null for a new one}. No key is in the answer."""
    data = await body(request, "bridge", "network")
    bridge, network = _text(data["bridge"]), data["network"] and _text(data["network"])
    first_key = ready(request).first_key

    async def job():
        return {"network": await first_key.give(bridge, network or None)}
    return await _step(request, job())


async def post_network(request):
    """{"bridge", "from": ID of the network it has, "network": as above, "lost": lamp numbers that the user gives up}. Answers {"lost": [...]} if there are others."""
    data = await body(request, "bridge", "from", "network", "lost")
    bridge, old, network = _text(data["bridge"]), _text(data["from"]), data["network"] and _text(data["network"])
    if type(data["lost"]) is not list:
        raise BadRequest("lost")
    lost, first_key = [whole(n, 1, 255) for n in data["lost"]], ready(request).first_key
    return await _step(request, first_key.change(bridge, old, network or None, lost))


ROUTES = {"bridges/setup": post_setup, "bridges/network": post_network}
