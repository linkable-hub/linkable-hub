// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
// Copyright (c) 2025 brett-todd (esphome-fastcon fork, MIT)
// Copyright (c) 2025 scross01 (esphome-fastcon fork, MIT)
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
#include <algorithm>
#include <iterator>
#include <cstdint>
#include <cstring>
#ifdef USE_ESP32
#include <esp_attr.h>
#include <soc/soc_caps.h>
#endif
#include "esphome/core/component_iterator.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"
#include "esphome/components/light/color_mode.h"
#include "esphome/components/light/light_state.h"
#include "fastcon_color_helpers.h"
#include "fastcon_controller.h"
#include "protocol.h"
#include "version.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.controller";
static const uint32_t NO_KEY_LOG_MS = 60000;

void FastconController::queueCommand(uint32_t target, const std::vector<uint8_t> &data, bool required,
                                     uint32_t owner) {
  const auto group = std::move(this->queue_group_);  // for this frame, not for what a handler called here sends
  const auto selector = std::move(this->queue_selector_);
  this->queue_group_ = nullptr;
  this->queue_selector_ = nullptr;
  const auto asks = std::move(this->queue_asks_);
  const std::vector<uint8_t> *const expect = this->queue_expect_;
  this->queue_expect_ = nullptr;
  // Every action has checked for a key already, and 00000000 never gets into the ring. This is for what would forget that:
  // the frame is empty if the key it was made with is zeros, whichever key that was (frame_body).
  if (!this->has_key() || data.empty()) {
    if (this->no_key_logged_at_ == 0 || millis() - this->no_key_logged_at_ >= NO_KEY_LOG_MS) {
      this->no_key_logged_at_ = std::max<uint32_t>(millis(), 1);
      if (!this->no_key_("A command"))
        ESP_LOGW(TAG, "A command refused: its key is 00000000");
    }
    return;
  }
#ifdef USE_LIGHT_SHOWS
  // The bridge would stop sending to listen for the answer, and the answer would only be the show.
  if (asks != nullptr && this->show_refuses_("A question to the lamps"))
    return;
#endif
  // Lights this packet commands: the scope's, else a single light ID target's own ID. Notified once per loop pass.
  std::vector<uint8_t> lights = this->commanding_lights_;
  if (lights.empty() && target >= 1 && target <= 255)
    lights.push_back(static_cast<uint8_t>(target));
  // Handlers called from here may send commands of their own: those are neither an identify job's nor settings.
  const bool identify = this->identify_sending_, settings = this->settings_command_;
  this->identify_sending_ = this->settings_command_ = false;
  const bool resend = this->delivery_resending_, outer_resend = this->notifying_resend_;
  this->delivery_resending_ = false;
  // Delivery manager: any other command for a light replaces its pending delivery (latest wins).
  if (this->delivery_on_ && !this->delivery_sending_ && !lights.empty())
    this->delivery_superseded_(lights);
  // Questions about a light are about the state before this command. The delivery manager's own resends keep theirs.
  const bool replaces = !settings && !lights.empty();
  if (replaces && !this->delivery_sending_)
    this->query_retry_commanded_(lights);
  if (replaces && !identify)
    this->identify_commanded_(lights);
  if (identify && (this->identify_now_.empty() || this->identify_now_.front() != target)) {
    this->identify_sending_ = true;
    this->delivery_resending_ = resend;
    return;  // a handler just gave this light a newer command, or cancelled it
  }
  this->queue_.set_now(millis());
  const std::vector<uint8_t> replaced = replaces ? lights : std::vector<uint8_t>{};
  const auto notify =
      this->queue_.push(target, data, required, owner, std::move(lights), this->repeats_, !settings, group, selector,
                         asks.get());
  this->power_needed_ |= this->queue_.take_dropped();
  if ((this->reports_on_ || this->startup_) && !replaced.empty())
    this->report_commanded_(replaced, expect, resend);  // before the handlers: they may send newer commands
  this->notifying_resend_ = resend;
  for (uint8_t id : notify)
    this->light_commanded_callbacks_.call(id);
  for (uint8_t id : replaced)
    this->light_state_replaced_callbacks_.call(id);
  this->notifying_resend_ = outer_resend;
  this->delivery_resending_ = resend;
#ifdef USE_LIGHT_SHOWS
  if (this->show_ != nullptr && !replaced.empty())
    this->show_->lights_commanded(replaced);
#endif
  this->identify_sending_ = identify;
  this->settings_command_ = settings;
}

