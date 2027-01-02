# Install from a web page

**This is a beta and can have faults.** Prefer your own YAML? [Quick start](../README.md#quick-start).

For BRMesh / FastCon lamps. MELK lamps need their address in a YAML. Needs Home Assistant 2025.8 or newer, better 2026.8 (see [below](#what-is-open-and-until-when)).

1. Plug an ESP32, ESP32-S3 or ESP32-C3 (4 MB of flash or more) into a computer and open **[install.linkablehub.com](https://install.linkablehub.com)** in Chrome or Edge.
2. **Install**, then choose your Wi-Fi (2.4 GHz).
3. Home Assistant finds **LinkaBLE Hub**: add it within 30 minutes. Too late? Unplug the board, plug it in again.
4. In the [add-on](../addon/DOCS.md#set-up-a-bridge-without-a-key): **Set up**, then pair your lamps.

**Never erase a bridge that has lamps.** Its key is gone then, and each lamp has to be reset and paired again.

| | |
|---|---|
| No port to choose | Try another cable: many only charge. Then the board's other USB socket. |
| It can't connect | Hold BOOT, press RESET, let go of BOOT, try again. |
| No Wi-Fi question | Join the Wi-Fi "LinkaBLE Hub Setup" with your phone. It is there until the bridge has a Wi-Fi, for 30 minutes after each start. |
| New router or password | Plug the bridge into the computer, open the page, **Change Wi-Fi**. |
| Update | Home Assistant offers it. Or plug the bridge in and open the page. Key, lamps and names stay. |
| Home Assistant is gone, without a backup | The bridge still has the old one's key and lets no other in. Don't erase it: give it [your own YAML](#your-own-yaml-later) with the cable. |

## What is open, and until when

Everybody gets the same file, so it can't hold a password or key.

| | Open to | Until |
|---|---|---|
| The connection for Home Assistant | anyone in your network: they can use the bridge, or add it before you | Home Assistant has added it. It makes a key at once; without that key nobody gets in, however long your network or Home Assistant is away. The bridge then restarts now and then: after an hour without Wi-Fi, after 6 hours without Home Assistant. |
| The bridge's own Wi-Fi, "LinkaBLE Hub Setup" | anyone near: they can choose the Wi-Fi, and load other firmware | the bridge is connected to a Wi-Fi. It doesn't come back, not even when that Wi-Fi is away or has a new password. |
| Both | | at the latest 30 minutes after the start, if Home Assistant hasn't added the bridge |
| The connection again, after you remove the bridge from Home Assistant | anyone in your network, as at first | Home Assistant has added it again, or 30 minutes. The bridge restarts once for that. It keeps its Wi-Fi, lamps and their key. Only from Home Assistant 2025.12 on, and only if it reaches the bridge at that moment: otherwise the old key stays, and the way out is "Home Assistant is gone" above. |
| Updates | nobody: the bridge takes none from the network, it fetches them from our page over HTTPS | |
| The USB socket | anyone who holds the bridge | always |

Whoever adds the bridge can read the key of your lamps. Before that, the bridge doesn't tell it, and refuses to pair lamps or change its keys and lamp slots. Home Assistant from 2025.8 to 2026.7 sends its new key
unencrypted, once: who listens in your network at that moment can read it. From 2026.8 on it is encrypted.

The updates have a checksum but no signature, so who can change our page can change the firmware.

## Your own YAML later

ESPHome Builder shows the bridge with **Take control**. Then install **with the cable**, without erasing: the bridge takes no
firmware over Wi-Fi from ESPHome until your own config is on it. Key, lamps and names stay, as long as you keep the `packages:` line that
ESPHome writes. Home Assistant asks for the new API key once. This also works when the old Home Assistant is gone: the key in your YAML takes the place of the
stored one. From then on updates come from ESPHome, not from us.

## For maintainers

```
scripts/build_firmware.sh                                       # all images and manifests, into build/firmware/
scripts/install_site.sh build/site beta=build/firmware          # the page with them
python3 -m http.server -d build/site --bind 127.0.0.1 8000      # http://localhost:8000
```

- To try an update before it is public: `SITE=http://<your computer>:8000 scripts/build_firmware.sh esp32`, serve that page in your network, then
  build again with a higher version in `version.h`. Not for images you give away.
- One image per chip and USB socket, because a board logs and takes its Wi-Fi either over the chip's own USB or over a serial chip
  (`-uart`). The page picks the right one. Each image has its own update address for the same reason.
- The flash layout is ESPHome's for 4 MB, also on bigger boards: 1,835,008 bytes for the firmware, twice, and 448 KB for what is stored. It
  can't change over Wi-Fi, so the build stops if it isn't the same.
- The workflow [Firmware](../.github/workflows/firmware.yml) runs when a release is published, and adds the images to it. Immutable releases would stop that.
- To publish the page too: Settings, Pages, source "GitHub Actions"; allow tags `v*` in the environment `github-pages`; set the
  repository variable `INSTALL_PAGE` to `on`. Its address, `linkable-hub.github.io/linkable-hub`, is in every bridge: if it changes, bridges out there
  get no more updates.
- A beta looks for updates in `firmware/beta/`, a release in `firmware/release/`. `beta/` holds the highest version of all, so a beta goes on to the
  release that follows it, and stays with releases from then on.
