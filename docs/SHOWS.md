# Light shows (experimental)

A light show is a scene that moves: all lamps breathe together, or a light runs along them. The show is a small file. The
bridge keeps it and plays it by its own clock, so nothing has to arrive over Wi-Fi at the right moment. FastCon / BRMesh
lamps only.

**Status:** Breathing was played on one real RGBW lamp: it started, ended and gave the lamp its look back. The other shows, and several
lamps at once, are tested only on a computer with simulated lamps. The command it fades lamps down with was also tried on one
RGBCW lamp: it changed the brightness, and the lamp kept its color and stayed on.

## Safety

**Flashing light can cause seizures in people with photosensitive epilepsy.** The bridge therefore limits every show,
whatever its file says:

- The bridge **aims at 2 flashes a second**, for each lamp, for the average of all lamps, and for all lamps counted as if they
  were one. In simulation (4,000 random shows, no missed commands) it was up to 2.5 in a lamp and in the average, and up to 3
  in all lamps as one. The usual limit is 3; the bridge aims lower because lamps miss commands (see below).
- A show without `flashes: true` is held to 1 flash a second in each color of a lamp while its steps play. Its brightness, the
  fades at the start and the end, and giving the lamps back are held to the 2 above.
- A show with `flashes: true` starts only if you say so in the action (`acknowledge_flashes: true`), each time. Do that only
  if nobody who can see the lamps is at risk.
- Every show ends after `max_run_time`, 10 minutes unless you change it.

**What counts as a flash:** a change in red, green or blue, or in the brightness of all three together, and the change back.
(All lamps as one are counted by color only; in the same simulation their brightness reached 3 flashes a second too.) White
counts as all three colors at full, and a change between white from the white LEDs and white from colors counts too, because
the two are rarely equally bright. A change counts from 5 % of a lamp's full
light on, or from about a tenth of the range as the eye sees it, which is less light when the lamp is dim. The usual definition
(WCAG 2) counts from 10 % of the full light on. The bridge takes half of that because it knows the level it sends, not the
light a lamp makes of it.

**Missed commands can make more flashes than the bridge sends.** Each lamp misses different ones, so they get out of step. In
a simulation of the fastest show there is (all lamps up and down four times a second, 8 lamps, 2,000 runs), one lamp stayed at or
below 2.5 flashes a second, but all lamps counted as one reached:

| Commands each lamp misses | none | 10 % | 20 % | 33 % |
|---|---|---|---|---|
| Flashes a second, at worst | 2 | 5 | 6 | 7 |

So with lamps far from the bridge, a show with `flashes: true` can go past 3. Don't rely on the limit there.

**So can lamps whose white LEDs are much weaker than the color LEDs.** The bridge can't know that. In simulation, with white LEDs
at 40 % of the color LEDs, a show with `flashes: true` that switched between white made from colors at 100 % and the white LEDs at
63 %, in steps of 125 to 150 ms, reached 3.5 flashes a second in one lamp.

What else this can't do: it knows what the bridge sends, not what your lamps look like. It doesn't count commands from
elsewhere, such as an automation that switches lamps during a show, or another app. It is a limit, not a guarantee. If in
doubt, don't run a show. The three that come with the firmware have no strobe.

## Play a show

Add the package and list your lamps ([full example](../examples/fastcon-shows.yaml)):

```yaml
packages:
  fastcon: !include packages/fastcon.yaml
  light_shows: !include packages/light_shows.yaml

light_shows:
  lamps: [1, 2, 3, 4, 5, 6]
```

- **`lamps`**: the light IDs, in the order a light should run along them. Up to 64. The type comes from the lamp's own light;
  for a lamp without one, write `{light_id: 7, light_type: dimmable}` (`rgbw` if you say nothing, else `rgbcw`, `rgb`,
  `cct`).
- **`parts`** (optional): which of your lamps are `a`, `b` and `accent`. A show may use these names, and you decide which
  lamps they are, for example left and right. Without it, every other lamp of the show is `a`, the rest is `b`, and the first
  lamp is the `accent`.
