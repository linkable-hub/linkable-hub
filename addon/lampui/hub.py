# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Talks to Home Assistant (LiveHub) or to a saved snapshot (FixtureHub). All commands go through Hub.call()."""
import asyncio
import copy
import hashlib
import json
import logging
import re
import time
import traceback
import zlib
from dataclasses import replace
from datetime import datetime, timezone
from itertools import count, zip_longest

import aiohttp

from . import calls, imagery, netmap, offers, removal, sender, shows, twins, world
from .bridge_keys import BridgeKeys
from .calls import GET_KEYS, AreaChange, BridgeChange, Call, NotReady, NotTaken, Refused, check, check_area, check_ask, check_bridge
from .first_key import FirstKey
from .history import EVENTS as MORE_EVENTS, History
from .install import Install, PreviewInstall
from .networks import Networks
from .offers import Offers
from .pairing import NO_KEY, Pairing, Problem, bare, kind_text
from .picture import Picture
from .rekey import Rekey
from .removal import Removal
from .shows import Shows
from .start_over import StartOver
from .store import VERDICTS, good_entity, good_spot
from .twins import pair

LOG = logging.getLogger("lampui.hub")
LAMPS_PER_CALL = 16          # more light commands at once can overflow the bridge's queue (docs/protocols/fastcon.md)
STATS_AFTER_ASK_S = (5, 10, 15)
STATS_EVERY_S = 300
QUIET_WAIT_S = 3             # a command waits so long until the other bridges have stopped resending older ones
QUIET_EVERY_S = 60           # for one lamp at one bridge
ANSWER_WAIT_S = 5            # for a bridge's word that it took the choice of a bridge
SURE = {"link": "linked bridges, same number", "network": "same network and number"}
ASK_LINES = 10               # lamps that one question names
STOP_WAIT_S = 3              # Stop tells after this time who has not answered yet
IDENTIFY_TIMES = 3
IDENTIFY_JOBS = 4            # the bridge refuses further ones without telling (IDENTIFY_JOBS_MAX)
IDENTIFY_JOB_MS = (2 * IDENTIFY_TIMES + 1) * 700

TOLD = ("stats", "info", "reports", "earlier")      # what bridges told, by bridge and lamp number


def now_ms():
    return int(time.time() * 1000)


class TokenRefused(NotReady):
    """Home Assistant did not accept the add-on's token."""


def home_of(states):
    """The place that is set as home in Home Assistant, or None."""
    for state in states:
        if world.good_state(state) and str(state.get("entity_id")).split(".") == ["zone", "home"]:
            spot = {"lat": state["attributes"].get("latitude"), "lon": state["attributes"].get("longitude")}
            return spot if good_spot(spot) and any(spot.values()) else None          # 0, 0: nobody has set it
    return None


def newer(state, other):
    a, b = world.millis(state.get("last_updated")), world.millis(other.get("last_updated"))
    return a is not None and b is not None and a > b


def where(err):
    """An unexpected error for the log: its kind and place, without its text, which may hold a lamp's name."""
    last = traceback.extract_tb(err.__traceback__)[-1:]
    return " ".join([type(err).__name__, *(f"at {f.name}:{f.lineno}" for f in last)])


class Busy(Exception):
    """More than the bridge can take at a time. The text is shown to the user."""


class PartlyDone(Exception):
    """Home Assistant took only some of the calls. The text is shown to the user."""


class Stopped(Exception):
    """Somebody pressed Stop before this could start. The text is shown to the user."""

    def __init__(self, text="Stopped. The show was not started."):
        super().__init__(text)


class AskFirst(Exception):
    """Somebody has to say yes first. title, lines, yes: the question for the page. lights: the IDs of all lights it is about. The yes names them,
    so that it only counts for this question."""

    def __init__(self, title, lines, yes, lights):
        super().__init__(" ".join(lines))
        self.title, self.lines, self.yes, self.lights = title, lines, yes, sorted(lights)

    def unless(self, confirmed):
        """confirmed: the lights that the user has said yes to."""
        if set(confirmed) != set(self.lights):
            raise self


def named(names):
    """Names for a short message."""
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


