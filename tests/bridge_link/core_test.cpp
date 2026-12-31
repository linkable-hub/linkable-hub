// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// The bridge link protocol (components/bridge_link) without Bluetooth: two LinkCores joined by a fake wire that can
// record, drop, change and inject fragments.
#include <algorithm>
#include <deque>
#include <string>
#include <functional>
#include <vector>
#include "bridge_link_core.h"
#include "check.h"
#include "host_crypto.h"

using namespace esphome::bridge_link;
int g_failed = 0, g_checks = 0;

using Bytes = std::vector<uint8_t>;
static Bytes hex(const char *s) {
  Bytes b;
  for (; s[0] && s[1]; s += 2)
    b.push_back((uint8_t) std::stoi(std::string(s, 2), nullptr, 16));
  return b;
}
static Bytes bytes(const Frame &f) { return Bytes(f.data, f.data + f.len); }
static Frame frame(const Bytes &b) {
  Frame f;
  f.len = b.size();
  memcpy(f.data, b.data(), b.size());
  return f;
}

static uint8_t KEY[32], OTHER_KEY[32];

struct TestApp : public LinkApp {
  std::vector<std::string> links, refusals, results, queries;
  std::vector<Status> statuses;
  std::vector<Query> asked;
  std::vector<LampSet> lamps;
  std::vector<Reply> replies;
  uint8_t answer{REASON_NONE};
  bool aired{false};
  void on_link(bool up, const char *reason) override { links.push_back(up ? "up" : std::string("down:") + reason); }
  void on_status(const Status &s) override { statuses.push_back(s); }
  void on_refused(const char *reason) override { refusals.push_back(reason); }
  uint8_t do_query(const Query &q) override {
    if (answer == REASON_NONE)
      asked.push_back(q);
    return answer;
  }
  uint8_t do_lamp_set(const LampSet &l) override {
    if (answer == REASON_NONE)
      lamps.push_back(l);
    return answer;
  }
  std::vector<Cancel> cancels;
  std::function<void()> on_cancel;
  void do_cancel(const Cancel &c) override {
    if (on_cancel)
      on_cancel();
    cancels.push_back(c);
  }
  bool lamp_aired(uint8_t, uint32_t) override { return aired; }
  void on_lamp_result(const LampSet &l, const char *result, const char *) override {
    results.push_back(std::to_string(l.light) + ":" + result);
    if (on_result)
      on_result(l, result);
  }
  std::function<void(const LampSet &, const std::string &)> on_result;
  void on_query_result(uint32_t, const char *result, const char *) override { queries.push_back(result); }
  void on_reply(const Reply &r) override { replies.push_back(r); }
  std::string refusal() const { return refusals.empty() ? "" : refusals.back(); }
};

struct Wire : public Transport {
  struct Item {
    uint8_t slot;
    Bytes data;
  };
  std::deque<Item> out;
  std::vector<Bytes> log;
  std::vector<uint8_t> closed;
  bool take{true};
  bool send_chunk(uint8_t slot, const uint8_t *d, size_t n) override {
    if (!take)
      return false;
    out.push_back({slot, Bytes(d, d + n)});
    log.push_back(out.back().data);
    return true;
  }
  void disconnect(uint8_t slot) override { closed.push_back(slot); }
  std::vector<uint8_t> forgotten;
  void forget(uint8_t slot) override { forgotten.push_back(slot); }
};

// A primary and a secondary. The secondary sees the primary on slot `secondary_slot`.
struct Pair {
  HostCrypto hc, nc;
  Wire hw, nw;
  TestApp ha, na;
  LinkCore primary, secondary;
  uint32_t now{1000};
  uint8_t secondary_slot{0};
  bool lose_to_primary{false}, lose_to_secondary{false};
  explicit Pair(const uint8_t *primary_key = KEY, const uint8_t *secondary_key = KEY, uint32_t first_id = 500) {
    hc.seed = 11;
    nc.seed = 77;
    primary.setup(Role::PRIMARY, primary_key, &hc, &hw, &ha, first_id);
    secondary.setup(Role::SECONDARY, secondary_key, &nc, &nw, &na, 0);
  }
  void connect() {
    secondary.on_connected(secondary_slot, now);
    primary.on_connected(0, now);
    pump();
  }
  void pump() {
    for (int i = 0; i < 500 && (!hw.out.empty() || !nw.out.empty() || !hw.closed.empty() || !nw.closed.empty()); i++) {
      if (!hw.closed.empty() || std::count(nw.closed.begin(), nw.closed.end(), secondary_slot)) {
        hw.closed.clear();
        nw.closed.clear();
        hw.out.clear();
        nw.out.clear();
        primary.on_disconnected(0);
        secondary.on_disconnected(secondary_slot);
        continue;
      }
      nw.closed.clear();
      if (!hw.out.empty()) {
        auto it = hw.out.front();
        hw.out.pop_front();
        if (!lose_to_secondary)
          secondary.on_chunk(secondary_slot, it.data.data(), it.data.size(), now);
        primary.on_chunk_sent(0, true, now);
      }
      if (!nw.out.empty()) {
        auto it = nw.out.front();
        nw.out.pop_front();
        if (!lose_to_primary)
          primary.on_chunk(0, it.data.data(), it.data.size(), now);
        secondary.on_chunk_sent(it.slot, true, now);
      }
    }
  }
  void run(uint32_t ms, uint32_t step = 50) {
    for (uint32_t t = 0; t < ms; t += step) {
      now += step;
      primary.loop(now);
      secondary.loop(now);
      pump();
    }
  }
  bool up() const { return primary.linked() && secondary.linked(); }
};

// --- primitives and sessions -----------------------------------------------------------------------------------------

static void test_hkdf_vectors() {  // RFC 5869 A.1 and A.3
  HostCrypto c;
  uint8_t out[42];
  Bytes ikm(22, 0x0b), salt = hex("000102030405060708090a0b0c"), info = hex("f0f1f2f3f4f5f6f7f8f9");
  CHECK(hkdf_sha256(c, salt.data(), salt.size(), ikm.data(), ikm.size(), info.data(), info.size(), out, 42));
  CHECK(Bytes(out, out + 42) ==
        hex("3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"));
  CHECK(hkdf_sha256(c, nullptr, 0, ikm.data(), ikm.size(), nullptr, 0, out, 42));
  CHECK(Bytes(out, out + 42) ==
        hex("8da4e775a563c18f715f802a063c5a31b8a11f5c5ee1879ec3454e5f3c738d2d9d201395faa4b61a96c8"));
}

struct Sessions {
  HostCrypto hc, nc;
  Session primary, secondary;
  Frame hello, hello_reply, auth, auth_reply;
  bool open(const uint8_t *hk = KEY, const uint8_t *nk = KEY, uint32_t s1 = 3, uint32_t s2 = 4) {
    hc.seed = s1;
    nc.seed = s2;
    Frame none;
    primary.begin(Role::PRIMARY, hk, &hc, &hello);
    secondary.begin(Role::SECONDARY, nk, &nc, &none);
    return secondary.receive(hello, hello_reply) == Session::Result::REPLY &&
           primary.receive(hello_reply, auth) == Session::Result::REPLY &&
           secondary.receive(auth, auth_reply) == Session::Result::OPENED &&
           primary.receive(auth_reply, none) == Session::Result::OPENED && none.len == 0;
  }
};
static bool refused(Session &s, const Frame &f, const char *why) {
  Frame r;
  return s.receive(f, r) == Session::Result::REFUSED && r.len == 0 && std::string(s.refusal()) == why &&
         s.plain_len() == 0;
}

static void test_session_handshake_and_data() {
  Sessions s;
  CHECK(s.open());
  CHECK(s.hello.len == 18 && s.hello_reply.len == 18 && s.auth.len == 18 && s.auth_reply.len == 18);
  CHECK(bytes(s.auth) != bytes(s.auth_reply));
  const uint8_t msg[] = {MSG_PING, 1, 2, 3, 4};
  Frame f, r;
  CHECK(s.primary.seal(msg, 5, f));
  CHECK(f.len == 10 + 5 + 16);
  const Bytes wire = bytes(f);
  CHECK(std::search(wire.begin(), wire.end(), msg, msg + 5) == wire.end());  // not in the clear
  CHECK(s.secondary.receive(f, r) == Session::Result::MESSAGE);
  CHECK(Bytes(s.secondary.plain(), s.secondary.plain() + s.secondary.plain_len()) == Bytes(msg, msg + 5));
  CHECK(s.secondary.seal(msg, 5, f));
  CHECK(s.primary.receive(f, r) == Session::Result::MESSAGE);
  // Same message, same counter, other direction and other session: never the same bytes.
  Sessions t;
  CHECK(t.open(KEY, KEY, 9, 10));
  Frame g;
  CHECK(t.secondary.seal(msg, 5, g));
  CHECK(bytes(g) != bytes(f) && bytes(f) != wire);
}

