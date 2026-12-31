# Supported devices

Generated from [devices/registry.yaml](../devices/registry.yaml) by `scripts/registry_table.py --write`.
Do not edit by hand. Status meanings and how to identify your lamp are in
[devices/README.md](../devices/README.md).

## Boards

| Model | Advertised name | MAC prefixes | Protocol | Apps | Status | On/off | Color | Brightness | Effects | Per-LED | State readback | Pixels | Tested by | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| MELK-OA21 | `MELK-OA21*` | BE:28:4A | elk_bledom | Magic Lantern, LotusLamp X, DuoCo StripX | works | yes | yes | yes | yes | no | no | 53 | @tofuweasel (2026-12-20) | Verified on hardware: on/off, RGB color, brightness and one built-in scene (Rainbow, 11); that scene is why effects is true. The other 27 scenes and the numbered effects are sent by the official app but not individually verified. No live per-LED control found; a 20-color DIY pattern upload exists but is still under investigation. One strip reported with this BLE name uses the DuoCo StripX app instead of Magic Lantern. Other MELK models are untested (see their own entries). |
| BRMesh / FastCon (generic) | `unknown` | - | fastcon | BRMesh, BroadLink Magic Home | untested | no | no | no | no | no | no | - | - | Lamps whose device type ID is not in the app's light-class tables (see the RGBCW, RGBW, RGB, W and CW entries). On/off, brightness, RGB color, pairing one named lamp and key rotation worked on the maintainer's lamps with the same fastcon code built before the move into this repo; features stay false here until re-tested with this repo's build. A single status query is answered only some of the time. MELPO floods are reported by the maintainer to be FastCon/BRMesh; not yet tested with this firmware. One manual for MELPO model BLFL-LFCA describes a remote-only version: check the label and the app named before buying or reporting. BroadLink renamed its app to BroadLink Magic Home (unrelated to the Zengge Magic Home Wi-Fi app). Lights on the brLight app use standard Bluetooth Mesh, not FastCon, so they are not candidates. |
| FastCon RGBCW light | `unknown` (type IDs 43050, 45856, 43709, 44235, 44483, 44493, 44935) | - | fastcon | BRMesh, BroadLink Magic Home | untested | no | no | no | no | no | no | - | - | Color + cold/warm white lamps by device type ID (unverified: from the vendor app's light-class tables, seen in app analysis, and from Zoft123's table). Use light_type: rgbcw. No lamp reporting these IDs has been tested with this firmware; please send a compatibility report with the type ID from the pairing log. Zoft123 measured on type 43050 lamps that the state reply carries the real mix of warm and cold white. |
| FastCon RGBW light | `unknown` (type IDs 43169) | - | fastcon | BRMesh, BroadLink Magic Home | partial | yes | yes | yes | yes | no | yes | - | @tofuweasel (2026-12-21) | Color + white lamps by device type ID (the vendor app names 43169 "RGBW light"). Use light_type: rgbw; color and white are separate modes, because these lamps ignore a command that sets both. Maintainer bench, one lamp reporting 43169, with this repo's build (2026-12-21): on/off, RGB color and brightness confirmed by the lamp's own state replies (delivery confirmations and state_from_replies); on one bench lamp a single status query was answered about 4 times in 10, more with the bridge's retries. Pairing one named lamp and moving it to a second mesh key work with this repo's build (ten lamps, 2026-12-24) and the key ring survives an update. White, the rainbow, a red-green fade and custom flashing work on the maintainer's lamps; the other effects are not tried. |
| FastCon RGB light | `unknown` (type IDs 43168) | - | fastcon | BRMesh, BroadLink Magic Home | untested | no | no | no | no | no | no | - | - | Color-only lamps by device type ID (the vendor app names 43168 "RGB light"). Use light_type: rgb. Untested. |
| FastCon W light | `unknown` (type IDs 43049, 45855, 45543, 45545, 45547, 45549, 45551, 45655, 43759, 44060, 44601, 44876, 45559, 45776) | - | fastcon | BRMesh, BroadLink Magic Home | untested | no | no | no | no | no | no | - | - | Dimmable white lamps by device type ID (unverified: from the vendor app's light-class tables, seen in app analysis, and from Zoft123's table). Use light_type: dimmable. Untested. |
| FastCon CW light | `unknown` (type IDs 43051, 45544, 45546, 45548, 45550, 45552, 45852, 45854, 43745, 43754, 44495, 44838) | - | fastcon | BRMesh, BroadLink Magic Home | untested | no | no | no | no | no | no | - | - | Cold/warm white lamps by device type ID (unverified: from the vendor app's light-class tables, seen in app analysis, and from Zoft123's table). Use light_type: cct. Untested. |
| MELK-OC21 | `MELK-OC21*` | - | elk_bledom | Magic Lantern, LotusLamp X | untested | no | no | no | no | no | no | - | - | Untested with this firmware. Same MELK family and framing as MELK-OA21 per user posts in other projects; command differences (CCT) not known. |
| MELK-OA10 | `MELK-OA10*` | - | elk_bledom | Magic Lantern, LotusLamp X | untested | no | no | no | no | no | no | - | - | Untested with this firmware. User posts in another project report mixed results for this model; the full MELK protocol is documented by wotzlaff/lotus-lamp-web. |
| MELK-OF10 | `MELK-OF10*` | - | elk_bledom | Magic Lantern | untested | no | no | no | no | no | no | - | - | Untested with this firmware. Reported to stop responding after a few minutes in another project. |
| MELK-OF10W | `MELK-OF10W*` | - | elk_bledom | Magic Lantern, LotusLamp X | untested | no | no | no | no | no | no | - | - | Untested with this firmware. The W suffix reportedly means a single white channel; not confirmed. |
| MELK-OF21 | `MELK-OF21*` | - | elk_bledom | LotusLamp X | untested | no | no | no | no | no | no | - | - | Needs protocol work. MELK-OF21 reportedly uses a different command layout and has no login step (no 7E 07 83 / 7E 04 04 init) compared with other MELK models; the frames in this firmware may not apply. Untested. |
| MELK (model suffix unknown) | `unknown` | - | elk_bledom | Magic Lantern, LotusLamp X | untested | no | no | no | no | no | no | - | - | Placeholder for MELK products whose exact model suffix is not known yet. Move each entry to its own board once the advertised name is confirmed. |