class Hub:
    preview = False

    def __init__(self, store, show_prefix="", networks=None, history=None):
        self.store = store
        self.registry = None         # what Home Assistant last told of our bridges, to see them anew when the user adds or removes one
        self.picture = Picture()     # of the property, for the network map
        self.house = None             # where Home Assistant says that the house is: the start of the satellite map. Never saved
        self.history = history or History()
        self.networks = networks or Networks()
        self.pairing = Pairing(self)
        self.offers = Offers(self)
        self.rekey = Rekey(self)
        self.bridge_keys = BridgeKeys(self)
        self.first_key = FirstKey(self)
        self.start_over = StartOver(self)
        self.removal = Removal(self)
        self.install = Install(self)
        self.restarting = None       # the restart button that is being pressed right now
        self.shows = Shows(self)
        self.steps = []              # long steps of requests, for the page: [{"id", "working", and at the end "answer" or "error"}] (network_api.py)
        self.show_prefix = show_prefix
        self.world = None
        self.asking = {}         # entity id -> when it was asked
        self.told = set()        # (prefix, action) of the bridges that were asked to tell again what they know
        self.effect_stops = 0    # how often Stop was pressed for effects, and
        self.stopped = {}        # entity id -> which of these was the last one for this lamp: a start asked for before it must not go on
        self.commands = {}       # entity id -> how many commands and effects it got, without those of Stop
        self.changes = {}        # entity id -> when Home Assistant's state of this light changed while we listened
        self.listed = {}         # bridge -> since when its list of silent lamps names each of them
        self.missed = {}         # entity id -> when a command could not be sent through it, for lamps that have another way
        self.looking = False     # while a page is made: nothing can change meanwhile, so the twins are looked up once
        self.quieted = {}        # (bridge, lamp number) -> when it was last told to stop resending, and did
        self.quieting = {}       # the same -> when it was told, while there is no answer yet
        self.woken = {}          # the same -> when it last got something that it may resend
        self.pause = 1.5         # seconds for LAMPS_PER_CALL lamps; fewer lamps take a part of it
        self.choosing = asyncio.Lock()   # one choice of a bridge at a time, so that each gets its own answer
        self.turn = asyncio.Lock()   # one request at a time sends to lamps, whichever browser it came from
        self.free_at = 0.0       # when the bridges have had time for all that was sent
        self.blinking = {}       # bridge -> when each of its blink jobs should be done
        self.tasks = set()
        self.bluetooth = None    # bluetooth_lamps.BluetoothLamps, if the option is on
        self.stops = 0           # how often Stop was pressed; a show asked for before the last time must not start

    @property
    def running(self):
        """entity id -> the effect the add-on started there: {"preset", "speed", "at", "look": what Home Assistant showed before it, or None}"""
        return self.store["running"]

    def there(self):
        """The world of right now. Ask again after every wait: Home Assistant may have gone away meanwhile, or a lamp."""
        if self.world is None:
            raise NotTaken
        if not self.looking:
            self._pair_up()
        return self.world

    # -- one lamp at several bridges (twins.py) ------------------------------------------------------------------------

    def _pair_up(self, now=None):
        self.world.unable = self.rekey.unable()
        for change in self.world.pair_up(self.store, self.networks.all(), self.asking, self.missed, now or now_ms()):
            self.history.way(*change)
            self.store.dirty = True

    def through(self, lamps, can=None, whole=None):
        """The lights to send to: for a lamp at several bridges the one it is reached best with. can: prefers a light that is good for this.
        A lamp whose group is in the list too is reached at the bridge of the group, so that two bridges do not send it the same.
        whole: the list, if these are only a part of it."""
        there = self.there()
        groups = [i for i in whole or lamps if i in there.lamps and there.kind(i, self.store) == "group" and there.reachable(i)]
        covered = set(there.with_members(groups, self.store)) if groups else ()

        def one(lamp):
            ways = there.ways(lamp)
            if len(ways) < 2:
                return lamp
            used = next((w for w in ways if w in covered), there.way(lamp))
            return used if can is None or can(used) else next((w for w in ways if there.reachable(w) and can(w)), used)
        return list(dict.fromkeys(map(one, lamps)))

    def _elsewhere(self, there, lamps):
        """The other lights of these lamps."""
        return [i for i in there.all_ways(lamps) if i not in lamps]

    async def _quiet(self, there, lamps):
        """The other bridges of these lamps stop resending an older command, which would bring the old state back. As far as they can be reached."""
        todo, now = {}, time.monotonic()
        for lamp in self._elsewhere(there, lamps):
            at = bridge, number = there.lamps[lamp]["device_id"], there.number(lamp, self.store)
            waits = at in self.quieting and self.quieting[at] > self.woken.get(at, -1)
            if number and not waits and there.online(bridge) and f"{there.prefix.get(bridge)}_fastcon_delivery_cancel" in there.services \
                    and now - self.quieted.get(at, -QUIET_EVERY_S) >= QUIET_EVERY_S:
                todo.setdefault(bridge, []).append(number)
        for lamp in lamps:                       # and this one may resend again: a later change to the other bridge has to stop it anew
            self._wakes(there, lamp)
        jobs = [asyncio.create_task(self._quiet_at(b, there.prefix[b], ids)) for b, numbers in todo.items() for ids in self._parts(numbers)]
        for job in jobs:
            self.tasks.add(job)
            job.add_done_callback(self.tasks.discard)
        if jobs:
            await asyncio.wait(jobs, timeout=QUIET_WAIT_S)

    async def _quiet_at(self, bridge, prefix, numbers):
        """Only if the bridge took it, and got nothing new meanwhile, it does not have to be told again for a while."""
        now = time.monotonic()
        self.quieting.update({(bridge, n): now for n in numbers})
        error = await self._try(Call("esphome", f"{prefix}_fastcon_delivery_cancel", {"light_ids": numbers}))
        for at in ((bridge, n) for n in numbers):
            if self.quieting.get(at) == now:
                del self.quieting[at]
            if error is None and self.woken.get(at, -1) < now:
                self.quieted[at] = now

    def _wakes(self, there, lamp):
        """The bridge of this light gets a command for it, or somebody else gave it one: it may resend that."""
        at = there.lamps[lamp]["device_id"], there.number(lamp, self.store)
        self.quieted.pop(at, None)
        if len(there.ways(lamp)) > 1:
            self.woken[at] = time.monotonic()

    def _sent_through(self, there, lamps, missed=False):
        """Remembers whether a command got through, for lamps that have another way."""
        for lamp in lamps:
            if missed and len(there.ways(lamp)) > 1:
                self.missed[lamp] = now_ms()
            elif not missed:
                self.missed.pop(lamp, None)

    def _what_if(self, networks=None, **tables):
        """The twins if these tables of the store, and the saved networks, were like this."""
        return twins.Twins(self.world, {**{t: self.store[t] for t in twins.TABLES}, **tables}, (networks or self.networks).all())

    def _light(self, light):
        return f"{self.world.lamp_name(light)} ({self.world.bridge_name(self.world.lamps[light]['device_id'])})"

    def say_same(self, pairs, same, confirmed=()):
        """What the user says about lights: True, the same lamp; False, not; None, nothing any more. Returns the pairs it could not follow.
        confirmed: the lights of the question that the user said yes to: this takes lamps apart that the add-on is sure about."""
        there, marks = self.there(), dict(self.store["same"])
        for a, b in pairs:
            marks.pop(pair(a, b), None)
            if same is not None:
                marks[pair(a, b)] = "same" if same else "not"
        after = self._what_if(same=marks)
        wrong = [(a, b) for a, b in pairs if same and after.leader[a] != after.leader[b]]
        if wrong:
            return wrong
        broken = there.twins.broken(after)
        if broken:
            (a, b), more = broken[0], len({there.leader(a) for a, _ in broken}) - 1
            AskFirst("Take this lamp apart?", [
                f"{self._light(a)} and {self._light(b)} seem to be one lamp: {SURE[there.twins.sure(a, b)]}.",
                *([f"Takes {more} more lamp{'s' * (more > 1)} apart, too."] if more else []),
                "Two bridges may then send to one lamp at once."], "Take apart",
                {i for two in broken for i in two}).unless(confirmed)
        self.store["same"].clear()
        self.store["same"].update(marks)
        for a, b in pairs:
            self.history.same(a, b, same)
        self.store.dirty = True
        return []

    def pin(self, lamp, way):
        """way None: automatic."""
        for i in self.there().ways(lamp):
            self.store["pins"].pop(i, None)
        if way:
            self.store["pins"][way] = now_ms()
        self.store.dirty = True
        self.there()

    async def send_from(self, lamp, step):
        """Does this step of sender.py. Its bridge answers with how it is then, and only that counts."""
        async with self.choosing:
            there = self.there()
            if step.light:
                if step.light not in there.lamps:
                    raise NotTaken
                device, before = there.lamps[step.light]["device_id"], there.reported(step.light, self.store)
                name, action = there.bridge_name(device), sender.action(there, device)
                if not before or not action:
                    raise NotTaken

                def said():
                    """What the bridge told since the call, or None. Every event makes a new entry."""
                    entry = self.world.reported(step.light, self.store) if self.world and step.light in self.world.lamps else None
                    return entry if entry is not before else None
                # A report from just before the call can come first. It counts only if it names what was asked for, and "default" has no name of its
                # own: then only what comes after the call counts. An answer can be read together with the end of the call, so it is asked for twice.
                default = step.route == "default"
                for _ in range(1 + default):
                    await self.call(Call("esphome", action, {"light_id": before["lights"][0], "from": step.route}))
                    if default:
                        before = said() or before
                    if await self._until(lambda: (now := (said() or {}).get("from")) == step.route or now and default, ANSWER_WAIT_S / (1 + default)):
                        break
                else:
                    raise PartlyDone(f"{name} did not take it." if said() else f"{name} has not confirmed it. Look again in a moment.")
            if step.pin:
                self.pin(lamp, step.pin)

    @staticmethod
    async def _until(true, seconds):
        for _ in range(round(seconds / 0.1)):
            if true():
                return True
            await asyncio.sleep(0.1)
        return bool(true())

    def place(self, thing, place, table="places"):
        """Where a lamp or a bridge is: on the picture of the property, or on the satellite map ("ground"). place None: nowhere."""
        for i in (thing,) if thing in self.world.bridges else self.there().ways(thing):
            self.store[table].pop(i, None)
        if place:
            self.store[table][thing] = place
        self.store.dirty = True

    def moved(self, bridge):
        """The bridge itself is at another place now: what it measured before is about the old one."""
        self.store["moved"][bridge] = now_ms()
        self.store.dirty = True

    def look_from(self, source, forget=False):
        """The map service for the satellite map. None: no map. forget: also where everything is on it."""
        self.store["imagery"].clear()
        if source:
            self.store["imagery"]["source"] = source
        if forget:
            self.store["ground"].clear()
            self.store["moved"].clear()
        self.store.dirty = True

    def _satellite(self):
        source = imagery.view(self.store["imagery"].get("source"))
        return {"source": source, "choices": imagery.choices(), "home": self.house if source else None, "placed": sum(i in self.world.lamps or i in self.world.bridges for i in self.store["ground"])}

    def _joined(self, lights, after):
        """{light: the others that it would be one lamp with, and is not now}, for those of these lights that get any."""
        there = self.there()
        found = {i: [w for w in after.ways[after.leader[i]] if w not in there.ways(i)] for i in lights}
        return {i: new for i, new in found.items() if new}

    def _same_as(self, light, new, after):
        """Says that this light is then one lamp with these, and why."""
        why = next((why for why in (after.sure(light, w) for w in new) if why), None)
        return (f"With number {after.numbers[light]}, " if after.numbers[light] else "") + f"{self._light(light)} is the same lamp as " \
            f"{named([self._light(w) for w in new])}" + (f": {SURE[why]}." if why else ", because you said so before.")

    def ask_to_join(self, lamp, number, kind, confirmed=()):
        """Raises AskFirst if this number, or what the light stands for, would make it one lamp with others. None: nothing typed."""
        there = self.there()
        tables = {name: {k: v for k, v in {**self.store[name], lamp: value}.items() if v is not None} for name, value in (("numbers", number), ("kinds", kind))}
        after = self._what_if(**tables)
        for new in self._joined([lamp], after).values():
            other = next((w for w in new if after.sure(lamp, w)), new[0])
            AskFirst(f"The same lamp as {there.lamp_name(other)}?", [self._same_as(lamp, new, after),
                "They become one lamp in the app.", "Another lamp? Cancel and check the number."], "The same lamp",
                {lamp, *new}).unless(confirmed)

    def _after_import(self, numbers, networks, replaced):
        """The twins if an import gave these lights their numbers. networks: the saved ones after it. replaced: [(number, bridge, network)] as for
        forget_number(), which also forgets what the user said about those lights."""
        gone = {i for number, bridge, network in replaced for i in self._lights_forgotten(number, bridge, network, networks)}
        return self._what_if(networks, numbers={**self.store["numbers"], **numbers},
                             same={key: word for key, word in self.store["same"].items() if not gone & set(key.split("|"))})

    def joining(self, numbers, networks, replaced=()):
        """{light: what it would be one lamp with, in words}, for the lights that an import gives a number."""
        if not numbers:
            return {}
        after = self._after_import(numbers, networks, replaced)
        return {light: named([self._light(w) for w in new]) for light, new in self._joined(numbers, after).items()}

    def ask_to_import(self, numbers, networks, confirmed=(), replaced=()):
        """Like ask_to_join, for all lights that an import gives a number."""
        if not numbers:
            return
        after = self._after_import(numbers, networks, replaced)
        found = self._joined(numbers, after)
        if found:
            one = len(found) == 1
            AskFirst("The same lamp?" if one else f"The same {len(found)} lamps?", [
                *(self._same_as(light, new, after) for light, new in list(found.items())[:ASK_LINES]),
                *([f"And {len(found) - ASK_LINES} more."] if len(found) > ASK_LINES else []),
                f"{'They become' if one else 'Each becomes'} one lamp in the app.",
                "Another lamp? Cancel and untick it."], "The same lamp" if one else "The same lamps",
                {i for light, new in found.items() for i in (light, *new)}).unless(confirmed)

    # -- commands ------------------------------------------------------------------------------------------------------

    async def call(self, call):
        """The only way out."""
        check(call, replace(self.there().allowed(), pair=self.pairing.permit, pair_name=self.pairing.permit_name, force=self.pairing.force, offer=self.offers.permit, slot=self.removal.permit, again=self.removal.again, key=self.rekey.permit, first=self.first_key.permitted(), other=self.first_key.permitted_other(), restart=self.restarting))
        LOG.info("call %s.%s", call.domain, call.service)
        await self.history.sending(self.world, call, self._send(call))

    async def _send(self, call):
        raise NotImplementedError

    async def ask_keys(self, call):
        """The only way out for a call that answers: a bridge's keys (bridge_keys.py). The answer is not logged, and the history only says that it was asked."""
        check_ask(call, replace(self.there().allowed(), ask=self.bridge_keys.permit))
        LOG.info("ask %s.%s", call.domain, call.service)
        return await self.history.sending(self.world, call, self._ask_keys(call))

    async def _ask_keys(self, call):
        raise NotImplementedError

    async def set_area(self, lamps, area_id):
        """Home Assistant keeps the areas; nothing is stored here. Besides set_bridge() the only change of its registry, and the only way to it.
        All lights of a lamp get it: else it would be in two areas."""
        there, done = self.there(), []
        ways = {lamp: there.ways(lamp) for lamp in lamps}
        names = {i: (there.lamp_name(lamp), there.bridge_name(there.lamps[i]["device_id"])) for lamp, some in ways.items() if len(some) > 1 for i in some}

        def partly(end):
            whole = sum(all(i in done for i in some) for some in ways.values())
            only = [f"Changed {whole} of {len(lamps)} {'lamps' if names else 'lights'}."] if len(lamps) > 1 or not names else []
            for some in ways.values():
                at, not_at = ([names[i][1] for i in some if (i in done) == yes] for yes in (True, False)) if len(some) > 1 else ((), ())
                if at and not_at:
                    only.append(f"{names[some[0]][0]} has the new area at {named(at)}, not at {named(not_at)}.")
            return PartlyDone(" ".join([*only, end]))
        for lamp in (i for some in ways.values() for i in some):
            try:
                fields = check_area(AreaChange(lamp, area_id), self.there().allowed())
                LOG.info("set the area of a light")
                await self.history.setting_area(self.world, lamp, self._send_area(fields))
            except Refused:             # it was there when the user chose it
                if not done:
                    raise
                raise partly("The area or a light is gone from Home Assistant.") from None
            except (NotReady, aiohttp.ClientError, OSError, asyncio.TimeoutError):
                if not done:
                    raise
                raise partly("Try again.") from None
            done.append(lamp)
            if self.world and lamp in self.world.lamps:
                self.world.set_area(lamp, area_id)

    async def _send_area(self, fields):
        raise NotImplementedError

    async def set_bridge(self, bridge, field, value):
        """A bridge's name or area. Home Assistant keeps both; the actions and entity IDs of the bridge stay as they are."""
        there = self.there()
        if field == "name_by_user" and bridge in there.bridges and value == there.bridges[bridge].get("name"):
            value = None
        fields = check_bridge(BridgeChange(bridge, field, value), there.allowed())
        LOG.info("set the %s of a bridge", "name" if field == "name_by_user" else "area")
        await self.history.setting_bridge(bridge, field, self._send_bridge(fields))
        if self.world and bridge in self.world.bridges:
            self.world.set_bridge(bridge, field, value)

    async def _send_bridge(self, fields):
        raise NotImplementedError

    async def restart_bridge(self, bridge):
        """Presses the bridge's own restart button. Not while something runs there that a restart would spoil."""
        there = self.there()
        button = there.restart_button(bridge)
        if button is None:
            raise Problem("This bridge can't be restarted from here.")
        if problem := self.install.problem(bridge):
            raise Problem(problem)
        if there.online(bridge) is not True or there.states[button]["state"] == "unavailable":      # Home Assistant would take the call and do nothing
            raise Problem("This bridge is offline.")
        if self.restarting:
            raise Problem("A bridge is being restarted. Try again in a moment.")
        self.restarting = button
        try:
            await self.history.setting_bridge(bridge, "restart", self.call(Call("button", "press", {"entity_id": button})))
        finally:
            self.restarting = None

    async def set_lights(self, lamps, change):
        """change: {"on": bool} with, when on, any of brightness and color. Returns the lamps it was sent for."""
        done, lamps = [], self._with_key(lamps)
        async with self.turn:
            for start in range(0, len(lamps), LAMPS_PER_CALL):
                some = [i for i in lamps[start:start + LAMPS_PER_CALL] if i in self.there().lamps]
                for call in self._light_calls(self.through(some, whole=lamps), change) if some else ():
                    await self._pace(len(call.data["entity_id"]))
                    await self._quiet(self.there(), self.there().with_members(self.through(call.data["entity_id"], whole=lamps), self.store))
                    call = replace(call, data={**call.data, "entity_id": self.through(call.data["entity_id"], whole=lamps)})      # a bridge may have gone meanwhile
                    there = self.there()
                    touched = there.with_members(call.data["entity_id"], self.store)
                    for lamp in there.all_ways(touched):
                        self.commands[lamp] = self.commands.get(lamp, 0) + 1
                    try:
                        await self.call(call)
                    except (NotReady, aiohttp.ClientError, OSError, asyncio.TimeoutError):
                        if self.world:           # else it was Home Assistant that went away, not the bridge
                            self._sent_through(there, call.data["entity_id"], missed=True)
                        raise
                    self._sent_through(there, call.data["entity_id"])
                    done += call.data["entity_id"]
                    at = now_ms()
                    for lamp in self._elsewhere(there, touched):
                        self.store["asked"].pop(lamp, None)
                    for lamp in touched:
                        self.store["asked"][lamp] = {**change, "at": at}
                    self._effect_ended(touched)
                    self.store.dirty = True
        return done

    def _with_key(self, lamps):
        """Those of these lights that some bridge has a key for. The others would only look as if they had changed."""
        there = self.there()
        good = [i for i in lamps if not all(there.no_key(there.lamps[w]["device_id"]) for w in there.ways(i) if w in there.lamps)]
        if lamps and not good:
            raise Problem(NO_KEY)
        return good

    # -- effects that run in the lamps ---------------------------------------------------------------------------------

    async def start_effect(self, lamps, preset, speed, name, stops=None):
        """A preset with its speed for FastCon lamps, or the name of an effect that the lights offer themselves. Returns the lights it was sent for.
        Only the light's own bridge sends it: from two bridges the lamps would begin twice.
        stops: self.effect_stops when the user asked for it. A Stop for one of these lamps since then ends the rest of it."""
        stops = self.effect_stops if stops is None else stops
        lamps = self._with_key(lamps)
        there, done = self.there(), []
        mine = there.all_ways(there.with_members(lamps, self.store))
        async with self.turn:
            there, whole = self.there(), lamps
            lamps = self.through(lamps, lambda i: self._runs(there, i, name))
            todo = [(c, False) for c in self._effect_calls(there, lamps, preset, speed, name)]
            while todo:
                (call, some, touched), moved = todo.pop(0)
                await self._pace(len(touched))
                await self._quiet(there, touched)
                there = self.there()
                other = {} if moved else self._moved(there, some, name, whole)       # a bridge may have gone meanwhile
                if other:
                    lamps = [other.get(i, i) for i in lamps]
                    todo[:0] = [(c, True) for c in self._effect_calls(there, list(other.values()), preset, speed, name)]
                    call, some, touched = self._without(there, call, some, touched, other)
                    if not touched:
                        continue
                if any(self.stopped.get(i, 0) > stops for i in mine):
                    if not done:
                        raise Stopped("Stopped. The effect was not started.")
                    raise PartlyDone(f"Stopped. {len(done)} of {len(lamps)} lights had been told to start.")
                before = {i: self.running.get(i) for i in there.all_ways(touched)}
                marks = self._effect_begins(there, touched, None if name else {"preset": preset, "speed": speed, "at": now_ms()})
                try:
                    await self.call(call)
                except (Refused, NotTaken) as err:
                    if self.world and not isinstance(err, Refused):
                        self._sent_through(there, touched, missed=True)
                    for lamp in marks:
                        if self.running.get(lamp) is marks[lamp]:       # else Stop has ended that effect too
                            self.running.pop(lamp)
                            if before[lamp]:
                                self.running[lamp] = before[lamp]
                    self.running.update({i: before[i] for i in self._elsewhere(there, touched) if before[i] and marks})
                    if not done:
                        raise
                    raise PartlyDone(f"Only {len(done)} of {len(lamps)} lights were told to start. Try again.") from err
                except (NotReady, aiohttp.ClientError, OSError, asyncio.TimeoutError) as err:
                    late = err
                    if self.world:
                        self._sent_through(there, touched, missed=True)
                else:
                    late = None
                    self._sent_through(there, touched)
                    done += [i for i in some if i not in done]
                stopped = [i for i in touched if self.stopped.get(i, 0) > stops]
                if stopped:
                    more = await self._stop_again(stopped, marks)
                    raise PartlyDone(f"Stopped. {len(done)} of {len(lamps)} lights had been told to start.{more}") from late
                if late:
                    raise PartlyDone("No answer. The effect may run anyway. Stop ends it.") from late
        return done

    def _moved(self, there, some, name, whole):
        """light -> the other light of the lamp that has to be used now, for those of them where it is not the same any more."""
        now = {i: self.through([i], lambda w: self._runs(there, w, name), whole)[0] for i in some if i in there.lamps}
        return {i: w for i, w in now.items() if i != w and self._runs(there, w, name)}

    def _without(self, there, call, some, touched, left):
        """The same as _effect_calls gives, without these lights."""
        numbers = {n for i in left for n in there.numbers(i, self.store)}
        data = {key: [i for i in ids if i not in left and i not in numbers] for key, ids in call.data.items() if key in ("entity_id", "light_ids")}
        return replace(call, data={**call.data, **data}), [i for i in some if i not in left], [i for i in touched if i not in left]

    def _runs(self, there, lamp, name):
        """Whether this light can run it. name: of an effect of its own, or None for a preset."""
        return lamp in there.lamps and there.effect_way(lamp, self.store) == ("light" if name else "bridge") and (not name or name in there.own_effects(lamp))

    def _effect_calls(self, there, lamps, preset, speed, name):
        """(call, the chosen lights that it completes, all lights that it touches)"""
        able = [i for i in lamps if self._runs(there, i, name)]
        if name:
            for start in range(0, len(able), LAMPS_PER_CALL):
                some = able[start:start + LAMPS_PER_CALL]
                yield Call("light", "turn_on", {"entity_id": some, "effect": name}), some, some
            return
        by_bridge = {}
        for lamp in able:
            by_bridge.setdefault(there.prefix[there.lamps[lamp]["device_id"]], []).append(lamp)
        for prefix, some in by_bridge.items():
            numbers = {i: set(there.numbers(i, self.store)) for i in there.with_members(some, self.store)}
            left = set().union(*(numbers[i] for i in some))
            for ids in self._parts(left):
                left -= set(ids)
                yield (Call("esphome", f"{prefix}_fastcon_effect", {"light_ids": ids, "preset": preset, "steps_hex": "", "speed": speed, "jump": False}),
                       [i for i in some if not numbers[i] & left], [i for i, n in numbers.items() if n & set(ids)])

    def _effect_begins(self, there, lamps, effect):
        """Right before it is sent: a call without an answer may have arrived. What was asked before does not hold any more, and nobody can
        compare an effect with an answer."""
        marks = {lamp: {**effect, "look": self._look_before(there, lamp)} for lamp in lamps} if effect else {}
        for lamp in there.all_ways(lamps):
            self.store["asked"].pop(lamp, None)
            self.asking.pop(lamp, None)
            self.commands[lamp] = self.commands.get(lamp, 0) + 1
            if lamp not in lamps:
                self.running.pop(lamp, None)         # one lamp runs one effect
        self.running.update(marks)
        self.store.dirty = True
        return marks

    def _look_before(self, there, lamp):
        """The look that Stop brings back. After the start Home Assistant may show any moment of the effect, if the lamps' answers reach it."""
        runs = next((i for i in there.ways(lamp) if i in self.running), None)
        if runs and not self._off_since(there, runs):
            return self.running[runs]["look"]
        lamp = there.newest(lamp, self.store)
        shown, asked = there.look(lamp), self.store["asked"].get(lamp)
        if shown and asked and now_ms() - asked["at"] <= world.SETTLE_MS and (world.millis(there.states[lamp].get("last_updated")) or 0) < asked["at"]:
            shown = {**shown, **{k: v for k, v in asked.items() if k != "at"}}       # Home Assistant does not show this command yet
        return shown

    def _off_since(self, there, lamp):
        """Whether Home Assistant shows the light as off, and not only from before its effect. Most likely somebody switched it off, so nothing
        here may switch it on again. A lamp's answer from a dark moment of the effect looks the same; then it is off after Stop."""
        newest = there.newest(lamp, self.store)
        shown = there.look(newest)
        if not shown or shown["on"]:
            return False
        at = world.millis(there.states[newest].get("last_updated"))
        return at is None or at >= self.running[lamp]["at"]

    def _effect_ended(self, lamps):
        """These lamps got a normal command. A group runs none any more when none of its lamps does. If one of them has no light of its own,
        only a command to the group reaches that one."""
        for lamp in self.world.all_ways(lamps) if self.world else lamps:
            self.running.pop(lamp, None)
        for lamp in [i for i in self.running if self.world and i in self.world.lamps]:
            members = self.world.members(lamp, self.store)
            if members and not any(m["id"] is None or any(w in self.running for w in self.world.ways(m["id"])) for m in members):
                del self.running[lamp]
        self.store.dirty = True

    async def stop_effect(self, lamps):
        """Never waits for its turn, and ends the starts for these lamps that are still waiting. A light that offers effects itself is told to run
        none. The others get a normal command: their look from before the effect, or off if they are off now. Returns the lights it was sent for, and what else to say."""
        self.effect_stops += 1
        there = self.there()
        for lamp in there.all_ways(there.with_members(lamps, self.store)):
            self.stopped[lamp] = self.effect_stops
        return await self._stop(lamps)

    def _stop_through(self, there, lamps):
        """The lights to send Stop to: the one that runs the effect, or another of the lamp if that one cannot be reached."""
        found = {}
        for lamp in lamps:
            runs, used = next((i for i in there.ways(lamp) if i in self.running), None), there.way(lamp)
            if len(there.ways(lamp)) > 1 and runs and runs != used and not there.reachable(runs) and there.reachable(used):
                self.running[used] = self.running.pop(runs)
                self.store.dirty = True
                runs = used
            found[(runs or used) if len(there.ways(lamp)) > 1 else lamp] = None
        return list(found)

    async def _stop(self, lamps):
        there = self.there()
        every = self._stop_through(there, there.with_members(lamps, self.store))
        lamps = self._stop_through(there, lamps)
        self._later(self._quiet(there, every))           # does not wait: Stop is in a hurry
        gone = {i for i in every if not there.reachable(i)}      # Home Assistant takes a call for those too, and nothing happens
        # Each lamp goes back to its own look. A group is only needed for lamps without a light of their own, and then goes first. It switches on
        # lamps that were off, so it gets nothing if the add-on started nothing there.
        looks, unlit, unsent, unknown, away, stay = {}, {}, {}, {}, [], []
        for lamp in every:
            members = there.members(lamp, self.store) or []
            if there.kind(lamp, self.store) == "group":
                if members and all(m["id"] for m in members):
                    continue
                numbers = ", ".join(str(m["number"]) for m in members if not m["id"])
                what = f"lamp{'s' * (',' in numbers)} {numbers} in {there.lamp_name(lamp)}" if numbers else there.lamp_name(lamp)
                if lamp not in self.running:
                    unsent[lamp] = what
                    continue
                unlit[lamp] = what
            look = self.running[lamp]["look"] if lamp in self.running else there.look(there.newest(lamp, self.store))
            if lamp in self.running and self._off_since(there, lamp):
                if look and look["on"]:
                    stay.append(there.lamp_name(lamp))
                look = there.look(there.newest(lamp, self.store))
            if look or lamp in self.running:
                looks[lamp] = look or there.look(lamp) or {"on": False}      # to switch on a lamp that nobody knows would be worse
            elif lamp in gone:
                away.append(there.lamp_name(lamp))
            else:
                unknown[lamp] = there.lamp_name(lamp)
        marks = {i: self.running[i] for i in looks if i in self.running}
        first, rest = [{i: look for i, look in looks.items() if (i in unlit) == group} for group in (True, False)]
        tasks, sent, rest_sent, dark = {}, 0, asyncio.Event(), {}
        for part in (first, rest):
            if part is rest:
                if tasks:
                    await asyncio.wait(tasks, timeout=STOP_WAIT_S)
                rest_sent.set()
            for call, change in self._stop_calls(there, part):
                some = call.data["entity_id"]
                if sent + len(some) > LAMPS_PER_CALL:       # as in _pace, but the first ones go out at once
                    await asyncio.sleep(self.pause * sent / LAMPS_PER_CALL)
                    sent = 0
                sent += len(some)
                self.free_at = max(self.free_at, time.monotonic()) + self.pause * len(some) / LAMPS_PER_CALL
                job = self._stop_some(call, change, gone)
                if part is first:
                    mine = {i: rest[i] for i in self._stop_through(there, there.with_members(some, self.store)) if i in rest}
                    job = self._then_the_lamps(job, mine, marks, gone, rest_sent)
                task = asyncio.create_task(job)
                if part is first and change["on"]:
                    dark[task] = {i for i, look in mine.items() if not look["on"]}      # the group switches these on
                tasks[task] = some
                self.tasks.add(task)
                task.add_done_callback(self.tasks.discard)
        finished = (await asyncio.wait(tasks, timeout=STOP_WAIT_S))[0] if tasks else ()
        errors = [task.result() for task in finished if not task.cancelled()]
        if tasks and len(finished) == len(tasks) and None not in errors:
            raise errors[0] if errors else NotReady
        refused, waiting, on = [], [], set()
        lit = set().union(*(some for task, some in dark.items() if not (task in finished and not task.cancelled() and isinstance(task.result(), (Refused, NotTaken)))))
        for task, some in tasks.items():
            fine = task in finished and not task.cancelled() and task.result() is None
            on |= set() if fine else lit & set(some)
            for lamp in some:
                name = there.lamp_name(lamp)
                if not fine:
                    (refused if task in finished else waiting).append(name)
                elif lamp in gone:
                    away.append(name)
        note = " ".join(filter(None, [
            stay and f"{named(stay)} {'stay' if len(stay) > 1 else 'stays'} off.",
            unlit and f"Check {named(list(unlit.values()))}: the look from before is not known.",
            unsent and f"Not sent to {named(list(unsent.values()))}: nothing started there. Effect running? Switch the group off or on.",
            unknown and f"On or off? Not known for {named(list(unknown.values()))}. Switch them off or on to end an effect."]))
        if refused or waiting or away or not tasks and note:
            raise PartlyDone(" ".join(filter(None, [
                refused and f"Not stopped: {named(refused)}. Try again.",
                waiting and f"No answer yet: {named(waiting)}. Still running? Try again.",
                on and f"Maybe on now, but off before: {named([there.lamp_name(i) for i in every if i in on])}.",
                away and f"Not reachable: {named(away)}. An effect may go on there.", note])))
        return [i for i in lamps if i in every and i not in unknown and (i not in unsent or there.members(i, self.store))], note

    def _stop_calls(self, there, looks):
        """[(call, the change it asks for or None)] for the look that each light should get"""
        own, changes, found = {}, {}, []
        for lamp, look in looks.items():
            none = there.no_effect(lamp)
            if none:
                own.setdefault(none, []).append(lamp)
                continue
            change = {k: v for k, v in look.items() if v is not None}
            modes = there.modes(lamp)
            if change["on"] and "color" not in change and (modes["white"] or modes["color"]):
                change["color"] = {"white": True} if modes["white"] else {"rgb": [255, 255, 255]}
            changes.setdefault(json.dumps(change), []).append(lamp)
        for names, change in [(some, None) for some in own.values()] + [(some, json.loads(text)) for text, some in changes.items()]:
            for start in range(0, len(names), LAMPS_PER_CALL):
                some = names[start:start + LAMPS_PER_CALL]
                found += [(c, change) for c in self._light_calls(some, change)] if change else [
                    (Call("light", "turn_on", {"entity_id": some, "effect": there.no_effect(some[0])}), None)]
        return found

    async def _stop_some(self, call, change, gone):
        """The error, or None. An answer after Stop has stopped waiting still counts, but not for an effect that began meanwhile. The lamps of a
        group stay marked until they have their own look again."""
        some = call.data["entity_id"]
        runs = {i: self.running.get(i) for i in some}
        error = await self._try(call)
        if error is None:
            ended = [i for i in some if self.running.get(i) in (None, runs[i]) and i not in gone]
            for lamp in ended if change else ():
                self.store["asked"][lamp] = {**change, "at": now_ms()}
                for other in self._elsewhere(self.world, [lamp]) if self.world else ():
                    self.store["asked"].pop(other, None)
            self._effect_ended(ended)
        return error

    async def _then_the_lamps(self, job, looks, marks, gone, rest_sent):
        """Stop for a group. If that ends only after its lamps got their own looks, it has changed them again, so they get them once more."""
        before = {i: self.commands.get(i) for i in looks}
        error = await job
        if not rest_sent.is_set() or isinstance(error, (Refused, NotTaken)):
            return error
        again = {i: look for i, look in looks.items() if i in self.there().lamps and self.commands.get(i) == before[i]}      # no newer command
        for lamp in again:
            if lamp in marks:
                self.running.setdefault(lamp, marks[lamp])
        for number, (call, change) in enumerate(self._stop_calls(self.there(), again)):
            if number:
                await asyncio.sleep(self.pause)
            error = await self._stop_some(call, change, gone) or error
        return error

    async def _stop_again(self, lamps, marks):
        """A start for these lamps got its answer, or none, after somebody had pressed Stop for them: it may have come after that."""
        self.running.update({i: {**marks[i], "at": marks[i]["at"] + 1} for i in lamps if i in marks})      # not the same: an answer to the first Stop must not end it
        self.store.dirty = True
        try:
            _, note = await self._stop(lamps)
        except PartlyDone as err:
            return f" {err}"
        except (NotReady, Refused, aiohttp.ClientError, OSError, asyncio.TimeoutError):
            return " An effect may still run. Press Stop again."
        return f" {note}".rstrip()

    async def _pace(self, lamps):
        """Waits until the bridges have had time for what was sent before. Call it with self.turn held."""
        await asyncio.sleep(max(0.0, self.free_at - time.monotonic()))
        self.free_at = time.monotonic() + self.pause * lamps / LAMPS_PER_CALL

    def _light_calls(self, lamps, change):
        if not change["on"]:
            return [Call("light", "turn_off", {"entity_id": lamps})]
        data = {}
        if change.get("brightness"):
            data["brightness"] = change["brightness"]
        color = change.get("color") or {}
        if "rgb" in color:
            data["rgb_color"] = color["rgb"]
        elif "kelvin" in color:
            data["color_temp_kelvin"] = color["kelvin"]
        elif color:
            # Home Assistant's white mode wants the brightness as its value, so lamps may need different ones.
            levels, there = {}, self.there()
            for lamp in lamps:
                level = change.get("brightness") or (there.look(there.newest(lamp, self.store)) or {}).get("brightness") or 255
                levels.setdefault(max(1, min(255, level)), []).append(lamp)
            return [Call("light", "turn_on", {"entity_id": some, "white": level}) for level, some in levels.items()]
        return [Call("light", "turn_on", {"entity_id": lamps, **data})]

    async def _bridge_action(self, lamps, action, to_lamps=False, **data):
        """The same action for these lamps' numbers, at every bridge that can reach them. Returns the lamps it was sent for.

        One bridge that is offline or does not take it costs only itself. If none takes it, this fails like the first of them.
        to_lamps: it makes the bridges send something, so it needs its turn (self.turn) and its time."""
        there, todo, asked, errors = self.there(), {}, {}, {}
        for lamp in self._numbered(lamps):
            bridges = [b for b in there.network(there.lamps[lamp]["device_id"]) if f"{there.prefix.get(b)}_{action}" in there.services and not there.no_key(b)]
            asked[lamp] = [b for b in bridges if there.online(b) is not False]
            for bridge in asked[lamp]:
                todo.setdefault(bridge, set()).update(there.numbers(lamp, self.store))
            if bridges and not asked[lamp]:
                errors.setdefault(None, NotReady())
        parts = [[(bridge, there.prefix[bridge], ids) for ids in self._parts(numbers)] for bridge, numbers in todo.items()]
        for step in zip_longest(*parts):
            step = [part for part in step if part and part[0] not in errors]
            if to_lamps and step:
                await self._pace(max(len(ids) for *_, ids in step))
            for bridge, prefix, ids in step:
                try:
                    await self.call(Call("esphome", f"{prefix}_{action}", {"light_ids": ids, **data}))
                except (NotReady, aiohttp.ClientError, OSError, asyncio.TimeoutError) as err:
                    LOG.warning("a bridge did not take %s: %s", action, where(err))
                    errors[bridge] = err
        done = [lamp for lamp, bridges in asked.items() if any(b not in errors for b in bridges)]
        if errors and not done:
            raise next(iter(errors.values()))
        return done

    def _numbered(self, lamps):
        """The lamps that are still there and still have a number: both can change while a request waits for its turn."""
        there = self.there()
        return [i for i in lamps if i in there.lamps and there.ask_problem(i, self.store) is None]

    @staticmethod
    def _parts(numbers):
        numbers, size = sorted(set(numbers)), calls.MAX_LAMPS_PER_ACTION
        return [numbers[i:i + size] for i in range(0, len(numbers), size)]

    async def ask(self, lamps):
        """Every bridge that knows a lamp asks: a question changes nothing, and so each one shows whether it reaches the lamp."""
        done, error = [], None
        async with self.turn:
            lamps = self.there().all_ways(lamps)
            try:
                done = await self._bridge_action(lamps, "fastcon_query_state", to_lamps=True, kind=0)
            except (NotReady, aiohttp.ClientError, OSError, asyncio.TimeoutError) as err:
                error = err
        own = self._ask_bluetooth(lamps)
        if error and not own:
            raise error
        if done:
            self._later(self._stats_after_ask(done))
        done += own
        if done:
            at = now_ms()
            for lamp in self.there().with_members(done, self.store):
                self.asking[lamp] = at
        return done

    def _ask_bluetooth(self, lamps):
        """Those of the lamps that the add-on reaches by itself."""
        own = {self.there().bluetooth[i]: i for i in self._numbered(lamps) if i in self.there().bluetooth} if self.bluetooth else {}
        return [own[unique_id] for unique_id in self.bluetooth.ask(list(own))] if own else []

    def on_bluetooth_reply(self, unique_id, reply):
        lamp = next((i for i, own in self.world.bluetooth.items() if own == unique_id), None) if self.world else None
        self._keep_reply(lamp, reply.data.hex(), now_ms())
        self.store.dirty = True

    async def _stats_after_ask(self, lamps):
        for wait in STATS_AFTER_ASK_S:
            await asyncio.sleep(wait if wait == STATS_AFTER_ASK_S[0] else 5)
            await self.read_stats(lamps)

    async def identify(self, lamps):
        """Blinks lamps at their own bridge only: two bridges blinking one lamp would get in each other's way.
        Returns the lamps it was sent for."""
        async with self.turn:
            there, now = self.there(), now_ms()
            lamps = self.through(lamps, lambda i: there.ask_problem(i, self.store) is None and f"{there.prefix.get(there.lamps[i]['device_id'])}_fastcon_lamp_identify" in there.services)
            by_bridge, jobs, done = {}, {}, []
            for lamp in self._numbered(lamps):
                by_bridge.setdefault(there.lamps[lamp]["device_id"], []).append(lamp)
            for bridge, some in by_bridge.items():
                action = f"{there.prefix.get(bridge)}_fastcon_lamp_identify"
                if action not in there.services:
                    continue
                jobs[bridge] = action, self._parts(n for i in some for n in there.numbers(i, self.store))
                done += some
                self.blinking[bridge] = [end for end in self.blinking.get(bridge, []) if end > now]
                if len(self.blinking[bridge]) + len(jobs[bridge][1]) > IDENTIFY_JOBS:
                    raise Busy(f"A bridge can blink {IDENTIFY_JOBS * calls.MAX_LAMPS_PER_ACTION} lamps at a time. Choose fewer, or wait.")
            for bridge, (action, parts) in jobs.items():
                for ids in parts:
                    await self._pace(len(ids))
                    await self.call(Call("esphome", action, {"light_ids": ids, "times": IDENTIFY_TIMES}))
                    self.blinking[bridge].append(max([now_ms(), *self.blinking[bridge]]) + IDENTIFY_JOB_MS)
        return done

    async def read_stats(self, lamps):
        """What the bridges have counted. Sends nothing to a lamp."""
        return await self._bridge_action(self.there().all_ways(lamps), "fastcon_link_stats")

    async def read_info(self, lamps):
        """What the bridges remember of the lamps' own words. Sends nothing to a lamp."""
        return await self._bridge_action(self.there().all_ways(lamps), "fastcon_lamp_info")

    async def read_reports(self):
        """Each bridge tells again which lamps its lights stand for, what it last knew of every lamp, its shows and what runs: such events are
        not kept, so what came before the add-on listened is lost. Sends nothing to a lamp."""
        for prefix in sorted(self.there().prefix.values()):
            for action, data in (("fastcon_lamp_report", {"light_ids": []}), *((a, {}) for a in shows.ASK.values())):
                if f"{prefix}_{action}" in self.there().services and (prefix, action) not in self.told:
                    self.told.add((prefix, action))
                    error = await self._try(Call("esphome", f"{prefix}_{action}", data))
                    if error:
                        self.told.discard((prefix, action))        # once more when Home Assistant has news of the bridge

    async def play(self, show_id, stops=None):
        """stops: self.stops when the user asked for the show."""
        if stops is not None and stops != self.stops:
            raise Stopped
        show = next((s for s in self.shows.view(now_ms()) if s["id"] == show_id), None)
        if show is None or not show["usable"]:
            return False
        self.install.check_show(show)
        if show["script"]:
            self.shows.replaced(show, now_ms())
            await self.call(Call("script", "turn_on", {"entity_id": show["script"]}))
        else:
            await self.call(self.shows.start_call(show))
            if stops is None or stops == self.stops:         # else Stop came meanwhile
                self.shows.started(show, now_ms())
        return True

    async def pause_show(self, show_id, pause):
        """Like Stop it never waits for its turn."""
        return await self.shows.pause(show_id, pause, now_ms())

    async def stop_shows(self):
        """Never waits for its turn. Runs the script that stops, or without one ends every show script (Home Assistant may not have
        told yet which one runs), and always ends the bridges' own shows as well.
        Returns what to tell the user, or None if there is nothing to stop shows with."""
        self.stops += 1
        self.shows.cut_at = now_ms()
        there = self.there()
        script = there.stop_script()
        stops = [(script, False, Call("script", "turn_on", {"entity_id": script}))] if script else [
            (i, False, Call("script", "turn_off", {"entity_id": i})) for i in sorted(there.show_scripts())]
        stops += [(there.bridge_name(b), there.online(b) is False, Call("esphome", action, data)) for b, action, data in there.stop_actions()]
        if not stops:
            return None
        # All at the same time, so that one that hangs or fails does not keep the others from stopping. One that hangs may go on.
        tasks = [asyncio.create_task(self._try(call)) for _, _, call in stops]
        for task in tasks:
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
        done, _ = await asyncio.wait(tasks, timeout=STOP_WAIT_S)
        errors = [task.result() for task in done if not task.cancelled()]
        if len(done) == len(stops) and None not in errors:
            raise errors[0] if errors else NotReady
        refused, waiting, unreached = [], [], []
        for (name, away, _), task in zip(stops, tasks):
            if task in done and not task.cancelled() and task.result() is None:
                continue
            (unreached if away else refused if task in done else waiting).append(name)
        refused, waiting, unreached = (list(dict.fromkeys(names)) for names in (refused, waiting, unreached))       # a bridge can have two of these actions
        unreached = " ".join(f"{name} could not be reached. Its own show may go on." for name in unreached)
        if not refused and not waiting:
            self.shows.stopped()
            return f"Stopped. {unreached}".strip()
        raise PartlyDone(" ".join(filter(None, [
            refused and f"Not stopped: {', '.join(refused)}. Try again.",
            waiting and f"No answer yet: {', '.join(waiting)}. Still running? Try again.", unreached])))

    async def _try(self, call):
        """The error of a call, or None."""
        try:
            await self.call(call)
        except Exception as err:
            LOG.warning("a call failed: %s", where(err))
            return err
        return None

    # -- what the bridges tell -----------------------------------------------------------------------------------------

    def on_event(self, kind, data, at):
        """An esphome.* event of a bridge. The data comes over the air: check everything, trust nothing."""
        if kind == removal.EVENT:                                # before the next lines: its device_id is the lamp's, not the bridge's
            self.removal.heard(data)
            return
        device_id = data.get("device_id") if isinstance(data, dict) else None
        if self.world is None or not isinstance(device_id, str) or device_id not in self.world.bridges:
            return
        if kind == "esphome.fastcon_light_entity":
            self._on_entity(device_id, data)
            return
        if self.shows.on_event(kind, device_id, data, at):
            return
        number = world.number_or_none(data.get("light") if kind == "esphome.fastcon_lamp_info" else data.get("light_id"))
        if number is None or not 1 <= number <= 255:
            return
        number = int(number)
        if self.history.heard(kind, device_id, number, data):
            return
        if kind == "esphome.fastcon_link_stats":
            self._on_stats(device_id, number, data, at)
        elif kind == "esphome.fastcon_lamp_info":
            kind_code = world.number_or_none(data.get("type"))
            group = world.number_or_none(data.get("group"))
            self.store["info"][f"{device_id}/{number}"] = {
                "type": int(kind_code) if kind_code and kind_code > 0 else None, "version": world.text_or_none(data.get("version"), 60),
                "caps": world.text_or_none(data.get("caps"), 400), "group": int(group) if group is not None and group >= 0 else None,
                "at": at}
        elif kind == "esphome.bridge_link_reply":
            self._on_reply(device_id, number, data, at)
        elif kind == "esphome.fastcon_lamp_report":
            self._on_report(device_id, number, data, at)
        self.store.dirty = True

    def _on_entity(self, device_id, data):
        """Which lamps a light of the bridge stands for."""
        lights = str(data.get("light_ids") or "").split(",")
        entry = {"group": data.get("group") == "true", "lights": [int(i) if i.isascii() and i.isdigit() and len(i) <= 3 else 0 for i in lights]}
        if "send_from" in data:                                  # which bridge sends for it (sender.py). Not in older firmware, and "" is: can't be chosen
            route, why = data.get("send_from"), data.get("send_from_why")
            entry |= {"from": route if route in sender.ROUTES else None, "why": why if why in sender.WHY else None}
        if data.get("group") not in ("true", "false") or not good_entity(entry):
            return
        sub = data.get("sub_device", "")                         # "": firmware that does not say it
        if not isinstance(sub, str) or sub and not re.fullmatch(r"\d{1,10}", sub, re.A):
            return
        # Under both: which one Home Assistant's ID of the light has depends on its version (world.light_ref).
        for form, own in (("id", data.get("object_id")), ("name", data.get("name"))):
            if isinstance(own, str) and 0 < len(own) <= 200:
                self.store["entities"][world.told_key(device_id, form, sub, own)] = entry
                self.store.dirty = True
        self.start_over.settle_numbers(device_id)

    def _heard_before(self, device_id, number, told):
        """A bridge forgets its counts when it restarts, but not hearing a lamp since then is not the same as never. told: what new words replace."""
        ear = self.world.partner(device_id) if told and told.get("by") == "other" else device_id
        if told and told["heardAt"] and ear:
            key = f"{ear}/{number}"
            self.store["earlier"][key] = max(told["heardAt"], self.store["earlier"].get(key, 0))

    def _on_report(self, device_id, number, data, at):
        """The bridge's own judgment of a lamp, and the lamp's last answer with its signal. Empty text: not known."""
        def whole(name, low, high):
            value = world.number_or_none(data.get(name))
            return int(value) if value is not None and low <= value <= high else None
        verdict, age = data.get("verdict"), whole("age_s", 0, 10**9)
        if verdict not in VERDICTS:
            return
        heard_at = max(0, at - age * 1000) if age is not None else None     # up to a second too late: age_s has whole seconds
        self._heard_before(device_id, number, self.store["reports"].get(f"{device_id}/{number}"))
        self.store["reports"][f"{device_id}/{number}"] = {
            "verdict": verdict, "signal": whole("signal", -200, -1), "best": whole("signal_best", -200, -1),
            "by": "other" if data.get("heard_by") == "other" else "this", "questions": whole("questions", 0, 10**9),
            "answers": whole("answers", 0, 10**9), "heardAt": heard_at, "at": at,
            **({"known": False} if data.get("known") == "false" else {})}
        lamp = self.world.lamp_by_number(device_id, number, self.store)
        rgb = [whole(name, 0, 255) for name in ("red", "green", "blue")]
        if heard_at is None or data.get("on") not in ("true", "false") or not lamp:
            return
        heard_at = max(0, heard_at - 999)       # so that an answer from right before a command never counts as one to it
        on, modes = data["on"] == "true", self.world.modes(lamp)
        # As for the lamp's raw answer: the layout was checked with color-and-white lamps only.
        if modes["color"] and modes["white"] and (self.store["replies"].get(lamp) or {"at": 0})["at"] <= heard_at:
            color = world.said_color(rgb, whole("warm", 0, 255), whole("cold", 0, 255)) if on else None
            self.store["replies"][lamp] = {"on": on, "brightness": (whole("brightness", 1, 255) if on else None), "color": color, "at": heard_at}

    def _on_stats(self, device_id, number, data, at):
        def count(name):
            value = world.number_or_none(data.get(name))
            return int(value) if value is not None and value >= 0 else None
        ago, before = count("last_heard_ms"), self.store["stats"].get(f"{device_id}/{number}")
        queries, answered = count("queries"), count("answered")
        missed = before.get("missed", None if before.get("silent") else 0) if before else 0
        silent, restarted = before and before.get("silent"), bool(before and before.get("restarted")) and ago is None
        if before and None not in (queries, answered, before["queries"], before["answered"]):
            # The bridge counts a question only if it listened for the answer. After its restart it counts from 0.
            asked, heard = (before["queries"], before["answered"]) if queries >= before["queries"] else (0, 0)
            restarted = restarted or queries < before["queries"] and ago is None
            silent = None if answered > heard else [before["at"], at] if queries > asked else silent
            missed = 0 if answered > heard else None if missed is None else missed + queries - asked
        device = self.world.bridges.get(device_id) or {}         # with which board and firmware this was measured: the bridge may get others later
        self._heard_before(device_id, number, before)
        self.store["stats"][f"{device_id}/{number}"] = {
            "rssi": world.triple(data.get("rssi")), "heardAt": at - ago if ago is not None else None, "queries": queries,
            "answered": answered, "rate": count("rate"), "at": at, "silent": silent, "missed": missed, "restarted": restarted, "key": self._key_number(data),
            "direct": world.answered_of(data.get("direct")), "relay": world.answered_of(data.get("relay")), "replyMs": world.triple(data.get("lat_ms")),
            "board": world.text_or_none(device.get("model")), "firmware": world.text_or_none(device.get("sw_version"))}

    @staticmethod
    def _key_number(data):
        """The number of the key that the lamp's last answer had. 0: the bridge does not know. None: its firmware does not say that."""
        value = world.number_or_none(data.get("key"))
        return None if "key" not in data else int(value) if value in range(1, 256) else 0

    def _on_reply(self, device_id, number, data, at):
        """A lamp's answer that the other bridge heard and passed on."""
        if data.get("strong") == "true" and str(data.get("kind")) == "0":
            self._keep_reply(self.world.lamp_by_number(device_id, number, self.store), data.get("data"), at)

    def _keep_reply(self, lamp, data, at):
        modes = self.world.modes(lamp) if lamp else {}
        # The layout of the answer was checked with color-and-white lamps only.
        look = world.decode_state(data) if modes.get("color") and modes.get("white") else None
        if look:
            self.store["replies"][lamp] = {**look, "at": at}

    def forget_number(self, number, bridge, network, freed=False):
        """Another lamp has this number from now on, or none: what was asked and told before is about the old one.
        bridge: the one that reached the old lamp, or None if nobody knows. network: the ID of the saved network.
        freed: no lamp has the number now, as far as this network goes. What may be about another saved lamp stays then."""
        saved = self.networks.get(network)
        if freed and saved and any(n == number for n, _ in self.pairing.entries(saved)):
            return
        self._forget_own(number, network)
        bridges = self.near(bridge)
        if not ((freed or bridges is None) and self.sharing(number, network, bridges)):
            self._forget_at(number, bridges)

    def forget_network(self, network):
        """It was deleted. Its lamps were not reset, so a light that Home Assistant still has keeps what is known about it."""
        for number, saved in self.pairing.entries(network):
            self._forget_own(number, network.id)
            bridges = self.near(saved.bridge)
            if not self.sharing(number, network.id, bridges) and not self.has_light(number, bridges):
                self._forget_at(number, bridges)

    def near(self, bridge):
        """The bridge and its partner, now or before. None: nobody knows the bridge here, so it can be any."""
        there, store = self.world, self.store
        if bridge not in ({*there.bridges, *there.found} if there else {*store["partners"], *(k.rpartition("/")[0] for t in TOLD for k in store[t])}):
            return None
        return {bridge, store["partners"].get(bridge), *(there.network(bridge) if there else ())} - {None}

    def sharing(self, number, network, bridges, networks=None):
        """The other saved networks that have this number too and that these bridges use. bridges None: any."""
        return [n for n in (networks or self.networks).all() if n.id != network and any(k == number for k, _ in self.pairing.entries(n))
                and (bridges is None or any(x.bridge in bridges for _, x in self.pairing.entries(n)))]

    def has_light(self, number, bridges):
        """Whether a light of these bridges stands for this lamp number, alone or as a group. bridges None: any."""
        there = self.world
        return there is not None and any(number in there.numbers(i, self.store) for i, l in there.every.items()
                                         if i not in there.bluetooth and (bridges is None or l["device_id"] in bridges))

    def _lights_forgotten(self, number, bridge, network, networks):
        """The lights that forget_number() is about, if the saved networks were these."""
        bridges = self.near(bridge)
        shared = bridges is None and self.sharing(number, network, bridges, networks)
        return [*self._own_lights(number, network), *([] if shared else self._lights_at(number, bridges))]

    def _lights_at(self, number, bridges):
        """The lights of these bridges for the lamp with this number, without groups. bridges None: any."""
        there = self.world
        return [i for i, l in there.every.items() if i not in there.bluetooth and there.kind(i, self.store) != "group"
                and there.number(i, self.store) == number and (bridges is None or l["device_id"] in bridges)] if there else []

    def _own_lights(self, number, network):
        return [i for i, own in self.store["bluetooth"].items() if world.bluetooth_lamp(own) == (network, number)]

    def _forget_at(self, number, bridges):
        for table in TOLD:
            for key in [k for k in self.store[table] if k.rpartition("/")[2] == str(number) and (bridges is None or k.rpartition("/")[0] in bridges)]:
                del self.store[table][key]
        lamps = self._lights_at(number, bridges)
        self._forget_twins(lamps)
        for lamp in lamps:
            self.forget_lamp(lamp)
        self.store.dirty = True

    def _forget_own(self, number, network):
        """The light of this computer's Bluetooth, also if Home Assistant does not have it right now: the next lamp gets the same one."""
        lamps = self._own_lights(number, network)
        self._forget_twins(lamps)
        for lamp in lamps:
            self.forget_lamp(lamp)
        if self.bluetooth:
            self.bluetooth.looks.pop(f"{world.BLUETOOTH}_{network}_{number}", None)
        self.store.dirty = True

    def _know_own_lights(self):
        """Remembers which lights are the add-on's own, for when they are gone."""
        known = self.store["bluetooth"]
        now = {i: own for i, own in known.items() if i not in self.world.lamps} | self.world.bluetooth
        if now != known:
            known.clear()
            known.update(now)
            self.store.dirty = True

    def forget_lamp(self, lamp):
        """The same for a light that stands for another lamp now."""
        for name in ("replies", "asked"):
            self.store[name].pop(lamp, None)
        self.asking.pop(lamp, None)
        if lamp in self.running:
            self._effect_ended([lamp])

    def _forget_twins(self, lamps):
        """These lights get another lamp: what the user said about them, where it is on the picture and how the old one was reached does not hold any more."""
        for key in [k for k in self.store["same"] if set(k.split("|")) & set(lamps)]:
            del self.store["same"][key]
        for lamp in self.world.all_ways(lamps) if self.world else lamps:
            for table in (self.store["pins"], self.store["chosen"], self.store["places"], self.store["ground"], self.missed, self.changes):
                table.pop(lamp, None)

    # -- life ----------------------------------------------------------------------------------------------------------

    def view(self, now=None):
        now = now or now_ms()
        if self.world:
            self._pair_up(now)
        self.asking = {k: v for k, v in self.asking.items() if now - v < 3_600_000}
        for lamp in [k for k, v in self.running.items() if now - v["at"] >= 86_400_000]:
            del self.running[lamp]
            self.store.dirty = True
        self.looking = True
        try:
            changes = self.history.way_changes()
            return {"ready": self.world is not None, "preview": self.preview, "now": now, "networks": self._networks_view(), "steps": self.steps, "install": self.install.view(),
                    "map": {**netmap.view(self.world, self.store, now, changes), "picture": self.picture.about, "satellite": self._satellite()} if self.world else None,
                    "networksProblem": self.networks.locked and {"text": self.networks.locked, "startOver": self.networks.damaged},
                    **({**self._with_waiting(self.world.view(self.store, self.asking, now, self.running)), **self._shows_view(now), "startOver": self.start_over.view(), "setups": self.first_key.view(), "setNetworks": self.first_key.networks(), "installs": self.install.bridges(), "pair": self.pairing.view(), "offers": self.offers.view(), "keyBridges": self.rekey.bridges(), "askKeys": self.bridge_keys.view()} if self.world else {})}
        finally:
            self.looking = False

    def _shows_view(self, now):
        rows = self.shows.view(now)
        return {"shows": [{k: v for k, v in s.items() if k not in ("script", "kind", "bridge")} for s in rows], "showsBy": self.shows.by(rows), "showsMissed": self.shows.can_miss()}

    def _with_waiting(self, view):
        lit = self._lamps_with_a_light()
        for bridge in view["bridges"]:
            if bridge["firmware"]:
                bridge["firmware"]["waiting"] = self._flash_reasons(bridge["id"], lit)
        self.removal.tell(view)
        return view

    def _flash_reasons(self, bridge, lit):
        """What was changed here and works only after this bridge gets a new firmware: [{"kind", "text", "href": the page to finish it, or None}].
        Only what is sure. "key": the user says when that is done (Networks.flashed), a bridge can't. lit: _lamps_with_a_light()."""
        out = [{"kind": "key", "text": f"Put the new key of {n.name} into this bridge's configuration.", "href": f"#/rekey/{n.id}"}
               for n in self.networks.all() if bridge in n.flash and not n.change]     # while the key changes again, that page has other steps
        if lit is None or not self._needs_a_flash_for_lamps(bridge):
            return out
        told = set()
        for n in self.networks.all():
            names = [l.name for l in n.lamps if l.bridge == bridge and l.number not in lit and not self._own_lights(l.number, n.id)]
            told |= {l.number for l in n.lamps}
            if names:
                out.append({"kind": "lamp", "text": f"{names[0]} is paired, but has no light here yet." if len(names) == 1 else
                            f"{len(names)} lamps are paired, but have no lights here yet.", "href": f"#/network/{n.id}"})
        found = offers.report(self.world, bridge)               # paired by the bridge itself: no network here has such a lamp
        for number, *_, state, reason in found["lamps"] if found else ():
            if state == "paired" and reason == "needs_light" and number not in told | lit:
                out.append({"kind": "lamp", "text": f"Lamp {number} is paired, but has no light here yet.", "href": None})
        return out

    def _lamps_with_a_light(self):
        """The numbers of all lamps that some bridge has a light for: as the bridges told it, and also as the user typed it.
        None: not sure, because a light never told which lamps it stands for, is switched off in Home Assistant, or is at a bridge that is not added."""
        there = self.world
        lights = [i for i in there.every if i not in there.bluetooth]
        told = [t for i in lights if (t := there.reported(i, self.store)) or not there.only_switches(i)]
        if there.disabled or any(f["lamps"] and not f["bluetooth"] for f in there.found.values()) or not all(told):
            return None
        return {n for t in told for n in t["lights"]} | {self.store["numbers"].get(i) for i in lights} - {None}

    def _needs_a_flash_for_lamps(self, bridge):
        """Whether a new lamp surely needs a new firmware here: this bridge and its partner are online, and neither has lamp slots."""
        there, near = self.world, self.near(bridge) or set()
        return near <= set(there.bridges) and all(
            b in there.prefix and f"{there.prefix[b]}_fastcon_slot_add" not in there.services and there.online(b) is True for b in near)

    def _networks_view(self):
        """For the page: no key and no device IDs, only whether a key is there."""
        def lamp(n, l):         # bridges: the names of those that can reach it, if that is known
            near = self.world.network(l.bridge) if self.world and l.bridge in self.world.bridges else []
            return {"number": l.number, "name": l.name, "typeText": kind_text(l.type), "groups": [n.groups.get(g, f"Group {g}") for g in l.groups],
                    "bridges": sorted(self.world.bridge_name(b) for b in near) or None}
        view = [{"id": n.id, "name": n.name, "key": n.key is not None, "unsure": sorted(n.unsure), "lamps": [lamp(n, l) for l in n.lamps],
                 "removed": [{**lamp(n, r.lamp), "at": r.at, "otherKey": r.other_key} for _, r in sorted(n.removed.items())]} for n in self.networks.all()]
        # mark: the page sends it back with a yes, which is only good for what it has shown
        view = [{**n, "mark": hashlib.sha256(json.dumps(n).encode()).hexdigest()[:16]} for n in view]
        return [{**v, "change": n.change and self.rekey.view(n), "flash": sorted((
            {"id": b, "name": self.world.told_name(b) if self.world else "A bridge that is gone", "got": number is not None, "several": self.rekey.several(b, number)} for b, number in n.flash.items()), key=lambda b: b["name"])}
            for v, n in zip(view, self.networks.all())]

    def network_mark(self, network_id):
        return next((n["mark"] for n in self._networks_view() if n["id"] == network_id), None)

    def bridges(self):
        """The IDs of the bridges that are known here."""
        return set(self.world.bridges) if self.world else set()

    def bridge_name(self, bridge):
        return self.world.bridge_name(bridge) if self.world and bridge in self.world.bridges else None

    def _look_changed(self, entity_id, old):
        """Remembers when a light went from one look to another. Coming back from "unavailable" is no change of the lamp."""
        new = self.world.look(entity_id) if entity_id in self.world.lamps else None
        if old and new and old != new:
            self.changes[entity_id] = world.millis(self.world.states[entity_id].get("last_updated")) or now_ms()
            for light in self.world.with_members([entity_id], self.store):       # a group light commands its members too
                self._wakes(self.world, light)

    def _forget_old_names(self):
        """Home Assistant drops a light that its bridge does not have any more, or not under this name. What the bridge told of it goes, too."""
        for key in self.world.forgotten(self.store):
            del self.store["entities"][key]
            self.store.dirty = True

    def _see(self, devices, entities, states, areas, services, scripts):
        """What Home Assistant told: the bridges, their lamps and the rest."""
        ours = [e for e in entities if e.get("platform") == "esphome" or world.bluetooth_lamp(e.get("unique_id"))]
        there = {e.get("device_id") for e in ours}
        self.registry = [d for d in devices if d["id"] in there], ours, areas, services, scripts
        self._new_world(states)

    def see_again(self):
        """The same after the user has added or removed a bridge. At once: a command that waits is checked against this."""
        if self.world:
            self._new_world(self.world.states)

    def _new_world(self, states):
        devices, entities, areas, services, scripts = self.registry
        self.start_over.recognize()
        self.world = world.World(devices, entities, states, areas, services, scripts, self.show_prefix, self.store["prefixes"], self.store["bridges"], self.store["removed"], self.store["nodes"])
        self._keep_nodes({d["id"] for d in devices})
        self.start_over.know_bridges()
        self.start_over.settle_numbers()
        self.pairing.forget_wrong_partners()
        self._keep_states()
        self.world.changes = self.changes
        self._look_at_lists()
        self.history.loaded(self.world)
        self._know_own_lights()
        self.removal.look()

    def _keep_nodes(self, devices):
        """What the bridges say of their own names, for when they are offline. One whose firmware does not say it any more is known by its other name again."""
        kept = {**{b: n for b, n in self.store["nodes"].items() if b not in devices}, **self.world.nodes}
        if kept != self.store["nodes"]:
            self.store["nodes"].clear()
            self.store["nodes"].update(kept)
            self.store.dirty = True

    def _node_told(self, entity_id):
        """A bridge has said its own name: from now on exactly these actions are its own. True if that is news."""
        bridge, said = self.world.node_sensors.get(entity_id), world.node_prefix((self.world.states.get(entity_id) or {}).get("state"))
        if not bridge or not said or self.world.nodes.get(bridge) == said:
            return False
        self.see_again()
        return True

    def _keep_states(self):
        pass

    def _look_at_lists(self):
        self.world.listed = self.listed
        for bridge in self.world.bridges:
            self.world.look_at_list(bridge)
        self.pairing.notice()
        self.offers.look()

    def _later(self, job):
        async def run():
            try:
                await job
            except (NotReady, Refused, aiohttp.ClientError, OSError, asyncio.TimeoutError, KeyError) as err:
                LOG.info("follow-up ended: %s", type(err).__name__)
        task = asyncio.create_task(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def start(self):
        pass

    async def stop(self):
        if self.store.dirty:        # first of all: the container may not get the time for the rest
            self.store.save()
        if self.bluetooth:
            await self.bluetooth.stop()
        self.install.forget()
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.world = None           # a request that still waits must not send any more
        if self.store.dirty:
            self.store.save()


class FixtureHub(Hub):
    """A saved snapshot instead of Home Assistant. Commands change the copy in memory and are logged."""
    preview = True
    SHOW_S = 20
    PAIR_STEP_S = 1
    SLOT_RESTART_S = 2

    def __init__(self, store, raw, show_prefix="", networks=None):
        super().__init__(store, show_prefix, networks)
        self.sent, self.areas_sent, self.bridges_sent = [], [], []
        self.install = PreviewInstall(self, raw.get("install", {}))
        self.rekey.born = float("-inf")              # nothing was sent before
        self.pause = 0
        raw = copy.deepcopy(raw)
        self._to_now(raw)
        self.house = home_of(raw["states"])
        if "settings" in raw:
            store.load(raw["settings"])
        self._see(raw["devices"], raw["entities"], {s["entity_id"]: s for s in raw["states"]}, raw["areas"],
                  raw.get("esphome_services") or {}, raw.get("script_services"))
        self.offering = raw.get("offering", [])      # made-up lamps that wait to be paired
        self.pairs = 0
        self.playing = {}            # (bridge, kind of show) -> what it would play
        self.slots_left = {}         # (bridge, number) -> the lights that left a lamp slot
        self.slot_lamps = {}         # light of a lamp slot -> device ID of the lamp that was paired into it here
        self.answers = raw.get("bridge_keys", {})    # bridge -> what it says when it is asked for its keys
        self.keys, self.key_lights = {}, {}          # bridge -> what it would have in its key ring, and which lamp is on which key
        self.first = {b for b in self.world.bridges if self.world.no_key(b)}
        self.events = raw.get("events", [])
        self._tell(self.events)

    def _tell(self, events):
        for event in events:
            self.on_event(event["type"], event["data"], now_ms() - round(event.get("ago_s", 0) * 1000))

    @staticmethod
    def _to_now(raw):
        """Moves the snapshot's times so that it was taken now."""
        stamps = [s[k] for s in raw["states"] for k in ("last_reported", "last_updated") if s.get(k)]
        shift = datetime.now(timezone.utc) - max(datetime.fromisoformat(t) for t in stamps) if stamps else None

        def moved(text):
            return (datetime.fromisoformat(text) + shift).isoformat()
        for state in raw["states"]:
            for key in ("last_changed", "last_reported", "last_updated"):
                if state.get(key):
                    state[key] = moved(state[key])
            if state["attributes"].get("last_triggered"):
                state["attributes"]["last_triggered"] = moved(state["attributes"]["last_triggered"])

    def _set(self, entity_id, value, **attributes):
        state, old = self.world.states[entity_id], self.world.look(entity_id) if entity_id in self.world.lamps else None
        at, was_on = datetime.now(timezone.utc).isoformat(), state["state"] == "on"
        if state["state"] != value:
            state["last_changed"] = at
        state.update(state=value, last_updated=at, last_reported=at)
        state["attributes"].update(attributes)
        if was_on and entity_id in self.world.show_scripts():
            self.shows.script_ended(entity_id)
        self._look_changed(entity_id, old)
        self._node_told(entity_id)
        self._look_at_lists()
        self.history.changed(self.world, entity_id)
        self.pairing.look()

    async def _send(self, call):
        LOG.info("preview, nothing is sent: %s.%s %s", call.domain, call.service, json.dumps({k: v for k, v in call.data.items() if k not in ("device_id", "key_hex")}))
        fields = ((self.registry[3] or {}).get(call.service) or {}).get("fields") if call.domain == "esphome" else None
        if fields and set(fields) != set(call.data):
            raise NotTaken                           # Home Assistant takes exactly the fields that the bridge has
        self.sent.append(call)
        if call.domain == "light":
            for lamp in call.data["entity_id"]:
                self._set_light(lamp, call)
        elif call.domain == "button":
            pass
        elif call.domain == "script" and call.service == "turn_off":
            self._set(call.data["entity_id"], "off")
        elif call.domain == "script":
            await self._run_script(call.data["entity_id"])
        elif call.service.endswith(("_fastcon_pair_device", f"_{calls.SLOT_PAIR}", "_fastcon_stop_pairing", "_fastcon_clear_pairing")):
            self._pair(call)
        elif call.service.endswith(("_fastcon_pairing_mode", "_fastcon_offer_accept", "_fastcon_offer_ignore")):
            self._offer(call)
        elif call.service.endswith(f"_{sender.ACTION}"):
            asyncio.get_running_loop().call_later(0.01, self._send_from, call)      # the answer comes after the call
        elif call.service.endswith("_fastcon_lamp_report"):
            bridge = next(b for b, p in self.world.prefix.items() if call.service == f"{p}_fastcon_lamp_report")
            self._tell(e for e in self.events if e["type"] in ("esphome.fastcon_light_entity", "esphome.fastcon_lamp_report") and e["data"].get("device_id") == bridge)
        elif re.search(r"_(lamp|light)_show_\w+$", call.service):
            self._show(call)
        elif call.service.endswith(f"_{calls.SLOT_REMOVE}"):
            asyncio.get_running_loop().call_later(0.01, self._slot_removed, call)
        elif call.service.endswith(f"_{calls.SLOT_LIST}"):
            asyncio.get_running_loop().call_later(0.01, self._slot_list, call)
        elif call.service.endswith(f"_{calls.SLOT_ADD}"):
            asyncio.get_running_loop().call_later(0.01, self._slot_added, call)
        else:
            self._key(call)

    def _in_slots(self, bridge):
        return [(i, self.world.reported_number(i, self.store)) for i, l in self.world.lamps.items() if l["device_id"] == bridge and removal.in_slot(l)]

    def _slot_list(self, call):
        """One event for each lamp. Like in Home Assistant, device_id is the lamp's own: it hides the one of the bridge."""
        bridge = next(b for b, p in self.world.prefix.items() if call.service == f"{p}_{calls.SLOT_LIST}")
        held, ring = [(i, n) for i, n in self._in_slots(bridge) if n], self.world.key_ring(bridge)
        for light, number in held or [(None, 0)]:
            self.on_event(removal.EVENT, {"light_id": str(number), "key_number": str(ring["active"] if ring else 1), "light_type": "rgbcw" if light else "", "name": self.world.lamp_name(light) if light else "",
                                          "device_id": "", "light": "yes" if light else "", "used": str(len(held)), "slots": "20"}, now_ms())

    def _slot_added(self, call):
        """The bridge says what it did, and after its restart Home Assistant has a new light."""
        bridge, number = next(b for b, p in self.world.prefix.items() if call.service == f"{p}_{calls.SLOT_ADD}"), call.data["light_id"]
        held = [i for i, n in self._in_slots(bridge) if n == number]
        if sensor := self.world.sensors[bridge].get(removal.SENSOR):
            self._set(sensor, f'1/20; Adding refused: light {number} is "{self.world.lamp_name(held[0])}"' if held else f'1/20; added light {number} "{call.data["name"]}"; restarting soon')

        def restarted():
            for row, state in self.slots_left.pop((bridge, number), ()) if not held else ():
                devices, entities, *rest = self.registry
                self.registry = (devices, [*entities, row], *rest)
                self.world.states[row["entity_id"]] = state
                self.see_again()
        asyncio.get_running_loop().call_later(self.SLOT_RESTART_S, restarted)

    def _slot_removed(self, call):
        """What a bridge would say, and what Home Assistant does once the bridge is back: it drops the light."""
        bridge, number = next(b for b, p in self.world.prefix.items() if call.service == f"{p}_{calls.SLOT_REMOVE}"), call.data["light_id"]
        gone = [i for i, n in self._in_slots(bridge) if n == number]
        self.slots_left[bridge, number] = [copy.deepcopy([r for r in self.registry[1] if r["entity_id"] == i] + [self.world.states[i]]) for i in gone]
        if sensor := self.world.sensors[bridge].get(removal.SENSOR):
            self._set(sensor, f'1/20; removed light {number} "Lamp"; restarting soon' if gone else f"1/20; Removing refused: no slot has light {number}")

        def restarted():
            devices, entities, *rest = self.registry
            self.registry = (devices, [e for e in entities if e["entity_id"] not in gone], *rest)
            self.see_again()
        asyncio.get_running_loop().call_later(self.SLOT_RESTART_S, restarted)

    async def _ask_keys(self, call):
        self.sent.append(call)
        bridge = next(b for b, p in self.world.prefix.items() if call.service == f"{p}_{GET_KEYS}")
        if bridge in self.first:                 # it had no key at the start, and has what it got here
            keys, lights = self.keys.get(bridge, {}), dict(self.key_lights.get(bridge, {}))
            for number in (n for i, l in self.world.every.items() if l["device_id"] == bridge and keys for n in self.world.numbers(i, self.store)):
                lights.setdefault(number, min(keys))                         # a light without a key number of its own is on the lowest key
            return {"keys": [{"number": n, "key": k, "lamps": sorted(l for l, on in lights.items() if on == n)} for n, k in sorted(keys.items())], "placeholder": False}
        if bridge not in self.answers:
            raise NotTaken
        return self.answers[bridge]

    def _show(self, call):
        """What a bridge that tells its shows would answer. An older one only plays."""
        bridge, kind, what = next((b, k, call.service.removeprefix(f"{p}_{k}_")) for b, p in self.world.prefix.items() for k in shows.ASK if call.service.startswith(f"{p}_{k}_"))
        if f"{self.world.prefix[bridge]}_{shows.ASK[kind]}" not in self.world.services:
            return
        listed = {e["data"]["show"]: e["data"] for e in self.events if shows.EVENTS.get(e["type"]) == kind and e["data"]["device_id"] == bridge}
        run, now = self.playing.get((bridge, kind)), now_ms()

        def tell(state, show="", **more):
            self.on_event(f"esphome.{kind}", {"elapsed_s": "0", "length_s": "0", "until_stopped": "false", **listed.get(show, {}), "device_id": bridge, "show": show, "state": state, **more}, now_ms())
        if what == "list":
            for show in listed:
                tell("listed", show)
        if what in ("start", "pick"):
            run = self.playing[bridge, kind] = {"show": str(call.data["show"]), "at": now, "paused": None}
            self._later(self._show_ends(bridge, kind, run, tell, float(listed.get(run["show"], {}).get("length_s", 20))))
        elif what == "stop":
            self.playing.pop((bridge, kind), None)
        elif what == "pause" and run and not run["paused"]:
            run["paused"] = now
        elif what == "resume" and run and run["paused"]:
            run["at"], run["paused"] = run["at"] + now - run["paused"], None
        run = self.playing.get((bridge, kind))
        tell(*(("paused" if run["paused"] else "playing", run["show"]) if run else ("off",)),
             **({"elapsed_s": str(((run["paused"] or now) - run["at"]) / 1000)} if run else {}))

    async def _show_ends(self, bridge, kind, run, tell, seconds):
        while self.playing.get((bridge, kind)) is run:
            if not run["paused"] and now_ms() - run["at"] >= seconds * 1000:
                del self.playing[bridge, kind]
                tell("off", run["show"])
                return
            await asyncio.sleep(0.2)

    def _send_from(self, call):
        """What a bridge would answer: which one sends for this light now."""
        bridge = next(b for b, p in self.world.prefix.items() if call.service == f"{p}_{sender.ACTION}")
        for key, entry in self.store["entities"].items():
            if key.startswith(f"{bridge}/") and not entry["group"] and entry["lights"] == [call.data["light_id"]] and entry.get("from"):
                self.store["entities"][key] = {**entry, "from": "this" if call.data["from"] == "default" else call.data["from"]}

    def _key(self, call):
        """What a bridge would do with its keys, and say in its sensor."""
        bridge = next((b for b, p in self.world.prefix.items() if call.service.startswith(f"{p}_fastcon")), None)
        ring = bridge and self.world.key_ring(bridge)
        action, data = call.service.partition("_fastcon_")[2], call.data
        if not ring or action not in ("set_key", "use_key", "set_light_kvno", "forget_key"):
            return
        # What was there at the start is taken for the keys of the saved networks. Nobody has told the preview what they are.
        saved = [n.key.hex() for n in self.networks.all() if n.key]
        keys = self.keys.setdefault(bridge, dict(zip_longest(ring["keys"], saved[:len(ring["keys"])])))
        lights, active, number = self.key_lights.setdefault(bridge, {}), ring["active"], data["kvno"]
        if action == "set_key":
            if number not in keys and len(keys) < 4 and number > min(keys, default=0) and data["key_hex"] not in keys.values():
                keys[number] = data["key_hex"]
            active = number if data["make_active"] and keys.get(number) == data["key_hex"] else active
        elif number in keys and action == "use_key":
            active = number
        elif number in keys and action == "set_light_kvno":
            lights.update(dict.fromkeys(data["light_ids"], number))
        elif number in keys and number != active and number not in lights.values():
            if number != min(keys) or all(n in lights for i, l in self.world.every.items() if l["device_id"] == bridge for n in self.world.numbers(i, self.store)):
                del keys[number]
        self._set(self.world.sensors[bridge]["FastCon key ring"], f"active={active} keys={','.join(map(str, sorted(keys))) or 0} lights={zlib.crc32(repr(sorted(lights.items())).encode()):08x}")

    def _offer(self, call):
        """What a bridge would say in its sensor of offered lamps."""
        bridge = next(b for b, p in self.world.prefix.items() if call.service.startswith(f"{p}_fastcon"))
        sensor, data = self.world.sensors[bridge].get("FastCon pairing offers"), call.data
        if not sensor:
            return
        mode, _, text = self.world.states[sensor]["state"].partition("|")
        lamps = [e.split(",") for e in text.split(";") if e]
        if "mode" in data:
            mode = f"timed:{mode.removeprefix('timed:')}" if data["mode"] == "auto" else data["mode"]
            lamps = [] if data["mode"] == "never" else lamps
        elif call.service.endswith("_ignore"):
            lamps = [e for e in lamps if e[1] != data["lamp"]]
        else:
            own = [e[1] for e in lamps if e[0] == str(data["light_id"])] == [data["lamp"]] and self.offers._slot(bridge, data["light_id"])      # it has its light already
            for e in lamps:
                if e[1] == data["lamp"]:
                    e[0], e[4], e[5] = str(data["light_id"]), "paired", "" if own else "no_slot" if self.pairing.full(bridge) else "needs_light"
        self._set(sensor, f"{mode}|" + "".join(",".join(e) + ";" for e in lamps))

    def _pair(self, call):
        """What a bridge would say in its pairing sensor."""
        bridge = next(b for b, p in self.world.prefix.items() if call.service.startswith(f"{p}_fastcon"))
        sensor = self.world.sensors[bridge].get("FastCon pairing")
        named = call.data["name"] if call.service.endswith(f"_{calls.SLOT_PAIR}") else None
        if named is not None and not self._slot_pair(bridge, call.data["light_id"], named, call.data["device_id"], sensor and self.world.states[sensor]["state"]):
            return
        if not sensor:
            return
        self.pairs += 1
        turn, heard = self.pairs, "heard=9/3/{}/0/0/0/0/0/0/0;"
        text = self.world.states[sensor]["state"].partition("|")[2]
        if call.service.endswith("_stop_pairing"):
            self._set(sensor, f"off|{text}")
        elif call.service.endswith("_clear_pairing"):
            self._set(sensor, "off|")
        else:
            wanted, number = call.data["device_id"], call.data["light_id"]
            self._set(sensor, "on|heard=0/0/0/0/0/0/0/0/0/0;")

            async def answers():
                for state in ("wait", "ok"):
                    await asyncio.sleep(self.PAIR_STEP_S)
                    if turn != self.pairs:
                        return
                    entries = "".join(f"{number},{l['device_id']},{l['type']},{state};" if l["device_id"] == wanted else
                                      f"0,{l['device_id']},{l['type']},seen;" for l in self.offering)
                    if state == "ok" and any(l["device_id"] == wanted for l in self.offering) and f"{self.world.prefix[bridge]}_{calls.SLOT_ADD}" in self.world.services:
                        self._slot_paired(bridge, number, wanted, named)
                    self._set(sensor, f"on|{entries}{heard.format(len(self.offering))}")
                await asyncio.sleep(call.data["seconds"])
                if turn == self.pairs:
                    self._set(sensor, f"off|{entries}{heard.format(len(self.offering))}")
            self._later(answers())

    def _slots_say(self, bridge, text, more=0):
        """Its lamp slot sensor: how many are used, how many there are, and the last thing it did or refused."""
        if sensor := self.world.sensors[bridge].get(removal.SENSOR):
            used, slots = self._slot_count(bridge)
            self._set(sensor, f"{used + more}/{slots}; {text}")

    def _slot_count(self, bridge):
        sensor = self.world.sensors[bridge].get(removal.SENSOR)
        said = re.match(r"(\d+)/(\d+)", self.world.states[sensor]["state"] if sensor else "")
        return (int(said[1]), int(said[2])) if said else (len(self._in_slots(bridge)), 20)

    def _slot_names(self, bridge, but=None):
        return {bare((self.world.lamps[i].get("sub_device") or {}).get("name") or "").lower() for i, _ in self._in_slots(bridge) if i != but}

    def _slot_of(self, bridge, device_id):
        """The light that this lamp has in a slot already. Only known for those that were paired here."""
        return next((i for i, _ in self._in_slots(bridge) if self.slot_lamps.get(i) == device_id), None)

    def _slot_pair(self, bridge, number, name, device_id, report):
        """Whether it starts, in the order of pair_lamp() in components/fastcon/fastcon_lamp_slots.cpp."""
        mine, (used, slots) = self._slot_of(bridge, device_id), self._slot_count(bridge)
        holder = next((i for i, n in self._in_slots(bridge) if n == number and i != mine), None)
        why = (f'light {number} is "{self.world.lamp_name(holder)}"; remove it first' if holder else
               f"a light in the bridge's YAML has light ID {number}" if any(not removal.in_slot(self.world.every[i]) for i in self._lights_at(number, {bridge})) else
               "the name is empty" if not name.strip(" ") else "the name is longer than 40 bytes" if len(name.encode()) > calls.SLOT_NAME_MAX else
               "the name has characters that can't be seen" if not calls.slot_name(name.strip(" ")) else
               "another lamp has this name" if bare(name).lower() in self._slot_names(bridge, mine) else
               f"all {slots} lamp slots are in use" if not mine and used >= slots else
               "the bridge is already pairing" if str(report).startswith("on|") else None)
        self._slots_say(bridge, f"Pairing refused: {why}" if why else f'pairing light {number} "{name}"')
        return not why

    def _slot_paired(self, bridge, number, device_id, name):
        """The bridge takes the paired lamp into a slot (fill_from_pairing_() in components/fastcon/fastcon_lamp_slots.cpp). name: None after fastcon_pair_device."""
        mine, (used, slots) = self._slot_of(bridge, device_id), self._slot_count(bridge)
        if any(not removal.in_slot(self.world.every[i]) for i in self._lights_at(number, {bridge})):
            return                               # its light is the one in the configuration
        if not mine and used >= slots:
            return self._slots_say(bridge, f"A slot light for the paired lamp refused: light {number}: all {slots} lamp slots are in use")
        if name is None or bare(name).lower() in self._slot_names(bridge, mine):
            free = (f"Lamp {number}" + (f" ({n})" if n > 1 else "") for n in count(1))
            name = self.world.lamp_name(mine) if mine else next(n for n in free if n.lower() not in self._slot_names(bridge))
        self._slots_say(bridge, f'paired light {number} "{name}" as rgb; restarting soon', 0 if mine else 1)
        self._later(self._new_slot(bridge, number, device_id, bare(name), mine))

    async def _new_slot(self, bridge, number, device_id, name, mine):
        """A bridge with lamp slots restarts after a pairing, and then Home Assistant has a light for the lamp."""
        await asyncio.sleep(self.SLOT_RESTART_S)
        devices, entities, *rest = self.registry
        device, light = f"{bridge}-slot-{number}", f"light.{self.world.prefix[bridge]}_lamp_{number}"
        if mine:                                 # it keeps its light, with the new name and number
            own, uid = self.world.lamps[mine]["sub_device"]["id"], self.world.lamps[mine]["unique_id"].split("/")[1]
            self.registry = ([{**d, "name": name} if d["id"] == own else d for d in devices], entities, *rest)
            self.see_again()
            self._slot_told(bridge, uid, number)
            return
        if light in self.world.states:
            return
        self.slot_lamps[light] = device_id
        at = datetime.now(timezone.utc).isoformat()
        self.registry = ([*devices, {"id": device, "name": name, "name_by_user": None, "area_id": None, "via_device_id": bridge}],
                         [*entities, {"entity_id": light, "original_name": world.SLOT_LIGHT, "name": None, "device_id": device, "area_id": None, "platform": "esphome", "disabled_by": None,
                                     "unique_id": f"{self.world.prefix[bridge]}/{number}/light/{world.SLOT_LIGHT}"}], *rest)
        self.world.states[light] = {"entity_id": light, "state": "off", "attributes": {"friendly_name": name, "supported_color_modes": ["rgb"]},
                                    "last_changed": at, "last_updated": at, "last_reported": at}
        self.see_again()
        self._slot_told(bridge, number, number)

    def _slot_told(self, bridge, uid, number):
        self.on_event("esphome.fastcon_light_entity", {"device_id": bridge, "name": world.SLOT_LIGHT, "object_id": "light", "sub_device": str(uid), "group": "false", "light_ids": str(number)}, now_ms())

    async def _send_area(self, fields):
        LOG.info("preview, nothing is sent: area %s", json.dumps(fields))
        self.areas_sent.append(fields)

    async def _send_bridge(self, fields):
        LOG.info("preview, nothing is sent: bridge %s", json.dumps(fields))
        self.bridges_sent.append(fields)

    def _set_light(self, lamp, call):
        if lamp not in self.world.states:       # Home Assistant takes such a command too, and nothing happens
            return None
        if call.service == "turn_off":
            return self._set(lamp, "off", brightness=None, color_mode=None, rgb_color=None, effect=None)
        old, data = self.world.states[lamp]["attributes"], call.data
        change = {"effect": data.get("effect", old.get("effect")), "brightness": data.get("white") or data.get("brightness") or old.get("brightness") or 255}
        if "white" in data:
            change.update(color_mode="white", rgb_color=None)
        elif "rgb_color" in data:
            change.update(color_mode="rgb", rgb_color=data["rgb_color"])
        elif "color_temp_kelvin" in data:
            change.update(color_mode="color_temp", color_temp_kelvin=data["color_temp_kelvin"], rgb_color=None)
        return self._set(lamp, "on", **change)

    async def _run_script(self, script):
        playing = [s["script"] for s in self.world.shows() if s["playing"]]
        for other in playing:
            self._set(other, "off")
        if script != self.world.stop_script():
            self._set(script, "on", last_triggered=datetime.now(timezone.utc).isoformat())
            started = self.world.states[script]["attributes"]["last_triggered"]

            async def end():
                await asyncio.sleep(self.SHOW_S)
                state = self.world.states[script]
                if state["state"] == "on" and state["attributes"]["last_triggered"] == started:
                    self._set(script, "off")
            self._later(end())


class LiveHub(Hub):
    """Home Assistant's WebSocket API. Reads the registries and states, keeps them up to date, sends allowed calls."""
    EVENTS = ("state_changed", "esphome.fastcon_link_stats", "esphome.fastcon_lamp_info", "esphome.bridge_link_reply",
              "esphome.fastcon_lamp_report", "esphome.fastcon_light_entity", removal.EVENT, *shows.EVENTS, shows.DONE,
              "device_registry_updated", "entity_registry_updated", "area_registry_updated", "service_registered",
              "service_removed")
    READS = {"get_states", "get_services", "config/device_registry/list", "config/entity_registry/list",
             "config/area_registry/list", "subscribe_events"}

    def __init__(self, store, url, token, show_prefix="", networks=None, history=None):
        super().__init__(store, show_prefix, networks, history)
        self.url, self._token = url, token
        self.ws = None
        self.waiting = {}
        self.next_id = 0
        self.stale = asyncio.Event()
        self.last_view = 0
        self.retry_s = 5
        self.backlog = []        # events that came in while the states were being read
        self.loading = False
        self.trouble = None      # the last reason for no connection that was logged

    def view(self, now=None):
        self.last_view = time.monotonic()
        return super().view(now)

    async def start(self):
        if self.bluetooth:
            self.bluetooth.start()
        for job in (self._run(), self._save_now_and_then(), self._stats_now_and_then()):
            task = asyncio.create_task(job)
            self.tasks.add(task)

    async def _save_now_and_then(self):
        while True:
            await asyncio.sleep(20)
            write = self.history.tick()
            if write:
                await asyncio.to_thread(write)
            if self.store.dirty:
                self.store.save()

    async def _stats_now_and_then(self):
        """While somebody looks at the page: fresh signal numbers. A question to the bridges only, not to the lamps."""
        while True:
            if self.world and time.monotonic() - self.last_view < 30 and self.last_view:
                lamps = [i for i in self.world.lamps if self.world.ask_problem(i, self.store) is None]
                try:
                    await self.read_stats(lamps)
                except (NotReady, Refused, aiohttp.ClientError, OSError, asyncio.TimeoutError, KeyError):
                    pass
                await asyncio.sleep(STATS_EVERY_S)
            await asyncio.sleep(2)

    async def _run(self):
        while True:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(self.url, heartbeat=30, max_msg_size=64 * 1024 * 1024) as ws:
                        await self._session(ws)
                self._no_connection("closed")
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError, NotReady) as err:
                self._no_connection(type(err).__name__)
            except Exception as err:   # a surprise in one answer must not end the add-on
                self._no_connection(where(err))
            finally:
                self.ws = self.world = None
                self.loading, self.backlog = False, []
                self.changes.clear()
                self.pairing.missed()
                self.offers.missed()
                self.told.clear()       # what the bridges told meanwhile was missed
                waiting, self.waiting = self.waiting, {}
                for future in waiting.values():
                    if not future.done():
                        future.set_exception(NotReady())
                        future.exception()      # read once, so that nobody complains if its caller is gone
            await asyncio.sleep(self.retry_s)

    def _no_connection(self, reason):
        """One line for each new reason, not one for every try while Home Assistant restarts."""
        if reason != self.trouble:
            LOG.warning("no connection to Home Assistant (%s); trying again every %g s", reason, self.retry_s)
        self.trouble = reason

    @staticmethod
    async def _hear(ws):
        message = await ws.receive(timeout=30)
        answer = message.json() if message.type == aiohttp.WSMsgType.TEXT else None
        if not isinstance(answer, dict):
            raise NotReady
        return answer

    async def _session(self, ws):
        if (await self._hear(ws)).get("type") != "auth_required":
            raise NotReady
        await ws.send_json({"type": "auth", "access_token": self._token})
        answer = await self._hear(ws)
        if answer.get("type") != "auth_ok":
            raise TokenRefused
        self.history.connected(answer.get("ha_version"))
        self.ws = ws
        loader = asyncio.create_task(self._load_loop())
        loader.add_done_callback(lambda _: asyncio.ensure_future(ws.close()))     # it only ends when something failed
        try:
            async for message in ws:
                if message.type != aiohttp.WSMsgType.TEXT:
                    continue
                answer = message.json()
                if answer.get("type") == "event":
                    self._on_ha_event(answer["event"])
                elif answer.get("type") == "result" and answer.get("id") in self.waiting:
                    future = self.waiting.pop(answer["id"])
                    if not future.done():
                        future.set_result(answer)
            if loader.done():
                loader.result()
        finally:
            loader.cancel()

    async def _command(self, kind, **data):
        if self.ws is None:
            raise NotTaken
        self.next_id += 1
        number = self.next_id
        future = self.waiting[number] = asyncio.get_running_loop().create_future()
        try:
            await self.ws.send_json({"id": number, "type": kind, **data})
            answer = await asyncio.wait_for(future, 30)
        except ConnectionError as err:
            raise NotReady from err
        finally:
            self.waiting.pop(number, None)
        if not answer.get("success"):
            LOG.warning("Home Assistant refused %s", kind)
            raise NotTaken
        return answer.get("result")

    async def _read(self, kind, **data):
        if kind not in self.READS:
            raise Refused(kind)
        return await self._command(kind, **data)

    async def _send(self, call):
        await self._command("call_service", domain=call.domain, service=call.service, service_data=call.data)

    async def _ask_keys(self, call):
        """Home Assistant runs the action and passes on what the bridge answers."""
        result = await self._command("call_service", domain=call.domain, service=call.service, service_data=call.data, return_response=True)
        return result.get("response") if isinstance(result, dict) else None

    async def _send_area(self, fields):
        """With device_id: the area goes there. What the light has itself from before would hide it, so that goes away."""
        lamp, device = fields["entity_id"], fields.get("device_id")
        if device:
            await self._command("config/device_registry/update", device_id=device, area_id=fields["area_id"])
            if not self.there().lamps.get(lamp, {}).get("area_id"):
                return
            fields = {"entity_id": lamp, "area_id": None}
        await self._command("config/entity_registry/update", **fields)

    async def _send_bridge(self, fields):
        await self._command("config/device_registry/update", **fields)

    async def _load_loop(self):
        for event in (*self.EVENTS, *MORE_EVENTS):
            await self._read("subscribe_events", event_type=event)
        while True:
            self.stale.clear()
            await self._load()
            self._later(self.read_reports())
            await self.stale.wait()
            await asyncio.sleep(2)      # changes come in bunches

    async def _load(self):
        # What changes from here on may or may not be in the answers, so it is applied again on top of them.
        self.loading, self.backlog = True, []
        states = await self._read("get_states")
        self.house = home_of(states)
        services = await self._read("get_services")
        devices = await self._read("config/device_registry/list")
        entities = await self._read("config/entity_registry/list")
        areas = await self._read("config/area_registry/list")
        self._see(devices, entities, {s["entity_id"]: s for s in states}, areas, services.get("esphome", {}), services.get("script"))
        self._forget_old_names()
        self.loading, backlog, self.backlog = False, self.backlog, []
        for kind, data, at in backlog:
            self._apply(kind, data, at)
        self.pairing.look()
        self.trouble = None
        LOG.info("%d bridges, %d lights", len(self.world.bridges), len(self.world.lamps))

    def _keep_states(self):
        """Only our own entities stay in memory."""
        self.world.states = {k: v for k, v in self.world.states.items() if self.world.relevant(k)}

    def _on_ha_event(self, event):
        kind, data = event["event_type"], event["data"]
        if kind != "state_changed" and not kind.startswith("esphome."):
            self.stale.set()
            return
        if self.loading:
            self.backlog.append((kind, data, now_ms()))
        if self.world:
            self._apply(kind, data, now_ms())
            self.pairing.look()

    def _apply(self, kind, data, at):
        if kind != "state_changed":
            self.on_event(kind, data, at)
            return
        entity_id, new = data.get("entity_id"), data.get("new_state")
        if not isinstance(entity_id, str) or not self.world.relevant(entity_id):
            return
        old = self.world.states.get(entity_id)
        look = self.world.look(entity_id) if entity_id in self.world.lamps else None
        if new is None:
            self.world.states.pop(entity_id, None)
        elif world.good_state(new) and not (old and newer(old, new)):
            self.world.states[entity_id] = new
            if old and old["state"] == "on" and entity_id in self.world.show_scripts():
                self.shows.script_ended(entity_id)
            self._look_changed(entity_id, look)
            if self._node_told(entity_id):
                self.stale.set()                 # its actions can be new, and nobody has asked it anything yet
            if entity_id not in self.world.lamps:
                self._look_at_lists()
        self.history.changed(self.world, entity_id)
