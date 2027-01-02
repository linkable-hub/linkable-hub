# Bridge link: two bridges over Bluetooth

`bridge_link` is an optional, encrypted Bluetooth connection between two of your own bridges. One (the **primary**) can
ask the other (the **secondary**) to query a FastCon / BRMesh light or set one lamp, also while the secondary has no
Wi-Fi. You choose per lamp which bridge its normal light sends from.

Use it when one bridge can't reach all your lamps, for example with lamps indoors and outdoors. One bridge stays in
charge: Home Assistant talks to the primary, and the secondary tells it what the lamps in its area report.

**Status: experimental.** Linking, reading lamps back through the secondary and setting a lamp through it all work
on my own two bridges; Zoft123 uses a second pair. Not tested enough yet: running for weeks, and running without Wi-Fi.

What to expect:

- **After a command,** the state of the lamps near the secondary is usually confirmed within seconds. A lamp that misses the
  question is asked again.
- **When nothing is happening,** the primary has the secondary check the lamps in turn ([readback](#readback-the-lamps-real-state)).
- **Signal:** place the bridges so they hear each other well. A weak link (around -90 dBm) still worked, but it drops in and
  out if it gets weaker. It reconnects by itself, which can take half a minute or more, and lamps near the secondary
  aren't checked until then.
- **Restarting the primary,** for example after an update: lamps can show as off until the link is back and they have been
  read. The first questions are asked about 10 seconds after the start ([details](protocols/fastcon.md#after-a-start-ask_after_start)).
- **Updating:** both bridges should run the same version.

It links two fixed bridges, set up by hand in YAML. There is no election, no shared state, no joining
of new bridges and no support for more than two. Lights send from the primary unless you
[choose otherwise per light](#lights-that-send-from-the-second-bridge).

## Setup

You need a local clone of this repository: the packages load the components from it (`path: ../components`, next to
`packages/`). `!include` paths are relative to the YAML file they are in. The snippets below are for a YAML file in the
top folder of the clone; the full files in `examples/` therefore say `../packages/...`. From a file outside the clone,
write the path to it, for example `!include ../linkable-hub/packages/fastcon.yaml`.

1. Make a key with `openssl rand -base64 32` and put it in both bridges' `secrets.yaml` as `bridge_link_key`. Use it for
   nothing else: not the API key, the OTA password or the mesh key (the config check refuses the first two).

   The key in `examples/secrets.example.yaml` is public, so the config check refuses it. To check or build the examples
   as they are, set `LINKABLE_HUB_ALLOW_EXAMPLE_KEY=1` in the environment. Don't put that firmware on a bridge you
   use. The check also warns about a key that does not look random, such as text or repeated bytes.

2. The secondary, near the FastCon lamps the primary can't reach (full file: `examples/bridge-link-secondary.yaml`):

   ```yaml
   packages:
     fastcon: !include packages/fastcon.yaml
     bridge_link: !include packages/bridge_link_secondary.yaml
   ```

3. The primary (full file: `examples/bridge-link-primary.yaml`). The secondary's Bluetooth address is in the secondary's
   boot log.

   ```yaml
   packages:
     fastcon: !include packages/fastcon.yaml   # needed for readback
     bridge_link: !include packages/bridge_link_primary.yaml

   bridge_link:
     secondary_address: 02:00:00:00:00:01
   ```

4. On **both** bridges, change ESPHome's automatic restarts:

   ```yaml
   api:
     reboot_timeout: 0s
   wifi:
     reboot_timeout: 1h
   ```

   By default ESPHome restarts a device after 15 minutes without an API client (Home Assistant), and also after 15
   minutes without Wi-Fi. The link is there for exactly those times, and each restart drops it.

   - `api: 0s` (never): a restart does not bring Home Assistant back. A bridge that Home Assistant does not know yet
     would otherwise restart every 15 minutes too.
   - `wifi: 1h`, not `0s`: a restart is the only way a bridge gets out of Wi-Fi that is stuck. The price is one short
     drop of the link per hour while Wi-Fi is down.

   The config check warns about an `api` timeout other than `0s`, a `wifi` timeout under 30 minutes, and `0s` for `wifi`
   on the secondary.

   **With a fallback access point (`ap:` under `wifi:`) ESPHome ignores the `wifi` timeout**, and the config check says
   so for a secondary. Either remove `ap:`, or keep it and restart the bridge yourself after an hour without Wi-Fi:

   ```yaml
   interval:
   - interval: 60s
     then:
     - lambda: |-
         static int minutes = 0;
         minutes = wifi::global_wifi_component->is_connected() ? 0 : minutes + 1;
         if (minutes >= 60)
           App.safe_reboot();
   ```

   The config check can't see that `interval:` and keeps warning. The restart also comes while someone is using the
   fallback access point.

Both bridges need the FastCon mesh key of the lamps they drive, as before. The link never carries it.
If you use more than one key, tell both bridges which lamp is on which (`fastcon_set_light_kvno`).
For a second key, call these on each of the two bridges, with the same values:

1. `fastcon_set_key(2, "<the second key, 8 hex digits>", false)`: puts it in the bridge as key number 2. `false`: new lamps are
   still paired with the key used so far.
2. `fastcon_set_light_kvno([<light IDs>], 2)`: these lamps are on key number 2.

Both are kept through a restart. If only one bridge knows it, the other sends to those lamps with the wrong key, and they don't react.

| Option | Role | |
|---|---|---|
| `role` | both | `primary` or `secondary` (set by the packages) |
| `link_key` | both | 32 random bytes in base64, the same on both |
| `secondary_address` | primary | the secondary's Bluetooth address |
| `linked`, `rssi`, `last_heard`, `messages_sent`, `messages_received`, `messages_refused` | both | entities, all optional |
| `peer_wifi`, `peer_api`, `peer_free_heap` | both | what the other bridge says about itself |
| `on_result`, `on_reply` | primary | automations; the package turns them into Home Assistant events |
| `readback` | primary | off unless given, see below |

The link can't be combined with `esp32_ble_server`, `esp32_ble_beacon` or `esp32_ble: advertising: true`.

## Readback: the lamps' real state

Lamps report their state only when asked, and a primary may be too far away to hear the answers. With `readback:` the
primary lets the secondary ask:

```yaml
bridge_link:
  readback:
    settle: 5s           # this long after the last command to a lamp
    poll_interval: 60s   # while idle: four lamps at a time, in turn. 0s = only after commands
    not_answering:
      name: "Lamps not answering"
```

- The primary's light entities take the answers if they have `state_from_replies: true` (`light_type: rgbw` or `rgbcw`).
  Publishing an answer sends nothing to the lamp. The config check warns if no light has that option and nothing uses
  `on_lamp_report`.
- The [lamp reports](protocols/fastcon.md#lamp-reports) get every answer the secondary passes on, with the signal the secondary measured
  (`heard_by: other`). Not tested on hardware yet.
- Lamps that are only in a group light are asked too.
- An answer counts only if the lamp was asked after the last command to it, so an old state can't undo a new one.
- No answer after a command: asked up to three times, 20 seconds apart. A lamp that left three questions in a row
  unanswered is listed by `not_answering` (out of the secondary's range, or without power). Its entity keeps the last
  state. Its routine questions get rarer, up to one in 15 minutes.
- This needs the link. To go on asking while it is down, give the primary's `fastcon:` block a
  [`readback:`](protocols/fastcon.md#readback-opt-in) too. It pauses while the link is up, so no lamp is asked twice. The
  same goes for one on the secondary: it pauses also if the primary has no `readback:`.
- With `on_lamp_report`, a lamp whose answer the primary heard itself is not asked again by the secondary.
- A new command to a lamp, alone or in a group, ends the questions about it that are still open, also at the secondary.
  Other lamps in the same question are still asked.
- With the primary's own `delivery:` block, its resends are not new commands: they restart none of these times, end no
  question, and an answer still counts. A lamp that has already answered and is sent the command again is asked once more,
  20 seconds later.
- To ask about every lamp right away, for example from a button: `id(bridge_link_id)->readback_now();` in a lambda (the
  ID that `packages/bridge_link_primary.yaml` sets). Pressed while the link is down, for example right after a restart of
  the primary, it does nothing until the link is up; then the lamps are asked. Each lamp is asked once per press.
- Routine questions wait until no lamp has had a command for 10 seconds. They are reads only.

## Lights that send from the second bridge

A lamp that only the secondary reaches can still have its normal light in Home Assistant. The light stays in the
primary's YAML and gets `send_from`. Tried on two ESP32-S3 bridges and five RGBW lamps, at a link signal
of about -77 dBm: the secondary confirmed all 60 commands as sent, typically after 0.2 seconds and at most 0.4. That says nothing
about whether the lamps heard them. A group light and a dropped link worked in a small test, with one lamp on each bridge.

```yaml
light:
  - platform: fastcon
    name: "Garden lamp"
    light_id: 21
    light_type: rgbw
    send_from: other
```

| `send_from` | |
|---|---|
| `this` | the primary sends, as without the option (default) |
| `other` | the secondary sends. While the link is down, the primary does, also right after a restart, before the link is up |

Only the primary needs a new build: the commands use the link's messages from version 0.1.0. The option needs
`bridge_link` with `role: primary` in the same config, and works for `light_type: rgb`, `rgbw`, `rgbcw` and `cct`, not for `dimmable`.

**If the link can't deliver.** The primary sends the command itself and logs why, for example "sent from this bridge: the
bridge link is down". That also happens when the link has no room or no answer for 10 seconds, when the secondary refuses,
and when the link drops before the secondary confirmed the command. With `other`, the newest command that the link missed
goes over it too if it is back within a minute. A command the secondary has accepted is not sent a second time from here.

**Order.** A new command ends older ones for that lamp on both bridges, whichever way it goes. One case can't be
closed: if the secondary accepted a command, has a `delivery:` block and the link then drops, it may repeat that older
command until the link is back or `give_up` ends.

**Two bridges, one lamp.** Each bridge numbers its messages by itself, and a lamp ignores a number it has heard lately.
When both bridges send to the same lamp, it can therefore ignore a command now and then. If a lamp didn't react, send the command again.

**What goes the other way:**

- On, off, brightness, color and white of the light. A lamp that is off gets its power-on command first, from the same bridge.
- A transition goes straight to its end. Quick changes, such as dragging a slider, are thinned out to five a second for each lamp; the last
  one always goes.
- Group lights in this bridge's YAML: lamps with a light set to `other` get their own command over the link, the rest get
  the group command from here. They may not change at the same instant.
  With `delivery:` on the primary, it confirms and repeats only its own part of the group; the lamps on the link get
  that only if the secondary has `delivery:` too. Lamps in a group without a light of their own: from here.
  The same goes for `confirm: true` on the light: it is for commands that the primary sends itself.
- ESPHome's own effects (computed on the bridge), also at most five steps a second. They keep the link busy.
  The link holds eight commands at a time. An effect whose steps change faster than about 50 ms, on more than eight lamps set to
  `other`, can leave a few of them waiting for seconds; after 10 seconds the primary sends for them. Slower effects reach all lamps evenly.

**What stays on the primary:** effects the lamp runs by itself, light shows, timers, `fastcon_lamp_set` and the other
`fastcon_` actions, and pairing.

### Change it without a new build

Tried with two bridges and two lamps; from the add-on, 11 of 12 commands arrived at the first try. Easiest in the add-on: open the lamp and choose the bridge. Or use the primary's action
`esphome.<primary>_fastcon_send_from`:

| Field | |
|---|---|
| `light_id` | one lamp number, 1 to 255 |
| `from` | `this`: the primary sends. `other`: the secondary does. `default`: as `send_from` in the YAML says |

- **It is kept over a restart** and wins over the YAML until you choose `default`. The bridge writes it to flash 5 seconds after the last change, so changing many
  lamps in a row is one write (together with the lamp list, if that changes too). If the bridge loses power before that, the older choice is back.
- **Nothing is sent to the lamp.** The next command takes the new way.
- **A command under way** is finished by the bridge that has it. The other one doesn't send it as well. A newer command
  ends it, as always. If the secondary can't finish it, the primary sends it.
- **Known gap:** if the link fails in the moment in which you change `other` to `this`, the secondary can't be told to stop. It repeats the command it has for about
  0.2 seconds more, and a command that the primary sends in that time can lose against it. Send it once more then.
- **It needs** the link in this config and a light of its own for the lamp, of a type that works with `send_from` (see above). Otherwise the
  action changes nothing, and the log says why. Group lights have no choice of their own: each lamp in it follows its own light.
- **The answer** is an [`esphome.fastcon_light_entity`](protocols/fastcon.md#esphomefastcon_light_entity) event with the choice as it is
  then in `send_from`. These events also come after every connect.
- **In a [lamp slot](protocols/fastcon.md#lamp-slots)** the choice belongs to the lamp: it goes along when the lamp gets another number, and a lamp that is added
  or takes over a number starts without one. For a light in the YAML it stays with the number.
- **A new mesh key** doesn't change it. The other bridge needs that key too, set as above, or its commands don't reach the lamp.

## Home Assistant

Actions of the primary (and `fastcon_send_from`, [above](#change-it-without-a-new-build)):

- `bridge_link_query` (`light_ids`, 1 to 8 lights): the secondary sends FastCon's status query for these lights, then
  listens for 15 seconds. Reads only. Refused while the secondary is pairing, and with "the last query is still waiting
  for its answer" while another query is on its way to the secondary. With `readback:` on that can be the primary's own,
  for example about 5 seconds after a `bridge_link_lamp_set`: try again a few seconds later.
- `bridge_link_lamp_set` (`light_id`, `on`, `brightness`, `red`, `green`, `blue`, `warm`, `cold`): the secondary sets
  one light, exactly as its own `fastcon_lamp_set` action does. Values below 0 keep the lamp's last value. One light per
  call; there is no "all lights".

Events of the primary:

- `esphome.bridge_link_result`: `command` (`query` or `lamp_set`), `id`, `light_id`, `result`, `reason`.

  | `result` | Meaning |
  |---|---|
  | `accepted` | the secondary has the command |
  | `sent` | after accepting it, the secondary put a command for this light on air. Not a proof that the lamp heard it |
  | `refused` | by either side; `reason` says why. `no_key: …`: the secondary has no mesh key yet. A primary with firmware from before that reason says `no_answer` instead |
  | `no_answer` | the secondary did not answer within 10 seconds. The lamp may still get the command a little later |
  | `replaced` | a newer command for the same light took its place |
  | `not_confirmed` | accepted, but nothing went on air within 15 seconds |

- `esphome.bridge_link_reply`: `light_id`, `kind`, `data` (hex), `rssi` (at the secondary, 0 = not known), `strong`
  (false also if the lamp answered under another key than the one the secondary lists it on). Only for lights the
  primary asked about, for 35 seconds after the query.

Test action of the secondary: `bridge_link_wifi_pause` (`seconds`, 30 to 300) switches the secondary's Wi-Fi off, and on
again by itself. It cannot be extended or repeated until Wi-Fi is connected again. If that takes more than 5 minutes
after the end of the pause, the bridge restarts, also when its main loop hangs (a separate timer does it). That happens
once per pause: a restarted bridge knows of no pause, and with an access point that stays down it only follows
`wifi: reboot_timeout`. If the primary is out of range too, you can't reach the secondary during the pause.

## Sharing the radio

- **FastCon comes first.** An ESP32 has one (legacy) advertiser and FastCon owns it. While there is no link, the
  secondary advertises every 100 to 150 ms so the primary can find it, but only when FastCon has had nothing on air or
  waiting for 50 ms, and it stops right before each FastCon frame. The link is built to leave FastCon's frames as they
  are: bytes, parameters, start and end time. That has not been measured on air yet.
- **Once linked, the link advertises nothing.**
- **MELK comes first.** The primary starts no attempt while a MELK lamp is connecting or a scan runs, and gives up an
  attempt that is in the way. Finding the secondary takes at most 6 seconds per attempt; the next one follows after
  5, 10, then 20 seconds. If the two connect but don't get the link up, the wait grows to 60 seconds.
- On the primary, an attempt waits up to 45 seconds for a FastCon listen or pairing to end. Listens less than 10 seconds
  apart count as one, so asking the lamps every few seconds doesn't keep the link down. Every pairing gets the full 45
  seconds from its own start, and ends an attempt that is under way. With `pairing_watch` on, which scans
  all the time, the link therefore comes up late.
- Connection slots: 1 on the primary, 2 on the secondary. So one stranger that connects doesn't keep the primary out,
  but two do, until they time out.

A held connection still takes some radio time from both bridges. How much that matters next to Wi-Fi is not measured.

## Security

- Both sides prove that they hold the link key before anything else happens, the primary first. Fresh random numbers
  from both sides go into every session, and each session has its own keys, one per direction (HKDF-SHA256).
- Everything after that is encrypted and authenticated (AES-256-GCM), including the message header, with a counter that
  must always go up. Replayed, reordered, reflected and old-session frames are refused and counted; ten
  refusals in a row, with no valid message in between, end the connection.
- A device between the two bridges could still hold messages back and pass them on later, in order. So the secondary
  accepts a lamp command only if it can show that the command was sent at most 12 seconds before (how, and what can still
  take time after that: see Protocol).
- A peer that sends nothing is disconnected after 35 seconds (the primary needs a while to find the link service, more
  so at a distance). While both connections are taken, the newer one has only 16 seconds. A peer that does not
  authenticate goes 5 seconds after its first bytes. It causes no lamp traffic, and gets no memory beyond the fixed
  buffers: a write that doesn't fit the link's own format ends its connection at once.
- The complete list of messages is: ping, pong, status, query, reply, cancel, lamp set and its acknowledgment. **There
  is no message for raw frames, keys, pairing, groups, reset, timers, OTA or configuration.** So someone who takes over
  one bridge can switch lamps through the other one, but cannot do any of those things through the link.
- The key is never logged, nor anything derived from it.

What it does not do:

- No forward secrecy: someone who records the traffic and later gets the key can read the recording.
- Someone in range can jam it, or keep connecting to the secondary. With both connections held by strangers the primary
  has to wait until they time out, and if they come back each time it stays out. FastCon frames still go out.
- The key is in the firmware image and in flash, as every ESPHome secret is.
- The secondary's advert carries no name, but its Bluetooth address is visible to anyone in range.

## Protocol (version 1)

GATT service `UUID_SERVICE` with one characteristic to write to (primary to secondary, write without response) and one
that notifies (secondary to primary); the UUIDs are in `components/bridge_link/bridge_link.h`. A frame is cut into
pieces of at most 20 bytes, so no MTU exchange is needed. Each piece starts with one byte: `0x80` first, `0x40` last,
plus the index.

| Frame | Content |
|---|---|
| HELLO, HELLO_REPLY | version, type, 16 random bytes |
| AUTH, AUTH_REPLY | version, type, 16 bytes of HMAC-SHA256 over the handshake |
| DATA | version, type, session (4), counter (4), ciphertext, tag (16) |

| Message | Direction | |
|---|---|---|
| PING, PONG | both | every 10 s; a PONG repeats the number of its PING. The link is down after 35 s of silence, or 45 s without a PONG to a recent PING |
| STATUS | both | Wi-Fi, API client, uptime, build, free heap; every 30 s and on a change |
| QUERY | primary to secondary | 1 to 8 lights, kind 0 only |
| REPLY | secondary to primary | light, kind, data, RSSI, strong |
| LAMP_SET | primary to secondary | one light, on/off, brightness, color, white |
| CANCEL | primary to secondary | 1 to 8 lights: the primary commanded them itself, so the secondary drops what it still sends or asks for them. 0 = a stored group or the whole mesh: the secondary stops asking, and sends what is still waiting once |
| ACK | secondary to primary | message ID; accepted, sent or refused with a reason |

A LAMP_SET without an answer is repeated every 2 seconds with the same message ID. The secondary remembers the last 16
IDs, also across a reconnect, and answers a repeat without sending to the lamp again. The primary gives up a command
after 10 seconds.

A message carries no time. But a PONG to the secondary's own PING shows that everything after it was sent after that
PING. The secondary does a LAMP_SET only if the newest PING answered so far went out at most 12 seconds ago. Otherwise it
counts the message as refused and sends a PING; the primary's next repeat then goes through. So the secondary
accepts a command at most 12 seconds after the primary sent it, or not at all. Counting the repeats, that is at most 22
seconds after you asked for it. The limit is on accepting: after that the command is an ordinary FastCon command of the
secondary, which waits while its radio can't send and, with a `delivery:` block, is sent again until the lamp confirms it
or `give_up` ends (3 minutes by default; only the first few sends carry the power command). A newer
command or a CANCEL ends it, if it gets through.

CANCEL is sent only when the secondary was given a query or a command for one of these lights, or the light has `send_from:
other` or had it since the last start, and not for the primary's own resends of a command. For a light with `send_from: other` the primary also sends it right before a LAMP_SET when the lamp may be off: after a CANCEL
the secondary sends the power-on command again, whatever it remembers.

The core (`bridge_link_proto`, `bridge_link_session`, `bridge_link_core`) is plain C++ with the clock, the crypto and
the connection passed in. `bridge_link_primary.cpp` and `bridge_link_secondary.cpp` connect it to ESP-IDF.
