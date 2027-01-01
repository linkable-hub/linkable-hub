# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Installs a firmware file on a bridge over Wi-Fi: which file fits, where the bridge is, and how it ended. ota.py talks to the bridge, image.py reads the file.

The file has the keys of the lamps and of the Wi-Fi in it, and it comes with the bridge's key or password. All of that is in memory only, one file
at a time, and goes as soon as it is not needed: not on the disk, not in the log, not in the support bundle, not in a message.
An install is in memory only, too. If the add-on ends in the middle, the connection ends with it, and the bridge keeps the firmware that it has.
"""
import asyncio
import ipaddress
import logging
import re
import secrets
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import image, order, ota, world
from .pairing import ACTIVE, Problem

LOG = logging.getLogger("lampui.install")
KEEP_S = 900                 # a file that was read and not installed
ACTIVE_STATES = ("connecting", "sending", "restarting")
NAMES = re.compile(r"(?=.{1,253}\Z)[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,62})(?:\.[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,62}))*\.?")
# Home networks only. Everything else, also this computer and the network between Home Assistant and its add-ons, is never contacted.
HOME = [ipaddress.ip_network((first, bits)) for first, bits in ((10 << 24, 8), (172 << 24 | 16 << 16, 12), (192 << 24 | 168 << 16, 16), (0xFC << 120, 7))]
OWN = [ipaddress.ip_network((172 << 24 | 30 << 16 | third << 8, 23)) for third in (32, 232)]
KEEPS = "Nothing was installed. The bridge keeps the firmware it has."


def may_contact(address):
    address = getattr(address, "ipv4_mapped", None) or address
    return any(address in n for n in HOME if n.version == address.version) and not any(address in n for n in OWN if n.version == address.version)


def split(text):
    """(host, port) of what the user typed."""
    text = text.strip()
    found = re.fullmatch(r"\[([0-9A-Fa-f:.]+)\](?::(\d{1,5}))?|([^:]+)(?::(\d{1,5}))?", text)
    host, port = (found[1] or found[3], int(found[2] or found[4] or ota.PORT)) if found else (text, ota.PORT)
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not NAMES.fullmatch(host):
            raise Problem("Type an IP address or a name, for example my-bridge.local.") from None
    if not 0 < port < 65536:
        raise Problem("The port is a number from 1 to 65535.")
    return host, port


@dataclass
class File:
    """What the user has chosen and not installed yet."""
    bridge: str
    about: image.About
    data: bytes = field(repr=False)
    ticket: str = field(default_factory=lambda: secrets.token_hex(16), repr=False)
    at: float = field(default_factory=time.monotonic)
    where: tuple | None = field(default=None, repr=False)          # the address and port that were checked


@dataclass
class Job:
    bridge: str
    name: str
    about: image.About
    before: tuple                    # what the bridge said about its firmware: (version, built)
    state: str = "connecting"        # then sending, restarting, and at the end installed, other, unsure, lost or failed
    percent: int = 0
    text: str | None = None          # why it failed
    number: str = field(default_factory=lambda: secrets.token_hex(4))
    secret: tuple = field(default=(), repr=False)                  # what must not get out while this runs


class Install:
    POLL_S, GRACE_S, AWAY_S, WATCH_S = 0.5, 60, 300, 1800         # Home Assistant may tell the new version later than that the bridge is back

    def __init__(self, hub):
        self.hub = hub
        self.file = self.job = None

    # -- what is possible ----------------------------------------------------------------------------------------------

    def active(self, bridge=None):
        return self.job is not None and self.job.state in ACTIVE_STATES and bridge in (None, self.job.bridge)

    def busy(self, bridge):
        """For everything else that wants to work with this bridge: why not now, or None."""
        return "New firmware is being installed on this bridge. Wait until that is done." if self.active(bridge) else None

    def check_show(self, show):
        """A script does not say which bridge it uses. While the file is on its way none may start; while the bridge is away it would only miss its part."""
        if show["bridge"] and self.active(show["bridge"]) or not show["bridge"] and self.active() and self.job.state != "restarting":
            raise Problem("New firmware is being installed on a bridge. Wait until that is done.")

    def problem(self, bridge):
        """Why nothing can be installed on this bridge right now, or None."""
        hub, there = self.hub, self.hub.there()
        if bridge not in there.bridges or there.own_radio(bridge):
            return "This bridge is not there any more. Look again."
        if self.active():
            return f"New firmware is being installed on {self.job.name}. Wait until that is done."
        changing = next((n for n in hub.networks.all() if n.change), None)
        if changing:
            return f"The key of {changing.name} is being changed. Finish that first."
        session = hub.pairing.session
        if session and session.state in ACTIVE or hub.networks.pending or hub.pairing.bridge_problem(bridge) == "busy":
            return "A lamp is being searched or paired. Finish that first."
        now = int(time.time() * 1000)
        if any(s["playing"] and s["bridge"] in (None, bridge) for s in hub.shows.view(now)) or any(hub.shows.runs.get((bridge, k)) and hub.shows._running(bridge, k, now) for k in ("light_show", "lamp_show")):
            return "A light show is running. Stop it first."
        return None

    def _check(self, bridge):
        if problem := self.problem(bridge):
            raise Problem(problem)

    # -- the bridge ----------------------------------------------------------------------------------------------------

    def _device(self, bridge):
        return self.hub.there().bridges[bridge]

    def _hardware(self, bridge):
        return {re.sub("[:-]", "", str(pair[1])).lower() for pair in self._device(bridge).get("connections") or () if isinstance(pair, (list, tuple)) and len(pair) == 2 and pair[0] == "mac"}

    def fits(self, bridge, node, said):
        """Whether `said` is what a bridge with the firmware for `node` is called. It may add the end of its hardware address (name_add_mac_suffix)."""
        plain = lambda name: name.replace("-", "_").lower()
        return plain(said) in {plain(node), *(f"{plain(node)}_{h[-6:]}" for h in self._hardware(bridge))}

    def says(self, bridge):
        """(version of LinkaBLE Hub, when the firmware was built) as Home Assistant has it now."""
        there = self.hub.there()
        software = re.search(r"\((.*)\)", str(self._device(bridge).get("sw_version") or ""))
        return there.firmware(there._sensor(bridge, world.FIRMWARE)[0])["version"], there._built(software[1] if software else None)

    def address(self, bridge):
        """Where the bridge most likely is, for the page to start with. ESPHome's integration keeps no address in the registry, except for a bridge with a web page."""
        there = self.hub.there()
        found = re.match(r"https?://(\[[0-9A-Fa-f:]+\]|[^/:\[\]]+)", str(self._device(bridge).get("configuration_url") or ""))
        if found:
            return found[1]
        for name in there.sensors[bridge]:
            if not re.search(r"\bIP\b", name or "", re.I) or re.search("dns|gateway|router|subnet|mask", name, re.I):
                continue
            value = str(there._sensor(bridge, name)[0] or "")
            try:
                if may_contact(ipaddress.ip_address(value)):
                    return value
            except ValueError:
                pass
        return f"{there.prefix[bridge].replace('_', '-')}.local" if bridge in there.prefix else ""

    def builder(self, bridge):
        """The page of ESPHome Device Builder in Home Assistant, if that one has this bridge: Home Assistant puts it into the registry then."""
        found = re.fullmatch(r"homeassistant://(app|hassio/ingress)/([a-z0-9_-]{1,64})", str(self._device(bridge).get("configuration_url") or ""))
        return found and f"/{found[1]}/{found[2]}"

    # -- the file ------------------------------------------------------------------------------------------------------

    def read(self, bridge, data):
        """Keeps the file if it is for this bridge. There is no way around that: the wrong firmware would take the bridge away from its lamps."""
        self.forget()
        self._check(bridge)
        try:
            about = image.read(data)
        except image.BadImage as err:
            raise Problem(str(err)) from None
        prefix = self.hub.there().prefix.get(bridge)
        if prefix and not self.fits(bridge, about.node, prefix):
            raise Problem(f"This file is for another bridge: {about.node}. This one is {prefix.replace('_', '-')}.")
        model = re.search(r"esp32-?(s2|s3|c2|c3|c5|c61|c6|h2|p4)(?![a-z0-9])", str(self._device(bridge).get("model") or ""), re.I)
        if model and f"ESP32-{model[1].upper()}" != about.chip:
            raise Problem(f"This file is for an {about.chip}, and this bridge is an ESP32-{model[1].upper()}.")
        self.file = File(bridge, about, data)
        asyncio.get_running_loop().call_later(KEEP_S, self._expire, self.file.ticket)
        return self.file

    def _expire(self, ticket):
        if self.file and self.file.ticket == ticket:
            self.file = None

    def forget(self):
        self.file = None

    def _file(self, ticket):
        if not self.file or type(ticket) is not str or not secrets.compare_digest(ticket.encode(), self.file.ticket.encode()):
            raise Problem("The file is not open any more. Choose it again.")
        return self.file

    async def check(self, ticket, address):
        """Finds the bridge. Returns whether the device there said itself that it is this bridge; if it says that it is another one, that is the end."""
        file = self._file(ticket)
        file.where = None
        self._check(file.bridge)
        host, port = split(address)
        where = await self._resolve(host, port), port
        sure = await self._is_it(file, where[0])
        self._file(ticket)
        self._check(file.bridge)
        file.where = where
        return sure

    async def _resolve(self, host, port):
        """One address that may be contacted. Looked up once: what is checked here is what gets the connection."""
        try:
            async with asyncio.timeout(10):
                found = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except (OSError, asyncio.TimeoutError, UnicodeError):
            raise Problem("No device with this name was found. Type the bridge's IP address. Your router lists it, and so does ESPHome.") from None
        addresses = [a for *_, (a, *_) in found]
        good = next((a for a in addresses if "%" not in a and self._may_contact(ipaddress.ip_address(a))), None)
        if good is None:
            raise Problem("This address is not in your home network. The add-on only sends firmware there.")
        return good

    _may_contact = staticmethod(may_contact)
    who = staticmethod(ota.who)
    upload = staticmethod(ota.upload)

    async def _is_it(self, file, address):
        """True: it said so. False: it did not answer, and Home Assistant's name for this bridge fits."""
        said = await self.who(address)
        if file.bridge not in self.hub.there().bridges:
            raise Problem("This bridge is not there any more. Look again.")
        if said is None:
            if file.bridge not in self.hub.there().prefix:
                raise Problem("The device at this address does not say which bridge it is. Check the address, and that the bridge is on.")
            return False
        name, hardware = said
        known = self._hardware(file.bridge)
        if not self.fits(file.bridge, file.about.node, name) or hardware and known and hardware not in known:
            raise Problem("There is another device at this address. Check the address.")
        return True

    def hidden(self):
        """What the support bundle must never have."""
        return [s for s in (*(self.job.secret if self.job else ()), *(self.file.where[:1] if self.file and self.file.where else ())) if s]

    # -- installing ----------------------------------------------------------------------------------------------------

    def start(self, ticket, secret):
        file = self._file(ticket)
        self._check(file.bridge)
        if not file.where:
            raise Problem("Check the address first.")
        self.forget()
        self.job = Job(file.bridge, self.hub.there().bridge_name(file.bridge), file.about, self.says(file.bridge), secret=(secret, file.where[0]))
        LOG.info("installing firmware on a bridge")
        task = asyncio.create_task(self._run(self.job, file, secret))
        self.hub.tasks.add(task)
        task.add_done_callback(self.hub.tasks.discard)
        return self.job.number

    def done(self):
        """The user has read how it ended."""
        if not self.active():
            self.job = None

    async def _run(self, job, file, secret):
        sent = False
        try:
            await self._is_it(file, file.where[0])              # again: another device may have the address by now
            job.state = "sending"

            def progress(part):
                job.percent = int(part * 100)
            await self.upload(*file.where, file.data, secret, progress)
            sent = True
        except (ota.OtaError, Problem) as err:
            sent = getattr(err, "sent", False)
            if not sent:
                self._end(job, "failed", f"{err} {KEEPS}" if getattr(err, "keeps", True) else str(err))
        except asyncio.CancelledError:
            self.job = None
            raise
        except Exception as err:
            LOG.error("the install ended: %s", type(err).__name__)
            self._end(job, "failed", "Something went wrong in the add-on. Look whether the bridge still works.")
        finally:
            file.data, secret = b"", None
            job.secret = ()
        if sent:
            job.state, job.percent = "restarting", 100
            await self._watch(job)

    def _end(self, job, state, text=None):
        if job.state != state:
            LOG.info("the install of firmware ended: %s", state)
        job.state, job.text = state, text

    async def _watch(self, job):
        """Until the bridge is back. Also after the page was told that it did not come back: that may still change."""
        start, away, back = time.monotonic(), False, None
        while (now := time.monotonic()) - start < self.WATCH_S and self.job is job:
            await asyncio.sleep(self.POLL_S)
            there = self.hub.world
            if there is None or job.bridge not in there.bridges:       # Home Assistant itself is away
                back = None
                continue
            online = there.online(job.bridge)
            if online is False:
                away, back = True, None
            elif online and back is None:
                back = now
            result = self._result(job, away) if online else None
            if result == "installed":
                self._end(job, result)
                return
            if result and now - back >= self.GRACE_S and (away or now - start >= 2 * self.GRACE_S):
                self._end(job, result)
                return
            if job.state == "restarting" and now - start >= self.AWAY_S and not online:
                self._end(job, "lost")

    def _result(self, job, away):
        """What the bridge's own words say: installed, other, or unsure if they can't tell. away: it was seen to go, so it has started again."""
        version, built = self.says(job.bridge)
        if job.about.built and built:
            same, before = built == job.about.built, job.before[1] == job.about.built
        elif job.about.version and version:
            same, before = version == job.about.version, job.before[0] == job.about.version
            if same and before:
                return "unsure"
        else:
            return "unsure"
        return "other" if not same else "installed" if away or not before else "unsure"

    # -- for the page --------------------------------------------------------------------------------------------------

    def view(self):
        job = self.job
        return job and {"id": job.number, "bridge": job.bridge, "name": job.name, "state": job.state, "percent": job.percent, "text": job.text, "before": job.before[0],
                        "active": self.active(), "file": self.told(job.bridge, job.about, job.before[0])}

    def told(self, bridge, about, now=None):
        """The file, for the page. older: than what runs there."""
        mine, theirs = order(about.version), order(now)
        return {"node": about.node, "version": about.version, "esphome": about.esphome, "chip": about.chip, "older": bool(mine and theirs and mine < theirs), "same": bool(mine and mine == theirs)}

    def bridges(self):
        """bridge -> where it is, and Device Builder's page."""
        there = self.hub.there()
        return {b: {"address": self.address(b), "builder": self.builder(b), "problem": self.problem(b)} for b in there.bridges if not there.own_radio(b)}


