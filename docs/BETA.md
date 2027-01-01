# Try the beta

**The 0.2.0 betas are not on the [releases page](https://github.com/linkable-hub/linkable-hub/releases) yet**, so use `@beta` for the firmware, not
a tag. The add-on doesn't need the releases page.

The beta has the next version's work. It passed the tests, but few people have tried it. Things can break, and options can still change.
The released version stays the better choice for lamps you depend on. What is new is under **Unreleased** in the
[beta's changelog](https://github.com/linkable-hub/linkable-hub/blob/beta/CHANGELOG.md).

You can use the beta firmware, the beta add-on or both. These steps are new and not much tried yet, so tell us if one doesn't work.

## Firmware

1. Keep a copy of your YAML file.
2. Change the end of the `source:` line, add `linkable_firmware` in both places, and flash as usual:

   ```yaml
   external_components:
     - source: github://linkable-hub/linkable-hub@beta
       components: [fastcon, linkable_firmware]
       refresh: 0s   # look for a newer beta at every build

   linkable_firmware:   # tells Home Assistant and the add-on which version this is
   ```

   `@beta` always takes the newest state. To stay on one beta, use its tag, for example `@v0.2.0-beta.2`, once it is on the
   [releases page](https://github.com/linkable-hub/linkable-hub/releases).

**Later updates:** the add-on says when there is newer firmware, and can install the file you built:
[Update a bridge](../addon/DOCS.md#update-a-bridge).

**Back to the release:** put the released version back (for example `@v0.1.0`), remove `refresh: 0s`, `linkable_firmware` in both
places (0.1.0 doesn't have it) and any option that only the beta knows, and flash again. ESPHome names an option it doesn't know.

## Home Assistant add-on

1. In your present add-on, export your networks to a file: **Bridges**, **Networks**, **Export**. The beta is an add-on of its own and starts
   without them. No Export there? Then no network is saved, and you can skip this step and step 4.
2. Press this button. It opens your own Home Assistant, which asks before it adds the beta repository.

   [![Add the beta repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Flinkable-hub%2Flinkable-hub%23beta)

   Or by hand: open the add-on store (newer versions call add-ons apps), then the menu at the top right, then **Repositories**, and add this
   address, with the end:

   ```
   https://github.com/linkable-hub/linkable-hub#beta
   ```
3. A second section appears, **LinkaBLE Hub (beta)**. Stop the normal add-on, then install the one from the beta section and start it.
4. In the beta, import the file from step 1.

Run only one of the two at a time. Your lights in Home Assistant come from the bridges, so they don't change with the add-on.

**Back to the release:** if you paired lamps or changed a key in the beta, export the networks there first and import them
in the normal add-on: the old one doesn't know the new key. Then stop and uninstall the beta, remove the address with `#beta`, and start the normal add-on.

## Tell us

What works is as useful as what doesn't. Use the [issue forms](https://github.com/linkable-hub/linkable-hub/issues/new/choose) and name the version,
such as 0.2.0-beta.1. To test step by step: [Testing on lamps](TESTING_ON_LAMPS.md).

## For maintainers

How to release: [CONTRIBUTING.md](../CONTRIBUTING.md#releases). The release workflow needs these settings on GitHub:

- **Branch rules** for `main` and `beta`: no deleting, no force push, changes only by pull request, and the checks `secrets`, `licenses`,
  `host-tests`, `compile-pr` and `target-branch` have to pass.
- **Only for `main`:** a maintainer who didn't write it has to approve, and it takes merge commits only: with a rebase, `main` and `beta`
  would drift apart.
- **An environment `release`** for the branch `main` only, with the maintainers as required reviewers and "Prevent self-review" on. GitHub waits for one of
  them; together with the person who starts the workflow that makes two. The workflow checks this itself and stops if it isn't so.
- **An environment `beta`** for the branch `beta` only, without reviewers.
- **A deploy key** with write access that is allowed to make `v*` tags. Its private half is the secret `RELEASE_DEPLOY_KEY` in both environments,
  and nowhere else.
- **A label `urgent-fix`** for fixes that go to `main` directly.