void FastconController::note_query_frame_(const std::vector<uint8_t> &frame, const std::vector<uint16_t> &lights) {
  this->queue_asks_.reset(new CommandQueue::Lights());
  for (uint16_t id : lights)
    if (id < this->queue_asks_->size())
      this->queue_asks_->set(id);
  if (this->is_query_frame_(frame))
    return;
  while (this->query_frames_.size() >= QUERY_FRAMES_MAX)
    this->query_frames_.pop_front();
  this->query_frames_.push_back(frame);
}

bool FastconController::is_query_frame_(const std::vector<uint8_t> &frame) const {
  return std::find(this->query_frames_.begin(), this->query_frames_.end(), frame) != this->query_frames_.end();
}

void FastconController::cancel_lights(const std::vector<uint8_t> &lights) {
  if (lights.empty())
    return;
  CommandQueue::Lights bits;
  for (uint8_t id : lights)
    bits.set(id);
  if (bits[0] && bits.count() > 1) {  // 0 says nothing about the lights named with it
    std::vector<uint8_t> named;
    std::copy_if(lights.begin(), lights.end(), std::back_inserter(named), [](uint8_t id) { return id != 0; });
    this->cancel_lights(named);
    this->cancel_lights({0});
    return;
  }
  if (this->delivery_on_)
    this->delivery_superseded_(lights);
  if (this->reports_on_ || this->startup_)
    this->report_commanded_(lights, nullptr, false);  // what the other bridge asked for is not known here
  this->query_retry_commanded_(lights);
  this->identify_commanded_(lights);
#ifdef USE_LIGHT_SHOWS
  if (this->show_ != nullptr)
    this->show_->lights_commanded(lights);
#endif
  if (!bits[0])
    this->power_needed_ |= bits;
  for (const auto &rest : this->queue_.cancel(bits))
    this->requeue_group_(*rest.group, bits, rest.order);
}

void FastconController::requeue_group_(const CommandQueue::Group &group, const CommandQueue::Lights &without,
                                       uint32_t order) {
  // Lights with a newer command need only the power command from this one: the newer command counts on it.
  CommandQueue::Group current{{}, {}, group.state, group.device_type, false};
  CommandQueue::Group stale{{}, {}, {}, group.device_type, true};
  for (uint8_t id : group.ids) {
    if (without[id])
      continue;
    const bool power = std::find(group.power.begin(), group.power.end(), id) != group.power.end();
    CommandQueue::Group &to = group.power_only || this->queue_.newer_queued(id, order) ? stale : current;
    if (!to.power_only || power)
      to.ids.push_back(id);
    if (power)
      to.power.push_back(id);
  }
  this->requeue_lights_(stale, order);
  this->requeue_lights_(current, order);
}

void FastconController::requeue_lights_(const CommandQueue::Group &group, uint32_t order) {
  if (group.ids.empty())
    return;
  const uint8_t repeats = group.power_only ? 1 : this->repeats_;
  if (group.ids.size() > 1) {
    this->queue_.insert(TARGET_TEMP_GROUP, ids_owner(group.ids), this->temp_group_packets_(group), repeats, order,
                        group.power_only, std::make_shared<CommandQueue::Group>(group));
    return;
  }
  const uint8_t id = group.ids[0];
  std::vector<CommandQueue::Packet> packets;
  if (!group.power.empty())
    packets.push_back({this->lamp_frame(id, {0x80}), true, false, {id}});
  if (!group.power_only)
    packets.push_back({this->lamp_frame(id, group.state), false, false, {id}});
  this->queue_.insert(id, id, std::move(packets), repeats, order, group.power_only, nullptr);
}

