# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The networks this add-on knows: each has a name, its mesh key and its lamps. Kept in /data, readable by the add-on only.

For other parts of the add-on (one Networks object lives at hub.networks):

    for network in hub.networks.all():       # copies that never change; ask again to see news
        network.id, network.name             # the id stays the same as long as the network is there
        network.key                          # 4 bytes, or None if nobody told the key. Never log it, never send it to the page.
        network.groups                       # {1: "Path"}: group number -> name
        for lamp in network.lamps:           # sorted by number
            lamp.number, lamp.name           # 1..255; two networks may use the same numbers
            lamp.light_type                  # "rgbw", "rgbcw", "rgb", "cct", "dimmable" or None
            lamp.type                        # device type number, e.g. 43169, or None
            lamp.device_id                   # 12 hex digits or None. Private: not in logs, not on the page.
            lamp.groups                      # (1,): numbers of the groups the lamp is in
            lamp.bridge                      # Home Assistant's ID of the bridge that paired it, or None
        network.removed                      # {3: Removed(lamp, at)}: taken off the list, but the lamp may still use the number
        network.key_of(5)                    # the key that lamp 5 is on: while the key is being changed (network.change), the lamps have two
    hub.networks.get(network_id)             # one of them, or None
    hub.networks.revision                    # changes with every change

