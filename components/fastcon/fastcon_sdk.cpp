// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 Zoft123
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Controller side of the SDK commands in fastcon_commands.h: validation, persistent-command gate, framing
// (old protocol via short_frame_, new protocol via a5 5a long frames) and decoding of lamp replies.
#include <algorithm>
#include <cstdio>
#include <cstring>

#include "fastcon_controller.h"
#include "protocol.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.sdk";
static const int32_t REPLY_LISTEN_MAX_S = 30;

std::vector<uint8_t> FastconController::new_body_(uint8_t type, const std::vector<uint8_t> &payload,
                                                  uint16_t high_addr, bool forward) {
  // diag_body_ sets type, forward=1, seq, key check byte, checksum and encrypts. Rebuild byte 0 before that by
  // encrypting ourselves: decode its header, patch, and recompute the checksum.
  auto body = this->diag_body_(type, payload);
  uint8_t header[4];
  for (size_t i = 0; i < 4; i++)
    header[i] = body[i] ^ DEFAULT_ENCRYPT_KEY[i];
  header[0] = static_cast<uint8_t>(((type & 0x07) << 4) | ((high_addr >> 8) & 0x0f) | ((forward && !this->forward_off_) ? 0x80 : 0));  // forward_off_: defensive (no direct path sends SDK commands today)
  uint8_t checksum = header[0] + header[1] + header[2];
  for (size_t i = 0; i < payload.size(); i++)
    checksum += payload[i];
  header[3] = checksum;
  for (size_t i = 0; i < 4; i++)
    body[i] = header[i] ^ DEFAULT_ENCRYPT_KEY[i];
  return body;
}

// Every SDK command name the builders use, in a fixed order: the index is the command's scheduler slot.
static const char *const SDK_NAMES[] = {
    "scene_effect", "scene_effect_group", "music", "room_scene_run", "time_sync", "timer_query",
    "alexa_query", "history_query", "color_timer_query", "rgbcw_mode", "rgbcw_mode_v2", "slow_rise",
    "slow_rise_group", "alexa_set", "history_clear", "config_lock", "power_cut", "atom_switch",
    "set_group", "room_scene_save", "room_scene_delete", "delayed_operation", "color_timer_set",
};
static const uint32_t SDK_NAME_OTHER = sizeof(SDK_NAMES) / sizeof(SDK_NAMES[0]);

uint32_t FastconController::sdk_target_(const cmd::Inner &inner) {
  uint32_t index = SDK_NAME_OTHER;
  for (uint32_t i = 0; i < SDK_NAME_OTHER; i++)
    if (strcmp(SDK_NAMES[i], inner.name) == 0)
      index = i;
  // Addressee: a light (1..4095), else a group (0x1000 + group), else the whole mesh (0x1100).
  const uint32_t to = inner.high_addr != 0 ? inner.high_addr
                      : inner.group >= 0   ? 0x1000u + static_cast<uint32_t>(inner.group & 0xff)
                                           : 0x1100u;
  return TARGET_SDK_BASE + index * 0x2000u + to;
}

bool FastconController::is_clock_target_(uint32_t target) {
  const uint32_t index = (target - TARGET_SDK_BASE) / 0x2000u;
  return target >= TARGET_SDK_BASE && index < SDK_NAME_OTHER && strcmp(SDK_NAMES[index], "time_sync") == 0;
}

