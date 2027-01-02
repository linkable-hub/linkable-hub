#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Checks the images in a folder and writes what belongs to them: manifest.json for the install page, <image>.json for the
update of a bridge, and SHA256SUMS. Used by scripts/build_firmware.sh: firmware_manifest.py <folder> <version>"""
import hashlib
import json
import pathlib
import sys

# Image: chip name, where the bootloader is, chip number in the image header, and how the board is plugged in
# (cdc: straight to the chip, uart: through a serial chip, None: either). ESP Web Tools picks the match.
IMAGES = {
    "esp32": ("ESP32", 0x1000, 0, None),
    "esp32s3": ("ESP32-S3", 0, 9, "cdc"),
    "esp32s3-uart": ("ESP32-S3", 0, 9, "uart"),
    "esp32c3": ("ESP32-C3", 0, 5, "cdc"),
    "esp32c3-uart": ("ESP32-C3", 0, 5, "uart"),
}
# ESPHome's layout for 4 MB. It can't change over Wi-Fi, and a bridge taken over into ESPHome has to have the same one, or
# its key and lamps are gone. If this fails after an update of ESPHome: don't publish, find out first.
LAYOUT = {"app0": (0x10000, 0x1C0000), "app1": (0x1D0000, 0x1C0000), "nvs": (0x390000, 0x70000)}
ROOM = 64 * 1024   # an image must leave this much free for what comes later


def partitions(image):
    out = {}
    for at in range(0x8000, 0x9000, 32):
        entry = image[at:at + 32]
        if entry[:2] != b"\xaa\x50":
            break
        out[entry[12:28].rstrip(b"\0").decode()] = (int.from_bytes(entry[4:8], "little"), int.from_bytes(entry[8:12], "little"))
    return out


def problems(name, factory, ota):
    _, start, chip, _ = IMAGES[name]
    if len(factory) < 0x10000 or factory[start] != 0xE9:
        return ["not a factory image"]
    out = []
    if int.from_bytes(factory[start + 12:start + 14], "little") != chip:
        out.append("the factory image is for another chip")
    if ota[:1] != b"\xe9" or int.from_bytes(ota[12:14], "little") != chip:
        out.append("the OTA image is for another chip")
    table = partitions(factory)
    out += [f"{part} is not at its place" for part, place in LAYOUT.items() if table.get(part) != place]
    if len(factory) > LAYOUT["nvs"][0]:
        out.append("the factory image covers the stored settings")
    if factory[LAYOUT["app0"][0]:][:len(ota)] != ota:
        out.append("the two images are not the same firmware")
    if len(ota) > LAYOUT["app0"][1] - ROOM:
        out.append(f"only {LAYOUT['app0'][1] - len(ota)} bytes are left for later updates")
    return out


def install_build(name):
    chip, _, _, serial = IMAGES[name]
    out = {"chipFamily": chip, "parts": [{"path": f"{name}.factory.bin", "offset": 0}]}
    return out if serial is None else {**out, "serialType": serial}


def main(folder, version):
    names = [n for n in IMAGES if (folder / f"{n}.factory.bin").exists()]
    bad = [] if names else ["no images"]
    for n in names:
        ota = folder / f"{n}.ota.bin"
        bad += [f"{n}: {p}" for p in (problems(n, (folder / f"{n}.factory.bin").read_bytes(), ota.read_bytes())
                                      if ota.exists() else ["no OTA image"])]
    if bad:
        sys.exit("\n".join(bad))
    files = []

    def write(name, content):
        (folder / name).write_text(json.dumps(content, indent=2) + "\n")
        files.append(name)

    write("manifest.json", {
        "name": "LinkaBLE Hub", "version": version, "home_assistant_domain": "esphome",
        "new_install_prompt_erase": True,   # erasing also deletes the lamps' key
        "new_install_improv_wait_time": 20, "builds": [install_build(n) for n in names]})
    for n in names:
        ota = (folder / f"{n}.ota.bin").read_bytes()
        write(f"{n}.json", {"name": "LinkaBLE Hub", "version": version, "builds": [{"chipFamily": IMAGES[n][0], "ota": {
            "path": f"{n}.ota.bin", "md5": hashlib.md5(ota).hexdigest(),
            "release_url": f"https://github.com/linkable-hub/linkable-hub/releases/tag/v{version}"}}]})
        files += [f"{n}.factory.bin", f"{n}.ota.bin"]
        print(f"{n}: {len(ota)} bytes, {LAYOUT['app0'][1] - len(ota)} free for later updates")
    (folder / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((folder / f).read_bytes()).hexdigest()}  {f}\n" for f in sorted(files)))


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]), sys.argv[2])
