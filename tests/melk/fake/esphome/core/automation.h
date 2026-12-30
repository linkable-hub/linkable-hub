// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Host-test stand-in for ESPHome's CallbackManager and Trigger.
#include <functional>
#include <vector>
namespace esphome {
template<typename T> class CallbackManager;
template<typename... Ts> class CallbackManager<void(Ts...)> {
 public:
  void add(std::function<void(Ts...)> &&cb) { this->cbs_.push_back(std::move(cb)); }
  void call(Ts... args) {
    for (auto &cb : this->cbs_) cb(args...);
  }

 protected:
  std::vector<std::function<void(Ts...)>> cbs_;
};
template<typename... Ts> class Trigger {
 public:
  void trigger(Ts... x) {}
};
}  // namespace esphome
