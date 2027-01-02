# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The requests that change or export saved networks. Only those of a key change ("rekey/…") send something."""
import asyncio
import json
import logging
import re
import secrets
from datetime import date

from aiohttp import web

from . import exporting, importers
from .networks import NotSaved
from .pairing import ACTIVE
from .server import HUB, BadRequest, a_name, body, ready, trouble, whole

LOG = logging.getLogger("lampui.networks")
AT_ONCE_S = 0.5              # what is over by then is answered directly
STEPS = 20                   # so many ended steps are kept for pages that have not asked yet


def _saved(request, network_id):
    """All networks, after making sure that this one is there and that no search or pairing uses it."""
    hub = request.app[HUB]
    if hub.networks.get(network_id) is None:
        raise BadRequest("This network is gone.")
    session = hub.pairing.session
    if session and session.state in ACTIVE and session.network == network_id:
        raise BadRequest("A lamp is being searched or paired here. Try again after that.")
    if hub.first_key.using == network_id:
        raise BadRequest("A bridge is getting this key. Try again after that.")
    hub.networks.settle()
    return hub.networks


def _numbers(value):
    if type(value) is not list or not value or len(set(map(str, value))) != len(value):
        raise BadRequest("Choose at least one lamp.")
    return [whole(n, 1, 255) for n in value]


async def post_rename(request):
    """number null: the network itself."""
    data = await body(request, "network", "number", "name")
    networks, name = _saved(request, data["network"]), a_name(data["name"])
    if data["number"] is None:
        networks.rename(data["network"], name)
    else:
        networks.rename_lamp(data["network"], whole(data["number"], 1, 255), name)
    return web.json_response({"done": 1})


async def post_key(request):
    """The key, for Show and Copy. Only for who asks: the state of the page just says that there is one. newKey: while the key is changed."""
    network = request.app[HUB].networks.get((await body(request, "network"))["network"])
    if not network or not network.key:
        raise BadRequest("There is no key.")
    return web.json_response({"key": network.key.hex(), "newKey": network.change.key.hex() if network.change else None}, headers={"Cache-Control": "no-store"})


async def post_key_save(request):
    """A key that the user typed, for a network without one."""
    data = await body(request, "network", "key")
    networks = _saved(request, data["network"])
    if type(data["key"]) is not str or not re.fullmatch(r"[0-9a-fA-F]{8}", data["key"]):
        raise BadRequest("A key has 8 hex digits.")
    store, new = request.app[HUB].store, not networks.get(data["network"]).key
    networks.keep_key(bytes.fromhex(data["key"]), network_id=data["network"])
    if new:
        store["typed"][data["network"]], store.dirty = 1, True
    LOG.info("saved a key that was typed")
    return web.json_response({"done": 1})


async def post_remove(request):
    """Answers with what to delete from the configuration of an ESP32 bridge."""
    data = await body(request, "network", "numbers")
    gone = _saved(request, data["network"]).remove(data["network"], _numbers(data["numbers"]))
    return web.json_response({"done": len(gone), "text": importers.block(gone)})


async def post_put_back(request):
    data = await body(request, "network", "numbers")
    numbers = _numbers(data["numbers"])
    _saved(request, data["network"]).put_back(data["network"], numbers)
    return web.json_response({"done": len(numbers)})


async def post_free(request):
    """doubt: numbers whose pairing had no clear end, not those of removed lamps. Answers with those that are not free yet for another
    reason: {"used": {number: {"why", "names"}}}."""
    data = await body(request, "network", "numbers", "doubt")
    numbers, networks = _numbers(data["numbers"]), _saved(request, data["network"])
    if type(data["doubt"]) is not bool:
        raise BadRequest("Unexpected fields.")
    network = networks.get(data["network"])
    (networks.free_doubt if data["doubt"] else networks.free)(network.id, numbers)
    hub, now, used = request.app[HUB], networks.get(network.id), {}
    for n in numbers:
        bridge = (network.unsure[n] if data["doubt"] else network.removed[n].lamp).bridge
        hub.removal.freed(n, bridge)
        hub.forget_number(n, bridge, network.id, freed=True)
        used[n] = hub.pairing.still_used(now, n, bridge)
    return web.json_response({"done": len(numbers), "used": {n: why for n, why in used.items() if why}})


async def post_delete(request):
    """mark: of what the page has shown about the network."""
    data = await body(request, "network", "mark")
    networks = _saved(request, data["network"])
    if data["mark"] != request.app[HUB].network_mark(data["network"]):
        raise BadRequest("This network has changed. Look again.")
    network = networks.get(data["network"])
    networks.delete(network.id)
    request.app[HUB].forget_network(network)
    return web.json_response({"done": 1})


