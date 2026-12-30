// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Echo watch (relay detection, opt-in `echo_watch`): a ring of the frames this bridge sent during a listen, matched
// against FastCon adverts heard from other addresses. A copy of one of our frames heard from another address means
// something re-sent it: a relaying lamp, or (header variants only, see docs) an independent sender of the same
// command. A match is exact, or differs only in header bytes (forward bit, sequence, key check byte, checksum; plus the
// trailing CRC of old-protocol frames, which covers the header), so we learn whether relays rewrite the header.
//
// The form a relayed copy arrives in (seen on hardware, 2026-12-21): PLAIN. We pre-whiten our advert data with the
// channel-37 stream from byte 15 of the PDU (utils.h), so the BLE controller's own channel-37 whitening cancels it
// and the radio bits on air are the plain frame (a5 5a + header + payload): that is what the lamps' raw radios
// receive. A lamp relays it as an ordinary BLE advert carrying that plain frame, so any BLE scanner (this one
// included) hands the scan callback `a5 5a ...`, the plain form, never our whitened bytes. Sent frames are
// therefore kept de-whitened (seed 0x25) and heard bytes are compared as they arrive. For old-protocol frames the
// relay form is not seen on hardware yet: both the whole plain frame (71 0f 55, address, body, CRC) and the body
// alone (header + data, the form lamps' own old-protocol frames arrive in) are matched.
//
// OwnFrames is the always-on, smaller sibling: the last frames we put on air (any time, not only while listening),
// so the decoders can drop relayed copies of our own frames whether or not echo_watch is on.
// Nothing here logs: the controller (fastcon_echo.cpp) logs hashes of addresses, RSSI and decoded header fields
// only, never frame bytes.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <vector>

namespace esphome {
namespace fastcon {

// What the sender knew about a frame when it went out (-1 = unknown).
struct EchoMeta {
  int16_t light{-1};  // target light ID
  int16_t kvno{-1};   // key version the body is encrypted with
  int16_t kind{-1};   // status-query kind byte (probes); -1 for other frames
};

// One heard copy of a frame we sent.
struct EchoHit {
  uint16_t src{0};       // 16-bit hash of the advertising address (never the address)
  int8_t rssi{0};
  uint32_t dt_ms{0};     // since that frame last went on air
  EchoMeta meta;
  bool fwd{false};       // forward bit as we sent it
  uint8_t seq{0};        // header sequence as we sent it
  uint8_t diff_mask{0};  // header bytes that differ (bit N = byte N); 0 = exact
  bool heard_fwd{false};
  uint8_t heard_seq{0};
  bool first{false};     // first copy of this frame from this address with this diff_mask (worth an INFO line)
};

// A sent frame leaving the ring (expired, or pushed out by a newer one).
struct EchoSummary {
  EchoMeta meta;
  bool fwd{false};
  uint8_t seq{0};
  uint32_t copies{0};    // copies heard from other addresses
  uint8_t sources{0};    // distinct advertising addresses (at most SOURCES_MAX); lamps may share one address
  int8_t rssi_min{0};    // RSSI range of those copies (meaningful only when copies > 0)
  int8_t rssi_max{0};
  uint32_t listen_gen{0};  // the caller's listen counter when the frame was last sent
};

class EchoRing {
 public:
  static constexpr size_t SIZE = 32;
  static constexpr uint32_t LIFETIME_MS = 10000;  // after the frame last went on air
  static constexpr size_t SOURCES_MAX = 8;
  static constexpr size_t AIR_MAX = 24;           // manufacturer data after the company ID (fastcon frames fit)

  // A frame we put on air (the bytes after the company ID). The same bytes again (a repeat copy) only move its
  // send time (and listen_gen). Frames that are not in a layout this bridge sends (utils.h) are ignored.
  void note_sent(const uint8_t *air, size_t len, uint32_t now, const EchoMeta &meta, uint32_t listen_gen = 0);
  // A FastCon advert heard from another address. True (and *hit filled) when it is a copy of a frame in the ring.
  bool match(const uint8_t *air, size_t len, const uint8_t addr[6], int8_t rssi, uint32_t now, EchoHit *hit);
  // Moves entries whose lifetime is over (and those pushed out) to `out`.
  void expire(uint32_t now, std::vector<EchoSummary> &out);
  size_t size() const;
  void clear();

