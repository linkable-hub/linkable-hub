// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
#pragma once
#include <cstdint>
#include <vector>
namespace esphome { namespace ota {
enum OTAState { OTA_COMPLETED = 0, OTA_STARTED, OTA_IN_PROGRESS, OTA_ABORT, OTA_ERROR };
class OTAComponent {};
class OTAGlobalStateListener {
 public:
  virtual void on_ota_global_state(OTAState state, float progress, uint8_t error, OTAComponent *component) = 0;

 protected:
  ~OTAGlobalStateListener() = default;
};
// ESPHome's updates tell the listeners. A test calls notify_ota_state().
class OTAGlobalCallback {
 public:
  void add_global_state_listener(OTAGlobalStateListener *l) { listeners.push_back(l); }
  void notify_ota_state(OTAState s) {
    for (auto *l : listeners) l->on_ota_global_state(s, 0, 0, nullptr);
  }
  std::vector<OTAGlobalStateListener *> listeners;
};
inline OTAGlobalCallback *get_global_ota_callback() { static OTAGlobalCallback c; return &c; }
}}  // namespace esphome::ota
