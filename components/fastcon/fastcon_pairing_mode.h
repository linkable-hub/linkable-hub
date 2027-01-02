// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Pairing modes (opt-in, `pairing_mode:`): what the bridge does with a lamp that offers itself for pairing.
//   never  nothing: no question is sent and nothing is noticed. The default.
//   ask    the lamp is reported once (on_offer, the offers text sensor) and waits for accept() or ignore().
//   auto   the lamp is paired with the next free light ID, with the limits below. For AUTO_MS at most, then the mode from
//          before applies again.
//
// A lamp offers itself only by answering a discovery request, and it answers only for a short time after it was switched
// on. So in the modes ask and auto the bridge sends one request every few seconds while it is idle, and listens shortly.
// Only an answer (type 1) heard in such a window is an offer. Heartbeats, status replies and lamps that are just audible
// never are. docs/protocols/fastcon.md, "Pairing modes".
#pragma once

#include <array>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>
#include "esphome/components/esp32_ble/ble_scan_result.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/core/automation.h"
#include "esphome/core/preferences.h"
#include "fastcon_slots.h"

namespace esphome {
namespace fastcon {

class FastconController;

// What the controller calls, only virtual: without `pairing_mode:` the linker leaves the implementation out.
class PairingModeHooks {
 public:
  virtual void begin() = 0;                                       // at the end of the controller's setup()
  virtual void tick(uint32_t now) = 0;                            // every loop() of the controller
  virtual void heard(const esp32_ble::BLEScanResult &advert) = 0;  // while the controller itself pairs no lamp
  virtual bool listening() const = 0;                             // the scan belongs to a window after our own request

  virtual bool busy() const = 0;                                  // a lamp is being paired, or is about to be: no restart now
  virtual void restarting() = 0;                                  // the bridge restarts itself right now, for a changed light

 protected:
  ~PairingModeHooks() = default;
};

// Stored in flash: never renumber. AUTO is stored only by betas before 0.2.0, where it could be without an end.
enum class PairingModeKind : uint8_t { NEVER = 0, ASK = 1, AUTO = 2 };

// One report per change of an offer, for on_offer.
struct PairingOfferReport {
  std::string event;      // offered, accepted, paired, unsure, failed, ignored, gone
  std::string lamp;       // device ID, 12 hex digits: what accept() and ignore() want
  int32_t light_id{0};    // the light ID it would get or got, 0 = none is free
  int32_t type{0};        // device type
  std::string light_type;  // rgbcw, rgbw, rgb, cct, dimmable; "" = unknown type
  int32_t signal{0};      // dBm, the strongest answer
  std::string reason;     // why it was not paired automatically, or what is left to do
  std::string name;
};

class FastconPairingMode : public PairingModeHooks {
 public:
  static constexpr size_t MAX_OFFERS = 12;
  static constexpr size_t MAX_REMEMBERED = 48;
  // Automatic pairing ends by itself after this long at the latest.
  static constexpr uint32_t AUTO_MS = 300000;
  // What a restart takes from the time that is left. It can't be measured, so more than it should need.
  static constexpr uint32_t RESTART_MS = 5000;
  // A used rest that could not be taken out of the flash: tried again after this long, then twice as long each time.
  static constexpr uint32_t CLEAR_AGAIN_MS = 60000;
  static constexpr uint32_t CLEAR_AGAIN_MAX_MS = 3600000;
  // How often it asks while nothing answers. A lamp answers for 20 to 30 s after it was switched on. In automatic mode
  // somebody is adding lamps right now, so more often then.
  static constexpr uint32_t PROBE_EVERY_MS = 15000;
  static constexpr uint32_t PROBE_AUTO_MS = 6000;
  static constexpr uint32_t PROBE_AGAIN_MS = 3000;       // once a lamp answered that needs a second answer
  static constexpr uint32_t WINDOW_MS = 2000;            // listening after a request
  static constexpr uint32_t OFFER_KEEP_MS = 30 * 60000;  // an offer nobody answered is forgotten
  static constexpr uint32_t CROWD_MS = 60000;            // this many new offers in this time = the power came back
  static constexpr size_t CROWD = 5;
  static constexpr uint32_t HOLD_OFF_MS = 60000;         // another controller is pairing: plus up to 30 s
  // Questions to lamps that don't answer can keep the radio busy for minutes. After this long it is this one's turn: a
  // request goes out next to them, and a lamp that offers itself is paired in place of the bridge's own listening.
  static constexpr uint32_t PATIENCE_MS = 5000;
  static constexpr uint32_t SLOT_WAIT_MS = 4000;         // the lamp slots give a paired lamp its light within this time
  static constexpr int AUTO_SECONDS = 30;                // one pairing session
  static constexpr int ACCEPT_SECONDS = 180;             // the user may have to switch the lamp off and on first
  static constexpr uint8_t AUTO_TRIES = 2;
  static constexpr uint32_t FRESH_MS = 30000;            // automatic only for a lamp that answered this recently

