#!/bin/bash
# Host tests for the fastcon protocol (stubbed ESPHome/BLE headers in stub/): the command queue, the scheduler, light
# state encoding, pairing, lamp list, SDK commands, key ring, pairing watch, query retries, radio/listen
# priority, lamp heartbeats ("interview"), the echo watch, link statistics (forward flag, per-light stats), scan
# sharing with the MELK scan ("scanshare") and the delivery manager (delivery: read-back, resends, relay escalation;
# delivery_diff proves that with the option off every advertised byte is what 2e2dced sent), message numbers across restarts (sequence) and group lights.
# JOBS tests are built and run at the same time (default: the number of cores, at most 4), each under a memory cap;
# their output is printed in order. Names as arguments run only those tests: tests/fastcon/run.sh startup queue
# Binaries go to ~/.cache (never /tmp) and are removed at the end.
set -e
here=$(cd "$(dirname "$0")" && pwd); SRC="$here/../../components/fastcon"
mkdir -p "${HOME}/.cache"
OUT=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$OUT"' EXIT
export TMPDIR="$OUT"  # g++ temporaries too
# -O1: the long simulations run about four times as fast as without it.
FLAGS="-std=gnu++17 -O1 -Wall -Wextra -Wno-unused-parameter -I$here/stub -I$SRC $EXTRA_FLAGS"
LIB="$SRC/fastcon_controller.cpp $SRC/fastcon_lamps.cpp $SRC/fastcon_pairing.cpp $SRC/protocol.cpp $SRC/utils.cpp
     $SRC/fastcon_commands.cpp $SRC/fastcon_sdk.cpp $SRC/fastcon_keys.cpp $SRC/fastcon_watch.cpp $SRC/fastcon_retry.cpp $SRC/fastcon_radio.cpp
     $SRC/fastcon_heartbeat.cpp $SRC/fastcon_echo.cpp $SRC/fastcon_linkstats.cpp $SRC/fastcon_delivery.cpp $SRC/fastcon_light_delivery.cpp
     $SRC/fastcon_queue.cpp $SRC/fastcon_scan.cpp $SRC/fastcon_diag.cpp $SRC/fastcon_timers.cpp $SRC/fastcon_report.cpp $SRC/fastcon_startup.cpp
     $SRC/fastcon_pairing_mode.cpp $SRC/fastcon_send_from.cpp"
