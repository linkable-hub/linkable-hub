#!/bin/bash
# Host tests for the bridge self-test (components/bridge_self_test): the core (sequence, runner, checksums, report),
# the FastCon driver against the real FastconController with a simulated lamp, and the MELK driver against the real
# ElkBledomController with a fake GATT client. Each binary is built and run one at a time under a memory cap; binaries go
# to ~/.cache (never /tmp) and are removed at the end.
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd); root="$here/../.."
ST="$root/components/bridge_self_test"; FC="$root/components/fastcon"; MK="$root/components/elk_bledom"
mkdir -p "${HOME}/.cache"
OUT=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$OUT"' EXIT
export TMPDIR="$OUT"
# The components as ESPHome lays them out (esphome/components/<name>/...).
mkdir -p "$OUT/inc/esphome/components"
ln -s "$FC" "$OUT/inc/esphome/components/fastcon"
ln -s "$MK" "$OUT/inc/esphome/components/elk_bledom"
W="-std=gnu++17 -Wall -Wextra -Wno-unused-parameter $EXTRA_FLAGS"
build_run() {  # name binary-args...
  local t=$1; shift
  (ulimit -v 16000000; g++ $W "$@" -o "$OUT/$t" && timeout -k 5 300 "$OUT/$t" > "$OUT/$t.log" 2>&1) \
    || { cat "$OUT/$t.log" 2>/dev/null; echo "self_test $t FAILED"; exit 1; }
  tail -n 1 "$OUT/$t.log"
}
echo "-- core"
build_run core -I"$ST" "$here/core_test.cpp"
echo "-- fastcon"
FLIB="$FC/fastcon_controller.cpp $FC/fastcon_lamps.cpp $FC/fastcon_pairing.cpp $FC/protocol.cpp $FC/utils.cpp
      $FC/fastcon_commands.cpp $FC/fastcon_sdk.cpp $FC/fastcon_keys.cpp $FC/fastcon_watch.cpp $FC/fastcon_retry.cpp
      $FC/fastcon_radio.cpp $FC/fastcon_heartbeat.cpp $FC/fastcon_echo.cpp $FC/fastcon_linkstats.cpp $FC/fastcon_delivery.cpp $FC/fastcon_light_delivery.cpp $FC/fastcon_report.cpp $FC/fastcon_startup.cpp $FC/fastcon_send_from.cpp
      $FC/fastcon_queue.cpp $FC/fastcon_scan.cpp $FC/fastcon_diag.cpp $FC/fastcon_timers.cpp"
build_run fastcon -DUSE_BRIDGE_SELF_TEST_FASTCON -I"$here/stub" -I"$root/tests/fastcon/stub" -I"$OUT/inc" -I"$FC" -I"$ST" \
  "$here/fastcon_test.cpp" "$ST/self_test.cpp" "$ST/self_test_fastcon.cpp" $FLIB
# The reports the FastCon test generated must pass the maintainers' checker (same CRC in C++ and Python). One of them is
# a test cancelled before its first step: the checker refuses it because nothing was sent, and for no other reason.
echo "-- report checker on generated reports"
(ulimit -v 4000000; SELFTEST_VERBOSE=1 timeout -k 5 300 "$OUT/fastcon" > "$OUT/reports.txt" 2>&1)
python3 -I -B "$root/scripts/self_test_report.py" "$OUT/reports.txt" > "$OUT/check.txt" || true
{ [ "$(grep -c '^block ' "$OUT/check.txt")" = "$(grep -c '^---- LinkaBLE Hub self-test' "$OUT/reports.txt")" ] \
  && [ "$(grep -c 'PROBLEM: ' "$OUT/check.txt")" = 1 ] && grep -q 'PROBLEM: no step was sent' "$OUT/check.txt"; } \
  || { cat "$OUT/check.txt"; echo "self_test report checker FAILED"; exit 1; }
grep -c '^block ' "$OUT/check.txt" | sed 's/$/ generated reports check out/'
echo "-- elk_bledom"
build_run elk_bledom -DUSE_ESP32 -DUSE_LIGHT -DUSE_BRIDGE_SELF_TEST_ELK_BLEDOM -I"$here/stub" -I"$root/tests/elk_bledom/fake" -I"$OUT/inc" \
  -I"$MK" -I"$ST" "$here/elk_bledom_test.cpp" "$ST/self_test_elk_bledom.cpp" "$MK/elk_bledom.cpp" "$MK/elk_bledom_light.cpp"
echo "-- elk_bledom, AddressSanitizer"
# ASan reserves terabytes of address space, so its own memory limit replaces ulimit -v.
g++ $W -g -fsanitize=address -DUSE_ESP32 -DUSE_LIGHT -DUSE_BRIDGE_SELF_TEST_ELK_BLEDOM -I"$here/stub" -I"$root/tests/elk_bledom/fake" \
  -I"$OUT/inc" -I"$MK" -I"$ST" "$here/elk_bledom_test.cpp" "$ST/self_test_elk_bledom.cpp" "$MK/elk_bledom.cpp" "$MK/elk_bledom_light.cpp" -o "$OUT/elk_bledom_asan"
ASAN_OPTIONS=detect_stack_use_after_return=1:hard_rss_limit_mb=4000 timeout -k 5 300 "$OUT/elk_bledom_asan" > "$OUT/elk_bledom_asan.log" 2>&1 \
  || { cat "$OUT/elk_bledom_asan.log"; echo "self_test elk_bledom (ASan) FAILED"; exit 1; }
tail -n 1 "$OUT/elk_bledom_asan.log"
echo "-- report checker"
(cd "$here" && python3 -I -B test_report_script.py > "$OUT/script.log" 2>&1) \
  || { cat "$OUT/script.log"; echo "self_test report checker tests FAILED"; exit 1; }
tail -n 1 "$OUT/script.log"
echo "self_test host tests passed"
