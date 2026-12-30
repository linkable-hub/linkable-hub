// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
#ifdef USE_ESP32
// The device's Crypto: mbedTLS (already in every ESP-IDF build) and the hardware random number generator.
#include "bridge_link_session.h"

namespace esphome {
namespace bridge_link {

class MbedCrypto : public Crypto {
 public:
  bool random(uint8_t *out, size_t len) override;
  bool hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *data, size_t len, uint8_t out[32]) override;
  bool seal(const uint8_t key[KEY_LEN], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len, const uint8_t *in,
            size_t len, uint8_t *out, uint8_t tag[TAG_LEN]) override;
  bool open(const uint8_t key[KEY_LEN], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len, const uint8_t *in,
            size_t len, const uint8_t tag[TAG_LEN], uint8_t *out) override;
};

}  // namespace bridge_link
}  // namespace esphome
#endif
