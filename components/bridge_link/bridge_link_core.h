// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#pragma once
// Bridge link protocol engine for both roles: connection slots, authentication deadline, heartbeat, message dispatch,
// lamp commands with retry and duplicate suppression. Pure C++ with the clock passed in; Bluetooth (Transport) and the
// firmware (LinkApp) are interfaces, so tests/bridge_link runs two of these against each other.
#include <bitset>
#include "bridge_link_proto.h"
#include "bridge_link_session.h"

namespace esphome {
namespace bridge_link {

static const uint32_t AUTH_TIMEOUT_MS = 5000;     // an unauthenticated peer is disconnected this long after its first bytes
// The primary first has to find the link service, which took longer than 5 s on real bridges and longer than 15 s on a
// weak connection. It gives up after this long itself.
static const uint32_t SETUP_TIMEOUT_MS = 30000;
// Secondary: a peer that sends nothing is disconnected this long after connecting. The margin is for the primary's
// clock, which starts later: its stack first asks for the other end's features. While both slots are taken, the newer
// peer has only the shorter time. So two silent strangers keep the primary out no longer than that, and one that comes
// after the primary does not cut its setup short.
static const uint32_t FIRST_BYTES_MS = SETUP_TIMEOUT_MS + 5000;
static const uint32_t FIRST_BYTES_FULL_MS = 16000;
static const uint32_t PING_INTERVAL_MS = 10000;
static const uint32_t SILENCE_MS = 35000;         // nothing authentic heard for this long: link down
static const uint32_t STATUS_INTERVAL_MS = 30000;
// Frames carry no time, and one that was held up on the way is still authentic. A PONG repeats the token of our own
// PING, so whatever comes after it was sent after that PING. A lamp command is only done with such a proof at most this
// old (a PING goes out every 10 s), and a link without one for PROOF_MAX_MS ends.
static const uint32_t COMMAND_FRESH_MS = 12000;
static const uint32_t PROOF_MAX_MS = SILENCE_MS + PING_INTERVAL_MS;
static const uint32_t PROOF_ASK_MS = 1000;  // between the extra PINGs that late commands cause
static const uint32_t TX_STALL_MS = 5000;         // the stack never confirmed a fragment
static const uint32_t CLOSE_RETRY_MS = 5000;
static const uint8_t CLOSE_RETRIES_MAX = 3;       // then the connection counts as gone, 20 s after the first try
static const uint8_t REFUSALS_MAX = 10;           // refused frames with no valid message in between: session dropped
static const uint32_t COMMAND_RETRY_MS = 2000;    // lamp command without an answer: sent again, same message ID
static const uint32_t COMMAND_DEADLINE_MS = 10000;
static const uint32_t SENT_WAIT_MS = 15000;       // accepted, but no "sent" yet
static const uint32_t REPLY_WINDOW_MS = 35000;    // replies of a queried light are forwarded for this long
static const uint32_t REPLY_REPEAT_MS = 2000;     // a lamp repeats a reply ~17 times: the same one again is skipped

// The Bluetooth side. A slot is one connection.
class Transport {
 public:
  virtual ~Transport() = default;
  // One write / notification. True: on_chunk_sent() follows. False: not taken, tried again on the next loop.
  virtual bool send_chunk(uint8_t slot, const uint8_t *data, size_t len) = 0;
  virtual void disconnect(uint8_t slot) = 0;  // on_disconnected() follows
  // It did not follow, not even after CLOSE_RETRIES_MAX more tries: the slot is free again from here on.
  virtual void forget(uint8_t slot) {}
};

// The firmware side.
class LinkApp {
 public:
  virtual ~LinkApp() = default;
  virtual void on_link(bool up, const char *reason) = 0;
  virtual void on_status(const Status &status) = 0;
  virtual void on_refused(const char *reason) = 0;  // a frame or message was dropped (counted)
  // Secondary.
  virtual uint8_t do_query(const Query &query) = 0;     // AckReason; REASON_NONE = the query is on its way
  virtual uint8_t do_lamp_set(const LampSet &lamp) = 0;  // AckReason; REASON_NONE = queued
  virtual void do_cancel(const Cancel &cancel) {}  // the primary commands these lights itself now
  virtual bool lamp_aired(uint8_t light, uint32_t since) = 0;  // a command for the light went on air since then
  // Primary. result: accepted, sent, refused, no_answer, replaced, not_confirmed.
  virtual void on_lamp_result(const LampSet &lamp, const char *result, const char *reason) = 0;
  virtual void on_query_result(uint32_t id, const char *result, const char *reason) = 0;
  virtual void on_reply(const Reply &reply) = 0;
};

class LinkCore {
 public:
  static const uint8_t SLOTS = 2;  // secondary: one more than the primary needs, so one stranger can't hold them all
  static const uint8_t PENDING_MAX = 8;
  static const uint8_t DONE_MAX = 16;