// The exact bytes on air, taken from the firmware that called the roles hub and node. The strings in the handshake
// proofs keep those words: changing them would break the link between bridges on different versions.
static void test_session_wire_bytes() {
  Sessions s;
  CHECK(s.open());
  const uint8_t msg[] = {1, 2, 3, 4, 5};
  Frame down, up;
  CHECK(s.primary.seal(msg, 5, down) && s.secondary.seal(msg, 5, up));
  CHECK(bytes(s.hello) == hex("010153c37d788eb44db7482f6d463d19e570"));
  CHECK(bytes(s.hello_reply) == hex("01021966fb7f2f908295424b45799d1767e5"));
  CHECK(bytes(s.auth) == hex("0103d517752719619c5bfef500663f75c821"));
  CHECK(bytes(s.auth_reply) == hex("0104a00bfd61e0c8846f5a1c47e4e929527a"));
  CHECK(bytes(down) == hex("011053c3196600000001f3e60cc4581fa60a9950199c49772262b678cc60e2"));
  CHECK(bytes(up) == hex("011053c319660000000186cece8fefba77d61650dc571a8dfdfc91042a7a1c"));
}

static void test_session_wrong_key() {
  Sessions s;
  CHECK(!s.open(KEY, OTHER_KEY));
  CHECK(!s.secondary.is_open() && !s.primary.is_open());
  CHECK(std::string(s.secondary.refusal()) == "wrong key");
  CHECK(s.auth_reply.len == 0);  // the secondary proves nothing to a primary that failed
  Frame f;
  const uint8_t m[] = {1};
  CHECK(!s.secondary.seal(m, 1, f));
}

static void test_session_primary_refuses_impostor_secondary() {
  Sessions s;
  Frame none;
  s.primary.begin(Role::PRIMARY, KEY, &s.hc, &s.hello);
  // An impostor without the key: it can answer with a nonce, and has to guess the proof.
  Bytes hr(18, 0x55);
  hr[0] = PROTOCOL_VERSION;
  hr[1] = FRAME_HELLO_REPLY;
  Frame auth;
  CHECK(s.primary.receive(frame(hr), auth) == Session::Result::REPLY);
  // It sends the primary's own proof back.
  Bytes back = bytes(auth);
  back[1] = FRAME_AUTH_REPLY;
  CHECK(refused(s.primary, frame(back), "wrong key"));
  CHECK(!s.primary.is_open());
  // The primary's own hello as the answer.
  s.primary.begin(Role::PRIMARY, KEY, &s.hc, &s.hello);
  Bytes refl = bytes(s.hello);
  CHECK(refused(s.primary, frame(refl), "not authenticated"));  // the frame type is another one
  s.primary.begin(Role::PRIMARY, KEY, &s.hc, &s.hello);
  refl = bytes(s.hello);
  refl[1] = FRAME_HELLO_REPLY;
  CHECK(refused(s.primary, frame(refl), "reflected"));
}

static void test_session_recorded_handshake_is_useless() {
  Sessions s;
  CHECK(s.open());
  // A recorder plays the primary's frames to the secondary again: its new nonce makes the old proof wrong.
  Frame none, r;
  s.secondary.begin(Role::SECONDARY, KEY, &s.nc, &none);
  CHECK(s.secondary.receive(s.hello, r) == Session::Result::REPLY);
  CHECK(bytes(r) != bytes(s.hello_reply));
  CHECK(refused(s.secondary, s.auth, "wrong key"));
  // And the secondary's frames to the primary.
  s.primary.begin(Role::PRIMARY, KEY, &s.hc, &s.hello);
  CHECK(s.primary.receive(s.hello_reply, r) == Session::Result::REPLY);
  CHECK(refused(s.primary, s.auth_reply, "wrong key"));
}

static void test_session_replay_reorder_reflection_stale() {
  Sessions s;
  CHECK(s.open());
  const uint8_t m[] = {MSG_PING, 1, 2, 3, 4};
  Frame a, b, c, r;
  CHECK(s.primary.seal(m, 5, a) && s.primary.seal(m, 5, b) && s.primary.seal(m, 5, c));
  CHECK(s.secondary.receive(a, r) == Session::Result::MESSAGE);
  CHECK(refused(s.secondary, a, "replayed or out of order"));
  CHECK(s.secondary.receive(c, r) == Session::Result::MESSAGE);      // one lost is fine
  CHECK(refused(s.secondary, b, "replayed or out of order"));        // late is not
  CHECK(refused(s.primary, c, "authentication failed"));            // reflected: the other direction has its own key
  Sessions t;
  CHECK(t.open(KEY, KEY, 21, 22));
  CHECK(refused(t.secondary, c, "other session"));
  // The same session number forged into the header: it is authenticated, and the keys are others.
  Frame forged = c;
  Frame probe;
  CHECK(t.primary.seal(m, 5, probe));
  memcpy(forged.data + 2, probe.data + 2, 4);
  CHECK(refused(t.secondary, forged, "authentication failed"));
  CHECK(t.secondary.receive(probe, r) == Session::Result::MESSAGE);  // a forged counter didn't move the window
  CHECK(s.secondary.is_open());
}

static void test_session_every_changed_bit_is_refused() {
  Sessions s;
  CHECK(s.open());
  const uint8_t m[] = {MSG_PING, 1, 2, 3, 4};
  Frame f, r;
  CHECK(s.primary.seal(m, 5, f));
  int bad = 0;
  for (size_t i = 0; i < f.len; i++)
    for (int bit = 0; bit < 8; bit++) {
      Frame g = f;
      g.data[i] ^= 1 << bit;
      bad += s.secondary.receive(g, r) != Session::Result::REFUSED;
    }
  for (size_t len = 0; len < f.len; len++) {
    Frame g = f;
    g.len = len;
    bad += s.secondary.receive(g, r) != Session::Result::REFUSED;
  }
  CHECK(bad == 0);
  CHECK(s.secondary.receive(f, r) == Session::Result::MESSAGE);
}

static void test_session_order_of_handshake() {
  Sessions s;
  Frame none, r;
  // Data, or the last step, before the first one.
  for (uint8_t type : {FRAME_AUTH, FRAME_DATA, FRAME_HELLO_REPLY, FRAME_AUTH_REPLY}) {
    s.secondary.begin(Role::SECONDARY, KEY, &s.nc, &none);
    Bytes b(18, 1);
    b[1] = type;
    CHECK(refused(s.secondary, frame(b), "not authenticated"));
    CHECK(refused(s.secondary, s.hello, "no session"));  // closed by it
  }
  s.secondary.begin(Role::SECONDARY, KEY, &s.nc, &none);
  Bytes b(18, 1);
  b[0] = 2;
  CHECK(refused(s.secondary, frame(b), "other protocol version"));
  for (size_t n : {17, 19}) {
    s.secondary.begin(Role::SECONDARY, KEY, &s.nc, &none);
    Bytes h(n, 1);
    CHECK(refused(s.secondary, frame(h), "bad handshake length"));
  }
  CHECK(s.open());
  CHECK(refused(s.secondary, s.hello, "unexpected frame type"));  // no second handshake inside a session
  CHECK(s.secondary.is_open());
}

struct EndSession : public Session {
  void last_counter() { this->tx_counter_ = UINT32_MAX - 1; }
};
static void test_session_counter_does_not_wrap() {
  EndSession primary;
  HostCrypto c;
  Session secondary;
  Frame a, b, d, e;
  primary.begin(Role::PRIMARY, KEY, &c, &a);
  secondary.begin(Role::SECONDARY, KEY, &c, &b);
  secondary.receive(a, b);
  primary.receive(b, d);
  secondary.receive(d, e);
  primary.receive(e, a);
  CHECK(primary.is_open());
  primary.last_counter();
  const uint8_t m[] = {MSG_PING, 0, 0, 0, 0};
  CHECK(primary.seal(m, 5, a));
  CHECK(!primary.seal(m, 5, a));
}