cores=$(nproc); JOBS=${JOBS:-$((cores < 4 ? cores : 4))}
[[ $JOBS =~ ^[1-9][0-9]*$ ]] || { echo "JOBS must be a whole number from 1" >&2; exit 1; }
SLOTS="-DUSE_FASTCON_LAMP_SLOTS -DUSE_DEVICES -DUSE_OTA_STATE_LISTENER -DUSE_LIGHT_SHOWS"
# The controller sources are compiled once per set of extra flags and the objects reused by every test (building
# them into each test binary took ~18 min per run). Objects are keyed by the flags, so a test built with
# e.g. -DFASTCON_LISTEN_LOG never links objects compiled without it.
lib_dir() { echo "$OUT/lib-$(printf '%s' "$1" | sha256sum | cut -c1-12)"; }
free_slot() { while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n || true; done; }
compile() {  # extra-flags source object
  (ulimit -v 16000000; g++ $FLAGS $1 -c "$2" -o "$3") || touch "$OUT/lib-failed"
}
build_run() {  # name extra-flags extra-sources...
  local t=$1 fl=$2 d bin; shift 2
  d=$(lib_dir "$fl"); bin=$(mktemp "$OUT/$t.XXXXXX")
  (ulimit -v 16000000; g++ $FLAGS $fl "$here/${t}_test.cpp" "$@" "$d"/*.o -o "$bin" && timeout -k 5 300 "$bin")
}
alone() {  # name sources...: a test without the controller
  local t=$1; shift
  (ulimit -v 16000000; g++ $FLAGS "$here/${t}_test.cpp" "$@" -o "$OUT/$t" && timeout -k 5 60 "$OUT/$t")
}
ONLY=("$@"); known=(); names=(); commands=(); flags=()
start() {  # title command...: remembers a test; run_all does the work
  known+=("$1")
  [[ ${#ONLY[@]} -eq 0 || " ${ONLY[*]} " == *" $1 "* ]] || return 0
  names+=("$1"); shift
  commands+=("$(printf '%q ' "$@")")
  case "$1" in build_run) flags+=("$3");; same_frames) flags+=("");; esac
}
run_all() {  # the controller objects the tests need, then the tests; prints their output in order and says what failed
  local n fl d src failed=()
  for n in "${ONLY[@]}"; do
    printf '%s\n' "${known[@]}" | grep -qxF -- "$n" || { echo "no test is called '$n'" >&2; exit 1; }
  done
  for fl in "${flags[@]}"; do
    d=$(lib_dir "$fl"); [ ! -d "$d" ] || continue
    mkdir "$d"
    for src in $LIB; do
      free_slot
      compile "$fl" "$src" "$d/$(basename "$src" .cpp).o" &
    done
  done
  wait
  if [ -e "$OUT/lib-failed" ]; then echo "the controller sources do not compile" >&2; exit 1; fi
  for n in "${!names[@]}"; do
    free_slot
    ( if eval "${commands[$n]}" > "$OUT/log-$n" 2>&1; then touch "$OUT/ok-$n"; fi ) &
  done
  wait
  for n in "${!names[@]}"; do
    echo "-- ${names[$n]}"; cat "$OUT/log-$n"
    [ -e "$OUT/ok-$n" ] || failed+=("${names[$n]}")
  done
  if [ ${#failed[@]} -gt 0 ]; then printf 'FAILED: %s\n' "${failed[@]}" >&2; exit 1; fi
}
for t in scheduler pairing light lamps commands keys watch retry radio interview echo linkstats scanshare delivery delivery_diff cancel reliability sequence pairing_mode; do
  extra=""
  case "$t" in light|reliability) extra="$SRC/fastcon_light.cpp";; esac
  start "$t" build_run "$t" "" $extra
done
# state_from_replies: reply decoder (fastcon_state.h) and the light publishing a lamp's reported state.
start "state" build_run state "" "$SRC/fastcon_light.cpp"
# Group lights: one command for several lamps, and the entities that agree with it.
start "group_light" build_run group_light "" "$SRC/fastcon_light.cpp" "$SRC/fastcon_group_light.cpp"
start "group_light, with light shows" build_run group_light "-DUSE_LIGHT_SHOWS" "$SRC/fastcon_light.cpp" "$SRC/fastcon_group_light.cpp" "$SRC/fastcon_show.cpp"
# Lamp reports and this bridge's own readback.
start "lamp_report" build_run lamp_report "" "$SRC/fastcon_light.cpp" "$SRC/fastcon_group_light.cpp"
# Confirmed commands of a single lamp's light entity (delivery:).
start "light_delivery" build_run light_delivery "" "$SRC/fastcon_light.cpp"
# After a start: the lamps are asked what they show (ask_after_start).
start "startup" build_run startup "-DUSE_OTA_STATE_LISTENER" "$SRC/fastcon_light.cpp"
# Little free memory right after a start: fixed tables, and events that wait for room without getting lost.
start "memory" build_run memory "" "$SRC/fastcon_light.cpp"
# Confirmed commands, the questions after a start and automatic pairing at the same time.
start "everything" build_run everything "" "$SRC/fastcon_light.cpp"
# Lamp effects in the light's effect list: started once, ended by a color, never mixed with the light's own commands.
start "effect" build_run effect "" "$SRC/fastcon_light.cpp"
# Lamp slots: lamps added while the bridge runs (list in flash, identity in Home Assistant, actions, pairing).
start "lamp_slots" build_run lamp_slots "$SLOTS" "$SRC/fastcon_light.cpp" "$SRC/fastcon_lamp_slots.cpp" "$SRC/fastcon_show.cpp"
# No mesh key yet: nothing is sent, and the first key makes it a normal bridge.
start "no_key" build_run no_key "$SLOTS" "$SRC/fastcon_light.cpp" "$SRC/fastcon_group_light.cpp" "$SRC/fastcon_lamp_slots.cpp" "$SRC/fastcon_show.cpp"
# The command queue alone (no controller).
start "queue" alone queue "$SRC/fastcon_queue.cpp"
# Pure header (no controller): device type ID -> light class.
start "types" alone types
# Pure header: the lamp clock bytes and when the bridge sets the clocks.
start "clock" build_run clock ""
# Timers stored in the lamps: list layout, and read, change, write, read back against a simulated lamp.
start "timers" build_run timers ""
# The frames of the add-on's Python (addon/lampui/bluetooth) are the ones made here: both sides are held to one file.
same_frames() {
  build_run python "" > "$OUT/vectors.txt" &&
    diff <(grep -E '^(light|question|state|reply) ' "$OUT/vectors.txt") "$here/../addon/fastcon_vectors.txt"
}
start "python" same_frames
# The mesh key in YAML (Python).
start "mesh_key" python3 "$here/mesh_key_test.py"
# The LISTEN diagnostic log exists only in builds with FASTCON_LISTEN_LOG: check its output there too.
start "listenlog" build_run listenlog "-DFASTCON_LISTEN_LOG"
run_all
echo "fastcon host tests passed${ONLY[*]:+ (only: ${ONLY[*]})}"
