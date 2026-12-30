# Contributing

Thanks for helping. New lamp types and verified device reports are the most useful contributions.

- Your lamp isn't supported: start with [docs/ADD_YOUR_LAMP.md](docs/ADD_YOUR_LAMP.md), alone or with an AI agent. Send what
  you find with the "Protocol findings" issue form or a pull request.
- Add a protocol: [docs/ADDING_A_PROTOCOL.md](docs/ADDING_A_PROTOCOL.md) (start from `templates/protocol/`).
- Figure out an unknown lamp: [docs/REVERSE_ENGINEERING.md](docs/REVERSE_ENGINEERING.md).
- Report a model that works or fails: use the "Compatibility report" issue form (3 reports from different people and no open
  does-not-work report verify a product), or the "New device" form for an unknown board. Adding a self-test
  report makes yours easier to check: [docs/SELF_TEST.md](docs/SELF_TEST.md).
- Test a new version on your lamps: [docs/TESTING_ON_LAMPS.md](docs/TESTING_ON_LAMPS.md).
- Using an AI coding agent? Point it at [CLAUDE.md](CLAUDE.md).

Security problems are reported privately through GitHub private vulnerability reporting, never in
public issues.

By opening a PR you confirm that you have the right to submit the work and that you license it under
[GPL-3.0-or-later](LICENSE), the license of this project (`examples/` and `templates/`: [MIT](LICENSES/MIT.txt)). You keep
your copyright: add your name to the header of files you write or change a lot. If you bring code from another project, say
where it is from and keep its notices.

Before opening a PR run `tests/run.sh`; it includes `scripts/check_secrets.py`, which refuses real Bluetooth
addresses, private IPs, local paths, personal emails and literal keys in YAML (CI also runs it over the whole history,
plus gitleaks). CI also runs these, and you can too: `scripts/sanitize_tests.sh` (the C++ tests with memory checks) and,
if you have ESPHome installed, `scripts/check_configs.sh` and `scripts/check_template.sh`. Say in the PR what you tested on real hardware; docs and the
registry claim only what was verified. Never commit `secrets.yaml`, real Bluetooth addresses or
personal data.