bool FastconController::send_sdk_(const cmd::Inner &inner) {
  if (!inner.ok) {
    ESP_LOGW(TAG, "%s refused: %s", inner.name, inner.error.c_str());
    return false;
  }
  if (inner.persistent && !this->allow_persistent_) {
    ESP_LOGW(TAG, "%s refused: it changes stored lamp settings; set allow_persistent_commands: true to allow",
             inner.name);
    return false;
  }
  if (this->no_key_(inner.name))
    return false;
  if (this->send_key_ == nullptr && inner.high_addr == 0) {
    // Group or whole-mesh command: a lamp only hears frames under the key it is on, so it goes out once under the
    // active key, once under the base key (lamps with no key number are on it) and once under every other stored
    // key a light is pinned to (all in one submission).
    std::vector<uint8_t> kvnos{this->active_kvno_};
    if (this->base_kvno_() != this->active_kvno_)
      kvnos.push_back(this->base_kvno_());
    for (size_t id = 1; id < this->light_kvno_.size(); id++) {
      const uint8_t k = this->light_kvno_[id];
      if (k != 0 && std::find(kvnos.begin(), kvnos.end(), k) == kvnos.end() && this->key_slot_(k) != nullptr)
        kvnos.push_back(k);
    }
    bool sent = false;
    for (uint8_t k : kvnos) {
      const KeySlot *slot = this->key_slot_(k);
      SendKeyScope scope(this, slot ? &slot->key : &this->mesh_key_);
      sent |= this->send_sdk_(inner);
    }
    return sent;
  }
  std::vector<uint8_t> frame;
  const std::array<uint8_t, 4> &key = this->send_key_ ? *this->send_key_ : this->key_for_light_(inner.high_addr);
  if (inner.new_protocol) {
    SendKeyScope scope(this, &key);
    frame = this->diag_long_frame_(this->new_body_(5, inner.bytes, inner.high_addr, inner.forward));
  } else {
    std::vector<uint8_t> padded = inner.bytes;
    padded.resize(cmd::OLD_MAX, 0);
    frame = this->short_frame_(5, inner.high_addr, padded, inner.forward);
  }
  ESP_LOGI(TAG, "%s seq=%u %s inner=%s", inner.name, (unsigned) this->last_seq_,
           inner.new_protocol ? "new" : "old", cmd::to_hex(inner.bytes).c_str());
  if (inner.query) {
    this->note_query_frame_(frame, {inner.high_addr});  // quiet window after each copy so the reply can be heard (controller loop)
    this->note_query_(inner.high_addr, this->kvno_of_key_(key));  // a reply from this light under this key is expected
    if (this->query_resend_target_ != 0) {
      this->query_resend_frame_ = frame;
      this->queueCommand(this->query_resend_target_, frame, true);  // a retry (fastcon_retry.cpp)
      return true;
    }
    this->query_retry_note_sdk_(inner, key, frame);
  }
  // A command (not a query) holds the status replies of the light it addresses, or of every light when it goes to a
  // group or the whole mesh; a clock command changes no light, so it holds nothing. Light IDs above 255 have no light
  // entity.
  std::vector<uint8_t> commanded_ids;
  if (!inner.query && inner.light_state && inner.high_addr <= 255)
    commanded_ids.push_back(static_cast<uint8_t>(inner.high_addr));  // 0 = group / whole mesh = every light
  CommandScope commanded(this, commanded_ids);
  // Settings (alarms, locks, groups, ...) leave the lamp's light as it is: they replace no light command.
  const bool was_settings = this->settings_command_;
  this->settings_command_ = inner.persistent;
  this->queueCommand(sdk_target_(inner), frame, true);
  this->settings_command_ = was_settings;
  return true;
}

