#!/bin/bash
# Host tests for the fastcon protocol (stubbed ESPHome/BLE headers in stub/): the command queue, the scheduler, light
# state encoding, pairing, lamp list, SDK commands, key ring, pairing watch, query retries, radio/listen
# priority, lamp heartbeats ("interview"), the echo watch, link statistics (forward flag, per-light stats), scan
# sharing with the MELK scan ("scanshare") and the delivery manager (delivery: read-back, resends, relay escalation;
# delivery_diff proves that with the option off every advertised byte is what 2e2dced sent), message numbers across restarts (sequence) and group lights. Each
# test binary is built and run one at a time (controller objects are compiled once and shared) under a memory cap; binaries go to ~/.cache (never /tmp) and are removed
# at the end.
set -e
here=$(cd "$(dirname "$0")" && pwd); SRC="$here/../../components/fastcon"
mkdir -p "${HOME}/.cache"
OUT=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$OUT"' EXIT
export TMPDIR="$OUT"  # g++ temporaries too
FLAGS="-std=gnu++17 -Wall -Wextra -Wno-unused-parameter -I$here/stub -I$SRC $EXTRA_FLAGS"
LIB="$SRC/fastcon_controller.cpp $SRC/fastcon_lamps.cpp $SRC/fastcon_pairing.cpp $SRC/protocol.cpp $SRC/utils.cpp
     $SRC/fastcon_commands.cpp $SRC/fastcon_sdk.cpp $SRC/fastcon_keys.cpp $SRC/fastcon_watch.cpp $SRC/fastcon_retry.cpp $SRC/fastcon_radio.cpp
     $SRC/fastcon_heartbeat.cpp $SRC/fastcon_echo.cpp $SRC/fastcon_linkstats.cpp $SRC/fastcon_delivery.cpp $SRC/fastcon_light_delivery.cpp
     $SRC/fastcon_queue.cpp $SRC/fastcon_scan.cpp $SRC/fastcon_diag.cpp $SRC/fastcon_timers.cpp $SRC/fastcon_report.cpp $SRC/fastcon_startup.cpp
     $SRC/fastcon_pairing_mode.cpp $SRC/fastcon_send_from.cpp"
# The controller sources are compiled once per set of extra flags and the objects reused by every test (building
# them into each test binary took ~18 min per run). Objects are keyed by the flags, so a test built with
# e.g. -DFASTCON_LISTEN_LOG never links objects compiled without it.
lib_objs() {  # extra-flags -> prints the object files
  local fl=$1 key d src obj
  key=$(printf '%s' "$fl" | sha256sum | cut -c1-12); d="$OUT/lib-$key"
  if [ ! -d "$d" ]; then
    mkdir "$d.tmp"
    for src in $LIB; do
      obj="$d.tmp/$(basename "$src" .cpp).o"
      (ulimit -v 16000000; g++ $FLAGS $fl -c "$src" -o "$obj") >&2 || { rm -rf "$d.tmp"; return 1; }  # set -e is off in $(...)
    done
    mv "$d.tmp" "$d"
  fi
  for src in $LIB; do printf '%s ' "$d/$(basename "$src" .cpp).o"; done
}
build_run() {  # name extra-flags extra-sources...
  local t=$1 fl=$2 objs; shift 2
  objs=$(lib_objs "$fl") || return 1
  (ulimit -v 16000000; g++ $FLAGS $fl "$here/${t}_test.cpp" "$@" $objs -o "$OUT/$t" && timeout -k 5 300 "$OUT/$t")
}
for t in scheduler pairing light lamps commands keys watch retry radio interview echo linkstats scanshare delivery delivery_diff cancel reliability sequence pairing_mode; do
  extra=""
  case "$t" in light|reliability) extra="$SRC/fastcon_light.cpp";; esac
  echo "-- $t"
  build_run "$t" "" $extra
