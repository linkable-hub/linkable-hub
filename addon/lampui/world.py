# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Turns what Home Assistant knows into lamps, shows and bridges. No input or output here, so it is easy to test.

Rule for every value: what nobody told us is None, and the page then says "not known yet".
"""
import heapq
import logging
import re
from collections import Counter
from datetime import datetime

from . import FIRMWARE_SINCE, effects, order, sender, twins, version
from .calls import PAIRING_MODE, SHOWS_MAX, Allowed

LOG = logging.getLogger("lampui.world")
ASK_WINDOW_MS = 16_000       # a question is open this long; the bridge asks again within that time
# A bridge that heard a lamp this lately hears it. While linked bridges ask, a silent lamp gets a question at least every 15 minutes
# (REST_MAX_MS in fastcon_readback.h), and the primary, which only overhears the answers, was seen to hear one about every 20: so one may be missed.
HEARD_LATELY_MS = 45 * 60_000
SETTLE_MS = 5_000            # a state this soon after a command is the command itself
NEAR_BRIGHTNESS = 2          # of 127 steps, and
NEAR_COLOR = 4               # of 255: the same as the bridge (components/fastcon/fastcon_delivery.h)
MAX_RUN_S = 180              # longer than any show: such a gap is a restart of Home Assistant, not a show

# Names the packages of this repo give to a bridge's own entities.
FIRMWARE = "LinkaBLE firmware"
NODE = "LinkaBLE node name"  # the bridge's name in its own configuration. Home Assistant puts it before its actions
KEY_RING = "FastCon key ring"
BRIDGE_SENSORS = {"FastCon pairing", "FastCon pairing offers", "FastCon key ring", "Bridge link", FIRMWARE, NODE}
CUT_OFF = "..."              # the end of a list of silent lamps that is too long for Home Assistant
# Each end of a bridge link has one action the other end does not have.
LINK_ROLES = {"primary": "bridge_link_query", "secondary": "bridge_link_wifi_pause"}
SERVICE_MARKS = ("_fastcon_query_state", "_melk_write", "_lamp_show_pick")

# Device types: docs/protocols/fastcon.md, "Device types". Only 43169 was seen on a real lamp.
TYPE_CLASSES = {
    "Color and white": (43169,),
    "Color": (43168,),
    "Color, cold and warm white": (43050, 45856),
    "White, one tone": (43049, 45855, 45543, 45545, 45547, 45549, 45551, 45655),
    "White, cold to warm": (43051, 45544, 45546, 45548, 45550, 45552, 45852, 45854),
}
TYPE_TEXT = {number: text for text, numbers in TYPE_CLASSES.items() for number in numbers}

# key: (number for lamp_show_pick, name)
SHOWS = {
    "main": (0, "Main show"),
    "breathing": (1, "Breathing"),
    "chases": (2, "Chases"),
    "laps": (3, "Laps"),
    "gradients": (4, "Gradients"),
    "dice": (5, "Dice roll"),
    "colors": (6, "Colors"),
    "flashes": (7, "Flashes"),
    "rainbows": (8, "Rainbows"),
}
assert max(s[0] for s in SHOWS.values()) == SHOWS_MAX


SLOT_LIGHT = "Light"         # what the firmware calls the light of every lamp in a lamp slot (components/fastcon/lamp_slots.py): the lamp's name is its device's

BLUETOOTH = "linkable_hub_bluetooth"     # start of the unique IDs of the lights that bluetooth_lamps.py makes
BLUETOOTH_ID = re.compile(BLUETOOTH + r"_([a-z0-9]{1,32})_([1-9][0-9]{0,2})")


def bluetooth_lamp(unique_id):
    """(network, lamp number) of a light the add-on made itself, or None."""
    found = BLUETOOTH_ID.fullmatch(unique_id) if isinstance(unique_id, str) else None
    return (found[1], int(found[2])) if found and int(found[2]) <= 254 else None


def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")


def node_prefix(said):
    """The prefix of the actions of the bridge with this name, or None if that is no name. Like build_service_name() of Home Assistant's ESPHome integration."""
    return said.lower().replace("-", "_") if type(said) is str and said not in ("unknown", "unavailable") and re.fullmatch(r"[A-Za-z0-9_-]{1,63}", said) else None


