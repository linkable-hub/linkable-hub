# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The made-up home of fixture.json where some lamps have a light at two bridges.

North and South are linked: "Oak 1" (number 1) and the porch (12) are at both. A third bridge, West, has no link: its number 2 may be Oak 2 or a lamp
of another network, and it has a strip without a number that is called like one of North."""
import copy
import json
import pathlib
import sys

from newer import NORTH, SOUTH, entity, newer

WEST = "dev-west"


def twins(raw):
    raw = newer(raw)
    raw["devices"].append({"id": WEST, "name": "BLE Bridge West", "name_by_user": "West bridge", "model": "esp32-c3-devkitm-1",
                           "sw_version": "2026.12.2 (2026-12-01 10:00:00 +0000)", "area_id": None})
    for name in [n for n in raw["esphome_services"] if n.startswith("ble_bridge_south_") and "bridge_link" not in n]:
        raw["esphome_services"][name.replace("_south_", "_west_")] = {}
    for device, light, like, name, number in ((SOUTH, "south_oak_1", "oak_1", "Oak 1 south", "1"), (SOUTH, "south_porch", "porch", "Porch", "12"),
                                              (WEST, "west_oak", "oak_2", "Old oak", "2"), (WEST, "west_strip", "strip", "Shelf strip", None)):
        row = next(r for r in raw["entities"] if r["entity_id"] == f"light.{like}")
        state = next(s for s in raw["states"] if s["entity_id"] == f"light.{like}")
        raw["entities"].append({**row, "entity_id": f"light.{light}", "original_name": name, "device_id": device, "unique_id": f"made-up-light-{light}", "area_id": None})
        raw["states"].append({**copy.deepcopy(state), "entity_id": f"light.{light}", "attributes": {**copy.deepcopy(state["attributes"]), "friendly_name": name}})
        if number:
            raw["events"].append(entity(device, light, number))
    return raw


if __name__ == "__main__":       # writes it as a file, for a look: python3 twin_home.py > /some/where.json
    json.dump(twins(json.loads((pathlib.Path(__file__).parent / "fixture.json").read_text(encoding="utf-8"))), sys.stdout)

__all__ = ["NORTH", "SOUTH", "WEST", "twins"]
