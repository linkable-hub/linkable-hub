<!--
SPDX-FileCopyrightText: 2026 Chris Valentino
SPDX-License-Identifier: GPL-3.0-or-later
-->

# The networks file

What "Export config" in the [Home Assistant add-on](../addon/DOCS.md#config) writes without keys, or while a key is changed, for programs that want to read it. With keys it is nothing to
post. It is JSON in UTF-8, at most 1 MiB, with at most 32 networks and 2000 lamps and reserved numbers together. The code is [exporting.py](../addon/lampui/exporting.py).

```
{
 "format": "linkable-hub-networks",
 "version": 1,
 "created": "2026-01-31T12:00:00Z",
 "created_by": "LinkaBLE Hub add-on 0.1.0",
 "keys": true,
 "networks": [{
   "id": "<8 hex digits>",
   "name": "Garden",
   "key": "<8 hex digits>",
   "lamps": [{"number": 1, "name": "Path 1", "light_type": "rgbw", "type": 43169, "device_id": "<12 hex digits>",
              "groups": [1], "bridge": {"id": "<Home Assistant's ID>", "name": "North bridge"}}],
   "groups": [{"number": 1, "name": "Path"}],
   "reserved": [{"reason": "removed", "removed_at": 1767225600000, "number": 2, "name": "Path 2", ...}],
   "key_change": {"key": "<8 hex digits>", "started_at": 1767225600000, "back": false, "ending": false,
                  "lamps": [{"number": 1, "state": "heard"}],
                  "bridges": [{"id": "<Home Assistant's ID>", "name": "North bridge", "old_number": 1, "new_number": 2, "done": false, "left_out": false}]}
 }]
}
```

- **Refuse a `version` you do not know.** Ignore fields you do not know: a new field does not change the version.
- Hex digits are lower case. `null` means not known. This goes for `key`, `light_type`, `type`, `device_id` and `bridge`.
- `number`: 1 to 255, once per network. `light_type`: `rgbw`, `rgbcw`, `rgb`, `cct` or `dimmable`. `type`: the lamp's device type number.
- `id` stays the same as long as the network is in the add-on. Two networks with the same `key` are the same network.
- `reserved`: numbers that may still be in use. `removed` is a lamp taken off the list without a reset, with the fields of a lamp and the time in
  milliseconds since 1970. `pairing_unclear` has only `number`, `device_id` and `bridge`: nobody knows whether that lamp took the number.
- `other_key` is `true` for a removed lamp that was left behind when the network got another key. It is on none of the keys in the file.
- `key_change` is only there while the network gets another key. `key` of the network is then the old one, that of `key_change` the new one. **A lamp in
  `lamps` with the state `heard` or `said` (the user saw it react) has the new key;** with `tried`, `unclear` or
  `noted` (an earlier file said that it has the new key) it may have either; every other lamp has the old one. All this was true when the file was made: a lamp can have moved since. With `back`, the
  lamps are on their way back to the old key. `old_number` and `new_number` are the numbers of the keys at that bridge, or `null` if the add-on has not found them out. A program that ignores this field reads the old key, and
  does not reach the lamps that have moved; versions of the add-on from before it do that too.
- A bridge `id` only means something in the Home Assistant that wrote the file. Anywhere else, treat it as not known.
- With `"keys": false` there is no `key`, `device_id` or bridge `id`, also not in `key_change`. `key_saved` says whether the add-on has the key. A key of these networks or what looks like a network address
  is taken out of the names.

## With a password

`format` and `version` stay readable. The rest is the JSON above, encrypted:

```
{"format": "linkable-hub-networks", "version": 1, "protected": {
  "kdf": "scrypt", "n": 32768, "r": 8, "p": 3, "salt": "<base64, 16 bytes>",
  "cipher": "aes-256-gcm", "nonce": "<base64, 12 bytes>", "data": "<base64>"}}
```

The key is scrypt of the password (Unicode NFC, UTF-8), 32 bytes. `data` ends with the 16-byte tag. The additional data is the text
`linkable-hub-networks/1`. In version 1 the scrypt numbers are always these: refuse others, because a file could ask for all your memory.

## The config

What "Export config" writes with "Everything". The name in `format` is from when it was called a backup. It is for the add-on itself; other programs should read the networks above. It always has the keys. At most 16 MiB.
The code is [backup.py](../addon/lampui/backup.py).

```
{"format": "linkable-hub-backup", "version": 1, "created": "2026-01-31T12:00:00Z", "created_by": "LinkaBLE Hub add-on 0.2.0",
 "bridges": [{"id": "<Home Assistant's ID>", "name": "North bridge", "mac": "be284a000001" or null, "node": "ble_bridge_north" or null}],
 "lights": {"light.oak_1": {"bridge": "<Home Assistant's ID>", "ref": ["id", "0", "oak_1"]}}, "saved": {...}, "networks": {...}, "picture": "<base64 of a JPEG>" or null}
```

- `bridges`: those that the add-on shows, at most 256. `name` is `null` if it isn't known, and empty for the lights of this computer's Bluetooth. In files without
  this field (from before 0.2.0-beta.6) they are the entries of `saved.bridges` that are `added`.
- `mac` and `node` are the bridge's hardware address and node name. A new installation of Home Assistant gives every bridge another ID. Then it is known by the
  address, or by the node name if only one bridge has it on both sides. `lights` says for each light in `saved` what names it at its bridge: `["id", sub-device, object ID]`,
  `["name", sub-device, name]`, or `["own", network, number]` with an empty `bridge` for this computer's Bluetooth. Files without these fields go by the IDs only.
  Only this file has the address: an export without keys and the support bundle don't.
- `saved` and `networks` are the add-on's own files `saved.json` and `networks.json`, described by [store.py](../addon/lampui/store.py) and
  [networks.py](../addon/lampui/networks.py). There is never a key change or a pairing in it.
  A newer `version`, of the file or of `networks`, is refused with the advice to update the add-on.
- When it is read, each entry of `saved` is checked as at the add-on's start, and one that makes no sense is left out, also an ID over 600 characters or a text over 255. A table with more than 5,000 entries is refused, and the add-on writes none. If `networks` or `picture` is wrong, the whole file is refused.
- With a password it looks like the networks file with one, with `linkable-hub-backup/1` as the additional data.
