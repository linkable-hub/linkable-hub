# Bridge self-test

The self-test runs a short, fixed light show on **one** lamp and writes a report you can paste into a
[Compatibility report](../.github/ISSUE_TEMPLATE/compatibility-report.yml) issue. It helps us check that a
product really works before it is listed as verified ([devices/README.md](../devices/README.md)).

It is off by default: nothing of it is in your firmware until you add the package.

## Turn it on

Add the package after your protocol package(s) and flash once:

```yaml
packages:
  fastcon: !include packages/fastcon.yaml      # and/or elk_bledom
  self_test: !include packages/self_test.yaml
```

This adds:

- three Home Assistant actions: `esphome.<device>_fastcon_self_test` (field `light_id`),
  `esphome.<device>_melk_self_test` (field `mac`) and `esphome.<device>_self_test_cancel`;
- a "Self-test" text sensor that shows progress and, at the end, a one-line summary;
- a Home Assistant event `esphome.bridge_self_test` with the whole report.

For a button per lamp, add a template button to your own YAML (the examples in
[examples/](../examples/) have one, commented out):

```yaml
button:
- platform: template
  name: "Self-test: Garden light"
  entity_category: diagnostic
  on_press:
  - lambda: id(self_test).start_fastcon(1);                      # the lamp's light_id
  # or: id(self_test).start_elk_bledom("BE:28:4A:00:00:00");           # the lamp's address
```

Settings in the `bridge_self_test:` block: `step_interval` (time per step, default 2.5 s) and
`step_timeout` (how long a step waits for the lamp, default 20 s).

## What it does

Watch the lamp while it runs. The steps are about 2.5 seconds apart; a test takes about half a minute, longer
when the lamp does not answer (each step waits up to `step_timeout`).

| Step | Name | What the lamp should do |
|---|---|---|
| 1 | `on` | Turn on, full brightness (white on a color lamp) |
| 2 | `red` | Red (color lamps only) |
| 3 | `green` | Green (color lamps only) |
| 4 | `blue` | Blue (color lamps only) |
| 5 | `dim25` | About a quarter brightness |
| 6 | `bright100` | Full brightness |
| 7 | `off` | Turn off |
| | `restore` | Go back to how it was before the test |

On white-only lamps the color steps are skipped and show `result=skipped`.

What it sends: only normal light commands (on/off, color, brightness), the same ones a Home Assistant light
sends, to that one lamp. It never sends anything that changes a lamp's settings: no pairing, reset, keys, pixel
count or firmware. For MELK lamps it also listens for 3 seconds to read the lamp's advertised name; listening
sends nothing.

How it checks each step:

- **FastCon lamps** report their state. With the delivery manager on, its result is used; otherwise the bridge
  asks the lamp for its status after each step and compares.
- **MELK lamps** do not report their state, so the bridge can only say whether it sent the step. Your own
  "what I saw" ticks in the issue are the proof for these lamps.

### Restore

At the end the bridge puts the lamp back as well as it can:

- FastCon: the state the lamp reported at the start, or else what the bridge last told it. If neither is known,
  restore is skipped (`state_before_unknown`) and the lamp stays off.
- MELK: the last light command this bridge sent to the lamp since it booted (`from=commanded`). MELK lamps do not
  report their state, so the bridge cannot check that the lamp still looked like that: a change made with its
  remote or phone app, or a power cut, is not seen, and the restore overwrites it.
  - If the bridge has sent the lamp nothing since boot, or its last command was a raw `melk_write` or stopped
    part-way, the state before is unknown: restore is skipped (`state_before_unknown`) and **the lamp stays as the
    last step left it**: off, or that step's color if you cancelled. Set it back yourself. The state
    Home Assistant shows after a reboot does not count, because it was never sent to the lamp. To get a real restore,
    set the lamp from Home Assistant once before the test.
  - A lamp effect (scene or symphony) that was running is not started again. The lamp goes back on with the
    light's color and brightness, and the restore line says `note=effect_not_restarted`.

