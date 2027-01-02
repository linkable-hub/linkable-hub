// SPDX-License-Identifier: GPL-3.0-or-later AND MIT
// Copyright (c) 2025 Dennis George (esphome-fastcon, MIT)
// Copyright (c) 2025 brett-todd (esphome-fastcon fork, MIT)
// Copyright (c) 2025 scross01 (esphome-fastcon fork, MIT)
// Copyright (c) 2026 Zoft123 (ha-esp-ble-bridge, MIT)
// Copyright (c) 2026 Chris Valentino
// Copyright (c) 2026 MajorMaxdom
// License: LICENSE (GPL-3.0-or-later). MIT notices: components/fastcon/LICENSE.
// Provenance: CREDITS.md.
#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <deque>
#include <functional>
#include <memory>
#include <string>
#include <vector>
#include <esp_gap_ble_api.h>
#include "fastcon_clock.h"
#include "fastcon_commands.h"
#include "fastcon_delivery.h"
#include "fastcon_echo.h"
#include "fastcon_event_room.h"
#include "fastcon_linkstats.h"
#include "fastcon_queue.h"
#include "fastcon_heartbeat.h"
#include "fastcon_lamp_report.h"
#include "fastcon_readback.h"
#include "fastcon_startup.h"
#include "fastcon_light_board.h"
#include "fastcon_route.h"
#include "fastcon_pairing_mode.h"
#include "fastcon_sequence.h"
#include "fastcon_slots.h"
#include "fastcon_timers.h"
#include "esphome/core/defines.h"
#ifdef USE_OTA_STATE_LISTENER
#include "esphome/components/ota/ota_backend.h"
#endif
#ifdef USE_LIGHT_SHOWS
#include <map>
#include "fastcon_show.h"
#endif
#include "esphome/core/component.h"
#include "esphome/core/helpers.h"
#include "esphome/core/hal.h"
#include "esphome/core/automation.h"
#include "esphome/core/preferences.h"
#include "esphome/components/esp32_ble/ble_scan_result.h"
#include "esphome/components/text_sensor/text_sensor.h"

namespace esphome
{
    namespace light
    {
        class LightState;
    }

    namespace fastcon
    {

        // A lamp as Home Assistant (or a baked-in list) describes it. The firmware itself needs no lamp list:
        // every command names its light IDs. The list only feeds the screen and names lamps in the logs.
        struct LampInfo
        {
            uint8_t id{0};
            // 0 color (RGB/RGBW/RGBCW), 1 cold/warm white, 2 dimmable (fastcon_light.cpp's kinds).
            uint8_t kind{0};
            // The app's device type, used as the temporary group's device type (0 = unknown).
            uint16_t type_code{0};
            std::string name;
        };

        // What the lamp slots want to know from the controller (fastcon_lamp_slots.h). None without `lamp_slots:`.
        class LampSlotHooks
        {
        public:
            // A slot has this light ID and none of the lamps in `only` (the lamps that may be paired) is its lamp.
            virtual bool light_id_taken(uint8_t id, const std::vector<std::array<uint8_t, 6>> &only) const = 0;
            // A lamp joined as `id` in this pairing session; it is on the active key.
            virtual void lamp_paired(uint8_t id, const std::array<uint8_t, 6> &device_id, uint16_t type) = 0;
            // The saved list has a lamp with this light ID, with a light or without one: a lamp the bridge knows.
            virtual bool lamp_listed(uint8_t id) const = 0;

        protected:
            ~LampSlotHooks() = default;
        };

        // What this controller last sent to a lamp. Lamps report nothing, so this is "last commanded",
        // not "measured": known is false until the first command after boot.
        struct LampState
        {
            bool known{false};
            bool on{false};
            uint8_t brightness{255};
            uint8_t red{0}, green{0}, blue{0}, warm{127}, cold{127};
        };

        // Who asked for a change, passed to lamp state callbacks (Home Assistant, the screen, a test).
        enum LampSource : int32_t
        {
            SOURCE_API = 0,
            SOURCE_SCREEN = 1,
        };

        // One light's link statistics (fastcon_linkstats.cpp), as on_link_stats and the LINK log line report them.
        // -1 = not known yet (no finished query, no answered query, no reply with an RSSI, never heard).
        struct LinkStatsReport
        {
            int32_t light_id{0};
            int32_t group{-1};                          // BRMesh group from the last reply (0 none, -1 not heard)
            std::string key;                            // number of the mesh key its last reply came under ("" not known: no checksum)
            int32_t queries{0}, answered{0};            // status queries on air for this light / answered in time
            int32_t direct_queries{0}, direct_answered{0};  // of those, sent with forward=0
            int32_t relay_queries{0}, relay_answered{0};    // and with forward=1 (the usual way)
            int32_t rate{-1};                           // percent answered over the last `window` finished queries
            int32_t window{0};
            int32_t lat_min{-1}, lat_avg{-1}, lat_max{-1};  // ms from the query's first copy on air to the first reply
            int32_t replies{0};                         // reply adverts heard (a lamp repeats a reply ~17 times)
            int32_t rssi_samples{0};                    // replies that carried an RSSI (the rssi_* fields need one)
            int32_t rssi_min{-1}, rssi_avg{-1}, rssi_max{-1};
            int32_t sources{0};                         // distinct source addresses (stored ones; see sources_more)
            bool sources_more{false};
            int32_t last_heard_ms{-1};                  // ms since the last reply
            // Delivery effort, per forward flag: which send of a query (1 = first send, 2 = first retry, ...) the
            // first answer followed. -1 / -1.0 = no answered query yet. hist: answered at attempt 1, 2, 3, 4 or more.
            int32_t direct_attempts_min{-1}, direct_attempts_max{-1};
            float direct_attempts_avg{-1.0f};
            std::string direct_attempts_hist{"0/0/0/0"};
            int32_t relay_attempts_min{-1}, relay_attempts_max{-1};
            float relay_attempts_avg{-1.0f};
            std::string relay_attempts_hist{"0/0/0/0"};
            // Copies heard per distinct reply (one header sequence number; a lamp sends ~17), incl. the one in progress.
            int32_t reply_bursts{0};
            float copies_avg{-1.0f};
            int32_t copies_max{-1};
            // Quality summary: rate (above), attempts_avg over both flags, copies_avg, rssi_avg (above), and
            // direct_share = percent of answered queries that were sent direct (-1 = none answered).
            float attempts_avg{-1.0f};
            int32_t direct_share{-1};
            // Pre-formatted for the log and the Home Assistant event ("-" = no data yet): lat_ms and rssi as
            // min/avg/max, attempts_direct / attempts_relay as min/avg/max, copies as avg/max, and quality as
            // "rate:75%,attempts:1.2,copies:10.7,rssi:-70,direct:44%".
            std::string lat_ms{"-"}, rssi{"-"}, attempts_direct{"-"}, attempts_relay{"-"}, copies{"-"};
            std::string quality{"rate:-,attempts:-,copies:-,rssi:-,direct:-"};
            std::string source_hashes;                  // 16-bit hashes of the source addresses, comma separated
            // Full source addresses stay in RAM only (get_link_stats()); they are never logged or sent.
        };

        // A light entity of this bridge and its lamps, as on_light_entity carries it.
        struct LightEntityReport
        {
            std::string name, object_id, light_ids;  // light_ids: "1,2,3"
            std::string sub_device{"0"};             // ESPHome's number of the sub-device (devices:) the light is on
            bool group{false};                       // one entity for several lamps
            // Which of two linked bridges sends its commands: "this", "other", or "" when that can't be chosen, and then
            // why: "no_link" (no second bridge), "lamp_type" or "group" (each of its lamps has its own choice).
            std::string send_from, send_from_why;
        };

        // Sends FastCon/brMesh packets as BLE advertisements.
        //
        // Which waiting packet goes next is CommandQueue's job (fastcon_queue.h).
        class FastconController : public Component
        {
        public:
            FastconController() = default;

            void setup() override;
            void loop() override;
            // A planned restart (OTA, restart button): store what keys_loop_ still holds back.
            void on_shutdown() override;
            void dump_config() override;
            float get_setup_priority() const override { return setup_priority::AFTER_BLUETOOTH; }

            std::vector<uint8_t> get_light_data(light::LightState *state);
            std::vector<uint8_t> get_white_light_data(light::LightState *state);
            // The advert bytes that set one lamp; light_data is at most 10 bytes.
            std::vector<uint8_t> lamp_frame(uint32_t light_id, const std::vector<uint8_t> &light_data);

            // Scheduler keys for targets that are not a single light ID (1..255).
            static const uint32_t TARGET_BROADCAST = 0x100;
            // All group lights share one slot: the group selector is lamp-side state, so one group's
            // selector + command must never interleave with another group's.
            static const uint32_t TARGET_GROUPS = 0x101;

            // Queue an already encoded packet for `target`. Packets queued for the same target before
            // the controller's next loop() belong to the same submission and are sent in order.
            // A newer submission from the same `owner` (default: the target) replaces older ones;
            // submissions from other owners sharing the target are kept and sent once, in order.
            // `required` marks packets that must reach the lamps even if a newer submission arrives
            // before they were sent once (power-on transitions, group selectors).
            // Starts an effect the lamp runs itself (a cmd::preset_steps() name) in the light's own place in the queue, so
            // it replaces a color still waiting there, and a later color replaces it.
            bool light_effect(uint8_t light_id, const char *preset, uint8_t speed);
            void queueCommand(uint32_t target, const std::vector<uint8_t> &data, bool required = false,
                              uint32_t owner = 0);

            void clear_queue() { queue_.clear(); }
            bool is_queue_empty() const { return queue_.empty(); }
            size_t get_queue_size() const { return queue_.size(); }
            void set_max_queue_size(size_t size) { queue_.set_max_size(size); }

            // Key ring (KVNO style). The active key (mesh_key_) is what new pairings write and what group
            // commands use by default; each light can be on an older key number until it has been re-paired.
            // Home Assistant holds the truth and resends the ring and assignments (see key_ring_signature()).
            // Without set_mesh_key (no mesh_key in YAML) the ring is empty and both numbers are 0 until the first set_key(),
            // or until one stored earlier is read from flash. Until then nothing is sent: see no_key_().
            // 00000000 (an example built for a check, LINKABLE_HUB_ALLOW_EXAMPLE_KEY) counts as no mesh_key.
            void set_mesh_key(std::array<uint8_t, 4> key)
            {
                if (key == std::array<uint8_t, 4>{})
                    return;
                if (active_kvno_ == 0)
                    active_kvno_ = yaml_kvno_ = 1;
                mesh_key_ = key;
                yaml_key_ = key;
                set_key_slot_(active_kvno_, key);
            }
            void set_mesh_key_kvno(uint8_t kvno);
            void set_key(int32_t kvno, const std::string &key_hex, bool make_active);
            void forget_key(int32_t kvno);
            void set_light_kvno(const std::vector<int32_t> &light_ids, int32_t kvno);
            // Makes a stored key the active one (no key material needed, e.g. to switch back).
            void use_key(int32_t kvno);
            // Status query sent under key `kvno` only; a lamp that answers is on that key (REPLY ... kvno=N).
            // Byte 2 of the query is 0 (see query_state).
            void verify_key(const std::vector<int32_t> &light_ids, int32_t kvno, int32_t listen_seconds);
            // Same, with byte 2 of the query set to `delay` (0..255; out of range: refused). delay 0 sends exactly
            // the frame verify_key sends.
            void verify_key_delay(const std::vector<int32_t> &light_ids, int32_t kvno, int32_t listen_seconds,
                                  int32_t delay);
            uint8_t active_kvno() const { return active_kvno_; }
            uint8_t light_kvno(uint32_t light_id) const;
            // The keys themselves, for the API action fastcon_get_keys only: never log or publish what this returns.
            struct KeyTold
            {
                uint8_t number;
                bool active;
                bool placeholder;            // never true: 00000000 is not kept (older versions told it with this)
                std::string key;             // 8 hex digits
                std::vector<uint8_t> lamps;  // the light IDs this bridge knows that are on this key
            };
            std::vector<KeyTold> keys_told() const;
            std::string key_ring_signature() const;  // "active=K keys=a,b lights=crc32" (no key material)
            void set_key_ring_sensor(text_sensor::TextSensor *sensor) { key_ring_sensor_ = sensor; }
            // Pairing watch: while not pairing, scan lightly and report BRMesh pairing traffic this bridge did
            // not send (discovery requests, lamps answering them, pairing replies). Notifies only.
            void set_pairing_watch(bool on) { watch_ = on; }
            // Echo watch (fastcon_echo.cpp, off by default): while listening, report copies of our own frames
            // heard from other devices (relays). Logs address hashes and header fields only, never frame bytes.
            void set_echo_watch(bool on)
            {
                echo_watch_ = on;
                if (on && !echo_)
                    echo_.reset(new EchoRing());  // allocated only when the option is used
            }
            // Read-only status query (kind 0) to each light ID (1..8 IDs, any ID 1..255, also unused ones) under key
            // `kvno` with the given forward bit, then a listen of listen_seconds (1..30). Refused unless echo_watch.
            void echo_probe(const std::vector<int32_t> &light_ids, int32_t kvno, bool forward, int32_t listen_seconds);
            // The bridge's own address (taken from the BLE stack on the device; tests set it).
            void set_echo_own_address(const uint8_t addr[6]);
            void add_on_pairing_seen_callback(std::function<void(uint32_t, uint32_t, uint32_t)> &&cb)
            {
                pairing_seen_callbacks_.add(std::move(cb));
            }
            const std::array<uint8_t, 4> &get_mesh_key() const { return mesh_key_; }
            void set_adv_interval_min(uint16_t val) { adv_interval_min_ = val; }
            void set_adv_interval_max(uint16_t val)
            {
                adv_interval_max_ = val;
                if (adv_interval_max_ < adv_interval_min_)
                {
                    adv_interval_max_ = adv_interval_min_;
                }
            }
            void set_adv_duration(uint16_t val) { adv_duration_ = val; }
            void set_adv_gap(uint16_t val) { adv_gap_ = val; }
            // Each queued packet (every copy, including unicast_hold's copies) is advertised this many times.
            void set_repeats(uint8_t val) { repeats_ = val < 1 ? 1 : val; }
            // Radio priority (fastcon_radio.cpp, off by default). While a listen or pairing scan runs, that scan is
            // stopped while one of our frames is on air (and through the short gaps inside a burst), so the
            // advertising has the radio to itself, and runs at 100% duty (window == interval) while nothing is
            // being sent. The pairing watch's light scan is never touched.
            void set_radio_priority(bool on) { radio_priority_ = on; }
            // Listen priority (fastcon_controller.cpp, 0 = off): after a status query goes on air during a listen,
            // a queued light command waits until `ms` after that query aired, so the lamps' replies are heard.
            // Light commands never wait longer than `ms` in total for this, however many queries follow; the
            // allowance comes back only once no light command is queued.
            void set_listen_priority_ms(uint32_t ms) { listen_priority_ms_ = std::min<uint32_t>(ms, LISTEN_PRIORITY_MAX_MS); }
            static constexpr uint32_t LISTEN_PRIORITY_MAX_MS = 2000;
            // Query retries (fastcon_retry.cpp): while a listen runs (verify_key, the SDK queries that listen),
            // each status query (not timer_query) is sent again up to `n` times under the key it was first sent
            // with, `interval_ms` after its previous frame first went on air, until every light it asked has
            // answered (matching reply kind). Retries go out only when no other command is waiting, never count
            // toward max_queue_size, and end with the listen.
            void set_query_retries(uint8_t n) { query_retries_ = n > QUERY_RETRIES_LIMIT ? QUERY_RETRIES_LIMIT : n; }
            void set_query_retry_interval(uint32_t ms)
            {
                query_retry_interval_ = std::max<uint32_t>(QUERY_RETRY_INTERVAL_MIN,
                                                           std::min<uint32_t>(ms, QUERY_RETRY_INTERVAL_MAX));
            }
            static constexpr uint8_t QUERY_RETRIES_LIMIT = 5;
            static constexpr uint32_t QUERY_RETRY_INTERVAL_MIN = 500;
            static constexpr uint32_t QUERY_RETRY_INTERVAL_MAX = 5000;

