# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The support bundle: one readable text about the bridges, the lamps and what happened, made to be posted in public.

Private by the way it is made: every line is built here from fixed sentences, numbers, words of fixed lists and labels (history.py keeps nothing
else). The only text from outside is the names of lamps and bridges, and only if the user asks for them; redact.py leaves out a name that holds
something private. If a secret that the add-on knows is in the finished text all the same, there is no file.
"""
import asyncio
import ipaddress
import json
import logging
import platform
import re
import secrets
import time
from collections import Counter
from datetime import datetime, timezone

from aiohttp import web

from . import history, redact, version, world as worlds
from .calls import BRIDGE_ACTIONS
from .effects import PRESETS as EFFECTS

LOG = logging.getLogger("lampui.support")
MAX_BUNDLE = 2_000_000           # bytes. Discord takes 20 MB from everybody (DOCS.md); a text of this size is still pleasant to handle.
PRESETS = (900, 3600, 86400)     # seconds up to now, by the clock of the add-on
CHUNK = 200                      # events that are written and searched at once; in between the add-on can do other things
MAX_WAITING, WAIT_S = 3, 3600    # previews that can still be downloaded
CHIPS = ("ESP32-C61", "ESP32-C2", "ESP32-C3", "ESP32-C5", "ESP32-C6", "ESP32-H2", "ESP32-P4", "ESP32-S2", "ESP32-S3", "ESP8266", "ESP32")      # the last one is in the others
MACHINES = ("x86_64", "aarch64", "armv7l", "amd64", "arm64")
RESULTS = {"ok": "ok", "NotReady": "Home Assistant did not take it", "TimeoutError": "no answer from Home Assistant", "CancelledError": "ended before an answer"}
FIRMWARE = {"current": "nothing newer to flash", "update": "there is a newer one"}
STATUS = {"confirmed": "answered, as asked", "different": "answered, but differs from what was asked", "asking": "is being asked", "reported": "told its state",
          "answered": "answered", "no_answer": "does not answer", "unheard": "asked, but no bridge says that it listened", "sent": "command sent, not checked", "not_heard": "not heard yet since the bridge started", "unconfirmed": "not checked", "unknown": "nothing known"}
VERDICTS = {"confirmed": "answered, as asked", "different": "answered, but differs from what was asked", "asking": "is being asked",
            "no_answer": "does not answer", "unknown": "nothing known"}

OWN = "This computer's Bluetooth"
HEAD = "LinkaBLE Hub support bundle"
ABOUT = """\
What is in here, and what is not
  "Lamp 7" is lamp number 7 of its bridge, "Light 2" a light without a known number. {names}
  Left out: mesh keys, API keys, passwords, tokens, the Wi-Fi name, Bluetooth and network addresses, device IDs, rooms, the names of networks,
  groups and shows, user names, and other devices of Home Assistant.
  Not in here either: the ESPHome log of the bridges and the log of Home Assistant. The add-on has no safe way to read them.
  The events show when lamps were switched. All times are UTC."""
WITHOUT_NAMES = "Names of lamps and bridges are left out as well."
WITH_NAMES = """The user has added the names of lamps and bridges.
  A name with something in it that looks like an address, a key or the Wi-Fi name is left out."""


class BadBundle(ValueError):
    """The text is shown to the user."""


class Private(BadBundle):
    """A secret was in the text."""


def when(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def span(seconds):
    seconds = max(0, round(seconds))
    if seconds < 120:
        return f"{seconds} s"
    if seconds < 7200:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min" if seconds < 48 * 3600 else f"{seconds // 86400} days {seconds % 86400 // 3600} h"


def yes(value):
    return "not known" if value is None else "yes" if value else "no"


def many(count, thing):
    return f"{count} {thing}{'' if count == 1 else 's'}"


def ranges(numbers):
    """[1, 2, 3, 7] -> "1-3, 7" """
    found = []
    for n in sorted(set(numbers)):
        if found and n == found[-1][1] + 1:
            found[-1][1] = n
        else:
            found.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}, {b}" if b == a + 1 else f"{a}-{b}" for a, b in found)


def chip(model):
    """The family of the chip. The rest of a board's name is free text."""
    bare = re.sub(r"[^a-z0-9]", "", str(model or "").lower())
    return next((c for c in CHIPS if c.lower().replace("-", "") in bare), "other" if bare else "not known")


