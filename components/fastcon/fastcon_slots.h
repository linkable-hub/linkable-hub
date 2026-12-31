// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
//
// Lamps added without a new firmware (`lamp_slots:`): what other code uses. The bridge has a fixed number of spare
// lights; each lamp in this list has one. Reached with FastconController::slots(), nullptr without `lamp_slots:`.
// Implementation: fastcon_lamp_slots.h.
//
// add(), remove() and rename() change the saved list and never send anything to a lamp. Home Assistant reads the lights
// only when it connects, so the bridge restarts by itself some seconds after the last change. Main loop only.
// A lamp that this bridge pairs gets a slot by itself a moment later (name "Lamp <number>"): use rename(), not add().
#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace esphome {
namespace fastcon {

// The light platform's light_type. Stored in flash: never renumber.
enum class LampKind : uint8_t { RGBCW = 0, RGBW = 1, RGB = 2, CCT = 3, DIMMABLE = 4, INVALID = 0xff };

struct LampSlot {
  uint32_t uid{0};     // the lamp's identity in Home Assistant: random, stays when the lamp is renamed
  uint8_t light_id{0};
  uint8_t kvno{0};     // number of the key it is on, 0 = the base key (as in the key ring)
  LampKind kind{LampKind::DIMMABLE};
  std::array<uint8_t, 6> did{};  // device ID, all 0 = not known (added by number, not paired here)
  std::string name;
};

class LampSlots {
 public:
  virtual ~LampSlots() = default;
  // Gives the lamp a free slot. An empty name becomes "Lamp <number>". Returns its place in list(), or -1: no slot is
  // free, or it is refused (the number has a light already, unknown key number, bad name). last_error() says why.
  // kvno 0 = the key the bridge uses for that light ID already.
  virtual int add(uint8_t light_id, uint8_t kvno, LampKind kind, const std::string &name) = 0;
  // Forgets the lamp here. The lamp keeps its number and key and must be reset by hand to be paired again.
  virtual bool remove(uint8_t light_id) = 0;
  virtual bool rename(uint8_t light_id, const std::string &name) = 0;
  virtual const std::vector<LampSlot> &list() const = 0;
  virtual size_t capacity() const = 0;
  virtual const std::string &last_error() const = 0;
};

}  // namespace fastcon
}  // namespace esphome