void FastconController::listen_for_replies_(int32_t seconds, bool until_answered, bool own) {
  if (seconds <= 0)
    return;
#ifdef USE_LIGHT_SHOWS
  if (this->show_running_)
    return;  // the question was not sent either
#endif
  seconds = std::min(seconds, REPLY_LISTEN_MAX_S);
  const uint32_t until = millis() + static_cast<uint32_t>(seconds) * 1000;
  if (this->pairing_ && !this->listen_only_) {
    ESP_LOGW(TAG, "Pairing is running: replies are logged by it, no separate listen started");
    return;
  }
  if (this->pairing_) {
    // Already listening (listen action or an earlier query): extend, never shorten or restart it.
    this->listen_until_answered_ &= until_answered;
    this->pairing_dirty_ |= this->listen_own_ && !own;
    this->listen_own_ &= own;
    if (static_cast<int32_t>(until - this->pairing_until_) > 0)
      this->pairing_until_ = until;
    return;
  }
  if (this->external_scan_busy_now_()) {
    ESP_LOGW(TAG, "Not listening for replies: a MELK scan is running (the query went out, its replies are not heard)");
    return;
  }
  // Scan for exactly `seconds`, keeping the last pairing session's results and the just-queued query.
  this->pairing_ = true;
  this->listen_only_ = true;
  this->listen_until_answered_ = until_answered;
  this->listen_own_ = own;
  this->pairing_dirty_ |= !own;  // the counts before it, to compare with those at its end
  this->pairing_until_ = until;
  this->pairing_scan_check_time_ = millis();
  this->pairing_stats_time_ = millis();  // the next counts in 5 s, not at once
  this->pairing_scan_check_count_ = this->pairing_heard_.adverts;
  this->pairing_set_scanning_(false);
  this->pairing_set_scanning_(true);
  ESP_LOGI(TAG, "Listening %d s for replies", (int) seconds);
}

static bool sdk_ids_(const std::vector<int32_t> &in, std::vector<uint16_t> &out) {
  out.clear();
  if (in.size() > FastconController::SDK_IDS_MAX)
    return false;  // one frame per light: a huge list would flood the queue and the air
  for (int32_t id : in) {
    if (id < 1 || id > 4095)
      return false;
    if (std::find(out.begin(), out.end(), static_cast<uint16_t>(id)) == out.end())
      out.push_back(static_cast<uint16_t>(id));
  }
  return !out.empty();
}

static bool steps_from_(const std::string &preset, const std::string &steps_hex, std::vector<uint8_t> &steps,
                        bool &jump) {
  if (!preset.empty() && !steps_hex.empty())
    return false;  // ambiguous: a preset sets its own steps and mode
  if (!preset.empty())
    return cmd::preset_steps(preset, steps, jump);
  return cmd::parse_hex(steps_hex, steps, 9) && !steps.empty();
}

void FastconController::effect(const std::vector<int32_t> &light_ids, const std::string &preset,
                               const std::string &steps_hex, int32_t speed, bool jump) {
  std::vector<uint16_t> ids;
  std::vector<uint8_t> steps;
  if (!sdk_ids_(light_ids, ids) || !steps_from_(preset, steps_hex, steps, jump) || speed < 0 || speed > 255) {
    ESP_LOGW(TAG, "effect refused: needs 1..64 light IDs 1..4095, a known preset or 1..9 step bytes, speed 1..101");
    return;
  }
  if (this->no_key_("effect"))  // once, not for each light
    return;
  for (uint16_t id : ids)
    this->send_sdk_(cmd::scene_effect(id, static_cast<uint8_t>(speed), steps, jump));
}

bool FastconController::light_effect(uint8_t light_id, const char *preset, uint8_t speed) {
  std::vector<uint8_t> steps;
  bool jump = false;
  if (!cmd::preset_steps(preset, steps, jump) || this->no_key_("effect"))
    return false;
  const cmd::Inner inner = cmd::scene_effect(light_id, speed, steps, jump);
  if (!inner.ok) {
    ESP_LOGW(TAG, "%s refused: %s", inner.name, inner.error.c_str());
    return false;
  }
  std::vector<uint8_t> padded = inner.bytes;
  padded.resize(cmd::OLD_MAX, 0);
  ESP_LOGD(TAG, "Light %u effect %s speed %u", (unsigned) light_id, preset, (unsigned) speed);
  this->queueCommand(light_id, this->short_frame_(5, light_id, padded, true));
  return true;
}

