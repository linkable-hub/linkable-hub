# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""A made-up home with new lamps and no network: each bridge runs firmware without a mesh key, and says so in its key ring sensor."""
import copy
import json
import pathlib
import sys

NORTH, SOUTH = "dev-north", "dev-south"
EMPTY = "active=0 keys=0 lights=00000000"


def says_name(raw, device, name, entity_id=None, **more):
    """The bridge gets the sensor with its name in ESPHome. name None: Home Assistant has no state of it yet."""
    entity_id = entity_id or f"sensor.{device.replace('-', '_')}_node"
    raw["entities"].append({"entity_id": entity_id, "original_name": "LinkaBLE node name", "name": None, "device_id": device, "area_id": None, "platform": "esphome", "disabled_by": None,
                            "unique_id": "made-up-" + entity_id, **more})
    if name is not None:
        raw["states"].append({"entity_id": entity_id, "state": name, "attributes": {}, "last_changed": "2026-12-01T12:00:00+00:00", "last_updated": "2026-12-01T12:00:00+00:00"})
    return entity_id


def new_home(raw, bridges=(NORTH,), slots=True, lights=(), says=True):
    """slots: the bridges have lamp slots, so that a new lamp needs no flash. says: they say their own name, as newer firmware does. lights: (bridge, entity, name, number) in the bridge's configuration, a tuple of numbers for a group."""
    raw = copy.deepcopy(raw)
    at = "2026-12-01T12:00:00+00:00"
    raw["settings"], raw["events"], raw["script_services"] = {"numbers": {}, "kinds": {}}, [], {}
    raw["devices"] = [d for d in raw["devices"] if d["id"] in bridges]
    raw["entities"], raw["states"] = [], []

    def entity(device, entity_id, name, state, **attributes):
        raw["entities"].append({"entity_id": entity_id, "original_name": name, "name": None, "device_id": device, "area_id": None, "platform": "esphome", "disabled_by": None,
                                "unique_id": "made-up-" + entity_id.replace(".", "-")})
        raw["states"].append({"entity_id": entity_id, "state": state, "attributes": attributes, "last_changed": at, "last_updated": at, "last_reported": at})
    services = [s for s in raw["esphome_services"] if "_link" not in s or "link_stats" in s]
    raw["esphome_services"] = {s: {} for s in services if any(s.startswith(f"ble_bridge_{b[4:]}_") for b in bridges)}
    for bridge in bridges:
        side = bridge[4:]
        entity(bridge, f"sensor.{side}_pairing", "FastCon pairing", "off|")
        entity(bridge, f"sensor.{side}_ring", "FastCon key ring", EMPTY)
        entity(bridge, f"sensor.{side}_offers", "FastCon pairing offers", "ask|")
        more = ["get_keys", "pairing_mode", "offer_accept", "offer_ignore", *(("slot_pair", "slot_list", "slot_add", "slot_remove") if slots else ())]
        raw["esphome_services"].update({f"ble_bridge_{side}_fastcon_{a}": {} for a in more})
        raw["esphome_services"][f"ble_bridge_{side}_fastcon_pairing_mode"] = {"fields": {"mode": {}, "seconds": {}}}
        if slots:
            entity(bridge, f"sensor.{side}_slots", "FastCon lamp slots", "0/20")
        if says:
            says_name(raw, bridge, f"ble-bridge-{side}")
    for bridge, light, name, number in lights:
        entity(bridge, light, name, "on", supported_color_modes=["rgb", "white"], brightness=200, color_mode="white")
        numbers = number if isinstance(number, tuple) else (number,)
        raw["events"].append({"type": "esphome.fastcon_light_entity", "ago_s": 60, "data": {"device_id": bridge, "name": name, "object_id": light.partition(".")[2],
                                                                                           "group": str(len(numbers) > 1).lower(), "light_ids": ",".join(map(str, numbers))}})
    return raw


if __name__ == "__main__":       # writes it as a file, for a look: python3 new_home.py > /some/where.json
    json.dump(new_home(json.loads((pathlib.Path(__file__).parent / "fixture.json").read_text(encoding="utf-8")), (NORTH, SOUTH)), sys.stdout)
