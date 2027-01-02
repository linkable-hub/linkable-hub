// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Measurement tools for link quality (stage 1 of a delivery check; nothing here changes what is sent unless asked):
// - lamp_set_direct / query_state_direct: the same frames with the header's forward (relay) flag cleared.
// - link statistics per light (fastcon_linkstats.h): a status query counts once its first copy goes on air while the
//   bridge is listening for replies (a query sent while nobody listens could never be answered, so it is not
//   counted); it is answered by the first reply of a matching kind from that light within LinkStatsTable::ANSWER_MS.
//   Every decoded reply advert adds its RSSI and source address; a repeat of the reply heard last (same header
//   sequence number) never answers a query. Full addresses stay in RAM only (get_link_stats()); the log and the on_link_stats callbacks (the Home Assistant
//   event) get 16-bit hashes.
// - delivery effort: which send of a query (first send or n-th retry) its first answer followed, and how many copies
//   of each reply were heard. Replies are treated like UDP: any reply from a light is its current state, never
//   matched to a specific command; sequence numbers only drop duplicates and feed these statistics.
#include <algorithm>
#include <cstdint>
#include <cstdio>

#include "fastcon_controller.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.link";

// One decimal place, for the averages in the LINK line (values here are small and non-negative).
static std::string one_decimal_(float v) {
  const uint32_t t = static_cast<uint32_t>(v * 10.0f + 0.5f);
  char b[16];
  snprintf(b, sizeof(b), "%u.%u", (unsigned) (t / 10 % 100000), (unsigned) (t % 10));
  return b;
}

static uint16_t link_kind_bit_(int32_t kind) {
  return (kind >= 0 && kind < 16) ? static_cast<uint16_t>(1u << kind) : 0;
}

void FastconController::lamp_set_direct(const std::vector<int32_t> &light_ids, bool on, int32_t brightness,
                                        int32_t red, int32_t green, int32_t blue, int32_t warm, int32_t cold) {
  this->lamp_set_(light_ids, on, brightness, red, green, blue, warm, cold, SOURCE_API, true);
}

void FastconController::query_state_direct(const std::vector<int32_t> &light_ids, int32_t kind) {
  DirectScope direct(this, true);
  this->query_state(light_ids, kind);
}

void FastconController::link_note_query_(const std::vector<uint8_t> &frame, std::vector<uint16_t> lights,
                                         int32_t kind, uint8_t seq, bool all) {
  if (lights.empty()) {
    // No listed lamp is asked: nothing to count, so no pending entry (the FIFO is kept for queries that count).
    // Logged now, at queue time, so its sequence number can still be compared with replies.
    ESP_LOGI(TAG, "QUERY seq=%u lights=%s forward=%u attempt=%u queued (no listed lamp: not tracked)", (unsigned) seq,
             all ? "all()" : "-", this->forward_off_ ? 0u : 1u, (unsigned) this->link_attempt_);
    return;
  }
  while (this->link_pending_.size() >= LINK_PENDING_MAX)
    this->link_pending_.pop_front();
  LinkPending p;
  p.frame = frame;
  p.lights = std::move(lights);
  p.forward = !this->forward_off_;
  p.seq = seq;
  p.all = all;
  p.attempt = this->link_attempt_;
  // As for the query retries: a state reply (kind 0 or 11) or the kind that was asked answers a status query.
  p.kinds = static_cast<uint16_t>(link_kind_bit_(0) | link_kind_bit_(11) | link_kind_bit_(kind));
  this->link_pending_.push_back(std::move(p));
}

void FastconController::link_on_air_(const std::vector<uint8_t> &frame, uint32_t now) {
  for (auto it = this->link_pending_.begin(); it != this->link_pending_.end(); ++it) {
    if (it->frame != frame)
      continue;
    // Its sequence number, logged once at the first copy on air, so a reply's seq (REPLY line) can be compared with
    // the query's on hardware: do replies echo or derive from it? Log only; nothing depends on it.
    std::string ids;
    char buf[8];
    for (size_t k = 0; k < it->lights.size() && k < 16; k++) {
      snprintf(buf, sizeof(buf), "%s%u", k ? "," : "", (unsigned) it->lights[k]);
      ids += buf;
    }
    if (it->lights.size() > 16)
      ids += ",...";
    ESP_LOGI(TAG, "QUERY seq=%u lights=%s%s%s%s forward=%u attempt=%u on air", (unsigned) it->seq,
             it->all ? "all(" : "", ids.c_str(), it->all ? ")" : "", (!it->all && ids.empty()) ? "-" : "",
             it->forward ? 1u : 0u, (unsigned) it->attempt);
    // Only while the scanner listens for replies (pairing_ covers listen and verify_key); otherwise forgotten.
    if (this->pairing_)
      this->report_question_(it->lights, it->attempt > 1);
    if (this->pairing_)
      for (uint16_t light : it->lights)
        this->link_stats_.query_aired(light, it->forward, it->kinds, now, it->attempt);
    this->link_pending_.erase(it);
    return;
  }
}