## Sold as (verified)

The same board is often resold under other brand names. Statuses are computed from community reports: `verified` needs 3 positive reports from different people with no unresolved failure, or a maintainer bench test (also blocked by an unresolved failure). A bench test is the maintainer's own word: unless the registry links a report, there is no public record of it to check. See [devices/README.md](../devices/README.md).

| Brand | Product (listing) | Model number | Source | Status | Reports | Board | Protocol |
|---|---|---|---|---|---|---|---|
| Torchlet | Torchlet 2PCS Corner Lamp, Floor Lamp with App and Remote Control, RGB Corner Floor Lamp | - | Amazon US | verified | 1 works, 0 partial, 0 does not work | MELK-OA21 | elk_bledom |

## Possibly compatible (help us confirm)

These products probably use a supported board but are not verified yet. **If you own one, a compatibility report would help**: open the [compatibility report form](../.github/ISSUE_TEMPLATE/compatibility-report.yml) (new issue -> Compatibility report). 3 reports from different people and no open does-not-work report move a product to verified.

| Brand | Product (listing) | Model number | Source | Status | Reports | Board | Protocol |
|---|---|---|---|---|---|---|---|
| (unbranded) | LED strip (Amazon UK, ASIN B0DDKKX3QY; listing title not read) | - | Amazon UK | candidate | 0 works, 0 partial, 0 does not work | MELK-OA21 | elk_bledom |
| UanTii | Hexagon RGB panels | - | unknown | candidate | 0 works, 0 partial, 0 does not work | MELK-OA21 | elk_bledom |
| FRIDEKO HOME | Smart Corner LED Floor Lamp 12W | - | ibspot (Amazon reseller) | candidate | 0 works, 0 partial, 0 does not work | MELK-OA21 | elk_bledom |
| Lamp Depot | Annular Color Floor Lamp | - | StackSocial / Entrepreneur Store | candidate | 0 works, 0 partial, 0 does not work | MELK-OA21 | elk_bledom |
| MELPO | MELPO LED Flood Light Outdoor Smart RGB Landscape Lighting with APP Control | - | Amazon US | candidate | 0 works, 0 partial, 0 does not work | BRMesh / FastCon (generic) | fastcon |
| (unknown) | Outdoor RGB floodlights (Amazon US, ASIN B09QHQBZC9; listing title not read) | - | Amazon US | candidate | 0 works, 0 partial, 0 does not work | BRMesh / FastCon (generic) | fastcon |
| ChangM | Bluetooth Mesh Outdoor Floodlight RGB + white (Amazon CA, ASIN B0B68R8CW8) | - | Amazon CA | candidate | 0 works, 0 partial, 0 does not work | BRMesh / FastCon (generic) | fastcon |
| (unknown) | 4 inch controllable pot lights (Amazon CA, ASIN B0DRVB6CP7; listing title not read) | - | Amazon CA | candidate | 0 works, 0 partial, 0 does not work | BRMesh / FastCon (generic) | fastcon |
| (unknown) | Light (Amazon DE, ASIN B09FL59QJ2; listing title not read) | - | Amazon DE | candidate | 0 works, 0 partial, 0 does not work | BRMesh / FastCon (generic) | fastcon |
| BroadLink | FastCon BLE bulbs / smart switches (Amazon UK, ASIN B0B82FF58Q) | - | Amazon UK | candidate | 0 works, 0 partial, 0 does not work | BRMesh / FastCon (generic) | fastcon |
| DUSKTEC | LED recessed spot, RGB + warm white, 230 V, 7 W | TD3C001 | Amazon Germany | reported | 1 works, 0 partial, 0 does not work | FastCon RGBW light | fastcon |
| (unbranded) | Floor lamps (Amazon; listing title not read) | - | Amazon | candidate | 0 works, 0 partial, 0 does not work | MELK-OC21 | elk_bledom |
| (unknown) | LED strip with PIR sensor | - | unknown | candidate | 0 works, 0 partial, 0 does not work | MELK-OC21 | elk_bledom |
| (unknown) | Dual lamp ambient light | - | unknown | candidate | 0 works, 0 partial, 0 does not work | MELK-OA10 | elk_bledom |
| (unknown) | LED string light | - | unknown | candidate | 0 works, 0 partial, 0 does not work | MELK-OA10 | elk_bledom |
| (unknown) | LED strip | - | unknown | candidate | 0 works, 0 partial, 0 does not work | MELK-OA10 | elk_bledom |
| (unknown) | LED device | - | unknown | candidate | 0 works, 0 partial, 0 does not work | MELK-OF10 | elk_bledom |
| (unknown) | String light | - | unknown | candidate | 0 works, 0 partial, 0 does not work | MELK-OF10W | elk_bledom |
| (unknown) | LED strip | - | unknown | candidate | 0 works, 0 partial, 0 does not work | MELK-OF21 | elk_bledom |
| (title unknown) | MELK device listed as confirmed working in the elkbledom README (ASIN B07R7NTX6D; listing title not read) | - | Amazon US | candidate | 0 works, 0 partial, 0 does not work | MELK (model suffix unknown) | elk_bledom |
| (title unknown) | MELK LED strip (ASIN B09VC77GCZ; listing title not read) | - | Amazon ES | candidate | 0 works, 0 partial, 0 does not work | MELK (model suffix unknown) | elk_bledom |
| (unknown) | LED bulb strip, BLE name MELK, app LotusLamp X | - | Amazon (short link in the issue) | candidate | 0 works, 0 partial, 0 does not work | MELK (model suffix unknown) | elk_bledom |
