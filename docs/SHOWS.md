# Light shows (experimental)

A light show is a scene that moves: all lamps breathe together, or a light runs along them. The show is a small file. The
bridge keeps it and plays it by its own clock, so nothing has to arrive over Wi-Fi at the right moment. FastCon / BRMesh
lamps only.

**Status:** Breathing was played on one real RGBW lamp: it started, ended and gave the lamp its look back. The other shows, and several
lamps at once, are tested only on a computer with simulated lamps. The command it fades lamps down with was also tried on one
RGBCW lamp: it changed the brightness, and the lamp kept its color and stayed on.

Some shows flash: see [Flashing lights](../README.md#flashing-lights).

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
- **`max_run_time`** (optional): from 10 seconds to 60 minutes, 10 minutes if you leave it out. Every show ends then.

Then, in Home Assistant (the names start with your bridge's name):

```yaml
action: esphome.my_bridge_light_show_start
data:
  show: chase                  # the file's name without .yaml
  seconds: 0                   # end earlier than max_run_time; 0 = no
  light_ids: []                # only some of your lamps, for example [2, 5]; [] = all
```

Home Assistant wants every field each time. **If you have automations or scripts from before `light_ids` existed, add
`light_ids: []` to them**, or Home Assistant refuses the action. Remove the old field `acknowledge_flashes`, which it
refuses too. An empty list always means all lamps, so be careful with templates: one that finds no lamp comes out empty
and starts the show on all of them. The bridge can't tell the two apart.
Check in the automation that the list isn't empty before it starts the show.

`light_show_stop` ends it. `light_show_pause` holds the show and `light_show_resume` lets it go on. The sensor "Light show" says `off`,
`playing: chase`, `paused: chase`, `restoring`, or `refused: ` and why. A button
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
- **On a button:** `start("chase", 0, {1, 2, 3})`: seconds and light IDs. Both can be left out.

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
  second, 16 or more about two.
  If the bridge's Bluetooth takes no commands just then, it waits as long as that lasts and gives the lamps back afterwards;
  after 30 seconds it goes back to ESPHome's usual pace for that.
- **Pause** works until the show fades out at its end and gives the lamps back. The lamps
  hold what they show, and the show's clock stands still. A step that had just changed still reaches all lamps, for half a second. Your
  own commands count as during the show: that lamp leaves it. Stop, a scene and another show do what they do otherwise. The pause doesn't
  count towards `max_run_time`, but one that is longer than that ends the show, and the lamps get back what they showed.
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
- **Times** are `500ms`, `6s` or `2min`: a step takes 50 ms to 10 minutes, a step of a chase 50 ms to 60 seconds, a period
  or a turn 100 ms to 60 seconds. One command takes 50 ms, so nothing can be faster.
- **Colors** are `white`, `red`, `orange`, `yellow`, `green`, `cyan`, `blue`, `purple`, `pink`, or `"#RRGGBB"`. A new color
  comes at once; only brightness fades. `colors` takes up to 24, without white.
- **Lamps that can't show it** do what they can: a dimmable lamp follows the brightness, a warm and cold white lamp stays white.

A show file is plain data. There is no code, no template and no include in it, anything unknown is refused, and a file can't be
larger than 16 KB. So the worst that a file from a stranger can be is ugly.

### Try it without lamps

```
scripts/show_preview.py my_shows/evening.yaml --lamps 8 --svg evening.svg
```

This checks the file, plays it with the bridge's own player, and says how many commands a second it needs. The
picture has one row per lamp. It needs Python with PyYAML, and g++.

### How much the radio can send

The bridge sends **at most 20 commands a second** for a show. To get there it runs its main loop faster than usual while a show
plays; at ESPHome's usual pace it would be about 12. How far that goes depends on the show:

- **Many lamps that do the same share a command.** All lamps breathing together is about 19 new brightness steps a second, with
  3 lamps or with 40.
- **Lamps that each do something else share the 20.** With 10 lamps, each gets 2 new values a second.
- **Fast changes:** a change that all lamps make together can come every 50 ms (a `fade` with a color, `time: 50ms`). One lamp
  can go on and off every 50 ms (a `chase` with a single lamp as its part). A light that runs along several lamps needs two
  commands a move, so from 100 ms.
- **What looks good:** on three real lamps, up to about 5 flashes a second (a change every 100 ms) looked clean, and faster ones
  choppy and out of step. The faster ones were blue only, so the color may play a part. That is one test by eye, and advice, not a
  limit. Your lamps may differ.
- **Two parts that fade at the same time** cost more than they seem to: before each shared command, the lamps must be told who is
  meant, `group_selects` times. That leaves each part 2 or 3 steps a second. For a smooth fade, move one part at a time.
- Sharing needs the same device type. The bridge knows the one of RGBW lamps; for others, set `type_code` on the lamp.
  Lamps with IDs more than 103 apart, or on different mesh keys, take one command per group.

If a file asks for more, **the show gets coarser, not slower**. The bridge always sends the value of this moment and skips
those it had no time for, so the show stays in time and ends in time. No lamp waits forever: the one that has waited longest
is next.

A value that stays is sent 3 times, because lamps miss some; a chase faster than 200 ms leaves little room for that.
While the same lamps share commands, the bridge says again every 5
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

## For apps and automations

The package sends the event `esphome.light_show` when a show starts, pauses, goes on, stops or ends, also when a button started it. The
[add-on](../addon/DOCS.md)'s page lives from it. All values are text:

| Field | |
|---|---|
| `state` | `playing`, `paused`, `restoring` (the lamps get back what they showed), `off`, or `listed` (see below) |
| `show`, `name` | the ID for `light_show_start`, and the name from the file |
| `elapsed_s` | how long it has played, without pauses |
| `length_s` | how long it takes on the chosen lamps, at most `max_run_time` |
| `until_stopped` | `true` for a show with `repeat: 0`; `length_s` is then when it ends at the latest |

The action `light_show_list` sends one event with `listed` for each show on the bridge, with its length on all your lamps, and then
what runs now; asked again in between, it goes on and starts over once. The bridge does the same a few seconds after Home Assistant connects.

Not built: assigning lamps. Order, `a`, `b` and `accent` are in the YAML; to change them in the add-on, the bridge would have to store them.