def millis(iso):
    try:
        return int(datetime.fromisoformat(iso).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def light_ref(unique_id):
    """What names a light within its bridge, from the unique ID that Home Assistant's ESPHome integration gives it, as (form, sub-device, text): "name" with the
    name in the newer form MAC/sub-device/light/NAME (it also turns the older IDs into this one; a light without a name of its own has none there), "id" with the
    object ID in MAC-light-OBJECT_ID, on a sub-device with @SUB-DEVICE at the end. Sub-device "0" is the bridge itself. None: neither."""
    if not isinstance(unique_id, str):
        return None
    parts = unique_id.split("/", 3)
    if len(parts) == 4 and parts[2] == "light":
        return "name", parts[1], parts[3]
    found = re.fullmatch(r"(.+?)(?:@(\d+))?", unique_id.partition("-light-")[2], re.A | re.S)
    return ("id", found[2] or "0", found[1]) if found else None


def told_key(device_id, form, sub, text):
    """Where the store keeps what a bridge told of a light. A name and an object ID can be the same text for two lights, and so can the names on two sub-devices.
    sub: "" if the firmware does not say it."""
    return f"{device_id}/{form}/{sub}/{text}"


def number_or_none(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if value == value and abs(value) < 1e12 else None


def triple(text):
    """"-78/-70/-61" (min/avg/max) or None."""
    parts = str(text or "").split("/")
    values = [number_or_none(p) for p in parts]
    return [round(v) for v in values] if len(values) == 3 and None not in values else None


def answered_of(text):
    """"4/6" (answers/questions) or None."""
    found = re.fullmatch(r"(\d{1,9})/(\d{1,9})", str(text or ""), re.A)
    return [int(found[1]), int(found[2])] if found and int(found[1]) <= int(found[2]) else None


def text_or_none(value, limit=200):
    text = str(value if value is not None else "").strip()
    return text[:limit] if text and text != "-" else None


def decode_state(data_hex):
    """A lamp's state reply (docs/protocols/fastcon.md, "State reply layout"). Checked with color-and-white lamps only."""
    if not re.fullmatch(r"[0-9a-fA-F]{12}", str(data_hex or "")):
        return None
    level, blue, red, green, warm, cold = bytes.fromhex(data_hex)
    if level > 127:
        return None
    look = {"on": level > 0, "brightness": None, "color": None}
    if level:
        look["brightness"] = max(1, round(level * 255 / 127))
        look["color"] = said_color([red, green, blue], warm, cold)
    return look


def said_color(rgb, warm, cold):
    """The color in a lamp's answer. No color at all is white only if the lamp also says that its white is on; else nobody can tell: None."""
    if None in rgb:
        return None
    return {"rgb": rgb} if any(rgb) else {"white": True} if warm or cold else None


def steps(brightness):
    """In the lamp's own steps, 1 to 127, as the bridge counts them."""
    return max(1, (brightness * 127 + 127) // 255)


def same_look(asked, said):
    """Whether the lamp said what it was asked for. Only what was asked counts. None: a color was asked for and the answer has none to compare."""
    if asked["on"] != said["on"]:
        return False
    if not asked["on"]:
        return True
    if asked.get("brightness") and said["brightness"] and abs(steps(asked["brightness"]) - steps(said["brightness"])) > NEAR_BRIGHTNESS:
        return False
    color, answer = asked.get("color"), said["color"]
    if not color:
        return True
    if not answer:
        return None
    if "rgb" in color:
        return "rgb" in answer and all(abs(a - b) <= NEAR_COLOR for a, b in zip(color["rgb"], answer["rgb"]))
    return "rgb" not in answer


def good_state(state):
    """Whether this is a state object the rest can work with."""
    return isinstance(state, dict) and isinstance(state.get("state"), str) and isinstance(state.get("attributes"), dict)


def channel(value):
    """A brightness or color channel as a whole number, or None."""
    return min(255, round(value)) if type(value) in (int, float) and 0 <= value < 1000 else None


class World:
    """Home Assistant's registries and states, seen from the bridges."""

    def __init__(self, devices, entities, states, areas, services, scripts=None, show_prefix="", prefixes=None, added=None, removed=None, nodes=None):
        """services: names in the esphome domain, or name -> {"fields": ...} as Home Assistant lists them. scripts: script name -> {"description": ...}, if known.
        added: device id -> "added", "waiting" or "removed" (store.py); without it every bridge counts as added.
        removed: what the user has removed from the app (removal.py). nodes: device id -> prefix, what each bridge last said itself."""
        self.areas = {a["area_id"]: a["name"] for a in areas}
        self.services = frozenset(services)
        self.in_minutes = {s for s in services if s.endswith(f"_{PAIRING_MODE}") and "minutes" in ((services[s] or {}).get("fields") or ())} if isinstance(services, dict) else set()      # of older firmware
        self.script_texts = scripts or {}
        self.show_prefix = show_prefix
        self.states = {k: v for k, v in states.items() if good_state(v)}    # entity_id -> state object; the hub keeps it up to date
        self.bridges = {}            # device id -> device
        self.found = {}              # device id -> what is known of a bridge that the user has not added. Nothing else in here knows of it
        self.prefix = {}             # device id -> name prefix of its actions
        self.free_prefixes = []
        self.lamps = {}              # entity id -> registry entry
        self.removed = {}            # the same of the lights that the user has removed: nothing shows or commands them, but their numbers are not free
        self.sensors = {}            # device id -> {original name: entity id}
        self.buttons = {}            # device id -> [(original name, entity id)] of its own buttons
        self.bluetooth = {}          # entity id -> unique ID, of the lamps the add-on reaches with this computer's Bluetooth
        self.lights_of = {}          # device id -> its lights
        self.twins = None            # which lights are the same lamp (pair_up). None: nobody has looked yet, every light stands for itself
        self.twins_of = None         # what that came from
        self.oldest = None           # while a page is made: device id -> its two entities that have been the same for longest
        self.used = {}               # leader -> the light that commands go through, for lamps with more than one
        self.unable = set()          # (bridge, lamp number): it does not have the key that this lamp is on; the hub keeps this
        self.changes = {}            # entity id -> when we saw it change; the hub keeps this
        self.listed = {}             # device id -> {name: since when its list of silent lamps has it, 0: not known}; the hub keeps this
        self.disabled = set()        # bridges with a light that is switched off in Home Assistant, also if the whole bridge is
        self.refs = {}               # device id -> what names each of its lights, see light_ref()
        self.nodes = {}              # device id -> the prefix that it says itself, now or last time. Then nothing else counts for this bridge
        self.node_sensors = {}       # entity id of the sensor for that -> device id
        self.rings = {e["device_id"]: e["entity_id"] for e in entities        # the key ring sensor of every bridge that Home Assistant has, also if it is not added or switched off
                      if e.get("platform") == "esphome" and e.get("original_name") == KEY_RING and e.get("device_id")}
        self._read(devices, entities, prefixes or {}, nodes or {})
        for bridge in [b for b in self.bridges if not self._is_added(b, added or {})]:
            self._set_aside(bridge)
        self.removed = {i: self.lamps.pop(i) for i in self._removed(removed or {})}
        self.found_entities = {e for f in self.found.values() for e in f["entities"]}
        for entity_id, entity in self.every.items():
            self.lights_of.setdefault(entity["device_id"], []).append(entity_id)

    def _read(self, devices, entities, chosen, last):
        found = {s.removesuffix(m) for s in self.services for m in SERVICE_MARKS if s.endswith(m)}
        esphome = [e for e in entities if e.get("platform") == "esphome" and not e.get("disabled_by") and e.get("device_id")]
        marked = {e["device_id"] for e in esphome if e.get("original_name") in BRIDGE_SENSORS}
        with_entities = {e["device_id"] for e in esphome}
        # Also with a sensor that is switched off in Home Assistant: the link itself goes on
        self.linked = {e["device_id"] for e in entities if e.get("platform") == "esphome" and e.get("original_name") == "Bridge link" and e.get("device_id")}
        self._read_nodes(esphome, last)
        told = Counter(self.nodes.values())
        named = self._named(devices, marked, with_entities, chosen)
        picked = Counter(p for b, p in chosen.items() if b in with_entities and b not in self.nodes)
        for device in devices:
            key = device["id"]
            if key in self.nodes:
                prefix = self.nodes[key] if told[self.nodes[key]] == 1 else None
            else:
                name, kept = slug(device.get("name")), chosen.get(key)        # kept: from when its name did not tell. By now it can be the name of another bridge
                prefix = name if name in found and named.get(name) == key else kept if kept not in named and picked[kept] == 1 else None
                prefix = None if prefix in told else prefix
            prefix = prefix if prefix in found else None
            if key in marked or (key in with_entities and prefix):
                self.bridges[key] = device
                self.sensors[key] = {}
                if prefix:
                    self.prefix[key] = prefix
        self._read_bluetooth(devices, entities)
        self.free_prefixes = sorted(found - set(self.prefix.values()) - set(told))
        known = {device["id"]: device for device in devices}
        off = {e.get("device_id") for e in entities if e.get("platform") == "esphome" and e.get("original_name") in BRIDGE_SENSORS}
        for row in entities:                                     # also those that are switched off in Home Assistant
            if row.get("platform") == "esphome" and row["entity_id"].startswith("light.") and row.get("device_id") in known:
                device = known[row["device_id"]]
                bridge = device["id"] if device["id"] in self.bridges else device.get("via_device_id")
                if row.get("disabled_by") and (bridge in self.bridges or {device["id"], bridge} & off):
                    self.disabled.add(bridge or device["id"])
                if bridge in self.bridges and (ref := self._ref(row, device)):
                    self.refs.setdefault(bridge, []).append(ref)
        for entity in esphome:
            light = entity["entity_id"].startswith("light.")
            if light and entity["device_id"] not in self.bridges and (known.get(entity["device_id"]) or {}).get("via_device_id") in self.bridges:
                device = known[entity["device_id"]]              # a sub-device of the bridge (ESPHome's devices:): the light is the bridge's all the same
                entity = {**entity, "device_id": device["via_device_id"], "sub_device": device}
            if entity["device_id"] not in self.bridges:
                continue
            if light:
                self.lamps[entity["entity_id"]] = entity
            else:
                self.sensors[entity["device_id"]][entity.get("original_name")] = entity["entity_id"]
                if entity["entity_id"].startswith("button."):
                    self.buttons.setdefault(entity["device_id"], []).append((entity.get("original_name"), entity["entity_id"]))

    def _read_nodes(self, esphome, last):
        self.node_sensors = {e["entity_id"]: e["device_id"] for e in esphome if e.get("original_name") == NODE}
        now = {device: said for e, device in self.node_sensors.items() if (said := node_prefix((self.states.get(e) or {}).get("state")))}
        # One that says nothing right now has the name from last time, if no other bridge has that by now.
        self.nodes = {**{d: last[d] for d in self.node_sensors.values() if d in last and last[d] not in now.values()}, **now}

    def _named(self, devices, marked, with_entities, chosen):
        """{name: the one device that has it}, of those that do not say their own name. A name that two bridges have says nothing. Other devices count only
        if no bridge has the name and the user has not chosen it for one, and a lamp with its own device never does: that can have any name."""
        names = [(slug(d.get("name")), d["id"]) for d in devices if d["id"] in with_entities and d["id"] not in self.nodes and not d.get("via_device_id")]
        bridges = [(n, d) for n, d in names if d in marked]
        taken = {n for n, _ in bridges} | {p for b, p in chosen.items() if b in marked}
        claims = bridges + [(n, d) for n, d in names if n not in taken]
        count = Counter(n for n, _ in claims)
        return {n: d for n, d in claims if count[n] == 1}

    def _is_added(self, bridge, added):
        """The lights of this computer's Bluetooth are the add-on's own, because the user turned that on: they count until the user removes them."""
        return not added or added.get(bridge) in ("added", "waiting") or bridge not in added and self.own_radio(bridge)

    @property
    def every(self):
        """All lights of the bridges, also those that the user has removed: for what is about lamp numbers."""
        return {**self.lamps, **self.removed} if self.removed else self.lamps

    def entity(self, entity_id):
        return self.lamps.get(entity_id) or self.removed[entity_id]

    def _removed(self, removed):
        """The lights that are in this table. A light is known by its unique ID, since its name can go to another one. Home Assistant writes that ID
        in an older and a newer form (light_ref), so a light with the same name and the other form is the same one."""
        lights = {key.removeprefix("light:"): entry["uid"] for key, entry in removed.items() if key.startswith("light:")}
        known = {uid for uid in lights.values() if uid}

        def gone(entity_id):
            uid, form = self.lamps[entity_id].get("unique_id"), lambda u: (light_ref(u) or (None,))[0]
            return uid in known or entity_id in lights and (not uid or not lights[entity_id] or form(uid) != form(lights[entity_id]))
        return [i for i in self.lamps if i not in self.bluetooth and gone(i)]

    def _set_aside(self, bridge):
        """Home Assistant has this bridge, and the user has not added it: it is only shown as found. No lamp, no action and no event of it counts."""
        own = self.own_radio(bridge)
        lamps = [i for i, l in self.lamps.items() if l["device_id"] == bridge]
        sensors, buttons = self.sensors.pop(bridge), self.buttons.pop(bridge, ())
        self.found[bridge] = {"device": self.bridges.pop(bridge), "bluetooth": own, "lamps": len(lamps), "role": self._role(bridge),
                              "entities": [*sensors.values(), *(e for _, e in buttons), *lamps]}
        for i in lamps:
            del self.lamps[i]
            self.bluetooth.pop(i, None)
        self.prefix.pop(bridge, None)            # it is not free either: free_prefixes was made with it
        self.refs.pop(bridge, None)

    def _read_bluetooth(self, devices, entities):
        """The add-on's own lights. Their device takes the place of a bridge."""
        known = {device["id"]: device for device in devices}
        for entity in entities:
            if entity.get("platform") == "mqtt" and bluetooth_lamp(entity.get("unique_id")) and not entity.get("disabled_by") \
                    and entity.get("device_id") in known and entity["entity_id"].startswith("light."):
                self.bridges[entity["device_id"]] = known[entity["device_id"]]
                self.sensors[entity["device_id"]] = {}
                self.lamps[entity["entity_id"]] = entity
                self.bluetooth[entity["entity_id"]] = entity["unique_id"]

    def own_radio(self, device_id):
        """Whether this is the device of our own lights, not a bridge."""
        return any(self.lamps[i]["device_id"] == device_id for i in self.bluetooth)

    def reported(self, entity_id, store):
        """{"group": bool, "lights": [numbers]} as the bridge told it (esphome.fastcon_light_entity), or None."""
        entity = self.entity(entity_id)
        bridge = entity["device_id"]
        ref = self._ref(entity, entity.get("sub_device") or self.bridges.get(bridge) or {})
        return next((told for key in self._told_keys(bridge, ref) if (told := store["entities"].get(key))), None) if ref else None

    @staticmethod
    def _ref(entity, device):
        """light_ref() of a light. One without a name of its own (name: None) has that of its device, and the bridge tells it so."""
        ref = light_ref(entity.get("unique_id"))
        return ref and ((*ref[:2], text) if (text := ref[2] or device.get("name")) else None)

    def _told_keys(self, bridge, ref):
        """The keys for this light in the store, the surest first. Older firmware does not say on which sub-device a light is, and an older version of the
        add-on kept names and object IDs together: both count only if just one light can be meant."""
        form, _, text = ref
        yield told_key(bridge, *ref)
        rest = [r for r in self.refs.get(bridge, ()) if r[2] == text]
        if len(rest) <= 1:
            yield told_key(bridge, form, "", text)
            yield f"{bridge}/{text}"

    def forgotten(self, store):
        """The keys in the store of lights that these bridges do not have any more, for example under a name from before."""
        kept = {key for bridge, refs in self.refs.items() for ref in refs for key in self._told_keys(bridge, ref)}
        return [key for key in store["entities"] if key.partition("/")[0] in self.refs and key not in kept]

    def reported_number(self, entity_id, store):
        told = self.reported(entity_id, store)
        return told["lights"][0] if told and not told["group"] else None

    def kind(self, entity_id, store):
        """"lamp", "group" or None: as the user said, else as the bridge told."""
        told = self.reported(entity_id, store)
        return store["kinds"].get(entity_id) or (("group" if told["group"] else "lamp") if told else None)

    def number(self, entity_id, store):
        """The lamp's number: in the ID of our own lights, else as the user typed it, else as the bridge told. None: not known."""
        own = self.bluetooth.get(entity_id)
        return bluetooth_lamp(own)[1] if own else store["numbers"].get(entity_id) or self.reported_number(entity_id, store)

    def numbers(self, entity_id, store):
        """The numbers of all lamps a light stands for; none if they are not known."""
        if self.kind(entity_id, store) == "group":
            told = self.reported(entity_id, store)
            return told["lights"] if told and told["group"] else []
        number = self.number(entity_id, store)
        return [number] if number else []

    def members(self, entity_id, store):
        """The lamps of a group light: [{"number", "id", "name"}], where id and name are None for a lamp without a light of its own.
        None: not a group, or nobody told."""
        numbers = self.numbers(entity_id, store) if self.kind(entity_id, store) == "group" else []
        device_id = self.lamps[entity_id]["device_id"]
        found = [(n, self.lamp_by_number(device_id, n, store)) for n in numbers]
        gone = {self.number(i, store) for i, e in self.removed.items() if e["device_id"] in self.network(device_id)}
        return [{"number": n, "id": i, "name": self.lamp_name(i) if i else None, **({"removed": True} if not i and n in gone else {})} for n, i in found] or None

    def with_members(self, lamps, store):
        """These lights and the lights of their members."""
        return list(dict.fromkeys(i for lamp in lamps if lamp in self.lamps
                                  for i in [lamp, *(m["id"] for m in self.members(lamp, store) or () if m["id"])]))

    # -- one lamp, several lights --------------------------------------------------------------------------------------

    def own_lamp(self, entity_id):
        return bluetooth_lamp(self.bluetooth[entity_id])

    def pair_up(self, store, networks, asking, missed, now):
        """Finds the lights that are the same lamp, and the one to use for each. missed: light -> when a command did not get through it.
        Returns [(leader, light used before or None, light used now, reason)] for what has changed."""
        basis = twins.basis(self, store, networks)
        if self.twins is None or basis != self.twins_of:         # rarely: this is asked for with every command and every look of a page
            self.twins, self.twins_of = twins.Twins(self, store, networks), basis
        self.used, changed = {}, []
        for lead, ways in self.twins.ways.items():
            if len(ways) < 2:
                continue
            was = max((i for i in ways if i in store["chosen"]), key=store["chosen"].get, default=None)
            pinned = max((i for i in ways if i in store["pins"]), key=store["pins"].get, default=None)
            new, why = twins.choose([self._way(i, store, asking, missed, now) for i in ways], now, was, store["chosen"].get(was, 0), pinned)
            self.used[lead] = new
            if new != was:
                changed.append((lead, was, new, why))
                for i in ways:
                    store["chosen"].pop(i, None)
                store["chosen"][new] = now
        return changed

    def _way(self, entity_id, store, asking, missed, now):
        device_id, number = self.lamps[entity_id]["device_id"], self.number(entity_id, store)
        known = self._signal(device_id, number, store) if number else {"heardAt": None, "signal": None}
        said = store["replies"].get(entity_id) if entity_id in self.bluetooth else None
        heard_at = max((t for t in (known["heardAt"], said and said["at"]) if t), default=None)
        report = store["reports"].get(f"{device_id}/{number}") or {}
        # Never heard there says nothing: older firmware does not listen. So only silence after an answer counts.
        silent = [report["at"]] if report.get("verdict") == "no_answer" else []
        if silent and self._shares_questions(device_id) and now - (heard_at or 0) < HEARD_LATELY_MS:
            # Heard here and not by the other bridge: that one asked, and it is too far away.
            there = self._signal(self.partner(device_id), number, store)["heardAt"] or 0
            silent = silent if now - there < HEARD_LATELY_MS else []
        question = asking.get(entity_id)
        silent += [question] if question and now - question >= ASK_WINDOW_MS else []
        failed = any(heard_at and heard_at < at and now - at < twins.HOUR_MS for at in silent) or now - missed.get(entity_id, -twins.HOUR_MS) < twins.HOUR_MS
        return twins.Way(entity_id, self.reachable(entity_id) and (device_id, number) not in self.unable, failed, heard_at, known["signal"])

    def leader(self, entity_id):
        """The light whose ID stands for this lamp on the page."""
        return self.twins.leader.get(entity_id, entity_id) if self.twins else entity_id

    def ways(self, entity_id):
        """All lights that are the same lamp as this one."""
        return self.twins.ways[self.leader(entity_id)] if self.twins and entity_id in self.twins.leader else [entity_id]

    def way(self, entity_id):
        """The one to use for a command."""
        return self.used.get(self.leader(entity_id), entity_id)

    def all_ways(self, lamps):
        return list(dict.fromkeys(w for i in lamps for w in self.ways(i)))

    def changed_at(self, entity_id):
        """When Home Assistant got another state of this light, or None if nobody can tell: a light also gets a "new" one when its bridge
        or Home Assistant comes back."""
        if entity_id in self.changes:
            return self.changes[entity_id]
        at = millis((self.states.get(entity_id) or {}).get("last_updated"))
        back = next((t for t, e in self._oldest(self.lamps[entity_id]["device_id"]) if e != entity_id), None)
        return None if at is None or back is not None and at <= back + SETTLE_MS else at

    def _oldest(self, device_id):
        """[(since when, entity ID)] of the two entities of this device whose state has been the same for longest."""
        if self.oldest is not None and device_id in self.oldest:
            return self.oldest[device_id]
        since = ((millis((self.states.get(e) or {}).get("last_changed")), e) for e in self._own_entities(device_id))
        found = heapq.nsmallest(2, (s for s in since if s[0]))
        if self.oldest is not None:
            self.oldest[device_id] = found
        return found

    def newest(self, entity_id, store):
        """The light of this lamp that has the newest state in Home Assistant."""
        def at(way):
            facts = [self.changed_at(way), *((store[table].get(way) or {}).get("at") for table in ("asked", "running"))]
            return max((t for t in facts if t), default=0), way == used
        used = self.way(entity_id)
        ways = self.ways(entity_id)
        return max((w for w in ways if self.look(w)), key=at, default=used) if len(ways) > 1 else entity_id

    # -- what may be called --------------------------------------------------------------------------------------------

    def allowed(self):
        scripts = set(self.show_scripts())
        stop = self.stop_script()
        return Allowed(frozenset(self.lamps), frozenset(self.prefix.values()),
                       frozenset(scripts | ({stop} if stop else set())), self.services, frozenset(scripts),
                       frozenset((i, name) for i in self.lamps for name in self.own_effects(i)), frozenset(self.areas),
                       devices=frozenset((i, self.lamps[i]["sub_device"]["id"]) for i in self.lamps if self.is_its_device(i)),
                       bridges=frozenset(self.bridges), named=frozenset(b for b in self.bridges if not self.own_radio(b)))

    def relevant(self, entity_id):
        return entity_id in self.lamps or entity_id in self.removed or entity_id in self.watched_sensors() or entity_id in self.found_entities or self._own_script(entity_id) is not None

    def watched_sensors(self):
        return {e for sensors in self.sensors.values() for e in sensors.values()} | {e for buttons in self.buttons.values() for _, e in buttons}

    # -- bridges -------------------------------------------------------------------------------------------------------

    def bridge_name(self, device_id):
        device = self.bridges[device_id]
        return device.get("name_by_user") or device.get("name") or "Bridge"

    def set_bridge(self, device_id, field, value):
        """What Home Assistant has just taken, as for set_area()."""
        self.bridges[device_id][field] = value

    def restart_button(self, device_id):
        """The entity ID of the button that restarts this bridge, if there is surely just one. ESPHome's buttons for a factory reset and for the safe mode
        have the same device class: they have another icon and never this name."""
        if device_id not in self.bridges or self.own_radio(device_id):
            return None
        found = [e for name, e in self.buttons.get(device_id, ()) if self._restarts(name, (self.states.get(e) or {}).get("attributes", {}))]
        return found[0] if len(found) == 1 else None

    def _restarts(self, name, attributes):
        words = set(re.findall(r"[a-z]+", str(name or "").lower()))
        return attributes.get("device_class") == "restart" and attributes.get("icon") in (None, "mdi:restart") and bool(words & {"restart", "reboot"}) \
            and not words & {"factory", "reset", "safe", "mode", "erase", "wipe", "clear", "default", "defaults"}

    def apart(self, device_id):
        """{"names": of the bridges that the user has not added and that can be the other end of this one's link, "sure": whether it is that one}, or None."""
        names = sorted(self.found_name(b) for b in self.ends(device_id) if b in self.found)
        return {"names": names, "sure": self.other_end(device_id) is not None} if names else None

    def found_name(self, device_id):
        device = self.found[device_id]["device"]
        return str(device.get("name_by_user") or device.get("name") or "Bridge")

    def told_name(self, device_id):
        """The name for a list: also of a bridge that is not added, or not there any more."""
        if device_id in self.found:
            return f"{self.found_name(device_id)} (not added)"
        return self.bridge_name(device_id) if device_id in self.bridges else "A bridge that is gone"

    def found_view(self):
        """The bridges that Home Assistant has and the user has not added."""
        def one(device_id):
            f = self.found[device_id]
            states = [self.states[e]["state"] != "unavailable" for e in f["entities"] if e in self.states]
            return {"id": device_id, "name": self.found_name(device_id), "model": text_or_none(f["device"].get("model")), "online": any(states) if states else None,
                    "lamps": f["lamps"], "bluetooth": f["bluetooth"]}

        def blank(device_id):
            return {"id": device_id, "name": "Bridge", "model": None, "online": None, "lamps": 0, "bluetooth": False}
        return sorted((self._safely(lambda b=b: one(b), blank, b) for b in self.found), key=lambda b: b["name"].lower())

    def has_link(self, device_id):
        return "Bridge link" in self.sensors[device_id]

    def network(self, device_id):
        """The bridges that talk to the same lamps: the only two bridges with a link, or the bridge alone."""
        other = self.partner(device_id)
        return [device_id, other] if other else [device_id]

    def partner(self, device_id):
        """The other end of the bridge link, if there is no doubt and the user has added it."""
        other = self.other_end(device_id)
        return other if other in self.bridges else None

    def links(self):
        """Every bridge with a link -> its role, or None. Also those that are not added, or whose sensor of the link is switched off: a link does not end
        when the user removes a bridge from the page."""
        return {**{b: self._role(b) for b in self.bridges if b in self.linked}, **{b: f["role"] for b, f in self.found.items() if b in self.linked}}

    def ends(self, device_id):
        """The bridges that can be the other end of this one's link."""
        links = self.links()
        return [b for b, role in links.items() if b != device_id and (None in (role, links[device_id]) or role != links[device_id])] if device_id in links else []

    def other_end(self, device_id):
        """The one that surely is, added or not. A bridge does not tell which one it is linked to, so with more than two linked bridges, or two
        in the same role, nobody can say."""
        ends = self.ends(device_id)
        return ends[0] if ends and len(self.links()) == 2 else None

    def _role(self, device_id):
        """Its end of the bridge link: "primary", "secondary" or None if that is not known."""
        prefix = self.prefix.get(device_id)
        return next((role for role, action in LINK_ROLES.items() if f"{prefix}_{action}" in self.services), None)

    def _sensor(self, device_id, name):
        """(value, state object) of a bridge's own entity; the value is None when there is none to show."""
        state = self.states.get(self.sensors[device_id].get(name))
        if not state or state["state"] in ("unknown", "unavailable", ""):
            return None, state
        return state["state"], state

    def _wifi(self, device_id):
        for name in self.sensors[device_id]:
            if re.search(r"wi-?fi.*(signal|rssi)", name or "", re.I):
                return number_or_none(self._sensor(device_id, name)[0])
        return None

    def online(self, device_id):
        """None: Home Assistant has no state of this bridge at all."""
        found = None
        for own in (self.sensors[device_id].values(), self.lights_of.get(device_id, ())):
            for state in (self.states[e] for e in own if e in self.states):
                if state["state"] != "unavailable":
                    return True
                found = False
        return found

    def _own_entities(self, device_id):
        return [*self.sensors[device_id].values(), *(i for i in self.lights_of.get(device_id, ()) if i in self.lamps or i in self.removed)]

    def bridge_view(self, device_id):
        device = self.bridges[device_id]
        own = [self.states[e] for e in self._own_entities(device_id) if e in self.states]
        own_radio = self.own_radio(device_id)
        software = None if own_radio else re.fullmatch(r"\s*(\S+)\s*(?:\((.*)\))?\s*", str(device.get("sw_version") or ""))
        link = None
        if self.has_link(device_id):
            up, _ = self._sensor(device_id, "Bridge link")
            ago, state = self._sensor(device_id, "Bridge link last heard")
            at = millis(state.get("last_updated")) if state else None
            seconds = number_or_none(ago)
            other = self.partner(device_id)
            link = {
                "up": None if up is None else up == "on",
                "to": self.bridge_name(other) if other else None, "toId": other, "apart": self.apart(device_id),
                "rssi": number_or_none(self._sensor(device_id, "Bridge link RSSI")[0]),
                "heardAt": round(at - seconds * 1000) if at is not None and seconds is not None else None,
                "sent": number_or_none(self._sensor(device_id, "Bridge link messages sent")[0]),
                "received": number_or_none(self._sensor(device_id, "Bridge link messages received")[0]),
            }
        reports = [millis(s.get("last_reported") or s.get("last_updated")) for s in own if s["state"] != "unavailable"]
        return {
            "id": device_id, "name": self.bridge_name(device_id), "online": self.online(device_id),
            "reportAt": max((r for r in reports if r), default=None),
            "model": text_or_none(device.get("model")), "esphome": software[1] if software else None,
            "built": self._built(software[2] if software else None),
            "firmware": None if own_radio else self.firmware(self._sensor(device_id, FIRMWARE)[0]), "wifi": self._wifi(device_id), "link": link,
            "lamps": sum(l["device_id"] == device_id for l in self.lamps.values()),
            "actions": "bluetooth" if own_radio else self.prefix.get(device_id), "bluetooth": own_radio, "noKey": self.no_key(device_id),
            "freeActions": [] if own_radio or device_id in self.prefix or device_id in self.nodes else self.free_prefixes,
            "sameName": self.same_name(device_id),
            # named: what the user has called it, if that is not the name it came with
            "named": text_or_none(device.get("name_by_user")), "original": str(device.get("name") or "Bridge"), "area": self.areas.get(device.get("area_id")),
            "areaId": device.get("area_id") if device.get("area_id") in self.areas else None, "restart": self.restart_button(device_id) is not None,
        }

    @staticmethod
    def firmware(said=None):
        """The bridge's version of LinkaBLE Hub, and the one to flash: the add-on's own. That is news only for a bridge from before the last change
        of the firmware (FIRMWARE_SINCE). waiting: the hub adds that.
        A bridge that is offline, older than this sensor or without it says nothing, and then nobody knows."""
        theirs = order(said)
        state = "unknown" if theirs is None else "update" if theirs < order(FIRMWARE_SINCE) else "current"
        return {"version": said if theirs else None, "newest": version(), "state": state, "waiting": []}

    def says_on_for_pairing_only(self, device_id):
        """Firmware up to 0.2.0-beta.4, and one that doesn't tell its version, says "on" while it only listens as well."""
        theirs = order(self._sensor(device_id, FIRMWARE)[0])
        return theirs is not None and theirs > order("0.2.0-beta.4")

    @staticmethod
    def _built(text):
        try:
            return int(datetime.strptime(text or "", "%Y-%m-%d %H:%M:%S %z").timestamp() * 1000)
        except ValueError:
            return None

    # -- lamps ---------------------------------------------------------------------------------------------------------

    def lamp_name(self, entity_id):
        entity = self.entity(entity_id)
        device, own = entity.get("sub_device") or {}, entity.get("original_name")
        friendly = self.states.get(entity_id, {}).get("attributes", {}).get("friendly_name")
        return str(entity.get("name") or (None if device and own == SLOT_LIGHT else own) or device.get("name_by_user") or device.get("name") or friendly or entity_id)

    def is_its_device(self, entity_id):
        """Whether this light is on a device of its own below the bridge and has no name of its own there (name: None). Home Assistant then takes no area
        for the light, only for the device."""
        entity = self.lamps[entity_id]
        name = entity.get("name")
        return bool(entity.get("sub_device")) and not (entity.get("original_name") if name is None else name)

    def only_switches(self, entity_id):
        """Surely no FastCon lamp, for example a status LED: every type of FastCon light can at least be dimmed (get_traits() in fastcon_light.cpp).
        A MELK light has no such mark: a FastCon light can have the same modes and effect names."""
        return self.states.get(entity_id, {}).get("attributes", {}).get("supported_color_modes") == ["onoff"]

    def modes(self, entity_id):
        attributes = self.states.get(entity_id, {}).get("attributes", {})
        named = attributes.get("supported_color_modes")
        modes = {m for m in named if isinstance(m, str)} if isinstance(named, (list, tuple)) else set()
        warm = None
        if "color_temp" in modes:
            low, high = attributes.get("min_color_temp_kelvin"), attributes.get("max_color_temp_kelvin")
            if type(low) is int and type(high) is int and 1000 <= low < high <= 12000:
                warm = [low, high]
        return {
            "known": bool(modes), "brightness": bool(modes - {"onoff"}),
            "color": bool(modes & {"rgb", "rgbw", "rgbww", "hs", "xy"}), "white": "white" in modes, "warm": warm,
            "mixedWhite": bool(modes & {"rgbww", "rgbw"}),
        }

    def look(self, entity_id):
        """What Home Assistant shows, or None."""
        state = self.states.get(entity_id)
        if not state or state["state"] not in ("on", "off"):
            return None
        look = {"on": state["state"] == "on", "brightness": None, "color": None}
        attributes = state["attributes"]
        if look["on"]:
            look["brightness"] = channel(attributes.get("brightness")) or None
            mode, rgb = attributes.get("color_mode"), attributes.get("rgb_color")
            rgb = [channel(c) for c in rgb] if isinstance(rgb, (list, tuple)) and len(rgb) == 3 else [None]
            if mode == "white":
                look["color"] = {"white": True}
            elif mode == "color_temp" and type(attributes.get("color_temp_kelvin")) is int:
                look["color"] = {"white": True, "kelvin": attributes["color_temp_kelvin"]}
            elif None not in rgb:
                look["color"] = {"rgb": rgb}
        return look

    def _pairing_entries(self, device_id):
        """[(lamp number, device type, state)] from the pairing sensor. The lamps' device IDs in it are dropped right here."""
        entries = [e.split(",") for e in (self._sensor(device_id, "FastCon pairing")[0] or "").partition("|")[2].split(";")]
        return [(int(p[0]), int(p[2]), p[3]) for p in entries if len(p) == 4 and re.fullmatch(r"\d{1,5}", p[0], re.A) and re.fullmatch(r"\d{1,5}", p[2], re.A)]

    def pairing_types(self, device_id):
        """Lamp number -> device type of the lamps that have joined, where the type is known."""
        return {number: kind for number, kind, state in self._pairing_entries(device_id) if state == "ok" and kind}

    def pairing_numbers(self, device_id):
        """The lamp numbers that the bridge has given out, or has offered to a lamp."""
        return {number for number, _, state in self._pairing_entries(device_id) if state in ("ok", "wait") and 1 <= number <= 255}

    def has_pairing(self, device_id):
        return "FastCon pairing" in self.sensors[device_id]

    def has_key_ring(self, device_id):
        return "FastCon key ring" in self.sensors[device_id]

    def key_ring(self, device_id):
        """{"active": number, "keys": [numbers], "lights": text or None} as the bridge's sensor says, or None. It never says a key.
        keys is empty for a bridge without any key ("keys=0", newer firmware): see no_key().
        lights: a checksum of its list of which lamp has which key."""
        return self._ring(self._sensor(device_id, KEY_RING)[0])

    @staticmethod
    def _ring(said):
        found = re.match(r"active=(\d{1,3}) keys=(\d{1,3}(?:,\d{1,3})*)(?: lights=([0-9a-f]{8}))?(?: |$)", said or "", re.A)
        return {"active": int(found[1]), "keys": [] if found[2] == "0" else [int(k) for k in found[2].split(",")], "lights": found[3]} if found else None

    def no_key(self, device_id):
        """Whether the bridge says that it has no mesh key at all, so that it can't send anything to a lamp."""
        ring = self.key_ring(device_id)
        return ring is not None and not ring["keys"]

    def sure_of(self, device_id):
        """Whether the actions that count as this bridge's can't be those of another bridge without a key. They are its own for sure if it says its name. Otherwise
        a name or a choice can be wrong, and no answer would tell: so every other bridge has to say its name, or that it has a key. An offline one says neither."""
        def clear(other):
            ring = self._ring((self.states.get(self.rings[other]) or {}).get("state"))
            return other == device_id or other in self.nodes or bool(ring and ring["keys"])
        return device_id in self.nodes or all(clear(b) for b in self.rings)

    def same_name(self, device_id):
        """Whether another bridge says the same name in ESPHome. Then nobody knows whose the actions are."""
        return [*self.nodes.values()].count(self.nodes.get(device_id)) > 1

    def pairing_report(self, device_id):
        """What the bridge's pairing sensor says: {"on", "entries": [(number, device ID, type, state)], "heard", "adverts",
        "answers", "at"}, or None. heard: there are counts at all, so a search has run. adverts: all it has received, answers: from lamps.
        The device IDs in it are for pairing.py only."""
        value, state = self._sensor(device_id, "FastCon pairing")
        mode, bar, rest = (value or "").partition("|")
        if not bar or mode not in ("on", "off"):
            return None
        entries = []
        for entry in rest.split(";"):
            found = re.fullmatch(r"(\d{1,3}),([0-9a-f]{12}),(\d{1,5}),(ok|wait|nofree|seen)", entry, re.A)
            if found:
                kind = int(found[3])
                entries.append((int(found[1]), found[2], kind if kind <= 0xFFFF else 0, found[4]))     # 0: not known
        heard = re.search(r"heard=(\d+)/\d+/(\d+)/", rest, re.A)
        return {"on": mode == "on", "entries": entries, "heard": heard is not None,
                "adverts": int(heard[1]) if heard else 0, "answers": int(heard[2]) if heard else 0, "at": millis(state.get("last_updated"))}

    def silent_names(self, device_id):
        """(names, since) from "Lamps not answering"."""
        value, state = self._sensor(device_id, "Lamps not answering")
        if value in (None, "none", "bridge link down"):
            return set(), None
        since, names = millis(state.get("last_changed")), set()
        # A name can have a comma itself.
        for name in sorted({n for i, light in self.every.items() if light["device_id"] in self.network(device_id) and ", " in (n := self._own_name(i) or "")}, key=len, reverse=True):
            if f", {name}, " in f", {value}, ":
                names.add(name)
                value = f", {value}, ".replace(f", {name}, ", ", ").strip(", ")
        return names | {n for n in value.split(", ") if n}, since

    def look_at_list(self, device_id):
        """Notes since when each lamp is in the list. The sensor's own time is of its last change, which may be about another lamp."""
        names, at = self.silent_names(device_id)
        if self._sensor(device_id, "Lamps not answering")[0] in (None, "bridge link down"):
            return                               # that says nothing about lamps
        before = self.listed.get(device_id)
        # A long list ends with "...". Who is cut off there may still be silent, and is not new when shown again.
        new = 0 if CUT_OFF in (before or ()) else at
        self.listed[device_id] = {**(before if before and CUT_OFF in names else {}), **{n: (before or {}).get(n, new) for n in names}}

    def _shares_questions(self, device_id):
        """The primary of a bridge link: its reports also count the questions of the other bridge, and do not say whose had no answer."""
        return self.partner(device_id) is not None and self._role(device_id) != "secondary"

    def _silence(self, lights, used, store, now):
        """(when a bridge last listened to this lamp and heard nothing, or None; whether a bridge hears the lamp).
        lights: all lights of the lamp -> its number there. used: the one whose bridges' lists count.
        If any bridge hears the lamp, the silence of the others only means that they are too far away. A bridge hears it if it did so lately and
        has not missed an answer since."""
        numbers, heard, missed, last, unclear = {}, {}, {}, 0, 0
        for light, number in lights.items():
            for bridge in self.network(self.lamps[light]["device_id"]):
                if number:
                    numbers.setdefault(bridge, number)
        for bridge, number in numbers.items():
            report = store["reports"].get(f"{bridge}/{number}") or {}
            heard[bridge] = self._signal(bridge, number, store)["heardAt"] or 0
            missed[bridge] = self._unanswered(bridge, number, store, heard[bridge]) or 0
            if report.get("verdict") == "no_answer" and self._shares_questions(bridge):
                unclear = max(unclear, report["at"])         # one of the two got no answer, so this counts only if nobody hears the lamp
            elif report.get("verdict") == "no_answer" and report["at"] > heard[bridge]:
                missed[bridge] = max(missed[bridge], report["at"])
            last = max(last, heard[bridge], report.get("heardAt") or 0)
        for light in lights:
            at, device_id = (store["replies"].get(light) or {"at": 0})["at"], self.lamps[light]["device_id"]
            if light in self.bluetooth:
                heard[light] = at
            elif at > max((heard.get(b, 0) for b in self.network(device_id)), default=0) + 1000:
                # An answer that only the link told: the secondary heard it. (Those from reports are up to a second older than there.)
                heard[self.partner(device_id) if self._shares_questions(device_id) else device_id] = at
            last = max(last, at)
        for owner in self.network(self.lamps[used]["device_id"]):
            # Only the primary has this list, and it names the lamps that the other bridge got no answer from.
            names, changed = self.silent_names(owner)
            own = [i for i in lights if self.lamps[i]["device_id"] == owner] or lights
            name = next((n for n in [*(self._own_name(i) for i in own), *(f"light {n}" for n in lights.values() if n)] if n in names), None)
            ear = self.partner(owner)                            # None: linked to one that we can't tell
            # Heard after the list was made: it is about to change.
            if name and not (heard.get(ear, 0) > (changed or 0) and now - heard[ear] < HEARD_LATELY_MS):
                missed[ear] = max(missed.get(ear, 0), self.listed.get(owner, {}).get(name) or 0, last + 1)
        if any(at and now - at < HEARD_LATELY_MS and not missed.get(ear) for ear, at in heard.items()):
            return None, True
        return max([unclear, *missed.values()]) or None, False

    def lamp_by_number(self, device_id, number, store):
        """The light of this bridge for a lamp, else the one of its linked partner."""
        found = {}
        for entity_id, entity in self.lamps.items():
            if self.kind(entity_id, store) != "group" and self.number(entity_id, store) == number:
                found.setdefault(entity["device_id"], entity_id)
        return next((found[b] for b in self.network(device_id) if b in found), None)

    def number_taken(self, entity_id, number, store):
        """Whether another light of the same bridge has it. One of the linked bridge with this number is the same lamp."""
        return any(self.number(other, store) == number and self.kind(other, store) != "group" for other, e in self.every.items()
                   if other != entity_id and e["device_id"] == self.entity(entity_id)["device_id"])

    def ask_problem(self, entity_id, store):
        """Why the bridge cannot ask this lamp, or None."""
        if not self.numbers(entity_id, store):
            return "group" if self.kind(entity_id, store) == "group" else "number"
        near = [b for b in self.network(self.lamps[entity_id]["device_id"]) if b in self.prefix]
        if entity_id in self.bluetooth or any(not self.no_key(b) for b in near):
            return None
        return "nokey" if near else "actions"

    def area(self, entity_id):
        """(area ID, whether it is the light's own). Like Home Assistant: without one of its own, the area of its device counts."""
        entity = self.lamps[entity_id]
        if entity.get("area_id") in self.areas:
            return entity["area_id"], True
        area = (entity.get("sub_device") or self.bridges[entity["device_id"]]).get("area_id")
        return (area, self.is_its_device(entity_id)) if area in self.areas else (None, False)

    def set_area(self, entity_id, area_id):
        """What Home Assistant has just taken. Its own news of this come a moment later."""
        entity = self.lamps[entity_id]
        if self.is_its_device(entity_id):
            entity["sub_device"]["area_id"], area_id = area_id, None
        entity["area_id"] = area_id

    # -- effects that run in the lamps ---------------------------------------------------------------------------------

    def own_effects(self, entity_id):
        return effects.own_effects(self.states.get(entity_id, {}).get("attributes", {}))

    def no_effect(self, entity_id):
        """The name that ends an effect of the light's own, if it has one. Only for a light that is on: it turns on the others."""
        look = self.look(entity_id)
        return next((n for n in self.own_effects(entity_id) if n in effects.NO_EFFECT), None) if look and look["on"] else None

    def effect_way(self, entity_id, store):
        """How this light can run effects: "light" (it offers some itself), "bridge" (the bridge's action), or None."""
        if any(name not in effects.NO_EFFECT for name in self.own_effects(entity_id)):
            return "light"
        prefix = self.prefix.get(self.lamps[entity_id]["device_id"])
        return "bridge" if f"{prefix}_fastcon_effect" in self.services and self.numbers(entity_id, store) else None

    def effect_now(self, entity_id, running):
        """The effect that runs as far as we know. A FastCon lamp never tells: there it is the one the add-on started (Hub.running).
        changed: Home Assistant shows another look since. That may be a command of somebody, or a lamp's answer from the middle of the effect."""
        state = self.states.get(entity_id) or {"state": None, "attributes": {}}
        own = state["attributes"].get("effect")
        if state["state"] == "on" and isinstance(own, str) and own and own not in effects.NO_EFFECT:
            return {"name": own[:100], "at": None}
        started = running.get(entity_id)
        if not started:
            return None
        shown, before = self.look(entity_id), started["look"]
        changed = bool(shown and before and same_look(before, shown) is False and (millis(state.get("last_updated")) or 0) > started["at"] + SETTLE_MS)
        return {"name": effects.PRESETS[started["preset"]][0], "at": started["at"], "changed": changed}

    # -- one lamp ------------------------------------------------------------------------------------------------------

    def lamp_view(self, entity_id, store, asking, now, running=None):
        entity = self.lamps[entity_id]
        device_id = entity["device_id"]
        kind = self.kind(entity_id, store)
        number = None if kind == "group" else self.number(entity_id, store)
        told = self.reported(entity_id, store)
        state = self.states.get(entity_id)
        shown = self.look(entity_id)
        shown_at = millis(state.get("last_updated")) if state else None
        network = self.network(device_id)
        bridges = [self._signal(b, number, store) for b in network] if number else []
        said = store["replies"].get(entity_id)
        asked = store["asked"].get(entity_id)
        reports = [r for r in (store["reports"].get(f"{b}/{number}") for b in [device_id, *network]) if r] if number else []
        heard = [f["heardAt"] for f in bridges + reports if f["heardAt"]] + ([said["at"]] if said else [])
        heard_at = max(heard, default=None)
        silent_at, hears = self._silence({entity_id: number}, entity_id, store, now)
        judges = f"{self.prefix.get(device_id)}_fastcon_lamp_report" in self.services
        if hears and any(r["verdict"] == "no_answer" for r in reports):
            reports, judges = [r for r in reports if r["verdict"] != "no_answer"], False       # what is left to compare is compared here
        question = asking.get(entity_id)
        area, own_area = self.area(entity_id)
        status = self._status(shown, shown_at, asked, said, heard_at, silent_at, question, now,
                              self._verdict([r for r in reports if r["at"] >= (asked["at"] if asked else 0)]), judges, listens=entity_id in self.bluetooth)
        return {
            "id": entity_id, "name": self.lamp_name(entity_id), "number": number, "kind": kind,
            "bridge": self.bridge_name(device_id), "device": device_id, "bluetooth": entity_id in self.bluetooth,
            "network": bluetooth_lamp(self.bluetooth[entity_id])[0] if entity_id in self.bluetooth else None, "area": self.areas.get(area),
            "areaId": area, "areaOwn": own_area, "typedNumber": store["numbers"].get(entity_id), "typedKind": store["kinds"].get(entity_id),
            "toldNumber": self.reported_number(entity_id, store), "toldKind": ("group" if told["group"] else "lamp") if told else None,
            "members": self.members(entity_id, store), "effectBy": self.effect_way(entity_id, store),
            "effects": [{"name": n} for n in self.own_effects(entity_id) if n not in effects.NO_EFFECT],
            "effect": self.effect_now(entity_id, running or {}),
            "reach": self._reach(device_id, state), "modes": self.modes(entity_id),
            "shown": shown, "shownAt": shown_at, "asked": asked, "askedHolds": self._holds(asked, shown, shown_at, status, said), "said": said,
            "status": status,
            "silentAt": silent_at, "missed": self._missed({entity_id: number}, store), "heardAt": heard_at, "rssi": max((b["signal"] for b in bridges if b["signal"] is not None), default=None),
            "signals": bridges, "about": self._about(network, number, store), "askProblem": self.ask_problem(entity_id, store),
        }

    # -- one lamp at several bridges -----------------------------------------------------------------------------------

    def entry(self, lead, store, asking, now, running=None):
        """A lamp as the page shows it: the light itself, or for several lights that are one lamp all that is known through any of them."""
        lamp, ways, running = self.lamp_view(lead, store, asking, now, running), self.ways(lead), running or {}
        if lamp["members"]:
            members = [{**m, "id": self.leader(m["id"])} if m["id"] else m for m in lamp["members"]]
            lamp["members"] = [{**m, "name": self.lamp_name(m["id"])} if m["id"] else m for m in members]
        lamp.update(ways=[], used=lead, pinned=None, shownBy="light", notSame=[
            {"lamps": [{"id": i, "name": self.lamp_name(i), "bridge": self.bridge_name(self.lamps[i]["device_id"])} for i in sorted(set(others), key=lambda i: self.twins.place.get(i, 0))],
             "pairs": [list(p) for p in pairs]} for others, pairs in (self.twins.told_apart(lead) if self.twins else ())])
        lamp["sender"] = sender.view(self, lead, store)
        return {**lamp, **self._merged(lead, lamp, ways, store, asking, now, running)} if len(ways) > 1 else lamp

    def _merged(self, lead, lamp, ways, store, asking, now, running):
        views = {w: lamp if w == lead else self.lamp_view(w, store, asking, now, running) for w in ways}
        device, number = {w: self.lamps[w]["device_id"] for w in ways}, {w: views[w]["number"] for w in ways}
        used, newest = self.way(lead), self.newest(lead, store)
        signals = {w: self._signal(device[w], number[w], store) if number[w] else None for w in ways}
        said = {w: store["replies"][w] for w in ways if w in store["replies"]}
        heard = {w: max((t for t in ((signals[w] or {}).get("heardAt"), said[w]["at"] if w in said else None) if t), default=None) for w in ways}
        last = max(said, key=lambda w: said[w]["at"], default=None)
        answer = said.get(last)
        commanded = max((w for w in ways if w in store["asked"]), key=lambda w: store["asked"][w]["at"], default=None)
        asked, judge = store["asked"].get(commanded), commanded or newest
        shown, state = self.look(newest), self.states.get(newest)
        shown_at = millis(state.get("last_updated")) if state else None
        # A light needs a moment to show a command. Another light of the lamp was not told anything, so what it shows by then is something newer.
        settle = SETTLE_MS if newest == judge else 0
        # Only the bridge that sent the command can say whether the lamp did it: the others compare its answer with their own, older command.
        report = store["reports"].get(f"{device[judge]}/{number[judge]}")
        report = report if report and report["at"] >= (asked["at"] if asked else 0) else None
        silent_at, hears = self._silence(number, used, store, now)
        judges = f"{self.prefix.get(device[judge])}_fastcon_lamp_report" in self.services
        if hears and report and report["verdict"] == "no_answer":
            report, judges = None, False
        if answer and last != judge and answer["at"] > ((report["heardAt"] or report["at"]) if report else 0):
            report, judges = None, False         # a newer answer, at another bridge: compared here
        if report and not settle and shown and asked and (shown_at or 0) > (report["heardAt"] or report["at"]) and same_look(asked, shown) is False:
            report = None                        # the lamp was changed after that answer
        heard_at = max((t for t in heard.values() if t), default=None)
        status = self._status(shown, shown_at, asked, answer, heard_at, silent_at, max((asking[w] for w in ways if w in asking), default=None), now, report, judges, settle,
                              listens=any(w in asking and w in self.bluetooth for w in ways))
        holds = self._holds(asked, shown, shown_at, status, answer, settle)
        shown_by, changed = "light", max(self.changed_at(newest) or shown_at or 0, (store["asked"].get(newest) or {"at": 0})["at"])
        if answer and answer["at"] > changed and not (shown and same_look(shown, answer) is not False):
            shown, shown_at, shown_by = {k: answer[k] if answer[k] is not None else (shown or {}).get(k) if answer["on"] else None for k in ("on", "brightness", "color")}, answer["at"], "lamp"
        started = next((w for w in ways if w in running), None)
        effect = self.effect_now(started or newest, running)
        if started and effect and "changed" in effect:
            effect["changed"] = bool(self.look(newest) and running[started]["look"] and same_look(running[started]["look"], self.look(newest)) is False
                                     and (self.changed_at(newest) or 0) > running[started]["at"] + SETTLE_MS)
        can = next((w for w in [used, *ways] if views[w]["effectBy"] and views[w]["reach"] == "ok"), used)
        about = max((views[w]["about"] for w in ways), key=lambda a: (a["type"] is not None, a["at"] or 0))
        return {
            "number": next((number[w] for w in ways if number[w]), None), "bridge": self.bridge_name(device[used]),
            "network": next((views[w]["network"] for w in ways if views[w]["network"]), None), "reach": views[used]["reach"],
            "modes": views[used]["modes"] if views[used]["modes"]["known"] else next((v["modes"] for v in views.values() if v["modes"]["known"]), lamp["modes"]),
            "effectBy": views[can]["effectBy"], "effects": views[can]["effects"], "effect": effect,
            "shown": shown, "shownAt": shown_at, "shownBy": shown_by, "asked": asked, "askedHolds": holds, "said": answer, "status": status, "silentAt": silent_at, "missed": self._missed(number, store), "heardAt": heard_at,
            "rssi": signals[used] and signals[used]["signal"], "about": about, "askProblem": None if any(v["askProblem"] is None for v in views.values()) else lamp["askProblem"],
            "signals": [s for w in ways for s in views[w]["signals"] if s["device"] not in device.values()] if any(number.values()) else [],
            "used": used, "pinned": max((w for w in ways if w in store["pins"]), key=store["pins"].get, default=None),
            "ways": [{"id": w, "name": views[w]["name"], "bridge": self.bridge_name(device[w]), "device": device[w], "bluetooth": w in self.bluetooth, "number": number[w], "reach": views[w]["reach"],
                      **{k: views[w][k] for k in ("kind", "typedNumber", "toldNumber", "typedKind", "toldKind", "area", "areaId", "areaOwn")},
                      "why": self.twins.why.get(w), "shown": views[w]["shown"], "shownAt": views[w]["shownAt"], "heardAt": heard[w],
                      **{k: (signals[w] or {}).get(k) for k in ("rssi", "signal", "best", "queries", "answered", "verdict")}} for w in ways]}

    def questions(self, store):
        """Lamps that are perhaps the same one: only the user can tell."""
        def light(i):
            area = self.area(i)[0]
            return {"id": i, "lamp": self.leader(i), "name": self.lamp_name(i), "number": self.number(i, store), "bridge": self.bridge_name(self.lamps[i]["device_id"]), "area": self.areas.get(area)}
        return [{"lights": [light(a), light(b)], "why": why} for a, b, why in self.twins.questions()] if self.twins else []

    def reachable(self, entity_id):
        return entity_id in self.lamps and self._reach(self.lamps[entity_id]["device_id"], self.states.get(entity_id)) == "ok"

    def _reach(self, device_id, state):
        """Whether Home Assistant can send to the light: "ok", "offline", "nokey" (the bridge), "unavailable" or "missing" (this light only)."""
        if self.online(device_id) is False:
            return "offline"
        if self.no_key(device_id):
            return "nokey"
        return "missing" if not state else "unavailable" if state["state"] == "unavailable" else "ok"

    def _blank_lamp(self, entity_id):
        """What is left to say about a lamp whose data cannot be read."""
        return {
            "id": entity_id, "name": entity_id, "number": None, "kind": None, "bridge": "", "device": None, "bluetooth": False, "network": None, "area": None, "reach": "missing",
            "areaId": None, "areaOwn": False, "typedNumber": None, "typedKind": None, "toldNumber": None, "toldKind": None, "members": None,
            "effectBy": None, "effects": [], "effect": None, "askedHolds": False, "ways": [], "used": entity_id, "pinned": None, "shownBy": "light", "notSame": [],
            "modes": {"known": False, "brightness": False, "color": False, "white": False, "warm": None, "mixedWhite": False},
            "shown": None, "shownAt": None, "asked": None, "said": None, "status": "unknown", "silentAt": None, "missed": None, "heardAt": None,
            "rssi": None, "signals": [], "askProblem": "number", "sender": None, "removal": None,
            "about": {"type": None, "typeText": None, "version": None, "caps": None, "group": None, "at": None}}

    def _signal(self, device_id, number, store):
        """What one bridge knows of a lamp: from its counts, and from its reports, which newer firmware sends."""
        stats = store["stats"].get(f"{device_id}/{number}") or {}
        report = store["reports"].get(f"{device_id}/{number}") or {}
        passed_on = store["reports"].get(f"{self.partner(device_id)}/{number}") or {}      # the other end tells what this one heard
        heard = [r for r in (report if report.get("by") == "this" else {}, passed_on if passed_on.get("by") == "other" else {}) if r]
        signals = [(r["at"], r["signal"]) for r in heard if r["signal"] is not None]
        if stats.get("rssi"):
            signals.append((stats["at"], stats["rssi"][1]))
        return {"bridge": self.bridge_name(device_id), "device": device_id, "rssi": stats.get("rssi"), "signal": max(signals)[1] if signals else None,
                "best": max((r["best"] for r in heard if r["best"] is not None), default=None),
                "heardAt": max((f["heardAt"] for f in [stats, *heard] if f.get("heardAt")), default=None),
                "queries": stats.get("queries", report.get("questions")), "answered": stats.get("answered", report.get("answers")),
                "rate": stats.get("rate"), "verdict": report.get("verdict"), "at": max(stats.get("at") or 0, report.get("at") or 0) or None}

    @staticmethod
    def _unanswered(device_id, number, store, heard_at):
        """When a bridge last counted a question of its own to this lamp without an answer, or None. It counts only those after which it listened.
        heard_at: when it last heard the lamp."""
        since, at = (store["stats"].get(f"{device_id}/{number}") or {}).get("silent") or (0, None)
        return at if (heard_at or 0) < since else None

    def _missed(self, lights, store):
        """How many questions in a row got no answer, by the counts of all bridges of this lamp. None: not known, or a bridge says by itself that the lamp is silent."""
        total = 0
        for bridge, number in {(b, n) for i, n in lights.items() if n for b in self.network(self.lamps[i]["device_id"])}:
            missed = (store["stats"].get(f"{bridge}/{number}") or {}).get("missed", 0)
            if missed is None or (store["reports"].get(f"{bridge}/{number}") or {}).get("verdict") == "no_answer":
                return None
            total += missed
        silent = {name for i in lights for b in self.network(self.lamps[i]["device_id"]) for name in self.silent_names(b)[0]}
        return None if silent & {name for i, n in lights.items() for name in (self._own_name(i), f"light {n}")} else total

    def _own_name(self, entity_id):
        """The light's name in the firmware. One without a name of its own has that of its device."""
        light = self.entity(entity_id)
        return light.get("original_name") or (light.get("sub_device") or self.bridges.get(light["device_id"]) or {}).get("name")

    @staticmethod
    def _verdict(reports):
        """What counts if two bridges know the lamp. Of two that heard an answer: the newer one. One that heard none counts only if it asked
        much later: after one question to both, the bridge that is too far away says so last. Else the lamp's own bridge, which comes first."""
        heard = max((r for r in reports if r["verdict"] in ("confirmed", "different")), key=lambda r: r["heardAt"] or r["at"], default=None)
        quiet = max((r for r in reports if r["verdict"] == "no_answer"), key=lambda r: r["at"], default=None)
        if heard and quiet and quiet["at"] > heard["at"] + ASK_WINDOW_MS:
            return quiet
        return heard or next((r for r in reports if r["verdict"] == "asking"), None) or quiet or (reports[0] if reports else None)

    def _about(self, network, number, store):
        about = {"type": None, "typeText": None, "version": None, "caps": None, "group": None, "at": None}
        if not number:
            return about
        for bridge in network:
            info = store["info"].get(f"{bridge}/{number}")
            if info and (about["at"] or 0) < info["at"]:
                about.update({k: v for k, v in info.items() if v is not None})
        if not about["type"]:
            about["type"] = next((t[number] for t in map(self.pairing_types, network) if number in t), None)
        about["typeText"] = TYPE_TEXT.get(about["type"])
        return about

    @staticmethod
    def _holds(asked, shown, shown_at, status, said, settle=SETTLE_MS):
        """Whether what is said about the lamp is about what was asked for on the page. If not, "confirmed" and "different" are about what the bridge expects:
        nothing was asked, or something else came since. That can also be more of the same, a color for a lamp that was only turned on. So the lamp
        differs from what was asked for only if its own answer since says so: one that is on in another color still does what "on" asked for."""
        if not asked or not shown:
            return False
        fresh = (shown_at or 0) <= asked["at"] + settle           # nothing changed since the request
        if not fresh and same_look(asked, shown) is False:
            return False
        return status != "different" or bool(said and said["at"] >= (asked["at"] if fresh else shown_at) and same_look(asked, said) is False)

    @staticmethod
    def _status(shown, shown_at, asked, said, heard_at, silent_at, question, now, report=None, judges=False, settle=SETTLE_MS, listens=False):
        """What is known about the state on the page. The words for it are in web/text.js.

        silent_at: when a bridge last said that it listened and heard nothing. Without that, silence says nothing about the lamp: most bridges ask
        and do not listen. listens: the add-on's own Bluetooth asked, and that always listens.
        judges: the bridge compares answers with commands itself (report). It knows more than we do, so then nothing is compared here.
        settle: how long the shown state may be the one from before."""
        if question and now - question < ASK_WINDOW_MS and (heard_at or 0) < question:
            return "asking"
        # Somebody else changed the lamp after our command or after the lamp's answer: those no longer count.
        def current(fact):
            return fact and shown and (same_look(fact, shown) is not False or (shown_at or 0) <= fact["at"] + settle)
        asked, answer = asked if current(asked) else None, said if current(said) else None
        if report and shown and (shown_at or 0) <= report["at"] + settle and report["at"] >= (asked["at"] if asked else 0):
            if report["verdict"] in ("confirmed", "different") or report["verdict"] == "asking" and now - report["at"] < ASK_WINDOW_MS:
                return report["verdict"]
            # The bridge has started again since it last heard the lamp, and nothing was sent to it: what is shown is from before.
            if report["verdict"] == "unknown" and report.get("known") is False and (heard_at or 0) <= report["at"]:
                return "not_heard"
            if report["verdict"] == "no_answer":
                silent_at = max(silent_at or 0, report["at"])
        elif not judges and asked and answer and answer["at"] >= asked["at"] and (same := same_look(asked, answer)) is not None:
            return "confirmed" if same else "different"
        if question and (heard_at or 0) >= question:
            return "reported" if answer else "answered"
        since = max(asked["at"] if asked else 0, (heard_at or 0) + 1)
        if max(silent_at or 0, listens and question or 0) >= since:
            return "no_answer"
        if (question or 0) >= since:
            return "unheard"
        if asked:
            return "sent"
        if answer:
            return "reported"
        return "unconfirmed" if shown else "unknown"

    # -- shows ---------------------------------------------------------------------------------------------------------

    def _own_script(self, entity_id):
        """The show key of a configured script ("breathing", "roll_call", "stop"), or None."""
        if not self.show_prefix or not entity_id.startswith(f"script.{self.show_prefix}_"):
            return None
        rest = entity_id.removeprefix(f"script.{self.show_prefix}_")
        if rest == "roll_call":
            return "roll_call"
        if rest == "disco_show":
            return "main"
        found = re.fullmatch(r"show_([a-z0-9_]+)", rest)
        return found[1] if found else None

    def stop_script(self):
        script = f"script.{self.show_prefix}_show_stop"
        return script if self.show_prefix and self._usable(script) and not self._empty() else None

    def _empty(self):
        """There are bridges, and the user has added none: then the scripts that play shows on them are not for this page either."""
        return bool(self.found) and not self.bridges

    def _usable(self, script):
        return script in self.states and self.states[script]["state"] not in ("unavailable", "unknown")

    def show_scripts(self):
        """script entity -> show key, without the one that stops."""
        found = {i: self._own_script(i) for i in self.states if not self._empty()}
        return {i: key for i, key in found.items() if key not in (None, "stop")}

    def show_bridge(self):
        """Prefix of a bridge that can play shows itself."""
        return next((p for p in sorted(self.prefix.values()) if f"{p}_lamp_show_pick" in self.services), None)

    def stop_actions(self):
        """[(bridge, action, its data)] that end what bridges play by themselves: their older shows, and the light shows of packages/light_shows.yaml."""
        return [(b, f"{p}_{action}", dict(data)) for b, p in sorted(self.prefix.items(), key=lambda item: item[1])
                for action, data in (("lamp_show_stop", {"hold_s": 0}), ("light_show_stop", {})) if f"{p}_{action}" in self.services]

    def shows(self):
        """Scripts if there are any (they bring the lamps back afterwards), else the shows in the bridge."""
        found = []
        for entity_id, key in self.show_scripts().items():
            state = self.states[entity_id]
            title = text_or_none(state["attributes"].get("friendly_name")) or entity_id
            known = self.script_texts.get(entity_id.removeprefix("script."))
            text = text_or_none(known.get("description"), 300) if isinstance(known, dict) else None
            started, ended = millis(state["attributes"].get("last_triggered")), millis(state.get("last_changed"))
            run = (ended - started) / 1000 if state["state"] == "off" and started and ended else None
            found.append({
                "id": entity_id, "key": key, "script": entity_id, "text": text,
                "name": title, "usable": self._usable(entity_id),
                "playing": state["state"] == "on", "startedAt": started if state["state"] == "on" else None,
                "lastRun": round(run) if run and 3 <= run <= MAX_RUN_S else None,
            })
        order = list(SHOWS)
        if found:
            return sorted(found, key=lambda s: (order.index(s["key"]) if s["key"] in order else 99, s["name"].lower()))
        if not self.show_bridge():
            return []
        return [{"id": f"pick:{key}", "key": key, "script": None, "text": None, "name": name, "usable": True,
                 "playing": None, "startedAt": None, "lastRun": None} for key, (_, name) in SHOWS.items()]

    # -- all of it -----------------------------------------------------------------------------------------------------

    def order(self, store):
        """Every single lamp once: the saved order first, new lamps after it by name."""
        lamps = [i for i in self.lamps if self.kind(i, store) != "group" and self.leader(i) == i]
        saved = [i for i in dict.fromkeys(map(self.leader, store["order"])) if i in lamps]
        return saved + sorted((i for i in lamps if i not in saved), key=lambda i: self.lamp_name(i).lower())

    def view(self, store, asking, now, running=None):
        self.oldest = {}
        try:
            return self._view(store, asking, now, running)
        finally:
            self.oldest = None

    def _view(self, store, asking, now, running):
        lamps = [i for i in self.lamps if self.leader(i) == i]
        return {
            "lamps": [self._safely(lambda i=i: self.entry(i, store, asking, now, running), self._blank_lamp, i) for i in lamps],
            "questions": self.questions(store), "severalBridges": len({l["device_id"] for l in self.lamps.values()}) > 1,
            "areas": sorted({self.areas[a] for a, _ in map(self.area, lamps) if a}),
            "allAreas": sorted(({"id": i, "name": name} for i, name in self.areas.items()), key=lambda a: a["name"].lower()),
            "reports": any(f"{p}_fastcon_lamp_report" in self.services for p in self.prefix.values()),
            "presets": effects.presets(), "speedMax": effects.SPEED_MAX,
            "canStop": bool(self.stop_script() or self.stop_actions() or self.show_scripts()),
            "order": self.order(store), "orderSaved": bool(store["order"]),
            "bridges": [self._safely(lambda b=b: self.bridge_view(b), self._blank_bridge, b) for b in self.bridges],
            "found": self.found_view(),
        }

    @staticmethod
    def _safely(make, blank, name):
        """One odd value may cost one lamp its data, never the whole page."""
        try:
            return make()
        except (TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError) as err:
            LOG.warning("data of one lamp or bridge cannot be read: %s", type(err).__name__)
            return blank(name)

    @classmethod
    def _blank_bridge(cls, device_id):
        return {"id": device_id, "name": "Bridge", "online": None, "reportAt": None, "model": None, "esphome": None, "built": None,
                "firmware": cls.firmware(), "wifi": None, "link": None, "lamps": 0, "actions": None, "bluetooth": False, "noKey": False, "freeActions": [], "sameName": False,
                "named": None, "original": "Bridge", "area": None, "areaId": None, "restart": False}
