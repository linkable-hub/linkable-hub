#!/bin/bash
# Host tests for light shows (components/light_shows, docs/SHOWS.md): the show files and the preview tool (Python), the
# player on made-up lamps, and the component on the real FastCon controller with a fake radio. FastCon without shows is
# what tests/fastcon runs. Binaries go to ~/.cache (never /tmp) and are removed at the end.
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd); root="$here/../.."
LS="$root/components/light_shows"; FC="$root/components/fastcon"
mkdir -p "${HOME}/.cache"
OUT=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$OUT"' EXIT
export TMPDIR="$OUT"
# As ESPHome lays the components out (esphome/components/<name>/...).
mkdir -p "$OUT/inc/esphome/components"
ln -s "$FC" "$OUT/inc/esphome/components/fastcon"
W="-std=gnu++17 -Wall -Wextra -Wno-unused-parameter -Wno-unused-variable $EXTRA_FLAGS"
# The shows that come with it, as the bridge gets them.
(cd "$LS" && timeout -k 5 60 python3 -B - > "$OUT/samples.h") <<'PY'
from pathlib import Path
import show_file
for p in sorted(Path("shows").glob("*.yaml")):
    print('{"%s", {%s}},' % (p.stem, ", ".join(str(b) for b in show_file.load(p)["data"])))
PY
echo "-- player"
(ulimit -v 16000000; g++ $W -O1 -I"$LS" -I"$OUT" "$here/player_test.cpp" "$LS/show_player.cpp" -o "$OUT/player" &&
  timeout -k 5 300 "$OUT/player")
echo "-- component"
(ulimit -v 16000000; g++ $W -DUSE_LIGHT_SHOWS -I"$root/tests/fastcon/stub" -I"$OUT/inc" -I"$FC" -I"$LS" \
  "$here/component_test.cpp" "$LS/light_shows.cpp" "$LS/show_player.cpp" "$FC"/fastcon_{controller,lamps,pairing,commands,sdk,keys,watch,retry,radio,heartbeat,echo,linkstats,delivery,light_delivery,queue,scan,diag,timers,report,startup,send_from,show,light,group_light}.cpp \
  "$FC/protocol.cpp" "$FC/utils.cpp" -o "$OUT/component" && timeout -k 5 300 "$OUT/component")
echo "-- show files and preview"
(cd "$here" && timeout -k 5 300 python3 -B show_file_test.py)
echo "light_shows host tests passed"
