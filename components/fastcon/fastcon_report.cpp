// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Lamp reports (fastcon_lamp_report.h) and the bridge's own readback (fastcon_readback.h): what goes into the table, when
// this bridge asks, and what holds the asking. Without on_lamp_report and readback there is no table and nothing is asked.
// Only status queries (kind 0) are ever sent. Which lamps each light entity has (on_light_entity) is told from here too,
// also without the other two.
//
// Its questions use a target of the queue's retry range, so they go out only when no command waits, and the pause after
// one ends as soon as a command is queued. Listen priority does not apply to them.
#include <algorithm>
#ifdef USE_ESP32
#include <esp_heap_caps.h>
#endif
#include "fastcon_controller.h"
#include "fastcon_types.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.report";

static const uint32_t STALE_MS = 3000;         // an answer this soon after a command may be from before it (state_reply_hold)
static const uint32_t STALE_OTHER_MS = 20000;  // the same for one the other bridge heard: it may have asked 15 s ago
static const int32_t ASK_LISTEN_S = 6;
static const uint32_t ASK_QUIET_MS = 1000;     // no question this soon after a command for any lamp
static const uint32_t HOLD_MAX_MS = 3600000;
static const uint32_t TIGHT_LOG_MS = 60000;

bool FastconController::in_light(uint8_t id) const {
  return this->has_light_entity(id) || this->light_board_.find(id) != nullptr;
}

bool FastconController::white_readable(uint8_t light) const {
  const LampInfo *info = this->find_lamp(light);
  uint16_t type = info != nullptr ? info->type_code : 0;
  if (type == 0) {
    const LampHeartbeat *heartbeat = this->get_lamp_heartbeat(light);
    type = heartbeat != nullptr ? heartbeat->type : 0;
  }
  if (type == 0) {
    const LightBoard::Lamp *grouped = this->light_board_.find(light);
    type = grouped != nullptr ? grouped->type_code : 0;
  }
  if (type == 0)
    return true;
  const FastconTypeClass cls = fastcon_type_class(type);
  return cls == FastconTypeClass::RGBW || cls == FastconTypeClass::RGBCW;
}

void FastconController::add_on_lamp_report_callback(std::function<void(const LampReport &)> &&cb) {
  this->reports_on_ = true;
  this->lamp_report_callbacks_.add(std::move(cb));
}

void FastconController::set_readback(uint32_t settle_ms, uint32_t poll_ms) {
  this->reports_on_ = true;
  this->readback_.reset(new Readback());
  this->readback_->setup(settle_ms, poll_ms, ASK_LISTEN_S * 1000 + 500);
}

// The table exists from the first use: light entities restore their state before or after this component's setup.
LampReports *FastconController::reports_table_() {
  if (this->reports_on_ && !this->reports_) {
    this->reports_.reset(new LampReports());
    this->reports_->set_white_readable([this](uint8_t id) { return this->white_readable(id); });
    this->reports_->set_listed_key([this](uint8_t id) { return this->light_kvno(id); });
  }
  return this->reports_.get();
}

void FastconController::report_setup_() {
  LampReports *reports = this->reports_table_();
  if (reports == nullptr)
    return;
  unsigned left_out = 0;
  for (int id = 1; id <= 255; id++) {
    if (!this->in_light(id))
      continue;
    if (!reports->add(id, millis()))
      left_out++;
    if (this->readback_)
      this->readback_->add_light(id);
  }
  if (left_out > 0)
    ESP_LOGW(TAG, "Lamp reports cover %u lamps: %u are left out", (unsigned) LampReports::LAMPS_MAX, left_out);
}

// The memory for the link statistics of the lamps known now, if this bridge will ask them by itself. Taken before Wi-Fi and
// the first connection, which need most of it.
void FastconController::link_stats_setup_() {
  if (!this->readback_ && !this->delivery_on_ && (!this->startup_ || this->startup_->size() == 0))
    return;
  size_t lamps = 0;
  for (int id = 1; id <= 255; id++)
    lamps += this->in_light(id) || this->find_lamp(id) != nullptr;
  this->link_stats_.reserve(lamps);
}

