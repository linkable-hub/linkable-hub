# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The request of first_key.py."""
from .network_api import _step, _text
from .server import body, ready


async def post_setup(request):
    """{"bridge", "network": ID of a saved one, or null for a new one}. No key is in the answer."""
    data = await body(request, "bridge", "network")
    bridge, network = _text(data["bridge"]), data["network"] and _text(data["network"])
    first_key = ready(request).first_key

    async def job():
        return {"network": await first_key.give(bridge, network or None)}
    return await _step(request, job())


ROUTES = {"bridges/setup": post_setup}
