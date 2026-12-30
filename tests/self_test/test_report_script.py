# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Tests for scripts/self_test_report.py: block extraction from ESPHome log copies, the CRC check (same value as the
firmware's, see core_test.cpp's sample), and the privacy checks. run.sh also feeds it the reports the FastCon host test
generated, so the C++ and Python checks are compared on real output."""
import contextlib
import io
import re
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import self_test_report as st  # noqa: E402

# Printed by tests/self_test/core_test.cpp (the firmware's report builder).
SAMPLE = """---- LinkaBLE Hub self-test v1 ----
format: 1
firmware: v0.3.1-12-gabcdef0
esphome: 2026.10.1
chip: esp32s3 rev 0.2 cores 2
protocol: fastcon
lamp: light_id=5 kind=color kind_from=default
readback: status_query
step 1 on: sent=yes result=confirmed attempts=1 replies=2 ms=812
step 2 red: sent=yes result=confirmed attempts=1 replies=2 ms=812
step 3 green: sent=yes result=confirmed attempts=1 replies=2 ms=812
step 4 blue: sent=yes result=mismatch attempts=1 replies=2 ms=812
step 5 dim25: sent=yes result=confirmed attempts=1 replies=2 ms=812
step 6 bright100: sent=yes result=confirmed attempts=1 replies=2 ms=812
step 7 off: sent=yes result=confirmed attempts=1 replies=2 ms=812
restore: sent=yes result=confirmed from=reply
outcome: complete elapsed_ms=23456
summary: steps=7 confirmed=6 mismatch=1 no_reply=0 unconfirmed=0 sent=0 not_sent=0 skipped=0 interrupted=0
check: crc32=ceeacdf6
---- end ----
"""


def logged(text, stamp=True):
    """The block as `esphome logs` prints it: time, level, tag and line, with color codes."""
    out = []
    for i, line in enumerate(text.splitlines()):
        pre = f"[12:00:{i % 60:02d}]" if stamp else ""
        out.append(f"\x1b[0;32m{pre}[I][bridge_self_test:210]: {line}\x1b[0m")
    return "Some other line\n" + "\n".join(out) + "\n[12:01:00][I][fastcon.controller:99]: unrelated\n"


def run(text):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, dir=Path.home() / ".cache") as f:
        f.write(text)
        name = f.name
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = st.main(["x", name])
    finally:
        Path(name).unlink()
    return code, buf.getvalue()


def resign(text):
    """The block with a fresh, matching check line, as a bridge would print it."""
    lines = text.splitlines()
    body = lines[1:-2]
    crc = zlib.crc32("".join(line + "\n" for line in body).encode())
    return "\n".join([lines[0], *body, f"check: crc32={crc:08x}", lines[-1]]) + "\n"


class ReportScriptTests(unittest.TestCase):
    def test_nothing_sent_is_not_ok(self):
        for sent, result in (("no", "not_sent"), ("no", "skipped"), ("unknown", "interrupted")):
            text = resign(re.sub(r"(?m)^(step .*?: )sent=yes result=\w+", rf"\1sent={sent} result={result}", SAMPLE))
            code, out = run(text)
            self.assertEqual(code, 1, out)
            self.assertIn("no step was sent to the lamp", out)
            self.assertNotIn("registry report field", out)
            self.assertNotIn("changed or cut", out)

    def test_some_steps_not_sent_is_noted(self):
        text = resign(SAMPLE.replace("step 2 red: sent=yes result=confirmed", "step 2 red: sent=no result=not_sent"))
        code, out = run(text)
        self.assertEqual(code, 0, out)
        self.assertIn("only 6 of 7 steps were sent", out)
        white = resign(re.sub(r"(?m)^(step [234] .*?: )sent=.*$", r"\1sent=no result=skipped note=not_applicable", SAMPLE))
        for clean in (SAMPLE, white):  # a color step that does not apply to a white lamp is not missing
            code, out = run(clean)
            self.assertEqual(code, 0, out)
            self.assertNotIn("note:", out)

    def test_plain_block_ok(self):
        code, out = run(SAMPLE)
        self.assertEqual(code, 0, out)
        self.assertIn('self_test: "ceeacdf6"', out)
        self.assertIn("protocol fastcon", out)

    def test_log_copy_ok(self):
        for stamp in (True, False):
            code, out = run(logged(SAMPLE, stamp))
            self.assertEqual(code, 0, out)

    def test_edit_detected(self):
        code, out = run(SAMPLE.replace("result=mismatch", "result=confirmed"))
        self.assertEqual(code, 1)
        self.assertIn("was changed or cut", out)

    def test_line_dropped_detected(self):
        code, out = run(SAMPLE.replace("step 3 green: sent=yes result=confirmed attempts=1 replies=2 ms=812\n", ""))
        self.assertEqual(code, 1)

    def test_full_address_flagged(self):
        bad = SAMPLE.replace("lamp: light_id=5", "lamp: mac=BE:28:4A:00:00:01 light_id=5")
        code, out = run(bad)
        self.assertEqual(code, 1)
        self.assertIn("full Bluetooth address", out)
        code, out = run(SAMPLE.replace("lamp: light_id=5", "lamp: mac=be-28-4a-00-00-01 light_id=5"))
        self.assertIn("full Bluetooth address", out)

    def test_bare_address_flagged(self):
        for mac in ("BE284A000001", "be284a000001"):
            code, out = run(SAMPLE.replace("lamp: light_id=5", f"lamp: mac={mac} light_id=5"))
            self.assertEqual(code, 1, out)
            self.assertIn("full Bluetooth address", out)
        # Eight hex digits (a lamp ID, a CRC) are not an address.
        _, out = run(SAMPLE.replace("lamp: light_id=5", "lamp: id=1a2b3c4d light_id=5"))
        self.assertNotIn("Bluetooth address", out)

    def test_firmware_commit_hash_not_an_address(self):
        # git describe's hash can be 12+ hex digits; in the firmware line it is not a Bluetooth address.
        for fw in ("v0.3.1-12-gabcdef012345", "v0.3.1-12-gabcdef0123456789-dirty"):
            code, out = run(SAMPLE.replace("firmware: v0.3.1-12-gabcdef0", f"firmware: {fw}"))
            self.assertIn("was changed or cut", out)  # the CRC no longer matches; that is all
            self.assertNotIn("Bluetooth address", out, fw)
        # A bare address elsewhere in the firmware line is still flagged.
        _, out = run(SAMPLE.replace("firmware: v0.3.1-12-gabcdef0", "firmware: be284a000001"))
        self.assertIn("full Bluetooth address in: firmware", out)

    def test_sent_values(self):
        for v in ("yes", "no", "unknown"):
            _, out = run(SAMPLE.replace("step 2 red: sent=yes", f"step 2 red: sent={v}"))
            self.assertNotIn("sent= must be", out, v)
        _, out = run(SAMPLE.replace("step 2 red: sent=yes", "step 2 red: sent=maybe"))
        self.assertIn("step 2 red: sent= must be yes, no or unknown", out)
        _, out = run(SAMPLE.replace("restore: sent=yes", "restore: result=confirmed sent=yes"))
        self.assertIn("restore: sent= must be", out)

    def test_ip_flagged_but_not_heartbeat_version(self):
        code, out = run(SAMPLE.replace("chip: esp32s3", "chip: 192.0.2.3 esp32s3"))
        self.assertIn("an IP address in: chip", out)
        hb = SAMPLE.replace("readback: status_query", "heartbeat_version: 1.2.3.4.5\nreadback: status_query")
        _, out = run(hb)
        self.assertNotIn("IP address", out)
        hb_ip = SAMPLE.replace("readback: status_query", "heartbeat_version: 192.0.2.10\nreadback: status_query")
        code, out = run(hb_ip)
        self.assertEqual(code, 1, out)
        self.assertIn("an IP address in: heartbeat_version", out)

    def test_oui_is_fine(self):
        _, out = run(SAMPLE.replace("lamp: light_id=5", "lamp: oui=BE:28:4A id=1a2b3c4d"))
        self.assertNotIn("Bluetooth address", out)

    def test_unknown_line_and_bad_line(self):
        _, out = run(SAMPLE.replace("format: 1", "format: 1\nwifi_ssid: home"))
        self.assertIn("unknown line 'wifi_ssid'", out)
        _, out = run(SAMPLE.replace("format: 1", "format: 1\nno separator here"))
        self.assertIn("not a 'key: value' line", out)

    def test_cut_off_and_missing(self):
        code, out = run(SAMPLE.replace("---- end ----\n", ""))
        self.assertEqual(code, 1)
        self.assertIn("no end marker", out)
        code, out = run("nothing here\n")
        self.assertEqual(code, 1)
        self.assertIn("no self-test report block", out)

    def test_two_blocks(self):
        code, out = run(SAMPLE + "\n" + SAMPLE.replace("ms=812", "ms=813", 1))
        self.assertEqual(code, 1)
        self.assertIn("block 1:", out)
        self.assertIn("block 2:", out)


if __name__ == "__main__":
    unittest.main()