def known_version(text):
    return text if history.is_version(text) else "not known"


class Labels:
    """The same bridge or light has the same label everywhere in a bundle. A label comes from the order or the lamp's number, never from an ID."""

    def __init__(self, hub):
        self.hub, self.world, self.log = hub, hub.world or hub.history.world, hub.history
        self.bridges, self.lights = {}, {}
        self.of_light = {}                       # number in the history -> its bridge's
        if not self.world:
            return
        for device_id in sorted(self.world.bridges, key=lambda i: (self.world.own_radio(i), self._number(i))):
            if self.world.own_radio(device_id):      # one for each network
                before = sum(b.startswith(OWN) for b in self.bridges.values())
                self.bridges[self._number(device_id)] = f"{OWN}, network {before + 1}" if before else OWN
            else:
                self.bridges[self._number(device_id)] = f"Bridge {len(self.bridges) + 1}"
        count = Counter()
        for lamp in sorted(self.world.lamps, key=self._number):
            kind, number = self.world.kind(lamp, hub.store), self.world.number(lamp, hub.store)
            word = "Group light" if kind == "group" else "Light"
            if number and kind != "group":
                label = f"Lamp {number}"
            else:
                count[word] += 1
                label = f"{word} {count[word]}"
            self.lights[self._number(lamp)] = label
            self.of_light[self._number(lamp)] = self._number(self.world.lamps[lamp]["device_id"])

    def _number(self, thing):
        try:
            return self.log.number(thing)
        except ValueError:                       # the list is full
            return history.MAX_IDS + 1

    def bridge_of(self, device_id):
        return self.bridge(self._number(device_id))

    def bridge(self, number):
        """number: the one in the history."""
        if number not in self.bridges:
            self.bridges[number] = f"Bridge {sum(not b.startswith(OWN) for b in self.bridges.values()) + 1}"
        return self.bridges[number]

    def light_of(self, entity_id):
        return self.lights.get(self._number(entity_id), "Light")

    def with_bridge(self, number):
        """A light of the history with its bridge."""
        return f"{self.bridge(self.of_light[number])} {self.some_lights([number])}" if number in self.of_light else self.some_lights([number])

    def some_lights(self, numbers):
        """Light numbers of the history, as text."""
        lamps, others = [], []
        for n in numbers:
            label = self.lights.get(n) or f"Old light {n}"
            if label.startswith("Lamp "):
                lamps.append(int(label[5:]))
            else:
                others.append(label)
        return ", ".join([*([self.lamps(lamps)] if lamps else []), *others]) or "no light"

    @staticmethod
    def lamps(numbers):
        return f"Lamp{'s' if len(set(numbers)) > 1 else ''} {ranges(numbers)}" if numbers else "no lamp"


# -- the events as text ------------------------------------------------------------------------------------------------

def _look(brightness, color):
    return "".join([f", brightness {brightness}" if brightness else "", f", {color}" if color else ""])


def _result(result, ms):
    return f"{RESULTS.get(result) or f'error {result}'} ({ms} ms)"


