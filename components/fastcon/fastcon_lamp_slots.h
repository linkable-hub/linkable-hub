// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Lamp slots (opt-in, `lamp_slots:`): lights for lamps that are added while the bridge runs, without a new firmware.
// The firmware has a fixed number of prepared lights, each with a sub-device of its own; ESPHome allows no others after it
// is built (lamp_slots.py). begin() runs before the components' setup, gives one of each to every lamp of the list saved
// in flash, and leaves the other lights hidden. ESPHome sends Home Assistant its entities once per connection and expects no
// change of them, so a change of the list saves it and restarts the bridge; Home Assistant then reads the entities again.
//
// Identity: every lamp gets a random number (uid) when it is added, and is a sub-device of the bridge with that number
// and the lamp's name; its light is always called "Light". Home Assistant builds the entity's unique ID from the device
// number and the light's name, and tells states apart by the light's key, which is made from the uid as well. So it stays
// the same when the lamp is renamed, gets another light ID or another place in the list, and a new lamp never gets an old
// one's. docs/protocols/fastcon.md, "Lamp slots".
#pragma once
#include "esphome/core/defines.h"
#ifdef USE_FASTCON_LAMP_SLOTS

#include <array>
#include <cstdint>
#include <string>
#include <vector>
#include "esphome/components/light/light_state.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/core/automation.h"
#include "esphome/core/component.h"
#include "esphome/core/device.h"
#include "esphome/core/helpers.h"
#include "esphome/core/preferences.h"
#include "fastcon_controller.h"
#include "fastcon_light.h"
#include "fastcon_slots.h"
#ifdef USE_OTA_STATE_LISTENER
#include "esphome/components/ota/ota_backend.h"
#endif

namespace esphome {
namespace fastcon {

// The light of a slot. The generated code sets it up as a hidden light; it stays one until it gets a lamp.
class SlotLightState : public light::LightState {
 public:
  using light::LightState::LightState;
  // Shown from now on, with its own key instead of the one that all slots share. Only before setup().
  void take_lamp(uint32_t key) {
    this->configure_entity_("Light", key, 0);
    this->has_lamp_ = true;
  }
  void setup() override;
  void dump_config() override {
    if (this->has_lamp_)
      light::LightState::dump_config();
  }

