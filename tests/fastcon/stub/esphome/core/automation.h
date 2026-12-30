// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once
#include <functional>
#include <utility>
#include <vector>
namespace esphome {
template<typename... Ts> class CallbackManager;
template<typename... Ts> class CallbackManager<void(Ts...)> {
 public:
  void add(std::function<void(Ts...)> &&cb) { cbs_.push_back(std::move(cb)); }
  void call(Ts... args) { for (auto &cb : cbs_) cb(args...); }
 private:
  std::vector<std::function<void(Ts...)>> cbs_;
};
template<typename... Ts> class Trigger {
 public:
  std::function<void(Ts...)> on_trigger;
  void trigger(Ts... x) { if (on_trigger) on_trigger(x...); }
};
}  // namespace esphome
