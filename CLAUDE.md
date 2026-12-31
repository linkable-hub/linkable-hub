# Instructions for AI coding agents

This repo is one ESPHome firmware that bridges the network to Bluetooth-only lights, with one component
per protocol.

## Layout
- `components/<protocol>/`: ESPHome external component (`__init__.py`, `light.py`, controller, light class,
  `<protocol>_frames.h` pure frame builders). Protocols: `elk_bledom` (MELK lamps), `fastcon`. `melk` only
  keeps the older name of `elk_bledom` working: no code there. `bridge_link` is not a protocol: it links two bridges (`docs/BRIDGE_LINK.md`).
- `packages/`: YAML packages (ELK-BLEDOM, FastCon and its clock, bridge link, self-test, light shows, Bluetooth proxy). `examples/`: full device configs.
- `devices/registry.yaml` -> `scripts/registry_table.py` -> `docs/SUPPORTED_DEVICES.md`. Retail product
  `status` is computed from `reports` (never promote by hand; see `devices/README.md`).
- `docs/protocols/<name>.md`: protocol notes. `templates/protocol/`: skeleton for a new protocol (never
  under `components/`).
- `addon/`: the Home Assistant add-on (Python server, web page without a build step). `tests/addon/run.sh` tests it.
- `tests/<protocol>/run.sh`: host tests; `tests/run.sh` runs all plus the registry check.

## An unknown lamp
If the human wants to find out how their lamp works, follow `docs/ADD_YOUR_LAMP.md` step by step and write the notes with
`templates/lamp-findings.md`. Keep recordings and full addresses outside the repo. Never scan
through unknown command numbers. Never open an issue or a pull request without showing the human the text first.

## Testing on real lamps
If the human wants to test a version on their own lamps, follow `docs/TESTING_ON_LAMPS.md` step by step (also a skill:
`.claude/skills/test-on-lamps/SKILL.md`). Ask what they have and what may be used first; never flash, restart or switch a lamp
without their yes.

## Adding a protocol
Follow `docs/ADDING_A_PROTOCOL.md`: copy `templates/protocol/` to `components/<name>/`, replace the
TEMPLATE markers, keep frame builders in a pure header with host tests, then registry, package, example.

## Commands
- `tests/run.sh` (host tests + registry check)
- `python3 scripts/registry_table.py --write` after editing the registry
- `esphome config examples/elk-bledom-basic.yaml` (needs a `secrets.yaml` copied from
  `examples/secrets.example.yaml`; never commit it)
- Compile one config at a time under a memory cap, e.g. `(ulimit -v 16000000; esphome compile ...)`.

## Safety rules
- Never broadcast to all devices. Address one lamp at a time.
- Never send commands that persistently change device settings (pixel count, wire order, pairing/reset,
  keys, firmware) without the human's explicit OK and knowledge of the effect.
- Ask before flashing anything or contacting a lamp.
- Only test on devices the human owns.

## Honesty rule
Docs, the registry and README say only what was verified on hardware. Mark everything else as seen in app
traffic or unverified. Do not mark a feature `true` in the registry without a hardware test.

## Security
Security problems (keys, pairing weaknesses, anything exploitable) are reported privately to the
maintainer through GitHub private vulnerability reporting, never in public issues, PRs or docs. That a lamp has no pairing
or encryption is a normal finding. A way to work out a key, get past pairing, or control lamps someone else owns is a
security problem.

## Hygiene
No secrets, real Bluetooth addresses (use `BE:28:4A:00:00:00` style), hostnames, IPs or personal data in
commits. No decompiled vendor code. American spelling.

## License
GPL-3.0-or-later; `examples/` and `templates/` are MIT. New code files start with a license tag and a copyright line.
Never remove or change someone's copyright line. After a merge or a new file run
`python3 scripts/license_headers.py --write` (rules: the script and `CREDITS.md`).

## Branches
Work starts from `beta` and goes into `beta` by pull request; `main` has releases only (`CONTRIBUTING.md`). Never change the
version by hand: `scripts/set_version.py`. Never start the Release workflow or make a tag without the human's explicit yes.

## Changelog
Every change that reaches `beta` adds a line under **Unreleased** in `CHANGELOG.md` (add that section if it is missing) (what changed and why it
matters to a user or contributor, with numbers where there are any). PR descriptions say the same.
