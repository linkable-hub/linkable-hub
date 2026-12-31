// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of the MELK self-test driver (self_test_elk_bledom.cpp) with the self-test runner, against the real
// ElkBledomController and ElkBledomLight and a fake ESP-IDF stack that answers by itself (tests/elk_bledom/fake/ headers): every
// step and the restore go out as power, color and brightness frames only (no scene, effect, settings or raw frames),
// the state put back is the last one the bridge sent (never one the entity only restored at boot), nothing is put back
// when that is unknown, an effect is not claimed to be restarted, the advertised name is cut to its model
// token, a lamp that cannot be reached gives "not_sent", refusals (a MELK scan, another component's scan, a bad
// address, a running test), interruption by the light entity (no restore over it), and the report's lamp lines (OUI
// and salted ID, never the full address).
#include <cstdio>
#include <cstring>
#include <deque>
#include <regex>
#include <string>
#include <vector>
#include "elk_bledom.h"
#include "elk_bledom_light.h"
#include "self_test_elk_bledom.h"
#include "esphome/core/hal.h"

using namespace esphome;
using namespace esphome::elk_bledom;
using namespace esphome::bridge_self_test;
typedef std::vector<uint8_t> F;

uint32_t esphome::fake_millis = 1000;
static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s (line %d)\n", msg, __LINE__); failures++; } } while (0)

static const uint8_t A[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x01};
static const esp_gatt_if_t IF = 3;

// ---- fake stack: calls are recorded, answers are delivered on the next tick ----
static std::vector<F> writes;
static int opens = 0;
static bool reachable = true;
static bool pend_reg = false, pend_open = false, pend_search = false, pend_close = false;
static bool pend_param = false, pend_start = false;
static uint16_t conn = 0, next_conn = 1;
static const char *adv_name = "MELK-OA21   01";

esp_err_t esp_ble_gattc_app_register(uint16_t) { pend_reg = true; return ESP_OK; }
esp_err_t esp_ble_gattc_open(esp_gatt_if_t, esp_bd_addr_t, esp_ble_addr_type_t, bool) { opens++; pend_open = true; return ESP_OK; }
esp_err_t esp_ble_gattc_close(esp_gatt_if_t, uint16_t) { pend_close = true; return ESP_OK; }
esp_err_t esp_ble_gattc_search_service(esp_gatt_if_t, uint16_t, esp_bt_uuid_t *) { pend_search = true; return ESP_OK; }
esp_gatt_status_t esp_ble_gattc_get_char_by_uuid(esp_gatt_if_t, uint16_t, uint16_t, uint16_t, esp_bt_uuid_t,
                                                 esp_gattc_char_elem_t *r, uint16_t *count) {
  r->char_handle = 0x000C;
  *count = 1;
  return ESP_GATT_OK;
}
esp_err_t esp_ble_gattc_write_char(esp_gatt_if_t, uint16_t, uint16_t, uint16_t len, uint8_t *v, esp_gatt_write_type_t,
                                   esp_gatt_auth_req_t) {
  writes.push_back(F(v, v + len));
  return ESP_OK;
}
esp_err_t esp_ble_gattc_read_char(esp_gatt_if_t, uint16_t, uint16_t, esp_gatt_auth_req_t) { return ESP_OK; }
esp_err_t esp_ble_gap_set_scan_params(esp_ble_scan_params_t *) { pend_param = true; return ESP_OK; }
esp_err_t esp_ble_gap_start_scanning(uint32_t) { pend_start = true; return ESP_OK; }
esp_err_t esp_ble_gap_stop_scanning() { return ESP_OK; }

