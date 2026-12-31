# Adding a protocol

Replace `<name>` with a short lowercase name for the lamp family (for example `elk_bledom`).

1. **Research.** Follow [REVERSE_ENGINEERING.md](REVERSE_ENGINEERING.md). Write what you learned to
   `docs/protocols/<name>.md` (start from [the findings template](../templates/lamp-findings.md)) and add a row to
   [protocols/README.md](protocols/README.md), marking each fact verified / seen in app traffic / unverified.
2. **Copy the template.** `cp -r templates/protocol components/<name>`, then follow the
   rename steps in its README, and replace every `TEMPLATE` marker (search for it). Every new code or script file starts
   with two lines: a license tag and a copyright line with your name. The template itself is MIT; for the copy, run
   `python3 scripts/license_headers.py --write`, which sets the tag to GPL-3.0-or-later like the rest of the project.
   CI checks this.
3. **Frames as a pure header.** Put every byte-level builder in `<name>_frames.h` with no ESPHome
   includes, with host tests in `tests/<name>/<name>_frames_test.cpp`. The template brings the first test and a
   `run.sh` that compiles and runs it. `tests/run.sh` picks it up automatically.
4. **Controller.** `<name>.h/.cpp` owns the BLE connection: connect on demand, write, disconnect after an
   idle timeout. Never broadcast to all devices; address one lamp at a time.
5. **Light platform.** `light.py` (+ C++ light class) exposes the lamp as an ESPHome light. Only
   advertise features you verified.
6. **Package.** Add `packages/<name>.yaml` (external_components entry, controller, API actions).
7. **Registry.** Add the board, how to identify it and the products it is sold as to `devices/registry.yaml`, run `scripts/registry_table.py --write`.
8. **Template check.** `scripts/check_template.sh` shows the template still wires up.
9. **Example.** Add `examples/<name>-basic.yaml`; CI runs `esphome config` on every example.
10. **Verify.** `tests/run.sh`, `esphome config` on the example, and a compile. Flash and test only
   lamps you own, and say in the PR what was tested on hardware.
