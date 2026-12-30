# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Sends adverts and listens with this computer's Bluetooth adapter, through BlueZ on the system D-Bus.

It shares the adapter with Home Assistant. It registers an advert of its own for a moment and takes it back, and asks for a scan of its
own only when nobody scans. It never switches the adapter on or off, and changes none of its settings.

Which bytes BlueZ sends, checked in the sources of BlueZ 5.55 to 5.86 and Linux 6.12 and 6.18, not on the air:

- An advert of the type "broadcast" with only ManufacturerData is exactly `length ff f0 ff data`. BlueZ adds no name, no power and no
  Flags. (src/advertising.c, src/shared/ad.c. Flags could be asked for, but BlueZ writes them after the manufacturer data.)
- The kernel puts `02 01 04` (Flags) before it if the adapter has no classic Bluetooth, or has it switched off.
  (net/bluetooth/eir.c, eir_create_adv_data)

So the place of the frame depends on the adapter. D-Bus does not tell directly, but a device class other than 0 is only there with classic
Bluetooth. With class 0 both are possible, so every frame goes out twice, once for each place. Lamps ignore the wrong one: it is noise to
them. A 31-byte advert is never tried then, not even on request: with the kernel's Flags it would be 34 bytes, and neither old nor new
kernels are known to check that.
"""
import asyncio
import logging

from dbus_fast import BusType, Message, MessageType, PropertyAccess, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.errors import AuthError, DBusError, InvalidAddressError
from dbus_fast.service import ServiceInterface, dbus_property, method

from .frames import COMPANY, FRAME_LEN, Placement
from .radio import LinkError

LOG = logging.getLogger("lampui.bluetooth")
HOLD_S = 0.08                # one advert; the adapter sends the first packet at once and may repeat it only after 1.28 s
TURN_S = 2.0                 # other adverts take turns with ours: the kernel gives each 2 s
MOST_TURNS = 4               # wait for no more than these; with more of them an advert may not get its turn, but the queue goes on
INTERVALS_MS = ((30, 50), (100, 150))    # adapters before Bluetooth 5 refuse less than 100 ms
CALL_S = 10
BLUEZ, ROOT = "org.bluez", "/linkable_hub"
MONITOR = f"{ROOT}/monitor"
ADAPTER, ADVERTISER, MONITORS = (f"org.bluez.{i}" for i in ("Adapter1", "LEAdvertisingManager1", "AdvertisementMonitorManager1"))
DEVICE = "org.bluez.Device1"
PROPERTIES, OBJECTS = "org.freedesktop.DBus.Properties", "org.freedesktop.DBus.ObjectManager"


class _Advert(ServiceInterface):
    def __init__(self, data, interval):
        super().__init__("org.bluez.LEAdvertisement1")
        self._data, self._interval = data, interval

    @method()
    def Release(self):
        pass

    @dbus_property(PropertyAccess.READ)
    def Type(self) -> "s":                             # noqa: F821
        return "broadcast"

    @dbus_property(PropertyAccess.READ)
    def ManufacturerData(self) -> "a{qv}":             # noqa: F821,F722
        return {COMPANY: Variant("ay", self._data)}

    @dbus_property(PropertyAccess.READ)
    def MinInterval(self) -> "u":                      # noqa: F821
        return self._interval[0]

    @dbus_property(PropertyAccess.READ)
    def MaxInterval(self) -> "u":                      # noqa: F821
        return self._interval[1]


class _Monitor(ServiceInterface):
    """Asks BlueZ for a passive scan. It tells of devices whose manufacturer data starts with our company number."""

    def __init__(self):
        super().__init__("org.bluez.AdvertisementMonitor1")

    @method()
    def Release(self):
        pass

    @method()
    def Activate(self):
        pass

    @method()
    def DeviceFound(self, device: "o"):                # noqa: F821
        pass

    @method()
    def DeviceLost(self, device: "o"):                 # noqa: F821
        pass

    @dbus_property(PropertyAccess.READ)
    def Type(self) -> "s":                             # noqa: F821
        return "or_patterns"

    @dbus_property(PropertyAccess.READ)
    def Patterns(self) -> "a(yyay)":                   # noqa: F821,F722
        return [[0, 0xFF, COMPANY.to_bytes(2, "little")]]


class BlueZ:
    """The link of radio.Radio."""

    def __init__(self, adapter=None, placement=None, bus_address=None):
        """adapter: "hci0"; without it the first one that is on. placement: use only this one (for tests of an adapter)."""
        self.on_data = lambda data: None
        self._wanted, self._placement, self._address = adapter, placement, bus_address
        self._bus = None
        self._checking = asyncio.Lock()
        self._path = None                # of the adapter in use
        self._interfaces = {}            # its interfaces and their properties
        self._interval = 0               # which of INTERVALS_MS this adapter takes
        self._adverts = 0
        self._scan = None                # how we scan: "monitor", "discovery", "shared" (somebody else does) or None
        self._rules = {}                 # what the D-Bus sends us because of the adapter ("adapter") and the scan ("devices")
        self._stale = []                 # rules of these that are of no use any more, still to be taken back

    @property
    def adapter(self):
        return self._path.rpartition("/")[2] if self._path else None

    @property
    def placements(self):
        if self._placement:
            return (self._placement,)
        return (Placement.PADDED,) if self._property(ADAPTER, "Class") else (Placement.FLAGS, Placement.BARE)

    def _property(self, interface, name):
        value = self._interfaces.get(interface, {}).get(name)
        return value.value if value else None

    # -- D-Bus ---------------------------------------------------------------------------------------------------------

    async def _call(self, path, interface, member, signature="", body=(), destination=BLUEZ):
        """Returns the reply's values. Raises DBusError if the other side refuses."""
        if path is None or self._bus is None:          # gone while something was going on
            raise LinkError("The Bluetooth adapter has just gone.")
        message = Message(destination=destination, path=path, interface=interface, member=member, signature=signature, body=list(body))
        try:
            reply = await asyncio.wait_for(self._bus.call(message), CALL_S)
        except asyncio.TimeoutError:
            raise LinkError("The Bluetooth service does not answer.") from None
        except (OSError, EOFError, AttributeError):
            self._forget()
            raise LinkError("The connection to the Bluetooth service broke.") from None
        if reply is None:
            raise LinkError("The Bluetooth service does not answer.")
        if reply.message_type == MessageType.ERROR:
            raise DBusError(reply.error_name, str(reply.body[0]) if reply.body else "")
        return reply.body

    async def _match(self, member, rule):
        await self._call("/org/freedesktop/DBus", "org.freedesktop.DBus", member, "s", [rule], "org.freedesktop.DBus")

    async def _follow(self, name, rule):
        self._rules[name] = rule
        await self._match("AddMatch", rule)

    async def _unfollow(self):
        while self._stale:
            try:
                await self._match("RemoveMatch", self._stale.pop())
            except DBusError as err:
                LOG.debug("a rule was gone before: %s", err.type)

    def _lost(self):
        """The adapter or BlueZ went, and our scan with it. Nothing of it may stay: it would be in the way of the next one."""
        self._path, self._interfaces, self._scan = None, {}, None
        self._stale += self._rules.values()
        self._rules = {}
        if self._bus:
            self._bus.unexport(MONITOR)

    def _forget(self):
        self._lost()
        bus, self._bus, self._stale = self._bus, None, []
        if bus and bus.connected:
            bus.disconnect()

    async def check(self):
        """Finds the adapter, if that is not done yet."""
        async with self._checking:
            await self._check()

    async def _check(self):
        if self._bus and not self._bus.connected:
            self._forget()
        try:
            if self._bus is None:
                self._bus = await asyncio.wait_for(MessageBus(bus_address=self._address, bus_type=BusType.SYSTEM).connect(), CALL_S)
                self._bus.add_message_handler(self._on_message)
                await self._match("AddMatch", f"type='signal',sender='{BLUEZ}',interface='{OBJECTS}'")
                await self._match("AddMatch", f"type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='{BLUEZ}'")
            await self._unfollow()
            if self._path is None:
                await self._find_adapter()
        except DBusError as err:
            raise self._told(err) from None
        except (OSError, EOFError, AuthError, InvalidAddressError, asyncio.TimeoutError):
            self._forget()
            raise LinkError("This computer's D-Bus cannot be reached.") from None
        if not self._property(ADAPTER, "Powered"):
            raise LinkError(f"The Bluetooth adapter {self.adapter} is switched off.")
        if self._placement is Placement.PADDED and not self._property(ADAPTER, "Class"):
            raise LinkError("The place 'padded' does not fit this adapter: its device class is 0, so the advert could get too long.")

    async def _find_adapter(self):
        objects = (await self._call("/", OBJECTS, "GetManagedObjects"))[0]
        adapters = {path: i for path, i in sorted(objects.items()) if ADAPTER in i
                    and self._wanted in (None, path.rpartition("/")[2])}
        if not adapters:
            raise LinkError(f"There is no Bluetooth adapter{f' {self._wanted}' if self._wanted else ''}.")
        able = [path for path, i in adapters.items() if ADVERTISER in i]
        if not able:
            raise LinkError("The Bluetooth adapter cannot send adverts.")
        on = [path for path in able if getattr(adapters[path][ADAPTER].get("Powered"), "value", False)]
        path = (on or able)[0]
        await self._follow("adapter", f"type='signal',sender='{BLUEZ}',interface='{PROPERTIES}',path='{path}'")
        if "adapter" not in self._rules:               # lost meanwhile: without the rule we would not hear of its changes
            raise LinkError("The Bluetooth adapter has just changed.")
        self._path, self._interfaces, self._interval = path, adapters[path], 0

    @staticmethod
    def _told(err):
        """For people. Only the kind of the error: its text is BlueZ's."""
        kind = str(err.type).rpartition(".")[2]
        if kind in ("ServiceUnknown", "NameHasNoOwner"):
            return LinkError("No Bluetooth service runs on this computer.")
        if kind == "AccessDenied":
            return LinkError("The add-on may not use this computer's Bluetooth.")
        return LinkError(f"The Bluetooth service refused ({kind[:40]}).")

    def _on_message(self, message):
        """Returns nothing, so that dbus-fast goes on with the message."""
        if message.message_type != MessageType.SIGNAL:
            return
        body = message.body
        if message.member == "PropertiesChanged" and len(body) == 3:
            if message.path == self._path:
                self._interfaces.setdefault(body[0], {}).update(body[1])
            elif body[0] == DEVICE:
                self._heard(message.path, body[1])
        elif message.member == "InterfacesAdded" and len(body) == 2:
            if DEVICE in body[1]:
                self._heard(body[0], body[1][DEVICE])
            elif body[0] == self._path:
                self._interfaces.update(body[1])
            elif self._wanted is None and ADAPTER in body[1] and not self._property(ADAPTER, "Powered"):
                self._lost()                           # look again: this one may be better
        elif message.member == "InterfacesRemoved" and len(body) == 2 and body[0] == self._path and ADAPTER in body[1]:
            self._lost()
        elif message.member == "NameOwnerChanged":     # BlueZ restarted: it has forgotten us
            self._lost()

    def _heard(self, path, properties):
        if not self._scan or not str(path).startswith(f"{self._path}/"):
            return
        found = properties.get("ManufacturerData")
        data = found.value.get(COMPANY) if found and isinstance(found.value, dict) else None
        if data is not None and isinstance(data.value, bytes) and len(data.value) == FRAME_LEN:
            self.on_data(data.value)

    # -- sending -------------------------------------------------------------------------------------------------------

    async def send(self, data):
        await self.check()
        bus = self._bus
        try:
            others = (await self._call(self._path, PROPERTIES, "Get", "ss", [ADVERTISER, "ActiveInstances"]))[0].value
            free = (await self._call(self._path, PROPERTIES, "Get", "ss", [ADVERTISER, "SupportedInstances"]))[0].value
            if not free:
                raise LinkError("Other programs use all of the Bluetooth adapter's adverts.")
            path = await self._register(data)
            try:
                await asyncio.sleep(TURN_S * min(others, MOST_TURNS) + HOLD_S if others else HOLD_S)
                await self._call(self._path, ADVERTISER, "UnregisterAdvertisement", "o", [path])
            finally:
                bus.unexport(path)
        except DBusError as err:
            raise self._told(err) from None

    async def _register(self, data):
        for number in range(self._interval, len(INTERVALS_MS)):
            self._adverts += 1
            path = f"{ROOT}/advert{self._adverts}"
            self._bus.export(path, _Advert(data, INTERVALS_MS[number]))
            try:
                await self._call(self._path, ADVERTISER, "RegisterAdvertisement", "oa{sv}", [path, {}])
            except BaseException as err:
                if self._bus:
                    self._bus.unexport(path)
                if isinstance(err, DBusError) and number + 1 < len(INTERVALS_MS) and "Failed" in str(err.type):
                    continue
                raise
            self._interval = number
            return path

    # -- listening -----------------------------------------------------------------------------------------------------

    async def listen(self, on):
        """listen(True) again and again is fine: it starts a new scan if the last one has ended. listen(False) always works."""
        if not on:
            return await self._deafen()
        await self.check()
        if self._scan and (self._scan != "shared" or self._property(ADAPTER, "Discovering")):
            return
        try:
            if "devices" not in self._rules:
                await self._follow("devices", f"type='signal',sender='{BLUEZ}',interface='{PROPERTIES}',path_namespace='{self._path}',"
                                              f"arg0='{DEVICE}'")
            scan = await self._start_scan()
            if self._path is None:
                raise LinkError("The Bluetooth adapter has just gone.")
            self._scan = scan
            LOG.debug("listening: %s", scan)
        except DBusError as err:
            await self._deafen()
            raise self._told(err) from None
        except BaseException:                          # BlueZ may still start the scan later: only leaving the D-Bus ends it for sure
            self._forget()
            raise

    async def _start_scan(self):
        if self._property(ADAPTER, "Discovering"):     # Home Assistant scans already, and BlueZ tells everybody what it hears
            return "shared"
        if MONITORS in self._interfaces:
            try:
                await self._register_monitor()
                return "monitor"
            except DBusError as err:
                LOG.debug("no passive scan: %s", err.type)
        await self._call(self._path, ADAPTER, "SetDiscoveryFilter", "a{sv}",
                         [{"Transport": Variant("s", "le"), "DuplicateData": Variant("b", True)}])
        await self._call(self._path, ADAPTER, "StartDiscovery")
        return "discovery"

    async def _register_monitor(self):
        try:
            await self._call(self._path, MONITORS, "RegisterMonitor", "o", [MONITOR])
        except DBusError as err:
            if not str(err.type).endswith(".AlreadyExists"):
                raise
            await self._call(self._path, MONITORS, "UnregisterMonitor", "o", [MONITOR])       # one of ours was left over
            await self._call(self._path, MONITORS, "RegisterMonitor", "o", [MONITOR])
        # After registering and under the same path, or BlueZ does not see it (as bleak does it).
        self._bus.unexport(MONITOR)
        self._bus.export(MONITOR, _Monitor())

    async def _deafen(self):
        """Ends our scan, also with the adapter switched off. If BlueZ does not answer, we leave the D-Bus, which ends it too."""
        scan, self._scan = self._scan, None
        if "devices" in self._rules:
            self._stale.append(self._rules.pop("devices"))
        if self._bus is None:
            return
        self._bus.unexport(MONITOR)
        try:
            await self._unfollow()
            if scan == "monitor":
                await self._call(self._path, MONITORS, "UnregisterMonitor", "o", [MONITOR])
            elif scan == "discovery":
                await self._call(self._path, ADAPTER, "StopDiscovery")
        except DBusError as err:                       # it has ended by itself
            LOG.debug("scan ended before: %s", err.type)
        except LinkError:
            self._forget()

    async def close(self):
        """BlueZ takes back our advert and scan by itself when the connection ends."""
        self._forget()
