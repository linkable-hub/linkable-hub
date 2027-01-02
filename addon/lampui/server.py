# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The web server behind Home Assistant's ingress: guards, a small JSON API, and the page itself."""
import asyncio
import base64
import binascii
import hashlib
import ipaddress
import json
import logging
import re

import aiohttp
from aiohttp import web

from . import ROOT, brmesh, calls, exporting, imagery, importers, picture, sender, support, version
from .calls import Refused
from .effects import PRESETS, SPEED_MAX
from .hub import AskFirst, Busy, NotReady, PartlyDone, Stopped, where
from .networks import NotSaved, replaced
from .pairing import Problem, kind_text
from .store import good_place, good_spot

LOG = logging.getLogger("lampui.server")
INGRESS_PROXY = "172.30.32.2"    # the Supervisor's ingress proxy, the same on every installation
GUARD = "X-Lamp-Page"            # a header a foreign page cannot send without asking first, and nobody answers that
MAX_BODY = 64 * 1024
MAX_LAMPS = 256                  # at once; a bridge knows 255 lamp numbers
MAX_ORDER = 2000
SHUTDOWN_S = 2                   # for requests that are still open at the end; the Supervisor kills the add-on after 10 s
WEB = ROOT / "web"
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}
# The page may run its own files and the one script that is written in index.html, by its fingerprint.
INLINE = base64.b64encode(hashlib.sha256(re.search(rb"<script>(.*?)</script>", (WEB / "index.html").read_bytes(), re.S)[1]).digest()).decode()
HEADERS = {
    "Content-Security-Policy": f"default-src 'none'; script-src 'self' 'sha256-{INLINE}'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; "
                               "frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-cache",
}
HUB = web.AppKey("hub", object)
WAITING = web.AppKey("waiting", importers.Waiting)


class BadRequest(Exception):
    """The text is shown to the user."""


def error(status, text):
    return web.json_response({"error": text}, status=status)


def ask_first(err):
    return web.json_response({"error": str(err), "ask": {"title": err.title, "lines": err.lines, "yes": err.yes, "lights": err.lights}}, status=409)


def trouble(err, what):
    """The answer to a request that ended with this. what: the request, for the log."""
    if isinstance(err, web.HTTPException):
        return error(err.status, err.reason)
    if isinstance(err, (BadRequest, Busy, NotSaved, Problem, brmesh.ExportError, picture.BadPicture, imagery.BadSource)):
        return error(400, str(err))
    if isinstance(err, PartlyDone):
        return error(503, str(err))
    if isinstance(err, Stopped):
        return error(409, str(err))
    if isinstance(err, AskFirst):            # the page asks, and sends it again with these lights in "confirm"
        return ask_first(err)
    if isinstance(err, Refused):
        LOG.warning("refused a call that is not on the list")
        return error(403, "The app can't do that.")
    if isinstance(err, (NotReady, aiohttp.ClientError, asyncio.TimeoutError)):
        return error(503, "Home Assistant did not take it. Try again.")
    LOG.error("%s: %s", what, where(err))
    return error(500, "Something went wrong in the app.")


def make_guard(preview_port=None):
    """preview_port: accept this computer only, under its own name. Otherwise accept the ingress proxy only."""
    def allowed_peer(request):
        peer = request.transport.get_extra_info("peername") if request.transport else None
        try:
            address = ipaddress.ip_address(peer[0])
        except (TypeError, ValueError, IndexError):
            return False
        address = getattr(address, "ipv4_mapped", None) or address
        if preview_port is None:
            return str(address) == INGRESS_PROXY
        # The name check keeps out a web page whose own name was pointed at 127.0.0.1.
        return address.is_loopback and request.host in (f"127.0.0.1:{preview_port}", f"localhost:{preview_port}")

    def same_page(request):
        return (request.headers.get(GUARD) == "1" and request.content_type == "application/json"
                and request.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
                and request.headers.get("Origin") != "null")

    @web.middleware
    async def guard(request, handler):
        if not allowed_peer(request):
            response = error(403, "Open this page through Home Assistant.")
        elif request.method not in ("GET", "HEAD") and not same_page(request):
            response = error(403, "This request did not come from the page.")
        else:
            try:
                response = await handler(request)
            except Exception as err:      # without this, the answer would lack the headers below
                response = trouble(err, f"{request.method} {request.path}")
            request.app[HUB].history.refused(request.match_info.route.resource, response.status)
        keep = "no-store" if request.path.startswith("/api/support/") else response.headers.get("Cache-Control")     # an export is stricter
        response.headers.update({**HEADERS, "Content-Security-Policy": response.headers.get("Content-Security-Policy", HEADERS["Content-Security-Policy"])})
        if keep:
            response.headers["Cache-Control"] = keep
        return response
    return guard


