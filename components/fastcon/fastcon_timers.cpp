// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Zoft123
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Reading and changing the timers stored in a lamp (color_timer lamps: 3 slots). One command replaces the whole list,
// so a change is always read, change one slot, write, read back: a lamp that doesn't answer the first read is never
// written, or the timers made in the app would be lost. Every further write starts from a fresh read too: a one-time timer
// that has run since the last read must not be switched on again.
#include "fastcon_controller.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.timers";
static const uint32_t TIMER_READ_MS = 6000;      // one question with its retries
static const uint32_t TIMER_SETTLE_MS = 1500;    // from a write to the question that checks it
static const uint32_t TIMER_VERIFY_MS = 4000;
static const uint32_t TIMER_COOLDOWN_MS = 3000;  // a lamp repeats a reply for about 2 s: an old copy must not be the next read
static const uint8_t TIMER_READS = 3, TIMER_WRITES = 4;

// Nothing was sent. Reported like every other result, so an automation that waits for it goes on.
void FastconController::timers_refused_(int32_t light_id, const char *why) {
  ESP_LOGW(TAG, "Timers of light %d: refused, %s", (int) light_id, why);
  this->timers_callbacks_.call(light_id, "refused", ColorTimerList{});
}

bool FastconController::timer_job_start_(const TimerJob &job) {
  const char *why = nullptr;
  if (!this->has_key())
    why = NO_KEY;
  else if (this->timer_job_.active)
    why = "another timer command is still running";
  else if (this->pairing_ && !this->listen_only_)
    why = "pairing is running";
#ifdef USE_LIGHT_SHOWS
  else if (this->show_running_)
    why = "a light show is running";
#endif
  if (why != nullptr) {
    this->timers_refused_(job.light, why);
    return false;
  }
  const uint32_t now = millis();
  this->timer_job_ = job;
  this->timer_job_.active = true;
  this->timer_job_.phase = TimerJob::Phase::READ;
  this->timer_job_.tries = 0;
  this->timer_job_.next = now;
  if (this->timer_job_ended_ && now - this->timer_job_end_ < TIMER_COOLDOWN_MS)
    this->timer_job_.next = this->timer_job_end_ + TIMER_COOLDOWN_MS;
  return true;
}

void FastconController::timers_read(int32_t light_id) {
  if (light_id < 1 || light_id > 4095) {
    this->timers_refused_(light_id, "light ID 1..4095");
    return;
  }
  TimerJob job;
  job.light = static_cast<uint16_t>(light_id);
  this->timer_job_start_(job);
}

void FastconController::timer_change_(int32_t light_id, int32_t slot, const ColorTimer &timer) {
  if (light_id < 1 || light_id > 4095 || slot < 1 || slot > static_cast<int32_t>(COLOR_TIMERS)) {
    this->timers_refused_(light_id, "light ID 1..4095, slot 1..3");
    return;
  }
  if (!this->allow_persistent_) {
    this->timers_refused_(light_id, "it changes stored lamp settings; set allow_persistent_commands: true to allow");
    return;
  }
  TimerJob job;
  job.light = static_cast<uint16_t>(light_id);
  job.slot = static_cast<uint8_t>(slot);
  job.timer = timer;
  this->timer_job_start_(job);
}

void FastconController::timer_set(int32_t light_id, int32_t slot, const std::string &time, bool on, bool daily,
                                  int32_t brightness, int32_t red, int32_t green, int32_t blue, int32_t warm,
                                  int32_t cold) {
  auto byte = [](int32_t v) { return v >= 0 && v <= 255; };
  ColorTimer t;
  t.enabled = true;
  t.on = on;
  t.daily = daily;
  if (!timer_time_parse(time, t.hour, t.minute)) {
    this->timers_refused_(light_id, "time must be HH:MM, 00:00 to 23:59");
    return;
  }
  if (on) {
    const bool color = red != 0 || green != 0 || blue != 0, white = warm != 0 || cold != 0;
    if (brightness < 1 || brightness > 127 || !byte(red) || !byte(green) || !byte(blue) || !byte(warm) || !byte(cold) ||
        color == white) {
      this->timers_refused_(light_id, "brightness 1..127, and either red, green, blue or warm, cold (0..255, not all 0)");
      return;
    }
    t.brightness = static_cast<uint8_t>(brightness);
    if (white) {
      t.white = true;
      t.a = static_cast<uint8_t>(cold);
      t.b = static_cast<uint8_t>(warm);
    } else {
      color_timer_set_rgb(t, static_cast<uint8_t>(red), static_cast<uint8_t>(green), static_cast<uint8_t>(blue));
    }
  }
  this->timer_change_(light_id, slot, t);
}