            // --- lamp-agnostic control (fastcon_lamps.cpp) ---
            // Sets lamps on/off, brightness (0..255) and color. A color value below 0 keeps the lamp's last
            // commanded value (white = warm 127 + cold 127 if none). One ID is sent to that lamp; several go
            // out as one temporary-group command (group 253) when they share a device type and fit one
            // 104-ID bitmap, else one command per lamp. A lamp that is not known to be on first gets the
            // 1-byte power command (0x80). `source` is passed on to the lamp state callbacks.
            void lamp_set(const std::vector<int32_t> &light_ids, bool on, int32_t brightness, int32_t red,
                          int32_t green, int32_t blue, int32_t warm, int32_t cold,
                          int32_t source = SOURCE_API);
            // Sends `data_hex` (the light data of a single-lamp command, e.g. "00" off, "ff000000 7f7f")
            // to each lamp, with the power command first when `power_on` is set. No state is tracked.
            void lamp_raw(const std::vector<int32_t> &light_ids, const std::string &data_hex, bool power_on);
            // Blinks lamps off/on `times` times, then sends the last state this bridge sent (a lamp with none since restart ends off). At most
            // IDENTIFY_JOBS_MAX calls wait; more are refused.
            void lamp_identify(const std::vector<int32_t> &light_ids, int32_t times);
            // Replaces the lamp list: one lamp per line, "id<TAB>kind<TAB>type_code<TAB>name". Lines that do
            // not parse are skipped; at most 64 lamps, names cut to 40 bytes (Home Assistant does the same). Stored in flash when store_lamps is on, so a screen works without HA.
            void set_lamps(const std::string &spec);
            const std::vector<LampInfo> &get_lamps() const { return lamps_; }
            const LampInfo *find_lamp(uint8_t id) const;
            // For texts: the name in the lamp list, else that of its light entity, else "light 9".
            std::string lamp_name(uint8_t id) const;
            LampState get_lamp_state(uint8_t id) const { return lamp_states_[id]; }
            // "count:crc32" of the lamp list, so Home Assistant can tell whether it has to send it again.
            std::string lamp_list_signature() const;
            void add_on_lamp_state_callback(std::function<void(uint8_t, const LampState &, int32_t)> &&cb)
            {
                lamp_state_callbacks_.add(std::move(cb));
            }
            void add_on_lamps_changed_callback(std::function<void()> &&cb) { lamps_changed_callbacks_.add(std::move(cb)); }
            void set_store_lamps(bool store) { store_lamps_ = store; }
            void set_lamp_list_sensor(text_sensor::TextSensor *sensor) { lamp_list_sensor_ = sensor; }
            // Built-in list (YAML `lamps:`), used until Home Assistant sends one or one is stored in flash.
            void add_default_lamp(uint8_t id, uint8_t kind, uint16_t type_code, const std::string &name)
            {
                default_lamps_.push_back(LampInfo{id, kind, type_code, name});
            }

            // --- pairing (fastcon_pairing.cpp; the scanner: fastcon_scan.cpp) ---
            // Pairs reset lamps the way the brMesh app does: broadcast a discovery request, answer each
            // lamp that replies with its new light ID and this controller's mesh key (encrypted with
            // the key the lamp sent), and wait for the lamp's heartbeat from that ID.
            // `light_ids` are the IDs the lamps may get, in order; the caller knows which are free.
            // `known_lamps` lists device IDs (12 hex digits, comma separated) of lamps the caller already
            // has: these are ignored.
            // `only_devices` (same format): when set, only these lamps are paired; every other lamp is ignored.
            // Refused (nothing starts) when: the key ring holds more than one key and neither list is given
            // (so only the lamps you mean are paired), or a light ID is in the lamp list, pinned to a key other than the active one, or known (a YAML light entity, or ever commanded) while
            // on a key other than the active one (no number: the base key), unless `force`.
            void start_pairing(const std::vector<int32_t> &light_ids, int32_t seconds,
                               const std::string &known_lamps = "", const std::string &only_devices = "",
                               bool force = false);
            // Pairs exactly one lamp (its 12-digit device ID) as `light_id`; `force` allows a light ID in use.
            void pair_device(int32_t light_id, int32_t seconds, const std::string &device_id, bool force);
            void stop_pairing();
            // Stops pairing and forgets the lamps found, so the status sensor reads "off|".
            void clear_pairing();
            // A YAML light entity drives this light ID: it counts as known (pairing/forget_key guards) from setup.
            void add_light_entity(uint8_t id);
            // What the lamps of the group lights show (fastcon_light_board.h).
            LightBoard &light_board() { return light_board_; }
            void note_entity_on(uint8_t id, bool on) { entity_on_.set(id, on); }
            // A group light's change for these lamps: one temporary-group command, or one command per lamp if there is a
            // group_problem(). `type_code`: their device type, for lamps the lamp list has none for (0 = unknown).
            // `stored_group`: the BRMesh group stored in all of these lamps, used instead of a temporary one (0 = none).
            void group_light_set(const std::vector<uint8_t> &ids, uint8_t kind, uint16_t type_code,
                                 const light::LightColorValues &values, bool supports_cwww, uint8_t stored_group = 0);
            // Why these lamps can't get one command for all of them; empty if they can.
            std::string group_problem(const std::vector<uint8_t> &ids, uint16_t type_code) const;
            // How often a lamp must have heard that it is not in a temporary group before the group's command goes out.
            void set_group_selects(uint8_t n)
            {
                group_selects_ = n;
                queue_.set_selects(n);
            }
            bool has_light_entity(uint8_t id) const { return (entity_ids_[id >> 3] >> (id & 7)) & 1; }
            bool is_pairing() const { return pairing_; }
            // Pairing modes (`pairing_mode:`, fastcon_pairing_mode.h). nullptr = not configured: nothing changes.
            void set_pairing_mode(PairingModeHooks *mode) { pairing_mode_ = mode; }
            // Lamp slots (`lamp_slots:`): lamps added without a new firmware, see fastcon_slots.h. nullptr = not configured.
            LampSlots *slots() const { return slots_; }
            void set_slots(LampSlots *slots, LampSlotHooks *hooks) { slots_ = slots; slot_hooks_ = hooks; }
            // The lamp with this device ID in the lamp slots, nullptr = none (or no slots). Valid until the list changes.
            const LampSlot *lamp_slot_of(const std::array<uint8_t, 6> &did) const
            {
                if (slots_ == nullptr || did == std::array<uint8_t, 6>{})  // zeros: not known
                    return nullptr;
                for (const auto &lamp : slots_->list())
                    if (lamp.did == did)
                        return &lamp;
                return nullptr;
            }
            // The restart after a change of the lamp slots waits while one of these returns true, for a limited time.
            // `lamp`: somebody is adding a lamp, which may take minutes. Else: a command is under way.
            void add_restart_hold(std::function<bool()> &&hold, bool lamp = false)
            {
                restart_holds_.push_back({std::move(hold), lamp});
            }
            bool restart_held(bool lamp) const
            {
                return std::any_of(restart_holds_.begin(), restart_holds_.end(),
                                   [lamp](const RestartHold &h) { return h.lamp == lamp && h.holds(); });
            }
            // Pairing still has something to do: a light ID nobody took yet, or a lamp that has not confirmed.
            bool pairing_waits() const;
            // The lamp slots restart the bridge right now.
            void restarting();
            // The key number a light ID was given (a pairing, set_light_kvno), 0 = none: it is on the base key.
            uint8_t assigned_kvno(uint8_t id) const { return light_kvno_[id]; }
            bool has_key(uint8_t kvno) const { return key_slot_(kvno) != nullptr; }
            // Any key at all. Once true it stays true: the active key can't be forgotten.
            bool has_key() const { return !key_ring_.empty(); }
            // Why an action is refused without a key. Programs look for "no_key".
            static constexpr const char *NO_KEY = "no_key: this bridge has no mesh key yet, give it one with fastcon_set_key";
            // The key number that lamps without a number of their own are on.
            uint8_t base_kvno() const { return base_kvno_(); }
            // Only in the start that replaced the ring for a new YAML key, where that key was in the ring already, or that
            // dropped a stored 00000000: the number
            // this light ID had, if its key is gone now, else 0. ID 0: the same for lamps without a number of their own.
            uint8_t dropped_kvno(uint8_t id) const { return dropped_kvno_.empty() ? 0 : dropped_kvno_[id]; }
            // The lamp slots could not save which lamps were on a dropped key. Until they have, the stored ring stays as it is: with
            // it, the next start finds out the same again. Without it, a lamp on the old base key would follow the new key.
            void hold_key_ring();
            void release_key_ring() { keys_held_ = false; }
            bool is_pairing_lamps() const { return pairing_ && !listen_only_; }  // not a listen
            // Scan sharing with another component (elk_bledom's MELK scan; wired by components/elk_bledom/__init__.py). Both use the
            // one Bluedroid scanner, with their own parameters, so only one scans at a time:
            // - scan_busy_reason(): why FastCon has a scan (pairing, listen, pairing watch), or nullptr when it has
            //   none. The other component refuses to start while this is set.
            // - set_external_scan_busy(): true while the other component scans. Then start_pairing, listen and the
            //   listen after a query (listen_for_replies_) are refused with a log line (a query itself still goes
            //   out, its replies are not heard), and the pairing watch does not start its scan until it is false.
            const char *scan_busy_reason() const;
            void set_external_scan_busy(std::function<bool()> &&f) { external_scan_busy_ = std::move(f); }
            bool external_scan_busy_now_() const { return external_scan_busy_ && external_scan_busy_(); }
            // Advertiser sharing with another component (components/bridge_link). FastCon owns the one legacy advertiser:
            // - advertiser_free(): nothing is on air, queued or being waited for. Only then may the other one advertise.
            // - set_before_advert(): called right before each FastCon frame is given to the stack, so the other one can
            //   stop its advert first. Never set without such a component; the frame and its timing are the same.
            bool advertiser_free() const { return adv_state_ == AdvertiseState::IDLE && !quiet_ && is_queue_empty(); }
            void set_before_advert(std::function<void()> &&f) { before_advert_ = std::move(f); }
            // For the bridge link's secondary: a status query (kind 0) plus a listen of `seconds`. False, with nothing
            // sent, while pairing runs or the other component scans (the replies could not be heard), or without a mesh key.
            bool query_and_listen(const std::vector<int32_t> &light_ids, int32_t seconds);
            // A command for this light was put on air at or after millis() time `since`.
            bool light_aired_since(uint8_t id, uint32_t since) const { return queue_.light_aired_since(id, since); }
            // During a reply callback: the RSSI of the advert it came in, 0 when not known.
            int current_reply_rssi() const { return cur_advert_ != nullptr ? cur_advert_->rssi : 0; }
            // Within the same callbacks: its checksum matched, but under another key than the one the lamp is listed on.
            bool current_reply_other_key() const { return reply_other_key_; }
            void set_pairing_sensor(text_sensor::TextSensor *sensor) { pairing_sensor_ = sensor; }
            // Called by esp32_ble for every advertisement heard while scanning.
            void gap_scan_event_handler(const esp32_ble::BLEScanResult &scan_result);
            void gap_event_handler(esp_gap_ble_cb_event_t event, esp_ble_gap_cb_param_t *param);

