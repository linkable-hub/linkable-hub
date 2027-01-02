# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The requests of first_key.py."""
from .first_key import Strays
from .network_api import _step, _text
from .server import BadRequest, body, ready, whole


def _numbers(value):
    if type(value) is not list:
        raise BadRequest("lost")
    return [whole(n, 1, 255) for n in value]


async def post_setup(request):
    """{"bridge", "network": ID of a saved one, or null for a new one, "lost": as below}. No key is in the answer. {"lost": [...], "from": name} if it is leaving a network, see below."""
    data = await body(request, "bridge", "network", "lost")
    bridge, network = _text(data["bridge"]), data["network"] and _text(data["network"])
    lost, first_key = _numbers(data["lost"]), ready(request).first_key

    async def job():
        try:
            return {"network": await first_key.give(bridge, network or None, lost)}
        except Strays as more:
            return {"lost": more.numbers, "from": first_key.leaving(bridge)}
    return await _step(request, job())


async def post_network(request):
    """{"bridge", "from": ID of the network it has, "network": as above, "lost": lamp numbers that the user gives up}. Answers {"lost": [...]} if there are others."""
    data = await body(request, "bridge", "from", "network", "lost")
    bridge, old, network = _text(data["bridge"]), _text(data["from"]), data["network"] and _text(data["network"])
    lost, first_key = _numbers(data["lost"]), ready(request).first_key
    return await _step(request, first_key.change(bridge, old, network or None, lost))


ROUTES = {"bridges/setup": post_setup, "bridges/network": post_network}
