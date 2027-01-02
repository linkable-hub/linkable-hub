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
#include "esphome/core/entity_base.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "esphome/core/version.h"
#include "esphome/components/light/light_state.h"
#include "fastcon_color_helpers.h"
#include "fastcon_controller.h"
#include "fastcon_light.h"
#include "fastcon_light_board.h"
#include "fastcon_state.h"
#include "version.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.light";

static const uint8_t KIND_CCT = 1;
static const uint8_t KIND_DIMMABLE = 2;

void FastconLight::set_controller(FastconController *c) {
  this->controller_ = c;
  if (c != nullptr)
    c->add_light([this](LightEntityReport &r) { return this->describe(r); });
  if (c != nullptr && this->light_id_ != 0)
    c->add_light_entity(this->light_id_);
}

void FastconLight::set_confirm(bool confirm) {
  if (confirm && this->controller_ != nullptr)
    this->controller_->confirm_light(this->light_id_);
}

void FastconLight::set_light_id(uint8_t id) {
  this->light_id_ = id;
  if (this->controller_ != nullptr && id != 0)
    this->controller_->add_light_entity(id);
}

// A write_state() carrying exactly the values just published from a reply is ESPHome applying them; it comes on
// the next loop, so a match is only trusted this long.
static const uint32_t REPLY_ECHO_WINDOW_MS = 1000;
static const uint32_t BLOCKED_LOG_INTERVAL_MS = 5000;  // an effect writes many times a second

void publish_light(light::LightState *state, const light::LightColorValues &values) {
  using light::ColorMode;
  // An effect and a transition length can't go in one call; ESPHome then takes the default transition, so that is 0 for
  // this call. Ending the effect with a call that says "off" would run the light's on_turn_off.
  const bool end_effect = values.is_on() && state->get_current_effect_index() != 0;
  const uint32_t default_transition = state->get_default_transition_length();
  auto call = state->make_call();
  if (end_effect) {
    state->set_default_transition_length(0);
    call.set_effect(static_cast<uint32_t>(0));
  } else {
    call.set_transition_length_if_supported(0);
  }
  call.set_state(values.is_on());
  if (values.is_on()) {
    const ColorMode mode = values.get_color_mode();
    call.set_color_mode(mode);
    call.set_brightness(values.get_brightness());
    if (mode == ColorMode::RGB || mode == ColorMode::RGB_WHITE || mode == ColorMode::RGB_COLD_WARM_WHITE) {
      call.set_color_brightness(values.get_color_brightness());
      call.set_rgb(values.get_red(), values.get_green(), values.get_blue());
    }
    if (mode == ColorMode::RGB_WHITE)
      call.set_white(values.get_white());
    if (mode == ColorMode::COLD_WARM_WHITE || mode == ColorMode::RGB_COLD_WARM_WHITE) {
      call.set_cold_white(values.get_cold_white());
      call.set_warm_white(values.get_warm_white());
    }
  }
  call.perform();
  if (end_effect)
    state->set_default_transition_length(default_transition);
}

void FastconLight::setup() {
  if (this->controller_ == nullptr)
    return;
  if (this->controller_->light_board().find(this->light_id_) != nullptr)  // in a group light
    this->controller_->light_board().add_on_show([this](uint8_t id, const light::LightColorValues &values) {
      if (id == this->light_id_)
        this->show_(values);
    });
  if (this->kind_ != KIND_DIMMABLE && this->light_id_ != 0 && this->controller_->lamp_router() != nullptr) {
    this->controller_->lamp_router()->add(this->light_id_, this->send_from_, this);
    this->controller_->send_from_restore(this->light_id_);
  }
  if (!this->state_from_replies_)
    return;
  this->controller_->startup_add_light(this->light_id_);
  this->controller_->set_reply_hold(this->light_id_, this->state_reply_hold_ms_);
  this->controller_->add_on_reply_check_callback(
      [this](uint16_t addr, uint8_t kind, const std::vector<uint8_t> &data, bool strong) {
        this->on_reply(addr, kind, data, strong);
      });
  // Every command the controller queues for this light (lamp_set, lamp_raw, identify, batch, temporary groups, SDK
  // effects...) or for a group / the whole mesh (id 0) starts the hold too.
  this->controller_->add_on_light_commanded_callback([this](uint8_t id) {
    if (id == this->light_id_ || id == 0)
      this->note_command_();
  });
}

void FastconLight::set_was_on_(bool on) {
  this->was_on_ = on;
  if (this->controller_ != nullptr)
    this->controller_->note_entity_on(this->light_id_, on);
}

