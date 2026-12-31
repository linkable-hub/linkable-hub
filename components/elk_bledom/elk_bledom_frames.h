// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Pure helpers for the MELK component: no ESPHome or ESP-IDF types, so they can be tested on the host
// (tests/elk_bledom/frames_test.cpp). Frame layouts: docs/protocols/elk_bledom.md.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <deque>
#include <string>
#include <vector>

namespace esphome {
namespace elk_bledom {

// Lower case, no separators. Our own: ESPHome 2026.12 dropped its format_hex().
inline std::string to_hex(const uint8_t *data, size_t len) {
  static const char DIGITS[] = "0123456789abcdef";
  std::string s;
  s.reserve(len * 2);
  for (size_t i = 0; i < len; i++) {
    s += DIGITS[data[i] >> 4];
    s += DIGITS[data[i] & 0x0f];
  }
  return s;
}

// Job tags. 0 = never coalesced (raw API writes and reads). The light platform uses ELK_BLEDOM_TAG_LIGHT.
static const uint8_t ELK_BLEDOM_TAG_NONE = 0;
static const uint8_t ELK_BLEDOM_TAG_LIGHT = 1;
static const uint8_t ELK_BLEDOM_TAG_BRIGHTNESS = 2;  // brightness-only update while a lamp effect runs
static const uint8_t ELK_BLEDOM_TAG_KEEPALIVE = 3;   // empty job: reconnect to the kept lamp (idle_timeout 0)

// What a light state means for the lamp: color channels unscaled (ESPHome's RGB values times color_brightness,
// NOT times brightness: dimming is done by the lamp's brightness frame, verified on hardware 2026-12-20) and the
// brightness percent (at least 1 while on).
struct ElkBledomSnap {
  uint8_t r{0}, g{0}, b{0}, pct{0};
  bool operator==(const ElkBledomSnap &o) const { return r == o.r && g == o.g && b == o.b && pct == o.pct; }
  bool same_color(const ElkBledomSnap &o) const { return r == o.r && g == o.g && b == o.b; }
};

// One request: frames to write and/or one read of FFF3, for one lamp.
// A light-state job (light = true) carries the desired state instead of frames: its frames are chosen when it
// starts on a live connection, from what the bridge last sent on that connection (elk_bledom_state_frames).
struct ElkBledomJob {
  uint8_t mac[6];
  std::vector<std::vector<uint8_t>> frames;
  bool read{false};
  uint8_t tag{ELK_BLEDOM_TAG_NONE};
  uint8_t attempts{0};  // connection attempts used for this job
  size_t next{0};       // next frame to write; reset on reconnect so a retry resends the whole sequence
  bool light{false};    // light-state job: frames are planned from `on` and `snap`
  bool on{false};
  ElkBledomSnap snap{};
  bool planned{false};  // frames chosen / job started on this connection; reset on reconnect and on replace
  bool fade_end{false}; // the final write of a transition: dropped if exactly this state was already sent on this link
};

enum class ElkBledomEnqueue { ADDED, REPLACED, FULL };

// Queue a job. A job with a non-zero tag replaces the frames of the LATEST job for the same lamp when that job has
// the same tag, is not a read and has not written anything yet (next == 0): only the newest desired state per lamp
// is sent. Replacing resets attempts and next (a fresh state gets a fresh connect budget). Ordering rule: if any
// other job for that lamp (a raw write, a read, another tag) was queued after the match, nothing is replaced and the
// new job queues at the back, so a later raw write can never end up overriding a newer light state. A job that
// already wrote a frame is never touched either.
inline ElkBledomEnqueue elk_bledom_enqueue(std::deque<ElkBledomJob> &q, ElkBledomJob &&job, size_t max_jobs) {
  if (job.tag != ELK_BLEDOM_TAG_NONE && !job.read) {
    for (auto it = q.rbegin(); it != q.rend(); ++it) {
      if (memcmp(it->mac, job.mac, 6) != 0) continue;
      if (it->tag == job.tag && !it->read && it->next == 0) {
        it->frames = std::move(job.frames);
        it->light = job.light;
        it->on = job.on;
        it->snap = job.snap;
        it->planned = false;
        it->fade_end = job.fade_end;
        it->attempts = 0;
        it->next = 0;
        return ElkBledomEnqueue::REPLACED;
      }
      break;  // the latest job for this lamp can't be replaced
    }
  }
  if (q.size() >= max_jobs) return ElkBledomEnqueue::FULL;
  q.push_back(std::move(job));
  return ElkBledomEnqueue::ADDED;
}

// Move every job for one lamp behind the jobs for other lamps, keeping the order within each lamp. Used after a failed
// connect: elk_bledom_enqueue gives a replaced job a fresh connect budget, so a lamp that is switched off but keeps getting
// commands would otherwise stay at the front and block all other lamps.
inline void elk_bledom_yield_lamp(std::deque<ElkBledomJob> &q, const uint8_t mac[6]) {
  std::stable_partition(q.begin(), q.end(), [mac](const ElkBledomJob &j) { return memcmp(j.mac, mac, 6) != 0; });
}

// "BE:28:4A:00:00:00" -> 6 bytes. False on anything else.
inline bool elk_bledom_parse_mac(const std::string &s, uint8_t out[6]) {
  unsigned v[6];
  char extra;
  if (sscanf(s.c_str(), "%2x:%2x:%2x:%2x:%2x:%2x%c", &v[0], &v[1], &v[2], &v[3], &v[4], &v[5], &extra) != 6)
    return false;
  for (int i = 0; i < 6; i++)
    out[i] = v[i];
  return true;
}

inline uint8_t elk_bledom_u8(float v01) {  // 0..1 -> 0..255, rounded and clamped
  if (!(v01 > 0.0f)) return 0;
  if (v01 >= 1.0f) return 255;
  return (uint8_t) std::lround(v01 * 255.0f);
}

inline uint8_t elk_bledom_percent(float v01, bool min_one) {  // 0..1 -> 0..100
  uint8_t p = 0;
  if (v01 >= 1.0f) p = 100;
  else if (v01 > 0.0f) p = (uint8_t) std::lround(v01 * 100.0f);
  if (min_one && p == 0) p = 1;
  return p;
}

inline std::vector<uint8_t> elk_bledom_frame_power(bool on) {
  if (on) return {0x7E, 0x04, 0x04, 0xF0, 0x00, 0x01, 0xFF, 0x00, 0xEF};
  return {0x7E, 0x04, 0x04, 0x00, 0x00, 0x00, 0xFF, 0x00, 0xEF};
}
inline std::vector<uint8_t> elk_bledom_frame_rgb(uint8_t r, uint8_t g, uint8_t b) {
  return {0x7E, 0x07, 0x05, 0x03, r, g, b, 0x10, 0xEF};
}
inline std::vector<uint8_t> elk_bledom_frame_brightness(uint8_t percent) {  // 0..100
  if (percent > 100) percent = 100;
  return {0x7E, 0x04, 0x01, percent, 0x01, 0xFF, 0xFF, 0x00, 0xEF};
}
inline std::vector<uint8_t> elk_bledom_frame_scene(uint8_t n) {  // 1..28
  if (n < 1) n = 1;
  if (n > 28) n = 28;
  return {0x7E, 0x05, 0x31, n, 0x07, 0xFF, 0xFF, 0x01, 0xEF};
}
inline std::vector<uint8_t> elk_bledom_frame_symphony(uint8_t n) {  // 1..212
  if (n < 1) n = 1;
  if (n > 212) n = 212;
  return {0x7E, 0x05, 0x03, n, 0x06, 0xFF, 0xFF, 0x00, 0xEF};
}
inline std::vector<uint8_t> elk_bledom_frame_speed(uint8_t percent) {  // 0..100
  if (percent > 100) percent = 100;
  return {0x7E, 0x04, 0x02, percent, 0xFF, 0xFF, 0xFF, 0x00, 0xEF};
}

inline ElkBledomSnap elk_bledom_snap(float red, float green, float blue, float brightness, float color_brightness) {
  ElkBledomSnap s;
  s.r = elk_bledom_u8(red * color_brightness);
  s.g = elk_bledom_u8(green * color_brightness);
  s.b = elk_bledom_u8(blue * color_brightness);
  s.pct = elk_bledom_percent(brightness, true);
  return s;
}

// What the bridge last sent to the lamp it is connected to. valid = false means "unknown": nothing sent yet on
// this connection, a raw write / effect / brightness-only frame was sent since, or a job failed part-way.
// The controller resets it on every connect and disconnect, so a reconnect always resends the full state
// (the lamp may have been changed meanwhile by its RF remote or app, or power-cycled).
struct ElkBledomLanded {
  bool valid{false};
  bool on{false};
  ElkBledomSnap snap{};
};

// Frames for a light state, given what was last sent on this connection.
// - Off: power off (always sent; harmless if the lamp is already off).
// - On while the lamp is off or its state is unknown: power on, color, brightness. Power on goes first: the
//   official app always sends it before a color after an off (captures), and nothing shows that a color frame
//   alone turns the lamp on.
// - On while the lamp is known to be on: only what changed, color first (the visible change), then brightness.
//   No single frame carries both: byte 7 of the color frame is a mode (10 RGB, 20 HSV), and the app itself
//   sends color and brightness as separate frames.
// - The same state commanded again: the full sequence. The bridge can't see changes made with the lamp's RF
//   remote or app, so re-asserting a state from Home Assistant must be able to repair the lamp.
inline std::vector<std::vector<uint8_t>> elk_bledom_state_frames(const ElkBledomLanded &was, bool on, const ElkBledomSnap &s) {
  if (!on) return {elk_bledom_frame_power(false)};
  if (!was.valid || !was.on)
    return {elk_bledom_frame_power(true), elk_bledom_frame_rgb(s.r, s.g, s.b), elk_bledom_frame_brightness(s.pct)};
  std::vector<std::vector<uint8_t>> f;
  if (!s.same_color(was.snap)) f.push_back(elk_bledom_frame_rgb(s.r, s.g, s.b));
  if (s.pct != was.snap.pct) f.push_back(elk_bledom_frame_brightness(s.pct));
  if (f.empty()) return {elk_bledom_frame_power(true), elk_bledom_frame_rgb(s.r, s.g, s.b), elk_bledom_frame_brightness(s.pct)};
  return f;
}

// Full frames for a state (no knowledge of the lamp): off = power off; on = power on, color, brightness.
inline std::vector<std::vector<uint8_t>> elk_bledom_light_frames(bool on, const ElkBledomSnap &s) {
  return elk_bledom_state_frames(ElkBledomLanded{}, on, s);
}

// What the bridge knows about the lamp once `job` has been fully written. A light-state job sets the state;
// any other job that wrote frames (raw write, effect, brightness-only during an effect) makes it unknown;
// a read or an empty job changes nothing.
inline ElkBledomLanded elk_bledom_landed_after(const ElkBledomJob &job, const ElkBledomLanded &was) {
  if (job.light) {
    ElkBledomLanded l;
    l.valid = true;
    l.on = job.on;
    l.snap = job.snap;
    return l;
  }
  if (!job.frames.empty()) return ElkBledomLanded{};
  return was;
}

// The last command that went out whole to one lamp since boot, kept across connections (the self-test puts it back).
// It is what the bridge sent, not what the lamp shows: its remote, its app or a power cut can have changed it since.
// STATE: a light state. EFFECT: a lamp effect. NONE: nothing sent, a raw write, or a command that stopped part-way.
enum class ElkBledomSentKind : uint8_t { NONE, STATE, EFFECT };
struct ElkBledomSent {
  uint8_t mac[6]{};
  ElkBledomSentKind kind{ElkBledomSentKind::NONE};
  bool on{false};
  ElkBledomSnap snap{};
};

// What a finished job leaves as the last command. A brightness-only job goes out while an effect runs and leaves it
// running.
inline ElkBledomSentKind elk_bledom_sent_kind(const ElkBledomJob &job, ElkBledomSentKind was) {
  if (job.light) return ElkBledomSentKind::STATE;
  if (job.tag == ELK_BLEDOM_TAG_LIGHT) return ElkBledomSentKind::EFFECT;
  if (job.tag == ELK_BLEDOM_TAG_BRIGHTNESS && was == ElkBledomSentKind::EFFECT) return was;
  return ElkBledomSentKind::NONE;
}

// A job starts on the current connection: choose a light-state job's frames from what was last sent, and forget
// the lamp's state before any other frames (raw write, effect, brightness-only) go out.
// Returns false when the job has nothing to send (no frames): a transition's final write (fade_end) whose state
// was already sent on this link (writes have no response, so a silently dead link is not detected). The decision uses what was sent on this link, not what was commanded, so a step that
// failed or was dropped (write_failed, queue_full) is repaired by the final write.
inline bool elk_bledom_plan_job(ElkBledomJob &job, ElkBledomLanded &landed) {
  job.planned = true;
  if (job.light) {
    bool there = landed.valid && landed.on == job.on && (!job.on || landed.snap == job.snap);
    if (job.fade_end && there) {
      job.frames.clear();
      return false;
    }
    job.frames = elk_bledom_state_frames(landed, job.on, job.snap);
    return true;
  }
  if (!job.frames.empty()) landed = ElkBledomLanded{};
  return true;
}

// Frame pacing: the next frame may go out once `spacing` ms passed since the previous write on this connection.
inline bool elk_bledom_write_due(uint32_t now, uint32_t last_write, uint32_t spacing) {
  return (uint32_t) (now - last_write) >= spacing;
}

// Idle disconnect. idle_timeout 0 = stay connected (never disconnect for idleness).
inline bool elk_bledom_idle_expired(uint32_t idle_timeout, uint32_t now, uint32_t last_activity) {
  return idle_timeout != 0 && (uint32_t) (now - last_activity) > idle_timeout;
}

// Stay-connected mode: delay before the next reconnect to the kept lamp after `failures` failed reconnects in a
// row. 1 s after a drop, doubling per failure, at most 60 s.
static const uint32_t ELK_BLEDOM_RECONNECT_MAX_MS = 60000;
inline uint32_t elk_bledom_reconnect_delay_ms(uint8_t failures) {
  if (failures >= 6) return ELK_BLEDOM_RECONNECT_MAX_MS;
  uint32_t d = 1000u << failures;
  return d > ELK_BLEDOM_RECONNECT_MAX_MS ? ELK_BLEDOM_RECONNECT_MAX_MS : d;
}

// Stay-connected mode: a link that has been usable this long counts as good, and clears the failure count.
static const uint32_t ELK_BLEDOM_LINK_GOOD_MS = 30000;

// Stay-connected mode: failed reconnects in a row after the link drops. A drop the bridge asked for changes
// nothing; a drop before the link was usable, or within ELK_BLEDOM_LINK_GOOD_MS of it becoming usable, is one more
// failure (a lamp that accepts the link and drops it at once must back off too); a drop after a good link
// starts over.
inline uint8_t elk_bledom_failures_after_drop(uint8_t failures, bool unexpected, bool was_ready, uint32_t held_ms) {
  if (!unexpected) return failures;
  if (was_ready && held_ms >= ELK_BLEDOM_LINK_GOOD_MS) return 0;
  return failures < 255 ? failures + 1 : 255;
}

// Stay-connected mode: reconnect now? Only with idle_timeout 0, a kept lamp, nothing queued and the backoff over.
inline bool elk_bledom_keepalive_due(uint32_t idle_timeout, bool have_kept_lamp, bool queue_empty, uint32_t now,
                               uint32_t reconnect_at) {
  return idle_timeout == 0 && have_kept_lamp && queue_empty && (int32_t) (now - reconnect_at) >= 0;
}

enum class ElkBledomAction { NOTHING, LIGHT_FRAMES, BRIGHTNESS_ONLY, END_EFFECT, OFF_END_EFFECT };

// Decide what write_state does. effect_active: a lamp effect is selected. effect_changed: the selected effect is not
// the one seen at the previous write (it was just started, its own frames were sent by ElkBledomEffect::start()).
// Same effect still running: a color change ends it (END_EFFECT: the caller sets the effect to None, and the
// resulting write sends power on + color + brightness); a brightness-only change sends just the brightness frame.
// is_on: the light's on/off state. Switched off while an effect is selected (ESPHome keeps the effect when a call sets
// brightness 0 without an explicit off): send power off and end the effect (review L7, 2026-12-20).
inline ElkBledomAction elk_bledom_light_action(bool effect_active, bool effect_changed, bool is_on, const ElkBledomSnap &prev,
                                    const ElkBledomSnap &now) {
  if (!effect_active) return ElkBledomAction::LIGHT_FRAMES;
  if (!is_on) return ElkBledomAction::OFF_END_EFFECT;
  if (effect_changed) return ElkBledomAction::NOTHING;
  if (!now.same_color(prev)) return ElkBledomAction::END_EFFECT;
  if (now.pct != prev.pct) return ElkBledomAction::BRIGHTNESS_ONLY;
  return ElkBledomAction::NOTHING;
}

// What ElkBledomLight::write_state does with one write. ESPHome calls write_state on every loop pass of a transition
// (fade, flash), and with 8-bit color and whole percents many passes repeat the previous state; since a
// repeated state is sent in full (it may be a fresh command meant to repair the lamp), those repeats must not
// be. same: on/off, color and brightness equal the previous write. transformer_active:
// LightState::is_transformer_active(). fading: per-light memory, true once a transition changed the state.
// - During a transition: changed states are sent (SEND), repeats are dropped (SKIP).
// - The first write after a transition that changed anything is its final write (FADE_END): the controller
//   drops it if exactly this state was already sent on this link, else sends it (a step failed or was dropped).
//   A transition that changed nothing was an explicit repeat command with a transition length: its final
//   write is a normal SEND, so the full state goes out once.
// - Otherwise (no transition): SEND, so an explicit repeat sends the full state.
enum class ElkBledomWrite { SEND, SKIP, FADE_END };
inline ElkBledomWrite elk_bledom_write_kind(bool same, bool transformer_active, bool &fading) {
  if (transformer_active) {
    if (same) return ElkBledomWrite::SKIP;
    fading = true;
    return ElkBledomWrite::SEND;
  }
  bool end_of_fade = fading;
  fading = false;
  return end_of_fade ? ElkBledomWrite::FADE_END : ElkBledomWrite::SEND;
}

// The previous write and this one carry the same lamp state (on/off, and color/brightness).
inline bool elk_bledom_same_write(bool on, const ElkBledomSnap &now, bool prev_on, const ElkBledomSnap &prev) {
  return on == prev_on && now == prev;
}

// Close the link after a failed write or read call? The stack returns ESP_ERR_INVALID_STATE when it has no
// connection for it (a dead link) and ESP_FAIL when L2CAP is congested (the link is fine). Close at once on a dead
// link, and after ELK_BLEDOM_WRITE_ERRORS_CLOSE failures in a row of any other kind. This holds in every mode: the idle
// timeout can't clean up a dead link, because commands that keep coming keep it from expiring.
static const uint8_t ELK_BLEDOM_WRITE_ERRORS_CLOSE = 3;
inline bool elk_bledom_close_after_write_error(bool invalid_state, uint8_t errors_in_a_row) {
  return invalid_state || errors_in_a_row >= ELK_BLEDOM_WRITE_ERRORS_CLOSE;
}

// Raw writes (the melk_write action) are checked against an ALLOWLIST unless allow_persistent_commands is true
// (default-deny, like FastCon's raw send_inner). In a plain 9-byte frame the command is byte 2 (`7E LL CC ..`), whatever
// LL is. Only the live commands below pass; everything else is refused: commands that change stored settings or the
// lamp clock (named in ELK_BLEDOM_GATED_COMMANDS so the log says what they are) and any command elk_bledom.md does not document.
// Scene DIY frames (LL `32` / `33` / `34`) carry data in byte 2 (a length, a color, a mode) and pass as a whole.
// A 21-byte AA..55 frame (the old encrypted variant) can't be decoded by this firmware, so it is always refused.
static const uint8_t ELK_BLEDOM_LIVE_COMMANDS[] = {
    0x01,  // brightness
    0x02,  // effect speed
    0x03,  // built-in effect
    0x04,  // power on / off
    0x05,  // RGB color
    0x31,  // built-in scene
    0x36,  // scene DIY support query (answer read from FFF3)
};
struct ElkBledomGatedCommand {
  uint8_t opcode;
  const char *name;
};
static const ElkBledomGatedCommand ELK_BLEDOM_GATED_COMMANDS[] = {
    {0x21, "pixel count"},  // 7E 07 21 LO HI 00 FF 00 EF, stored by the lamp (verified)
    {0x81, "wire order"},   // 7E 06 81 a b c FF 00 EF, stored; a wrong order swaps colors
    {0x83, "clock sync"},   // 7E 07 83 HH MM SS WD FF EF, sets the lamp clock its timers run on (as FastCon gates time sync)
};

// nullptr when the frame may be sent without allow_persistent_commands; else why not, written to `why` (for the log,
// e.g. "the pixel count command (0x21)", "an unknown command (0x99)", "an encrypted AA..55 frame"). `opcode` gets
// the refused command byte (0 for an allowed or encrypted frame).
inline const char *elk_bledom_gate_reason(const std::vector<uint8_t> &f, uint8_t &opcode, char *why, size_t why_len) {
  opcode = 0;
  if (f.size() == 21 && f[0] == 0xAA) {
    snprintf(why, why_len, "an encrypted AA..55 frame (its command can't be checked)");
    return why;
  }
  if (f.size() != 9 || f[0] != 0x7E) return nullptr;  // the parser accepts nothing else
  if (f[1] == 0x32 || f[1] == 0x33 || f[1] == 0x34) return nullptr;
  for (uint8_t live : ELK_BLEDOM_LIVE_COMMANDS)
    if (f[2] == live) return nullptr;
  opcode = f[2];
  for (const auto &g : ELK_BLEDOM_GATED_COMMANDS) {
    if (g.opcode == f[2]) {
      snprintf(why, why_len, "the %s command (0x%02X)", g.name, f[2]);
      return why;
    }
  }
  snprintf(why, why_len, "an unknown command (0x%02X)", f[2]);
  return why;
}

// Frames for a built-in effect: power on first (the light may be off), then the effect frame.
inline std::vector<std::vector<uint8_t>> elk_bledom_effect_frames(bool scene, uint8_t n) {
  return {elk_bledom_frame_power(true), scene ? elk_bledom_frame_scene(n) : elk_bledom_frame_symphony(n)};
}

}  // namespace elk_bledom
}  // namespace esphome