static void stack_tick(ElkBledomController &c) {
  esp_ble_gattc_cb_param_t p{};
  if (pend_reg) {
    pend_reg = false;
    p.reg.status = ESP_GATT_OK;
    p.reg.app_id = 0x4D4C;
    c.gattc_event_handler(ESP_GATTC_REG_EVT, IF, &p);
  }
  if (pend_open) {
    pend_open = false;
    p = {};
    p.open.status = reachable ? ESP_GATT_OK : ESP_GATT_ERROR;
    p.open.conn_id = reachable ? next_conn : 0;
    memcpy(p.open.remote_bda, A, 6);
    if (reachable) conn = next_conn++;
    c.gattc_event_handler(ESP_GATTC_OPEN_EVT, IF, &p);
  }
  if (pend_search) {
    pend_search = false;
    p = {};
    p.search_res.conn_id = conn;
    p.search_res.start_handle = 1;
    p.search_res.end_handle = 20;
    p.search_res.srvc_id.uuid.len = ESP_UUID_LEN_16;
    p.search_res.srvc_id.uuid.uuid.uuid16 = 0xFFF0;
    c.gattc_event_handler(ESP_GATTC_SEARCH_RES_EVT, IF, &p);
    p = {};
    p.search_cmpl.conn_id = conn;
    c.gattc_event_handler(ESP_GATTC_SEARCH_CMPL_EVT, IF, &p);
  }
  if (pend_close) {
    pend_close = false;
    p = {};
    p.disconnect.conn_id = conn;
    p.disconnect.reason = 0x16;
    c.gattc_event_handler(ESP_GATTC_DISCONNECT_EVT, IF, &p);
  }
  esp_ble_gap_cb_param_t g{};
  if (pend_param) {
    pend_param = false;
    g.scan_param_cmpl.status = ESP_BT_STATUS_SUCCESS;
    c.gap_event_handler(ESP_GAP_BLE_SCAN_PARAM_SET_COMPLETE_EVT, &g);
  }
  if (pend_start) {
    pend_start = false;
    g = {};
    g.scan_start_cmpl.status = ESP_BT_STATUS_SUCCESS;
    c.gap_event_handler(ESP_GAP_BLE_SCAN_START_COMPLETE_EVT, &g);
    esphome::esp32_ble::BLEScanResult r{};
    memcpy(r.bda, A, 6);
    r.rssi = -60;
    r.search_evt = ESP_GAP_SEARCH_INQ_RES_EVT;
    const size_t n = strlen(adv_name);
    r.ble_adv[0] = 2; r.ble_adv[1] = 0x01; r.ble_adv[2] = 0x06;
    r.ble_adv[3] = (uint8_t) (n + 1);
    r.ble_adv[4] = 0x09;
    memcpy(r.ble_adv + 5, adv_name, n);
    r.adv_data_len = (uint8_t) (5 + n);
    c.gap_scan_event_handler(r);
  }
}

// ---- rig ----
struct Rig {
  ElkBledomController c;
  ElkBledomSelfTest d{&c};
  Runner r;
  uint8_t salt[SALT_LEN];
  Rig() {
    writes.clear();
    opens = 0;
    reachable = true;
    pend_reg = pend_open = pend_search = pend_close = pend_param = pend_start = false;
    adv_name = "MELK-OA21   01";
    c.set_idle_timeout(10000);
    c.set_write_spacing(100);
    for (size_t i = 0; i < SALT_LEN; i++) salt[i] = static_cast<uint8_t>(0xA0 + i);
    d.set_salt(salt);
    r.set_config(RunnerConfig{2500, 20000, 8000});
  }
  bool start(const char *mac = "BE:28:4A:00:00:01", const char **why = nullptr) {
    const char *w = nullptr;
    if (!d.configure(mac)) {
      if (why) *why = "bad address";
      return false;
    }
    const bool ok = r.start(&d, fake_millis, &w);
    if (why) *why = w;
    return ok;
  }
  void tick() {
    fake_millis += 10;
    stack_tick(c);
    c.loop();
  }
  bool run_to_end(uint32_t max_ms = 300000) {
    for (uint32_t t = 0; t < max_ms; t += 10) {
      tick();
      if (r.loop(fake_millis)) return true;
    }
    return false;
  }
  std::string report() {
    ReportInput in;
    in.firmware = "v0.0.0-test";
    in.esphome = "2026.10.1";
    in.chip = "host";
    in.protocol = d.protocol();
    d.describe(in.lamp_lines);
    in.steps = r.steps();
    in.restore = r.restore();
    in.outcome = r.outcome();
    in.elapsed_ms = r.elapsed_ms();
    return build_report(in);
  }
};

// A light entity. On a device it lives forever, and ElkBledomLight keeps a list of all of them; here it is retired at the
// end of a test (no address: never found again) but kept until the program ends, so that list never points at freed
// memory.
static std::deque<ElkBledomLight> all_lights;
static std::deque<light::LightState> all_states;
struct Entity {
  ElkBledomLight *light = &all_lights.emplace_back();
  light::LightState *st = &all_states.emplace_back();
  ~Entity() { light->set_mac("retired"); }
};

