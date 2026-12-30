// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
namespace esphome {
namespace api {
struct APIServer {
  bool is_connected() const { return true; }
};
extern APIServer *global_api_server;
}  // namespace api
}  // namespace esphome