void FastconLight::update_state(light::LightState *state) {
  this->write_pending_ = !this->applying_reply_;
  // Not a change someone asked for now: the steps of a transition or an effect.
  if (!this->applying_reply_ && this->controller_ != nullptr && !state->is_transformer_active() &&
      state->get_current_effect_index() == 0)
    this->controller_->light_board().changed(this->light_id_);
}

std::unique_ptr<light::LightTransformer> FastconLight::create_default_transition() {
  if (!this->applying_reply_ && this->controller_ != nullptr && this->state_ != nullptr &&
      this->state_->get_current_effect_index() == 0)
    this->controller_->light_board().changed(this->light_id_);
  return light::LightOutput::create_default_transition();
}

void FastconLight::show_(const light::LightColorValues &values) {
  if (this->state_ == nullptr)
    return;
  this->shown_after_start_();
  this->set_was_on_(values.is_on());
  if (!this->write_pending_ && !this->state_->is_transformer_active() && this->state_->get_current_effect_index() == 0 &&
      same_light(this->state_->remote_values, values))
    return;
  // An older change of this entity that is not written yet goes as well: the group's command is the newer one.
  this->applying_reply_ = true;
  publish_light(this->state_, values);
  this->applying_reply_ = false;
  this->reply_echo_ = this->state_->current_values;
  this->reply_echo_pending_ = true;
  this->reply_echo_at_ = millis();
}

void FastconLight::note_command_() {
  this->commanded_ = true;
  this->last_command_at_ = millis();
}

void FastconLight::start_lamp_effect(const char *preset, uint8_t speed) {
  if (this->kind_ != 0) {  // all lamp slots list the same effects
    ESP_LOGW(TAG, "Light %u: not a color lamp, it has no effects", (unsigned) this->light_id_);
    return;
  }
  this->lamp_effect_ = preset;
  this->lamp_effect_speed_ = speed;
  this->lamp_effect_sent_ = false;
  if (this->controller_ != nullptr)
    this->controller_->light_board().changed(this->light_id_);  // newer than a group light's command still waiting
}

void FastconLight::write_lamp_effect_(light::LightState *state) {
  const light::LightColorValues target = state->remote_values;
  if (this->lamp_effect_sent_) {
    // A new brightness, color or white while the effect runs: the lamp can't do both, so the effect ends here as it does
    // in the lamp. The next write sends the light's values.
    if (!same_light(target, this->lamp_effect_values_))
      publish_light(state, target);
    return;
  }
  this->lamp_effect_sent_ = true;
  this->lamp_effect_values_ = target;
  if (!this->controller_->light_effect(this->light_id_, this->lamp_effect_, this->lamp_effect_speed_))
    return;
  // The effect also turns the lamp on.
  this->set_was_on_(true);
  this->controller_->take_power_needed(this->light_id_);
  this->note_command_();
  this->shown_after_start_();
}

// The other bridge may not have sent the last command yet: an answer heard now can be from before it.
bool FastconLight::command_on_link_() const {
  return this->controller_ != nullptr && this->controller_->lamp_router() != nullptr &&
         this->controller_->lamp_router()->busy(this->light_id_);
}

// ---- after a start (ask_after_start, fastcon_startup.cpp) ----

uint32_t FastconLight::reply_hold_() const {
  return this->controller_ == nullptr ? this->state_reply_hold_ms_
                                      : std::max(this->state_reply_hold_ms_, this->controller_->startup_hold());
}

void FastconLight::heard_after_start_() {
  if (this->controller_ != nullptr)
    this->controller_->startup_heard(this->light_id_);
}

void FastconLight::shown_after_start_() {
  if (this->controller_ != nullptr)
    this->controller_->startup_shown(this->light_id_);
}

// The state ESPHome restored. Not what this lamp is expected to show if it is asked in a moment: then the entity follows
// the lamp.
void FastconLight::restored_shown_(light::LightState *state) {
  if (!this->state_from_replies_ || !this->controller_->asks_after_start())
    this->controller_->lamp_shown(this->light_id_, this->light_bytes_(state->current_values));
}

