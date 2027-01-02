# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""What the add-on has done and heard lately, for the support bundle (support.py).

An event is a time and a few numbers and words from fixed lists (GOOD). There is no place in it for a name, an address, a key or any other text
that came from outside: bridges and lights are numbers in a list of our own, which holds only their scrambled IDs.

Bounded: KEEP_S seconds and MAX_BYTES, in memory and on disk. The file is only added to, a few times an hour, and written anew about twice a day to
drop what is too old. Losing power loses the last minutes.
"""
import functools
import hashlib
import json
import logging
import os
import pathlib
import re
import secrets
import threading
import time
from collections import deque

from . import world as worlds
from .calls import BRIDGE_ACTIONS, GET_KEYS, KEY_ACTIONS
from .effects import PRESETS, SPEED_MAX
from .twins import WHY

LOG = logging.getLogger("lampui.history")
KEEP_S = 3 * 24 * 3600
SPARE_S = 12 * 3600             # a new file starts this much later, so that nothing in it gets too old before the next one
MAX_BYTES = 2_000_000            # in memory, and in the file
MAX_IDS = 2000                   # bridges and lights together
SAVE_EVERY_S = 900
SAVE_BYTES = 64 * 1024           # sooner if this much is waiting
SLOT_S = 300                     # what the bridges count about each lamp is added up over this time
PER_MINUTE = 60                  # of each kind; a show can change every lamp several times a second
JUMP_S = 30                      # a clock that moves by more than this was set
TOGETHER_S = 2                   # lights that change in the same way at the same time are one event

STATES = ("on", "off", "unavailable", "unknown", "gone")
COLORS = ("color", "white", "effect")
VERDICTS = ("confirmed", "different", "asking", "no_answer", "unknown")
DELIVERIES = ("confirmed", "failed", "unconfirmed", "cancelled", "overridden")
REASONS = ("no_reply", "no_readback", "changed_elsewhere", "replaced", "superseded", "action", "queue_full")
LINK_RESULTS = ("refused", "no_answer", "replaced", "not_confirmed")     # not "accepted" and "sent": nothing to see there
LEVELS = ("info", "warning", "error")
MODULES = re.compile(r"[a-z_]{1,24}")
VERSION = re.compile(r"\d{1,4}(?:\.\d{1,4}){1,2}(?:(?:-|\.)?(?:dev|b|rc|beta|alpha)[0-9.]{0,10})?")
SHOW_KEYS = (*worlds.SHOWS, "roll_call", "stop", "own")
# Events that only this module wants from Home Assistant.
EVENTS = ("esphome.fastcon_delivery", "esphome.bridge_link_result")
QUIET = ("fastcon_link_stats", "fastcon_lamp_info", "fastcon_lamp_report", "light_show_list", "lamp_show_list")      # reads that the add-on makes by itself all the time
# Words that may stand in a line of the add-on's own log. Everything else becomes "…".
LOG_WORDS = {"closed", "with", "without", "searching", "joining", "found", "done", "failed", "stopped", "unknown", "installed", "other", "unsure", "lost", "call_service", "subscribe_events",
             "get_states", "get_services", "config/device_registry/list", "config/entity_registry/list", "config/area_registry/list",
             # What is wrong with this computer's Bluetooth (bluetooth/bluez.py) or with MQTT (bluetooth_lamps.py)
             "The Bluetooth adapter has just gone.", "The Bluetooth adapter has just changed.", "The Bluetooth service does not answer.",
             "The connection to the Bluetooth service broke.", "This computer's D-Bus cannot be reached.", "There is no Bluetooth adapter.",
             "The Bluetooth adapter cannot send adverts.", "Other programs use all of the Bluetooth adapter's adverts.", "No Bluetooth service runs on this computer.",
             "The add-on may not use this computer's Bluetooth.", "no connection to the MQTT broker",
             "Home Assistant has no MQTT broker for add-ons. The lamps need one, for example the add-on Mosquitto broker"}
SWITCHED_OFF = re.compile(r"The Bluetooth adapter hci\d{1,2} is switched off\.")


def _whole(low, high):
    return lambda v: type(v) is int and low <= v <= high


def _one_of(words):
    return lambda v: type(v) is str and v in words


def _maybe(ok):
    return lambda v: v is None or ok(v)


def _list(ok, most):
    return lambda v: type(v) is list and len(v) <= most and all(map(ok, v))


def _error_names():
    found, todo = set(), [BaseException]
    while todo:
        for kind in todo.pop().__subclasses__():
            if kind.__name__ not in found:
                found.add(kind.__name__)
                todo.append(kind)
    return found


def is_error(name, known=set()):
    """Whether this is the name of an exception that exists in this program."""
    if type(name) is str and name not in known:
        known |= _error_names()
    return type(name) is str and name in known


def is_version(text):
    return type(text) is str and VERSION.fullmatch(text) is not None


_id, _lamp, _ms, _rssi, _count = _whole(1, MAX_IDS), _whole(1, 255), _whole(0, 600_000), _whole(-200, 200), _whole(0, 9_999_999)
_result = lambda v: v == "ok" or is_error(v)                                                          # noqa: E731
_ids, _lamps = _list(_id, MAX_IDS), _list(_lamp, 255)
_plain = re.compile(r"[ -~…]{1,200}")

# kind -> what each of its fields must be. An event that does not fit is not kept, and not read from the file either.
GOOD = {
    "start": (is_version,),                                                       # version of the add-on
    "stop": (),
    "clock": (_whole(-10**10, 10**10),),                                          # by how many seconds it was moved
    "skip": (lambda v: v in GOOD, _count),                                        # so many events of a kind were too much for a minute
    "ha": (_maybe(is_version), _count, _count),                                   # connected: version, bridges, lights
    "bridge": (_id, _maybe(lambda v: type(v) is bool)),                           # online
    "link": (_id, _maybe(lambda v: type(v) is bool)),
    "silent": (_id, _count),                                                      # so many lamps do not answer
    "light": (_list(lambda v: type(v) is list and len(v) == 2 and _id(v[0]) and _ids(v[1]), 64), lambda v: type(v) is bool,
              _maybe(_whole(1, 255)), _maybe(_one_of(COLORS)), _result, _ms),      # sent: [[bridge, lights]], on, brightness, color
    "act": (_id, _one_of({**BRIDGE_ACTIONS, **KEY_ACTIONS, GET_KEYS: {}}), _lamps, _maybe(_whole(0, 255)), _result, _ms),       # bridge, action, lamp numbers, number of the show
    "effect": (_id, _lamps, _one_of(PRESETS), _whole(1, SPEED_MAX), _result, _ms),
    "way": (_id, _maybe(_id), _id, _one_of(WHY)),                                 # a lamp at several bridges: light, light used before, light used now, why
    "same": (_id, _id, _maybe(lambda v: type(v) is bool)),                        # the user said about two lights: one lamp, not, or took it back
    "area": (_id, _id, _result, _ms),                                             # bridge, light. Not which area
    "setting": (_id, _one_of(("name_by_user", "area_id", "restart")), _result, _ms),      # of a bridge, in Home Assistant. Not which name or area
    "script": (_one_of(SHOW_KEYS), lambda v: type(v) is bool, _result, _ms),
    "state": (_id, _ids, _one_of(STATES), _maybe(_whole(1, 255)), _maybe(_one_of(COLORS))),
    "heard": (_id, _whole(0, SLOT_S * 2), _list(lambda v: type(v) is list and len(v) == 5 and _lamp(v[0]) and _maybe(_count)(v[1]) and _maybe(_count)(v[2])
                                                and _maybe(_rssi)(v[3]) and _count(v[4]), 255)),    # seconds, [[lamp, asked, answered, dBm, replies passed on]]
    "info": (_id, _lamp, _maybe(_whole(1, 65535)), _maybe(is_version)),            # what a lamp says it is: type, version
    "verdict": (_id, _lamp, _one_of(VERDICTS)),
    "delivery": (_id, _lamp, _one_of(DELIVERIES), _maybe(_one_of(REASONS)), _maybe(_count)),
    "linked": (_id, _lamp, _one_of(LINK_RESULTS)),
    "log": (_one_of(LEVELS), lambda v: type(v) is str and MODULES.fullmatch(v) is not None, lambda v: type(v) is str and _plain.fullmatch(v) is not None),
    "error": (lambda v: type(v) is str and re.fullmatch(r"/api/[a-z/-]{1,40}", v) is not None, _whole(400, 599)),
}


def fits(kind, values):
    good = GOOD.get(kind) if type(kind) is str else None
    return good is not None and len(good) == len(values) and all(ok(v) for ok, v in zip(good, values))


def log_text(record):
    """A line of the add-on's own log: the sentence from the program, and of its values only numbers, known words and names of errors."""
    def value(v):
        if type(v) in (int, float) and abs(v) < 10**7:
            return v
        text = str(v)
        kind, at, place = text.partition(" at ")
        if text in LOG_WORDS or SWITCHED_OFF.fullmatch(text) or is_error(kind) and (not at or re.fullmatch(r"[A-Za-z_<>]{1,60}:\d{1,6}", place)):
            return text
        return "…"
    if type(record.msg) is not str:
        return None
    try:
        text = record.msg % tuple(map(value, record.args)) if type(record.args) is tuple and record.args else record.msg
    except (TypeError, ValueError):
        text = record.msg
    text = re.sub(r"[^ -~…]", "?", text)[:200]
    return text or None