void FastconController::timer_clear(int32_t light_id, int32_t slot) {
  this->timer_change_(light_id, slot, ColorTimer{});
}

void FastconController::timer_job_end_with_(const char *result, const ColorTimerList &list) {
  const uint16_t light = this->timer_job_.light;
  this->timer_job_.active = false;
  this->timer_job_ended_ = true;
  this->timer_job_end_ = millis();
  ESP_LOGI(TAG, "Timers of light %u: %s", (unsigned) light, result);
  this->timers_callbacks_.call(light, result, list);
}

void FastconController::timer_ask_(uint32_t ms) {
  TimerJob &job = this->timer_job_;
  job.kvno = this->light_kvno(job.light);
  this->color_timer_query(job.light, ms / 1000);
}

void FastconController::timers_loop_(uint32_t now) {
  TimerJob &job = this->timer_job_;
  if (!job.active)
    return;
  // Pairing or a light show began: end here. During a show nothing is asked, and pairing may give the light ID to
  // another lamp, which must not get this lamp's list. A write that is already queued still goes out, but unchecked.
  bool interrupted = this->pairing_ && !this->listen_only_;
#ifdef USE_LIGHT_SHOWS
  interrupted |= this->show_running_;
#endif
  if (interrupted) {
    const uint32_t question = sdk_target_(cmd::color_timer_query(job.light));
    this->queue_.remove_targets([question](uint32_t t) { return t == question; });
    ESP_LOGW(TAG, "Timers of light %u: pairing or a light show began", (unsigned) job.light);
    return this->timer_job_end_with_(job.writes == 0 ? "no_answer" : "not_confirmed", ColorTimerList{});
  }
  if (static_cast<int32_t>(now - job.next) < 0)
    return;
  switch (job.phase) {
    case TimerJob::Phase::READ:
      if (job.tries++ >= TIMER_READS)
        return this->timer_job_end_with_(job.writes == 0 ? "no_answer" : "not_confirmed", ColorTimerList{});
      job.asked = true;
      job.next = now + TIMER_READ_MS;
      this->timer_ask_(TIMER_READ_MS);
      break;
    case TimerJob::Phase::WRITE:
      if (job.writes++ >= TIMER_WRITES)
        return this->timer_job_end_with_("not_confirmed", ColorTimerList{});
      job.phase = TimerJob::Phase::ASK;
      job.next = now + TIMER_SETTLE_MS;
      this->send_sdk_(cmd::color_timer_set(job.light, job.want));
      break;
    case TimerJob::Phase::ASK:
      job.phase = TimerJob::Phase::VERIFY;
      job.next = now + TIMER_VERIFY_MS;
      job.heard = false;
      this->timer_ask_(TIMER_VERIFY_MS);
      break;
    case TimerJob::Phase::VERIFY:
      // Not confirmed: read again before writing again. If the lamp did answer, wait until it stopped repeating that.
      job.phase = TimerJob::Phase::READ;
      job.asked = false;
      job.tries = 0;
      job.next = now + (job.heard ? TIMER_COOLDOWN_MS : 0);
      break;
  }
}

void FastconController::timers_reply_(uint16_t light, uint8_t kvno, const std::vector<uint8_t> &data) {
  TimerJob &job = this->timer_job_;
  ColorTimerList list;
  // On another key the same number is another lamp.
  if (!job.active || light != job.light || kvno != job.kvno || !color_timers_decode(data, list))
    return;
  const bool reading = job.phase == TimerJob::Phase::READ && job.asked;
  if (!reading && job.phase != TimerJob::Phase::VERIFY)
    return;
  if (job.slot == 0)
    return this->timer_job_end_with_("ok", list);
  ColorTimer &slot = list[job.slot - 1];
  // After a write, a one-time timer that has already run is confirmed too, unless the slot looked like that before.
  if (color_timer_same(slot, job.timer) || (job.writes > 0 && !job.was_done && color_timer_done(slot, job.timer)))
    return this->timer_job_end_with_("ok", list);
  if (!reading) {
    job.heard = true;
    return;
  }
  job.was_done = color_timer_done(slot, job.timer);
  slot = job.timer;
  job.want = color_timers_encode(list);
  job.phase = TimerJob::Phase::WRITE;
  job.next = millis();
}

}  // namespace fastcon
}  // namespace esphome
