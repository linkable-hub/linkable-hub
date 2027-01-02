# components/

One directory per protocol, each a self-contained ESPHome external component:

- `elk_bledom/` : lamps of the ELK-BLEDOM family. Working on MELK-OA21; other MELK models and ELK lamps untested.
- `melk/` : the older name of `elk_bledom`, so that existing configs keep working. It has no code of its own.
- `fastcon/` : BRMesh / FastCon lamps (commands as BLE advertisements). Ported from Dennis George's
  `esphome-fastcon` and Zoft123's `ha-esp-ble-bridge` (MIT, see [../CREDITS.md](../CREDITS.md)). Lamp control works;
  single status replies are intermittent. See [../docs/protocols/fastcon.md](../docs/protocols/fastcon.md).
- `bridge_link/` : not a lamp protocol. An encrypted connection between two of your own bridges (experimental, off by
  default). See [../docs/BRIDGE_LINK.md](../docs/BRIDGE_LINK.md).
- `light_shows/` : not a lamp protocol. Plays scenes with animations on FastCon lamps (experimental, off by default). See
  [../docs/SHOWS.md](../docs/SHOWS.md).
- `linkable_firmware/` : not a lamp protocol. Two diagnostic text sensors: "LinkaBLE node name", the bridge's `name:`, and "LinkaBLE firmware", with the version of LinkaBLE Hub that the
  bridge was built from. The packages `fastcon.yaml` and `elk_bledom.yaml` add it. To leave it out, write `linkable_firmware: !remove` in your
  configuration. Without the packages, add it to the `components:` list and write `linkable_firmware:`; releases up to 0.1.0 don't have it. The name of the
  sensor is fixed, because the add-on looks for it. The version comes from `fastcon/version.h`: firmware built from `@beta` between two
  betas tells the last one.

ESPHome loads only what you list in `external_components: components: [...]`, so unused protocols cost
no flash. Each protocol keeps its frame builders in a pure C++ header (`<name>_frames.h`) with host tests
under `tests/<name>/`. To add one, see [docs/ADDING_A_PROTOCOL.md](../docs/ADDING_A_PROTOCOL.md) and
start from [templates/protocol/](../templates/protocol/). The template lives outside `components/` on
purpose so ESPHome never loads it.

## Sharing one ESP32 between protocols

`elk_bledom` and `fastcon` build into the same firmware:

| | BLE connection slots | Advertising | Scanning |
|---|---|---|---|
| `elk_bledom` | 1 (one lamp connection at a time) | no | only during `melk_scan` (passive, 1 to 30 s, on request) |
| `fastcon` | 0 (never connects) | yes, while sending commands | only while pairing, listening for replies or with `pairing_watch` |
| `bridge_link`, primary | 1 | no | never (gives way to MELK connections and to all scans) |
| `bridge_link`, secondary | 2 | only while not linked, and never while `fastcon` sends | never |
| `bluetooth_proxy` (experimental, off by default) | 2 | no | always (`esp32_ble_tracker`) |

The ESP32 default of 3 connection slots fits all three (not together with `bridge_link`: ESPHome's config check counts
the slots). `fastcon` cannot be combined with `esp32_ble_server` or `esp32_ble_beacon` (they advertise too); validation
refuses that. With the proxy on, FastCon's own scans compete with the tracker's, so pairing and status replies may be
unreliable (a validation warning says so); plain light commands are not affected. `melk_scan` and FastCon's scans never
run at the same time: each refuses to start while the other scans (docs/protocols/elk_bledom.md, "MELK scan"). The MELK scan
does not coordinate with the proxy's tracker.
