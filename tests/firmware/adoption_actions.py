# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""For scripts/check_adoption.sh: adoption_actions.py <packages> <folder> writes the actions and the select of the FastCon packages as they
are there, with a stand-in for the components, which need Bluetooth. It logs "DID <action>" for what would have been done."""
import pathlib
import re
import sys

packages, folder = map(pathlib.Path, sys.argv[1:])
# What anybody in the network may call before Home Assistant has its key. Every other action in packages/fastcon*.yaml must ask
# fastcon::allowed() first. A new action: guard it, or decide that it may be open and add it here.
OPEN = {
    # only read, or end something
    "fastcon_slot_list", "fastcon_stop_pairing", "fastcon_clear_pairing", "fastcon_verify_key", "fastcon_verify_key_delay", "fastcon_echo_probe",
    "fastcon_query_state", "fastcon_query_state_direct", "fastcon_query_state_delay", "fastcon_lamp_report", "fastcon_lamp_info",
    "fastcon_link_stats", "fastcon_link_stats_reset", "fastcon_delivery_status", "fastcon_delivery_cancel", "fastcon_timers_read",
    # light
    "fastcon_lamp_set", "fastcon_lamp_set_direct", "fastcon_lamp_raw", "fastcon_lamp_identify", "fastcon_effect",
    # settings of a lamp or of the bridge link, not keys, lamp slots or pairing
    "fastcon_send_from", "fastcon_timer_set", "fastcon_timer_clear", "fastcon_lamp_config",
}
methods = set()


def stand_in(text, name):
    methods.update(re.findall(r"id\(fastcon_\w+\)\.(\w+)", text))
    return re.sub(r"id\(fastcon_(?:controller|lamp_slots|pairing_mode)\)", f'StandIn{{"{name}"}}', text)


actions, names, seen = "", [], set()
for package in sorted(packages.glob("fastcon*.yaml")):
    text = package.read_text()
    found = set()
    for block, name in re.findall(r"^(  - action: (\w+)\n(?:(?!  - action:|\S).*\n?)*)", text, re.M):
        found.add(name)
        if name not in OPEN:
            actions += stand_in(block, name)
            names.append(name)
    # However it is written: no action may be missed. "light.turn_on" and the like are Home Assistant's.
    written = {n for n in re.findall(r"""^[ -]*["']?(?:action|service)["']?:[ ]*["']?([\w.]+)""", text, re.M) if "." not in n}
    assert written == found, f"{package.name}: write these like the other actions: {sorted(written ^ found)}"
    seen |= found
assert OPEN <= seen, f"no such action any more: {sorted(OPEN - seen)}"
select = re.search(r"^select:\n(?:(?!\S)(?:.*)\n|- .*\n)*", (packages / "fastcon_pairing_mode.yaml").read_text(), re.M)[0]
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
