// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Bridge link session: mutual authentication from a pre-shared key and the encrypted channel after it. Pure C++; the
// cryptographic primitives come through Crypto (mbedTLS on the device, OpenSSL in the host tests).
//
//   primary -> secondary  HELLO        fresh primary nonce
//   secondary -> primary  HELLO_REPLY  fresh secondary nonce
//   primary -> secondary  AUTH         HMAC(auth key, version || "hub " || nonces), first 16 bytes
//   secondary -> primary  AUTH_REPLY   HMAC(auth key, version || "node" || nonces), first 16 bytes
//   both         DATA         AES-256-GCM, one key per direction, counter as nonce, header authenticated
//
// All keys are derived per session with HKDF-SHA256 from the link key and both nonces. The secondary proves itself only
// after the primary did, so a stranger that connects learns nothing but a random number.
#include "bridge_link_proto.h"

namespace esphome {
namespace bridge_link {

static const size_t KEY_LEN = 32;

class Crypto {
 public:
  virtual ~Crypto() = default;
  virtual bool random(uint8_t *out, size_t len) = 0;
  virtual bool hmac_sha256(const uint8_t *key, size_t key_len, const uint8_t *data, size_t len, uint8_t out[32]) = 0;
  // AES-256-GCM, 12-byte nonce, 16-byte tag. open() returns false when the tag does not match.
  virtual bool seal(const uint8_t key[KEY_LEN], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len,
                    const uint8_t *in, size_t len, uint8_t *out, uint8_t tag[TAG_LEN]) = 0;
  virtual bool open(const uint8_t key[KEY_LEN], const uint8_t nonce[12], const uint8_t *aad, size_t aad_len,
                    const uint8_t *in, size_t len, const uint8_t tag[TAG_LEN], uint8_t *out) = 0;
};

// HKDF-SHA256 (RFC 5869); len up to 255 * 32, info up to 64 bytes.
bool hkdf_sha256(Crypto &c, const uint8_t *salt, size_t salt_len, const uint8_t *ikm, size_t ikm_len,
                 const uint8_t *info, size_t info_len, uint8_t *out, size_t len);

enum class Role : uint8_t { PRIMARY, SECONDARY };

class Session {
 public:
  enum class State : uint8_t { CLOSED, WAIT_HELLO, WAIT_HELLO_REPLY, WAIT_AUTH, WAIT_AUTH_REPLY, OPEN };
  enum class Result : uint8_t {
    REPLY,        // handshake step done, `reply` goes back
    OPENED,       // both sides proved the key; `reply` goes back when its length is not 0
    MESSAGE,      // a message is in plain()/plain_len()
    REFUSED,      // dropped: see refusal(). Before OPEN the session is closed by it.
  };

  ~Session() { this->close(); }
  // Primary: writes the first frame to `hello`. Secondary: waits for it. False when the random source failed.
  bool begin(Role role, const uint8_t link_key[KEY_LEN], Crypto *crypto, Frame *hello);
  void close();  // wipes the keys
  Result receive(const Frame &in, Frame &reply);
  // Encrypts one message. False when the session is not open or its counter is used up.
  bool seal(const uint8_t *plain, size_t len, Frame &out);

  State state() const { return this->state_; }
  bool is_open() const { return this->state_ == State::OPEN; }
  const uint8_t *plain() const { return this->plain_; }
  size_t plain_len() const { return this->plain_len_; }
  const char *refusal() const { return this->refusal_; }

 protected:
  Result refuse_(const char *why);
  bool derive_();
  bool proof_(Role who, uint8_t out[PROOF_LEN]);

  Crypto *crypto_{nullptr};
  Role role_{Role::SECONDARY};
  State state_{State::CLOSED};
  const uint8_t *link_key_{nullptr};
  uint8_t nonce_primary_[NONCE_LEN]{}, nonce_secondary_[NONCE_LEN]{};
  uint8_t key_auth_[KEY_LEN]{}, key_tx_[KEY_LEN]{}, key_rx_[KEY_LEN]{};
  uint8_t session_[SESSION_LEN]{};
  uint32_t tx_counter_{0}, rx_counter_{0};  // the last one used; the first message has 1
  uint8_t plain_[PLAIN_MAX]{};
  size_t plain_len_{0};
  const char *refusal_{""};
};

}  // namespace bridge_link
}  // namespace esphome