void FastconController::setup() {
  this->lamps_setup_();
  this->keys_setup_();
  this->report_setup_();
  this->link_stats_setup_();
  this->startup_setup_();
  if (this->pairing_mode_ != nullptr)
    this->pairing_mode_->begin();
}

void FastconController::dump_config() {
  ESP_LOGCONFIG(TAG, "FastCon BLE Controller:");
  if (!this->has_key())
    ESP_LOGCONFIG(TAG, "  Mesh key: none yet, nothing is sent to lamps (fastcon_set_key)");
  ESP_LOGCONFIG(TAG, "  Advertisement interval: %u-%u (x0.625ms)", adv_interval_min_, adv_interval_max_);
  ESP_LOGCONFIG(TAG, "  Advertisement duration: %ums, gap: %ums", adv_duration_, adv_gap_);
  ESP_LOGCONFIG(TAG, "  Repeats per packet: %u", repeats_);
  ESP_LOGCONFIG(TAG, "  Temporary group: up to %u selectors before a command for other lamps", group_selects_);
  if (radio_priority_) {
    ESP_LOGCONFIG(TAG, "  Radio priority: on (listen scan paused while sending, 100%% while idle)");
  }
  if (listen_priority_ms_ != 0) {
    ESP_LOGCONFIG(TAG, "  Listen priority: %ums", (unsigned) listen_priority_ms_);
  }
  if (echo_watch_) {
    ESP_LOGCONFIG(TAG, "  Echo watch: on (relay detection while listening)");
  }
  if (delivery_on_) {
    ESP_LOGCONFIG(TAG, "  Delivery: on (resends from %ums, doubling to every %ums, up to %ums, then every %ums, give up at %ums; "
                       "direct %ums)",
                  (unsigned) delivery_timing_.fast_interval_ms, (unsigned) delivery_backoff(delivery_timing_).gap,
                  (unsigned) delivery_fast_last(delivery_timing_),
                  (unsigned) delivery_timing_.slow_interval_ms, (unsigned) delivery_timing_.give_up_ms,
                  (unsigned) delivery_direct_window_ms_);
  }
  if (this->readback_)
    ESP_LOGCONFIG(TAG, "  Readback: on (this bridge asks the lamps of its lights for their state)");
  if (this->startup_ && this->startup_->size() > 0)
    ESP_LOGCONFIG(TAG, "  Ask after start: %u lamps", (unsigned) this->startup_->size());
  ESP_LOGCONFIG(TAG, "  Lamps known: %u (%s)", (unsigned) lamps_.size(), store_lamps_ ? "stored in flash" : "not stored");
}