  // first_id: a random number, so message IDs of a restarted primary don't repeat the ones the secondary remembers.
  void setup(Role role, const uint8_t link_key[KEY_LEN], Crypto *crypto, Transport *transport, LinkApp *app,
             uint32_t first_id);

  // Transport events. The primary uses slot 0 and calls on_connected() once the characteristics are ready.
  void on_connected(uint8_t slot, uint32_t now);
  void on_disconnected(uint8_t slot);
  void on_chunk(uint8_t slot, const uint8_t *data, size_t len, uint32_t now);
  void on_chunk_sent(uint8_t slot, bool ok, uint32_t now);
  void loop(uint32_t now);
  void close_link(const char *reason, uint32_t now);  // drops every connection

  bool linked() const { return this->link_slot_ >= 0; }
  int link_slot() const { return this->link_slot_; }
  uint8_t free_slots() const;
  bool heard() const { return this->heard_; }
  uint32_t last_heard() const { return this->last_heard_; }  // valid when heard()
  uint32_t sent() const { return this->sent_; }
  uint32_t received() const { return this->received_; }
  uint32_t refused() const { return this->refused_; }
  uint32_t duplicates() const { return this->duplicates_; }

  // Sent when linked, when wifi or api change, and every 30 s.
  void set_status(const Status &s) {
    if ((s.wifi != this->own_status_.wifi || s.api != this->own_status_.api) && this->linked())
      this->peers_[this->link_slot_].status_due = true;
    this->own_status_ = s;
  }

  // Primary. Return nullptr when the request went out, else why not. `id` gets the message ID.
  const char *query(const uint8_t *lights, uint8_t count, uint32_t now, uint32_t *id = nullptr);
  const char *lamp_set(LampSet lamp, uint32_t now, uint32_t *id = nullptr);
  // Primary: it commanded this light itself (0 = a stored group or the whole mesh: the commands waiting here stay). A
  // command for it that still waits here is given up, and the secondary is told to drop what it has queued or is
  // asking, if it was given anything for the light.
  void cancel(uint8_t light, uint32_t now);
  // Primary: a lamp command has no final result yet.
  bool commands_open() const {
    for (const auto &p : this->pending_)
      if (p.used)
        return true;
    return false;
  }
  // Primary: this light's commands may go either way, so the secondary hears of every command given here, also if it was
  // given nothing since this bridge started. It then sends the power command with its next "on" (cancel).
  void watch(uint8_t light) { this->watched_.set(light); }
  // Secondary: a lamp's reply was heard. Forwarded only for lights the primary asked about.
  void reply_heard(const Reply &reply, uint32_t now);

 protected:
  static const uint8_t TX_MAX = 6;
  struct Peer {
    bool used{false}, closing{false}, in_flight{false};
    Session session;
    Reassembler rx;
    Frame tx[TX_MAX];
    Cancel tx_cancel[TX_MAX];  // primary: the cancel in that frame, to send it again when the link ends first
    uint8_t tx_head{0}, tx_count{0}, tx_chunk{0}, refusals{0}, close_retries{0};
    uint32_t since{0}, last_rx{0}, last_ping{0}, last_status{0}, chunk_at{0}, close_at{0};
    uint32_t proven_at{0};  // what the peer sends now was sent after this moment (our clock)
    bool status_due{false};
    bool heard{false};  // it has sent something on this connection
    uint32_t order{0};  // of connecting, unlike `since`, which starts again at the first bytes
  };
  struct Pending {  // primary: a lamp command the secondary has not finished
    bool used{false}, accepted{false}, waiting{false};  // waiting: not handed to the link yet
    LampSet lamp;
    uint32_t created{0}, tried{0}, accepted_at{0};
  };
  struct Done {  // secondary: a lamp command already handled; kept across sessions
    bool used{false};
    LampSet lamp;
    uint8_t code{0}, reason{0};
    uint32_t at{0}, order{0};  // order: of arrival. IDs start at random when the primary restarts
  };
  struct Asked {  // secondary: a light the primary queried
    bool used{false}, replied{false};
    uint8_t light{0};
    uint32_t until{0}, last_at{0};
    Reply last;
  };