void FastconLight::on_reply(uint16_t addr, uint8_t kind, const std::vector<uint8_t> &data, bool strong) {
  // Only the RGBW and RGBCW layouts are verified (light.py refuses other types).
  if (!this->state_from_replies_ || this->state_ == nullptr || this->kind_ != 0)
    return;
  if (addr != this->light_id_ || kind != 0 || !strong)
    return;  // another lamp, another reply kind, or a reply without a matching checksum
  const FastconReportedState rep = fastcon_decode_state(data.data(), data.size());
  if (!rep.valid)
    return;
  // Hold: from queueing a command for this light until `hold` after its last copy went on air.
  const uint32_t hold = this->reply_hold_();
  // Not for a state that ends the pending command: someone else changed the lamp, and the bridge stops resending.
  const bool elsewhere = this->controller_ != nullptr && this->controller_->light_changed_elsewhere(this->light_id_, rep);
  if (!elsewhere && ((this->commanded_ && millis() - this->last_command_at_ < hold) ||
      (this->controller_ != nullptr && this->controller_->light_recently_commanded(this->light_id_, hold)))) {
    ESP_LOGV(TAG, "Light %u: reply within %u ms of a command, ignored", (unsigned) this->light_id_,
             (unsigned) hold);
    return;
  }
  // Whatever takes this answer for the lamp's state belongs below this line.
  if (this->command_on_link_())
    return;
  this->heard_after_start_();

  // A lamp that runs an effect reports the color it shows at that moment.
  if (this->lamp_effect_ != nullptr && rep.on)
    return;

  // The user changed the entity in this same loop pass and ESPHome has not called write_state yet: that command wins.
  // Before a transition's first step only the entity's target differs; is_transformer_active() follows a loop later.
  // The same during an effect, and after a lambda's call with set_publish(false), until the next normal change.
  if (this->write_pending_ || this->state_->is_transformer_active() ||
      this->state_->remote_values != this->state_->current_values)
    return;

  // What the lamp reports is what this entity now knows: a later turn-on sends the power command only if it is off. A
  // reply never takes back that someone else asked for the power command: it can be older than the switch-off.
  this->set_was_on_(rep.on);
  if (this->controller_ != nullptr && !rep.on)
    this->controller_->set_power_needed(this->light_id_, true);

  const light::LightColorValues &cur = this->state_->current_values;
  const bool on_differs = rep.on != cur.is_on();
  bool bri_differs = false, color_differs = false, to_white = false, to_rgb = false, whites_differ = false;
  if (rep.on)
    bri_differs = rep.bri7 != fastcon_bri7(cur.get_brightness());
  if (rep.on && this->supports_cwww_) {
    // One mode holds color and both whites. Compared with what this entity would send for its values: warm and cold are
    // sent as shares of 255, so other values can stand for the same light. All zero says nothing about the channels.
    if (rep.has_color || rep.warm != 0 || rep.cold != 0) {
      light::LightColorValues lit = cur;
      lit.set_state(true);
      const std::vector<uint8_t> ours = fastcon_light_data(lit, true);
      const bool other_mode = cur.get_color_mode() != light::ColorMode::RGB_COLD_WARM_WHITE;
      color_differs = other_mode || rep.blue != ours[1] || rep.red != ours[2] || rep.green != ours[3];
      whites_differ = other_mode || ((rep.warm != ours[4] || rep.cold != ours[5]) &&
                                     (rep.warm != to8(cur.get_warm_white()) || rep.cold != to8(cur.get_cold_white())));
    }
  } else if (rep.on) {
    // A lamp that is on and reports no color at all shows white; one that reports a color shows that color. An entity
    // with separate RGB and white modes (rgbw) follows it into the other mode.
    const light::ColorMode mode = cur.get_color_mode();
    const bool has_rgb = mode == light::ColorMode::RGB || mode == light::ColorMode::RGB_WHITE ||
                         mode == light::ColorMode::RGB_COLD_WARM_WHITE ||
                         mode == light::ColorMode::RGB_COLOR_TEMPERATURE;
    if (rep.has_color && has_rgb) {
      const float cb = cur.get_color_brightness();
      color_differs = rep.red != to8(cur.get_red() * cb) || rep.green != to8(cur.get_green() * cb) ||
                      rep.blue != to8(cur.get_blue() * cb);
    }
    // A light that was never on since the start has no mode yet.
    const bool no_mode = mode == light::ColorMode::UNKNOWN;
    to_white = !rep.has_color && (mode == light::ColorMode::RGB || no_mode) && this->color_interlock_;
    to_rgb = rep.has_color && (mode == light::ColorMode::WHITE || no_mode) && this->color_interlock_;
  }
  if (!on_differs && !bri_differs && !color_differs && !to_white && !to_rgb && !whites_differ)
    return;  // the entity already holds what the lamp reports

  auto call = this->state_->make_call();
  call.set_transition_length_if_supported(0);
  call.set_state(rep.on);
  if (bri_differs)
    call.set_brightness(fastcon_brightness_of(rep.bri7));
  if (to_white)
    call.set_color_mode(light::ColorMode::WHITE);
  if (to_rgb)
    call.set_color_mode(light::ColorMode::RGB);
  if (this->supports_cwww_ && (color_differs || whites_differ))
    call.set_color_mode(light::ColorMode::RGB_COLD_WARM_WHITE);
  if (whites_differ) {
    call.set_warm_white(rep.warm / 255.0f);
    call.set_cold_white(rep.cold / 255.0f);
  }
  if (color_differs && !rep.has_color) {
    call.set_color_brightness(0.0f);  // only white is lit
  } else if (color_differs || to_rgb) {
    const FastconRgb rgb = fastcon_rgb_of(rep);
    call.set_rgb(rgb.red, rgb.green, rgb.blue);
    call.set_color_brightness(rgb.color_brightness);
  }
  const light::LightColorValues before = this->state_->current_values;
  this->applying_reply_ = true;
  call.perform();
  this->applying_reply_ = false;
  ESP_LOGD(TAG, "Light %u state from lamp: %s bri=%u rgb=%02x%02x%02x white=%02x%02x (nothing sent)",
           (unsigned) this->light_id_, rep.on ? "on" : "off", (unsigned) rep.bri7, rep.red, rep.green, rep.blue,
           rep.warm, rep.cold);
  if (!(this->state_->current_values == before)) {
    this->reply_echo_ = this->state_->current_values;
    this->reply_echo_pending_ = true;
    this->reply_echo_at_ = millis();
  }
}

