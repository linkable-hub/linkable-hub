// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Host stub: the names of an entity (ESPHome fills std::span buffers, here plain arrays).
#pragma once
#include <cstddef>
#include <string>
namespace esphome {
static constexpr size_t ENTITY_NAME_BUF_SIZE = 121;
static constexpr size_t OBJECT_ID_MAX_LEN = 128;
class StringRef {
 public:
  StringRef(const char *s, size_t len) : s_(s), len_(len) {}
  const char *c_str() const { return s_; }
  size_t size() const { return len_; }
 private:
  const char *s_;
  size_t len_;
};
class EntityBase {
 public:
  std::string name{"Lamp"}, object_id{"lamp"};
  bool internal{false};
  bool is_internal() const { return internal; }
  StringRef get_name_to(char (&)[ENTITY_NAME_BUF_SIZE]) const { return {name.c_str(), name.size()}; }
  StringRef get_object_id_to(char (&)[OBJECT_ID_MAX_LEN]) const { return {object_id.c_str(), object_id.size()}; }
};
}  // namespace esphome