# -- reading requests --------------------------------------------------------------------------------------------------

async def body(request, *names, maybe=()):
    return fields(await request.read(), *names, maybe=maybe)


def fields(raw, *names, maybe=()):
    """maybe: a list of light IDs, and an empty one if it is not there."""
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise BadRequest("That is not JSON.") from None
    if type(data) is not dict or set(data) - set(maybe) != set(names) or not all(light_ids(data.get(m, [])) for m in maybe):
        raise BadRequest("Unexpected fields.")
    return {**{m: [] for m in maybe}, **data}


async def large(request, most):
    """The body of the few requests that may be larger than the others."""
    raw = bytearray()
    async for part in request.content.iter_chunked(65536):
        raw += part
        if len(raw) > most:
            raise web.HTTPRequestEntityTooLarge(max_size=most, actual_size=len(raw))
    return bytes(raw)


def light_ids(value):
    return type(value) is list and all(type(i) is str for i in value)


def ready(request):
    """The hub, if it knows the lamps. Ask after reading the body: Home Assistant may go away while that comes in."""
    hub = request.app[HUB]
    if hub.world is None:
        raise NotReady
    return hub


def lamp_list(hub, value, most=MAX_LAMPS):
    if type(value) is not list or not value or not all(type(i) is str for i in value):
        raise BadRequest("Choose at least one lamp.")
    if len(value) > most:
        raise BadRequest(f"At most {most} lights at once.")
    if len(set(value)) != len(value) or not all(i in hub.world.lamps for i in value):
        raise BadRequest("Unknown lamp.")
    hub.there()                          # a lamp that several bridges reach counts once
    return list(dict.fromkeys(map(hub.world.leader, value)))


def added_bridge(hub, value):
    if type(value) is not str or value not in hub.world.bridges:
        raise BadRequest("This bridge is gone. Look again.")
    return value


def one_light(hub, value):
    """This light itself, not the lamp that it belongs to."""
    if type(value) is not str or value not in hub.world.lamps:
        raise BadRequest("Unknown lamp.")
    return value


def save(hub):
    if not hub.store.save():
        raise web.HTTPInsufficientStorage(reason="Not saved yet. The app keeps trying until it restarts.")