// --- fragments and messages ------------------------------------------------------------------------------------------

static void test_fragments() {
  for (size_t len = 1; len <= FRAME_MAX; len++) {
    Frame f;
    f.len = len;
    for (size_t i = 0; i < len; i++)
      f.data[i] = i * 7 + len;
    Reassembler r;
    uint8_t c[CHUNK_MAX];
    uint8_t i = 0;
    Reassembler::Result res = Reassembler::MORE;
    for (size_t n; (n = fragment(f, i, c)) > 0; i++)
      res = r.add(c, n);
    if (res != Reassembler::COMPLETE || bytes(r.frame()) != bytes(f))
      CHECK(false);
  }
  Reassembler r;
  Bytes full(20, 0);
  auto add = [&](uint8_t head, size_t n = 20) {
    full[0] = head;
    return r.add(full.data(), n);
  };
  CHECK(add(0x01) == Reassembler::BAD);                                             // no first one
  CHECK(add(0x80) == Reassembler::MORE && add(0x02) == Reassembler::BAD);           // one missing
  CHECK(add(0x01) == Reassembler::BAD);                                             // and the rest is dropped
  CHECK(add(0x80) == Reassembler::MORE && add(0x01, 10) == Reassembler::BAD);       // short in the middle
  CHECK(add(0xC0, 1) == Reassembler::BAD && add(0xC0, 0) == Reassembler::BAD);      // empty
  CHECK(add(0x81) == Reassembler::BAD);
  Bytes big(21, 0xC0);
  CHECK(r.add(big.data(), big.size()) == Reassembler::BAD);
  // Too long for the buffer: refused before it is written.
  CHECK(add(0x80) == Reassembler::MORE);
  Reassembler::Result last = Reassembler::MORE;
  for (uint8_t i = 1; i < 6 && last == Reassembler::MORE; i++)
    last = add(i);
  CHECK(last == Reassembler::BAD);
}

static void test_messages_round_trip_and_strict() {
  uint8_t out[PLAIN_MAX];
  Message m;
  LampSet l;
  l.id = 0xA1B2C3D4;
  l.light = 7;
  l.on = true;
  l.brightness = 255;
  l.red = 0;
  l.warm = 128;
  size_t n = encode_lamp_set(l, out);
  CHECK(n == 19 && decode(out, n, m) == Decode::OK && m.lamp.id == l.id && m.lamp.same_command(l));
  Status s;
  s.wifi = true;
  s.uptime_s = 123456;
  s.free_heap = 98765;
  strcpy(s.build, "Jan  1 2026, 12:00:00");
  n = encode_status(s, out);
  CHECK(decode(out, n, m) == Decode::OK && m.status.wifi && !m.status.api && m.status.uptime_s == 123456 &&
        m.status.free_heap == 98765 && std::string(m.status.build) == s.build);
  out[12] = '\n';
  CHECK(decode(out, n, m) == Decode::BAD_VALUE);
  Reply r;
  r.light = 9;
  r.kind = 0;
  r.strong = true;
  r.rssi = -71;
  r.len = REPLY_DATA_MAX;
  n = encode_reply(r, out);
  CHECK(n <= PLAIN_MAX && decode(out, n, m) == Decode::OK && m.reply.rssi == -71 && m.reply.strong && m.reply.len == 24);
  r.len++;
  CHECK(encode_reply(r, out) == 0);
  Query q;
  q.id = 5;
  q.count = 2;
  q.lights[0] = 3;
  q.lights[1] = 4;
  n = encode_query(q, out);
  CHECK(decode(out, n, m) == Decode::OK && m.query.count == 2 && m.query.lights[1] == 4);
  out[7] = 0;  // light 0 would be every lamp
  CHECK(decode(out, n, m) == Decode::BAD_VALUE);
  q.count = 0;
  CHECK(encode_query(q, out) == 0);

  // Every message, one byte short and one byte long.
  std::vector<Bytes> all;
  auto keep = [&](size_t len) { all.push_back(Bytes(out, out + len)); };
  keep(encode_ping(MSG_PING, 1, out));
  keep(encode_ping(MSG_PONG, 1, out));
  keep(encode_status(s, out));
  q.count = 2;
  keep(encode_query(q, out));
  r.len = 4;
  keep(encode_reply(r, out));
  keep(encode_lamp_set(l, out));
  Ack a;
  a.id = 1;
  a.code = ACK_SENT;
  keep(encode_ack(a, out));
  Cancel gone;
  CHECK(encode_cancel(gone, out) == 0);
  {
    const uint8_t none[2] = {MSG_CANCEL, 0};
    CHECK(decode(none, 2, m) == Decode::BAD_VALUE);
  }
  gone.count = 2;
  gone.lights[0] = 9;
  keep(encode_cancel(gone, out));
  for (const auto &b : all) {
    CHECK(decode(b.data(), b.size(), m) == Decode::OK);
    CHECK(decode(b.data(), b.size() - 1, m) == Decode::BAD_LENGTH);
    Bytes longer = b;
    longer.push_back(0);
    CHECK(decode(longer.data(), longer.size(), m) == Decode::BAD_LENGTH);
  }
  CHECK(decode(out, 0, m) == Decode::BAD_LENGTH);
  int known = 0;
  for (int t = 0; t < 256; t++) {
    uint8_t one[1] = {(uint8_t) t};
    known += decode(one, 1, m) != Decode::UNKNOWN_TYPE;
  }
  CHECK(known == 8);  // the list of messages is closed

  // Lamp values out of range.
  l.brightness = 256;
  CHECK(encode_lamp_set(l, out) == 0);
  l.brightness = 10;
  n = encode_lamp_set(l, out);
  for (size_t at : {7, 9, 11, 13, 15, 17}) {
    Bytes b(out, out + n);
    b[at] = 0;
    b[at + 1] = 1;  // 256
    CHECK(decode(b.data(), n, m) == Decode::BAD_VALUE);
    b[at] = 0xFE;
    b[at + 1] = 0xFF;  // -2
    CHECK(decode(b.data(), n, m) == Decode::BAD_VALUE);
  }
  Bytes b(out, out + n);
  b[6] = 2;
  CHECK(decode(b.data(), n, m) == Decode::BAD_VALUE);
  b[6] = 1;
  b[5] = 0;  // light 0
  CHECK(decode(b.data(), n, m) == Decode::BAD_VALUE);
}

static void test_decode_random_bytes() {  // with -fsanitize: no read or write outside the buffers
  HostCrypto c;
  Message m;
  for (int i = 0; i < 200000; i++) {
    uint8_t len;
    c.random(&len, 1);
    Bytes b(len % (PLAIN_MAX + 1));
    c.random(b.data(), b.size());
    if (!b.empty())
      b[0] %= 9;
    decode(b.data(), b.size(), m);
  }
  CHECK(true);
}

// --- two bridges -----------------------------------------------------------------------------------------------------

static void test_link_up_and_status() {
  Pair p;
  Status s;
  s.wifi = true;
  s.free_heap = 100;
  p.secondary.set_status(s);
  p.connect();
  CHECK(p.up());
  CHECK(p.ha.links == std::vector<std::string>{"up"} && p.na.links == std::vector<std::string>{"up"});
  p.run(100);
  CHECK(p.ha.statuses.size() == 1 && p.ha.statuses[0].wifi && p.ha.statuses[0].free_heap == 100);
  CHECK(p.na.statuses.size() == 1);
  p.run(1000);
  CHECK(p.ha.statuses.size() == 1);
  s.wifi = false;  // the case the link is for
  p.secondary.set_status(s);
  p.run(100);
  CHECK(p.ha.statuses.size() == 2 && !p.ha.statuses[1].wifi);
  p.run(31000);
  CHECK(p.ha.statuses.size() == 3);
  CHECK(p.primary.refused() == 0 && p.secondary.refused() == 0);
  for (const auto &c : p.hw.log)
    CHECK(c.size() <= 20);
}

