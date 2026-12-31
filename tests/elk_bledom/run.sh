#!/bin/bash
# Host tests for the elk_bledom protocol: the frame parser (extracted from elk_bledom.cpp), the pure frame builders and the
# controller state machine.
set -e
here=$(cd "$(dirname "$0")" && pwd); comp="$here/../../components/elk_bledom"
mkdir -p "${HOME}/.cache"
tmp=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
python3 -c "import sys;s=open(sys.argv[1]).read();open(sys.argv[2],'w').write(s[s.index('static bool hexval'):s.index('void ElkBledomController::setup')])" "$comp/elk_bledom.cpp" "$tmp/parse.inc"
cp "$here/parse_test.cpp" "$tmp/t.cpp"
(ulimit -v 4000000; g++ -std=c++17 -Wall -I"$tmp" -o "$tmp/t" "$tmp/t.cpp" && timeout -k 5 20 "$tmp/t")
(ulimit -v 4000000; g++ -std=c++17 -Wall -I"$comp" -o "$tmp/f" "$here/frames_test.cpp" && timeout -k 5 20 "$tmp/f")
# MELK scan table (pure header elk_bledom_scan.h).
(ulimit -v 4000000; g++ -std=c++17 -Wall -I"$comp" -o "$tmp/s" "$here/scan_table_test.cpp" && timeout -k 5 20 "$tmp/s")
# The controller and light (elk_bledom.cpp, elk_bledom_light.cpp) against a fake ESP-IDF GATT client and GAP scanner, LightState and clock
# (tests/elk_bledom/fake/).
(ulimit -v 4000000; g++ -std=c++17 -Wall -DUSE_ESP32 -DUSE_LIGHT -I"$here/fake" -I"$comp" -o "$tmp/c" \
  "$here/controller_test.cpp" "$comp/elk_bledom.cpp" "$comp/elk_bledom_light.cpp" && timeout -k 5 60 "$tmp/c")
# The same test under AddressSanitizer: it finds use of freed memory that a plain run can survive. ASan reserves
# terabytes of address space, so its own memory limit replaces ulimit -v.
g++ -std=c++17 -Wall -g -fsanitize=address -DUSE_ESP32 -DUSE_LIGHT -I"$here/fake" -I"$comp" -o "$tmp/ca" \
  "$here/controller_test.cpp" "$comp/elk_bledom.cpp" "$comp/elk_bledom_light.cpp"
ASAN_OPTIONS=detect_stack_use_after_return=1:hard_rss_limit_mb=4000 timeout -k 5 120 "$tmp/ca"
echo "elk_bledom host tests passed"