void FastconController::effect_group(int32_t group, const std::string &preset, const std::string &steps_hex,
                                     int32_t speed, bool jump) {
  std::vector<uint8_t> steps;
  // 253..255 are the app's temporary and special groups, not stored ones.
  if (group < 0 || group > 252 || !steps_from_(preset, steps_hex, steps, jump) || speed < 0 || speed > 255) {
    ESP_LOGW(TAG, "effect_group refused: needs group 0..252, a known preset or 1..9 step bytes, speed 1..101");
    return;
  }
  this->send_sdk_(cmd::scene_effect_group(static_cast<uint8_t>(group), static_cast<uint8_t>(speed), steps, jump));
}

void FastconController::rgbcw_mode(const std::vector<int32_t> &light_ids, const std::string &colors_hex,
                                   int32_t speed, bool jump, int32_t version, int32_t lightness) {
  std::vector<uint16_t> ids;
  std::vector<uint8_t> raw;
  const size_t max_colors = version == 2 ? 3 : 4;
  if (!sdk_ids_(light_ids, ids) || !cmd::parse_hex(colors_hex, raw, 3 * max_colors) || raw.empty() ||
      raw.size() % 3 != 0 || (version != 1 && version != 2) || speed < 0 || speed > 255 || lightness < 0 ||
      lightness > 255) {
    ESP_LOGW(TAG, "rgbcw_mode refused: 1..64 light IDs, rrggbb colours (v1 up to 4, v2 up to 3), version 1 or 2");
    return;
  }
  if (this->no_key_("rgbcw_mode"))
    return;
  std::vector<cmd::Rgb> colors;
  for (size_t i = 0; i < raw.size(); i += 3)
    colors.push_back(cmd::Rgb{raw[i], raw[i + 1], raw[i + 2]});
  for (uint16_t id : ids)
    this->send_sdk_(version == 2 ? cmd::rgbcw_mode_v2(false, id, jump, static_cast<uint8_t>(speed),
                                                      static_cast<uint8_t>(lightness), colors)
                                 : cmd::rgbcw_mode(false, id, jump, static_cast<uint8_t>(speed), colors));
}

void FastconController::music(int32_t group, int32_t level, int32_t red, int32_t green, int32_t blue) {
  auto in = [](int32_t v, int32_t lo, int32_t hi) { return v >= lo && v <= hi; };
  if (!in(group, 0, 255) || !in(level, 0, 127) || !in(red, 0, 255) || !in(green, 0, 255) || !in(blue, 0, 255)) {
    ESP_LOGW(TAG, "music refused: group 0..255, level 0..127, colours 0..255");
    return;
  }
  this->send_sdk_(cmd::music(static_cast<uint8_t>(group),
                             cmd::music_color(static_cast<uint8_t>(level), static_cast<uint8_t>(red),
                                              static_cast<uint8_t>(green), static_cast<uint8_t>(blue))));
}

void FastconController::room_scene_run(int32_t scene_id) {
  if (scene_id < 0) {
    ESP_LOGW(TAG, "room_scene_run refused: scene ID 0..16777215");
    return;
  }
  this->send_sdk_(cmd::room_scene_run(static_cast<uint32_t>(scene_id)));
}

void FastconController::time_sync_raw(const std::string &info_hex) {
  std::vector<uint8_t> info;
  if (!cmd::parse_hex(info_hex, info, 7)) {
    ESP_LOGW(TAG, "time_sync_raw refused: 7 bytes of hex");
    return;
  }
  // Unchecked bytes can set any lamp clock: gated like the commands that change stored lamp settings.
  cmd::Inner inner = cmd::time_sync(info);
  inner.persistent = true;
  this->send_sdk_(inner);
}

bool FastconController::time_sync(const ClockTime &local, int32_t kvno) {
  std::vector<uint8_t> info;
  if (!clock_info(local, info)) {
    ESP_LOGW(TAG, "time_sync refused: not a valid date and time (is the bridge's clock set?)");
    return false;
  }
  if (this->no_key_("time_sync"))
    return false;
  if (kvno == 0)
    return this->send_sdk_(cmd::time_sync(info));
  const KeySlot *slot = kvno > 0 && kvno <= 255 ? this->key_slot_(static_cast<uint8_t>(kvno)) : nullptr;
  if (slot == nullptr) {
    ESP_LOGW(TAG, "time_sync refused: key %d is not in the key ring", (int) kvno);
    return false;
  }
  SendKeyScope scope(this, &slot->key);
  return this->send_sdk_(cmd::time_sync(info));
}