ACTS = {"fastcon_query_state": "asked for the state of", "fastcon_lamp_info": "read what is known about", "fastcon_lamp_identify": "blinked",
        "fastcon_link_stats": "read the signal of", "lamp_show_pick": "started a show of its own", "lamp_show_stop": "stopped its own show",
        "light_show_stop": "stopped its light show",
        "light_show_start": "started a light show", "light_show_pause": "paused its light show", "light_show_resume": "let its light show go on",
        "light_show_list": "asked for its light shows", "lamp_show_pause": "paused its own show", "lamp_show_resume": "let its own show go on",
        "lamp_show_list": "asked for its own shows",
        "fastcon_lamp_report": "asked for its reports", "fastcon_effect": "started an effect on",
        "fastcon_delivery_cancel": "told to stop resending to", "fastcon_send_from": "told which bridge sends for", "fastcon_get_keys": "asked for its keys", "fastcon_set_key": "got a key", "fastcon_use_key": "told which key new lamps get",
        "fastcon_set_light_kvno": "told which key to use for", "fastcon_forget_key": "told to forget a key", "fastcon_verify_key": "asked with one key only",
        "fastcon_pair_device": "pairing started for", "fastcon_stop_pairing": "pairing stopped", "fastcon_clear_pairing": "pairing list cleared",
        "fastcon_pairing_mode": "told what to do with new lamps", "fastcon_offer_accept": "told to add a new lamp", "fastcon_offer_ignore": "told to ignore a new lamp",
        "fastcon_slot_pair": "pairing with a light started for", "fastcon_slot_remove": "told to forget", "fastcon_slot_add": "told to add again", "fastcon_slot_list": "asked for its lamp slots"}
REASONS = {"no_reply": "no reply", "no_readback": "this lamp cannot be read back", "changed_elsewhere": "changed by something else", "replaced": "replaced by a newer command",
           "superseded": "replaced by a newer command", "action": "asked to stop", "queue_full": "too many at once"}
# Why a lamp that several bridges reach goes through another one (twins.WHY), and why two lights are one lamp (twins.Twins.why)
WAYS = {"first": "the best one at the start", "offline": "the other one is not reachable", "silent": "no answer through the other one",
        "unheard": "not heard through the other one for a while", "signal": "a stronger signal", "pinned": "chosen by the user"}
ONE_LAMP = {"network": "same saved network and number", "link": "linked bridges, same number", "user": "the user said so"}
SKIPPED = {"way": "changes of the bridge that is used", "same": "words of the user about lamps", "state": "changes of lights", "light": "light commands", "act": "actions of bridges", "effect": "effects", "area": "changes of an area", "setting": "changes of a bridge", "log": "lines of the add-on's log", "error": "errors of the page"}


SENT = ("light", "act", "effect", "area", "setting", "script")      # the last two values of these are the result and the time it took


def effect_name(preset, speed):
    name, how, _ = EFFECTS[preset]
    return f"{name} ({how}), speed {speed}"


