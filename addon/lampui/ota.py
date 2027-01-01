# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Sends firmware to a bridge over Wi-Fi, the way ESPHome does it (its "native OTA", port 3232), and asks a device who it is.

Written from the protocol, not from ESPHome's code. Known here: version 1 and 2, no password, a password (SHA-256, and MD5 for older firmware),
encryption with the API key (Noise NNpsk0, as `ota: encryption:` wants it), and compression. Left out: the way over UDP, and everything that is not
the firmware itself (partition table, boot loader). Nothing here is logged, and no message has anything of the secret or of the file.
"""
import asyncio
import base64
import binascii
import contextlib
import hashlib
import hmac
import secrets
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

PORT, API_PORT = 3232, 6053
CONNECT_S, SETUP_S, DATA_S, ASK_S = 20, 60, 160, 5          # seconds; the bridge may erase its flash before it answers
MAGIC = bytes.fromhex("6c26f75c45")
BLOCK, FRAME = 8192, 1024                                   # the bridge confirms each block; most of it that fits in an encrypted frame
SHA256, EXTENDED, NOISE, DEFLATE = 0x02, 0x04, 0x08, 0x10   # what this side can do
NOISE_THERE, DEFLATE_THERE = 0x04, 0x08                     # what the bridge can do
OK, FLAGS, MD5_AUTH, SHA_AUTH, AUTH_OK = 0x00, 0x48, 0x01, 0x02, 0x41
PREPARED, SUM_OK, RECEIVED, ENDED, BLOCK_OK = 0x42, 0x43, 0x44, 0x45, 0x47
WINDOW = 12                                                 # bits: the bridge unpacks with 4 KB

LOST = "The connection to the bridge broke."
NO_SPACE = "The bridge has not enough space for this firmware."
REFUSED = "The bridge could not store the firmware."
WRONG = "The bridge did not take the key or password. Check it in the bridge's configuration."
DAMAGED = "The firmware arrived damaged."
HALF = "The bridge says that a part of its flash is only half written, so it may not start again. Leave it plugged in, and look at its log in ESPHome."
ERRORS = {
    0x80: "The bridge says that this is not valid firmware for it.", 0x81: REFUSED, 0x82: WRONG, 0x83: REFUSED, 0x84: "The bridge refused this firmware. It may be for another chip.",
    0x85: "The bridge has to start once more before it takes an update. Unplug it, wait 10 seconds and plug it in. Then try again.",
    0x86: REFUSED, 0x87: REFUSED, 0x88: NO_SPACE, 0x89: NO_SPACE, 0x8A: "The bridge has no room to keep a second firmware, so it can only be flashed with a USB cable.",
    0x8B: DAMAGED, 0x8C: NO_SPACE, 0x8D: "The bridge only takes signed firmware, and did not accept the signature of this file.",
    0x8E: "The bridge does not take this kind of update over Wi-Fi.",
    # These four are about parts of the flash that the add-on never sends.
    0x8F: "The bridge did not accept a new partition table.", 0x90: HALF, 0x91: "The bridge did not accept a new boot loader.", 0x92: HALF,
    0x93: "The bridge has downgrade protection, and this file has an older project version than the one that runs.",
    0x94: "This bridge only takes encrypted updates. Type its encryption key (key: under api: or ota: in its configuration).",
    0x95: "The bridge is busy with another update. Wait a minute, then try again.",
    0xFF: "The bridge says that something went wrong, but not what. Its log in ESPHome may tell.",
}


class OtaError(Exception):
    """The text is shown to the user. sent: the whole firmware was on its way, so the bridge may have taken it.
    keeps: the bridge goes on with the firmware it has."""

    def __init__(self, text, sent=False):
        super().__init__(text)
        self.sent, self.keeps = sent, text != HALF


# -- encryption --------------------------------------------------------------------------------------------------------

def key_of(secret):
    """The 32 bytes of an ESPHome encryption key, or None: then it is a password."""
    try:
        raw = base64.b64decode(secret or "", validate=True)
    except (binascii.Error, ValueError):
        return None
    return raw if len(raw) == 32 else None


class Cipher:
    def __init__(self, key):
        self.key, self.count = ChaCha20Poly1305(key), 0

    def _nonce(self):
        self.count += 1
        return bytes(4) + (self.count - 1).to_bytes(8, "little")

    def encrypt(self, data, also=b""):
        return self.key.encrypt(self._nonce(), data, also)

    def decrypt(self, data, also=b""):
        return self.key.decrypt(self._nonce(), data, also)


class Noise:
    """The side that begins of Noise_NNpsk0_25519_ChaChaPoly_SHA256 (noiseprotocol.org, revision 34)."""
    NAME = b"Noise_NNpsk0_25519_ChaChaPoly_SHA256"

    def __init__(self, psk, prologue):
        self.chain = self.hash = hashlib.sha256(self.NAME).digest()
        self._mix(prologue)
        self.psk, self.own, self.cipher = psk, X25519PrivateKey.generate(), None

    def _mix(self, data):
        self.hash = hashlib.sha256(self.hash + data).digest()

    def _derive(self, data, count):
        secret, out, last = hmac.digest(self.chain, data, "sha256"), [], b""
        for i in range(1, count + 1):
            last = hmac.digest(secret, last + bytes([i]), "sha256")
            out.append(last)
        return out

    def _mix_key(self, data):
        self.chain, key = self._derive(data, 2)
        self.cipher = Cipher(key)

    def hello(self):
        self.chain, mixed, key = self._derive(self.psk, 3)
        self._mix(mixed)
        self.cipher = Cipher(key)
        public = self.own.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self._mix(public)
        self._mix_key(public)
        tag = self.cipher.encrypt(b"", self.hash)
        self._mix(tag)
        return public + tag

    def answer(self, data):
        """Returns the ciphers (to send, to receive). InvalidTag: the other side has another key."""
        public = data[:32]
        self._mix(public)
        self._mix_key(public)
        self._mix_key(self.own.exchange(X25519PublicKey.from_public_bytes(public)))
        self.cipher.decrypt(data[32:], self.hash)
        return tuple(Cipher(key) for key in self._derive(b"", 2))


# -- the connection ----------------------------------------------------------------------------------------------------

class Link:
    """A connection to the bridge, encrypted from secure() on."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.out = self.into = None
        self.buffer, self.wait_s, self.sent = b"", SETUP_S, False

    def lost(self):
        return OtaError(LOST, self.sent)

    async def _exactly(self, count):
        try:
            return await asyncio.wait_for(self.reader.readexactly(count), self.wait_s)
        except (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            raise self.lost() from None

    async def _frame(self):
        mark, high, low = await self._exactly(3)
        if mark != 1 or not high + low:
            raise self.lost()
        return await self._exactly(high << 8 | low)

    async def take(self, count):
        if not self.into:
            return await self._exactly(count)
        while len(self.buffer) < count:
            try:
                self.buffer += self.into.decrypt(await self._frame())
            except InvalidTag:
                raise self.lost() from None
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    async def send(self, data):
        """One field at a time: encrypted, each needs a frame of its own."""
        if self.out:
            data = b"".join(self._framed(self.out.encrypt(data[i:i + FRAME])) for i in range(0, len(data), FRAME))
        try:
            self.writer.write(data)
            await asyncio.wait_for(self.writer.drain(), self.wait_s)
        except (OSError, asyncio.TimeoutError):
            raise self.lost() from None

    @staticmethod
    def _framed(data):
        return b"\x01" + len(data).to_bytes(2, "big") + data

    async def expect(self, *wanted):
        answer = (await self.take(1))[0]
        if answer not in wanted:
            raise OtaError(ERRORS.get(answer, "The bridge gave an answer that the add-on does not know."))
        return answer

    async def secure(self, key, prologue):
        noise = Noise(key, prologue)
        await self.send(self._framed(b"\0" + noise.hello()))
        answer = await self._frame()
        if answer[0] != 0:
            raise OtaError(WRONG)
        try:
            self.out, self.into = noise.answer(answer[1:])
        except (InvalidTag, ValueError):
            raise OtaError(WRONG) from None


async def _open(address, port, wait_s):
    return await asyncio.wait_for(asyncio.open_connection(address, port), wait_s)


async def _close(writer):
    writer.close()
    with contextlib.suppress(OSError, asyncio.TimeoutError):
        await asyncio.wait_for(writer.wait_closed(), 2)


# -- sending firmware --------------------------------------------------------------------------------------------------

async def upload(address, port, image, secret, progress):
    """address: an IP address that was checked. secret: the encryption key, the password or None. progress(part from 0 to 1).
    Comes back when the bridge has taken the firmware and is about to start again, or raises OtaError."""
    try:
        reader, writer = await _open(address, port, CONNECT_S)
    except ConnectionRefusedError:
        raise OtaError("The bridge takes no update there. Its configuration may have no ota: with platform: esphome, or another port.") from None
    except (OSError, asyncio.TimeoutError):
        raise OtaError("The bridge cannot be reached at this address.") from None
    try:
        await _upload(Link(reader, writer), image, secret, progress)
    finally:
        await _close(writer)


async def _upload(link, image, secret, progress):
    await link.send(MAGIC)
    await link.expect(OK)
    kind = (await link.take(1))[0]
    if kind not in (1, 2):
        raise OtaError("This bridge wants updates in a way that the add-on does not know.")
    key = key_of(secret)
    mine = SHA256 | EXTENDED | DEFLATE | (NOISE if key else 0)
    await link.send(bytes([mine]))
    answer, theirs = (await link.take(1))[0], 0
    if answer in ERRORS:
        raise OtaError(ERRORS[answer])
    extended = answer == FLAGS
    if extended:
        theirs = (await link.take(1))[0]
    if key and not theirs & NOISE_THERE:             # never without it after all: somebody in between could have taken the offer away
        raise OtaError("This bridge does not offer encrypted updates. Leave the key empty to send the firmware without encryption.")
    if key:
        await link.secure(key, b"NoiseOTAInit" + MAGIC + bytes([OK, kind, mine, FLAGS, theirs]))
    await _log_in(link, secret)
    packed = extended and theirs & DEFLATE_THERE
    data = await asyncio.to_thread(_pack, image) if packed else image
    link.wait_s = DATA_S
    if extended:
        await link.send(b"\0")                       # the firmware itself, and nothing else of the flash
    await link.send(len(data).to_bytes(4, "big"))
    if packed:
        await link.send(len(image).to_bytes(4, "big"))
    await link.expect(PREPARED)
    await link.send(hashlib.md5(image, usedforsecurity=False).hexdigest().encode())
    await link.expect(SUM_OK)
    for start in range(0, len(data), BLOCK):
        link.sent = start + BLOCK >= len(data)       # from here on a broken connection does not say whether the bridge has it all
        await link.send(data[start:start + BLOCK])
        if kind == 2:
            await link.expect(BLOCK_OK)
        progress(min(1, (start + BLOCK) / len(data)))
    await link.expect(RECEIVED)
    await link.expect(ENDED)
    with contextlib.suppress(OtaError):              # the bridge has said that it is done, and starts again with or without this
        await link.send(bytes([OK]))


def _pack(image):
    packer = zlib.compressobj(9, zlib.DEFLATED, -WINDOW)
    return packer.compress(image) + packer.flush()


async def _log_in(link, secret):
    asked = await link.expect(AUTH_OK, SHA_AUTH, MD5_AUTH)
    if asked == AUTH_OK:
        return
    if not secret:
        raise OtaError("This bridge wants its OTA password.")
    make = hashlib.sha256 if asked == SHA_AUTH else hashlib.md5
    size = make().digest_size
    theirs, mine = await link.take(2 * size), secrets.token_hex(size).encode()
    await link.send(mine)
    await link.send(make(secret.encode() + theirs + mine).hexdigest().encode())
    await link.expect(AUTH_OK)


# -- who is there ------------------------------------------------------------------------------------------------------

async def who(address, port=API_PORT):
    """(the name of the node, its hardware address as 12 hex digits or None) as ESPHome's API tells everyone who asks, or None: no answer."""
    for ask in (_who_secure, _who_plain):
        try:
            reader, writer = await _open(address, port, ASK_S)
        except (OSError, asyncio.TimeoutError):
            return None
        try:
            found = await asyncio.wait_for(ask(reader, writer), ASK_S)
        except (OSError, asyncio.IncompleteReadError, asyncio.TimeoutError, UnicodeDecodeError, ValueError):
            found = None
        finally:
            await _close(writer)
        if found:
            return found
    return None


async def _who_secure(reader, writer):
    """With encryption the bridge tells its name before anything is secret."""
    writer.write(b"\x01\0\0")
    mark, high, low = await reader.readexactly(3)
    if mark != 1:
        return None                                  # no encryption there
    said = await reader.readexactly(high << 8 | low)
    name, _, rest = said[1:].partition(b"\0")
    return (name.decode(), _address(rest.partition(b"\0")[0].decode())) if said[:1] == b"\x01" and name else None


async def _who_plain(reader, writer):
    writer.write(b"\0" + bytes([6, 1]) + b"\x0a\x00\x10\x01\x18\x0a" + b"\0\0\x09")     # hello, with version 1.10 of the API, and: what are you
    for _ in range(8):
        if (await reader.readexactly(1))[0] != 0:
            return None
        size, kind = await _varint(reader), await _varint(reader)
        said = await reader.readexactly(size) if size <= 65536 else None
        if said is None:
            return None
        if kind == 10:                               # what it is: 2 is the name, 3 the hardware address
            texts = dict(_texts(said))
            return (texts[2].decode(), _address(texts.get(3, b"").decode())) if texts.get(2) else None
    return None


def _address(text):
    plain = text.replace(":", "").lower()
    return plain if len(plain) == 12 and not set(plain) - set("0123456789abcdef") else None


async def _varint(reader):
    value = shift = 0
    while shift < 35:
        byte = (await reader.readexactly(1))[0]
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value
        shift += 7
    raise ValueError


def _texts(said):
    """(number, bytes) of the fields of a protobuf message that have a length."""
    at = 0

    def number():
        nonlocal at
        value = shift = 0
        while True:
            byte = said[at] if at < len(said) else None
            if byte is None or shift > 63:
                raise ValueError
            at += 1
            value |= (byte & 0x7F) << shift
            if byte < 0x80:
                return value
            shift += 7
    while at < len(said):
        field = number()
        if field & 7 == 0:
            number()
        elif field & 7 == 2:
            size = number()
            yield field >> 3, said[at:at + size]
            at += size
        elif field & 7 in (1, 5):
            at += 8 if field & 7 == 1 else 4
        else:
            raise ValueError
