# Credits and provenance

LinkaBLE Hub is licensed under the [GNU GPL, version 3 or later](LICENSE). Some files build on older code published under
the MIT license; its notices are kept in [components/fastcon/LICENSE](components/fastcon/LICENSE). The examples and
templates are [MIT](LICENSES/MIT.txt), so you can reuse them in your own configuration.

Each file's header names its copyright holders and its license:

- `GPL-3.0-or-later`: written by this project's authors.
- `GPL-3.0-or-later AND MIT`: also contains code from Dennis George, brett-todd, scross01 or
  christian881980-cpu, which stays under MIT.
- A note such as "(ha-esp-ble-bridge, MIT)" after a name says where that code was first published, and under which
  license. Zoft123 agreed to GPL-3.0-or-later for that code in this repo; Zoft123's own repo stays MIT.

After a merge, `python3 scripts/license_headers.py --write` sets these lines.

My oldest code here is from December 2025 (part of `addon/lampui/brmesh.py`).

## Authors

I (Chris Valentino, [@tofuweasel](https://github.com/tofuweasel)) started working on these lamps in December 2024 with
an adaptation of millskyle's BRMesh_homeassistant (no code from it is used here), and started ESP BLE Bridge in
November 2025 as the Home Assistant add-on [ha-esp-ble-bridge](https://github.com/tofuweasel/ha-esp-ble-bridge). LinkaBLE Hub continues it under a new name; the
history from 2025 stays in that repo. I
wrote the `elk_bledom` (MELK lamps) and `bridge_link` modules and the `fastcon` files marked "me" below. The rest of `fastcon` comes from these authors:

- **Dennis George** ([@dennispg](https://github.com/dennispg)) wrote `esphome-fastcon` (2025), the original FastCon
  ESPHome component.
- **brett-todd** ([@brett-todd](https://github.com/brett-todd)) forked `esphome-fastcon` in October 2025, reworked the
  light class and added the color helpers.
- **scross01** ([@scross01](https://github.com/scross01)) continued that fork in November 2025 and added the
  `color_interlock` option (now fixed by the lamp type) and handling for white-only colors. The rule that a lamp needs the separate power command
  to turn on comes from scross01's protocol notes in that repo (October 2026), in a document started by
  [@itzeuke](https://github.com/itzeuke).
- **christian881980-cpu** ([@christian881980-cpu](https://github.com/christian881980-cpu)) wrote a group light for
  `esphome-fastcon` in September 2026 ([pull request](https://github.com/scross01/esphome-fastcon/pull/2), merged by
  scross01). The code here that selects the temporary group follows their group light.
- **Zoft123** ([@Zoft123](https://github.com/Zoft123)) continued my add-on from October 2026, in a [repo of
  the same name](https://github.com/Zoft123/ha-esp-ble-bridge) built on its commit history, and added a FastCon
  component based on those `esphome-fastcon` versions. Since its version 0.62.0 none of my add-on's code is left in it.
  Files here that use that code keep Zoft123's MIT copyright
  notice. He also measured how RGB+CW/WW lamps (type 43050) report warm and cold white in their state reply.
  In December 2026 Zoft123 also showed that an ordinary PC Bluetooth adapter can control these lamps: on Windows, three zero bytes have to stand
  before the 24-byte frame. The findings, shared in that repo's issue 1, also say that the last two bytes of a state reply are warm and cold
  white, and that a passive scan, also Home Assistant's own, hears the replies (manufacturer data 65520). `addon/lampui/bluetooth` builds on
  these findings; it has none of Zoft123's code.
- **MajorMaxdom** ([@MajorMaxdom](https://github.com/MajorMaxdom)) added to this repo in December 2026: group lights that
  use the BRMesh app's groups, also in the import; the faster first frames; and questions that don't hold up commands
  and end once every lamp has answered.

Reuse rule: where existing code from these authors already does what this project needs, is complete and has a license
that fits the GPLv3 (MIT does), it is used rather than rewritten. The author's copyright notice stays in the files derived
from it, and the use is named here. The `fastcon` protocol module builds on all of them.

## Provenance of `components/fastcon`

Ported on 2026-12-21 from Zoft123's continuation of `ha-esp-ble-bridge` (`esphome_components/fastcon`), which builds
on Dennis George's `esphome-fastcon` (`components/fastcon`) with the brett-todd and scross01 changes. My
later work in that tree (key ring, SDK commands, lamp list, pairing watch, pairing guards) came along with it.
Authorship below is from the upstream git history (`git log` / `git blame`); "derived" means the file started from the
earlier author's file and was changed. The full MIT notices are in
[components/fastcon/LICENSE](components/fastcon/LICENSE) and every file's header names its copyright holders.

| File | Origin |
|---|---|
| `protocol.h`, `protocol.cpp` | Dennis George (constants, function interface); building the frames is rewritten by me from the frame layout |
| `utils.h`, `utils.cpp` | Dennis George (function interface, hex output); whitening, checksum and bit reversal are rewritten by me, and recognizing relayed frames is mine |
| `fastcon_controller.h`, `fastcon_controller.cpp` | Dennis George, changed by brett-todd and scross01, derived by Zoft123, then extended by me; frame pacing by MajorMaxdom |
| `fastcon_light.h` | Dennis George, changed by brett-todd and scross01, derived by Zoft123, then extended by me |
| `fastcon_light.cpp` | Dennis George, changed by brett-todd and scross01, derived by Zoft123, then extended by me and MajorMaxdom |
| `fastcon_controller.py` | Dennis George, derived by Zoft123, then extended by me |
| `light.py` | Dennis George, changed by brett-todd and scross01, derived by Zoft123, then extended by me and MajorMaxdom (groups of the BRMesh app) |
| `version.h` | brett-todd; the number in it is this project's version |
| `fastcon_color_helpers.h` | brett-todd, rewritten by Zoft123 |
| `__init__.py` | Dennis George, changed by Zoft123 and me |
| `fastcon_pairing.cpp` | Zoft123 (pairing from the ESP32), extended by me (key ring guards, pair one named lamp) and MajorMaxdom |
| `fastcon_queue.h`, `fastcon_queue.cpp` | Zoft123 (newest command per lamp wins, lamps take turns), split out of the controller and extended by me; dropping an answered question by MajorMaxdom |
| `fastcon_scan.cpp` | Zoft123 and me, split out of `fastcon_pairing.cpp` |
| `fastcon_watch.cpp`, `fastcon_echo.cpp` | me; reading the adverts follows Zoft123's `fastcon_pairing.cpp` |
| `fastcon_commands.h`, `fastcon_commands.cpp`, `fastcon_state.h` | me, extended by Zoft123 (state of RGBCW lamps, lamp timers) |
| `fastcon_sdk.cpp` | me, extended by Zoft123 and MajorMaxdom |
| `fastcon_keys.cpp`, `fastcon_heartbeat.h`, `fastcon_heartbeat.cpp`, `fastcon_delivery.h`, `fastcon_delivery.cpp`, `fastcon_light_delivery.cpp`, `fastcon_echo.h`, `fastcon_linkstats.h`, `fastcon_linkstats.cpp`, `fastcon_radio.cpp` | me |
| `fastcon_diag.cpp` | me and MajorMaxdom; selecting the temporary group follows christian881980-cpu's group light |
| `fastcon_lamps.cpp` | me, extended by MajorMaxdom (groups of the BRMesh app); selecting the temporary group follows christian881980-cpu's group light |
| `fastcon_retry.cpp` | me, extended by MajorMaxdom (end of a question once all have answered, reply hold) |
| `fastcon_clock.h` | me |
| `fastcon_timers.h`, `fastcon_timers.cpp`, `tests/fastcon/timers_test.cpp` | Zoft123, on my controller, commands and test harness |
| `fastcon_group_light.h`, `fastcon_group_light.cpp` | me, extended by MajorMaxdom |
| `fastcon_light_board.h` | me |
| `fastcon_show.h`, `fastcon_show.cpp` | me |
| `fastcon_types.h` | me; part of the device type IDs come from Zoft123's table (the same as in `addon/lampui/brmesh.py`) |
| `tests/fastcon/scheduler_test.cpp`, `pairing_test.cpp`, most of `stub/` | Zoft123 |
| `tests/fastcon/` `lamps`, `keys`, `interview`, `light`, `retry`, `commands` and `state` tests | me, on the test harness and frame decoder from Zoft123's tests; the `query_listen` and frame pacing tests in `retry`, and the first-reply color tests in `state`, by MajorMaxdom |
| `tests/bridge_link/fake/esp_gap_ble_api.h`, `tests/elk_bledom/fake/` ble_scan_result.h | adapted by me from Zoft123's stubs |
| `tests/fastcon/group_light_test.cpp` | me and MajorMaxdom, with small harness parts from Zoft123's tests |
| `tests/fastcon/` other tests, `tests/self_test/fastcon_test.cpp` | me, with small harness parts from Zoft123's tests |
| `tests/fastcon/` `stub/` light_output, automation, preferences, defines (log.h and light_state.h shared) | me |
| `helpers.h` in `tests/fastcon/stub/esphome/core/` and `tests/bridge_link/fake/esphome/core/` | me and MajorMaxdom |
| `components/light_shows/` (all files, with the three shows), `scripts/show_preview.py`, `scripts/show_preview.cpp` | me |
| `tests/light_shows/` | me; `component_test.cpp` on the stubs and with the way of decoding frames of the FastCon tests above |

My original add-on, `tofuweasel/ha-esp-ble-bridge`, contributed no code to
these files.

## Software from others that comes with it

- [ESP Web Tools](https://github.com/esphome/esp-web-tools) 10.5.2 by ESPHome, unchanged, for the install page (`docs/install/esp-web-tools/`): Apache-2.0, the text is in
  [docs/install/esp-web-tools/LICENSE](docs/install/esp-web-tools/LICENSE). What it contains from others, with the licenses:
  [THIRD_PARTY_NOTICES.txt](docs/install/esp-web-tools/THIRD_PARTY_NOTICES.txt).
- [Leaflet](https://leafletjs.com) 1.9.4 by Volodymyr Agafonkin and CloudMade, unchanged, for the satellite map (`addon/web/leaflet.js`, `leaflet.css`): BSD-2-Clause,
  the notice is in [addon/web/leaflet.LICENSE](addon/web/leaflet.LICENSE). A satellite map with pins to drag was first in Zoft123's add-on; none of its code is used here.

## Studying the vendor app

Much of what `fastcon` knows about the protocol comes from the BRMesh Android app and its BroadLink library: watching its
Bluetooth traffic, and decompiling the app and looking into its native library to understand the messages. The purpose is
interoperability: controlling lamps their owners already have.

- **Taken from it, as facts about the protocol:** message layouts, command and device type numbers, value ranges, names of
  capabilities and effect presets, and the fixed AES key and IV of the export format (in `addon/lampui/brmesh.py`, so
  owners can read their own export).
- **Not taken:** as far as I know, no source file or decompiled code from the app or its library is in this repo.
  The code that builds and reads the messages is written for this project or comes from the MIT authors above.
- **Replaced:** the functions inherited from `esphome-fastcon` that build a frame (command and header, checksum,
  whitening) were ports of the ones in brMeshMQTT, which has no license. To keep the license of this repo clear, I
  rewrote them from the frame layout in [docs/protocols/fastcon.md](docs/protocols/fastcon.md) and from
  the public definitions of Bluetooth LE whitening and CRC-16/X-25. The bytes on air are the same.

## Related projects

Except for christian881980-cpu's group light, no code from these is in this repo now. Some from brMeshMQTT was, by way of
`esphome-fastcon`: see "Replaced" above.

- "Reverse the FastCon BLE protocol", a blog post by [Mooody](https://github.com/moodyhunter/fastcon-ble)
  (2023, now offline): the protocol analysis that `esphome-fastcon` and brMeshMQTT build on.
- [brMeshMQTT](https://github.com/ArcadeMachinist/brMeshMQTT) by @ArcadeMachinist (2023): MQTT gateway for BRMesh
  lamps; a protocol reference for `esphome-fastcon`.
- [BRMesh_homeassistant](https://github.com/millskyle/BRMesh_homeassistant) by @millskyle (2023): ESP32 firmware for
  BRMesh lamps over MQTT.
- [brmesh-esphome](https://github.com/GregoryIvo/brmesh-esphome) by @GregoryIvo (2026): documents the
  status query and the time sync command, published in October 2026.
- [BRMesh-reverse-engineer](https://github.com/mmisiewicz/BRMesh-reverse-engineer) by @mmisiewicz (2026): protocol
  notes, including the time sync command, published in July 2026.
- [BRmesh_Fastcon_for_HA](https://github.com/HybridSwitchLab/BRmesh_Fastcon_for_HA) by @HybridSwitchLab (2026): lists
  the probable time sync command, published in November 2026.
- [Group light for `esphome-fastcon`](https://github.com/scross01/esphome-fastcon/pull/2) by @christian881980-cpu
  (September 2026): the first public description I know of for the temporary-group command, with IDs described as
  consecutive. The code here that selects the group follows it. The remark about the IDs made me look into how the lamps
  are really selected. @teskanoo
  [showed in October 2026](https://community.home-assistant.io/t/473486/149) that lamps with gaps between their IDs
  work. Details in [docs/protocols/fastcon.md](docs/protocols/fastcon.md#temporary-group-group-253).
- [broadlink-magic](https://github.com/ibroadlink/broadlink-magic) by BroadLink (2026, MIT): BroadLink's own library for
  Magic Home hubs. It publishes part of the FastCon command and status format, which I used to check the protocol notes
  here.
- [python-broadlink](https://github.com/mjg59/python-broadlink) by Mike Ryan, Matthew Garrett, @felipediel and
  contributors: local control of BroadLink's Wi-Fi devices, with a different protocol. Its issue reports showed me that
  BroadLink also uses the FastCon name for Wi-Fi devices.
- [elkbledom](https://github.com/dave-code-ruiz/elkbledom) by @dave-code-ruiz: Home Assistant integration for ELK-BLEDOM and
  MELK lamps, prior work on this lamp family (MIT). Its table of models lists MELK lamps next to the ELK-BLEDOM
  ones, and is the source of the [comparison between models](docs/protocols/elk_bledom.md#the-elk-bledom-family). Its users'
  posts are the source of what the registry says about MELK models I don't own. No code is copied from it.
- [lotus-lamp-web](https://github.com/wotzlaff/lotus-lamp-web) by @wotzlaff: documents the protocol of the LotusLamp X app,
  which MELK lamps use.

## Who published what first

The file tables above say whose code is in this repo. Some features were also built separately by more than one
person. Dates are commit dates in public repositories.

| Feature | Me | Others |
|---|---|---|
| A newer command for a lamp replaces an older one still waiting | 2025-11-26, [f422b84](https://github.com/tofuweasel/esphome-fastcon/commit/f422b84) | Zoft123, 2026-10-15 (v0.60.0); the scheduler used here is Zoft123's |
| Pairing code for an ESP32, without the phone app | 2025-11-27, [2e83f5d](https://github.com/tofuweasel/esphome-fastcon/commit/2e83f5d); a first version that sends no lamp address | Zoft123, 2026-10-28 (v0.61.0); the pairing code used here started from Zoft123's |
| Status queries and decoded lamp replies | 2026-12-19, found independently in the vendor SDK | [GregoryIvo](https://github.com/GregoryIvo/brmesh-esphome), 2026-10-21, published before this project; no code from that project is used here |
| Lamps with a computer's own Bluetooth adapter, without an ESP32 or phone | 2026-12-29, for BlueZ, built on Zoft123's findings; tried by Zoft123 on 2026-12-31 | Zoft123, 2026-12-29, tried on Windows |

## Provenance of `addon/lampui/brmesh.py` (the reader behind `scripts/brmesh_import.py`)

GPL-3.0-or-later. Decrypting the app's Export and reading the
backup fields (`Ctrlkey`/`meshKey`, `BleDv` with `addr`, `name`, `type`) come from my own BRMesh
importers and firmware backup reader (December 2025). Filled in from Zoft123's `ha-esp-ble-bridge`
(`rootfs/app/brmesh_export.py`, MIT): the Share QR text format and its type index, `setting.xml`, the second
(radar) mesh, the device ID and group fields (`did`, `groupId`, `Group`), and the device type tables (`LIGHT_TYPES`, `OTHER_TYPES`); the file keeps Zoft123's copyright
notice. MajorMaxdom added the import of the app's groups.

## Provenance of the other scripts

| File | Origin |
|---|---|
| `scripts/addon_import.py`, `tests/import/test_addon_import.py` | Zoft123 |
| `scripts/pc_bluetooth.py`, `tests/pc_bluetooth/run.sh`, `tests/pc_bluetooth/test_pc_bluetooth.py`, `tests/pc_bluetooth/frames.cpp` | Zoft123 |

This project is not affiliated with any lamp maker or app publisher.