  static uint16_t addr_hash(const uint8_t addr[6]);
  // Where the 4-byte header sits in an over-the-air frame (bytes after the company ID) and how many trailing
  // bytes depend on it (old-protocol CRC). Fills the decoded (dewhitened, default-key XORed) header. Same rule as
  // the pairing decoder's "our own frame" check (bridge_frame_layout, utils.h). `dewhitened` (optional, room for
  // len bytes) receives the de-whitened frame. No heap allocation.
  static bool header_of(const uint8_t *air, size_t len, size_t *at, size_t *tail, uint8_t hdr[4],
                        uint8_t *dewhitened = nullptr);
  // Is `heard` (bytes after the company ID, as the scan callback hands them) a relayed copy of the sent frame whose
  // plain (de-whitened) form is sent_plain[0..sent_len) with its header at `at` and `tail` CRC bytes? Two forms:
  // the whole plain frame, or (old protocol, tail > 0) the body alone (header + data, no prefix, address or CRC).
  // Returns -1 for no match, else the mask of header bytes that differ (bit N = byte N; 0 = exact). Any other byte
  // differing is no match; the old-protocol CRC may differ only together with the header. `heard_hdr` (optional)
  // gets the heard header, XORed with the fixed header key.
  static int plain_copy_mask(const uint8_t *sent_plain, size_t sent_len, size_t at, size_t tail,
                             const uint8_t *heard, size_t heard_len, uint8_t heard_hdr[4] = nullptr);

 private:
  struct Entry {
    bool used{false};
    std::array<uint8_t, AIR_MAX> air{};  // de-whitened (bridge_frame_layout), the same for every channel's copy
    uint8_t len{0};
    uint8_t hdr_at{0};
    uint8_t tail{0};
    uint32_t last_ms{0};
    uint32_t serial{0};  // order of first send (newest wins a tie)
    uint32_t listen_gen{0};
    EchoMeta meta;
    bool fwd{false};
    uint8_t seq{0};
    uint32_t copies{0};
    int8_t rssi_min{0}, rssi_max{0};
    std::array<uint16_t, SOURCES_MAX> sources{};
    std::array<uint16_t, SOURCES_MAX> seen_masks{};  // bit m: diff mask m already reported for that address
    uint8_t nsources{0};
  };
  static EchoSummary summary_(const Entry &e);
  // note_sent/expire run from the controller's loop(), match from the scan callback. ESPHome dispatches that
  // callback from its own loop today; the mutex keeps the ring consistent should it ever run on another task.
  mutable std::mutex mutex_;
  std::array<Entry, SIZE> ring_{};
  std::vector<EchoSummary> evicted_;
  uint32_t serial_{0};
};

// The last frames this bridge put on air (plain form, as for EchoRing), always kept, so relayed copies of our own
// frames are never decoded as lamp traffic (discovery answers, replies, heartbeats, pairing_watch counts) and never
// get a raw LISTEN line (the log must not reveal key material). ~0.5 KB, no heap.
// Used from the controller's loop and its scan callback (both on ESPHome's main loop).
class OwnFrames {
 public:
  static constexpr size_t SIZE = 16;
  static constexpr uint32_t LIFETIME_MS = EchoRing::LIFETIME_MS;
  void note_sent(const uint8_t *air, size_t len, uint32_t now);
  bool is_copy(const uint8_t *heard, size_t len, uint32_t now) const;
  // Wider than is_copy, for the raw LISTEN line of FASTCON_LISTEN_LOG builds only: does `heard` (any bytes, e.g. a
  // whole advert) contain the encrypted payload of a frame we sent (the bytes after its header, without any CRC)
  // at any offset? Catches relay forms not seen on hardware yet (e.g. an old-protocol body with its CRC). Never
  // used to decide decoding.
  bool holds_payload(const uint8_t *heard, size_t len, uint32_t now) const;
  void clear() { for (auto &e : this->ring_) e.used = false; }

 private:
  struct Entry {
    bool used{false};
    std::array<uint8_t, EchoRing::AIR_MAX> plain{};
    uint8_t len{0}, at{0}, tail{0};
    uint32_t last_ms{0};
  };
  std::array<Entry, SIZE> ring_{};
};

}  // namespace fastcon
}  // namespace esphome
