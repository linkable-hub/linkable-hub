# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""A made-up home for the network map: three bridges and 14 lamps, most of them heard by two bridges.

House and garden are linked. The garage has no link. The counts look like those of the firmware (packages/fastcon.yaml, on_link_stats)."""
import json
import random
import sys

HOUSE, GARDEN, GARAGE = "dev-house", "dev-garden", "dev-garage"
BRIDGES = {HOUSE: ("house_bridge", "House bridge"), GARDEN: ("garden_shed_bridge", "Garden shed bridge"), GARAGE: ("garage", "Garage")}
# number: (name, {bridge: (questions, answered, percent of the last ones, signal min/avg/max, minutes since heard, direct, relayed)})
LAMPS = {
    1: ("Front door", {HOUSE: (40, 40, 100, "-58/-51/-47", 1, "8/8", "32/32"), GARDEN: (40, 21, 50, "-92/-86/-81", 9, "0/8", "21/32")}),
    2: ("Living room ceiling", {HOUSE: (38, 37, 100, "-60/-54/-50", 2, "7/8", "30/30")}),
    3: ("Hallway", {HOUSE: (36, 33, 94, "-70/-63/-58", 2, "6/7", "27/29")}),
    4: ("Kitchen counter, left of the window", {HOUSE: (40, 26, 63, "-82/-74/-70", 3, "2/8", "24/32"), GARDEN: (39, 9, 19, "-95/-90/-87", 31, "0/8", "9/31")}),
    5: ("Bedroom", {HOUSE: (30, 28, 94, "-77/-69/-62", 4, "5/6", "23/24")}),
    6: ("Stairs", {HOUSE: (3, 3, 100, "-66/-64/-61", 5, "0/0", "3/3")}),
    7: ("Old oak tree at the end of the path", {HOUSE: (40, 5, 13, "-97/-93/-89", 44, "0/8", "5/32"), GARDEN: (40, 38, 94, "-72/-65/-60", 2, "7/8", "31/32")}),
    8: ("Pond", {GARDEN: (40, 36, 88, "-80/-73/-69", 3, "0/8", "36/36")}),
    9: ("Terrace", {HOUSE: (40, 27, 69, "-84/-77/-72", 3, "3/8", "24/32"), GARDEN: (40, 31, 75, "-81/-75/-70", 2, "4/8", "27/32")}),
    10: ("Fence, gate side", {GARDEN: (40, 15, 38, "-94/-88/-84", 12, "0/8", "15/32")}),
    11: ("Greenhouse", {GARDEN: (24, 0, 0, "-", None, "0/4", "0/20")}),
    12: ("Workbench", {GARAGE: (22, 22, 100, "-55/-49/-45", 6, "4/4", "18/18")}),
    13: ("Driveway", {GARAGE: (22, 14, 63, "-85/-79/-74", 7, "1/4", "13/18")}),
    14: ("Carport", {GARAGE: (0, 0, -1, "-", None, "0/0", "0/0")}),
}


def crowd(count, even, seed):
    """Lamps for home(): so many. even: each bridge has as many as the others. Else nearly all are at the house, and most of them at the garden, too."""
    dice, found = random.Random(seed), {}
    for number in range(1, count + 1):
        near = list(BRIDGES)[number % 3] if even else dice.choices(list(BRIDGES), (75, 15, 10))[0]
        both = near != GARAGE and dice.random() < (.5 if even else .9)
        found[number] = f"Lamp {number}", {bridge: (40, 36 if bridge == near else 22, 90 if bridge == near else 56, "-70/-60/-55" if bridge == near else "-90/-84/-80", 2, "3/8", "30/32")
                                           for bridge in BRIDGES if bridge == near or both and bridge != GARAGE}
    return found


def home(offline=(), pins=(), lamps=None):
    """offline: these bridges. pins: [(bridge, lamp number)]. lamps: others than the 14, as LAMPS has them"""
    now, raw = "2026-12-20T18:00:00+00:00", {"areas": [], "devices": [], "entities": [], "states": [], "events": [], "esphome_services": {}, "script_services": {}}
    raw["settings"] = {"numbers": {}, "kinds": {}, "pins": {f"light.{BRIDGES[b][0]}_{n}": 1_700_000_000_000 for b, n in pins}}

    def add(bridge, entity_id, name, state, **attributes):
        raw["entities"].append({"entity_id": entity_id, "device_id": bridge, "platform": "esphome", "name": None, "original_name": name, "area_id": None, "disabled_by": None,
                                "hidden_by": None, "entity_category": None, "unique_id": f"made-up-{entity_id.replace('.', '-')}"})
        raw["states"].append({"entity_id": entity_id, "state": "unavailable" if bridge in offline else state, "last_changed": now, "last_updated": now, "last_reported": now,
                              "attributes": {"friendly_name": name, **attributes}})
    for bridge, (short, name) in BRIDGES.items():
        raw["devices"].append({"id": bridge, "name": name, "name_by_user": None, "model": "esp32-s3-devkitc-1", "sw_version": "2026.12.2 (2026-12-01 10:00:00 +0000)", "area_id": None})
        linked = {HOUSE: "bridge_link_query", GARDEN: "bridge_link_wifi_pause"}.get(bridge)
        for action in filter(None, ("fastcon_query_state", "fastcon_link_stats", "fastcon_lamp_identify", "fastcon_lamp_info", linked)):
            raw["esphome_services"][f"{short}_{action}"] = {}
        add(bridge, f"sensor.{short}_wifi", "WiFi signal", "-61")
        if linked:
            add(bridge, f"binary_sensor.{short}_link", "Bridge link", "on")
            add(bridge, f"sensor.{short}_link_rssi", "Bridge link RSSI", "-71" if bridge == HOUSE else "-73")
            add(bridge, f"sensor.{short}_link_heard", "Bridge link last heard", "4")
    for number, (name, heard) in (LAMPS if lamps is None else lamps).items():
        for bridge, (asked, answered, rate, rssi, ago, direct, relay) in heard.items():
            light = f"light.{BRIDGES[bridge][0]}_{number}"
            add(bridge, light, name, "on", supported_color_modes=["rgb", "white"], color_mode="white", brightness=200)
            raw["settings"]["numbers"][light] = number
            raw["events"].append({"type": "esphome.fastcon_link_stats", "ago_s": 20, "data": {
                "device_id": bridge, "light_id": str(number), "group": "0", "key": "1", "queries": str(asked), "answered": str(answered), "rate": str(rate), "rssi": rssi,
                "last_heard_ms": "-1" if ago is None else str(ago * 60_000), "direct": direct, "relay": relay,
                "lat_ms": f"{80 + number}/{150 + 10 * number}/{600 + 20 * number}" if answered else "-"}})
    return raw


if __name__ == "__main__":       # writes it as a file, for a look: python3 map_home.py > /some/where.json. "offline": without the garden's bridge
    json.dump(home([GARDEN] if "offline" in sys.argv else (), [(HOUSE, 9)]), sys.stdout)
