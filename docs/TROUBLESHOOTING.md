# Something doesn't work

Find what you see, then try the steps in order. Still stuck? [Ask for help](#ask-for-help) at the end.

To see what the bridge does, read its log: `esphome logs <your file>.yaml`.

## Before the bridge runs

| You see | Try |
|---|---|
| `esphome: command not found` | ESPHome isn't installed, or its folder isn't active. [Install it](https://esphome.io/install/) (pip tab); `esphome version` must print a number. |
| An error that names `secrets.yaml` or `!secret` | Copy `examples/secrets.example.yaml` to `secrets.yaml` in the folder of your config and fill it in. |
| An error that names `../packages/fastcon.yaml` | The examples need the whole repo. Run them inside `examples/` of a clone, or change the path to where `packages/` is. |
| "Mesh key is the placeholder 00000000" | Put your own network's key into `secrets.yaml` as `fastcon_mesh_key`. The [import](../README.md#first-bridge-step-by-step) does that for you. No key yet, because your lamps are new? Then use [the example without one](../README.md#new-lamps-no-brmesh). |
| The log says "refused: no_key", or a light jumps back | The bridge has no mesh key yet: [give it one](../README.md#new-lamps-no-brmesh), step 3. |
| "mesh_key_kvno is the number of mesh_key" | Without `mesh_key`, take out `mesh_key_kvno` too. |
| "Mesh key must be exactly 4 bytes (8 hex characters)" or "Mesh key must be a string" | The key is 8 characters, 0-9 and a-f, in quotes: `fastcon_mesh_key: "1234abcd"`. |
| "link_key is the public example key" | Only for two linked bridges: make your own key ([Bridge link, Setup](BRIDGE_LINK.md#setup)). |
| The import script says it needs `cryptography` | `pip install cryptography`, in the same Python you run the script with. |
| The import script says `secrets.yaml` "already has a different value" | It won't replace a key by itself. If the new one is right, run it again with `--force`. |
| The import script can't read your file | It reads the BRMesh Android app's Export file, or the text of its Share QR code. |
| `esphome run` finds no board | Use a USB cable that carries data, not only power. Then pick the serial port it offers. |

## The bridge runs, but the lamp does nothing

Home Assistant shows the light as on, and the lamp stays as it was. Home Assistant shows what the bridge sent, not what the
lamp did.

1. **Is the bridge online?** In Home Assistant its device must not be "unavailable". If it is, check the Wi-Fi name and
   password in `secrets.yaml`.
2. **Distance.** Hold the ESP32 within a few meters of the lamp and try again.
3. **The key.** It must be the key of the network this lamp is in. A lamp ignores every other key and gives no error.
   Import again if you are not sure.
4. **The light ID.** It must be the lamp's number from the import, not its place in your list.
5. **Something else controlled the lamp before** (the app, another bridge, the same bridge before a swap). Turn the lamp off
   at the wall once, wait about 5 seconds, turn it on. Don't flick the switch several times: that resets some lamps.
   ([Known issues](protocols/fastcon.md#known-issues))
6. **An old bridge still runs.** Unplug it while you test, so you know which one the lamp obeys.
7. **Is it a BRMesh / FastCon lamp?** It must work in the BRMesh or BroadLink Magic Home app. Lamps for the
   brLight app use another protocol. See [supported devices](SUPPORTED_DEVICES.md).
8. **The lamp was reset.** A reset lamp has no key and reacts to nothing until it is paired again
   ([pairing](protocols/fastcon.md#pairing-one-named-lamp)).

To get a report you can post, run the [self-test](SELF_TEST.md) on one lamp.

## The lamp works, but not well

| You see | Why, and what to try |
|---|---|
| A lamp misses a command now and then | Lamps far from the bridge can miss one. Move the ESP32 closer. [`delivery:`](protocols/fastcon.md#delivery-manager-opt-in) checks and resends (opt-in). |
| Home Assistant shows the wrong state | It shows the last command. The lamp's own state is [opt-in](protocols/fastcon.md#state_from_replies-opt-in), and lamps often miss the question. |
| After a restart of the bridge, Home Assistant shows a color or white light as on but the lamp is off, and a new color or brightness doesn't turn it on | The bridge restored "on" and sends no power command to a light that it thinks is on. Switch the light off and on in Home Assistant. [How to avoid it](protocols/fastcon.md#lamp-slots) ("After a restart"). |
| Changes made in the BRMesh app don't show | The bridge doesn't see the app. Repeat new lamps, names and groups in your config. |
| White and color together don't work | An `rgbw` lamp shows color or white, not both. That is the lamp. |
| Fades stutter, or lamps react late | Each step of a fade is one Bluetooth command. Keep `default_transition_length: 0s`. |
| Colors look wrong, or a white part is missing | Check `light_type`. Only `rgbw` is verified; please [report](ADD_YOUR_LAMP.md#send-it-back) other types. |
| The bridge restarts or goes offline soon after a start, with many lights and every option on a plain ESP32 | It can run out of memory while Home Assistant and other programs connect. Flash the newest firmware, which needs less at that moment (not tried on a board yet). If it still happens: leave out packages you don't use, connect fewer programs to the bridge, or use an ESP32-S3 board, which has more memory. |
| A light show misbehaves | Single colors and groups are stable. Scenes with animations (light shows) are experimental: [SHOWS.md](SHOWS.md). |
| A MELK lamp doesn't connect | Close the phone app. The lamp takes one connection at a time. Check the address in your config. |

## Actions and pairing

| You see | Try |
|---|---|
| No `esphome.<device>_fastcon_...` actions in Home Assistant | The short config in the README has lights only. The actions come with [packages/fastcon.yaml](../packages/fastcon.yaml), as in [the example](../examples/fastcon-basic.yaml). |
| A pairing search finds no lamp | Start the search first, then switch the lamp on: it may answer only for a short time. Close the BRMesh app. A used lamp must be reset first (delete it in the app). |
| The search lists lamps you don't know | They can be a neighbor's. Pair only by the device ID of your own lamp. |
| A paired lamp isn't in Home Assistant | Add a `light:` entry with its light ID to the config and flash again. With [lamp slots](protocols/fastcon.md#lamp-slots) it appears after the bridge has restarted by itself. |

## The add-on

| You see | Why, and what to try |
|---|---|
| No lamps on the page | The add-on shows the lights of your bridges. Add the ESP32 to Home Assistant first (Settings, Devices & services). |
| "Not known yet" | Nobody told Home Assistant. The add-on never guesses. |
| "Asked, not known" | The bridge isn't set to listen for answers. See [Lamp numbers](../addon/DOCS.md#lamp-numbers). |
| It can't pair without an ESP32 | Right: this computer's Bluetooth can't pair. See [Lamps without an ESP32](../addon/DOCS.md#lamps-without-an-esp32). |

More: [add-on docs](../addon/DOCS.md).

## Ask for help

1. Say what you have: lamp (brand, model, app), ESP32 board, ESPHome version, and what you did.
2. Add a report if you can: the [self-test](SELF_TEST.md) report, or the add-on's
   [support bundle](../addon/DOCS.md#support-bundle) (Bridges, "Get help").
3. Post it on [Discord](https://linkablehub.com/discord), or as a
   [compatibility report](https://github.com/linkable-hub/linkable-hub/issues/new?template=compatibility-report.yml).

**Never post** your mesh key, `secrets.yaml`, an app export, a QR code or a full Bluetooth address. Whoever has the key and is
near your home can control your lamps. Read a bridge log before you post it, and take out the Wi-Fi name and addresses.