def line(kind, v, labels):
    """An event in words."""
    bridge, lamps = labels.bridge, labels.lamps
    if kind == "start":
        return f"The add-on started, version {v[0]}"
    if kind == "stop":
        return "The add-on was stopped"
    if kind == "clock":
        return f"The clock was set {'forward' if v[0] > 0 else 'back'} by {span(abs(v[0]))}"
    if kind == "skip":
        return f"{v[1]} more {SKIPPED.get(v[0], 'events of one kind')} in this minute are left out"
    if kind == "ha":
        return f"Connected to Home Assistant {v[0] or '(version not known)'}: {many(v[1], 'bridge')}, {many(v[2], 'light')}"
    if kind == "bridge":
        return f"{bridge(v[0])}: {'state not known' if v[1] is None else 'online' if v[1] else 'offline'}"
    if kind == "link":
        return f"{bridge(v[0])}: bridge link {'not known' if v[1] is None else 'up' if v[1] else 'down'}"
    if kind == "silent":
        return f"{bridge(v[0])}: {many(v[1], 'lamp')} not answering"
    if kind == "light":
        where = "; ".join(f"{bridge(b)} {labels.some_lights(some)}" for b, some in v[0])
        return f"Command {'on' if v[1] else 'off'}{_look(v[2], v[3])} to {where}: {_result(v[4], v[5])}"
    if kind == "act":
        show = f" (number {v[3]})" if v[3] is not None else ""
        return f"{bridge(v[0])}: {ACTS[v[1]]}{' ' + lamps(v[2]) if v[2] else ''}{show}: {_result(v[4], v[5])}"
    if kind == "effect":
        return f"{bridge(v[0])}: {ACTS['fastcon_effect']} {lamps(v[1])}: {effect_name(v[2], v[3])}: {_result(v[4], v[5])}"
    if kind == "way":
        return f"{labels.with_bridge(v[0])} is reached through {labels.with_bridge(v[2])}{f', before through {labels.with_bridge(v[1])}' if v[1] else ''}: {WAYS[v[3]]}"
    if kind == "same":
        said = "the answer about them was taken back" if v[2] is None else "one lamp" if v[2] else "not the same lamp"
        return f"The user about {labels.with_bridge(v[0])} and {labels.with_bridge(v[1])}: {said}"
    if kind == "area":
        return f"{bridge(v[0])} {labels.some_lights([v[1]])}: the area in Home Assistant was set: {_result(v[2], v[3])}"
    if kind == "setting":
        what = {"name_by_user": "the name in Home Assistant was set", "area_id": "the area in Home Assistant was set", "restart": "asked to restart"}[v[1]]
        return f"{bridge(v[0])}: {what}: {_result(v[2], v[3])}"
    if kind == "script":
        what = "The script that stops shows" if v[0] == "stop" else "A show script of the user" if v[0] == "own" else f"The show script for \"{v[0].replace('_', ' ')}\""
        return f"{what} was {'started' if v[1] else 'stopped'}: {_result(v[2], v[3])}"
    if kind == "state":
        return f"Home Assistant shows {bridge(v[0])} {labels.some_lights(v[1])}: {v[2]}{_look(v[3], v[4])}"
    if kind == "heard":
        def told(lamp, asked, answered, signal, passed):
            return " ".join([f"{lamp}:", *([f"{answered} of {asked}"] if asked is not None else []), *([f"{signal} dBm"] if signal is not None else []),
                             *([f"passed on {passed}"] if passed else [])])
        return f"{bridge(v[0])} counted (lamp: answers of questions, signal): {'; '.join(told(*e) for e in v[2])}"
    if kind == "info":
        kind_text = worlds.TYPE_TEXT.get(v[2])
        return f"{bridge(v[0])} Lamp {v[1]} says: type {v[2] or 'not known'}{f' ({kind_text})' if kind_text else ''}, version {v[3] or 'not known'}"
    if kind == "verdict":
        return f"{bridge(v[0])} Lamp {v[1]}: {VERDICTS[v[2]]}"
    if kind == "delivery":
        return f"{bridge(v[0])} Lamp {v[1]}: delivery {v[2]}{f', {REASONS[v[3]]}' if v[3] else ''}{f', tried {v[4]} times' if v[4] is not None else ''}"
    if kind == "linked":
        return f"{bridge(v[0])} Lamp {v[1]}: over the bridge link: {v[2].replace('_', ' ')}"
    if kind == "log":
        return f"Add-on log, {v[0]}, {v[1]}: {v[2]}"
    return f"The page got error {v[1]} for {v[0]}"


# -- the parts of the bundle -------------------------------------------------------------------------------------------

def bridge_lines(hub, labels, known):
    """known: for the names, or None without them."""
    world, found = labels.world, []
    for device_id in sorted(world.bridges, key=labels.bridge_of) if world else ():
        view = world._safely(lambda: world.bridge_view(device_id), world._blank_bridge, device_id)
        link, prefix = view["link"], world.prefix.get(device_id)
        if world.own_radio(device_id):
            found += [f"  {labels.bridge_of(device_id)}: {'online' if view['online'] else 'offline' if view['online'] is False else 'state not known'}", f"    {many(view['lamps'], 'light')}, without an ESP32"]
            continue
        found.append(f"  {labels.bridge_of(device_id)}{named(world.bridge_name(device_id), known)}: {'online' if view['online'] else 'offline' if view['online'] is False else 'state not known'}")
        found.append(f"    ESPHome {known_version(view['esphome'])}, built {when(view['built'] / 1000)[:10] if view['built'] else 'not known'}, "
                     f"chip {chip(view['model'])}")
        firmware = view["firmware"]
        found.append(f"    LinkaBLE Hub firmware {f'{known_version(firmware['version'])} ({FIRMWARE[firmware['state']]})' if firmware['version'] else 'version not known: the bridge does not tell'}")
        found.append(f"    Wi-Fi signal {f'{round(view['wifi'])} dBm' if view['wifi'] is not None else 'not known'}, {many(view['lamps'], 'light')}")
        if link:
            found.append(f"    Bridge link {'not known' if link['up'] is None else 'up' if link['up'] else 'down'}"
                         f"{f', signal {round(link['rssi'])} dBm' if link['rssi'] is not None else ''}")
        actions = [a for a in BRIDGE_ACTIONS if prefix and f"{prefix}_{a}" in world.services]
        found.append(f"    Actions this add-on can use: {', '.join(actions) or 'none'}")
    return found