bool FastconController::start_advertising_(const std::vector<uint8_t> &data) {
  if (data.empty())
    return true;  // made with a key of zeros, on a way past queueCommand: dropped
  esp_ble_adv_params_t adv_params = {
      .adv_int_min = adv_interval_min_,
      .adv_int_max = adv_interval_max_,
      .adv_type = ADV_TYPE_NONCONN_IND,
      .own_addr_type = BLE_ADDR_TYPE_PUBLIC,
      .peer_addr = {0x00, 0x00, 0x00, 0x00, 0x00, 0x00},
      .peer_addr_type = BLE_ADDR_TYPE_PUBLIC,
      .channel_map = ADV_CHNL_ALL,
      .adv_filter_policy = ADV_FILTER_ALLOW_SCAN_ANY_CON_ANY,
  };

  uint8_t adv_data_raw[31] = {0};
  uint8_t adv_data_len = 0;

  // Flags
  adv_data_raw[adv_data_len++] = 2;
  adv_data_raw[adv_data_len++] = ESP_BLE_AD_TYPE_FLAG;
  adv_data_raw[adv_data_len++] = ESP_BLE_ADV_FLAG_BREDR_NOT_SPT | ESP_BLE_ADV_FLAG_GEN_DISC;

  // Manufacturer data
  const size_t len = std::min<size_t>(data.size(), sizeof(adv_data_raw) - 7);
  adv_data_raw[adv_data_len++] = len + 3;
  adv_data_raw[adv_data_len++] = ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE;
  adv_data_raw[adv_data_len++] = MANUFACTURER_DATA_ID & 0xFF;
  adv_data_raw[adv_data_len++] = (MANUFACTURER_DATA_ID >> 8) & 0xFF;
  memcpy(&adv_data_raw[adv_data_len], data.data(), len);
  adv_data_len += len;

  if (this->before_advert_)
    this->before_advert_();  // another component's advert gives way (set_before_advert)
  esp_err_t err = esp_ble_gap_config_adv_data_raw(adv_data_raw, adv_data_len);
  if (err != ESP_OK) {
    if (this->adv_failures_ == 0)  // once, not on every retry
      ESP_LOGW(TAG, "Error setting raw advertisement data: %s; retrying", esp_err_to_name(err));
    return false;
  }
  err = esp_ble_gap_start_advertising(&adv_params);
  if (err != ESP_OK) {
    if (this->adv_failures_ == 0)
      ESP_LOGW(TAG, "Error starting advertisement: %s; retrying", esp_err_to_name(err));
    return false;
  }
  return true;
}

void FastconController::drop_stale_() {
  // Lights still get their latest state when the radio works again, however long that takes. A clock setting would be
  // wrong by then, and nobody waits for the answer to an old question any more. Waiting for a radio that works does not
  // count: many questions in a row take longer than that.
  if (millis() - this->refused_since_ <= REFUSED_MAX_AGE_MS)
    return;
  const auto targets = this->queue_.drop_stale(millis(), REFUSED_MAX_AGE_MS);
  if (targets.empty())
    return;
  ESP_LOGW(TAG, "The radio refuses to send: dropped %u waiting command(s) that set no light", (unsigned) targets.size());
  if (std::any_of(targets.begin(), targets.end(), is_clock_target_))
    this->clock_keeper_.reset();  // clock_keep sends the time again
}

