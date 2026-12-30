// SPDX-FileCopyrightText: 2026 Zoft123
// SPDX-License-Identifier: GPL-3.0-or-later
// Builds frames with the firmware's protocol.cpp and utils.cpp for test_pc_bluetooth.py.
// Each input line: short|long|body <type> <light ID bits 8..11> <sequence> <key hex> <payload hex>. Prints the frame as hex.
#include <cstdio>
#include <iostream>
#include <string>
#include "protocol.h"
using namespace esphome::fastcon;

static std::vector<uint8_t> bytes(const std::string &hex) {
  std::vector<uint8_t> out;
  for (size_t i = 0; i + 1 < hex.size(); i += 2)
    out.push_back(static_cast<uint8_t>(std::stoul(hex.substr(i, 2), nullptr, 16)));
  return out;
}

int main() {
  std::string kind, key_hex, payload;
  int type, high, sequence;
  while (std::cin >> kind >> type >> high >> sequence >> key_hex >> payload) {
    const auto k = bytes(key_hex);
    const std::array<uint8_t, 4> key = {k.at(0), k.at(1), k.at(2), k.at(3)};
    auto frame = frame_body({static_cast<uint8_t>(type), static_cast<uint8_t>(high), true, static_cast<uint8_t>(sequence),
                             key[3]}, key, bytes(payload));
    if (kind == "short") {
      frame = prepare_payload({DEFAULT_BLE_FASTCON_ADDRESS.begin(), DEFAULT_BLE_FASTCON_ADDRESS.end()}, frame);
    } else if (kind == "long") {  // as FastconController::diag_long_frame_
      std::vector<uint8_t> buf(15, 0);
      buf.insert(buf.end(), {0xa5, 0x5a});
      buf.insert(buf.end(), frame.begin(), frame.end());
      WhiteningContext ctx;
      whitening_init(0x25, ctx);
      whitening_encode(buf, ctx);
      frame.assign(buf.begin() + 15, buf.end());
    }
    for (uint8_t b : frame)
      printf("%02x", b);
    printf("\n");
  }
}
