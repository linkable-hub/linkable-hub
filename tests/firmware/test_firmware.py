# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs/install"


def images(chip, start, size=0x20000, nvs=0x390000, ota_chip=None, same=True):
    ota = bytearray(b"\x55" * size)
    ota[0] = 0xE9
    ota[12:14] = (chip if ota_chip is None else ota_chip).to_bytes(2, "little")
    factory = bytearray(b"\xff" * 0x10000) + (ota if same else bytes(size))
    factory[start] = 0xE9
    factory[start + 12:start + 14] = chip.to_bytes(2, "little")
    for i, (name, at, length) in enumerate([("app0", 0x10000, 0x1C0000), ("app1", 0x1D0000, 0x1C0000), ("nvs", nvs, 0x70000)]):
        factory[0x8000 + 32 * i:0x8020 + 32 * i] = (b"\xaa\x50\0\0" + at.to_bytes(4, "little") + length.to_bytes(4, "little")
                                                 + name.encode().ljust(16, b"\0") + bytes(4))
    return bytes(factory), bytes(ota)


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=pathlib.Path.home() / ".cache")
        self.addCleanup(folder.cleanup)
        self.tmp = pathlib.Path(folder.name)

    def manifests(self, folder, version="1.2.3", **made):
        folder = self.tmp / folder
        folder.mkdir(exist_ok=True)
        for name, (factory, ota) in made.items():
            (folder / f"{name.replace('_', '-')}.factory.bin").write_bytes(factory)
            (folder / f"{name.replace('_', '-')}.ota.bin").write_bytes(ota)
        return subprocess.run([sys.executable, "-I", "-B", ROOT / "scripts/firmware_manifest.py", folder, version], capture_output=True, text=True)

    def site(self, *args):
        return subprocess.run([ROOT / "scripts/install_site.sh", self.tmp / "site", *args], capture_output=True, text=True)


class Manifest(Case):
    def test_good(self):
        made = images(9, 0)
        done = self.manifests("a", esp32=images(0, 0x1000), esp32s3=made, esp32s3_uart=made)
        self.assertEqual(done.returncode, 0, done.stderr)
        install = json.loads((self.tmp / "a/manifest.json").read_text())
        self.assertEqual(install["version"], "1.2.3")
        self.assertTrue(install["new_install_prompt_erase"])
        self.assertEqual([(b["chipFamily"], b.get("serialType"), b["parts"]) for b in install["builds"]], [
            ("ESP32", None, [{"path": "esp32.factory.bin", "offset": 0}]),
            ("ESP32-S3", "cdc", [{"path": "esp32s3.factory.bin", "offset": 0}]),
            ("ESP32-S3", "uart", [{"path": "esp32s3-uart.factory.bin", "offset": 0}])])
        update = json.loads((self.tmp / "a/esp32s3-uart.json").read_text())
        self.assertEqual(update["version"], "1.2.3")
        # ESPHome takes the first build of the chip, so there may be only one.
        self.assertEqual([(b["chipFamily"], b["ota"]["path"], b["ota"]["md5"]) for b in update["builds"]],
                         [("ESP32-S3", "esp32s3-uart.ota.bin", hashlib.md5(made[1]).hexdigest())])
        subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=self.tmp / "a", check=True)
        self.assertEqual(len((self.tmp / "a/SHA256SUMS").read_text().splitlines()), 10)

    def test_refused(self):
        for why, name, made in (
                ("factory image is for another chip", "esp32s3", images(5, 0)),
                ("OTA image is for another chip", "esp32s3", images(9, 0, ota_chip=5)),
                ("not a factory image", "esp32", images(0, 0)),
                ("nvs is not at its place", "esp32c3", images(5, 0, nvs=0x9000)),
                ("not the same firmware", "esp32c3", images(5, 0, same=False)),
                ("left for later updates", "esp32c3", images(5, 0, size=0x1B8000)),
                ("covers the stored settings", "esp32c3", images(5, 0, size=0x390000))):
            with self.subTest(why):
                done = self.manifests("b", **{name: made})
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(why, done.stderr)
                self.assertEqual(list((self.tmp / "b").glob("*.json")), [])
                for f in (self.tmp / "b").iterdir():
                    f.unlink()
        self.assertIn("no images", self.manifests("c").stderr)