light::LightTraits FastconLight::get_traits() {
  light::LightTraits t;
  if (this->kind_ == KIND_DIMMABLE) {
    t.set_supported_color_modes({light::ColorMode::BRIGHTNESS});
    return t;
  }
  if (this->kind_ == KIND_CCT) {
    t.set_supported_color_modes({light::ColorMode::COLD_WARM_WHITE});
    t.set_min_mireds(153.0f);
    t.set_max_mireds(500.0f);
    return t;
  }
  if (this->color_interlock_) {
    if (this->supports_cwww_) {
      t.set_supported_color_modes({light::ColorMode::RGB, light::ColorMode::COLD_WARM_WHITE});
    } else {
      t.set_supported_color_modes({light::ColorMode::RGB, light::ColorMode::WHITE});
    }
  } else {
    if (this->supports_cwww_) {
      t.set_supported_color_modes({light::ColorMode::RGB_COLD_WARM_WHITE});
    } else {
      t.set_supported_color_modes({light::ColorMode::RGB_WHITE});
    }
  }

  if (this->supports_cwww_) {
    t.set_min_mireds(153.0f);
    t.set_max_mireds(500.0f);
  }
  
  return t;
}

std::vector<uint8_t> FastconLight::light_bytes_(const light::LightColorValues &values) const {
  if (this->kind_ == KIND_DIMMABLE) {
    // Brightness-only lamps take a single byte: 0x80 | brightness (7 bit), or 0 for off.
    if (!values.is_on())
      return {0x00};
    const uint8_t bri = static_cast<uint8_t>(std::min(values.get_brightness() * 127.0f + 0.5f, 127.0f));
    return {static_cast<uint8_t>(0x80 | (bri == 0 ? 1 : bri))};
  }
  // White mode of an RGBW lamp: as the app sends white, warm = cold = 127. Else lamps with a color temperature range have
  // cold/warm white LEDs.
  const bool white = values.get_color_mode() == light::ColorMode::WHITE;
  return fastcon_light_data(values, !white && (this->supports_cwww_ || this->kind_ == KIND_CCT));
}