async def post_export(request):
    """{"networks": [ids], "keys": bool, "password": text or null}. Answers with the file."""
    data = await body(request, "networks", "keys", "password")
    hub, wanted, password = request.app[HUB], data["networks"], data["password"]
    if hub.networks.locked:
        raise NotSaved(hub.networks.locked)
    hub.networks.settle()
    if type(wanted) is not list or not wanted or not all(type(i) is str for i in wanted) or len(set(wanted)) != len(wanted):
        raise BadRequest("Choose at least one network.")
    networks = [n for n in hub.networks.all() if n.id in wanted]
    if len(networks) != len(wanted):
        raise BadRequest("The networks have changed. Look again.")
    if hub.networks.pending and hub.networks.pending.network in wanted:      # nobody knows yet whether its number is free
        raise BadRequest("A lamp is being paired in one of them. Export after that.")
    if type(data["keys"]) is not bool:
        raise BadRequest("Unexpected fields.")
    if password is not None and (type(password) is not str or not exporting.MIN_PASSWORD <= len(password) <= exporting.MAX_PASSWORD):
        raise BadRequest(f"The password needs {exporting.MIN_PASSWORD} to {exporting.MAX_PASSWORD} characters.")
    names = {b: hub.bridge_name(b) for n in networks for b in
             {x.bridge for x in [*n.lamps, *n.unsure.values(), *(r.lamp for r in n.removed.values())]} if b}
    names.update({b: hub.bridge_name(b) for n in networks if n.change for b in n.change.bridges})
    try:
        text = await asyncio.to_thread(exporting.write, networks, names.get, data["keys"], password,
                                       [k for n in hub.networks.all() for k in n.keys])
    except exporting.TooLarge:
        raise BadRequest("Too large for one file. Choose fewer networks.") from None
    if data["keys"]:
        hub.networks.exported([n.id for n in networks if hub.networks.get(n.id) == n])       # else the file is an older one already
    LOG.info("exported %d networks, %s keys", len(networks), "with" if data["keys"] else "without")
    return web.Response(body=text.encode("utf-8"), content_type="application/json", headers={
        "Content-Disposition": f'attachment; filename="linkable-hub-networks-{date.today().isoformat()}.json"', "Cache-Control": "no-store"})


# -- a new key (rekey.py) ------------------------------------------------------------------------------------------------

def _text(value):
    if type(value) is not str:
        raise BadRequest("Unexpected fields.")
    return value


def _yes_no(value):
    if type(value) is not bool:
        raise BadRequest("Unexpected fields.")
    return value


async def _step(request, job):
    """Steps with a bridge can take minutes, and a proxy in between may not wait that long. So the answer is only the ID of the step, and how it
    ends is in the state (hub.steps). It goes on whatever happens to the request."""
    hub, resource = request.app[HUB], request.match_info.route.resource
    task = asyncio.create_task(job)
    hub.tasks.add(task)
    task.add_done_callback(hub.tasks.discard)
    done, _ = await asyncio.wait([task], timeout=AT_ONCE_S)
    if done:
        return web.json_response(task.result())
    step = {"id": secrets.token_hex(8), "working": True}

    def end(_):
        step["working"] = False
        if task.cancelled():
            step["error"] = "The app was stopped."
        elif task.exception():
            response = trouble(task.exception(), request.path)
            step["error"] = json.loads(response.text)["error"]
            hub.history.refused(resource, response.status)
        else:
            step["answer"] = task.result()
    task.add_done_callback(end)
    over = [s for s in hub.steps if not s["working"]]
    hub.steps = [s for s in hub.steps if s["working"] or s in over[-STEPS:]] + [step]
    return web.json_response({"step": step["id"]})


async def post_rekey_start(request):
    """Makes the new key. Nobody but the add-on has it after this."""
    data = await body(request, "network")
    ready(request)
    _saved(request, data["network"]).new_key(data["network"])
    LOG.info("a network gets a new key")
    return web.json_response({"done": 1})


async def post_rekey_filed(request):
    """The user has the file with both keys."""
    data = await body(request, "network")
    _saved(request, data["network"]).filed(data["network"])
    return web.json_response({"done": 1})


async def post_rekey_give(request):
    data = await body(request, "network", "bridges")
    if type(data["bridges"]) is not list or not data["bridges"] or len(set(map(str, data["bridges"]))) != len(data["bridges"]):
        raise BadRequest("Choose at least one bridge.")
    rekey, bridges = ready(request).rekey, [_text(b) for b in data["bridges"]]

    async def job():
        await rekey.give(data["network"], bridges)
        return {"done": 1}
    return await _step(request, job())


