#!/bin/bash
# `esphome config` on every example and on the packages no example uses (self-test, lamp clocks), and the checks that
# must refuse a config. With --compile it builds that last config too.
# Needs `esphome` on PATH (or ESPHOME=/path/to/esphome). Works in a copy, so your own secrets.yaml is never read.
set -e
here=$(cd "$(dirname "$0")/.." && pwd)
E=${ESPHOME:-esphome}
PY=$(head -1 "$(command -v "$E")" | sed 's/^#! *//')  # the Python that ESPHome runs in
mkdir -p "${HOME}/.cache"
tmp=$(mktemp -d "${HOME}/.cache/ble-bridge-cfg.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
cp -r "$here/components" "$here/packages" "$tmp/"
mkdir "$tmp/examples"; cp "$here"/examples/*.yaml "$tmp/examples/"
cp "$here/examples/secrets.example.yaml" "$tmp/examples/secrets.yaml"
cd "$tmp/examples"

config() {  # prints ESPHome's output only when it fails; it can hold keys, but here only the published placeholders
  (ulimit -v 16000000; timeout -k 5 300 "$E" config "$1" > "$tmp/out.txt" 2>&1)
}
unset LINKABLE_HUB_ALLOW_EXAMPLE_KEY
echo "== fastcon-first-bridge.yaml: needs no mesh key, and no secret for it"
mv secrets.yaml all-secrets.txt; grep -v '^fastcon_mesh_key:' all-secrets.txt > secrets.yaml
config fastcon-first-bridge.yaml || { cat "$tmp/out.txt"; exit 1; }
if grep -q mesh_key "$tmp/out.txt"; then echo "it has a mesh key" >&2; exit 1; fi
for s in 'name: FastCon key ring' 'action: fastcon_set_key' 'action: fastcon_get_keys'; do
  grep -qF "$s" "$tmp/out.txt" || { echo "not in fastcon-first-bridge.yaml: $s" >&2; exit 1; }
done
echo "== the number of a mesh key without the key: must be refused"
sed 's/^fastcon:$/fastcon:\n  mesh_key_kvno: 2/' fastcon-first-bridge.yaml > number.yaml
if config number.yaml; then echo "not refused" >&2; exit 1; fi
grep -q 'mesh_key_kvno is the number of mesh_key' "$tmp/out.txt" || { cat "$tmp/out.txt"; exit 1; }
echo "== automatic pairing from the start: must be refused"
sed 's/^    mode: ask .*/    mode: auto/' fastcon-first-bridge.yaml > number.yaml
if config number.yaml; then echo "not refused" >&2; exit 1; fi
grep -q 'ends by itself after 5 minutes' "$tmp/out.txt" || { cat "$tmp/out.txt"; exit 1; }
rm number.yaml; mv all-secrets.txt secrets.yaml
echo "== fastcon-basic.yaml with the placeholder mesh key: must be refused"
if config fastcon-basic.yaml; then echo "not refused" >&2; exit 1; fi
grep -q 'Mesh key is the placeholder' "$tmp/out.txt" || { cat "$tmp/out.txt"; exit 1; }
tr -d '\n' < "$tmp/out.txt" | grep -q 'fastcon_without_key' || { cat "$tmp/out.txt"; exit 1; }
sed -i 's/^fastcon_mesh_key: .*/fastcon_mesh_key: "00000001"/' secrets.yaml  # else only that is reported
for f in bridge-link-primary.yaml bridge-link-secondary.yaml; do
  echo "== $f with the public example key: must be refused"
  if config "$f"; then echo "not refused" >&2; exit 1; fi
  grep -q 'link_key is the public example key' "$tmp/out.txt" || { cat "$tmp/out.txt"; exit 1; }
done
export LINKABLE_HUB_ALLOW_EXAMPLE_KEY=1
cat > all-packages.yaml <<'Y'
# Everything in one firmware: both protocols, the self-test with its buttons, the lamp clocks and light shows.
esphome:
  name: all-packages
esp32:
  board: esp32dev
  framework:
    type: esp-idf
logger:
api:
wifi:
  ssid: !secret wifi_ssid
  password: !secret wifi_password
substitutions:
  fastcon_clock_timezone: America/New_York
packages:
  fastcon: !include ../packages/fastcon.yaml
  fastcon_clock: !include ../packages/fastcon_clock.yaml
  elk_bledom: !include ../packages/elk_bledom.yaml
  self_test: !include ../packages/self_test.yaml
  light_shows: !include ../packages/light_shows.yaml
light_shows:
  lamps: [1, 2, 3]
light:
- platform: fastcon
  controller_id: fastcon_controller
  light_id: 1
  name: "Garden light"
  light_type: rgbw
  lamp_effects: true
- platform: fastcon
  light_ids: [1, 2, 3]
  name: "Garden lights"
- platform: elk_bledom
  elk_bledom_id: elk_bledom_controller
  mac_address: BE:28:4A:00:00:00
  name: "Floor lamp"
button:
- platform: template
  name: "Self-test: Garden light"
  on_press:
  - lambda: id(self_test).start_fastcon(1);
- platform: template
  name: "Self-test: Floor lamp"
  on_press:
  - lambda: id(self_test).start_elk_bledom("BE:28:4A:00:00:00");
Y
refused() {  # <what> <message>, and on stdin the lines for a fastcon light: such a config must be refused with that message
  echo "== $1: must be refused"
  { sed '/^light:/q' fastcon-basic.yaml; cat; } > "$tmp/examples/refused.yaml"
  if config refused.yaml; then echo "not refused" >&2; exit 1; fi
  tr -s ' \n' ' ' < "$tmp/out.txt" | grep -qF "$2" || { cat "$tmp/out.txt"; exit 1; }
  rm refused.yaml
}
refused "color_interlock" "color_interlock is no longer an option" <<'Y'
- platform: fastcon
  light_id: 1
  name: "Garden light"
  color_interlock: true
Y
group() {  # <what> <message> <light_ids> [more lines]: a group light that must be refused
  refused "$1" "$2" <<Y
- platform: fastcon
  light_ids: $3
  name: "Garden lights"
${4:-}
Y
}
group "group light with one lamp" "light_ids needs at least 2 lamps" "[1]"
group "group light with a lamp twice" "light_ids lists lamp 1 more than once" "[1, 3, 1]"
group "group light with lamps too far apart" "lamps 1 and 105 are too far apart" "[1, 105]"
group "light_id and light_ids" "Use either light_id (one lamp) or light_ids (a group), not both" "[1, 3]" "  light_id: 1"
group "state_from_replies on a group light" "set it on the lamps' own entities" "[1, 3]" "  state_from_replies: true"
group "color_interlock on a group light" "color_interlock is no longer an option" "[1, 3]" "  color_interlock: false"
group "group light and lamp of different types" "Lamp 1 has its own light with another light_type" "[1, 3]" "- platform: fastcon
  light_id: 1
  name: \"Garden light\"
  light_type: rgb"
group "two group lights of different types with the same lamp" "Lamp 3 is also in a group light with another light_type" "[1, 3]" "- platform: fastcon
  light_ids: [3, 4]
  name: \"More garden lights\"
  light_type: rgb"
group "stored group out of range" "value must be at most 252" "[1, 3]" "  stored_group: 253"
group "two group lights with the same stored group" "Two group lights use stored_group 2 with different light_ids" "[1, 3]" "  stored_group: 2
- platform: fastcon
  light_ids: [4, 5]
  stored_group: 2
  name: \"More garden lights\""
group "a lamp in two stored groups" "A lamp stores only one group" "[1, 3]" "  stored_group: 2
- platform: fastcon
  light_ids: [3, 4]
  stored_group: 3
  name: \"More garden lights\""
refused "an unknown lamp effect" "Unknown value 'disco'" <<'Y'
- platform: fastcon
  light_id: 1
  name: "Garden light"
  effects:
  - fastcon:
      preset: disco
Y
refused "lamp effects on a white lamp" "Lamp effects need a color lamp, not light_type cct" <<'Y'
- platform: fastcon
  light_id: 1
  light_type: cct
  lamp_effects: true
  name: "Garden light"
Y
group "lamp effects on a group light" "the lamps' own effects are not supported on a light with light_ids" "[1, 3]" "  lamp_effects: true"
group "one lamp effect on a group light" "the lamps' own effects are not supported on a light with light_ids" "[1, 3]" "  effects: [{fastcon: {preset: full_color}}]"
refused "state_from_replies on an rgb light" "only supported for light_type rgbw and rgbcw" <<'Y'
- platform: fastcon
  light_id: 1
  light_type: rgb
  state_from_replies: true
  name: "Garden light"
Y
for lines in "rgbw true" "rgbcw false"; do
  refused "state_from_replies on $lines" "needs the light_type to say which channels the lamp has" <<Y
- platform: fastcon
  light_id: 1
  light_type: ${lines% *}
  supports_cwww: ${lines#* }
  state_from_replies: true
  name: "Garden light"
Y
done
refused "a light without light_id" "'light_id' is a required option" <<'Y'
- platform: fastcon
  name: "Garden light"
Y
refused "stored_group on a single lamp" "stored_group is for a light with light_ids" <<'Y'
- platform: fastcon
  light_id: 1
  stored_group: 2
  name: "Garden light"
Y
refused "confirm without delivery" "confirm needs delivery: on the fastcon block" <<'Y'
- platform: fastcon
  light_id: 1
  name: "Garden light"
  confirm: true
Y
refused "confirm on a group light" "its commands are always confirmed" <<'Y'
- platform: fastcon
  light_ids: [1, 2]
  name: "Garden lights"
  confirm: true
Y
refused "type_code on a single lamp" "type_code is for a light with light_ids" <<'Y'
- platform: fastcon
  light_id: 1
  type_code: 43169
  name: "Garden light"
Y
shows() {  # <what> <message> <the light_shows block>
  refused "$1" "$2" <<Y
- platform: fastcon
  light_id: 1
  name: "Garden light"
  light_type: rgbw
external_components:
- source: {type: local, path: ../components}
  components: [light_shows]
light_shows:
$3
Y
}
mkdir my_shows
printf 'format: 1\nname: Fast\nsteps:\n- breathe: {low: 1, high: 100, period: 50ms, time: 9s}\n' > my_shows/fast.yaml
shows "a show faster than the radio" "expected a time from 100 ms" "  lamps: [1, 2]
  shows: my_shows/fast.yaml"
shows "a show that isn't there" "Shows that come with it: breathing, chase, roll_the_dice" "  lamps: [1, 2]
  shows: [sunset]"
shows "a lamp twice in a show" "lamps lists lamp 2 more than once" "  lamps: [1, 2, 2]"
shows "a part with another lamp" "lamp 3 in 'a' is not in lamps" "  lamps: [1, 2]
  parts: {a: [3]}"
shows "another type than the lamp's light" "Lamp 1 is dimmable here and rgbw in its light" "  lamps: [{light_id: 1, light_type: dimmable}]"
shows "a show without a maximum time" "max_run_time" "  lamps: [1]
  max_run_time: 0s"
slots() {  # <what> <message> <lamp_slots value> [more lines]: lamp slots that must be refused
  refused "$1" "$2" <<Y
- platform: fastcon
  light_id: 1
  name: "Garden light"
fastcon:
  lamp_slots: $3
${4:-}
Y
}
slots "more lamp slots than the saved list has room for" "value must be at most 32" "33"
slots "lamp slots with mqtt" "lamp_slots does not work with mqtt" "4" "mqtt:
  broker: 192.0.2.1"
for f in *.yaml; do
  case "$f" in secrets*) continue;; esac
  echo "== $f"
  config "$f" || { cat "$tmp/out.txt"; exit 1; }
done
echo "== the version of LinkaBLE Hub: once for both protocols, and gone if you say so"
sensors() { config "$1" || { cat "$tmp/out.txt" >&2; exit 1; }; grep -cE "name: LinkaBLE (firmware|node name)$" "$tmp/out.txt" || true; }
[ "$(sensors all-packages.yaml)" = 2 ] || { echo "not one pair of sensors for both protocols" >&2; exit 1; }
for f in fastcon-basic elk-bledom-basic; do
  [ "$(sensors $f.yaml)" = 2 ] || { echo "no version sensor in $f.yaml" >&2; exit 1; }
  { cat $f.yaml; echo "linkable_firmware: !remove"; } > no-version.yaml
  [ "$(sensors no-version.yaml)" = 0 ] || { echo "$f.yaml: linkable_firmware: !remove leaves the version sensor" >&2; exit 1; }
done
{ cat fastcon-basic.yaml; echo 'linkable_firmware: {name: Mine}'; } > no-version.yaml
if config no-version.yaml; then echo "the version sensor's name must be refused: the add-on looks for it" >&2; exit 1; fi
grep -q 'the add-on finds this sensor by its name' "$tmp/out.txt" || { cat "$tmp/out.txt"; exit 1; }
{ cat fastcon-basic.yaml; echo 'linkable_firmware: {node_name: {name: Mine}}'; } > no-version.yaml
if config no-version.yaml; then echo "the other sensor's name must be refused, too" >&2; exit 1; fi
rm no-version.yaml
echo "== the short configs: README.md, docs/BETA.md, scripts/addon_import.py"
short() {  # from here instead of GitHub
  grep -q 'source: github://linkable-hub/linkable-hub@' "$1" || { echo "$1: no source" >&2; exit 1; }
  sed -i 's#source: github://.*#source: {type: local, path: ../components}#; /^ *refresh:/d' "$1"
  [ "$(sensors "$1")" = 2 ] || { echo "$1: no version sensor" >&2; exit 1; }
}
block() { awk -v want="$2" '/^ *```yaml$/ {on = 1; text = ""; next} /^ *```$/ {if (on && text ~ want) printf "%s", text; on = 0} on {text = text $0 "\n"}' "$1"; }
{ echo 'esphome: {name: short}'; block "$here/README.md" 'mesh_key: !secret'; } > short.yaml
short short.yaml
{ sed '/^external_components:/,/^linkable_firmware:/d' short.yaml; block "$here/docs/BETA.md" '@beta' | sed 's/^   //'; } > short.yaml.beta
mv short.yaml.beta short.yaml; short short.yaml
printf '%s\n' 'mesh_key: "00000001"' 'ota_password: "12345678"' 'api_encryption_key: "'"$(printf "%032d" 1 | base64)"'"' > short-secrets.txt
cat secrets.yaml >> short-secrets.txt; mkdir short; awk -F: '!seen[$1]++' short-secrets.txt > short/secrets.yaml
echo '{"version": 2, "mesh_key": "00000001", "lights": [{"light_id": 1, "name": "Porch", "kind": "rgbw", "type_code": 43169, "supports_cwww": false, "color_interlock": true}],
  "controllers": [{"name": "Front", "light_ids": null}], "groups": [], "scenes": [], "settings": {}}' > short/state.json
