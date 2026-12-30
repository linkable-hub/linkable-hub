// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
#pragma once

#include <vector>
#include <array>
#include <cstdint>
#include "utils.h"

namespace esphome
{
    namespace fastcon
    {
        static const std::array<uint8_t, 4> DEFAULT_ENCRYPT_KEY = {0x5e, 0x36, 0x7b, 0xc4};
        static const std::array<uint8_t, 3> DEFAULT_BLE_FASTCON_ADDRESS = {0xC1, 0xC2, 0xC3};

        // The 4 header bytes, before the checksum is added (docs/protocols/fastcon.md, "Frame header").
        struct FrameHeader
        {
            uint8_t type;      // 0..7
            uint8_t high;      // light ID bits 8..11
            bool forward;      // lamps relay the frame
            uint8_t sequence;
            uint8_t key_check;
        };
        // Header with checksum, then the payload under `key`.
        std::vector<uint8_t> frame_body(const FrameHeader &header, const std::array<uint8_t, 4> &key,
                                        const std::vector<uint8_t> &payload);

        // A short frame as it goes into the advert: marker, address, `data` (a frame_body), CRC, all whitened.
        std::vector<uint8_t> prepare_payload(const std::vector<uint8_t> &addr, const std::vector<uint8_t> &data);
    } // namespace fastcon
} // namespace esphome