  void handle_frame_(uint8_t slot, const Frame &f, uint32_t now);
  void handle_message_(uint8_t slot, uint32_t now);
  void handle_lamp_set_(uint8_t slot, const LampSet &lamp, uint32_t now);
  void handle_ack_(const Ack &ack, uint32_t now);
  void refuse_(uint8_t slot, const char *reason, uint32_t now);
  void drop_(uint8_t slot, const char *reason, uint32_t now);
  Frame *tx_slot_(Peer &p);
  bool send_(uint8_t slot, const uint8_t *plain, size_t len);
  bool send_ack_(uint8_t slot, uint32_t id, uint8_t code, uint8_t reason);
  void pump_(uint8_t slot, uint32_t now);
  uint32_t auth_limit_(uint8_t slot) const;
  void peer_loop_(uint8_t slot, uint32_t now);
  void pending_loop_(uint32_t now);
  void done_loop_(uint32_t now);
  bool offer_(const LampSet &lamp);
  void clear_tx_(Peer &p);
  bool send_cancels_();  // false: the link can't take them now, and nothing newer may overtake them

  Role role_{Role::SECONDARY};
  uint8_t key_[KEY_LEN]{};
  Crypto *crypto_{nullptr};
  Transport *transport_{nullptr};
  LinkApp *app_{nullptr};
  Peer peers_[SLOTS];
  int link_slot_{-1};
  uint32_t connects_{0};
  uint32_t next_id_{1};
  bool heard_{false};
  uint32_t last_heard_{0}, sent_{0}, received_{0}, refused_{0}, duplicates_{0};
  Status own_status_{};
  Pending pending_[PENDING_MAX];
  std::bitset<256> given_;   // primary: lights the secondary was given a query or a command for since the last cancel
  std::bitset<256> watched_;
  std::bitset<256> cancel_;  // primary: lights to cancel at the secondary, not sent yet
  bool query_open_{false};
  uint32_t query_id_{0}, query_at_{0};
  Done done_[DONE_MAX];
  uint8_t done_next_{0};
  uint32_t done_order_{0};
  Asked asked_[QUERY_IDS_MAX];
};

// Primary: when to try the next connection. 5 s, doubling to 60 s; a link that held LINK_GOOD_MS starts over at 5 s.
// While no connection comes about at all, at most 20 s: on a weak connection an attempt often ends that way, and it
// takes only 6 s, in which lamps still come first.
class Backoff {
 public:
  static const uint32_t FIRST_MS = 5000, LAST_MS = 60000, UNOPENED_LAST_MS = 20000, LINK_GOOD_MS = 30000;
  void failed(uint32_t now, uint32_t last = LAST_MS) {
    if (this->delay_ > last)
      this->delay_ = last;
    this->at_ = now + this->delay_;
    this->delay_ = this->delay_ * 2 > last ? last : this->delay_ * 2;
  }
  void unopened(uint32_t now) { this->failed(now, UNOPENED_LAST_MS); }
  void link_ended(uint32_t held_ms, uint32_t now) {
    if (held_ms >= LINK_GOOD_MS)
      this->delay_ = FIRST_MS;
    this->failed(now);
  }
  // An attempt given up for something more important (a MELK lamp, a scan): same delay again, not a longer one.
  void yielded(uint32_t now) { this->at_ = now + FIRST_MS; }
  void start(uint32_t now) { this->at_ = now; }
  bool due(uint32_t now) const { return static_cast<int32_t>(now - this->at_) >= 0; }

 protected:
  uint32_t delay_{FIRST_MS}, at_{0};
};

}  // namespace bridge_link
}  // namespace esphome