python3 -I "$here/scripts/addon_import.py" short/state.json > short/c.yaml 2> "$tmp/out.txt" || { cat "$tmp/out.txt"; exit 1; }
cp -r "$tmp/components" components   # short/c.yaml is one folder deeper
short short/c.yaml
rm -r short short.yaml short-secrets.txt components
echo "== group light, and your own on_client_connected beside the package's: what reaches the firmware"
{ sed -e '/^light:/q' -e '/^api:/a\  on_client_connected:\n  - logger.log: "Mine too"' fastcon-basic.yaml; cat <<'Y'; } > groups.yaml
- platform: fastcon
  light_ids: [104, 1]
  name: "RGBW group"
  id: rgbw_group
- platform: fastcon
  light_ids: [2, 4]
  name: "RGB group"
  id: rgb_group
  light_type: rgb
- platform: fastcon
  light_ids: [2, 4]
  name: "RGB group with its type"
  id: typed_group
  light_type: rgb
  type_code: 43168
  stored_group: 7
- platform: fastcon
  light_id: 9
  name: "Confirmed"
  confirm: true
fastcon:
  group_selects: 5
  delivery: {}
Y
(ulimit -v 16000000; timeout -k 5 300 "$E" compile --only-generate groups.yaml > "$tmp/out.txt" 2>&1) || { cat "$tmp/out.txt"; exit 1; }
main=$(find "$tmp/examples/.esphome" -name main.cpp)
version=$(sed -n 's/^#define FASTCON_VERSION "\(.*\)"$/\1/p' "$here/components/fastcon/version.h")
for want in 'set_light_ids({1, 104})' 'set_light_ids({2, 4})' 'set_type_code(43169)' 'set_type_code(0)' \
            'set_type_code(43168)' 'set_group_selects(5)' 'set_stored_group(7)' 'Mine too' \
            'set_confirm(true)' 'set_delivery_timing(1000, 32000, 60000, 180000, 600000)' \
            'fastcon_controller->announce()' "FirmwareVersion(\"$version\")"; do
  grep -qF "$want" "$main" || { echo "not in main.cpp: $want" >&2; exit 1; }