// ---- what goes into the table ---------------------------------------------------------------------------------------

void FastconController::report_commanded_(const std::vector<uint8_t> &lights, const std::vector<uint8_t> *data,
                                          bool resend) {
  const uint32_t now = millis();
  this->any_command_ = true;
  this->any_command_at_ = now;
  LampReports *reports = this->reports_table_();
  for (uint8_t id : lights) {
    if (reports != nullptr)
      reports->commanded(id, data, resend, now);
    if (this->readback_ && resend)
      this->readback_->resent(id, now);
    else if (this->readback_)
      this->readback_->commanded(id, now);
    if (this->startup_)
      this->startup_->commanded(id);
  }
}

void FastconController::lamp_shown(uint8_t id, const std::vector<uint8_t> &light_data) {
  if (LampReports *reports = this->reports_table_())
    reports->shown(id, light_data, millis());
}

void FastconController::report_question_(const std::vector<uint16_t> &lights, bool again) {
  const uint32_t now = millis();
  for (uint16_t id : lights) {
    if (id < 1 || id > 255)
      continue;
    if (this->reports_)
      this->reports_->question(id, again, false, now);
    if (this->ask_open_ && std::find(this->ask_ids_, this->ask_ids_ + this->ask_count_, id) != this->ask_ids_ + this->ask_count_)
      this->ask_open_ = false;  // on air
  }
}

void FastconController::listen_over_() {
  const uint32_t now = millis();
  this->link_stats_.stop_listening(LampReports::HEAR_MS, now);
  if (this->reports_)
    this->reports_->stop_listening(LampReports::HEAR_MS, now);
  if (this->readback_ && this->ask_listen_ && this->readback_->asked_within(LampReports::HEAR_MS, now))
    this->readback_->not_asked(now);
  if (this->startup_ && this->ask_listen_ && this->startup_->asked_within(LampReports::HEAR_MS, now))
    this->startup_->not_asked(now);
}

void FastconController::report_answer_(uint8_t light, const std::vector<uint8_t> &data, uint8_t seq,
                                       uint8_t key) {
  if (!this->reports_)
    return;
  const uint32_t now = millis();
  const bool counts =
      !this->light_recently_commanded(light, STALE_MS) && !this->reports_->commanded_within(light, STALE_MS, now);
  if (this->reports_->heard(light, fastcon_decode_state(data.data(), data.size()), this->current_reply_rssi(), seq,
                            counts, now, key) &&
      this->readback_)
    this->readback_->done(light);
}

void FastconController::remote_answer(uint8_t light, const std::vector<uint8_t> &data, int rssi, bool fresh) {
  if (!this->reports_ || light == 0)
    return;
  const uint32_t now = millis(), stale = fresh ? STALE_MS : STALE_OTHER_MS;
  const bool counts =
      !this->light_recently_commanded(light, stale) && !this->reports_->commanded_within(light, stale, now);
  if (this->reports_->heard_other(light, fastcon_decode_state(data.data(), data.size()), rssi, counts, now) &&
      this->readback_)
    this->readback_->done(light);
}

void FastconController::remote_question(const uint8_t *ids, size_t count) {
  if (this->reports_)
    for (size_t i = 0; i < count; i++)
      this->reports_->question(ids[i], false, true, millis());
}

bool FastconController::lamp_answer_current(uint8_t light) const {
  const auto *l = this->reports_ ? this->reports_->find(light) : nullptr;
  return l != nullptr && l->current;
}

// ---- events ---------------------------------------------------------------------------------------------------------