def quietly(method):
    """Keeping a history must never get in the way of the add-on."""
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as err:
            if self.strict:
                raise
            LOG.debug("an event was not kept: %s", type(err).__name__)
            return None
    return run


class LogTap(logging.Handler):
    def __init__(self, history):
        super().__init__(logging.INFO)
        self.history = history

    def emit(self, record):
        self.history.logged(record)


def _steady():
    """Seconds that no clock setting changes. They go on while the computer sleeps, where the system can tell."""
    return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


class History:
    strict = False               # tests want to see the errors

    def __init__(self, folder=None, clock=time.time, steady=_steady):
        """folder None: memory only."""
        self.file = pathlib.Path(folder) / "history.jsonl" if folder else None
        self.clock, self.steady = clock, steady
        self.offset = None       # clock minus steady, when somebody last looked
        self.events = deque()    # (seconds, '["kind", ...]'), in the order they happened; none is ever changed, only replaced
        self.bytes = 0
        self.first = 0           # how many events are from before this start; the clock's jumps do not concern them
        self.since = int(clock())    # from here on everything there was to keep is there
        self.world = None        # the last one, also when Home Assistant is away: its lamps get their labels from it
        self.waiting = []        # lines for the file
        self.waiting_bytes = 0
        self.saved_at = steady()
        self.new_file = True     # the next time, write all of it instead of adding to it
        self.hurry = False       # the times in the file are wrong: do not wait long
        self.new_file_at = -SAVE_EVERY_S
        self.file_bytes, self.file_from = 0, None      # its size, and the time of the first event in it
        self.trouble = False     # the file cannot be written
        self.lock, self.asked, self.written, self.writing = threading.Lock(), 0, 0, False
        self.salt, self.ids = secrets.token_hex(8), {}
        self.minute, self.counts, self.skipped = None, {}, {}
        self.group = None        # an open "state" event: [seconds, bridge, look, lights]
        self.slot = None         # an open "heard" event: [steady seconds, {(bridge, lamp): [asked, answered, dBm, replies]}]
        self.totals = {}         # (bridge, lamp) -> what the bridge had counted when it last told
        self.last = {}           # what was last said about something, to keep changes only
        self.ha_version = None
        self.fresh = True        # a new connection: tell about it when the lamps are known
        self.tap = LogTap(self)
        if self.file:
            self._load()

    # -- keeping -------------------------------------------------------------------------------------------------------

    def now(self):
        """Seconds. Notices when somebody has set the clock: what this run kept before is moved along, so that ages stay right."""
        wall, steady = self.clock(), self.steady()
        offset, self.offset = self.offset, wall - steady
        if offset is not None and abs(self.offset - offset) > JUMP_S:
            jump = round(self.offset - offset)
            for at in range(self.first, len(self.events)):
                self.events[at] = self.events[at][0] + jump, self.events[at][1]
            if self.group:
                self.group[0] += jump
            if not self.first:
                self.since += jump
            self.new_file = self.hurry = True
            self._add(int(wall), "clock", [jump])
        return int(wall)

    def add(self, kind, *values):
        self._end_group()
        self._add(self.now(), kind, list(values))

    def _add(self, at, kind, values):
        self._end_minute(at)
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if self.counts[kind] > PER_MINUTE and kind not in ("start", "stop"):
            self.skipped[kind] = self.skipped.get(kind, 0) + 1
            return
        self._keep(at, kind, values)

    def _end_minute(self, at):
        minute = self.steady() // 60             # not of the clock, which may be what jumps about
        if minute == self.minute:
            return
        skipped, self.skipped, self.counts, self.minute = self.skipped, {}, {}, minute
        for kind, count in skipped.items():
            self._keep(at, "skip", [kind, count])

    def _keep(self, at, kind, values):
        if not fits(kind, values):
            raise ValueError(f"not an event: {kind}")
        body = json.dumps([kind, *values], separators=(",", ":"))
        self._put(at, body)
        self._write_later(f"[{at},{body}]\n")
        self._trim(at)

    def _write_later(self, line):
        if self.file:
            self.waiting.append(line)
            self.waiting_bytes += len(line)
            if self.waiting_bytes > MAX_BYTES // 2:          # it cannot be saved: all of it is still in memory
                self.waiting, self.waiting_bytes, self.new_file = [], 0, True

    def _put(self, at, body):
        self.events.append((at, body))
        self.bytes += len(body) + 14

    def _trim(self, now):
        while self.events and (self.bytes > MAX_BYTES or self.events[0][0] < now - KEEP_S):
            at, body = self.events.popleft()
            self.since = max(self.since, at)
            self.bytes -= len(body) + 14
            self.first = max(0, self.first - 1)

    def _id_of(self, thing):
        return hashlib.sha256(f"{self.salt}/{thing}".encode()).hexdigest()[:16]

    def number(self, thing):
        """The number of a bridge or light in our own list. The list has no names in it, not even inside entity IDs."""
        key = self._id_of(thing)
        if key not in self.ids:
            if len(self.ids) >= MAX_IDS:
                raise ValueError("too many")
            self.ids[key] = len(self.ids) + 1
            self._write_later(json.dumps({"ids": [key]}) + "\n")         # before the event that uses it
        return self.ids[key]

    # -- what happens (called by hub.py and server.py) -------------------------------------------------------------------

    @quietly
    def begin(self, version):
        self.add("start", version)
        logging.getLogger("lampui").addHandler(self.tap)
        if self.hurry:
            self.save()                          # something in the file is too old or damaged

    @quietly
    def end(self):
        logging.getLogger("lampui").removeHandler(self.tap)
        if self.last.get("ended") is not True:
            self.last["ended"] = True
            self.add("stop")
        self.close_open()
        self.save()

    @quietly
    def connected(self, version):
        self.ha_version, self.fresh = version if is_version(version) else None, True

    @quietly
    def loaded(self, world):
        self.world = world
        now = (sum(not world.own_radio(b) for b in world.bridges), len(world.lamps))
        if self.fresh or self.last.get("size") != now:
            self.add("ha", self.ha_version, *now)
        self.fresh, self.last["size"] = False, now
        for bridge in world.bridges:
            self._look_at_bridge(world, bridge)
        for lamp in world.lamps:
            self._look_at_light(world, lamp, "lights" not in self.last)
        self.last["lights"] = True

    async def sending(self, world, call, job):
        """Runs a call to Home Assistant and keeps what was sent, whether it worked and how long it took."""
        return await self._timed(job, lambda *how: self.sent(world, call, *how))

    async def setting_area(self, world, lamp, job):
        """The same for a light's area."""
        return await self._timed(job, lambda *how: self.area_set(world, lamp, *how))

    async def setting_bridge(self, bridge, what, job):
        """The same for a bridge's name or area, and for its restart."""
        return await self._timed(job, lambda *how: self.bridge_set(bridge, what, *how))

    async def _timed(self, job, keep):
        begun, result = self.steady(), "ok"
        try:
            return await job
        except BaseException as err:
            result = type(err).__name__
            raise
        finally:
            keep(result, min(600_000, max(0, round(1000 * (self.steady() - begun)))))

    @quietly
    def sent(self, world, call, result, ms):
        data = call.data
        if call.domain == "light":
            by_bridge = {}
            for lamp in data["entity_id"]:
                by_bridge.setdefault(self.number(world.lamps[lamp]["device_id"]), []).append(self.number(lamp))
            color = ("color" if "rgb_color" in data else "white" if "white" in data or "color_temp_kelvin" in data else "effect" if "effect" in data else None)
            self.add("light", [[b, some] for b, some in by_bridge.items()], call.service == "turn_on", data.get("brightness") or data.get("white"), color, result, ms)
        elif call.domain == "script":
            key = world._own_script(data["entity_id"])
            self.add("script", key if key in SHOW_KEYS else "own", call.service == "turn_on", result, ms)
        elif call.domain == "esphome":
            bridge, action = next((b, a) for b, p in world.prefix.items() for a in (*BRIDGE_ACTIONS, *KEY_ACTIONS, GET_KEYS) if call.service == f"{p}_{a}")
            if action == "fastcon_effect":
                self.add("effect", self.number(bridge), data["light_ids"], data["preset"], data["speed"], result, ms)
            elif result != "ok" or action not in QUIET:
                self.add("act", self.number(bridge), action, data.get("light_ids") or ([data["light_id"]] if "light_id" in data else []), data["show"] if type(data.get("show")) is int else None, result, ms)

    @quietly
    def area_set(self, world, lamp, result, ms):
        self.add("area", self.number(world.lamps[lamp]["device_id"]), self.number(lamp), result, ms)

    @quietly
    def bridge_set(self, bridge, what, result, ms):
        self.add("setting", self.number(bridge), what, result, ms)

    @quietly
    def way(self, lamp, old, new, why):
        self.add("way", self.number(lamp), self.number(old) if old else None, self.number(new), why)

    @quietly
    def way_changes(self):
        """A function: light -> how often its bridge was changed in the last day because another one reached it better. Not what the user chose."""
        after, counts = int(self.clock()) - 24 * 3600, {}
        for at, body in self.events:
            if body.startswith('["way",') and at >= after:
                _, light, _, _, why = json.loads(body)
                if why not in ("first", "pinned"):
                    counts[light] = counts.get(light, 0) + 1
        # Not number(): that would give a light a new number just because somebody looks.
        return lambda light: counts.get(self.ids.get(self._id_of(light)), 0)

    @quietly
    def same(self, one, other, same):
        self.add("same", self.number(one), self.number(other), same)

    @quietly
    def heard(self, kind, bridge, number, data):
        """An event of a bridge. True: nobody else wants it."""
        where, both = self.number(bridge), (self.number(bridge), number)
        if kind == "esphome.fastcon_link_stats":
            self._count(both, data)
        elif kind == "esphome.bridge_link_reply":
            self._slot(both)[3] += 1
        elif kind == "esphome.fastcon_lamp_info":
            type_code, version = worlds.number_or_none(data.get("type")), data.get("version")
            said = int(type_code) if type_code and 0 < type_code <= 65535 else None, version if is_version(version) else None
            if self._new(("info", both), said):
                self.add("info", where, number, *said)
        elif kind == "esphome.fastcon_lamp_report":
            if data.get("verdict") in VERDICTS and self._new(("verdict", both), data["verdict"]):
                self.add("verdict", where, number, data["verdict"])
        elif kind == "esphome.fastcon_delivery":
            if data.get("event") in DELIVERIES:
                attempts, reason = worlds.number_or_none(data.get("attempts")), data.get("reason")
                self.add("delivery", where, number, data["event"], reason if type(reason) is str and reason in REASONS else None,
                         int(attempts) if attempts is not None and 0 <= attempts < 10**6 else None)
        elif kind == "esphome.bridge_link_result":
            if data.get("result") in LINK_RESULTS:
                self.add("linked", where, number, data["result"])
        return kind in EVENTS

    @quietly
    def changed(self, world, entity_id):
        """Home Assistant has a new state of one of our entities."""
        if entity_id in world.lamps:
            self._look_at_light(world, entity_id)
            self._look_at_bridge(world, world.lamps[entity_id]["device_id"])
        else:
            for bridge, sensors in world.sensors.items():
                if entity_id in sensors.values():
                    self._look_at_bridge(world, bridge)

    @quietly
    def refused(self, resource, status):
        """An answer of the add-on to its own page that was an error. resource: the program's own path, not what was asked for."""
        path = resource.canonical.partition("/{")[0] if resource else ""
        if status >= 400 and path.startswith("/api/"):
            self.add("error", path, status)

    @quietly
    def logged(self, record):
        module, text = record.name.rpartition(".")[2], log_text(record)
        if text and not record.msg.startswith(("call ", "preview", "version ")) and record.name != LOG.name:
            self.add("log", "error" if record.levelno >= logging.ERROR else "warning" if record.levelno >= logging.WARNING else "info", module if MODULES.fullmatch(module) else "other", text)

    @quietly
    def tick(self):
        """Now and then: closes what is open. Returns a function if it is time to save: call it in a thread, a slow card takes seconds."""
        at = self.now()
        if self.group and at - self.group[0] > TOGETHER_S:
            self._end_group()
        self._end_minute(at)
        if self.slot and self.steady() - self.slot[0] >= SLOT_S:
            self._end_slot()
        self._trim(at)
        steady = self.steady()
        if self.waiting and (self.waiting_bytes >= SAVE_BYTES or steady - self.saved_at >= SAVE_EVERY_S) or (self.hurry or self._old(at)) and steady - self.new_file_at >= SAVE_EVERY_S:
            return self._writer()
        return None

    def close_open(self):
        """So that the last seconds are in as well."""
        self._end_group()
        self._end_slot()

    # -- making events smaller -----------------------------------------------------------------------------------------

    def _new(self, key, value):
        """Whether this has changed since it was last kept."""
        old, self.last[key] = self.last.get(key), value
        return old != value

    def _look_at_bridge(self, world, bridge):
        where = self.number(bridge)
        online = world.online(bridge)
        if self._new(("online", where), online):
            self.add("bridge", where, online)
        if world.has_link(bridge):
            up = world._sensor(bridge, "Bridge link")[0]
            if self._new(("link", where), up):
                self.add("link", where, None if up is None else up == "on")
        if "Lamps not answering" in world.sensors[bridge]:
            silent = len(world.silent_names(bridge)[0])
            if self._new(("silent", where), silent) and online:
                self.add("silent", where, silent)

    def _look_at_light(self, world, lamp, first=False):
        state, look = world.states.get(lamp), world.look(lamp)
        value = state["state"] if state and state["state"] in STATES else "unknown" if state else "gone"
        color = look and look["color"] and ("color" if "rgb" in look["color"] else "white")
        seen = value, look["brightness"] if look else None, color or None
        light = self.number(lamp)
        if not self._new(("light", light), seen) or first:
            return
        at, bridge = self.now(), self.number(world.lamps[lamp]["device_id"])
        group = self.group
        if group and group[1:3] == [bridge, seen] and at - group[0] <= TOGETHER_S and light not in group[3]:
            group[3].append(light)
            return
        self._end_group()
        self.group = [at, bridge, seen, [light]]

    def _end_group(self):
        group, self.group = self.group, None
        if group:
            at, bridge, seen, lights = group
            self._add(at, "state", [bridge, sorted(lights), *seen])

    def _slot(self, both):
        if self.slot and self.steady() - self.slot[0] >= SLOT_S:
            self._end_slot()
        if not self.slot:
            self.slot = [self.steady(), {}]
        return self.slot[1].setdefault(both, [None, None, None, 0])

    def _count(self, both, data):
        """The bridge counts from its start on. What matters is how much came in since it last told."""
        def count(name):
            value = worlds.number_or_none(data.get(name))
            return int(value) if value is not None and 0 <= value < 10**6 else None
        total = count("queries"), count("answered")
        if None in total:
            return
        old, self.totals[both] = self.totals.get(both), total
        if old == total:
            return
        entry = self._slot(both)
        if old is not None:                                              # the first time nobody knows since when it has counted
            old = (0, 0) if total[0] < old[0] or total[1] < old[1] else old      # the bridge has started again
            for at in (0, 1):
                entry[at] = (entry[at] or 0) + total[at] - old[at]
        signal = worlds.triple(data.get("rssi"))
        entry[2] = signal[1] if signal and -200 <= signal[1] <= 200 else entry[2]

    def _end_slot(self):
        slot, self.slot = self.slot, None
        if not slot:
            return
        by_bridge = {}
        for (bridge, lamp), entry in sorted(slot[1].items()):
            if entry != [None, None, None, 0]:
                by_bridge.setdefault(bridge, []).append([lamp, *entry])
        for bridge, lamps in by_bridge.items():
            self.add("heard", bridge, min(2 * SLOT_S, max(0, round(self.steady() - slot[0]))), lamps)

    # -- the files -----------------------------------------------------------------------------------------------------

    @quietly
    def save(self):
        write = self._writer()
        if write:
            write()

    def _old(self, now):
        """Whether something in the file is older than it may get."""
        return self.file_from is not None and self.file_from < now - KEEP_S

    def _writer(self):
        """A function that writes what is new, or None. It works on its own copy, so it may run in a thread while events go on."""
        self.saved_at, now = self.steady(), int(self.clock())
        if not self.file or not (self.waiting or self.hurry or self._old(now)):
            return None
        new_file = self.new_file or self.hurry or self.writing or self.file_bytes + self.waiting_bytes > MAX_BYTES or self._old(now)
        lines, self.waiting, self.waiting_bytes = self.waiting, [], 0
        if new_file:
            head = json.dumps({"salt": self.salt, "ids": list(self.ids)}) + "\n"
            size, events = len(head), []
            for at, body in reversed(self.events):
                size += len(body) + 14
                if at < now - KEEP_S + SPARE_S or size > MAX_BYTES * 3 // 4:             # room to add to it for a while
                    break
                events.append((at, body))
            self.file_bytes, self.file_from = size, events[-1][0] if events else None
            self.new_file, self.hurry, self.new_file_at = False, False, self.steady()
        else:
            self.file_bytes += sum(map(len, lines))
            self.file_from = now - SAVE_EVERY_S if self.file_from is None else self.file_from
        self.asked += 1
        turn, self.writing = self.asked, True

        def write():
            with self.lock:
                try:
                    if turn > self.written:      # else a later one was quicker, and that one has written all of it
                        if new_file:
                            self._write_new(head + "".join(f"[{at},{body}]\n" for at, body in reversed(events)))
                        else:
                            with open(os.open(self.file, os.O_WRONLY | os.O_APPEND), "w", encoding="utf-8") as file:
                                file.write("".join(lines))
                        self.written, self.trouble = turn, False
                except Exception as err:
                    self.new_file = True
                    if not self.trouble:
                        self.trouble = True
                        LOG.warning("the history cannot be saved: %s", type(err).__name__)
                if turn == self.asked:
                    self.writing = False
        return write

    def _write_new(self, text):
        """The old file stays until the new one is safe on the disk, so a power cut leaves one of them."""
        part = self.file.with_suffix(".new")
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(part, self.file)
        folder = os.open(self.file.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)

    def _load(self):
        """The file begins with the list of bridges and lights. What was added to that later is before the event that needed it."""
        for name in ("history.old.jsonl", "history.ids.json"):           # of an earlier test version, which nobody would clear
            try:
                self.file.with_name(name).unlink(missing_ok=True)
            except OSError:
                pass
        try:
            raw = self.file.read_bytes() if self.file.stat().st_size <= 2 * MAX_BYTES else b""
        except FileNotFoundError:
            return
        except OSError:
            raw = b""
        self.hurry, now = not raw.endswith(b"\n"), int(self.clock())       # half a line after a power cut
        for n, text in enumerate(raw.splitlines()):
            try:
                line = json.loads(text)
                if type(line) is dict:
                    ids = line["ids"]
                    if n == 0 and re.fullmatch(r"[0-9a-f]{16}", line["salt"]) is None:
                        raise ValueError
                    if type(ids) is not list or len(ids) + len(self.ids) > MAX_IDS or not all(re.fullmatch(r"[0-9a-f]{16}", i) for i in ids):
                        raise ValueError
                    self.salt = line["salt"] if n == 0 else self.salt
                    for i in ids:
                        self.ids.setdefault(i, len(self.ids) + 1)
                elif n == 0:
                    raise ValueError
                else:
                    at, (kind, *values) = line
                    if type(at) is not int or not 0 <= at < 10**11 or not fits(kind, values):
                        raise ValueError
                    if at < now - KEEP_S:
                        self.hurry = True        # too old: out of the file as well
                    else:
                        self._put(at, json.dumps([kind, *values], separators=(",", ":")))
            except (ValueError, TypeError, KeyError, RecursionError):
                self.hurry = True
                if n == 0:                       # without the list, the numbers in the events would mean other lamps
                    break
        self.new_file = self.hurry
        self.file_bytes = len(raw)
        if self.events:
            self.since = self.file_from = self.events[0][0]
        self._trim(now)
        self.first = len(self.events)

    # -- reading ---------------------------------------------------------------------------------------------------------

    def copy(self):
        """[(seconds, text)] of now. The two functions below read it, in a thread: that takes a moment if there is much."""
        self.close_open()
        return list(self.events)


def pauses(events):
    """[(from, to, whether it was stopped)]: when the add-on did not run."""
    found, last = [], None
    for at, body in events:
        if body.startswith('["start"') and last:
            found.append((last[0], at, last[1]))
        last = at, body == '["stop"]'
    return found


def between(events, start, end):
    """[(seconds, kind, values)] of this time, in the order they happened."""
    found = []
    for at, body in events:
        if start <= at <= end:
            kind, *values = json.loads(body)
            found.append((at, kind, values))
    return found
