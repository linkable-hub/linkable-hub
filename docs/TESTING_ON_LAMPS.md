# Test a version on your own lamps

This is how you find out whether a version of LinkaBLE Hub works with your lamps, and how you write it down so that others
can trust it. You can do it by hand or let an AI agent do the typing. The result is a report you can paste into an issue.

`scripts/lamp_test.py` does the measuring. **It has only been tested with a simulated bridge so far, not on real lamps.** It is for
FastCon / BRMesh lamps in color. For MELK lamps and white-only lamps use the [self-test](SELF_TEST.md): MELK lamps can't say what
they show.

## Safety

- **Ask before flashing or restarting a bridge, and before lamps change.** Each time.
- **Flashing light can cause seizures.** If anyone who can see the lamps is sensitive to it, run only `compare` without `--dropout` (it changes
  no light), or test when they are away. The script changes a lamp's color at most about once in 3 seconds and has no option to go
  faster. Don't add light shows with `flashes: true` or `fastcon_lamp_identify` without a clear yes.
- **One lamp, or a few that you name.** Never all lamps.
- **Nothing that is stored in a lamp:** no pairing, reset, keys, groups or timers. The script can't send these.
- **If the bridge doesn't come back after a restart, stop** and look at it. If it is back but lamps ignore it, cut the power of
  those lamps for 2 seconds; that has helped before.
- Only lamps you own.

## 1. What do you have?

An agent asks these questions and waits for the answers:

1. Which of these do you have: one bridge, a spare bridge, two linked bridges, a webcam, a Bluetooth sniffer?
2. Which lamps may I use? Where are they, so that you can watch them?
3. At which hours? Is anyone asleep, or does an automation use these lamps?
4. Is anyone sensitive to flashing light?
5. May I update the bridge? May I restart it?