void FastconController::loop() {
  const uint32_t now = millis();
  this->radio_scan_check_pending_(now);  // radio priority: a lost scan confirmation (no-op when off)
  if (this->pairing_)
    this->pairing_loop_(now);
  this->watch_loop_(now);
  if (this->pairing_mode_ != nullptr)
    this->pairing_mode_->tick(now);
  if (this->echo_watch_)
    this->echo_loop_(now);  // fastcon_echo.cpp: summaries of our frames leaving the echo ring
  this->lamps_loop_(now);
  if (this->delivery_on_)
    this->delivery_loop_(now);  // fastcon_delivery.cpp: resends, read-back queries, give-up
  this->keys_loop_(now);
  if (this->send_from_unsaved_ && static_cast<int32_t>(now - this->send_from_due_at_) >= 0)
    this->send_from_save_();
  this->query_retry_loop_(now);
  this->timers_loop_(now);
  this->link_stats_.expire(now);
  if (now - this->forgot_at_ >= CommandQueue::OLD_MS) {
    this->forgot_at_ = now;
    this->queue_.forget_old(now);
  }
  this->link_report_loop_();
  if (this->reports_on_ || this->entities_on_ || this->holding_ || this->startup_)
    this->report_loop_(millis());  // fastcon_report.cpp: lamp reports, light entities, and this bridge's own readback
  // Everything queued during one pass of the main loop (one write_state() call) is one submission; packets
  // queued after this point start a new one.
  this->queue_.next_tick();
  // ESPHome runs loop() every 16 ms, which makes about 74 ms of the 45 ms per frame. While something has not gone out
  // once yet, loop() comes without that pause. The repeats keep the slower pace: it spreads the copies a lamp gets.
  if (!this->quiet_ && this->adv_failures_ == 0 &&
      this->queue_.unsent_waiting_except([](const std::vector<uint8_t> &) { return false; }))
    this->fast_loop_.start();
  else
    this->fast_loop_.stop();
  switch (adv_state_) {
    case AdvertiseState::IDLE: {
      if (quiet_) {
        // Listening for a status reply. A retry's window gives way to anything else that waits. With query_listen the
        // question's own window gives way to a light command that has not gone out yet, unless listen_priority holds it.
        const bool give_way = quiet_soft_ ? this->queue_.others_waiting()
                                          : this->listen_until_answered_ && this->listen_priority_ms_ == 0 &&
                                                this->queue_.unsent_waiting_except(this->query_frame_test_());
        // The same for a light entity's own command while `delivery:` asks the lamps (fastcon_light_delivery.cpp).
        const bool light_waits = this->listen_priority_ms_ == 0 && this->light_command_waits_now_();
        if (now - quiet_start_ < quiet_ms_ && !give_way && !light_waits) {
          this->radio_scan_listen_(true);
          return;
        }
        quiet_ = false;
      }
      if (this->adv_failures_ > 0 && now - this->adv_failed_at_ < this->adv_retry_ms_()) {
        this->radio_scan_listen_(true);
        return;  // the radio just refused a frame: it stays first in line
      }
      if (this->adv_failures_ > 0)
        this->drop_stale_();
      if (this->radio_slot_hold_(now))
        return;  // radio priority: a paused scan gets a short listening slot (see fastcon_radio.cpp)
      // Listen priority: while light commands are held, only queries and query retries may go out.
      const bool hold = this->listen_priority_hold_(now);
      std::vector<uint8_t> data;
      bool waiting = this->queue_.peek(data, this->last_target_, hold ? this->query_frame_test_() : nullptr);
#ifdef USE_LIGHT_SHOWS
      const bool show_frame =
          !waiting && this->show_ != nullptr && this->queue_.empty() && this->show_->next_frame(now, data);
      waiting |= show_frame;
#endif
      if (!waiting) {
        if (this->queue_.empty()) {
          this->adv_failures_ = 0;  // nothing left to try the radio with, and clock_tick waits while it refuses
          this->numbers_idle_(now);
        }
        this->radio_scan_listen_(true);
        return;
      }
      this->radio_scan_pause_();  // radio priority: our frame gets the radio (no-op when off)
      if (!start_advertising_(data)) {
        this->adv_failed_at_ = now;
        if (this->adv_failures_ == 0)
          this->refused_since_ = now;
        if (this->adv_failures_ < 255)
          this->adv_failures_++;
        return;  // not counted as sent (e.g. Bluetooth is off): it goes out once the radio takes it
      }
      if (this->adv_failures_ > 1)
        ESP_LOGI(TAG, "Advertising works again");
      this->adv_failures_ = 0;
#ifdef USE_LIGHT_SHOWS
      if (show_frame)
        this->show_->frame_sent(now);
      else
#endif
        this->queue_.sent(millis());
      this->query_retry_on_air_(data, now);  // a query's retry clock starts when it first goes on air
      this->own_frames_.note_sent(data.data(), data.size(), now);  // relayed copies are not lamp traffic
      if (this->echo_watch_)
        this->echo_note_sent_(data, now);  // fastcon_echo.cpp: remember it while listening, to spot relayed copies
      this->link_on_air_(data, now);         // link statistics: a tracked query's first copy is on air
      // Only while the scanner listens (pairing_/listen): outside it the reply is dropped anyway.
      if (this->pairing_ && this->is_query_frame_(data)) {
        quiet_ = true;
        quiet_soft_ = is_query_retry_target(last_target_);
        quiet_start_ = now;
        quiet_ms_ = adv_duration_ + adv_gap_ + QUERY_LISTEN_MS;
        if (!this->is_ask_target_(this->last_target_)) {  // routine questions never hold a command back
          this->query_aired_ = true;
          this->query_aired_at_ = now;
        }
      }
      sent_count_++;
      adv_state_ = AdvertiseState::ADVERTISING;
      state_start_time_ = now;
      break;
    }
    case AdvertiseState::ADVERTISING: {
      if (now - state_start_time_ >= adv_duration_) {
        esp_ble_gap_stop_advertising();
        adv_state_ = AdvertiseState::GAP;
        state_start_time_ = now;
        this->radio_after_advert_();
      }
      break;
    }
    case AdvertiseState::GAP: {
      if (now - state_start_time_ >= adv_gap_) {
        adv_state_ = AdvertiseState::IDLE;
      }
      break;
    }
  }
}

