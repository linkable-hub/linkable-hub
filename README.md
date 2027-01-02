<p align="center"><img src="assets/logo.svg" alt="LinkaBLE logo: a floodlight with a rainbow screen between two rainbow tower lights" width="200"></p>

# LinkaBLE Hub: Wi-Fi control for Bluetooth-only lights

An ESPHome component that puts BRMesh / FastCon and MELK (ELK-BLEDOM) Bluetooth lamps in Home Assistant, with an ESP32 near the lamps.
Local, no cloud account. By **Chris Valentino** ([@tofuweasel](https://github.com/tofuweasel)), building on the work of
[many others](CREDITS.md). It continues my add-on ESP BLE Bridge under a new name.

### 💬 [Join us on Discord](https://linkablehub.com/discord)

Ask for help, show your lamps or just say hello. Bugs and decisions stay on GitHub.

**Experimental.** Option names can still change, so read the [changelog](CHANGELOG.md) before you update.
**New: [0.1.0](docs/releases/0.1.0.md)**, with a list of what I need help testing. Next version early: [the beta](docs/BETA.md).

## What works

| | BRMesh / FastCon (RGBW) | ELK-BLEDOM (MELK-OA21) |
|---|---|---|
| On/off, brightness, color | yes | yes |
| White | yes | - |
| Several lamps as one light | [yes](docs/protocols/fastcon.md#group-lights) | - |
| Shows the lamp's real state | [yes, opt-in](docs/protocols/fastcon.md#state_from_replies-opt-in); lamps often miss the question | no way found |
| Checks and resends | [opt-in](docs/protocols/fastcon.md#delivery-manager-opt-in) | - |
| Built-in effects | a few tried | Rainbow checked, the rest sent as the app does |
| Light shows | [experimental](docs/SHOWS.md) | - |
| Pairing, your own key | [yes](docs/protocols/fastcon.md#pairing-one-named-lamp) | not needed |
| Two linked ESP32s | [very experimental](docs/BRIDGE_LINK.md) | - |

Single colors and groups are stable. Scenes with animations (light shows) are experimental.

Other lamp types are untested: [tell me about yours](docs/ADD_YOUR_LAMP.md). Full list with limits:
[docs/STATUS.md](docs/STATUS.md). Models: [docs/SUPPORTED_DEVICES.md](docs/SUPPORTED_DEVICES.md).

## Quick start

You need an ESP32 and ESPHome. It runs on the latest ESPHome, 2026.12.2, and also builds with 2026.10.1.

- **ESP32:** a small board with Wi-Fi and Bluetooth, here called the bridge. The examples are for a plain ESP32 dev board
  (`esp32dev`). Put it where its Bluetooth reaches the lamps.
- **ESPHome:** the program that builds the bridge's firmware from a text file (YAML) and puts it on the board ("flashing").
  New to it? [Install it](https://esphome.io/install/): pick the **pip** tab, because the steps below use the command line.
  Then check that `esphome version` prints a number.
- **Mesh key:** the password of your lamp network, 8 hex digits (0-9, a-f). **Light ID:** a lamp's number in that network.

Where to start:

| You | Go to |
|---|---|
| have lamps in the BRMesh app and an ESP32 | [First bridge](#first-bridge-step-by-step) |
| use another FastCon component for ESPHome | [Switching](#switching-from-another-fastcon-component) |
| have new lamps and never used the BRMesh app | [New lamps, no BRMesh](#new-lamps-no-brmesh) |
| are stuck | [Something doesn't work](docs/TROUBLESHOOTING.md) |

Examples:

| You have | Start from |
|---|---|
| BRMesh / FastCon lamps | [examples/fastcon-basic.yaml](examples/fastcon-basic.yaml) |
| New lamps that never were in an app | [examples/fastcon-first-bridge.yaml](examples/fastcon-first-bridge.yaml) |
| MELK lamps | [examples/elk-bledom-basic.yaml](examples/elk-bledom-basic.yaml) |
| Both, on one ESP32 | [examples/elk-bledom-fastcon.yaml](examples/elk-bledom-fastcon.yaml) |
| Lamps one ESP32 can't all reach | [primary](examples/bridge-link-primary.yaml) and [secondary](examples/bridge-link-secondary.yaml) |

**ESP32-S3 board and nothing shows over USB?** Many have a separate USB-serial chip (CH340 and similar). Add
`hardware_uart: UART0` under `logger:`. Logs over Wi-Fi work either way.

Then, if you like, add the [Home Assistant add-on (beta)](addon/DOCS.md#install) (experimental): one page with your lamps, groups,
effects, shows and bridges.

[![Add the repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Flinkable-hub%2Flinkable-hub%23beta)

### FastCon / BRMesh

1. In the BRMesh **Android** app, export your network (or save the text of its Share QR code). It contains
   your key, so don't post it.
2. Run this next to a clone of this repo. It writes the key to `secrets.yaml` and prints your lamps as a `light:` block
   ([details](docs/protocols/fastcon.md#importing-from-the-brmesh-app)):
   ```
   pip install cryptography
   python3 scripts/brmesh_import.py <file> --secrets <your secrets.yaml>
   ```
3. Put the lamps in your config and flash it. This is only the lamp part. A full config also has `esphome:`, `wifi:` and
   `api:`, as in [the example](examples/fastcon-basic.yaml); see [First bridge](#first-bridge-step-by-step).

```yaml
esp32:
  board: esp32dev
  framework:
    type: esp-idf

external_components:
  - source: github://linkable-hub/linkable-hub@beta
    components: [fastcon, linkable_firmware]

linkable_firmware:   # tells Home Assistant and the add-on which version this is

esp32_ble:

fastcon:
  id: fastcon_controller
  mesh_key: !secret fastcon_mesh_key   # your network's 8-hex-digit key, in secrets.yaml

light:
  - platform: fastcon
    controller_id: fastcon_controller
    light_id: 1                 # the lamp's light ID in your BRMesh network
    name: "Garden light"
    light_type: rgbw            # verified so far; rgbcw, rgb, cct and dimmable are untested
    default_transition_length: 0s   # every transition step would be a BLE command
    gamma_correct: 1.0          # same as the examples (ESPHome's default is 2.8)
```

The short config above has lights only. Pairing, the self-test and the other actions come with
[packages/fastcon.yaml](packages/fastcon.yaml), which [the example](examples/fastcon-basic.yaml) includes.

The BRMesh app keeps working until you move lamps to your own key ([more](docs/STATUS.md#next-to-the-original-app)).

#### First bridge, step by step

For lamps that are in the BRMesh app on Android. The import was tried with exports from the Android app only.

1. Get this repo and make your secrets file:
   ```
   git clone https://github.com/linkable-hub/linkable-hub
   cd linkable-hub/examples
   cp secrets.example.yaml secrets.yaml
   ```
2. Open `secrets.yaml` in a text editor. Fill in your Wi-Fi name and password, and make `api_key` with the command
   written there. Leave `fastcon_mesh_key` and `bridge_link_key` as they are. Never share this file.
3. Export your network in the BRMesh app, copy the file to this computer, and import it:
   ```
   pip install cryptography
   python3 ../scripts/brmesh_import.py <the export file> --secrets secrets.yaml
   ```
   It puts the mesh key into `secrets.yaml` and prints a `light:` block with your lamps.
4. Open `fastcon-basic.yaml`. Replace its `light:` block with the printed one.
5. Check it: `esphome config fastcon-basic.yaml` must end with "Configuration is valid!".
6. Connect the ESP32 with a USB cable and flash it: `esphome run fastcon-basic.yaml`. Later updates go over Wi-Fi,
   the same way or [from the add-on](addon/DOCS.md#update-a-bridge).
7. Home Assistant finds the new device by itself (Settings, Devices & services). It asks for the encryption key: that is
   `api_key` from `secrets.yaml`.
8. **Did it work?** Switch one light in Home Assistant. The lamp should react right away. If not:
   [Something doesn't work](docs/TROUBLESHOOTING.md).

Home Assistant shows what the bridge sent, not what the lamp did. The lamp's real state is
[opt-in](docs/protocols/fastcon.md#state_from_replies-opt-in).

Do you build your bridges in the ESPHome page inside Home Assistant? Then make a device there, replace its `esp32:` block
with the one above, and add the rest of the short config. That gives you lights without the actions.

#### Switching from another FastCon component

Your lamps keep their mesh key and light IDs. Nothing is paired again, and the BRMesh app keeps working.

1. Keep a copy of your old config.
2. Replace the old `external_components:` entry with the one above, and add `linkable_firmware:`. Keep `mesh_key` and each light's `light_id` and `name`.
3. Check `light_type` of each light. Without it a light is `rgbw`, the one type verified so far. A light without
   `controller_id` uses the `fastcon:` block with `id: fastcon_controller`.
4. Run `esphome config <your file>`. It names options this component doesn't know, but not always all at once.
   Remove them and run it again until it says "Configuration is valid!". Then flash.
5. If lamps ignore the bridge after the switch, turn them off at the wall once, wait about 5 seconds and turn them on.
   Don't flick the switch several times: that resets some lamps. ([Why](docs/protocols/fastcon.md#known-issues))

Other FastCon components were not tried side by side with this one, so tell me what you had to change. Coming from the
ESP BLE Bridge add-on? There is [an importer](docs/protocols/fastcon.md#importing-from-the-esp-ble-bridge-add-on).

#### New lamps, no BRMesh

You need no app and no mesh key to start, and you flash once. Tried on one real bridge (ESP32-S3) with one RGBW lamp, with the add-on.

1. Do steps 1 and 2 of [First bridge](#first-bridge-step-by-step).
2. Flash `fastcon-first-bridge.yaml` (`esphome run fastcon-first-bridge.yaml`) and add the bridge to Home Assistant (step 7).
   It has no key yet, so it sends nothing to any lamp.
3. Give it a key. The [add-on](addon/DOCS.md) does that for you. By hand: make one with `openssl rand -hex 4` and **keep it
   somewhere safe**. Then run, under Developer tools, Actions, `esphome.ble_bridge_first_fastcon_set_key` with `kvno: 1`, your
   key as `key_hex` and `make_active: true`. The sensor "FastCon key ring" then says `keys=1`.
4. Switch on one new lamp. Within a minute it is in the sensor "FastCon pairing offers", with its 12-digit ID. The add-on
   asks you about it. By hand: run `esphome.ble_bridge_first_fastcon_offer_accept` with that ID as `lamp`, `light_id: 0` and
   the `name` you want. If it isn't paired within a few seconds, switch the lamp off and on.
5. The bridge restarts, and the light is in Home Assistant. Repeat step 4 for the next lamp: room for 20, with no new flash.

The bridge keeps the key through restarts and updates, but not if its flash is erased. Then give it the same key again.

#### No app, or no ESP32

- **An iPhone, or the app is gone:** if the lamps were in the app once, they have a key that only the app knows. Reset a lamp, then
  treat it as new: [New lamps, no BRMesh](#new-lamps-no-brmesh).
- **No ESP32:** you need one to pair a lamp without the app. The add-on can try the Bluetooth of the computer that runs
  Home Assistant, but only for lamps whose key it already has, and that is
  [not tried with a real lamp yet](addon/DOCS.md#lamps-without-an-esp32).

### MELK

Find the lamp's Bluetooth address with a scanner app (it shows as `MELK-OA21` plus two characters), put it in
[the example](examples/elk-bledom-basic.yaml), and close the phone app: a lamp takes one connection at a time. The other steps are the same as for the
[first bridge](#first-bridge-step-by-step), without the import.

Their protocol is called ELK-BLEDOM, so in the config it is `elk_bledom`. Configs with the older name `melk` keep working
([changing to the new name](docs/protocols/elk_bledom.md#from-melk-to-elk_bledom)). Lamps that advertise as `ELK-BLEDOM` or another
`ELK-` name are the same family, not tested.

## Flashing lights

Some effects and shows flash. Flashing light can cause seizures in people with photosensitive epilepsy. Don't run them where
someone sensitive can see the lamps.

## Help and ideas

- [Something doesn't work](docs/TROUBLESHOOTING.md): what you see, and what to try.
- [Add your lamp](docs/ADD_YOUR_LAMP.md): report a lamp, or work out a new protocol with an AI agent. The North Star is
  every lamp in one place, and I can only test the ones I own.
- [Vote on ideas](https://github.com/linkable-hub/linkable-hub/issues?q=is%3Aissue+is%3Aopen+label%3Aidea+sort%3Areactions-%2B1-desc)
  or read the [roadmap](docs/ROADMAP.md).
- [Contributing](CONTRIBUTING.md) · [How it was built, with Claude and a test bench](docs/HOW_IT_WAS_BUILT.md) ·
  [Security](SECURITY.md)

## License

[GPLv3 or later](LICENSE). You may use, change and share LinkaBLE Hub. If you give it to
others, changed or not, also as firmware on a device, share the source under the same license. ESPHome's own C++ code
is GPLv3 as well.

The [examples](examples) and [templates](templates) are [MIT](LICENSES/MIT.txt), so you can reuse them in your own
configuration. Some files build on older MIT code, and its notices are kept: [credits](CREDITS.md).

An independent project, not affiliated with or endorsed by BroadLink or any other lamp maker or app publisher. Product and
app names belong to their owners.