def named(name, known):
    return f" {known.name(str(name))}" if known and name else ""


def lamp_views(hub, world, now):
    return {i: world._safely(lambda: world.lamp_view(i, hub.store, hub.asking, now * 1000, hub.running), world._blank_lamp, i) for i in world.lamps} if world else {}


def lamp_lines(hub, labels, views, known, now):
    world, found = labels.world, []
    for lamp in sorted(world.lamps, key=lambda i: (labels.bridge_of(world.lamps[i]["device_id"]), _by_number(labels.light_of(i)))) if world else ():
        view, name = views[lamp], world.lamp_name(lamp)
        about, state = view["about"], (world.states.get(lamp) or {}).get("state")
        network = world.network(world.lamps[lamp]["device_id"])
        counted = [(b, s) for b, s in zip(network, view["signals"]) if s["queries"] is not None and s["answered"] is not None]
        parts = [state if state in history.STATES else "state not known", STATUS.get(view["status"], "nothing known")]
        if view["kind"] != "group" and not view["number"]:
            parts.append("lamp number not known")
        if view["members"]:
            parts.append(f"stands for {labels.lamps([m['number'] for m in view['members']])}")
        if view["effect"]:                       # the name of a light's own effect is free text
            started = hub.running.get(lamp) if view["effect"]["at"] else None
            parts.append(f"effect started by the add-on: {effect_name(started['preset'], started['speed'])}" if started else "an effect of its own runs")
        if about["type"]:
            parts.append(f"type {about['type']}{f' ({about['typeText']})' if about['typeText'] else ''}")
        if about["version"]:
            parts.append(f"lamp version {known_version(about['version'])}")
        if view["rssi"] is not None:
            parts.append(f"signal {view['rssi']} dBm")
        parts += [f"{s['answered']} of {s['queries']} questions answered{f' at {labels.bridge_of(b)}' if len(network) > 1 else ''}" for b, s in counted]
        if len(world.ways(lamp)) > 1:
            lead = world.leader(lamp)
            if lead != lamp:
                parts.append(f"the same lamp as {labels.bridge_of(world.lamps[lead]['device_id'])} {labels.light_of(lead)} ({ONE_LAMP[world.twins.why[lamp]]})")
            parts += ["used for commands"] * (world.way(lamp) == lamp) + ["chosen by the user"] * (lamp in hub.store["pins"])
        if view["heardAt"]:
            parts.append(f"heard {span(now - view['heardAt'] / 1000)} ago")
        found.append(f"  {labels.bridge_of(world.lamps[lamp]['device_id'])} {labels.light_of(lamp)}{named(name, known) if view['kind'] != 'group' and name != lamp else ''}: {', '.join(parts)}")
    return found


def _by_number(label):
    word, _, number = label.rpartition(" ")
    return word, int(number) if number.isdigit() else 0