            // Diagnostic: asks lamps for their state the way BroadLink's SDK can (the brMesh app
            // doesn't use it): an 18-byte
            // "new protocol" command, type 5, forwarded. Answers, if the lamps send any, show up in
            // the LISTEN log while pairing/listening is on. `kind` is the SDK's query byte (default 15).
            //
            // Byte 2 of the query is `kind & 0xff`. BroadLink's newer batch-query engine fills that byte with its
            // maximum-delay setting (default 255), most likely the window lamps spread their replies over (unverified).
            // A `kind` below 16 also makes a reply of that kind count as the answer for the query retries.
            void query_state(const std::vector<int32_t> &light_ids, int32_t kind);
            // query_listen (off by default): query_state also listens this many seconds for the replies (1..30;
            // 0 = off, the replies are then heard only while a listen or verify_key runs).
            void set_query_listen(uint32_t seconds) { query_listen_s_ = std::min<uint32_t>(seconds, QUERY_LISTEN_MAX_S); }
            static constexpr uint32_t QUERY_LISTEN_MAX_S = 30;
            // Measurement (fastcon_linkstats.cpp): the same as lamp_set / query_state, but every frame is sent with
            // the header's forward (relay) flag cleared, so lamps that hear it are asked not to relay it. RGBW lamps
            // didn't relay the status queries tried; for light commands that was not measured. A query's retries keep
            // the flag it was sent with.
            void lamp_set_direct(const std::vector<int32_t> &light_ids, bool on, int32_t brightness, int32_t red,
                                 int32_t green, int32_t blue, int32_t warm, int32_t cold);
            void query_state_direct(const std::vector<int32_t> &light_ids, int32_t kind);
            // Per-light link statistics in RAM (fastcon_linkstats.h): status queries on air while the bridge listens,
            // answers and their latency, reply RSSI and source addresses. link_stats logs one LINK line per light
            // (all tracked lights when `light_ids` is empty) and calls the on_link_stats callbacks for each.
            void link_stats(const std::vector<int32_t> &light_ids);
            void link_stats_reset();
            LinkStatsReport link_stats_report(uint16_t light) const;
            const LinkStatsTable &get_link_stats() const { return link_stats_; }
            void add_on_link_stats_callback(std::function<void(const LinkStatsReport &)> &&cb)
            {
                link_stats_callbacks_.add(std::move(cb));
            }
            // --- delivery manager (fastcon_delivery.cpp, opt-in `delivery:`) ---------------------------------------
            // With it on, every lamp_set becomes one tracked delivery per light: sent direct (forward=0) first, then a
            // status query for the light while listening; a state reply showing the asked state confirms it (any
            // reply counts, never matched by sequence number); one showing neither that nor the state from before
            // the command ends it as "overridden" (changed elsewhere); otherwise the command is sent again, often at
            // first, then rarely (DeliveryTiming), with forward=1 once direct_window is over. Off: nothing here runs or
            // is sent.
            void set_delivery(bool on) { delivery_on_ = on; }
            bool delivery_enabled() const { return delivery_on_; }
            void set_delivery_timing(uint32_t fast_interval_ms, uint32_t fast_phase_ms, uint32_t slow_interval_ms,
                                     uint32_t give_up_ms, uint32_t fast_max_gap_ms = DeliveryTiming{}.fast_max_gap_ms)
            {
                delivery_timing_ =
                    DeliveryTiming{fast_interval_ms, fast_phase_ms, slow_interval_ms, give_up_ms, fast_max_gap_ms};
            }
            void set_delivery_direct_window(uint32_t ms) { delivery_direct_window_ms_ = ms; }
            void set_delivery_relay_memory(uint32_t ms) { delivery_relay_memory_ms_ = ms; }
            void set_delivery_listen(uint32_t seconds) { delivery_listen_s_ = std::max<uint32_t>(1, std::min<uint32_t>(seconds, 10)); }
            // Lights that never read back: sent `repeats` times with forward=1, then "unconfirmed" (no queries).
            void add_delivery_no_readback(uint8_t id) { delivery_no_readback_[id >> 3] |= static_cast<uint8_t>(1u << (id & 7)); }
            void set_delivery_no_readback_repeats(uint8_t n) { delivery_nrb_repeats_ = n < 1 ? 1 : n; }
            // Logs one DELIVERY line per pending delivery and per recently finished one (light IDs; empty = all) and
            // calls the on_delivery callbacks with event "status".
            void delivery_status(const std::vector<int32_t> &light_ids);
            // Cancels the pending deliveries of these lights (empty = all). Frames already queued still go out.
            void delivery_cancel(const std::vector<int32_t> &light_ids);
            void add_on_delivery_callback(std::function<void(const DeliveryReport &)> &&cb)
            {
                delivery_callbacks_.add(std::move(cb));
            }
            size_t delivery_pending() const { return deliveries_.size(); }
            uint32_t delivery_give_up_ms() const { return delivery_timing_.give_up_ms; }
            // For the light entity of one lamp (fastcon_light_delivery.cpp). confirm_light: `confirm: true` for this ID.
            // light_queued: the frames of a change of its entity were just queued. `data`: the light data; `power`: the
            // power command was among them; `effect`: an ESPHome effect runs.
            void confirm_light(uint8_t id) { confirm_lights_.set(id); }
            void light_queued(uint8_t id, uint8_t kind, const std::vector<uint8_t> &data, bool power, bool effect);
            // This reply shows that someone else changed a light whose command is pending; the delivery ends with it.
            bool light_changed_elsewhere(uint8_t id, const FastconReportedState &got) const;
            // --- lamp reports and this bridge's own readback (fastcon_report.cpp) -----------------------------------
            // on_lamp_report: what a lamp last said, next to what it was told. Kept in RAM only while a callback or
            // readback is configured. docs/protocols/fastcon.md "Lamp reports".
            void add_on_lamp_report_callback(std::function<void(const LampReport &)> &&cb);
            void add_on_light_entity_callback(std::function<void(const LightEntityReport &)> &&cb)
            {
                entities_on_ = true;
                light_entity_callbacks_.add(std::move(cb));
            }
            // Sends every light entity (on_light_entity), then the reports of these lamps again (empty = all), one event per
            // 50 ms. Works without reports too: then only the light entities.
            void lamp_report(const std::vector<int32_t> &light_ids);
            // The same for all lamps, after a client connected: nobody asked for it, so if it is all off it says nothing.
            void announce();
            // Asks the lamps of this bridge's lights for their state (fastcon_readback.h). Off unless called.
            void set_readback(uint32_t settle_ms, uint32_t poll_ms);
            // After a start: asks the lamps of lights with state_from_replies for their state (fastcon_startup.cpp). Off
            // unless called, before the lights' setup.
            void set_ask_after_start(bool on);
            void startup_add_light(uint8_t id);
            // The light entity took over what the lamp said.
            void startup_heard(uint8_t id) { if (startup_) startup_->heard(id); }
            // The light entity shows the newest command: it sent it, or took it over from a group light.
            void startup_shown(uint8_t id) { if (startup_) startup_->shown(id); }
            // False: since the start the lamp neither answered nor got a command, so its light shows only what was restored.
            bool state_known(uint8_t id) const { return !startup_ || startup_->known(id) != StartupAsk::Known::NO; }
            // Answers this soon after a command never count while this bridge asks after a start, whatever state_reply_hold.
            uint32_t startup_hold() const;
            void set_not_heard_sensor(text_sensor::TextSensor *s) { not_heard_sensor_ = s; }
            bool asks_after_start() const { return startup_ != nullptr; }
            // While any of these returns true, no question after a start begins: an open pairing offer, or a command that
            // waits for the other bridge.
            void add_startup_wait(std::function<bool()> &&busy) { startup_wait_.push_back(std::move(busy)); }
            // For the bridge link: has the other bridge ask these lamps. Used while `elsewhere` (set_readback_elsewhere) is true.
            void set_ask_elsewhere(std::function<void(const uint8_t *, size_t)> &&ask) { ask_elsewhere_ = std::move(ask); }
            // For a component that sends a stream (a show, WLED): for `ms` from now, at most an hour, this bridge asks
            // nothing by itself: no readback, no delivery queries, nothing for the bridge link, and retries of earlier
            // queries end. Call it again to go on; it never shortens a longer hold. Commands and queries started by an
            // action still go out.
            void hold_asking(uint32_t ms);
            bool asking_held() const
            {
#ifdef USE_LIGHT_SHOWS
                if (show_running_)
                    return true;
#endif
                return holding_;
            }
            // A state reply can tell white from a color. Not for a lamp known to be of another type than RGBW or RGBCW, whose
            // layout is not known. The type is the lamp list's, else its heartbeat's, else its group light's type_code.
            bool white_readable(uint8_t light) const;
            // For an event to Home Assistant that can wait: may it go now? False: keep it and ask again in the next loop
            // pass. Always true while there is enough memory (fastcon_event_room.h).
            bool event_room(EventRoom::Kind kind);
            // Every light entity registers itself; `describe` fills in its report, false = leave it out.
            void add_light(std::function<bool(LightEntityReport &)> &&describe) { lights_.push_back(std::move(describe)); }
            // The lamp is in a light entity, its own or a group's.
            bool in_light(uint8_t id) const;
            // The light data the next queueCommand() asks a lamp for: what its answers are checked against. Must live until
            // that call returns.
            void expect_next(const std::vector<uint8_t> &light_data) { queue_expect_ = &light_data; }
            // What a light entity shows after a restart: expected until the first command. Nothing is sent.
            void lamp_shown(uint8_t id, const std::vector<uint8_t> &light_data);
            // For the bridge link. While `elsewhere` is true the lamps are asked over the link, so this bridge's readback
            // does not; `pending(light)`: a question over the link is planned (may be empty).
            void set_readback_elsewhere(std::function<bool()> &&elsewhere, std::function<bool(uint8_t)> &&pending)
            {
                asked_elsewhere_ = std::move(elsewhere);
                pending_elsewhere_ = std::move(pending);
            }
            // The other bridge asks these lamps now.
            void remote_question(const uint8_t *ids, size_t count);
            // An answer the other bridge heard, with the signal it measured (0 = unknown). `fresh`: the question was asked
            // after the newest command.
            void remote_answer(uint8_t light, const std::vector<uint8_t> &data, int rssi, bool fresh);
            // The lamp has answered since the newest command to it. Always false with reports off.
            bool lamp_answer_current(uint8_t light) const;
            static const size_t DELIVERY_MAX = 32;          // pending deliveries (one per light); oldest evicted
            static const size_t DELIVERY_RECENT_MAX = 16;   // finished ones kept for delivery_status
            static const size_t DELIVERY_MEMORY_MAX = 32;   // per-light memory (direct worked? silent streak)
            static const size_t DELIVERY_SEEN_MAX = 16;     // recent reply bursts (light, sequence number)
            static const uint32_t DELIVERY_BURST_MS = 3000; // a reply copy within this of the last one is a repeat
            static const uint8_t DELIVERY_SILENT_HINT = 3;  // failed deliveries without any reply before the hint
            static const size_t DELIVERY_FAST_MAX = 4;      // lights in the fast phase at once; others wait slow
            static const uint8_t DELIVERY_POWER_MAX = 2;    // power commands per turn-on and forward flag to a silent lamp
            static const uint8_t DELIVERY_SLICE_SENDS = 6;  // sends before a light lends its fast slot to one that waits
            static const uint8_t DELIVERY_EARLY_MAX = 2;    // mismatch-triggered early resends per delivery
            static const size_t DELIVERY_OWN_MAX = 8;       // earlier own commands that aired and a reply may still show
            static const uint32_t DELIVERY_PRE_MAX_AGE_MS = 10000;  // a "state before" older than this is unknown
            static const size_t DELIVERY_LAST_MAX = 32;     // lights whose last reported state is kept

            // Same query with byte 2 = `delay` (0..255; out of range: refused). Only state replies (kind 0 or 11)
            // count as the answer, whatever the delay value. For experiments with the reply window.
            void query_state_delay(const std::vector<int32_t> &light_ids, int32_t delay);
            // Passed as query_state's `kind`: byte 2 is the low byte, and no extra reply kind is expected.
            static const int32_t QUERY_DELAY_ONLY = 0x100;

