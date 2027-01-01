// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#include "bridge_link_core.h"

namespace esphome {
namespace bridge_link {

void LinkCore::setup(Role role, const uint8_t link_key[KEY_LEN], Crypto *crypto, Transport *transport, LinkApp *app,
                     uint32_t first_id) {
  this->role_ = role;
  memcpy(this->key_, link_key, KEY_LEN);
  this->crypto_ = crypto;
  this->transport_ = transport;
  this->app_ = app;
  this->next_id_ = first_id;
}

uint8_t LinkCore::free_slots() const {
  uint8_t n = 0;
  for (const auto &p : this->peers_)
    n += !p.used;
  return n;
}

void LinkCore::on_connected(uint8_t slot, uint32_t now) {
  if (slot >= SLOTS)
    return;
  Peer &p = this->peers_[slot];
  p.used = true;
  p.closing = p.in_flight = p.status_due = p.heard = false;
  p.rx.reset();
  p.tx_head = p.tx_count = p.tx_chunk = p.refusals = 0;
  p.since = p.last_rx = now;
  p.order = ++this->connects_;
  Frame hello;
  if (!p.session.begin(this->role_, this->key_, this->crypto_, &hello)) {
    this->drop_(slot, "no random numbers", now);
    return;
  }
  if (this->role_ == Role::PRIMARY) {
    *this->tx_slot_(p) = hello;
    this->pump_(slot, now);
  }
}

void LinkCore::on_disconnected(uint8_t slot) {
  if (slot >= SLOTS || !this->peers_[slot].used)
    return;
  Peer &p = this->peers_[slot];
  p.used = false;
  p.session.close();
  this->clear_tx_(p);
  if (this->link_slot_ == slot) {
    this->link_slot_ = -1;
    this->app_->on_link(false, "disconnected");
  }
}

void LinkCore::drop_(uint8_t slot, const char *reason, uint32_t now) {
  Peer &p = this->peers_[slot];
  if (!p.used || p.closing)
    return;
  p.closing = true;
  p.close_at = now;
  p.close_retries = 0;
  p.session.close();
  this->clear_tx_(p);
  if (this->link_slot_ == slot) {
    this->link_slot_ = -1;
    this->app_->on_link(false, reason);
  }
  this->transport_->disconnect(slot);
}

void LinkCore::close_link(const char *reason, uint32_t now) {
  for (uint8_t i = 0; i < SLOTS; i++)
    this->drop_(i, reason, now);
}

void LinkCore::refuse_(uint8_t slot, const char *reason, uint32_t now) {
  this->refused_++;
  this->app_->on_refused(reason);
  Peer &p = this->peers_[slot];
  // Before authentication one wrong frame ends it. After it, a few are tolerated (each one is dropped).
  if (!p.session.is_open() || ++p.refusals >= REFUSALS_MAX)
    this->drop_(slot, reason, now);
}

void LinkCore::on_chunk(uint8_t slot, const uint8_t *data, size_t len, uint32_t now) {
  if (slot >= SLOTS || !this->peers_[slot].used || this->peers_[slot].closing)
    return;
  Peer &p = this->peers_[slot];
  if (!p.heard) {
    p.heard = true;
    if (this->role_ == Role::SECONDARY)
      p.since = now;  // the time to authenticate starts here
  }
  switch (p.rx.add(data, len)) {
    case Reassembler::MORE:
      // A handshake frame fits one fragment, so an unauthenticated peer never gets to fill the buffer.
      if (!p.session.is_open())
        this->refuse_(slot, "not authenticated", now);
      return;
    case Reassembler::BAD:
      this->refuse_(slot, "bad fragment", now);
      return;
    case Reassembler::COMPLETE:
      this->handle_frame_(slot, p.rx.frame(), now);
      return;
  }
}

void LinkCore::handle_frame_(uint8_t slot, const Frame &f, uint32_t now) {
  Peer &p = this->peers_[slot];
  Frame reply;
  switch (p.session.receive(f, reply)) {
    case Session::Result::REFUSED:
      this->refuse_(slot, p.session.refusal(), now);
      return;
    case Session::Result::REPLY:
    case Session::Result::OPENED: {
      if (reply.len > 0)
        *this->tx_slot_(p) = reply;  // the queue is empty during a handshake
      if (p.session.is_open()) {
        this->link_slot_ = slot;
        p.last_rx = p.last_status = now;
        // The handshake answers our random numbers, which are sent no earlier than this.
        p.proven_at = p.last_ping = p.since;
        p.status_due = true;
        this->heard_ = true;
        this->last_heard_ = now;
        for (uint8_t i = 0; i < SLOTS; i++)
          if (i != slot)
            this->drop_(i, "another peer authenticated", now);
        this->app_->on_link(true, "");
      }
      this->pump_(slot, now);
      return;
    }
    case Session::Result::MESSAGE:
      this->handle_message_(slot, now);
      return;
  }
}

void LinkCore::handle_message_(uint8_t slot, uint32_t now) {
  Peer &p = this->peers_[slot];
  // The frame is authentic, so the peer is alive whatever the message says.
  p.last_rx = this->last_heard_ = now;
  Message m;
  const Decode d = decode(p.session.plain(), p.session.plain_len(), m);
  if (d == Decode::UNKNOWN_TYPE)
    return this->refuse_(slot, "unknown message type", now);
  if (d == Decode::BAD_LENGTH)
    return this->refuse_(slot, "bad message length", now);
  const bool primary = this->role_ == Role::PRIMARY;
  const bool for_secondary = m.type == MSG_QUERY || m.type == MSG_LAMP_SET || m.type == MSG_CANCEL;
  const bool for_primary = m.type == MSG_REPLY || m.type == MSG_ACK;
  if ((for_secondary && primary) || (for_primary && !primary))
    return this->refuse_(slot, "message not for this role", now);
  if (d == Decode::BAD_VALUE) {
    this->refuse_(slot, "value out of range", now);
    if (m.type == MSG_LAMP_SET)
      this->send_ack_(slot, m.lamp.id, ACK_REFUSED, REASON_INVALID);
    else if (m.type == MSG_QUERY)
      this->send_ack_(slot, m.query.id, ACK_REFUSED, REASON_INVALID);
    this->pump_(slot, now);
    return;
  }
  this->received_++;
  p.refusals = 0;  // only a run of bad frames ends a session, not one now and then over weeks
  switch (m.type) {
    case MSG_PING: {
      uint8_t out[PLAIN_MAX];
      this->send_(slot, out, encode_ping(MSG_PONG, m.token, out));
      break;
    }
    case MSG_PONG:
      if (now - m.token < now - p.proven_at)  // newer than the last one, and not in the future
        p.proven_at = m.token;
      break;
    case MSG_STATUS:
      this->app_->on_status(m.status);
      break;
    case MSG_QUERY: {
      const uint8_t why = this->app_->do_query(m.query);
      if (why == REASON_NONE)
        for (uint8_t i = 0; i < m.query.count; i++) {
          Asked *a = nullptr;
          for (auto &x : this->asked_)
            if (x.used && x.light == m.query.lights[i])
              a = &x;
          for (auto &x : this->asked_)
            if (a == nullptr && (!x.used || static_cast<int32_t>(now - x.until) >= 0))
              a = &x;
          if (a == nullptr) {  // all in use: the one that ends first
            a = &this->asked_[0];
            for (auto &x : this->asked_)
              if (static_cast<int32_t>(x.until - a->until) < 0)
                a = &x;
          }
          a->used = true;
          a->replied = false;
          a->light = m.query.lights[i];
          a->until = now + REPLY_WINDOW_MS;
        }
      this->send_ack_(slot, m.query.id, why == REASON_NONE ? ACK_ACCEPTED : ACK_REFUSED, why);
      break;
    }
    case MSG_LAMP_SET:
      this->handle_lamp_set_(slot, m.lamp, now);
      break;
    case MSG_CANCEL:
      for (uint8_t i = 0; i < m.cancel.count; i++)
        for (auto &a : this->asked_)
          if (m.cancel.lights[i] == 0 || a.light == m.cancel.lights[i])
            a.used = false;
      this->app_->do_cancel(m.cancel);
      break;
    case MSG_REPLY:
      this->app_->on_reply(m.reply);
      break;
    case MSG_ACK:
      this->handle_ack_(m.ack, now);
      break;
  }
  if (this->peers_[slot].used && !this->peers_[slot].closing)
    this->pump_(slot, now);
}

void LinkCore::handle_lamp_set_(uint8_t slot, const LampSet &lamp, uint32_t now) {
  for (auto &d : this->done_)
    if (d.used && d.lamp.id == lamp.id) {
      this->duplicates_++;
      if (!d.lamp.same_command(lamp))
        this->send_ack_(slot, lamp.id, ACK_REFUSED, REASON_ID_REUSED);
      else
        this->send_ack_(slot, lamp.id, d.code, d.reason);  // the earlier answer again; nothing goes to the lamp
      return;
    }
  Peer &p = this->peers_[slot];
  if (elapsed(now, p.proven_at) > COMMAND_FRESH_MS) {
    // It may have been held up on the way. No answer: a primary that still wants it sends it again within 2 s, and by
    // then the PONG is here.
    this->refused_++;
    this->app_->on_refused("lamp command may be old");
    uint8_t out[PLAIN_MAX];
    if (elapsed(now, p.last_ping) >= PROOF_ASK_MS && this->send_(slot, out, encode_ping(MSG_PING, now, out)))
      p.last_ping = now;
    return;
  }
  Done &d = this->done_[this->done_next_];
  this->done_next_ = (this->done_next_ + 1) % DONE_MAX;
  d.used = true;
  d.lamp = lamp;
  d.at = now;
  d.order = this->done_order_++;
  d.reason = this->app_->do_lamp_set(lamp);
  d.code = d.reason == REASON_NONE ? ACK_ACCEPTED : ACK_REFUSED;
  this->send_ack_(slot, lamp.id, d.code, d.reason);
}

void LinkCore::done_loop_(uint32_t now) {
  if (!this->linked())
    return;
  for (auto &d : this->done_) {
    if (!d.used || d.code != ACK_ACCEPTED || elapsed(now, d.at) > SENT_WAIT_MS)
      continue;
    // A newer command for the light took over: what goes on air now is that one.
    bool newer = false;
    for (const auto &o : this->done_)
      newer |= &o != &d && o.used && o.code != ACK_REFUSED && o.lamp.light == d.lamp.light &&
               static_cast<int32_t>(o.order - d.order) > 0;
    if (!newer && this->app_->lamp_aired(d.lamp.light, d.at) &&
        this->send_ack_(this->link_slot_, d.lamp.id, ACK_SENT, REASON_NONE))
      d.code = ACK_SENT;
  }
}

void LinkCore::handle_ack_(const Ack &ack, uint32_t now) {
  const char *code = ack_code_str(ack.code), *reason = ack_reason_str(ack.reason);
  if (this->query_open_ && ack.id == this->query_id_) {
    this->query_open_ = false;
    this->app_->on_query_result(ack.id, code, reason);
    return;
  }
  for (auto &p : this->pending_) {
    if (!p.used || p.lamp.id != ack.id)
      continue;
    if (ack.code == ACK_ACCEPTED) {
      if (p.accepted)
        return;  // the answer to a repeat
      p.accepted = true;
      p.accepted_at = now;
    } else {
      p.used = false;
    }
    const LampSet lamp = p.lamp;
    this->app_->on_lamp_result(lamp, code, reason);
    return;
  }
}

const char *LinkCore::query(const uint8_t *lights, uint8_t count, uint32_t now, uint32_t *id) {
  if (this->role_ != Role::PRIMARY)
    return "only the primary sends queries";
  if (count == 0 || count > QUERY_IDS_MAX)
    return "1 to 8 light IDs are needed";
  if (!this->linked())
    return "not linked";
  if (this->query_open_)
    return "the last query is still waiting for its answer";
  if (!this->send_cancels_())
    return "the link is busy";
  Query q;
  q.id = this->next_id_;
  q.count = count;
  memcpy(q.lights, lights, count);
  uint8_t out[PLAIN_MAX];
  const size_t n = encode_query(q, out);
  if (n == 0)
    return "light IDs must be 1 to 255";
  if (!this->send_(this->link_slot_, out, n))
    return "the link is busy";
  this->next_id_++;
  for (uint8_t i = 0; i < count; i++)
    this->given_.set(lights[i]);
  this->query_open_ = true;
  this->query_id_ = q.id;
  this->query_at_ = now;
  if (id != nullptr)
    *id = q.id;
  this->pump_(this->link_slot_, now);
  return nullptr;
}

bool LinkCore::offer_(const LampSet &lamp) {
  uint8_t out[PLAIN_MAX];
  const size_t n = encode_lamp_set(lamp, out);
  if (n == 0 || !this->linked() || !this->send_cancels_() || !this->send_(this->link_slot_, out, n))
    return false;
  this->given_.set(lamp.light);
  return true;
}

void LinkCore::cancel(uint8_t light, uint32_t now) {
  if (this->role_ != Role::PRIMARY)
    return;
  if (light == 0) {
    if (this->given_.any() || this->watched_.any())
      this->cancel_.set(0);
  } else if (this->given_[light] || this->watched_[light]) {
    this->cancel_.set(light);
  }
  for (auto &p : this->pending_) {
    if (!p.used || p.lamp.light != light)
      continue;
    p.used = false;
    const LampSet lamp = p.lamp;
    this->app_->on_lamp_result(lamp, "replaced", "a newer command for this light");
  }
}

// Frames that were not sent completely are lost with the connection. A lost cancel is sent again on the next one;
// whatever was queued behind it is lost too, so it can't undo anything newer.
void LinkCore::clear_tx_(Peer &p) {
  for (uint8_t i = 0; i < p.tx_count; i++) {
    const Cancel &c = p.tx_cancel[(p.tx_head + i) % TX_MAX];
    for (uint8_t k = 0; k < c.count; k++) {
      this->cancel_.set(c.lights[k]);
      if (c.lights[k] != 0)
        this->given_.set(c.lights[k]);
    }
  }
  p.tx_count = 0;
}

bool LinkCore::send_cancels_() {
  while (this->cancel_.any()) {
    if (!this->linked())
      return false;
    Cancel c;
    // 0 (a stored group or the whole mesh) does not stand for the lights commanded by ID: the secondary still sends
    // what is waiting for it then, so those are named as well.
    for (size_t id = 0; id < 256 && c.count < QUERY_IDS_MAX; id++)
      if (this->cancel_[id])
        c.lights[c.count++] = id;
    uint8_t out[PLAIN_MAX];
    if (!this->send_(this->link_slot_, out, encode_cancel(c, out)))
      return false;
    Peer &p = this->peers_[this->link_slot_];
    p.tx_cancel[(p.tx_head + p.tx_count - 1) % TX_MAX] = c;
    for (uint8_t i = 0; i < c.count; i++) {
      this->cancel_.reset(c.lights[i]);
      this->given_.reset(c.lights[i]);
    }
  }
  return true;
}

const char *LinkCore::lamp_set(LampSet lamp, uint32_t now, uint32_t *id) {
  if (this->role_ != Role::PRIMARY)
    return "only the primary sends lamp commands";
  lamp.id = this->next_id_;
  uint8_t out[PLAIN_MAX];
  if (encode_lamp_set(lamp, out) == 0)
    return "value out of range";
  if (!this->linked())
    return "not linked";
  // The newest command for a light wins. The older one is forgotten here first, so a retry of it can't undo this one.
  Pending *slot = nullptr, *old = nullptr;
  for (auto &p : this->pending_) {
    if (p.used && p.lamp.light == lamp.light)
      old = &p;
    if (!p.used)
      slot = &p;
  }
  if (old != nullptr)
    slot = old;
  if (slot == nullptr)
    return "too many lamp commands are waiting";
  this->next_id_++;
  const bool replaced = old != nullptr;
  const LampSet before = slot->lamp;
  slot->used = true;
  slot->accepted = false;
  slot->lamp = lamp;
  slot->created = slot->tried = now;
  slot->waiting = !this->offer_(lamp);
  if (id != nullptr)
    *id = lamp.id;
  this->pump_(this->link_slot_, now);
  if (replaced)
    this->app_->on_lamp_result(before, "replaced", "a newer command for this light");
  return nullptr;
}

void LinkCore::pending_loop_(uint32_t now) {
  this->send_cancels_();
  if (this->query_open_ && elapsed(now, this->query_at_) >= COMMAND_DEADLINE_MS) {
    this->query_open_ = false;
    this->app_->on_query_result(this->query_id_, "no_answer", "");
  }
  for (auto &p : this->pending_) {
    if (!p.used)
      continue;
    if (p.accepted) {
      if (elapsed(now, p.accepted_at) >= SENT_WAIT_MS) {
        p.used = false;
        const LampSet lamp = p.lamp;
        this->app_->on_lamp_result(lamp, "not_confirmed", "accepted, but the secondary did not report it as sent");
      }
      continue;
    }
    if (elapsed(now, p.created) >= COMMAND_DEADLINE_MS) {
      p.used = false;
      const LampSet lamp = p.lamp;
      this->app_->on_lamp_result(lamp, "no_answer", "");
      continue;
    }
    if (this->linked() && (p.waiting || elapsed(now, p.tried) >= COMMAND_RETRY_MS) && this->offer_(p.lamp)) {
      p.waiting = false;
      p.tried = now;
    }
  }
}

void LinkCore::reply_heard(const Reply &reply, uint32_t now) {
  if (this->role_ != Role::SECONDARY || !this->linked())
    return;
  for (auto &a : this->asked_) {
    if (!a.used || a.light != reply.light || static_cast<int32_t>(now - a.until) >= 0)
      continue;
    const bool same = a.replied && a.last.kind == reply.kind && a.last.strong == reply.strong &&
                      a.last.len == reply.len && memcmp(a.last.data, reply.data, reply.len) == 0;
    if (same && elapsed(now, a.last_at) < REPLY_REPEAT_MS)
      return;
    uint8_t out[PLAIN_MAX];
    const size_t n = encode_reply(reply, out);
    if (n == 0 || !this->send_(this->link_slot_, out, n))
      return;  // the lamp repeats it
    a.replied = true;
    a.last = reply;
    a.last_at = now;
    this->pump_(this->link_slot_, now);
    return;
  }
}

Frame *LinkCore::tx_slot_(Peer &p) {
  if (p.tx_count >= TX_MAX)
    return nullptr;
  const uint8_t at = (p.tx_head + p.tx_count) % TX_MAX;
  Frame *f = &p.tx[at];
  p.tx_cancel[at] = Cancel{};
  p.tx_count++;
  return f;
}

bool LinkCore::send_(uint8_t slot, const uint8_t *plain, size_t len) {
  Peer &p = this->peers_[slot];
  if (!p.used || p.closing || len == 0)
    return false;
  Frame *f = this->tx_slot_(p);  // frames go out in the order of their counters
  if (f == nullptr)
    return false;
  if (!p.session.seal(plain, len, *f)) {
    p.tx_count--;
    return false;
  }
  this->sent_++;
  return true;
}

bool LinkCore::send_ack_(uint8_t slot, uint32_t id, uint8_t code, uint8_t reason) {
  Ack a;
  a.id = id;
  a.code = code;
  a.reason = reason;
  uint8_t out[PLAIN_MAX];
  return this->send_(slot, out, encode_ack(a, out));
}

void LinkCore::pump_(uint8_t slot, uint32_t now) {
  Peer &p = this->peers_[slot];
  if (!p.used || p.closing || p.in_flight || p.tx_count == 0)
    return;
  uint8_t out[CHUNK_MAX];
  const size_t n = fragment(p.tx[p.tx_head], p.tx_chunk, out);
  // Set first: a transport may confirm from inside send_chunk().
  p.in_flight = true;
  p.chunk_at = now;
  if (!this->transport_->send_chunk(slot, out, n))
    p.in_flight = false;
}

void LinkCore::on_chunk_sent(uint8_t slot, bool ok, uint32_t now) {
  if (slot >= SLOTS)
    return;
  Peer &p = this->peers_[slot];
  if (!p.used || p.closing || !p.in_flight)
    return;
  p.in_flight = false;
  if (!ok) {
    this->drop_(slot, "sending failed", now);
    return;
  }
  p.tx_chunk++;
  if ((size_t) p.tx_chunk * CHUNK_PAYLOAD >= p.tx[p.tx_head].len) {
    p.tx_chunk = 0;
    p.tx_head = (p.tx_head + 1) % TX_MAX;
    p.tx_count--;
  }
  this->pump_(slot, now);
}

uint32_t LinkCore::auth_limit_(uint8_t slot) const {
  if (this->role_ != Role::SECONDARY || this->peers_[slot].heard)
    return AUTH_TIMEOUT_MS;
  // Less time for one that came after another peer. Not if that one is closing: its slot is about to be free.
  for (const Peer &other : this->peers_)
    if (other.used && !other.closing && other.order < this->peers_[slot].order)
      return FIRST_BYTES_FULL_MS;
  return FIRST_BYTES_MS;
}

void LinkCore::peer_loop_(uint8_t slot, uint32_t now) {
  Peer &p = this->peers_[slot];
  if (!p.used)
    return;
  if (p.closing) {
    if (elapsed(now, p.close_at) >= CLOSE_RETRY_MS) {
      if (p.close_retries >= CLOSE_RETRIES_MAX) {
        this->transport_->forget(slot);
        this->on_disconnected(slot);
        return;
      }
      p.close_retries++;
      p.close_at = now;
      this->transport_->disconnect(slot);
    }
    return;
  }
  if (!p.session.is_open()) {
    if (elapsed(now, p.since) >= this->auth_limit_(slot)) {
      this->refused_++;
      this->app_->on_refused("no authentication in time");
      this->drop_(slot, "no authentication in time", now);
      return;
    }
  } else {
    if (elapsed(now, p.last_rx) >= SILENCE_MS)
      return this->drop_(slot, "nothing heard for 35 s", now);
    if (elapsed(now, p.proven_at) >= PROOF_MAX_MS)
      return this->drop_(slot, "only old messages heard for 45 s", now);
    uint8_t out[PLAIN_MAX];
    if (elapsed(now, p.last_ping) >= PING_INTERVAL_MS && this->send_(slot, out, encode_ping(MSG_PING, now, out)))
      p.last_ping = now;
    if ((p.status_due || elapsed(now, p.last_status) >= STATUS_INTERVAL_MS) &&
        this->send_(slot, out, encode_status(this->own_status_, out))) {
      p.status_due = false;
      p.last_status = now;
    }
  }
  if (p.in_flight && elapsed(now, p.chunk_at) >= TX_STALL_MS)
    return this->drop_(slot, "sending stalled", now);
  this->pump_(slot, now);
}

void LinkCore::loop(uint32_t now) {
  if (this->role_ == Role::PRIMARY)
    this->pending_loop_(now);
  else
    this->done_loop_(now);
  for (uint8_t i = 0; i < SLOTS; i++)
    this->peer_loop_(i, now);
}

}  // namespace bridge_link
}  // namespace esphome