void FastconController::lamp_report(const std::vector<int32_t> &light_ids) {
  LampReports *reports = this->reports_table_();
  if (reports == nullptr && !this->entities_on_) {
    ESP_LOGW(TAG, "Lamp reports are off: none of on_lamp_report, on_light_entity and readback is configured");
    return;
  }
  if (reports != nullptr)
    reports->request(light_ids, millis());
  if (this->entities_on_)
    this->entity_left_ = this->lights_.size();  // the light entities first
}

void FastconController::announce() {
  if (this->reports_on_ || this->entities_on_)
    this->lamp_report({});
}

bool FastconController::report_pending_(uint8_t id) const {
  if (this->readback_elsewhere_())
    return this->pending_elsewhere_ && this->pending_elsewhere_(id);
  return this->readback_ && this->readback_->due(id);
}

EventRoom::Memory FastconController::memory_now_() {
#ifdef USE_ESP32
  // Not PSRAM: Wi-Fi and Bluetooth can't use it.
  static constexpr uint32_t CAPS = MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT;
  return {static_cast<uint32_t>(heap_caps_get_free_size(CAPS)),
          static_cast<uint32_t>(heap_caps_get_largest_free_block(CAPS))};
#else
  return {UINT32_MAX, UINT32_MAX};
#endif
}

bool FastconController::event_room(EventRoom::Kind kind) {
  const uint32_t now = millis();
  const bool go = this->event_room_.take(kind, now, this->memory_);
  if (!go && (!this->tight_told_ || now - this->tight_told_at_ >= TIGHT_LOG_MS)) {
    this->tight_told_ = true;
    this->tight_told_at_ = now;
    [[maybe_unused]] const auto memory = this->memory_();
    ESP_LOGD(TAG, "Little memory is free (%u bytes, at most %u in one piece): events for Home Assistant wait",
             (unsigned) memory.free, (unsigned) memory.block);
  }
  return go;
}

// True: the turn was used.
bool FastconController::light_entity_next_(uint32_t now) {
  if (now - this->entity_at_ < LampReports::EVENT_GAP_MS)
    return true;
  this->entity_turn_ %= this->lights_.size();
  // Describing a light takes memory: not while there is no room, and not again and again while it waits for its turn.
  if ((this->entity_waits_ || this->event_room_.closed(now, this->memory_)) && !this->event_room(EventRoom::LIGHT))
    return false;
  LightEntityReport r;
  const bool tell = this->lights_[this->entity_turn_](r);  // false: an internal light, which takes no turn
  if (tell && !this->entity_waits_ && !this->event_room(EventRoom::LIGHT)) {
    this->entity_waits_ = true;
    return false;
  }
  this->entity_waits_ = false;
  this->entity_at_ = now;
  this->entity_turn_++;
  this->entity_left_--;
  if (tell)
    this->light_entity_callbacks_.call(r);
  return true;
}

void FastconController::report_loop_(uint32_t now) {
  if (this->any_command_ && now - this->any_command_at_ >= ASK_QUIET_MS)
    this->any_command_ = false;
  if (this->holding_ && static_cast<int32_t>(now - this->hold_until_) >= 0)
    this->holding_ = false;
  this->startup_loop_(now);
  this->readback_loop_(now);
  if (this->entity_left_ > 0 && this->light_entity_next_(now))
    return;
  if (!this->reports_)
    return;
  const uint8_t id = this->reports_->next(now, [this](uint8_t light) { return this->report_pending_(light); });
  if (id != 0 && !this->event_room(EventRoom::LAMP)) {
    this->reports_->not_now();
  } else if (id != 0) {
    LampReport r = this->reports_->take(id, this->report_pending_(id), now);
    if (this->startup_ && this->startup_->has(id))
      r.known = this->state_known(id) ? "true" : "false";
    this->lamp_report_callbacks_.call(r);
  }
}

// ---- asking ---------------------------------------------------------------------------------------------------------

