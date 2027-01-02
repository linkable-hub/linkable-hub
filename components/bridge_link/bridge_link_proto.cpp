// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#include "bridge_link_proto.h"
#include <initializer_list>

namespace esphome {
namespace bridge_link {

size_t fragment(const Frame &f, uint8_t index, uint8_t out[CHUNK_MAX]) {
  const size_t at = (size_t) index * CHUNK_PAYLOAD;
  if (at >= f.len || index > CHUNK_INDEX)
    return 0;
  const size_t left = f.len - at;
  const size_t n = left < CHUNK_PAYLOAD ? left : CHUNK_PAYLOAD;
  out[0] = index | (index == 0 ? CHUNK_FIRST : 0) | (n == left ? CHUNK_LAST : 0);
  memcpy(out + 1, f.data + at, n);
  return n + 1;
}

Reassembler::Result Reassembler::add(const uint8_t *data, size_t len) {
  if (data == nullptr || len < 2 || len > CHUNK_MAX) {
    this->active_ = false;
    return BAD;
  }
  const uint8_t index = data[0] & CHUNK_INDEX;
  const bool first = data[0] & CHUNK_FIRST, last = data[0] & CHUNK_LAST;
  const size_t n = len - 1;
  const bool lost = first && this->active_;  // the frame before this one never ended
  if (first) {
    this->active_ = index == 0;
    this->next_ = 0;
    this->frame_.len = 0;
  }
  // Every fragment but the last is full, so a frame has exactly one way to be cut up.
  if (!this->active_ || index != this->next_ || this->frame_.len + n > FRAME_MAX || (!last && n != CHUNK_PAYLOAD)) {
    this->active_ = false;
    return BAD;
  }
  memcpy(this->frame_.data + this->frame_.len, data + 1, n);
  this->frame_.len += n;
  this->next_++;
  if (last) {
    this->active_ = false;
    return COMPLETE;
  }
  return lost ? BAD : MORE;
}

namespace {
void put16(uint8_t *&p, uint16_t v) {
  *p++ = v & 0xff;
  *p++ = v >> 8;
}
void put32(uint8_t *&p, uint32_t v) {
  put16(p, v & 0xffff);
  put16(p, v >> 16);
}
uint16_t get16(const uint8_t *&p) {
  const uint16_t v = p[0] | (p[1] << 8);
  p += 2;
  return v;
}
uint32_t get32(const uint8_t *&p) {
  const uint32_t lo = get16(p);
  return lo | ((uint32_t) get16(p) << 16);
}
bool level_ok(int16_t v) { return v >= -1 && v <= 255; }
bool lamp_ok(const LampSet &l) {
  return l.light != 0 && level_ok(l.brightness) && level_ok(l.red) && level_ok(l.green) && level_ok(l.blue) &&
         level_ok(l.warm) && level_ok(l.cold);
}
bool query_ok(const Query &q) {
  if (q.count == 0 || q.count > QUERY_IDS_MAX)
    return false;
  for (uint8_t i = 0; i < q.count; i++)
    if (q.lights[i] == 0)
      return false;  // 0 would address every lamp
  return true;
}
bool ack_ok(const Ack &a) { return a.code >= ACK_ACCEPTED && a.code <= ACK_SENT && a.reason <= REASON_NO_KEY; }
const size_t LAMP_LEN = 4 + 1 + 1 + 6 * 2;
}  // namespace

size_t encode_ping(uint8_t type, uint32_t token, uint8_t *out) {
  uint8_t *p = out;
  *p++ = type;
  put32(p, token);
  return p - out;
}

size_t encode_status(const Status &s, uint8_t *out) {
  const size_t n = strnlen(s.build, BUILD_MAX);
  uint8_t *p = out;
  *p++ = MSG_STATUS;
  *p++ = (s.wifi ? 1 : 0) | (s.api ? 2 : 0);
  put32(p, s.uptime_s);
  put32(p, s.free_heap);
  *p++ = n;
  memcpy(p, s.build, n);
  return p + n - out;
}

size_t encode_query(const Query &q, uint8_t *out) {
  if (!query_ok(q))
    return 0;
  uint8_t *p = out;
  *p++ = MSG_QUERY;
  put32(p, q.id);
  *p++ = q.count;
  memcpy(p, q.lights, q.count);
  return p + q.count - out;
}

size_t encode_cancel(const Cancel &c, uint8_t *out) {
  if (c.count == 0 || c.count > QUERY_IDS_MAX)
    return 0;
  uint8_t *p = out;
  *p++ = MSG_CANCEL;
  *p++ = c.count;
  memcpy(p, c.lights, c.count);
  return p + c.count - out;
}

size_t encode_reply(const Reply &r, uint8_t *out) {
  if (r.len > REPLY_DATA_MAX)
    return 0;
  uint8_t *p = out;
  *p++ = MSG_REPLY;
  put16(p, r.light);
  *p++ = r.kind;
  *p++ = r.strong ? 1 : 0;
  *p++ = (uint8_t) r.rssi;
  *p++ = r.len;
  memcpy(p, r.data, r.len);
  return p + r.len - out;
}

size_t encode_lamp_set(const LampSet &l, uint8_t *out) {
  if (!lamp_ok(l))
    return 0;
  uint8_t *p = out;
  *p++ = MSG_LAMP_SET;
  put32(p, l.id);
  *p++ = l.light;
  *p++ = l.on ? 1 : 0;
  for (int16_t v : {l.brightness, l.red, l.green, l.blue, l.warm, l.cold})
    put16(p, (uint16_t) v);
  return p - out;
}

size_t encode_ack(const Ack &a, uint8_t *out) {
  if (!ack_ok(a))
    return 0;
  uint8_t *p = out;
  *p++ = MSG_ACK;
  put32(p, a.id);
  *p++ = a.code;
  *p++ = a.reason;
  return p - out;
}

Decode decode(const uint8_t *in, size_t len, Message &out) {
  if (len == 0)
    return Decode::BAD_LENGTH;
  const uint8_t *p = in + 1;
  const size_t n = len - 1;
  out.type = in[0];
  switch (in[0]) {
    case MSG_PING:
    case MSG_PONG:
      if (n != 4)
        return Decode::BAD_LENGTH;
      out.token = get32(p);
      return Decode::OK;
    case MSG_STATUS: {
      if (n < 10 || p[9] > BUILD_MAX || n != 10u + p[9])
        return Decode::BAD_LENGTH;
      const uint8_t flags = *p++;
      if (flags > 3)
        return Decode::BAD_VALUE;
      Status s;
      s.wifi = flags & 1;
      s.api = flags & 2;
      s.uptime_s = get32(p);
      s.free_heap = get32(p);
      const size_t b = *p++;
      for (size_t i = 0; i < b; i++) {
        if (p[i] < 0x20 || p[i] > 0x7e)
          return Decode::BAD_VALUE;  // printed in the log: plain ASCII only
        s.build[i] = (char) p[i];
      }
      out.status = s;
      return Decode::OK;
    }
    case MSG_QUERY: {
      if (n < 5 || p[4] > QUERY_IDS_MAX || n != 5u + p[4])
        return Decode::BAD_LENGTH;
      Query q;
      q.id = get32(p);
      q.count = *p++;
      memcpy(q.lights, p, q.count);
      out.query = q;
      return query_ok(q) ? Decode::OK : Decode::BAD_VALUE;
    }
    case MSG_CANCEL: {
      if (n < 1 || p[0] > QUERY_IDS_MAX || n != 1u + p[0])
        return Decode::BAD_LENGTH;
      out.cancel.count = *p++;
      memcpy(out.cancel.lights, p, out.cancel.count);
      return out.cancel.count > 0 ? Decode::OK : Decode::BAD_VALUE;
    }
    case MSG_REPLY: {
      if (n < 6 || p[5] > REPLY_DATA_MAX || n != 6u + p[5])
        return Decode::BAD_LENGTH;
      Reply r;
      r.light = get16(p);
      r.kind = *p++;
      const uint8_t strong = *p++;
      r.strong = strong == 1;
      r.rssi = (int8_t) *p++;
      r.len = *p++;
      memcpy(r.data, p, r.len);
      out.reply = r;
      return strong > 1 ? Decode::BAD_VALUE : Decode::OK;
    }
    case MSG_LAMP_SET: {
      if (n != LAMP_LEN)
        return Decode::BAD_LENGTH;
      LampSet l;
      l.id = get32(p);
      l.light = *p++;
      const uint8_t on = *p++;
      l.on = on == 1;
      for (int16_t *v : {&l.brightness, &l.red, &l.green, &l.blue, &l.warm, &l.cold})
        *v = (int16_t) get16(p);
      out.lamp = l;
      return on > 1 || !lamp_ok(l) ? Decode::BAD_VALUE : Decode::OK;
    }
    case MSG_ACK: {
      if (n != 6)
        return Decode::BAD_LENGTH;
      out.ack.id = get32(p);
      out.ack.code = *p++;
      out.ack.reason = *p++;
      return ack_ok(out.ack) ? Decode::OK : Decode::BAD_VALUE;
    }
    default:
      return Decode::UNKNOWN_TYPE;
  }
}

const char *ack_code_str(uint8_t code) {
  switch (code) {
    case ACK_ACCEPTED: return "accepted";
    case ACK_REFUSED: return "refused";
    case ACK_SENT: return "sent";
    default: return "unknown";
  }
}

const char *ack_reason_str(uint8_t reason) {
  switch (reason) {
    case REASON_NONE: return "";
    case REASON_INVALID: return "invalid value";
    case REASON_BUSY: return "secondary busy";
    case REASON_NO_FASTCON: return "secondary has no fastcon";
    case REASON_ID_REUSED: return "message ID reused";
    case REASON_NO_KEY: return "no_key: the secondary has no mesh key yet";
    default: return "unknown";
  }
}

}  // namespace bridge_link
}  // namespace esphome