Changing something (add, merge, rename, remove, put_back, free, free_doubt, delete, begin, end, start_over) saves at once. It raises NotSaved and changes nothing if that fails.
"""
import copy
import json
import logging
import os
import pathlib
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass, field, replace

LOG = logging.getLogger("lampui.networks")
VERSION = 4                      # 2: the bridge of a paired lamp. 3: removed lamps. 4: a new key. Older files are read too.
MAX_NETWORKS = 32
MAX_NAME = 64
MAX_FILE = 8 * 1024 * 1024
LIGHT_TYPES = ("rgbw", "rgbcw", "rgb", "cct", "dimmable")
DEVICE_ID = re.compile(r"(?!0{12})[0-9a-f]{12}")


class NotSaved(Exception):
    """The text is shown to the user."""


@dataclass(frozen=True)
class Lamp:
    number: int
    name: str
    light_type: str | None = None
    type: int | None = None
    device_id: str | None = field(default=None, repr=False)
    groups: tuple = ()
    bridge: str | None = None


@dataclass(frozen=True)
class Unsure:
    """A lamp whose pairing began and nobody knows how it ended. It may have the number. Without a device ID (an import) nobody knows which lamp."""
    device_id: str | None = field(repr=False)
    bridge: str | None = None


@dataclass(frozen=True)
class Removed:
    """A lamp the user took off the list. It was not reset, so it has its number until the user says otherwise."""
    lamp: Lamp
    at: int                      # milliseconds
    other_key: bool = False      # it was left behind on a key that the network does not have any more


@dataclass(frozen=True)
class KeyNumbers:
    """How one bridge calls the two keys of a network while its key is changed. None: the add-on has not found out yet."""
    old: int | None = None
    new: int | None = None
    told: tuple | None = None    # the lamps that the bridge was last told to reach with the new key; None: it was not told yet, or not all of it
    done: bool = False           # it has forgotten the key that nobody needs any more
    out: bool = False            # the user has left it out: it is not asked any more
    before: int | None = None    # the key for new lamps before all this, if that was the one of another network
    pins: tuple = ()             # the lamp numbers that the bridge was told anything about
    lights: str | None = None    # what the bridge's list of lamps and keys looked like after that (world.key_ring)
    trial: tuple = ()            # key numbers that the bridge gets only to find out which key is which. Saved before they are sent: they prove nothing
    was: int | None = None       # its key for new lamps before that


# A lamp while the key is changed. Not named: it was not touched and is on the key where it was before.
#   tried    its pairing began, but it did not take the key: probably reset, on no key
#   unclear  it was offered the key, and nobody knows if it took it
#   heard    the bridge heard it with the new key
#   said     it was not heard, but the user saw it react to the new key
#   noted    an imported file says that it is on the new key. The file may be older than the truth, so the lamp has not arrived before it was checked.
LAMP_STATES = ("tried", "unclear", "heard", "said", "noted")


@dataclass(frozen=True)
class Change:
    """The key of a network is being changed (rekey.py). Network.key stays the old one until the end."""
    key: bytes = field(repr=False)                  # the new one
    at: int = 0                                     # milliseconds
    lamps: dict = field(default_factory=dict)       # number -> one of LAMP_STATES
    bridges: dict = field(default_factory=dict)     # Home Assistant's ID of a bridge -> KeyNumbers
    backup: bool = False                            # the user has a file with both keys
    back: bool = False                              # the user wants the old key again: lamps go the other way
    ending: bool = False                            # no lamp moves any more; the bridges forget the key that lost
    own: bool = True                                # this add-on made the new key; it did not come from a file, where others may have it already
    made: bool = False                              # a file was made, and the user has not said yet that it is there
    fresh: bool = False                             # no bridge got a key and no lamp has moved since the user's file was made

    def on_new(self, number):
        state = self.lamps.get(number)
        return state in ("heard", "said", "noted") or self.back and state is not None

    def arrived(self, number):
        """Whether the lamp is on the key that wins."""
        return self.lamps.get(number) is None if self.back else self.lamps.get(number) in ("heard", "said")

    def facts(self):
        """What a file should have."""
        return {b for b, x in self.bridges.items() if x.old}, {n for n in self.lamps if self.on_new(n)}, self.back

    def from_file(self, lamps, theirs):
        """The change as it goes on where nobody knows of it. lamps: those that are here, theirs: the ones in the file, both by number.
        The file may be older than the truth: which lamp has which key is not sure, and the bridges are asked again."""
        states = {n: self.lamps.get(n) if n in theirs and same_lamp(lamp, theirs[n]) else None for n, lamp in lamps.items()}
        return replace(self, bridges={}, ending=False, own=False, made=False, backup=True, fresh=True,
                       lamps={n: "noted" if s in ("heard", "said", "noted") else s or "unclear" for n, s in states.items()})


@dataclass(frozen=True)
class Network:
    id: str
    name: str
    key: bytes | None = field(default=None, repr=False)
    lamps: tuple = ()
    groups: dict = field(default_factory=dict)
    unsure: dict = field(default_factory=dict)      # number -> Unsure
    removed: dict = field(default_factory=dict)     # number -> Removed; never the number of one of the lamps
    change: Change | None = None
    flash: dict = field(default_factory=dict)       # after a new key: bridge ID -> its number there, or None if the bridge never got it.
                                                    # The configuration of these bridges still has the old key.

    def lamp(self, number):
        return next((l for l in self.lamps if l.number == number), None)

    def key_of(self, number):
        return self.change.key if self.change and self.change.on_new(number) else self.key

    @property
    def keys(self):
        return [k for k in (self.key, self.change and self.change.key) if k]


@dataclass(frozen=True)
class Pending:
    """A lamp that is being paired right now. Saved before the bridge is told, so that a restart does not forget it."""
    network: str
    bridge: str
    until: int                   # milliseconds
    lamp: Lamp
    move: bool = False           # it is a lamp of this network that gets the other key and stays what it is


# -- reading the file: strict, because only this module writes it ------------------------------------------------------

def _need(good):
    if not good:
        raise ValueError("not as it was written")


def _whole(value, low, high):
    _need(type(value) is int and low <= value <= high)
    return value


def _name(value):
    _need(type(value) is str and 0 < len(value) <= MAX_NAME and not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value))
    return value


def _device_id(value):
    _need(type(value) is str and DEVICE_ID.fullmatch(value))
    return value


def _maybe(read, value, *args):
    return None if value is None else read(value, *args)


def _fields(value, *names, later=()):
    """later: names that older files do not have; None then."""
    _need(type(value) is dict and set(names) <= set(value) <= {*names, *later})
    return [value.get(n) for n in (*names, *later)]


def _bridge(value):
    _need(type(value) is str and 0 < len(value) <= 255)
    return value


def _numbered(value, read):
    """{"1": x} -> {1: x}"""
    _need(type(value) is dict and all(re.fullmatch(r"[1-9][0-9]{0,2}", k) for k in value))
    return {_whole(int(k), 1, 255): read(v) for k, v in value.items()}


def _read_lamp(value):
    number, name, light_type, kind, device_id, groups, bridge = _fields(value, "number", "name", "light_type", "type", "device_id", "groups",
                                                                        later=["bridge"])
    _need(light_type is None or light_type in LIGHT_TYPES)
    _need(type(groups) is list)
    return Lamp(_whole(number, 1, 255), _name(name), light_type, _maybe(_whole, kind, 0, 65535), _maybe(_device_id, device_id),
                tuple(_whole(g, 1, 255) for g in groups), _maybe(_bridge, bridge))


def _read_unsure(value):
    if type(value) is str:                   # version 1
        return Unsure(_device_id(value))
    device_id, bridge = _fields(value, "device_id", "bridge")
    return Unsure(_maybe(_device_id, device_id), _maybe(_bridge, bridge))


def _read_removed(value):
    lamp, at, other_key = _fields(value, "lamp", "at", later=["other_key"])
    return Removed(_read_lamp(lamp), _whole(at, 0, 10**14), _yes_no(other_key or False))


def _yes_no(value):
    _need(type(value) is bool)
    return value


def _by_bridge(value, read):
    _need(type(value) is dict and len(value) <= 255)
    return {_bridge(k): read(v) for k, v in value.items()}


def _read_key_numbers(value):
    old, new, told, done, out, before, pins, lights, trial, was = _fields(value, "old", "new", "told", "done", "out", "before", "pins", "lights", "trial", "was")
    old, new, before, was = (_maybe(_whole, v, 1, 255) for v in (old, new, before, was))
    _need((old is None) is (new is None) and (old is None or old != new) and (told is None or type(told) is list) and type(pins) is type(trial) is list)
    _need(lights is None or type(lights) is str and re.fullmatch(r"[0-9a-f]{8}", lights))
    return KeyNumbers(old, new, _maybe(lambda v: tuple(_whole(n, 1, 255) for n in v), told), _yes_no(done), _yes_no(out), before,
                      tuple(_whole(n, 1, 255) for n in pins), lights, tuple(_whole(n, 1, 255) for n in trial), was)


def _state(value):
    _need(type(value) is str and value in LAMP_STATES)
    return value


def _a_key(value):
    _need(type(value) is str and re.fullmatch(r"(?!0{8})[0-9a-f]{8}", value))
    return bytes.fromhex(value)


def _read_change(value):
    key, at, lamps, bridges, *flags = _fields(value, "key", "at", "lamps", "bridges", "backup", "back", "ending", "own", "made", "fresh")
    return Change(_a_key(key), _whole(at, 0, 10**14), _numbered(lamps, _state), _by_bridge(bridges, _read_key_numbers), *map(_yes_no, flags))


def _read_network(value):
    key_id, name, key, lamps, groups, unsure, removed, change, flash = _fields(value, "id", "name", "key", "lamps", "groups", "unsure",
                                                                               later=["removed", "change", "flash"])
    _need(type(key_id) is str and re.fullmatch(r"[0-9a-f]{8}", key_id))
    _need(key is None or (type(key) is str and re.fullmatch(r"[0-9a-f]{8}", key)))
    _need(type(lamps) is list)
    lamps = [_read_lamp(l) for l in lamps]
    _need(len({l.number for l in lamps}) == len(lamps))
    removed = _numbered(removed or {}, _read_removed)
    _need(all(r.lamp.number == n for n, r in removed.items()) and not {l.number for l in lamps} & set(removed))
    change = _maybe(_read_change, change)
    _need(change is None or key and change.key != bytes.fromhex(key) and set(change.lamps) <= {l.number for l in lamps} | set(removed))
    return Network(key_id, _name(name), bytes.fromhex(key) if key else None, _sorted(lamps), _numbered(groups, _name),
                   _numbered(unsure, _read_unsure), removed, change, _by_bridge(flash or {}, lambda v: _maybe(_whole, v, 1, 255)))


def _read_pending(value):
    network, bridge, until, lamp, move = _fields(value, "network", "bridge", "until", "lamp", later=["move"])
    _need(type(network) is str)
    lamp = _read_lamp(lamp) if move else replace(_read_lamp(lamp), bridge=_bridge(bridge))
    _bridge(bridge)
    _need(lamp.device_id)
    return Pending(network, bridge, _whole(until, 0, 10**14), lamp, _yes_no(move or False))


def _read(data):
    _, networks, pending = _fields(data, "version", "networks", "pending")
    _need(type(networks) is list and len(networks) <= MAX_NETWORKS)
    networks = {n.id: n for n in map(_read_network, networks)}
    _need(len(networks) == len(data["networks"]))
    pending = _maybe(_read_pending, pending)
    _need(pending is None or pending.network in networks and not (pending.move and networks[pending.network].change is None))
    return networks, pending


def saved_form(networks):
    """These networks as in the add-on's own file, for a backup. With their keys."""
    return _out({n.id: n for n in networks}, None)


