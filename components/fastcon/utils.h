// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace esphome
{
    namespace fastcon
    {
        // The same byte with its bits in the opposite order.
        uint8_t reverse_bits(uint8_t byte);

        // CRC-16/X-25: polynomial 0x1021, lowest bit first, start value and final XOR 0xffff.
        uint16_t crc16_x25(const uint8_t *data, size_t len);

        // Bluetooth LE data whitening: the state of its 7-bit shift register (utils.cpp)
        struct WhiteningContext
        {
            uint8_t lfsr{0};
        };

        void whitening_init(uint32_t channel, WhiteningContext &ctx);
        void whitening_encode(std::vector<uint8_t> &data, WhiteningContext &ctx);

        // The one rule for "this is a whitened FastCon frame in the layout a bridge or the phone app puts in its advert
        // data": bytes (after the company ID) that de-whiten (from offset 15, with the seed of advertising channel 37,
        // 38 or 39: 0x25..0x27) to
        //   BRIDGE_FRAME_LONG: a5 5a + header + payload (diag_long_frame_), header at 2, nothing after the payload;
        //   BRIDGE_FRAME_OLD:  71 0f 55 (bit-reversed) + 3 address bytes + header + data + CRC (prepare_payload),
        //                      header at 6, 2 trailing CRC bytes that depend on the header.
        // Such bytes reach a BLE scanner from a sender that pre-whitens like this bridge (the phone app, another
        // bridge: always seed 0x25, whatever the channel, since the scanner undoes the channel's own whitening), or
        // from a raw-radio device that sends the plain frame on a channel (the scanner's de-whitening then leaves
        // that channel's stream on it: seed 0x25..0x27), e.g. the vendor app's "device control uploads"
        // (6d b6 43 68 93 1d = BRIDGE_FRAME_OLD at address C1 C2 C3 on channel 37). Lamps'
        // relays of our frames are NOT in this form: they arrive plain (fastcon_echo.h, OwnFrames). Discovery
        // answers, status replies and heartbeats in their usual form are plain too; a frame in one of these layouts
        // is only filtered (not decoded) by the pairing decoder and the pairing watch.
        // Detection only compares the first bytes against markers computed once (no allocation). `dewhitened`
        // (optional, room for len bytes) receives the de-whitened bytes.
        enum BridgeFrameLayout : uint8_t { BRIDGE_FRAME_NONE = 0, BRIDGE_FRAME_LONG = 1, BRIDGE_FRAME_OLD = 2 };
        BridgeFrameLayout bridge_frame_layout(const uint8_t *data, size_t len, uint8_t *dewhitened = nullptr);

        std::vector<char> vector_to_hex_string(std::vector<uint8_t> &data);
    } // namespace fastcon
} // namespace esphome