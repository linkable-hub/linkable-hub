// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#include "show_player.h"
#include <algorithm>
#include <cmath>

namespace esphome {
namespace light_shows {

static const uint8_t WHITE_PARAM = 127, WHITE_RGB_PARAM = 85;  // as the BRMesh app sends white
static const uint8_t POWER_COPIES = 2;
static const Light LIT = light_of(LIGHT_MAX, LIGHT_MAX, LIGHT_MAX, 0);
// New values in a row before a repeated one gets a turn.
static const uint8_t NEW_IN_A_ROW = 3;
// The colors lamps stop at if the show names none.
static const Color STOP_COLORS[] = {{Color::RGB, 255, 0, 0},   {Color::RGB, 255, 120, 0}, {Color::RGB, 255, 220, 0},
                                    {Color::RGB, 0, 255, 0},   {Color::RGB, 0, 60, 255},  {Color::RGB, 200, 0, 255}};
static const uint8_t STOP_COLORS_N = sizeof(STOP_COLORS) / sizeof(STOP_COLORS[0]);

static uint8_t raw_level(float eye) {
  // Even steps for the eye are a square curve for the lamp. Never 0: that would switch it off.
  const float e = std::min(1.0f, std::max(0.0f, eye));
  return static_cast<uint8_t>(std::max(1.0f, 127.0f * e * e + 0.5f));
}

static Color hue_color(float hue) {
  hue -= std::floor(hue);
  const float h = hue * 6.0f, f = h - std::floor(h);
  const uint8_t up = static_cast<uint8_t>(255.0f * f + 0.5f), down = 255 - up;
  switch (static_cast<int>(h) % 6) {
    case 0: return {Color::RGB, 255, up, 0};
    case 1: return {Color::RGB, down, 255, 0};
    case 2: return {Color::RGB, 0, 255, up};
    case 3: return {Color::RGB, 0, down, 255};
    case 4: return {Color::RGB, up, 0, 255};
    default: return {Color::RGB, 255, 0, down};
  }
}

// The light of a level 0..127 and a part of 255: linear, as the lamps are taken to be.
static uint16_t light(uint32_t level, uint32_t part) {
  return static_cast<uint16_t>((level * part * LIGHT_MAX + 127 * 255 / 2) / (127 * 255));
}

Light ShowPlayer::seen(const Data &data, const Light &color) {
  // `color`: what it shows at full brightness, for data without a color.
  if (data.n == 0 || data.d[0] == 0)
    return {};
  const uint8_t level = data.d[0] & 0x7F;
  if (data.n < 6) {
    // Only 0x80 is the power command: the lamp may light up as bright as it can.
    const uint32_t dim = data.d[0] == 0x80 ? LIGHT_MAX : light(level, 255);
    auto part = [&](Channel c) { return color[c] * dim / LIGHT_MAX; };
    return light_of(part(CH_RED), part(CH_GREEN), part(CH_BLUE), part(CH_COLOR_LEDS));
  }
  const uint8_t w = (data.d[4] | data.d[5]) != 0 ? 255 : 0;
  // Bytes: level blue red green warm cold. The app's RGB white (85 each) is as bright as white.
  const bool rgb_white = data.d[1] == WHITE_RGB_PARAM && data.d[2] == WHITE_RGB_PARAM && data.d[3] == WHITE_RGB_PARAM;
  auto part = [&](uint8_t v) { return light(level, rgb_white ? 255 : std::max(v, w)); };
  return light_of(part(data.d[2]), part(data.d[3]), part(data.d[1]),
                  light(level, std::max({data.d[1], data.d[2], data.d[3]})));
}

void ShowPlayer::set_lamps(const std::vector<Lamp> &lamps) {
  this->lamps_ = lamps;
  if (this->lamps_.size() > LAMPS_MAX)
    this->lamps_.resize(LAMPS_MAX);
  this->state_.assign(this->lamps_.size(), {});
  this->before_.assign(this->lamps_.size(), {});
  this->pick_.assign(this->lamps_.size(), 0);
  this->chosen_.assign(this->lamps_.size(), true);
  this->given_back_.clear();
  this->guard_.set_lamps(this->lamps_.size());
  auto &all = this->parts_[0];
  all.clear();
  for (size_t i = 0; i < this->lamps_.size(); i++)
    all.push_back(static_cast<uint8_t>(i));
  this->make_groups_();
}

void ShowPlayer::set_lamp(uint8_t index, uint16_t type_code, uint8_t key) {
  this->lamps_[index].type_code = type_code;
  this->lamps_[index].key = key;
}

void ShowPlayer::make_parts_() {
  for (size_t p = 0; p < PARTS; p++) {
    this->playing_[p].clear();
    for (uint8_t i : this->parts_[p])
      if (i < this->chosen_.size() && this->chosen_[i])
        this->playing_[p].push_back(i);
  }
  const auto &all = this->playing_[static_cast<size_t>(Part::ALL)];
  auto &a = this->playing_[static_cast<size_t>(Part::A)], &b = this->playing_[static_cast<size_t>(Part::B)];
  auto &accent = this->playing_[static_cast<size_t>(Part::ACCENT)];
  const bool no_a = a.empty(), no_b = b.empty();
  for (size_t k = 0; k < all.size(); k++) {
    if (k % 2 == 0 ? no_a : no_b)
      (k % 2 == 0 ? a : b).push_back(all[k]);
  }
  if (accent.empty() && !all.empty())
    accent.push_back(all[0]);
}

void ShowPlayer::make_groups_() {
  // One command reaches lamps of one device type, on one key, with at most 103 between the lowest and the highest ID.
  this->group_.assign(this->lamps_.size(), 0);
  std::vector<uint8_t> order;
  for (uint8_t i : this->parts_[0])
    if (!this->state_[i].released)
      order.push_back(i);
  std::sort(order.begin(), order.end(),
            [this](uint8_t a, uint8_t b) { return this->lamps_[a].id < this->lamps_[b].id; });
  uint8_t group = 0;
  for (size_t i = 0; i < order.size(); i++) {
    const Lamp &first = this->lamps_[order[i]];
    if (this->group_[order[i]] != 0 || first.type_code == 0)
      continue;
    group++;
    for (size_t k = i; k < order.size(); k++) {
      const Lamp &l = this->lamps_[order[k]];
      if (this->group_[order[k]] == 0 && l.type_code == first.type_code && l.type == first.type &&
          l.key == first.key && static_cast<unsigned>(l.id - first.id) < GROUP_SPAN)
        this->group_[order[k]] = group;
    }
  }
}

uint32_t ShowPlayer::random_() {
  uint32_t &x = this->random_state_;  // xorshift32
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  return x;
}

uint8_t ShowPlayer::level_of_(uint8_t index) const {
  const Data &d = this->state_[index].sent.n != 0 ? this->state_[index].sent : this->before_[index];
  return d.n == 0 ? 127 : d.d[0] & 0x7F;
}

bool ShowPlayer::off_(uint8_t index) const {
  const Data &d = this->state_[index].sent.n != 0 ? this->state_[index].sent : this->before_[index];
  return d.n != 0 && d.d[0] == 0;
}

bool ShowPlayer::needs_power_(uint8_t index) const {
  // Color and white lamps that are off come on only with the power command. Not known counts as off.
  const bool known = this->state_[index].sent.n != 0 || this->before_[index].n != 0;
  return this->lamps_[index].type != LampType::DIMMABLE && (!known || this->off_(index));
}

void ShowPlayer::start(const Show &show, uint32_t now, uint32_t max_ms, uint32_t seed,
                       const std::vector<uint8_t> &chosen) {
  const bool again = this->running();
  this->show_ = show;
  this->start_at_ = now;
  this->max_ms_ = std::max<uint32_t>(max_ms, 1000);
  this->random_state_ = seed != 0 ? seed : 1;
  this->selected_.clear();
  this->selects_sent_ = 0;
  this->chosen_.assign(this->lamps_.size(), chosen.empty());
  for (uint8_t i : chosen)
    this->chosen_[i] = true;
  this->make_parts_();
  std::vector<bool> in(this->lamps_.size(), true);
  for (size_t i = 0; i < this->lamps_.size(); i++) {
    State &s = this->state_[i];
    if (!this->chosen_[i]) {
      if (again && !s.released) {  // it still shows the show before
        s.leaving = true;
        s.copies = s.power = 0;
      } else {
        s.released = true;
        s.leaving = false;
        in[i] = false;
      }
      continue;
    }
    s.leaving = false;
    this->given_back_.erase(std::remove(this->given_back_.begin(), this->given_back_.end(), i), this->given_back_.end());
    if (again && !s.released) {  // it shows what the show before gave it
      s.power = this->needs_power_(i) ? POWER_COPIES : 0;
      continue;
    }
    s = State{};
    const Data &b = this->before_[i];
    if (b.n == 6) {
      Data full = b;
      full.d[0] = 0xFF;
      s.color = seen(full, LIT);
    }
    // Not known: taken as lit, so that the change to come is counted rather than missed.
    this->guard_.shows(i, b.n == 0 ? LIT : seen(b, LIT));
    s.power = this->needs_power_(i) ? POWER_COPIES : 0;
  }
  this->guard_.only(in);
  this->make_groups_();
  this->enter_(Phase::DIM, now);
}

void ShowPlayer::stop(uint32_t now) {
  if (this->running() && this->phase_ != Phase::RESTORE)
    this->enter_(Phase::RESTORE, now);
}

void ShowPlayer::restore(uint32_t now, const std::vector<uint8_t> &lamps) {
  std::vector<bool> in(this->lamps_.size(), false);
  for (uint8_t i : lamps)
    in[i] = true;
  for (size_t i = 0; i < this->lamps_.size(); i++) {
    this->state_[i] = State{};
    this->state_[i].released = !in[i];
    this->guard_.shows(i, LIT);
  }
  this->guard_.only(in);
  this->make_groups_();
  this->selects_sent_ = 0;
  this->enter_(Phase::RESTORE, now);
}

void ShowPlayer::release(uint8_t index) {
  this->state_[index].released = true;
  this->state_[index].leaving = false;
  this->given_back_.erase(std::remove(this->given_back_.begin(), this->given_back_.end(), index), this->given_back_.end());
  this->selection_lost();
}

void ShowPlayer::enter_(Phase phase, uint32_t now) {
  this->phase_ = phase;
  this->phase_at_ = now;
  if (phase == Phase::DIM || phase == Phase::OUT) {
    // One brightness for all: from the darkest lamp on, so that none gets brighter on the way down.
    this->dim_from_ = 127;
    for (size_t i = 0; i < this->lamps_.size(); i++) {
      const uint8_t level = this->level_of_(i);
      if (!this->state_[i].released && !this->state_[i].leaving && level != 0)
        this->dim_from_ = std::min(this->dim_from_, level);
    }
  }
  if (phase == Phase::RESTORE)
    for (auto &s : this->state_) {
      s.leaving = false;  // all are given back now
      s.power = 0;
      s.copies = 0;  // also a lamp that shows the right thing already: it may have missed that
    }
  if (phase == Phase::PLAY) {
    this->step_ = 0;
    this->round_ = 0;
    this->hue_ = 0;
    for (auto &s : this->state_)
      s.from = Look{};
    this->begin_step_(now);
  }
}

uint32_t ShowPlayer::step_ms_() const {
  const Step &s = this->show_.steps[this->step_];
  if (s.op == Op::LAND)  // `time` is how long it stays after the last lamp stopped
    return s.time + static_cast<uint32_t>(s.ms) * this->playing_[static_cast<size_t>(s.part)].size();
  return s.time;
}

void ShowPlayer::begin_step_(uint32_t at) {
  this->step_at_ = at;
  const Step &s = this->show_.steps[this->step_];
  if (s.op != Op::LAND)
    return;
  const uint8_t n = s.colors != 0 ? s.colors : STOP_COLORS_N;
  for (auto &p : this->pick_)
    p = static_cast<uint8_t>(this->random_() % n);
}

void ShowPlayer::next_step_() {
  const uint32_t ms = this->step_ms_();
  const Step &s = this->show_.steps[this->step_];
  std::vector<Look> end;
  for (size_t i = 0; i < this->lamps_.size(); i++)
    end.push_back(this->look_(i, ms));
  for (size_t i = 0; i < this->lamps_.size(); i++)
    this->state_[i].from = end[i];
  if (s.op == Op::SPIN || s.op == Op::LAND) {
    this->hue_ += static_cast<float>(ms) / s.ms;
    this->hue_ -= std::floor(this->hue_);
  }
  const uint32_t at = this->step_at_ + ms;
  if (++this->step_ >= this->show_.steps.size()) {
    this->step_ = 0;
    if (this->show_.repeat != 0 && ++this->round_ >= this->show_.repeat) {
      this->enter_(Phase::OUT, at);
      return;
    }
  }
  this->begin_step_(at);
}

int ShowPlayer::place_(uint8_t index) const {
  const auto &part = this->playing_[static_cast<size_t>(this->show_.steps[this->step_].part)];
  const auto it = std::find(part.begin(), part.end(), index);
  return it == part.end() ? -1 : static_cast<int>(it - part.begin());
}

ShowPlayer::Look ShowPlayer::look_(uint8_t index, uint32_t t) const {
  const Step &s = this->show_.steps[this->step_];
  Look look = this->state_[index].from;
  const int place = this->place_(index);
  if (place < 0)
    return look;
  if (s.color.kind != Color::KEEP)
    look.color = s.color;
  const float level = s.level / 100.0f, low = s.low / 100.0f;
  switch (s.op) {
    case Op::HOLD:
      return this->state_[index].from;
    case Op::FADE:
      look.eye += (level - look.eye) * std::min(1.0f, static_cast<float>(t) / s.time);
      break;
    case Op::BREATHE:
      look.eye = low + (level - low) * (0.5f + 0.5f * std::cos(2.0f * static_cast<float>(M_PI) * (t % s.ms) / s.ms));
      break;
    case Op::CHASE: {
      // With all lamps lit at once nothing would run: then the light is away for one step.
      const int n = std::max<int>(this->playing_[static_cast<size_t>(s.part)].size(), s.width + 1);
      const int head = static_cast<int>(t / s.ms) % n;
      if ((head - place + n) % n < s.width) {
        look.eye = level;
      } else {
        look.eye = low;
        look.color = s.back.kind != Color::KEEP ? s.back : this->state_[index].from.color;
      }
      break;
    }
    case Op::SPIN:
    case Op::LAND:
      if (s.level != 0)
        look.eye = level;
      if (s.op == Op::LAND && t >= static_cast<uint32_t>(s.ms) * (place + 1)) {
        look.color = s.colors != 0 ? this->show_.colors[s.first_color + this->pick_[index]]
                                   : STOP_COLORS[this->pick_[index]];
      } else {
        look.color = hue_color(this->hue_ + static_cast<float>(t % (s.ms * 1000u)) / s.ms);
      }
      break;
  }
  return look;
}

Data ShowPlayer::level_data_(const Lamp &lamp, uint8_t level) const {
  // Without the top bit the byte sets the brightness only: the lamp keeps its color and stays on (read back from an RGBCW
  // lamp).
  return Data{1, {static_cast<uint8_t>(lamp.type == LampType::DIMMABLE ? 0x80 | level : level)}};
}

Data ShowPlayer::data_(const Lamp &lamp, const Look &look) const {
  const uint8_t head = 0x80 | raw_level(look.eye);
  if (lamp.type == LampType::DIMMABLE)
    return Data{1, {head}};
  if (look.color.kind == Color::RGB && lamp.type != LampType::CCT)
    return Data{6, {head, look.color.b, look.color.r, look.color.g, 0, 0}};
  if (lamp.type == LampType::RGB)
    return Data{6, {head, WHITE_RGB_PARAM, WHITE_RGB_PARAM, WHITE_RGB_PARAM, 0, 0}};
  return Data{6, {head, 0, 0, 0, WHITE_PARAM, WHITE_PARAM}};
}

// n = 0: nothing for this lamp now.
Data ShowPlayer::want_(uint8_t index, uint32_t now) const {
  const Lamp &lamp = this->lamps_[index];
  const State &s = this->state_[index];
  if (s.released)
    return {};
  const Data &before = this->before_[index];
  const Data back = before.n != 0 ? before : Data{1, {0x00}};  // not known: off, as after blinking a lamp to find it
  if (s.leaving)
    return back;
  const uint32_t t = now - this->phase_at_;
  switch (this->phase_) {
    case Phase::OFF:
      return {};
    case Phase::DIM:
    case Phase::OUT: {
      if (this->off_(index))
        return {};
      const uint32_t ms = this->phase_ == Phase::DIM ? DIM_MS : OUT_MS;
      const float from = std::sqrt(this->dim_from_ / 127.0f);
      const uint8_t level = raw_level(from * (1.0f - std::min(1.0f, static_cast<float>(t) / ms)));
      if (s.sent.n == 0 && lamp.type != LampType::DIMMABLE) {
        // The lamp may be running an effect of its own. Brightness only would end that and bring back the look from
        // before it, without the brightness: so the first frame says everything. Color not known: white.
        const Data &b = this->before_[index];
        Data full = b.n == 6 ? b : this->data_(lamp, Look{});
        full.d[0] = 0x80 | level;
        return full;
      }
      return this->level_data_(lamp, level);
    }
    case Phase::WHITE:
      if (s.power != 0)
        return Data{1, {0x80}};
      return this->data_(lamp, Look{0.0f, {Color::WHITE, 0, 0, 0}});
    case Phase::RISE:
      return this->data_(lamp, Look{std::min(1.0f, static_cast<float>(t) / RISE_MS), {Color::WHITE, 0, 0, 0}});
    case Phase::PLAY:
      return this->data_(lamp, this->look_(index, std::min(now - this->step_at_, this->step_ms_())));
    case Phase::RESTORE:
      return back;
  }
  return {};
}

bool ShowPlayer::settled_(uint32_t now) const {
  for (size_t i = 0; i < this->lamps_.size(); i++) {
    const State &s = this->state_[i];
    const Data w = this->want_(i, now);
    if (w.n != 0 && (s.sent != w || s.copies < COPIES || (this->phase_ == Phase::WHITE && s.power != 0)))
      return false;
  }
  return true;
}

// While the steps play, and only for lamps that are still in the show.
bool ShowPlayer::select_again_(uint32_t now) const {
  return this->phase_ == Phase::PLAY && !this->selected_.empty() && this->selects_sent_ >= this->selects_ &&
         now - this->selected_at_ >= SELECT_AGAIN_MS &&
         std::none_of(this->selected_.begin(), this->selected_.end(),
                      [this](uint8_t i) { return this->state_[i].released; });
}

void ShowPlayer::tick(uint32_t now) {
  if (!this->running())
    return;
  for (size_t i = 0; i < this->lamps_.size(); i++) {
    State &s = this->state_[i];
    if (!s.leaving || s.copies < COPIES || s.sent != this->want_(i, now))
      continue;
    s.leaving = false;
    s.released = true;
    this->guard_.leaves(i);
    this->given_back_.push_back(static_cast<uint8_t>(i));
  }
  if (this->phase_ != Phase::OUT && this->phase_ != Phase::RESTORE &&
      now - this->start_at_ + OUT_MS >= this->max_ms_)
    this->enter_(Phase::OUT, now);
  const uint32_t t = now - this->phase_at_;
  switch (this->phase_) {
    case Phase::DIM:
      if (t >= DIM_MS && (this->settled_(now) || t >= DIM_MS + SETTLE_MAX_MS))
        this->enter_(Phase::WHITE, now);
      break;
    case Phase::WHITE:
      if (this->settled_(now) || t >= SETTLE_MAX_MS)
        this->enter_(Phase::RISE, now);
      break;
    case Phase::RISE:
      for (auto &s : this->state_)
        s.power = 0;
      if (t >= RISE_MS)
        this->enter_(Phase::PLAY, now);
      break;
    case Phase::PLAY:
      for (int i = 0; this->phase_ == Phase::PLAY && now - this->step_at_ >= this->step_ms_(); i++) {
        if (i == 100) {
          this->step_at_ = now;  // the bridge was held up for long: go on from here
          break;
        }
        this->next_step_();
      }
      break;
    case Phase::OUT:
      if (t >= OUT_MS)
        this->enter_(Phase::RESTORE, now);
      break;
    case Phase::RESTORE:
      if (this->settled_(now))
        this->phase_ = Phase::OFF;
      break;
    case Phase::OFF:
      break;
  }
}

bool ShowPlayer::next(uint32_t now, Frame &out) {
  this->tick(now);
  if (!this->running() || (this->frame_seen_ && now - this->frame_at_ < FRAME_MS))
    return false;
  const size_t n = this->lamps_.size();
  std::vector<Data> want(n);
  for (size_t i = 0; i < n; i++)
    want[i] = this->want_(i, now);
  auto is_new = [&](size_t i) {
    return want[i].n != 0 &&
           (want[i] != this->state_[i].sent || (this->phase_ == Phase::WHITE && this->state_[i].power != 0));
  };
  auto is_copy = [&](size_t i) { return want[i].n != 0 && !is_new(i) && this->state_[i].copies < COPIES; };
  const uint8_t flashes = this->phase_ == Phase::PLAY && !this->show_.flashes ? 1 : FlashGuard::FLASHES_MAX;
  auto allowed = [&](const std::vector<uint8_t> &lamps) {
    std::vector<FlashGuard::Change> changes;
    for (uint8_t i : lamps)
      changes.push_back({i, seen(want[i], this->state_[i].color)});
    if (this->guard_.allowed(changes, now, flashes))
      return true;
    this->held_++;
    return false;
  };

  // Lamps that get the same can share a command, once a selector has said which lamps they are.
  std::vector<uint8_t> lamps;
  bool copy = false;
  // First finish what selectors were sent for.
  if (!this->selected_.empty() && this->selects_sent_ != 0) {
    const uint8_t first = this->selected_[0];
    bool same = true, open = false;
    for (uint8_t i : this->selected_) {
      same = same && want[i].n != 0 && want[i] == want[first];
      open = open || is_new(i);
    }
    if (same && open && this->selects_sent_ < this->selects_ && allowed(this->selected_))
      lamps = this->selected_;
  }
  std::vector<bool> tried(n, false);
  std::vector<uint8_t> order = this->parts_[0];
  std::stable_sort(order.begin(), order.end(), [this](uint8_t a, uint8_t b) {
    return static_cast<int32_t>(this->state_[a].turn - this->state_[b].turn) < 0;
  });
  for (int pass = 0; pass < 2 && lamps.empty(); pass++) {
    // New values first, but a value that stays gets its repeats too.
    const bool copies = (pass == 0) == (this->since_copy_ >= NEW_IN_A_ROW);
    for (size_t k = 0; k < n && lamps.empty(); k++) {
      const uint8_t i = order[k];
      if (tried[i] || !(copies ? is_copy(i) : is_new(i)))
        continue;
      std::vector<uint8_t> group;
      size_t open = 0;
      for (size_t j = 0; j < n; j++)
        if (j == i || (this->same_group_(i, j) && want[j].n != 0 && want[j] == want[i])) {
          group.push_back(static_cast<uint8_t>(j));
          open += copies ? is_copy(j) : is_new(j);
        }
      std::sort(group.begin(), group.end(),
                [this](uint8_t a, uint8_t b) { return this->lamps_[a].id < this->lamps_[b].id; });
      const bool selected = this->selects_sent_ >= this->selects_ && this->selected_ == group;
      if (open < (selected ? 2 : GROUP_MIN))
        group = {static_cast<uint8_t>(i)};
      for (uint8_t j : group)
        tried[j] = true;
      if (allowed(group)) {
        lamps = group;
        copy = copies;
      }
    }
  }
  // The selector again: when there is nothing else to send, or in place of a shared command that can wait for the next
  // turn. That is a repeat, or a value on the way to the next one. A sudden change goes first, at the start of a step, and
  // one that is about to come finds the radio free. If that never leaves room, it waits once in a while.
  bool again = false;
  if (this->select_again_(now)) {
    const Step &s = this->show_.steps[this->step_];
    const uint32_t t = now - this->step_at_;
    const bool soon = this->step_ms_() - t < FRAME_MS || ((s.op == Op::CHASE || s.op == Op::LAND) && s.ms - t % s.ms < FRAME_MS);
    const bool sudden = t < STEP_START_MS;  // in a chase only one or two lamps change, each with a command of its own
    again = (lamps.empty() || lamps == this->selected_) &&
            ((!soon && (lamps.empty() || copy || !sudden)) || now - this->selected_at_ >= 2 * SELECT_AGAIN_MS);
    if (again)
      lamps = this->selected_;
  }
  if (lamps.empty())
    return false;

  this->ready_.lamps = lamps;
  this->ready_.copy = copy;
  this->ready_.data = want[lamps[0]];
  out.ids.clear();
  for (uint8_t i : lamps)
    out.ids.push_back(this->lamps_[i].id);
  out.type = this->lamps_[lamps[0]].type_code;
  out.data = this->ready_.data;
  this->ready_.kind = again               ? Frame::SELECT
                      : lamps.size() == 1 ? Frame::LAMP
                      : this->selected_ == lamps && this->selects_sent_ >= this->selects_ ? Frame::GROUP
                                                                                          : Frame::SELECT;
  out.kind = this->ready_.kind;
  return true;
}

void ShowPlayer::sent(uint32_t now) {
  this->frame_seen_ = true;
  this->frame_at_ = now;
  const Ready &r = this->ready_;
  if (r.kind == Frame::SELECT) {
    if (this->selected_ != r.lamps) {
      this->selected_ = r.lamps;
      this->selects_sent_ = 0;
    }
    this->selects_sent_ = std::min<int>(this->selects_sent_ + 1, this->selects_);
    this->selected_at_ = now;
    return;
  }
  std::vector<FlashGuard::Change> changes;
  this->frames_++;
  for (uint8_t i : r.lamps) {
    State &s = this->state_[i];
    s.turn = this->frames_;
    changes.push_back({i, seen(r.data, s.color)});
    if (r.data.n == 6) {
      Data full = r.data;
      full.d[0] = 0xFF;
      s.color = seen(full, s.color);
    }
    s.copies = s.sent == r.data ? std::min<int>(s.copies + 1, COPIES) : 1;
    s.sent = r.data;
    if (s.power != 0 && r.data.n == 1 && r.data.d[0] == 0x80)
      s.power--;
  }
  this->guard_.apply(changes, now);
  this->since_copy_ = r.copy ? 0 : std::min<int>(this->since_copy_ + 1, NEW_IN_A_ROW);
}

}  // namespace light_shows
}  // namespace esphome