bool FastconLight::describe(LightEntityReport &out) const {
  if (this->state_ == nullptr || this->state_->is_internal())
    return false;
#if ESPHOME_VERSION_CODE >= VERSION_CODE(2026, 11, 0)
  char name[ENTITY_NAME_BUF_SIZE];
  const StringRef name_ref = this->state_->get_name_to(name);
#else
  const StringRef name_ref = this->state_->get_name();
#endif
  char object_id[OBJECT_ID_MAX_LEN];
  const StringRef object_id_ref = this->state_->get_object_id_to(object_id);
  out.name.assign(name_ref.c_str(), name_ref.size());
  out.object_id.assign(object_id_ref.c_str(), object_id_ref.size());
#ifdef USE_DEVICES
  out.sub_device = std::to_string(this->state_->get_device_id());
#endif
  for (uint8_t id : this->lamps_())
    out.light_ids += (out.light_ids.empty() ? "" : ",") + std::to_string(id);
  out.group = this->lamps_().size() > 1;
  const LampRouter *router = this->controller_ == nullptr ? nullptr : this->controller_->lamp_router();
  if (router == nullptr)
    out.send_from_why = "no_link";
  else if (this->light_id_ != 0 && router->has(this->light_id_))
    out.send_from = router->elsewhere(this->light_id_) ? "other" : "this";
  else
    out.send_from_why = this->light_id_ == 0 ? "group" : "lamp_type";
  return true;
}

// The frames of a change were just queued: with `confirm: true` the lamp is asked whether it shows it.
void FastconLight::queued_(const std::vector<uint8_t> &light_bytes, bool with_power) {
  this->controller_->light_queued(this->light_id_, this->kind_, light_bytes, with_power,
                                  this->state_ != nullptr && this->state_->get_current_effect_index() != 0);
}

void FastconLight::back_without_key_(light::LightState *state, const light::LightColorValues &to) {
  if (this->blocked_logged_at_ == 0 || millis() - this->blocked_logged_at_ >= BLOCKED_LOG_INTERVAL_MS) {
    this->blocked_logged_at_ = std::max<uint32_t>(millis(), 1);
    ESP_LOGW(TAG, "Light command refused: %s", FastconController::NO_KEY);
  }
  publish_light(state, to);
}

void FastconLight::write_state(light::LightState *state) {
  this->write_pending_ = false;
  if (this->light_id_ == 0)
    return;  // an empty lamp slot: 0 would be every lamp
  if (this->controller_ == nullptr) {
    ESP_LOGW(TAG, "No controller bound; dropping command");
    return;
  }
  if (!this->controller_->has_key()) {
    if (this->first_write_) {
      this->keyless_values_ = state->remote_values;
    } else if (this->reply_echo_pending_ && state->current_values == this->reply_echo_) {
      this->reply_echo_pending_ = false;
      this->keyless_values_ = state->remote_values;  // put back below, or heard through the other bridge
      return;
    } else {
      this->applying_reply_ = true;
      this->back_without_key_(state, this->keyless_values_);
      this->applying_reply_ = false;
      this->reply_echo_ = state->current_values;
      this->reply_echo_pending_ = true;
      this->reply_echo_at_ = millis();
      return;
    }
  }
  // Before anything that sends, on any way. Only the first write goes on: it sends nothing.
  if (this->blocked_ != nullptr && !this->first_write_) {
    const bool echo = this->reply_echo_pending_;  // shows a reply: nobody asked for a command
    this->reply_echo_pending_ = false;
    if (!echo && (this->blocked_logged_at_ == 0 || millis() - this->blocked_logged_at_ >= BLOCKED_LOG_INTERVAL_MS)) {
      this->blocked_logged_at_ = millis();
      ESP_LOGW(TAG, "Light %u: nothing sent, %s", (unsigned) this->light_id_, this->blocked_);
    }
    return;
  }
  this->controller_->light_board().note(this->light_id_, state->remote_values);  // for the group lights it is in
#ifdef USE_LIGHT_SHOWS
  this->controller_->show_values(this->light_id_, this->kind_, state->current_values, this->supports_cwww_);
#endif

  // The first write is the state restored at boot. Sending it would switch every lamp whenever the
  // ESP32 restarts, so skip it (the lamps keep whatever state they are in).
  if (this->first_write_) {
    this->first_write_ = false;
    this->set_was_on_(state->current_values.is_on());
    if (this->lamp_effect_ != nullptr) {
      // ESPHome restored a running effect: the lamp still runs it. Not sent, and what the lamp reports can't be compared.
      this->lamp_effect_sent_ = true;
      this->lamp_effect_values_ = state->remote_values;
      return;
    }
    this->restored_shown_(state);
    return;
  }

  // ESPHome applying values just published from a lamp reply: the lamp already is in that state, send nothing.
  // The lamp's reported on/off is now what this side knows, so the next turn-on sends the power command.
  if (this->reply_echo_pending_) {
    this->reply_echo_pending_ = false;
    if (state->current_values == this->reply_echo_ && millis() - this->reply_echo_at_ < REPLY_ECHO_WINDOW_MS) {
      this->set_was_on_(state->current_values.is_on());
      return;
    }
  }

  if (this->lamp_effect_ != nullptr && state->current_values.is_on()) {
    this->write_lamp_effect_(state);
    return;
  }

  LampRouter *router = this->controller_->lamp_router();
  const bool elsewhere = router != nullptr && router->elsewhere(this->light_id_);
  // A transition whose end went over the link stays there, also if this bridge was chosen meanwhile.
  const bool moving = state->is_transformer_active() &&
                      (elsewhere || (this->route_moving_ && this->light_bytes_(state->remote_values) == this->route_data_));
  const light::LightColorValues values = moving ? light::LightColorValues(state->remote_values) : state->current_values;
  ESP_LOGV(TAG, "Sending %s command for light %u",
           values.get_color_mode() == light::ColorMode::WHITE ? "white-only" : "RGB/color", (unsigned) this->light_id_);
  const std::vector<uint8_t> light_bytes = this->light_bytes_(values);

  const bool was_moving = this->route_moving_;
  this->route_moving_ = moving;
  if (was_moving && light_bytes == this->route_data_)
    return;  // a later step of the same transition

  const bool is_on = values.is_on();

  // Color and white lamps only switch OFF->ON on the 1-byte power command (0x80); the 6-byte
  // color command alone leaves an off lamp off. Send it on that transition only, ahead of the color
  // command in the same submission, and mark it required so a newer color cannot drop it. Repeating
  // it while the lamp is on would reset the lamp to its previous state, as the broadcast light notes.
  // Dimmable lamps already take a single 0x80|brightness byte, so they need nothing extra.
  // Lamps report state only when asked (status reply): if the phone app switched a lamp off while this side still
  // thinks it is on, the next turn-on sends no power command; switching it off and on again recovers. With
  // state_from_replies, a status reply heard in between corrects was_on_ (on_reply).
  const bool power_needed = this->controller_->take_power_needed(static_cast<uint8_t>(this->light_id_));
  const bool with_power = is_on && (!this->was_on_ || power_needed) && this->kind_ != KIND_DIMMABLE;
  this->set_was_on_(is_on);
  if (!is_on)
    this->controller_->set_power_needed(this->light_id_, true);  // lamp_set may still think it is on
  if (elsewhere) {
    this->route_data_ = light_bytes;
    this->note_command_();
    this->shown_after_start_();
    this->controller_->light_given_elsewhere(this->light_id_);
    router->send(this->light_id_, light_bytes, with_power, millis());
    return;
  }
  this->queue_(light_bytes, with_power);
}