def settings_lines(hub, labels):
    store, networks, world = hub.store, hub.networks.all(), labels.world
    lights = list(world.lamps) if world else []
    found = [f"  Option show_script_prefix: {'set' if hub.show_prefix else 'not set'}", f"  Own order of lamps: {yes(bool(store['order']))}",
             f"  Lights: {len(lights)}, with a lamp number: {sum(world.kind(i, store) != 'group' and bool(world.number(i, store)) for i in lights)}, groups: {sum(world.kind(i, store) == 'group' for i in lights)}",
             *([f"  Lamps that several bridges reach: {sum(len(world.ways(i)) > 1 and world.leader(i) == i for i in lights)}, questions whether two are the same: {len(world.questions(store))}, "
                f"answered by the user: {len(store['same'])}, bridge chosen by the user: {len(store['pins'])}"] if world and world.twins and (world.questions(store) or store["same"] or any(len(world.ways(i)) > 1 for i in lights)) else []),
             f"  Option bluetooth: {'on' if hub.bluetooth else 'off'}",
             f"  Saved networks: {len(networks)}{' (the file cannot be used)' if hub.networks.locked else ''}"]
    return found + [f"    Network {at}: {many(len(n.lamps), 'lamp')}, mesh key saved: {yes(n.key is not None)}, pairing left open: {len(n.unsure)}"
                    for at, n in enumerate(networks, 1)]


def gaps(pauses, start, end, since):
    """When the add-on kept nothing in this time, in words."""
    found = []
    if since > end:
        return [f"  Nothing was kept of this time. The history begins at {when(since)}."]
    if start < since:
        found.append(f"  The history begins at {when(since)}. There is nothing from before.")
    for last, next_start, stopped in pauses:
        if last < end and next_start > start and next_start - last >= 5:
            found.append(f"  The add-on did not run from {when(last)} to {when(next_start)}." if stopped else
                         f"  Nothing was kept from {when(last)} to {when(next_start)}. The add-on ended without a warning in that time, nobody knows when.")
    return found


def now_lines(hub, labels, views):
    world, found = labels.world, []
    if not hub.world:
        found.append("  Right now the add-on has no connection to Home Assistant" + (", so bridges and lamps are as they were last." if world else ", so it knows no bridges and lamps."))
    if world:
        bridges = [b for b in world.bridges if not world.own_radio(b)]
        online = sum(world.online(b) is True for b in bridges)
        silent = sorted((labels.bridge_of(world.lamps[i]["device_id"]), _by_number(labels.light_of(i))) for i, v in views.items() if v["status"] == "no_answer")
        found.append(f"  Now: {online} of {many(len(bridges), 'bridge')} online, {many(len(world.lamps), 'light')}, {len(silent)} not answering"
                     f"{': ' + ', '.join(f'{b} {w} {n}' for b, (w, n) in silent[:20]) if silent else ''}{' and more' if len(silent) > 20 else ''}")
        if world.found:
            found.append(f"  Home Assistant has {many(len(world.found), 'bridge')} more that {'is' if len(world.found) == 1 else 'are'} not added to the add-on.")
    return found


def event_lines(events, labels):
    kinds, asked, failed, offline, warnings = Counter(), {}, 0, 0, 0
    for _, kind, v in events:
        kinds[kind] += 1
        failed += kind in SENT and v[-2] != "ok"
        offline += kind == "bridge" and v[1] is False
        warnings += kind == "log" and v[0] != "info"
        for lamp, questions, answers, *_ in v[2] if kind == "heard" else ():
            if questions:
                total = asked.setdefault((v[0], lamp), [0, 0])
                total[0] += questions
                total[1] += answers or 0
    sent = sum(kinds[kind] for kind in SENT)
    found = [f"  In this time: {many(len(events), 'event')}, {many(sent, 'command')} ({failed} failed), {many(offline, 'time')} a bridge went offline, "
             f"{many(warnings, 'warning')}, {many(kinds['error'], 'error')} of the page, {many(kinds['start'], 'start')} of the add-on"]
    worst = sorted((a / q, labels.bridge(b), n, a, q) for (b, n), (q, a) in asked.items() if a < q)[:10]
    if worst:
        found.append("  Fewest answers in this time: " + "; ".join(f"{b} Lamp {n} {a} of {q}" for _, b, n, a, q in worst))
    return found


