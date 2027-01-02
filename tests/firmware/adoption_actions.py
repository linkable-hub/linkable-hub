# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""For scripts/check_adoption.sh: adoption_actions.py <packages> <folder> writes the actions and the select of the FastCon packages as they
are there, with a stand-in for the components, which need Bluetooth. It logs "DID <action>" for what would have been done."""
import pathlib
import re
import sys

packages, folder = map(pathlib.Path, sys.argv[1:])
# These only read, or end something. fastcon_get_keys is checked by itself.
OPEN = {"fastcon_slot_list", "fastcon_stop_pairing", "fastcon_clear_pairing", "fastcon_verify_key", "fastcon_verify_key_delay"}
methods = set()


def stand_in(text, name):
    methods.update(re.findall(r"id\(fastcon_\w+\)\.(\w+)", text))
    return re.sub(r"id\(fastcon_(?:controller|lamp_slots|pairing_mode)\)", f'StandIn{{"{name}"}}', text)


actions, names = "", []
for package in ("fastcon_without_key", "fastcon_lamp_slots", "fastcon_pairing_mode"):
    text = (packages / f"{package}.yaml").read_text()
    for block, name in re.findall(r"^(  - action: (\w+)\n(?:(?!  - action:|\S).*\n?)*)", text, re.M):
        if re.search("key|kvno|slot|pair|offer", name) and name not in OPEN:
            actions += stand_in(block, name)
            names.append(name)
select = re.search(r"^select:\n(?:(?!\S)(?:.*)\n|- .*\n)*", text, re.M)[0]
assert {"fastcon_get_keys", "fastcon_set_key", "fastcon_pair_device", "fastcon_slot_remove", "fastcon_offer_accept"} <= set(names), names
assert "set_action" in select
(folder / "actions.yaml").write_text("api:\n  actions:\n" + actions + "\n" + stand_in(select, "select"))
methods.discard("keys_told")
(folder / "stand_in.h").write_text("""#pragma once
#include <string>
#include <vector>
#include "esphome/core/log.h"
struct Told { uint8_t number; bool active; std::string key; std::vector<uint8_t> lamps; };
struct StandIn {
  const char *action;
  std::vector<Told> keys_told() { return {{1, true, "1a2b3c4d", {1, 2}}}; }
""" + "".join(f'  template<typename... A> void {m}(const A &...) {{ ESP_LOGI("stand_in", "DID %s", this->action); }}\n' for m in sorted(methods)) + "};\n")