void FastconLight::queue_(const std::vector<uint8_t> &light_bytes, bool with_power) {
  const bool is_on = light_bytes[0] != 0;
  const uint32_t mark = this->controller_->last_order();
  if (with_power) {
    this->controller_->expect_next(light_bytes);
    this->controller_->queueCommand(this->light_id_, this->controller_->lamp_frame(this->light_id_, {0x80}), true);
    ESP_LOGD(TAG, "Light %u ON (power)", (unsigned)this->light_id_);
  }

  // Wrap into inner payload for this light_id
  std::vector<uint8_t> payload = this->controller_->lamp_frame(this->light_id_, light_bytes);

  // Queue it for advertisement
  this->controller_->expect_next(light_bytes);
  this->controller_->queueCommand(this->light_id_, payload);
  if (!is_on || with_power)
    this->controller_->drop_older_power({static_cast<uint8_t>(this->light_id_)}, mark);
  this->note_command_();
  this->shown_after_start_();
  this->queued_(light_bytes, with_power);

  ESP_LOGV(TAG, "Queued state v%s: light_id=%u, payload_len=%d",
           FASTCON_VERSION, (unsigned)this->light_id_, (int)payload.size());
}

void FastconLight::may_be_off(bool maybe) { this->controller_->set_power_needed(this->light_id_, maybe); }

void FastconLight::send_here(const std::vector<uint8_t> &data, bool power, const char *why) {
  // Once per reason until the other bridge sends again: an effect can bring a command every few milliseconds.
  if (this->here_why_ != why) {
    ESP_LOGW(TAG, "Light %u: %s, so this bridge sends its commands", (unsigned) this->light_id_, why);
    this->here_why_ = why;
  }
  this->controller_->take_power_needed(this->light_id_);
  if (data[0] == 0)
    this->controller_->set_power_needed(this->light_id_, true);
  this->queue_(data, power && this->kind_ != KIND_DIMMABLE);
}

}  // namespace fastcon
}  // namespace esphome
