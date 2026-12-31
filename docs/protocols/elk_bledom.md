# ELK-BLEDOM protocol (`elk_bledom`)

ELK-BLEDOM is a family of Bluetooth lamps and LED strips, called after the name many of them advertise. MELK lamps, such as
the MELK-OA21, belong to it. **Only a MELK-OA21 is tested with this firmware.** Lamps that advertise as `ELK-...` are the same
family, not tested ([what differs](#the-elk-bledom-family)). "MELK" below means lamps that advertise that name.

Notes from observing the official apps ("Magic Lantern", "LotusLamp X") and testing on real lamps.
Each fact is marked **verified on hardware**, **seen in app traffic**, or **unverified**.

## From melk to elk_bledom

Up to 0.1.0 this component was called `melk`. **Your config with the old name keeps working, and you don't have to change
anything.** ESPHome shows one line that there is a new name. Entities, their IDs and saved states stay the same with either
name. To change to the new one, replace these:

| Up to 0.1.0 | Now |
|---|---|
| `packages/melk.yaml` | `packages/elk_bledom.yaml` |
| `components: [melk]` | `components: [elk_bledom]` |
| `melk:` | `elk_bledom:` |
| `platform: melk` | `platform: elk_bledom` |
| `melk_id: melk_controller` | `elk_bledom_id: elk_bledom_controller` |
| `id(melk_controller)` in lambdas | `id(elk_bledom_controller)` |
| `id(self_test).start_melk(...)` | `id(self_test).start_elk_bledom(...)` |

Change all of them together: `melk:` and `elk_bledom:` in one config are refused, because they are the same block.
Use only one of the packages `elk_bledom.yaml` and `melk.yaml`, too.

Two things have the new name with either config: the log tag (`elk_bledom` instead of `melk`, if you set a level for it under
`logger: logs:`), and the line `protocol:` in a self-test report.

**In Home Assistant nothing is renamed.** The actions are still `melk_write`, `melk_read`, `melk_scan`, `melk_disconnect` and
`melk_self_test`, and the events `esphome.melk_seen` and `esphome.melk_scan_done`. Your automations keep working, and the add-on
works with older and newer bridges.

## Connection

- Lamps advertise as `MELK-<model>` followed by spaces and the last byte of the MAC, e.g. `MELK-OA21   2A`.
  Public address, no service UUIDs in the advertisement.
- Plain GATT, no pairing or encryption: service `0xFFF0`, write characteristic `0xFFF3`
  (write without response), notify characteristic `0xFFF4`. **Verified.**
- Reading `0xFFF3` returns a 22-byte "last response" buffer (for example a board ID string, or the answer to the last query). **Verified.**
- The lamp does not acknowledge writes, and no way to read its state (power, color, brightness) has been found. The
  official apps don't read it either. One place is still unchecked: the notify characteristic
  ([below](#not-supported--unknown)). Treat state as assumed.

## MELK scan (signal per bridge)

`melk_scan` (action in `packages/elk_bledom.yaml`, `seconds` 1 to 30) is read-only: a passive scan that lists the MELK
lamps a bridge hears and how well. Run it on each bridge to compare their signal to each lamp and decide which
bridge commands which lamp. It needs no `light:` entry, so a listen-only bridge can run it with an empty `elk_bledom:` block.

- **Nothing on air.** Passive scan (no scan requests), no connection, no write, no read. Scan parameters: 25 ms
  every 50 ms (FastCon's pairing duty), duplicate filter off so every advert is an RSSI sample.
- **Which adverts count:** a local name starting with `MELK`, or an address in the `BE:28:4A` block (`match`
  `name` or `oui`), or an address already in the table. MELK lamps carry no service UUID in their adverts, so
  there is no UUID match. Whether the name is in the advert itself or only in the scan response is
  **unverified**; a passive scan never gets a scan response, so a lamp heard without its name shows as
  `match: oui` with an empty name.
- **Results:** per lamp one log line and one Home Assistant event `esphome.melk_seen` (address, name,
  rssi_min, rssi_avg (one decimal), rssi_max, count, match), one per loop pass, then a summary line and
  `esphome.melk_scan_done` (status `done`, `refused` or `failed`, reason, seconds, lamps, adverts, others,
  dropped). Home Assistant adds the device_id, which tells the bridges apart. At most 16 lamps are kept;
  adverts from further lamps are counted in `dropped`.
- **A connected lamp is not counted:** a MELK lamp accepts one connection and (like most peripherals) stops
  advertising while connected, so the lamp a bridge holds (stay-connected mode) does not show up in that
  bridge's scan. The scan's start line says which lamp is connected; run `melk_disconnect` first to include it.
  **Unverified** on hardware.

**Sharing the scanner.** ESP32 has one Bluedroid scanner. FastCon starts its own scans (pairing, `listen`, the
listen after a query with `query_listen`, `pairing_watch`) with its own parameters; esp32_ble hands every scan
result to every component that registered for them, but the parameters and start/stop belong to whoever
started the scan. So only one scans at a time, wired by `components/elk_bledom/__init__.py` when both components are
in the firmware:

- `melk_scan` is refused (event status `refused`, log line with the reason) while FastCon pairs, listens or runs
  its pairing-watch scan. With `pairing_watch: true` that scan runs all the time, so `melk_scan` never runs.
- While a MELK scan runs (at most 30 s), FastCon refuses `start_pairing`, `pair_device` and `listen` with a log
  line, and the listen that follows a query is skipped (the query still goes out; its replies are not heard).
  The pairing watch starts its scan again once the MELK scan ends.
- MELK connections: a scan is refused while a MELK connection is being set up (connecting, discovering
  services, disconnecting). A held link is fine: the scan runs beside it, and the connected lamp keeps being
  written. While the scan runs, no new MELK connection is opened: a command for another lamp, or a
  stay-connected reconnect, waits until the scan ends.

## Latency (how this firmware sends a light change)

**Which frames.** No frame carries color and brightness together: byte 7 of the color frame is a mode
(`10` RGB, `20` HSV), and the official app sends color and brightness as separate frames (seen in app
traffic). The bridge remembers what it last sent on the current connection:

- Lamp known to be on: only what changed, color first (the visible part), then brightness. No power-on
  frame.
- The same state commanded again: the full sequence (power on, color, brightness). Transitions (fades,
  flash) don't count as repeats: ESPHome writes the light on every loop pass of a transition, and passes
  that repeat the previous 8-bit color and whole-percent brightness are dropped. The final write of a
  transition that changed something is dropped only if exactly that state was already sent on this link (so a
  step that failed or was dropped is repaired at the end). A repeat command with a transition length sends the full state once,
  when the transition ends.
- Lamp off, or its state unknown: power on, color, brightness. Power on goes first because the app always
  sends it before a color after an off (seen in app traffic); whether a color frame alone turns the lamp on
  is **unverified**, so the firmware does not rely on it.
- Off: always the power-off frame.

"Unknown" means a new connection (every connect and disconnect), or a raw write, effect or brightness-only
frame since, or a job that failed part-way. So the first command after a reconnect always sends the full
sequence.

**What the bridge can't see.** The bridge gets no reports from the lamp, so while connected the bridge does not notice
changes made with the lamp's RF remote (the phone app can't connect while the bridge holds the link). A
following change is then sent as a delta against what the bridge believes, which can leave the lamp partly
wrong (for example a brightness change keeps the remote's color). Stay-connected mode (below) makes this
window as long as the link lasts. To repair the lamp: command the same state again (sent in full), run the
`melk_disconnect` action (the next command reconnects and sends the full state), or switch it off and on.

**Spacing between frames.** Frames are written without response (Write Command), so the lamp never
acknowledges them. ESP-IDF's "write complete" event for this write type (Bluedroid `gatt_act_write`) only
means the frame was handed to the Bluetooth controller, so chaining on it would not prove the lamp took
the frame; the firmware keeps a fixed pause (`write_spacing`, default **100 ms, unchanged**). Evidence for
lower values: in the two app captures (2025-12-16, MELK-OA21) the app writes two frames to one lamp
5.5-17.5 ms apart (mode then effect, color then off; 7 cases), while its color slider sends one frame per
100 ms (probably where 100 ms came from). Older notes say "about 50 ms" without a source. `write_spacing:
20ms` is therefore a reasonable opt-in, **not yet verified on hardware with this firmware**. With the
defaults, while connected and with a known state, a color change goes out at once and a combined color +
brightness change finishes 100 ms later. A full sequence (first command on a new link, e.g. after an idle
disconnect, off to on, or a repeated state) is unchanged: power on, then color 100 ms later, then brightness
200 ms later, after the connect itself.

**Staying connected.** Connecting takes about 1.4 s (measured), which dominates the first command after an
idle disconnect. `idle_timeout: 0s` keeps the link to the lamp used last and reconnects by itself after a
drop: 1 s after a link that held at least 30 s; after a link that dropped sooner, or a failed try, the wait
doubles each time up to 60 s. Each reconnect gets one try (one `reconnect_failed` status when it fails),
which can take up to the stack's 20 s connect timeout; a command for another lamp waits for it. After Bluetooth is
disabled and enabled again with nothing queued, stay-connected resumes only on the next command. Trade-offs: the connection slot
is held all the time, and the lamp accepts one connection, so its phone app can't connect while the bridge
holds it (use the `melk_disconnect` action to let the app in; the bridge reconnects on the next command).
Before this change `0s` meant "disconnect right after each command".

**Failed links.** With any `idle_timeout`, a write or read that fails because the stack has no connection
(`ESP_ERR_INVALID_STATE`) closes the link, since it may be dead without a disconnect event; other errors
(`ESP_FAIL` = congested) close it only after three in a row. The command that failed is dropped (`write_failed`);
the next one opens a new link. Not tried on a real dead link yet.

**Several lamps.** The bridge connects to one lamp at a time. A command gets two connect attempts, and a newer
light state for the same lamp starts that count again. After each failed attempt, commands for other lamps go
first, so each lamp that is switched off delays them by one attempt (up to 20 s), however often it is commanded.
Not tried on lamps yet.

**`on_status` automations** may call any MELK action, including `melk_disconnect` and a re-send. Statuses are
delivered after the controller has finished its step; a status caused by the automation itself comes on the next
loop pass. A re-send on every failure is therefore safe for the bridge, but it repeats for as long as the lamp fails.

## Frame format

Every command is 9 bytes: `7E LL CC d0 d1 d2 d3 d4 EF`. `LL` varies per command and is part of its
identity. Unused bytes are `FF`.

| Function | Bytes | Notes |
|---|---|---|
| Power on (RGB channel) | `7E 04 04 F0 00 01 FF 00 EF` | **verified** |
| Power off | `7E 04 04 00 00 00 FF 00 EF` | **verified** |
| RGB color | `7E 07 05 03 RR GG BB 10 EF` | **verified** |
| Brightness | `7E 04 01 LL 01 FF FF 00 EF` | LL 0-100; **verified** (10% visibly dimmer; mode byte `01` or `FF` both work) |
| Effect speed | `7E 04 02 SS FF FF FF 00 EF` | 0-100; seen in app traffic |
| Built-in effect | `7E 05 03 NN 06 FF FF 00 EF` | NN 1-212; seen in app traffic |
| Built-in scene | `7E 05 31 NN 07 FF FF 01 EF` | NN 1-28 (11 = Rainbow, **verified**) |
| Clock sync | `7E 07 83 HH MM SS WD FF EF` | WD 0 = Sunday; unverified |
| Pixel count | `7E 07 21 LO HI 00 FF 00 EF` | **verified**; stored by the lamp. MELK-OA21 = 53 pixels |

Built-in scenes 1-28: Sunrise, Sunset, Birthday, Candlelight, Fireworks, Party, Datiny, Starry sky,
Romantic, Disco, Rainbow, Movie, Christmas, Flowing, Sleeping, Ocean, Forest, Reading, Working, Dazzle,
Gentle, Wedding, Snow, Fire, Lightning, Valentine's Day, Hallowmas, Warning.

Avoid unless you know what you are doing: the pixel-count command and the wire-order command
`7E 06 81 a b c FF 00 EF` change stored settings; a wrong wire order swaps colors.

### Raw writes: live commands only (`allow_persistent_commands`)

Unless the `elk_bledom:` block sets `allow_persistent_commands: true` (default `false`, same option name as FastCon's),
the `melk_write` action sends only the live commands below (an allowlist, like FastCon's raw `send_inner`, which is
refused outright without the option). One frame that is not on the list refuses the whole request: nothing of it is
sent, the status is `refused_persistent`, and a warning names the frame and its command ("the pixel count command
(0x21)", "an unknown command (0x99)"). The lists are `ELK_BLEDOM_LIVE_COMMANDS` and `ELK_BLEDOM_GATED_COMMANDS` in
`components/elk_bledom/elk_bledom_frames.h`.

Allowed (byte 2 of `7E LL CC ..`, any `LL`):

| Command | Function |
|---|---|
| `0x01` | brightness |
| `0x02` | effect speed |
| `0x03` | built-in effect |
| `0x04` | power on / off |
| `0x05` | RGB color |
| `0x31` | built-in scene |
| `0x36` | scene DIY support query (the answer is read from `0xFFF3`) |

Scene DIY frames `7E 32` / `7E 33` / `7E 34` are allowed as a whole: their byte 2 is data (a length, a color, a
mode), not a command. Caution: an upload that was cut off by a disconnect once left the lamp ignoring later uploads
even after a power cycle (see "Open issue" under [Custom color patterns](#custom-color-patterns-scene-diy)); send DIY
uploads only while the connection is stable.

Refused without the option:

| Frame | Why |
|---|---|
| `0x21` pixel count, `7E 07 21 LO HI 00 FF 00 EF` | stored by the lamp (**verified**) |
| `0x81` wire order, `7E 06 81 a b c FF 00 EF` | stored; a wrong order swaps colors |
| `0x83` clock sync, `7E 07 83 HH MM SS WD FF EF` | sets the lamp clock its timers run on (FastCon gates its time sync the same way) |
| any other command | not documented here, so its effect is unknown |
| any 21-byte `AA .. 55` frame | see "Other frame forms": this firmware can't decode them, so the command can't be checked |

The light platform's own frames (power, color, brightness, effects, scenes) never go through this check.

## Other frame forms

The parser also accepts 21-byte frames `AA .. 55`. These are an older variant seen in app traffic;
nothing in this firmware generates them and they are unverified on hardware. Their payload is encrypted and this
firmware has no decoder, so `melk_write` refuses them unless `allow_persistent_commands: true` (their command could
change stored settings).

## Custom color patterns ("scene DIY")

The LotusLamp X app has a multi-color upload that MELK-OA21 accepts even though the app does not offer it
for that model. **Partly verified, see the open issue below.**

1. Query: write `7E 07 36 FF FF FF FF 00 EF`, then read `0xFFF3`. A reply with byte 7 = `0x88` means DIY
   is supported; byte 3 is the maximum number of colors (MELK-OA21: `0x14` = 20).
2. Start: `7E 32 LEN_LO LEN_HI SUM_HI SUM_LO FF FF EF`, LEN = colors × 3.
3. Colors, two per frame: `7E 33 R1 G1 B1 R2 G2 B2 NN`, NN counting from `01`. An odd last color is
   padded with `FF FF FF`. Note these frames end with the sequence number, not `EF`.
4. End: `7E 34 MODE GRADIENT SPEED FF FF FF EF`. MODE 0 static, 1 breathe, 2 strobe, 3 forward flow,
   4 reverse flow, 5 closing, 6 opening, 7/8 chase, 9/10 stacking. GRADIENT 0-2, SPEED 0-100.
5. SUM is the 16-bit sum of every byte of every frame (start frame with the SUM bytes set to 0), written
   high byte first.

Observed on MELK-OA21: MODE 0 steps the whole tube through the colors over time; MODE 3 lays them out
along the tube and keeps them moving (even at speed 0). Sending steps 2-3 first and the end frame later
(same connection) worked once on one lamp (observed once, not repeated) as a "pre-load, then switch instantly" mechanism.

**Open issue:** after an upload was split across a disconnect, later uploads were ignored, even after a
power cycle, while plain commands kept working. Cause unknown. Per-pixel live control (WLED / xLights)
has not been found.

## Not supported / unknown

- No per-LED live command found in either app for MELK-OA21.
- Whether the lamp ever sends notifications on `0xFFF4` (for example after an RF-remote change) is unknown. The Magic
  Lantern app never subscribes to them, so its traffic can't show it. The test: subscribe, use the lamp's remote, and see
  if anything arrives.

## The ELK-BLEDOM family

These lamps share the same characteristics (write `0xFFF3`, notify `0xFFF4`) and the same 9-byte frames `7E .. EF`. The models differ
in a few bytes. The table compares the frames this firmware sends with those that
[elkbledom](https://github.com/dave-code-ruiz/elkbledom), a Home Assistant integration, lists per model
([models.json](https://github.com/dave-code-ruiz/elkbledom/blob/1a8a89510f203445f976b1bc835efb11acba1e75/custom_components/elkbledom/models.json),
read on 2026-12-31). **Everything below the first row is unverified here:** I have only a MELK-OA21. What is verified in the
first row is under [Frame format](#frame-format).

| Advertised name | On | Off | Color | Brightness | Effect |
|---|---|---|---|---|---|
| **MELK-OA21, this firmware** | `7E 04 04 F0 00 01 FF 00 EF` | `7E 04 04 00 00 00 FF 00 EF` | `7E 07 05 03 RR GG BB 10 EF` | `7E 04 01 LL 01 FF FF 00 EF` | `7E 05 03 NN 06 FF FF 00 EF` |
| MELK-OA21, elkbledom | same | same | `7E 00 05 03 RR GG BB 00 EF` | same | same |
| MELK-OF21 | `7E 07 04 FF 00 01 02 01 EF` | `7E 07 04 00 00 00 02 01 EF` | same | `7E 04 01 LL 01 FF 02 01 EF` | `7E 07 03 NN 06 FF FF 00 EF` |
| ELK-BLEDOM, first entry | same | same | `7E 07 05 03 RR GG BB 0A EF` | `7E 04 01 LL 01 FF 02 01 EF` | `7E 07 03 NN 03 FF FF 00 EF` |
| ELK-BLEDOM, second entry | `7E 00 04 F0 00 01 FF 00 EF` | `7E 00 04 00 00 00 FF 00 EF` | `7E 00 05 03 RR GG BB 00 EF` | `7E 00 01 LL FF 00 FF 00 EF` | `7E 00 03 NN 03 00 00 00 EF` |
| ELK-BLEDOB, ELK-BLEDOM0E | `7E 07 04 FF 00 01 02 01 EF` | `7E 07 04 00 00 00 02 01 EF` | `7E 07 05 03 RR GG BB 0A EF` | `7E 04 01 LL 01 FF 02 01 EF` | `7E 07 03 NN 03 FF FF 00 EF` |
| ELK-BLEDDM | same | same | `7E 00 05 03 RR GG BB 00 EF` | `7E 04 01 LL FF 00 FF 00 EF` | `7E 05 03 NN 03 FF FF 00 EF` |

"Same" means the same bytes as in the first row.

What that says about an ELK lamp:

- **On, off, color and brightness** have the same command byte, and the color and brightness values sit in the same place. The other
  bytes differ. Whether a lamp cares about them is unknown.
- **Effects** have a category in the fifth byte: `06` for MELK models, `03` for ELK models. Our effect list is the MELK one, so expect it to be
  wrong on an ELK lamp.
- **elkbledom lists two entries named ELK-BLEDOM** with different bytes, so the name alone doesn't say which bytes a lamp needs.
- **Some lamps may want a few frames first,** before they obey: elkbledom lists such a start for MELK lamps, `7E 07 83` and
  `7E 04 04` for the MELK-OA21 and others for the MELK-OF21. The MELK-OA21 here works without it.

`melk_scan` lists only MELK lamps. If you have an ELK lamp and want to try it, enter its address as `mac_address` and
[tell me what happened](../ADD_YOUR_LAMP.md).

Models seen so far are listed in [SUPPORTED_DEVICES.md](../SUPPORTED_DEVICES.md). Notes from other projects' user posts (unverified
here):

- One MELK-OA21 strip is run with the DuoCo StripX app instead of Magic Lantern / LotusLamp X.
- A user of a MELK-OF21 reports that it needs no start frames.
- MELK-OA10 and MELK-OF10 users report mixed results elsewhere (failing to add, or stopping after a few minutes).

## Related projects

- [dave-code-ruiz/elkbledom](https://github.com/dave-code-ruiz/elkbledom), a Home Assistant integration
  for ELK-BLEDOM and MELK lamps (MIT), is prior work on this family and the source of the table above. No code is copied from it.
- [wotzlaff/lotus-lamp-web](https://github.com/wotzlaff/lotus-lamp-web) documents the LotusLamp X protocol.