void FastconController::clock_keep(bool on, int32_t kvno) {
  if (kvno < 0 || kvno > 255) {
    ESP_LOGW(TAG, "clock_keep refused: key 0..255");
    return;
  }
  this->clock_keep_ = on;
  this->clock_kvno_ = static_cast<uint8_t>(kvno);
  this->clock_key_warned_ = false;
  this->clock_keeper_.reset();
}

bool FastconController::clock_set_now(int64_t epoch, const ClockTime &local, int32_t kvno) {
  if (!this->clock_keeper_.sure(epoch)) {
    ESP_LOGW(TAG, "Lamp clocks not set: the bridge isn't sure of the time (no time source heard since start, or none "
                  "for 7 days)");
    return false;
  }
  return this->time_sync(local, kvno);
}

bool FastconController::clock_tick(int64_t epoch, int32_t offset_s, const ClockTime &local) {
  if (!this->has_key())  // called every few seconds; the first time goes out as soon as there is a key
    return false;
  if (!this->clock_keep_ || this->adv_failures_ > 0)  // the radio refuses frames: wait, or the time would be old
    return false;
  const auto due = this->clock_keeper_.due(epoch, offset_s);
  if (due == ClockKeeper::Due::NO)
    return false;
  if (this->clock_kvno_ != 0 && this->key_slot_(this->clock_kvno_) == nullptr) {
    if (!this->clock_key_warned_)  // called every few seconds: say it once
      ESP_LOGW(TAG, "Lamp clocks not set: key %u is not in the key ring", this->clock_kvno_);
    this->clock_key_warned_ = true;
    return false;
  }
  this->clock_key_warned_ = false;
  if (!this->time_sync(local, this->clock_kvno_))
    return false;
  this->clock_keeper_.sent(epoch, offset_s);
  ESP_LOGI(TAG, "Lamp clock command queued (%s)", due == ClockKeeper::Due::START ? "start"
                                        : due == ClockKeeper::Due::DAILY ? "daily" : "UTC offset changed");
  return true;
}

void FastconController::timer_query(int32_t light_id, int32_t local_time, int32_t listen_seconds) {
  if (light_id < 1 || light_id > 255 || local_time < 0 || local_time > 0xffff) {
    ESP_LOGW(TAG, "timer_query refused: light ID 1..255, local time 0..65535");
    return;
  }
  if (this->send_sdk_(cmd::timer_query(static_cast<uint16_t>(light_id), static_cast<uint16_t>(local_time))))
    this->listen_for_replies_(listen_seconds);
}

void FastconController::alexa_query(const std::vector<int32_t> &light_ids, int32_t listen_seconds) {
  std::vector<uint16_t> ids;
  if (!sdk_ids_(light_ids, ids)) {
    ESP_LOGW(TAG, "alexa_query refused: 1..64 light IDs 1..4095");
    return;
  }
  if (this->no_key_("alexa_query"))
    return;
  bool sent = false;
  for (uint16_t id : ids)
    sent |= this->send_sdk_(cmd::alexa_query(id));
  if (sent)
    this->listen_for_replies_(listen_seconds);
}

void FastconController::history_query(int32_t light_id, int32_t index, int32_t listen_seconds) {
  if (light_id < 1 || light_id > 4095 || index < 0 || index > 255) {
    ESP_LOGW(TAG, "history_query refused: light ID 1..4095, index 0..255");
    return;
  }
  if (this->send_sdk_(cmd::history_query(static_cast<uint16_t>(light_id), static_cast<uint8_t>(index))))
    this->listen_for_replies_(listen_seconds);
}