- **`shows`** (optional): the shows to put on the bridge, up to 16. Without it, the three that come with it. Your own are files
  next to your YAML: `shows: [breathing, my_shows/sunset.yaml]`.
- **`max_run_time`** (optional): from 10 seconds to 60 minutes.

Then, in Home Assistant (the names start with your bridge's name):

```yaml
action: esphome.my_bridge_light_show_start
data:
  show: chase                  # the file's name without .yaml
  acknowledge_flashes: false
  seconds: 0                   # end earlier than max_run_time; 0 = no
  light_ids: []                # only some of your lamps, for example [2, 5]; [] = all
```

Home Assistant wants every field each time. **If you have automations or scripts from before `light_ids` existed, add
`light_ids: []` to them**, or Home Assistant refuses the action. An empty list always means all lamps, so be careful with
templates: one that finds no lamp comes out empty and starts the show on all of them. The bridge can't tell the two apart.
Check in the automation that the list isn't empty before it starts the show.

`light_show_stop` ends it. The sensor "Light show" says `off`, `playing: chase`, `restoring`, or `refused: ` and why. A button
in your YAML can start and stop a show without Home Assistant, as in the example.

| Comes with it | |
|---|---|
| `breathing` | All lamps breathe together, slowly, in white, orange and blue |
| `chase` | A light runs along your lamps, one lamp a second |
| `roll_the_dice` | All lamps run through the colors, then stop one after another, each at a color of its own |

### On some of your lamps

`light_ids` starts a show on the lamps you name, for example one room. For a group, list its lamps: the same IDs as in the
`light_ids` of its group light.

- **Only lamps in `lamps:` can be chosen.** With any other ID the show isn't started, the sensor says which ID it was, and a
  show that runs goes on. The order in which you name them doesn't matter: a chase runs in the order of `lamps:`. An ID given
  twice counts once.
- **The other lamps are not addressed,** and nothing is given back to them at the end or after a restart. But one can follow
  for a few seconds: lamps that show the same thing share a command, and a lamp only knows from an earlier message whether
  that is for it. If it was in the show or group light before and misses that message, it takes part. The bridge repeats the
  message about every 5 seconds. In simulation, with a show on 6 lamps and then one on 3 of them, another lamp followed in 0.4,
  2.5 and 10 % of the shows when a tenth, a fifth and a third of all commands were missed, for 5 to 8 seconds on average and
  rarely more than 11. Afterwards it stays as it was at that moment, and Home Assistant doesn't know. Set it again by hand,
  with its color and brightness, and it is right at once.
- **Parts:** `a`, `b` and `accent` are what is left of yours. If nothing is left of one, or you haven't set it, it is made from
  the chosen lamps: every other one is `a`, the rest `b`, the first the `accent`. With a single lamp `b` is empty, so steps for
  `b` change nothing.
- **One show at a time.** If you start one on other lamps while a show runs, it takes over: lamps of the first that aren't in
  the second get back what they showed, while the second starts already. In simulation that took up to 1.2 seconds with four such
  lamps, and about 7 with 37 that all looked different (the steps of the
  second show began only then).
- **On a button:** `start("chase", false, 0, {1, 2, 3})`: flashes allowed, seconds, light IDs. All three can be left out.

The three shows that come with the firmware were played in simulation on one, two and three lamps. On one lamp, `chase` becomes
a light that comes and goes, one second each.

### What happens during a show

- **Start:** the lamps fade down, change to white, and fade up again, in about 2.5 seconds. A lamp that was off is switched on
  for the show, and may light up briefly before it is dimmed. If the bridge doesn't know a lamp's color, the lamp turns white
  first, at almost full brightness, and then fades down.
- **Lamps with an effect of their own:** the show ends it. Each lamp's first command therefore says color and brightness: on
  the one lamp tried, a command with the brightness only ended the effect and brought back the look from before it, at the old
  brightness.
- **Your commands come first.** A lamp that you switch or change during a show leaves it and keeps what you set. When no lamp
  is left, the show is over. A group light takes only its own lamps out, also one that uses a group stored in the lamps.
- **A scene, or another command to the whole mesh, ends the show at once.** The bridge can't know which lamps it changed, so it
  gives none of them back: lamps that the scene doesn't touch stay as the show left them, while Home Assistant shows their
  state from before. Switch those by hand.
- **Nothing else gets in between:** the bridge asks the lamps nothing during a show, and refuses pairing, listening and
  [timer commands](protocols/fastcon.md#lamp-timers). Checks
  and resends (`delivery:`) wait, the time until a command counts as failed too, and go on after the show.
- **Lamp reports** ([what they are](protocols/fastcon.md#lamp-reports)) say `unknown` for the lamps of a show while it runs: nobody
  asks them, and an answer that is still on its way doesn't count, because it could only show the show. After it the reports
  expect what each lamp got back, and the lamps are asked again. After a scene that ended the show they expect nothing.
- **Home Assistant** keeps showing what the lamps were set to before the show, because that is what they get back.
- **Stop** works at once, also in the middle of a fade: from then on the bridge only gives lamps back. Six lamps take about a
  second, 16 or more about two. A single lamp can wait a little over a second if its change would be one flash too many.
  If the bridge's Bluetooth takes no commands just then, it waits as long as that lasts and gives the lamps back afterwards;
  after 30 seconds it goes back to ESPHome's usual pace for that.
- **End:** every lamp gets back what the bridge last sent it. If the bridge doesn't know that, the lamp is switched off. An
  effect that runs in the lamp itself is not started again, and changes made in the BRMesh app are not known to the bridge.
- **With a linked second bridge:** a lamp that you set through it (`lamp_set` of the link) leaves the show like any other. In a
  show on the second bridge it leaves too, but that bridge isn't told the new state, so a later show there gives back an older
  one. If the link drops while the second bridge plays a show, it usually comes back only after the show, because the show
  needs the radio time in which that bridge would call the first one.
- **Lost connection:** the show runs on without Wi-Fi and Home Assistant, until it ends or its time is up. A button on the
  bridge still stops it.
- **Restart in the middle of a show:** no show starts by itself. The bridge gives the lamps back what they showed before.
- **A show after a restart:** the bridge then knows only what ESPHome restored for each light (`restore_mode`), and that is
  what the lamps get at the end. ESPHome's default is `ALWAYS_OFF`: a lamp that you haven't switched since the restart is then
  off after the show, even if it was on. `restore_mode: RESTORE_DEFAULT_OFF` on the light keeps its last state instead.

## Write a show

```yaml
format: 1
name: Evening
author: Your name
description: Slow blue and white, with one lamp in orange.
repeat: 0                 # until stopped
steps:
- fade: {to: 40, color: blue, time: 4s}
- fade: {to: 100, color: orange, time: 3s}
  lamps: accent
- breathe: {low: 30, high: 80, period: 8s, time: 24s}
  lamps: b
- hold: {time: 5s}
```

A show has no lamp numbers and no names, so it works in any home, and you can share the file as it is.

| Field | |
|---|---|
| `format` | always 1. A later version of the format gets another number, and a bridge refuses one it doesn't know |
| `name` | up to 40 characters |
| `version`, `author`, `description` | optional, for people |
| `flashes` | `true` if the show has flashes (see [Safety](#safety)). A file that needs it and doesn't have it is refused |
| `repeat` | how often the steps are played: 1 if you leave it out, up to 1000, or 0 = until stopped |
| `steps` | 1 to 64 steps, one after another |

Each step is one of these. `lamps` next to it says who takes part: `all` (if you leave it out), `a`, `b` or `accent`. The
others stay as they are.

| Step | What it does | Fields |
|---|---|---|
| `hold` | nothing changes | `time` |
| `fade` | brightness goes to a level | `to`, `time`, and if you like `color` |
| `breathe` | brightness swings between two levels, starting at the high one | `low`, `high`, `period`, `time`, `color` |
| `chase` | a light runs along the lamps in your order | `level`, `back_level`, `step` (time per lamp), `time`, `color`, `back_color`, `width` (lamps lit at once). If that is all lamps, the light is away for one step after each round |
| `spin` | all lamps run through the colors | `turn` (time for all colors), `time`, `level` |
| `land` | like spin, but one lamp after another stops, one every `turn`, at a random color | `turn`, `time` (how long it stays after the last one), `level`, `colors` (the ones to pick from) |

- **Levels** are 1 to 100 %, in even steps for the eye. There is no 0: a show never switches a lamp off.
- **Times** are `500ms`, `6s` or `2min`: a step takes 100 ms to 10 minutes; a period, a turn or a step of a chase 200 ms to 60
  seconds.
- **Colors** are `white`, `red`, `orange`, `yellow`, `green`, `cyan`, `blue`, `purple`, `pink`, or `"#RRGGBB"`. A new color
  comes at once; only brightness fades. `colors` takes up to 24, without white.
- **Lamps that can't show it** do what they can: a dimmable lamp follows the brightness, a warm and cold white lamp stays white.

A show file is plain data. There is no code, no template and no include in it, anything unknown is refused, and a file can't be
larger than 16 KB. So the worst that a file from a stranger can be is ugly.

### Try it without lamps

```
scripts/show_preview.py my_shows/evening.yaml --lamps 8 --svg evening.svg
```

This checks the file, plays it with the bridge's own player, and says how many commands and flashes a second it needs. The
picture has one row per lamp. It needs Python with PyYAML, and g++.

### How much the radio can send

The bridge sends **at most 20 commands a second** for a show. To get there it runs its main loop faster than usual while a show
plays; at ESPHome's usual pace it would be about 12. How far that goes depends on the show:

- **Many lamps that do the same share a command.** All lamps breathing together is about 19 new brightness steps a second, with
  3 lamps or with 40.
- **Lamps that each do something else share the 20.** With 10 lamps, each gets 2 new values a second.
- **Two parts that fade at the same time** cost more than they seem to: before each shared command, the lamps must be told who is
  meant, `group_selects` times. That leaves each part 2 or 3 steps a second. For a smooth fade, move one part at a time.
- Sharing needs the same device type. The bridge knows the one of RGBW lamps; for others, set `type_code` on the lamp.
  Lamps with IDs more than 103 apart, or on different mesh keys, take one command per group.

If a file asks for more, **the show gets coarser, not slower**. The bridge always sends the value of this moment and skips
those it had no time for, so the show stays in time and ends in time. No lamp waits forever: the one that has waited longest
is next. The flash limit works the same way: a change that would be one flash too many waits until it is allowed.

A value that stays is sent 3 times, because lamps miss some. While the same lamps share commands, the bridge says again every 5
seconds which lamps are meant. That takes the place of one command, in a quiet moment or in the middle of a fade: sudden changes
don't wait for it, except in shows with nothing but steps too short for a repeat.

## Why the shows are built in

There were two ways to get a show onto the bridge:

| | Built in from YAML (this) | Uploaded with an action, kept in flash |
|---|---|---|
| A new show | needs a new firmware (over Wi-Fi) | needs only the upload |
| Who checks the file | your computer, with clear messages; the bridge checks the values again | the bridge alone, so it needs a parser for files from strangers |
| Can fail | the build, before anything changes | upload in pieces, a full or worn flash, half a show after a power cut |
| Extra | nothing | storage, a list, delete, limits for each |

Built in is the smaller one and does all that shows need today. The player doesn't care: it reads a show as a few dozen bytes
(`components/light_shows/show_format.h`) and trusts none of them, so an upload can be added later without changing it, or the
shows people already have.

## What a Shows tab in the add-on would need

Not built. For whoever does it:

- **List:** the shows on the bridge, with ID, name, description, length and the `flashes` flag, for example as a text sensor or
  an event. Today the bridge only logs IDs and names, and the description isn't in the firmware.
- **Start:** `light_show_start`, with `light_ids` for some of the lamps. For a show with `flashes: true`, ask first, every time,
  and only then send `acknowledge_flashes: true`. Never set it for the user in advance.
- **Stop:** `light_show_stop`, always visible while a show runs.
- **State:** the sensor "Light show". It has no time left and no step yet.
- **Assign lamps:** order, `a`, `b` and `accent` are in the YAML today; changing them in the tab needs them stored on the bridge.