static bool light_frame(const F &f) {
  if (f.size() != 9 || f[0] != 0x7E || f[8] != 0xEF) return false;
  if (f[1] == 0x04 && f[2] == 0x04) return true;                  // power
  if (f[1] == 0x07 && f[2] == 0x05 && f[3] == 0x03) return true;  // color
  if (f[1] == 0x04 && f[2] == 0x01) return true;                  // brightness
  return false;
}
static bool has(const std::string &s, const std::string &n) { return s.find(n) != std::string::npos; }

static void boot_entity(ElkBledomLight &light, light::LightState &st, ElkBledomController &c, bool on, float r, float g, float b,
                        float bri) {
  light.set_controller(&c);
  light.set_mac("BE:28:4A:00:00:01");
  st.output = &light;
  st.current_values.on = on;
  st.current_values.red = r;
  st.current_values.green = g;
  st.current_values.blue = b;
  st.current_values.brightness = bri;
  light.write_state(&st);  // ESPHome's boot restore: recorded, nothing sent (send_on_boot off)
}

// Home Assistant sets the light; it reaches the lamp and the link goes idle.
static void command(Rig &rig, ElkBledomLight &light, light::LightState &st, bool on, float r, float g, float b, float bri) {
  st.current_values.on = on;
  st.current_values.red = r;
  st.current_values.green = g;
  st.current_values.blue = b;
  st.current_values.brightness = bri;
  light.write_state(&st);
  for (int i = 0; i < 1500; i++) rig.tick();
}

static void test_full_with_entity() {
  Rig rig;
  Entity e;
  ElkBledomLight &light = *e.light;
  light::LightState &st = *e.st;
  boot_entity(light, st, rig.c, true, 1, 0, 0, 0.5f);
  CHECK(writes.empty(), "boot restore sends nothing");
  command(rig, light, st, true, 1, 0, 0, 0.5f);
  CHECK(!writes.empty(), "the command went out");
  writes.clear();
  CHECK(rig.start(), "starts");
  CHECK(rig.run_to_end(), "finishes");
  const std::string rep = rig.report();
  printf("%s", rep.c_str());
  CHECK(has(rep, "\nsummary: steps=7 confirmed=0 mismatch=0 no_reply=0 unconfirmed=0 sent=7 "), "seven steps sent");
  CHECK(has(rep, "\nstep 1 on: sent=yes result=sent attempts=1 "), "first step connects once");
  CHECK(has(rep, "\nrestore: sent=yes result=sent") && has(rep, "from=commanded"), "restored what was last sent");
  CHECK(has(rep, "\nlamp: oui=BE:28:4A id=" + lamp_id(rig.salt, "melk", A) + "\n"), "OUI and salted ID");
  CHECK(has(rep, "\nadvertised_name: MELK-OA21\n"), "model token only");
  CHECK(has(rep, "\nstate_before: light_entity=yes commanded=yes\n"), "state before");
  CHECK(has(rep, "\noutcome: complete "), "complete");
  static const std::regex mac("([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}");
  CHECK(!std::regex_search(rep, mac), "no full address in the report");
  CHECK(!has(rep, "00:00:01") && !has(rep, "OA21   01"), "no address tail");
  CHECK(!writes.empty(), "frames written");
  for (const F &f : writes) CHECK(light_frame(f), "only power, color and brightness frames");
  // The last frames put back red at 50 %: power on, red, brightness 50 (the lamp was off after the last step).
  const std::vector<F> tail = {elk_bledom_frame_power(true), elk_bledom_frame_rgb(255, 0, 0), elk_bledom_frame_brightness(50)};
  CHECK(writes.size() >= 3 && std::vector<F>(writes.end() - 3, writes.end()) == tail, "red at 50 % again");
  // The steps in order: white 100, red, green, blue, 25 %, 100 %, off.
  bool saw_red = false, saw_green = false, saw_blue = false, saw_25 = false, saw_off = false;
  for (const F &f : writes) {
    saw_red |= f == elk_bledom_frame_rgb(255, 0, 0);
    saw_green |= f == elk_bledom_frame_rgb(0, 255, 0);
    saw_blue |= f == elk_bledom_frame_rgb(0, 0, 255);
    saw_25 |= f == elk_bledom_frame_brightness(25);
    saw_off |= f == elk_bledom_frame_power(false);
  }
  CHECK(saw_red && saw_green && saw_blue && saw_25 && saw_off, "every step reached the lamp");
  CHECK(light.write_count() == 2, "the entity was not written by the test");
}

