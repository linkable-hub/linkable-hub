// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The device's crypto (bridge_link_crypto.cpp, mbedTLS) on the host: published vectors, the same results as the OpenSSL
// one the other tests use, and a whole session between the two.
#include <malloc.h>
#include <algorithm>
#include <cstring>
#include <random>
#include <string>
#include <vector>
#include "bridge_link_crypto.h"
#include "check.h"
#include "host_crypto.h"

using namespace esphome::bridge_link;
int g_failed = 0, g_checks = 0;
using Bytes = std::vector<uint8_t>;

namespace esphome {
static std::mt19937 rng(7);  // NOLINT
bool random_bytes(uint8_t *out, size_t len) {
  for (size_t i = 0; i < len; i++)
    out[i] = rng();
  return true;
}
}  // namespace esphome

static Bytes hex(const char *s) {
  Bytes b;
  for (; s[0] && s[1]; s += 2)
    b.push_back((uint8_t) std::stoi(std::string(s, 2), nullptr, 16));
  return b;
}

static void test_hmac_vectors() {  // RFC 4231, cases 1, 2 and 6
  MbedCrypto c;
  uint8_t out[32];
  const auto mac = [&](const Bytes &key, const std::string &text) {
    return c.hmac_sha256(key.data(), key.size(), reinterpret_cast<const uint8_t *>(text.data()), text.size(), out)
               ? Bytes(out, out + 32)
               : Bytes();
  };
  CHECK(mac(Bytes(20, 0x0b), "Hi There") == hex("b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"));
  CHECK(mac({'J', 'e', 'f', 'e'}, "what do ya want for nothing?") ==
        hex("5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"));
  CHECK(mac(Bytes(131, 0xaa), "Test Using Larger Than Block-Size Key - Hash Key First") ==
        hex("60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"));
}

static void test_hkdf_vectors() {  // RFC 5869 A.1 and A.3 (no salt: an empty HMAC key)
  MbedCrypto c;
  uint8_t out[42];
  const Bytes ikm(22, 0x0b), salt = hex("000102030405060708090a0b0c"), info = hex("f0f1f2f3f4f5f6f7f8f9");
  CHECK(hkdf_sha256(c, salt.data(), salt.size(), ikm.data(), ikm.size(), info.data(), info.size(), out, 42));
  CHECK(Bytes(out, out + 42) ==
        hex("3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"));
  CHECK(hkdf_sha256(c, nullptr, 0, ikm.data(), ikm.size(), nullptr, 0, out, 42));
  CHECK(Bytes(out, out + 42) ==
        hex("8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d9d201395faa4b61a96c8"));
}

static void test_gcm_vector() {  // AES-256-GCM, test case 16 of the GCM specification
  MbedCrypto c;
  const Bytes key = hex("feffe9928665731c6d6a8f9467308308feffe9928665731c6d6a8f9467308308");
  const Bytes nonce = hex("cafebabefacedbaddecaf888"), aad = hex("feedfacedeadbeeffeedfacedeadbeefabaddad2");
  const Bytes plain = hex("d9313225f88406e5a55909c5aff5269a86a7a9531534f7da2e4c303d8a318a721c3c0c95956809532fcf0e2449a6b525"
                          "b16aedf5aa0de657ba637b39");
  const Bytes want = hex("522dc1f099567d07f47f37a32a84427d643a8cdcbfe5c0c97598a2bd2555d1aa8cb08e48590dbb3da7b08b1056828838"
                         "c5f61e6393ba7a0abcc9f662");
  Bytes out(plain.size()), back(plain.size()), tag(16);
  CHECK(c.seal(key.data(), nonce.data(), aad.data(), aad.size(), plain.data(), plain.size(), out.data(), tag.data()));
  CHECK(out == want && tag == hex("76fc6ece0f4e1768cddf8853bb2d551b"));
  CHECK(c.open(key.data(), nonce.data(), aad.data(), aad.size(), out.data(), out.size(), tag.data(), back.data()));
  CHECK(back == plain);
}

