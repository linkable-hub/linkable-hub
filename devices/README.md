# Device registry

[registry.yaml](registry.yaml) lists every lamp model we know about. The table in
[docs/SUPPORTED_DEVICES.md](../docs/SUPPORTED_DEVICES.md) is generated from it.

## Statuses

- `works`: tested on real hardware by the named person; the listed features were verified.
- `partial`: some features verified, others missing or flaky (say which in `notes`).
- `untested`: protocol believed to fit, nobody has tried it on this model.
- `unsupported`: tried; does not work (say why in `notes`).

Only mark a feature `true` if it was verified on hardware.

`effects: true` means at least one built-in effect or scene was verified; the registry notes say which.

## How to identify your lamp

Resellers rebrand the same board under many names and model numbers, so match on what the lamp itself
says, not the box:

1. Scan with a Bluetooth scanner app (for example nRF Connect) and note the **advertised name**.
2. Note the **first three bytes** of its Bluetooth address (for example `BE:28:4A`). These are the first 3 bytes seen on tested units: a hint, not proof. Never share the full address or any serial number.
3. Note the **official app** the lamp asks for, the **brand and listing title** where you bought it, and
   the **model number** printed on the label.
4. Run `python3 scripts/registry_table.py --lookup "<any of those>"` to find the matching board.
5. FastCon / BRMesh lamps: pair the lamp with the bridge and note the **device type ID** in the log
   (`Found lamp ..., type 43050`). `--lookup 43050` finds the light class (RGBCW, RGBW, RGB, W or CW).

[docs/SUPPORTED_DEVICES.md](../docs/SUPPORTED_DEVICES.md) has a "Sold as" table (brand and listing -> board
-> protocol -> status) and a "Possibly compatible" section for unverified products.

## Retail product trust ladder (`sold_as`)

Each retail product (brand and listing) has a `status` that is **computed from its `reports`**.
`scripts/registry_table.py --check` fails if the stored status disagrees, so nobody promotes by hand.

- `candidate`: listing evidence only, no community report yet. `evidence` entries have a `type`
  (`app_named` and `ble_name` are strong; `same_images` is weak since many listings reuse stock or
  rendered pictures; also `manual`, `user_post`), a `note` and a `url`.
- `reported`: at least one positive (`works` or `partial`) report, below the threshold.
- `verified`: **VERIFY_THRESHOLD = 3** (constant in `scripts/registry_table.py`) `works` reports from
  distinct GitHub users, **or** a maintainer bench test (a `works` report with `bench: true` by a user in
  the top-level `maintainers` list). An unresolved `does_not_work` report blocks both paths until it is
  marked `resolved: true`.
- `not_working`: confirmed to be different hardware or protocol; kept listed so people do not retry.
  Set by a maintainer.

`by` is a GitHub username (case and a leading @ are ignored). Each `ref` must be an http(s) URL and one `ref`
can back only one person's report. **Reviewer step:** before merging a registry change, check that each `ref`
is an issue or PR opened by `by`.

A report is `{result: works|partial|does_not_work, by: <GitHub user>, date, ref: <issue or PR URL>,
firmware: <repo version>, notes}` plus the optional `self_test` (below); bench reports may have `ref: null` and need `bench: true`. A fixed failure
gets `resolved: true`.

A report may also carry `self_test: "<crc32>"`, the check value of a self-test block pasted in the issue
([docs/SELF_TEST.md](../docs/SELF_TEST.md)). Before adding it, the maintainer runs
`python3 scripts/self_test_report.py <file>` on a copy of the issue body (or `-` to read standard input): the check line must match, and the block must hold
no full Bluetooth address or IP address. The self-test is supporting evidence about the one report it is
attached to. It does not change how reports count: verification still needs 3 `works` reports from distinct
GitHub users (or a maintainer bench test), and a report with a self-test counts the same as one without. The
check value only shows the block was not edited by accident; anyone can make a matching one, so it is not proof.
MELK lamps never report their state, so their self-test shows only what the bridge sent; the person's own
"what I saw" ticks in the issue are the evidence that the lamp did it.

To report your product: open a new issue with the **Compatibility report** form
([template](../.github/ISSUE_TEMPLATE/compatibility-report.yml)); a maintainer adds it to the registry.
Reports from owners are what move a product from candidate to verified.

## Families that are not compatible

- Lights on the **brLight** app look like BRMesh lights but use standard Bluetooth Mesh, not FastCon. They
  are not candidates, and matching product photos prove nothing.
- BroadLink's FastCon app was renamed **BroadLink Magic Home**. It is unrelated to the Zengge "Magic Home"
  Wi-Fi app or to MELK's "Magic Lantern".
- Candidates drawn from other projects' posts are `user_post` evidence only. Those posts used other
  firmware, so they are never counted as reports for this project.

## Add a model or a product name

1. Add or extend an entry in `registry.yaml`. Per board: `model`, `protocol`, `identify` (`advertised_name`
   pattern, `mac_prefixes` as 3-byte prefixes, `apps`, `gatt_service`, and for fastcon optionally `type_ids`,
   the device type IDs; the RGBCW/W/CW lists must match `components/fastcon/fastcon_types.h`), `sold_as` (list of `brand`,
   `product` listing name, `model_number`, `source`, `status`, `evidence`, `reports`), `status`, `features`
   (power, color, brightness, effects, per_led, state_readback), `pixels`, `tested_by` (GitHub handle),
   `tested_on` (date), `notes`.
2. Start a new product as `status: candidate` with at least one `evidence` entry and `reports: []`.
3. Run `python3 scripts/registry_table.py --write` and commit both files.
4. Never put full Bluetooth addresses or serial numbers in the registry; use `BE:28:4A:00:00:00` style
   examples.
