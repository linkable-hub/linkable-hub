// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once
#include <cstdint>
#include <cstring>
#include <map>
#include <vector>
namespace esphome {
// In-memory flash: survives "reboots" within one test process (a new controller loads it).
inline std::map<uint32_t, std::vector<uint8_t>> &g_flash() { static std::map<uint32_t, std::vector<uint8_t>> f; return f; }
// Writes staged by save() and not yet committed by sync() (like ESPHome: save() alone does not reach flash).
inline std::map<uint32_t, std::vector<uint8_t>> &g_flash_pending() { static std::map<uint32_t, std::vector<uint8_t>> f; return f; }
// Test knobs: make every save fail, make every sync fail (staged writes are dropped), and count save attempts.
inline bool &g_flash_fail() { static bool f = false; return f; }
inline bool &g_sync_fail() { static bool f = false; return f; }
inline bool &g_sync_other_fails() { static bool f = false; return f; }  // sync() writes, but says another write failed
inline int &g_flash_saves() { static int n = 0; return n; }
inline std::map<uint32_t, int> &g_flash_saves_of() { static std::map<uint32_t, int> n; return n; }  // the same for each key
class ESPPreferenceObject {
 public:
  ESPPreferenceObject() = default;
  ESPPreferenceObject(uint32_t key, size_t size) : key_(key), size_(size) {}
  template<typename T> bool save(const T *src) {
    g_flash_saves()++;
    g_flash_saves_of()[key_]++;
    if (size_ != sizeof(T) || g_flash_fail()) return false;
    auto &v = g_flash_pending()[key_]; v.assign(reinterpret_cast<const uint8_t *>(src), reinterpret_cast<const uint8_t *>(src) + sizeof(T));
    return true;
  }
  template<typename T> bool load(T *dst) {
    auto it = g_flash().find(key_);
    if (it == g_flash().end() || it->second.size() != sizeof(T) || size_ != sizeof(T)) return false;
    memcpy(dst, it->second.data(), sizeof(T)); return true;
  }
 private:
  uint32_t key_{0}; size_t size_{0};
};
class ESPPreferences {
 public:
  template<typename T> ESPPreferenceObject make_preference(uint32_t key) { return ESPPreferenceObject(key, sizeof(T)); }
  bool sync() {
    if (g_sync_fail()) { g_flash_pending().clear(); return false; }
    for (auto &e : g_flash_pending()) g_flash()[e.first] = e.second;
    g_flash_pending().clear();
    return !g_sync_other_fails();
  }
};
inline ESPPreferences *global_preferences = new ESPPreferences();
}  // namespace esphome
