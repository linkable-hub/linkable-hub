// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// What the light entities of the lamps in group lights show, so that a group light and its lamps' own entities agree.
// Everyone writes here what a lamp is asked to show; a group light works out its own state from it, and tells the lamps'
// entities what it sent. Lamps in no group light are ignored. No radio, no lamp state: see fastcon_group_light.cpp.
#pragma once
#include <cmath>
#include <cstdint>
#include <functional>
#include <vector>
#include "esphome/components/light/color_mode.h"
#include "esphome/components/light/light_color_values.h"

namespace esphome {
namespace fastcon {

// The same to look at: ESPHome's own rounding (normalized colors) is no difference, nor is the color of a light that is off.
inline bool same_light(const light::LightColorValues &a, const light::LightColorValues &b) {
  using light::ColorMode;
  auto near = [](float x, float y) { return std::fabs(x - y) < 0.002f; };
  if (a.is_on() != b.is_on())
    return false;
  if (!a.is_on())
    return true;
  const ColorMode mode = a.get_color_mode();
  if (mode != b.get_color_mode() || !near(a.get_brightness(), b.get_brightness()))
    return false;
  if ((mode == ColorMode::RGB || mode == ColorMode::RGB_WHITE || mode == ColorMode::RGB_COLD_WARM_WHITE) &&
      !(near(a.get_color_brightness(), b.get_color_brightness()) && near(a.get_red(), b.get_red()) &&
        near(a.get_green(), b.get_green()) && near(a.get_blue(), b.get_blue())))
    return false;
  if (mode == ColorMode::RGB_WHITE && !near(a.get_white(), b.get_white()))
    return false;
  if ((mode == ColorMode::COLD_WARM_WHITE || mode == ColorMode::RGB_COLD_WARM_WHITE) &&
      !(near(a.get_cold_white(), b.get_cold_white()) && near(a.get_warm_white(), b.get_warm_white())))
    return false;
  return true;
}

class LightBoard {
 public:
  struct Lamp {
    uint8_t id{0};
    bool known{false};
    light::LightColorValues values{};
    uint32_t order{0};  // of the last change someone asked for (next_order)
    uint32_t noted{0};  // the order the last note() dealt with
    uint32_t seen{0};   // which change last made its values different, in the same numbers
    uint16_t type_code{0};  // from its group light (type_code), 0 = not given
  };

  void watch(uint8_t id) {
    if (this->find(id) == nullptr) {
      this->lamps_.emplace_back();
      this->lamps_.back().id = id;
    }
  }
  const Lamp *find(uint8_t id) const {
    for (const auto &l : this->lamps_)
      if (l.id == id)
        return &l;
    return nullptr;
  }
  void set_type_code(uint8_t id, uint16_t type_code) {
    Lamp *l = this->find_(id);
    if (l != nullptr && type_code != 0)
      l->type_code = type_code;
  }
  // Changes to a lamp and to its groups can be waiting at the same time, and ESPHome writes them in the order of the
  // YAML. Each takes a number when it is asked for: the highest wins.
  uint32_t next_order() { return ++this->order_; }
  void changed(uint8_t id) {
    if (Lamp *l = this->find_(id))
      l->order = this->next_order();
  }
  void set_order(uint8_t id, uint32_t order) {
    if (Lamp *l = this->find_(id))
      l->order = order;
  }
  bool newer_than(uint8_t id, uint32_t order) const {
    const Lamp *l = this->find(id);
    return l != nullptr && static_cast<int32_t>(l->order - order) > 0;
  }
  void note(uint8_t id, const light::LightColorValues &values) {
    Lamp *l = this->find_(id);
    if (l == nullptr)
      return;
    if (!l->known || !same_light(l->values, values)) {
      this->version_++;
      // Asked for: its number, as changes can be written in another order. Else (a status reply, an effect) it is new.
      l->seen = l->order != l->noted ? l->order : this->next_order();
    }
    l->noted = l->order;
    l->known = true;
    l->values = values;
  }
  // Goes up with every difference.
  uint32_t version() const { return this->version_; }

  // A group light sent `values` to this lamp: its own entity shows them, without sending.
  void add_on_show(std::function<void(uint8_t, const light::LightColorValues &)> &&cb) {
    this->show_.push_back(std::move(cb));
  }
  void show(uint8_t id, const light::LightColorValues &values) {
    for (const auto &cb : this->show_)
      cb(id, values);
  }

 protected:
  Lamp *find_(uint8_t id) { return const_cast<Lamp *>(this->find(id)); }

  std::vector<Lamp> lamps_;
  std::vector<std::function<void(uint8_t, const light::LightColorValues &)>> show_;
  uint32_t order_{0};
  uint32_t version_{0};
};

}  // namespace fastcon
}  // namespace esphome
