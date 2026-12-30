// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// What the controller needs from a light show (components/light_shows). Compiled only with that component.
#pragma once
#include <cstdint>
#include <vector>

namespace esphome {
namespace fastcon {

class ShowSource {
 public:
  virtual ~ShowSource() = default;
  // Nothing else is waiting: the show's frame for this moment, or false. frame_sent() follows if the radio took it; else
  // the frame is forgotten and this is asked again.
  virtual bool next_frame(uint32_t now, std::vector<uint8_t> &frame) = 0;
  virtual void frame_sent(uint32_t now) = 0;
  // Someone else commands these lights (0 = a scene or the whole mesh, so nobody knows which).
  virtual void lights_commanded(const std::vector<uint8_t> &ids) = 0;
  // The light data this lamp got from anything but a show, or is thought to show after a start.
  virtual void light_data(uint8_t id, const std::vector<uint8_t> &data) = 0;
};

}  // namespace fastcon
}  // namespace esphome