class PreviewInstall(Install):
    """For the preview: nothing is looked up or contacted. `plan` says how it goes: {"password": what it wants, "end": installed, other or lost}."""
    POLL_S, GRACE_S, AWAY_S, WATCH_S = 0.1, 1, 3, 60
    STEP_S = 0.1

    def __init__(self, hub, plan):
        super().__init__(hub)
        self.plan = plan

    async def _resolve(self, host, port):
        return host

    async def who(self, address):
        return None if "quiet" in address else ("another-device", None) if "other" in address else (self.file.about.node, None) if self.file else None

    async def _is_it(self, file, address):
        return True if self.active() else await super()._is_it(file, address)

    async def upload(self, address, port, data, secret, progress):
        await asyncio.sleep(3 * self.STEP_S)
        if self.plan.get("password", secret) != secret:
            raise ota.OtaError(ota.WRONG)
        for part in range(1, 41):
            await asyncio.sleep(self.STEP_S)
            progress(part / 40)
        self.hub._later(self._restart(self.job))

    async def _restart(self, job):
        there = self.hub.there()
        mine = [i for i in there._own_entities(job.bridge) if i in there.states]
        before = {i: there.states[i]["state"] for i in mine}
        for i in mine:
            self.hub._set(i, "unavailable")
        await asyncio.sleep(20 * self.STEP_S)
        end = self.plan.get("end", "installed")
        if end == "lost":
            return
        if end == "installed" and job.about.version:
            before[there.sensors[job.bridge].get(world.FIRMWARE)] = job.about.version
        if end == "installed" and job.about.built:
            there.bridges[job.bridge]["sw_version"] = f"{job.about.esphome} ({datetime.fromtimestamp(job.about.built / 1000, timezone.utc):%Y-%m-%d %H:%M:%S %z})"
        for i in mine:
            self.hub._set(i, before[i])