Cancelling before the first step (while the test is still reading the lamp's state or name) changes nothing, so
nothing is sent back: restore shows `result=skipped note=not_needed`.

### When it refuses

It does not start, and the "Self-test" sensor says why, when:

- another self-test is running (only one at a time);
- FastCon pairing or a MELK scan is running;
- the FastCon lamp was commanded in the last 3 seconds;
- the light ID is not 1 to 255, or the address is not in `BE:28:4A:00:00:00` form.

A command for the lamp sent through this bridge during the test (Home Assistant, an automation, another API call
on its light entity) stops the test: it does not restore (your new command wins) and reports
`outcome: interrupted`. With the FastCon delivery manager on, a change made elsewhere (the phone app, a remote)
is also noticed while a step is waiting for its result, and stops the test the same way. Otherwise the bridge
does not see changes made elsewhere: they show up as a `mismatch` on a step, and the restore at the end then
sets the lamp back to its state from before the test. A MELK `melk_write` action sent straight to the
controller (not through the light entity) is not noticed either. The cancel action stops the test and restores
the lamp.

## The report

The report is printed in the device log at INFO level, sent in the Home Assistant event, and summed up in the
"Self-test" sensor. In the log it looks like this:

```text
---- LinkaBLE Hub self-test v1 ----
format: 1
firmware: v0.1.0-12-gabcdef0
esphome: 2026.10.1
chip: esp32s3 rev 0.2 cores 2
protocol: fastcon
lamp: light_id=5 kind=color kind_from=lamp_list
lamp_type: 43050 class=rgbcw
heartbeat_version: 1.2.0.4096.7
heartbeat_caps: timer,color_switch,status_upload
fastcon_component: 0.1.0
readback: status_query
state_before: reply=yes commanded=yes
step 1 on: sent=yes result=confirmed attempts=1 replies=1 ms=812
...
step 7 off: sent=yes result=confirmed attempts=1 replies=1 ms=640
restore: sent=yes result=confirmed from=reply_and_commanded
outcome: complete elapsed_ms=23456
summary: steps=7 confirmed=7 mismatch=0 no_reply=0 unconfirmed=0 sent=0 not_sent=0 skipped=0 interrupted=0
check: crc32=1a2b3c4d
---- end ----
```

(The numbers above are made up.) What the lines mean:

- `firmware`, `esphome`, `chip`: which build and board ran the test.
- `lamp`: FastCon light ID and lamp kind (`color`, `cold_warm_white`, `dimmable`) and where the kind came from.
  For MELK: the first three bytes of the address and a short ID (see Privacy).
- `lamp_type`, `heartbeat_*`: what the FastCon lamp says about itself (type ID and the version and
  capabilities in its heartbeat), or that nothing was heard.
- `state_before`: what the restore can use. FastCon: `reply` (the lamp reported its state) and `commanded` (the
  bridge had set it). MELK: `light_entity` (the lamp has one in this firmware) and `commanded`: `yes` (the bridge
  sent it a light state since boot), `effect` (it sent an effect) or `no` (unknown, nothing is put back).
- `advertised_name` (MELK): the name the lamp advertises, `other` when it does not start with `MELK`,
  or `not_seen`.
- `readback`: how steps were checked.
- `step` lines: `sent` (whether the command went out), `result`, `attempts` (FastCon: sends; MELK: connections
  opened), `replies` (status replies heard), `ms` (time to the result), and sometimes `note`. `sent` is `yes`, `no`
  or `unknown`: for a step stopped by a cancel or an interruption before it had a result, the bridge still says
  whether its command went out (FastCon: the bridge took the command; MELK: the lamp's write finished
  or failed), and `unknown` when it can't tell (MELK: the write was still queued or connecting, and a newer
  command for the lamp may have replaced it before it aired).
- `result` is one of: `confirmed` (the lamp reported the new state), `mismatch` (it reported something else),
  `no_reply` (no answer), `unconfirmed` (the delivery manager could not confirm), `sent` (MELK: written, no
  readback possible), `not_sent` (could not be sent; the note says why), `skipped`, `interrupted` (the note
  says what: `cancelled`, `changed_elsewhere` (changed outside the bridge, seen by the delivery manager),
  `replaced` (another command for the lamp replaced the step's delivery) or `commanded_elsewhere`).
- `check`: a CRC-32 of the lines above it. It shows the block was copied without changes. It is **not** proof:
  anyone can make a matching check line. Your report is trusted because a person stands behind it.

## Privacy

The report never contains your mesh key, Wi-Fi details, IP addresses, API keys, device or lamp names you chose,
or a full Bluetooth address. A MELK lamp appears only as the first three bytes of its address (which say who
made the chip) and an 8-character ID made from the address with a random value stored on your bridge, so the ID
cannot be turned back into the address and differs between bridges.

**Copy only the block from `---- LinkaBLE Hub self-test v1 ----` to `---- end ----`.** Other log lines
around it can contain full Bluetooth addresses.

## Send it in

1. Run the test and watch the lamp.
2. Copy the block from the log, or from the event in Home Assistant (Developer tools > Events, listen to
   `esphome.bridge_self_test`).
3. Optional: check it yourself with `python3 scripts/self_test_report.py -` and paste the block (end with
   Ctrl-D). It confirms the check line, warns about anything that looks like an address, and tells you when no
   step reached the lamp (such a report shows nothing about the product; move the bridge closer and run it again).
4. Open a new issue with the Compatibility report form
   ([template](../.github/ISSUE_TEMPLATE/compatibility-report.yml)), paste the block
   into "Self-test report", and tick each step you saw the lamp do.

A self-test report backs up your one report. Products still need reports from 3 different people to become
verified; the rules are in [devices/README.md](../devices/README.md).