class Site(Case):
    def test_both_channels(self):
        self.manifests("r", "1.2.3", esp32=images(0, 0x1000))
        self.manifests("b", "1.3.0-beta.1", esp32=images(0, 0x1000), esp32s3=images(9, 0))
        done = self.site(f"release={self.tmp}/r", f"beta={self.tmp}/b")
        self.assertEqual(done.returncode, 0, done.stderr)
        site = self.tmp / "site"
        for channel, version in (("release", "1.2.3"), ("beta", "1.3.0-beta.1")):
            self.assertEqual(json.loads((site / f"firmware/{channel}/manifest.json").read_text())["version"], version)
            subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=site / "firmware" / channel, check=True)
        for f in ("index.html", "page.js", "style.css", "icon.svg", "LICENSE", "esp-web-tools/install-button.js", "esp-web-tools/LICENSE", "esp-web-tools/THIRD_PARTY_NOTICES.txt"):
            self.assertTrue((site / f).is_file(), f)

    def test_only_a_beta(self):
        self.manifests("b", "1.3.0-beta.1", esp32=images(0, 0x1000))
        self.assertEqual(self.site(f"beta={self.tmp}/b").returncode, 0)
        self.assertEqual([p.name for p in (self.tmp / "site/firmware").iterdir()], ["beta"])

    def test_a_changed_image_is_refused(self):
        self.manifests("r", esp32=images(0, 0x1000))
        (self.tmp / "r/esp32.ota.bin").write_bytes(b"\xe9 something else")
        self.assertNotEqual(self.site(f"release={self.tmp}/r").returncode, 0)
        self.assertFalse((self.tmp / "site").exists())

    def test_what_is_not_checked_stays_out(self):
        self.manifests("r", esp32=images(0, 0x1000))
        (self.tmp / "r/extra.bin").write_bytes(b"x")
        self.assertEqual(self.site(f"release={self.tmp}/r").returncode, 0)
        self.assertFalse((self.tmp / "site/firmware/release/extra.bin").exists())


class Source(unittest.TestCase):
    def test_images_and_configs_are_the_same(self):
        names = {p.stem for p in (ROOT / "firmware").glob("esp32*.yaml")}
        script = (ROOT / "scripts/firmware_manifest.py").read_text()
        self.assertEqual(names, set(re.findall(r'^    "(esp32[\w-]*)": \(', script, re.M)))
        self.assertEqual(names, set(re.search(r"^images=\((.*)\)$", (ROOT / "scripts/build_firmware.sh").read_text(), re.M)[1].split()))
        workflow = (ROOT / ".github/workflows/firmware.yml").read_text()
        self.assertEqual(names, set(re.search(r"image: \[(.*)\]", workflow)[1].split(", ")))

    def test_the_serial_port_fits_the_image(self):
        for path in (ROOT / "firmware").glob("esp32*.yaml"):
            uart = path.stem == "esp32" or path.stem.endswith("-uart")
            self.assertIn(f"hardware_uart: {'UART0' if uart else 'USB_SERIAL_JTAG'}\n", path.read_text())

    def test_the_page_knows_the_project(self):
        project = re.search(r"project:\n    name: (\S+)", (ROOT / "firmware/factory.yaml").read_text())[1]
        self.assertIn(f'"{project}"', (PAGE / "page.js").read_text())

    def test_the_page_says_beta(self):
        page, script = (PAGE / "index.html").read_text(), (PAGE / "page.js").read_text()
        for name in ("beta", "help"):
            self.assertIn(f'id="{name}"', page)
            self.assertIn(f'getElementById("{name}")', script)
        self.assertIn('id="beta" hidden', page)
        self.assertIn('version.includes("-beta")', script)

    def test_esp_web_tools_is_unchanged(self):   # check_secrets.py doesn't look into it
        folder = PAGE / "esp-web-tools"
        # Changes only with a new version of ESP Web Tools: README.md there says where the files come from.
        self.assertEqual(hashlib.sha256((folder / "SHA256SUMS").read_bytes()).hexdigest(),
                         "46d91e4186cd690fab640a1c9e9bba6dc22b356ccadf6c2b3b8f65884c3fab7c")
        subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=folder, check=True)
        listed = {line.split()[1] for line in (folder / "SHA256SUMS").read_text().splitlines()}
        self.assertEqual({p.name for p in folder.iterdir()} - {"README.md", "SHA256SUMS", "THIRD_PARTY_NOTICES.txt"}, listed)

    def test_the_page_loads_nothing_from_other_servers(self):
        for name in ("index.html", "page.js", "style.css"):
            text = (PAGE / name).read_text()
            self.assertEqual(re.findall(r"""(?:src=|import |import\(|fetch\(|url\(|@import )["']?(?:https?:)?//[^"')\s]*""", text), [], name)
        self.assertIn("default-src 'self'", (PAGE / "index.html").read_text())


if __name__ == "__main__":
    unittest.main()
