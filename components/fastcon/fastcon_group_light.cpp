// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// A light entity for several lamps. One change of it is one command for all of them (the temporary group of lamp_set),
// if they have the same device type; else one command per lamp. With stored_group it goes to the group the BRMesh app
// stored in the lamps instead. The bridge never changes those groups.
//
// The states agree without sending anything extra:
// - A change of the group: the lamps' own entities show it at once (LightBoard::show).
// - A change of a lamp's entity, or a status reply it took over: the group is on if any of its lamps is on, and then
//   shows brightness and color of the lamp that is on and changed last. With all lamps off it is off and keeps its own
//   brightness and color for the next turn-on.
// - An effect of the group: the lamps' entities show its first step only (else each step would be a message to Home
//   Assistant for every lamp), and it runs on whatever the lamps' own entities do.
// Lamps without an entity of their own count with what a group light last sent them.
//
// Between two changes for the same lamp the one asked for last wins, in whatever order ESPHome writes them (order_).
#include "fastcon_group_light.h"
#include <algorithm>
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "esphome/components/light/light_state.h"
#include "fastcon_controller.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.group";

void FastconGroupLight::set_controller(FastconController *c) {
  this->controller_ = c;
  if (c != nullptr) {
    c->add_light([this](LightEntityReport &r) { return this->describe(r); });
    // Every command from here, lamps that a show gave back, and commands for the other bridge.
    c->add_on_light_state_replaced_callback([this](uint8_t id) { this->lamp_commanded_(id); });
    c->add_on_light_commanded_callback([this](uint8_t id) { this->lamp_commanded_(id); });
    c->add_on_light_given_elsewhere_callback([this](uint8_t id) { this->lamp_commanded_(id); });
  }
  this->watch_();
}

void FastconGroupLight::set_light_ids(const std::vector<uint8_t> &ids) {
  this->light_ids_ = ids;
  this->watch_();
}

// Commands that are no light entity's (lamp_set, a show, ...) are not on the light board. id 0: any lamp.
void FastconGroupLight::lamp_commanded_(uint8_t id) {
  if (!this->repeat_ || this->controller_->command_is_resend())
    return;
  const LampRouter *router = this->controller_->lamp_router();
  if (router != nullptr && router->falling_back(id))
    return;  // this entity's own command, or one that was noticed when it was given
  if (id == 0 || std::find(this->light_ids_.begin(), this->light_ids_.end(), id) != this->light_ids_.end())
    this->repeat_ = false;
}

void FastconGroupLight::watch_() {
  if (this->controller_ != nullptr)
    for (uint8_t id : this->light_ids_) {
      this->controller_->light_board().watch(id);
      this->controller_->light_board().set_type_code(id, this->type_code_);
    }
}

void FastconGroupLight::dump_config() {
  std::string ids;
  for (uint8_t id : this->light_ids_)
    ids += (ids.empty() ? "" : ", ") + std::to_string(id);
  ESP_LOGCONFIG(TAG, "FastCon group light: lamps %s", ids.c_str());
  const std::string problem =
      this->controller_ == nullptr ? "" : this->controller_->group_problem(this->light_ids_, this->type_code_);
  if (problem.empty()) {
    ESP_LOGCONFIG(TAG, "  One command for all lamps");
    if (this->stored_group_ != 0)
      ESP_LOGCONFIG(TAG, "  Sent to group %u stored in the lamps", (unsigned) this->stored_group_);
  } else {
    ESP_LOGCONFIG(TAG, "  One command per lamp: %s", problem.c_str());
  }
}

void FastconGroupLight::update_state(light::LightState *state) {
  // The steps of a running transition are no new change.
  if (!this->applying_ && this->controller_ != nullptr && !state->is_transformer_active())
    this->order_ = this->controller_->light_board().next_order();
}

std::unique_ptr<light::LightTransformer> FastconGroupLight::create_default_transition() {
  // A transition is asked for here; its first update_state comes only on a later loop.
  if (!this->applying_ && this->controller_ != nullptr)
    this->order_ = this->controller_->light_board().next_order();
  return light::LightOutput::create_default_transition();
}

void FastconGroupLight::write_state(light::LightState *state) {
  if (this->controller_ == nullptr)
    return;
  // One command per change: a transition is not sent step by step, the lamps go to its end at once.
  const light::LightColorValues target =
      state->is_transformer_active() ? light::LightColorValues(state->remote_values) : state->current_values;
  if (this->first_write_) {
    // The state restored at boot: nothing is sent. It is all that is known about lamps without their own entity.
    this->first_write_ = false;
    this->sent_ = target;
    this->sent_order_ = this->order_;
    for (uint8_t id : this->light_ids_)
      if (!this->controller_->has_light_entity(id) && !this->controller_->light_board().find(id)->known) {
        this->controller_->light_board().note(id, target);
        this->controller_->note_entity_on(id, target.is_on());
        this->controller_->lamp_shown(id, this->light_bytes_(target));
#ifdef USE_LIGHT_SHOWS
        this->controller_->show_values(id, this->kind_, target, this->supports_cwww_);
#endif
      }
    return;
  }
  if (this->order_ == this->sent_order_ && same_light(target, this->sent_))
    return;  // a later step of the same transition, or what loop() published
  if (!this->controller_->has_key()) {
    this->applying_ = true;
    this->back_without_key_(state, this->sent_);  // sent_: what it showed before
    this->applying_ = false;
    this->sent_ = state->current_values;
    this->sent_order_ = this->order_;
    return;
  }
  this->sent_order_ = this->order_;
  this->sent_ = target;
  this->send_(target);
}

