// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#include "light_shows.h"
#ifdef USE_LIGHT_SHOWS
#include <algorithm>
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"

namespace esphome {
namespace light_shows {

static const char *const TAG = "light_shows";
static const uint32_t PREF_HASH = 0x53484f57;  // "SHOW"

void LightShows::setup() {
  this->player_.set_lamps(this->lamps_);
  this->controller_->set_show_source(this);
  this->pref_ = global_preferences->make_preference<Stored>(PREF_HASH);
  this->publish_("off");
  Stored st{};
  if (!this->pref_.load(&st) || st.running != 1 || st.count > ShowPlayer::LAMPS_MAX)
    return;
  // The bridge restarted in the middle of a show. No show starts by itself: the lamps get back what they had. Noted as
  // done first, so that this can never repeat with every restart.
  this->store_(false);
  std::vector<uint8_t> back;
  for (uint8_t k = 0; k < st.count; k++) {
    const int i = this->index_of_(st.lamps[k].id);
    if (i < 0 || (st.lamps[k].len != 0 && st.lamps[k].len != 1 && st.lamps[k].len != 6))
      continue;
    Data d;
    d.n = st.lamps[k].len;
    std::copy(st.lamps[k].data, st.lamps[k].data + d.n, d.d.begin());
    this->player_.set_before(i, d);
    back.push_back(static_cast<uint8_t>(i));
  }
  if (back.empty())
    return;
  ESP_LOGW(TAG, "The bridge restarted during a show: the lamps get back what they showed before it");
  const char *why = nullptr;
  std::vector<uint8_t> ids;  // the others had left the show: nothing about them changes
  for (uint8_t i : back)
    ids.push_back(this->lamps_[i].id);
  if (!this->controller_->show_begin(ids, &why))
    return;
  this->read_lamps_();
  this->begin_();
  this->after_restart_ = this->giving_back_ = true;
  this->give_back_at_ = millis();
  this->player_.restore(millis(), back);
  this->publish_("restoring");
}

void LightShows::dump_config() {
  ESP_LOGCONFIG(TAG, "Light shows (experimental): %u lamp(s), at most %u s", (unsigned) this->lamps_.size(),
                (unsigned) (this->max_run_ms_ / 1000));
  for (const auto &s : this->shows_)
    ESP_LOGCONFIG(TAG, "  %s: %s", s.id, s.name);
}

// Known only when a show starts: the lamp list and the keys can come from Home Assistant.
void LightShows::read_lamps_() {
  for (size_t i = 0; i < this->lamps_.size(); i++) {
    const auto *info = this->controller_->find_lamp(this->lamps_[i].id);
    this->player_.set_lamp(i, info != nullptr && info->type_code != 0 ? info->type_code : this->lamps_[i].type_code,
                           this->controller_->light_kvno(this->lamps_[i].id));
  }
}

int LightShows::index_of_(uint8_t id) const {
  for (size_t i = 0; i < this->lamps_.size(); i++)
    if (this->lamps_[i].id == id)
      return static_cast<int>(i);
  return -1;
}

void LightShows::publish_(const std::string &status) {
  if (this->status_ != nullptr)
    this->status_->publish_state(status);
}

void LightShows::tell_() {
  ShowReport r = this->playing_;
  r.state = !this->player_.running()                                  ? "off"
            : this->player_.phase() == ShowPlayer::Phase::RESTORE ? "restoring"
            : this->player_.paused()                              ? "paused"
                                                                  : "playing";
  r.elapsed_s = this->player_.elapsed(millis()) / 1000;
  this->callbacks_.call(r);
}

void LightShows::announce_next_() {
  if (millis() - this->announced_at_ < ANNOUNCE_GAP_MS || !this->controller_->event_room(fastcon::EventRoom::SHOW))
    return;
  this->announced_at_ = millis();
  this->announce_left_--;
  if (this->announce_ >= this->shows_.size()) {
    this->announce_ = 0;
    this->tell_();
    return;
  }
  const Entry &e = this->shows_[this->announce_++];
  Show parsed;
  if (parse_show(e.data, e.len, parsed) != nullptr)
    return;
  this->callbacks_.call(this->report_of_("listed", e, parsed, this->max_run_ms_, {}));
}

ShowReport LightShows::report_of_(const char *state, const Entry &e, const Show &show, uint32_t max_ms,
                                  const std::vector<uint8_t> &chosen) const {
  const uint32_t ms = this->player_.length_ms(show, chosen);
  return {state, e.id, e.name, 0, ((ms == 0 ? max_ms : std::min(ms, max_ms)) + 500) / 1000, ms == 0};
}

bool LightShows::refuse_(const char *why) {
  ESP_LOGW(TAG, "Show not started: %s", why);
  if (!this->player_.running())
    this->publish_(std::string("refused: ") + why);
  return false;
}

bool LightShows::start(const std::string &show, int32_t seconds, const std::vector<int32_t> &light_ids) {
  const auto entry =
      std::find_if(this->shows_.begin(), this->shows_.end(), [&](const Entry &e) { return show == e.id; });
  if (entry == this->shows_.end())
    return this->refuse_("no such show");
  Show parsed;
  const char *why = parse_show(entry->data, entry->len, parsed);
  if (why != nullptr)
    return this->refuse_(why);
  if (seconds < 0)
    return this->refuse_("seconds must not be negative");
  std::vector<uint8_t> chosen;
  for (int32_t id : light_ids) {
    const int i = id > 0 && id < 256 ? this->index_of_(static_cast<uint8_t>(id)) : -1;
    if (i < 0)
      return this->refuse_(("light " + std::to_string(id) + " is not one of the lamps in light_shows").c_str());
    chosen.push_back(static_cast<uint8_t>(i));
  }
  std::vector<uint8_t> ids;  // the lamps of this show, and those of the one before that wait to be given back
  size_t playing = 0;
  for (size_t i = 0; i < this->lamps_.size(); i++) {
    const bool in = chosen.empty() || std::find(chosen.begin(), chosen.end(), i) != chosen.end();
    playing += in;
    if (in || (this->player_.running() && !this->player_.released(i)))
      ids.push_back(this->lamps_[i].id);
  }
  if (!this->controller_->show_begin(ids, &why))
    return this->refuse_(why);
  this->read_lamps_();
  this->player_.set_selects(this->controller_->group_selects());
  uint32_t max_ms = this->max_run_ms_;
  if (seconds > 0 && static_cast<uint32_t>(seconds) < max_ms / 1000)
    max_ms = static_cast<uint32_t>(seconds) * 1000;
  this->player_.start(parsed, millis(), max_ms, random_uint32(), chosen);
  this->playing_ = this->report_of_("playing", *entry, parsed, max_ms, chosen);
  this->begin_();
  this->store_(true);
  ESP_LOGI(TAG, "Show \"%s\" starts: %u of %u lamp(s), at most %u s", entry->name, (unsigned) playing,
           (unsigned) this->lamps_.size(), (unsigned) (max_ms / 1000));
  this->publish_(std::string("playing: ") + entry->id);
  this->tell_();
  return true;
}

void LightShows::pause() {
  if (!this->player_.pause(millis()))
    return;
  ESP_LOGI(TAG, "Show paused");
  this->pause_at_ = millis();
  this->fast_loop_.stop();  // nothing moves
  this->publish_("paused: " + this->playing_.show);
  this->tell_();
}

void LightShows::resume() {
  if (!this->player_.resume(millis()))
    return;
  ESP_LOGI(TAG, "Show goes on");
  this->fast_loop_.start();
  this->publish_("playing: " + this->playing_.show);
  this->tell_();
}

void LightShows::stop() {
  if (!this->player_.running())
    return;
  ESP_LOGI(TAG, "Show stopped");
  this->player_.stop(millis());
}

void LightShows::begin_() {
  this->active_ = true;
  this->after_restart_ = this->giving_back_ = this->store_due_ = this->dropped_ = false;
  this->fast_loop_.start();
}

void LightShows::loop() {
  if (this->announce_left_ > 0)
    this->announce_next_();
  if (!this->active_)
    return;
  if (this->store_due_) {  // once for all lamps of a command, and at most once per lamp and show
    this->store_due_ = false;
    this->store_(true);
  }
  if (this->player_.paused() && millis() - this->pause_at_ >= this->max_run_ms_) {
    ESP_LOGI(TAG, "Nobody let the show go on");
    this->stop();
  }
  this->player_.tick(millis());
  const auto given_back = this->player_.take_given_back();
  if (!given_back.empty()) {
    this->store_due_ = true;  // a restart must not give them back again
    this->need_power_(given_back);
    this->given_back_(given_back);
  }
  if (!this->player_.running()) {
    this->ended_();
    return;
  }
  if (this->player_.phase() == ShowPlayer::Phase::RESTORE && !this->giving_back_) {
    this->giving_back_ = true;
    this->give_back_at_ = millis();
    this->fast_loop_.start();  // it was off if the show was paused
    this->publish_("restoring");
    this->tell_();
  }
  if (this->giving_back_ && millis() - this->give_back_at_ >= FAST_GIVE_BACK_MS)
    this->fast_loop_.stop();
}

void LightShows::ended_() {
  const bool dropped = this->dropped_;
  this->active_ = this->after_restart_ = this->store_due_ = false;
  this->fast_loop_.stop();
  this->controller_->show_end();
  std::vector<uint8_t> back;
  for (size_t i = 0; i < this->lamps_.size(); i++)
    if (!this->player_.released(i))
      back.push_back(static_cast<uint8_t>(i));
  this->need_power_(back);
  this->store_(false);
  ESP_LOGI(TAG, "Show over");
  this->publish_("off");
  if (!this->active_)  // whoever saw "off" may have started the next show already
    this->tell_();
  if (dropped)
    return;
  // If the next show runs: what its lamps got back is no longer what they show.
  if (this->active_)
    back.erase(std::remove_if(back.begin(), back.end(), [this](uint8_t i) { return !this->player_.released(i); }),
               back.end());
  this->given_back_(back);  // last: whoever hears of it may start the next show
}

// Lamps that are off need the power command the next time, whatever a light entity thinks.
void LightShows::need_power_(const std::vector<uint8_t> &lamps) {
  for (uint8_t i : lamps)
    if (this->player_.before(i).n == 0 || this->player_.before(i).d[0] == 0)
      this->controller_->set_power_needed(this->lamps_[i].id, true);
}

void LightShows::given_back_(const std::vector<uint8_t> &lamps) {
  std::vector<std::pair<uint8_t, std::vector<uint8_t>>> back;
  for (uint8_t i : lamps) {
    const Data &d = this->player_.before(i);
    back.emplace_back(this->lamps_[i].id, d.n == 0 ? std::vector<uint8_t>{0x00}  // not known: switched off
                                                   : std::vector<uint8_t>(d.d.begin(), d.d.begin() + d.n));
  }
  this->controller_->show_gave_back(back);
}

void LightShows::store_(bool running) {
  Stored st{};
  st.running = running ? 1 : 0;
  if (running) {
    for (size_t i = 0; i < this->lamps_.size(); i++) {
      if (this->player_.released(i))
        continue;
      auto &l = st.lamps[st.count++];
      const Data &d = this->player_.before(i);
      l.id = this->lamps_[i].id;
      l.len = d.n;
      std::copy(d.d.begin(), d.d.end(), l.data);
    }
  }
  if (!this->pref_.save(&st) || !global_preferences->sync())
    ESP_LOGW(TAG, "Could not note in flash that a show %s", running ? "runs" : "is over");
}

bool LightShows::next_frame(uint32_t now, std::vector<uint8_t> &frame) {
  if (!this->active_ || !this->player_.next(now, this->frame_))
    return false;
  const Data &d = this->frame_.data;
  const std::vector<uint8_t> data(d.d.begin(), d.d.begin() + d.n);
  switch (this->frame_.kind) {
    case Frame::LAMP:
      frame = this->controller_->lamp_frame(this->frame_.ids[0], data);
      break;
    case Frame::SELECT:
      frame = this->controller_->show_select_frame(this->frame_.ids);
      break;
    case Frame::GROUP:
      frame = this->controller_->show_group_frame(this->frame_.ids, data, this->frame_.type);
      break;
  }
  return true;
}

void LightShows::frame_sent(uint32_t now) {
  this->player_.sent(now);
  if (this->frame_.kind == Frame::SELECT)
    this->controller_->show_selected(this->frame_.ids);
}

void LightShows::lights_commanded(const std::vector<uint8_t> &ids) {
  if (!this->active_)
    return;
  this->player_.selection_lost();
  if (std::find(ids.begin(), ids.end(), 0) != ids.end()) {
    // Nobody knows which lamps it changes, so none may be set back over it.
    ESP_LOGI(TAG, "Show over: a scene or another command to the whole mesh was sent");
    this->player_.drop();
    this->player_.take_given_back();  // changed again since, perhaps
    this->dropped_ = true;
    return;  // loop() does the rest
  }
  bool changed = false, left = false, leaving = false;
  for (uint8_t id : ids) {
    const int i = this->index_of_(id);
    if (i < 0)
      continue;
    changed = changed || !this->player_.released(i);
    this->player_.release(i);  // also one that was just given back: what it got is no longer the newest
  }
  for (size_t i = 0; i < this->lamps_.size(); i++) {
    leaving = leaving || this->player_.leaving(i);
    left = left || !(this->player_.released(i) || this->player_.leaving(i));
  }
  if (!left && !leaving)
    this->player_.drop();
  else if (!left)
    this->player_.stop(millis());  // only lamps of the show before are left, to be given back
  if (changed && this->player_.running())
    this->store_due_ = true;
}

void LightShows::light_data(uint8_t id, const std::vector<uint8_t> &data) {
  const int i = this->index_of_(id);
  if (i < 0)
    return;
  // After a restart the entities write the state ESPHome restored, which says less than what the show had noted.
  if (this->after_restart_ && !this->player_.released(i))
    return;
  const bool dimmable = this->lamps_[i].type == LampType::DIMMABLE;
  if (data.size() != 6 && !(data.size() == 1 && (data[0] == 0 || (dimmable && data[0] > 0x80))))
    return;
  Data d;
  d.n = static_cast<uint8_t>(data.size());
  std::copy(data.begin(), data.end(), d.d.begin());
  this->player_.set_before(i, d);
}

}  // namespace light_shows
}  // namespace esphome
#endif