async def post_rekey_update(request):
    data = await body(request, "network", "bridge")
    rekey, bridge = ready(request).rekey, _text(data["bridge"])

    async def job():
        await rekey.update(data["network"], bridge)
        return {"done": 1}
    return await _step(request, job())


async def post_rekey_leave_out(request):
    data = await body(request, "network", "bridge")
    ready(request).rekey.leave_out(data["network"], _text(data["bridge"]))
    return web.json_response({"done": 1})


async def post_rekey_move(request):
    data = await body(request, "network", "number", "bridge")
    session = ready(request).pairing.move(_text(data["bridge"]), data["network"], whole(data["number"], 1, 255))
    return web.json_response({"session": session.id})


async def post_rekey_check(request):
    """answer: "heard" with the key it should have, "other" with the other one, or null. Then the bridge "blink" told the lamp to blink."""
    data = await body(request, "network", "number")
    rekey, number = ready(request).rekey, whole(data["number"], 1, 255)

    async def job():
        answer = await rekey.check(data["network"], number)
        blinks = (data["network"], number) in rekey.checks       # a bridge can have any name, also "heard"
        return {"answer": None if blinks else answer, "blink": answer if blinks else None}
    return await _step(request, job())


async def post_rekey_said(request):
    data = await body(request, "network", "number", "blinked")
    rekey, number, blinked = ready(request).rekey, whole(data["number"], 1, 255), _yes_no(data["blinked"])

    async def job():
        return {"blink": await rekey.said(data["network"], number, blinked)}
    return await _step(request, job())


async def post_rekey_turn(request):
    data = await body(request, "network", "back")
    rekey, back = ready(request).rekey, _yes_no(data["back"])

    async def job():
        await rekey.turn(data["network"], back)
        return {"done": 1}
    return await _step(request, job())


async def post_rekey_finish(request):
    """give_up: the numbers of all that is left, as the page has shown and the user confirmed."""
    data = await body(request, "network", "give_up")
    if type(data["give_up"]) is not list:
        raise BadRequest("Unexpected fields.")
    hub, numbers = ready(request), [whole(n, 1, 255) for n in data["give_up"]]

    async def job():
        left = await hub.rekey.finish(data["network"], numbers)
        return {"left": [{"name": hub.bridge_name(b) or "Bridge", "why": why} for b, why in left.items()]}
    return await _step(request, job())


async def post_rekey_flashed(request):
    data = await body(request, "network", "bridge")
    networks, bridge = _saved(request, data["network"]), _text(data["bridge"])
    number = networks.get(data["network"]).flash.get(bridge)
    networks.flashed(data["network"], bridge)
    request.app[HUB].removal.flashed(bridge, number)
    return web.json_response({"done": 1})


async def post_rekey_secret(request):
    """The line for ESPHome's secrets.yaml, as a file. Only while the configuration of a bridge still needs it."""
    data = await body(request, "network")
    network = _saved(request, data["network"]).get(data["network"])
    if not network.flash or not network.key:
        raise BadRequest("There is no new key to save.")
    several = any(request.app[HUB].rekey.several(b, number) for b, number in network.flash.items())
    text = ("# The new mesh key for your ESP32 bridges.\n"
            + ("# A bridge of yours has keys of other networks too. Look in ESPHome's secrets.yaml for the line with the OLD key of this network.\n"
               "# The file you saved during the change has it, as \"key\" of the network. Is it there? Put the new key in its place and keep the name\n"
               "# before the colon. Is it not there? Then leave the lines as they are: they belong to other networks. You can add this one, to have it.\n"
               if several else
               "# Put this line into ESPHome's secrets.yaml, in place of the one with the old key of this network. If yours has another name before the\n"
               "# colon, keep that name. If it holds the key of another network, leave it as it is.\n")
            + f'fastcon_mesh_key{"_new" if several else ""}: "{network.key.hex()}"\n')
    LOG.info("made the file for a configuration")
    return web.json_response({"text": text}, headers={"Content-Disposition": 'attachment; filename="new-mesh-key.json"', "Cache-Control": "no-store"})


ROUTES = {"networks/key": post_key, "networks/key-save": post_key_save, "rekey/start": post_rekey_start, "rekey/filed": post_rekey_filed, "rekey/give": post_rekey_give, "rekey/update": post_rekey_update, "rekey/leave-out": post_rekey_leave_out,
          "rekey/move": post_rekey_move, "rekey/check": post_rekey_check, "rekey/said": post_rekey_said, "rekey/turn": post_rekey_turn,
          "rekey/finish": post_rekey_finish, "rekey/flashed": post_rekey_flashed, "rekey/secret": post_rekey_secret,
          "networks/rename": post_rename, "networks/remove": post_remove, "networks/put-back": post_put_back, "networks/free": post_free,
          "networks/delete": post_delete, "networks/export": post_export}