def from_backup(data):
    """The networks in a backup, read as strictly as the add-on's own file. Raises ValueError. A backup is never made while a lamp is paired or a key is changed."""
    _need(type(data) is dict and type(data.get("version")) is int and 1 <= data["version"] <= VERSION)
    networks, pending = _read(data)
    keys = [n.key for n in networks.values() if n.key]
    _need(pending is None and not any(n.change for n in networks.values()) and len(set(keys)) == len(keys))
    return list(networks.values())


def _sorted(lamps):
    return tuple(sorted(lamps, key=lambda l: l.number))


def _lamp_out(lamp):
    return {"number": lamp.number, "name": lamp.name, "light_type": lamp.light_type, "type": lamp.type, "device_id": lamp.device_id,
            "groups": list(lamp.groups), "bridge": lamp.bridge}


def _change_out(c):
    return c and {"key": c.key.hex(), "at": c.at, "lamps": {str(k): v for k, v in c.lamps.items()}, "bridges": {
        b: {"old": x.old, "new": x.new, "told": None if x.told is None else list(x.told), "done": x.done, "out": x.out,
            "before": x.before, "pins": list(x.pins), "lights": x.lights, "trial": list(x.trial), "was": x.was} for b, x in c.bridges.items()},
        "backup": c.backup, "back": c.back, "ending": c.ending, "own": c.own, "made": c.made, "fresh": c.fresh}


def _out(networks, pending):
    return {"version": VERSION, "networks": [
        {"id": n.id, "name": n.name, "key": n.key.hex() if n.key else None, "lamps": [_lamp_out(l) for l in n.lamps],
         "groups": {str(k): v for k, v in n.groups.items()}, "unsure": {
             str(k): {"device_id": u.device_id, "bridge": u.bridge} for k, u in n.unsure.items()},
         "removed": {str(k): {"lamp": _lamp_out(x.lamp), "at": x.at, "other_key": x.other_key} for k, x in n.removed.items()},
         "change": _change_out(n.change), "flash": n.flash} for n in networks.values()],
        "pending": pending and {"network": pending.network, "bridge": pending.bridge, "until": pending.until, "lamp": _lamp_out(pending.lamp),
                                "move": pending.move}}


