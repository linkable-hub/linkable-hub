// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Pairing modes: noticing lamps that offer themselves, and asking about them or pairing them (fastcon_pairing_mode.h).
// The pairing itself is the controller's (fastcon_pairing.cpp), always for one named lamp and without `force`.
#include "fastcon_pairing_mode.h"
#include <algorithm>
#include <cstdio>
#include <cstring>
#include <esp_system.h>
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"
#include "fastcon_controller.h"
#include "fastcon_types.h"
#include "protocol.h"
#include "utils.h"

namespace esphome {
namespace fastcon {

static const char *const TAG = "fastcon.mode";
static const uint32_t PREF_HASH = 0x504d4f44;  // "PMOD"
static const uint8_t STORED_VERSION = 1;
static const size_t STATUS_MAX_LEN = 250;  // Home Assistant rejects states over 255 characters
static const uint16_t TYPE_GATEWAY = 43756;

static bool past(uint32_t now, uint32_t when) { return static_cast<int32_t>(now - when) >= 0; }

static std::string did_hex(const std::array<uint8_t, 6> &did) {
  char out[13];
  snprintf(out, sizeof(out), "%02x%02x%02x%02x%02x%02x", did[0], did[1], did[2], did[3], did[4], did[5]);
  return out;
}

static bool parse_did(const std::string &text, std::array<uint8_t, 6> &did) {
  if (text.size() != 12)
    return false;
  for (size_t i = 0; i < 12; i++) {
    const char ch = text[i];
    const int v = ch >= '0' && ch <= '9' ? ch - '0' : ch >= 'a' && ch <= 'f' ? ch - 'a' + 10
                  : ch >= 'A' && ch <= 'F' ? ch - 'A' + 10 : -1;
    if (v < 0)
      return false;
    did[i / 2] = static_cast<uint8_t>((did[i / 2] << 4) | v);
  }
  return true;
}

static const char *mode_name(PairingModeKind mode) {
  return mode == PairingModeKind::AUTO ? "auto" : mode == PairingModeKind::ASK ? "ask" : "never";
}

void FastconPairingMode::set_controller(FastconController *c) {
  this->c_ = c;
  c->set_pairing_mode(this);
}

// --- flash ---

void FastconPairingMode::begin() {
  this->pref_ = global_preferences->make_preference<Stored>(PREF_HASH);
  Stored stored{};
  this->mode_ = this->yaml_mode_;
  const uint32_t now = millis();
  if (!this->pref_.load(&stored) || stored.version != STORED_VERSION || stored.count > MAX_REMEMBERED) {
    stored = Stored{};
  } else {
    this->memory_list_.assign(stored.lamps, stored.lamps + stored.count);
    // The mode set while running is kept over a restart, until the one in the configuration is changed.
    if (stored.yaml_mode == static_cast<uint8_t>(this->yaml_mode_) && stored.mode <= 2)
      this->mode_ = static_cast<PairingModeKind>(stored.mode);
  }
  // Automatic is never without an end. A beta before 0.2.0 may have stored it.
  if (this->mode_ == PairingModeKind::AUTO)
    this->mode_ = PairingModeKind::ASK;
  // The rest of a run counts once: it goes on only if it is out of the flash, so that no other restart can use it again. And
  // not after a power cut in just that moment: nobody knows how long that was.
  this->old_rest_ = stored.resume_seconds > 0;
  this->clear_at_ = now + this->clear_wait_;
  if (this->old_rest_ && this->save_() && stored.resume_seconds <= AUTO_MS / 1000 && esp_reset_reason() == ESP_RST_SW) {
    this->auto_ = true;
    this->auto_until_ = now + stored.resume_seconds * 1000u;
    this->paired_in_run_ = stored.resume_paired;
  }
  this->probe_at_ = now + PROBE_AUTO_MS;
  // A lamp that offers itself answers for a short time only: the questions after a start wait for it.
  this->c_->add_startup_wait([this] { return this->busy(); });
  ESP_LOGI(TAG, "Pairing mode: %s", this->mode_text().c_str());
}

bool FastconPairingMode::save_(uint16_t resume_seconds) {
  Stored stored{};
  stored.version = STORED_VERSION;
  stored.mode = static_cast<uint8_t>(this->mode_);
  stored.yaml_mode = static_cast<uint8_t>(this->yaml_mode_);
  stored.count = static_cast<uint8_t>(this->memory_list_.size());
  stored.resume_seconds = resume_seconds;
  stored.resume_paired = resume_seconds != 0 ? std::min<uint8_t>(this->paired_in_run_, 127) : 0;
  std::copy(this->memory_list_.begin(), this->memory_list_.end(), stored.lamps);
  if (this->pref_.save(&stored) && global_preferences->sync()) {
    this->old_rest_ = false;  // overwritten
    return true;
  }
  ESP_LOGW(TAG, "Saving the pairing mode failed: after a restart the bridge has the last saved one");
  return false;
}

void FastconPairingMode::restarting() {
  // Only now, so that what is stored is never more than what is left. A power cut ends the run.
  const int32_t left = this->auto_ ? static_cast<int32_t>(this->auto_until_ - millis()) - static_cast<int32_t>(RESTART_MS) : 0;
  if (left >= 1000)
    this->save_(static_cast<uint16_t>(left / 1000));
  else if (this->old_rest_)
    this->save_();
  this->old_rest_ = false;  // what is in the flash now is for the next start: tick() must not clear it
}

FastconPairingMode::Remembered *FastconPairingMode::memory_(const Did &did) {
  for (auto &m : this->memory_list_)
    if (std::equal(did.begin(), did.end(), m.did))
      return &m;
  return nullptr;
}

void FastconPairingMode::forget_(const Did &did) {
  this->memory_list_.erase(std::remove_if(this->memory_list_.begin(), this->memory_list_.end(),
                                          [&](const Remembered &m) { return std::equal(did.begin(), did.end(), m.did); }),
                           this->memory_list_.end());
}

void FastconPairingMode::remember_(const Did &did, uint8_t number, Memory what) {
  // With lamp slots the list of lamps is theirs alone: here only what they don't know (ignored, unsure).
  if (what == Memory::PAIRED && this->c_->slots() != nullptr) {
    if (this->memory_(did) != nullptr) {
      this->forget_(did);
      this->save_();
    }
    return;
  }
  const Remembered *known = this->memory_(did);
  if (known != nullptr && known->number == number && known->what == static_cast<uint8_t>(what))
    return;
  this->forget_(did);
  if (this->memory_list_.size() >= MAX_REMEMBERED) {
    // An ignored lamp goes first: it is only reported again. A paired one's number is known to the controller too.
    auto old = std::find_if(this->memory_list_.begin(), this->memory_list_.end(),
                            [](const Remembered &m) { return m.what == static_cast<uint8_t>(Memory::IGNORED); });
    this->memory_list_.erase(old != this->memory_list_.end() ? old : this->memory_list_.begin());
  }
  Remembered m{};
  std::copy(did.begin(), did.end(), m.did);
  m.number = number;
  m.what = static_cast<uint8_t>(what);
  this->memory_list_.push_back(m);
  this->save_();
}

// --- the mode ---

std::string FastconPairingMode::mode_text() const {
  return this->auto_ ? std::string("timed:") + mode_name(this->mode_) : mode_name(this->mode_);
}

int32_t FastconPairingMode::seconds_left() const {
  if (!this->auto_)
    return 0;
  const int32_t left = static_cast<int32_t>(this->auto_until_ - millis());
  return left <= 0 ? 0 : (left + 999) / 1000;
}

bool FastconPairingMode::set_mode(const std::string &mode, int32_t seconds) {
  PairingModeKind wanted;
  if (mode == "never")
    wanted = PairingModeKind::NEVER;
  else if (mode == "ask")
    wanted = PairingModeKind::ASK;
  else if (mode == "auto")
    wanted = PairingModeKind::AUTO;
  else {
    ESP_LOGW(TAG, "Pairing mode refused: it is never, ask or auto");
    return false;
  }
  if (seconds < 0 || (seconds > 0 && wanted != PairingModeKind::AUTO)) {
    ESP_LOGW(TAG, "Pairing mode refused: seconds are for auto only, up to %u", (unsigned) (AUTO_MS / 1000));
    return false;
  }
  this->paired_in_run_ = 0;
  this->auto_ = wanted == PairingModeKind::AUTO;
  if (this->auto_) {
    const uint32_t most = AUTO_MS / 1000, wish = static_cast<uint32_t>(seconds);
    this->auto_until_ = millis() + (wish == 0 || wish > most ? most : wish) * 1000;
  } else {
    this->mode_ = wanted;
    this->save_();
  }
  if (wanted == PairingModeKind::NEVER) {
    if (this->session_on_ && this->c_->pairing_ && this->c_->pairing_until_ == this->session_until_) {
      this->c_->stop_pairing();
      this->session_over_(false);
    }
    this->close_window_();
    this->offers_.clear();
  }
  if (wanted == PairingModeKind::AUTO)
    for (auto &o : this->offers_)
      if (o.state == State::ASK && o.reason[0] == 0 && millis() - o.last < FRESH_MS)
        o.state = State::NEW;  // it was only waiting because of the mode
  this->probe_at_ = millis();
  this->mode_changed_();
  return true;
}

void FastconPairingMode::mode_changed_() {
  ESP_LOGI(TAG, "Pairing mode: %s", this->mode_text().c_str());
  this->mode_dirty_ = true;
  this->dirty_ = true;
}

// --- numbers ---

uint8_t FastconPairingMode::own_number_(const Did &did, bool *paired) const {
  if (paired != nullptr)
    *paired = false;
  if (this->c_->slots() != nullptr)
    for (const auto &slot : this->c_->slots()->list())
      if (slot.did == did) {
        if (paired != nullptr)
          *paired = true;
        return slot.light_id;
      }
  const Remembered *known = this->memory_(did);
  if (known == nullptr || known->number == 0)
    return 0;
  if (known->what == static_cast<uint8_t>(Memory::PAIRED)) {
    if (this->c_->slots() != nullptr)
      return 0;  // stored before there were slots, and they don't list it: removed
    if (paired != nullptr)
      *paired = true;
  }
  return known->number;
}

bool FastconPairingMode::number_used_(uint8_t id, const Did &did) const {
  if (id == 0)
    return true;
  bool paired;
  if (this->own_number_(did, &paired) == id && paired)
    return false;  // this lamp's own
  if (this->c_->light_known_(id) || this->c_->light_kvno_[id] != 0)
    return true;
  if (this->c_->slot_hooks_ != nullptr &&
      (this->c_->slot_hooks_->lamp_listed(id) || this->c_->slot_hooks_->light_id_taken(id, {did})))
    return true;
  const bool slots = this->c_->slots() != nullptr;
  for (const auto &m : this->memory_list_)
    if (m.number == id && !std::equal(did.begin(), did.end(), m.did) &&
        !(slots && m.what == static_cast<uint8_t>(Memory::PAIRED)))
      return true;
  for (const auto &lamp : this->c_->pairing_lamps_)  // offered to a lamp in the last session, which may have taken it
    if (lamp.light_id == id && lamp.did != did)
      return true;
  for (const auto &offer : this->offers_)
    if (offer.number == id && offer.did != did && (offer.chosen || offer.state == State::PAIRING))
      return true;
  return false;
}

uint8_t FastconPairingMode::next_free(const Did &did) const {
  for (unsigned id = this->first_; id <= this->last_; id++)
    if (!this->number_used_(static_cast<uint8_t>(id), did))
      return static_cast<uint8_t>(id);
  return 0;
}

// --- hearing lamps ---

bool FastconPairingMode::show_() const {
#ifdef USE_LIGHT_SHOWS
  return this->c_->show_running_;
#else
  return false;
#endif
}

bool FastconPairingMode::allowed_() const {
  return !this->show_() && !this->c_->external_scan_busy_now_() && this->c_->adv_failures_ == 0 &&
         (!this->c_->pairing_ || this->c_->listen_only_);
}

bool FastconPairingMode::may_start_(bool automatic, uint32_t ready_since, uint32_t now) const {
  if (!this->allowed_())
    return false;
  if (!automatic || this->c_->background_idle_())
    return true;  // accept() is the user's: like fastcon_pair_device it ends a listen
  // Only the bridge's own questions give way, never a listen that somebody started.
  return now - ready_since >= PATIENCE_MS &&
         (!this->c_->pairing_ || this->c_->own_listen_());
}

bool FastconPairingMode::busy() const {
  if (this->session_on_ || this->slot_wait_ != 0)
    return true;
  const uint32_t now = millis();
  return std::any_of(this->offers_.begin(), this->offers_.end(), [&](const Offer &o) {
    return o.state == State::ACCEPTED || (o.state == State::NEW && now - o.last < FRESH_MS);
  });
}

void FastconPairingMode::close_window_() {
  if (!this->window_)
    return;
  this->window_ = false;
  if (!this->c_->pairing_ && !this->c_->watch_)  // the pairing watch goes back to its own light scan by itself
    this->c_->pairing_set_scanning_(false);
}

void FastconPairingMode::probe_(uint32_t now) {
  if (this->window_) {
    if (!this->allowed_() || now - this->window_start_ >= WINDOW_MS)
      this->close_window_();
    return;
  }
  if (!this->c_->has_key())
    return;  // a lamp that answers could not be paired
  // Another controller pairs lamps (the phone app, a second bridge): its lamp must not get an answer from here too.
  const uint32_t foreign = this->c_->watch_requests_.load() + this->c_->watch_replies_.load();
  if (foreign != this->foreign_seen_) {
    this->foreign_seen_ = foreign;
    this->holding_ = true;
    this->hold_until_ = now + HOLD_OFF_MS + random_uint32() % 30000;
  }
  if (this->holding_) {
    if (!past(now, this->hold_until_))
      return;
    this->holding_ = false;
  }
  if (this->mode() == PairingModeKind::NEVER || !past(now, this->probe_at_) || this->slot_wait_ != 0)
    return;
  const bool again = this->mode() == PairingModeKind::AUTO &&
                     std::any_of(this->offers_.begin(), this->offers_.end(), [&](const Offer &o) {
                       return o.state == State::NEW && now - o.last < FRESH_MS;
                     });
  // In the background; but questions to lamps that don't answer must not keep it from asking for minutes.
  if (!this->allowed_() || (!again && !this->c_->background_idle_() && now - this->probe_at_ < PATIENCE_MS))
    return;
  this->probe_at_ = now + (again ? PROBE_AGAIN_MS : this->auto_ ? PROBE_AUTO_MS : PROBE_EVERY_MS);
  this->window_ = true;
  this->window_start_ = now;
  this->windows_++;
  if (!this->c_->pairing_)  // else a listen has the scan: it is shared, and never ended from here
    this->c_->pairing_set_scanning_(true);
  const std::vector<uint8_t> request(12, 0);
  const std::array<uint8_t, 4> key = {DEFAULT_ENCRYPT_KEY[0], DEFAULT_ENCRYPT_KEY[1], DEFAULT_ENCRYPT_KEY[2],
                                      DEFAULT_ENCRYPT_KEY[3]};
  this->c_->queueCommand(FastconController::TARGET_PAIRING,
                         this->c_->short_frame_with_key_(0, 0, request, false, key, 0xff));
}

void FastconPairingMode::heard(const esp32_ble::BLEScanResult &advert) {
  if (!this->window_)
    return;
  const uint8_t *adv = advert.ble_adv;
  const size_t total = advert.adv_data_len + advert.scan_rsp_len;
  for (size_t i = 0; i + 1 < total; i += adv[i] + 1u) {
    const uint8_t len = adv[i];
    if (len == 0 || i + 1 + len > total)
      return;
    if (adv[i + 1] != ESP_BLE_AD_MANUFACTURER_SPECIFIC_TYPE || len < 3 + 16 || adv[i + 2] != 0xf0 || adv[i + 3] != 0xff)
      continue;
    const uint8_t *data = adv + i + 4;
    const size_t data_len = len - 3u;
    if (this->c_->own_frames_.is_copy(data, data_len, millis()))
      continue;
    uint8_t plain[32];
    uint8_t header;
    bool foreign = false;
    if (data[0] == 0xa5 && data[1] == 0x5a) {
      header = data[2] ^ DEFAULT_ENCRYPT_KEY[0];
      foreign = data_len == 24;
      // An answer in the extended protocol can't be paired from here, so it is no offer.
    } else {
      const auto layout = data_len <= sizeof(plain) ? bridge_frame_layout(data, data_len, plain) : BRIDGE_FRAME_NONE;
      if (layout != BRIDGE_FRAME_NONE) {
        // Sent by the phone app or another bridge, heard directly.
        header = plain[layout == BRIDGE_FRAME_LONG ? 2 : 6] ^ DEFAULT_ENCRYPT_KEY[0];
        foreign = true;
      } else {
        if (data_len != 16 && data_len != 24)
          continue;
        header = data[0] ^ DEFAULT_ENCRYPT_KEY[0];
        foreign = true;
        if (((header >> 4) & 7) == 1)
          this->answer_(data, (header & 0x0f) > 2, advert.rssi);
      }
    }
    const uint8_t type = (header >> 4) & 7;
    if (foreign && (type == 0 || type == 2)) {
      if (!this->holding_)
        ESP_LOGI(TAG, "Another controller is pairing lamps: this bridge waits");
      this->holding_ = true;
      this->hold_until_ = millis() + HOLD_OFF_MS + random_uint32() % 30000;
    }
  }
}

void FastconPairingMode::answer_(const uint8_t *frame, bool unsupported, int8_t signal) {
  Did did;
  std::copy(frame + 4, frame + 10, did.begin());
  const uint16_t type = frame[10] | (frame[11] << 8);
  if (this->holding_ || unsupported || type == TYPE_GATEWAY || did == Did{})
    return;
  const uint32_t now = millis();
  Offer *offer = this->find_(did);
  if (offer != nullptr && offer->state == State::PAIRED && now - offer->last >= FRESH_MS) {
    this->offers_.erase(this->offers_.begin() + (offer - this->offers_.data()));  // reset since then: a new offer
    offer = nullptr;
  }
  if (offer != nullptr && offer->state == State::PAIRED)
    return;  // a late answer
  if (offer != nullptr) {
    offer->signal = std::max(offer->signal, signal);
    offer->last = now;
    if (offer->last_window != this->windows_) {
      offer->last_window = this->windows_;
      if (offer->windows < 255)
        offer->windows++;
    }
    return;
  }
  const Remembered *known = this->memory_(did);
  if (known != nullptr && known->what == static_cast<uint8_t>(Memory::IGNORED))
    return;
  if (this->offers_.size() >= MAX_OFFERS) {
    // Room for it: what is done goes first.
    auto done = std::find_if(this->offers_.begin(), this->offers_.end(),
                             [](const Offer &o) { return o.state == State::PAIRED || o.state == State::FAILED; });
    if (done == this->offers_.end())
      return;
    this->offers_.erase(done);
  }
  Offer o;
  o.did = did;
  o.type = type;
  o.signal = signal;
  o.windows = 1;
  o.last_window = this->windows_;
  o.first = o.last = o.ready = now;
  this->offers_.push_back(o);
  ESP_LOGI(TAG, "Lamp %s (type %u, %d dBm) offers itself for pairing", did_hex(did).c_str(), type, signal);
}

FastconPairingMode::Offer *FastconPairingMode::find_(const Did &did) {
  for (auto &o : this->offers_)
    if (o.did == did)
      return &o;
  return nullptr;
}

// --- asking and pairing ---

void FastconPairingMode::ask_(Offer &offer, const char *reason) {
  offer.state = State::ASK;
  offer.reason = reason;
  const uint8_t own = this->own_number_(offer.did);
  offer.number = own != 0 ? own : this->next_free(offer.did);
  this->report_(offer, "offered");
}

void FastconPairingMode::decide_(uint32_t now) {
  const PairingModeKind mode = this->mode();
  if (mode == PairingModeKind::NEVER)  // automatic is over: what was reported can still be answered
    this->offers_.erase(std::remove_if(this->offers_.begin(), this->offers_.end(),
                                       [](const Offer &o) { return o.state == State::NEW; }),
                        this->offers_.end());
  const auto fresh = std::count_if(this->offers_.begin(), this->offers_.end(),
                                   [&](const Offer &o) { return now - o.first < CROWD_MS; });
  for (auto &o : this->offers_) {
    if (o.state != State::NEW)
      continue;
    bool paired;
    const uint8_t own = this->own_number_(o.did, &paired);
    if (paired) {
      this->ask_(o, "known");  // it was reset, or it answers though it is paired: never moved without a question
    } else if (mode != PairingModeKind::AUTO) {
      this->ask_(o, "");
    } else if (static_cast<size_t>(fresh) >= CROWD) {
      this->ask_(o, "many");  // the power came back, or somebody else's lamps: not one new lamp
    } else if (o.tries >= AUTO_TRIES) {
      this->ask_(o, "no_answer");
    } else if (this->paired_in_run_ >= this->limit_) {
      this->ask_(o, "limit");
    } else if (own == 0 && this->next_free(o.did) == 0) {
      this->ask_(o, "full");
    } else if (fastcon_type_class(o.type) == FastconTypeClass::UNKNOWN) {
      this->ask_(o, "unknown_type");
    } else if (now - o.last >= FRESH_MS) {
      this->ask_(o, "stopped");  // it does not answer any more
    } else if (o.windows >= 2 && o.signal < this->min_signal_) {
      this->ask_(o, "weak");
    }
  }
  if (this->session_on_ || this->window_ || this->slot_wait_ != 0)
    return;
  // One lamp at a time: first what the user accepted.
  for (auto &o : this->offers_)
    if (o.state == State::ACCEPTED) {
      if (this->may_start_(false, now, now))
        this->start_(o, now);
      return;
    }
  if (mode != PairingModeKind::AUTO || this->holding_)
    return;
  for (auto &o : this->offers_)
    if (o.state == State::NEW && o.windows >= 2) {
      if (this->may_start_(true, o.ready, now))
        this->start_(o, now);
      return;
    }
}

bool FastconPairingMode::start_(Offer &offer, uint32_t now) {
  const bool automatic = offer.state == State::NEW;
  if (!offer.chosen) {
    const uint8_t own = this->own_number_(offer.did);
    offer.number = own != 0 ? own : this->next_free(offer.did);
  }
  offer.tries++;
  if (offer.number != 0 && !this->number_used_(offer.number, offer.did)) {
    this->c_->start_pairing({offer.number}, automatic ? AUTO_SECONDS : ACCEPT_SECONDS, "", did_hex(offer.did), false);
    if (this->c_->pairing_ && !this->c_->listen_only_ && this->c_->pairing_only_.size() == 1 &&
        this->c_->pairing_only_[0] == offer.did) {
      this->session_on_ = true;
      this->session_auto_ = automatic;
      this->session_sent_ = false;
      this->session_did_ = offer.did;
      this->session_until_ = this->c_->pairing_until_;
      offer.state = State::PAIRING;
      this->dirty_ = true;
      return true;
    }
  }
  offer.chosen = false;
  offer.state = State::FAILED;
  offer.reason = "refused";
  offer.last = now;
  this->report_(offer, "failed");
  return false;
}

void FastconPairingMode::session_(uint32_t now) {
  if (!this->session_on_) {
    // A lamp paired by hand (fastcon_pair_device, fastcon_slot_pair) is one of this bridge's lamps too, and no longer offers
    // itself. If it is reset later, it answers again after this session: that is a new offer.
    if (this->c_->pairing_ && !this->c_->listen_only_)
      for (const auto &lamp : this->c_->pairing_lamps_)
        if (lamp.state == FastconController::PairingLamp::State::OK && lamp.light_id <= 255) {
          this->remember_(lamp.did, static_cast<uint8_t>(lamp.light_id), Memory::PAIRED);
          const Offer *offer = this->find_(lamp.did);
          if (offer != nullptr && offer->state != State::PAIRED) {  // PAIRED: by accept(), slot_() still reports it
            this->offers_.erase(this->offers_.begin() + (offer - this->offers_.data()));
            this->dirty_ = true;
          }
        }
    return;
  }
  for (const auto &seen : this->c_->pairing_skipped_) {  // others that answered the session's requests
    Offer *other = this->find_(seen.did);
    if (other != nullptr && seen.last_answer > other->last)
      other->last = seen.last_answer;
  }
  bool joined = false;
  for (const auto &lamp : this->c_->pairing_lamps_)
    if (lamp.did == this->session_did_) {
      joined = lamp.state == FastconController::PairingLamp::State::OK;
      this->session_sent_ |= lamp.state == FastconController::PairingLamp::State::OFFERED || joined;
    }
  const bool ours = this->c_->pairing_ && this->c_->pairing_until_ == this->session_until_;
  if (joined && ours)
    this->c_->stop_pairing();
  if (joined || !ours)
    this->session_over_(joined);
}

void FastconPairingMode::session_over_(bool joined) {
  this->session_on_ = false;
  Offer *found = this->find_(this->session_did_);
  if (found == nullptr)
    return;
  Offer &offer = *found;
  offer.last = millis();
  if (joined) {
    offer.state = State::PAIRED;
    offer.reason = "";
    if (this->session_auto_ && this->paired_in_run_ < 255)
      this->paired_in_run_++;
    this->remember_(offer.did, offer.number, Memory::PAIRED);
    if (this->c_->slots() != nullptr) {
      this->slot_wait_ = offer.number;  // slot_() reports it
      this->slot_wait_from_ = millis();
      this->dirty_ = true;
      return;
    }
    offer.reason = this->c_->has_light_entity(offer.number) ? "" : "needs_light";  // to be added to the configuration
    this->report_(offer, "paired");
    return;
  }
  if (this->session_sent_) {
    // It was told its number and the key, but no sign of life came back: it may be paired. The number stays its own.
    this->remember_(offer.did, offer.number, Memory::UNSURE);
    offer.reason = "no_answer";
  } else {
    offer.reason = "stopped";
  }
  offer.chosen = false;
  if (this->session_auto_ && offer.tries < AUTO_TRIES && this->mode() == PairingModeKind::AUTO) {
    offer.state = State::NEW;  // once more if it still answers, with the same number
    offer.windows = 0;
    this->dirty_ = true;
    return;
  }
  offer.state = this->session_sent_ ? State::UNSURE : State::FAILED;
  this->report_(offer, this->session_sent_ ? "unsure" : "failed");
}

// The lamp slots give a lamp that joined its light by themselves (LampSlotHooks::lamp_paired), a moment later.
void FastconPairingMode::slot_(uint32_t now) {
  if (this->slot_wait_ == 0)
    return;
  Offer *offer = this->find_(this->session_did_);
  LampSlots *slots = this->c_->slots();
  bool listed = false;
  for (const auto &slot : slots->list())
    listed |= slot.light_id == this->slot_wait_;
  if (!listed && !this->c_->has_light_entity(this->slot_wait_) && now - this->slot_wait_from_ < SLOT_WAIT_MS)
    return;
  const uint8_t number = this->slot_wait_;
  this->slot_wait_ = 0;
  const char *reason = "";
  if (listed && offer != nullptr && !offer->name.empty() && !slots->rename(number, offer->name)) {
    ESP_LOGW(TAG, "Lamp %u keeps its name: %s", number, slots->last_error().c_str());
    reason = "name";
  } else if (!listed && !this->c_->has_light_entity(number)) {
    ESP_LOGW(TAG, "Lamp %u is paired but got no light: %s", number, slots->last_error().c_str());
    reason = "no_slot";
  }
  if (offer != nullptr) {
    offer->reason = reason;
    this->report_(*offer, "paired");
  }
}

bool FastconPairingMode::accept(const std::string &lamp, int32_t light_id, const std::string &name) {
  if (this->c_->no_key_("Accept"))
    return false;
  Did did{};
  Offer *offer = parse_did(lamp, did) ? this->find_(did) : nullptr;
  if (offer == nullptr) {
    ESP_LOGW(TAG, "Accept refused: no such lamp is offering itself");
    return false;
  }
  if (offer->state == State::PAIRED || offer->state == State::PAIRING || offer->state == State::ACCEPTED) {
    ESP_LOGW(TAG, "Accept refused: this lamp is paired already, or is being paired");
    return false;
  }
  if (light_id < 0 || light_id > 255 || (light_id != 0 && this->number_used_(static_cast<uint8_t>(light_id), did))) {
    ESP_LOGW(TAG, "Accept refused: light ID %d is in use or not 1 to 255", (int) light_id);
    return false;
  }
  uint8_t number = static_cast<uint8_t>(light_id);
  if (number == 0)
    number = this->own_number_(did);
  if (number == 0)
    number = this->next_free(did);
  if (number == 0) {
    ESP_LOGW(TAG, "Accept refused: no light ID is free");
    return false;
  }
  offer->number = number;
  offer->chosen = true;
  offer->name = name;
  offer->state = State::ACCEPTED;
  offer->reason = "";
  offer->last = millis();
  this->report_(*offer, "accepted");
  return true;
}

bool FastconPairingMode::ignore(const std::string &lamp) {
  Did did{};
  Offer *offer = parse_did(lamp, did) ? this->find_(did) : nullptr;
  if (offer == nullptr || offer->state == State::PAIRING || offer->state == State::PAIRED) {
    ESP_LOGW(TAG, "Ignore refused: no such lamp is waiting for an answer");
    return false;
  }
  const Remembered *known = this->memory_(did);
  // A number it may have taken stays taken.
  this->remember_(did, known != nullptr ? known->number : 0, Memory::IGNORED);
  offer->reason = "";
  this->report_(*offer, "ignored");
  this->offers_.erase(std::remove_if(this->offers_.begin(), this->offers_.end(),
                                     [&](const Offer &o) { return o.did == did; }),
                      this->offers_.end());
  return true;
}

void FastconPairingMode::forget_ignored() {
  const size_t before = this->memory_list_.size();
  this->memory_list_.erase(std::remove_if(this->memory_list_.begin(), this->memory_list_.end(),
                                          [](const Remembered &m) {
                                            return m.what == static_cast<uint8_t>(Memory::IGNORED) && m.number == 0;
                                          }),
                           this->memory_list_.end());
  for (auto &m : this->memory_list_)
    if (m.what == static_cast<uint8_t>(Memory::IGNORED))
      m.what = static_cast<uint8_t>(Memory::UNSURE);  // it may have taken its number: that one stays its own
  ESP_LOGI(TAG, "%u ignored lamp(s) forgotten", (unsigned) (before - this->memory_list_.size()));
  this->save_();
}

// --- the main loop, and what the user sees ---

void FastconPairingMode::tick(uint32_t now) {
  // Before anything else, so that no pairing starts after the end. One that is under way may finish.
  if (this->auto_ && past(now, this->auto_until_)) {
    this->auto_ = false;
    this->mode_changed_();
  }
  if (this->old_rest_ && past(now, this->clear_at_) && !this->save_()) {
    this->clear_wait_ = std::min(this->clear_wait_ * 2, CLEAR_AGAIN_MAX_MS);
    this->clear_at_ = now + this->clear_wait_;
  }
  this->session_(now);
  this->slot_(now);
  this->probe_(now);
  this->decide_(now);
  for (size_t i = 0; i < this->offers_.size();) {
    const Offer &o = this->offers_[i];
    if (o.state == State::ACCEPTED || o.state == State::PAIRING || now - o.last < OFFER_KEEP_MS) {
      i++;
      continue;
    }
    if (o.state != State::PAIRED)
      this->report_(o, "gone");
    this->offers_.erase(this->offers_.begin() + i);
    this->dirty_ = true;
  }
  const auto reports = std::move(this->reports_);
  this->reports_.clear();
  for (const auto &r : reports)
    this->offer_cb_.call(r);
  if (this->mode_dirty_) {
    this->mode_dirty_ = false;
    this->mode_cb_.call(this->mode_text(), this->seconds_left());
  }
  if (this->dirty_)
    this->publish_();
}

void FastconPairingMode::report_(const Offer &offer, const char *event) {
  this->dirty_ = true;
  PairingOfferReport r;
  r.event = event;
  r.lamp = did_hex(offer.did);
  r.light_id = offer.number;
  r.type = offer.type;
  r.light_type = fastcon_type_light_type(fastcon_type_class(offer.type));
  r.signal = offer.signal;
  r.reason = offer.reason;
  r.name = offer.name;
  ESP_LOGI(TAG, "Lamp %s: %s, light ID %u%s%s", r.lamp.c_str(), event, offer.number, r.reason.empty() ? "" : ", ",
           r.reason.c_str());
  this->reports_.push_back(std::move(r));  // called at the end of tick(): an automation may call accept() or ignore()
}

void FastconPairingMode::publish_() {
  this->dirty_ = false;
  if (this->sensor_ == nullptr)
    return;
  // "<mode>|<light id>,<device id>,<type>,<signal>,<state>,<reason>;...", what waits for an answer first.
  std::string out = this->mode_text() + "|";
  for (const bool waiting : {true, false}) {
    for (const auto &o : this->offers_) {
      const bool waits = o.state == State::ASK || o.state == State::UNSURE || o.state == State::FAILED;
      if (o.state == State::NEW || waits != waiting)
        continue;
      const char *state = o.state == State::PAIRED    ? "paired"
                          : o.state == State::UNSURE ? "unsure"
                          : o.state == State::FAILED ? "failed"
                          : o.state == State::ASK    ? "ask"
                                                     : "pairing";
      char entry[72];
      snprintf(entry, sizeof(entry), "%u,%s,%u,%d,%s,%s;", o.number, did_hex(o.did).c_str(), o.type, o.signal, state,
               o.reason);
      if (out.size() + strlen(entry) > STATUS_MAX_LEN)
        break;
      out += entry;
    }
  }
  this->sensor_->publish_state(out);
}

}  // namespace fastcon
}  // namespace esphome
