# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""One lamp, one entry: which lights of Home Assistant are the same lamp at several bridges, and which of these ways is used.

Same lamp: only if it is sure. A number alone is not (two mesh networks can both have a lamp 5), and a name is not. No input or output here.
"""
from dataclasses import dataclass

HOUR_MS = 3_600_000
RECENT_MS = 30 * 60_000      # heard this lately: the way works
FRESHER_MS = 10 * 60_000     # and the other one has not heard the lamp for so much longer
STRONGER_DB = 10             # a signal changes by a few dB all the time
HOLD_MS = 10 * 60_000        # a way that works is kept at least this long
WHY = ("first", "offline", "silent", "unheard", "signal", "pinned")


def pair(a, b):
    """The key of two lights in the store."""
    return "|".join(sorted((a, b)))


def basis(world, store, networks):
    """All that Twins looks at. While this stays the same, so do the twins."""
    return (list(world.lamps), {b: world.partner(b) for b in world.bridges}, *(dict(store[t]) for t in TABLES),
            [(n.id, [(l.number, l.bridge) for l in n.lamps], [r.lamp.bridge for r in n.removed.values()], set(n.unsure)) for n in networks])


TABLES = ("numbers", "kinds", "entities", "same")        # what the store says about it


class Twins:
    """ways: leader -> all lights that are this lamp. The leader's ID stands for the lamp; it does not change with the way that is used."""

    def __init__(self, world, store, networks=()):
        """networks: the saved ones (networks.Network)."""
        self.world, self.store, self.networks = world, store, list(networks)
        self.lamps = sorted((i for i in world.lamps if world.kind(i, store) != "group"), key=lambda i: (i in world.bluetooth, i))
        self.place = {lamp: at for at, lamp in enumerate(self.lamps)}
        self.partners = {b: world.partner(b) for b in world.bridges}
        self.numbers = {i: self._sure_number(i) for i in self.lamps}
        self.paired = {b: self._paired(b) for b in world.bridges}
        self.saved = {i: self._saved(i) for i in self.lamps}
        self.leader = {i: i for i in world.lamps}
        self.ways = {i: [i] for i in world.lamps}
        self.why = {}                # light -> how it came to the leader's lamp: "network", "link" or "user"
        self._unsaid = None          # the twins if the user had never told two lights apart
        self._join()

    def device(self, lamp):
        return self.world.lamps[lamp]["device_id"]

    def _sure_number(self, lamp):
        """None also if the user and the bridge say different numbers."""
        number, told = self.world.number(lamp, self.store), self.world.reported_number(lamp, self.store)
        return None if told and number != told else number

    def _paired(self, bridge):
        """The networks that this bridge or its partner has paired a lamp in: it has their key."""
        near = {bridge, self.partners[bridge]} - {None}
        return {n.id for n in self.networks if any(l.bridge in near for l in (*n.lamps, *(r.lamp for r in n.removed.values())))}

    def _saved(self, lamp):
        """(network, number) of the saved lamp that this light surely is, or None."""
        number = self.numbers[lamp]
        if lamp in self.world.bluetooth:
            return self.world.own_lamp(lamp)
        for bridge in (self.device(lamp), self.partners[self.device(lamp)]) if number else ():       # its own bridge has paired it, or the linked one
            found = [n.id for n in self.networks if bridge and number not in n.unsure and any(l.number == number and l.bridge == bridge for l in n.lamps)]
            if found:
                return (found[0], number) if len(found) == 1 else None
        return None

    def _nets(self, lamp):
        """The networks that this light can be in, or an empty set if nobody knows."""
        return {self.saved[lamp][0]} if self.saved[lamp] else self.paired[self.device(lamp)]

    def _known(self, lamp):
        """Every number that somebody gives this light: the user's and the bridge's."""
        return {self.world.number(lamp, self.store), self.world.reported_number(lamp, self.store)} - {None}

    def _numbers_differ(self, a, b):
        one, other = self._known(a), self._known(b)
        return bool(one and other) and len(one | other) > 1

    def _nets_differ(self, a, b):
        one, other = self._nets(a), self._nets(b)
        return bool(one and other and not one & other)

    def sure(self, a, b):
        """Why these two are surely the same lamp, whatever the user says, or None."""
        alike = self.numbers.get(a) and self.numbers[a] == self.numbers.get(b) and self.device(a) != self.device(b)
        return self._same(a, b) if alike else None

    def broken(self, after):
        """[(light, light)]: surely one lamp here, but two in those other twins."""
        return [(a, b) for ways in self.ways.values() for at, a in enumerate(ways) for b in ways[at + 1:] if after.leader[a] != after.leader[b] and self.sure(a, b)]

    def told_apart(self, lead):
        """[(lights of the other lamps, pairs)]: what the user has told apart from this lamp, by what goes back together. Lights that were one lamp
        before that come back all at once."""
        said = [key.split("|") for key, word in self.store["same"].items() if word == "not"]
        said = [(a, b) for a, b in said if a in self.leader and b in self.leader]
        if not any(lead in (self.leader[a], self.leader[b]) for a, b in said):
            return []
        if self._unsaid is None:
            kept = {key: word for key, word in self.store["same"].items() if word != "not"}
            self._unsaid = Twins(self.world, {**{t: self.store[t] for t in TABLES}, "same": kept}, self.networks)
        whole, rows = set(self._unsaid.ways[self._unsaid.leader[lead]]), {}
        for a, b in said:
            if a in whole and b in whole:
                rows.setdefault(None, []).append((a, b))
            elif lead in (self.leader[a], self.leader[b]):
                mine, other = (a, b) if self.leader[a] == lead else (b, a)
                rows.setdefault(self.leader[other], []).append((mine, other))
        return [([self.leader[i] for i in whole if self.leader[i] != lead] if other is None else [other], pairs) for other, pairs in rows.items()]

    def _same(self, a, b):
        """Why these two with the same number are surely the same lamp, or None."""
        if self.saved[a] and self.saved[a] == self.saved[b]:
            return "network"
        # The link itself speaks of a lamp by its number alone, so linked bridges mean the same lamp by it.
        return "link" if self.partners[self.device(a)] == self.device(b) else None

    def _apart(self, a, b, by_user):
        """Whether something keeps the lamps of these two lights apart. by_user: that may overrule what the saved networks say."""
        return any(self.store["same"].get(pair(x, y)) == "not" or self.device(x) == self.device(y) or self._numbers_differ(x, y)
                   or not by_user and self._nets_differ(x, y) for x in self.ways[self.leader[a]] for y in self.ways[self.leader[b]])

    def _tie(self, a, b, why):
        one, other = sorted((self.leader[a], self.leader[b]), key=self.place.get)
        if one == other or self._apart(a, b, why == "user"):
            return
        for lamp in self.ways[other]:
            self.leader[lamp] = one
            self.why.setdefault(lamp, why)
        self.ways[one] = sorted(self.ways[one] + self.ways.pop(other), key=self.place.get)

    def _pairs(self, key):
        """Pairs of lights at different bridges that have the same key."""
        by_key = {}
        for lamp in self.lamps:
            if key(lamp):
                by_key.setdefault(key(lamp), []).append(lamp)
        return [(a, b) for some in by_key.values() for at, a in enumerate(some) for b in some[at + 1:] if self.device(a) != self.device(b)]

    def _join(self):
        for key, word in self.store["same"].items():         # first what the user said
            a, _, b = key.partition("|")
            if word == "same" and a in self.place and b in self.place:
                self._tie(a, b, "user")
        for a, b in self._pairs(self.numbers.get):
            why = self._same(a, b)
            if why:
                self._tie(a, b, why)

    def questions(self):
        """[(light, light, "number" or "name")]: perhaps the same lamp. Each two lamps once."""
        found, asked = [], set()
        for why, key in (("number", self.numbers.get), ("name", lambda i: self.world.lamp_name(i).strip().casefold())):
            for a, b in self._pairs(key):
                lamps = pair(self.leader[a], self.leader[b])
                if self.leader[a] != self.leader[b] and lamps not in asked and not self._apart(a, b, False):
                    asked.add(lamps)
                    found.append((a, b, why))
        return found