static void test_link_wrong_key() {
  Pair p(KEY, OTHER_KEY);
  p.connect();
  CHECK(!p.up() && !p.primary.linked() && !p.secondary.linked());
  CHECK(p.na.refusal() == "wrong key");
  CHECK(p.ha.links.empty() && p.na.links.empty());
  CHECK(p.secondary.free_slots() == 2);
}

static void test_heartbeat_and_silence() {
  Pair p;
  p.connect();
  p.run(120000);
  CHECK(p.up());
  CHECK(p.now - p.primary.last_heard() <= PING_INTERVAL_MS && p.now - p.secondary.last_heard() <= PING_INTERVAL_MS);
  // The secondary goes silent (the link layer still "works"): down after 35 s, not before.
  p.lose_to_primary = true;
  const uint32_t from = p.primary.last_heard();
  while (p.primary.linked() && p.now - from < 60000)
    p.run(50);
  CHECK(p.now - from >= SILENCE_MS && p.now - from <= SILENCE_MS + 100);
  CHECK(p.ha.links.back() == "down:nothing heard for 35 s");
}

static void test_unauthenticated_peer() {
  Pair p;
  p.secondary.on_connected(0, p.now);  // a stranger that says nothing
  CHECK(p.secondary.free_slots() == 1);
  for (int i = 0; i < 698; i++)  // the primary may need 30 s to find the link service before it says anything
    p.secondary.loop(p.now += 50);
  CHECK(p.nw.closed.empty());
  p.secondary.loop(p.now += 200);
  CHECK(p.nw.closed == std::vector<uint8_t>{0});
  CHECK(p.na.refusal() == "no authentication in time");
  p.secondary.on_disconnected(0);
  CHECK(p.secondary.free_slots() == 2);
  CHECK(p.na.lamps.empty() && p.na.asked.empty() && p.na.links.empty() && p.nw.log.empty());
}

// A primary that takes long to find the service still has its 5 s to authenticate, and no more.
static void test_slow_setup() {
  Pair p;
  p.secondary.on_connected(0, p.now);
  for (int i = 0; i < 280; i++)
    p.secondary.loop(p.now += 50);
  p.primary.on_connected(0, p.now);
  p.run(500);
  CHECK(p.up() && p.nw.closed.empty());
  Pair q;
  q.secondary.on_connected(0, q.now);
  for (int i = 0; i < 280; i++)
    q.secondary.loop(q.now += 50);
  q.primary.on_connected(0, q.now);
  CHECK(!q.hw.log.empty());
  const Bytes hello = q.hw.log[0];
  q.secondary.on_chunk(0, hello.data(), hello.size(), q.now);  // a hello, and then nothing
  for (int i = 0; i < 98; i++)
    q.secondary.loop(q.now += 50);
  CHECK(q.nw.closed.empty());
  q.secondary.loop(q.now += 200);
  CHECK(q.nw.closed == std::vector<uint8_t>{0});
  // The primary's own limit starts when it is ready to speak, and stays 5 s.
  Pair r;
  r.primary.on_connected(0, r.now);
  r.primary.loop(r.now + 4900);
  CHECK(r.hw.closed.empty());
  r.primary.loop(r.now + 5100);
  CHECK(!r.hw.closed.empty());
}

// The long wait for a silent peer is only for a secondary that still has a slot for the primary.
static void test_two_silent_peers_get_less_time() {
  // The one that came first keeps its time, whichever slot it has: it may be the primary, still setting up.
  for (const uint8_t first : {0, 1}) {
    const uint8_t second = 1 - first;
    Pair p;
    p.secondary.on_connected(first, p.now);
    p.secondary.on_connected(second, p.now);  // in the same millisecond, even
    for (int i = 0; i < 318; i++)
      p.secondary.loop(p.now += 50);
    CHECK(p.nw.closed.empty() && p.secondary.free_slots() == 0);
    p.secondary.loop(p.now += 200);  // 16.1 s: the second one goes, which makes room
    CHECK(p.nw.closed == std::vector<uint8_t>{second});
    p.secondary.on_disconnected(second);
    // It comes back again and again: that does not cut the first one short.
    p.secondary.on_connected(second, p.now);
    for (int i = 0; i < 370; i++)
      p.secondary.loop(p.now += 50);  // 34.6 s
    CHECK((p.nw.closed == std::vector<uint8_t>{second, second}));
    p.secondary.on_disconnected(second);
    p.secondary.loop(p.now += 500);
    CHECK((p.nw.closed == std::vector<uint8_t>{second, second, first}));
  }
  // The first one leaves: the second one, alone now, gets the full time.
  Pair q;
  q.secondary.on_connected(0, q.now);
  q.secondary.on_connected(1, q.now);
  q.secondary.loop(q.now += 10000);
  q.secondary.on_disconnected(0);
  q.secondary.loop(q.now += 24900);
  CHECK(q.nw.closed.empty());
  q.secondary.loop(q.now += 200);
  CHECK(q.nw.closed == std::vector<uint8_t>{1});
  // The same when the first one is being closed, although the stack has not reported its end yet.
  Pair r;
  r.secondary.on_connected(0, r.now);
  r.secondary.on_connected(1, r.now);
  const Bytes junk(20, 0xFF);
  r.secondary.on_chunk(0, junk.data(), junk.size(), r.now);
  for (int i = 0; i < 380; i++)
    r.secondary.loop(r.now += 50);  // 19 s
  CHECK(std::count(r.nw.closed.begin(), r.nw.closed.end(), 0) == 4 && !std::count(r.nw.closed.begin(), r.nw.closed.end(), 1));
}

// The longer time is the secondary's. A primary has set everything up when its connection counts, and waits only for
// the authentication.
static void test_primary_waits_five_seconds() {
  Pair p;
  p.primary.on_connected(0, p.now);
  p.primary.loop(p.now += 4900);
  CHECK(p.hw.closed.empty());
  p.primary.loop(p.now += 200);
  CHECK(p.hw.closed == std::vector<uint8_t>{0} && p.ha.refusal() == "no authentication in time");
}

static void test_stranger_does_not_block_the_primary() {
  Pair p;
  p.secondary.on_connected(0, p.now);  // holds slot 0
  p.secondary_slot = 1;
  p.connect();
  CHECK(p.up() && p.secondary.link_slot() == 1);
  CHECK(p.nw.log.size() > 0);
  // The stranger was sent away the moment the primary had proved itself; closing it again and again is retried.
  Pair q;
  q.secondary.on_connected(0, q.now);
  q.secondary.on_connected(1, q.now);
  Bytes junk(20, 0xFF);
  q.secondary.on_chunk(0, junk.data(), junk.size(), q.now);
  CHECK(q.nw.closed == std::vector<uint8_t>{0});  // one bad frame is enough before authentication
  q.secondary.on_chunk(0, junk.data(), junk.size(), q.now);
  CHECK(q.secondary.refused() == 1);                    // and nothing more is read from it
  q.secondary.loop(q.now + 100);
  CHECK(q.nw.closed.size() == 1);
  q.secondary.loop(q.now + 5100);
  CHECK(q.nw.closed.size() >= 2);
}

static void test_unauthenticated_multi_fragment_is_refused() {
  Pair p;
  p.secondary.on_connected(0, p.now);
  Bytes c(20, 0);
  c[0] = 0x80;
  p.secondary.on_chunk(0, c.data(), c.size(), p.now);
  CHECK(p.na.refusal() == "not authenticated" && p.nw.closed.size() == 1);
}