            // --- lamp heartbeats: what a lamp says about itself (fastcon_heartbeat.cpp) ---
            // A lamp sends heartbeats after pairing and after a group/main-device change (not periodically). The
            // bridge decodes them while it scans (pairing, listen, verify_key's listen, pairing_watch) and keeps
            // the last one per light ID in RAM (not in flash; HA gets each one as an event and can keep it).
            //
            // Not authenticated: interview information only, never for a security decision.
            struct LampHeartbeat
            {
                uint16_t light{0};
                uint16_t type{0};  // device type from this session's pairing or the lamp list; 0 = unknown
                FastconHeartbeat hb;
                uint32_t seen_at{0};  // millis() of the last heartbeat heard from it
            };
            // When full, the unlisted light ID heard from longest ago makes room. Only when every record is a
            // listed lamp: a listed lamp's heartbeat replaces the oldest listed record, an unknown ID is dropped.
            static const size_t HEARTBEATS_MAX = 64;
            // The last heartbeat of a light ID (1..4095), or nullptr if none was heard since boot.
            const LampHeartbeat *get_lamp_heartbeat(uint16_t light_id) const;
            // Logs the stored heartbeat of each light ID and calls the lamp info callbacks (on_lamp_info) again.
            void lamp_info(const std::vector<int32_t> &light_ids);
            // light ID, device type (0 = unknown), version "family.factory.ability2.ability1.build", capabilities,
            // group. Called when a lamp's heartbeat is new or changed, and by lamp_info().
            void add_on_lamp_info_callback(
                std::function<void(uint16_t, uint16_t, const std::string &, const std::string &, uint8_t)> &&cb)
            {
                lamp_info_callbacks_.add(std::move(cb));
            }
            // Diagnostic: SDK "batch" control: one 12-byte
            // command addressed to up to 5 lamps (header 0x07), split into chunks of 5. `data_hex` is the
            // light data as for a single lamp (e.g. "80" = power on, "00" = off).
            void batch_command(const std::vector<int32_t> &light_ids, const std::string &data_hex);
            // Diagnostic: SDK temporary group 253 over any set of
            // lamps (13-byte bitmap from the lowest ID), then one group command with `data_hex`.
            void temp_group_command(const std::vector<int32_t> &light_ids, const std::string &data_hex,
                                    int32_t device_type);
            // Diagnostic: scan and log every FastCon frame for `seconds`, sending nothing (pairing mode
            // without discovery requests or replies).
            void listen(int32_t seconds);
            // Diagnostic: one single-lamp command (as the light entities send it, one sequence number)
            // queued `copies` times back to back, so it stays on air longer (the app holds ~3 s).
            void unicast_hold(int32_t light_id, const std::string &data_hex, int32_t copies);
            // Test-only raw old-protocol inner payload; refused unless allow_persistent_commands (any command type,
            // stored settings included, can be built). Light IDs 1..4095.
            void send_inner(int32_t light_id, const std::string &inner_hex, int32_t copies);

            // --- SDK commands the app has and the bridge lacked (fastcon_commands.h, fastcon_sdk.cpp) -----------
            // Effects the lamp runs itself. preset = an app preset name (fastcon_commands.cpp) or empty to use
            // steps_hex (step bytes C<<4|W<<3|G<<2|R<<1|B). speed 1..101.
            void effect(const std::vector<int32_t> &light_ids, const std::string &preset, const std::string &steps_hex,
                        int32_t speed, bool jump);
            void effect_group(int32_t group, const std::string &preset, const std::string &steps_hex, int32_t speed,
                              bool jump);
            // colors_hex: rrggbb per colour (v1 up to 4, v2 up to 3); version 1 or 2; lightness only for v2.
            void rgbcw_mode(const std::vector<int32_t> &light_ids, const std::string &colors_hex, int32_t speed,
                            bool jump, int32_t version, int32_t lightness);
            void music(int32_t group, int32_t level, int32_t red, int32_t green, int32_t blue);
            void room_scene_run(int32_t scene_id);
            // Refused unless allow_persistent_commands (raw bytes are not checked). Use time_sync().
            void time_sync_raw(const std::string &info_hex);
            // Set the clock of every lamp on key `kvno` (0 = on every key in use) to this local time. The frame is
            // relayed and has no address, so all lamps on that key take it. The clock is not stored: lamps lose it
            // without power. False if the time or the key is refused or nothing was queued. The caller vouches for the
            // time; clock_set_now and clock_tick check that a time source confirmed it.
            bool time_sync(const ClockTime &local, int32_t kvno);
            // Automatic clock setting (fastcon_clock.h ClockKeeper), off until clock_keep(true, ..).
            void clock_keep(bool on, int32_t kvno);
            // time_sync() now, clock_keep on or off, but only if the bridge is sure of its time (ClockKeeper).
            bool clock_set_now(int64_t epoch, const ClockTime &local, int32_t kvno);
            void clock_synced(int64_t epoch) { clock_keeper_.synced(epoch); }  // the bridge's own time was just set
            // Call every few seconds with the bridge's time. True when it queued a clock command.
            bool clock_tick(int64_t epoch, int32_t offset_s, const ClockTime &local);
            // The BRMesh group the lamp named in its last checksummed reply (0 = none), -1 = not heard since start.
            int32_t reply_group(int32_t light_id) const
            {
                return light_id >= 1 && light_id <= 255 ? reply_group_[light_id] : -1;
            }
            // Queries: the bridge listens for `listen_seconds` so replies are decoded and logged (REPLY lines).
            void timer_query(int32_t light_id, int32_t local_time, int32_t listen_seconds);
            void alexa_query(const std::vector<int32_t> &light_ids, int32_t listen_seconds);
            void history_query(int32_t light_id, int32_t index, int32_t listen_seconds);
            void color_timer_query(int32_t light_id, int32_t listen_seconds);
            // Timers stored in a lamp (fastcon_timers.cpp; lamps with the color_timer capability, 3 slots). One command at
            // a time; the result goes to on_timers: "ok" (with the list the lamp reported), "no_answer" (nothing was
            // written), "not_confirmed" (written, but the lamp never reported the change) or "refused" (nothing was sent).
            void timers_read(int32_t light_id);
            // Refused unless allow_persistent_commands is true. Slot 1..3; the other slots stay as they are.
            void timer_set(int32_t light_id, int32_t slot, const std::string &time, bool on, bool daily, int32_t brightness,
                           int32_t red, int32_t green, int32_t blue, int32_t warm, int32_t cold);
            void timer_clear(int32_t light_id, int32_t slot);
            void add_on_timers_callback(std::function<void(int32_t, const std::string &, const ColorTimerList &)> &&cb)
            {
                timers_callbacks_.add(std::move(cb));
            }
            // Commands that change stored lamp state; refused unless allow_persistent_commands is true.
            // command: slow_rise, slow_rise_group, alexa_set, history_clear, config_lock, power_cut, atom_switch,
            // set_group, room_scene_save, room_scene_delete, delayed_operation.
            void lamp_config(const std::string &command, int32_t light_id, int32_t arg, int32_t value,
                             const std::string &data_hex);
            void set_allow_persistent_commands(bool allow) { allow_persistent_ = allow; }
            void add_on_reply_callback(std::function<void(uint16_t, uint8_t, const std::vector<uint8_t> &)> &&cb)
            {
                reply_callbacks_.add(std::move(cb));
            }
            // Same replies, with `strong`: true when the header checksum matched under a stored key ("check=sum"),
            // false for a "weak" reply accepted only because that light was queried (fastcon_sdk.cpp).
            void add_on_reply_check_callback(
                std::function<void(uint16_t, uint8_t, const std::vector<uint8_t> &, bool)> &&cb)
            {
                reply_check_callbacks_.add(std::move(cb));
            }
            // A checksummed reply another bridge of the same mesh heard (bridge_link): for the light entities only. It
            // is no answer to this bridge's own queries and counts in none of its statistics.
            void remote_reply(uint8_t light, uint8_t kind, const std::vector<uint8_t> &data)
            {
                reply_check_callbacks_.call(light, kind, data, true);
            }
            // Another bridge commands these lights now: drop what this one still has queued for them, and stop asking about
            // them. The other lights of a group that has not gone out yet get it as a smaller group. 0 = a stored group or
            // the whole mesh: which lights is unknown, so commands that have not gone out yet still go out, once.
            void cancel_lights(const std::vector<uint8_t> &lights);
            // A command that replaces this light's state was queued (0 = possibly any light). Unlike light_commanded: for
            // every such command, not once per loop pass, and not for commands that change a lamp's settings.
            void add_on_light_state_replaced_callback(std::function<void(uint8_t)> &&cb)
            {
                light_state_replaced_callbacks_.add(std::move(cb));
            }
            // The light's last power command may have been cancelled or dropped from a full queue, or another bridge may have switched it: the next "on"
            // must carry the power command whatever this bridge remembers. Light entities and lamp_set each remember on/off
            // by themselves, so either one's "off" sets it for the other. An identify job may have left it off, too: the
            // command that asks ends the job. Reading clears it.
            void drop_older_power(const std::vector<uint8_t> &lights, uint32_t mark) { this->queue_.drop_older_power(lights, mark); }
            uint32_t last_order() const { return this->queue_.last_order(); }
            void set_power_needed(uint8_t id, bool needed) { this->power_needed_.set(id, needed); }
            bool power_needed(uint8_t id) const { return this->power_needed_[id]; }
            bool power_unsent(uint8_t id) const { return this->queue_.power_unsent_for_light(id); }
            bool take_power_needed(uint8_t id)
            {
                this->identify_commanded_({id});
                const bool needed = this->power_needed_[id];
                this->power_needed_.reset(id);
                return needed;
            }
            // send_from of the light entities (fastcon_route.h); nullptr without a linked bridge.
            void set_lamp_router(LampRouter *router) { lamp_router_ = router; }
            LampRouter *lamp_router() const { return lamp_router_; }
            // Chooses the bridge for this light's commands: "this", "other", or "default" (as the YAML says). Kept over a
            // restart. Answers with a light entity event, also when it refuses (fastcon_send_from.cpp).
            void send_from(int32_t light_id, const std::string &from);
            void send_from_restore(uint8_t light_id);  // for a light that has just joined the router
            // A choice belongs to the lamp, not to its number (fastcon_lamp_slots.cpp). Both count at once and are stored.
            void send_from_forget(uint8_t light_id) { this->send_from_move(light_id, light_id); }  // its lamp is gone
            void send_from_move(uint8_t from, uint8_t to);  // the lamp has a new number; the old one is free again
            void send_from_flush();  // to flash now, if anything changed
            // Called once per light ID per loop pass when a command for it is queued (0 = a group or whole-mesh
            // command, i.e. possibly every light). Status queries and pairing packets are not commands.
            void add_on_light_commanded_callback(std::function<void(uint8_t)> &&cb)
            {
                light_commanded_callbacks_.add(std::move(cb));
            }
            // A new command for this light went to the other bridge instead: from its own entity or the link's lamp_set.
            void add_on_light_given_elsewhere_callback(std::function<void(uint8_t)> &&cb)
            {
                light_given_elsewhere_callbacks_.add(std::move(cb));
            }
            void light_given_elsewhere(uint8_t id) { light_given_elsewhere_callbacks_.call(id); }
            bool in_show(uint8_t id) const
            {
#ifdef USE_LIGHT_SHOWS
                return show_running_ && show_lights_[id];
#else
                return false;
#endif
            }
            // For the handlers of the two callbacks above: this is the delivery manager sending the light's last command
            // again, not a new one.
            bool command_is_resend() const { return notifying_resend_; }
            // True while a command for this light (or a group/whole-mesh command) is still queued, or one went on
            // air less than `hold_ms` ago: a status reply heard now may predate it.
            bool light_recently_commanded(uint8_t id, uint32_t hold_ms) const
            {
#ifdef USE_LIGHT_SHOWS
                if (show_shows_(id, hold_ms))
                    return true;  // what the lamp reports is the show, not its state
#endif
                return queue_.light_recently_commanded(id, millis(), hold_ms);
            }
            // The same, but once the delivery manager sends a command again, only its first send counts: a lamp that has
            // not taken the command by then answers with its state just the same.
            bool light_command_settling(uint8_t id, uint32_t hold_ms) const;
            // This light's entity ignores state replies for `hold_ms` after a command: until then they answer no question.
            void set_reply_hold(uint8_t id, uint32_t hold_ms) { reply_hold_[id] = hold_ms + 1; }
#ifdef USE_LIGHT_SHOWS
            // --- light shows (fastcon_show.cpp; the player: components/light_shows) ---
            // The source is asked for a frame only when nothing else is queued, so every other command goes first and a
            // stopped show leaves nothing behind in the queue.
            void set_show_source(ShowSource *source) { show_ = source; }
            // From here on lamps are asked nothing, no delivery is sent again or gives up, and no pairing or listening
            // starts. False with a reason if pairing runs.
            bool show_begin(const std::vector<uint8_t> &ids, const char **why);
            void show_end();
            // After show_end(): what the lamps got back. From here on that is what they were told.
            void show_gave_back(const std::vector<std::pair<uint8_t, std::vector<uint8_t>>> &lamps);
            bool show_running() const { return show_running_; }
            // Frames of a show. `ids` in order, all on one key, at most 103 between the lowest and the highest.
            std::vector<uint8_t> show_select_frame(const std::vector<uint8_t> &ids);
            std::vector<uint8_t> show_group_frame(const std::vector<uint8_t> &ids, const std::vector<uint8_t> &data,
                                                  uint16_t device_type);
            // A show's selector went on air: lamps it named follow the next temporary group too, until they hear a
            // selector that leaves them out.
            void show_selected(const std::vector<uint8_t> &ids);
            uint8_t group_selects() const { return group_selects_; }
            // What a light entity or group light shows, for ShowSource::light_data.
            void show_values(uint8_t id, uint8_t kind, const light::LightColorValues &values, bool supports_cwww);
            // A linked bridge got this lamp_set from here and sends it (-1 = not given). For ShowSource::light_data too:
            // the lamp must not get back what it showed before that.
            void show_lamp_elsewhere(uint8_t id, bool on, int32_t brightness, int32_t red, int32_t green, int32_t blue,
                                     int32_t warm, int32_t cold);
#endif
            static const uint32_t TARGET_SDK = 0x114;
            static const size_t SDK_IDS_MAX = 64;  // light IDs per SDK call (one frame each)
            bool listen_only_{false};
            bool listen_own_{false};  // see listen_for_replies_
            bool listen_until_answered_{false};  // started by query_listen: ends once every lamp asked has answered
            // state_reply_hold in ms, plus 1, of each light entity that follows the replies (by light ID; 0 = none does)
            std::array<uint32_t, 256> reply_hold_{};
            static const uint32_t TARGET_UNICAST_HOLD = 0x113;
            static const uint32_t TARGET_QUERY = 0x110;
            static const uint32_t TARGET_BATCH = 0x111;
            static const uint32_t TARGET_TEMP_GROUP = 0x112;