def whole(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise BadRequest(f"A number from {low} to {high} is needed.")
    return value


def light_change(value):
    """{"on": bool, "brightness"?: 1..255, "color"?: {"rgb": [r, g, b]} | {"white": true} | {"kelvin": n}}"""
    if type(value) is not dict or type(value.get("on")) is not bool or set(value) - {"on", "brightness", "color"}:
        raise BadRequest("Unexpected change.")
    if not value["on"] and len(value) > 1:
        raise BadRequest("Unexpected change.")
    change = {"on": value["on"]}
    if "brightness" in value:
        change["brightness"] = whole(value["brightness"], 1, 255)
    if "color" in value:
        color = value["color"]
        if color == {"white": True}:
            change["color"] = {"white": True}
        elif type(color) is dict and set(color) == {"rgb"} and type(color["rgb"]) is list and len(color["rgb"]) == 3:
            change["color"] = {"rgb": [whole(c, 0, 255) for c in color["rgb"]]}
        elif type(color) is dict and set(color) == {"kelvin"}:
            change["color"] = {"white": True, "kelvin": whole(color["kelvin"], 1000, 12000)}
        else:
            raise BadRequest("Unexpected color.")
    return change


def able(hub, lamps, change):
    """The lamps that can do this."""
    color = change.get("color")
    if not color:
        return [i for i in lamps if "brightness" not in change or hub.world.modes(i)["brightness"]]
    if "rgb" in color:
        return [i for i in lamps if hub.world.modes(i)["color"]]
    if "kelvin" in color:
        return [i for i in lamps if (r := hub.world.modes(i)["warm"]) and r[0] <= color["kelvin"] <= r[1]]
    return [i for i in lamps if hub.world.modes(i)["white"]]


# -- the API -----------------------------------------------------------------------------------------------------------

async def get_state(request):
    """The whole view, or only its revision if the page already has it."""
    view = request.app[HUB].view()
    now = view.pop("now")
    view["version"] = version()
    revision = hashlib.sha256(json.dumps(view, sort_keys=True).encode()).hexdigest()[:16]
    if request.query.get("have") == revision:
        return web.json_response({"now": now, "revision": revision})
    return web.json_response({"now": now, "revision": revision, "view": view})


async def post_light(request):
    data = await body(request, "lamps", "change")
    hub = ready(request)
    lamps, change = lamp_list(hub, data["lamps"]), light_change(data["change"])
    some = able(hub, hub.through(lamps), change)
    if not some:
        raise BadRequest("None of these lamps can do that.")
    done = await hub.set_lights(some, change)
    if not done:
        raise BadRequest("These lamps are gone.")
    return web.json_response({"done": len(done), "left": len(lamps) - len(done)})


def lamp_action(name):
    async def post(request):
        data = await body(request, "lamps")
        hub = ready(request)
        lamps = lamp_list(hub, data["lamps"])
        some = [i for i in lamps if any(hub.world.ask_problem(w, hub.store) is None for w in hub.world.ways(i))]
        if not some:
            raise BadRequest("Set the lamp's number on its page first.")
        done = await getattr(hub, name)(some)
        if not done:
            raise BadRequest("The bridge does not offer that.")
        done = {hub.world.leader(i) if hub.world else i for i in done}
        return web.json_response({"done": len(done), "left": len(lamps) - len(done)})
    return post


def two_lights(hub, value):
    if type(value) is not list or len(value) != 2 or not all(type(i) is str and i in hub.world.lamps for i in value) \
            or any(hub.world.kind(i, hub.store) == "group" for i in value) or len({hub.world.lamps[i]["device_id"] for i in value}) < 2:
        raise BadRequest("Choose two lamps at different bridges.")
    return value


async def post_same(request):
    """{"pairs": [[light, light], ...], "same": true, false, or null to take it back, "confirm"?: the lights of the question that got a yes}"""
    data = await body(request, "pairs", "same", maybe=("confirm",))
    hub = ready(request)
    if type(data["pairs"]) is not list or not 0 < len(data["pairs"]) <= MAX_LAMPS or data["same"] is not None and type(data["same"]) is not bool:
        raise BadRequest("Unexpected fields.")
    pairs = [two_lights(hub, p) for p in data["pairs"]]
    if len(hub.store["same"]) + len(pairs) > MAX_ORDER:
        raise BadRequest("Too many answers saved.")
    if hub.say_same(pairs, data["same"], data["confirm"]):
        raise BadRequest("Not one lamp: different numbers, or already joined at the same bridge.")
    save(hub)
    return web.json_response({"done": len(pairs)})


async def choose_sender(hub, lamp, steps, automatic=False):
    for step in steps:
        await hub.send_from(lamp, step)
    if automatic:
        hub.pin(lamp, None)
    save(hub)
    if left := next((s.left for s in steps if s.left), None):
        raise PartlyDone(left)
    return web.json_response({"done": 1})


async def post_way(request):
    """{"lamp", "way": the light whose bridge to use, or null for automatic: then nothing of a choice is left, at the bridges either}"""
    data = await body(request, "lamp", "way")
    hub = ready(request)
    lamp = lamp_list(hub, [data["lamp"]])[0]
    if data["way"] is not None and (type(data["way"]) is not str or data["way"] not in hub.world.ways(lamp)):
        raise BadRequest("This lamp is not reached that way.")
    if data["way"]:
        return await choose_sender(hub, lamp, [sender.step(hub.world, lamp, hub.world.lamps[data["way"]]["device_id"], hub.store) or sender.Step(pin=data["way"])])
    return await choose_sender(hub, lamp, sender.automatic(hub.world, lamp, hub.store), automatic=True)


async def post_sender(request):
    """{"lamp", "bridge": the device ID of the bridge that sends its commands from now on}"""
    data = await body(request, "lamp", "bridge")
    hub = ready(request)
    lamp = lamp_list(hub, [data["lamp"]])[0]
    now = sender.view(hub.world, lamp, hub.store)
    if type(data["bridge"]) is not str or not now or data["bridge"] not in {c["id"] for c in now["choices"]}:
        raise BadRequest("This lamp can't be controlled from that bridge.")
    step = sender.step(hub.world, lamp, data["bridge"], hub.store) if now["can"] else None
    if not step:
        raise BadRequest(now["why"] or "This lamp can't be controlled from that bridge now.")
    return await choose_sender(hub, lamp, [step])


async def get_picture(request):
    """The picture of the property. Nothing between the add-on and the page may keep it."""
    own = request.app[HUB].picture
    if not own.data:
        raise web.HTTPNotFound
    return web.Response(body=own.data, content_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def post_picture(request):
    """{"picture": a JPEG in base64, or null to remove it, also from the map}"""
    text = fields(await large(request, 2 * picture.MAX_BYTES), "picture")["picture"]
    hub = request.app[HUB]
    try:
        if text is None:
            hub.picture.remove()
            hub.store["places"].clear()
            save(hub)
        else:
            if type(text) is not str or not text.isascii():
                raise BadRequest("Unexpected fields.")
            found = await asyncio.to_thread(lambda: picture.clean(base64.b64decode(text, validate=True)))
            hub.picture.save(*found)
    except binascii.Error:
        raise BadRequest("Unexpected fields.") from None
    except OSError as err:
        LOG.warning("the picture cannot be saved or removed: %s", type(err).__name__)
        raise web.HTTPInsufficientStorage(reason="Could not be saved. Nothing changed.") from None
    return web.json_response({"done": 1})


async def post_place(request):
    """{"thing": a lamp or a bridge, "place": {"x", "y"} from 0 to 1 on the picture, or null to take it off}"""
    data = await body(request, "thing", "place")
    hub = ready(request)
    thing, place = data["thing"], data["place"]
    if not hub.picture.about:
        raise BadRequest("The picture is gone.")
    if type(thing) is not str or thing not in hub.world.bridges:
        thing = lamp_list(hub, [thing])[0]
    if place is not None:
        if not good_place(place):
            raise BadRequest("Unexpected place.")
        place = {k: round(v, 4) for k, v in place.items()}
    hub.place(thing, place)
    save(hub)
    return web.json_response({"done": 1})


async def get_frame(request):
    """The frame that fetches the pictures of the satellite map. The page itself may not reach any other server."""
    source = request.app[HUB].store["imagery"].get("source")
    if not source:
        raise web.HTTPNotFound
    return web.Response(text=imagery.FRAME, content_type="text/html", headers={"Content-Security-Policy": imagery.frame_policy(source), "Cache-Control": "no-store"})


async def post_source(request):
    """{"source": {"preset": name}, {"url": address, "credit": text} or null for no satellite map, "forget": true to forget the places on it, too}"""
    data = await body(request, "source", "forget")
    source, hub = data["source"], request.app[HUB]
    if type(data["forget"]) is not bool or source is not None and type(source) is not dict:
        raise BadRequest("Unexpected fields.")
    if source is not None:
        if set(source) == {"url", "credit"}:
            source = imagery.custom(source["url"], source["credit"])
        elif not imagery.good_source(source):
            raise BadRequest("Unexpected fields.")
    hub.look_from(source, data["forget"])
    save(hub)
    return web.json_response({"done": 1})


async def post_spot(request):
    """{"thing": a lamp or a bridge, "spot": {"lat", "lon"} or null to take it off the satellite map, "moved": true if the bridge itself is somewhere else now}"""
    data = await body(request, "thing", "spot", "moved")
    hub = ready(request)
    thing, spot, moved = data["thing"], data["spot"], data["moved"]
    if not hub.store["imagery"]:
        raise BadRequest("The map is off.")
    bridge = type(thing) is str and thing in hub.world.bridges
    if type(moved) is not bool or moved and not (bridge and spot):
        raise BadRequest("Unexpected fields.")
    if not bridge:
        thing = lamp_list(hub, [thing])[0]
    if spot is not None:
        if not good_spot(spot):
            raise BadRequest("Unexpected place.")
        spot = {k: round(v, 7) for k, v in spot.items()}
    hub.place(thing, spot, "ground")
    if moved:
        hub.moved(thing)
    save(hub)
    return web.json_response({"done": 1})


async def post_play(request):
    stops = request.app[HUB].stops       # before the first wait: a Stop from here on wins
    show = (await body(request, "show"))["show"]
    hub = ready(request)
    if type(show) is not str or not await hub.play(show, stops):
        raise BadRequest("Unknown show.")
    return web.json_response({"done": 1})


def post_pause(pause):
    async def handler(request):
        show = (await body(request, "show"))["show"]
        if type(show) is not str or not await ready(request).pause_show(show, pause):
            raise BadRequest("This show has ended.")
        return web.json_response({"done": 1})
    return handler


async def post_stop(request):
    await body(request)
    hub = ready(request)
    text = await hub.stop_shows()
    if not text:
        raise BadRequest("No way to stop a show here.")
    return web.json_response({"done": 1, "text": text})


async def post_order(request):
    order = (await body(request, "order"))["order"]
    hub = ready(request)
    if order != []:                      # [] goes back to the order by name
        lamp_list(hub, order, MAX_ORDER)
    hub.store["order"][:] = order
    save(hub)
    return web.json_response({"done": len(order)})


async def post_lamp(request):
    """What the user knows about a light and Home Assistant does not: its number, and whether it is one lamp or several. Only for this light, also if
    it is one lamp with others: each bridge has its own number for it, and that one may be wrong."""
    data = await body(request, "lamp", "number", "kind", maybe=("confirm",))
    hub = ready(request)
    lamp = one_light(hub, data["lamp"])
    number, kind = data["number"], data["kind"]
    if kind is not None and (type(kind) is not str or kind not in ("lamp", "group")):
        raise BadRequest("Unexpected kind.")
    if kind == "group":
        number = None
    if number is not None and lamp in hub.world.bluetooth and number != hub.world.number(lamp, hub.store):
        raise BadRequest("This lamp's number is known already.")
    if number is not None:
        whole(number, 1, 255)
        if hub.world.number_taken(lamp, number, hub.store):
            gone = hub.removal.holder(lamp, number)
            raise BadRequest(f"A removed light has this number: {gone}." if gone else "Another lamp has this number.")
    # What the bridge tells by itself is not stored as typed.
    number = None if number == hub.world.reported_number(lamp, hub.store) else number
    kind = None if (hub.world.reported(lamp, hub.store) or {}).get("group") == {"group": True, "lamp": False}.get(kind, "") else kind
    hub.ask_to_join(lamp, number, kind, data["confirm"])
    if hub.store["numbers"].get(lamp) != number:
        hub.forget_lamp(lamp)
    for name, value in (("numbers", number), ("kinds", kind)):
        if value is None:
            hub.store[name].pop(lamp, None)
        else:
            hub.store[name][lamp] = value
    save(hub)
    return web.json_response({"done": 1})


async def post_area(request):
    """Puts lights into one of Home Assistant's areas. null: no area of their own."""
    data = await body(request, "lamps", "area")
    hub = ready(request)
    lamps, area = lamp_list(hub, data["lamps"]), data["area"]
    if area is not None and (type(area) is not str or area not in hub.world.areas):
        raise BadRequest("Home Assistant does not have this area.")
    await hub.set_area(lamps, area)
    return web.json_response({"done": len(lamps)})


async def post_effect(request):
    """{"preset", "speed"} for FastCon lamps, or {"name"} for an effect that the lights offer themselves."""
    stops = request.app[HUB].effect_stops        # before the first wait: a Stop from here on wins
    data = await body(request, "lamps", "effect")
    hub = ready(request)
    lamps, effect = lamp_list(hub, data["lamps"]), data["effect"]
    if type(effect) is not dict or set(effect) not in ({"preset", "speed"}, {"name"}) or not all(
            type(v) is str for k, v in effect.items() if k != "speed"):
        raise BadRequest("Unexpected effect.")
    name, preset, speed = effect.get("name"), effect.get("preset"), effect.get("speed")
    if name is None:
        whole(speed, 1, SPEED_MAX)
        if preset not in PRESETS:
            raise BadRequest("Unknown effect.")
    done = await hub.start_effect(lamps, preset, speed, name, stops)
    if not done:
        raise BadRequest("None of these can run this effect.")
    return web.json_response({"done": len(done), "left": len(lamps) - len(done)})


async def post_effect_end(request):
    data = await body(request, "lamps")
    hub = ready(request)
    done, note = await hub.stop_effect(lamp_list(hub, data["lamps"]))
    if not done:
        raise BadRequest("These lamps are gone.")
    return web.json_response({"done": len(done), "note": note})


async def post_bridge(request):
    """Which of the action names in Home Assistant belong to this bridge, if neither it nor its name tells."""
    data = await body(request, "bridge", "actions")
    hub = ready(request)
    world = hub.world
    if type(data["bridge"]) is not str or type(data["actions"]) is not str:
        raise BadRequest("Unexpected bridge.")
    if data["bridge"] not in world.bridges or data["bridge"] in world.prefix or data["actions"] not in world.free_prefixes \
            or world.own_radio(data["bridge"]) or data["bridge"] in world.nodes:
        raise BadRequest("This has changed. Look again.")
    hub.store["prefixes"][data["bridge"]] = data["actions"]
    world.prefix[data["bridge"]] = data["actions"]
    world.free_prefixes.remove(data["actions"])
    save(hub)
    return web.json_response({"done": 1})


async def post_bridge_name(request):
    """{"bridge", "name": null or an empty one: the name it came with}"""
    data = await body(request, "bridge", "name")
    hub = ready(request)
    bridge, name = added_bridge(hub, data["bridge"]), data["name"]
    if name is not None and type(name) is not str:
        raise BadRequest("Unexpected name.")
    name = (name or "").strip() or None
    if name is not None and not calls.bridge_name(name):
        raise BadRequest(f"A name has at most {calls.BRIDGE_NAME_MAX} letters." if len(name) > calls.BRIDGE_NAME_MAX
                         else "This name has characters that can't be used.")
    await hub.set_bridge(bridge, "name_by_user", name)
    return web.json_response({"done": 1})


async def post_bridge_area(request):
    data = await body(request, "bridge", "area")
    hub = ready(request)
    bridge, area = added_bridge(hub, data["bridge"]), data["area"]
    if area is not None and (type(area) is not str or area not in hub.world.areas):
        raise BadRequest("Home Assistant does not have this area.")
    await hub.set_bridge(bridge, "area_id", area)
    return web.json_response({"done": 1})


async def post_bridge_restart(request):
    data = await body(request, "bridge")
    hub = ready(request)
    await hub.restart_bridge(added_bridge(hub, data["bridge"]))
    return web.json_response({"done": 1})


# -- networks: import and pairing ----------------------------------------------------------------------------------------

async def post_import_read(request):
    """Reads an export and shows what is in it. Nothing is saved yet."""
    data = fields(await large(request, 2 * importers.MAX_TEXT), "text", "password")
    text, password = data["text"], data["password"]
    if type(text) is not str or len(text) > importers.MAX_TEXT:
        raise BadRequest("This is too large for an export.")
    if password is not None and (type(password) is not str or len(password) > exporting.MAX_PASSWORD):
        raise BadRequest("Type the password of the file.")
    try:
        meshes = await asyncio.to_thread(importers.read, text, password)
    except exporting.NeedsPassword:
        return web.json_response({"needsPassword": True})
    except brmesh.ExportError as err:
        text = str(err)
        raise BadRequest(f"{text[0].upper()}{text[1:]}.") from None
    hub = request.app[HUB]
    for m in meshes:                         # what the user decides about. Not all at once: the add-on goes on answering in between
        m["shown"] = importers.targets(hub.networks, m, hub.bridges())
        m["matches"] = importers.matches(hub.world, hub.store, m)
        joins = preview_joins(hub, m)
        for match in m["matches"]:
            match["joins"] = joins.get(match["light"]) if match["by"] == "name" else None
        await asyncio.sleep(0)
    return web.json_response({"ticket": request.app[WAITING].put(meshes), "networks": [{
        "label": m["label"], "key": m["key"] is not None, "badKey": m["key_present"] and m["key"] is None, "keyLeftOut": m.get("key_left_out", False), "keyChange": m.get("change") is not None, "groups": list(m["groups"].values()),
        "lamps": [{"number": l["light_id"], "name": l["name"], "type": l["type_code"], "typeText": kind_text(l["type_code"]),
                   "group": m["groups"].get(l["group"])} for l in m["lights"]],
        "reserved": sorted({*m.get("removed", ()), *m.get("unsure", ())}),
        "skipped": [{"number": n if n is None or abs(n) < 2**31 else None, "name": name, "why": why} for n, name, why in m["skipped"]],
        "targets": m["shown"], "matches": m["matches"]} for m in meshes]})


def bring(networks, mesh, target, name, take, bridges):
    """Puts what was read into these networks. Returns the ID of the network and the numbers that stayed as they were."""
    lamps, key, reserved = importers.lamps_of(mesh), importers.key_of(mesh), {"removed": mesh.get("removed"), "unsure": mesh.get("unsure"), "change": mesh.get("change")}
    if target is None:
        return networks.add(name, key, lamps, mesh["groups"], wish=mesh.get("id"), **reserved), []
    return target, networks.merge(target, key, lamps, mesh["groups"], take, bridges=bridges, **reserved)


def by_name(matches, target, take):
    """{light: number} for the lights that get their number by their name."""
    others = importers.keeps_other(target, take)
    return {m["light"]: m["number"] for m in matches if m["by"] == "name" and m["number"] not in others}


def replaces(hub, mesh, target, take):
    """[(number, bridge, network)] of the lamps that lose their number if these are taken, as for hub.forget_number()."""
    before = hub.networks.get(target)
    return [(number, old.bridge, target) for old, number in replaced(before, importers.lamps_of(mesh), take, hub.bridges())] if before else []


def preview_joins(hub, mesh):
    """{light: the lamp it would be one with}, if this was saved as it is first shown. Also where the lamp stays out at first: the user may take it."""
    target, networks = mesh["shown"][0], hub.networks.trial()
    try:
        bring(networks, mesh, target["id"], target["name"], (), hub.bridges())
    except NotSaved:                         # saving will say so
        networks = hub.networks
    return hub.joining({m["light"]: m["number"] for m in mesh["matches"] if m["by"] == "name"}, networks,
                       replaces(hub, mesh, target["id"], {s["number"] for s in target["stays"]}))


async def post_import_save(request):
    """{"ticket", "network": which one of the preview, "target": id or null for a new one, "name", "lights": those to give their number,
    "take": the numbers where the lamp of the file replaces what is saved, "confirm"?: as with post_same}"""
    data = await body(request, "ticket", "network", "target", "name", "lights", "take", maybe=("confirm",))
    hub, waiting = request.app[HUB], request.app[WAITING]
    meshes = waiting.get(data["ticket"])
    if meshes is None:
        raise BadRequest("Too old. Read the export again.")
    mesh = meshes[whole(data["network"], 0, len(meshes) - 1)]
    if mesh is None:
        raise BadRequest("This network is saved already.")
    target, shown = ([t for t in some if t["id"] == data["target"]] for some in (importers.targets(hub.networks, mesh, hub.bridges()), mesh["shown"]))
    if not target or target != shown:        # the user decided about something else
        raise BadRequest("The networks have changed. Read the export again.")
    if not light_ids(data["lights"]):
        raise BadRequest("Unexpected fields.")
    take = data["take"]
    if type(take) is not list or not all(type(n) is int for n in take) or not set(take) <= {s["number"] for s in target[0]["stays"]}:
        raise BadRequest("Unexpected fields.")
    lamps, name = importers.lamps_of(mesh), a_name(data["name"]) if data["target"] is None else None
    numbers = {light: n for light, n in by_name(importers.matches(hub.world, hub.store, mesh), target[0], take).items() if light in data["lights"]}
    tried = hub.networks.trial()             # nothing is saved before the user knows which lights become one lamp by it
    bring(tried, mesh, data["target"], name, take, hub.bridges())
    others = replaces(hub, mesh, data["target"], take)
    hub.ask_to_import(numbers, tried, data["confirm"], others)
    network, stayed = bring(hub.networks, mesh, data["target"], name, take, hub.bridges())
    for other in others:
        hub.forget_number(*other)
    hub.store["numbers"].update(numbers)
    meshes[data["network"]] = None
    if not any(meshes):
        waiting.done(data["ticket"])
    if numbers:
        save(hub)
    changed = sum(s["number"] in take and s["kind"] in ("changed", "moved") for s in target[0]["stays"])
    return web.json_response({"network": network, "lamps": len(lamps) - len(stayed) - changed - sum(s["number"] in take and s["kind"] == "same" for s in target[0]["stays"]),
                              "changed": changed, "stayed": stayed, "numbers": len(numbers)})


async def post_block(request):
    """The `light:` block for the lamps of a network, or for one of them, which may be a removed one. key: the line for secrets.yaml, for lamps that are
    to be added. None without a key, and while it is changed: the bridges get the new one at the end of that. several: the line in secrets.yaml can be the
    key of another network. replace: the key was changed, and the old one is still in the configuration of a bridge."""
    data = await body(request, "network", "number")
    network = request.app[HUB].networks.get(data["network"])
    lamps = network and (network.lamps if data["number"] is None else [
        l for l in [*network.lamps, *(r.lamp for r in network.removed.values())] if l.number == data["number"]])
    if not lamps:
        raise BadRequest("There is no such lamp.")
    key = network.key if not network.change and (data["number"] is None or network.lamp(data["number"])) else None
    return web.json_response({"text": importers.block(lamps), "key": f'fastcon_mesh_key: "{key.hex()}"\n' if key else None,
                              "several": request.app[HUB].rekey.other_keys(network), "replace": bool(key and network.flash)}, headers={"Cache-Control": "no-store"})


async def post_start_over(request):
    """Puts a damaged file with the networks aside."""
    await body(request)
    request.app[HUB].networks.start_over()
    return web.json_response({"done": 1})


def a_name(value):
    if type(value) is not str or len(value) > 200:
        raise BadRequest("Type a name.")
    name = brmesh.clean_name(value, None) if value.strip() else ""
    if not re.search(r"\w", name):
        raise BadRequest("Type a name.")
    return name


async def post_pair_search(request):
    data = await body(request, "bridge", "network", "newNetwork", "number")
    hub = ready(request)
    number, network = whole(data["number"], 1, 255), data["network"]
    if type(data["bridge"]) is not str:
        raise BadRequest("Choose a bridge and a network.")
    if network is None:
        session = hub.pairing.search(data["bridge"], None, number, a_name(data["newNetwork"]))
    else:
        session = hub.pairing.search(data["bridge"], network, number)
    return web.json_response({"session": session.id})


async def post_pair_join(request):
    data = await body(request, "session", "lamp", "number", "name", "again")
    hub = ready(request)
    if type(data["lamp"]) is not str or type(data["again"]) is not bool:
        raise BadRequest("Unexpected fields.")
    hub.pairing.join(data["session"], data["lamp"], whole(data["number"], 1, 255), a_name(data["name"]), data["again"])
    return web.json_response({"done": 1})


async def post_pair_stop(request):
    data = await body(request, "session", "state")
    await request.app[HUB].pairing.stop(data["session"], data["state"])
    return web.json_response({"done": 1})


async def post_offer_mode(request):
    data = await body(request, "bridge", "mode", "minutes")
    if type(data["bridge"]) is not str or type(data["mode"]) is not str:
        raise BadRequest("Choose a pairing mode.")
    await ready(request).offers.set_mode(data["bridge"], data["mode"], whole(data["minutes"], 0, 1440))
    return web.json_response({"done": 1})


async def post_offer_accept(request):
    data = await body(request, "bridge", "lamp", "number", "name")
    if type(data["bridge"]) is not str or type(data["lamp"]) is not str:
        raise BadRequest("Unexpected fields.")
    await ready(request).offers.accept(data["bridge"], data["lamp"], whole(data["number"], 1, 255), a_name(data["name"]))
    return web.json_response({"done": 1})


async def post_offer_ignore(request):
    data = await body(request, "bridge", "lamp")
    if type(data["bridge"]) is not str or type(data["lamp"]) is not str:
        raise BadRequest("Unexpected fields.")
    await ready(request).offers.ignore(data["bridge"], data["lamp"])
    return web.json_response({"done": 1})


async def post_pair_end(request):
    data = await body(request, "bridge")
    hub = ready(request)
    if type(data["bridge"]) is not str:
        raise BadRequest("Unexpected bridge.")
    await hub.pairing.end_other(data["bridge"])
    return web.json_response({"done": 1})


async def page(request):
    """One of the files in web/, nothing else."""
    name = request.match_info.get("name") or "index.html"
    files = {f.name: f for f in WEB.iterdir() if f.suffix in TYPES}
    if name not in files:
        raise web.HTTPNotFound
    return web.Response(body=files[name].read_bytes(), content_type=TYPES[files[name].suffix], charset="utf-8")


def make_app(hub, preview_port=None):
    from . import bridge_keys_api, first_key_api, install_api, network_api, start_over_api                # they use this module
    app = web.Application(middlewares=[make_guard(preview_port)], client_max_size=MAX_BODY)
    app[HUB] = hub
    app[WAITING], app[start_over_api.BACKUPS] = importers.Waiting(), importers.Waiting()
    app.router.add_get("/api/state", get_state)
    app.router.add_get("/api/map/picture", get_picture)
    app.router.add_get("/api/map/frame", get_frame)
    for path, handler in {
        "light": post_light, "ask": lamp_action("ask"), "identify": lamp_action("identify"), "stats": lamp_action("read_stats"),
        "info": lamp_action("read_info"), "shows/play": post_play, "shows/pause": post_pause(True), "shows/resume": post_pause(False), "shows/stop": post_stop, "order": post_order,
        "lamp": post_lamp, "same": post_same, "way": post_way, "lamp/sender": post_sender, "map/picture": post_picture, "map/place": post_place, "map/source": post_source, "map/spot": post_spot, "bridge": post_bridge, "bridges/name": post_bridge_name, "bridges/area": post_bridge_area, "bridges/restart": post_bridge_restart, "import/read": post_import_read, "import/save": post_import_save, "networks/block": post_block,
        "networks/start-over": post_start_over, **network_api.ROUTES, **bridge_keys_api.ROUTES, **first_key_api.ROUTES, **start_over_api.ROUTES, **install_api.ROUTES,
        "pair/search": post_pair_search, "pair/join": post_pair_join, "pair/stop": post_pair_stop, "pair/end": post_pair_end,
        "offer/mode": post_offer_mode, "offer/accept": post_offer_accept, "offer/ignore": post_offer_ignore,
        "area": post_area, "effects/start": post_effect, "effects/stop": post_effect_end,
    }.items():
        app.router.add_post(f"/api/{path}", handler)
    support.add_routes(app, hub, body, BadRequest)
    app.router.add_get("/", page)
    app.router.add_get("/{name}", page)

    async def start(_):
        hub.history.begin(version())
        await hub.start()
        hub.pairing.resume()

    async def stop(_):
        await hub.stop()
        hub.history.end()
    app.on_startup.append(start)
    app.on_shutdown.append(stop)     # before the server waits for open requests: this ends them, and saves the settings
    app.on_cleanup.append(stop)      # again, for what those requests still changed
    return app