static void test_query_and_replies() {
  Pair p;
  uint8_t ids[] = {3, 4};
  CHECK(std::string(p.primary.query(ids, 2, p.now)) == "not linked");
  p.connect();
  Reply r;
  r.light = 3;
  r.len = 3;
  r.data[0] = 9;
  r.rssi = -60;
  p.secondary.reply_heard(r, p.now);  // nobody asked
  p.pump();
  CHECK(p.ha.replies.empty());
  CHECK(p.primary.query(ids, 2, p.now) == nullptr);
  CHECK(p.primary.query(ids, 2, p.now) != nullptr);  // one at a time
  p.pump();
  CHECK(p.na.asked.size() == 1 && p.na.asked[0].count == 2 && p.na.asked[0].lights[0] == 3);
  CHECK(p.ha.queries == std::vector<std::string>{"accepted"});
  for (int i = 0; i < 17; i++) {  // a lamp repeats itself
    p.secondary.reply_heard(r, p.now);
    p.run(50);
  }
  CHECK(p.ha.replies.size() == 1 && p.ha.replies[0].light == 3 && p.ha.replies[0].rssi == -60 &&
        p.ha.replies[0].data[0] == 9);
  r.data[0] = 10;  // another state
  p.secondary.reply_heard(r, p.now);
  r.light = 5;  // not asked about
  p.secondary.reply_heard(r, p.now);
  p.pump();
  CHECK(p.ha.replies.size() == 2);
  p.run(36000);
  r.light = 3;
  p.secondary.reply_heard(r, p.now);  // too late
  p.pump();
  CHECK(p.ha.replies.size() == 2);
  p.na.answer = REASON_BUSY;
  CHECK(p.primary.query(ids, 2, p.now) == nullptr);
  p.pump();
  CHECK(p.ha.queries.back() == "refused");
  p.lose_to_secondary = true;
  p.na.answer = REASON_NONE;
  CHECK(p.primary.query(ids, 1, p.now) == nullptr);
  p.run(10100);
  CHECK(p.ha.queries.back() == "no_answer");
  uint8_t zero[] = {0};
  CHECK(p.primary.query(zero, 1, p.now) != nullptr);
  CHECK(p.primary.query(ids, 9, p.now) != nullptr);
}

static LampSet lamp(uint8_t light, bool on, int16_t brightness = -1) {
  LampSet l;
  l.light = light;
  l.on = on;
  l.brightness = brightness;
  return l;
}

static void test_lamp_set() {
  Pair p;
  CHECK(std::string(p.primary.lamp_set(lamp(7, true), p.now)) == "not linked");
  p.connect();
  uint32_t id = 0;
  CHECK(p.primary.lamp_set(lamp(7, true, 200), p.now, &id) == nullptr);
  p.pump();
  CHECK(p.na.lamps.size() == 1 && p.na.lamps[0].light == 7 && p.na.lamps[0].brightness == 200 && p.na.lamps[0].id == id);
  CHECK(p.ha.results == std::vector<std::string>{"7:accepted"});
  p.run(500);
  CHECK(p.ha.results.size() == 1 && p.primary.commands_open());
  p.na.aired = true;
  p.run(100);
  CHECK(!p.primary.commands_open());
  CHECK((p.ha.results == std::vector<std::string>{"7:accepted", "7:sent"}));
  p.run(20000);
  CHECK(p.ha.results.size() == 2 && p.na.lamps.size() == 1);
  p.na.answer = REASON_NO_FASTCON;
  CHECK(p.primary.lamp_set(lamp(7, false), p.now) == nullptr);
  p.pump();
  CHECK(p.ha.results.back() == "7:refused");
  p.na.answer = REASON_NONE;
  p.na.aired = false;
  CHECK(p.primary.lamp_set(lamp(7, false), p.now) == nullptr);
  p.run(16000);
  CHECK(p.ha.results.back() == "7:not_confirmed");
  CHECK(p.primary.lamp_set(lamp(7, true, 256), p.now) != nullptr);
  CHECK(p.primary.lamp_set(lamp(0, true), p.now) != nullptr);
  CHECK(p.secondary.lamp_set(lamp(7, true), p.now) != nullptr);
}

static void test_cancel() {
  Pair p;
  p.connect();
  p.primary.cancel(7, p.now);
  p.primary.cancel(0, p.now);
  p.run(100);
  CHECK(p.na.cancels.empty());  // the secondary was given nothing: the link stays quiet
  uint8_t ids[] = {3, 4};
  CHECK(p.primary.query(ids, 2, p.now) == nullptr);
  p.pump();
  p.primary.cancel(3, p.now);
  p.primary.cancel(3, p.now);
  p.run(100);
  CHECK(p.na.cancels.size() == 1 && p.na.cancels[0].count == 1 && p.na.cancels[0].lights[0] == 3);
  // The secondary forwards no more answers for light 3, and still those for light 4.
  Reply r;
  r.len = 1;
  r.light = 3;
  p.secondary.reply_heard(r, p.now);
  p.pump();
  CHECK(p.ha.replies.empty());
  r.light = 4;
  p.secondary.reply_heard(r, p.now);
  p.pump();
  CHECK(p.ha.replies.size() == 1);
  // A newer request never gets cancelled by an older cancel: the cancel goes first.
  p.primary.cancel(4, p.now);
  CHECK(p.primary.query(ids, 2, p.now) == nullptr);
  p.pump();
  CHECK(p.na.cancels.size() == 2 && p.na.asked.size() == 2);
  p.secondary.reply_heard(r, p.now);
  p.pump();
  CHECK(p.ha.replies.size() == 2);
  // Any light.
  p.primary.cancel(0, p.now);
  p.run(100);
  CHECK(p.na.cancels.size() == 3 && p.na.cancels[2].count == 1 && p.na.cancels[2].lights[0] == 0);
  r.data[0] = 1;
  p.secondary.reply_heard(r, p.now);
  p.pump();
  CHECK(p.ha.replies.size() == 2);
}

static void test_cancel_gives_up_a_waiting_lamp_set() {
  Pair p;
  p.connect();
  p.run(100);
  p.lose_to_primary = true;  // no answer comes back, so the primary would repeat the command
  CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
  CHECK(p.primary.lamp_set(lamp(8, true), p.now) == nullptr);
  p.pump();
  CHECK(p.na.lamps.size() == 2);
  p.primary.cancel(7, p.now);
  CHECK(p.ha.results == std::vector<std::string>{"7:replaced"});
  p.run(4500);
  CHECK(p.na.cancels.size() == 1 && p.na.cancels[0].lights[0] == 7);
  CHECK(p.secondary.duplicates() == 2);  // light 8 only
  CHECK(p.primary.query(nullptr, 0, p.now) != nullptr);
}

static void test_cancel_goes_before_a_lamp_set() {
  Pair p;
  p.connect();
  p.run(100);
  CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
  p.pump();
  p.primary.cancel(7, p.now);
  CHECK(p.primary.lamp_set(lamp(7, false), p.now) == nullptr);
  size_t lamps_at_cancel = 0;
  p.na.on_cancel = [&]() { lamps_at_cancel = p.na.lamps.size(); };
  p.pump();
  CHECK(p.na.cancels.size() == 1 && lamps_at_cancel == 1 && p.na.lamps.size() == 2);
  p.run(300);
  p.primary.cancel(8, p.now);  // never given to the secondary
  p.run(300);
  CHECK(p.na.cancels.size() == 1);
  p.primary.cancel(7, p.now);
  p.run(300);
  p.primary.cancel(7, p.now);  // nothing given since the last cancel
  p.run(300);
  CHECK(p.na.cancels.size() == 2);
}

static void test_cancel_survives_a_lost_link() {
  Pair p;
  p.connect();
  p.run(100);
  CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
  p.pump();
  p.primary.cancel(7, p.now);
  p.primary.loop(p.now);  // handed to the link, not delivered
  p.primary.on_disconnected(0);
  p.secondary.on_disconnected(0);
  p.hw.out.clear();
  p.nw.out.clear();
  CHECK(p.na.cancels.empty());
  p.connect();
  p.run(500);
  CHECK(p.na.cancels.size() == 1 && p.na.cancels[0].lights[0] == 7);
}

static void test_cancel_of_a_stored_group_keeps_waiting_commands() {
  Pair p;
  p.connect();
  p.run(100);
  p.lose_to_primary = true;
  CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
  p.primary.cancel(0, p.now);
  CHECK(p.ha.results.empty());
}

// 0 (a stored group) does not stand for the lights commanded by ID, whichever comes first.
static void test_cancel_of_a_stored_group_and_a_light() {
  auto named = [](const std::vector<Cancel> &all, uint8_t light) {
    int n = 0;
    for (const auto &c : all)
      for (uint8_t i = 0; i < c.count; i++)
        n += c.lights[i] == light;
    return n;
  };
  for (int order = 0; order < 3; order++) {
    Pair p;
    p.connect();
    p.run(100);
    CHECK(p.primary.lamp_set(lamp(9, true), p.now) == nullptr);
    p.run(300);
    if (order == 0)
      p.primary.cancel(9, p.now);
    p.primary.cancel(0, p.now);
    if (order == 2)
      p.run(300);
    if (order != 0)
      p.primary.cancel(9, p.now);
    p.run(300);
    CHECK(named(p.na.cancels, 9) == 1 && named(p.na.cancels, 0) == 1);
    p.primary.cancel(9, p.now);  // nothing given since
    p.run(300);
    CHECK(named(p.na.cancels, 9) == 1);
  }
}