            // Scheduler key of the pairing packets (discovery request and replies).
            static const uint32_t TARGET_PAIRING = 0x102;
            // Scheduler keys of query retries (one per retry entry): sent only when no other target has packets.
            static const uint32_t TARGET_QUERY_RETRY_BASE = CommandQueue::RETRY_TARGET_BASE;
            static bool is_query_retry_target(uint32_t target) { return CommandQueue::is_retry_target(target); }

        protected:
            // Lamp-agnostic control state (fastcon_lamps.cpp).
            void lamps_setup_();
            void lamps_loop_(uint32_t now);
            void lamps_publish_();
            void lamps_save_();
            bool lamps_set_by_api_{false};  // a list (possibly empty) came from Home Assistant
            std::vector<uint8_t> lamp_data_(uint8_t kind, const LampState &st) const;
            // What a group light says about its lamps (the lamp list's device types come first).
            struct GroupHint
            {
                uint8_t kind{0};
                uint16_t type{0};
                uint8_t stored_group{0};
            };
            // What a lamp_set makes of the state before it. Below 0 = not given.
            static LampState lamp_next_state_(LampState st, bool on, int32_t brightness, int32_t red, int32_t green,
                                              int32_t blue, int32_t warm, int32_t cold);
            // lamp_set's body; `direct`: its frames go out with forward=0 (the state callbacks run after, relayed).
            // `hint`: from a group light.
            void lamp_set_(const std::vector<int32_t> &light_ids, bool on, int32_t brightness, int32_t red,
                           int32_t green, int32_t blue, int32_t warm, int32_t cold, int32_t source, bool direct,
                           const GroupHint *hint = nullptr);
            // Temporary group 253, or the group stored in the lamps: queues the group's packets, one group per key, as one
            // submission of `owner`.
            void temp_group_queue_(std::vector<uint8_t> ids, std::vector<uint8_t> power, const std::vector<uint8_t> &state,
                                   uint16_t device_type, uint32_t owner, uint8_t stored_group);
            // Its packets: per key the selector (not for a stored group), the power command and the state. If only some of the lamps get the power
            // command, it goes out first: to a group of just those, or lamp by lamp if they are few.
            std::vector<CommandQueue::Packet> temp_group_packets_(const CommandQueue::Group &group);
            std::vector<uint8_t> group_control_(uint8_t group, const std::vector<uint8_t> &data, uint16_t device_type);
            std::shared_ptr<const CommandQueue::Selector> selector_info_(uint8_t kvno, const std::vector<uint8_t> &ids,
                                                                         bool repeat) const;
            // The owner of a group command: the same lights always give the same one, so a newer call replaces an older one.
            static uint32_t ids_owner(const std::vector<uint8_t> &ids);
            std::vector<LampInfo> lamps_;
            std::vector<LampInfo> default_lamps_;
            std::array<LampState, 256> lamp_states_{};
            CallbackManager<void(uint8_t, const LampState &, int32_t)> lamp_state_callbacks_;
            CallbackManager<void()> lamps_changed_callbacks_;
            ESPPreferenceObject lamps_pref_;
            bool store_lamps_{false};
            text_sensor::TextSensor *lamp_list_sensor_{nullptr};
            struct IdentifyJob
            {
                std::vector<uint8_t> ids;
                int32_t steps_left{0};
                uint32_t next_at{0};
                bool started{false};
            };
            std::deque<IdentifyJob> identify_jobs_;
            std::deque<uint8_t> identify_now_;  // lights that still get the step being sent; the first is being sent
            static const size_t IDENTIFY_JOBS_MAX = 4;

            // Lamp reports and readback (fastcon_report.cpp).
            static const uint32_t TARGET_ASK = CommandQueue::RETRY_TARGET_BASE + 0x10000;
            static const uint8_t ASK_MAX = 8;  // lamps per question
            bool reports_on_{false}, entities_on_{false};
            std::unique_ptr<LampReports> reports_;
            std::unique_ptr<Readback> readback_;
            std::unique_ptr<StartupAsk> startup_;  // fastcon_startup.cpp
            bool startup_done_{false}, startup_told_{false};  // told: the latest question went to the other bridge
            std::vector<std::function<bool()>> startup_wait_;
            bool startup_waits_() const;
            std::function<void(const uint8_t *, size_t)> ask_elsewhere_;
            text_sensor::TextSensor *not_heard_sensor_{nullptr};
            void startup_setup_();
            void startup_loop_(uint32_t now);
            bool updating_() const;
#ifdef USE_OTA_STATE_LISTENER
            struct UpdateWatch : public ota::OTAGlobalStateListener
            {
                bool busy{false};
                void on_ota_global_state(ota::OTAState state, float progress, uint8_t error,
                                         ota::OTAComponent *component) override
                {
                    busy = state == ota::OTA_STARTED || state == ota::OTA_IN_PROGRESS || state == ota::OTA_COMPLETED;
                }
            };
            UpdateWatch update_watch_;
#endif
            CallbackManager<void(const LampReport &)> lamp_report_callbacks_;
            CallbackManager<void(const LightEntityReport &)> light_entity_callbacks_;
            std::vector<std::function<bool(LightEntityReport &)>> lights_;
            size_t entity_turn_{0}, entity_left_{0};  // the next light entity to report, and how many are left
            EventRoom event_room_;
            static EventRoom::Memory memory_now_();
            EventRoom::Memory (*memory_)(){&memory_now_};  // what is free now
            bool tight_told_{false};
            uint32_t tight_told_at_{0};
            bool light_entity_next_(uint32_t now);
            uint32_t entity_at_{0};
            bool entity_waits_{false};  // the next light is to be told and has no room yet
            const std::vector<uint8_t> *queue_expect_{nullptr};  // see expect_next()
            LampRouter *lamp_router_{nullptr};
            struct StoredSendFrom  // in flash; don't change the layout
            {
                uint8_t version;
                uint8_t reserved[3];
                uint8_t choice[256];  // by light ID: CHOICE_* (fastcon_route.h)
            };
            bool send_from_load_();  // false without a linked bridge
            void send_from_set_(uint8_t light_id, uint8_t choice);
            void send_from_save_();
            std::unique_ptr<StoredSendFrom> send_from_;
            ESPPreferenceObject send_from_pref_;
            bool send_from_unsaved_{false};
            uint32_t send_from_due_at_{0};
            std::function<bool()> asked_elsewhere_;
            std::function<bool(uint8_t)> pending_elsewhere_;
            bool any_command_{false};  // in the last second
            uint32_t any_command_at_{0};
            bool holding_{false};
            uint32_t hold_until_{0};
            uint8_t ask_ids_[ASK_MAX]{};
            uint8_t ask_count_{0};
            bool ask_open_{false};    // the question has not gone on air yet
            bool ask_listen_{false};  // the listen for its answers, until ask_until_ unless someone made it longer
            uint32_t ask_until_{0};
            LampReports *reports_table_();
            void report_setup_();
            void report_loop_(uint32_t now);
            void report_commanded_(const std::vector<uint8_t> &lights, const std::vector<uint8_t> *data, bool resend);
            // This bridge no longer hears answers: what it asked a moment ago counts as not asked, not as unanswered.
            void listen_over_();
            void report_question_(const std::vector<uint16_t> &lights, bool again);
            void report_answer_(uint8_t light, const std::vector<uint8_t> &data, uint8_t seq, uint8_t key = 0);
            bool report_pending_(uint8_t id) const;
            void readback_loop_(uint32_t now);
            void stop_asking_();
            void ask_drop_(uint32_t now);
            bool readback_elsewhere_() const { return asked_elsewhere_ && asked_elsewhere_(); }
            bool is_ask_target_(uint32_t target) const;
            bool routine_listen_() const
            {
                return pairing_ && listen_only_ && ask_listen_ && ask_until_ == pairing_until_;
            }
            // A listen that nobody asked for. Some come every minute, so the pairing status sensor stays as it is.
            bool own_listen_() const { return pairing_ && listen_only_ && listen_own_; }
            void delivery_hold_queries_();

            // Diagnostic frame builders (fastcon_diag.cpp).
            std::vector<uint8_t> diag_body_(uint8_t type, const std::vector<uint8_t> &payload);
            std::vector<uint8_t> diag_long_frame_(const std::vector<uint8_t> &body);
            // New-protocol body with the header's high-address nibble and forward flag set.
            std::vector<uint8_t> new_body_(uint8_t type, const std::vector<uint8_t> &payload, uint16_t high_addr,
                                           bool forward);
            bool send_sdk_(const cmd::Inner &inner);
            // Scheduler target of an SDK command: one slot per command name and addressee (light or group), so
            // a command never cuts the repeats of another command or of the same command for another lamp.
            static uint32_t sdk_target_(const cmd::Inner &inner);
            static const uint32_t TARGET_SDK_BASE = 0x100000;
            // own: nobody asked for it with an action (readback, a linked bridge, the delivery manager).
            void listen_for_replies_(int32_t seconds, bool until_answered = false, bool own = false);
            // True when the frame was decoded and logged as a REPLY: the raw LISTEN line is then left
            // out (the log must not reveal key material).
            bool handle_reply_(const uint8_t *frame, size_t len, uint8_t high);
            bool allow_persistent_{false};
            // Lamp timers (fastcon_timers.cpp). Main loop only.
            struct TimerJob
            {
                enum class Phase : uint8_t { READ, WRITE, ASK, VERIFY };
                bool active{false}, asked{false};
                Phase phase{Phase::READ};
                uint16_t light{0};
                uint8_t slot{0};  // 0 = only read
                uint8_t tries{0}, writes{0};
                uint8_t kvno{0};       // the key the last question went out under
                bool heard{false};     // the lamp answered the check, but the change was not in its list
                bool was_done{false};  // before the write the slot already held this timer, as one that has run
                uint32_t next{0};
                ColorTimer timer;
                std::vector<uint8_t> want;
            };
            bool timer_job_start_(const TimerJob &job);
            void timers_refused_(int32_t light_id, const char *why);
            void timer_ask_(uint32_t ms);
            void timer_change_(int32_t light_id, int32_t slot, const ColorTimer &timer);
            void timer_job_end_with_(const char *result, const ColorTimerList &list);
            void timers_loop_(uint32_t now);
            void timers_reply_(uint16_t light, uint8_t kvno, const std::vector<uint8_t> &data);
            TimerJob timer_job_;
            bool timer_job_ended_{false};
            uint32_t timer_job_end_{0};
            CallbackManager<void(int32_t, const std::string &, const ColorTimerList &)> timers_callbacks_;
            ClockKeeper clock_keeper_;
            bool clock_keep_{false}, clock_key_warned_{false};
            uint8_t clock_kvno_{0};
            std::array<int8_t, 256> reply_group_ = [] { std::array<int8_t, 256> a{}; a.fill(-1); return a; }();
            CallbackManager<void(uint16_t, uint8_t, const std::vector<uint8_t> &)> reply_callbacks_;
            CallbackManager<void(uint16_t, uint8_t, const std::vector<uint8_t> &, bool)> reply_check_callbacks_;
            // Which lights the packets queued now command (see CommandScope); 0 = every light.
            CallbackManager<void(uint8_t)> light_commanded_callbacks_;
            CallbackManager<void(uint8_t)> light_state_replaced_callbacks_;
            CallbackManager<void(uint8_t)> light_given_elsewhere_callbacks_;
            CommandQueue::Lights power_needed_{};
            bool settings_command_{false};  // the frame being queued changes a lamp's settings, not its light
            bool identify_sending_{false};  // the frames being queued are an identify job's own
            void identify_commanded_(const std::vector<uint8_t> &lights);
            std::vector<uint8_t> commanding_lights_;
            // Logs the payload only, never the encrypted frame (the log must not reveal key material).
            void diag_log_(const char *what, const std::vector<uint8_t> &payload);
            bool start_advertising_(const std::vector<uint8_t> &data);

