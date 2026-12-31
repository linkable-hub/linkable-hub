// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Self-test core: the fixed step sequence, the runner (a state machine on a caller's clock), the report format and
// its privacy helpers. Pure C++ (no ESPHome or ESP-IDF types), host-tested in tests/self_test/core_test.cpp. The
// protocol drivers (self_test_fastcon.*, self_test_elk_bledom.*) do the sending; docs/SELF_TEST.md explains the report.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace esphome {
namespace bridge_self_test {

static const char *const REPORT_BEGIN = "---- LinkaBLE Hub self-test v1 ----";
static const char *const REPORT_END = "---- end ----";
static const int REPORT_FORMAT = 1;

// --- the sequence ---------------------------------------------------------------------------------------------
// Only ordinary light states, sent through the normal light paths. Nothing here is stored by a lamp.
struct StepDef {
  const char *name;
  bool on;
  uint8_t percent;  // brightness 1..100
  bool color;       // r, g, b apply (a lamp without color skips color-only steps)
  bool color_only;  // the step tests color: skipped on a lamp without color
  uint8_t r, g, b;
};
static const size_t STEP_COUNT = 7;
inline const StepDef &step_def(size_t i) {
  static const StepDef STEPS[STEP_COUNT] = {
      {"on", true, 100, true, false, 255, 255, 255},     {"red", true, 100, true, true, 255, 0, 0},
      {"green", true, 100, true, true, 0, 255, 0},       {"blue", true, 100, true, true, 0, 0, 255},
      {"dim25", true, 25, true, false, 255, 255, 255},   {"bright100", true, 100, true, false, 255, 255, 255},
      {"off", false, 100, false, false, 0, 0, 0},
  };
  return STEPS[i < STEP_COUNT ? i : STEP_COUNT - 1];
}
// Brightness percent -> 0..255 (25 -> 64, 100 -> 255).
inline uint8_t percent_to_255(uint8_t pct) { return static_cast<uint8_t>(((pct > 100 ? 100u : pct) * 255u + 50u) / 100u); }

enum class Result : uint8_t {
  PENDING,
  CONFIRMED,    // the lamp's reply showed the state
  MISMATCH,     // replies came, none showed the state
  NO_REPLY,     // sent, no reply heard
  UNCONFIRMED,  // sent to a lamp configured as never reading back
  SENT,         // sent; the lamp has no readback (MELK)
  NOT_SENT,     // the command did not go out (connect failed, queue full, timeout before sending)
  SKIPPED,      // does not apply to this lamp (color step on a white lamp), or restore without a known state
  INTERRUPTED,  // something else commanded the lamp, or the test was cancelled
};
inline const char *result_name(Result r) {
  switch (r) {
    case Result::CONFIRMED: return "confirmed";
    case Result::MISMATCH: return "mismatch";
    case Result::NO_REPLY: return "no_reply";
    case Result::UNCONFIRMED: return "unconfirmed";
    case Result::SENT: return "sent";
    case Result::NOT_SENT: return "not_sent";
    case Result::SKIPPED: return "skipped";
    case Result::INTERRUPTED: return "interrupted";
    default: return "pending";
  }
}

struct StepRecord {
  std::string name;
  bool sent{false};
  bool sent_unknown{false};  // the step was stopped before its result and the driver can't say whether it went out
  Result result{Result::PENDING};
  int32_t attempts{-1};  // control sends (-1: not reported)
  int32_t replies{-1};   // state replies heard (-1: not reported)
  int32_t ms{-1};        // from the command to the result (-1: none)
  std::string from;      // restore only: where the state put back came from (fixed vocabulary)
  std::string note;      // fixed vocabulary only (driver-chosen words, never user data)
};

// --- driver interface -------------------------------------------------------------------------------------------
// One protocol's side of a test. The runner calls it from one thread (the ESPHome loop); `now` is millis().
class Driver {
 public:
  virtual ~Driver() = default;
  // nullptr when a test may start; else why not (fixed text).
  virtual const char *refuse_reason() const = 0;
  // Read-only preparation (FastCon: one status query for the state before; MELK: a short passive scan for the name).
  virtual void prepare_start(uint32_t now) = 0;
  virtual bool prepare_done(uint32_t now) = 0;
  virtual bool step_applies(const StepDef &s) const = 0;
  virtual void step_start(const StepDef &s, uint32_t now) = 0;
  // Puts the lamp back as it was before the test. false: the state before is unknown (nothing is sent).
  virtual bool restore_start(uint32_t now) = 0;
  // Fills `rec` and returns true once the current step (or restore) has a result.
  virtual bool poll(uint32_t now, StepRecord &rec) = 0;
  // The step ran out of time: stop waiting (e.g. cancel the pending delivery) and fill `rec`.
  virtual void timeout(uint32_t now, StepRecord &rec) = 0;
  // Something other than the test commanded the lamp: the test stops and does not restore (that would undo it).
  virtual bool interrupted() const = 0;
  // The driver's own word for that interruption (fixed vocabulary, e.g. "changed_elsewhere"), or nullptr; the runner
  // then writes "commanded_elsewhere".
  virtual const char *interrupt_note() const { return nullptr; }
  // Whether the current step's (or restore's) command went out, for a step the runner ends itself (cancel,
  // interruption) before the driver gave a result. UNKNOWN prints sent=unknown.
  enum class Sent : uint8_t { UNKNOWN, NO, YES };
  virtual Sent step_sent() const { return Sent::UNKNOWN; }
  // Report lines about the lamp and the bridge ("key: value"), added after the common header.
  virtual void describe(std::vector<std::string> &lines) const = 0;
  virtual const char *protocol() const = 0;
  // Short lamp label for the summary (light ID or OUI + hash, never a full address).
  virtual std::string label() const = 0;
  virtual void finish() = 0;
};

// --- runner -----------------------------------------------------------------------------------------------------
struct RunnerConfig {
  uint32_t step_interval_ms{2500};  // a step starts at least this long after the previous one (a person watches)
  uint32_t step_timeout_ms{12000};  // a step without a result by then is ended by Driver::timeout
  uint32_t prepare_timeout_ms{8000};
};

class Runner {
 public:
  enum class Phase : uint8_t { IDLE, PREPARE, STEP, RESTORE, DONE };

