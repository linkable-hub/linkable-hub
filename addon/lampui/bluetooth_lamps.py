# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Lamps the add-on reaches by itself: lights in Home Assistant (MQTT discovery) on one side, bluetooth.Radio on the other.

Only the option `bluetooth` starts this. Which lamps there are and their mesh keys come from `source`, a function that returns a list of
Lamp, or None while it cannot tell. The key goes to the radio and nowhere else: not to MQTT, not into the log.
"""
import asyncio
import json
import logging
import re
import ssl
from dataclasses import dataclass, field

import aiohttp
import aiomqtt

from . import version
from .bluetooth import State, frames
from .world import BLUETOOTH, TYPE_CLASSES, bluetooth_lamp, decode_state

LOG = logging.getLogger("lampui.bluetooth_lamps")
SERVICE = "http://supervisor/services/mqtt"
BASE = "linkable_hub/bluetooth"
STATUS = f"{BASE}/status"
DISCOVERY = "homeassistant/light"
NETWORK = re.compile(r"[a-z0-9]{1,32}")
LOOK_S = 15                  # how often to look for new lamps, and whether Bluetooth works
RETRY_S = 30
KELVIN = (2700, 6500)        # a name for the two ends: lamps do not tell their real color temperatures
TELLS_WARM_AND_COLD = {43050}                  # types whose reply gives the mix of both whites; found by Zoft123 on real lamps
MAX_COMMAND = 4096
COLORS = {"rgb", "white", "kelvin"}
MODES = {"Color and white": ["rgb", "white"], "Color": ["rgb"], "Color, cold and warm white": ["rgb", "color_temp"],
         "White, cold to warm": ["color_temp"], "White, one tone": ["brightness"]}


@dataclass(frozen=True)
class Lamp:
    network: str                         # a name for the mesh in IDs, a-z and 0-9. Never made from the key.
    key: bytes = field(repr=False)
    number: int                          # 1 to 254
    name: str
    type: int | None = None              # device type, if known (docs/protocols/fastcon.md); else taken for a color-and-white lamp
    network_name: str = "Bluetooth"

    @property
    def id(self):
        return f"{BLUETOOTH}_{self.network}_{self.number}"

    @property
    def topic(self):
        return f"{BASE}/{self.network}/{self.number}"

    @property
    def modes(self):
        return next((MODES[text] for text, types in TYPE_CLASSES.items() if self.type in types), MODES["Color and white"])

    def fits(self):
        return bool(NETWORK.fullmatch(self.network)) and type(self.key) is bytes and len(self.key) == 4 \
            and type(self.number) is int and 1 <= self.number <= 254


def saved_lamps(networks):
    """The source for the add-on: the lamps of all saved networks (networks.Networks) that have a key. Lamps off the list are not among them."""
    if networks.locked:                  # the file cannot be read, and that must not take the lights away
        return None
    return [Lamp(n.id, n.key_of(l.number), l.number, l.name, l.type, n.name) for n in networks.all() if n.key for l in n.lamps]


def discovery(lamp):
    """What Home Assistant is told about a lamp."""
    config = {
        "name": lamp.name, "unique_id": lamp.id, "schema": "json", "command_topic": f"{lamp.topic}/set", "state_topic": f"{lamp.topic}/state",
        "availability_topic": STATUS, "brightness": True, "supported_color_modes": lamp.modes, "qos": 1,
        "device": {"identifiers": [f"{BLUETOOTH}_{lamp.network}"], "name": f"LinkaBLE Hub {lamp.network_name}", "manufacturer": "LinkaBLE Hub",
                   "model": "FastCon lamps, over this computer's Bluetooth", "sw_version": version()},
        "origin": {"name": "LinkaBLE Hub", "sw_version": version()}}
    if "color_temp" in lamp.modes:
        config.update(color_temp_kelvin=True, min_kelvin=KELVIN[0], max_kelvin=KELVIN[1])
    return config


# -- looks: what a lamp shows, as {"on", "brightness"?, "rgb"? | "white"? | "kelvin"?} ---------------------------------

def whole(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError
    return round(value)


def read_command(text, modes):
    """The change in a command of Home Assistant. Raises ValueError for anything odd."""
    data = json.loads(text)
    if type(data) is not dict or data.get("state") not in ("ON", "OFF"):
        raise ValueError
    if data["state"] == "OFF":
        return {"on": False}
    change = {"on": True}
    if data.get("brightness") is not None:
        change["brightness"] = max(1, whole(data["brightness"], 0, 255))
    if data.get("white") is not None and "white" in modes:           # its value is the brightness
        change.update(white=True, brightness=max(1, whole(data["white"], 0, 255)))
    elif data.get("color") is not None and "rgb" in modes:
        color = data["color"]
        if type(color) is not dict:
            raise ValueError
        change["rgb"] = tuple(whole(color.get(c), 0, 255) for c in "rgb")
    elif data.get("color_temp") is not None and "color_temp" in modes:
        change["kelvin"] = min(KELVIN[1], max(KELVIN[0], whole(data["color_temp"], 1, 100000)))
    return change


def merged(old, change, modes):
    """What the lamp shows after a change: what was not asked for stays."""
    look = {k: v for k, v in (old or {}).items() if k not in COLORS or not COLORS & set(change)} | change
    if look["on"] and "brightness" in look and not COLORS & set(look):       # a brightness needs some color: white, if nobody knows better
        look.update({"white": True} if "white" in modes else {"kelvin": sum(KELVIN) // 2} if "color_temp" in modes
                    else {"rgb": (85, 85, 85)} if "rgb" in modes else {})
    return look


def warmth(kelvin):
    return (KELVIN[1] - kelvin) / (KELVIN[1] - KELVIN[0])


def state_of(look, modes):
    """For the radio."""
    if not look["on"]:
        return State(False)
    level = look.get("brightness") or 255
    if modes == ["brightness"]:
        return State(True, level, one_tone=True)
    if "kelvin" in look:
        return State(True, level, warm=warmth(look["kelvin"]))
    if "rgb" in look:
        return State(True, level, rgb=tuple(look["rgb"]))
    if "white" in look:
        return State(True, level, white=True)
    return State(True)                                               # the lamp comes back as it was


def told(look):
    """For Home Assistant."""
    if not look["on"]:
        return {"state": "OFF"}
    said = {"state": "ON"}
    if "brightness" in look:
        said["brightness"] = look["brightness"]
    if "rgb" in look:
        said.update(color_mode="rgb", color=dict(zip("rgb", look["rgb"])))
    elif "white" in look:
        said["color_mode"] = "white"
    elif "kelvin" in look:
        said.update(color_mode="color_temp", color_temp=look["kelvin"])
    return said


def heard(reply, lamp, old=None):
    """The look in a lamp's reply. Its layout is known for color-and-white lamps and, thanks to Zoft123, for type 43050; others keep the
    color we asked for. old: the look we asked for. Lamps count in coarser steps, so its numbers stay if they are the same step."""
    old = old or {}
    said = decode_state(reply.data.hex())
    if not said["on"]:
        return {"on": False}
    level = old.get("brightness")
    same = level and frames.light_steps(State(True, level, one_tone=True))[0][0] & 0x7F == reply.data[0]
    look = {"on": True, "brightness": level if same else said["brightness"]}
    warm, cold = reply.data[4:]
    rgb = (said["color"] or {}).get("rgb")
    if "white" in lamp.modes or lamp.type in TELLS_WARM_AND_COLD and rgb:
        look.update({"rgb": tuple(rgb)} if rgb else {"white": True})
    elif lamp.type in TELLS_WARM_AND_COLD and warm + cold:
        asked = old.get("kelvin")
        same = asked and frames.light_steps(State(True, warm=warmth(asked)))[1][4:] == reply.data[4:]
        look["kelvin"] = asked if same else round(KELVIN[0] + (KELVIN[1] - KELVIN[0]) * cold / (warm + cold))
    return look


# -- the bridge between the two ----------------------------------------------------------------------------------------

class BluetoothLamps:
    def __init__(self, radio, token, source=lambda: None, on_reply=lambda unique_id, reply: None):
        """on_reply(unique ID of the light, reply): for the page."""
        self.radio, self.source, self.on_reply, self._token = radio, source, on_reply, token
        self.lamps = {}                  # unique ID -> Lamp
        self.looks = {}                  # unique ID -> look
        self._client = None
        self._told = {}                  # topic -> what was published there last
        self._trouble = None
        self._jobs = set()

    def start(self):
        self.radio.listen(self._on_reply)
        self._job(self._run())

    async def stop(self):
        client, self._client = self._client, None
        if client:                       # MQTT's last will is only for a connection that breaks
            try:
                await asyncio.wait_for(client.publish(STATUS, "offline", qos=1, retain=True), 1)
            except (aiomqtt.MqttError, asyncio.TimeoutError):
                pass
        for job in list(self._jobs):
            job.cancel()
        await asyncio.gather(*self._jobs, return_exceptions=True)
        await self.radio.stop()

    def _job(self, work):
        job = asyncio.get_running_loop().create_task(work)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    def ask(self, unique_ids):
        """Asks these lamps for their state. Returns those it is sent for; answers come through on_reply."""
        known, by_key = [i for i in unique_ids if i in self.lamps], {}
        for i in known:
            by_key.setdefault(self.lamps[i].key, []).append(self.lamps[i].number)
        for key, numbers in by_key.items():
            self._job(self.radio.ask(key, numbers))
        return known

    # -- MQTT ----------------------------------------------------------------------------------------------------------

    async def _run(self):
        while True:
            try:
                broker = await self._broker()
                async with aiomqtt.Client(broker["host"], broker["port"], username=broker.get("username"), password=broker.get("password"),
                                          tls_context=ssl.create_default_context() if broker.get("ssl") else None,
                                          will=aiomqtt.Will(STATUS, "offline", qos=1, retain=True)) as client:
                    self._say(None)
                    await self._session(client)
            except (aiomqtt.MqttError, aiohttp.ClientError, asyncio.TimeoutError, OSError):
                self._say("no connection to the MQTT broker")
            except LookupError:
                self._say("Home Assistant has no MQTT broker for add-ons. The lamps need one, for example the add-on Mosquitto broker")
            except Exception as err:     # its text might tell too much
                self._say(f"the MQTT side stumbled: {type(err).__name__}")
            finally:
                self._client, self._told = None, {}
            await asyncio.sleep(RETRY_S)

    def _say(self, trouble):
        if trouble and trouble != self._trouble:
            LOG.warning("%s; trying again every %d s", trouble, RETRY_S)
        self._trouble = trouble

    async def _broker(self):
        """Address and password of the broker, from the Supervisor. LookupError: there is none."""
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
            async with session.get(SERVICE, headers={"Authorization": f"Bearer {self._token}"}) as answer:
                if answer.status != 200:
                    raise LookupError
                data = (await answer.json()).get("data")
        if not isinstance(data, dict) or not isinstance(data.get("host"), str) or type(data.get("port")) is not int:
            raise LookupError
        return data

    async def _session(self, client):
        self._client = client
        await client.subscribe([(f"{BASE}/+/+/set", 1), (f"{BASE}/+/+/state", 0), (f"{DISCOVERY}/+/config", 0)])
        await self._look()
        looking = asyncio.ensure_future(self._look_now_and_then())
        looking.add_done_callback(lambda _: None)
        try:
            messages = asyncio.ensure_future(self._read(client))
            done, _ = await asyncio.wait((looking, messages), return_when=asyncio.FIRST_COMPLETED)
            for job in done:
                job.result()
        finally:
            looking.cancel(), messages.cancel()
            await asyncio.gather(looking, messages, return_exceptions=True)

    async def _read(self, client):
        async for message in client.messages:
            await self._on_message(str(message.topic), message.payload, message.retain)

    async def _look_now_and_then(self):
        while True:
            await asyncio.sleep(LOOK_S)
            await self._look()

    async def _look(self):
        """Tells Home Assistant about new and gone lamps, and whether Bluetooth works."""
        lamps = self.source()
        if lamps is not None:
            now = {lamp.id: lamp for lamp in lamps if lamp.fits()}
            for lamp in self.lamps.values():
                if lamp.id not in now:
                    await self._remove(lamp.id)
            self.lamps = now
            for lamp in now.values():
                self.radio.know(lamp.key)
                await self._publish(f"{DISCOVERY}/{lamp.id}/config", json.dumps(discovery(lamp)))
        for unique_id, look in list(self.looks.items()):                 # what changed while the broker was away
            if unique_id in self.lamps:
                await self._publish(f"{self.lamps[unique_id].topic}/state", json.dumps(told(look)))
        works = await self.radio.available()
        await self._publish(STATUS, "online" if works else "offline")

    async def _remove(self, unique_id):
        network, number = bluetooth_lamp(unique_id)
        self.looks.pop(unique_id, None)
        for topic in (f"{DISCOVERY}/{unique_id}/config", f"{BASE}/{network}/{number}/state"):
            self._told.pop(topic, None)
            await self._client.publish(topic, b"", qos=1, retain=True)

    async def _publish(self, topic, text):
        if self._client and self._told.get(topic) != text:
            await self._client.publish(topic, text, qos=1, retain=True)
            self._told[topic] = text

    async def _on_message(self, topic, payload, retained):
        if topic.startswith(f"{DISCOVERY}/"):
            unique_id = topic.split("/")[2]
            # Left over from a lamp that went while the add-on was not running. Only if we know the lamps for sure.
            if retained and payload and bluetooth_lamp(unique_id) and self.source() is not None and unique_id not in self.lamps:
                await self._remove(unique_id)
            return
        _, _, network, number, what = topic.split("/")
        unique_id = f"{BLUETOOTH}_{network}_{number}"
        lamp = self.lamps.get(unique_id)
        if lamp is None or len(payload) > MAX_COMMAND:
            return
        try:
            change = read_command(payload, lamp.modes)
        except (ValueError, RecursionError):
            if payload:
                LOG.info("left out a message for a lamp that makes no sense")
            return
        if what == "state":
            if retained and unique_id not in self.looks:             # what it was before the add-on started: brings back the color
                self.looks[unique_id] = change
        elif not retained:                                           # an old command must not come true again after a restart
            look = self.looks[unique_id] = merged(self.looks.get(unique_id), change, lamp.modes)
            self.radio.send_light(lamp.key, lamp.number, state_of(look, lamp.modes))
            await self._publish(f"{lamp.topic}/state", json.dumps(told(look)))

    def _on_reply(self, reply):
        """What the lamp says is what Home Assistant shows."""
        lamp = next((i for i in self.lamps.values() if i.number == reply.number and i.key == reply.key), None)
        if lamp is None:
            return
        old = self.looks.get(lamp.id)
        look = self.looks[lamp.id] = merged(old, heard(reply, lamp, old), lamp.modes)
        self.on_reply(lamp.id, reply)
        self._job(self._tell(f"{lamp.topic}/state", json.dumps(told(look))))

    async def _tell(self, topic, text):
        try:
            await self._publish(topic, text)
        except aiomqtt.MqttError:
            pass                                                     # the connection broke; _run() sees it too
