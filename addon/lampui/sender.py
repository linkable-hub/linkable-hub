# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Which bridge sends a lamp's commands, and what can be chosen (docs/BRIDGE_LINK.md). No input or output here.

There are two ways to choose. Two linked bridges: the one that has the light sends itself or lets the other one send ("this", "other"), which it
remembers itself. A lamp that has a light at several bridges (twins.py): the add-on uses one of these lights (the pins of the store).
"""
from dataclasses import dataclass

ACTION = "fastcon_send_from"
ROUTES = ("this", "other")       # what the add-on understands. Newer firmware may say more, such as "auto"; that counts as not known
WHY = ("no_link", "lamp_type", "group")


@dataclass(frozen=True)
class Step:
    """What it takes to choose a bridge. None: not needed.
    light, route: tell the bridge of this light ("default": as its configuration says); pin: use this light from now on; left: what stays as it was."""
    light: str | None = None
    route: str | None = None
    pin: str | None = None
    left: str | None = None


def told(world, light, store):
    """What the light's bridge said of its route: (one of ROUTES or None, one of WHY or None, whether it said anything)."""
    entity = world.reported(light, store) or {}
    return entity.get("from"), entity.get("why"), "from" in entity


def action(world, device):
    """The bridge's action for it, or None."""
    name = f"{world.prefix.get(device)}_{ACTION}"
    return name if device in world.prefix and name in world.services else None


def _other_name(world, device):
    """What to call the other end of this bridge's link. It need not be a bridge that the add-on knows, or can name."""
    other, apart = world.partner(device), world.apart(device)
    return world.bridge_name(other) if other else apart["names"][0] if apart and apart["sure"] else f"the bridge linked to {world.bridge_name(device)}"


def _problem(world, light, store):
    """Why this light's bridge can't be told to let the other one send, or None."""
    device = world.lamps[light]["device_id"]
    name, other = world.bridge_name(device), world.partner(device)
    route, why, said = told(world, light, store)
    if world.kind(light, store) == "group" or why == "group":
        return "Each lamp of a group has its own choice."
    if light in world.bluetooth:
        return "This computer's Bluetooth sends for this light itself."
    if not world.has_link(device):
        return f"{name} is not linked to another bridge."
    if world._role(device) == "secondary":
        return f"This light is at {name}. Only a light at {_other_name(world, device)} can use either bridge."
    if not other:
        apart = world.apart(device)
        return f"Add {apart['names'][0]} first." if apart and apart["sure"] else f"The add-on can't tell which bridge {name} is linked to."
    if not action(world, device):
        return f"{name} needs newer firmware for this."
    if world.online(device) is False:
        return f"{name} is offline."
    if why == "lamp_type":
        return f"Lamps of this type can only be controlled from {name}."
    if why == "no_link":
        return f"{name} is not set up to use a second bridge."
    return None if route else f"{name} has told a choice that this add-on doesn't know. Update the add-on." if said else f"{name} doesn't offer this for this light."


def _place(world, light, store):
    """The bridge that sends what goes to this light, or None if its bridge doesn't tell, or the add-on has no such bridge (_unnamed)."""
    device = world.lamps[light]["device_id"]
    other, (route, why, _) = world.partner(device), told(world, light, store)
    if not world.has_link(device) or light in world.bluetooth or world._role(device) == "secondary" or why in ("lamp_type", "no_link"):
        return device
    if world.kind(light, store) == "group":
        return None                                  # every lamp of it from its own bridge
    return {"this": device, "other": other}.get(route)


def _unnamed(world, light, store):
    """What to call the bridge that sends for this light, if it is none of the added ones. Else None."""
    device = world.lamps[light]["device_id"]
    away = told(world, light, store)[0] == "other" and not world.partner(device) and world.has_link(device) and world.kind(light, store) != "group"
    return _other_name(world, device) if away and light not in world.bluetooth and world._role(device) != "secondary" else None


def _lonely(world, light, store):
    """Nothing to say of this light's bridge: there is no other one, added or not."""
    device = world.lamps[light]["device_id"]
    return light in world.bluetooth or sum(not world.own_radio(b) for b in world.bridges) < 2 and (
        world.kind(light, store) == "group" or world._role(device) == "secondary" or not (_unnamed(world, light, store) or world.apart(device)))


def _devices(world, ways):
    """The bridges in question: those that have a light for the lamp, and the other end of a link."""
    own = [world.lamps[w]["device_id"] for w in ways]
    return list(dict.fromkeys([*own, *(other for d in own if (other := world.partner(d)))]))


def view(world, lead, store):
    """For the page: {"now": the chosen bridge or None if nobody tells, "by": what to call it if it is none of the added ones, "choices": [{"id", "name", "signal"}], "can", "why": why not, "note"}, or None
    if there is only one bridge. note: something to know about it now, or None."""
    ways, used = world.ways(lead), world.way(lead)
    if len(ways) < 2 and _lonely(world, lead, store):
        return None
    number = next((n for w in (used, *ways) if (n := world.number(w, store))), None) if world.kind(lead, store) != "group" else None
    problem, now, by = _problem(world, used, store), _place(world, used, store), _unnamed(world, used, store)
    can, note = problem is None or len(ways) > 1, None
    here = world.lamps[used]["device_id"]
    if (by or now and now != here) and world.bridge_view(here)["link"]["up"] is False:
        note = f"The link is down, so {world.bridge_name(here)} sends until it is back."
    return {"now": now, "by": by, "choices": [{"id": d, "name": world.bridge_name(d), "signal": world._signal(d, number, store)["signal"] if number else None}
                                    for d in _devices(world, ways) if len(ways) < 2 or step(world, lead, d, store)],
            "can": can, "why": None if can else problem, "note": note}


def _routed(world, ways, store):
    """Those of these lights whose bridge can let the other one send."""
    return [w for w in ways if _problem(world, w, store) is None]


def step(world, lead, bridge, store):
    """What to do so that this bridge sends the lamp's commands, or None if that can't be chosen."""
    ways = world.ways(lead)
    own = next((w for w in ways if world.lamps[w]["device_id"] == bridge), None)
    for routed in _routed(world, ways, store):
        device = world.lamps[routed]["device_id"]
        if bridge in (device, world.partner(device)):
            return Step(routed, "this" if bridge == device else "other", (own or routed) if len(ways) > 1 else None)
    return Step(pin=own, left=_left(world, [w for w in ways if bridge in world.network(world.lamps[w]["device_id"]) and _place(world, w, store) != bridge], store)) \
        if own and len(ways) > 1 else None


def _left(world, ways, store):
    """What the bridges of these lights go on doing, as they can't be told now. None: nothing is left."""
    for light in ways:
        device = world.lamps[light]["device_id"]
        if _unnamed(world, light, store):
            return f"{world.bridge_name(device)} still lets {_other_name(world, device)} send. The add-on can't change that now."
        if told(world, light, store)[0] and world.online(device) is False:
            return f"{world.bridge_name(device)} is offline and keeps its own choice. Choose again when it is back."
    return None


def automatic(world, lead, store):
    """The steps back to where nobody has chosen: each of its lights as its bridge's configuration says."""
    ways = world.ways(lead)
    return [*(Step(w, "default") for w in _routed(world, ways, store)), Step(left=_left(world, ways, store))]