  void set_config(const RunnerConfig &c) { this->cfg_ = c; }
  bool running() const { return this->phase_ != Phase::IDLE && this->phase_ != Phase::DONE; }
  Phase phase() const { return this->phase_; }
  size_t step_index() const { return this->index_; }

  // Starts a test with `d`. false (and `why`) when one is running or the driver refuses.
  bool start(Driver *d, uint32_t now, const char **why) {
    if (this->running()) {
      *why = "a self-test is already running";
      return false;
    }
    const char *r = d->refuse_reason();
    if (r != nullptr) {
      *why = r;
      return false;
    }
    this->d_ = d;
    this->steps_.clear();
    this->restore_ = StepRecord{};
    this->restore_.name = "restore";
    this->outcome_ = "complete";
    this->started_ = now;
    this->index_ = 0;
    this->finished_ = false;
    this->cancel_ = false;
    this->phase_ = Phase::PREPARE;
    this->phase_at_ = now;
    d->prepare_start(now);
    return true;
  }

  // Asks a running test to stop: the current step ends as interrupted, then the lamp is restored (a cancel before the
  // first step changes nothing, so nothing is restored: restore is skipped with note not_needed).
  void cancel() {
    if (this->running())
      this->cancel_ = true;
  }

  // One pass. Returns true exactly once, on the pass that finishes the test.
  bool loop(uint32_t now) {
    switch (this->phase_) {
      case Phase::IDLE:
      case Phase::DONE:
        return false;
      case Phase::PREPARE:
        if (this->d_->interrupted()) {
          this->abort_("interrupted", now);
          break;
        }
        if (this->cancel_) {
          // Preparing only reads (a status query, a passive scan): nothing was changed, so nothing is sent back.
          this->outcome_ = "cancelled";
          this->restore_.result = Result::SKIPPED;
          this->restore_.note = "not_needed";
          this->done_(now);
          break;
        }
        if (this->d_->prepare_done(now) || now - this->phase_at_ >= this->cfg_.prepare_timeout_ms)
          this->begin_step_(now);
        break;
      case Phase::STEP:
        if (this->d_->interrupted()) {
          this->abort_("interrupted", now);
          break;
        }
        if (this->cancel_) {
          if (!this->have_) {
            this->cur_.result = Result::INTERRUPTED;
            this->cur_.note = "cancelled";
            this->mark_sent_(this->cur_);
          }
          this->steps_.push_back(this->cur_);
          this->outcome_ = "cancelled";
          this->begin_restore_(now);
          break;
        }
        if (!this->have_) {
          if (this->d_->poll(now, this->cur_)) {
            this->have_ = true;
          } else if (now - this->phase_at_ >= this->cfg_.step_timeout_ms) {
            this->d_->timeout(now, this->cur_);
            this->have_ = true;
          }
          this->cur_.name = step_def(this->index_).name;  // the driver fills the record; the name is the runner's
        }
        if (this->have_ && now - this->phase_at_ >= this->cfg_.step_interval_ms) {
          this->steps_.push_back(this->cur_);
          this->index_++;
          this->begin_step_(now);
        }
        break;
      case Phase::RESTORE:
        if (this->d_->interrupted()) {
          this->restore_.result = Result::INTERRUPTED;
          this->mark_sent_(this->restore_);
          this->outcome_ = "interrupted";
          this->done_(now);
          break;
        }
        if (this->d_->poll(now, this->restore_)) {
          this->restore_.name = "restore";
          this->done_(now);
        } else if (now - this->phase_at_ >= this->cfg_.step_timeout_ms) {
          this->d_->timeout(now, this->restore_);
          this->restore_.name = "restore";
          this->done_(now);
        }
        break;
    }
    if (this->finished_) {
      this->finished_ = false;
      return true;
    }
    return false;
  }