void FastconController::link_reply_(uint16_t light, uint8_t kind, uint8_t seq, uint8_t key) {
  const esp32_ble::BLEScanResult *adv = this->cur_advert_;
  this->link_stats_.reply_heard(light, kind, millis(), adv ? &adv->rssi : nullptr, adv ? adv->bda : nullptr, seq,
                                key);
}

LinkStatsReport FastconController::link_stats_report(uint16_t light) const {
  LinkStatsReport r;
  r.light_id = light;
  r.group = this->reply_group(light);
  const auto *e = this->link_stats_.find(light);
  if (e == nullptr)
    return r;
  if (e->key != 0)
    r.key = std::to_string(e->key);
  r.queries = static_cast<int32_t>(e->queries());
  r.answered = static_cast<int32_t>(e->answered());
  r.direct_queries = static_cast<int32_t>(e->mode[0].queries);
  r.direct_answered = static_cast<int32_t>(e->mode[0].answered);
  r.relay_queries = static_cast<int32_t>(e->mode[1].queries);
  r.relay_answered = static_cast<int32_t>(e->mode[1].answered);
  r.rate = e->rate_pct();
  r.window = e->window_n;
  if (e->lat_count > 0) {
    r.lat_min = static_cast<int32_t>(e->lat_min);
    r.lat_avg = static_cast<int32_t>((e->lat_sum + e->lat_count / 2) / e->lat_count);
    r.lat_max = static_cast<int32_t>(e->lat_max);
  }
  r.replies = static_cast<int32_t>(e->replies);
  r.rssi_samples = static_cast<int32_t>(e->rssi_count);
  if (e->rssi_count > 0) {
    r.rssi_min = e->rssi_min;
    r.rssi_max = e->rssi_max;
    // Rounded to the nearest dBm (RSSI is negative: round half away from zero).
    const int32_t n = static_cast<int32_t>(e->rssi_count);
    r.rssi_avg = e->rssi_sum >= 0 ? (e->rssi_sum + n / 2) / n : -((-e->rssi_sum + n / 2) / n);
  }
  r.sources = e->source_count;
  r.sources_more = e->sources_more;
  if (e->replies > 0)  // clamped: past 24.8 days the difference no longer fits an int32
    r.last_heard_ms = static_cast<int32_t>(std::min<uint32_t>(millis() - e->last_heard, INT32_MAX));
  // Delivery effort per forward flag.
  struct Out {
    int32_t *min, *max;
    float *avg;
    std::string *hist;
  };
  const Out outs[2] = {{&r.direct_attempts_min, &r.direct_attempts_max, &r.direct_attempts_avg, &r.direct_attempts_hist},
                       {&r.relay_attempts_min, &r.relay_attempts_max, &r.relay_attempts_avg, &r.relay_attempts_hist}};
  char buf[48];
  uint32_t att_count = 0, att_sum = 0;
  for (int f = 0; f < 2; f++) {
    const auto &m = e->mode[f];
    snprintf(buf, sizeof(buf), "%u/%u/%u/%u", (unsigned) m.att_hist[0], (unsigned) m.att_hist[1],
             (unsigned) m.att_hist[2], (unsigned) m.att_hist[3]);
    *outs[f].hist = buf;
    if (m.att_count == 0)
      continue;
    *outs[f].min = m.att_min;
    *outs[f].max = m.att_max;
    *outs[f].avg = static_cast<float>(m.att_sum) / static_cast<float>(m.att_count);
    att_count += m.att_count;
    att_sum += m.att_sum;
  }
  if (att_count > 0)
    r.attempts_avg = static_cast<float>(att_sum) / static_cast<float>(att_count);
  r.reply_bursts = static_cast<int32_t>(e->copy_bursts());
  if (e->copy_bursts() > 0) {
    r.copies_avg = static_cast<float>(e->copy_total()) / static_cast<float>(e->copy_bursts());
    r.copies_max = static_cast<int32_t>(e->copy_max());
  }
  if (r.answered > 0)
    r.direct_share = (r.direct_answered * 100 + r.answered / 2) / r.answered;
  for (uint8_t i = 0; i < e->source_count; i++) {
    const auto &a = e->sources[i];
    snprintf(buf, sizeof(buf), "%s%04x", i ? "," : "", addr_hash16(a.data()));
    r.source_hashes += buf;
  }
  // Pre-formatted text, shared by the LINK line and the Home Assistant event (one field instead of three each).
  if (r.lat_min >= 0) {
    snprintf(buf, sizeof(buf), "%d/%d/%d", (int) r.lat_min, (int) r.lat_avg, (int) r.lat_max);
    r.lat_ms = buf;
  }
  if (r.rssi_samples > 0) {
    snprintf(buf, sizeof(buf), "%d/%d/%d", (int) r.rssi_min, (int) r.rssi_avg, (int) r.rssi_max);
    r.rssi = buf;
  }
  if (r.direct_attempts_min >= 0)
    r.attempts_direct = std::to_string(r.direct_attempts_min) + "/" + one_decimal_(r.direct_attempts_avg) + "/" +
                        std::to_string(r.direct_attempts_max);
  if (r.relay_attempts_min >= 0)
    r.attempts_relay = std::to_string(r.relay_attempts_min) + "/" + one_decimal_(r.relay_attempts_avg) + "/" +
                       std::to_string(r.relay_attempts_max);
  if (r.reply_bursts > 0)
    r.copies = one_decimal_(r.copies_avg) + "/" + std::to_string(r.copies_max);
  r.quality = std::string("rate:") + (r.rate >= 0 ? std::to_string(r.rate) + "%" : "-") +
              ",attempts:" + (r.attempts_avg >= 0 ? one_decimal_(r.attempts_avg) : "-") +
              ",copies:" + (r.reply_bursts > 0 ? one_decimal_(r.copies_avg) : "-") +
              ",rssi:" + (r.rssi_samples > 0 ? std::to_string(r.rssi_avg) : "-") +
              ",direct:" + (r.direct_share >= 0 ? std::to_string(r.direct_share) + "%" : "-");
  return r;
}