def _tidy(network):
    """What is said about lamps that are not in the network any more goes too."""
    change, there = network.change, {l.number for l in network.lamps} | set(network.removed)
    if change is None or set(change.lamps) <= there:
        return network
    return replace(network, change=replace(change, lamps={n: s for n, s in change.lamps.items() if n in there}))


def _older(new, old):
    """A step of a key change makes the user's file with both keys an older one."""
    if not (new.change and old and old.change) or new.change.facts() == old.change.facts():
        return new
    return replace(new, change=replace(new.change, made=False, fresh=False))


def _write(path, text):
    """Through a file of its own that only the add-on can read, so that no half-written or open file is ever there."""
    new = path.with_suffix(".new")
    new.unlink(missing_ok=True)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.replace(new, path)
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def renamed_bridges(network, new):
    """The network as it is where its bridges have other IDs. new: {old ID: new ID}."""
    there = lambda x: replace(x, bridge=new[x.bridge]) if x.bridge in new else x
    return replace(network, lamps=tuple(map(there, network.lamps)), unsure={n: there(u) for n, u in network.unsure.items()},
                   removed={n: replace(r, lamp=there(r.lamp)) for n, r in network.removed.items()}, flash={new.get(b, b): n for b, n in network.flash.items()})


class Networks:
    def __init__(self, path=None):
        """path None: keep everything in memory only."""
        self.path = pathlib.Path(path) if path else None
        self.revision = 0
        self.locked = None           # why nothing may be written, in words for the user
        self.damaged = False         # locked because of a damaged file: start_over() helps
        self.pending = None
        self._ended = None           # (paired,): how the pairing ended that could not be saved yet
        self._networks = {}
        if self.path and self.path.exists():
            self._load()

    def _load(self):
        try:
            _need(self.path.stat().st_size <= MAX_FILE)
            data = json.loads(self.path.read_text(encoding="utf-8"))
            _need(type(data) is dict and type(data.get("version")) is int and data["version"] >= 1)
            if data["version"] > VERSION:
                self.locked = "The saved networks are from a newer app version. Update the app."
                LOG.warning("saved networks have version %d, this add-on reads %d; they stay as they are", data["version"], VERSION)
                return
            self._networks, self.pending = _read(data)
        except OSError as err:
            # It may be readable again after a restart, so it must not be written over.
            self.locked = "The saved networks can't be read right now. Restart the app."
            LOG.warning("saved networks cannot be read: %s", type(err).__name__)
        except (ValueError, RecursionError) as err:      # the error itself may quote the file
            # The file stays where it is until the user has decided, so that a restart does not make this look like "no networks".
            LOG.warning("saved networks are damaged (%s); they stay as they are", type(err).__name__)
            self.locked, self.damaged = "The saved networks are damaged. Reset them, then import your config. Or restore this app in Home Assistant.", True
        try:
            os.chmod(self.path, 0o600)
        except OSError as err:                           # what was read is good all the same
            LOG.warning("the file with the saved networks cannot be closed to others: %s", type(err).__name__)

    def start_over(self):
        """The user gives up a damaged file. It is kept under another name."""
        if not self.damaged:
            raise NotSaved("The saved networks are not damaged.")
        try:
            os.replace(self.path, self.path.with_suffix(f".unreadable-{int(time.time())}"))
        except OSError as err:
            LOG.warning("the damaged file cannot be renamed: %s", type(err).__name__)
            raise NotSaved("The damaged file could not be moved. Nothing changed.") from None
        self.locked, self.damaged = None, False
        self.revision += 1

    # -- reading -------------------------------------------------------------------------------------------------------

    def all(self):
        return list(self._networks.values())

    def get(self, network_id):
        return self._networks.get(network_id) if type(network_id) is str else None

    def by_key(self, key):
        return next((n for n in self._networks.values() if key and key in n.keys), None)

    def places(self, device_id):
        """[(network, lamp)] where this device is saved as a lamp in use."""
        return [(n, l) for n in self._networks.values() for l in n.lamps if device_id and l.device_id == device_id]

    # -- changing ------------------------------------------------------------------------------------------------------

    def trial(self):
        """A copy to try a change on. It writes no file, and this one stays as it is."""
        other = copy.copy(self)
        other.path = None
        return other

    def take_over(self, trial):
        """Saves what was tried on trial(), in one go. A lamp that is being paired meanwhile stays so."""
        if trial._networks is not self._networks:
            self._save(trial._networks, self.pending)

    def forget_all(self):
        """Forgets every network with its key."""
        self._quiet()
        self._save({}, None)

    def add_again(self, networks):
        """Adds the networks of a backup, all or none. One that is here already, with the same ID or a key of it, stays as it is. Returns those that were added."""
        self._quiet()
        keys = {k for n in self._networks.values() for k in n.keys}
        new = {n.id: n for n in networks if n.id not in self._networks and not keys & set(n.keys)}
        if len(self._networks) + len(new) > MAX_NETWORKS:
            raise NotSaved(f"At most {MAX_NETWORKS} networks.")
        if new:
            self._save({**self._networks, **new}, None)
        return list(new.values())

    def back_to(self, networks):
        """Puts back what all() returned before a step that failed. Whether it could be saved, too; in memory it is there in any case."""
        self._networks = {n.id: n for n in networks}
        self.revision += 1
        try:
            self._save(self._networks, None)
        except NotSaved:
            return False
        return True

    def rename_bridges(self, new):
        """These bridges have other IDs here (identity.py). new: {old ID: ID here}."""
        networks = {n.id: renamed_bridges(n, new) for n in self._networks.values()}
        if networks != self._networks:
            self._save(networks, self.pending)

    def _quiet(self):
        self.settle()
        if self.pending or any(n.change for n in self._networks.values()):
            raise NotSaved("A lamp is being paired or a key changed. Finish that first.")

    def _save(self, networks, pending):
        if self.locked:
            raise NotSaved(self.locked)
        networks = {i: _older(_tidy(n), self._networks.get(i)) for i, n in networks.items()}
        text = json.dumps(_out(networks, pending))
        try:                         # the reader is strict: whatever it would refuse must not get into the file
            _need(len(text) <= MAX_FILE)
            _read(json.loads(text))
        except ValueError:
            LOG.warning("networks were not saved: they could not be read again")
            raise NotSaved("Could not be saved. Nothing changed.") from None
        if self.path:
            try:
                _write(self.path, text)
            except OSError as err:
                LOG.warning("networks cannot be saved: %s", type(err).__name__)
                raise NotSaved("Could not be saved. Nothing changed.") from None
        self._networks, self.pending = networks, pending
        self.revision += 1

    def add(self, name, key=None, lamps=(), groups=None, *, removed=None, unsure=None, change=None, wish=None):
        """A new network. Returns its id. The same key twice would be the same network twice, so that is refused.
        wish: the id it had when it was exported; it gets that one again if it is free."""
        if self.by_key(key):
            raise NotSaved(f"Already saved as {self.by_key(key).name}.")
        if change and self.by_key(change.key):
            raise NotSaved(f"This file is from before the key change of {self.by_key(change.key).name} ended. Nothing changed.")
        self.check_room()
        new = Network(wish if wish and wish not in self._networks else self._new_id(), name, key, _sorted(lamps), dict(groups or {}),
                      dict(unsure or {}), dict(removed or {}))
        if change:
            all_of_them = _by_number(new)
            new = replace(new, change=change.from_file(all_of_them, all_of_them))
        self._save({**self._networks, new.id: new}, self.pending)
        return new.id

    def _fresh_key(self):
        """A random key that no saved network has or had."""
        used = {k for n in self.all() for k in n.keys} | {bytes(4)}         # the bridge refuses 00000000
        while (key := secrets.token_bytes(4)) in used:
            pass
        return key

    def make(self, name):
        """A new network with a new key, for lamps that are in none yet. It is saved here before any bridge gets it. Returns its ID."""
        return self.add(name, self._fresh_key())

    def keep_key(self, key, name="", network_id=None):
        """Saves a key that somebody has without the lamps: the user typed it, or a bridge told it. For this network, if it has none, or for a new one
        with this name, whose lamps can be added later. Returns the ID of the network; if one has this key already, that one. Never replaces a key."""
        if type(key) is not bytes or len(key) != 4 or not any(key):
            raise NotSaved("A key has 8 hex digits, not only zeros.")
        there = self.by_key(key)
        if there and network_id not in (None, there.id):
            raise NotSaved(f"Already saved as {there.name}.")
        if there:
            return there.id
        if network_id is None:
            return self.add(name, key)
        network = self._still(network_id)
        if network.key:
            raise NotSaved("This network has a key already. Use Change the key.")
        self._change(network, key=key)
        return network_id

    def correct_key(self, network_id, key):
        """A bridge told another key than the one that was typed here, and the user chose to have that one."""
        self._change(self._still(network_id), key=key)

    def check_room(self):
        if len(self._networks) >= MAX_NETWORKS:
            raise NotSaved(f"At most {MAX_NETWORKS} networks.")

    def _new_id(self):
        self.check_room()
        while (new := secrets.token_hex(4)) in self._networks:
            pass
        return new

    def merge(self, network_id, key, lamps, groups=None, take=(), removed=None, unsure=None, change=None, bridges=()):
        """Adds the lamps that differences() has nothing to say about, and the key if there was none. What is saved already stays as it
        is, except that something missing about the same lamp is filled in. take: the numbers where the user wants the new lamp instead.
        removed, unsure: numbers that are not free where the lamps come from. bridges: the IDs that Home Assistant knows.
        No number becomes free by this: only the user can say that, or a new pairing. Returns the numbers that stayed."""
        old = self._still(network_id)
        if old.change:
            raise NotSaved(f"The key of {old.name} is being changed. Finish that, then import.")
        if key and old.key and key != old.key:
            raise NotSaved("That network has another key.")
        if key and not old.key and self.by_key(key):
            raise NotSaved(f"Already saved as {self.by_key(key).name}.")
        if change and self.by_key(change.key):
            raise NotSaved("The new key in this file belongs to another network. Nothing changed.")
        known = {d.number: d for d in differences(old, lamps, bridges)}
        stayed = [n for n in known if n not in take]
        put = {l.number: l for l in lamps if l.number not in stayed}
        devices, before = {l.device_id for l in put.values()} - {None}, {l.number: l for l in old.lamps}
        merged = {l.number: l for l in old.lamps if l.device_id not in devices}
        gone = {n: r for n, r in old.removed.items() if n not in put}
        for lamp in old.lamps:               # it gets another number, and this one stays reserved
            if lamp.device_id in devices and lamp.number not in put:
                gone[lamp.number] = Removed(lamp, int(time.time() * 1000))
        for lamp in lamps:
            n = lamp.number
            same = n in known and known[n].same
            if n not in put:
                if same and n in merged:
                    merged[n] = _filled(before[n], lamp, bridges)
                continue
            merged[n] = replace(_filled(lamp, before[n], bridges) if same else lamp, bridge=_bridge_after(old, lamp, bridges))
        doubts = {n: u for n, u in old.unsure.items() if n not in put or _doubt_after(old, put[n], bridges)}
        for n, r in (removed or {}).items():
            if n not in merged and n not in gone:
                gone[n] = r
        for n, u in (unsure or {}).items():
            there = merged.get(n) or (gone[n].lamp if n in gone else None)
            if n in doubts:                  # which lamp it is here, the file cannot know
                doubts[n] = replace(doubts[n], bridge=which_bridge(doubts[n].bridge, u.bridge, bridges))
            elif not (there and u.device_id and there.device_id == u.device_id):
                doubts[n] = u
        new = replace(old, key=old.key or key, lamps=_sorted(merged.values()), groups={**(groups or {}), **old.groups}, unsure=doubts, removed=gone)
        if change:                           # here nobody knew of it: what the file says about a lamp counts if it is the same lamp here
            new = replace(new, change=change.from_file(_by_number(new), {l.number: l for l in [*(r.lamp for r in (removed or {}).values()), *lamps]}))
        if new != old:
            self._save({**self._networks, new.id: new}, self.pending)
        return stayed

    def _still(self, network_id):
        """The network, if its lamps may change right now."""
        self.settle()
        network = self.get(network_id)
        if network is None:
            raise NotSaved("This network is gone.")
        if self.pending and self.pending.network == network_id:
            raise NotSaved("A lamp is being paired here. Try again after that.")
        return network

    def _change(self, network, **what):
        self._save({**self._networks, network.id: replace(network, **what)}, self.pending)

    def rename(self, network_id, name):
        self._change(self._still(network_id), name=name)

    def rename_lamp(self, network_id, number, name):
        network = self._still(network_id)
        if network.lamp(number) is None:
            raise NotSaved("This lamp is gone.")
        self._change(network, lamps=tuple(replace(l, name=name) if l.number == number else l for l in network.lamps))

    def remove(self, network_id, numbers):
        """Takes lamps off the list. Nothing is sent to them, so their numbers are not free. Returns the lamps."""
        network, numbers = self._still(network_id), set(numbers)
        gone = [l for l in network.lamps if l.number in numbers]
        if len(gone) != len(numbers):
            raise NotSaved("One of these lamps is gone. Look again.")
        now = int(time.time() * 1000)
        self._change(network, lamps=tuple(l for l in network.lamps if l.number not in numbers),
                     removed={**network.removed, **{l.number: Removed(l, now) for l in gone}})
        return gone

    def put_back(self, network_id, numbers):
        network = self._removed_in(network_id, numbers)
        devices = [l.device_id for l in [*network.lamps, *(network.removed[n].lamp for n in numbers)] if l.device_id]
        if len(set(devices)) != len(devices):
            raise NotSaved("This lamp is in the list already, with another number.")
        self._change(network, lamps=_sorted([*network.lamps, *(network.removed[n].lamp for n in numbers)]),
                     removed={n: r for n, r in network.removed.items() if n not in numbers})

    def free(self, network_id, numbers):
        """The user says that these lamps were reset or are gone: other lamps may have their numbers."""
        network = self._removed_in(network_id, numbers)
        self._change(network, removed={n: r for n, r in network.removed.items() if n not in numbers})

    def free_doubt(self, network_id, numbers):
        """The same for numbers whose pairing had no clear end."""
        network = self._still(network_id)
        if not set(numbers) <= set(network.unsure):
            raise NotSaved("One of these numbers is not in doubt now. Look again.")
        self._change(network, unsure={n: u for n, u in network.unsure.items() if n not in numbers})

    def _removed_in(self, network_id, numbers):
        network = self._still(network_id)
        if network.change and network.change.ending:
            raise NotSaved("The bridges are forgetting a key. Finish that first.")
        if not set(numbers) <= set(network.removed):
            raise NotSaved("One of these numbers is free already. Look again.")
        return network

    def delete(self, network_id):
        """Forgets a network with its key."""
        change = self._still(network_id).change
        if change and (change.own or change.bridges):        # else it only came from a file, and that is still there
            raise NotSaved("The key is being changed. Finish that or go back first.")
        self._save({n: x for n, x in self._networks.items() if n != network_id}, self.pending)

    # -- a new key (rekey.py decides when) -----------------------------------------------------------------------------

    def new_key(self, network_id):
        """Makes the new key. It is saved here before anybody else gets it."""
        network = self._still(network_id)
        if not network.key:
            raise NotSaved("The key of this network is not saved.")
        if network.change:
            raise NotSaved("The key is being changed already.")
        self._change(network, change=Change(self._fresh_key(), int(time.time() * 1000)))

    def set_change(self, network_id, **what):
        """What rekey.py found out or did."""
        network = self._still(network_id)
        if network.change is None:
            raise NotSaved("The key is not being changed now.")
        self._change(network, change=replace(network.change, **what))

    def exported(self, ids):
        """A file with all keys of these networks was made. Whether it has arrived, only the user knows: filed()."""
        some = {i: replace(n, change=replace(n.change, made=True)) for i, n in self._networks.items()
                if i in ids and n.change and not n.change.made and not (n.change.backup and n.change.fresh)}
        if some:
            self._save({**self._networks, **some}, self.pending)

    def filed(self, network_id):
        """The user has the file with both keys."""
        network = self._still(network_id)
        if network.change is None or not network.change.made:
            raise NotSaved("Your backup file is outdated. Save it again.")
        self.set_change(network_id, backup=True, fresh=True, made=False)

    @staticmethod
    def _left_behind(network):
        """The removed lamps when the change is over. Those on the key that lost are on no key of this network."""
        change = network.change
        return {n: replace(r, other_key=not change.arrived(n) or change.back and r.other_key) for n, r in network.removed.items()}

    def drop_change(self, network_id):
        """The old key stays."""
        network = self._still(network_id)
        self._change(network, change=None, removed=self._left_behind(replace(network, change=replace(network.change, back=True))))

    def end_change(self, network_id, flash):
        """The new key is the key of the network now. The old one is gone."""
        network = self._still(network_id)
        self._change(network, key=network.change.key, change=None, flash=flash, removed=self._left_behind(network))

    def give_up(self, network_id, numbers):
        """No lamp moves any more. Those that did not are off the list."""
        network, now = self._still(network_id), int(time.time() * 1000)
        self._change(network, lamps=tuple(l for l in network.lamps if l.number not in numbers), change=replace(network.change, ending=True),
                     removed={**network.removed, **{l.number: Removed(l, now) for l in network.lamps if l.number in numbers}})

    def flashed(self, network_id, bridge):
        """The user has put the new key into the configuration of this bridge."""
        network = self._still(network_id)
        self._change(network, flash={b: n for b, n in network.flash.items() if b != bridge})

    def begin(self, pending, new=None):
        """Remembers that this lamp is being paired. new: the name of a network that is made for it. Returns the network's id."""
        self.settle()
        if self.pending:
            raise NotSaved("Another lamp is being paired.")
        networks = self._networks
        if pending.move:                     # from now on the lamp may be on neither key
            home = networks[pending.network]
            networks = {**networks, home.id: replace(home, change=replace(home.change, lamps={**home.change.lamps, pending.lamp.number: "tried"}))}
        if new is not None:
            home = Network(self._new_id(), new)
            networks, pending = {**networks, home.id: home}, replace(pending, network=home.id)
        self._save(networks, pending)
        return pending.network

    def settle(self):
        """Tries again to save how the last pairing ended, if that did not work."""
        if self._ended:
            self.end(*self._ended)

    def end(self, paired):
        """paired: True (the lamp is in the network now), False (nothing happened to it) or None (nobody knows)."""
        pending, networks = self.pending, dict(self._networks)
        if pending is None:
            return
        lamp, home = pending.lamp, networks[pending.network]
        if paired:
            # A lamp has one number in one network: what was saved about this one before is over.
            for n in networks.values():
                networks[n.id] = replace(n, lamps=tuple(l for l in n.lamps if l.device_id != lamp.device_id),
                                         unsure={k: u for k, u in n.unsure.items() if u.device_id != lamp.device_id},
                                         removed={k: r for k, r in n.removed.items() if r.lamp.device_id != lamp.device_id})
            home = networks[pending.network]
            networks[home.id] = replace(home, lamps=_sorted([*(l for l in home.lamps if l.number != lamp.number), lamp]))
            if pending.move:
                states = {n: s for n, s in home.change.lamps.items() if n != lamp.number}
                networks[home.id] = replace(networks[home.id], change=replace(home.change, lamps=states if home.change.back else {**states, lamp.number: "heard"}))
        elif pending.move:                   # False: it was reset for this, so it stays "tried"
            if paired is None:
                networks[home.id] = replace(home, change=replace(home.change, lamps={**home.change.lamps, lamp.number: "unclear"}))
        elif paired is None:
            networks[home.id] = replace(home, unsure={**home.unsure, lamp.number: Unsure(lamp.device_id, pending.bridge)})
        self._ended = (paired,)
        self._save(networks, None)
        self._ended = None