void FastconController::color_timer_query(int32_t light_id, int32_t listen_seconds) {
  if (light_id < 1 || light_id > 4095) {
    ESP_LOGW(TAG, "color_timer_query refused: light ID 1..4095");
    return;
  }
  if (this->send_sdk_(cmd::color_timer_query(static_cast<uint16_t>(light_id))))
    this->listen_for_replies_(listen_seconds);
}

void FastconController::lamp_config(const std::string &command, int32_t light_id, int32_t arg, int32_t value,
                                    const std::string &data_hex) {
  // Strict like send_inner: out-of-range numbers are refused, never wrapped, because these settings persist.
  std::vector<uint8_t> data;
  if (!cmd::parse_hex(data_hex, data, 8)) {
    ESP_LOGW(TAG, "lamp_config refused: data_hex must be at most 8 whole bytes of hex");
    return;
  }
  auto in = [](int32_t v, int32_t lo, int32_t hi) { return v >= lo && v <= hi; };
  auto refuse = [&](const char *why) { ESP_LOGW(TAG, "lamp_config %s refused: %s", command.c_str(), why); };
  const bool lamp = in(light_id, 1, 4095), old_lamp = in(light_id, 1, 255);
  const uint16_t id = static_cast<uint16_t>(light_id);
  cmd::Inner inner;
  if (command == "slow_rise") {
    if (!lamp || !in(value, 0, 255))
      return refuse("light ID 1..4095, value 0..255");
    inner = cmd::slow_rise(id, static_cast<uint8_t>(value));
  } else if (command == "slow_rise_group") {
    // light_id carries the device type (u16), arg the group.
    if (!in(light_id, 0, 0xffff) || !in(arg, 0, 255) || !in(value, 0, 255))
      return refuse("device type 0..65535 (in light_id), group 0..255 (arg), value 0..255");
    inner = cmd::slow_rise_group(static_cast<uint8_t>(arg), static_cast<uint16_t>(light_id), static_cast<uint8_t>(value));
  } else if (command == "alexa_set") {
    if (!lamp || !in(value, 0, 2))
      return refuse("light ID 1..4095, value 0 (off), 1 (on) or 2 (clear)");
    inner = cmd::alexa_set(id, static_cast<uint8_t>(value));
  } else if (command == "history_clear") {
    if (!lamp)
      return refuse("light ID 1..4095");
    inner = cmd::history_clear(id);
  } else if (command == "config_lock" || command == "atom_switch") {
    if (!lamp || !in(arg, 0, 255) || !in(value, 0, 1))
      return refuse("light ID 1..4095, arg 0..255, value 0 or 1");
    inner = command == "config_lock" ? cmd::config_lock(static_cast<uint8_t>(arg), id, value == 1)
                                     : cmd::atom_switch(static_cast<uint8_t>(arg), id, value == 1);
  } else if (command == "power_cut") {
    if (!lamp || !in(arg, 0, 255) || !in(value, 0, 255))
      return refuse("light ID 1..4095, arg 0..255, value 0..255");
    inner = cmd::power_cut(static_cast<uint8_t>(arg), id, static_cast<uint8_t>(value));
  } else if (command == "set_group") {
    if (!old_lamp || !in(value, 0, 252))
      return refuse("light ID 1..255, group 0..252 (value)");
    inner = cmd::set_group(static_cast<uint8_t>(light_id), static_cast<uint8_t>(value));
  } else if (command == "room_scene_save" || command == "room_scene_delete") {
    if (!old_lamp || !in(value, 0, 0xffffff))
      return refuse("light ID 1..255, scene ID 0..16777215 (value)");
    inner = command == "room_scene_save"
                ? cmd::room_scene_save(static_cast<uint8_t>(light_id), static_cast<uint32_t>(value), data)
                : cmd::room_scene_delete(static_cast<uint8_t>(light_id), static_cast<uint32_t>(value));
  } else if (command == "delayed_operation") {
    if (!old_lamp)
      return refuse("light ID 1..255");
    inner = cmd::delayed_operation(static_cast<uint8_t>(light_id), data);
  } else {
    ESP_LOGW(TAG, "lamp_config refused: unknown command '%s'", command.c_str());
    return;
  }
  this->send_sdk_(inner);
}