| You have | What you can test |
|---|---|
| one bridge | colors, first command after a restart, forward flag, answers and signal ([step 4](#4-one-bridge)) |
| a spare bridge | also: are questions passed on at another place, and what does a second listener read ([below](#a-spare-bridge)) |
| two linked bridges | also: one bridge against two, and what happens when either drops out ([below](#two-linked-bridges)) |
| a webcam | planned |
| a sniffer | planned |

## 2. Save a way back

Only if you will update the bridge.

1. Write down which version runs now: `git describe --tags --always` in the clone it was built from, before you change that clone.
2. Copy your YAML file, and the firmware file of the last build. It is usually
   `.esphome/build/<name>/.pioenvs/<name>/firmware.ota.bin` next to your YAML. With the ESPHome dashboard: Install > Manual
   download. No file? Then make sure you can build the old version again.
3. Keep both outside the repository and private: **the firmware holds your Wi-Fi password and your keys.**

To go back: `esphome upload my-bridge.yaml --file <the saved file>`.

Then update: get the version you want to test, run `esphome config my-bridge.yaml` and `esphome compile my-bridge.yaml`, **ask**, and
run `esphome upload my-bridge.yaml`.

## 3. Get ready

You need Linux or macOS, Python 3 and the `esphome` command (`esphome version` must print something).

1. **A token for Home Assistant:** log in as an administrator, then your profile > Security > Long-lived access tokens. Put it into a
   file outside the repository that only you can read: run this, paste the token, press Enter and Ctrl-D.

   ```bash
   (umask 077; cat > ~/ha-token); chmod 600 ~/ha-token
   ```

   An agent gets the name of the file and never opens it. Delete the token and the file when you are done.
2. **Tell the script where things are:**

   ```bash
   export HA_URL=http://homeassistant.local:8123
   export LAMP_TEST_LOG_COMMAND="esphome logs my-bridge.yaml"
   ```

   Any command that prints the bridge's log and keeps running will do. The log level must be `INFO` or `DEBUG` (the default). The script reads answers
   from the log and never shows or keeps its lines, because they can hold addresses.
   `packages/fastcon.yaml` also sets `query_listen: 4s`. Without it the bridge asks but hears no answers.
3. **For the restart test,** the bridge needs a plain restart button. The script refuses factory reset and safe mode buttons:

   ```yaml
   button:
   - platform: restart
     name: "Restart"
   ```

4. **For the forward test,** switch the listening on (off by default):

   ```yaml
   fastcon:
     echo_watch: true
   ```

5. Switch off automations that use these lamps. Leave the phone app closed. For exact numbers, take `delivery:` and `readback:` out
   for the test, because with them the bridge also asks by itself.
6. **Check.** This sends nothing to a lamp. `5` is the lamp's light ID: the `light_id:` of that lamp in the bridge's YAML.
   `light.garden` is the light of that lamp alone in Home Assistant (Settings > Devices > your bridge). **Not a group light**
   (`light_ids:` in the YAML), or other lamps are changed too:

   ```bash
   python3 scripts/lamp_test.py --token-file ~/ha-token --lamp 5=light.garden --check
   ```

   "Ready" means that the log was seen to show what this bridge does. The script also asks the bridge which lamps each light
   has, and refuses a group light. If you renamed the light, it can't tell, and says so: then look it up yourself.

   With more than one bridge in Home Assistant, add `--device` with the start of its action names, for example `my_bridge`.

## 4. One bridge

Start with one lamp near the bridge. Watch it while the test runs. The script asks for a yes; an agent asks you and then adds
`--ok-lamps` (and `--ok-restarts`).

```bash
python3 scripts/lamp_test.py --token-file ~/ha-token --lamp 5=light.garden --tests colors \
  --firmware v0.1.0-12-gabcdef0 --lamp-type 43169 --report ~/lamp-report.md
```

`--tests` takes several, for example `colors,restart,forward,compare`. For a few lamps, repeat `--lamp`. If you know the lamp's type number (43169 for example, from the pairing log or the self-test), add it.

| Test | What happens | Time for one lamp |
|---|---|---|
| `colors` | sends 6 colors (`--rounds`) and asks after each what the lamp shows | about 1 minute |
| `restart` | restarts the bridge 3 times (`--restarts`); the first command after each is a new color. Needs `--restart-button button.my_bridge_restart` | about 3 minutes |
| `forward` | asks a light ID that no lamp has (`--unused-id`, 200) 6 times each way (`--probes`) and counts the copies that lamps pass on. It concludes something only from a clear difference. **Make sure that no lamp has this ID** | about 3 minutes |
| `compare` | only asks, 10 times (`--questions`): answers, time, signal. Changes no light | about 2 minutes |

A lamp that doesn't answer takes longer. Ctrl-C stops the test and puts the lamps back; wait for that. Pressing it twice more gives
up, and the lamps stay as they are.

**How to read it:**

- **taken:** the lamp says it shows the new color. The script always picks a color the lamp was not showing, because otherwise a
  lamp that missed the command would look fine too.
- **other color:** it answered, but shows something else. It missed the command, or somebody else changed it.
- **no answer:** the log shows the question, and nothing came back. Lamps miss questions too, so this says nothing about the command. Look
  at the lamp.
- **not asked:** the log shows no question. That is about the bridge or the log, not about the lamp.

**Afterwards** the script puts each lamp back: on or off, brightness and color, first through Home Assistant and then, if the lamp
says something else than before, directly. It can't start a lamp effect again, and a lamp that was off forgets its earlier color. The
report says for each lamp whether it worked. "Sent, no answer" and "not checked" mean that nobody knows: look at the lamp. If the
bridge is gone, the lamp stays as it is.

## A spare bridge

No script for the whole of this yet. It uses actions that exist.

1. Give the spare its own name, the same mesh key and a light for the same lamp ([example](../examples/fastcon-basic.yaml)), with
   `echo_watch: true`. Ask, then flash it.
2. **Are questions passed on there too?** Put the spare where you want to know it. Run the script with `--tests forward`, and with
   the spare's `--device`, light and log command. `echo_watch` finds copies of the bridge's **own** messages only, so the spare
   can't listen in on the first bridge this way.
3. **A second pair of ears.** Set a color with the first bridge. Wait 4 seconds. In Home Assistant, Developer tools > Actions, run
   `esphome.<spare>_fastcon_query_state` with `light_ids: [5]` and `kind: 0`. The spare's log shows a `REPLY light=5` line; what the bytes
   mean is in [State reply layout](protocols/fastcon.md#state-reply-layout-kind-0).
4. Don't send from both at once. Each bridge counts its messages by itself, and a lamp may ignore a number it has just heard
   ([Message numbers](protocols/fastcon.md#message-numbers)).

## Two linked bridges

Set up the link first ([Bridge link](BRIDGE_LINK.md)), with the same version on both. Everything below goes through the first bridge
(the primary): its log, its lights, its `Bridge link` sensor.

**One bridge against two:**

```bash
python3 scripts/lamp_test.py --token-file ~/ha-token --lamp 5=light.garden --lamp 6=light.shed \
  --tests compare --link-entity binary_sensor.my_bridge_bridge_link --report ~/compare-report.md
```

Each lamp gets 10 questions per setup. The setups take turns and the order swaps each round, so the time of day hits both
alike. "One bridge": only the first asks. "Two linked": both ask at the same moment, and an answer counts if either hears it. The
report has, per lamp and setup, the answers heard (x of N), the time to the first answer (median and slowest), which bridge heard it, and the
signal at each bridge. "No answer", "not asked" and "bridge offline" are counted apart; N holds only questions that every
bridge of the setup accepted; one can still get lost on air. Two lamps take about 7 minutes.

**When one drops out:** add `--dropout`. After the first part the script tells you what to unplug and when to plug it in again, one bridge
after the other. `--dropout second` or `--dropout first` does only one of them.

- **The second bridge:** the script waits until the link is down (about 45 seconds), measures the first bridge alone, waits until the
  two are linked again and measures both setups.
- **The first bridge:** Home Assistant talks only to this one, and the second doesn't take over. So while it is away nothing can be
  switched or measured. The script waits until Home Assistant has noticed (up to 2 minutes), tells you to plug the bridge in
  **now**, and measures how long it takes until the bridge is back, a lamp has answered and the link is up. The time your hands
  need is in it. Then it measures both setups again. A bridge that starts may set its lamps, so at the end they are put back to what
  they showed before.

If a bridge doesn't come back within 15 minutes, the script stops and writes the report so far. Allow three to four times the time of
a comparison without it.

**By hand, with the actions of the link:**

1. A command through the second bridge: `esphome.<first>_bridge_link_lamp_set`. Listen to the event `esphome.bridge_link_result` (Developer
   tools > Events): `sent` means it went on air, not that the lamp heard it. Then look at the lamp.
2. The second bridge without Wi-Fi: `esphome.<second>_bridge_link_wifi_pause` with `seconds: 60`. `Bridge link` should stay on, and a lamp
   command through the link should still work. Ask first: you can't reach that bridge during the pause.

### What these numbers can't tell

- **Which way an answer came.** All BRMesh lamps send from the same made-up Bluetooth address, and lamps pass messages on. An
  answer straight from the lamp and one repeated by a neighbor look the same. So the signal is that of the answer as the bridge heard
  it, not that of the lamp.
- **Which question was answered.** With two bridges asking at once, a lamp gets two chances. Bridge 1 may hear the answer to bridge
  2's question. "Two linked" can win just because it asks more.
- **How a lone bridge does,** unless you use `--dropout`: in the "one bridge" turns the second one is still on, and the link takes some
  radio time.
- **How fast a lamp is.** The time runs from the script's request until the answer is in the log. Home Assistant, Wi-Fi and the link
  are in it. It is good for comparing the setups with each other, not with other homes.
- **Whether light commands arrive.** `compare` only asks. Use `colors` for commands.
- **Small differences.** 9 of 10 against 10 of 10 can be chance. Take `--questions 30` or more, and repeat it on another day, before you
  call one better.
- **An offline bridge right away.** Home Assistant and the link need up to a minute or so to notice. Until then its questions
  count as "not asked" or "no answer".

## 5. The report

The script writes the version you gave, ESPHome version, board, lamp type number, a table per test, whether the lamps were put back, and
a list of what was **not** tested. It puts no addresses, keys, IPs or lamp names in it.

1. Fill in "Seen with my own eyes", in your own words: which colors you saw, and anything odd. The bridge can't see light.
2. Add what you know: how far the lamp is from the bridge, and roughly how many other lamps there are. No names of places.
3. Check it, then read it once yourself:

   ```bash
   python3 scripts/lamp_test.py --check-report ~/lamp-report.md
   ```

   It finds addresses, keys and tokens in their usual forms. It can't recognize names of people, places, computers or Wi-Fi
   networks, passwords, or your own internet domain.
4. Paste it into a [Compatibility report](../.github/ISSUE_TEMPLATE/compatibility-report.yml) issue, or where you were asked for
   it. The form also has room for a [self-test](SELF_TEST.md) block. An agent shows you the text and doesn't post it.

Bad results are as useful as good ones. Don't leave them out, and don't repeat a test until it looks good without saying how often
you ran it.