def _by_number(network):
    """All lamps of a network, also the removed ones."""
    return {**{n: r.lamp for n, r in network.removed.items()}, **{l.number: l for l in network.lamps}}


def same_lamp(a, b):
    """Whether two entries with the same number can be the same lamp."""
    if a.device_id and b.device_id:
        return a.device_id == b.device_id
    return a.name == b.name


def known_bridge(bridge, bridges):
    """The bridge, if Home Assistant knows it. An imported lamp can name one of another Home Assistant, and that is as good as none."""
    return bridge if bridge in bridges else None


def which_bridge(here, theirs, bridges):
    """The bridge of a lamp when two entries name one. What is saved here counts, unless only the other one is known."""
    return known_bridge(here, bridges) or known_bridge(theirs, bridges) or here or theirs


def _bridge_after(network, lamp, bridges):
    """The bridge of a lamp from outside once it has its number here. The bridge that may have given the number away here goes on using it."""
    n = lamp.number
    here = [x.bridge for x in (network.lamp(n), n in network.removed and network.removed[n].lamp, network.unsure.get(n)) if x and x.bridge]
    here = next((b for b in here if known_bridge(b, bridges)), here[0] if here else None)
    return which_bridge(here, lamp.bridge, bridges)


def _doubt_after(network, lamp, bridges):
    """Whether its number is still in doubt once a lamp from outside has it. The doubt is over if it was about this lamp, unless another bridge
    than the lamp's may have given the number away. A bridge that Home Assistant does not know, for example one from an imported file, does not
    count. If it knows none at all, it is probably not connected yet, and then every bridge counts."""
    doubt = network.unsure.get(lamp.number)
    if not (doubt and doubt.device_id and doubt.device_id == lamp.device_id):
        return doubt is not None
    return (known_bridge(doubt.bridge, bridges) if bridges else doubt.bridge) not in (None, _bridge_after(network, lamp, bridges))