done
# The package's own script.execute; 2026.10.1 writes it as an action object, 2026.12.2 as a call
grep -qE '^ *((::)?fastcon_announce->execute\(\)|new\(.*\) script::ScriptExecuteAction<.*>\(fastcon_announce\));' "$main" ||
  { echo "not in main.cpp: the script.execute of fastcon_announce" >&2; exit 1; }
# Here, because the config with lamp slots below is built in the same place.
if grep -q 'lamp_slots' "$main"; then echo "lamp slots in a config without them" >&2; exit 1; fi
echo "== lamp slots: what reaches the firmware"
# Since 2026.12 a device in the YAML needs a relation; before, it is not an option.
relation=$("$PY" -c 'import esphome.core.config as c; print("\\n    relation: child" * hasattr(c, "DEVICE_RELATIONS"))')
{ sed "/^light:/q; s/^esphome:\$/esphome:\n  devices:\n  - id: shed\n    name: Shed$relation/" fastcon-basic.yaml; cat <<'Y'; } > slots.yaml
- platform: fastcon
  light_id: 1
  name: "Light"
- platform: fastcon
  light_ids: [2, 3]
  name: "RGB group"
  light_type: rgb
- platform: fastcon
  light_ids: [4, 5]
  name: "RGBW group with cold and warm white"
  light_type: rgbw
  supports_cwww: true
