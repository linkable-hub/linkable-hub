#!/bin/bash
# Host tests for the bridge link: the protocol core (needs libcrypto, `apt install libssl-dev`), then the primary and
# secondary classes with the real FastCon controller on a fake Bluetooth stack (fake/). No radio, no ESP-IDF.
set -e
here=$(cd "$(dirname "$0")" && pwd); comp="$here/../../components/bridge_link"; fc="$here/../../components/fastcon"
mkdir -p "${HOME}/.cache"
OUT=$(mktemp -d "${HOME}/.cache/ble-bridge-tests.XXXXXX"); trap 'rm -rf "$OUT"' EXIT
export TMPDIR="$OUT"
CORE="$comp/bridge_link_proto.cpp $comp/bridge_link_session.cpp $comp/bridge_link_core.cpp"
FLAGS="-std=gnu++20 -g -Wall -Wextra -Wno-unused-parameter -fsanitize=undefined -fno-sanitize-recover=all"
echo "-- core"
(ulimit -v 16000000; g++ $FLAGS -O1 -I"$comp" "$here/core_test.cpp" $CORE -lcrypto -o "$OUT/core" &&
  timeout -k 5 120 "$OUT/core")
echo "-- restart warnings"
python3 "$here/test_restarts.py"
echo "-- link key check"
python3 "$here/test_key_check.py"
echo "-- readback warning"
python3 "$here/test_readback_check.py"
echo "-- readback"
(ulimit -v 16000000; g++ $FLAGS -O1 -I"$fc" "$here/readback_test.cpp" -o "$OUT/readback" &&
  timeout -k 5 60 "$OUT/readback")
echo "-- send_from router"
(ulimit -v 16000000; g++ $FLAGS -O1 -I"$fc" "$here/route_test.cpp" -o "$OUT/route" && timeout -k 5 60 "$OUT/route")
# Twice: also as built with light shows (components/light_shows), where a lamp_set over the link takes the lamp out of a show.
for shows in "" -DUSE_LIGHT_SHOWS; do
echo "-- glue $shows"
(ulimit -v 16000000; g++ $FLAGS -Wno-missing-field-initializers -DUSE_ESP32 $shows -I"$here/fake" -I"$here/../fastcon/stub" \
  -I"$comp" -I"$fc" "$here/glue_test.cpp" $CORE "$comp/bridge_link.cpp" "$comp/bridge_link_primary.cpp" \
  "$comp/bridge_link_secondary.cpp" "$fc"/fastcon_{controller,lamps,pairing,commands,sdk,keys,watch,retry,radio,heartbeat,echo,linkstats,delivery,light_delivery,queue,scan,diag,timers,report,startup,send_from,show}.cpp \
  "$fc/fastcon_light.cpp" "$fc/protocol.cpp" "$fc/utils.cpp" -lcrypto -o "$OUT/glue" && timeout -k 5 300 "$OUT/glue")
done
# The device's own crypto, with mbedTLS: `apt install libmbedtls-dev`, or MBEDTLS_DIR=<a source tree, such as the one in
# ESP-IDF: components/mbedtls/mbedtls>. REQUIRE_MBEDTLS=1 (set in CI) fails without either.
echo "-- device crypto"
if [ -n "$MBEDTLS_DIR" ]; then
  mkdir "$OUT/mbedtls"
  (ulimit -v 16000000; cd "$OUT/mbedtls" && printf '%s\n' "$MBEDTLS_DIR"/library/*.c |
    xargs -P 2 -n 8 gcc -O1 -w -I"$MBEDTLS_DIR/include" -c && ar rcs libmbedcrypto.a ./*.o)
  MBED="-I$MBEDTLS_DIR/include -L$OUT/mbedtls"
elif echo '#include <mbedtls/gcm.h>' | g++ -E -x c++ - > /dev/null 2>&1; then
  MBED=""
elif [ -n "$REQUIRE_MBEDTLS" ]; then
  echo "mbedTLS is missing" >&2
  exit 1
else
  MBED=none
  echo "SKIPPED: the device's crypto was not tested, mbedTLS is missing (see tests/bridge_link/run.sh)"
fi
if [ "$MBED" != none ]; then
  # Both interfaces: the classic one, and PSA, the only one ESP-IDF 6 has.
  for psa in 0 1; do
    echo "BRIDGE_LINK_PSA=$psa"
    (ulimit -v 16000000; g++ $FLAGS -O1 -DUSE_ESP32 -DBRIDGE_LINK_PSA=$psa -I"$here/fake" -I"$comp" $MBED \
      "$here/crypto_test.cpp" "$comp"/bridge_link_{proto,session,crypto}.cpp -lmbedcrypto -lcrypto -o "$OUT/crypto$psa" &&
      timeout -k 5 60 "$OUT/crypto$psa")
  done
fi
echo "bridge_link host tests passed"
