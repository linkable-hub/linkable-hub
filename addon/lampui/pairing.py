# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Pairs one lamp through a bridge: search, the user picks one lamp and confirms, pair only that one, tell how it went.

There is one session at a time, whichever browser it was started from. A search uses a device ID that no lamp has, so the bridge
only lists who answers. What the page gets are handles and the last four characters of a device ID, never the whole one.
The lamp being paired is saved before the bridge is told (Networks.begin), so a restart in the middle ends with an honest answer.
"""
import asyncio
import logging
import re
import secrets
import time
from dataclasses import replace

import aiohttp

from . import brmesh, world
from .calls import NOBODY, PAIR, SLOT_ADD, SLOT_NAME_MAX, SLOT_PAIR, Call, NotReady, Refused, slot_name
from .networks import Lamp, Network, NotSaved, Pending

LOG = logging.getLogger("lampui.pairing")
SEARCH_S = 60
JOIN_S = 60
START_S = 10                 # the bridge says at once that it has started
SPARE_S = 5                  # it ends by itself; this long after that the add-on says stop as well
GONE_S = 120                 # after a restart: how long to wait for Home Assistant and the bridge
MAX_FOUND = 64
SPARE_NUMBERS = 4            # how many free numbers a search tries that is not about a new lamp
ACTIVE = ("searching", "joining")
APART = "Add the bridge it is linked to first. Else two lamps may get one number."
SLOTS, REFUSED = "FastCon lamp slots", "Pairing refused: "      # the sensor in which a bridge says why it does not start fastcon_slot_pair
# The lamp is paired all the same, but it gets no light.
NO_LIGHT = "|".join((r"A slot light for the paired lamp refused: light {0}: ", r"; light {0} has no slot light: ", r"\" is now light {0}, a light in the YAML"))
LIGHT_S = 3                  # so long after a pairing the bridge may need to say what became of the light
NO_KEY = "This bridge has no network yet. Set it up first."
TROUBLE = (NotReady, Refused, aiohttp.ClientError, OSError, asyncio.TimeoutError)


class Problem(Exception):
    """The text is shown to the user."""


def bare(name):
    """What the bridge calls the light of a lamp slot: device_name() in components/fastcon/fastcon_lamp_slots.cpp."""
    return re.sub(r"(?<=.) +light$", "", name.strip(" "), flags=re.I)


class Session:
    def __init__(self, bridge, network, number, name="", new=""):
        self.id = secrets.token_hex(8)
        self.bridge, self.network, self.number, self.name = bridge, network, number, name
        self.move = False        # a lamp of this network that gets the other key and keeps its number (rekey.py)
        self.new = new           # network None: the name of one that is made when a lamp is paired
        self.state = "searching"
        self.until = 0           # milliseconds
        self.lamps = {}          # device ID -> (handle, type)
        self.answers = 0
        self.why = None          # a word for the page: why it ended this way
        self.lamp = None
        self.stopping = False
        self.sent = False
        self.slot = False        # the lamp is paired into a lamp slot, with its name
        self.refused = "refused"     # the word for the page if the bridge does not start
        self.words = None        # what the bridge said about its lamp slots before it started to pair without a name
        self.light = None        # the name of the light that the bridge makes for it
        # What the bridge has said since it was told to pair. Its list can be gone later: somebody clears it, or it restarts.
        self.said = set()        # about our lamp: "wait" (it was offered the number), "ok"
        self.ran = self.gap = self.lost = self.ending = False
        self.adverts = 0         # what it has counted; that only grows, until its list is cleared
        self.task = None


class Pairing:
    def __init__(self, hub):
        self.hub = hub
        self.session = None
        self.permit = None       # for the allow-list: what may be paired right now
        self.permit_name = None  # and the name it gets in a lamp slot
        self.force = False       # and whether its bridge knows the number with another key
        self.poll = 0.4
        self.noticed = {}        # bridge -> what notice() saw last

    # -- what is possible ----------------------------------------------------------------------------------------------

    def bridge_problem(self, bridge):
        """Why this bridge cannot pair right now, or None."""
        there = self.hub.there()
        if bridge not in there.prefix:
            return "nokey" if there.no_key(bridge) else "actions"       # setting it up comes first, and asks for what is missing
        names = [f"{there.prefix[bridge]}_{a}" for a in (PAIR, "fastcon_stop_pairing", "fastcon_clear_pairing")]
        if not there.has_pairing(bridge) or not all(n in there.services for n in names):
            return "cannot"
        if there.online(bridge) is not True:
            return "offline"
        if there.no_key(bridge) or self.hub.first_key.moves(bridge):
            return "nokey"
        if self._pairs_lamps(bridge) and not self._ours(bridge):
            return "busy"
        return "apart" if there.apart(bridge) else None              # nobody here knows which numbers that one uses

    def notice(self):
        """With every news from Home Assistant: does a bridge that says "on" pair, or does it only listen for lamps' answers? Firmware up to
        0.2.0-beta.4 says "on" for both, and a linked bridge listens every minute. Pairing starts with a report of 0 counts. A listen counts
        on from the last report and never adds a lamp. In doubt it is pairing until the next "off": after every gap in what was seen, and
        while there are no counts to go on from."""
        there = self.hub.world
        for bridge in [b for b in self.noticed if b not in there.bridges]:
            del self.noticed[bridge]
        for bridge in there.bridges:
            report, last = there.pairing_report(bridge), self.noticed.get(bridge)
            if report is None:                   # no state yet, or away: anything can have started meanwhile
                self.noticed.pop(bridge, None)
                continue
            if last and last["at"] and report["at"] and report["at"] < last["at"]:
                continue                         # read before what came meanwhile
            pairs, lamps = report["on"], {e[:2] for e in report["entries"]}
            if pairs and not there.says_on_for_pairing_only(bridge) and last and last["adverts"] and report["adverts"] and lamps <= last["lamps"]:
                pairs = last["pairs"] or report["adverts"] < last["adverts"]     # fewer: its counts have started again
            self.noticed[bridge] = {"at": report["at"], "pairs": pairs, "adverts": report["adverts"], "lamps": lamps}

    def missed(self):
        """Home Assistant was away, and with it whatever the bridges said meanwhile."""
        self.noticed.clear()

    def _pairs_lamps(self, bridge):
        report, seen = self.hub.there().pairing_report(bridge), self.noticed.get(bridge)
        return report is not None and report["on"] and (seen is None or seen["pairs"])

    def _check_bridge(self, bridge):
        if self.hub.install.busy(bridge):
            raise Problem(self.hub.install.busy(bridge))
        problem = self.bridge_problem(bridge)
        if problem:
            raise Problem({"busy": "This bridge is searching or pairing already. Stop that first.", "offline": "This bridge is offline.", "apart": APART, "nokey": NO_KEY}
                          .get(problem, "This bridge can't pair lamps here."))

    def _ours(self, bridge):
        return self.session is not None and self.session.state in ACTIVE and self.session.bridge == bridge

    def used_at(self, bridge):
        """Lamp numbers this bridge or one it may be linked to is known to use, whatever network they are in."""
        there, store = self.hub.there(), self.hub.store
        bridges = self._may_reach(bridge)
        used = {number for number, _ in self._saved_at(bridges)}
        used |= self.hub.removal.numbers(bridges)
        used |= {n for i, l in there.every.items() if l["device_id"] in bridges for n in there.numbers(i, store)}      # typed by the user, or told by the bridge
        for b in bridges:
            used |= there.pairing_numbers(b) if b in there.bridges else set()
        for table, heard in ((store["info"], None), (store["stats"], "heardAt"), (store["reports"], "heardAt")):
            for key, value in table.items():
                bridge_id, _, number = key.rpartition("/")
                if bridge_id in bridges and re.fullmatch(r"[0-9]{1,3}", number) and (heard is None or value[heard]):
                    used.add(int(number))
        return used

    def _reach(self, bridge):
        """The bridge and its partner. The last partner is remembered: without the link's sensor nobody can tell."""
        there, partners = self.hub.there(), self.hub.store["partners"]
        now = there.partner(bridge)
        if now and (partners.get(bridge), partners.get(now)) != (now, bridge):
            partners.update({bridge: now, now: bridge})
            self.hub.store.dirty = True
        return [bridge, partners[bridge]] if bridge in partners else [bridge]

    def _may_reach(self, bridge):
        """For numbers only: these bridges and every added one that can be the other end of the link. With more than two linked bridges nobody knows which
        one it is, and a number that is taken there may be taken here."""
        there = self.hub.there()
        return list(dict.fromkeys([*self._reach(bridge), *(b for b in there.ends(bridge) if b in there.bridges)]))

    def forget_wrong_partners(self):
        """A remembered pair does not count any more when both bridges still have a link, and nobody can say now that it is the one between them."""
        there, partners = self.hub.world, self.hub.store["partners"]
        links = there.links()
        for bridge in [b for b, other in partners.items() if b in links and other in links and there.other_end(b) != other]:
            del partners[bridge]
            self.hub.store.dirty = True

    @staticmethod
    def entries(network):
        """[(number, lamp or unsure one)]: all numbers that are not free in it. A removed lamp still has its number."""
        return [*((l.number, l) for l in network.lamps), *network.unsure.items(), *((n, r.lamp) for n, r in network.removed.items())]

    def _saved_at(self, bridges):
        """[(number, device ID)] of all lamps in the networks where these bridges have paired a lamp, or may have. The others in
        there, for example imported ones, are lamps they reach as well."""
        near = self._near(bridges)
        return [(number, x.device_id) for n in self.hub.networks.all() if n.id in near or any(x.bridge in bridges for _, x in self.entries(n))
                for number, x in self.entries(n)]

    def _near(self, bridges):
        """The networks of this computer's Bluetooth lamps that are the same lamps as some of these bridges: the bridges reach those networks."""
        there = self.hub.there()
        return {there.own_lamp(w)[0] for i, l in there.lamps.items() if l["device_id"] in bridges for w in there.ways(i) if w in there.bluetooth}

    def elsewhere(self, bridge):
        """{number: [network ID]}: numbers in networks that this bridge has not paired a lamp in, of lamps whose bridge nobody knows.
        It may be a lamp near this bridge or one in another house, so the page only warns."""
        there, bridges, found = self.hub.there(), self._reach(bridge), {}
        near = self._near(bridges)
        for n in self.hub.networks.all():
            if n.id not in near and not any(x.bridge in bridges for _, x in self.entries(n)):
                for number, x in self.entries(n):
                    if x.bridge not in there.bridges:
                        found.setdefault(number, []).append(n.id)
        return found

    def number_problem(self, bridge, network, number, device_id=None):
        """Why this lamp may not get this number, or None. A lamp may keep its own number, also one whose pairing had no clear end."""
        mine = {n for n, u in network.unsure.items() if device_id and u.device_id == device_id} | {
            l.number for l in [*network.lamps, *(r.lamp for r in network.removed.values())] if device_id and l.device_id == device_id}
        lamp, old = network.lamp(number), network.removed.get(number)
        # Asked of the lamp itself: a doubt with the same number can name another one.
        if lamp and (device_id is None or lamp.device_id != device_id):
            return f"Number {number} belongs to {lamp.name}. Choose another."
        if number in network.unsure and (device_id is None or network.unsure[number].device_id != device_id):
            return f"Number {number} may belong to a half-paired lamp. Choose another."
        if old and (device_id is None or old.lamp.device_id != device_id):
            return f"Number {number} may still be used by {old.lamp.name}. Choose another."
        others = {n for n, d in self._saved_at(self._may_reach(bridge)) if d != device_id}
        if number in others | self.used_at(bridge) - mine:
            return f"Number {number} is in use on this bridge. Choose another."
        return None

    def still_used(self, network, number, bridge):
        """Why a number that was freed in this network cannot be given to a lamp yet, or None: {"why": a word, "names": of networks}."""
        hub, there, bridges = self.hub, self.hub.world, self.hub.near(bridge)
        if there and bridges is not None:
            bridges = bridges | set(self._may_reach(bridge))
        others = hub.sharing(number, network.id, bridges)
        if number in network.unsure:
            return {"why": "doubt", "names": []}
        if others:
            return {"why": "network", "names": [n.name for n in others]}
        if there is None:
            return {"why": "nobody", "names": []}
        if hub.has_light(number, bridges):
            return {"why": "light", "names": []}
        if any(number in there.pairing_numbers(b) for b in there.bridges if (bridges is None or b in bridges) and not there.own_radio(b)):
            return {"why": "list", "names": []}
        return None

    # -- what the user does --------------------------------------------------------------------------------------------

    def check_search(self, bridge, network_id, number, new=""):
        networks = self.hub.networks
        if networks.locked:
            raise Problem(networks.locked)
        try:
            networks.settle()
        except NotSaved:
            raise Problem("The last pairing could not be saved. Free some space, then try again.") from None
        network = self._network(network_id, new)
        changing = next((n for n in networks.all() if n.change and (n is network or bridge in n.change.bridges and not n.change.bridges[bridge].out)), None)
        if changing:
            raise Problem(f"The key of {changing.name} is being changed. Pair its lamps on that page.")
        if bridge not in self.hub.there().bridges or network is None:
            raise Problem("Choose a bridge and a network.")
        self._check_bridge(bridge)
        # The bridge wants a free number for a search as well, although nobody gets it.
        problem = self.number_problem(bridge, network, number, network.unsure[number].device_id if number in network.unsure else None)
        if problem:
            raise Problem(problem)
        self._nothing_runs()

    def _nothing_runs(self):
        networks = self.hub.networks
        if self.session and self.session.state in ACTIVE:
            raise Problem("A search or pairing is running already.")
        if networks.pending:
            raise Problem("Another lamp is still being paired.")

    def _network(self, network_id, new):
        """One that is saved, or a stand-in for the one that is made when a lamp is paired. A search alone makes none."""
        return Network("", new) if network_id is None and new else self.hub.networks.get(network_id)

    def search(self, bridge, network_id, number, new=""):
        self.check_search(bridge, network_id, number, new)
        if network_id is None:
            self.hub.networks.check_room()
        session = self.session = Session(bridge, network_id, number, new=new)
        session.until = self._ms() + SEARCH_S * 1000
        self._start(session, self._search(session))
        return session

    def spare(self, bridge):
        """Numbers for a search that is not about a new lamp: as far as the add-on knows, nobody has them."""
        used = self.used_at(bridge) | {n for x in self.hub.networks.all() for n, _ in self.entries(x)}
        return [n for n in range(255, 0, -1) if n not in used][:SPARE_NUMBERS]

    def move(self, bridge, network_id, number):
        """Searches for a lamp of this network that gets the other key. Nobody gets anything from the search."""
        self.hub.networks.settle()
        network, lamp = self.hub.rekey.check_move(network_id, number, bridge)
        self._check_bridge(bridge)
        self._nothing_runs()
        # The bridge refuses a number it knows with another key. It may know more of them than the add-on, so there are a few tries.
        spare = self.spare(bridge)
        if not spare:
            raise Problem("All 255 lamp numbers are in use.")
        session = self.session = Session(bridge, network_id, number, lamp.name)
        session.move = True
        session.until = self._ms() + SEARCH_S * 1000
        self._start(session, self._search(session, spare))
        return session

    def _join_moved(self, session, device_id):
        network, old = self.hub.rekey.check_move(session.network, session.number, session.bridge)
        problem = self.hub.rekey.identity_problem(network, old, device_id)
        if problem:
            raise Problem(problem)
        kind = session.lamps[device_id][1]
        # It is in no group after the reset. The bridge that reaches it stays, if that one has the key too.
        lamp = replace(old, device_id=device_id, type=kind or old.type, light_type=old.light_type or brmesh.LIGHT_TYPES.get(kind), groups=(),
                       bridge=old.bridge if old.bridge in network.change.bridges else session.bridge)
        until = self._ms() + JOIN_S * 1000
        self.hub.networks.begin(Pending(network.id, session.bridge, until, lamp, move=True))
        self._joins(session, lamp, until)

    def _joins(self, session, lamp, until):
        session.state, session.lamp, session.number, session.name, session.until = "joining", lamp, lamp.number, lamp.name, until
        session.sent = False                 # that was the search
        old, session.task = session.task, None
        self._start(session, self._join(session, old))

    def join(self, session_id, handle, number, name, again):
        """Pairs the one lamp the user has picked and confirmed. again: also confirmed that it is a lamp in use."""
        session = self._this(session_id)
        if session.state not in ("searching", "found"):
            raise Problem("This search is over. Search again.")
        device_id = next((d for d, (h, _) in session.lamps.items() if h == handle), None)
        network = self._network(session.network, session.new)
        if device_id is None or network is None:
            raise Problem("Choose a lamp that was found.")
        if session.move:
            if number != session.number:
                raise Problem("The lamp keeps its number. Look again.")
            self._join_moved(session, device_id)
            return
        problem = self.number_problem(session.bridge, network, number, device_id)
        if problem:
            raise Problem(problem)
        if self.hub.networks.places(device_id) and again is not True:
            raise Problem("This lamp is in use. Confirm that you mean it.")
        slot = self._slot_way(session.bridge, number, device_id, name)
        # The search has emptied the bridge's list. If this lamp is in it with this number, that is from somebody else, and after a
        # restart of the add-on it would look like the end of this pairing.
        report = self._report(session.bridge)
        if report is None:
            raise Problem("This bridge is offline.")
        if any(d == device_id and n == number for n, d, _, _ in report["entries"]):
            raise Problem("The lamp has this number already. Search again.")
        kind = session.lamps[device_id][1]
        lamp = Lamp(number, name or f"Lamp {number}", brmesh.LIGHT_TYPES.get(kind), kind or None, device_id, bridge=session.bridge)
        until = self._ms() + JOIN_S * 1000
        session.network = self.hub.networks.begin(Pending(network.id, session.bridge, until, lamp), session.new if session.network is None else None)
        self.hub.forget_number(number, session.bridge, session.network)
        session.slot = slot
        session.light = bare(lamp.name) if slot else f"Lamp {number}" if self._makes_light(session.bridge, number) else None
        self._joins(session, lamp, until)

    async def stop(self, session_id, state):
        """Ends a search or pairing. After its end: puts the result away.
        state: what the page showed. A page that is behind must not stop the pairing that was started elsewhere meanwhile."""
        session = self._this(session_id)
        if state != session.state:
            raise Problem("This has changed. Look again.")
        if session.state == "joining":
            session.stopping = True          # its own task stops the bridge and finds out how far it came
        elif session.state == "searching":
            session.state, session.why = "stopped", "search"
            session.task.cancel()
            await self._call(session.bridge, "fastcon_stop_pairing")
        else:
            self.session = None

    async def end_other(self, bridge):
        """Stops a search or pairing that did not start here, or that a restart left behind."""
        if bridge not in self.hub.there().bridges or self.bridge_problem(bridge) != "busy":
            raise Problem("Nothing is running here.")
        await self._call(bridge, "fastcon_stop_pairing")

    def _this(self, session_id):
        if self.session is None or self.session.id != session_id:
            raise Problem("That is over already.")
        return self.session

    # -- the work ------------------------------------------------------------------------------------------------------

    @staticmethod
    def _ms():
        return int(time.time() * 1000)

    def _start(self, session, job):
        session.task = asyncio.create_task(job)
        self.hub.tasks.add(session.task)
        session.task.add_done_callback(self.hub.tasks.discard)

    async def _call(self, bridge, action, **data):
        prefix = self.hub.there().prefix.get(bridge)
        self.permit = (prefix, data["light_id"], data["device_id"]) if action in (PAIR, SLOT_PAIR) else None
        self.permit_name = data["name"] if action == SLOT_PAIR else None
        self.force = action in (PAIR, SLOT_PAIR) and data["force"]
        try:
            await self.hub.call(Call("esphome", f"{prefix}_{action}", data))
        finally:
            self.permit, self.permit_name, self.force = None, None, False

    def _report(self, bridge):
        there = self.hub.world
        return there.pairing_report(bridge) if there and bridge in there.bridges else None

    def look(self):
        """Home Assistant has news. A state may be gone before the next regular look, for example when somebody clears the list."""
        if self.session and self.session.state == "joining":
            self._look(self.session)

    def _look(self, session):
        """The report, and remembers what it says about our lamp."""
        report = self._report(session.bridge)
        if not (session.lamp and session.sent):
            return report
        if report is None:
            session.gap = True
            return None
        session.said.add(self._mine(session, report))
        # Lost: its counts have started again, or there are none although it ran and nobody here has stopped it, or it was away.
        if report["adverts"] < session.adverts or not (report["on"] or report["heard"]) and (session.gap or session.ran and not session.ending):
            session.lost = True
        session.adverts = max(session.adverts, report["adverts"])
        session.ran = session.ran or report["on"] or report["heard"]
        return report

    async def _until(self, session, good, seconds):
        """The first report that is good, or None after that time."""
        end = time.monotonic() + seconds
        while True:
            report = self._look(session)
            if report and good(report):
                return report
            if time.monotonic() >= end:
                return None
            await asyncio.sleep(self.poll)

    async def _begin(self, session, device_id, seconds, number=None):
        """Starts the bridge with an empty list, so that what it says is about this session. Returns a word if it did not start."""
        await self._call(session.bridge, "fastcon_clear_pairing")
        if not await self._until(session, lambda r: not r["on"] and not r["entries"], START_S):
            return "silent"
        if session.stopping:
            return "stopped"
        session.sent = True
        what = {"light_id": number or session.number, "seconds": seconds, "device_id": device_id, "force": session.move and device_id != NOBODY}
        if session.slot and device_id != NOBODY:
            before = self._slots(session.bridge)
            await self._call(session.bridge, SLOT_PAIR, **what, name=session.name)
            await self._until(session, lambda r: r["on"] or self._slots(session.bridge) != before and REFUSED in self._slots(session.bridge), START_S)
            report = self._look(session)
            if report and report["on"] or session.stopping:
                return None
            if self._slots(session.bridge) == before:                    # it has refused for the same reason again, or its states are late and it pairs
                await self._call(session.bridge, "fastcon_stop_pairing")
                await self._until(session, lambda r: session.ran or self._slots(session.bridge) != before, START_S)
            why = self._slots(session.bridge).partition(REFUSED)[2]
            if session.ran or session.said - {None}:
                return "refused"                                         # it did start: _finish() finds out how far it came
            if why.startswith("the name ") or why == "another lamp has this name":
                session.refused = "name"
            if not why.startswith(("all ", "a light in the bridge's YAML ")):
                return "refused"
            session.slot, session.light = False, None                    # no slot for it. Nothing has started, so the other way is open
        session.words = self._slots(session.bridge)
        await self._call(session.bridge, PAIR, **what)
        return None if await self._until(session, lambda r: r["on"], START_S) else "refused"

    async def _search(self, session, numbers=(None,)):
        try:
            for number in numbers:
                session.why = await self._begin(session, NOBODY, SEARCH_S, number)
                if session.why != "refused":
                    break
            if session.why:
                session.state = "failed"
                return
            session.until = self._ms() + SEARCH_S * 1000
            end = time.monotonic() + SEARCH_S + SPARE_S
            while time.monotonic() < end:
                report = self._report(session.bridge)
                if report:
                    self._found(session, report)
                    if not report["on"]:
                        break
                await asyncio.sleep(self.poll)
            else:
                await self._call(session.bridge, "fastcon_stop_pairing")
            session.state = "found"
        except TROUBLE as err:
            LOG.info("search ended: %s", type(err).__name__)
            session.state, session.why = ("found", None) if session.lamps else ("failed", "connection")

    @staticmethod
    def _found(session, report):
        session.answers = max(session.answers, report["answers"])
        for _, device_id, kind, state in report["entries"]:
            if state == "seen" and device_id != NOBODY and device_id not in session.lamps and len(session.lamps) < MAX_FOUND:
                session.lamps[device_id] = secrets.token_hex(4), kind

    async def _join(self, session, old):
        if old:                              # the search; the bridge drops it when its list is cleared
            old.cancel()
            await asyncio.gather(old, return_exceptions=True)
        try:
            why = await self._begin(session, session.lamp.device_id, JOIN_S)
            if not session.sent:
                self._end(session, False, why)
                return
            if why is None:
                session.until = self._ms() + JOIN_S * 1000
                await self._watch(session, JOIN_S + SPARE_S)
        except TROUBLE as err:
            LOG.info("pairing was interrupted: %s", type(err).__name__)
            if not session.sent:
                self._end(session, False, "connection")
                return
        await self._finish(session)

    async def _watch(self, session, seconds):
        """Until the lamp has joined, the bridge has ended, somebody pressed Stop, or the time is over."""
        end = time.monotonic() + seconds
        while time.monotonic() < end and not session.stopping:
            report = self._look(session)
            if report and (not report["on"] or "ok" in session.said):
                return
            await asyncio.sleep(self.poll)

    @staticmethod
    def _mine(session, report):
        """What the bridge says about our lamp and number: "ok" (its first sign of life under that number was heard), "wait", ... or None."""
        return next((state for number, device_id, _, state in report["entries"]
                     if device_id == session.lamp.device_id and number == session.number), None)

    async def _finish(self, session, resumed=False):
        self._look(session)
        session.ending = True
        try:
            await self._call(session.bridge, "fastcon_stop_pairing")
        except TROUBLE as err:
            LOG.info("the bridge could not be stopped: %s", type(err).__name__)
        report = await self._until(session, lambda r: not r["on"], START_S)
        offered = "wait" in session.said
        if "ok" in session.said and session.move and not self.hub.rekey.right_key(session.network, session.bridge):
            self._end(session, None, "lost")                     # the key for new lamps was changed meanwhile, so which one did it get?
        elif "ok" in session.said:
            # What the bridge itself calls the light counts: if the name was taken meanwhile, it has chosen one. It can also find out only now that it can't make one.
            end = time.monotonic() + LIGHT_S
            while session.light and not session.move and time.monotonic() < end and (text := self._slots(session.bridge)) \
                    and (text == session.words or f"; pairing light {session.number} " in text):
                await asyncio.sleep(self.poll)
            said = re.search(rf'pair(?:ed|ing) light {session.number} "(.*?)"(?: as |$|;| \()', self._slots(session.bridge))
            if re.search(NO_LIGHT.format(session.number), self._slots(session.bridge)):
                session.light = None
            elif not session.move and (said or resumed):
                session.light = bare(said[1]) if said else bare(session.name) if self._makes_light(session.bridge, session.number) else None
            self._end(session, True, None)
        elif offered or report is None or resumed or session.lost:
            self._end(session, None, "resumed" if resumed else ("stopped" if session.stopping else "wait") if offered
                      else "connection" if report is None else "lost")
        else:                                # never offered a number: nothing has changed. One that refused has not even searched.
            self._end(session, False, "stopped" if session.stopping else "quiet" if session.ran else session.refused)

    def _end(self, session, paired, why):
        before = [(number, x.bridge, n.id) for n in self.hub.networks.all() for number, x in self.entries(n)
                  if x.device_id == session.lamp.device_id and (n.id, number) != (session.network, session.number)]
        try:
            self.hub.networks.end(paired)
            for number, bridge, network in before:           # those that are not saved any more, the lamp has given up
                self.hub.forget_number(number, bridge, network, freed=True)
        except NotSaved:
            why = "unsaved"
        if paired:
            self.hub.offers.paired(session.lamp.device_id)
        session.state = {True: "done", False: "failed", None: "unknown"}[paired]
        if session.stopping and paired is False:
            session.state = "stopped"
        session.why = why
        if session.move and paired and why != "unsaved":
            self.hub._later(self.hub.rekey.after_move(session.network))
        LOG.info("pairing ended: %s", session.state)

    def resume(self):
        """After a restart: if a lamp was being paired, find out what became of it."""
        pending = self.hub.networks.pending
        if pending is None or self.session is not None:
            return
        session = Session(pending.bridge, pending.network, pending.lamp.number, pending.lamp.name)
        session.state, session.lamp, session.until, session.sent, session.move = "joining", pending.lamp, pending.until, True, pending.move
        self.session = session
        self._start(session, self._resume(session))

    async def _resume(self, session):
        report = await self._until(session, lambda r: True, GONE_S)
        if report and report["on"]:
            await self._watch(session, max(0, min(JOIN_S, (session.until - self._ms()) / 1000)) + SPARE_S)
        await self._finish(session, resumed=True)

    # -- what the page is told -----------------------------------------------------------------------------------------

    def view(self):
        there, networks = self.hub.there(), self.hub.networks
        bridges = []
        for b in there.bridges:
            if there.own_radio(b):               # this computer's Bluetooth cannot pair
                continue
            used, near = self.used_at(b), self._may_reach(b)
            unnumbered = sum(l["device_id"] in near and not there.numbers(i, self.hub.store) and there.kind(i, self.hub.store) != "group"
                             for i, l in there.every.items())
            bridges.append({"id": b, "name": there.bridge_name(b), "problem": self.bridge_problem(b), "used": sorted(used),
                            "elsewhere": {n: ids for n, ids in self.elsewhere(b).items() if n not in used},
                            "unnumbered": unnumbered})
        s, session = self.session, None
        if s:
            network = networks.get(s.network)
            session = {
                "id": s.id, "state": s.state, "why": s.why, "bridge": s.bridge,
                "bridgeName": there.bridge_name(s.bridge) if s.bridge in there.bridges else "Bridge",
                "network": s.network, "networkName": network.name if network else s.new, "number": s.number, "name": s.name, "light": s.light, "until": s.until,
                "move": s.move, "stopping": s.stopping, "heard": s.answers > 0, "lamps": [self._lamp_view(d, h, t) for d, (h, t) in s.lamps.items()]}
        return {"bridges": bridges, "session": session}

    def _makes_light(self, bridge, number):
        """Whether the bridge makes a light for a new lamp by itself, without a flash: it has lamp slots, as far as it says one is free, and none of the lights in its
        configuration has the number."""
        there = self.hub.there()
        if any(not there.every[i].get("sub_device") or there.every[i].get("original_name") != world.SLOT_LIGHT for i in self.hub._lights_at(number, {bridge})):
            return False
        return f"{there.prefix.get(bridge)}_{SLOT_ADD}" in there.services and not self.full(bridge)

    def full(self, bridge):
        """Whether the bridge says that all its lamp slots are in use."""
        said = re.match(r"(\d+)/(\d+)(?:;|$)", self._slots(bridge), re.A)
        return bool(said) and int(said[1]) >= int(said[2])

    def _slots(self, bridge):
        """What the bridge says about its lamp slots, "" if nothing."""
        there = self.hub.world
        return there._sensor(bridge, SLOTS)[0] or "" if there and bridge in there.bridges else ""

    def _slot_way(self, bridge, number, device_id, name):
        """Whether the bridge pairs this lamp into a lamp slot, so that its light gets this name. Refuses a name that the bridge would not take."""
        there = self.hub.there()
        if f"{there.prefix.get(bridge)}_{SLOT_PAIR}" not in there.services or not self._makes_light(bridge, number):
            return False
        self.check_name(bridge, device_id, name)
        return True

    def check_name(self, bridge, device_id, name, mine=()):
        """Raises why this lamp can't have this name in a lamp slot of the bridge. mine: numbers that are its own, other than those in the networks."""
        hub, there = self.hub, self.hub.there()
        if not slot_name(name):
            raise Problem("This name is too long. Use a shorter one." if len(name.encode()) > SLOT_NAME_MAX else "The bridge can't take this name. Try plain letters.")
        own = {n for x in hub.networks.all() for n, lamp in self.entries(x) if lamp.device_id == device_id} | {*mine}
        for light, lamp in there.lamps.items():
            if lamp["device_id"] == bridge and (lamp.get("sub_device") or {}).get("name") and bare(lamp["sub_device"]["name"]).lower() == bare(name).lower() \
                    and there.number(light, hub.store) not in own and not hub.removal.leaves(light):
                raise Problem("Another lamp of this bridge has this name.")

    def _lamp_view(self, device_id, handle, kind):
        networks = self.hub.networks
        return {"handle": handle, "end": device_id[-4:], "type": kind, "typeText": kind_text(kind),
                "known": [{"id": n.id, "network": n.name, "number": l.number, "name": l.name} for n, l in networks.places(device_id)],
                "removed": [{"id": n.id, "network": n.name, "number": k, "name": r.lamp.name} for n in networks.all() for k, r in n.removed.items()
                            if r.lamp.device_id == device_id],
                "tried": [{"id": n.id, "network": n.name, "number": k} for n in networks.all() for k, u in n.unsure.items() if u.device_id == device_id]}


LIGHT_TEXT = {"rgbcw": "Color, cold and warm white", "rgbw": "Color and white", "rgb": "Color", "cct": "White, cold to warm", "dimmable": "White, one tone"}


def kind_text(kind):
    """What a device type is, or None. The add-on's own words first, then the table of the importer."""
    family = next((f for f, kinds in brmesh.OTHER_TYPES.items() if kind in kinds), None)
    return world.TYPE_TEXT.get(kind) or LIGHT_TEXT.get(brmesh.LIGHT_TYPES.get(kind)) or (family and f"Not a lamp ({family})")