static void test_same_as_openssl_and_no_change_passes() {
  MbedCrypto m;
  HostCrypto o;
  uint8_t key[32], nonce[12], aad[DATA_HEADER_LEN], in[PLAIN_MAX], a[PLAIN_MAX], b[PLAIN_MAX], ta[16], tb[16];
  for (size_t len = 1; len <= PLAIN_MAX; len++) {
    for (auto *p : {key, in})
      CHECK(m.random(p, p == key ? sizeof(key) : sizeof(in)));
    m.random(nonce, sizeof(nonce));
    m.random(aad, sizeof(aad));
    CHECK(m.seal(key, nonce, aad, sizeof(aad), in, len, a, ta) && o.seal(key, nonce, aad, sizeof(aad), in, len, b, tb));
    CHECK(memcmp(a, b, len) == 0 && memcmp(ta, tb, 16) == 0);
    CHECK(m.open(key, nonce, aad, sizeof(aad), b, len, tb, a) && memcmp(a, in, len) == 0);
    uint8_t *parts[] = {key, nonce, aad, b, tb};
    const size_t sizes[] = {sizeof(key), sizeof(nonce), sizeof(aad), len, 16};
    for (int p = 0; p < 5; p++)
      for (size_t i = 0; i < sizes[p]; i++) {
        parts[p][i] ^= 0x40;
        memset(a, 0xee, sizeof(a));
        CHECK(!m.open(key, nonce, aad, sizeof(aad), b, len, tb, a));
        CHECK(std::all_of(a, a + len, [](uint8_t v) { return v == 0; }));  // nothing unchecked is left
        parts[p][i] ^= 0x40;
      }
    CHECK(m.open(key, nonce, aad, sizeof(aad), b, len, tb, a));
  }
}

static void test_session_between_both() {
  uint8_t key[32];
  MbedCrypto m;
  HostCrypto o;
  m.random(key, sizeof(key));
  for (bool device_is_primary : {true, false}) {
    Crypto *pc = &o, *sc = &m;
    if (device_is_primary)
      std::swap(pc, sc);
    Session primary, secondary;
    Frame hello, hello_reply, auth, auth_reply, none, data;
    CHECK(primary.begin(Role::PRIMARY, key, pc, &hello) && secondary.begin(Role::SECONDARY, key, sc, &none));
    CHECK(secondary.receive(hello, hello_reply) == Session::Result::REPLY);
    CHECK(primary.receive(hello_reply, auth) == Session::Result::REPLY);
    CHECK(secondary.receive(auth, auth_reply) == Session::Result::OPENED);
    CHECK(primary.receive(auth_reply, none) == Session::Result::OPENED);
    const uint8_t text[] = {MSG_PING, 1, 2, 3, 4};
    for (auto ends : {std::pair{&primary, &secondary}, std::pair{&secondary, &primary}}) {
      CHECK(ends.first->seal(text, sizeof(text), data));
      CHECK(ends.second->receive(data, none) == Session::Result::MESSAGE);
      CHECK(ends.second->plain_len() == sizeof(text) && memcmp(ends.second->plain(), text, sizeof(text)) == 0);
    }
  }
}

static void test_no_memory_kept() {  // each operation gives back its key, also when it fails
  MbedCrypto c;
  uint8_t key[32] = {1}, nonce[12] = {2}, aad[4] = {3}, in[20] = {4}, out[20], tag[16], mac[32];
  size_t before = 0;
  for (int i = 0; i < 2100; i++) {
    if (i == 100)
      before = mallinfo2().uordblks;
    CHECK(c.hmac_sha256(key, sizeof(key), in, sizeof(in), mac));
    CHECK(c.seal(key, nonce, aad, sizeof(aad), in, sizeof(in), out, tag));
    tag[0] ^= 1;
    CHECK(!c.open(key, nonce, aad, sizeof(aad), out, sizeof(out), tag, in));
  }
  const size_t after = mallinfo2().uordblks;
  CHECK(after <= before + 4096);
}

int main() {
  RUN(test_hmac_vectors);
  RUN(test_hkdf_vectors);
  RUN(test_gcm_vector);
  RUN(test_same_as_openssl_and_no_change_passes);
  RUN(test_session_between_both);
  RUN(test_no_memory_kept);
  printf("bridge_link device crypto: %d checks, %d failed\n", g_checks, g_failed);
  return g_failed != 0;
}
