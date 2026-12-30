// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Query retries. A lamp often misses a single status query (bench, one lamp: answered in 42% of 10 s listen
// windows), but when it hears one it repeats its reply many times. So while a listen runs, each query is sent
// again (query_retries, default 2) under the key it was first sent with, rebuilt for the lights that have not
// answered yet, until each has answered with a matching reply kind. A retry is due query_retry_interval (default
// 1.5 s) after the previous frame of that query first went on air, and is held while that frame still has copies
// queued. Retries use their own scheduler targets, which the scheduler sends only when no other target has
// packets, and never count toward max_queue_size, so they never cost a light command a submission. They end with
// the listen (time up, stop, a new pairing or listen session). timer_query is not retried: its frame carries the
// local time, which would be stale.
#include <algorithm>
#include <cstring>

#include "fastcon_controller.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.retry";

static uint16_t kind_bit_(uint8_t kind) { return kind < 16 ? static_cast<uint16_t>(1u << kind) : 0; }

void FastconController::query_retry_add_(QueryRetry entry) {
  if (this->query_retries_ == 0)
    return;  // retries off: the query goes out once, as before
  // The same query asked again replaces its older entry (and the retry still queued for it).
  for (auto it = this->query_retry_list_.begin(); it != this->query_retry_list_.end(); ++it) {
    const bool same = it->sdk == entry.sdk && it->kvno == entry.kvno && it->key == entry.key &&
                      it->forward == entry.forward &&
                      (entry.sdk ? (strcmp(it->inner.name, entry.inner.name) == 0 && it->inner.bytes == entry.inner.bytes &&
                                    it->inner.high_addr == entry.inner.high_addr)
                                 : (it->kind == entry.kind && it->frame_ids == entry.frame_ids));
    if (same) {
      const uint32_t target = this->query_retry_target_(*it);
      this->query_retry_list_.erase(it);
      this->queue_.remove_targets([target](uint32_t t) { return t == target; });
      break;
    }
  }
  while (this->query_retry_list_.size() >= QUERY_RETRY_ENTRIES_MAX)
    this->query_retry_list_.pop_front();
  entry.serial = ++this->query_retry_serial_;
  entry.left = this->query_retries_;
  entry.aired = false;  // the clock starts when the original first goes on air (query_retry_on_air_)
  this->query_retry_list_.push_back(std::move(entry));
}

void FastconController::query_retry_note_state_(const std::vector<uint8_t> &ids, int32_t kind,
                                                const std::array<uint8_t, 4> &key, const std::vector<uint8_t> &frame) {
  QueryRetry e;
  e.last_frame = frame;
  e.key = key;
  e.kvno = this->kvno_of_key_(key);
  e.forward = !this->forward_off_;
  e.routine = this->delivery_query_target_ == TARGET_ASK;
  e.kind = kind;
  e.frame_ids = ids;
  // A status query is answered with a state reply (kind 0, or 11), or with the kind that was asked.
  e.reply_kinds = kind_bit_(0) | kind_bit_(11) | ((kind >= 0 && kind < 16) ? kind_bit_(kind) : 0);
  if (ids.empty()) {
    // "All lamps": done once every listed lamp on this key has answered; with none listed, never done early.
    for (const auto &lamp : this->lamps_)
      if (this->light_kvno(lamp.id) == e.kvno)
        e.waiting.push_back(lamp.id);
    e.open_ended = e.waiting.empty();
  } else {
    for (uint8_t id : ids)
      if (static_cast<unsigned>(id - ids[0]) < 13 * 8)
        e.waiting.push_back(id);
  }
  this->query_retry_add_(std::move(e));
}

void FastconController::query_retry_note_sdk_(const cmd::Inner &inner, const std::array<uint8_t, 4> &key,
                                              const std::vector<uint8_t> &frame) {
  const std::string name = inner.name;
  if (name == "timer_query")
    return;  // its frame carries the local time: a retry would send a stale one
  QueryRetry e;
  e.last_frame = frame;
  e.sdk = true;
  e.forward = !this->forward_off_;
  e.inner = inner;
  e.key = key;
  e.kvno = this->kvno_of_key_(key);
  // Reply kinds as decoded by handle_reply_ (fastcon_commands.h).
  if (name == "alexa_query")
    e.reply_kinds = kind_bit_(1);
  else if (name == "color_timer_query")
    e.reply_kinds = kind_bit_(12);
  else if (name == "history_query")
    e.reply_kinds = kind_bit_(10) | kind_bit_(13);
  if (inner.high_addr != 0)
    e.waiting.push_back(inner.high_addr);
  else
    e.open_ended = true;
  this->query_retry_add_(std::move(e));
}