  const std::vector<StepRecord> &steps() const { return this->steps_; }
  const StepRecord &restore() const { return this->restore_; }
  const std::string &outcome() const { return this->outcome_; }
  uint32_t elapsed_ms() const { return this->ended_ - this->started_; }

 protected:
  void begin_step_(uint32_t now) {
    while (this->index_ < STEP_COUNT && !this->d_->step_applies(step_def(this->index_))) {
      StepRecord s;
      s.name = step_def(this->index_).name;
      s.result = Result::SKIPPED;
      s.note = "not_applicable";
      this->steps_.push_back(s);
      this->index_++;
    }
    if (this->index_ >= STEP_COUNT) {
      this->begin_restore_(now);
      return;
    }
    this->cur_ = StepRecord{};
    this->cur_.name = step_def(this->index_).name;
    this->have_ = false;
    this->phase_ = Phase::STEP;
    this->phase_at_ = now;
    this->d_->step_start(step_def(this->index_), now);
  }
  void begin_restore_(uint32_t now) {
    this->phase_ = Phase::RESTORE;
    this->phase_at_ = now;
    if (!this->d_->restore_start(now)) {
      this->restore_.result = Result::SKIPPED;
      this->restore_.note = "state_before_unknown";
      this->done_(now);
    }
  }
  void abort_(const char *why, uint32_t now) {
    if (this->phase_ == Phase::STEP) {
      if (!this->have_) {  // a step that already has its result keeps it
        this->cur_.result = Result::INTERRUPTED;
        const char *note = this->d_->interrupt_note();
        this->cur_.note = note != nullptr ? note : "commanded_elsewhere";
        this->mark_sent_(this->cur_);
      }
      this->steps_.push_back(this->cur_);
    }
    this->outcome_ = why;
    this->restore_.result = Result::SKIPPED;
    this->restore_.note = "interrupted";
    this->done_(now);
  }
  void mark_sent_(StepRecord &rec) const {
    const Driver::Sent st = this->d_->step_sent();
    rec.sent = st == Driver::Sent::YES;
    rec.sent_unknown = st == Driver::Sent::UNKNOWN;
  }
  void done_(uint32_t now) {
    this->phase_ = Phase::DONE;
    this->ended_ = now;
    this->finished_ = true;
    this->d_->finish();
  }

  RunnerConfig cfg_{};
  Driver *d_{nullptr};
  Phase phase_{Phase::IDLE};
  uint32_t phase_at_{0}, started_{0}, ended_{0};
  size_t index_{0};
  StepRecord cur_{};
  bool have_{false};
  bool cancel_{false};
  bool finished_{false};
  std::vector<StepRecord> steps_;
  StepRecord restore_{};
  std::string outcome_{"complete"};
};

// --- checksums and privacy helpers ------------------------------------------------------------------------------
// CRC-32 (IEEE 802.3, as zlib's crc32). The report's check line: catches copy errors, proves nothing else.
inline uint32_t crc32(const std::string &s) {
  uint32_t crc = 0xFFFFFFFFu;
  for (unsigned char c : s) {
    crc ^= c;
    for (int k = 0; k < 8; k++)
      crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1u)));
  }
  return crc ^ 0xFFFFFFFFu;
}

