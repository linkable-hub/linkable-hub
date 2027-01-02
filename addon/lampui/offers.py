# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""What a bridge does with a lamp that offers itself for pairing (its pairing mode), and the lamps that wait for an answer.

The bridge decides and pairs (components/fastcon/fastcon_pairing_mode.cpp); this shows it and passes on what the user says. As in
pairing.py the page gets handles and the last four characters of a device ID, never the whole one.
"""
import math
import re
import secrets
import time

from .calls import AUTO_S, PAIRING_MODE, Call
from .pairing import APART, Problem, kind_text
from .removal import in_slot

SENSOR = "FastCon pairing offers"
MODE, ACCEPT, IGNORE = PAIRING_MODE, "fastcon_offer_accept", "fastcon_offer_ignore"
WAITING = ("ask", "unsure", "failed")
ENDS_S = 15              # the bridge starts its time after ours, and its word that it is over takes a moment
OLD_S = 31 * 60          # a bridge forgets an offer 30 minutes after the last answer of the lamp (OFFER_KEEP_MS), and a paired lamp gives none


def report(there, bridge):
    """{"mode", "after": the mode that follows automatic pairing or None (older firmware: also "auto", without an end), "lamps": [(number, device ID, type, signal, state, reason)]} or None."""
    mode, bar, rest = (there._sensor(bridge, SENSOR)[0] or "").partition("|")
    found = re.fullmatch(r"(?:(timed):)?(never|ask|auto)", mode)
    if not bar or not found:
        return None
    lamps = []
    for entry in rest.split(";"):
        e = re.fullmatch(r"(\d{1,3}),([0-9a-f]{12}),(\d{1,5}),(-?\d{1,3}),(ask|pairing|paired|unsure|failed),([a-z_]*)", entry, re.A)
        if e:
            lamps.append((int(e[1]), e[2], int(e[3]), int(e[4]), e[5], e[6]))
    return {"mode": "timed" if found[1] else found[2], "after": found[2] if found[1] else None, "lamps": lamps}


class Offers:
    def __init__(self, hub):
        self.hub = hub
        self.permit = None       # for the allow-list: (action name prefix, device ID) that may be answered right now
        self.handles = {}        # (bridge, device ID) -> handle
        self.old = {}            # (bridge, device ID) -> ((number, state, reason), when it was paired) of an offer that is older than the pairing of this lamp from here
        self.runs = {}           # bridge -> [when automatic pairing was started from here, whether the bridge has said so since]

    def able(self, bridge):
        there = self.hub.there()
        prefix = there.prefix.get(bridge)
        return bridge in there.bridges and there.online(bridge) is True and not there.no_key(bridge) and not self.hub.first_key.moves(bridge) and all(f"{prefix}_{a}" in there.services for a in (MODE, ACCEPT, IGNORE))

    def paired(self, device_id):
        """This lamp was just paired from here (pairing.py). The bridge goes on listing its offer until it restarts or 30 minutes have passed, and so does another
        bridge that heard it: nothing tells them. Such an offer is no new lamp. One that comes later is: then the lamp was reset.
        If that was soon, its answers keep the old offer going, and it looks the same. So it is a new one too if it is still there after OLD_S."""
        there = self.hub.world
        for bridge in there.bridges if there else ():
            for number, lamp, _, _, state, reason in (report(there, bridge) or {"lamps": ()})["lamps"]:
                if lamp == device_id and state in WAITING:
                    self.old[bridge, lamp] = (number, state, reason), time.monotonic()

    def look(self):
        """With all news: an offer that was gone in between, or is another one now, is a new one. So it is after a time in which the bridge was away."""
        listed = {(b, l[1]): (l[0], *l[4:]) for b in {b for b, _ in self.old} if b in self.hub.world.bridges for l in (report(self.hub.world, b) or {"lamps": ()})["lamps"]}
        self.old = {k: (offer, at) for k, (offer, at) in self.old.items() if listed.get(k) == offer}
        for bridge, run in list(self.runs.items()):
            found = report(self.hub.world, bridge) if bridge in self.hub.world.bridges else None
            if found and found["mode"] == "timed":
                run[1] = True
            elif found and run[1]:
                del self.runs[bridge]          # it is over. Another one is not from here

    def missed(self):
        """Home Assistant was away, and with it what the bridges said meanwhile."""
        self.old.clear()
        self.runs.clear()

    def left(self, bridge):
        """Minutes, rounded up, that automatic pairing goes on. None: not known, for example if it was started in Home Assistant."""
        seconds = AUTO_S - (time.monotonic() - self.runs[bridge][0]) if bridge in self.runs else -ENDS_S
        return max(1, math.ceil(seconds / 60)) if seconds > -ENDS_S else None

    def _is_new(self, bridge, device_id):
        """Not if the lamp is being paired right now, or was. If the user has removed it since then, it may be on its way back."""
        session = self.hub.pairing.session
        if session and session.state == "joining" and session.lamp.device_id == device_id:
            return False
        _, at = self.old.get((bridge, device_id), (None, None))
        return at is None or time.monotonic() - at > OLD_S or not self.hub.networks.places(device_id)

    async def _call(self, bridge, action, **data):
        if self.hub.install.busy(bridge):
            raise Problem(self.hub.install.busy(bridge))
        prefix = self.hub.there().prefix[bridge]
        self.permit = (prefix, data["lamp"]) if "lamp" in data else None
        try:
            await self.hub.call(Call("esphome", f"{prefix}_{action}", data))
        finally:
            self.permit = None

    async def set_mode(self, bridge, mode):
        """Automatic is always for AUTO_S, from now on."""
        found = report(self.hub.there(), bridge) if self.able(bridge) else None
        if found is None:
            raise Problem("This bridge can't pair, or is offline.")
        if mode not in ("never", "ask", "auto"):
            raise Problem("Choose a pairing mode.")
        there = self.hub.there()
        older = f"{there.prefix[bridge]}_{MODE}" in there.in_minutes

        def how(m):
            return {"mode": m, "minutes" if older else "seconds": (AUTO_S // 60 if older else AUTO_S) if m == "auto" else 0}

        if mode != "auto":
            await self._call(bridge, MODE, **how(mode))
            self.runs.pop(bridge, None)
            return
        if "auto" in (found["mode"], found["after"]):
            await self._call(bridge, MODE, **how("ask"))         # else older firmware goes back to automatic without an end
        self.runs[bridge] = [time.monotonic(), False]
        try:
            await self._call(bridge, MODE, **how(mode))
        except BaseException:
            self.runs.pop(bridge, None)
            raise

    def _find(self, bridge, handle):
        found = report(self.hub.there(), bridge) if self.able(bridge) else None
        device_id = next((d for (b, d), h in self.handles.items() if b == bridge and h == handle), None)
        lamp = next((l for l in found["lamps"] if l[1] == device_id and l[4] in WAITING and self._is_new(bridge, device_id)), None) if found else None
        if lamp is None:
            raise Problem("This lamp is not waiting any more.")
        return lamp

    def _slot(self, bridge, number):
        """Whether a lamp that the bridge offers with this number has a light in a lamp slot already. Only a lamp that was paired before is offered with a number in use."""
        return any(in_slot(self.hub.there().every[i]) for i in self.hub._lights_at(number, {bridge}))

    async def accept(self, bridge, handle, number, name):
        own, device_id = self._find(bridge, handle)[:2]
        if self.hub.there().apart(bridge):
            raise Problem(APART)
        if number != own and number in self.hub.pairing.used_at(bridge):
            raise Problem(f"Number {number} is in use on this bridge. Choose another.")
        name = name.strip()
        mine = {number} if number == own and self._slot(bridge, own) else set()
        if mine or self.hub.pairing._makes_light(bridge, number):        # else nothing gets this name. The bridge would pair the lamp, and call it "Lamp N"
            self.hub.pairing.check_name(bridge, device_id, name, mine)
        await self._call(bridge, ACCEPT, lamp=device_id, light_id=number, name=name)

    async def ignore(self, bridge, handle):
        await self._call(bridge, IGNORE, lamp=self._find(bridge, handle)[1])

    def view(self):
        """[{"bridge", "name", "able", "mode", "after", "left", "lamps": [...]}] of the bridges that have pairing modes."""
        there, out, seen = self.hub.there(), [], set()
        for b in there.bridges:
            if there.own_radio(b) or SENSOR not in there.sensors[b]:
                continue
            found = report(there, b)
            lamps = []
            for number, device_id, kind, signal, state, reason in found["lamps"] if found else []:
                if not self._is_new(b, device_id):
                    continue
                key = (b, device_id)
                seen.add(key)
                handle = self.handles.setdefault(key, secrets.token_hex(4))
                lamps.append({"handle": handle, "end": device_id[-4:], "type": kind, "typeText": kind_text(kind), "number": number or None,
                              "signal": signal, "state": state, "reason": reason, "waits": state in WAITING, "slot": self._slot(b, number)})
            out.append({"bridge": b, "name": there.bridge_name(b), "able": self.able(b), "mode": found and found["mode"], "after": found and found["after"], "left": self.left(b) if found and found["mode"] == "timed" else None,
                        "full": self.hub.pairing.full(b), "used": sorted(self.hub.pairing.used_at(b)), "lamps": lamps})
        self.handles = {k: h for k, h in self.handles.items() if k in seen}
        return out