void FastconController::query_retry_loop_(uint32_t now) {
  if (this->query_retry_list_.empty())
    return;
  if (!this->query_retry_listening_()) {
    this->query_retry_cancel_();  // no listen (it ended, or the query was sent without one): nothing to retry
    return;
  }
  for (size_t i = 0; i < this->query_retry_list_.size();) {
    QueryRetry &e = this->query_retry_list_[i];
    if (!e.aired || static_cast<int32_t>(now - e.next_at) < 0) {
      i++;  // not on air yet, or its interval has not passed
      continue;
    }
    if (e.left == 0) {  // the last retry has had its interval
      this->query_retry_list_.erase(this->query_retry_list_.begin() + i);
      continue;
    }
    if (this->frame_queued_(e.last_frame)) {
      i++;  // hold: its previous frame still has copies to send
      continue;
    }
    e.left--;
    if (e.sent < 255)
      e.sent++;
    // Rebuilt (fresh sequence number) under the original key, for the lights still waiting.
    const QueryRetry copy = e;
    const std::array<uint8_t, 4> key = copy.key;
    ESP_LOGI(TAG, "QUERY retry kvno=%u lights=%u%s, %u left", (unsigned) copy.kvno, (unsigned) copy.waiting.size(),
             copy.open_ended ? " (all)" : "", (unsigned) copy.left);
    this->query_resend_target_ = this->query_retry_target_(copy);
    this->query_resend_frame_.clear();
    {
      SendKeyScope scope(this, &key);
      DirectScope direct(this, !copy.forward);  // a retry keeps the forward flag its query was sent with
      this->link_attempt_ = copy.sent;          // for the link statistics: which send of the query this is
      if (copy.sdk) {
        this->send_sdk_(copy.inner);
      } else if (copy.frame_ids.empty()) {
        this->query_state_send_({}, copy.kind);
      } else {
        std::vector<uint8_t> ids;
        for (uint16_t id : copy.waiting)
          ids.push_back(static_cast<uint8_t>(id));
        std::sort(ids.begin(), ids.end());
        this->query_state_send_(ids, copy.kind);
      }
    }
    this->query_resend_target_ = 0;
    this->link_attempt_ = 1;
    QueryRetry &now_e = this->query_retry_list_[i];  // rebuilding registers nothing, so the list is unchanged
    now_e.last_frame = std::move(this->query_resend_frame_);
    now_e.aired = false;
    i++;
  }
}

void FastconController::query_retry_on_air_(const std::vector<uint8_t> &frame, uint32_t now) {
  for (auto &e : this->query_retry_list_)
    if (!e.aired && e.last_frame == frame) {
      e.aired = true;
      e.next_at = now + this->query_retry_interval_;
    }
}

bool FastconController::frame_queued_(const std::vector<uint8_t> &frame) const {
  return this->queue_.contains(frame);
}

void FastconController::query_retry_answered_(uint16_t light, uint8_t kind, uint8_t kvno) {
  // The light's entity ignores this reply (state_reply_hold), and it may answer an older question: keep asking and
  // listening, or no copy that counts would be heard.
  // A hold of 0 s still covers the time a command is queued.
  if (this->listen_until_answered_ && kind == 0 && light < this->reply_hold_.size() && this->reply_hold_[light] > 0 &&
      this->light_recently_commanded(static_cast<uint8_t>(light), this->reply_hold_[light] - 1))
    return;
  const uint16_t bit = kind_bit_(kind);
  for (size_t i = 0; i < this->query_retry_list_.size();) {
    QueryRetry &e = this->query_retry_list_[i];
    if (e.kvno != kvno || (e.reply_kinds & bit) == 0) {
      i++;
      continue;
    }
    e.waiting.erase(std::remove(e.waiting.begin(), e.waiting.end(), light), e.waiting.end());
    if (e.open_ended || !e.waiting.empty()) {
      i++;
      continue;
    }
    // Every light it asked has answered: drop it, and its retry if one is still queued. With query_listen also the
    // copies the question itself still has to send.
    const uint32_t target = this->query_retry_target_(e);
    const std::vector<uint8_t> frame = std::move(e.last_frame);
    this->query_retry_list_.erase(this->query_retry_list_.begin() + i);
    if (this->listen_until_answered_)
      this->queue_.remove_question(target, frame, true);
    else
      this->queue_.remove_targets([target](uint32_t t) { return t == target; });
  }
}

void FastconController::query_retry_commanded_(const std::vector<uint8_t> &lights) {
  const bool all = std::find(lights.begin(), lights.end(), static_cast<uint8_t>(0)) != lights.end();
  for (size_t i = 0; i < this->query_retry_list_.size();) {
    QueryRetry &e = this->query_retry_list_[i];
    if ((e.reply_kinds & (kind_bit_(0) | kind_bit_(1))) == 0) {
      i++;  // history or timers: a command does not make the answer out of date
      continue;
    }
    const size_t before = e.waiting.size();
    e.waiting.erase(std::remove_if(e.waiting.begin(), e.waiting.end(),
                                   [&](uint16_t id) {
                                     return all || std::find(lights.begin(), lights.end(), id) != lights.end();
                                   }),
                    e.waiting.end());
    // Others are still asked: the next retry leaves these out.
    if (!e.waiting.empty() || (e.open_ended && !all) || (before == 0 && !all)) {
      i++;
      continue;
    }
    const uint32_t target = this->query_retry_target_(e);
    const std::vector<uint8_t> frame = std::move(e.last_frame);
    this->query_retry_list_.erase(this->query_retry_list_.begin() + i);
    // Its retry, or the question itself when it has not gone out yet.
    this->queue_.remove_question(target, frame);
  }
}

void FastconController::query_retry_cancel_() {
  this->query_retry_list_.clear();
  this->queue_.remove_targets([](uint32_t t) { return is_query_retry_target(t); });
}

}  // namespace fastcon
}  // namespace esphome