void FastconGroupLight::send_(const light::LightColorValues &values) {
  LightBoard &board = this->controller_->light_board();
  const uint32_t order = this->order_;
  // A lamp commanded after this change (by its own entity or another group) keeps that newer state.
  // That state may be what the lamp showed anyway, which changes nothing on the board: then this group reads it again.
  std::vector<uint8_t> ids;
  for (uint8_t id : this->light_ids_) {
    if (board.newer_than(id, order)) {
      this->reread_ = true;
      continue;
    }
    ids.push_back(id);
    board.set_order(id, order);
  }
  if (ids.empty())
    return;
  // Lamps whose own light sends from the other bridge (send_from) get their own command, over the link.
  std::vector<uint8_t> here = ids;
  if (LampRouter *router = this->controller_->lamp_router()) {
    here.erase(std::remove_if(here.begin(), here.end(), [router](uint8_t id) { return router->elsewhere(id); }),
               here.end());
    for (uint8_t id : ids)
      if (router->elsewhere(id))
        router->send(id, this->light_bytes_(values), millis());
  }
  const std::string problem = here.empty() ? "" : this->controller_->group_problem(here, this->type_code_);
  if (problem != this->problem_ && !problem.empty())
    ESP_LOGW(TAG, "Group light: one command per lamp instead of one for all: %s", problem.c_str());
  this->problem_ = problem;
  // The stored group is always all of its lamps: with some left out (above), the rest are selected as a temporary group.
  const uint8_t stored = here.size() == this->light_ids_.size() ? this->stored_group_ : 0;
  if (!here.empty())
    this->controller_->group_light_set(here, this->kind_, this->type_code_, values, this->supports_cwww_, stored);
  const uint32_t effect = this->state_ == nullptr ? 0 : this->state_->get_current_effect_index();
  const bool next_step = effect != 0 && effect == this->shown_effect_;
  // A lamp that misses the command ending an effect would stay at one of its steps: that command is sent twice.
  this->repeat_ = effect == 0 && this->shown_effect_ != 0;
  this->repeat_at_ = millis() + 600;
  this->repeat_values_ = values;  // sent_ follows what the lamps report until then
  this->shown_effect_ = effect;
  for (uint8_t id : ids) {
    if (board.newer_than(id, order)) {
      this->reread_ = true;
      continue;  // an automation on this command already changed it again
    }
    const LightBoard::Lamp *lamp = board.find(id);
    const bool was_on = lamp->known && lamp->values.is_on();
    board.note(id, values);
    if (!next_step || was_on != values.is_on())
      board.show(id, values);
  }
}

bool FastconGroupLight::from_lamps_(light::LightColorValues &out) const {
  const LightBoard::Lamp *last = nullptr;
  bool known = false;
  for (uint8_t id : this->light_ids_) {
    const LightBoard::Lamp *l = this->controller_->light_board().find(id);
    if (l == nullptr || !l->known)
      continue;
    known = true;
    if (l->values.is_on() && (last == nullptr || static_cast<int32_t>(l->seen - last->seen) > 0))
      last = l;
  }
  if (last != nullptr)
    out = last->values;
  else
    out.set_state(false);
  return known;
}

void FastconGroupLight::loop() {
  if (this->controller_ == nullptr || this->state_ == nullptr || this->first_write_ || this->order_ != this->sent_order_)
    return;  // its own change goes first
  if (this->state_->get_current_effect_index() != 0)
    return;  // following a lamp would end the effect; its next step sets the lamps anyway
  if (this->repeat_ && static_cast<int32_t>(millis() - this->repeat_at_) >= 0) {
    this->repeat_ = false;
    bool newer = false;  // a lamp was changed since: leave it all as it is
    for (uint8_t id : this->light_ids_)
      newer |= this->controller_->light_board().newer_than(id, this->sent_order_) || this->controller_->in_show(id);
    if (!newer) {
      this->sent_ = this->repeat_values_;
      this->send_(this->sent_);
    }
  }
  const uint32_t version = this->controller_->light_board().version();
  if (version == this->seen_version_ && !this->reread_)
    return;
  this->seen_version_ = version;
  this->reread_ = false;
  const light::LightColorValues shown = this->state_->remote_values;
  light::LightColorValues values = shown;
  if (!this->from_lamps_(values) || same_light(values, shown))
    return;
  this->applying_ = true;
  publish_light(this->state_, values);
  this->applying_ = false;
  this->sent_ = this->state_->current_values;  // write_state then has nothing to send
}

}  // namespace fastcon
}  // namespace esphome
