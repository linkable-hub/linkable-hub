<p align="center"><img src="assets/logo.svg" alt="LinkaBLE logo: a floodlight with a rainbow screen between two rainbow tower lights" width="200"></p>

# LinkaBLE Hub: Wi-Fi control for Bluetooth-only lights

An ESPHome component that puts BRMesh / FastCon and MELK Bluetooth lamps in Home Assistant, with an ESP32 near the lamps.
Local, no cloud account. By **Chris Valentino** ([@tofuweasel](https://github.com/tofuweasel)), building on the work of
[many others](CREDITS.md). It continues my add-on ESP BLE Bridge under a new name.

### 💬 [Join us on Discord](https://linkablehub.com/discord)

Ask for help, show your lamps or just say hello. Bugs and decisions stay on GitHub.

**Experimental.** Option names can still change, so read the [changelog](CHANGELOG.md) before you update.
**New: [0.1.0](docs/releases/0.1.0.md)**, with a list of what I need help testing.

## What works

| | BRMesh / FastCon (RGBW) | MELK-OA21 |
|---|---|---|
| On/off, brightness, color | yes | yes |
| White | yes | - |
| Several lamps as one light | [yes](docs/protocols/fastcon.md#group-lights) | - |
| Shows the lamp's real state | [yes, opt-in](docs/protocols/fastcon.md#state_from_replies-opt-in); lamps often miss the question | no way found |
| Checks and resends | [groups and one action, opt-in](docs/protocols/fastcon.md#delivery-manager-opt-in) | - |
| Built-in effects | a few tried | Rainbow checked, the rest sent as the app does |
| Light shows | [experimental](docs/SHOWS.md) | - |
| Pairing, your own key | [yes](docs/protocols/fastcon.md#pairing-one-named-lamp) | not needed |
| Two linked ESP32s | [very experimental](docs/BRIDGE_LINK.md) | - |

Other lamp types are untested: [tell me about yours](docs/ADD_YOUR_LAMP.md). Full list with limits:
[docs/STATUS.md](docs/STATUS.md). Models: [docs/SUPPORTED_DEVICES.md](docs/SUPPORTED_DEVICES.md).

## Quick start

You need an ESP32 and ESPHome. It runs on the latest ESPHome, 2026.12.2, and also builds with 2026.10.1.

| You have | Start from |
|---|---|
| BRMesh / FastCon lamps | [examples/fastcon-basic.yaml](examples/fastcon-basic.yaml) |
| MELK lamps | [examples/melk-basic.yaml](examples/melk-basic.yaml) |
| Both, on one ESP32 | [examples/melk-fastcon.yaml](examples/melk-fastcon.yaml) |
| Lamps one ESP32 can't all reach | [primary](examples/bridge-link-primary.yaml) and [secondary](examples/bridge-link-secondary.yaml) |

Then, if you like, add the [Home Assistant add-on](addon/DOCS.md#install) (experimental): one page with your lamps, groups,
effects, shows and bridges.

[![Add the repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Flinkable-hub%2Flinkable-hub)

### FastCon / BRMesh

1. In the BRMesh **Android** app, export your network (or save the text of its Share QR code). Treat it like a password:
   it contains your key.
2. Run this next to a clone of this repo. It writes the key to `secrets.yaml` and prints your lamps as a `light:` block
   ([details](docs/protocols/fastcon.md#importing-from-the-brmesh-app)):
   ```
   pip install cryptography
   python3 scripts/brmesh_import.py <file> --secrets <your secrets.yaml>
   ```
3. Put the lamps in your config and flash it:

```yaml
esp32:
  board: esp32dev
  framework:
    type: esp-idf

external_components:
  - source: github://linkable-hub/linkable-hub@v0.1.0
    components: [fastcon]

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

No export? [Pair a reset lamp with the ESP32](docs/protocols/fastcon.md#pairing-one-named-lamp) under a key of your own.
The BRMesh app keeps working until you move lamps to your own key ([more](docs/STATUS.md#next-to-the-original-app)).

### MELK

Find the lamp's Bluetooth address with a scanner app (it shows as `MELK-OA21` plus two characters), put it in
[the example](examples/melk-basic.yaml), and close the phone app: a lamp takes one connection at a time.

## Help and ideas

- [Add your lamp](docs/ADD_YOUR_LAMP.md): report a lamp, or work out a new protocol with an AI agent. The North Star is
  every lamp in one place, and I can only test the ones I own.
- [Vote on ideas](https://github.com/linkable-hub/linkable-hub/issues?q=is%3Aissue+is%3Aopen+label%3Aidea+sort%3Areactions-%2B1-desc)
  or read the [roadmap](docs/ROADMAP.md).
- [Contributing](CONTRIBUTING.md) · [How it was built, with Claude and a test bench](docs/HOW_IT_WAS_BUILT.md) ·
  [Security](SECURITY.md)

## License

[GPLv3 or later](LICENSE). You may use, change and share LinkaBLE Hub, and selling it is allowed too. If you give it to
others, changed or not, also as firmware on a device, share the source under the same license. ESPHome's own C++ code
is GPLv3 as well.

The [examples](examples) and [templates](templates) are [MIT](LICENSES/MIT.txt), so you can reuse them in your own
configuration. Some files build on older MIT code, and its notices are kept: [credits](CREDITS.md).

An independent project, not affiliated with or endorsed by BroadLink or any other lamp maker or app publisher. Product and
app names belong to their owners.