bool FastconController::listen_priority_hold_(uint32_t now) {
  // Listen priority: after a query went on air during a listen (not pairing), waiting light commands are held
  // until listen_priority_ms_ after it, so the lamps' repeated replies are heard. While holding, queries and
  // query retries still go out (CommandQueue::pop's `only`).
  // prio_hold_start_ is when light commands were first held: while any light command stays queued (its repeats,
  // or new ones), holds end listen_priority_ms_ after that in total, however many queries go out in between.
  // The budget comes back only once no light command is queued.
  if (this->listen_priority_ms_ == 0)
    return false;
  if (!this->queue_.others_waiting_except(this->query_frame_test_())) {
    this->prio_holding_ = false;  // nothing to hold: the allowance is back
    return false;
  }
  if (!this->query_aired_)
    return false;
  if (!this->pairing_ || !this->listen_only_ || now - this->query_aired_at_ >= this->listen_priority_ms_) {
    this->query_aired_ = false;
    return false;
  }
  if (!this->prio_holding_) {
    this->prio_holding_ = true;
    this->prio_hold_start_ = now;
  }
  return now - this->prio_hold_start_ < this->listen_priority_ms_;
}

std::vector<uint8_t> FastconController::get_light_data(light::LightState *state) {
  // Lamps with a color temperature range have cold/warm white LEDs.
  return fastcon_light_data(state->current_values, state->get_traits().get_min_mireds() > 0.0f);
}

std::vector<uint8_t> FastconController::get_white_light_data(light::LightState *state) {
  // WHITE mode (RGBW lamps): as the app sends white, warm = cold = 127.
  return fastcon_light_data(state->current_values, false);
}

std::vector<uint8_t> FastconController::lamp_frame(uint32_t light_id, const std::vector<uint8_t> &light_data) {
  // Command 2 with the number of bytes that follow in the high half, the light ID, the light data; always 12 bytes.
  std::vector<uint8_t> payload{static_cast<uint8_t>((light_data.size() + 1) << 4 | 0x02), static_cast<uint8_t>(light_id)};
  payload.insert(payload.end(), light_data.begin(), light_data.end());
  payload.resize(12, 0);

#if ESPHOME_LOG_LEVEL >= ESPHOME_LOG_LEVEL_VERBOSE
  const auto hex_vec = vector_to_hex_string(payload);
  const std::string hex(hex_vec.begin(), hex_vec.end());
  ESP_LOGV(TAG, "Inner Payload v%s (%zu bytes): %s", FASTCON_VERSION, payload.size(), hex.c_str());
#endif

  return this->short_frame_(5, light_id, payload, true);
}

std::vector<uint8_t> FastconController::short_frame_(uint8_t type, uint32_t light_id, const std::vector<uint8_t> &payload,
                                                     bool forward) {
  const auto &key = this->frame_key_(light_id);
  return this->short_frame_with_key_(type, light_id, payload, forward, key, key[3]);
}

std::vector<uint8_t> FastconController::short_frame_with_key_(uint8_t type, uint32_t light_id,
                                                              const std::vector<uint8_t> &payload, bool forward,
                                                              const std::array<uint8_t, 4> &key, uint8_t key_check) {
  const FrameHeader header{type, static_cast<uint8_t>(light_id >> 8), forward && !this->forward_off_,
                           this->next_sequence_(), key_check};
  return prepare_payload({DEFAULT_BLE_FASTCON_ADDRESS.begin(), DEFAULT_BLE_FASTCON_ADDRESS.end()},
                         frame_body(header, key, payload));
}