            CommandQueue queue_;
            std::shared_ptr<CommandQueue::Group> queue_group_{};  // the group the frame being queued belongs to
            std::shared_ptr<const CommandQueue::Selector> queue_selector_{};  // set if it is that group's selector
            std::unique_ptr<CommandQueue::Lights> queue_asks_{};  // set if it is a question: the lights it asks
            uint8_t group_selects_{3};
            LightBoard light_board_;
            CommandQueue::Lights entity_on_{};  // lamps whose own light entity last commanded or heard them on
            // A group cancelled for some of its lights: the others get it as a smaller group, in its place in the order.
            void requeue_group_(const CommandQueue::Group &group, const CommandQueue::Lights &without, uint32_t order);
            void requeue_lights_(const CommandQueue::Group &group, uint32_t order);

            enum class AdvertiseState
            {
                IDLE,
                ADVERTISING,
                GAP
            };

            AdvertiseState adv_state_{AdvertiseState::IDLE};
            HighFrequencyLoopRequester fast_loop_;
            uint32_t state_start_time_{0};
            // The radio refused the last frame(s): try again after 25 ms, then ever later, at most 1.6 s apart.
            uint8_t adv_failures_{0};
            uint32_t refused_since_{0};  // the first of them
            // While the radio refuses frames, commands that set no light wait this long at most.
            static const uint32_t REFUSED_MAX_AGE_MS = 10000;
            void drop_stale_();
            static bool is_clock_target_(uint32_t target);
            uint32_t adv_failed_at_{0};
            uint32_t adv_retry_ms_() const { return 25u << std::min<unsigned>(this->adv_failures_ - 1u, 6); }
            uint32_t sent_count_{0};

            // Protocol implementation
            // A short frame of this type for this light, under the light's key.
            std::vector<uint8_t> short_frame_(uint8_t type, uint32_t light_id, const std::vector<uint8_t> &payload,
                                              bool forward = true);
            // Same, with the key and the key check byte given (pairing).
            std::vector<uint8_t> short_frame_with_key_(uint8_t type, uint32_t light_id,
                                                       const std::vector<uint8_t> &payload, bool forward,
                                                       const std::array<uint8_t, 4> &key, uint8_t key_check);
            // The sequence number for the next frame: 1 to 254 in turn, also across restarts (fastcon_sequence.h).
            uint8_t next_sequence_();
            uint8_t sequence_{0};  // 0: not started yet
            MessageNumbers numbers_;
            ESPPreferenceObject numbers_pref_;
            bool numbers_started_{false}, numbers_unsaved_{false};
            uint32_t numbers_tried_at_{0};
            static const uint32_t NUMBERS_QUIET_MS = 5000;   // flash is written only after this long without a frame,
            static const uint32_t NUMBERS_RETRY_MS = 60000;  // and again only this long after a write that failed.
            static const uint32_t NUMBERS_OVERDUE_MS = 60000;  // A bridge that is never quiet doesn't wait longer than this
            uint32_t numbers_due_at_{0};  // since when a write is due, 0 = none is
            void numbers_start_();
            void numbers_idle_(uint32_t now);
            bool numbers_save_(const MessageNumbers &numbers);
            // The number in a "these lamps are the group" message. Not the time since the start: a lamp could then take the
            // first selection after a restart for one it already has.
            uint16_t next_nonce_()
            {
                if (!nonce_started_)
                    nonce_ = static_cast<uint16_t>(random_uint32());
                nonce_started_ = true;
                return ++nonce_;
            }
            uint16_t nonce_{0};
            uint32_t forgot_at_{0};  // CommandQueue::forget_old
            bool nonce_started_{false};
            // Sequence number of the last frame built (for logs; sequence_ has already moved on).
            uint8_t last_seq_{0};

            // --- pairing state ---
            friend class FastconPairingMode;  // starts and follows its own pairing sessions
            PairingModeHooks *pairing_mode_{nullptr};
            // Nothing else wants the radio: what the bridge does by itself in the background (looking for new lamps) waits
            // for this. One place, so that new work that comes first is added here only.
            bool background_idle_() const
            {
                return !pairing_ && !quiet_ && adv_failures_ == 0 && queue_.empty() && deliveries_.empty() &&
                       !asking_held() && !external_scan_busy_now_();
            }
            struct PairingLamp
            {
                std::array<uint8_t, 6> did{};
                std::array<uint8_t, 4> key{};
                uint16_t type{0};
                uint16_t light_id{0};
                // offered: reply being sent; ok: heartbeat received; nofree: no light ID left;
                // unsupported: lamp needs the extended (new protocol) reply, not implemented.
                enum class State : uint8_t { OFFERED, OK, NO_FREE_ID, UNSUPPORTED } state{State::OFFERED};
                uint32_t last_change{0};
            };
            void pairing_loop_(uint32_t now);
            // Returns true when the frame was logged decoded (a reply).
            bool pairing_handle_frame_(const uint8_t *frame, size_t len, bool new_protocol);
            // `light`: the pairing watch's scan (short window, long interval); otherwise the pairing scan (50%).
            void pairing_set_scanning_(bool on, bool light = false);
            // Removes the pairing packets (TARGET_PAIRING and the replies at TARGET_PAIRING + 0x100 + ID).
            void pairing_drop_packets_();
            void start_session_(const std::vector<int32_t> &light_ids, int32_t seconds, const std::string &known_lamps,
                                const std::string &only_devices, bool force, bool listen_only);
            void pairing_publish_();
            std::vector<PairingLamp> pairing_lamps_;
            std::deque<uint16_t> pairing_free_ids_;
            std::vector<std::array<uint8_t, 6>> pairing_known_;
            std::vector<std::array<uint8_t, 6>> pairing_only_;     // allow-list: when set, only these are paired
            // Lamps that answered but are not on the allow-list: logged once per session, listed as "seen", never offered
            // an ID or the key.
            struct SeenLamp
            {
                std::array<uint8_t, 6> did{};
                uint16_t type{0};
                bool unsupported{false};
                uint32_t last_answer{0};
            };
            std::vector<SeenLamp> pairing_skipped_;
            // What the scan picked up in this session, for the status sensor: without it nobody can tell
            // "the lamps do not answer" from "the ESP32 does not hear them".
            struct PairingHeard
            {
                uint32_t adverts{0};     // every advertisement
                uint32_t fastcon{0};     // manufacturer data of company 0xfff0
                uint32_t answers{0};     // discovery answers, known lamps included
                uint32_t whitened{0};    // frames in a bridge layout (utils.h: ours, the app's, a relay's copy, a device's upload): not decoded
                uint32_t heartbeats{0};  // heartbeats of this mesh key
                uint32_t other_mesh{0};  // heartbeats that do not decrypt with this mesh key
                uint32_t scan_restarts{0};
                uint32_t own_copies{0};  // relayed copies of frames this bridge sent (plain form, OwnFrames): not decoded
                uint32_t undecoded_replies{0};  // new-protocol type-4 replies no ring key could read (count only)
                uint32_t unvouched_replies{0};  // type-4 replies well formed under a held key, no checksum, no query covering them
            } pairing_heard_;
            uint32_t pairing_stats_time_{0};
            uint32_t pairing_scan_check_time_{0};
            uint32_t pairing_scan_check_count_{0};
            text_sensor::TextSensor *pairing_sensor_{nullptr};
            bool pairing_{false};
            bool scanning_{false};
            std::function<bool()> external_scan_busy_;  // another component's scan (set_external_scan_busy)
            std::function<void()> before_advert_;  // see set_before_advert()
            bool scan_light_{false};  // the running scan uses the watch's light settings
            // Radio priority (fastcon_radio.cpp). scanning_ stays the scan we want; these say what the radio does.
            bool radio_priority_{false};
            bool scan_paused_{false};  // the listen scan is stopped for our own frames (resumed by radio_scan_listen_)
            bool scan_full_{false};    // the listen scan runs at 100% duty
            void scan_set_params_();   // set the parameters of the wanted scan; it starts on the stack's confirmation
            void radio_scan_pause_();
            void radio_scan_listen_(bool full);
            void radio_after_advert_();  // our frame is off air: resume the scan unless the burst goes on at once
            void scan_stop_();   // esp_ble_gap_stop_scanning, noting that the scan is off
            void scan_start_();  // esp_ble_gap_start_scanning, noting that the scan is on
            static constexpr uint16_t PAIRING_SCAN_INTERVAL = 0x50;  // 50 ms
            static constexpr uint16_t PAIRING_SCAN_WINDOW = 0x28;    // 25 ms
            // A gap between our frames at least this long is worth listening in (at normal duty).
            static constexpr uint16_t RADIO_GAP_SCAN_MIN_MS = 20;
            // A listen scan paused this long without a break (steady traffic with short gaps, or advertising that
            // keeps failing) gets a listening slot: sending waits RADIO_SLOT_MS while it runs at the normal duty.
            static constexpr uint32_t RADIO_PAUSE_MAX_MS = 1000;
            static constexpr uint32_t RADIO_SLOT_MS = 50;
            uint32_t scan_paused_at_{0};
            bool radio_slot_{false};
            uint32_t radio_slot_start_{0};
            bool radio_slot_hold_(uint32_t now);
            // What the stack has (radio priority bookkeeping): parameters sent and not confirmed yet, the duty they
            // carry, and whether we started the scan (and have not stopped it).
            uint8_t scan_pending_{0};  // parameter sets sent and not yet confirmed
            uint32_t scan_set_at_{0};  // when the last parameter set was sent
            // ESPHome can drop the stack's confirmation when its event pool is full (busy air): a set still
            // unconfirmed after this long is taken as lost (or just slow) and sent again (radio_scan_check_pending_).
            static constexpr uint32_t SCAN_CONFIRM_TIMEOUT_MS = 500;
            void radio_scan_check_pending_(uint32_t now);
            bool scan_applied_full_{false};
            bool scan_on_air_{false};
            // Listen priority (fastcon_controller.cpp).
            uint32_t listen_priority_ms_{0};
            uint32_t query_listen_s_{0};  // query_state listens by itself for this long (0 = off)
            void query_state_queue_(const std::vector<int32_t> &light_ids, int32_t kind);  // query_state without the listen
            bool query_aired_{false};       // a query frame went on air during a listen, at query_aired_at_
            uint32_t query_aired_at_{0};
            bool prio_holding_{false};      // light commands have been queued and held since prio_hold_start_
            uint32_t prio_hold_start_{0};
            bool listen_priority_hold_(uint32_t now);
            bool pairing_dirty_{false};
            uint32_t pairing_until_{0};
            uint32_t pairing_last_send_{0};

