# Feature compatibility matrix

Goal: for every lamp model, say exactly which features work, so the bridge exposes only features that work on
that lamp, chosen from what the lamp itself reports (its **signature**), never from guesses.

**Status of this document:** the matrix below is the current knowledge. The firmware does **not** enforce it
yet: today a light entity offers what its YAML (`light_type`, effects) asks for. The design for enforcing it is
at the end and is a proposal.

## Signature: how a lamp is recognized

| Protocol | Signature | Where it comes from |
|---|---|---|
| `elk_bledom` | advertised name (`MELK-OA21`), plus the pixel-count reply | scan / a read of the lamp |
| `fastcon` | 16-bit device type ID (e.g. 43050), plus the heartbeat's version string and capability bits | the lamp's answer to a pairing discovery (`Found lamp ..., type N`); its heartbeat after pairing (`HEARTBEAT light=N ... version=... caps=...`, [fastcon.md](protocols/fastcon.md#lamp-heartbeats-interview-data)) |

For FastCon, the type ID alone does not tell lamps of the same type apart (e.g. warm-white and cool-white RGBW
lamps would both be 43169, as far as the app's tables show). The heartbeat's factory code, build and capability
bits may: collecting them from reported lamps is how a signature could grow into (type, factory, capabilities,
build). The state reply (brightness and color) has been decoded on one type-43169 lamp; heartbeat fields are
decoded with the layout seen in the app.

The registry ([devices/registry.yaml](../devices/registry.yaml)) maps a signature to a board: `advertised_name`
for MELK, `type_ids` for FastCon (`scripts/registry_table.py --lookup 43050`).

## Feature statuses

Same trust rules as products ([devices/README.md](../devices/README.md)):

- **verified**: maintainer bench test, or 3 positive reports from different people with no open failure.
- **reported**: at least one positive report, below the threshold.
- **app_offers**: the official app shows it; not tested with this firmware.
- **unsupported**: tested, no effect on this model.
- **unknown**: nobody knows yet.
- **n/a**: the lamp has no such hardware (e.g. white LEDs on an RGB-only lamp).

"Pre-port build" means the same fastcon code built from the upstream tree before it moved into this repo;
those results still need a re-test with this repo's build before the registry marks them.
"This repo's build" means builds of this repo from before 2026-12-24, not the 0.1.0 release build: the single-lamp rows
(on_off, brightness, rgb, status_query) and the delivery confirmation row were measured on those earlier builds. The
group light results come from the release build itself. That day's MELK changes are not tried on lamps yet.

## Matrix

| Feature | ELK-BLEDOM: MELK-OA21 | FastCon RGBW (43169, bench lamp) | FastCon RGBCW (43050 and [others](protocols/fastcon.md#device-types)) | FastCon W | FastCon CW | FastCon RGB (43168) | FastCon, unknown type |
|---|---|---|---|---|---|---|---|
| on_off | verified | verified (this repo's build, one lamp, confirmed by the lamp's reply) | app_offers | app_offers | app_offers | app_offers | exposed (minimal set) |
| brightness | verified | verified (this repo's build, one lamp, confirmed by the lamp's reply) | app_offers | app_offers | app_offers | app_offers | exposed (minimal set) |
| rgb | verified | verified (this repo's build, one lamp, confirmed by the lamp's reply) | app_offers | n/a | n/a | app_offers | hidden |
| color_temp (cold/warm) | n/a | unknown | app_offers | n/a | app_offers | n/a | hidden |
| white | n/a | the lamp's own white mode works; white mixed from RGB: unknown | app_offers | n/a | n/a | n/a | hidden |
| scenes (lamp-stored) | Rainbow (11) verified; other 27 app_offers | app_offers | app_offers | unknown | unknown | unknown | hidden |
| effects / symphony | app_offers (1-212) | rainbow, a red-green fade and custom flashing work; the rest app_offers | app_offers | unknown | unknown | unknown | hidden |
| music | app_offers | app_offers | app_offers | unknown | unknown | unknown | hidden |
| per_pixel (live) | unknown (no live command found) | n/a | n/a | n/a | n/a | n/a | hidden |
| diy_scene (pattern upload) | reported (partly works) | n/a | n/a | n/a | n/a | n/a | hidden |
| timers / clock | app_offers | app_offers | timers verified on one RGBCW lamp (color, white, off; once and every day) | app_offers | app_offers | unknown | hidden |
| sound / beep | unknown | unknown (owner believes unsupported) | app_offers | app_offers | app_offers | unknown | hidden |
| low_power | unknown | unknown | app_offers | app_offers | app_offers | unknown | hidden |
| one command for several lamps (temporary group) | n/a | works with three lamps (on/off and color), but lamps [sometimes miss a command](protocols/fastcon.md#temporary-group-group-253) | app_offers | app_offers | app_offers | unknown | hidden |
| group light (`light_ids`, one Home Assistant light for several lamps) | n/a | tried on groups of 2, 3 and 7 lamps: the near ones confirm, far ones often don't answer ([results](protocols/fastcon.md#group-lights)) | unknown (not tried on lamps yet; needs `type_code`) | unknown (not tried on lamps yet; needs `type_code`) | unknown (not tried on lamps yet; needs `type_code`) | unknown (not tried on lamps yet; needs `type_code`) | hidden |
| groups stored in the lamps | n/a | one command to a stored group worked; as a group light (`stored_group`): tried on one group of 12 RGBW lamps, all changed together; storing or changing groups: unknown (not tried on lamps yet) | app_offers | app_offers | app_offers | unknown | hidden |
| status_query (read-back) | none found (the notify characteristic is not checked yet) | single queries intermittent (answered about 4 times in 10 on one bench lamp, more with the bridge's retries); byte layout verified (on/off, brightness, RGB); opt-in `state_from_replies` verified on one RGBW and one RGBCW lamp | unknown | unknown | unknown | unknown | hidden |
| delivery confirmation (resend until the lamp's reply matches) | n/a | verified (this repo's build, one lamp: direct, quick on/off, lamp powered off then on) | unknown | unknown | unknown | unknown | unknown |
| pairing from the bridge | n/a (no pairing) | verified (ten lamps, 2026-12-24) | app_offers | app_offers | app_offers | unknown | allowed |
| key rotation (key ring) | n/a (no keys) | verified (ten lamps, 2026-12-24) | unknown | unknown | unknown | unknown | allowed |

Commands that change settings stored in a lamp (MELK wire order and pixel count; FastCon groups, stored scenes,
power-loss mode, lock, timers, sound, low power) are off by default whatever the matrix says: FastCon refuses them
unless `allow_persistent_commands: true`, and MELK's raw `melk_write` sends only known live commands (an allowlist)
unless that option is set.

## Proposed enforcement (not implemented)

- **Registry**: each board gets a `features:` map with one status per feature above (extending today's
  true/false `features`), under the same `--check` rules: a `verified` feature needs a bench or report entry.
- **Firmware**: a header generated from the registry. A light entity gets only the color modes and effects whose
  status is `verified` (optionally also `reported`, behind a config flag such as `allow_unverified_features`).
- **Unknown signature**: on/off + brightness only, with a log line asking for a compatibility report (FastCon
  pairing already logs `light class: unknown type (on/off + brightness only)`).
- **Checks**: `--check` fails when an exposed feature has no evidence, and an unknown type must get the minimal set.
- **Docs**: `SUPPORTED_DEVICES.md` renders this matrix from the registry; the compatibility-report form gets a
  per-feature checklist.
- No feature is withheld from the public firmware: anyone can still turn a feature on in their own YAML. The
  matrix decides the safe default, not what is allowed.