static std::vector<F> last_frames(size_t n) {
  return writes.size() < n ? std::vector<F>{} : std::vector<F>(writes.end() - n, writes.end());
}

// The entity only got its state at boot: that never reached the lamp, so it is not put back or claimed as known.
static void test_boot_state_not_restored() {
  Rig rig;
  Entity e;
  boot_entity(*e.light, *e.st, rig.c, true, 1, 0, 0, 0.5f);
  CHECK(rig.start() && rig.run_to_end(), "runs");
  const std::string rep = rig.report();
  CHECK(has(rep, "\nstate_before: light_entity=yes commanded=no\n"), "not commanded since boot");
  CHECK(has(rep, "\nrestore: sent=no result=skipped note=state_before_unknown\n"), "nothing put back");
  CHECK(writes.back() == elk_bledom_frame_power(false), "the lamp stays off");
}

// A command that never reached the lamp is not its state: the one before it is put back.
static void test_undelivered_state_not_restored() {
  Rig rig;
  Entity e;
  boot_entity(*e.light, *e.st, rig.c, false, 1, 1, 1, 1.0f);
  command(rig, *e.light, *e.st, true, 0, 0, 1, 0.4f);
  reachable = false;
  command(rig, *e.light, *e.st, true, 1, 0, 0, 0.5f);
  reachable = true;
  CHECK(rig.start() && rig.run_to_end(), "runs");
  CHECK(last_frames(3) == (std::vector<F>{elk_bledom_frame_power(true), elk_bledom_frame_rgb(0, 0, 255), elk_bledom_frame_brightness(40)}),
        "blue at 40 %, the last state that went out");
}

// A command still on its way when the test starts is what was asked for: it is put back.
static void test_queued_state_restored() {
  Rig rig;
  Entity e;
  boot_entity(*e.light, *e.st, rig.c, false, 1, 1, 1, 1.0f);
  e.st->current_values.on = true;
  e.st->current_values.green = e.st->current_values.blue = 0;
  e.light->write_state(e.st);
  CHECK(rig.start() && rig.run_to_end(), "runs");
  CHECK(has(rig.report(), "\nstate_before: light_entity=yes commanded=yes\n"), "commanded");
  CHECK(last_frames(3) == (std::vector<F>{elk_bledom_frame_power(true), elk_bledom_frame_rgb(255, 0, 0), elk_bledom_frame_brightness(100)}),
        "red at 100 %");
}

// A raw write leaves the lamp in a state the bridge does not know.
static void test_raw_write_unknown() {
  Rig rig;
  Entity e;
  boot_entity(*e.light, *e.st, rig.c, false, 1, 1, 1, 1.0f);
  command(rig, *e.light, *e.st, true, 0, 0, 1, 0.4f);
  rig.c.write("BE:28:4A:00:00:01", "7E 07 05 03 FF 00 00 10 EF");
  for (int i = 0; i < 1500; i++) rig.tick();
  CHECK(rig.start() && rig.run_to_end(), "runs");
  CHECK(has(rig.report(), "\nrestore: sent=no result=skipped note=state_before_unknown\n"), "unknown after a raw write");
}

// A lamp effect: the lamp goes back on with the entity's color and brightness, and the report says the effect does not.
static void test_effect_running() {
  Rig rig;
  Entity e;
  boot_entity(*e.light, *e.st, rig.c, false, 1, 1, 1, 1.0f);
  ElkBledomEffect fx("Rainbow");
  fx.set_controller(&rig.c);
  fx.set_mac("BE:28:4A:00:00:01");
  fx.set_scene(11);
  fx.state_ = e.st;
  e.st->effect_index = 1;
  fx.start();
  command(rig, *e.light, *e.st, true, 0, 1, 0, 1.0f);
  command(rig, *e.light, *e.st, true, 0, 1, 0, 0.6f);  // brightness only: the effect goes on
  CHECK(!writes.empty() && writes.back() == elk_bledom_frame_brightness(60), "effect dimmed");
  CHECK(rig.start() && rig.run_to_end(), "runs");
  const std::string rep = rig.report();
  CHECK(has(rep, "\nstate_before: light_entity=yes commanded=effect\n"), "an effect ran");
  CHECK(has(rep, "\nrestore: sent=yes result=sent") && has(rep, " from=commanded note=effect_not_restarted\n"),
        "says the effect is not back");
  CHECK(last_frames(3) == (std::vector<F>{elk_bledom_frame_power(true), elk_bledom_frame_rgb(0, 255, 0), elk_bledom_frame_brightness(60)}),
        "on again, green at 60 %");
}

