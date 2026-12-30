---
name: test-on-lamps
description: Test a LinkaBLE Hub version on the user's own BRMesh / FastCon or MELK lamps and write a report ready to paste. Use when someone says "test this version on my lamps", "does this firmware work with my lamp", "compare one bridge with two", or wants to report a hardware test.
---

# Test on real lamps

Follow [docs/TESTING_ON_LAMPS.md](../../../docs/TESTING_ON_LAMPS.md) from step 1. It has every command. In short:

1. **Ask first:** what they have (one bridge, a spare, two linked, webcam, sniffer), which lamps, which hours, and whether anyone
   there is sensitive to flashing light. Offer only the tests that fit.
2. **Save a way back** before any update: the running firmware file and the config.
3. **Get a yes** before each flash, before restarts, and before lamps change. Then run `scripts/lamp_test.py`, first with
   `--check`. The `--ok-...` options mean "the person said yes to this, now"; never set them on your own.
4. **Ask what they saw,** and write it into the report in their words. The bridge can't see light.
5. **Show the report** and let them post it. Never post it yourself.

Never: all lamps at once, pairing, reset, keys, timers or other stored settings; guessing a missing result; opening the token
file or `secrets.yaml`. If the bridge doesn't come back after a restart, stop.