def known_secrets(hub):
    """What the add-on knows and nobody else should."""
    world, keys, words, networks = hub.world or hub.history.world, [], [getattr(hub, "_token", None) or "", *hub.install.hidden()], []
    for network in hub.networks.all():
        keys += [*network.keys, *(l.device_id for l in network.lamps), *(r.lamp.device_id for r in network.removed.values()), *(u.device_id for u in network.unsure.values())]
    if hub.networks.pending:
        keys.append(hub.networks.pending.lamp.device_id)
    for device_id, device in {**world.bridges, **{b: f["device"] for b, f in world.found.items()}}.items() if world else ():
        words.append(device_id)
        keys += [pair[1] for pair in device.get("connections") or () if isinstance(pair, (list, tuple)) and len(pair) == 2 and type(pair[1]) is str]
    keys += [entry["mac"] for entry in hub.store["later"].values()]
    words += [b for b in hub.store["later"] if b]
    for device_id in world.bridges if world else ():
        keys += re.findall(r"\b[0-9a-f]{12}\b", world._sensor(device_id, "FastCon pairing")[0] or "")
        for sensor in world.sensors[device_id]:
            value = str(world._sensor(device_id, sensor)[0] or "")
            if re.search("ssid", sensor or "", re.I):
                networks.append(value)
            try:
                words += [value] if not ipaddress.ip_address(value).is_unspecified else []
            except ValueError:
                keys += re.findall(r"^(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$", value)
    raw = [k if isinstance(k, bytes) else bytes.fromhex(re.sub("[:-]", "", k)) for k in keys
           if isinstance(k, bytes) or k and re.fullmatch(r"(?:[0-9a-fA-F]{2}){4,16}|(?:[0-9a-fA-F]{2}[:-]){3,15}[0-9a-fA-F]{2}", k)]
    return redact.Known(raw, words, networks)


def collect(hub, start, end, names):
    """Reads what can change, which is quick. Returns the rest of the work: a function for a thread, which gives (text, events left out, notes on the time)."""
    now, log = int(hub.history.now()), hub.history
    labels, known, everything = Labels(hub), known_secrets(hub), log.copy()
    since, ha, preview, views = log.since, log.ha_version, hub.preview, lamp_views(hub, labels.world, now)
    summary, settings = now_lines(hub, labels, views), settings_lines(hub, labels)
    bridges, lamps = bridge_lines(hub, labels, known if names else None), lamp_lines(hub, labels, views, known if names else None, now)

    def make():
        events, notes = history.between(everything, start, end), gaps(history.pauses(everything), start, end, since)

        def safe(lines):
            text = "\n".join(lines)
            if known.inside(text):
                raise Private("Not made: something private was in the file. Please report this. Until then, " +
                              ("try without names." if names else "try a shorter time."))
            return text
        start_text = safe([
            HEAD, "", f"Time      {when(start)} to {when(end)} UTC ({span(end - start)})", f"Made      {when(now)} UTC",
            f"Versions  add-on {known_version(version())}, Home Assistant {ha or 'not known'}, Python {platform.python_version()}, "
            f"{platform.machine() if platform.machine() in MACHINES else 'other machine'}{', preview with made-up lamps' if preview else ''}", "",
            "Summary", *summary, *event_lines(events, labels), *notes, "", "Bridges", *(bridges or ["  none known"]), "", "Lamps and lights", *(lamps or ["  none known"]), "",
            "Settings", *settings, "", ABOUT.format(names=WITH_NAMES if names else WITHOUT_NAMES), ""])
        room, chunks, cut = MAX_BUNDLE - len(start_text.encode()) - 1000, [], len(events)
        while cut and room > 0:                  # the newest are the ones that count
            lines = []
            for at, kind, values in reversed(events[max(0, cut - CHUNK):cut]):
                text = f"{when(at)}  {line(kind, values, labels)}"
                room -= len(text.encode()) + 1
                if room <= 0:
                    break
                lines.append(text)
            cut -= len(lines)
            if lines:
                chunks.append(safe(reversed(lines)))
        middle = [f"Events ({len(events) - cut})"]
        if cut:
            middle.append(f"  The file would be too large: the oldest {cut} events of this time are left out. Choose a shorter time to see them.")
        return "\n".join([start_text, *middle, *(reversed(chunks) if chunks else ["  none in this time"]), ""]), cut, [n.strip() for n in notes]
    return make


