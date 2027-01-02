# Status and details

## What works

"Since" is the release a feature first appeared in, and "Updated" is the last release that changed it.

| Feature | Since | Updated | Status | Next step | Target |
|---|---|---|---|---|---|
| **BRMesh / FastCon** | | | | | |
| On/off, brightness, RGB color | 0.1.0 | 0.1.0 | works on RGBW lamps | reports from RGB, RGBCW and white lamps | |
| White (its own mode; these lamps can't mix white and color) | 0.1.0 | 0.1.0 | works on RGBW lamps | | |
| Group light: one Home Assistant light, one command for several lamps (`light_ids`) | 0.1.0 | 0.1.0 | works; lamps far from the bridge can miss a command | | |
| Import the key and lamp list from the BRMesh app | 0.1.0 | 0.1.0 | works with one real export | more exports | |
| Pair a lamp with the bridge, move it to your own key | 0.1.0 | 0.1.0 | works, one lamp at a time | | |
| Pairing modes: ask about a new lamp, or pair it automatically for 5 minutes (`pairing_mode:`, opt-in) | - | - | changing the modes works on a real ESP32; "ask first" offered one real lamp, which was then paired; automatic paired one real lamp and ended after 5 minutes | several lamps in one window | 0.2.0 |
| New lamps appear in Home Assistant without reflashing the bridge (`lamp_slots:`, opt-in) | - | - | add, control, rename and remove work with one real lamp, and so does pairing one into a slot | several lamps | 0.2.0 |
| Ready-made firmware: install from a web page, updates in Home Assistant ([details](INSTALL.md)) | - | - | published as a beta; on a plain ESP32: installed, Wi-Fi over USB, added to Home Assistant | an update on that board; S3 and C3 | 0.2.0 |
| Read a lamp's state back | 0.1.0 | 0.1.0 | works, but a lamp often misses a question, so the bridge asks again | the lamps' real state after a restart, with one bridge, is built and worked on one lamp; try it on more | 0.2.0 |
| Confirm a command and resend it (`delivery:`, opt-in) | 0.1.0 | 0.1.0 | works | `confirm: true` for lights with one lamp and settings for more tries are built; `confirm: true` tried on one lamp | 0.2.0 |
| One command for several lamps (action) | 0.1.0 | 0.1.0 | works, but lamps sometimes miss a command | | |
| Set the lamps' clocks (opt-in) | 0.1.0 | 0.1.0 | checked on one RGBCW lamp after a power cut | | |
| Effects the lamp runs by itself (actions) | 0.1.0 | 0.1.0 | rainbow, a two-color fade and flashing tried; the other presets not yet | | |
| Those effects in the light's effect list (`lamp_effects: true`) | - | - | 17 of 21 started on two RGBW lamps, three on an RGBCW lamp; the four flashes not yet | try them on more lamps | |
| Light shows: scenes with animations, played by the bridge (opt-in) | 0.1.0 | 0.1.0 | experimental; shows tried on one lamp, fast flashing on three ([more](SHOWS.md)) | try them on more lamps | |
| Timers stored in the lamps (actions) | 0.1.0 | 0.1.0 | works on one RGBCW lamp (3 slots); not for lamps with the older timer list | tries on more lamps | |
| Home Assistant add-on: lamps, groups, effects, shows and bridges on one page | 0.1.0 | 0.1.0 | experimental ([more](../addon/DOCS.md)) | more people trying it | |
| Two linked bridges (opt-in) | 0.1.0 | 0.1.0 | works, experimental | more than two bridges | 0.4.0 |
| A light that sends from the second bridge (`send_from: other`, opt-in) | - | - | works on two pairs of bridges, also with a group light, a dropped link, and chosen in the add-on | more lamps, and `delivery:` together with it | 0.2.0 |
| Lamps know their power source (such as a smart switch) | - | - | not built yet | build it; then power-cycle a circuit and pair its lamps in one step | 0.3.0 |
| **ELK-BLEDOM (MELK lamps)** | | | | | |
| On/off, brightness, RGB color | 0.1.0 | 0.1.0 | works on MELK-OA21 | reports from other models, also `ELK-` ones (same family, not tested) | |
| Scenes and effects | 0.1.0 | 0.1.0 | the Rainbow scene is checked; the others are sent as the app sends them | check them one by one | |
| Read a lamp's state back | - | - | no way found | | |
| Control of single LEDs | - | - | no live command found | | |


## Known limits

- **FastCon:** a lamp often misses a question about its state, so the bridge asks again. How often it answers depends on
  distance and walls, and a lamp that doesn't answer may still obey commands. By default Home Assistant shows the last
  state it sent; `state_from_replies` shows what the lamp reports, and has the bridge ask after a restart (new, tried on one lamp). See [docs/protocols/fastcon.md](protocols/fastcon.md).
- **Relaying:** lamps repeat messages marked for forwarding, indoors and outdoors. I haven't measured how much range that
  adds.
- **Known problem:** lamps can ignore a bridge that has just started, if something else (or the same bridge) controlled
  them before. A possible cause (a restarted bridge repeating its message numbers) is fixed: one
  lamp then took the first command after each of 8 restarts. Not tried after a power cut. Swapping bridges can still cause it ([details](protocols/fastcon.md#message-numbers)). If it
  happens, turn the lamps off at the wall once, wait about 5 seconds, then turn them on. Don't flick the switch several
  times: that resets some lamps.
- **The bridge answers ping, but Home Assistant shows it as unavailable and connecting times out:** seen once, on one
  mesh Wi-Fi. The bridge was still running, but only the first few packets of each connection reached it. The likely
  cause is the access point, not the bridge, but that isn't proven. Unplugging the bridge
  and plugging it in again fixed it. The other steps are untested. Easiest first:
  1. Restart the bridge: unplug it for a few seconds.
  2. Connect it to another access point.
  3. Turn off hardware acceleration (also called flow acceleration or flow cache) on the access point, if it has that
     setting.
  4. Keep the bridge on one access point. Many mesh systems can bind a device to one. The bridge is then offline
     whenever that access point is.
  5. Set `post_connect_roaming: false` under `wifi:` in the bridge's config, so ESPHome stops looking for a stronger
     access point once it is connected. The downside: the bridge can stay on a weak one.
- **MELK:** on/off, RGB color, brightness and the Rainbow scene (11) are verified on a MELK-OA21. The other
  27 scenes and the numbered effects (1-212) are sent exactly as the official app sends them, but are not
  individually verified. Other MELK models are untested, and so are the `ELK-` lamps of the same family. No way to read a lamp's state has been found (Home Assistant shows the last state it sent; changes from the
  app or remote are not seen) and no live per-LED control (so no WLED/xLights effects along a strip). A 20-color pattern upload
  exists but is still under investigation.
- Notes come from watching the official apps' Bluetooth traffic, studying the apps for interoperability,
  which included decompiling the BRMesh Android app ([CREDITS.md](../CREDITS.md#studying-the-vendor-app)), and testing on
  lamps I own.

## Next to the original app

It works next to the original app, and how the two share the lamps is up to you. To bring over a BRMesh mesh you already
have, export its key and lamp list from the BRMesh app once. After that:

- **While the lamps keep their old key,** the app and the bridge both work. The bridge doesn't see what you change in the
  app (new lamps, names, groups), so repeat it in your config. The app's groups come along as
  [group lights](protocols/fastcon.md#groups-from-the-brmesh-app-stored_group) (tried on one group of 12 lamps).
- **Once you move the lamps to your own key,** the app, and any old export or QR code, can no longer control them. That
  helps when an old phone or a shared code should stop working. It is not protection against someone nearby who sets out
  to control your lamps. I have moved all of my own lamps. It is done lamp by lamp and means pairing each one again, with the bridge close enough to
  hear the lamp ([key ring](protocols/fastcon.md#mesh-key-and-key-ring)). Keep your own backup of the new key.

## Two bridges

Use two bridges when one can't reach all your lamps, for example one indoors and one outdoors. They talk to each other over
encrypted Bluetooth, and you control the lamps through one of them, the **primary**. The other, the **secondary**, asks the
lamps near it what they are doing and passes the answers on, so Home Assistant shows their real state.

| | Status |
|---|---|
| Linking two bridges | works |
| Showing the real state of lamps near the secondary (`readback:`) | works, for RGBW lamps with `state_from_replies: true` on their lights (RGBCW lamps are allowed too, not tried through a secondary yet). After a command, usually within seconds; changes made elsewhere, such as in the BRMesh app, show up at the next regular check (every 60 s by default, four lamps at a time) |
| Lamp reports in Home Assistant, and `readback:` without a link | new, not tested on hardware yet |
| Changing a lamp through the secondary | works: with the normal light, once you [choose the second bridge for that lamp](BRIDGE_LINK.md#lights-that-send-from-the-second-bridge), or with the action `bridge_link_lamp_set` |
| Running for weeks, or without Wi-Fi | not tested enough yet |
| More than two bridges, or one taking over for the other | not supported yet ([roadmap](ROADMAP.md)) |

**What you need:** two ESP32 boards, close enough to hear each other. A weak signal (around -90 dBm) still worked, but the
link drops in and out if it gets weaker. It reconnects by itself; until then, the lamps near the secondary aren't checked.

It is experimental, off unless you configure it, and only tried with my own two bridges so far. Setup, options and security:
[docs/BRIDGE_LINK.md](BRIDGE_LINK.md). Full configs:
[examples/bridge-link-primary.yaml](../examples/bridge-link-primary.yaml) and
[examples/bridge-link-secondary.yaml](../examples/bridge-link-secondary.yaml).

## Bluetooth proxy (experimental)

[packages/bluetooth_proxy.yaml](../packages/bluetooth_proxy.yaml) turns on ESPHome's active Bluetooth proxy so
Home Assistant can use the same ESP32 as a Bluetooth adapter and for presence detection (Bermuda BLE
Trilateration, Private BLE Device). It is **experimental and off by default**: the radio is shared between
scanning and lamp commands, so some boards may have degraded light performance. It also shares the chip's few BLE connection slots
with the lamp controller (the package limits the proxy to 2). Enable at your own risk.
With FastCon, the proxy's scanning also competes with FastCon pairing and status replies (light commands are
not affected; see [components/README.md](../components/README.md)).
See [examples/with-bluetooth-proxy.yaml](../examples/with-bluetooth-proxy.yaml).

## BroadLink's own route

BroadLink has a [Broadlink Magic Home integration](https://github.com/ibroadlink/ha-broadlink-magic-home) that
connects Home Assistant to a Magic Home family through BroadLink's RM MAX remote. BroadLink says control and state updates stay
on the local network. If your lamps are already in the Magic Home app and you have an RM MAX, look at that first. It needs Home
Assistant 2026.12 or newer. I haven't tried it. This project needs an ESP32 instead, and puts lamps of other makes on the same bridge.
