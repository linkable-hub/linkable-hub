// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#include "bridge_link_session.h"

namespace esphome {
namespace bridge_link {

namespace {
// Not removed by the optimizer, unlike a memset before the end of a lifetime.
void wipe(void *p, size_t n) {
  volatile uint8_t *v = static_cast<volatile uint8_t *>(p);
  while (n--)
    *v++ = 0;
}
bool equal_ct(const uint8_t *a, const uint8_t *b, size_t n) {
  uint8_t d = 0;
  for (size_t i = 0; i < n; i++)
    d |= a[i] ^ b[i];
  return d == 0;
}
void put_be32(uint8_t *p, uint32_t v) {
  p[0] = v >> 24;
  p[1] = v >> 16;
  p[2] = v >> 8;
  p[3] = v;
}
uint32_t get_be32(const uint8_t *p) {
  return ((uint32_t) p[0] << 24) | ((uint32_t) p[1] << 16) | ((uint32_t) p[2] << 8) | p[3];
}
void make_nonce(uint32_t counter, uint8_t nonce[12]) {
  memset(nonce, 0, 12);  // the key is used in one direction of one session, so the counter alone never repeats
  put_be32(nonce + 8, counter);
}
void handshake_frame(uint8_t type, const uint8_t body[16], Frame &out) {
  out.data[0] = PROTOCOL_VERSION;
  out.data[1] = type;
  memcpy(out.data + 2, body, 16);
  out.len = HANDSHAKE_LEN;
}
}  // namespace

bool hkdf_sha256(Crypto &c, const uint8_t *salt, size_t salt_len, const uint8_t *ikm, size_t ikm_len,
                 const uint8_t *info, size_t info_len, uint8_t *out, size_t len) {
  uint8_t prk[32], t[32], block[32 + 64 + 1];
  if (info_len > 64 || len > 255 * 32)
    return false;
  bool ok = c.hmac_sha256(salt, salt_len, ikm, ikm_len, prk);
  size_t t_len = 0;
  for (uint8_t i = 1; ok && len > 0; i++) {
    memcpy(block, t, t_len);
    if (info_len > 0)
      memcpy(block + t_len, info, info_len);
    block[t_len + info_len] = i;
    ok = c.hmac_sha256(prk, sizeof(prk), block, t_len + info_len + 1, t);
    t_len = sizeof(t);
    const size_t n = len < t_len ? len : t_len;
    if (ok)
      memcpy(out, t, n);
    out += n;
    len -= n;
  }
  wipe(prk, sizeof(prk));
  wipe(t, sizeof(t));
  wipe(block, sizeof(block));
  return ok;
}

bool Session::begin(Role role, const uint8_t link_key[KEY_LEN], Crypto *crypto, Frame *hello) {
  this->close();
  this->role_ = role;
  this->link_key_ = link_key;
  this->crypto_ = crypto;
  this->refusal_ = "";
  uint8_t *own = role == Role::PRIMARY ? this->nonce_primary_ : this->nonce_secondary_;
  if (!crypto->random(own, NONCE_LEN))
    return false;
  if (role == Role::PRIMARY) {
    handshake_frame(FRAME_HELLO, own, *hello);
    this->state_ = State::WAIT_HELLO_REPLY;
  } else {
    this->state_ = State::WAIT_HELLO;
  }
  return true;
}

void Session::close() {
  wipe(this->key_auth_, KEY_LEN);
  wipe(this->key_tx_, KEY_LEN);
  wipe(this->key_rx_, KEY_LEN);
  wipe(this->plain_, sizeof(this->plain_));
  this->plain_len_ = 0;
  this->tx_counter_ = this->rx_counter_ = 0;
  this->state_ = State::CLOSED;
}

Session::Result Session::refuse_(const char *why) {
  this->refusal_ = why;
  if (this->state_ != State::OPEN)
    this->close();
  return Result::REFUSED;
}

bool Session::derive_() {
  static const char INFO[] = "ble-bridge link v1";
  uint8_t salt[2 * NONCE_LEN], okm[3 * KEY_LEN];
  memcpy(salt, this->nonce_primary_, NONCE_LEN);
  memcpy(salt + NONCE_LEN, this->nonce_secondary_, NONCE_LEN);
  const bool ok = hkdf_sha256(*this->crypto_, salt, sizeof(salt), this->link_key_, KEY_LEN,
                              reinterpret_cast<const uint8_t *>(INFO), sizeof(INFO) - 1, okm, sizeof(okm));
  if (ok) {
    const bool primary = this->role_ == Role::PRIMARY;
    memcpy(this->key_auth_, okm, KEY_LEN);
    memcpy(primary ? this->key_tx_ : this->key_rx_, okm + KEY_LEN, KEY_LEN);      // primary -> secondary
    memcpy(primary ? this->key_rx_ : this->key_tx_, okm + 2 * KEY_LEN, KEY_LEN);  // secondary -> primary
    // The session number is public (it is in every header), so it comes from the nonces, not from the key.
    memcpy(this->session_, this->nonce_primary_, 2);
    memcpy(this->session_ + 2, this->nonce_secondary_, 2);
  }
  wipe(okm, sizeof(okm));
  return ok;
}

bool Session::proof_(Role who, uint8_t out[PROOF_LEN]) {
  uint8_t msg[5 + 2 * NONCE_LEN], mac[32];
  msg[0] = PROTOCOL_VERSION;
  // Part of the protocol, not a name: a bridge with older firmware computes the same proof.
  memcpy(msg + 1, who == Role::PRIMARY ? "hub " : "node", 4);
  memcpy(msg + 5, this->nonce_primary_, NONCE_LEN);
  memcpy(msg + 5 + NONCE_LEN, this->nonce_secondary_, NONCE_LEN);
  if (!this->crypto_->hmac_sha256(this->key_auth_, KEY_LEN, msg, sizeof(msg), mac))
    return false;
  memcpy(out, mac, PROOF_LEN);
  wipe(mac, sizeof(mac));
  return true;
}

Session::Result Session::receive(const Frame &in, Frame &reply) {
  reply.len = 0;
  this->plain_len_ = 0;
  if (this->state_ == State::CLOSED)
    return this->refuse_("no session");
  if (in.len < 2)
    return this->refuse_("too short");
  if (in.data[0] != PROTOCOL_VERSION)
    return this->refuse_("other protocol version");

  if (this->state_ != State::OPEN) {
    static const uint8_t WANTED[] = {0, FRAME_HELLO, FRAME_HELLO_REPLY, FRAME_AUTH, FRAME_AUTH_REPLY};
    if (in.data[1] != WANTED[static_cast<uint8_t>(this->state_)])
      return this->refuse_("not authenticated");
    if (in.len != HANDSHAKE_LEN)
      return this->refuse_("bad handshake length");
    const uint8_t *body = in.data + 2;
    uint8_t proof[PROOF_LEN];
    switch (this->state_) {
      case State::WAIT_HELLO:
        memcpy(this->nonce_primary_, body, NONCE_LEN);
        if (!this->derive_())
          return this->refuse_("crypto error");
        handshake_frame(FRAME_HELLO_REPLY, this->nonce_secondary_, reply);
        this->state_ = State::WAIT_AUTH;
        return Result::REPLY;
      case State::WAIT_HELLO_REPLY:
        if (equal_ct(body, this->nonce_primary_, NONCE_LEN))
          return this->refuse_("reflected");
        memcpy(this->nonce_secondary_, body, NONCE_LEN);
        if (!this->derive_() || !this->proof_(Role::PRIMARY, proof))
          return this->refuse_("crypto error");
        handshake_frame(FRAME_AUTH, proof, reply);
        this->state_ = State::WAIT_AUTH_REPLY;
        return Result::REPLY;
      case State::WAIT_AUTH:
        if (!this->proof_(Role::PRIMARY, proof))
          return this->refuse_("crypto error");
        if (!equal_ct(proof, body, PROOF_LEN))
          return this->refuse_("wrong key");
        if (!this->proof_(Role::SECONDARY, proof))
          return this->refuse_("crypto error");
        handshake_frame(FRAME_AUTH_REPLY, proof, reply);
        this->state_ = State::OPEN;
        return Result::OPENED;
      default:  // WAIT_AUTH_REPLY
        if (!this->proof_(Role::SECONDARY, proof))
          return this->refuse_("crypto error");
        if (!equal_ct(proof, body, PROOF_LEN))
          return this->refuse_("wrong key");
        this->state_ = State::OPEN;
        return Result::OPENED;
    }
  }

  if (in.data[1] != FRAME_DATA)
    return this->refuse_("unexpected frame type");
  if (in.len <= DATA_HEADER_LEN + TAG_LEN || in.len > FRAME_MAX)
    return this->refuse_("bad length");
  if (memcmp(in.data + 2, this->session_, SESSION_LEN) != 0)
    return this->refuse_("other session");
  const uint32_t counter = get_be32(in.data + 2 + SESSION_LEN);
  if (counter <= this->rx_counter_)
    return this->refuse_("replayed or out of order");
  const size_t n = in.len - DATA_HEADER_LEN - TAG_LEN;
  uint8_t nonce[12];
  make_nonce(counter, nonce);
  if (!this->crypto_->open(this->key_rx_, nonce, in.data, DATA_HEADER_LEN, in.data + DATA_HEADER_LEN, n,
                           in.data + DATA_HEADER_LEN + n, this->plain_)) {
    wipe(this->plain_, sizeof(this->plain_));
    return this->refuse_("authentication failed");
  }
  this->rx_counter_ = counter;  // only an authentic frame moves it
  this->plain_len_ = n;
  return Result::MESSAGE;
}

bool Session::seal(const uint8_t *plain, size_t len, Frame &out) {
  if (this->state_ != State::OPEN || len == 0 || len > PLAIN_MAX || this->tx_counter_ == UINT32_MAX)
    return false;
  const uint32_t counter = ++this->tx_counter_;
  out.data[0] = PROTOCOL_VERSION;
  out.data[1] = FRAME_DATA;
  memcpy(out.data + 2, this->session_, SESSION_LEN);
  put_be32(out.data + 2 + SESSION_LEN, counter);
  uint8_t nonce[12];
  make_nonce(counter, nonce);
  if (!this->crypto_->seal(this->key_tx_, nonce, out.data, DATA_HEADER_LEN, plain, len, out.data + DATA_HEADER_LEN,
                           out.data + DATA_HEADER_LEN + len))
    return false;
  out.len = DATA_HEADER_LEN + len + TAG_LEN;
  return true;
}

}  // namespace bridge_link
}  // namespace esphome
