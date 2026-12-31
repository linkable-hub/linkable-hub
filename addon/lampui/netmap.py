# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The network map: which bridge hears which lamp, and how well. No input or output here, so it is easy to test.

Lamps pass messages on to each other without routes, and all of them send from one shared address (docs/protocols/fastcon.md, "Forward flag and link
statistics"). So nobody can know which lamp reaches which lamp, and there is no such line here: only bridge to lamp and bridge to bridge.
"""
ENOUGH = 5                   # questions before a line gets a verdict. An estimate, like the next two
GOOD, FAIR = 80, 50          # percent of the questions that were answered
RECENT = 16                  # the bridge's rate is about its last so many questions (components/fastcon/fastcon_linkstats.h)
OLD_MS = 60 * 60_000         # the add-on reads the counts every few minutes while somebody looks, so older ones are from before
CHANGES = 3                  # so many changes of the bridge in a day: the lamp goes back and forth


def quality(asked, answered, rate=None):
    """"good", "fair", "poor", "none" (no answer), or None: too few questions to say anything."""
    if asked is None or answered is None or asked < ENOUGH:
        return None
    share = rate if rate is not None else 100 * answered / asked
    return "good" if share >= GOOD else "fair" if share >= FAIR else "poor" if share > 0 else "none"


def route(direct, relayed):
    """"direct": the lamp answered questions that other lamps do not pass on. "relayed": it answers only if they may. None: the counts do not show it.
    direct, relayed: [answered, asked] or None."""
    if direct and direct[0]:
        return "direct"
    return "relayed" if direct and direct[1] >= ENOUGH and relayed and relayed[0] else None


def _before_move(store, bridge, at):
    """Whether this was measured before the bridge itself moved. Without a time there is nothing to judge."""
    return at is not None and at <= store["moved"].get(bridge, -1)


def line(world, bridge, number, store, now):
    """What one bridge has measured of one lamp."""
    known = world._signal(bridge, number, store) if number else {}
    stats = store["stats"].get(f"{bridge}/{number}") or {}
    asked, answered = stats.get("queries"), stats.get("answered")
    if not stats and not world._shares_questions(bridge):        # those reports count the other bridge's questions too
        asked, answered = known.get("queries"), known.get("answered")
    direct, relayed, spread, at = stats.get("direct"), stats.get("relay"), stats.get("rssi"), stats.get("at") or known.get("at")
    earlier = None if known.get("heardAt") else store["earlier"].get(f"{bridge}/{number}")      # its counts do not say it any more
    heard, moved = known.get("heardAt"), _before_move(store, bridge, max((t for t in (at, known.get("heardAt")) if t), default=None))
    if not moved and _before_move(store, bridge, at):            # counted at the old place, but heard at the new one: only the signal still fits
        asked = answered = direct = relayed = spread = None
        stats, at = {}, heard
    return {"bridge": bridge, "asked": asked, "answered": answered, "recent": stats.get("rate") if (asked or 0) > RECENT else None,
            "quality": quality(asked, answered, stats.get("rate")), "direct": direct, "relayed": relayed, "route": route(direct, relayed), "replyMs": stats.get("replyMs"),
            "signal": spread[1] if spread else known.get("signal"), "spread": spread, "heardAt": heard, "earlier": earlier, "restarted": bool(earlier and stats.get("restarted")),
            "old": moved or world.online(bridge) is False or at is not None and now - at > OLD_MS, "moved": moved}


def lamp(world, lead, store, now):
    """The lines of one lamp: from each bridge that has a light for it, and from linked ones that know something about it."""
    lines = {}
    for way in world.ways(lead):
        number, own = world.number(way, store), world.lamps[way]["device_id"]
        for bridge in world.network(own):
            found = line(world, bridge, number, store, now)
            if way in world.bluetooth:                           # the add-on's own Bluetooth has no counts, only answers
                found["heardAt"] = max((t for t in (found["heardAt"], (store["replies"].get(way) or {}).get("at")) if t), default=None)
            if bridge == own or bridge not in lines and (found["asked"] or found["heardAt"] or found["earlier"] or found["signal"] is not None):
                lines[bridge] = {**found, "light": bridge == own}
    return {"id": lead, "lines": list(lines.values())}


def link(world, store, a, b):
    """The line between two linked bridges. Each end says for itself whether it hears the other one."""
    ends = [{"bridge": i, **{k: (world.bridge_view(i)["link"] or {}).get(k) for k in ("up", "rssi", "heardAt")}} for i in (a, b)]
    for e in ends:
        e["moved"] = any(_before_move(store, i, e["heardAt"]) for i in (a, b))
        e["old"] = e["moved"] or world.online(e["bridge"]) is False
    said = [e["up"] for e in ends]                               # None at a bridge that is offline
    return {"ends": ends, "up": False if False in said else True if True in said else None, "old": any(e["old"] for e in ends)}


def view(world, store, now, changes=None):
    """changes: how often the add-on went to another bridge by itself for this lamp in the last day (History.way_changes), or None."""
    pairs = {tuple(sorted((b, world.partner(b)))) for b in world.bridges if world.partner(b)}
    leads = [i for i in world.lamps if world.leader(i) == i and world.kind(i, store) != "group"]
    lamps = [world._safely(lambda i=i: lamp(world, i, store, now), lambda i: {"id": i, "lines": []}, i) for i in leads]
    for one in lamps:
        count = changes(one["id"]) if changes else 0
        one["changes"] = count if count >= CHANGES else None
        for name, table in (("spot", "places"), ("ground", "ground")):
            one[name] = next((p for w in world.ways(one["id"]) if (p := store[table].get(w))), None)
    return {"lamps": lamps, "links": [l for a, b in sorted(pairs) if (l := world._safely(lambda a=a, b=b: link(world, store, a, b), lambda _: None, a))], "spots": {b: store["places"].get(b) for b in world.bridges},
            "ground": {b: store["ground"].get(b) for b in world.bridges}, "enough": ENOUGH, "recent": RECENT}