fastcon:
  lamp_slots:
    count: 3
    state_from_replies: true
    default_transition_length: 1s
    effects:
    - pulse:
Y
(ulimit -v 16000000; timeout -k 5 300 "$E" compile --only-generate slots.yaml > "$tmp/out.txt" 2>&1) || { cat "$tmp/out.txt"; exit 1; }
main=$(find "$tmp/examples/.esphome" -name main.cpp | xargs grep -l 'add_slot('); defines=$(dirname "$main")/esphome/core/defines.h
for want in 'add_group_lamp(2, 2)' 'add_group_lamp(3, 2)' 'add_group_lamp(4, 255)' 'set_state_from_replies(3000)' 'set_ask_after_start(true)'; do
  grep -qF "$want" "$main" || { echo "not in main.cpp: $want" >&2; exit 1; }
done
[ "$(grep -c 'add_slot(' "$main")" = 3 ] || { echo "not 3 slots" >&2; exit 1; }
# Hidden until a lamp gets it, and with its state kept over the restart that every change needs.
for want in '"Light".*// internal$' 'slotlightstate_id[_0-9]*->set_save_enabled(true)'; do
  [ "$(grep -c "$want" "$main")" = 3 ] || { echo "not in main.cpp 3 times: $want" >&2; exit 1; }
