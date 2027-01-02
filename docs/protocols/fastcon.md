# FastCon / BRMesh protocol (`fastcon`)

FastCon is BroadLink's Bluetooth LE mesh for lights, used by the **BRMesh** and **BroadLink Magic Home**
apps (the latter was renamed from BroadLink's FastCon app). FastCon is BroadLink's own name for it: the company
[announced "FastCon BLE"](https://www.ibroadlink.com/newsinfo/642055.html) in May 2022. BroadLink also uses the name for some Wi-Fi devices that sit behind another device; this component is only
about the Bluetooth lamps. It is unrelated to standard Bluetooth Mesh: lights
on the **brLight** app look similar but use Bluetooth Mesh and do not work with this component.

The component is ported from Dennis George's `esphome-fastcon` and Zoft123's `ha-esp-ble-bridge` (MIT, see
[CREDITS.md](../../CREDITS.md)). Each fact is marked **verified on hardware**, **seen in app traffic**, or
**unverified**. "Verified" below means verified on my own lamps; each result says whether it was this repo's
build or the same code built from the upstream tree before the move ("pre-port build"). No FastCon lamp is
verified as a retail product (brand and listing) yet (see [SUPPORTED_DEVICES.md](../SUPPORTED_DEVICES.md)).

In November 2026 BroadLink published [broadlink-magic](https://github.com/ibroadlink/broadlink-magic) (MIT), its own
library for Magic Home hubs. It contains part of the same command format. Facts below marked **in BroadLink's library**
can be checked there. That says what BroadLink's code does, not that I tried it on a lamp.

**In BroadLink's library** and the same here: the command header and its checksum, the control command, the 0..127
brightness scale, and the color order blue, red, green.

## Transport

- No connections. Every command is a BLE **advertisement** (manufacturer data) that lamps hear and relay
  through the mesh. The ESP32 needs no connection slot for FastCon. **Verified.**
- The payload is whitened and CRC-protected like the original `esphome-fastcon`; the command body is
  encrypted with the 4-byte **mesh key** of your network. Lamps on another key ignore the command.
- Each command is repeated (`repeats`, default 3) round-robin with other pending lamps; a newer command for
  the same lamp replaces the repeats of an older one, so lamps only see the latest state, as the app does.
  **Verified.** Temporary groups with no lamp in common all keep their repeats. Status queries about different lamps
  all go out, but only the newest is repeated, or those asked at the same moment.
- Lamps are addressed by **light ID** (1-255 here) inside the mesh. Several lamps of the same device type can
  be set with one temporary-group command (group 253). **Verified** for on/off and color. The lamps do not need
  consecutive IDs. A lamp can miss such a command, see [Temporary group](#temporary-group-group-253).

### Temporary group (group 253)

One selector frame says which lamps are meant, and an ordinary group command to group 253 (`fd`) follows. Nothing
is stored as a group in the lamps for later use.

```
45 fd <base light ID> <nonce, 2 bytes> <bitmap, 13 bytes>
```

Bit k of the bitmap selects light `base + k`, so one frame covers any selection of lamps inside a window of 104 IDs
that starts at the lowest one. For lamps 1, 3 and 4 the base is 1 and the bitmap starts with `0d` (bits 0, 2
and 3). **Verified** with three lamps whose IDs have the same gaps. Because it is a window and not a list of neighbors:

- Gaps are fine. Unselected lamps inside the window have a 0 bit.
- Lamps more than 103 IDs apart do not fit one frame; the bridge then sends them one command each.
- The bridge uses it when the selected lamps have the same known device type and get the same setting.

A light show ([SHOWS.md](../SHOWS.md)) keeps the selection: it repeats the group command with new values, without a new
selector, for as long as the same lamps are meant.

**What can go wrong.** Lamps don't confirm a group command, and a lamp can miss the selector:

- A lamp in the group that misses it keeps its old state, while Home Assistant shows the new one.
- A lamp outside the group stays selected from before, and follows a command that isn't for it.

I have seen both, with older firmware that sent the selector once per round: some commands to three nearby lamps were missed
by all three, and once a lamp outside the group took the new color. That a missed selector was the cause is probable, not
proven.

**The selector is repeated** to make both rarer; it doesn't rule them out. Before a command the bridge sends the selector
until every lamp has had `group_selects` of them in a row (1 to 5, default 3) that say the same about it: in the group, or not.
This holds for group lights and for `fastcon_lamp_set` with several IDs. `group_selects: 1` under `fastcon:` turns the repeats
off. How much the repeats help is not measured yet.

Without [`delivery:`](#delivery-manager-opt-in) a miss goes unnoticed. With it, the bridge asks the lamps in the group and sends
again to those that missed the command. It doesn't check lamps outside the group.

What the repeats cost, with the default 3 `repeats` and lamps that are on already:

| Command | Frames with `group_selects: 3` | With `group_selects: 1` |
|---|---|---|
| the same lamps as last time | 6 | 6 |
| any other selection, also one lamp more or less, or the first group after a start | 8 | 6 |
| several groups at the same moment | 12 per group | 6 per group |

The bridge listens for about half a second after each status question. So that this doesn't delay a group's command, or let a
lamp answer with its old state in between, questions wait until the group's frames have all gone out once: from the group's
first selector on, and a question to one of the group's lamps also before that. Commands to other lamps keep their turns.

**Pace.** One frame is 40 ms on air and a 5 ms gap (`adv_duration`, `adv_gap`). That holds until everything queued has gone
out once. For the repeats ESPHome's loop runs every 16 ms, which makes it about 74 ms per frame (measured on an
ESP32-WROOM-32). On two RGBW lamps, 162 commands sent this way all arrived; with 74 ms for every frame it was 321 of 324. With one command
each for 12 lamps, the last lamp's first frame went out after 0.56 s instead of 0.98 s (medians of 10 rounds), and all 240
commands arrived.

Don't change a group too fast. Each change starts again with the selector, and one frame takes about 45 ms with the default
settings. A group that changes every 45 ms or faster (33 ms, for example) sends no color until the changes stop; then the
last one goes out. With a change every 90 ms or faster, questions to the group's lamps wait until the changes slow down or stop.

Switching lamps on adds 3 frames per group. When several groups are sent at the same moment, their frames take turns, so
every selector undoes the one before and all of them are repeated each time.

The bridge counts only its own selectors. It doesn't know about lamps that a second bridge or the phone app has selected,
so those can still follow a command that isn't for them.

### Group lights

A light with `light_ids` instead of `light_id` is one Home Assistant light for several lamps. A change of it is one command
for all of them, so they change together:

```yaml
light:
- platform: fastcon
  light_ids: [1, 2, 3]
  name: "Path lights"
  light_type: rgbw                # the same type as the lamps
  default_transition_length: 0s
  gamma_correct: 1.0
```

A full example is `examples/fastcon-group.yaml`. Tried on my RGBW lamps, with `delivery:` on. Each change was
a color or off, and the bridge asked the lamps for up to 11 s whether they had it:

| Group | Changes | Confirmed by the lamps |
|---|---|---|
| 3 lamps near the bridge | 8 | 23 of 24 |
| 2 lamps farther away | 4 | 4 of 8 |
| 7 lamps, most of them far away | 4 | 9 of 28 |

Every missing confirmation was a lamp that didn't answer, so it may have changed or not. No lamp still reported
the old state at the end of a check.

A Home Assistant group made of single lamps still sends one command per lamp. The bridge doesn't guess which commands belong
together, because that would delay every command.

**Rules for the list.** At least 2 lamps, each once, and no more than 103 IDs between the lowest and the highest. A lamp can
be in several group lights, and it can have its own light too (all with the same `light_type`). The groups stored in the lamps by
the BRMesh app are used only with [`stored_group`](#groups-from-the-brmesh-app-stored_group), and never changed.

**Which lamps to put in a group.** The app's own groups are often made per room. For lamps outside I would group the ones
that belong together on the ground, for example one group per extension cord or direction: "Garden left" and "Garden
right". For groups by room or by use, a Home Assistant group of these group lights works well. Whether lamps pass on
commands better inside a group is not known, so this is a matter of keeping things tidy, not of range.

**Device type.** The command carries the lamps' device type. For `rgbw` it is 43169 unless you say otherwise. For every other
`light_type`, and for `rgbw` with `supports_cwww: true`, set `type_code` on the group light (the number that pairing logs,
see [Device types](#device-types)) or give the lamps' types in the lamp list, which wins. If the type is not known, or the
lamps have different types, the group light sends one command per lamp. The log says so once with the reason, and so does the
config dump at start.

Lamps on different mesh keys get one group command per key.

**What the lights show.**

- Changing the group: the lamps' own lights show the change at once. Nothing extra is sent.
- Changing one lamp, or a status reply that updates its light (`state_from_replies`): the group is on if any of its lamps is
  on. It then shows the brightness and color of the lamp that is on and was changed last.
- All lamps off: the group is off and keeps its own brightness and color for the next time.
- Turning the group on sets all its lamps to the group's brightness and color, also those that had their own.
- Nothing is sent at a start. After it the group shows what its lamps' lights restored.
- If a lamp and its group are changed at the same moment, the last change wins for that lamp.

**The power command.** Only lamps that are not known to be on get it, because it can make a lamp that is on flicker. If that
is some of the lamps, up to 4 of them (`group_selects` + 1) get it one by one. More than that are selected as a group of
their own, get one power command, and then all lamps are selected for the state. With the defaults that is 11, 14, 17 or 20
frames for 1 to 4 such lamps, and 24 for more, whatever their number. A lamp that is on can still get the power command if it
misses every copy of the first selector in a round.

`fastcon_lamp_set` is simpler: if one of its lamps needs the power command, all of them get it.

**With `delivery:`** every lamp of the group is confirmed on its own and only the missing ones are sent to again. As for
`fastcon_lamp_set`, a lamp that never answers gets only a few power commands: if it is off and misses them all, the later
resends don't switch it on ([Delivery manager](#delivery-manager-opt-in), "Few power commands").
If one lamp of the group has to start relayed, the group's command goes out relayed for all. If a lamp that was thought to
be on answers that it is off, it gets the power command too.

**Limits.**

- `state_from_replies` goes on the lamps' own lights, not on the group. A lamp without its own light counts with what the
  group last sent.
- `fastcon_lamp_set`, `fastcon_lamp_raw` and commands from the other bridge don't change any light in Home Assistant, so not
  the group either.
- No fading: with a transition the lamps go to its end at once.
- ESPHome's light effects work on a group (`effects:`), each step as one command. The lamps' own lights show only the first
  step. While an effect runs, the group doesn't follow its lamps: a lamp switched off alone comes back with the next step.
  Each step also ends questions to these lamps that are still open. Effects can flash: see
  [Flashing lights](../../README.md#flashing-lights).
- With `delivery:`, at most 32 lamps are confirmed at the same time. In a larger group the others get the command as they
  would without `delivery:`, but nobody checks them.
- `readback:` asks lamps that are only in a group light too. Their answers go into the [lamp reports](#lamp-reports), not into
  the group.

#### Groups from the BRMesh app (`stored_group`)

The app stores a group number in each lamp. A group light with that number sends its command to the stored group:

```yaml
light:
- platform: fastcon
  light_ids: [1, 2, 3]
  stored_group: 2                 # the group's number in the app; the import prints it
  name: "Path lights"
  light_type: rgbw
```

The lamps know their number, so no selector is needed that a lamp could miss, and a lamp outside the group can't be left in it
by a missed one. A lamp can still miss the command itself. With the default 3 `repeats`, a change of lit lamps is 3 frames and
switching on a group that is off is 6. Everything else works as for other group lights, including `delivery:`.

Tried on one group of 12 RGBW lamps (type 43169, stored group 2, ESP32-WROOM-32, no `delivery:`), watched by eye:

- Green, blue, off and red: all 12 lamps changed at the same time.
- One lamp switched off by its own light, then the group to blue (watched twice): only that lamp went off, and it came back with the
  group. It showed its old color first, then all changed to blue together. The 11 lit lamps didn't flicker.

- Asked for their state with `fastcon_verify_key` afterwards, all 12 answered and reported group 2, in two separate tries. When
  asked again within seconds, 7 of 12 answered, and then the connection to the bridge's API dropped once (cause unknown).

Not checked: whether lamps outside the group stay as they were, and more than one group.

- **`light_ids` must be exactly the lamps in that group.** The command reaches every lamp with that number, also one that is not
  in the list, and Home Assistant would not know about it. A lamp in the list with another number doesn't react. The bridge
  doesn't check either. To see a lamp's number, look at `group=` in its `REPLY` log line.
- A lamp stores one number, so it can be in one `stored_group` only. Numbers go from 1 to 252. Two controllers are not compared.
- Changed the group in the app? Change the list here too.
- A lamp paired again may not keep its number (lamps paired by a bridge have reported 0). Then remove
  `stored_group`, and the group light selects its lamps itself, as described above.
- The bridge still selects lamps itself when the command is not for the whole group: when only some lamps need the power
  command, when one of them was changed at the same moment, or when the other bridge took one over.

How I got here: @christian881980-cpu published a group light for `esphome-fastcon` in September 2026
([pull request](https://github.com/scross01/esphome-fastcon/pull/2)) and described the lamp IDs in a group as having
to be consecutive. The code here that selects the group follows that group light. The remark about the IDs made me look
closer. In October 2026 @teskanoo
[showed in the Home Assistant forum](https://community.home-assistant.io/t/473486/149) that groups of only odd or
only even lamps work too. App analysis then showed why: the field is a start ID plus a bitmap. Thanks to both.

### A device for each lamp

Home Assistant puts the bridge's name in front of its lights: "Garden bridge Mailbox". If each lamp is a device of its own, it is just "Mailbox", with
its own page and area. That is an ESPHome feature, and works for groups too:

```yaml
esphome:
  name: garden-bridge
  devices:
  - id: lamp_mailbox
    name: "Mailbox"
    relation: via          # ESPHome 2026.12 or newer needs this line; older versions refuse it

light:
- platform: fastcon
  controller_id: fastcon_controller
  light_id: 1
  name: None               # it takes the name of its device
  device_id: lamp_mailbox
  light_type: rgbw
```

Use `via`, not `child`: with `child` the bridge's name gets into the entity IDs, and the add-on doesn't find the lamps.

**Do you have the lights in Home Assistant already? Don't change all of this in one flash.** Home Assistant would take them for new lights: the names, areas and
labels you gave them there are lost, and automations can point to entities that are gone. Do it in two flashes:

1. Make a backup of Home Assistant, and write down the names and areas you gave the lights there.
2. Add `devices:`, and `device_id:` to each light. **Every light keeps its `name:`, exactly as it was. Give each device exactly
   that same name, letter for letter:** in step 4 Home Assistant finds the light by it. If you want another name, set it in step 3. Flash, wait until Home Assistant
   shows the bridge online with all its lights, and then about 3 more minutes. Names look doubled now ("Mailbox Mailbox"); that is normal.
3. In Home Assistant, open the device of each lamp. Give it the area, and your own name if you had one. If you are asked whether to rename the entity IDs
   too, say no. Then take the name and the area off the light itself.
4. Change each `name:` to `name: None`, flash again, and wait the same way.

Entity IDs, labels and history stay. An automation that uses the bridge as a *device*, or its area, no longer reaches the lamps: choose the lamps there.

**To go back,** don't flash the old config right after step 2 or 4: Home Assistant deletes the lights together with their devices. First flash the config of step 2, and put
names and areas back on the lights. Then flash it without `device_id:` but still with `devices:`, and only then the old one.
Wait after each flash as in step 2.

Tried with Home Assistant 2026.12.4 and a simulated bridge with made-up lights (ESPHome 2026.12.3), not with a real bridge.

### Lamp slots

**Tried with one lamp at a time so far,** also pairing into a slot (one RGBW lamp, ESP32-S3, 2027-01-02), but not removing one that was paired that way. The rest was tested with the host tests, an earlier version also with ESPHome's
host build and simulated Bluetooth, read through ESPHome's API: names, numbers and saved states over several restarts. What
Home Assistant makes of it, as described below, is read from its source code (2026.2.3 and 2026.12.3), not tried with this
version.

With `lamp_slots:` the firmware has room for lamps that you add later. Pair a lamp, and its light appears in Home Assistant
under the name you gave, without a change to the YAML and without a new firmware. A new firmware is only needed for more
slots.

```yaml
packages:
  fastcon: !include packages/fastcon.yaml
  fastcon_lamp_slots: !include packages/fastcon_lamp_slots.yaml
substitutions:
  fastcon_lamp_slots: "20"      # 1 to 32 lamps
```

`lamp_slots: 0` or no `lamp_slots:` at all builds nothing of it. A full example is `examples/fastcon-lamp-slots.yaml`, one for a first bridge without a mesh key `examples/fastcon-first-bridge.yaml`. Lights in the YAML keep working next to it, unchanged.

**The actions** (in Home Assistant under `esphome.<bridge>_...`):

| Action | What it does |
|---|---|
| `fastcon_slot_pair` (`light_id`, `name`, `device_id`, `seconds`, `force`) | pairs the one lamp with this `device_id` and gives it a light. `seconds` 0 = 120 |
| `fastcon_slot_add` (`light_id`, `name`, `light_type`, `key_number`) | gives a light to a lamp that is on your key already. `light_type`: `rgbcw`, `rgbw`, `rgb`, `cct` or `dimmable`; `key_number`: 0 unless you use several keys |
| `fastcon_slot_rename` (`light_id`, `name`) | gives it another name |
| `fastcon_slot_set_type` (`light_id`, `light_type`) | changes its `light_type`, for lamps of a type the bridge doesn't know |
| `fastcon_slot_list` | lists the lamps in the log and as one `esphome.fastcon_lamp_slot` event each (`light_id`, `key_number`, `light_type`, `name`, `device_id`, `light`, `used`, `slots`, all as text). `light` is `yes`, `after the restart`, or why it has none. An empty list is one event with `light_id` 0 |
| `fastcon_slot_remove` (`light_id`) | the bridge forgets the lamp and its light goes away. **Nothing is sent to the lamp**: it keeps its light ID and key |

A lamp paired with the other pairing actions gets a slot too, named "Lamp <light ID>" until you rename it.

The text sensor "FastCon lamp slots" shows how many slots are in use and the result of the last action, for example `3/20;
added light 7 "Porch"; restarting soon`, or why it was refused.

**How it works.** ESPHome fixes its lights and devices when the firmware is built; since 2026.12 it allows no others at all while
the bridge runs. So the firmware has one hidden light and one device for every slot. At start the bridge gives one of
each to every lamp in its list, with the lamp's name and its own number, before ESPHome sends anything to Home Assistant.
Lights without a lamp stay hidden, and never send. If ESPHome didn't take them over as planned, the
status sensor shows an error with their number, and the log asks you to report it.

**ESPHome version.** 2026.10 or newer; this version was built with 2026.12.2 only, an earlier one also with 2026.10.1 and 2026.11.3. The config check refuses older versions, and
newer ones that changed something the slots need, and says what to do. The rest of the component works without `lamp_slots:`.

**The restart.** ESPHome sends its lights to Home Assistant once per connection. So 5 s after the last
change the bridge restarts once, and Home Assistant reads the lights again when it reconnects. Several changes in a row
become one restart. It waits:

- for the list to be saved, and for a running firmware update. An update that ESPHome doesn't report any more counts as
  ended after 2 minutes.
- while a light show runs. A show ends after its `max_run_time` at the latest.
- while a lamp is being paired, at most 10 minutes after the last change.
- then for commands that are still under way: in the bridge's queue, on the way to a linked bridge, or waiting for a lamp's
  answer (`delivery:`). At most 60 s, so a lamp without power can't hold up the restart. A delivery that isn't finished by
  then is given up.

**After a restart** the bridge doesn't switch any lamp, and a slot light shows what it was sent last (`restore_mode:
RESTORE_DEFAULT_OFF`, unless you set another). A running effect isn't resumed. ESPHome writes the state to flash about once a minute
and before a planned restart, so after a power cut the last minute can be missing. A lamp just added shows "off" until its
first command. **Lights in your YAML** follow their own `restore_mode`, and ESPHome's default is to show "off" after every
restart, although the lamp may be on. With lamp slots the bridge restarts more often, so set it for them too:

```yaml
light:
- platform: fastcon
  light_id: 1
  name: "Garden light"
  light_type: rgbw
  restore_mode: RESTORE_DEFAULT_OFF
```

**If a color or white light is restored as "on" but its lamp is off,** the lamp stays dark: a new color or brightness goes out without the power
command. Switch the light off and on. A `dimmable` lamp doesn't have this problem: its brightness command also switches it on. `state_from_replies` (also for lamp slots) or `confirm` (only for lights in your YAML) can correct it, if the lamp answers.

**Which light is which.** Each added lamp is a device of its own in Home Assistant, below the bridge, with one entity
called "Light": the lamp "Porch" is shown as "Porch Light" (and "Porch light" too, not "Porch light Light"). The device has a
random number that the lamp gets once. So:

- The entity, its history and your changes to it stay the same after a restart, a new firmware, a new name, a new light ID, or
  other lamps being added or removed.
- A lamp that takes over a freed slot, light ID or name gets a new entity, never the old one's.
- A lamp that is removed and added again is a new entity too. To change its light ID, pair it again under the new number
  instead (the same `device_id` keeps its entity).
- While no lamp is added, and your YAML has no `devices:` either, Home Assistant shows one empty device called "No added lamps". ESPHome sends
  all its devices, used or not; the unused ones repeat one that is there anyway, which Home Assistant shows once.

**A removed lamp** stops at once: its light sends nothing more, also in the seconds until the restart, and what was queued for it is
dropped. The same goes for a lamp whose light ID another one took over. But the lamp itself still listens to its old light
ID and key until you reset it. If you use that light ID again on the same key, both lamps react to every command. The
bridge remembers the last 32 removed lamps and warns you in the status sensor and the log when that can happen. It also
says so when `fastcon_slot_add` with `key_number` 0 uses another key than the base key, because it remembers one for that light ID.

**A lamp whose key is missing** (you forgot the key, or the saved keys were lost): its light sends nothing, because under the base key
the command could reach another lamp. The status sensor says which key is missing, and the light works again a few seconds after the
key is stored. If the lamp is on a key that the bridge has under another number, say so with `fastcon_set_light_kvno` (the first number after `keys=` in the sensor "FastCon key ring"): firmware up to
0.2.0-beta.6 gave a key another number when it was put into the YAML after a key change, and these lights then stopped. A bridge can't
repair that by itself, because nothing in it says which key the old number was. This guards the lamp's own light only: group lights and actions such as `fastcon_lamp_set` still go by light ID.

**What is refused:** light IDs outside 1 to 255, a light ID that a light in the YAML or another slot has, a full list, an
empty name, a name longer than 40 bytes, one with characters that can't be seen or that change the text direction (that includes some emoji made of several
characters), or one that another added lamp has, and a lamp in a group
light with another `light_type`. The bridge never chooses a light ID by itself.

**Pairing onto a light ID in use** needs `force` in the plain pairing actions, and `fastcon_slot_pair` always refuses it. With
`force`, the lamp that had the number is removed from the list, with a warning in the log, and the new one gets its own entity. One case
can't be told apart: a lamp added with `fastcon_slot_add` has no device ID in the list yet, so a lamp that is then
paired with `force` under its number is taken for the same one. The log says so.

**Options** instead of the package, on `fastcon:`. `lamp_slots: 20` is the short form.

```yaml
fastcon:
  lamp_slots:
    id: fastcon_lamp_slots
    count: 20
    status:
      name: "FastCon lamp slots"
    state_from_replies: true        # rgbw lamps only, as for a light in the YAML
    # and for all slot lights: state_reply_hold, default_transition_length (default 0s), flash_transition_length,
    # gamma_correct (default 1.0), restore_mode, restore_state, initial_state, effects, lamp_effects
```

**The saved list** has each lamp's light ID, key number (not the key), name, type and device ID. It is in the bridge's flash twice, with a
checksum, and is written only when it changes, one copy at a time. If a write is cut off, the other copy still has the
list from before the change. An entry that makes no sense is left out at start. An update keeps the list; erasing
the flash loses it.

**Limits.**

- Not together with `mqtt:`, because its topics can't tell the slot lights apart. The config check says so.
- A slot light has no `id:` in the YAML, so automations on the bridge can't use it, and all slots share the
  options above. Automations in Home Assistant work as for every light.
- The bridge's self-test takes light IDs that you list in it. It doesn't find added lamps by itself.
- With fewer slots than lamps in the list, the last lamps lose their light and Home Assistant deletes their entities. They
  come back with the same identity when there are enough slots again.
- If both copies in flash are lost, so are the entities: added again, the lamps are new to Home Assistant.
- 16 slots use about 5 KB of RAM and 40 KB of flash (ESP32, compiled; memory taken while running is not measured).

Everything else works as for a light with its own `light_id`: `state_from_replies`, group lights in the YAML that contain the lamp's
number, `delivery:`, and the bridge link.

### Frame header

The first 4 bytes of every frame are the header; the body after it is encrypted with the mesh key (except in
discovery answers):

| Byte | Meaning |
|---|---|
| 0 | bit 7 = **forward** (relay this frame), bits 6..4 = frame type, bits 3..0 = light ID bits 8..11 |
| 1 | sequence number (one counter per sender; see [Message numbers](#message-numbers)) |
| 2 | key check byte (`ff` for a discovery request) |
| 3 | checksum: sum of header bytes 0..2 and the payload |

- **Forward flag.** Lamps relay frames that have it set; that is how a command reaches lamps out of the
  bridge's range. There is no TTL or hop count. Seen in app analysis: the app sends discovery requests and
  pairing replies with forward = 0 (so pairing stays local to the lamps in range of the phone) and control and
  status-query frames with forward = 1. The bridge does the same. Lamps re-broadcasting forwarded queries was
  seen on a bench sniffer; how lamps avoid relaying a frame twice is unknown (probably sender + sequence number,
  unverified).
- Frame types used here: 0 discovery request, 1 discovery answer, 2 pairing reply, 3 heartbeat, 4 status reply
  (new protocol), 5 command (new protocol).

### Message numbers

Every frame has a number in header byte 1. The bridge counts from 1 to 254 and starts again at 1; it never sends 0 or
255. Repeats of a frame keep its number. Commands, questions, pairing, effects and light shows share one counter.

**What lamps do with it (measured on one lamp, few tries).** The lamp ignored a number it had just heard. The same number
was taken again in 3 of 5 tries after 3 other commands, in 3 of 4 after 10 and in 3 of 3 after 25. Waiting 10 to 30 s
without other commands didn't help. So a lamp seems to remember about the last dozen numbers, not a time. Higher and lower
numbers were both taken. But once all lamps ignored a newly started bridge until their power was cut for 2 s, so the exact
rule isn't known.

**So a restarted bridge goes on where it stopped,** as if it had not restarted:

- **Restart without a power cut** (update over Wi-Fi, restart button, crash): the next number is in RTC memory, which keeps
  its content. Nothing is written to flash. If an update moves that place in memory, the restart counts as a power cut.
- **Power cut:** flash holds the number to start with after the next power cut. Until then the counter jumps over that number
  and the 119 after it, once per round, so they are unused when the power comes back. A round is then 134 numbers. The first
  number after a power cut was not used in the 40 messages before it. That holds for three power cuts in a row, however
  few messages the bridge sends in between, or two if the last one was less than about a minute ago.
- **First start,** also after an update from older firmware or an erased flash: a random number, because nobody knows what the lamps
  heard last.

**Flash writes:** one with the first message after a power cut, before it is sent, and one more as soon as the bridge has
sent 40 messages and then nothing for 5 s, or after a minute if it never gets that quiet; never during a light show. After that none until the next power cut, however
many commands or shows there are: 0 a day for a bridge that stays on. If a write fails, the bridge tries again after a
minute at the earliest. If the write after a power cut fails and the power goes again before a retry
succeeds, the bridge starts at the same number again.

**Not solved: two senders.** Two bridges, or a bridge and the app, count on their own. One can use a number the other has
just used, and a lamp may then ignore that command.

**Older firmware** ignores what is stored. After going back to this version the bridge goes on with the number it had
before, which is no worse than any other start.

An ESP32 without RTC memory (ESP32-C2, C61) treats every restart as a power cut.

### Short frames on air

A short frame is what single-lamp commands, group commands and pairing messages use. Its bytes, before whitening:

| Bytes | Content |
|---|---|
| 3 | marker `71 0f 55`, each byte with its bits reversed |
| 3 | address `C1 C2 C3`, last byte first, bits reversed |
| 4 + n | header and body, as above |
| 2 | CRC-16/X-25 of the address and the header and body as they stand here, low byte first |

Whitening is the one of Bluetooth LE advertising channel 37. Its stream starts 15 bytes before the marker.

### From an ordinary Bluetooth adapter

**Zoft123 found this** on a Windows PC and shared it (CREDITS.md): an advert with manufacturer company `0xFFF0` controls the lamps if **three zero
bytes** stand before the 24-byte frame. The add-on does it with BlueZ on Linux (`addon/lampui/bluetooth`). **The Linux side comes from reading the
sources and was not yet tried with a lamp.**

Lamps read raw bits on channel 37, so the frame has to be whitened for the byte of the packet at which it starts (first byte of the packet
header = 0). Every sender here whitens for byte 15:

| Sender | Before the frame | Frame starts at |
|---|---|---|
| ESP32 bridge | 2 header, 6 address, 3 Flags, 4 length + type + company | 15 |
| Windows PC (Zoft123) | 2 header, 6 address, 4 length + type + company, 3 zero bytes | 15 |
| BlueZ, adapter with classic Bluetooth on | as Windows: nothing is added in front | 12, or 15 with 3 zero bytes |
| BlueZ, adapter with Bluetooth LE only | the kernel puts 3 bytes of Flags in front | 15 |

- BlueZ (5.55 to 5.86) adds nothing by itself to an advert of type `broadcast` that has only `ManufacturerData`. If a program asks for Flags or other
  data, BlueZ writes them in its own order: service UUIDs, manufacturer data, service data, name, appearance, other data such as Flags
  (`bt_ad_generate()` in `src/shared/ad.c`). So a program cannot get Flags in front of the frame.
- The kernel (6.12 and 6.18) puts `02 01 04` in front when classic Bluetooth is not enabled on the adapter and the data has no Flags
  (`eir_create_adv_data()` in `net/bluetooth/eir.c`).
- With three zero bytes the advert is exactly 31 bytes, the most there is. On an LE-only adapter the kernel's Flags would make it 34, so the zero
  bytes must be left out there.
- D-Bus does not tell which case it is. A device class (`Adapter1.Class`) other than 0 proves classic Bluetooth. With class 0 the add-on leaves out the
  zero bytes and sends each frame twice, whitened for byte 15 and for byte 12. Whitening for 12 is only calculated: nobody has tried it on a lamp.
- The address type and the kind of advert (connectable or not) do not move the frame.

Raw HCI access would place the bytes just as well, but only with the host's network and `NET_ADMIN`/`NET_RAW`, so the add-on does not use it.

## What works

| Function | Status |
|---|---|
| On/off, brightness, RGB color (light entity and `fastcon_lamp_set`) | **verified** on bench and outdoor lamps |
| Cold/warm white on RGBCW lamps | seen in app traffic; unverified with this firmware |
| Lamp-run effects (`fastcon_effect`) | rainbow (`full_color`), a red-green fade (`rg_color`) and custom white flashing tried on RGBW lamps; the other presets are unverified. A normal color command and "off" both ended an effect (one lamp, one effect tried) |
| Brightness only: one byte of light data, the level 1..127 **without** the top bit; the lamp keeps its color | used by light shows to fade lamps of any color with one command. One RGBCW lamp, read back: `14` and `50` on a red lamp changed only the brightness, and it stayed on without a power command. While the lamp ran its own effect, the byte ended the effect and brought back the look from before it, without taking the brightness (2 tries, one effect). As `fastcon_lamp_raw` it replaces a command that still waits for the lamp: red and at once `14` loses the red, off and at once `14` leaves the lamp on. Send color and brightness in one command |
| One command for several lamps at once (`fastcon_lamp_set` with several IDs, temporary group) | works with three lamps (on/off and color), but lamps sometimes miss a command ([below](#temporary-group-group-253)) |
| Group light: one Home Assistant light for several lamps (`light_ids`) | tried on groups of 2, 3 and 7 lamps: the near ones confirm, far ones often don't answer ([below](#group-lights)) |
| Command to a group stored in the lamps | one command to stored group 3 reached the three lamps in it ([below](#state-reply-layout-kind-0)); storing or changing groups from the bridge is unverified. As a light (`stored_group`): tried on one group of 12 lamps ([below](#groups-from-the-brmesh-app-stored_group)) |
| Status query (`fastcon_query_state`, `fastcon_verify_key`) | intermittent: on one bench lamp a single query was answered about 4 times in 10, more with the bridge's retries; layout decoded on one bench lamp (below) |
| Commands and queries without relay (`fastcon_lamp_set_direct`, `fastcon_query_state_direct`) | **verified** on RGBW lamps: they obey and answer, and don't relay the query frames tried ([below](#forward-flag-and-link-statistics-measurement)); whether light commands are relayed was not measured |
| Per-light link statistics (`fastcon_link_stats`) | measurement only (below) |
| Delivery manager: `fastcon_lamp_set` confirmed by read-back and resent (`delivery:`) | opt-in; **verified** on one bench lamp (below) |
| Lamp heartbeat info: version and capability bits (`on_lamp_info`, `fastcon_lamp_info`) | not yet seen with this firmware (below) |
| Pairing one named lamp (`fastcon_pair_device`) | **verified** on ten lamps (2026-12-24) |
| Key ring / moving a lamp to a new key | **verified** on ten lamps (2026-12-24) |
| Timers stored in the lamps (`fastcon_timers_read`, `fastcon_timer_set`, `fastcon_timer_clear`) | **verified** on one RGBCW lamp ([below](#lamp-timers)); lamps with the older timer list are not supported |
| Commands that change stored lamp settings (`fastcon_lamp_config`) | refused unless `allow_persistent_commands: true`; unverified |

## Device types

A lamp reports a 16-bit **device type** when it answers a pairing discovery. The type tells the light class. Only
43169 has been seen on a real lamp. All other IDs are **unverified**:

- the first part of each list is from the vendor app's tables (seen in app analysis);
- the IDs after "also" are only in Zoft123's table (`ha-esp-ble-bridge`), not in what I read from the app.

| Class | Type IDs | Light platform `light_type` |
|---|---|---|
| RGBCW (color + cold/warm white) | 43050, 45856; also 43709, 44235, 44483, 44493, 44935 | `rgbcw` |
| W (dimmable white) | 43049, 45855, 45543, 45545, 45547, 45549, 45551, 45655; also 43759, 44060, 44601, 44876, 45559, 45776 | `dimmable` |
| CW (cold/warm white) | 43051, 45544, 45546, 45548, 45550, 45552, 45852, 45854; also 43745, 43754, 44495, 44838 | `cct` |
| RGBW (color + white) | 43169 | `rgbw` |
| RGB (color) | 43168 | `rgb` |

Pairing logs the class (`light class: ...`). Any other type is "unknown": treat it as on/off + brightness only
until someone reports more ([FEATURE_MATRIX.md](../FEATURE_MATRIX.md)). The bench lamp used for testing reports
type 43169 (RGBW).

**Color or white, not both (RGBW).** Lamps of type 43169 ignore a command that has both color and white set. **Verified**
on hardware on 2026-12-24. So an `rgbw` light always has two separate modes in Home Assistant, color and white; white is
sent as warm 127 and cold 127, as the app does. There is no option for this. The former option `color_interlock` is refused
with a message; delete the line. The other light types are untested here and keep one mode with color and white together
(what `color_interlock: false` was), and so does `rgbw` with `supports_cwww: true`.
In the action `fastcon_lamp_set`, give both as 127 yourself: other pairs (255/0, 0/255, 127/128, 255/255) were ignored by the
two RGBW models tried, and the old color stayed.

## Mesh key and key ring

- **The mesh key does not protect your lamps from someone within radio range.** Treat these lamps as decoration,
  not as anything security depends on.
- Your network's mesh key is 8 hex digits. Put it in `secrets.yaml` as `fastcon_mesh_key`; never in a YAML
  file you share, an issue or a log. The component never logs key material.
- **No key yet:** leave `mesh_key` out, or include `packages/fastcon_without_key.yaml` instead of `packages/fastcon.yaml` (the same
  without that line). See [A bridge without a key](#a-bridge-without-a-key).
- The **key ring** holds up to 4 keys, each with a version number (`kvno`, like Kerberos). The YAML key is
  `mesh_key_kvno` (default 1). Lamps can be moved to a new key one at a time; a lamp that has not moved yet
  stays reachable on its old key, which is used automatically for that lamp.
- Which key a lamp is on (one rule): a lamp only leaves the key the phone app paired it with when this bridge
  pairs it (`fastcon_pair_device`), which records the active key as that lamp's key number. Every other light
  ID (listed, commanded or unknown) is on the **base key**, the lowest key number stored. Switching the active
  key never moves a lamp; it only sets the key new pairings get. So a lamp added to the lamp list later is on
  the base key whatever switches happened before; use `fastcon_set_light_kvno` if it is really on another key.
  Group and whole-mesh commands go out under the active key, the base key and every key a lamp is on.
- Number new keys above the base key (a lower number is refused: it would move every unnumbered lamp).
  A key ring stored by an older build may hold a key below `mesh_key_kvno`; it still loads, with a warning,
  and that lower key is then the base key.
- **Another `mesh_key` in the YAML** replaces the key ring: only that key stays. If the ring had it already (the end of a key
  change), it keeps the number it had there, also when `mesh_key_kvno` says another, and the lamps on it stay on it. It gets a
  `mesh_key_kvno` that you changed in the same flash, and its lamps with it, unless another key had that number. If the ring did not
  have the key, or the flash was erased, it has the number of the YAML. Lamps in a lamp slot that were on any other key send nothing
  then, until their number is stored again: don't give that number to a different key. Lights in the YAML follow the YAML's key. Tested on a computer only, not on a bridge yet.
- A light ID is **known** to the bridge when it is in the lamp list, is a YAML `light:` entity's `light_id`
  (from setup), or was ever commanded with `fastcon_lamp_set` (controller `lamp_set`). Commanded IDs are kept
  in flash next to the key ring, so they stay known after a reboot even without Home Assistant; they are never removed
  from that record. The record is written only when an ID is commanded for the first time, folded into the key
  ring's write spacing (at most one flash write per 5 s, except a few key ring changes in a row), so everyday commands cause no flash writes. A key ring
  stored by an older build (no such record) loads as before, with no ID known from flash until it is commanded
  again. A light entity's own commands do not add to the record (its ID is known from the YAML anyway).
  A mistyped ID in `fastcon_lamp_set` also becomes known for good; release it with `fastcon_set_light_kvno`.
- A YAML light entity defined before its lamp is paired makes that ID known, so during a key move (active key
  not the base key) `fastcon_pair_device` without `force` refuses it: use `force`, or pair before switching keys.
- `fastcon_pair_device` without `force` is refused for a light ID that is listed, has another key number, or
  is known while it is on a key other than the active one (pairing it would move that lamp).
- Actions (keys travel only over the encrypted ESPHome API; use an API encryption key):
  - `fastcon_set_key(kvno, key_hex, make_active)`: add a key; optionally make it the active key
    (the key new pairings get).
  - `fastcon_use_key(kvno)`: switch the active key to one already stored (no key material sent).
  - `fastcon_set_light_kvno(light_ids, kvno)`: record which key a lamp is on.
  - `fastcon_forget_key(kvno)`: refused while any lamp has that key number, and for the base key while a
    known lamp (see above) has no other key number. To release an ID that no longer has a lamp, give it the
    other key's number with `fastcon_set_light_kvno`. Once the base key is forgotten, unnumbered light IDs use the
    next-lowest key (logged).
  - `fastcon_verify_key(light_ids, kvno, listen_seconds)`: query under one key only and listen; a reply proves
    the lamp is on that key. Single queries are intermittent, so no reply proves nothing.
  - `fastcon_get_keys()`: **answers with the keys** (tried on one bridge). It changes nothing and sends nothing to a lamp. In Home Assistant it must be called
    with a response (`response_variable` in a script):

    ```json
    {"keys": [{"number": 1, "key": "a1b2c3d4", "active": true, "lamps": [1, 2]}], "placeholder": false}
    ```

    `number` is the `kvno`, `key` the 8 hex digits, `active` the key new pairings get, `lamps` the known light IDs on that key. The placeholder
    `00000000` is no key and never listed; older firmware said `"placeholder": true` for it. The answer is no event, sensor or log line, so it does not get into
    Home Assistant's history. Two exceptions: debug logs (ESPHome's `VERY_VERBOSE`, which shows the other key actions too, or Home Assistant's own), and
    the traces of a script that asks for it.
    **Whoever can call ESPHome actions in Home Assistant can read the mesh key with it.** Without API encryption, so can anyone who listens on your network
    at that moment. With `encryption:` but no key yet, as in the [ready-made firmware](../INSTALL.md), the bridge refuses this, and everything that changes keys,
    lamp slots or pairing.
- The ring and each lamp's key number survive reboots (stored in flash). Older builds also stored the key
  active before the latest switch (byte 0 of the light table); it is ignored and written as 0 now. Older builds
  also gave listed lamps a key number at each switch; those numbers are kept and still apply.
- Rotation, step by step: `fastcon_set_key(2, <new key>, true)`, pair or re-pair one lamp with
  `fastcon_pair_device`, repeat for each lamp (switching with `fastcon_use_key` in between is fine), then
  `fastcon_forget_key(1)` once every listed lamp has moved.

### A bridge without a key

For new lamps that never were in the BRMesh app. **Tried on one real bridge (ESP32-S3) with one RGBW lamp, 2027-01-02, also through a firmware update.**
Example: `examples/fastcon-first-bridge.yaml`; steps: [README](../../README.md#new-lamps-no-brmesh).

- `mesh_key` is left out (and `mesh_key_kvno` with it). The placeholder `00000000` is still refused.
- The sensor "FastCon key ring" says `active=0 keys=0 lights=…`, and `fastcon_get_keys` answers with an empty list.
- Nothing is sent: no command, question, pairing, show or clock, and the bridge does not look for new lamps. Whatever needs the key is
  refused with `no_key: this bridge has no mesh key yet, give it one with fastcon_set_key`:

  | Asked with | Where the reason is |
  |---|---|
  | an action `fastcon_…` | the log: `<command> refused: no_key: …` |
  | a light or group light | the log: `Light command refused: no_key: …`. The light goes back to what it showed |
  | `fastcon_slot_pair` | the log and the sensor "FastCon lamp slots": `Pairing refused: no_key: …` |
  | `fastcon_timer_…` | the log, and the event with `result: refused` |
  | `light_show_start` | the sensor of the shows: `refused: no_key: …` |
  | the self-test | its summary: `refused: no_key: …` |
  | the other bridge ([bridge link](../BRIDGE_LINK.md)) | `result: refused`, `reason: no_key: the secondary has no mesh key yet` |

  What sends nothing still works: listening, the pairing mode setting, and `fastcon_slot_add` for a lamp on a key you will store.
- The first `fastcon_set_key` stores the key under its number and makes it the active one, also with `make_active: false`. `00000000` is
  refused. The sensor and `fastcon_get_keys` show this first key only once it is in flash, usually at once. It stays through a
  restart and through an update with the same YAML. The same key again changes nothing; another key under the same number is refused.
- **If you add `mesh_key` to the YAML later:** the key that is in the ring, with its number (or without `mesh_key_kvno`), keeps
  everything: all keys, the active one and the lamps. Any other key replaces the ring, as below "Another `mesh_key` in the YAML".
  The line taken out again keeps the ring too. A key that was only ever in the YAML is not in flash unless the ring changed: without the line it is gone.
- **`00000000` in a ring from older firmware** is dropped at the start, and the other keys stay. Lights that were on it use the base
  key then; a lamp in a lamp slot sends nothing until its key number is stored again. If it was the active key, the base key is active.
- A damaged ring can't fall back to a key in the YAML here. The bridge then has no key again and says so in the log: give it the same one.

### Importing from the BRMesh app

`scripts/brmesh_import.py` reads what the BRMesh Android app gives you and prints a ready `light:` block for
this component:

- the backup from the app's Export (`BRMESH_BACKUP...`: encrypted by the app the same way for every user;
  the script can read it),
- the text inside the app's Share QR code (the same encryption around the light list and the key),
- an already decrypted backup, or the app's `shared_prefs/setting.xml` (key only).

Run `python3 scripts/brmesh_import.py <file> --secrets secrets.yaml` (needs the `cryptography` package; pycryptodome
also works). The key goes into that file as `fastcon_mesh_key` (created with mode 600, other lines kept, written through a temporary file; a symlinked `secrets.yaml` is followed and the link kept); a
different value already there is only replaced with `--force`. The key is never printed. Without `--secrets` the
script only says that a key was found. Each light gets its light ID, the app's name and a `light_type` from the
app's device type (an unknown type gets `rgbcw`, so no channel the lamp may have is hidden, and a comment; narrow it after checking [FEATURE_MATRIX](../FEATURE_MATRIX.md)); sockets, curtains, sensors and remotes are listed as
skipped comments. The app's groups (backup only, not the QR code) become group lights with their
[`stored_group`](#groups-from-the-brmesh-app-stored_group); one that can't be a single light is a comment with the reason, and one with a device that isn't among its lights gets no `stored_group`. An export with a second mesh (the app's radar lamps, with their own key) gets
`fastcon_mesh_key_2`; load it into the key ring with `fastcon_set_key` and mark those lamps with
`fastcon_set_light_kvno`. `--yaml` keeps stdout to YAML only. No Bluetooth address or app device ID is printed.

The add-on's import page reads the same files with the same code (`addon/lampui/brmesh.py`) and keeps the networks. It also keeps
the group of each lamp and the names of the groups; the Share QR code has no groups.

The script was tried on two real BRMesh exports so far, one of them with groups (2 groups, 18 of 20 lamps); the add-on's page
only with made-up files.

Both import scripts write `# state_from_replies: true` at each RGBW and RGBCW lamp. Take the `#` away if Home Assistant should
follow what the lamp says ([state_from_replies](#state_from_replies-opt-in)).

### Importing from the ESP BLE Bridge add-on

`scripts/addon_import.py` reads the saved data of [Zoft123's add-on](https://github.com/Zoft123/ha-esp-ble-bridge)
(Settings, **Download configuration**; version 0.64.2 and later include the groups) and prints one full config per ESP32 controller. `--out DIR` writes
them as files instead. The lamps keep their light IDs and mesh key, so nothing is paired again.

- **Same names:** the controller's node name and every entity name stay as they were, so Home Assistant should keep the
  entities. The configs use the secret names that the add-on already has in `/config/esphome/secrets.yaml`. For another
  ESPHome folder, `--secrets secrets.yaml` stores the mesh key there as `mesh_key`; it is never printed.
- **Groups** from the BRMesh app become [group lights](#group-lights). Groups with different lamp types, one lamp, or IDs
  too far apart are left out, with the reason in the output and in the file. The same goes for the add-on's "All Lights".
- **Not carried over:** scenes and changed Bluetooth timing settings.
- The files contain `# manual_config: true`, which keeps the add-on from overwriting them. Keep a copy of the old file.

Checked with `esphome config` on ESPHome 2026.12.2, also with one real setup (21 RGBCW and RGBW lamps, two controllers).
Not flashed yet, so keeping the entities and updating over Wi-Fi are untested.

## Pairing one named lamp

1. Reset the lamp: delete it in the BRMesh app, then turn it off at the wall and leave it off. Close the app so it does
   not answer first.
2. Find its 12-hex-digit device ID: call `fastcon_pair_device(light_id, 60, "000000000000", false)` with a free light ID.
   That is a search. No lamp has this ID, so none is paired; the lamps that answer are in the bridge log
   ("Found lamp <device id>, type <type> -> ignored") and in the pairing status sensor as `0,<device id>,<type>,seen`
   (a search listed six RGBW lamps and paired none; the sensor's list itself is only host-tested). At most about seven fit in the sensor, the latest answer first.
   A made-up device ID that belongs to no lamp, 12 hex digits, can be used for the search as well: that worked for a contributor.
   **A lamp may answer only for a short time after it is switched on.** So start the search first, then switch the lamp on.
3. Turn the lamp off at the wall and call `fastcon_pair_device(light_id, seconds, device_id, force)`, then switch the lamp on
   while the bridge is still pairing. Don't flick the switch several times: that resets some lamps. Only that lamp is offered the light ID and
   the active key; every other lamp that answers is ignored, logged once and listed as `seen`.
   `force` allows a light ID that is already in the lamp list.
4. The pairing status sensor shows `<light id>,<device id>,<type>,ok` when the lamp's heartbeat arrives.

The older `start_pairing` (any reset lamp gets the next free ID) is in the component but not in the package:
with more than one key it is refused unless a `known_lamps` or allow list is given, so that
only the lamps you mean are paired.

Lamps that answer in the "extended" frame (light IDs above 255, gateways) are reported as not supported, with
a 16-bit hash of their device ID (`Found lamp #<hash>, ...`, also in `pair_device`'s "ignored" line) instead of
the ID itself; the pairing status sensor shows them as `<light id>,#<hash>,<type>,unsup`, and in a search not at all (Home Assistant keeps
the sensor's history). `FASTCON_LISTEN_LOG` diagnostic builds show the raw ID in the log.

Discovery answers are only taken while pairing. A `listen` (or the listen of `fastcon_verify_key` and the status
queries) sends no discovery requests, so answers heard then are counted, never recorded or logged.

**How relayed copies of our frames arrive (seen on hardware, 2026-12-21).** The bridge pre-whitens its advert data
with the channel-37 stream from byte 15 of the advertising PDU, which is exactly where the manufacturer data
starts; the BLE radio's own channel-37 whitening cancels it, so the bits on air are the plain frame (`a5 5a` +
header + payload, or `71 0f 55` + address + body + CRC), which is what the lamps' raw radios receive. Lamps relay
forwarded frames as ordinary BLE adverts carrying that plain frame, so a scanner (this bridge included) gets the
**plain** form: a capture of a `fastcon_verify_key` query showed every relayed copy as `a5 5a` + header (type 5,
forward 1, the query's sequence number) from the lamps' shared address, never the whitened bytes the bridge put
in its advert. The bridge remembers the frames it sent in the last ~10 s (16 at most, always on) in that plain form,
and an advert carrying one of them (the whole frame, or for old-protocol frames the body alone, which is how lamps'
own old-protocol frames arrive; header bytes may differ: forward bit, sequence, checksum) is a relayed copy of
ours: never decoded as a discovery answer, reply or heartbeat, not counted by `pairing_watch`, and no raw line in
`FASTCON_LISTEN_LOG` builds. They are counted in the 8th `heard=` field of the pairing status sensor and the 5 s "Heard ..."
line ("relayed copies of ours"). How lamps relay old-protocol frames is not seen on hardware yet. For the raw line
only, the check is wider: any advert that carries the encrypted payload of one of those frames at any offset (e.g.
an old-protocol body together with its CRC) gets no raw line, though the decoders still look at it.

The match is by bytes, not by sender, so for those ~10 s it cannot tell a copy of our frame from a matching
frame someone else sent. In particular, for 10 s after the bridge's own pairing ends, `pairing_watch` cannot tell
another controller's relayed discovery request from ours, and a frame from the phone app that matches one
the bridge just sent is taken for ours as well.

**Whitened frames.** Bytes that de-whiten to the bridge layouts (`a5 5a`, or the reversed `71 0f 55` prefix, with
the seed of channel 37, 38 or 39, 0x25 to 0x27) come from a sender that pre-whitens like this bridge (the phone
app, another bridge; always seed 0x25, whatever the channel) or from a raw-radio device sending a plain frame on a
channel (seed 0x25 to 0x27), e.g. the vendor app's "device control uploads" (`6d b6 43 68 93 1d` on air: the
reversed `71 0f 55` prefix and address `C1 C2 C3`, channel 37). Read in the old framing they would look like a
discovery answer or a heartbeat of another mesh, so they are never decoded, nor counted by `pairing_watch`, and get
no raw line; they are counted in the 7th `heard=` field. They are not relays of our frames.

**Replies not accepted.** A new-protocol type-4 frame (status, Alexa or colour-timer reply) of full length that
the reply decoder does not accept is dropped and only counted, in one of two counts:

- **replies no key could read** (9th `heard=` field): no key in the ring reads it (header checksum and a
  well-formed payload): another mesh, a lamp on a key the bridge does not hold (e.g. one that was forgotten),
  noise, or a reply under a held key whose payload byte 1 (the group, see below) is not 0 and whose checksum does
  not match, or is above 15 from a lamp nobody asked (above 63 from one that was);
- **replies read but not vouched for** (10th `heard=` field): well formed under a key the bridge holds, but
  without a matching checksum, and no outstanding query covers it: e.g. a light listed on key 2 answering on key 1
  (a key split), an unlisted light answering an "all lamps" query, or a reply after the query expired.

Both also appear in the 5 s "Heard ..." line. Together with the accepted `REPLY` lines they tell "no reply was
heard (the lamp did not answer, or the bridge missed it)" from "a reply was heard but not accepted". The counts are
frames heard, so a lamp's repeats of one reply and relayed copies each count. They move only while the bridge
listens (pairing, `listen`, a query with `query_listen` > 0, `fastcon_verify_key`). Starting pairing or a
`listen`, and clearing pairing, set them to 0; the listens of queries and `fastcon_verify_key` keep adding to them,
so compare the values before and after a query. The bridge's own listens (readback, questions of a linked bridge, `delivery`) add to
them too, but don't update the sensor; a query updates it when its listen starts, every 5 s and when it ends. The sensor says `on|` only while pairing or searching; while
a `listen` or a query runs it says `off|` with the counts. Firmware up to 0.2.0-beta.4 said `on|` for every listen. No byte of such a frame, nothing
derived from it and no key material is logged or published. Other new-protocol frame types that fail to decode are
not counted: they have no checksum-and-shape test that says "a reply on another key" rather than "not for us".

## Pairing modes

**"Ask first" was tried with one RGBW lamp on one ESP32-S3 (2027-01-02):** after a power cycle the lamp was offered, and then paired into a lamp slot through the add-on's search.
**Automatic was tried with the same lamp:** it was paired 16 s after the start and its light appeared after the bridge's restart; the window ended after 5 minutes, and an update ended another one at once. Not yet tried with several lamps.

What the bridge does with a lamp that offers itself for pairing:

| Mode | What happens |
|---|---|
| never (the default) | nothing: the bridge doesn't look for new lamps. You pair them yourself, as above |
| ask first | the bridge reports each lamp once. You accept it or ignore it |
| automatic | new lamps are paired by themselves for 5 minutes while you add lamps. Then the mode from before applies again. A neighbor's new lamp could be paired too |

```yaml
packages:
  fastcon: !include packages/fastcon.yaml
  fastcon_pairing_mode: !include packages/fastcon_pairing_mode.yaml
fastcon:
  pairing_mode:
    mode: ask            # never or ask. Automatic is turned on in Home Assistant
    limit: 10            # automatic: at most this many lamps each time you turn it on, then it asks
    min_signal: -80dB    # automatic: weaker lamps are asked about
    first_number: 1      # the lamp numbers (light IDs) the bridge may give by itself
    last_number: 255
```

Without the package, or without `pairing_mode:`, nothing of it is in the firmware. A full example is
`examples/fastcon-pairing-mode.yaml`. With the [lamp slots](#lamp-slots) a paired lamp gets its light by itself; without
them, add it to the YAML and flash the bridge.

**If you paired lamps with the phone app,** the bridge doesn't know their numbers unless they are in its YAML or were paired by
it. Set `first_number` above them, or two lamps get the same number.

**Which lamps count.** Only a lamp that answers the bridge's question "who wants to be paired?". A lamp that is merely heard, or
answers something else, is never touched. A lamp that belongs to a network should not answer that question; the bridge never
uses `force` and never resets a lamp. A lamp that this bridge has paired before is not paired again without your answer.

**Changing the mode.** The select "FastCon pairing mode", or the action `fastcon_pairing_mode` (`mode`: `never`, `ask` or `auto`;
`seconds`: how long `auto` lasts, 0 or more than 300 = 5 minutes; 0 with the other modes). "Never" and "Ask first" are kept over a
restart, until you change `mode:` in the YAML. Automatic ends after 5 minutes at the latest, and with a restart. There is one
exception: when the bridge restarts itself to show a new light, the rest of the 5 minutes goes on after that, less 5 seconds for the restart. Turn it on
again for another 5 minutes. A pairing that is under way at the end may finish; no new one starts.

**Answering.** The event `esphome.fastcon_pairing_offer` comes once per lamp and change, all fields as text: `event` (`offered`,
`accepted`, `paired`, `unsure`, `failed`, `ignored`, `gone`), `lamp` (its device ID), `light_id` (the suggested number), `type`,
`light_type`, `signal`, `reason` and `name`.

| Action | What it does |
|---|---|
| `fastcon_offer_accept` (`lamp`, `light_id`, `name`) | pairs it. `light_id` 0 = the next free number. Then **switch the lamp off and on**: it answers only for a short time after it was switched on. The bridge tries for 3 minutes |
| `fastcon_offer_ignore` (`lamp`) | doesn't report it again, also after a restart |
| `fastcon_offer_forget_ignored` | forgets which lamps you ignored |

A number in use is refused: by a light in the YAML, a lamp slot, or a lamp this bridge has paired.

**When automatic asks instead,** the `reason` says why:

| `reason` | Meaning |
|---|---|
| `weak` | weaker than `min_signal`, maybe a neighbor's |
| `many` | 5 or more lamps offered themselves within a minute, for example after a power cut |
| `limit`, `full` | `limit` is reached, or no number is free |
| `known` | the bridge has paired this lamp before. The suggested number is its old one |
| `unknown_type` | the bridge doesn't know this kind of lamp |
| `no_answer` | it was offered its number, but the bridge didn't hear from it afterwards. It may be paired or not; the number stays reserved for it |
| `stopped`, `refused` | it stopped answering, or the pairing could not start |
| `needs_light`, `no_slot`, `name` | paired, but it has no light yet, or its light could not get the name |

A lamp that is paired another way (`fastcon_slot_pair`, `fastcon_pair_device`) leaves the list at once.

The sensor "FastCon pairing offers" has the same as one line, `<mode>|<light id>,<device id>,<type>,<signal>,<state>,<reason>;...`,
for the add-on. Home Assistant keeps the history of this sensor and records the events, a neighbor's device ID included. To leave them
out, exclude the entity `sensor.*fastcon_pairing_offers` and the event types `esphome.fastcon_pairing_offer` and
`esphome.fastcon_lamp_slot` in the `recorder:` settings ([example](../../addon/DOCS.md#pair-a-lamp)).

**Limits**
- The bridge asks for 2 seconds every 15 seconds (every 6 in automatic mode), and not at all in mode never. A lamp seems to answer for
  20 to 30 seconds after it was switched on, so it can be missed: switch it off and on again. During those 2 seconds other
  listening waits, and the bridge doesn't ask during a light show.
- It handles one lamp at a time and remembers up to 12 offers for 30 minutes.
- When it hears another controller pairing, such as the phone app, it waits a good minute. With two bridges near each other, turn this on
  for one only: they don't agree on numbers.
- Without lamp slots it remembers up to 48 lamps it has paired or you have ignored.
- On an ESP32-C2 or C61, automatic pairing together with lamp slots is not supported: each new lamp restarts the bridge, and on these chips
  every restart counts as a power cut for the command counter.

## Status queries

`fastcon_query_state` sends the SDK's status query (kind 15 by default). Replies, if any, are decoded and
logged as `REPLY` lines only while the bridge is scanning (pairing, `listen`, or `fastcon_verify_key`, which
listens by itself; `fastcon_query_state` alone does not start a scan unless `query_listen` is set, see
[Radio and listen priority](#radio-and-listen-priority-opt-in)). **Status: intermittent: on one bench lamp a single query was
answered about 4 times in 10, more with the bridge's retries.** The firmware's query retries and the delivery manager resend; `state_from_replies` (below) uses whatever replies arrive. In an early bench test with one lamp, `fastcon_verify_key` got checksummed state replies in 4 of 12
listen windows (8 of 12 on a build with extra logging); a separate `listen` plus `fastcon_query_state` did worse
(1 to 2 of 12, for kind 0 and kind 15 alike).

The lamp misses the query, not the bridge the reply. In a later bench test (one lamp, 36 ten-second listen
windows per setting, a kind-0 query under one key as `fastcon_verify_key` sends it), a single query was answered
in 42% of windows. When the lamp did answer, about 10 copies of its reply were heard: it repeats a reply about
17 times within about two seconds. Sending the same query twice more during the listen, at +1.5 s and +3 s,
raised this to 69%; making every advertisement longer instead (`adv_duration` 40 to 100 ms) reached only 53%.
A repeat with the settings taken in turns (72 windows) gave 36% for a single query and 56% with the two re-sends.
The vendor app sends each status-query frame for about 300 ms. The bridge therefore retries queries by itself:

- While a listen runs (`fastcon_verify_key`, the SDK queries that listen, or `fastcon_query_state` during a
  `listen`), each query is sent again up to `query_retries` times (default 2), under the key it was first sent
  with and with a fresh sequence number. A retry is due `query_retry_interval` (default 1.5 s) after the query's
  previous frame (the original, then the last retry) first went on air, and waits while that frame still has
  copies queued, so no retry is spent before the original has gone out.
- A light is left out of later retries once it has answered under that key with a matching reply (state replies
  for status queries, kind 1 for `alexa_query`, 12 for `color_timer_query`, 10 or 13 for `history_query`). When
  every light asked has answered, no more retries are sent. An "all lamps" query stops early only once every
  listed lamp on that key has answered. `timer_query` is never retried: its frame carries the local time, which a
  retry would send stale.
- Retries are sent only when no other command is waiting, and a retry's listen pause ends as soon as one is.
  A retry copy already on air can delay a command by at most one advertisement (about `adv_duration` +
  `adv_gap`); commands are never reordered or dropped because of retries. Retries do not count toward
  `max_queue_size`, and when the queue is over that bound the queued retries are dropped first.
- `max_queue_size` (default 100) bounds the packets waiting to be sent. Past it, the oldest commands are dropped whole. A
  single lamp's newest command always stays, but all `fastcon_lamp_set` calls and group lights that go out as temporary groups share
  one place. A call takes 2 packets, 3 when it switches the lamps on. A group light of which some lamps are on takes up to
  `group_selects` + 3, so 6 by default. Lamps on two mesh keys take twice that. So with the defaults and one key, 51 calls at
  the same moment (34 that switch on, 17 to such group lights) are too many: some are lost, while Home Assistant shows the new
  state. Put more lamps into one call, wait between calls, or raise the bound.
- Retries stop when the listen ends (time up, `stop_pairing`), or when pairing or a new `listen` starts.
- `query_retries: 0` sends each query once, as before.

Options on the `fastcon:` block:

| Option | Range | Default |
|---|---|---|
| `query_retries` | 0 to 5 | 2 |
| `query_retry_interval` | 500 ms to 5 s | 1500ms |

### Radio and listen priority (opt-in)

Three options, all off by default (with all three off the firmware sends and scans exactly as before):

- **How the scan and our advertising share the radio today.** The bridge scans with its own passive scan
  (Bluedroid `esp_ble_gap_*`, 25 ms window every 50 ms) only while pairing or listening, and lightly (10 ms every
  200 ms) for `pairing_watch`. It does not stop that scan to send: Bluedroid allows passive scanning and
  non-connectable advertising at the same time, and the ESP32 controller time-shares its single radio between
  the two (how it settles a clash is decided inside the closed controller). So while a listen runs, our
  command and query frames compete with our own scan for air time.
- `radio_priority: true`: while a listen or pairing scan runs, it is stopped just before each of our frames goes
  on air and started again once the frame is off air, so the advertising has the radio to itself. While nothing
  is being sent (queue empty, or a query's reply window holds the queue) the scan runs at 100% duty (window equal
  to the 50 ms interval) to hear more of a lamp's repeated replies. Inside a burst the scan stays stopped through
  the short gaps between frames; with `adv_gap` of 20 ms or more it runs at the normal duty in those gaps.
  Scan parameters can only change while the scan is stopped, so each switch is stop, set parameters, start (on
  the stack's confirmation, which never starts the scan while one of our frames is on air). The `pairing_watch`
  scan is never paused or widened. A 100% scan leaves Wi-Fi less radio time, which is why it is limited to
  listen windows. If the stack is still confirming earlier parameters when the wanted duty changes, the bridge
  waits for that confirmation and then applies the duty wanted at that moment, so it never sets parameters or
  starts a scan while one is running.
  Pause cap: a long burst (or a sustained stream with `adv_gap` under 20 ms) would keep the scan stopped. After
  1 s of continuous pause the bridge leaves a 50 ms gap with the scan running at the normal duty before sending
  the next frame, so the listen keeps hearing replies and the dead-scan check (it restarts a pairing scan that
  heard nothing for a while) gets a running scan to judge. The same cap applies when starting our advertising
  keeps failing: the scan is never left stopped longer than 1 s.
  The stack confirms new scan parameters through ESPHome's Bluetooth event queue, which drops events when it
  is full (busy air, 100% duty). A parameter set not confirmed within 500 ms is taken as lost and sent again
  (logged as "Scan parameters not confirmed"; a confirmation that is only slow can trigger it too, which is
  harmless), so one lost confirmation cannot leave the listen or `pairing_watch` scan stopped; stopping the scan
  also forgets confirmations still owed.
- `listen_priority` (0 to 2 s, default 0): after a status query goes on air during a `listen` (not during
  pairing, which keeps its own timing), a queued light command waits until this long after the query, so lamp
  replies (about 17 copies over about 2 s) are not drowned by the command's advertisements. Every query copy
  (originals and retries) counts. An original query already holds the whole queue for `adv_duration` +
  `adv_gap` + 500 ms after it airs (with `query_listen` on: only other questions and repeats), so without it values below that change nothing for originals; a retry copy's window
  gives way as soon as anything else is queued, so for retries any non-zero value lengthens the wait.
  While a command is held, other queries and query retries still go out (only the existing per-query windows
  above hold them), so a second lamp's query is not delayed by the first lamp's hold.
  Starvation bound: light commands are never held longer than `listen_priority` in total, however many queries
  follow; the allowance comes back once no light command is queued. Nothing is held outside a `listen`, during
  pairing, or once the listen ends.
- `query_listen` (0 to 30 s, default 0; `packages/fastcon.yaml` sets 4s): `fastcon_query_state` (and `fastcon_query_state_delay`) starts a
  listen of this length by itself (same as `fastcon_verify_key` does), so `state_from_replies` and the `REPLY`
  log see the replies, and the query is retried (`query_retries`) during it. The query goes out under the same
  keys as before (the active key first, then each other stored key for "all lamps"). A running listen is only
  extended, never shortened; during pairing no listen is started (pairing already listens); `fastcon_verify_key`
  and `fastcon_verify_key_delay` keep their own listen length. The listen ends early once every lamp asked has answered,
  or the last retry has had its time, and copies of the question still queued are dropped. A state reply during a light's
  `state_reply_hold` doesn't count as its answer, because the light ignores it. So with `4s` and the usual hold of 3 s,
  ask about a lamp half a second after a command to it, not in the same moment. "All lamps" without a lamp list listens for
  the full time.
  What it costs, for each question: the scan takes up to half of the radio's time while it listens (all of it between
  frames with `radio_priority`), so Wi-Fi and a Bluetooth proxy get less, and the question may be repeated `query_retries`
  times (2 x 3 frames of 45 ms with the defaults). Without the listen there are no repeats. A light command that has not
  gone out yet doesn't wait for the half second that otherwise stays free after a question, unless `listen_priority` is set
  or something else keeps the bridge listening. Its repeats and other questions do wait.

```yaml
fastcon:
  mesh_key: !secret fastcon_mesh_key
  radio_priority: true
  listen_priority: 1500ms
  query_listen: 4s
```

| Option | Range | Default |
|---|---|---|
| `radio_priority` | true / false | false |
| `listen_priority` | 0 to 2 s | 0ms |
| `query_listen` | 0 to 30 s | 0s (4s with `packages/fastcon.yaml`) |

`query_listen` was tried on 18 RGBW lamps, asked every 30 s: all 18 answered in most rounds. The other two options are not
yet measured on hardware.

Replies were missed in some short tries; range and model support are untested. Lamps were not seen to report state on their own (25 s passive listen on the bench). Home
Assistant therefore shows the last commanded state, not a measured one, unless `state_from_replies` is on (below).

### Byte 2 of the status query (`delay_max`)

The query payload is `00 40 <b2> 00 <base light ID> <13-byte bitmap>` (no list: base 0, bit 0 set = all lamps).
What the bridge puts in byte 2 today:

- `fastcon_query_state(light_ids, kind)`: the low byte of `kind` (an older SDK call
  passes a "kind" there; 15 is what earlier docs here suggested). A `kind` below 16 also makes a reply of that
  kind count as the answer for the query retries.
- `fastcon_verify_key`: 0.
- Query retries send the byte of the query they repeat.

BroadLink's newer batch-query engine (seen in app analysis) fills byte 2 with a maximum-delay setting, default 255.
It is most likely the window over which lamps spread their replies, so several lamps answering one query do not
collide. **In BroadLink's library** the hub's status query has the same three parts, and its first byte is called `delay`
(default 0). **Unverified on hardware.** The bench results above (kind 0 and kind 15 alike) fit that reading: byte 2
did not choose the reply kind. For experiments:

- `fastcon_query_state_delay(light_ids, delay_max)` sends the same query with byte 2 = `delay_max` (0 to 255;
  other values are refused). Only state replies count as the answer, whatever the value.
- `fastcon_verify_key_delay(light_ids, kvno, listen_seconds, delay_max)` is `fastcon_verify_key` with byte 2 =
  `delay_max`. With `delay_max: 0` it sends exactly the frame `fastcon_verify_key` sends.
- (The action variable is `delay_max`, the SDK's name, because ESPHome reserves `delay`.)

The existing actions are unchanged. A test to run: the same query to one lamp with `delay_max` 0, 15 and 255,
sniffer on, and compare how far the replies spread.

### State reply layout (kind 0)

A decoded state reply is logged as `REPLY light=N kvno=K check=sum kind=0 (state) data=.. hdr0=HH seq=NN group=N`
(`hdr0` and `seq` are header bytes 0 and 1, see below; `group` is payload byte 1, the lamp's BRMesh group, 0 = none).
Verified for group 3: a command to stored group 3 changed the three lamps heard there that report 3 and not a lamp that
reports 1. The value also matches the app's group list for the other heard lamps that are in it. The last group per
lamp is in the link statistics (`group`, -1 = not heard since start). Its 6 data bytes,
verified on one RGBW lamp (type 43169) against commands from Home Assistant:

| Byte | Meaning | Examples |
|---|---|---|
| 0 | Brightness on the lamp's 0..127 scale (what the bridge sends as `0x80 \| brightness`, without the top bit). `0` = off. | HA 255 -> `7f`, 200 -> `64`, 50 -> `19`, 1 -> `01` |
| 1 | Blue | blue -> `ff 00 00` (bytes 1..3) |
| 2 | Red | red -> `00 ff 00` |
| 3 | Green | green -> `00 00 ff`; red 255 + green 128 -> `00 ff 80` |
| 4..5 | **RGBCW lamps (type 43050):** warm white and cold white, as they were sent. **RGBW lamps** have one white: `00 00` with a color, `ff ff` while they show white (color bytes 0), whatever was sent | RGBCW: warm -> `ff 00`, cold -> `00 ff`, warm 64 + cold 191 -> `40 bf`, the BRMesh app's white -> `7f 7f` |

[Zoft123](https://github.com/Zoft123) measured the RGBCW values on his lamps, with a PC's Bluetooth adapter: whites sent
to one lamp and read back, and the app's white on several others. Whole replies:

| Lamp shows | Reply |
|---|---|
| warm white | `7f 00 00 00 ff 00` |
| cold white | `7f 00 00 00 00 ff` |
| a mix | `7f 00 00 00 40 bf` |
| warm white at 40 of 127 | `28 00 00 00 ff 00` |

In BroadLink's library these bytes are warm white and cold white when a command is sent, and byte 5 is read back as the color
temperature. The bridges and the add-on's own Bluetooth both read them.

When the lamp is off, byte 0 is `00` and the other bytes keep the last color or white. Other lamp types (RGB, CCT,
dimmable) were not checked; their layout may differ. The decoder is `components/fastcon/fastcon_state.h`.

### `state_from_replies` (opt-in)

```yaml
light:
  - platform: fastcon
    light_id: 5
    name: Desk lamp
    state_from_replies: true   # default false
    state_reply_hold: 3s       # default 3s, at most 60s
```

With it on, a state reply for that light updates the entity in Home Assistant: on/off, brightness
(`byte 0 / 127`) and RGB. The color is stored the way ESPHome and Home Assistant split an RGB color: the largest
channel becomes 1.0 and the color brightness is `largest byte / 255`, so the values encode back to exactly the
bytes the lamp reported. With all-zero color bytes the lamp shows white (see "White mode" below). While off, only the off
state is published. A reply that matches what the entity already holds publishes nothing.

Rules:

- **Nothing is sent back.** The update is published without a transition; ESPHome's write of those values is
  recognized and not transmitted. The reported on/off also becomes what the bridge knows, so a lamp switched off
  in the phone app gets the power command again on the next turn-on.
- **Only checksummed replies** (`check=sum`) of kind 0 with exactly 6 data bytes for this light ID count. Weak
  replies, other lengths, other kinds, a byte 0 above 127 and other lights are ignored.
- **Hold after a command:** replies are ignored while any command for this light is still queued, and for
  `state_reply_hold` after its last copy went on air. Lamps repeat a reply for about two seconds, so a reply from
  before the command would otherwise snap Home Assistant back (or mark an off lamp as on, so the next turn-on
  would skip the power command). Every command path counts: this entity, `fastcon_lamp_set`, `lamp_raw`,
  `fastcon_lamp_identify`, batch and temporary-group commands, `unicast_hold` and SDK effects. A group or
  whole-mesh command (effect or music on a group, scenes, raw inner payloads) holds the replies of every light.
  Status queries (`fastcon_verify_key`, `fastcon_query_state` and the other queries) do not start the hold.
- **RGBW and RGBCW only** (`light_type: rgbw` or `rgbcw`, without `supports_cwww`): the layouts verified on hardware.
  Configuration refuses it for rgb, cct and dimmable, whose replies may be laid out differently.
- **RGBCW lamps** report color, warm and cold white, and the light shows all of them. **Verified** on one lamp (type 43050):
  colors, warm, cold and mixed white, color with white, 50% brightness and off, each set by another sender and then
  read by the bridge. Home Assistant can hold other white values for the same light (cold 1 and warm 1 are sent as 127
  and 128): then its values stay. If a lamp that is on reports no color and no white, only the brightness is taken over.
- **White mode:** an `rgbw` entity has separate RGB and white modes ([Device types](#device-types)) and follows the lamp
  between them. A lamp that is on and reports all-zero color bytes shows white (seen on real lamps, also after a white sent by a
  bridge), so an entity in RGB mode goes to white mode; a reply with a color puts it back into RGB mode with that color.
- **Replies are heard only while the bridge scans** for replies (pairing, `listen`, `fastcon_verify_key`, or
  `fastcon_query_state` / `fastcon_query_state_delay` with `query_listen` set). The
  light scan of `pairing_watch` does not decode them: it counts discovery and pairing frames and decodes lamp
  heartbeats only. The option
  itself asks only [after a start](#after-a-start-ask_after_start); [`readback:`](#readback-opt-in) asks all the time. To refresh one lamp, run
  `fastcon_verify_key` for it (with the key it is on) and a listen time of a few seconds, or set `query_listen`
  and run `fastcon_query_state` with kind 0.

### After a start (`ask_after_start`)

The bridge restarts, the lamps don't. Until a lamp has answered or got a command, its light shows only what ESPHome
restored, usually "off". So the bridge asks the lamps after it has started. Tried on one lamp
with one bridge: its color was back 12 to 14 seconds after each start.

```yaml
fastcon:
  ask_after_start: true    # default: see below
  not_heard:               # optional: a text sensor
    name: Lamps not heard yet
```

- **Which lamps:** those of lights with `state_from_replies: true`. A light without it can't show an answer.
- **Default:** on if there is such a light, because without it those lights stay wrong until the next command. Off if
  the bridge is also a Bluetooth proxy (`esp32_ble_tracker:`), because listening for answers disturbs its scan. `true` or
  `false` decides it yourself. Without a light with `state_from_replies` nothing changes.
- **When:** first after 10 seconds. A lamp that didn't answer is asked again after 20 seconds, then 1, 3, 5 and 10 minutes.
  After the sixth question, about 20 minutes after the start, it is asked about every 15 minutes, for as long as the
  bridge runs. So a lamp that gets power hours later is found too. Lamps often miss a
  question, so one round isn't enough. A lamp that has answered is not asked again. The later questions were tested in
  simulation only.
- **What it costs:** one question covers up to 8 lamps and listens for up to 6 seconds. Only status queries are sent,
  nothing that changes a lamp. Later on there is at most one question a minute. With 60 absent lamps that is 8 questions in 15
  minutes, and under a minute of listening. These questions wait for everything else: commands, pairing, a light show, `readback:` and its own
  update over Wi-Fi. A Bluetooth proxy on the same board hears less while the bridge listens: with silent lamps that now goes on,
  `ask_after_start: false` ends it.
- **Commands, pairing and light shows go first.** A command goes out at once, also while the bridge listens. A lamp that
  got one from its own light or a group light isn't asked here any more, and an older answer doesn't replace the command:
  answers are ignored for `state_reply_hold` after it, here for at least 3 seconds. After an action such as `fastcon_lamp_set`
  the lamp is still asked, because actions don't change its light. After an effect or scene for a group, the lamps are still
  asked too, because the bridge doesn't know which lamps are in it.
- **Two linked bridges:** if the secondary does the [readback](#readback-opt-in), it also asks these questions, and the
  primary doesn't. Without a link each bridge asks for its own lights.
- **With `readback:`** these questions come first; readback goes on as usual.
- **Message numbers:** every question has a new number. So a lamp that ignored the first one because it had heard that
  number before ([message numbers](#message-numbers)) can take a later one.

**Home Assistant has no "unknown" for a light of an ESPHome device.** So a light can still show "off" for a lamp that is on until the
lamp answers. `not_heard` lists the light IDs of the lamps that the bridge has neither heard nor commanded since the
start, for example `5, 7`, or `none`. The lamp report has the same as [`known`](#esphomefastcon_lamp_report), and the add-on shows
"Not heard yet". When an answer arrives, the light changes in Home Assistant, and an automation that waits for "turned
on" runs then.

### Echo watch (relay detection)

`echo_watch: true` on the `fastcon:` block (off by default) answers "are the frames this bridge sends heard
again from another advertising address, and are frames not addressed to any lamp relayed too?". While the bridge
is listening (pairing, `listen`, `fastcon_verify_key`, a probe), every frame it puts on air is kept for about 10 s
after it last went out (32 frames at most). A FastCon advert heard from another address that carries the same
frame is a relayed copy. A copy counts when it is identical (`match=exact`) or differs only in header bytes
(`match=hdr0`, `hdr1,3`, ...: byte numbers as in [Frame header](#frame-header); an old-protocol frame's trailing
CRC may differ with them), so the log shows whether relays rewrite the forward bit, sequence or checksum. Heard
adverts are compared in the plain form relays send (see [Pairing one named lamp](#pairing-one-named-lamp)): the
whole plain frame, or for old-protocol frames the body alone; the whitened bytes the bridge itself put in its
advert are not a relay's form and never match. Adverts from the bridge's own address are ignored. Copies are matched
only while the listen runs. `light` is known for single-light commands, one-light status queries (also
`fastcon_verify_key`'s) and probes, `kind` for status queries and probes.

- `ECHO src=<hash> rssi=.. dt_ms=.. light=.. kvno=.. kind=.. fwd=.. seq=.. match=..` (INFO): the first copy of a
  frame from each address (and per header variant); `dt_ms` since the frame last went on air, `fwd`/`seq` as
  sent. A header variant also shows the heard forward bit and sequence (`hfwd=`, `hseq=`). `?` = not known
  (`light` and `kind` as above, `kvno` from the query or probe, else when exactly one stored key ends with the
  frame's key check byte).
- `ECHO copy src=<hash> rssi=.. dt_ms=.. seq=..` (DEBUG): every later copy, so RSSI can be followed per copy.
- `ECHO-SUM light=.. kvno=.. kind=.. fwd=.. seq=.. copies=N sources=K rssi=<min>..<max>` when the frame leaves the
  ring: every copy heard, the number of distinct advertising addresses and the RSSI range of the copies.
  `listen_ended=1` means the listen stopped before the frame left the ring: copies after that were not looked
  for, so `copies=0` there does not mean nobody relayed it.

**What it cannot tell.** BRMesh lamps all advertise from one shared, made-up address (the link statistics below
hit the same limit), so `sources` counts advertising addresses, not lamps or relays: `sources=1` says nothing about how many lamps relayed a frame. RSSI (per copy at DEBUG, the
range in the summary) is the only hint that several lamps answered. A header-only match where sequence and
checksum differ (`match=hdr1,3`) looks exactly like an independent sender of the same command (the phone app or a
second bridge); probe light IDs no lamp and no app uses, so any copy can only be a relay.

**Observed once on hardware (2026-12-21).** A status query addressed to a lamp that holds the query's key (a lamp
of light ID 16, key 2) brought about 8 state replies from it **and** 9 relayed copies of the query itself: a lamp
both answers and relays a query addressed to itself, at least sometimes. A query to a light ID no lamp has (200)
under a key the lamp holds was relayed 36 times over 3 sends (18, 16 and 2 copies); under a key it lacks, 0 times.
One run only: the counts are not a rule.

Addresses are logged only as a 16-bit hash, never the address itself, and the watch never logs frame bytes,
so the log can't reveal key material (the same reason `FASTCON_LISTEN_LOG` stays off).

`fastcon_echo_probe(light_ids, kvno, forward, listen_seconds)` sends one read-only status query (kind 0, the frame
`fastcon_verify_key` builds for one light) to each light ID (1 to 8 IDs) under key `kvno`, with the forward bit
as given, then listens `listen_seconds` (1 to 30; keep it at 10 or more so the summaries come before the listen ends). With `forward: true` the frame is byte for byte the normal
status query. An ID no lamp has (e.g. 200) tests whether lamps relay frames not addressed to them;
`forward: false` tests whether they honour the flag. Probes are never retried and never send anything but
status queries. Refused unless `echo_watch` is on.

## Forward flag and link statistics (measurement)

Lamps relay what they hear: there is no TTL, only a **forward** flag. It is bit 7 of header byte 0 (byte 0 is
`forward << 7 | type << 4 | high nibble of the light ID`; byte 1 the sequence number, byte 2 the key check byte,
byte 3 a checksum). Light commands and status queries go out with forward = 1, as the vendor SDK builds them; the pairing
frames this bridge sends use forward = 0. Changing the flag keeps a frame valid as long as the frame is rebuilt,
which is what the bridge does:

- the checksum (byte 3) is the sum of header bytes 0 to 2 and every payload byte, so it covers the flag;
- the header bytes are obscured with the protocol's fixed header key, not the mesh key; the payload is
  encrypted with the mesh key and does not depend on the header;
- short (old-protocol) frames, as single-lamp commands and the temporary-group control frame use, also carry a
  radio CRC over the whole body, which covers the flag too. Long (new-protocol, `a5 5a`) frames, as status queries
  and the temporary-group selector use, have no CRC: only the checksum protects them.

**Direct actions (opt-in).** `fastcon_lamp_set_direct` and `fastcon_query_state_direct`
take the same arguments as `fastcon_lamp_set` and `fastcon_query_state` and send exactly the same frames with
forward = 0 (temporary-group frames included). A direct query's retries stay direct. The existing actions are
unchanged byte for byte. The statistics below show how well direct frames work for each light.

**Lamps honor the flag (verified on hardware, 2026-12-30).** Tried with RGBW lamps (type 43169) in two homes.
Two lamps in the same room as the bridge, forward = 1 and 0 in turn. Other lamps on the same key in that house may have
sent some of the copies:

| Test | forward = 1 | forward = 0 |
|---|---|---|
| Probes to an unused light ID (200) that were heard again (`fastcon_echo_probe`) | 9 of 10 (31 copies) | 0 of 10 (0 copies) |
| Status queries answered (`fastcon_query_state`, `fastcon_query_state_direct`) | 20 of 20 | 19 of 20 |
| Light commands to both lamps at once (`fastcon_lamp_set`, `fastcon_lamp_set_direct`): 6 commands, each lamp's state read back with a normal query | 12 of 12 | 11 of 12, one lamp gave no answer |

One lamp in the other home, 3 probes each, copies heard:

| Probe to | forward = 1 | forward = 0 |
|---|---|---|
| an unused light ID (200) | 7, 9, 9 | 0, 0, 0 |
| the lamp itself | 9, 2, 6 | 0, 0, 0 (one was answered, so the lamp heard it) |

So a lamp obeys and answers a frame with forward = 0, and does not relay a status query sent that way. Not measured yet:

- whether lamps relay light commands; the probes are status queries, which use the other frame format;
- a direct command to a single lamp, which is a short frame of its own;
- lamps the bridge can't reach itself. They need the relays, so forward = 1 stays the default;
- other lamp types, and whether less relaying makes a busy mesh faster.

**Link statistics (RAM only, lost at reboot).** For each light ID the bridge counts:

- status queries that went on air **while it was listening for replies** (a listen, `fastcon_verify_key`, or
  `fastcon_query_state` with `query_listen`); a query sent with no listen running is not counted, since no reply
  could be heard, nor is one without an answer if the listen ended within 2 s. Each frame counts once, at its first copy on air; a retry is a new query for the lights it asks
  (an "all lamps" query counts for every listed lamp on that key). Counted separately for direct and relayed;
- answers: the first reply of a matching kind (a state reply, or the kind asked) from that light within 5 s of
  the query on air, and the latency from on air to that reply. A lamp repeats one reply with the same header
  sequence number and other lamps relay copies, so a copy whose sequence number is one of the light's last 4
  replies, arriving within 3 s of that reply's previous copy, is a repeat and never answers a query (a late copy
  of an earlier answer would otherwise close the next query). The same number heard later is a new reply. A
  query not answered in 5 s, or followed by another query for the same light first, counts as unanswered. The answer rate covers the last 16 finished
  queries;
- every decoded reply advert (a lamp repeats one reply about 17 times): how many, when the last one came, its
  RSSI (min/avg/max), and the advertiser's Bluetooth address (up to 4 distinct addresses per light, then only
  "more"). BRMesh lamps all advertise from one shared, made-up address (as in the [echo
  watch](#echo-watch-relay-detection)), so the address count does not tell lamps or relays apart (other bridges or
  apps may add addresses); the RSSI spread and the copies per reply are the useful relay signals;
- delivery effort: for each query that got an answer, which send its first answer followed (attempt 1 = the first
  send, 2 = the first retry, ...), as min/avg/max and a histogram of 1, 2, 3 and 4 or more, separately for direct
  and relayed. A retry that re-asks a lamp which already answered (an "all lamps" retry) adds no attempt. Retries
  of one query keep its flag and count up, so a lower or equal attempt number, or another flag, starts a new query
  (two queries for one lamp whose retries interleave are not told apart);
- copies heard per reply: the copies of one reply (its repeats, as above) form one burst (a lamp sends ~17
  copies); the average and largest burst, including the last 4 replies, which can still get copies.

A relayed copy of one of the bridge's own status queries is never taken for a reply: a reply's payload byte 1 is
accepted up to 63 (`3f`), a query's is `40`; besides, relayed copies of our frames are recognised as ours and never decoded (see
[Pairing one named lamp](#pairing-one-named-lamp)).

Replies are treated like UDP: any reply from a light is its current state and is never matched to a specific
command. Sequence numbers only drop duplicate copies and feed these statistics.

**Sequence numbers in the log.** Each status query logs its header sequence number once, when its first copy
goes on air: `QUERY seq=NN lights=7,8 forward=F attempt=A on air`. A is which send of its query this is (1 = the
first). An all-lamps query shows `lights=all(7,8)`, the listed lamps on that key; a query that asks no listed lamp
is logged when it is queued instead, as `... queued (no listed lamp: not tracked)`. Each reply line ends with `hdr0=HH seq=NN group=N` (`group`: the
lamp's BRMesh group). Comparing the two shows on hardware
whether a lamp's reply echoes or derives from the query's sequence number, which would allow matching replies to
commands one by one (not verified yet). Header byte 2 is never logged, since it is a mesh key byte.

At most 64 lights are tracked; when a 65th appears the least recently updated one is dropped. The memory for the lamps known at the start
is set aside then; more lamps take it in small pieces. Everything runs
in the main loop. `fastcon_link_stats` (light IDs, empty = every tracked light) queues the lights and the loop
reports one per pass (a light already waiting is not queued twice), one line per light,

```
LINK light=7 queries=12 answered=9 rate=75% lat_ms=140/180/320 rssi=-78/-70/-61 sources=2 replies=96 direct=4/6 relay=5/6 window=12 last_ms=850 src=1a2b,3c4d attempts_direct=1/1.3/2 hist=3/1/0/0 attempts_relay=1/1.2/3 hist=4/0/1/0 copies=10.7/17 bursts=9 quality=rate:75%,attempts:1.2,copies:10.7,rssi:-70,direct:44% group=0 key=1
```

(`attempts_*` = min/avg/max, `hist` = answered at attempt 1/2/3/4+, `copies` = avg/max copies per reply; the
`quality` summary = answer rate, average attempts to the first answer, average copies per reply, average RSSI and
the share of answers to direct sends.)

and fires one Home Assistant event `esphome.fastcon_link_stats` per light with the same data, in pre-formatted
fields (`lat_ms`, `rssi`, `attempts_direct`, `attempts_relay`, `copies`, `quality`; `-` or `-1` = not known
yet). `key` is the number of the key that the last reply came under, so it shows a lamp that still answers on
its old key. Empty in the event and `-` in the log: not known, because that reply had no matching checksum or
the key was forgotten or replaced since. The log and the event show only 16-bit hashes of the source addresses
(`source_hashes`); the full addresses stay in the bridge's RAM and are never logged or sent.
`fastcon_link_stats_reset` clears the table.

## Delivery manager (opt-in)

A lamp sometimes misses a command (bench: a lamp missed 2 of 18 one-shot colour changes) and the bridge cannot tell.
With a `delivery:` block, every `fastcon_lamp_set` (also from the screen) and every command of a [group
light](#group-lights) becomes one **tracked delivery per light**: the bridge asks the lamp for its state after the
command and sends the command again until a reply shows it. The light of a single lamp gets the same with `confirm: true`
([below](#confirmed-commands-for-the-light-of-one-lamp)). Without the block nothing changes: no code of the manager runs and every frame on air is byte for byte what it
was before.

On hardware (one bench lamp, 2026-12-21): red, green, blue and off were each confirmed by the lamp's reply
(the first after 3 sends, the rest after 1, about 150 ms); an on quickly followed by off replaced the pending on and
was confirmed; with the lamp unpowered the bridge resent at 1, 2, 4, 8, 16 and 32 s, asked other lamps to relay from
the fourth send, then slowed to once a minute, and the command was confirmed on the eighth send once the lamp was
powered again (93 s). Taking turns, the limit on power commands, the pause for pairing and `confirm:` are newer: they ran in
host tests only, not on lamps. Outdoors I have heard lamps repeat commands too; how much range that
adds is not measured.

```yaml
fastcon:
  mesh_key: !secret fastcon_mesh_key
  delivery:
    no_readback: [12]   # lamps that never answer status queries (optional)
```

| Option | Range | Default | Meaning |
|---|---|---|---|
| `enabled` | true / false | true (when the block is present) | |
| `fast_interval` | 0.5 to 10 s | 1s | first resend; the fast phase doubles it (1, 2, 4, ... s) |
| `fast_max_gap` | 0.5 s to 10 min | 10min | the doubling stops at this gap: from then on one resend every `fast_max_gap`. With the default it only doubles |
| `fast_phase` | 1 s to 10 min | 32s | the last resend of the fast phase is at most this long after it starts |
| `slow_interval` | 1 s to 10 min | 60s | resend interval after the fast phase, and for lights in slow mode |
| `give_up` | 1 s to 60 min | 3min | the delivery fails if not confirmed by then (trade-off below) |
| `direct_window` | 0 to 10 min | 3s | sends go direct (forward = 0) this long, then relayed |
| `relay_memory` | 0 to 24 h | 60min | how long a light that needed relay starts relayed |
| `listen` | 1 to 10 s | 4s | listen started (or extended) after each read-back query |
| `no_readback` | light IDs | none | never queried (below) |
| `no_readback_repeats` | 1 to 20 | 3 | sends for those lights |

**One delivery, step by step.**

1. `lamp_set` queues its frames as always (power command first for a lamp not known to be on, then the state; a
   temporary group when several lamps share type and data), but with **forward = 0** (direct) unless a light needs
   relay (step 4) or never reads back. That is decided **per light**: lamps of one call with different first-send
   flags are sent one by one, each with its own flag (no shared group frame); a [group light](#group-lights) sends one
   relayed command for all instead. One delivery per light starts; a log
   line `DELIVERY queued` says so.
2. Once every queued frame for the light has gone on air once, the bridge sends a **status query** for it (kind 0,
   the frame `fastcon_verify_key` sends, with the same forward flag) and listens for `listen` (a running listen is
   only extended; pairing keeps its own scan). It waits for a group's command that is on its way ([Temporary
   group](#temporary-group-group-253)). Lights waiting on the same key and flag share one query (bitmap
   form; several lamps answering one bitmap query is **unverified**). Only one delivery query per key and flag is
   queued at a time: the next waits until the last one's copies are all on air. Delivery queries have their own
   scheduler slots, so they never replace a user's `fastcon_query_state`. The usual query retries
   (`query_retries`) apply to them.
3. **Replies are treated like UDP** (decided 2026-12-21): any checksummed state reply from the light (`check=sum`,
   kind 0, 6 data bytes) is the light's current state. Replies are never matched to a command or a sequence number
   (a lamp's reply carries the lamp's own counter, verified on hardware). Duplicates only are dropped: a lamp repeats
   one reply ~17 times with one sequence number, so a copy within 3 s of the previous copy of the same light and
   number is not a new report, and a burst whose first copy was heard **before** the `lamp_set` describes the state
   before the command and is ignored. A burst first heard after the `lamp_set` but before the command's first frame
   went on air is also the state before the command: it is recorded as that, not judged. The burst table holds 16
   bursts; if one still running has to be evicted, replies of that light are not judged until it is surely over (3 s
   after its last copy), so an overflow never turns a late copy of an old burst into evidence. Weak
   (checksum-failing) replies never count.
   - **Delivered** when the reported state matches what was asked: off asked and byte 0 = 0 (the colour bytes keep the
     last colour and are not compared); on asked and byte 0 within **±2** of the 7-bit brightness sent; for a colour
     lamp asked for a colour (not white), red, green and blue each within **±4** of the bytes sent. A colour lamp asked
     for white must report no colour (all three 0); a lamp known to be of another type than RGBW or RGBCW is checked on
     on/off and brightness only, as it isn't known what it reports for white. The type is the lamp list's, else the one
     learned with a heartbeat, else the group light's `type_code`. Cct and dimmable requests are checked on on/off and
     brightness only too. The values of the white channels are never compared. The bench lamp reported exactly the bytes it was sent; the tolerances only absorb rounding. The layout is verified
     for one RGBW lamp (type 43169) only: other types may never match and then fail after `give_up`.
   - **Overridden** when it shows neither the asked state nor the lamp's state from **before** the command nor one of
     this bridge's own earlier `lamp_set`s for it that this one replaced and that went on air (a call replaced before
     its frames aired, as in a slider drag, cannot show; up to 8 are kept): someone else (the phone app, a second bridge, the lamp's remote, a wall switch) changed the lamp.
     The delivery ends `overridden` (reason `changed_elsewhere`) and is **not resent**, so the bridge never undoes
     their change. If they switched the lamp off, the next command brings the power command.
     That also holds when a delivery that switches the lamp on fails, is cancelled or is replaced after the lamp answered that
     it is off, unless it has had another power command or answered that it is on since. Replies carry no time, so this can go
     wrong both ways: an old "off" can cost one extra power command, and an old "on" that is first heard after an "off" can
     cancel the one that was due.
     "The state before" is the last state the lamp reported (kept for 32 lights in RAM) only if it was
     heard at most **10 s** before the `lamp_set`, or during this delivery before its first frame aired. Older reports
     are unknown: the app or a remote can have changed the lamp unheard, and a stale "before" would turn the lamp's
     answer into a false override. 10 s covers the usual case (the reply to the previous command or query, which a
     lamp repeats for ~2 s) and is far shorter than a person comes back to change a lamp. Any other command of this
     bridge for the light (a light entity, `lamp_raw`, ...) also makes it unknown until the lamp replies again.
   - **Not applied yet** when it shows the state from before (or one of our replaced commands), or when the state
     before is unknown (no reply heard yet): logged as `DELIVERY mismatch`, and the next resend comes at once, but
     never sooner than `fast_interval` after the previous one, and **at most 2 times per delivery**; after that
     mismatches change nothing and the normal schedule holds. Such a resend is sent even when the light is due to give
     up its fast slot (step 4); it gives the slot up at the next one.
4. **Resends** (the state frame; the power command too only if the `lamp_set` sent one for that light, a delivery
   it replaced still owed one, or the lamp answered that it is off while it should be on, and never once a reply showed
   the lamp on: a repeated power command can make a lamp that is on flicker. An "off" answer first heard within 3 s of a
   power command is not trusted for this, it can be from before it; replies carry no time) come **often at first, then
   rarely**: `fast_interval` doubled until the gap is `fast_max_gap`, up to `fast_phase`, then every `slow_interval`, then
   `DELIVERY failed` at `give_up`. With the defaults: at 1, 2, 4, 8, 16, 32, 92 and 152 s, failed at 180 s. At most **4 lights** are in that fast phase at once; others wait in **slow mode** (one resend per
   `slow_interval`) until one of the 4 slots is free. While a light waits, one with a slot gives it up after **6
   sends** and waits itself (`DELIVERY wait light=N after 6 sends`), so a few silent lamps don't hold up the others.
   The light that has used the least of its fast phase goes next, then the oldest; one that had a slot before goes
   on where it stopped. So every light gets its whole fast phase, later when many are silent.

   **More tries.** For lamps that miss a lot, set `fast_max_gap: 4s`, `fast_phase: 60s` and `give_up: 5min`: 18 sends in the
   first minute (1, 2, 4, 8 s, then every 4 s), then at 120, 180 and 240 s, failed at 300 s: 21 sends instead of 9. The price
   is radio time (below) and a longer window in which a lamp that gets its power back carries out the old command. 13 silent
   lamps need about 200 s for their fast phases then, and with more than about 20 `give_up` cuts them short.

   **Few power commands.** A lamp that never answers gets the power command at most **2 times direct and 2 times
   relayed** for one turn-on, in this bridge's `fastcon_lamp_set`, a group light and a `bridge_link_lamp_set` alike.
   It may well be on and only out of earshot: another power command can make it flicker, or switch it on again after someone
   switched it off. (An answer that it is off starts the count again.) The last one is on air about 10 s after
   the command; with many silent lamps, which take turns, later (host measurement with the "more tries" settings: up to 19 s with 6, 51 s with 13 and 114 s with
   32). All later resends carry the state only, and brightness and color alone don't switch a lamp on. So **a lamp that is off
   and misses those few power commands gets no further chance to turn on** from the many later resends; they help a lamp
   that is already on. An **off** is different: the state itself says off, so every resend can switch the lamp off,
   up to `give_up`. If the bridge can't hear a lamp and someone switches it on by hand after an off command, a later resend
   can switch it off again. A shorter `give_up`, `no_readback` for that lamp or `fastcon_delivery_cancel` limits that.

   Resends go to each lamp on its own, also after a command to several lamps. Sends within `direct_window` (default: the first
   3) are direct; later ones are **relayed** (forward = 1), their queries too. A light confirmed only after
   that escalation is remembered (RAM, 32 lights, least recently used dropped) and starts relayed for
   `relay_memory`; then direct is tried again. A light confirmed while still direct is marked as not needing relay.
   A delivery that started relayed changes nothing in the memory. Since replies are not matched to sends, "needed
   relay" means "was not confirmed before the switch".
5. **Latest wins:** a newer `lamp_set` for the light replaces its pending delivery (`cancelled`, reason
   `replaced`), and **any** other command for the light (a light entity, `lamp_raw`, identify, effects, a group or
   whole-mesh command) ends it (`superseded`), so the manager never fights another command. Status queries are not
   commands. `fastcon_lamp_set_direct` (a measurement) is never tracked.
6. **Never reads back:** lights listed in `no_readback` get `no_readback_repeats` sends with forward = 1, one every
   `fast_interval` (no doubling, no fast slot: the series is short and bounded; the power command goes with the first 2
   only), no queries and no listen, and end as `unconfirmed` ("sent, unconfirmed"; a matching reply heard
   anyway still confirms). The bridge does not learn this by itself yet: after 3 deliveries of a light in a row
   failed without a single reply, it logs one `DELIVERY hint` (WARN) suggesting the list; any reply resets that count.
   A delivery that a pairing session held up (step 9) doesn't count.
7. **give_up trade-off:** a lamp without mains power (a wall switch off) misses every send and every query; when it
   comes back within `give_up`, the bridge still applies the old command. **With the default that is up to 3 minutes
   after the command:** switch a lamp to red while its wall switch is off, switch the wall on 2 minutes later, and it
   can turn red then. A shorter `give_up` keeps that window small; a longer one gives lamps in a weak spot more
   chances. A newer command from this bridge always replaces the old one. An answer showing someone else's state
   always ends the delivery (`overridden`), whatever `give_up` is.
8. **Callbacks:** `on_delivery` fires only after the delivery table has been changed and the call's lamp state was
   published, in the order the deliveries ended, so an automation may call `fastcon_lamp_set` from it (one pending
   delivery per light still holds, and the state Home Assistant shows is the callback's newer one).
9. **Pairing goes first:** resends wait while a pairing session runs (`DELIVERY paused`), because they would take air time
   from the pairing requests. Afterwards every light goes on where it stopped, with the time to its next send that it had
   left (`DELIVERY goes on`): nothing is sent all at once, and no send is skipped or counted. `direct_window` waits too.
   **`give_up` does not:** it still counts from the command, so a session of 60 s leaves a silent lamp with fewer resends, and one
   as long as `give_up` with none. A new command is still sent at once, once, and the short series of `no_readback`
   lights goes on. Listening alone (status queries) is no pairing session.
10. **MELK scan (melk_scan):** while it holds the scanner, delivery queries wait (no reply could be heard, so they
   are not wasted); resends go on. The other way round, `melk_scan` is refused while FastCon listens, and
   with deliveries pending those listens can run back to back: retry the scan once the deliveries have ended (or
   `fastcon_delivery_cancel` them).
11. **Bounds:** at most 32 pending deliveries (one per light); a 33rd light cancels the oldest (`queue_full`), which has
   had the most sends. 16 finished deliveries are kept for `fastcon_delivery_status`. All of it is RAM only.

**Listening leaves gaps.** Every question keeps the bridge listening for `listen`. With silent lamps those could join up for
minutes, and a new lamp that is waiting to be paired would not get the radio. After 12 s without a gap the bridge asks nothing
more until the listening has run out and 4 s have passed. Resends go on meanwhile.

### Confirmed commands for the light of one lamp

```yaml
light:
  - platform: fastcon
    light_id: 7
    name: "Garden light"
    confirm: true      # needs `delivery:` on the fastcon block
```

Off by default. Tested with simulated lamps, and on one real lamp that the bridge heard badly: 7 of 12 color changes were
confirmed within 7 seconds.

- The command itself goes out exactly as without the option, at once and relayed. Resends are relayed too, from the first one.
- **Only the last of a quick series is confirmed.** The bridge asks when the light has not changed for half a second. Dragging
  a color wheel or a transition causes no questions and no events on the way.
- **An effect is not confirmed,** neither one the lamp runs (`lamp_effects`) nor one of ESPHome: the lamp's color of the moment
  can't be compared. Starting one ends a pending confirmation.
- **The newest command wins,** also one from an action, a group light or the other bridge.
- **If someone else changes the lamp** (app, remote), the bridge stops resending as soon as it hears that, and with
  `state_from_replies` the light shows the new state. If the lamp hadn't reported its state for 10 s before the command, the
  first different answer is taken for the old state, so a change made within that moment can be undone once.
- **A new command doesn't wait for an answer.** The pause after a question ends when the light of a lamp has something to send,
  unless `listen_priority` is set.
- A command that `bridge_link` hands to the other bridge is not confirmed here.

**See in Home Assistant when a lamp didn't confirm.** `packages/fastcon.yaml` already sends the event
`esphome.fastcon_delivery`. `state` is `failed` when no matching answer came before `give_up`:

```yaml
automation:
  - alias: "Garden light did not confirm"
    triggers:
      - trigger: event
        event_type: esphome.fastcon_delivery
        event_data:
          event: failed
    actions:
      - action: persistent_notification.create
        data:
          message: "Lamp {{ trigger.event.data.light_id }} did not confirm the last command."
```

**What it sends.** Only the user's own `lamp_set` frames (the same single-lamp state and power frames, or the
temporary group the call itself used) and kind-0 status queries. Never set-group, set-main, reset, OTA, config or
timer frames. Every frame goes through the normal queue, so `radio_priority`, `listen_priority`, the query reply
windows and round-robin fairness apply as to any frame.

**Radio time.** One attempt is at most the light's two control frames plus one query, each `repeats` times
(default 3 × (`adv_duration` 40 + `adv_gap` 5) ms), and each query copy holds the queue for a 500 ms reply window
while listening. Resends that come due while the previous copies are still queued replace them (latest wins). What bounds
it: at most 4 lights in the fast phase, gaps that grow to `fast_max_gap`, and one delivery query at a time
per key and flag, which asks about several lamps at once. Host measurement with the "more tries" settings (`repeats: 3`, lamps
that need the power command and never answer, frames of 40 ms):

| Silent lamps | Sends per lamp | On air, 1st minute | On air, 5 min | Fast phases end | Listening |
|---|---|---|---|---|---|
| 1 | 21 | 12% | 3% | 1 min | 76 s |
| 6 | 21 | 22% | 9% | 1.6 min | 149 s |
| 13 | 19 to 21 | 25% | 17% | 3.3 min | 255 s |
| 32 | 10 to 16 | 32% | 26% | not all within `give_up` | 296 s |
| 13, the default timing | 8 to 9 | 16% | 7% | 2.1 min | 90 s |

A new command for another lamp takes turns with those resends. Measured the same way, during the 5 minutes, with a
`fastcon_lamp_set` to one lamp that answers; seconds from the command until a copy of its state frame was on air:

| Silent lamps | First copy: average / longest | Third copy, lamp already on | Third copy, lamp to be turned on |
|---|---|---|---|
| 1 | 0.1 / 0.5 | 1.4 / 3.0 | 2.1 / 4.6 |
| 6 | 0.1 / 0.8 | 2.0 / 5.5 | 3.2 / 8.6 |
| 13 | 0.2 / 1.3 | 2.9 / 7.1 | 4.9 / 9.2 |
| 32 | 0.3 / 1.7 | 3.8 / 10.9 | 7.5 / 13.5 |
| 13, the default timing | 0.1 / 1.3 | 1.7 / 6.4 | 2.6 / 8.3 |

So a lamp that catches the first copy follows at once; one that needs the repeats can take several seconds longer while others
are silent. With [`listen_priority`](#radio-and-listen-priority-opt-in) a command can be held a
little longer.

The scan runs `listen` seconds after each delivery query (a running listen is only extended), with the gaps
described below. The listening times in the table were measured before those gaps were added; now they are shorter. For a lamp that is known to be like that, `no_readback` avoids it, but then
the command goes out only 3 times (`no_readback_repeats`).
A listen is the pairing scan (25 ms every 50 ms, 100% between frames with `radio_priority`), which competes with `pairing_watch` and a Bluetooth proxy as described above.

**Visibility.** Log lines (INFO), never with frame bytes, header byte 2 or key material:

```
DELIVERY queued light=7 state=pending attempts=1 direct=1 relay=0 forward=0 elapsed_ms=0 replies=0 mismatches=0
DELIVERY attempt light=7 n=4 forward=1 elapsed_ms=3000
DELIVERY mismatch light=7 n=4 elapsed_ms=3420 (not applied yet: resending)
DELIVERY confirmed light=7 state=confirmed attempts=5 direct=3 relay=2 forward=1 elapsed_ms=4310 replies=2 mismatches=1
DELIVERY wait light=9 after 6 sends: others go first
DELIVERY paused: resends wait for the pairing to end, 2 pending
DELIVERY goes on, 2 pending
DELIVERY failed light=9 state=failed attempts=21 direct=3 relay=18 forward=1 elapsed_ms=300000 replies=0 mismatches=0 reason=no_reply
DELIVERY overridden light=10 state=overridden attempts=2 ... replies=1 mismatches=1 reason=changed_elsewhere
DELIVERY cancelled light=8 state=cancelled ... reason=replaced|superseded|action|queue_full
DELIVERY unconfirmed light=12 state=unconfirmed attempts=3 ... reason=no_readback no_readback=1
```

`fastcon_delivery_status(light_ids)` (empty = all) logs one line per pending and recently finished delivery and
fires one Home Assistant event `esphome.fastcon_delivery` per delivery (`event: status`). The same event fires when a
delivery ends (`event` = `confirmed`, `failed`, `unconfirmed`, `cancelled` or `overridden`), with the fields `light_id`, `state`,
`reason`, `attempts`, `direct_attempts`, `relay_attempts`, `forward`, `elapsed_ms`, `replies`, `mismatches` and
`no_readback` (the package wires `on_delivery` to it). `fastcon_delivery_cancel(light_ids)` (empty = all) ends
pending deliveries; frames already queued still go out once. The queries feed the link statistics as any query sent
while listening.

## Lamp reports

What each lamp last said about itself, next to what it was told, as Home Assistant events. **Not tested on hardware yet.**
The package turns them on; without `on_lamp_report` and `readback:` nothing is kept. To turn them off, take the two
triggers out again in your own YAML, and don't set `readback:`:

```yaml
fastcon:
  on_lamp_report: !remove
  on_light_entity: !remove
```

Lamps answer only when asked. So reports need somebody who asks: [`readback:`](#readback-opt-in), `delivery:`, the
[bridge link](../BRIDGE_LINK.md#readback-the-lamps-real-state)'s `readback:`, or an action that asks and listens.

### `esphome.fastcon_lamp_report`

One event when something changed: the verdict, what the lamp says, or what it was told. The 17 or so copies of an answer
count as one. An event waits until 1 second after the last command or answer (30 seconds at most), a lamp gets at most one
every 2 seconds, and a new answer that says the same is reported at most every 5 minutes. Home Assistant adds `device_id`,
which says which bridge it was. All fields are text; empty means not known.

**With little free memory the events come later.** Right after a start, every program that connects is told all entities at the same
time. Below about 28 KB of free memory, the bridge sends its light entities, lamp reports, link statistics and list of shows one by one, every half
second, below 14 KB every 5 seconds, below 6 KB every 30 seconds, and below 5 KB none until there is room again. It also waits if the
largest free piece is small. They keep their turn; a lamp report
then has the newest state. The log says so at debug level: "Little memory is free". Tested in simulation only.

These numbers are smaller than what ESPHome's `debug:` shows. On a plain ESP32 its "free" also counts instruction memory that nothing here can use, about
23 KB in our builds: 28 KB here is about 51 KB there, and "23 KB free" there can mean that nothing is left.
`packages/free_memory.yaml` adds two sensors with the numbers that count: free now, and the lowest since the start
(worst case: it can be a little lower than it ever really was).

| Field | Meaning |
|---|---|
| `light_id` | the lamp |
| `verdict` | see below |
| `on`, `brightness`, `red`, `green`, `blue` | the lamp's answer: `true` or `false`, and 0 to 255. While off, the color is the last one. White is all three at 0 |
| `warm`, `cold` | the lamp's answer, 0 to 255. The real mix on lamps with both whites (measured by Zoft123 on type 43050). An RGBW lamp says 255 and 255 while it shows white, whatever was sent. Not compared with the command |
| `expected_on`, `expected_brightness`, `expected_red`, `expected_green`, `expected_blue` | the last command. The color is empty if the command had none (white, brightness only) |
| `expected_from` | `command`: this bridge sent it. `entity`: nothing was sent since the restart, this is what the light entity restored |
| `signal`, `signal_best` | dBm, **of the answer as the bridge in `heard_by` heard it**: the latest answer, and the best one since the restart. Not the lamp's own signal: an answer can come through another lamp, and nobody can tell the two apart |
| `heard_by` | `this` bridge, or the `other` one over the bridge link |
| `questions`, `answers` | since the restart. A question and its repeats count once, and only if the bridge listened |
| `age_s` | seconds since the answer the fields above show |
| `known` | `false`: the bridge has neither heard nor commanded this lamp since its start, so its light shows an older state. Empty if the bridge doesn't [ask after a start](#after-a-start-ask_after_start), or the lamp isn't one of those it asks |
| `key` | the number of the [mesh key](#mesh-key-and-key-ring) that answer came under. Empty if the `other` bridge heard it, or the key was forgotten or replaced since |

| `verdict` | Meaning |
|---|---|
| `confirmed` | it answered after the last command and shows what was asked for |
| `different` | it answered after the last command and shows something else: it missed the command, or an app or a wall switch changed it |
| `asking` | a question is out, or planned |
| `no_answer` | asked after the last command without an answer, or three times in a row later on. The state fields are its last answer, see `age_s` |
| `unknown` | nothing is expected, nobody asked since the last command, the bridge asked but didn't listen (or stopped within 2 s), or the answer can't be read: an unknown layout, no color after a white command but no sign of white either, or a white command to a type whose answer to white isn't known. Also if it shows what was asked for, but answered under another key than the one it is listed on (`fastcon_set_light_kvno`), or under a key forgotten since |

The comparison is the delivery manager's ([tolerances](#delivery-manager-opt-in)): 2 of 127 steps of brightness, 4 of 255
per color, for an off lamp only that it is off. After a white command any color in the answer is `different`: the lamp
missed it. No color is `confirmed` only if bytes 4 and 5 of the answer aren't both 0, as on RGBW and RGBCW lamps showing
white ([layout](#state-reply-layout-kind-0)). For a lamp known to be of another type, a white command is judged on on/off
and brightness: `different`, or `unknown` if they fit. After a command for the brightness alone the color isn't compared. An answer that
comes within 3 seconds of a command may be from before it, so it never counts for or against it; it does count as an
answer.

```yaml
event_type: esphome.fastcon_lamp_report
data:
  device_id: 0123456789abcdef0123456789abcdef
  light_id: "7"
  verdict: confirmed
  "on": "true"
  brightness: "201"
  red: "255"
  green: "0"
  blue: "0"
  warm: "0"
  cold: "0"
  expected_on: "true"
  expected_brightness: "201"
  expected_red: "255"
  expected_green: "0"
  expected_blue: "0"
  expected_from: command
  signal: "-61"
  signal_best: "-58"
  heard_by: this
  questions: "3"
  answers: "2"
  age_s: "1"
```

**Home Assistant's database.** The recorder stores every event (10 days by default). With `readback:` on, that can be one per
lamp every 5 minutes even if nothing changes, so up to 288 a day per lamp. To leave them out, in Home Assistant's
`configuration.yaml` (automations still get them):

```yaml
recorder:
  exclude:
    event_types:
    - esphome.fastcon_lamp_report
```

### `esphome.fastcon_light_entity`

Which lamps each light of the bridge has. With it a program can tell which `light_id` belongs to which Home Assistant
entity, without anyone typing the numbers in. One event per FastCon light:

```yaml
event_type: esphome.fastcon_light_entity
data:
  device_id: 0123456789abcdef0123456789abcdef  # added by Home Assistant: its ID of the bridge
  name: Kitchen
  sub_device: "0"
  object_id: kitchen
  group: "true"
  light_ids: "7,11,12"
  send_from: ""
  send_from_why: group
```

| Field | Meaning |
|---|---|
| `name` | the light's name in the bridge's YAML; renaming it in Home Assistant doesn't change this |
| `object_id` | ESPHome's ID of the light, made from the name |
| `sub_device` | `"0"`: the light belongs to the bridge itself. Else ESPHome's number of the sub-device (`devices:`) it is on, as for a lamp in a [lamp slot](#lamp-slots), whose light is always named `Light`. New after 0.1.0 |
| `group` | `"true"`: one light for several lamps (`light_ids:`). `"false"`: one lamp (`light_id:`) |
| `light_ids` | always text: one number, or several with commas and no spaces, lowest first |
| `send_from` | with [two linked bridges](../BRIDGE_LINK.md#change-it-without-a-new-build), the one that is chosen to send this light's commands: `this` bridge or the `other` one. Empty: can't be chosen. New after 0.1.0, as is the next one |
| `send_from_why` | why not: `no_link` (this bridge isn't the primary of a link), `lamp_type` or `group`. Else empty |

- **To find the entity:** among the light entities of the device `device_id`, look at the unique ID. Current Home Assistant
  versions write `MAC/`, the `sub_device`, `/light/` and the `name`, older ones `MAC-light-` and the `object_id`. The entity ID can't be
  used for that, as people change it. A light with `name: None` has nothing after `/light/`; its `name` here is that of its device.
  A light on a sub-device belongs to that sub-device in Home Assistant, but `device_id` here is always the bridge.
- **When:** 5 seconds after Home Assistant (or another program using ESPHome's API) connects, 20 events a second, then
  all lamp reports. Also on the action below.
- Lights marked `internal` are left out, and so are lamps without a light entity and MELK lights.
- There is no mesh key, Bluetooth address or lamp device ID in it.

**If your own YAML has `on_client_connected` under `api:` too,** write it as a plain list of actions. The package uses it to send
these events, and ESPHome adds only a list to a list:

```yaml
api:
  on_client_connected:
  - logger.log: "Connected"
```

| Your form | What happens |
|---|---|
| a list of actions, as above | both run |
| one action without the dash | yours replaces the package's, **without a warning**: no events after a connect |
| `then:` with the actions under it | the same |
| a list of `- then:` blocks | ESPHome refuses the config: `Unable to find action with the name 'then'` |

If you need `then:`, add `- script.execute: fastcon_announce` to its actions.

### The action `fastcon_lamp_report`

It sends every `esphome.fastcon_light_entity` event, whatever `light_ids` says, and then the reports of the lamps in
`light_ids` again (empty = all). Nothing is sent to the lamps. Events are not kept: **a program that starts while Home
Assistant is already connected to the bridge has to call it once.** Without `on_lamp_report` and `readback:` it sends the
lights only.

### Readback (opt-in)

```yaml
fastcon:
  readback:
    settle: 5s           # 4s to 60s: this long after the last command to a lamp
    poll_interval: 60s   # 20s to 24h: while idle, four lamps at a time, in turn. 0s = only after commands
```

With it the bridge asks the lamps of its lights by itself, also those that are only in a group light. An empty `readback:`
uses the values above. Only status queries are sent.

- After a command: up to three questions, 20 seconds apart. Each one is a query with its `query_retries`, and a listen of 6
  seconds.
- Routine questions wait until no lamp has had a command for 10 seconds.
- A lamp that left three questions in a row unanswered is asked once per command, and in turn after 2, 4, 8... times the
  poll interval, up to 15 minutes (or the poll interval, if that is longer).
- **Commands go first.** A question is put on air only when no command waits. A command given while the bridge listens goes
  out at once; at most one question frame (about 45 ms) can be on air before it. `listen_priority` doesn't apply.
- It listens, so it uses the scanner. While pairing runs or MELK scans, it waits. With a Bluetooth proxy, see
  [Sharing the ESP32](#sharing-the-esp32).
- With `delivery:` too, a lamp whose delivery is pending is asked only by that. The other lamps don't wait for it.
- While a [bridge link](../BRIDGE_LINK.md) is up it pauses on the secondary, and on the primary if the link's own `readback:`
  is on: then the secondary asks for both. When the link is down, each bridge goes on by itself.

**Holding the questions.** A component that sends a stream (a show, WLED) calls `hold_asking(ms)` on the controller, again
and again while it runs. Until the time is over (an hour at most per call) this bridge asks nothing by itself: no
readback, no query of the delivery manager, nothing for the bridge link, and the repeats of earlier queries end. Queries
started by an action during that time still go out, with their repeats. It holds only this bridge. The other one doesn't know about it.

A [light show](../SHOWS.md) needs no `hold_asking`: it holds everything above from its start to its end, and refuses the
queries of actions too. Its lamps are `unknown` meanwhile, and afterwards what the show gave them back is expected and asked for.

### Limits

- A bridge knows only its own commands. After `bridge_link_lamp_set` nothing is expected on the primary (the verdict is
  `unknown`), and commands from the app or a second bridge without a link look like `different`.
- An effect, a scene or the power command alone can't be compared: nothing is expected until the next normal command.
- `state_from_replies` changes the light entity, not what is expected.
- The state layout is verified on RGBW lamps, and by Zoft123 for the whites of type 43050. For other types the state and
  the verdict can be wrong.
- At most 64 lamps, those of light entities first. A lamp without an entity can lose its place to another one.
- Kept in RAM only: after a restart the counts start again.
- With `delivery:` alone, an answer in the first 3 seconds confirms the delivery but not the report. Turn on `readback:`
  too.

## Lamp effects in the light

Lamps have effects that they run by themselves; the bridge only sends the start command. With `lamp_effects: true` they are in
the light's effect list in Home Assistant:

```yaml
light:
- platform: fastcon
  light_id: 1
  name: "Garden light"
  lamp_effects: true        # all 21 effects
```

To choose only some, or to set a name or speed, list them instead. Both together also work: `lamp_effects` then adds the
presets that aren't listed.

```yaml
  effects:
  - fastcon:
      name: "Party"
      preset: full_color    # the names the fastcon_effect action uses
      speed: 90             # 1..101, default 60
```

- **What ends an effect:** another brightness, color or white, the effect "None", or turning the light off. Choosing
  exactly the color the light already had changes nothing.
- **After a restart of the bridge** with a `restore_mode` that keeps the state, the light still shows the effect and sends
  nothing. The next color or brightness ends it as usual.
- **Always at full brightness** on the lamps this was tried on (types 43050 and 43169): the effect command has no brightness.
- **`state_from_replies`:** while an effect runs, the lamp reports the color it shows at that moment. The light ignores those
  replies; only a lamp that reports off turns the light off.
- **A light show or an action** (such as `fastcon_lamp_set`) that gives the lamp a color ends the effect in the lamp, but Home
  Assistant keeps showing it in the list. Choose the effect again, or "None". A group light's command ends it in both.
- Only for the light types `rgbw`, `rgbcw` and `rgb`, and not for group lights (these take ESPHome's own `effects:`).
- `lamp_effects: true` takes about 0.5 KB of memory per light (measured with 21 lights and all 21 effects: 10 KB in all).

On two RGBW lamps (type 43169) every effect except the four flashes was started from the effect list, and the lamps' own
answers showed its colors. A color, a new brightness, "None" and off each ended an effect.

Checked on one RGBCW lamp (type 43050) with `state_from_replies` on: Rainbow, a fade and a jump started from the effect list, and
a color, a new brightness, "None" and off each ended them. With the `fastcon_effect` action: the effect also turned on a lamp that was off. The power-on
command didn't end it, a white command did. Turned off and on again with only the power commands, the lamp went on with the
effect. That's why the light always sends its color after switching on.

## Lamp clocks (opt-in)

Lamps run the timers set in the BRMesh app on their own clock. Checked on one lamp (type 43169, firmware build 56): the
timers survive a power cut, the clock does not, and a timer whose time passes meanwhile does not fire. After a clock
command (not one from this bridge) its timers fired again. The lamp's clock can't be read back. On an RGBCW lamp (type
43050) that had lost power, a timer didn't run until the bridge sent its clock command (the button "Set lamp clocks now").

`packages/fastcon_clock.yaml` gives the bridge a clock (NTP and Home Assistant) and adds the switch "Keep lamp clocks
set" (off at first), the button "Set lamp clocks now", and the bridge's time, its last sync and when it last sent a
clock command. With the switch on, the bridge sends the time at start, once a day after 03:00 local time and when the
UTC offset changes (daylight saving). It never sends a time it isn't sure of: no time source heard since start, or none
for 7 days. That goes for the button too; it then logs why, and "Lamp clocks last sent" stays as it was.

- "Last sent" is not a confirmation: it is one unconfirmed command, and a lamp that misses it waits for the next one.
- If Home Assistant and NTP disagree, the lamps get the time of whichever set the bridge's clock last before the send.
- Set `fastcon_clock_timezone`; the default is UTC, and lamps take local time.
- The command has no address and is relayed: every lamp on the key takes it. `fastcon_clock_key` picks one key from the
  key ring, 0 = every key in use.
- Only this command sets the clock: an RGBCW lamp (type 43050) kept its timers but didn't run them until it came. The local
  time in the older timer question (`3a <id> <time>`) didn't start them.
- The bridge can't tell that a lamp lost power. Until the next daily send its timers don't fire: press the button, or
  let a Home Assistant automation press it after an outage.
- Frame (layout seen in app traffic): `89 00 YY MM DD WW hh mm ss`, old protocol, type 5, forward = 1. YY = year - 2000.
  WW is the weekday, and **its numbering is unverified**: the bridge sends 0 = Sunday .. 6 = Saturday, as in the app's
  code and one capture (2 on a Tuesday), but an older capture had 7 on a Saturday. If lamps use it, timers set for
  certain weekdays could fire on the wrong day; timers for every day would not be affected.

## Lamp timers

Lamps store timers and run them on their own, without the bridge. **Verified** on RGBCW lamps (type 43050), which have
**3 slots**. Each holds a time, on or off, once or every day, a brightness and a color.

| Action | What it does |
|---|---|
| `fastcon_timers_read(light_id)` | asks the lamp for its timers |
| `fastcon_timer_set(light_id, slot, time_of_day, on, daily, brightness, red, green, blue, warm, cold)` | sets one slot (1..3); needs `allow_persistent_commands: true` |
| `fastcon_timer_clear(light_id, slot)` | empties one slot; needs `allow_persistent_commands: true` |

`time_of_day` is `"HH:MM"` in 24 hours, `brightness` 1..127. Give either `red`, `green` and `blue` or `warm` and `cold`
(0..255, the others 0). For an off timer they are all ignored. The result comes as the Home Assistant event `esphome.fastcon_timers`: `light_id`, `result` and, when the
result is `ok`, `timer_1` to `timer_3` as text (`07:30 on daily brightness=100 red=255 green=0 blue=0`, or `empty`).

| `result` | Meaning |
|---|---|
| `ok` | the lamp's list as it reported it, after the change |
| `no_answer` | the lamp didn't answer; **nothing was changed** |
| `not_confirmed` | the change was sent (up to 4 times), but the lamp never reported it: read the timers again |
| `refused` | nothing was sent: a value was out of range, `allow_persistent_commands` is off, or another timer command, a pairing session or a light show was running. The log says which |

- **The lamp needs to know the time.** It loses its clock in a power cut and then keeps its timers without running them:
  see [Lamp clocks](#lamp-clocks-opt-in).
- **Other timers stay.** One command replaces all 3 slots, so the bridge always reads the list first, changes one slot, sends
  it and reads it back. Timers made in the BRMesh app are kept.
- **Colors are stored as shares,** so the brightest red, green and blue and dim ones with the same mix are the same timer: use
  `brightness`. A timer can't mix color with warm or cold white.
- **A timer that runs once** stays in its slot afterwards, shown as `disabled`. If one runs while the bridge changes a slot, the
  bridge doesn't switch it on again: it reads the list again before every further try. Checked on
  one RGBCW lamp, with the timer in the slot being changed and in another one. Two cases remain in which a timer that has run
  stays on for the next day:
  - it runs in the moment between the lamp's answer and the write that follows (seen once on that lamp, with the change timed
    to the second);
  - you set a timer again that has already run, and it runs before the bridge has checked it: then it is written again.
- **Pairing or a light show ends a timer command that is still running:** `no_answer` if nothing was sent yet, else
  `not_confirmed`. While one of them runs, new timer commands are refused.
- Lamps without the `color_timer` capability use an older list (4 slots, on and off only). These actions don't read or set it.

**Frames** (new protocol). The question is `00 55 <id>`, the command `00 53 <id> <slot 1> <slot 2> <slot 3>`, and the
answer has kind 12 with the same 15 bytes. Each slot is 5 bytes:

| Byte | Content |
|---|---|
| 0..1 | little endian: bits 0..4 hour, bit 5 enabled (the lamp clears it when a one-time timer has run), bit 6 on, bit 7 every day, bits 8..13 minute, bit 14 the channel bytes are whites, bit 15 set by the BRMesh app for lamps with only white (no effect on an RGBCW lamp) |
| 2 | brightness 0..127 |
| 3, 4 | red, green; the lamp shows blue as what is left of 255 (`ff 00` red, `00 ff` green, `00 00` blue, `55 55` all three equal). With bit 14: cold, warm |

All of this was seen on one RGBCW lamp: timers were stored, read back and left to run, and the lamp's state was read
afterwards. Two more lamps of that type answered the question.

## Lamp heartbeats (interview data)

A lamp sends a **heartbeat** after it is paired and after the phone app changes its group or main device. Lamps
were not seen to send one periodically or at power-up (seen in app analysis; a bench lamp sent nothing for 55 s
after a power cycle). The heartbeat is the only frame that tells what the lamp is: its firmware family, a factory
code, a build number and a capability bitmap. The bridge decodes the heartbeats it hears while it scans
(pairing, `listen`, `fastcon_verify_key`'s listen, and `pairing_watch`'s light scan). It sends nothing for this.

Heartbeat frame: old protocol, frame type 3, 16 (or 24) bytes, payload encrypted with the mesh key (a lamp on an
older key of the ring is decoded with that key). Payload layout (seen in app analysis):

| Payload byte | Meaning |
|---|---|
| 0 | low nibble 4 = heartbeat |
| 1 | light ID, low byte (bits 8..11 are in the header) |
| 2 | group |
| 3 | family (version part 0) |
| 4 | factory code (version part 1) |
| 5 | build (version part 4) |
| 6..9 | ability1, 32-bit (version part 3) |
| 10..11 | ability2, 16-bit (version part 2) |

The vendor app shows it as `family.factory.ability2.ability1.build`, e.g. `4.4.0.3850.56`. **The byte order of
ability1 and ability2 is unverified**: little-endian is a guess that fits the one version string seen. The
decoder is `components/fastcon/fastcon_heartbeat.h`.

Capability bits, as the vendor app reads them: bytes 0..3 are ability1's bytes from
the lowest up, bytes 4..5 are ability2's. Names are the app's; what each one does on a lamp is unverified.

| Byte | Bits |
|---|---|
| 0 | 0 controller, 1 timer, 3 room_scene, 4 color_switch, 5 scene_control, 6..7 minimum brightness (none 2, bit 6: 7, bit 7: 13, both: 20) |
| 1 | 0 color_jump, 1 room_scene_except, 2 temp_group, 3 status_upload, 4 gateway, 5 cw_switch, 6..7 scene limit (10 / 16 / 32 / 64) |
| 2 | 0 backlight, 1 sync_bind, 2 super_panel |
| 3 | 0 alexa, 1 white_mode, 2 dazzle, 3 group_scene, 4 slow_rise, 5 radar_uart, 6 power_cut, 7 atom_switch |
| 4 | 0 config_lock, 1 fan_light, 2 mic_open, 4 group_main, 6 color_timer |

The heartbeat carries no device type: the bridge takes it from the pairing answer when the lamp was paired in the
same session, else from the lamp list, else reports 0.

What the bridge does with a heartbeat:

- Logs one line per lamp when the heartbeat is new or changed (lamps repeat it), e.g.
  `HEARTBEAT light=16 type=43169 version=4.4.0.3850.56 group=0 caps=timer,room_scene,color_jump,room_scene_except,temp_group,status_upload`.
  `caps` lists the set bits by name, then `min_brightness=N` / `scene_limit=N` when not at their default, then
  any bit the table does not name as `b<byte>=0x<mask>`; `none` if no bit is set.
- Keeps the last heartbeat of up to 64 light IDs **in RAM only** (gone after a reboot until a lamp sends one
  again). Not in flash: the stored known-lamps record has a fixed layout that an older or newer build would
  reject, and heartbeats come in bursts that would cost flash writes. Home Assistant keeps it instead. When the
  table is full, the light ID heard from longest ago **that is not in the lamp list** makes room. Only when all
  64 records are listed lamps does a listed lamp's heartbeat replace the oldest listed record; a heartbeat
  from an unknown ID is then dropped (logged at INFO).
- The device type comes from a pairing lamp only while its pairing session runs, only for a heartbeat under
  the active key, and only for a lamp offered or confirmed in that session. A type learned that way is kept.
- Calls `on_lamp_info` (variables `light_id`, `type`, `version`, `caps`, `group`). The package turns it into a
  Home Assistant event `esphome.fastcon_lamp_info` with `light`, `type`, `version`, `caps`, `group`; Home
  Assistant adds `device_id`. No extra permission is needed: "Allow the device to perform Home Assistant
  actions" gates action calls only, not `esphome.*` events.
- `fastcon_lamp_info(light_ids)` logs the stored heartbeat of each light (`LAMP_INFO ...`) and fires the event
  again; a light with none logs "no heartbeat heard since boot". The controller method is
  `get_lamp_heartbeat(light_id)`.

**Heartbeats are not authenticated.** The version, capabilities and group they report are interview information
only: never use them for a security decision. A heartbeat for an unknown light ID cannot push a listed lamp out of
the table.

Hardware status: the layout and capability table come from app analysis and one capture; no lamp has been
decoded by this firmware yet. Heartbeats appear only around pairing or a config change, so the bridge can't
request one from a paired lamp without changing its settings, and it does not try.

## Sharing the ESP32

FastCon uses no connection slots, owns the advertising set while sending, and scans only while pairing,
listening or with `pairing_watch`. With the experimental Bluetooth proxy (which scans all the time) these
FastCon scans may be unreliable; light commands are not affected. `esp32_ble_server` and
`esp32_ble_beacon` cannot be combined with FastCon. Details: [components/README.md](../../components/README.md).

**Sharing the scanner with the MELK scan.** In a firmware with both components, `melk_scan` and FastCon's scans
never run together: `melk_scan` is refused while FastCon pairs, listens or runs `pairing_watch`, and while a
MELK scan runs (at most 30 s) FastCon refuses pairing and `listen`, skips the listen after a query (the query
still goes out) and holds the pairing-watch scan. Details: `docs/protocols/elk_bledom.md`, "MELK scan".

## Known issues

- **Lamps can ignore a bridge that has just started**, if something else (or the same bridge) controlled them before.
  Seen with several lamps after swapping one bridge for another, and once with a single lamp that kept ignoring
  commands after the bridge restarted. Power-cycling the lamps brought them back each time. Probably the bridge used
  message numbers again that the lamps still remembered. It now goes on with its numbers after a restart
  ([Message numbers](#message-numbers)). Tried on one lamp: before, it ignored the first command after 3 of 5
  restarts, now it took all 8. Not tried after a power cut. A new or
  swapped bridge starts at a random number, so it can still happen there, but less often. If it does, turn the lamps off
  at the wall once, wait about 5 seconds, then turn them on. Don't flick the switch several times: that resets some lamps.
  If a power cycle doesn't help, please report what happened before.
- Status replies: see above.
- The FastCon frame-level LISTEN diagnostic (`FASTCON_LISTEN_LOG` build flag) is for development only. Do not
  enable it on a normal build, and do not share its logs.

## Safety

- Address lamps by light ID; avoid commands to stored groups or broadcasts unless you mean every lamp in the group.
- Never pair, reset or change stored settings of a lamp you do not own. Pairing writes your mesh key into the
  lamp; `allow_persistent_commands` unlocks commands that change settings stored in the lamp.