// New-protocol type-4 reply (UPLOAD_RES): payload ^ key; p[0]=addr_lo, p[1]=group, p[2]=(n<<4)|kind, p[3..]=data.
// "sum": the header checksum (sum of plain header bytes 0-2 and payload, as in frames we send) matches under a
// stored key, and the payload is well formed (a plausible group in p[1], a kind the SDK knows). When several keys
// pass, one the light was just asked on wins, then one that reads p[1] as 0, then the key the light is listed on.
// Whether lamps fill that checksum in replies is not verified yet, so a reply that fails it is still accepted as
// "weak" when it is well formed with p[1] == 0 and that light was queried under that key (an outstanding query; an
// "all lamps" query only vouches for listed lamps). Anything else (another mesh, noise, a light nobody asked) is
// dropped and counted in pairing_heard_.unvouched_replies or undecoded_replies (counts only).
// p[1] is the lamp's BRMesh group, 0 = none (verified 2026-12-23: a command to stored group 3 moved exactly the
// lamps heard there that send 3). The checksum is one byte, so a reply nobody asked for may only name a low group; a
// light with an outstanding query may name any up to 63 (64 and up is the second byte of a query, e.g. a relayed one).
static constexpr uint8_t REPLY_GROUP_MAX = 15, REPLY_GROUP_MAX_ASKED = 63;

static bool reply_kind_known_(uint8_t kind) {
  return kind == 0 || kind == 1 || kind == 10 || kind == 11 || kind == 12 || kind == 13;
}