  // --- generated code ---
  void set_controller(FastconController *c);
  void set_default_mode(uint8_t mode) { this->yaml_mode_ = static_cast<PairingModeKind>(mode); }
  void set_limit(uint8_t limit) { this->limit_ = limit; }
  void set_min_signal(int dbm) { this->min_signal_ = dbm; }
  void set_numbers(uint8_t first, uint8_t last) {
    this->first_ = first;
    this->last_ = last;
  }
  void set_offers_sensor(text_sensor::TextSensor *s) { this->sensor_ = s; }
  void add_on_offer_callback(std::function<void(const PairingOfferReport &)> &&cb) { this->offer_cb_.add(std::move(cb)); }
  void add_on_mode_callback(std::function<void(std::string, int32_t)> &&cb) { this->mode_cb_.add(std::move(cb)); }

  // --- actions. False = refused, nothing changed; the reason is in the log ---
  // "never", "ask" or "auto". seconds only with auto: 0 or more than AUTO_MS = AUTO_MS. Each call starts a new run.
  // A restart ends it, except the bridge's own for a changed light (restarting()).
  bool set_mode(const std::string &mode, int32_t seconds = 0);
  // Pairs an offered lamp. light_id 0 = the next free one. The name is for its light, if lamp slots are configured.
  bool accept(const std::string &lamp, int32_t light_id, const std::string &name);
  // Doesn't report this lamp again, also after a restart, until forget_ignored().
  bool ignore(const std::string &lamp);
  void forget_ignored();

  PairingModeKind mode() const { return this->auto_ ? PairingModeKind::AUTO : this->mode_; }
  // "never", "ask", or while it is automatic "timed:" and the mode that comes after it.
  std::string mode_text() const;
  // Rounded up; 0 = not automatic.
  int32_t seconds_left() const;
  uint8_t next_free(const std::array<uint8_t, 6> &did = {}) const;  // 0 = none

  // --- PairingModeHooks ---
  void begin() override;
  void tick(uint32_t now) override;
  void heard(const esp32_ble::BLEScanResult &advert) override;
  bool listening() const override { return this->window_; }
  bool busy() const override;
  void restarting() override;

 protected:
  using Did = std::array<uint8_t, 6>;
  enum class State : uint8_t { NEW, ASK, ACCEPTED, PAIRING, PAIRED, UNSURE, FAILED };
  struct Offer {
    Did did{};
    uint16_t type{0};
    int8_t signal{-127};
    uint8_t number{0};       // chosen or suggested
    uint8_t windows{0};      // in how many windows it answered
    uint8_t tries{0};
    State state{State::NEW};
    const char *reason{""};
    std::string name;
    uint32_t first{0}, last{0}, last_window{0};
    uint32_t ready{0};       // since when it waits for its turn
    bool chosen{false};      // the user gave the number
  };
  enum class Memory : uint8_t { IGNORED = 1, PAIRED = 2, UNSURE = 3 };  // stored in flash: never renumber
  struct Remembered {
    uint8_t did[6];
    uint8_t number;
    uint8_t what;
  };
  struct Stored {
    uint8_t version;
    uint8_t mode;
    uint8_t yaml_mode;
    uint8_t count;
    uint16_t old_minutes;    // of betas before 0.2.0: always 0 now
    // The bridge restarts itself to show a new light: the rest of the automatic run, and the lamps it has paired.
    uint16_t resume_seconds : 9;
    uint16_t resume_paired : 7;
    Remembered lamps[MAX_REMEMBERED];
  };