 protected:
  bool has_lamp_{false};
};

// One lamp of the list, for on_slot.
struct LampSlotReport {
  uint8_t light_id{0};  // 0 = the list is empty
  uint8_t kvno{0};
  std::string light_type;
  std::string name;
  std::string device_id;    // hex, "" = not known
  std::string has_light;    // "yes", "after the restart" or why not
  uint8_t used{0};
  uint8_t slots{0};
};

class FastconLampSlots : public Component,
#ifdef USE_OTA_STATE_LISTENER
                          public ota::OTAGlobalStateListener,
#endif
                          public LampSlots,
                          public LampSlotHooks {
 public:
  static constexpr size_t MAX_LAMPS = 32;
  static constexpr size_t MAX_REMOVED = 32;
  static constexpr size_t MAX_NAME = 40;  // bytes of UTF-8

  using Lamp = LampSlot;  // fastcon_slots.h
  // A lamp that is no longer in the list. Nothing was sent to it, so it still answers to this light ID and key.
  struct Removed {
    uint8_t id{0};
    uint8_t kvno{0};
    std::array<uint8_t, 6> did{};
  };

  // --- generated code, before begin() ---
  void set_controller(FastconController *c) {
    this->controller_ = c;
    c->set_slots(this, this);
  }
  void add_slot(FastconLight *output, SlotLightState *light, Device *device);
  // A lamp of a group light in the YAML, and the group's light type: a slot light must have the same color modes.
  void add_group_lamp(uint8_t id, uint8_t type) { this->group_lamps_.push_back({id, static_cast<LampKind>(type)}); }
  void set_status_sensor(text_sensor::TextSensor *s) { this->status_sensor_ = s; }
  void set_state_from_replies(uint32_t hold_ms) {
    this->state_from_replies_ = true;
    this->state_reply_hold_ms_ = hold_ms;
  }
  // Loads the list and gives the lamps their lights. After all other generated code, before App.setup().
  void begin();

  void setup() override;
  void loop() override;
  void dump_config() override;
  // After the controller, which reads the key ring.
  float get_setup_priority() const override { return setup_priority::AFTER_BLUETOOTH - 1.0f; }

  // --- actions. False = refused, nothing changed; the reason is in the log and in the status sensor ---
  // Pairs the reset lamp `device_id` (12 hex digits) as `light_id` and gives it a slot when it has joined.
  bool pair_lamp(int32_t light_id, const std::string &name, const std::string &device_id, int32_t seconds, bool force);
  // A lamp that is on one of the bridge's keys already. `key_number` 0 = the key the bridge uses for that light ID.
  bool add_lamp(int32_t light_id, const std::string &name, const std::string &light_type, int32_t key_number);
  bool rename_lamp(int32_t light_id, const std::string &name);
  bool set_lamp_type(int32_t light_id, const std::string &light_type);
  // Only forgets the lamp here. Nothing is sent: the lamp keeps its light ID and key.
  bool remove_lamp(int32_t light_id);

  // The list as on_slot triggers: one per lamp, or a single one with light ID 0 when no lamp is in it. Nothing is sent.
  void report();
  void add_on_slot_callback(std::function<void(LampSlotReport)> &&cb) { this->slot_callbacks_.add(std::move(cb)); }

  // --- LampSlots ---
  int add(uint8_t light_id, uint8_t kvno, LampKind kind, const std::string &name) override;
  bool remove(uint8_t light_id) override { return this->remove_lamp(light_id); }
  bool rename(uint8_t light_id, const std::string &name) override { return this->rename_lamp(light_id, name); }
  const std::vector<LampSlot> &list() const override { return this->lamps_; }
  size_t capacity() const override { return this->slots_.size(); }
  const std::string &last_error() const override { return this->last_error_; }

  // --- LampSlotHooks ---
  bool light_id_taken(uint8_t id, const std::vector<std::array<uint8_t, 6>> &only) const override;
  void lamp_paired(uint8_t id, const std::array<uint8_t, 6> &device_id, uint16_t type) override;
  bool lamp_listed(uint8_t id) const override;

#ifdef USE_OTA_STATE_LISTENER
  void on_ota_global_state(ota::OTAState state, float progress, uint8_t error, ota::OTAComponent *component) override;
#endif

  const std::vector<Lamp> &lamps() const { return this->lamps_; }
  size_t slot_count() const { return this->slots_.size(); }

 protected:
  struct Slot {
    FastconLight *output;
    SlotLightState *light;
    Device *device;
    uint32_t uid;  // the lamp it got at start, 0 = none
    uint8_t id;    // and its light ID then
    const char *blocked;  // why its light sends nothing, nullptr = it does
    char name[MAX_NAME + 1];  // the device's name; the API reads it while the bridge runs
  };
  struct GroupLamp {
    uint8_t id;
    LampKind type;
  };
  struct Paired {
    uint8_t id;
    std::array<uint8_t, 6> did;
    uint16_t type;
  };

  bool add_(int32_t light_id, const std::string &name, LampKind type, int32_t key_number);
  bool refuse_(const char *what, const std::string &why);
  void say_(const std::string &message);
  void publish_();
  Lamp *find_(int32_t id);
  Lamp *find_did_(const std::array<uint8_t, 6> &did);
  // Why this lamp can't have a light now (a configured light has its number, ...), nullptr if it can.
  const char *conflict_(uint8_t id, LampKind type) const;
  LampKind group_type_(uint8_t id) const;
  // Checks and trims a name. `self`: the lamp that is renamed. Returns the reason if it is refused, else nullptr.
  const char *check_name_(std::string &name, const Lamp *self) const;
  std::string free_name_(uint8_t id) const;
  uint32_t new_uid_() const;
  void fill_from_pairing_(const Paired &paired);
  void announce_(Slot &slot, const Lamp &lamp);
  // A slot light whose lamp is gone, has another light ID now or is on a key that is not stored sends nothing more.
  void block_outputs_();
  // The key number the lamp is on.
  uint8_t key_of_(const Lamp &lamp) const;
  void note_removed_(const Lamp &lamp, uint8_t kvno);
  // If a removed lamp may still answer to this light ID and key: a warning for the end of the status message, once.
  std::string removed_note_(uint8_t id, uint8_t kvno, const std::array<uint8_t, 6> &did, bool forget);
  // Whether ESPHome has taken over every slot's light and device as begin() left them.
  void check_registered_();
  bool updating_now_(uint32_t now) const;

  void load_();
  bool save_();
  // The list changed: save it, and restart once it is saved if Home Assistant must read the lights again.
  void changed_(bool restart);
  void keys_loop_();
  bool keys_dropped_();

  FastconController *controller_{nullptr};
  text_sensor::TextSensor *status_sensor_{nullptr};
  std::vector<Slot> slots_;
  std::vector<GroupLamp> group_lamps_;
  std::vector<Lamp> lamps_;
  std::vector<Removed> removed_;          // the newest last
  std::array<uint8_t, 32> configured_{};  // bit per light ID with a light in the YAML
  std::vector<Paired> paired_;            // reported by the controller, handled in loop()
  std::string message_;
  std::string last_error_;  // of the last add, remove or rename, "" = it worked
  CallbackManager<void(LampSlotReport)> slot_callbacks_;
  bool state_from_replies_{false};
  uint32_t state_reply_hold_ms_{3000};

  // The name for the lamp that pair_lamp() is waiting for.
  uint8_t wanted_id_{0};
  std::array<uint8_t, 6> wanted_did_{};
  std::string wanted_name_;

  ESPPreferenceObject prefs_[2];
  uint8_t next_copy_{0};  // the copy written next: never the newest good one
  uint32_t seq_{0};
  bool dirty_{false};
  bool save_failed_{false};
  uint32_t save_tried_at_{0};
  bool restart_{false};
  uint32_t changed_at_{0};
  uint32_t restart_free_at_{0};  // until then a show, a pairing or an update kept it from restarting
  uint32_t keys_checked_at_{0};
  bool updating_{false};  // a new firmware is being written
  uint32_t update_seen_at_{0};
};

class LampSlotTrigger : public Trigger<LampSlotReport> {
 public:
  explicit LampSlotTrigger(FastconLampSlots *parent) {
    parent->add_on_slot_callback([this](LampSlotReport slot) { this->trigger(std::move(slot)); });
  }
};

}  // namespace fastcon
}  // namespace esphome
#endif  // USE_FASTCON_LAMP_SLOTS