done
# One device of the user's own and 3 for lamps; 3 lights in the YAML and 3 slots.
for want in 'ESPHOME_DEVICE_COUNT 4' 'ESPHOME_ENTITY_LIGHT_COUNT 6' 'USE_FASTCON_LAMP_SLOTS'; do
  grep -qF "#define $want" "$defines" || { echo "not in defines.h: $want" >&2; exit 1; }
done
# The lamps get their lights after the ones in the YAML have taken their light IDs: the last thing before App.setup().
grep -B2 'App.setup()' "$main" | grep -q -- '->begin();' || { echo "begin() is not last" >&2; exit 1; }
echo "== a device for each lamp: the lines in fastcon-basic.yaml, uncommented"
sed -E 's/^( *)# (devices:|- id: garden_lamp|  name: "Garden light"|  relation: via|device_id: garden_lamp)/\1\2/; s/^  name: "Garden light" .*/  name: None/' fastcon-basic.yaml > own.yaml
[ -n "$relation" ] || sed -i '/^    relation: via/d' own.yaml
(ulimit -v 16000000; timeout -k 5 300 "$E" compile --only-generate own.yaml > "$tmp/out.txt" 2>&1) || { cat "$tmp/out.txt"; exit 1; }
main=$(find "$tmp/examples/.esphome" -name main.cpp | xargs grep -l 'garden_lamp')
for want in 'garden_lamp->set_name("Garden light")' '->set_device_(garden_lamp)'; do
  grep -qF -- "$want" "$main" || { echo "not in main.cpp: $want" >&2; exit 1; }
done
# The light itself has no name. ESPHome 2026.12 writes configure_light(..., ESPHOME_PSTR("")), older ones register_light(..., "").
grep -qE '_light\(light_lightstate_id, (ESPHOME_PSTR\()?""' "$main" || { echo "the light has a name of its own" >&2; exit 1; }
rm own.yaml
echo "== the older name melk: the same firmware as with elk_bledom"
own='
bridge_link: {secondary_address: 02:00:00:00:00:01}
elk_bledom:
  idle_timeout: 0s
  on_status:
  - lambda: if (status == "write_failed") id(elk_bledom_controller).disconnect();
  on_scan_done:
  - lambda: |-
      const esphome::elk_bledom::ElkBledomController *c = id(elk_bledom_controller);
      if (!c->scan_running()) ESP_LOGI("mine", "%s", scan.status.c_str());'
