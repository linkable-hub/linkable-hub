// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
// Copyright (c) 2026 Chris Valentino
// MIT notices: components/fastcon/LICENSE. Provenance: CREDITS.md.
#include "protocol.h"

// Written from the frame layout in docs/protocols/fastcon.md ("Frame header", "Short frames on air").
namespace esphome
{
    namespace fastcon
    {
        std::vector<uint8_t> frame_body(const FrameHeader &header, const std::array<uint8_t, 4> &key,
                                        const std::vector<uint8_t> &payload)
        {
            if (key == std::array<uint8_t, 4>{})
                return {};  // zeros encrypt nothing: no such frame is ever made (queueCommand refuses it)
            const uint8_t first = (header.forward ? 0x80 : 0x00) | ((header.type & 0x07) << 4) | (header.high & 0x0f);
            uint8_t sum = first + header.sequence + header.key_check;
            for (uint8_t byte : payload)
                sum += byte;

            std::vector<uint8_t> body{first, header.sequence, header.key_check, sum};
            body.reserve(body.size() + payload.size());
            for (size_t i = 0; i < DEFAULT_ENCRYPT_KEY.size(); i++)
                body[i] ^= DEFAULT_ENCRYPT_KEY[i];
            for (size_t i = 0; i < payload.size(); i++)
                body.push_back(payload[i] ^ key[i % key.size()]);
            return body;
        }

        std::vector<uint8_t> prepare_payload(const std::vector<uint8_t> &addr, const std::vector<uint8_t> &data)
        {
            // Whitening starts 15 bytes before the first byte on air, so 15 zero bytes go through it first.
            static const size_t SKIP = 15;
            static const uint8_t MARKER[3] = {0x71, 0x0f, 0x55};
            if (data.empty())
                return {};

            std::vector<uint8_t> frame(SKIP, 0);
            frame.reserve(SKIP + sizeof(MARKER) + addr.size() + data.size() + 2);
            // Marker and address go out highest bit first, and the address last byte first.
            for (uint8_t byte : MARKER)
                frame.push_back(reverse_bits(byte));
            const size_t covered = frame.size(); // the CRC covers the address and the body, as they are on air
            for (auto byte = addr.rbegin(); byte != addr.rend(); ++byte)
                frame.push_back(reverse_bits(*byte));
            frame.insert(frame.end(), data.begin(), data.end());
            const uint16_t crc = crc16_x25(frame.data() + covered, frame.size() - covered);
            frame.push_back(crc & 0xff);
            frame.push_back(crc >> 8);

            WhiteningContext whitening;
            whitening_init(0x25, whitening);
            whitening_encode(frame, whitening);
            frame.erase(frame.begin(), frame.begin() + SKIP);
            return frame;
        }
    } // namespace fastcon
} // namespace esphome