static void test_no_entity() {
  Rig rig;
  CHECK(rig.start("BE:28:4A:00:00:01"), "starts without an entity");
  CHECK(rig.run_to_end(), "finishes");
  const std::string rep = rig.report();
  CHECK(has(rep, "\nrestore: sent=no result=skipped note=state_before_unknown\n"), "nothing to put back");
  CHECK(has(rep, "\nstate_before: light_entity=no commanded=no\n"), "no entity");
  CHECK(!writes.empty() && writes.back() == elk_bledom_frame_power(false), "the lamp is left off (the last step)");
}

static void test_unreachable() {
  Rig rig;
  reachable = false;
  CHECK(rig.start(), "starts");
  CHECK(rig.run_to_end(), "finishes");
  const std::string rep = rig.report();
  CHECK(has(rep, "\nstep 1 on: sent=no result=not_sent"), "not sent");
  CHECK(has(rep, "not_sent=7"), "no step reached the lamp");
  CHECK(writes.empty(), "nothing written");
  CHECK(opens >= 1, "it tried to connect");
}

static void test_names() {
  Rig rig;
  adv_name = "Kitchen";
  rig.start();
  rig.run_to_end();
  CHECK(has(rig.report(), "\nadvertised_name: other\n"), "a name that is not MELK's is not kept");
}

static void test_refusals() {
  Rig rig;
  const char *why = nullptr;
  CHECK(!rig.start("not a mac", &why), "bad address refused");
  CHECK(!rig.start("BE:28:4A:00:00", &why), "short address refused");
  rig.c.scan(5);
  CHECK(!rig.start("BE:28:4A:00:00:01", &why) && why && strcmp(why, "a MELK scan is running") == 0, "refused during a scan");
  for (int i = 0; i < 1000 && rig.c.scan_running(); i++) rig.tick();
  for (int i = 0; i < 100; i++) rig.tick();
  bool pairing = true;
  rig.d.set_other_busy([&pairing]() -> const char * { return pairing ? "FastCon pairing is running" : nullptr; });
  CHECK(!rig.start("BE:28:4A:00:00:01", &why) && why && strcmp(why, "FastCon pairing is running") == 0,
        "refused while FastCon pairs");
  pairing = false;
  CHECK(rig.start("BE:28:4A:00:00:01", &why), "starts once the scanner is free");
  CHECK(!rig.r.start(&rig.d, fake_millis, &why) && strstr(why, "already running"), "second test refused");
  rig.run_to_end();
  CHECK(writes.size() > 0, "the first test ran");
}

static void test_interrupted() {
  Rig rig;
  Entity e;
  ElkBledomLight &light = *e.light;
  light::LightState &st = *e.st;
  boot_entity(light, st, rig.c, true, 0, 0, 1, 1.0f);
  rig.start();
  for (int i = 0; i < 800; i++) { rig.tick(); rig.r.loop(fake_millis); }  // ~8 s: a few steps in
  st.current_values.red = 1;
  st.current_values.blue = 0;
  light.write_state(&st);  // Home Assistant turns it red meanwhile
  CHECK(rig.run_to_end(), "finishes");
  const std::string rep = rig.report();
  CHECK(has(rep, "\noutcome: interrupted "), "interrupted");
  CHECK(has(rep, "\nrestore: sent=no result=skipped note=interrupted\n"), "no restore over it");
  for (int i = 0; i < 3000; i++) rig.tick();
  CHECK(writes.back() != elk_bledom_frame_rgb(0, 0, 255), "the old blue state is not put back");
}