# -- the web side ------------------------------------------------------------------------------------------------------

class Waiting:
    """The bundles that were shown last. The download gives exactly the text that was on the page."""

    def __init__(self, steady=time.monotonic):
        self.steady, self.texts = steady, {}

    def put(self, ticket, raw, name):
        self.clear()
        while len(self.texts) >= MAX_WAITING:
            self.texts.pop(next(iter(self.texts)))
        self.texts[ticket] = self.steady(), raw, name

    def get(self, ticket):
        self.clear()
        return self.texts.get(ticket, (None, None, None))[1:]

    def clear(self):
        self.texts = {k: v for k, v in self.texts.items() if self.steady() - v[0] < WAIT_S}


def read_request(data, now):
    """(from, to, names) in whole seconds. data: the fields, checked for their names only."""
    start, end, last = data["from"], data["to"], data["last"]
    if type(data["names"]) is not bool:
        raise BadBundle("Unexpected fields.")
    if last is not None:                         # the clock of a phone may be wrong, so it only says how long
        if type(last) is not int or last not in PRESETS:
            raise BadBundle("Choose a time.")
        return now - last, now, data["names"]
    if not all(type(v) is int and 0 <= v <= 10**14 for v in (start, end)):
        raise BadBundle("Choose a time.")
    wrong = start >= end                         # before the rounding, which can turn it around
    start, end = start // 1000, min(-(-end // 1000), now)
    if wrong or start >= end:
        raise BadBundle("The start must be before the end, and not in the future.")
    return start, end, data["names"]


def add_routes(app, hub, body, bad):
    """body: reads the fields of a request. bad: the exception whose text the user sees."""
    waiting, turn = Waiting(), asyncio.Lock()

    async def info(request):
        await body(request)
        return web.json_response({"since": hub.history.since * 1000, "days": history.KEEP_S // 86400, "saved": bool(hub.history.file) and not hub.history.trouble})

    async def bundle(request):
        data = await body(request, "last", "from", "to", "names")
        async with turn:                         # one at a time, each takes a moment of the processor
            try:
                start, end, names = read_request(data, hub.history.now())
                make = collect(hub, start, end, names)
                name = f"linkable-hub-support-{when(end)[:16].replace(' ', '-').replace(':', '')}.txt"

                def work():
                    text, cut, notes = make()
                    raw = text.encode()
                    ticket = secrets.token_urlsafe(24)
                    return ticket, raw, json.dumps({"text": text, "bytes": len(raw), "cut": cut, "notes": notes, "ticket": ticket, "name": name})
                ticket, raw, answer = await asyncio.to_thread(work)      # so that lamps can be switched meanwhile
            except Private as err:               # an answer like any other: the page keeps it in sight
                LOG.error("a support bundle was not made: something private was in it")
                return web.json_response({"refused": str(err)})
            except BadBundle as err:
                raise bad(str(err)) from None
            waiting.put(ticket, raw, name)
        return web.Response(text=answer, content_type="application/json")

    async def there(request):
        """Whether a file can still be downloaded. The page asks first: a download that fails says nothing."""
        ticket = (await body(request, "ticket"))["ticket"]
        return web.json_response({"there": type(ticket) is str and waiting.get(ticket)[0] is not None})

    async def file(request):
        raw, name = waiting.get(request.match_info["ticket"])
        if raw is None:
            raise web.HTTPNotFound(reason="This file is gone. Make it again.")
        return web.Response(body=raw, headers={"Content-Type": "text/plain; charset=utf-8", "Content-Disposition": f'attachment; filename="{name}"'})
    app.router.add_post("/api/support/info", info)
    app.router.add_post("/api/support/bundle", bundle)
    app.router.add_post("/api/support/there", there)
    app.router.add_get("/api/support/file/{ticket}", file)