void FastconController::link_stats(const std::vector<int32_t> &light_ids) {
  this->link_stats_.expire(millis());
  std::vector<uint16_t> lights;
  for (int32_t id : light_ids)
    if (id >= 1 && id <= 4095)
      lights.push_back(static_cast<uint16_t>(id));
  std::sort(lights.begin(), lights.end());
  lights.erase(std::unique(lights.begin(), lights.end()), lights.end());
  if (lights.empty())  // every tracked light (an entry exists only once a query or a reply touched it)
    for (const auto *e : this->link_stats_.sorted())
      lights.push_back(e->light);
  if (lights.empty()) {
    ESP_LOGI(TAG, "LINK no lights tracked yet");
    return;
  }
  // Reported from the loop, one light per pass (link_report_loop_), so a full table never sends 64 events at once.
  size_t added = 0;
  for (uint16_t light : lights) {
    if (std::find(this->link_report_queue_.begin(), this->link_report_queue_.end(), light) !=
        this->link_report_queue_.end())
      continue;  // already waiting: reported once, with the numbers at that time
    if (this->link_report_queue_.size() >= LINK_REPORT_QUEUE_MAX)
      break;
    this->link_report_queue_.push_back(light);
    added++;
  }
  if (added < lights.size())
    ESP_LOGW(TAG, "LINK %u of %u lights queued (the rest already waiting or the queue is full)", (unsigned) added,
             (unsigned) lights.size());
}

void FastconController::link_report_loop_() {
  if (this->link_report_queue_.empty() || !this->event_room(EventRoom::LINK))
    return;
  const uint16_t light = this->link_report_queue_.front();
  this->link_report_queue_.pop_front();
  const LinkStatsReport r = this->link_stats_report(light);
  // Never the full addresses here: hashes only.
  ESP_LOGI(TAG,
           "LINK light=%d queries=%d answered=%d rate=%s lat_ms=%s rssi=%s sources=%d%s replies=%d "
           "direct=%d/%d relay=%d/%d window=%d last_ms=%d src=%s attempts_direct=%s hist=%s "
           "attempts_relay=%s hist=%s copies=%s bursts=%d quality=%s group=%d key=%s",
           (int) r.light_id, (int) r.queries, (int) r.answered, r.rate >= 0 ? (std::to_string(r.rate) + "%").c_str() : "-",
           r.lat_ms.c_str(), r.rssi.c_str(), (int) r.sources, r.sources_more ? "+" : "", (int) r.replies,
           (int) r.direct_answered, (int) r.direct_queries, (int) r.relay_answered, (int) r.relay_queries,
           (int) r.window, (int) r.last_heard_ms, r.source_hashes.empty() ? "-" : r.source_hashes.c_str(),
           r.attempts_direct.c_str(), r.direct_attempts_hist.c_str(), r.attempts_relay.c_str(),
           r.relay_attempts_hist.c_str(), r.copies.c_str(), (int) r.reply_bursts, r.quality.c_str(),
           (int) r.group, r.key.empty() ? "-" : r.key.c_str());
  this->link_stats_callbacks_.call(r);
}

void FastconController::link_stats_reset() {
  // Queries queued before the reset still count once they go on air: they are measured after it. Reports still
  // waiting are dropped (they would report empty lights).
  this->link_stats_.reset();
  this->link_report_queue_.clear();
  ESP_LOGI(TAG, "LINK statistics reset");
}

}  // namespace fastcon
}  // namespace esphome