// A cancel 200 ms into step 1, while its job is still queued/connecting (connecting takes longer): the frames may
// not have aired, so sent=unknown.
static void test_cancel_mid_step() {
  Rig rig;
  CHECK(rig.start(), "starts");
  for (int i = 0; i < 3000 && rig.r.phase() != Runner::Phase::STEP; i++) { rig.tick(); rig.r.loop(fake_millis); }
  for (int i = 0; i < 20; i++) { rig.tick(); rig.r.loop(fake_millis); }
  CHECK(rig.r.phase() == Runner::Phase::STEP && rig.r.step_index() == 0, "step 1 waiting for its write");
  CHECK(rig.r.steps().empty(), "step 1 has no result yet");
  rig.r.cancel();
  CHECK(rig.run_to_end(), "finishes");
  const std::string rep = rig.report();
  CHECK(has(rep, "\nstep 1 on: sent=unknown result=interrupted note=cancelled\n"), "queued, not written: unknown");
}

// Step 1's job is still waiting when Home Assistant writes the lamp: the new state replaces the queued job, so the
// step's frames never air. The step must not claim sent=yes (the "written" that follows is the other job's).
static void test_step_job_replaced() {
  Rig rig;
  Entity e;
  ElkBledomLight &light = *e.light;
  light::LightState &st = *e.st;
  boot_entity(light, st, rig.c, true, 0, 0, 1, 1.0f);
  CHECK(rig.start(), "starts");
  for (int i = 0; i < 3000 && rig.r.phase() != Runner::Phase::STEP; i++) { rig.tick(); rig.r.loop(fake_millis); }
  // The runner pass that started step 1 just queued its job; the controller has not run since.
  CHECK(rig.r.phase() == Runner::Phase::STEP && rig.r.steps().empty() && writes.empty(),
        "step 1's job is queued, nothing written yet");
  st.current_values.red = 1;
  st.current_values.green = 0;
  st.current_values.blue = 0;
  light.write_state(&st);  // replaces step 1's job
  for (int i = 0; i < 300; i++) rig.tick();  // the controller writes the replacing job and reports "written"
  CHECK(rig.run_to_end(), "finishes");
  const std::string rep = rig.report();
  CHECK(has(rep, "\noutcome: interrupted "), "interrupted");
  CHECK(has(rep, "\nstep 1 on: sent=unknown result=interrupted"), "replaced job: sent=unknown, not yes");
  bool white = false, red = false;
  for (const auto &f : writes) { white |= f == elk_bledom_frame_rgb(255, 255, 255); red |= f == elk_bledom_frame_rgb(255, 0, 0); }
  CHECK(red && !white, "step 1's white never aired; Home Assistant's red did");
}

// Step 1's job has written its frames (the driver has the result) when a cancel comes before the runner took it.
static void test_cancel_after_written() {
  Rig rig;
  CHECK(rig.start(), "starts");
  for (int i = 0; i < 3000 && rig.r.phase() != Runner::Phase::STEP; i++) { rig.tick(); rig.r.loop(fake_millis); }
  const size_t before = writes.size();
  for (int i = 0; i < 300; i++) rig.tick();  // the controller only: the runner has not polled the result
  CHECK(writes.size() > before && rig.r.steps().empty(), "step 1 written, the runner not told yet");
  rig.r.cancel();
  CHECK(rig.run_to_end(), "finishes");
  const std::string rep = rig.report();
  CHECK(has(rep, "\nstep 1 on: sent=yes result=interrupted note=cancelled\n"), "written: sent=yes");
}

static void test_no_salt_label() {
  ElkBledomController c;
  ElkBledomSelfTest d(&c);
  d.configure("BE:28:4A:00:00:01");
  CHECK(d.label() == "lamp unknown", "no salt: no ID");
  uint8_t salt[SALT_LEN] = {1};
  d.set_salt(salt);
  CHECK(d.label() == "lamp " + lamp_id(salt, "melk", A), "label is the salted ID");
}

int main() {
  test_full_with_entity();
  test_boot_state_not_restored();
  test_undelivered_state_not_restored();
  test_queued_state_restored();
  test_raw_write_unknown();
  test_effect_running();
  test_no_entity();
  test_unreachable();
  test_names();
  test_refusals();
  test_interrupted();
  test_cancel_mid_step();
  test_step_job_replaced();
  test_cancel_after_written();
  test_no_salt_label();
  if (failures) {
    printf("%d failure(s)\n", failures);
    return 1;
  }
  printf("self-test elk_bledom: all passed\n");
  return 0;
}
