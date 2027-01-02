// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Bridge link wire format: fragments, frames and typed messages. Pure C++ (no ESPHome, no ESP-IDF), tested on the host
// (tests/bridge_link). docs/BRIDGE_LINK.md describes the format.
//
// The message list below is the whole protocol. There is deliberately no message for raw frames, keys, pairing, groups,
// resets, timers, OTA or configuration, and none may be added: the link must never be a way around the bridge's own
// checks.
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace esphome {
namespace bridge_link {

static const uint8_t PROTOCOL_VERSION = 1;

// The time since `at`. A callback may give a command while a loop pass still counts with the time it began at, so `at`
// can be a little later than `now`. Without this that looks like 49 days, and every limit has passed. Not a signed
// difference: that would call something from 25 days ago new.
inline uint32_t elapsed(uint32_t now, uint32_t at) { return at - now <= 60000 ? 0 : now - at; }

// --- fragments: one GATT write or notification each ------------------------------------------------------------------
// [flags | index] payload...   flags: 0x80 first, 0x40 last; index counts 0..63 within a frame.
static const size_t CHUNK_MAX = 20;  // the ATT payload every connection has; the link never asks for a larger MTU
static const size_t CHUNK_PAYLOAD = CHUNK_MAX - 1;
static const uint8_t CHUNK_FIRST = 0x80, CHUNK_LAST = 0x40, CHUNK_INDEX = 0x3F;

// --- frames ----------------------------------------------------------------------------------------------------------
enum FrameType : uint8_t {
  FRAME_HELLO = 0x01,         // primary -> secondary: version, type, primary nonce (16)
  FRAME_HELLO_REPLY = 0x02,   // secondary -> primary: version, type, secondary nonce (16)
  FRAME_AUTH = 0x03,          // primary -> secondary: version, type, primary proof (16)
  FRAME_AUTH_REPLY = 0x04,    // secondary -> primary: version, type, secondary proof (16)
  FRAME_DATA = 0x10,          // both: version, type, session (4), counter (4), ciphertext, tag (16)
};
static const size_t NONCE_LEN = 16, PROOF_LEN = 16, TAG_LEN = 16, SESSION_LEN = 4;
static const size_t HANDSHAKE_LEN = 2 + NONCE_LEN;
static const size_t DATA_HEADER_LEN = 2 + SESSION_LEN + 4;
static const size_t PLAIN_MAX = 56;
static const size_t FRAME_MAX = DATA_HEADER_LEN + PLAIN_MAX + TAG_LEN;

struct Frame {
  uint8_t data[FRAME_MAX];
  uint8_t len{0};
};

// Writes fragment `index` of `f` to `out`; returns its length, or 0 when there is no such fragment.
size_t fragment(const Frame &f, uint8_t index, uint8_t out[CHUNK_MAX]);

// Rebuilds frames from fragments in a fixed buffer. A fragment that does not fit the sequence drops the frame.
class Reassembler {
 public:
  enum Result { MORE, COMPLETE, BAD };
  Result add(const uint8_t *data, size_t len);
  const Frame &frame() const { return this->frame_; }
  void reset() { this->active_ = false; }

 protected:
  Frame frame_;
  bool active_{false};
  uint8_t next_{0};
};

// --- messages (the plaintext of a DATA frame: type, body) ------------------------------------------------------------
enum MsgType : uint8_t {
  MSG_PING = 1,      // both ways
  MSG_PONG = 2,      // both ways
  MSG_STATUS = 3,    // both ways
  MSG_QUERY = 4,     // primary -> secondary
  MSG_REPLY = 5,     // secondary -> primary
  MSG_LAMP_SET = 6,  // primary -> secondary
  MSG_ACK = 7,       // secondary -> primary
  MSG_CANCEL = 8,    // primary -> secondary
};
static const size_t QUERY_IDS_MAX = 8;
static const size_t REPLY_DATA_MAX = 24;
static const size_t BUILD_MAX = 24;

enum AckCode : uint8_t { ACK_ACCEPTED = 1, ACK_REFUSED = 2, ACK_SENT = 3 };
enum AckReason : uint8_t {
  REASON_NONE = 0,
  REASON_INVALID = 1,      // a value out of range
  REASON_BUSY = 2,         // the secondary is pairing, or its scanner is in use
  REASON_NO_FASTCON = 3,   // the secondary has no fastcon component
  REASON_ID_REUSED = 4,    // this message ID was used for a different command
  REASON_NO_KEY = 5,       // the secondary has no mesh key yet; an older primary doesn't know it and hears no answer
};

struct Status {
  bool wifi{false}, api{false};
  uint32_t uptime_s{0}, free_heap{0};
  char build[BUILD_MAX + 1]{};
};
struct Query {
  uint32_t id{0};
  uint8_t count{0};
  uint8_t lights[QUERY_IDS_MAX]{};
};
// The primary sent these lights a new command: whatever the secondary still does for them is out of date. 0 = a stored
// group or the whole mesh, so which lights is unknown: the secondary stops asking, and sends what is still waiting
// once.
struct Cancel {
  uint8_t count{0};
  uint8_t lights[QUERY_IDS_MAX]{};
};
struct Reply {
  uint16_t light{0};
  uint8_t kind{0};
  bool strong{false};
  int8_t rssi{0};  // dBm as the secondary heard it; 0 = not known
  uint8_t len{0};
  uint8_t data[REPLY_DATA_MAX]{};
};
// The arguments of fastcon's lamp_set, for one light. brightness and colors: -1 = not given, else 0..255.
struct LampSet {
  uint32_t id{0};
  uint8_t light{0};
  bool on{false};
  int16_t brightness{-1}, red{-1}, green{-1}, blue{-1}, warm{-1}, cold{-1};
  bool same_command(const LampSet &o) const {
    return light == o.light && on == o.on && brightness == o.brightness && red == o.red && green == o.green &&
           blue == o.blue && warm == o.warm && cold == o.cold;
  }
};
struct Ack {
  uint32_t id{0};
  uint8_t code{0}, reason{0};
};
struct Message {
  uint8_t type{0};
  uint32_t token{0};  // PING, PONG
  Status status;
  Query query;
  Reply reply;
  LampSet lamp;
  Ack ack;
  Cancel cancel;
};

// Encoders return the plaintext length (type byte included), 0 when a field is out of range.
size_t encode_ping(uint8_t type, uint32_t token, uint8_t *out);
size_t encode_status(const Status &s, uint8_t *out);
size_t encode_query(const Query &q, uint8_t *out);
size_t encode_reply(const Reply &r, uint8_t *out);
size_t encode_lamp_set(const LampSet &l, uint8_t *out);
size_t encode_ack(const Ack &a, uint8_t *out);
size_t encode_cancel(const Cancel &c, uint8_t *out);

enum class Decode { OK, UNKNOWN_TYPE, BAD_LENGTH, BAD_VALUE };
// Strict: the length must match exactly and every value must be in range.
Decode decode(const uint8_t *in, size_t len, Message &out);

const char *ack_code_str(uint8_t code);
const char *ack_reason_str(uint8_t reason);

}  // namespace bridge_link
}  // namespace esphome