// --- message numbers (fastcon_sequence.h) ---
static const uint32_t NUMBERS_PREF_HASH = 0x73657131;  // "seq1"
#if defined(USE_ESP32) && SOC_RTC_MEM_SUPPORTED
RTC_NOINIT_ATTR
#endif
volatile MessageNumbers::Rtc numbers_rtc;  // on a chip without RTC memory every restart counts as a power cut

uint8_t FastconController::next_sequence_() {
  if (this->sequence_ == 0 && !this->numbers_started_)
    this->numbers_start_();
  this->last_seq_ = this->sequence_;
  this->sequence_ = this->numbers_.after(this->sequence_);
  this->numbers_.keep(numbers_rtc, this->sequence_);
  return this->last_seq_;
}

void FastconController::numbers_start_() {
  // Before the first frame, so none is on air. A bridge that sends nothing writes nothing.
  this->numbers_started_ = true;
  MessageNumbers::Stored stored{};
  this->numbers_pref_ = global_preferences->make_preference<MessageNumbers::Stored>(NUMBERS_PREF_HASH);
  const bool found = this->numbers_pref_.load(&stored) && MessageNumbers::usable(stored);
  if (this->numbers_.resume(numbers_rtc, this->sequence_)) {
    ESP_LOGD(TAG, "Message numbers go on at %u", this->sequence_);
    if (found && stored.start == this->numbers_.start() && stored.gap == this->numbers_.gap())
      return;
  } else {
    this->sequence_ = found ? stored.start : random_uint32() % MessageNumbers::COUNT + 1;
    this->numbers_.begin(this->sequence_, found ? stored.gap : MessageNumbers::GAP + MessageNumbers::RECENT);
    ESP_LOGD(TAG, "Message numbers start at %u (%s)", this->sequence_, found ? "after a power cut" : "random");
  }
  this->numbers_unsaved_ = !this->numbers_save_(this->numbers_);
}

void FastconController::numbers_idle_(uint32_t now) {
  if (!this->numbers_unsaved_ && !this->numbers_.renewable()) {
    this->numbers_due_at_ = 0;
    return;
  }
  if (this->numbers_due_at_ == 0)
    this->numbers_due_at_ = std::max<uint32_t>(now, 1);
  if ((now - this->state_start_time_ < NUMBERS_QUIET_MS && now - this->numbers_due_at_ < NUMBERS_OVERDUE_MS) ||
      (this->numbers_tried_at_ != 0 && now - this->numbers_tried_at_ < NUMBERS_RETRY_MS))
    return;
#ifdef USE_LIGHT_SHOWS
  if (this->show_running_)
    return;  // even if it is quiet for a while
#endif
  const MessageNumbers numbers =
      this->numbers_.renewable() ? this->numbers_.renewed(this->sequence_) : this->numbers_;
  if (this->numbers_save_(numbers)) {
    this->numbers_ = numbers;
    this->numbers_.keep(numbers_rtc, this->sequence_);
    this->numbers_unsaved_ = false;
  }
}

bool FastconController::numbers_save_(const MessageNumbers &numbers) {
  const auto want = numbers.stored();
  this->numbers_pref_.save(&want);
  global_preferences->sync();
  // Read back: sync() also reports a failure of another component's preference, and this one is in flash then.
  MessageNumbers::Stored got{};
  const bool ok = this->numbers_pref_.load(&got) && MessageNumbers::usable(got) && got.start == want.start &&
                  got.gap == want.gap;
  this->numbers_tried_at_ = ok ? 0 : std::max<uint32_t>(millis(), 1);
  if (!ok)
    ESP_LOGW(TAG, "Could not store the message number in flash; trying again later");
  return ok;
}

} // namespace fastcon
} // namespace esphome