void FastconController::readback_loop_(uint32_t now) {
  if (!this->readback_ && (!this->startup_ || (!this->ask_listen_ && this->startup_->idle(now))))
    return;
  if (this->readback_)
    this->readback_->loop(now);
  if (this->ask_listen_ && !this->query_retry_listening_()) {
    this->ask_listen_ = false;
    this->ask_drop_(now);
  }
  if (!this->has_key() || this->ask_listen_ || this->asking_held() || this->readback_elsewhere_() || this->any_command_ || this->pairing_ ||
      this->external_scan_busy_now_() || !this->queue_.empty() || this->adv_failures_ > 0)
    return;
  uint8_t ids[ASK_MAX];
  const auto skip = [this](uint8_t id) {
    return this->light_recently_commanded(id, STALE_MS) ||  // the answer would come too early
           std::any_of(this->deliveries_.begin(), this->deliveries_.end(),
                       [id](const Delivery &d) { return d.light == id; });  // the delivery manager is asking it
  };
  const bool startup = this->startup_ && !this->startup_waits_();
  uint8_t n = startup ? this->startup_->next(now, ids, ASK_MAX, skip) : 0;  // first the lamps nobody heard yet
  bool after_start = n > 0;
  if (n == 0 && this->readback_)
    n = this->readback_->next(now, ids, ASK_MAX, skip);
  if (n == 0 && startup && !this->updating_()) {  // last those that were silent all along
    n = this->startup_->next_late(now, ids, ASK_MAX, skip);
    after_start = n > 0;
  }
  if (after_start)
    this->startup_->asked(ids, n, now, ASK_LISTEN_S * 1000 + 500);
  if (n == 0)
    return;
  const std::vector<int32_t> ask(ids, ids + n);
  std::copy(ids, ids + n, this->ask_ids_);
  this->ask_count_ = n;
  this->ask_open_ = true;
  if (this->readback_)
    this->readback_->asked(this->ask_ids_, this->ask_count_, now);
  this->delivery_query_target_ = TARGET_ASK;
  this->query_state_queue_(ask, 0);
  this->delivery_query_target_ = 0;
  this->listen_for_replies_(ASK_LISTEN_S, false, true);
  this->ask_listen_ = true;
  this->ask_until_ = this->pairing_until_;
}

// A question that never went out counts for nothing; it is asked again later.
void FastconController::ask_drop_(uint32_t now) {
  this->queue_.remove_targets([](uint32_t t) { return t == TARGET_ASK; });
  if (this->ask_open_ && this->readback_)
    this->readback_->not_asked(now);
  if (this->ask_open_ && this->startup_)
    this->startup_->not_asked(now);
  this->ask_open_ = false;
}

bool FastconController::is_ask_target_(uint32_t target) const {
  if (target == TARGET_ASK)
    return true;
  return std::any_of(this->query_retry_list_.begin(), this->query_retry_list_.end(), [&](const QueryRetry &e) {
    return e.routine && this->query_retry_target_(e) == target;
  });
}

void FastconController::hold_asking(uint32_t ms) {
  if (ms == 0)
    return;
  const uint32_t until = millis() + std::min(ms, HOLD_MAX_MS);
  if (!this->holding_ || static_cast<int32_t>(until - this->hold_until_) > 0)
    this->hold_until_ = until;
  if (this->holding_)
    return;
  this->holding_ = true;
  this->stop_asking_();
}

void FastconController::stop_asking_() {
  // What is waiting to be asked, by this readback or the delivery manager, is asked after the hold.
  this->ask_drop_(millis());
  this->query_retry_cancel_();
  this->listen_until_answered_ = false;  // no retry left doesn't mean answered: a listen of query_listen goes on
  this->delivery_hold_queries_();
  this->quiet_soft_ = true;  // a pause for an answer ends when a command waits
  this->query_aired_ = false;  // and so does listen priority
  if (this->routine_listen_())
    this->pairing_until_ = this->ask_until_ = millis();  // its own listen is over
}

}  // namespace fastcon
}  // namespace esphome