            std::array<uint8_t, 4> mesh_key_{};
            struct KeySlot
            {
                uint8_t kvno{0};
                std::array<uint8_t, 4> key{};
            };
            static constexpr size_t KEY_SLOTS = 4;
            std::vector<KeySlot> key_ring_;
            bool reply_other_key_{false};  // see current_reply_other_key()
            void key_gone_(uint8_t kvno);  // forgotten, or the number now stands for another key
            uint8_t active_kvno_{0};       // 0 = no key yet
            // True, and logged as "<what> refused: no_key ...", while there is no key. Comes before anything that an action
            // changes: no state may be kept or shown that no lamp was told.
            bool no_key_(const char *what) const;
            uint32_t no_key_logged_at_{0};  // queueCommand()'s own check
            // The first key works at once, but the sensor and keys_told() say "no key" until it is in flash: whoever gave it then
            // knows that the bridge keeps it. Usually that is the next loop.
            bool first_key_unsaved_{false};
            LampSlots *slots_{nullptr};
            LampSlotHooks *slot_hooks_{nullptr};
            struct RestartHold
            {
                std::function<bool()> holds;
                bool lamp;
            };
            std::vector<RestartHold> restart_holds_;
            std::array<uint8_t, 256> light_kvno_{};   // 0 = on the base key (lowest stored); else that key number
            // Switches the active key (the key new pairings get); no lamp moves or is pinned.
            void switch_active_(uint8_t kvno);
            // Light IDs this bridge knows: in the lamp list, a YAML light entity, or ever commanded (lamp_set; the
            // set of commanded IDs is kept in flash next to the key ring, so it survives a reboot).
            bool light_known_(uint8_t id) const;
            std::array<uint8_t, 32> known_ids_{};   // bit per light ID: commanded at some time (stored in flash)
            std::array<uint8_t, 32> entity_ids_{};  // bit per light ID: a YAML light entity (from setup, not stored)
            bool known_dirty_{false};               // known_ids_ has an ID the stored copy lacks
            ESPPreferenceObject known_pref_;
            void note_known_(uint8_t id);
            void known_setup_();
            bool known_save_();
            uint8_t base_kvno_() const;  // lowest stored key number: the key unpinned lamps are on
            // Kept in flash so the ring survives a reboot without Home Assistant (keys_setup_ / keys_loop_).
            ESPPreferenceObject keys_pref_;
            bool keys_ready_{false};  // keys_setup_ ran (preference object made)
            bool keys_dirty_{false};
            uint32_t keys_saved_at_{0};
            bool keys_ever_saved_{false};
            std::vector<uint8_t> dropped_kvno_;  // see dropped_kvno(); empty in every other start
            bool drop_zero_key_(std::vector<KeySlot> &ring, uint8_t &active, uint8_t *light_kvno);
            void keep_yaml_key_(const std::vector<KeySlot> &ring, const uint8_t *light_kvno, uint8_t was, bool renumbered);
            // What YAML configured (mesh_key + mesh_key_kvno): if the YAML key changed, a stored ring keeps only that key.
            std::array<uint8_t, 4> yaml_key_{};
            uint8_t yaml_kvno_{0};  // 0 = no mesh_key in YAML: the ring in flash is all there is
            static const uint32_t KEYS_SAVE_MIN_MS = 5000;
            // Key ring changes may skip that spacing this many times in a row (each earned back after KEYS_SAVE_MIN_MS):
            // a lamp paired right after set_key must not lose its key number to a power cut.
            static const uint8_t KEYS_BURST_MAX = 4;
            uint8_t keys_burst_{KEYS_BURST_MAX};
            bool keys_save_failed_{false};
            // See hold_key_ring(). Nothing is lost by waiting as long as the ring stays as it was then. A change would be lost at a
            // power cut, so it waits for this time at most, and a restart that is not a power cut saves it.
            static const uint32_t KEYS_HOLD_MAX_MS = 600000;
            bool keys_held_{false};
            uint32_t keys_held_at_{0};
            bool keys_held_changed_{false};  // the ring has changed since then
            bool keys_wait_(uint32_t now) const;
            void keys_setup_();
            void keys_loop_(uint32_t now);
            void keys_write_(uint32_t now);
            void keys_changed_();
            bool keys_save_();
            // Key number of a key held in the ring (keys are never stored under two numbers), 0 if none.
            uint8_t kvno_of_key_(const std::array<uint8_t, 4> &key) const;
            // Queries sent and not yet expired: a reply that fails the checksum is accepted as "weak" only from
            // a light that was asked under that key. light 0 = an "all lamps" query (covers listed lamps only).
            struct OutstandingQuery
            {
                uint16_t light{0};
                uint8_t kvno{0};
                uint32_t until{0};
            };
            static const size_t OUTSTANDING_MAX = 64;
            static const uint32_t OUTSTANDING_MS = 35000;
            std::deque<OutstandingQuery> outstanding_;
            void note_query_(uint16_t light, uint8_t kvno);
            bool query_outstanding_(uint16_t light, uint8_t kvno) const;
            const std::array<uint8_t, 4> *send_key_{nullptr};  // set by SendKeyScope for multi-lamp frames
            text_sensor::TextSensor *key_ring_sensor_{nullptr};
            bool watch_{false};
            std::atomic<uint32_t> watch_requests_{0}, watch_answers_{0}, watch_replies_{0};
            std::atomic<uint32_t> watch_adverts_{0};  // every advert the watch scan heard (scan alive check)
            // Distinct frames only: an advert repeated by its sender is counted once per window. Touched only by
            // watch_scan_ (the BLE scan handler), so no lock: a ring of frame hashes and its window start.
            static const size_t WATCH_SEEN = 32;
            std::array<uint32_t, WATCH_SEEN> watch_seen_{};
            size_t watch_seen_count_{0}, watch_seen_next_{0};
            uint32_t watch_window_start_{0};
            uint32_t watch_scan_check_time_{0}, watch_scan_check_count_{0}, watch_scan_restarts_{0};
            static const uint32_t WATCH_SCAN_CHECK_MS = 15000;
            uint32_t watch_reported_[3]{0, 0, 0};
            uint32_t watch_last_report_{0};
            bool watch_scan_on_{false};
            CallbackManager<void(uint32_t, uint32_t, uint32_t)> pairing_seen_callbacks_;
            void watch_scan_(const esp32_ble::BLEScanResult &scan_result);
            void watch_loop_(uint32_t now);
            void watch_keep_scanning_(uint32_t now);
            static const uint32_t WATCH_REPORT_MS = 30000;
            // Watch scan: 10 ms window every 200 ms (units of 0.625 ms), about 5% of the radio.
            static const uint16_t WATCH_SCAN_INTERVAL = 320;
            static const uint16_t WATCH_SCAN_WINDOW = 16;
            void set_key_slot_(uint8_t kvno, const std::array<uint8_t, 4> &key);
            const KeySlot *key_slot_(uint8_t kvno) const;
            const std::array<uint8_t, 4> &key_for_light_(uint32_t light_id) const;
            const std::array<uint8_t, 4> &frame_key_(uint32_t light_id) const;
            void publish_key_ring_();
#ifdef USE_LIGHT_SHOWS
            ShowSource *show_{nullptr};
            bool show_running_{false}, show_ended_{false};
            uint32_t show_began_at_{0}, show_ended_at_{0};
            std::map<uint8_t, LampState> show_elsewhere_;  // what lamp_set over a linked bridge made of them
            CommandQueue::Lights show_lights_{};
            bool show_shows_(uint8_t id, uint32_t hold_ms) const;
            bool show_refuses_(const char *what) const;  // logs why, while a show runs
            void show_note_(uint8_t id, const std::vector<uint8_t> &data);
#endif
            // Splits light IDs by the key they are on (active key first).
            std::vector<std::pair<uint8_t, std::vector<uint8_t>>> ids_by_kvno_(const std::vector<uint8_t> &ids) const;
            struct SendKeyScope
            {
                FastconController *c;
                const std::array<uint8_t, 4> *prev;
                SendKeyScope(FastconController *ctl, const std::array<uint8_t, 4> *key) : c(ctl), prev(ctl->send_key_)
                {
                    c->send_key_ = key;
                }
                ~SendKeyScope() { c->send_key_ = prev; }
            };
            // Packets queued while it lives command these light IDs (0 = every light). Packets for a single light ID
            // target (1..255) need no scope: queueCommand takes the ID from the target.
            struct CommandScope
            {
                FastconController *c;
                std::vector<uint8_t> prev;
                CommandScope(FastconController *ctl, std::vector<uint8_t> ids) : c(ctl), prev(ctl->commanding_lights_)
                {
                    c->commanding_lights_ = std::move(ids);
                }
                ~CommandScope() { c->commanding_lights_ = prev; }
            };

            // Forward flag override (fastcon_linkstats.cpp): while set, every frame built gets forward=0.
            bool forward_off_{false};
            struct DirectScope
            {
                FastconController *c;
                bool prev;
                DirectScope(FastconController *ctl, bool direct) : c(ctl), prev(ctl->forward_off_)
                {
                    c->forward_off_ = direct;
                }
                ~DirectScope() { c->forward_off_ = prev; }
            };
            // Link statistics (fastcon_linkstats.cpp). Main loop only.
            LinkStatsTable link_stats_;
            CallbackManager<void(const LinkStatsReport &)> link_stats_callbacks_;
            struct LinkPending  // a status query frame queued and not yet on air
            {
                std::vector<uint8_t> frame;
                std::vector<uint16_t> lights;
                bool forward{true};
                uint16_t kinds{0};
                uint8_t seq{0};    // the frame's header sequence number (logged when it goes on air)
                bool all{false};   // an "all lamps" query (lights = the listed lamps on its key)
                uint8_t attempt{1};  // 1 = the query's first send, n + 1 = its n-th retry
            };
            static const size_t LINK_PENDING_MAX = 16;
            std::deque<LinkPending> link_pending_;
            void link_note_query_(const std::vector<uint8_t> &frame, std::vector<uint16_t> lights, int32_t kind,
                                  uint8_t seq, bool all);
            void link_on_air_(const std::vector<uint8_t> &frame, uint32_t now);
            void link_reply_(uint16_t light, uint8_t kind, uint8_t seq, uint8_t key);  // seq: the reply's header sequence number
            // The advert being decoded (set by gap_scan_event_handler while it parses one), for its address and RSSI.
            const esp32_ble::BLEScanResult *cur_advert_{nullptr};
            static const size_t LINK_REPORT_QUEUE_MAX = 2 * LinkStatsTable::LIGHTS_MAX;
            std::deque<uint16_t> link_report_queue_;  // lights link_stats() asked for, reported one per loop pass
            void link_report_loop_();
            void link_stats_setup_();
            uint8_t link_attempt_{1};  // set while a retry is rebuilt (fastcon_retry.cpp): which send of its query it is

            // Delivery manager (fastcon_delivery.cpp). Main loop only.
            struct Delivery
            {
                uint8_t light{0};
                uint8_t kind{0};
                LampState want;
                DeliveryWant check;
                uint32_t created{0};
                uint32_t paused{0};        // ms since then in which a light show held it back
                uint32_t next_at{0};       // next scheduled attempt
                uint32_t last_attempt{0};  // when the last control frames were queued
                uint32_t sent_at{0};       // same; the query waits until a frame for the light aired after it
                uint32_t phase_at{0};      // start of its fast phase, moved on by the time it spent waiting
                uint32_t fast_used{0};     // how far its fast phase was when it last gave up its slot
                uint16_t attempts{0}, direct_attempts{0}, relay_attempts{0};
                uint16_t replies{0}, mismatches{0};
                uint8_t early{0};          // mismatch-triggered early resends so far (at most DELIVERY_EARLY_MAX)
                uint8_t slice_sends{0};    // sends since it got its fast slot (its first send counts)
                uint8_t own_n{0};
                bool power{false};         // the lamp needs the power command (0x80): the lamp_set sent it, or a reply says off
                bool fast{false};          // holds one of the DELIVERY_FAST_MAX fast-phase slots
                bool waiting{false};       // its fast phase is not over but it has no slot: gets one when one frees up
                bool pre_known{false};     // the lamp's reported state from before the command is known
                FastconReportedState pre;  // that state
                uint32_t pre_at{0};        // when it was heard
                DeliveryWant own[DELIVERY_OWN_MAX];  // asked states of earlier lamp_sets it replaced that aired
                bool forward{false};          // flag of the last attempt
                bool started_relayed{false};  // memory said this light needed relay: never tried direct
                bool escalated{false};        // went from direct to relayed during this delivery
                bool no_readback{false};
                bool query_due{false};        // a query should follow the last attempt
                bool seen_on{false};          // a reply showed the lamp on (no power command on resends)
                bool flagged{false};          // a reply that says off set the lamp's power_needed_ (nothing else had)
                bool aired{false};            // the first send's frames have all been on air
                uint32_t aired_at{0};         // since when
                bool settling{false};         // a light entity's change that may be followed by a newer one at once
                bool from_light{false};
                bool own_full{false};         // more earlier commands aired than own[] holds
                uint32_t settle_at{0};
                bool prompted{false};         // a "not applied yet" reply asked for the next send: it never lends the slot
                uint32_t paused_ms{0};        // how long its resends waited for a pairing session
                // Power commands sent for this turn-on: direct, relayed. At most DELIVERY_POWER_MAX each until a reply says
                // off again.
                uint8_t power_sent[2]{0, 0};
            };
            struct DeliveryMemory
            {
                uint8_t light{0};
                bool needs_relay{false};  // the last delivery that started direct was confirmed only after escalation
                uint32_t relay_at{0};     // when that was learned (start relayed until relay_memory has passed)
                uint8_t silent{0};        // failed deliveries in a row without a single reply
                uint32_t used{0};
            };
            struct DeliverySeen
            {
                uint8_t light{0};
                uint8_t seq{0};
                uint32_t last_at{0};
            };
            struct DeliveryLast  // the last state a light reported (any fresh reply), for "the state before a command"
            {
                uint8_t light{0};
                FastconReportedState st;
                uint32_t at{0};
            };
            struct DeliveryQuery  // the last delivery query per key number and forward flag (one in flight each)
            {
                uint8_t kvno{0};
                bool forward{false};
                std::vector<uint8_t> frame;
            };
            bool delivery_on_{false};
            bool delivery_sending_{false};  // our own frames are being queued: they supersede no delivery
            bool delivery_resending_{false};  // the frame being queued repeats an earlier command
            bool notifying_resend_{false};    // command_is_resend()
            bool delivery_paused_{false};     // resends wait for a pairing session
            uint32_t delivery_paused_at_{0};  // up to when their times have been moved on
            bool delivery_pause_(uint32_t now);
            static uint32_t delivery_age_(const Delivery &d, uint32_t now);  // since the command, without light shows
            DeliveryTiming delivery_timing_;
            uint32_t delivery_direct_window_ms_{3000};
            uint32_t delivery_relay_memory_ms_{3600000};
            uint32_t delivery_listen_s_{4};
            std::vector<DeliveryLast> delivery_last_;
            std::vector<DeliveryReport> delivery_out_;  // finished reports, fired after the table change
            bool delivery_flushing_{false};
            // Reply bursts evicted from delivery_seen_ while still running: their lights' replies are not judged until
            // delivery_seen_lost_until_ (a late copy could otherwise look like a new reply).
            std::array<uint8_t, 32> delivery_seen_lost_{};
            uint32_t delivery_seen_lost_until_{0};
            bool delivery_seen_lost_any_{false};
            uint8_t delivery_nrb_repeats_{3};
            std::array<uint8_t, 32> delivery_no_readback_{};
            std::vector<Delivery> deliveries_;
            std::deque<DeliveryReport> delivery_recent_;
            std::vector<DeliveryMemory> delivery_memory_;
            std::vector<DeliverySeen> delivery_seen_;
            std::vector<DeliveryQuery> delivery_queries_;
            std::vector<std::vector<uint8_t>> *delivery_capture_{nullptr};  // query_state_send_ appends its frames
            uint32_t query_owner_{0};  // which question query_state_send_ is queueing (query_state_queue_)
            uint32_t delivery_query_target_{0};  // non-zero: query_state_send_ queues there (not TARGET_QUERY)
            // One scheduler target per key number and forward flag for the delivery queries.
            static const uint32_t TARGET_DELIVERY_QUERY_BASE = 0x300000;
            CallbackManager<void(const DeliveryReport &)> delivery_callbacks_;
            bool delivery_no_readback_of_(uint8_t id) const { return (delivery_no_readback_[id >> 3] >> (id & 7)) & 1; }
            DeliveryMemory &delivery_memory_of_(uint8_t id, uint32_t now);
            bool delivery_starts_relayed_(uint8_t id, uint32_t now);
            bool delivery_unsent_(uint8_t id) const;  // a queued frame for this light has not gone on air once
            // settle_ms: a light entity's change. Nothing is asked, resent or reported before that time is over.
            void delivery_start_(uint8_t id, uint8_t kind, const LampState &st, bool forward, bool power, uint32_t now,
                                 uint32_t settle_ms = 0);
            void delivery_schedule_(Delivery &d, uint32_t now);
            void delivery_settled_(Delivery &d, uint32_t now);
            static bool delivery_ours_(const Delivery &d, const FastconReportedState &got);
            static const uint32_t LIGHT_SETTLE_MS = 500;
            bool light_command_waits_{false};  // a light entity's command may not have gone out yet
            bool light_command_waits_now_();
            std::bitset<256> confirm_lights_;     // light IDs whose entity has `confirm: true`
            struct Replaced                       // what the command being queued for such a light just replaced
            {
                uint8_t light{0};
                uint32_t at{0};
                bool pending{false}, reported{false};
                Delivery delivery;
                DeliveryLast last;
            };
            Replaced replaced_;
            void delivery_remember_(const std::vector<uint8_t> &lights, uint32_t now);
            // Listening leaves gaps, also with many silent lights: a lamp that wants to be paired needs the radio too.
            static const uint32_t DELIVERY_OPEN_MAX_MS = 12000, DELIVERY_REST_MS = 4000;
            bool delivery_open_{false}, delivery_rests_{false};
            uint32_t delivery_open_since_{0}, delivery_rest_from_{0};
            bool delivery_rest_(uint32_t now);
            void delivery_flush_();
            const DeliveryLast *delivery_last_of_(uint8_t id) const;
            void delivery_note_last_(uint8_t id, const FastconReportedState &st, uint32_t now);
            void delivery_attempt_(Delivery &d, uint32_t now);
            void delivery_loop_(uint32_t now);
            void delivery_reply_(uint16_t light, uint8_t kind, const std::vector<uint8_t> &data, uint8_t seq);
            void delivery_superseded_(const std::vector<uint8_t> &lights);
            void delivery_finish_(size_t index, const char *state, const char *reason, uint32_t now);
            DeliveryReport delivery_report_(const Delivery &d, const char *event, const char *state, const char *reason,
                                            uint32_t now) const;
            void delivery_log_(const DeliveryReport &r) const;