static void test_cancel_many() {
  Pair p;
  p.connect();
  for (uint8_t i = 0; i < 3; i++) {
    uint8_t ids[8];
    for (uint8_t k = 0; k < 8; k++)
      ids[k] = 1 + i * 8 + k;
    CHECK(p.primary.query(ids, 8, p.now) == nullptr);
    p.pump();
  }
  for (int id = 1; id <= 255; id++)
    p.primary.cancel(id, p.now);
  p.run(200);
  int n = 0;
  for (auto &c : p.na.cancels)
    n += c.count;
  CHECK(p.na.cancels.size() == 3 && n == 24);
}

static void test_duplicate_lamp_set_is_sent_once() {
  Pair p;
  p.connect();
  p.run(100);
  // Its answers get lost, so the primary repeats the command.
  p.lose_to_primary = true;
  CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
  p.run(4500);
  CHECK(p.na.lamps.size() == 1);
  CHECK(p.secondary.duplicates() == 2);
  p.lose_to_primary = false;
  p.run(2000);
  CHECK(p.na.lamps.size() == 1);
  CHECK(p.ha.results == std::vector<std::string>{"7:accepted"});
}

static void test_duplicate_across_a_reconnect() {
  Pair p;
  p.connect();
  p.lose_to_primary = true;
  CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
  p.pump();
  CHECK(p.na.lamps.size() == 1);
  p.primary.on_disconnected(0);
  p.secondary.on_disconnected(0);
  p.hw.out.clear();
  p.nw.out.clear();
  p.lose_to_primary = false;
  p.connect();
  CHECK(p.up());
  p.run(3000);
  CHECK(p.na.lamps.size() == 1 && p.secondary.duplicates() >= 1);
  CHECK(p.ha.results == std::vector<std::string>{"7:accepted"});
}

static void test_newer_lamp_command_replaces_older() {
  Pair p;
  p.connect();
  p.run(100);
  p.lose_to_secondary = true;
  CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
  CHECK(p.primary.lamp_set(lamp(8, true), p.now) == nullptr);
  p.pump();
  CHECK(p.primary.lamp_set(lamp(7, false), p.now) == nullptr);
  CHECK(p.ha.results == std::vector<std::string>{"7:replaced"});
  p.lose_to_secondary = false;
  p.run(3000);
  int on7 = 0, off7 = 0;
  for (auto &l : p.na.lamps)
    if (l.light == 7)
      (l.on ? on7 : off7)++;
  CHECK(on7 == 0 && off7 == 1);
  // No answer at all: given up after 10 s, and not repeated later.
  p.lose_to_secondary = true;
  p.primary.lamp_set(lamp(9, true), p.now);
  p.run(10100);
  CHECK(p.ha.results.back() == "9:no_answer");
  p.lose_to_secondary = false;
  const size_t n = p.na.lamps.size();
  p.run(5000);
  CHECK(p.na.lamps.size() == n);
}

static void test_waiting_commands_are_limited() {
  Pair p;
  p.connect();
  p.run(100);
  p.lose_to_secondary = true;
  int taken = 0;
  for (int i = 1; i <= 20; i++)
    taken += p.primary.lamp_set(lamp(i, true), p.now) == nullptr;
  CHECK(taken == LinkCore::PENDING_MAX);
  p.lose_to_secondary = false;
  p.run(3000);
  CHECK(p.na.lamps.size() == 8);  // queued behind a full transmit queue, all delivered once
}

// Speaks for the primary with a session of its own, to say things LinkCore never says.
struct Rogue {
  HostCrypto c, nc;
  Wire w;
  TestApp app;
  LinkCore secondary;
  Session s;
  uint32_t now{1000};
  Rogue() {
    nc.seed = 5;
    secondary.setup(Role::SECONDARY, KEY, &nc, &w, &app, 0);
    secondary.on_connected(0, now);
    Frame f, r;
    s.begin(Role::PRIMARY, KEY, &c, &f);
    send(f);
    s.receive(take(), r);
    send(r);
    s.receive(take(), r);
  }
  void send(const Frame &f) {
    uint8_t ch[CHUNK_MAX];
    for (uint8_t i = 0;; i++) {
      const size_t n = fragment(f, i, ch);
      if (n == 0)
        break;
      secondary.on_chunk(0, ch, n, now);
    }
  }
  Frame take() {
    Reassembler r;
    while (!w.out.empty()) {
      auto it = w.out.front();
      w.out.pop_front();
      secondary.on_chunk_sent(0, true, now);
      if (r.add(it.data.data(), it.data.size()) == Reassembler::COMPLETE)
        break;
    }
    return r.frame();
  }
  void say(const Bytes &plain) {
    Frame f;
    CHECK(s.seal(plain.data(), plain.size(), f));
    send(f);
  }
  Message hear() {
    Frame r;
    Message m;
    if (s.receive(take(), r) == Session::Result::MESSAGE)
      decode(s.plain(), s.plain_len(), m);
    return m;
  }
};

static void test_unknown_and_wrong_messages_from_an_authenticated_peer() {
  Rogue r;
  CHECK(r.s.is_open() && r.secondary.linked());
  r.say({0x42, 1, 2, 3});
  CHECK(r.app.refusal() == "unknown message type");
  r.say({MSG_LAMP_SET, 1, 0, 0, 0, 7, 1});
  CHECK(r.app.refusal() == "bad message length");
  Bytes big(PLAIN_MAX, 1);
  big[0] = MSG_PING;
  r.say(big);
  CHECK(r.app.refusal() == "bad message length");
  r.say({MSG_ACK, 1, 0, 0, 0, 1, 0});
  CHECK(r.app.refusal() == "message not for this role");
  CHECK(r.secondary.linked() && r.secondary.refused() == 4 && r.w.out.empty());  // dropped without an answer
  // A lamp command with a bad value is refused by name, and never reaches the lamps.
  uint8_t out[PLAIN_MAX];
  LampSet l = lamp(7, true, 10);
  l.id = 99;
  Bytes b(out, out + encode_lamp_set(l, out));
  b[8] = 5;
  r.say(b);
  Message m = r.hear();
  CHECK(m.type == MSG_ACK && m.ack.id == 99 && m.ack.code == ACK_REFUSED && m.ack.reason == REASON_INVALID);
  CHECK(r.app.lamps.empty());
  // The same message ID for another command.
  encode_lamp_set(l, out);
  r.say(Bytes(out, out + 19));
  CHECK(r.hear().ack.code == ACK_ACCEPTED);
  r.say(Bytes(out, out + 19));
  CHECK(r.hear().ack.code == ACK_ACCEPTED);
  l.on = false;
  encode_lamp_set(l, out);
  r.say(Bytes(out, out + 19));
  m = r.hear();
  CHECK(m.ack.code == ACK_REFUSED && m.ack.reason == REASON_ID_REUSED);
  CHECK(r.app.lamps.size() == 1 && r.app.lamps[0].on);
  for (int i = 0; i < 10 && r.secondary.linked(); i++)
    r.say({0x42});
  CHECK(!r.secondary.linked() && r.w.closed.size() == 1);  // enough of it
}

static void test_replayed_fragments_do_nothing() {
  Pair p;
  p.connect();
  p.run(100);
  p.hw.log.clear();
  p.primary.lamp_set(lamp(7, true), p.now);
  p.pump();
  const auto recorded = p.hw.log;
  CHECK(p.na.lamps.size() == 1);
  for (const auto &c : recorded)
    p.secondary.on_chunk(0, c.data(), c.size(), p.now);
  CHECK(p.na.lamps.size() == 1 && p.na.refusal() == "replayed or out of order");
  // In a later session too.
  p.primary.on_disconnected(0);
  p.secondary.on_disconnected(0);
  p.connect();
  CHECK(p.up());
  for (const auto &c : recorded)
    p.secondary.on_chunk(0, c.data(), c.size(), p.now);
  CHECK(p.na.lamps.size() == 1 && p.na.refusal() == "other session");
  CHECK(p.up());
}