@dataclass(frozen=True)
class Difference:
    """Why a lamp from outside is not simply added."""
    number: int                  # the number it has outside
    kind: str                    # "same", "changed", "other": the number has another lamp here, "moved": it has another number here, "removed",
                                 # "doubt": a pairing with this number had no clear end
    saved: Lamp | None           # the lamp it meets here
    fields: tuple = ()           # what is not the same: "name", "type", "groups"
    effects: tuple = ()          # (word, number, name): what else happens here if the user takes it. "replaced": that lamp is not in the list
                                 # any more, "unlisted": nor in the one of removed lamps, "reserved": the number stays reserved, "doubt": it stays in doubt

    @property
    def same(self):
        return self.kind in ("same", "changed")


def differences(network, lamps, bridges=()):
    """What the user has to know before these lamps go into the network. Lamps that are not in here are new. bridges: as for merge()."""
    numbers, devices = {l.number: l for l in network.lamps}, {l.device_id: l for l in network.lamps if l.device_id}
    gone = {}
    for r in network.removed.values():
        if r.lamp.device_id:
            gone.setdefault(r.lamp.device_id, []).append(r.lamp)
    found = []
    for lamp in lamps:
        n, saved, moved = lamp.number, numbers.get(lamp.number), devices.get(lamp.device_id)
        if moved and moved.number == n:
            moved = None
        if saved and same_lamp(saved, lamp) and not moved:
            fields = tuple(name for name, a, b in (
                ("name", saved.name, lamp.name), ("type", saved.type, lamp.type), ("type", saved.light_type, lamp.light_type),
                ("groups", set(saved.groups), set(lamp.groups))) if a and b and a != b)
            effects = (("doubt", n, ""),) if fields and _doubt_after(network, lamp, bridges) else ()
            found.append(Difference(n, "changed" if fields else "same", saved, tuple(dict.fromkeys(fields)), effects))
            continue
        listed, before = network.removed[n].lamp if n in network.removed else None, [l for l in gone.get(lamp.device_id, ()) if l.number != n]
        doubt = _doubt_after(network, lamp, bridges)
        if not (saved or moved or listed or before or doubt):
            continue
        effects = [("replaced", n, saved.name)] if saved else []
        if listed and not same_lamp(listed, lamp):
            effects.append(("unlisted", n, listed.name))
        effects += [("reserved", l.number, l.name) for l in [*([moved] if moved else []), *before]]
        if doubt:
            effects.append(("doubt", n, ""))
        kind = "other" if saved else "moved" if moved else "removed" if listed or before else "doubt"
        found.append(Difference(n, kind, saved or moved or listed or (before[0] if before else None), (), tuple(effects)))
    return found


def replaced(network, lamps, take, bridges=()):
    """[(who had it, number)]: the numbers that belong to another lamp once these lamps are taken, decided like in differences()."""
    outside, found = {l.number: l for l in lamps}, []
    for d in differences(network, lamps, bridges):
        n, lamp = d.number, outside[d.number]
        saved, listed, doubt = network.lamp(n), n in network.removed and network.removed[n].lamp, network.unsure.get(n)
        if n in take and not d.same and (saved or listed and not same_lamp(listed, lamp)
                                         or not listed and doubt and not (doubt.device_id and doubt.device_id == lamp.device_id)):
            found.append((saved or listed or doubt, n))
    return found


def _filled(lamp, other, bridges):
    """The lamp, with what only the other entry about it knows."""
    return replace(lamp, light_type=lamp.light_type or other.light_type, type=lamp.type or other.type, device_id=lamp.device_id or other.device_id,
                   groups=lamp.groups or other.groups, bridge=which_bridge(lamp.bridge, other.bridge, bridges))
