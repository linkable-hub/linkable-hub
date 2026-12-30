// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#ifdef USE_ESP32
#include "bridge_link_crypto.h"
#include <algorithm>
#include <vector>
#include "esphome/core/helpers.h"

// ESP-IDF 6 (ESPHome 2026.12) ships mbedTLS 4, which only offers the PSA interface. Older versions keep the classic one.
#ifndef BRIDGE_LINK_PSA
#if __has_include(<mbedtls/gcm.h>)
#define BRIDGE_LINK_PSA 0
#else
#define BRIDGE_LINK_PSA 1
#endif
#endif
#if BRIDGE_LINK_PSA
#include <psa/crypto.h>
#else
#include <mbedtls/gcm.h>
#include <mbedtls/md.h>
#endif

namespace esphome {
namespace bridge_link {

bool MbedCrypto::random(uint8_t *out, size_t len) { return random_bytes(out, len); }

#if BRIDGE_LINK_PSA

namespace {
// One key for one operation, destroyed again at the end of the scope.
class PsaKey {
 public:
  PsaKey(psa_key_type_t type, psa_algorithm_t alg, psa_key_usage_t usage, const uint8_t *key, size_t len) {
    if (psa_crypto_init() != PSA_SUCCESS)  // does nothing when already done
      return;
    psa_key_attributes_t attr = PSA_KEY_ATTRIBUTES_INIT;
    psa_set_key_type(&attr, type);
    psa_set_key_algorithm(&attr, alg);
    psa_set_key_usage_flags(&attr, usage);
    this->ok_ = psa_import_key(&attr, key, len, &this->id_) == PSA_SUCCESS;
  }
  ~PsaKey() {
    if (this->ok_)
      psa_destroy_key(this->id_);
  }
  PsaKey(const PsaKey &) = delete;
  PsaKey &operator=(const PsaKey &) = delete;
  bool ok() const { return this->ok_; }
  psa_key_id_t id() const { return this->id_; }

 protected:
  psa_key_id_t id_{};
  bool ok_{false};
};
}  // namespace

bool MbedCrypto::hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *data, size_t len, uint8_t out[32]) {
  static const uint8_t ZERO = 0;  // PSA refuses an empty key; HMAC pads keys with zeros, so one zero byte is the same key
  const psa_algorithm_t alg = PSA_ALG_HMAC(PSA_ALG_SHA_256);
  PsaKey k(PSA_KEY_TYPE_HMAC, alg, PSA_KEY_USAGE_SIGN_MESSAGE, key_len != 0 ? key : &ZERO, key_len != 0 ? key_len : 1);
  size_t written = 0;
  return k.ok() && psa_mac_compute(k.id(), alg, data, len, out, 32, &written) == PSA_SUCCESS && written == 32;
}

bool MbedCrypto::seal(const uint8_t key[KEY_LEN], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len,
                      const uint8_t *in, size_t len, uint8_t *out, uint8_t tag[TAG_LEN]) {
  PsaKey k(PSA_KEY_TYPE_AES, PSA_ALG_GCM, PSA_KEY_USAGE_ENCRYPT, key, KEY_LEN);
  std::vector<uint8_t> both(len + TAG_LEN);  // PSA puts the tag right behind the data
  size_t written = 0;
  if (!k.ok() || psa_aead_encrypt(k.id(), PSA_ALG_GCM, nonce, 12, aad, aad_len, in, len, both.data(), both.size(),
                                  &written) != PSA_SUCCESS || written != both.size())
    return false;
  std::copy(both.begin(), both.begin() + len, out);
  std::copy(both.begin() + len, both.end(), tag);
  return true;
}

bool MbedCrypto::open(const uint8_t key[KEY_LEN], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len,
                      const uint8_t *in, size_t len, const uint8_t tag[TAG_LEN], uint8_t *out) {
  PsaKey k(PSA_KEY_TYPE_AES, PSA_ALG_GCM, PSA_KEY_USAGE_DECRYPT, key, KEY_LEN);
  std::vector<uint8_t> both(in, in + len);
  both.insert(both.end(), tag, tag + TAG_LEN);
  size_t written = 0;
  const bool ok = k.ok() && psa_aead_decrypt(k.id(), PSA_ALG_GCM, nonce, 12, aad, aad_len, both.data(), both.size(), out,
                                             len, &written) == PSA_SUCCESS && written == len;
  if (!ok)
    std::fill(out, out + len, 0);  // as the classic interface does: nothing unchecked is left behind
  return ok;
}

#else

bool MbedCrypto::hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *data, size_t len, uint8_t out[32]) {
  return mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), key, key_len, data, len, out) == 0;
}

bool MbedCrypto::seal(const uint8_t key[KEY_LEN], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len,
                      const uint8_t *in, size_t len, uint8_t *out, uint8_t tag[TAG_LEN]) {
  mbedtls_gcm_context c;
  mbedtls_gcm_init(&c);
  const bool ok = mbedtls_gcm_setkey(&c, MBEDTLS_CIPHER_ID_AES, key, KEY_LEN * 8) == 0 &&
                  mbedtls_gcm_crypt_and_tag(&c, MBEDTLS_GCM_ENCRYPT, len, nonce, 12, aad, aad_len, in, out, TAG_LEN,
                                            tag) == 0;
  mbedtls_gcm_free(&c);
  return ok;
}

bool MbedCrypto::open(const uint8_t key[KEY_LEN], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len,
                      const uint8_t *in, size_t len, const uint8_t tag[TAG_LEN], uint8_t *out) {
  mbedtls_gcm_context c;
  mbedtls_gcm_init(&c);
  const bool ok = mbedtls_gcm_setkey(&c, MBEDTLS_CIPHER_ID_AES, key, KEY_LEN * 8) == 0 &&
                  mbedtls_gcm_auth_decrypt(&c, len, nonce, 12, aad, aad_len, tag, TAG_LEN, in, out) == 0;
  mbedtls_gcm_free(&c);
  return ok;
}

#endif  // BRIDGE_LINK_PSA

}  // namespace bridge_link
}  // namespace esphome
#endif
