# Contributing

Thanks for helping. New lamp types and verified device reports are the most useful contributions.

- Your lamp isn't supported: start with [docs/ADD_YOUR_LAMP.md](docs/ADD_YOUR_LAMP.md), alone or with an AI agent. Send what
  you find with the "Protocol findings" issue form or a pull request.
- Add a protocol: [docs/ADDING_A_PROTOCOL.md](docs/ADDING_A_PROTOCOL.md) (start from `templates/protocol/`).
- Figure out an unknown lamp: [docs/REVERSE_ENGINEERING.md](docs/REVERSE_ENGINEERING.md).
- Report a model that works or fails: use the "Compatibility report" issue form (3 reports from different people and no open
  does-not-work report verify a product), or the "New device" form for an unknown board. Adding a self-test
  report makes yours easier to check: [docs/SELF_TEST.md](docs/SELF_TEST.md).
- Test a new version on your lamps: [docs/TESTING_ON_LAMPS.md](docs/TESTING_ON_LAMPS.md). How to get the beta: [docs/BETA.md](docs/BETA.md).
- **Open pull requests against `beta`,** not `main`.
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

## Branches and versions

- **`main`** has released versions only, each with a tag such as `v0.1.0`. This starts with 0.2.0: until then `main` also has the lamp effects,
  which came after 0.1.0 and are off unless you turn them on. A 0.1.1 would include them.
- **`beta`** has the work for the next version. Its tags look like `v0.2.0-beta.1`.
- **Your work** goes on a branch of its own that starts from `beta`, and into `beta` by pull request. Add a line under **Unreleased** in
  `CHANGELOG.md`.
- **Urgent fixes** for the released version may go to `main`. A maintainer adds the label `urgent-fix`; afterwards the fix is merged back into `beta`.

The maintainers are [@tofuweasel](https://github.com/tofuweasel), [@Zoft123](https://github.com/Zoft123) and
[@MajorMaxdom](https://github.com/MajorMaxdom). The tests have to pass for every pull request.

- **Into `beta`:** maintainers may merge their own pull requests. Ask for a review when you want a second look. Everyone else's pull requests
  are merged by a maintainer.
- **Into `main`:** a maintainer who didn't write it has to approve. This goes for urgent fixes too.

**A breaking change** is one after which an existing setup stops building or acts differently. Tick the box in the pull request, and
describe it in the changelog under the heading `### Breaking changes`, with what people have to do.

## Releases

A release is a pull request from `beta` to `main`, plus a tag. It needs two of the three maintainers. If it has breaking changes, one of the two is
tofuweasel. For maintainers:

**A beta**
1. `git fetch --tags`, then a pull request to `beta` with the result of `python3 scripts/set_version.py 0.2.0-beta.1`.
   Say in `addon/CHANGELOG.md` what is new for people who use the app, in a few plain lines: Home Assistant shows it with the update.
   Until that entry is there, `set_version.py` and the tests complain. The same goes for a release and an urgent fix.
2. When the tests on `beta` have passed: Actions, **Release**, Run workflow, branch `beta`, version `0.2.0-beta.1`. It makes the tag and a
   draft. Read the draft and publish it.

**A release**
1. `git fetch --tags`, then a pull request to `beta` with `python3 scripts/set_version.py 0.2.0`. This also turns the changelog's Unreleased entries into the section 0.2.0.
2. Pull request from `beta` to `main`. Use "Create a merge commit".
3. When the tests on `main` have passed: Actions, **Release**, Run workflow, branch `main`, version `0.2.0`. A second maintainer approves it there. Then read the
   draft and publish it.
4. Merge `main` back into `beta`, and start the next beta when there is something to test.

**An urgent fix**
1. `git fetch --tags`, then a pull request to `main` with the fix, its changelog line and `python3 scripts/set_version.py 0.1.1`, with the label `urgent-fix`.
2. Release it like step 3 above.
3. Merge `main` back into `beta`.

**Does everybody have to flash again?** The add-on says that newer firmware is available only if a bridge is older than `FIRMWARE_SINCE` in
`addon/lampui/__init__.py`. `set_version.py` sets that to the first version with the same firmware, or to the new version if something in
`components/` or `packages/` (other than texts and `version.h`) changed. It compares with the tags. If the firmware changes again before the
tag, run it once more with the same version. The check on every pull request tells you, and the Release workflow refuses a wrong value.

**Merging `main` back into `beta`:** on a new branch from `beta` run `python3 scripts/set_version.py --merge-main origin/main`, look at the result,
commit, and open a pull request to `beta`. Use "Create a merge commit". The script keeps beta's version and name, so they don't conflict.