  void answer_(const uint8_t *frame, bool unsupported, int8_t signal);
  void decide_(uint32_t now);
  bool start_(Offer &offer, uint32_t now);
  void session_(uint32_t now);
  void session_over_(bool joined);
  void probe_(uint32_t now);
  void close_window_();
  void ask_(Offer &offer, const char *reason);
  void report_(const Offer &offer, const char *event);
  void publish_();
  void mode_changed_();
  // Nothing forbids using the radio now, though other work may be going on (see PATIENCE_MS).
  bool allowed_() const;
  bool may_start_(bool automatic, uint32_t ready_since, uint32_t now) const;
  void slot_(uint32_t now);
  bool show_() const;
  bool number_used_(uint8_t id, const Did &did) const;
  // The light ID this lamp has or may have, 0 = none known. With lamp slots, those decide what is paired.
  uint8_t own_number_(const Did &did, bool *paired = nullptr) const;
  Offer *find_(const Did &did);
  Remembered *memory_(const Did &did);
  const Remembered *memory_(const Did &did) const { return const_cast<FastconPairingMode *>(this)->memory_(did); }
  void remember_(const Did &did, uint8_t number, Memory what);
  void forget_(const Did &did);
  bool save_(uint16_t resume_seconds = 0);

  FastconController *c_{nullptr};
  text_sensor::TextSensor *sensor_{nullptr};
  CallbackManager<void(const PairingOfferReport &)> offer_cb_;
  CallbackManager<void(std::string, int32_t)> mode_cb_;
  PairingModeKind yaml_mode_{PairingModeKind::NEVER};
  PairingModeKind mode_{PairingModeKind::NEVER};  // the stored one, never AUTO
  uint8_t limit_{10};
  int min_signal_{-80};
  uint8_t first_{1}, last_{255};
  bool auto_{false};
  uint32_t auto_until_{0};
  uint8_t paired_in_run_{0};
  bool old_rest_{false};       // the flash may still hold the rest of an earlier run
  uint32_t clear_at_{0}, clear_wait_{CLEAR_AGAIN_MS};
  std::vector<Offer> offers_;
  std::vector<PairingOfferReport> reports_;
  std::vector<Remembered> memory_list_;
  ESPPreferenceObject pref_;
  bool dirty_{true}, mode_dirty_{true};
  bool window_{false};
  uint32_t window_start_{0}, windows_{0};
  uint32_t probe_at_{0};       // the next request
  uint32_t foreign_seen_{0};   // the watch's count when it was last looked at
  bool holding_{false};
  uint32_t hold_until_{0};
  uint8_t slot_wait_{0};       // a lamp just paired: the lamp slots are about to list this light ID
  uint32_t slot_wait_from_{0};
  bool session_on_{false};     // pairing_ is ours
  bool session_auto_{false};   // not started by accept()
  bool session_sent_{false};   // the lamp answered in it, so it was sent a light ID and the key
  Did session_did_{};
  uint32_t session_until_{0};  // the controller's pairing_until_: another value is somebody else's session
};

class PairingOfferTrigger : public Trigger<const PairingOfferReport &> {
 public:
  explicit PairingOfferTrigger(FastconPairingMode *parent) {
    parent->add_on_offer_callback([this](const PairingOfferReport &r) { this->trigger(r); });
  }
};

class PairingModeTrigger : public Trigger<std::string, int32_t> {
 public:
  explicit PairingModeTrigger(FastconPairingMode *parent) {
    parent->add_on_mode_callback([this](const std::string &mode, int32_t seconds) { this->trigger(mode, seconds); });
  }
};

}  // namespace fastcon
}  // namespace esphome