old_names() {  # what docs/protocols/elk_bledom.md says to replace, the other way round
  sed -e 's/start_elk_bledom/start_melk/g; s/ElkBledomController/MelkController/g; s/elk_bledom/melk/g'
}
mkdir new old; cp secrets.yaml new/; cp secrets.yaml old/
{ sed 's#\.\./packages#../../packages#; /^packages:/a\  bridge_link: !include ../../packages/bridge_link_primary.yaml' all-packages.yaml; echo "$own"; } > new/c.yaml
old_names < new/c.yaml > old/c.yaml
for n in new old; do
  (ulimit -v 16000000; timeout -k 5 300 "$E" compile --only-generate $n/c.yaml > "$tmp/$n.txt" 2>&1) || { cat "$tmp/$n.txt"; exit 1; }
  # Without the comments, which hold the YAML, and the paths of the lambdas. A class name is also part of generated IDs.
  sed -E 's#//.*##; /^\s*$/d; /^ *\#line /d; s/ElkBledom/Melk/g; s/elkbledom/melk/g; s/elk_bledom/melk/g' \
    "$n/.esphome/build/all-packages/src/main.cpp" > "$tmp/$n.cpp"
done
for want in '"Floor lamp"' 'melk_controller->set_idle_timeout(0)' 'set_other_scan_busy(' 'set_external_scan_busy(' \
            'self_test->set_melk(melk_controller)' 'melk_controller->connect_busy()' '"melk_write"' '"esphome.melk_seen"'; do
  grep -qF "$want" "$tmp/old.cpp" || { echo "not in main.cpp: $want" >&2; exit 1; }
done
[ "$(grep -c 'melk::MelkController()' "$tmp/old.cpp")" = 1 ] || { echo "not one controller" >&2; exit 1; }
diff "$tmp/old.cpp" "$tmp/new.cpp" || { echo "the older name gives another firmware" >&2; exit 1; }
hints() { grep -c 'melk is now called elk_bledom' "$tmp/$1.txt" || true; }
[ "$(hints old) $(hints new)" = "1 0" ] || { echo "the hint must come once with melk, and not with elk_bledom" >&2; exit 1; }
minimal() { printf '%s\n' 'esphome: {name: minimal}' 'esp32: {board: esp32dev, framework: {type: esp-idf}}' 'external_components:' \
  '- source: {type: local, path: ../components}' "  components: [$1]" "$2" > minimal.yaml; }
echo "== only the component melk, without a package"
minimal melk 'melk: {id: lamps}
light: [{platform: melk, melk_id: lamps, mac_address: "BE:28:4A:00:00:00", name: Lamp}]'
config minimal.yaml || { cat "$tmp/out.txt"; exit 1; }
for n in melk elk_bledom; do
  echo "== an empty $n: block, for a bridge that only listens"
  minimal "$n" "$n:"
  config minimal.yaml || { cat "$tmp/out.txt"; exit 1; }
done
echo "== melk: and elk_bledom: in one config: must be refused"
minimal 'melk, elk_bledom' 'melk:
elk_bledom:'
if config minimal.yaml; then echo "not refused" >&2; exit 1; fi
grep -q 'two names for the same block' "$tmp/out.txt" || { cat "$tmp/out.txt"; exit 1; }
echo "== the package elk_bledom.yaml and a leftover melk: block: must be refused, and say why"
printf '%s\n' 'esphome: {name: minimal}' 'esp32: {board: esp32dev, framework: {type: esp-idf}}' 'logger:' 'wifi: {ssid: a, password: "12345678"}' \
  'packages: {elk_bledom: !include ../packages/elk_bledom.yaml}' 'melk: {idle_timeout: 0s}' > minimal.yaml
if config minimal.yaml; then echo "not refused" >&2; exit 1; fi
grep -q 'two names for the same block' "$tmp/out.txt" || { cat "$tmp/out.txt"; exit 1; }
rm minimal.yaml
echo "== too old ESPHome"
"$PY" "$here/tests/esphome/test_old_esphome.py"
if [ "$1" = "--compile" ]; then (ulimit -v 16000000; "$E" compile all-packages.yaml); fi
echo "configs ok"