            uint16_t adv_interval_min_{0x20};
            uint16_t adv_interval_max_{0x28};
            uint16_t adv_duration_{40};
            // Status query: after each advertised copy of the query frame, send nothing for this long so the
            // radio is free to hear the lamp's reply (sniffer 2026-12-20: lamps answer every query ~150 ms later).
            // Recent query frames (main task only): any of them going out opens the quiet window.
            static const size_t QUERY_FRAMES_MAX = 32;
            std::deque<std::vector<uint8_t>> query_frames_;
            // `lights`: whom it asks (0 = all). The next queueCommand() must be for this frame.
            void note_query_frame_(const std::vector<uint8_t> &frame, const std::vector<uint16_t> &lights);
            bool is_query_frame_(const std::vector<uint8_t> &frame) const;
            CommandQueue::FrameTest query_frame_test_() const
            {
                return [this](const std::vector<uint8_t> &frame) { return this->is_query_frame_(frame); };
            }
            bool quiet_{false};
            uint32_t quiet_start_{0};
            uint32_t quiet_ms_{0};
            bool quiet_soft_{false};       // the quiet window of a retry copy: ends when another command waits
            uint32_t last_target_{0};      // scheduler target of the packet the queue returned last
            // Query retries (fastcon_retry.cpp).
            struct QueryRetry
            {
                uint32_t serial{0};
                std::array<uint8_t, 4> key{};  // the key the query was first sent with
                uint8_t kvno{0};
                bool sdk{false};               // rebuilt by send_sdk_(inner), else by query_state_send_(ids, kind)
                cmd::Inner inner;
                int32_t kind{0};
                std::vector<uint8_t> frame_ids;  // query_state: the IDs in the frame (empty = all lamps)
                std::vector<uint16_t> waiting;   // lights not heard from yet
                bool open_ended{false};          // "all lamps" with no listed lamp on this key: never complete
                uint16_t reply_kinds{0};         // bit k: a reply of kind k counts as the answer
                uint8_t left{0};
                uint32_t next_at{0};
                std::vector<uint8_t> last_frame;  // the last frame queued for it (the original, then each retry)
                bool aired{false};                // last_frame has gone on air: next_at counts from then
                bool forward{true};               // the header's forward flag it was sent with (retries keep it)
                bool routine{false};              // asked by this bridge's readback
                uint8_t sent{1};                  // sends so far (the original, then each retry; link statistics)
            };
            static const size_t QUERY_RETRY_ENTRIES_MAX = 64;
            std::deque<QueryRetry> query_retry_list_;
            uint8_t query_retries_{2};
            uint32_t query_retry_interval_{1500};
            uint32_t query_retry_serial_{0};
            uint32_t query_resend_target_{0};  // non-zero while a retry is being rebuilt: queue there, register nothing
            void query_retry_add_(QueryRetry entry);
            void query_retry_note_state_(const std::vector<uint8_t> &ids, int32_t kind, const std::array<uint8_t, 4> &key,
                                         const std::vector<uint8_t> &frame);
            void query_retry_note_sdk_(const cmd::Inner &inner, const std::array<uint8_t, 4> &key,
                                       const std::vector<uint8_t> &frame);
            void query_retry_on_air_(const std::vector<uint8_t> &frame, uint32_t now);
            bool frame_queued_(const std::vector<uint8_t> &frame) const;
            std::vector<uint8_t> query_resend_frame_;  // the frame the last rebuild queued
            void query_retry_loop_(uint32_t now);
            void query_retry_answered_(uint16_t light, uint8_t kind, uint8_t kvno);
            void query_retry_cancel_();
            void query_retry_commanded_(const std::vector<uint8_t> &lights);  // no more asking about these
            bool query_retry_listening_() const { return pairing_ && listen_only_; }
            uint32_t query_retry_target_(const QueryRetry &e) const { return TARGET_QUERY_RETRY_BASE + (e.serial & 0xFFFF); }
            void query_state_send_(const std::vector<uint8_t> &ids, int32_t kind);
            void verify_key_send_(const std::vector<int32_t> &light_ids, int32_t kvno, int32_t listen_seconds,
                                  int32_t kind);
            // Heartbeats (fastcon_heartbeat.cpp).
            // Decrypts an old-protocol type-3 frame with the active key, then the other stored keys. True when the
            // checksum matched; `on_active`: it matched under the active key.
            bool heartbeat_decrypt_(const uint8_t *frame, size_t len, uint8_t *payload, bool *on_active) const;
            // Records a decrypted heartbeat payload; logs and calls the callbacks when it is new or changed.
            // `pairing_type`: the frame matched under the active key during a running pairing session, so a lamp
            // offered or confirmed in that session may lend its announced device type.
            void heartbeat_note_(const uint8_t *payload, uint8_t high, bool pairing_type);
            bool heartbeat_listed_(uint16_t light) const;
            void lamp_info_fire_(const LampHeartbeat &rec);
            std::vector<LampHeartbeat> lamp_heartbeats_;
            CallbackManager<void(uint16_t, uint16_t, const std::string &, const std::string &, uint8_t)>
                lamp_info_callbacks_;
            static const uint32_t QUERY_LISTEN_MS = 500;
            uint16_t adv_gap_{5};
            uint8_t repeats_{3};

            static const uint16_t MANUFACTURER_DATA_ID = 0xfff0;

            // Echo watch (fastcon_echo.cpp).
            bool echo_watch_{false};
            std::unique_ptr<EchoRing> echo_;
            OwnFrames own_frames_;  // always on: relayed copies of our own frames are never decoded (fastcon_echo.h)
            uint32_t echo_listen_gen_{0};     // counts listens that ended (ECHO-SUM listen_ended)
            bool echo_was_listening_{false};
            std::array<uint8_t, 6> echo_own_addr_{};
            bool echo_own_known_{false};
            std::vector<std::pair<std::vector<uint8_t>, EchoMeta>> echo_pending_;  // probe frames not yet on air
            static const size_t ECHO_PENDING_MAX = 16;
            static const size_t ECHO_PROBE_IDS_MAX = 8;
            void echo_note_sent_(const std::vector<uint8_t> &data, uint32_t now);
            void echo_scan_(const esp32_ble::BLEScanResult &scan_result);
            void echo_loop_(uint32_t now);
        };

        // on_lamp_state: light_id, on, brightness, red, green, blue, warm, cold, source.
        class LampStateTrigger : public Trigger<int32_t, bool, int32_t, int32_t, int32_t, int32_t, int32_t, int32_t, int32_t>
        {
        public:
            explicit LampStateTrigger(FastconController *parent)
            {
                parent->add_on_lamp_state_callback([this](uint8_t id, const LampState &st, int32_t source) {
                    this->trigger(id, st.on, st.brightness, st.red, st.green, st.blue, st.warm, st.cold, source);
                });
            }
        };

        class LinkStatsTrigger : public Trigger<const LinkStatsReport &>
        {
        public:
            explicit LinkStatsTrigger(FastconController *parent)
            {
                parent->add_on_link_stats_callback([this](const LinkStatsReport &r) { this->trigger(r); });
            }
        };

        class LampReportTrigger : public Trigger<const LampReport &>
        {
        public:
            explicit LampReportTrigger(FastconController *parent)
            {
                parent->add_on_lamp_report_callback([this](const LampReport &r) { this->trigger(r); });
            }
        };

        class LightEntityTrigger : public Trigger<const LightEntityReport &>
        {
        public:
            explicit LightEntityTrigger(FastconController *parent)
            {
                parent->add_on_light_entity_callback([this](const LightEntityReport &r) { this->trigger(r); });
            }
        };

        class DeliveryTrigger : public Trigger<const DeliveryReport &>
        {
        public:
            explicit DeliveryTrigger(FastconController *parent)
            {
                parent->add_on_delivery_callback([this](const DeliveryReport &r) { this->trigger(r); });
            }
        };

        class PairingSeenTrigger : public Trigger<int32_t, int32_t, int32_t>
        {
        public:
            explicit PairingSeenTrigger(FastconController *parent)
            {
                parent->add_on_pairing_seen_callback([this](uint32_t r, uint32_t a, uint32_t p) {
                    this->trigger(static_cast<int32_t>(r), static_cast<int32_t>(a), static_cast<int32_t>(p));
                });
            }
        };

        // on_timers: light_id, result, and one text per slot.
        class TimersTrigger : public Trigger<int32_t, std::string, std::string, std::string, std::string>
        {
        public:
            explicit TimersTrigger(FastconController *parent)
            {
                parent->add_on_timers_callback([this](int32_t light, const std::string &result, const ColorTimerList &l) {
                    const bool ok = result == "ok";
                    this->trigger(light, result, ok ? color_timer_text(l[0]) : "",
                                  ok ? color_timer_text(l[1]) : "", ok ? color_timer_text(l[2]) : "");
                });
            }
        };

        // on_lamp_info: light_id, type, version, caps, group.
        class LampInfoTrigger : public Trigger<int32_t, int32_t, std::string, std::string, int32_t>
        {
        public:
            explicit LampInfoTrigger(FastconController *parent)
            {
                parent->add_on_lamp_info_callback([this](uint16_t light, uint16_t type, const std::string &version,
                                                         const std::string &caps, uint8_t group) {
                    this->trigger(static_cast<int32_t>(light), static_cast<int32_t>(type), version, caps,
                                  static_cast<int32_t>(group));
                });
            }
        };

    } // namespace fastcon
} // namespace esphome
