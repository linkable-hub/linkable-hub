// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// The link's Crypto interface on the host, with OpenSSL. The device uses mbedTLS (bridge_link_crypto.cpp); both are
// checked against the same published vectors.
#include <openssl/evp.h>
#include <openssl/hmac.h>
#include "bridge_link_session.h"

struct HostCrypto : public esphome::bridge_link::Crypto {
  uint32_t seed{1};  // reproducible "random" numbers, different on every call
  bool random_ok{true};
  bool random(uint8_t *out, size_t len) override {
    for (size_t i = 0; i < len; i++) {
      seed = seed * 1103515245u + 12345u;
      out[i] = seed >> 16;
    }
    return random_ok;
  }
  bool hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *data, size_t len, uint8_t out[32]) override {
    unsigned n = 32;
    static const uint8_t EMPTY[1] = {0};
    return HMAC(EVP_sha256(), key_len ? key : EMPTY, (int) key_len, data, len, out, &n) != nullptr && n == 32;
  }
  bool seal(const uint8_t key[32], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len, const uint8_t *in,
            size_t len, uint8_t *out, uint8_t tag[16]) override {
    EVP_CIPHER_CTX *c = EVP_CIPHER_CTX_new();
    int n = 0;
    bool ok = EVP_EncryptInit_ex(c, EVP_aes_256_gcm(), nullptr, key, nonce) == 1 &&
              EVP_EncryptUpdate(c, nullptr, &n, aad, (int) aad_len) == 1 &&
              EVP_EncryptUpdate(c, out, &n, in, (int) len) == 1 && EVP_EncryptFinal_ex(c, out + n, &n) == 1 &&
              EVP_CIPHER_CTX_ctrl(c, EVP_CTRL_GCM_GET_TAG, 16, tag) == 1;
    EVP_CIPHER_CTX_free(c);
    return ok;
  }
  bool open(const uint8_t key[32], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len, const uint8_t *in,
            size_t len, const uint8_t tag[16], uint8_t *out) override {
    EVP_CIPHER_CTX *c = EVP_CIPHER_CTX_new();
    int n = 0;
    bool ok = EVP_DecryptInit_ex(c, EVP_aes_256_gcm(), nullptr, key, nonce) == 1 &&
              EVP_DecryptUpdate(c, nullptr, &n, aad, (int) aad_len) == 1 &&
              EVP_DecryptUpdate(c, out, &n, in, (int) len) == 1 &&
              EVP_CIPHER_CTX_ctrl(c, EVP_CTRL_GCM_SET_TAG, 16, const_cast<uint8_t *>(tag)) == 1 &&
              EVP_DecryptFinal_ex(c, out + n, &n) == 1;
    EVP_CIPHER_CTX_free(c);
    return ok;
  }
};