// SHA-256 (FIPS 180-4), for the salted lamp ID only.
inline void sha256(const uint8_t *data, size_t len, uint8_t out[32]) {
  static const uint32_t K[64] = {
      0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98,
      0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
      0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8,
      0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
      0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819,
      0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
      0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
      0xc67178f2};
  uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
  auto rotr = [](uint32_t x, int n) { return (x >> n) | (x << (32 - n)); };
  std::vector<uint8_t> m(data, data + len);
  m.push_back(0x80);
  while (m.size() % 64 != 56)
    m.push_back(0);
  const uint64_t bits = static_cast<uint64_t>(len) * 8;
  for (int i = 7; i >= 0; i--)
    m.push_back(static_cast<uint8_t>(bits >> (i * 8)));
  for (size_t off = 0; off < m.size(); off += 64) {
    uint32_t w[64];
    for (int i = 0; i < 16; i++)
      w[i] = (uint32_t) m[off + 4 * i] << 24 | (uint32_t) m[off + 4 * i + 1] << 16 | (uint32_t) m[off + 4 * i + 2] << 8 |
             (uint32_t) m[off + 4 * i + 3];
    for (int i = 16; i < 64; i++) {
      const uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
      const uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
      w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];
    for (int i = 0; i < 64; i++) {
      const uint32_t t1 = hh + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i];
      const uint32_t t2 = (rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
      hh = g;
      g = f;
      f = e;
      e = d + t1;
      d = c;
      c = b;
      b = a;
      a = t1 + t2;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
  }
  for (int i = 0; i < 8; i++)
    for (int k = 0; k < 4; k++)
      out[4 * i + k] = static_cast<uint8_t>(h[i] >> (24 - 8 * k));
}

static const size_t SALT_LEN = 16;

// First three bytes of a Bluetooth address, "BE:28:4A".
inline std::string address_oui(const uint8_t mac[6]) {
  char b[9];
  snprintf(b, sizeof(b), "%02X:%02X:%02X", mac[0], mac[1], mac[2]);
  return b;
}

// Lamp ID: 8 hex digits of SHA-256(salt | protocol | address). The salt is random per bridge and never leaves it,
// so the same lamp gives the same ID on one bridge, and the ID cannot be turned back into the address.
inline std::string lamp_id(const uint8_t salt[SALT_LEN], const char *protocol, const uint8_t mac[6]) {
  std::vector<uint8_t> in(salt, salt + SALT_LEN);
  in.insert(in.end(), protocol, protocol + strlen(protocol));
  in.push_back(0);
  in.insert(in.end(), mac, mac + 6);
  uint8_t d[32];
  sha256(in.data(), in.size(), d);
  char b[9];
  snprintf(b, sizeof(b), "%02x%02x%02x%02x", d[0], d[1], d[2], d[3]);
  return b;
}

// A value for a report line: printable ASCII without ':' runs or newlines, at most `max` characters. Anything else
// becomes '?', so nothing can break the line format or smuggle a second line in.
inline std::string clean_value(const std::string &v, size_t max = 64) {
  std::string out;
  for (char c : v) {
    if (out.size() >= max)
      break;
    out += (c >= 0x20 && c < 0x7f) ? c : '?';
  }
  return out;
}

// A token from an advertised name: letters, digits, '-', '_' and '.' up to the first other character, at most `max`
// (16). "MELK-OA21   2A" -> "MELK-OA21" (the suffix is the last address byte and is left out).
inline std::string name_token(const std::string &name, size_t max = 16) {
  std::string out;
  for (char c : name) {
    const bool ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-' ||
                    c == '_' || c == '.';
    if (!ok || out.size() >= max)
      break;
    out += c;
  }
  return out;
}

// --- report -----------------------------------------------------------------------------------------------------
struct ReportInput {
  std::string firmware;  // repo version (git describe) or "unknown"
  std::string esphome;
  std::string chip;
  std::string protocol;
  std::vector<std::string> lamp_lines;  // Driver::describe
  std::vector<StepRecord> steps;
  StepRecord restore;
  std::string outcome;
  uint32_t elapsed_ms{0};
};

struct Counts {
  int confirmed{0}, mismatch{0}, no_reply{0}, unconfirmed{0}, sent{0}, not_sent{0}, skipped{0}, interrupted{0};
};
inline Counts count_results(const std::vector<StepRecord> &steps) {
  Counts c;
  for (const auto &s : steps) {
    switch (s.result) {
      case Result::CONFIRMED: c.confirmed++; break;
      case Result::MISMATCH: c.mismatch++; break;
      case Result::NO_REPLY: c.no_reply++; break;
      case Result::UNCONFIRMED: c.unconfirmed++; break;
      case Result::SENT: c.sent++; break;
      case Result::NOT_SENT: c.not_sent++; break;
      case Result::SKIPPED: c.skipped++; break;
      case Result::INTERRUPTED: c.interrupted++; break;
      default: break;
    }
  }
  return c;
}

inline std::string step_line(const std::string &label, const StepRecord &s) {
  std::string out = label + ": sent=" + (s.sent_unknown ? "unknown" : (s.sent ? "yes" : "no")) + " result=" + result_name(s.result);
  char b[24];
  if (s.attempts >= 0) {
    snprintf(b, sizeof(b), " attempts=%d", (int) s.attempts);
    out += b;
  }
  if (s.replies >= 0) {
    snprintf(b, sizeof(b), " replies=%d", (int) s.replies);
    out += b;
  }
  if (s.ms >= 0) {
    snprintf(b, sizeof(b), " ms=%d", (int) s.ms);
    out += b;
  }
  if (!s.from.empty())
    out += " from=" + name_token(s.from, 32);
  if (!s.note.empty())
    out += " note=" + name_token(s.note, 32);
  return out;
}

// The body: every line between the begin marker and the check line, each ending in "\n". The CRC covers exactly it.
inline std::string report_body(const ReportInput &in) {
  std::string b;
  auto line = [&b](const std::string &l) { b += clean_value(l, 200) + "\n"; };
  char t[64];
  snprintf(t, sizeof(t), "format: %d", REPORT_FORMAT);
  line(t);
  line("firmware: " + clean_value(in.firmware, 48));
  line("esphome: " + clean_value(in.esphome, 24));
  line("chip: " + clean_value(in.chip, 40));
  line("protocol: " + clean_value(in.protocol, 16));
  for (const auto &l : in.lamp_lines)
    line(l);
  for (size_t i = 0; i < in.steps.size(); i++) {
    snprintf(t, sizeof(t), "step %u %s", (unsigned) (i + 1), name_token(in.steps[i].name).c_str());
    line(step_line(t, in.steps[i]));
  }
  line(step_line("restore", in.restore));
  snprintf(t, sizeof(t), " elapsed_ms=%u", (unsigned) in.elapsed_ms);
  line("outcome: " + name_token(in.outcome) + t);
  const Counts c = count_results(in.steps);
  char s[200];
  snprintf(s, sizeof(s),
           "summary: steps=%u confirmed=%d mismatch=%d no_reply=%d unconfirmed=%d sent=%d not_sent=%d skipped=%d "
           "interrupted=%d",
           (unsigned) in.steps.size(), c.confirmed, c.mismatch, c.no_reply, c.unconfirmed, c.sent, c.not_sent,
           c.skipped, c.interrupted);
  line(s);
  return b;
}

// The whole block: begin marker, body, "check: crc32=........", end marker; lines end in "\n".
inline std::string build_report(const ReportInput &in, uint32_t *crc_out = nullptr) {
  const std::string body = report_body(in);
  const uint32_t crc = crc32(body);
  if (crc_out != nullptr)
    *crc_out = crc;
  char c[32];
  snprintf(c, sizeof(c), "check: crc32=%08x\n", (unsigned) crc);
  return std::string(REPORT_BEGIN) + "\n" + body + c + REPORT_END + "\n";
}

// One short line for a text sensor (Home Assistant keeps states up to 255 characters).
inline std::string build_summary(const ReportInput &in, const std::string &label, uint32_t crc) {
  const Counts c = count_results(in.steps);
  const int run = static_cast<int>(in.steps.size()) - c.skipped;
  char b[160];
  if (c.sent > 0 && c.confirmed == 0)
    snprintf(b, sizeof(b), "%s %s: %s, %d of %d sent (no readback), crc32 %08x", clean_value(in.protocol, 16).c_str(),
             clean_value(label, 40).c_str(), name_token(in.outcome).c_str(), c.sent, run, (unsigned) crc);
  else
    snprintf(b, sizeof(b), "%s %s: %s, %d of %d confirmed, crc32 %08x", clean_value(in.protocol, 16).c_str(),
             clean_value(label, 40).c_str(), name_token(in.outcome).c_str(), c.confirmed, run, (unsigned) crc);
  return b;
}

}  // namespace bridge_self_test
}  // namespace esphome