// The primary restarts: its message IDs start at a new random number, which may be before or after the old ones.
static void test_sent_after_a_primary_restart() {
  for (uint32_t second : {0x90000000u, 0x64u, 501u, 0xFFFFFFF0u}) {
    Pair p;
    p.connect();
    p.run(100);
    CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
    p.pump();
    CHECK(p.ha.results.back() == "7:accepted");
    p.run(20000);
    p.primary.on_disconnected(0);
    p.secondary.on_disconnected(0);
    p.primary.setup(Role::PRIMARY, KEY, &p.hc, &p.hw, &p.ha, second);
    p.ha.results.clear();
    p.connect();
    CHECK(p.up());
    p.lose_to_primary = true;  // the first answer is lost: the repeat must still be known as one
    CHECK(p.primary.lamp_set(lamp(7, false), p.now) == nullptr);
    p.run(1000);
    p.lose_to_primary = false;
    p.run(2000);
    CHECK(p.na.lamps.size() == 2 && p.secondary.duplicates() == 1);
    p.na.aired = true;
    p.run(200);
    CHECK((p.ha.results == std::vector<std::string>{"7:accepted", "7:sent"}));
  }
}

static void test_only_the_newest_command_is_reported_sent() {
  Pair p;
  p.connect();
  p.run(100);
  p.primary.lamp_set(lamp(7, true), p.now);
  p.run(100);
  p.primary.lamp_set(lamp(7, false), p.now);
  p.run(100);
  CHECK(p.na.lamps.size() == 2);
  const uint32_t before = p.secondary.sent();
  p.na.aired = true;  // the second one: the first was replaced before it was sent
  p.run(100);
  CHECK(p.secondary.sent() == before + 1);
  CHECK((p.ha.results == std::vector<std::string>{"7:accepted", "7:replaced", "7:accepted", "7:sent"}));
}

static void test_refusals_now_and_then_do_not_end_the_link() {
  Pair p;
  p.connect();
  p.run(100);
  const uint8_t bad[] = {0x05, 1, 2, 3};
  for (int i = 0; i < 40; i++) {  // one bad fragment between two heartbeats
    p.secondary.on_chunk(0, bad, sizeof(bad), p.now);
    p.run(12000);
  }
  CHECK(p.up() && p.ha.links.size() == 1 && p.secondary.refused() == 40);
  // Ten in a row still end it.
  for (int i = 0; i < 9; i++)
    p.secondary.on_chunk(0, bad, sizeof(bad), p.now);
  CHECK(p.secondary.linked());
  p.secondary.on_chunk(0, bad, sizeof(bad), p.now);
  CHECK(!p.secondary.linked());
  // Without authentication the first one does.
  Pair q;
  q.secondary.on_connected(0, q.now);
  q.secondary.on_chunk(0, bad, sizeof(bad), q.now);
  CHECK(q.nw.closed.size() == 1);
}

static void test_lost_disconnect_event() {
  Pair p;
  p.secondary.on_connected(0, p.now);
  p.secondary.on_connected(1, p.now);
  CHECK(p.secondary.free_slots() == 0);
  for (int i = 0; i < 35900; i += 50)  // the second one: 16 s to say something, the first try, three more, 5 s each
    p.secondary.loop(p.now += 50);
  CHECK(p.secondary.free_slots() == 0 && p.nw.forgotten.empty());
  CHECK((p.nw.closed == std::vector<uint8_t>{1, 1, 1, 1, 0}));  // the first one had 35 s
  for (int i = 0; i < 300; i += 50)
    p.secondary.loop(p.now += 50);
  CHECK(p.secondary.free_slots() == 1 && p.nw.forgotten == std::vector<uint8_t>{1});
  for (int i = 0; i < 19000; i += 50)
    p.secondary.loop(p.now += 50);
  CHECK(p.secondary.free_slots() == 2 && p.nw.closed.size() == 8);
  CHECK((p.nw.forgotten == std::vector<uint8_t>{1, 0}));
  // The next one on the slot gets all its tries too.
  p.secondary.on_connected(0, p.now);
  for (int i = 0; i < 54900; i += 50)
    p.secondary.loop(p.now += 50);
  CHECK(p.secondary.free_slots() == 1 && p.nw.closed.size() == 12);
  p.run(300);
  p.nw.closed.clear();
  p.connect();
  CHECK(p.up());
}

static void test_reconnect_in_the_middle_of_a_frame() {
  Pair p;
  p.connect();
  p.run(100);
  p.primary.lamp_set(lamp(7, true), p.now);
  p.primary.lamp_set(lamp(8, true), p.now);
  // One fragment arrives, then the connection is gone on both sides with frames queued.
  const Bytes first = p.hw.out.front().data;
  p.secondary.on_chunk(0, first.data(), first.size(), p.now);
  p.primary.on_chunk_sent(0, true, p.now);
  p.hw.out.clear();
  p.nw.out.clear();
  p.primary.on_disconnected(0);
  p.secondary.on_disconnected(0);
  p.connect();
  CHECK(p.up() && p.primary.refused() == 0 && p.secondary.refused() == 0);
  p.run(3000);
  CHECK(p.na.lamps.size() == 2);  // still wanted, so sent in the new session
  // The start of a frame from the old connection is not completed by the new one.
  p.secondary.on_chunk(0, first.data(), first.size(), p.now);
  p.secondary.on_disconnected(0);
  p.secondary.on_connected(0, p.now);
  const uint8_t rest[] = {0x41, 1, 2, 3};
  p.secondary.on_chunk(0, rest, sizeof(rest), p.now);
  CHECK(p.na.refusal() == "bad fragment");
}

static void test_transport_problems() {
  Pair p;
  p.connect();
  p.run(100);
  p.hw.take = false;  // the stack is congested
  CHECK(p.primary.lamp_set(lamp(7, true), p.now) == nullptr);
  p.run(1000);
  CHECK(p.na.lamps.empty() && p.up());
  p.hw.take = true;
  p.run(100);
  CHECK(p.na.lamps.size() == 1);
  // A fragment that is never confirmed.
  Pair q;
  q.connect();
  q.primary.lamp_set(lamp(7, true), q.now);
  q.hw.out.clear();
  for (int i = 0; i < 101; i++)
    q.primary.loop(q.now += 50);
  CHECK(!q.primary.linked() && q.ha.links.back() == "down:sending stalled");
  // One the stack reports as failed.
  Pair s;
  s.connect();
  s.primary.lamp_set(lamp(7, true), s.now);
  s.primary.on_chunk_sent(0, false, s.now);
  CHECK(s.ha.links.back() == "down:sending failed");
  // No random numbers: no session.
  Pair t;
  t.hc.random_ok = false;
  t.primary.on_connected(0, t.now);
  CHECK(t.hw.log.empty() && t.hw.closed.size() == 1);
}

// Someone between the two bridges who has no key but passes the fragments on later, in order.
struct Relay {
  Pair &p;
  struct Held {
    uint32_t due;
    Bytes data;
  };
  std::deque<Held> held;  // primary -> secondary
  uint32_t delay{0};
  explicit Relay(Pair &p) : p(p) {}
  void run(uint32_t ms) {
    for (uint32_t t = 0; t < ms; t += 50) {
      p.now += 50;
      p.primary.loop(p.now);
      p.secondary.loop(p.now);
      for (bool any = true; any;) {
        any = false;
        if (!p.hw.out.empty()) {
          held.push_back({p.now + delay, p.hw.out.front().data});
          p.hw.out.pop_front();
          p.primary.on_chunk_sent(0, true, p.now);
          any = true;
        }
        while (!held.empty() && static_cast<int32_t>(p.now - held.front().due) >= 0) {
          const Bytes data = held.front().data;
          held.pop_front();
          p.secondary.on_chunk(0, data.data(), data.size(), p.now);
          any = true;
        }
        if (!p.nw.out.empty()) {
          const auto it = p.nw.out.front();
          p.nw.out.pop_front();
          p.primary.on_chunk(0, it.data.data(), it.data.size(), p.now);
          p.secondary.on_chunk_sent(it.slot, true, p.now);
          any = true;
        }
      }
    }
  }
};