# -- the best way ------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Way:
    """What is known about reaching the lamp through this light."""
    id: str
    ok: bool                     # Home Assistant can send to it
    failed: bool = False         # the lamp did not answer through it, or the last command did not get through
    heard_at: int | None = None  # when the lamp was last heard there
    signal: int | None = None


def choose(ways, now, current=None, since=0, pinned=None):
    """(ID, reason) of the way to use. ways: in the order that counts if nothing else does. current: the one used until now, since when.
    reason: one of WHY, or None if it stays."""
    by_id = {w.id: w for w in ways}
    if pinned in by_id and by_id[pinned].ok:
        return pinned, None if pinned == current else "pinned"
    if current not in by_id:             # of equals, max() takes the first
        return max(ways, key=lambda w: (w.ok, not w.failed, _recent(w, now), -999 if w.signal is None else w.signal)).id, "first"
    used, why = by_id[current], None
    for way in ways:
        reason = way.id != used.id and _better(way, used, now, since)
        if reason:
            used, why = way, reason
    return used.id, why


def _recent(way, now):
    return way.heard_at is not None and now - way.heard_at <= RECENT_MS


def _better(way, used, now, since):
    """Why to change to this way, or None. One that does not work is left at once; one that does is kept a while, so that it does not go back and forth."""
    if way.ok != used.ok:
        return "offline" if way.ok else None
    if way.failed != used.failed:
        return "silent" if used.failed else None
    if now - since < HOLD_MS:
        return None
    if _recent(way, now) != _recent(used, now):
        return "unheard" if _recent(way, now) and way.heard_at - (used.heard_at or 0) >= FRESHER_MS else None
    return "signal" if None not in (way.signal, used.signal) and way.signal - used.signal >= STRONGER_DB else None
