// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
#include <vector>
#include <cstdio>
#include "esphome/core/log.h"
#include "utils.h"

namespace esphome
{
    namespace fastcon
    {
        uint8_t reverse_bits(uint8_t byte)
        {
            // Swap the halves, then the pairs, then the neighbors.
            byte = (byte >> 4) | (byte << 4);
            byte = ((byte & 0xcc) >> 2) | ((byte & 0x33) << 2);
            return ((byte & 0xaa) >> 1) | ((byte & 0x55) << 1);
        }

        uint16_t crc16_x25(const uint8_t *data, size_t len)
        {
            uint16_t crc = 0xffff;
            while (len-- > 0)
            {
                crc ^= *data++;
                for (int bit = 0; bit < 8; bit++)
                    crc = (crc >> 1) ^ ((crc & 1) ? 0x8408 : 0);
            }
            return crc ^ 0xffff;
        }

        // Data whitening of Bluetooth LE (Core Specification, Vol 6, Part B, 3.2): a 7-bit shift register with the
        // polynomial x^7 + x^4 + 1. Position 0 starts as 1 and positions 1 to 6 hold the channel number, highest bit
        // first. Bit i of `lfsr` is position i.
        void whitening_init(uint32_t channel, WhiteningContext &ctx)
        {
            ctx.lfsr = 1;
            for (int position = 1; position <= 6; position++)
                ctx.lfsr |= ((channel >> (6 - position)) & 1) << position;
        }

        // One byte, lowest bit first: position 6 is XORed with the data bit, then goes back into positions 0 and 4.
        // The stream does not depend on the data, so the same call whitens and de-whitens.
        static uint8_t whitening_step(uint8_t byte, WhiteningContext &ctx)
        {
            for (int bit = 0; bit < 8; bit++)
            {
                const uint8_t out = (ctx.lfsr >> 6) & 1;
                byte ^= out << bit;
                ctx.lfsr = ((ctx.lfsr << 1) & 0x7f) | out;
                ctx.lfsr ^= out << 4;
            }
            return byte;
        }

        void whitening_encode(std::vector<uint8_t> &data, WhiteningContext &ctx)
        {
            for (auto &byte : data)
                byte = whitening_step(byte, ctx);
        }

        // Frames as a bridge whitens them: 15 leading bytes (not sent) go through the stream first, then the bytes on
        // air. Seeds of advertising channels 37, 38 and 39.
        static const uint32_t BRIDGE_SEED_FIRST = 0x25;
        static const size_t BRIDGE_SEEDS = 3;
        static const size_t BRIDGE_SKIP = 15;

        namespace
        {
            // The first 3 whitened bytes of each layout's marker, per seed: computed once, so detection only compares.
            struct BridgeMarkers
            {
                uint8_t lead[BRIDGE_SEEDS][3]; // whitening stream at offsets 15..17 (XOR it to de-whiten)
                BridgeMarkers()
                {
                    for (size_t s = 0; s < BRIDGE_SEEDS; s++)
                    {
                        WhiteningContext ctx;
                        whitening_init(BRIDGE_SEED_FIRST + s, ctx);
                        for (size_t i = 0; i < BRIDGE_SKIP; i++)
                            whitening_step(0, ctx);
                        for (size_t i = 0; i < 3; i++)
                            lead[s][i] = whitening_step(0, ctx);
                    }
                }
            };
            const BridgeMarkers &bridge_markers()
            {
                static const BridgeMarkers markers; // built on first use, no heap
                return markers;
            }
        } // namespace

        BridgeFrameLayout bridge_frame_layout(const uint8_t *data, size_t len, uint8_t *dewhitened)
        {
            if (len < 2 + 4)
                return BRIDGE_FRAME_NONE;
            static const uint8_t OLD_MARK[3] = {0x8e, 0xf0, 0xaa}; // 71 0f 55, bits reversed
            const BridgeMarkers &m = bridge_markers();
            for (size_t s = 0; s < BRIDGE_SEEDS; s++)
            {
                const uint32_t seed = BRIDGE_SEED_FIRST + s;
                const uint8_t *k = m.lead[s];
                BridgeFrameLayout layout = BRIDGE_FRAME_NONE;
                if ((data[0] ^ k[0]) == 0xa5 && (data[1] ^ k[1]) == 0x5a)
                    layout = BRIDGE_FRAME_LONG;
                else if (len >= 6 + 4 + 2 && (data[0] ^ k[0]) == OLD_MARK[0] && (data[1] ^ k[1]) == OLD_MARK[1] &&
                         (data[2] ^ k[2]) == OLD_MARK[2])
                    layout = BRIDGE_FRAME_OLD;
                if (layout == BRIDGE_FRAME_NONE)
                    continue;
                if (dewhitened != nullptr)
                {
                    // An XOR stream: applying it again undoes it.
                    WhiteningContext ctx;
                    whitening_init(seed, ctx);
                    for (size_t i = 0; i < BRIDGE_SKIP; i++)
                        whitening_step(0, ctx);
                    for (size_t i = 0; i < len; i++)
                        dewhitened[i] = whitening_step(data[i], ctx);
                }
                return layout;
            }
            return BRIDGE_FRAME_NONE;
        }

        std::vector<char> vector_to_hex_string(std::vector<uint8_t> &data)
        {
            std::vector<char> hex_str(data.size() * 2 + 1); // Allocate the vector with the required size
            for (size_t i = 0; i < data.size(); i++)
            {
                sprintf(hex_str.data() + (i * 2), "%02X", data[i]);
            }
            hex_str[data.size() * 2] = '\0'; // Ensure null termination
            return hex_str;
        }
    } // namespace fastcon
} // namespace esphome