// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once
#include <cstdint>
namespace esphome {
class Device {
 public:
  void set_device_id(uint32_t id) { id_ = id; }
  uint32_t get_device_id() { return id_; }
  void set_name(const char *name) { name_ = name; }
  const char *get_name() { return name_; }
 private:
  uint32_t id_{0};
  const char *name_ = "";
};
}  // namespace esphome