bool FastconController::handle_reply_(const uint8_t *frame, size_t len, uint8_t high) {
  if (len < 4 + 18)
    return false;
  uint8_t h[3];
  for (size_t i = 0; i < 3; i++)
    h[i] = frame[i] ^ DEFAULT_ENCRYPT_KEY[i];
  const uint8_t want = frame[3] ^ DEFAULT_ENCRYPT_KEY[3];
  // A nonzero group (payload byte 1) is accepted only with a matching checksum; without one it must be 0, as it helps
  // tell a reply from noise.
  auto well_formed = [&](const KeySlot &slot, uint16_t &a, uint8_t max_group) {
    const uint8_t p0 = frame[4] ^ slot.key[0], p1 = frame[5] ^ slot.key[1], p2 = frame[6] ^ slot.key[2];
    a = static_cast<uint16_t>((high << 8) | p0);
    return p1 <= max_group && reply_kind_known_(p2 & 0x0f) && (3 + (p2 >> 4)) <= 18;
  };
  const KeySlot *used = nullptr;
  bool strong = false;
  int best = -1;
  for (const auto &slot : this->key_ring_) {
    uint8_t sum = h[0] + h[1] + h[2];
    for (size_t i = 0; i < 18; i++)
      sum += static_cast<uint8_t>(frame[4 + i] ^ slot.key[i & 3]);
    uint16_t a = 0;
    if (sum != want || !well_formed(slot, a, REPLY_GROUP_MAX_ASKED))
      continue;
    const uint8_t group = frame[5] ^ slot.key[1];
    const bool asked = this->query_outstanding_(a, slot.kvno);
    if (group > REPLY_GROUP_MAX && !asked)
      continue;
    // Two keys can both match by chance, and the wrong one then names a wrong light. An unlisted light counts as
    // listed on the base key, so an outstanding query decides first, group 0 second, the listed key third, slot
    // order last.
    const int rank = (asked ? 4 : 0) + (group == 0 ? 2 : 0) + (slot.kvno == this->light_kvno(a) ? 1 : 0);
    if (rank > best) {
      used = &slot;
      best = rank;
    }
    strong = true;
  }
  if (!used) {
    for (const auto &slot : this->key_ring_) {
      uint16_t a = 0;
      if (well_formed(slot, a, 0) && this->query_outstanding_(a, slot.kvno)) {
        used = &slot;
        break;
      }
    }
  }
  if (!used) {
    // Length-valid but not accepted. Only counted, never logged: no byte of the frame, nothing derived from it and
    // no key material reaches the log or the status sensor.
    // - unvouched_replies: well formed under a key the bridge holds, without a matching checksum, and no outstanding
    //   query covers it (e.g. a light listed on key 2 answering on key 1, an unlisted light answering an "all lamps"
    //   query, a reply after the query expired);
    // - undecoded_replies: no key in the ring reads it (another mesh, a key we do not hold, or noise), including a
    //   nonzero byte 1 without a matching checksum.
    bool any_well_formed = false;
    for (const auto &slot : this->key_ring_) {
      uint16_t a = 0;
      if (well_formed(slot, a, 0)) {
        any_well_formed = true;
        break;
      }
    }
    if (any_well_formed)
      this->pairing_heard_.unvouched_replies++;
    else
      this->pairing_heard_.undecoded_replies++;
    return false;
  }
  uint8_t p[18];
  for (size_t i = 0; i < 18; i++)
    p[i] = frame[4 + i] ^ used->key[i & 3];
  const uint8_t n = p[2] >> 4, kind = p[2] & 0x0f;
  const uint16_t addr = static_cast<uint16_t>((high << 8) | p[0]);
  std::vector<uint8_t> data(p + 3, p + 3 + n);
  const char *what = kind == 0 ? "state" : kind == 1 ? "alexa" : kind == 10 ? "work time" : kind == 11 ? "state (11)"
                     : kind == 12 ? "colour timer" : kind == 13 ? "2.4G work time" : "unknown";
  if (used->kvno != this->light_kvno(addr))
    ESP_LOGW(TAG, "Light %u answered on key %u, but it is listed on key %u", addr, used->kvno, this->light_kvno(addr));
  // hdr0/seq: plain header bytes 0 and 1, to compare a reply's sequence number with the query's (QUERY seq=.. on air)
  // on hardware. Byte 2 is never logged (the log must not reveal key material).
  ESP_LOGI(TAG, "REPLY light=%u kvno=%u check=%s kind=%u (%s) data=%s hdr0=%02x seq=%u group=%u", addr, used->kvno,
           strong ? "sum" : "weak", kind, what, cmd::to_hex(data).c_str(), h[0], h[1], p[1]);
  if (strong && addr >= 1 && addr <= 255)
    this->reply_group_[addr] = static_cast<int8_t>(p[1]);  // before the callbacks, so they can read it
  this->reply_other_key_ = strong && used->kvno != this->light_kvno(addr);
  const uint8_t kvno = used->kvno;  // a callback may change the ring
  this->reply_callbacks_.call(addr, kind, data);
  this->link_reply_(addr, kind, h[1], strong ? kvno : 0);  // h[1]: the reply's sequence number (its repeats share it)
  this->query_retry_answered_(addr, kind, kvno);
  if (strong && kind == 0 && addr >= 1 && addr <= 255)
    this->report_answer_(static_cast<uint8_t>(addr), data, h[1], kvno);  // before the callbacks: lamp_answer_current()
  this->reply_check_callbacks_.call(addr, kind, data, strong);
  if (strong && kind == 12)
    this->timers_reply_(addr, kvno, data);  // fastcon_timers.cpp
  this->reply_other_key_ = false;
  if (this->delivery_on_ && strong)
    this->delivery_reply_(addr, kind, data, h[1]);  // fastcon_delivery.cpp: any state reply is the light's state
  return true;
}

}  // namespace fastcon
}  // namespace esphome