static void test_held_back_lamp_command_is_not_done() {
  Pair p;
  p.connect();
  p.run(1000);
  Relay r(p);
  r.delay = 30000;  // under the 35 s of silence that end the link
  CHECK(p.primary.lamp_set(lamp(7, true, 255), p.now) == nullptr);
  r.run(11000);
  CHECK(!p.ha.results.empty() && p.ha.results.back() == "7:no_answer");
  r.run(34000);
  CHECK(p.na.lamps.empty());
  CHECK(std::count(p.na.refusals.begin(), p.na.refusals.end(), "lamp command may be old") > 0);
  // The way is quick again: the next command works, on this link or a new one.
  r.delay = 0;
  r.run(35000);
  if (!p.up()) {
    p.primary.on_disconnected(0);
    p.secondary.on_disconnected(0);
    p.hw.out.clear();
    p.nw.out.clear();
    p.connect();
  }
  CHECK(p.primary.lamp_set(lamp(7, false), p.now) == nullptr);
  p.run(3000);
  CHECK(p.na.lamps.size() == 1 && !p.na.lamps.back().on);
}

// Handed on later and later, so something is heard all the time: the link must not live on old messages.
static void test_slowly_growing_delay_ends_the_link() {
  Pair p;
  p.connect();
  p.run(1000);
  Relay r(p);
  const uint32_t from = p.now;
  while (p.secondary.linked() && p.now - from < 600000) {
    r.delay = p.now - from;  // sent at t: handed on at 2t
    r.run(50);
  }
  CHECK(!p.secondary.linked() && p.now - from < 120000);
  CHECK(p.na.links.back() == "down:only old messages heard for 45 s");
}

// However long the way takes, a lamp command is done at most COMMAND_FRESH_MS after it was sent; and a merely slow link
// (up to 3 s one way) still gets every command through.
static void test_slow_link_still_works() {
  CHECK(COMMAND_FRESH_MS == 12000);  // docs/BRIDGE_LINK.md promises it
  for (uint32_t delay : {0, 500, 1500, 3000}) {
    Pair p;
    p.connect();
    p.run(1000);
    Relay r(p);
    r.delay = delay;
    r.run(20000);
    for (int i = 1; i <= 40; i++) {
      CHECK(p.primary.lamp_set(lamp(7, true, i), p.now) == nullptr);
      const uint32_t from = p.now;
      while (p.na.lamps.size() < (size_t) i && p.now - from < 30000)
        r.run(50);
      CHECK(p.na.lamps.size() == (size_t) i && p.na.lamps.back().brightness == i);
      CHECK(p.now - from <= COMMAND_DEADLINE_MS + delay);
      if (delay == 0)
        CHECK(p.now - from <= 50);  // no waiting for a retry on a normal link
      r.run(delay * 2 + 1700);
      CHECK(p.na.lamps.size() == (size_t) i);  // once
    }
    CHECK(p.up() && p.ha.links.size() == 1);
  }
}

static void test_clock_wrap() {
  Pair p;
  p.now = UINT32_MAX - 20000;
  p.connect();
  p.run(60000);
  CHECK(p.up());
  uint8_t ids[] = {3};
  CHECK(p.primary.query(ids, 1, p.now) == nullptr);
  p.pump();
  CHECK(p.ha.queries.back() == "accepted");
}

// The clock goes on while a loop pass runs: a command given from inside a callback is a little later than the pass.
static void test_command_from_a_callback_is_later() {
  Pair p;
  p.connect();
  p.run(1000);
  int given = 0;
  p.ha.on_result = [&](const LampSet &l, const std::string &result) {
    if (result == "not_confirmed" && given++ == 0)
      CHECK(p.primary.lamp_set(l, p.now + 1) == nullptr);
  };
  LampSet l;
  l.light = 7;
  l.on = true;
  CHECK(p.primary.lamp_set(l, p.now) == nullptr);
  p.run(20000);  // it never goes on air
  CHECK(given == 1 && p.up() && p.ha.links.size() == 1);
  CHECK(p.ha.results == std::vector<std::string>({"7:accepted", "7:not_confirmed", "7:accepted"}));
  CHECK(p.na.lamps.size() == 2);
  // Only a little: something long ago stays long ago, also after half the clock's range.
  CHECK(elapsed(1000, 1001) == 0 && elapsed(1000, 1000) == 0 && elapsed(1001, 1000) == 1);
  CHECK(elapsed(5, UINT32_MAX - 4) == 10 && elapsed(0x90000000, 0) == 0x90000000);
}

static void test_backoff() {
  Backoff b;
  uint32_t now = 1000;
  b.start(now);
  CHECK(b.due(now));
  for (uint32_t want : {5000, 10000, 20000, 40000, 60000, 60000}) {
    b.failed(now);
    CHECK(!b.due(now + want - 1) && b.due(now + want));
    now += want;
  }
  b.link_ended(1000, now);  // short: still slow
  CHECK(!b.due(now + 59999));
  b.link_ended(30000, now);
  CHECK(b.due(now + 5000) && !b.due(now + 4999));
  b.yielded(now);
  CHECK(b.due(now + 5000));
  // No connection at all: at most 20 s, also after longer waits for another reason.
  Backoff c;
  for (uint32_t want : {5000, 10000, 20000, 20000, 20000}) {
    c.unopened(now);
    CHECK(!c.due(now + want - 1) && c.due(now + want));
  }
  for (int i = 0; i < 3; i++)
    c.failed(now);
  CHECK(!c.due(now + 59999) && c.due(now + 60000));
  c.unopened(now);
  CHECK(!c.due(now + 19999) && c.due(now + 20000));
}

int main() {
  for (int i = 0; i < 32; i++) {
    KEY[i] = i + 1;
    OTHER_KEY[i] = i + 1;
  }
  OTHER_KEY[31] ^= 1;
  RUN(test_hkdf_vectors);
  RUN(test_session_handshake_and_data);
  RUN(test_session_wire_bytes);
  RUN(test_session_wrong_key);
  RUN(test_session_primary_refuses_impostor_secondary);
  RUN(test_session_recorded_handshake_is_useless);
  RUN(test_session_replay_reorder_reflection_stale);
  RUN(test_session_every_changed_bit_is_refused);
  RUN(test_session_order_of_handshake);
  RUN(test_session_counter_does_not_wrap);
  RUN(test_fragments);
  RUN(test_messages_round_trip_and_strict);
  RUN(test_decode_random_bytes);
  RUN(test_link_up_and_status);
  RUN(test_link_wrong_key);
  RUN(test_heartbeat_and_silence);
  RUN(test_unauthenticated_peer);
  RUN(test_slow_setup);
  RUN(test_two_silent_peers_get_less_time);
  RUN(test_primary_waits_five_seconds);
  RUN(test_stranger_does_not_block_the_primary);
  RUN(test_unauthenticated_multi_fragment_is_refused);
  RUN(test_query_and_replies);
  RUN(test_lamp_set);
  RUN(test_cancel);
  RUN(test_cancel_gives_up_a_waiting_lamp_set);
  RUN(test_cancel_goes_before_a_lamp_set);
  RUN(test_cancel_survives_a_lost_link);
  RUN(test_cancel_of_a_stored_group_keeps_waiting_commands);
  RUN(test_cancel_many);
  RUN(test_cancel_of_a_stored_group_and_a_light);
  RUN(test_duplicate_lamp_set_is_sent_once);
  RUN(test_duplicate_across_a_reconnect);
  RUN(test_newer_lamp_command_replaces_older);
  RUN(test_waiting_commands_are_limited);
  RUN(test_unknown_and_wrong_messages_from_an_authenticated_peer);
  RUN(test_replayed_fragments_do_nothing);
  RUN(test_sent_after_a_primary_restart);
  RUN(test_only_the_newest_command_is_reported_sent);
  RUN(test_refusals_now_and_then_do_not_end_the_link);
  RUN(test_lost_disconnect_event);
  RUN(test_reconnect_in_the_middle_of_a_frame);
  RUN(test_transport_problems);
  RUN(test_held_back_lamp_command_is_not_done);
  RUN(test_slowly_growing_delay_ends_the_link);
  RUN(test_slow_link_still_works);
  RUN(test_clock_wrap);
  RUN(test_command_from_a_callback_is_later);
  RUN(test_backoff);
  printf("bridge_link core: %d checks, %d failed\n", g_checks, g_failed);
  return g_failed != 0;
}
