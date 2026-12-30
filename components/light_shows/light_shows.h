// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Light shows (docs/SHOWS.md): plays a stored show on the lamps the user listed, by the bridge's own clock. Compiled only
// with a `light_shows:` block in the YAML. The player is show_player.h; this ties it to the FastCon controller.
#pragma once
#include "esphome/core/defines.h"
#ifdef USE_LIGHT_SHOWS

#include <string>
#include <vector>
#include "show_player.h"
#include "esphome/core/component.h"
#include "esphome/core/helpers.h"
#include "esphome/core/preferences.h"
#include "esphome/components/fastcon/fastcon_controller.h"
#include "esphome/components/text_sensor/text_sensor.h"

namespace esphome {
namespace light_shows {

class LightShows : public Component, public fastcon::ShowSource {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  // After the controller, before the first write of the lights (their restored state is what the lamps should show).
  float get_setup_priority() const override { return setup_priority::AFTER_BLUETOOTH - 1.0f; }

  void set_controller(fastcon::FastconController *c) { this->controller_ = c; }
  // In the order a show runs along them.
  void add_lamp(uint8_t id, uint8_t type, uint16_t type_code) {
    this->lamps_.push_back({id, static_cast<LampType>(type), type_code, 0});
  }
  void set_part(uint8_t part, const std::vector<uint8_t> &indexes) {
    this->player_.set_part(static_cast<Part>(part), indexes);
  }
  void add_show(const char *id, const char *name, const uint8_t *data, size_t len) {
    this->shows_.push_back({id, name, data, len});
  }
  void set_max_run_time(uint32_t ms) { this->max_run_ms_ = ms; }
  void set_status_sensor(text_sensor::TextSensor *s) { this->status_ = s; }

  // Starts a show by its ID; one that runs is replaced. A show with flashes needs `acknowledge_flashes`. `seconds`: end
  // earlier than max_run_time (0 = no). `light_ids`: only these of the lamps (none = all); they play in the order of
  // `lamps:`. False if refused; the log and the status say why.
  bool start(const std::string &show, bool acknowledge_flashes = false, int32_t seconds = 0,
             const std::vector<int32_t> &light_ids = {});
  // Ends the show and gives the lamps back what they showed before.
  void stop();
  bool running() const { return this->player_.running(); }

  // fastcon::ShowSource
  bool next_frame(uint32_t now, std::vector<uint8_t> &frame) override;
  void frame_sent(uint32_t now) override;
  void lights_commanded(const std::vector<uint8_t> &ids) override;
  void light_data(uint8_t id, const std::vector<uint8_t> &data) override;

 protected:
  struct Entry {
    const char *id;
    const char *name;
    const uint8_t *data;
    size_t len;
  };
  // In flash while a show runs, so that a restart in the middle of it can still give the lamps back.
  struct Stored {
    uint8_t running;
    uint8_t count;
    struct {
      uint8_t id, len, data[6];
    } lamps[ShowPlayer::LAMPS_MAX];
  };

  bool refuse_(const char *why);
  void publish_(const std::string &status);
  void store_(bool running);
  void ended_();
  void begin_();
  void read_lamps_();
  void need_power_(const std::vector<uint8_t> &lamps);
  void given_back_(const std::vector<uint8_t> &lamps);
  int index_of_(uint8_t id) const;

  fastcon::FastconController *controller_{nullptr};
  text_sensor::TextSensor *status_{nullptr};
  std::vector<ShowPlayer::Lamp> lamps_;
  std::vector<Entry> shows_;
  ShowPlayer player_;
  Frame frame_;
  uint32_t max_run_ms_{600000};
  bool dropped_{false};          // over at once by a scene: the lamps got nothing back
  bool active_{false};           // the controller holds back questions for us
  bool after_restart_{false};    // giving back what the show before the restart had changed
  bool giving_back_{false};      // said so in the status
  uint32_t give_back_at_{0};     // since when
  bool store_due_{false};        // the user took a lamp: the note in flash must not give it back
  // Giving back takes a few seconds, 10 with 64 lamps that all differ. If the radio takes nothing it can last for ever:
  // then the usual loop is enough.
  static constexpr uint32_t FAST_GIVE_BACK_MS = 30000;
  // A frame can go out only when loop() runs: at ESPHome's usual 16 ms that is 12 or 13 commands a second, not 20.
  HighFrequencyLoopRequester fast_loop_;
  ESPPreferenceObject pref_;
};

}  // namespace light_shows
}  // namespace esphome
#endif
