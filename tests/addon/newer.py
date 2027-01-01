# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""The made-up home of fixture.json with newer bridge firmware: it tells which lamps a light stands for and what it knows of each lamp.
Also a lamp strip that offers effects itself, and a second group whose lamps nobody told."""
import copy
import json
import pathlib
import re
import sys

NORTH, SOUTH = "dev-north", "dev-south"
LIGHTS = {"light.oak_1": "1", "light.oak_2": "2", "light.oak_10": "10", "light.evil": "7", "light.porch": "12", "light.step": "21",
          "light.hedge": "22", "light.all_oaks": "1,2,10"}
NOW = re.search(r'^version: "(.+)"$', (pathlib.Path(__file__).resolve().parents[2] / "addon/config.yaml").read_text(encoding="utf-8"), re.M)[1]


def report(device, lamp, verdict, **more):
    empty = dict.fromkeys(("on", "brightness", "red", "green", "blue", "warm", "cold", "expected_on", "expected_brightness", "expected_red",
                           "expected_green", "expected_blue", "expected_from", "signal", "signal_best", "age_s"), "")
    return {"type": "esphome.fastcon_lamp_report", "ago_s": 5, "data": {
        **empty, "device_id": device, "light_id": str(lamp), "verdict": verdict, "heard_by": "this", "questions": "8", "answers": "6", **more}}


def entity(device, object_id, lights):
    return {"type": "esphome.fastcon_light_entity", "ago_s": 60, "data": {
        "device_id": device, "name": object_id, "object_id": object_id, "group": str("," in lights).lower(), "light_ids": lights}}


def show(device, show_id, name, seconds, until_stopped):
    return {"type": "esphome.light_show", "ago_s": 5, "data": {"device_id": device, "state": "listed", "show": show_id, "name": name, "elapsed_s": "0",
                                                               "length_s": str(seconds), "until_stopped": until_stopped}}


def newer(raw):
    raw = copy.deepcopy(raw)
    del raw["settings"]["numbers"]["light.oak_10"]           # not typed any more: the bridge tells it
    del raw["settings"]["kinds"]["light.all_oaks"]
    for row in raw["entities"]:
        if row["entity_id"] in LIGHTS:
            row["unique_id"] = f"made-up-light-{row['entity_id'].partition('.')[2]}"
    strip = next(r for r in raw["entities"] if r["entity_id"] == "light.oak_1")
    state = next(s for s in raw["states"] if s["entity_id"] == "light.oak_1")
    raw["entities"] += [{**strip, "entity_id": "light.strip", "original_name": "Shelf strip", "unique_id": "made-up-light-strip", "area_id": None},
                        {**strip, "entity_id": "light.drive_group", "original_name": "Drive lights", "unique_id": "x", "area_id": "drive"}]
    raw["settings"]["kinds"]["light.drive_group"] = "group"
    raw["states"] += [
        {**state, "entity_id": "light.strip", "attributes": {
            "friendly_name": "Shelf strip", "supported_color_modes": ["rgb"], "brightness": 180, "color_mode": "rgb", "rgb_color": [255, 120, 0],
            "effect_list": ["None", "Scene: Sunrise", "Scene: Disco", "Scene: Ocean"], "effect": "None"}},
        {**state, "entity_id": "light.drive_group", "attributes": {
            "friendly_name": "Drive lights", "supported_color_modes": ["rgb", "white"], "brightness": 120, "color_mode": "white"}}]
    sensor, value = (next(r for r in rows if r["entity_id"] == "sensor.north_ring") for rows in (raw["entities"], raw["states"]))
    for side, bridge, says in ("north", NORTH, NOW), ("south", SOUTH, "0.1.0"):       # south has older firmware
        raw["entities"].append({**sensor, "entity_id": f"sensor.{side}_firmware", "original_name": "LinkaBLE firmware", "device_id": bridge})
        raw["states"].append({**value, "entity_id": f"sensor.{side}_firmware", "state": says, "attributes": {"friendly_name": "LinkaBLE firmware"}})
    raw["esphome_services"].update({f"ble_bridge_{side}_fastcon_lamp_report": {} for side in ("north", "south")})
    raw["esphome_services"].update({f"ble_bridge_north_light_show_{a}": {} for a in ("start", "stop", "pause", "resume", "list")})
    raw["events"] = [entity(SOUTH if i in ("light.step", "light.hedge") else NORTH, i.partition(".")[2], lights) for i, lights in LIGHTS.items()] + [
        e for e in raw["events"] if e["type"] == "esphome.fastcon_lamp_info"] + [
        show(NORTH, "chase", "Chase", 600, "true"), show(NORTH, "roll_the_dice", "Roll the Dice", 64, "false")] + [
        report(NORTH, 1, "confirmed", on="true", brightness="255", red="255", green="0", blue="0", signal="-52", signal_best="-49", age_s="60"),
        report(SOUTH, 1, "no_answer"),
        report(NORTH, 2, "different", on="true", brightness="191", red="255", green="0", blue="0", signal="-71", signal_best="-66", age_s="120"),
        report(NORTH, 10, "no_answer"),
        report(NORTH, 7, "confirmed", on="true", brightness="128", red="0", green="0", blue="0", warm="255", cold="255", signal="-88", signal_best="-84", heard_by="other", age_s="300"),
        report(NORTH, 12, "no_answer")]
    return raw


if __name__ == "__main__":       # writes it as a file, for a look: python3 newer.py > /some/where.json
    json.dump(newer(json.loads((pathlib.Path(__file__).parent / "fixture.json").read_text(encoding="utf-8"))), sys.stdout)
