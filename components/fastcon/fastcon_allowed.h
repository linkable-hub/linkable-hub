// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once

#include "esphome/core/defines.h"
#include "esphome/core/log.h"
#if defined(USE_API_NOISE) && !defined(USE_API_NOISE_PSK_FROM_YAML)
#include "esphome/components/api/api_server.h"
#endif

namespace esphome::fastcon {

// For the actions in packages/fastcon*.yaml that read or change keys, slots or pairing. With `encryption:` and no key for Home
// Assistant yet (docs/INSTALL.md), anybody in the network can call them, so they wait until it has one. Home Assistant sets it
// before it calls actions. With a key in the YAML, or without `encryption:`, nothing is refused.
inline bool allowed([[maybe_unused]] const char *action) {
#if defined(USE_API_NOISE) && !defined(USE_API_NOISE_PSK_FROM_YAML)
  if (api::global_api_server == nullptr || !api::global_api_server->get_noise_ctx().has_psk()) {
    ESP_LOGW("fastcon", "%s refused: this bridge has no encryption key for Home Assistant yet", action);
    return false;
  }
#endif
  return true;
}

}  // namespace esphome::fastcon
