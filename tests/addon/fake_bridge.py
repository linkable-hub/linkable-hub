# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""A made-up ESP32 bridge that takes firmware over Wi-Fi as ESPHome's firmware does (ota_esphome.cpp), and made-up firmware for it.
It listens on this computer only. Nothing in it is from a real device."""
import asyncio
import hashlib
import hmac
import struct
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

BUILT = "2026-12-20 08:00:00 +0000"
SECRET_INSIDE = b"made-up-wifi-password"


def firmware(node="ble-bridge-south", version="0.2.0-beta.4", esphome="2026.12.3", built=BUILT, chip=13, size=40_000, hashed=True, extra=(), before=b"\x01\x80\xff1325678"):
    """An image in the layout of ESP-IDF. before: what stands right before the build time; in real ones that is no end of a text."""
    about = struct.pack("<II8x32s32s16s16s32s", 0xABCD5432, 0, esphome.encode(), node.encode(), b"", b"", b"v5.5.6").ljust(256, b"\0")
    texts = [b"", *(t.encode() for t in (version, *extra) if t), *([before + built.encode()] if built else []), b"ESPHome version %s compiled on %%s" % esphome.encode(), SECRET_INSIDE, b""]
    first = about + b"\0".join(texts)
    second = b"".join(hashlib.sha256(struct.pack("<I", i)).digest() for i in range(size // 32))        # does not pack well, as the real thing
    data = struct.pack("<BBBBIB3xH9xB", 0xE9, 2, 2, 0x20, 0x40080000, 0xEE, chip, hashed)
    for part in (first, second):
        part += bytes(-len(part) % 4)
        data += struct.pack("<II", 0x3C000020, len(part)) + part
    data += bytes((len(data) // 16 + 1) * 16 - len(data))
    return data + hashlib.sha256(data).digest() if hashed else data


def factory(image):
    """The whole flash: boot loader, partition table, and the app behind them."""
    return (b"\xff" * 0x1000 + b"\xe9\x03\x02\x20").ljust(0x8000, b"\xff") + b"\xaa\x50\x01\x02".ljust(0x8000, b"\xff") + image


class Box:
    def __init__(self, key):
        self.key, self.count = ChaCha20Poly1305(key), 0

    def _use(self, do, data, also):
        self.count += 1
        return do(struct.pack("<IQ", 0, self.count - 1), data, also)

    def seal(self, data, also=b""):
        return self._use(self.key.encrypt, data, also)

    def open(self, data, also=b""):
        return self._use(self.key.decrypt, data, also)


def answer_noise(psk, prologue, hello):
    """The answering side of Noise NNpsk0: (answer, box to receive, box to send). InvalidTag: another key."""
    def mix(data):
        nonlocal digest
        digest = hashlib.sha256(digest + data).digest()

    def derive(data):
        secret = hmac.digest(chain, data, "sha256")
        one = hmac.digest(secret, b"\1", "sha256")
        two = hmac.digest(secret, one + b"\2", "sha256")
        return one, two, hmac.digest(secret, two + b"\3", "sha256")
    chain = digest = hashlib.sha256(b"Noise_NNpsk0_25519_ChaChaPoly_SHA256").digest()
    mix(prologue)
    chain, mixed, _ = derive(psk)
    mix(mixed)
    theirs, tag = hello[:32], hello[32:]
    mix(theirs)
    chain, key, _ = derive(theirs)
    Box(key).open(tag, digest)
    mix(tag)
    own = X25519PrivateKey.generate()
    public = own.public_key().public_bytes_raw()
    mix(public)
    chain, _, _ = derive(public)
    chain, key, _ = derive(own.exchange(X25519PublicKey.from_public_bytes(theirs)))
    answer = public + Box(key).seal(b"", digest)
    to_bridge, from_bridge, _ = derive(b"")
    return answer, Box(to_bridge), Box(from_bridge)


class Gone(Exception):
    pass


class FakeBridge:
    """password: SHA-256, or MD5 with md5=True. key: 32 bytes; required: it takes nothing without encryption. fail: {step: error code}.
    drop: after how many bytes of the firmware the connection breaks; "end": after all of it, before it says so. old: speaks version 1 without extras."""

    def __init__(self, name="ble-bridge-south", password=None, key=None, required=False, md5=False, old=False, deflate=True, fail=None, drop=None, mac="", api=True):
        self.name, self.password, self.key, self.required, self.md5, self.old, self.deflate = name, password, key, required, md5, old, deflate
        self.fail, self.drop, self.mac, self.api = fail or {}, drop, mac, api
        self.installed, self.seen, self.connections, self.encrypted, self.on_install = None, b"", 0, False, lambda image: None

    async def __aenter__(self):
        self.ota = await asyncio.start_server(self._ota, "127.0.0.1", 0)
        self.web = await asyncio.start_server(self._api, "127.0.0.1", 0)
        self.port, self.api_port = (s.sockets[0].getsockname()[1] for s in (self.ota, self.web))
        return self

    async def __aexit__(self, *_):
        for s in (self.ota, self.web):
            s.close()

    # -- its API: who it is --------------------------------------------------------------------------------------------

    async def _api(self, reader, writer):
        try:
            first = (await reader.readexactly(1))[0]
            if not self.api:
                return
            if self.key:
                if first == 1:
                    said = b"\x01" + self.name.encode() + b"\0" + self.mac.encode() + b"\0"
                    writer.write(b"\x01" + len(said).to_bytes(2, "big") + said)
            elif first == 1:
                writer.write(b"\0\x05\x05xxxxx")
            else:
                field = lambda number, text: bytes([number << 3 | 2, len(text)]) + text.encode()
                for kind, said in ((2, b"\x08\x01\x10\x0a" + field(4, self.name)), (10, field(2, self.name) + field(3, ":".join(self.mac[i:i + 2] for i in range(0, 12, 2))))):
                    writer.write(bytes([0, len(said), kind]) + said)
            await writer.drain()
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    # -- its update ----------------------------------------------------------------------------------------------------

    async def _ota(self, reader, writer):
        self.connections += 1
        self.boxes, self.rest = None, b""

        async def take(count):
            if not self.boxes:
                data = await reader.readexactly(count)
                self.seen += data
                return data
            while len(self.rest) < count:
                head = await reader.readexactly(3)
                data = await reader.readexactly(int.from_bytes(head[1:], "big"))
                self.seen += data
                self.rest += self.boxes[0].open(data)
            data, self.rest = self.rest[:count], self.rest[count:]
            return data

        def say(data):
            if self.boxes:
                data = self.boxes[1].seal(data)
                data = b"\x01" + len(data).to_bytes(2, "big") + data
            writer.write(data)

        def step(name, good):
            say(bytes([self.fail.get(name, good)]))
            if name in self.fail:
                raise Gone
        try:
            await self._update(reader, writer, take, say, step)
        except (Gone, OSError, asyncio.IncompleteReadError, InvalidTag):
            pass
        finally:
            writer.close()

    async def _update(self, reader, writer, take, say, step):
        assert await take(5) == bytes.fromhex("6c26f75c45")
        kind = 1 if self.old else 2
        say(bytes([0, kind]))
        mine = (await take(1))[0]
        extended = bool(mine & 4) and not self.old
        if "features" in self.fail:
            step("features", 0)
        if self.required and mine & 0x0C != 0x0C:
            say(b"\x94")
            return
        flags = (4 if self.key else 0) | (8 if self.deflate and mine & 0x10 else 0)
        say(bytes([0x48, flags]) if extended else b"\x40")
        packed = extended and flags & 8
        if extended and self.key and mine & 8:
            head = await reader.readexactly(3)
            hello = await reader.readexactly(int.from_bytes(head[1:], "big"))
            try:
                answer, *boxes = answer_noise(self.key, b"NoiseOTAInit" + bytes.fromhex("6c26f75c45") + bytes([0, kind, mine, 0x48, flags]), hello[1:])
            except InvalidTag:
                said = b"\x01Handshake MAC failure"
                writer.write(b"\x01" + len(said).to_bytes(2, "big") + said)
                return
            writer.write(b"\x01" + (len(answer) + 1).to_bytes(2, "big") + b"\0" + answer)
            self.boxes = boxes
            self.encrypted = True
        elif self.password is not None:
            make, mark = (hashlib.md5, 1) if self.md5 else (hashlib.sha256, 2)
            nonce = make(b"made up").hexdigest().encode()
            say(bytes([mark]) + nonce)
            theirs = await take(len(nonce))
            if await take(len(nonce)) != make(self.password.encode() + nonce + theirs).hexdigest().encode():
                say(b"\x82")
                return
        step("auth", 0x41)
        if extended:
            assert await take(1) == b"\0"
        size = int.from_bytes(await take(4), "big")
        whole = int.from_bytes(await take(4), "big") if packed else size
        step("prepare", 0x42)
        md5 = await take(32)
        step("md5", 0x43)
        data, told = b"", 0
        while len(data) < size:
            part = await take(min(1024, size - len(data)))
            data += part
            if type(self.drop) is int and len(data) >= self.drop:
                writer.transport.abort()
                raise Gone
            if "write" in self.fail and len(data) > 8192:
                step("write", 0)
            if kind == 2 and (len(data) - told >= 8192 or len(data) == size) and not (len(data) == size and self.drop == "end"):
                told = len(data)
                say(b"\x47")
        image = zlib.decompress(data, wbits=-12) if packed else data
        assert len(image) == whole
        if hashlib.md5(image).hexdigest().encode() != md5:
            say(b"\x8b")
            return
        if self.drop != "end":
            step("end", 0x44)
        self.installed = image
        self.on_install(image)
        if self.drop == "end":
            writer.transport.abort()
            return
        say(b"\x45")
        await writer.drain()
        await take(1)