done
# state_from_replies: reply decoder (fastcon_state.h) and the light publishing a lamp's reported state.
echo "-- state"
build_run state "" "$SRC/fastcon_light.cpp"
# Group lights: one command for several lamps, and the entities that agree with it.
echo "-- group_light"
build_run group_light "" "$SRC/fastcon_light.cpp" "$SRC/fastcon_group_light.cpp"
echo "-- group_light, with light shows"
build_run group_light "-DUSE_LIGHT_SHOWS" "$SRC/fastcon_light.cpp" "$SRC/fastcon_group_light.cpp" "$SRC/fastcon_show.cpp"
# Lamp reports and this bridge's own readback.
echo "-- lamp_report"
build_run lamp_report "" "$SRC/fastcon_light.cpp" "$SRC/fastcon_group_light.cpp"
# Confirmed commands of a single lamp's light entity (delivery:).
echo "-- light_delivery"
build_run light_delivery "" "$SRC/fastcon_light.cpp"
# After a start: the lamps are asked what they show (ask_after_start).
echo "-- startup"
build_run startup "-DUSE_OTA_STATE_LISTENER" "$SRC/fastcon_light.cpp"
# Little free memory right after a start: fixed tables, and events that wait for room without getting lost.
echo "-- memory"
build_run memory "" "$SRC/fastcon_light.cpp"
# Confirmed commands, the questions after a start and automatic pairing at the same time.
echo "-- everything"
build_run everything "" "$SRC/fastcon_light.cpp"
# Lamp effects in the light's effect list: started once, ended by a color, never mixed with the light's own commands.
echo "-- effect"
build_run effect "" "$SRC/fastcon_light.cpp"
# Lamp slots: lamps added while the bridge runs (list in flash, identity in Home Assistant, actions, pairing).
echo "-- lamp_slots"
build_run lamp_slots "-DUSE_FASTCON_LAMP_SLOTS -DUSE_DEVICES -DUSE_OTA_STATE_LISTENER -DUSE_LIGHT_SHOWS" "$SRC/fastcon_light.cpp" "$SRC/fastcon_lamp_slots.cpp" "$SRC/fastcon_show.cpp"
# No mesh key yet: nothing is sent, and the first key makes it a normal bridge.
echo "-- no_key"
build_run no_key "-DUSE_FASTCON_LAMP_SLOTS -DUSE_DEVICES -DUSE_OTA_STATE_LISTENER -DUSE_LIGHT_SHOWS" "$SRC/fastcon_light.cpp" "$SRC/fastcon_group_light.cpp" "$SRC/fastcon_lamp_slots.cpp" "$SRC/fastcon_show.cpp"
# The command queue alone (no controller).
echo "-- queue"
(ulimit -v 16000000; g++ $FLAGS "$here/queue_test.cpp" "$SRC/fastcon_queue.cpp" -o "$OUT/queue" && timeout -k 5 60 "$OUT/queue")
# Pure header (no controller): device type ID -> light class.
echo "-- types"
(ulimit -v 16000000; g++ $FLAGS "$here/types_test.cpp" -o "$OUT/types" && timeout -k 5 60 "$OUT/types")
# Pure header: the lamp clock bytes and when the bridge sets the clocks.
echo "-- clock"
build_run clock ""
# Timers stored in the lamps: list layout, and read, change, write, read back against a simulated lamp.
echo "-- timers"
build_run timers ""
# The frames of the add-on's Python (addon/lampui/bluetooth) are the ones made here: both sides are held to one file.
echo "-- python"
build_run python "" > "$OUT/vectors.txt"
diff <(grep -E '^(light|question|state|reply) ' "$OUT/vectors.txt") "$here/../addon/fastcon_vectors.txt"
# The mesh key in YAML (Python).
echo "-- mesh_key"
python3 "$here/mesh_key_test.py"
# The LISTEN diagnostic log exists only in builds with FASTCON_LISTEN_LOG: check its output there too.
echo "-- listenlog"
build_run listenlog "-DFASTCON_LISTEN_LOG"
echo "fastcon host tests passed"
