// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// License: LICENSE (GPL-3.0-or-later). Provenance: CREDITS.md.
// Host test of the self-test core (components/bridge_self_test/self_test_core.h) on a fake clock: the step table,
// the runner (pacing, prepare, timeouts, skipped steps, restore, cancel, interruption, refusal while running), the
// checksums (CRC-32 and SHA-256 against published vectors), the salted lamp ID and the report format.
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include "self_test_core.h"

using namespace esphome::bridge_self_test;

static int failures = 0;
#define CHECK(cond, msg) do { if (!(cond)) { printf("FAIL: %s (line %d)\n", msg, __LINE__); failures++; } } while (0)

static std::string hex(const uint8_t *d, size_t n) {
  std::string s;
  char b[3];
  for (size_t i = 0; i < n; i++) { snprintf(b, sizeof(b), "%02x", d[i]); s += b; }
  return s;
}
static std::string sha_hex(const std::string &s) {
  uint8_t d[32];
  sha256(reinterpret_cast<const uint8_t *>(s.data()), s.size(), d);
  return hex(d, 32);
}

// --- fake driver ---------------------------------------------------------------------------------------------------
struct FakeDriver : Driver {
  const char *refuse{nullptr};
  uint32_t prepare_ms{100};
  bool restore_known{true};
  bool interrupt{false};
  Sent sent_state{Sent::UNKNOWN};       // what step_sent() says
  const char *interrupt_word{nullptr};  // the driver's own note for the interruption
  bool white_only{false};
  int32_t never_answer_step{-1};       // this step (0-based among sent steps) never gets a result
  uint32_t answer_after{300};
  std::vector<std::string> log;       // "prepare@t", "step:<name>@t", "restore@t", "timeout@t", "finish"
  uint32_t prepared_at{0}, started_at{0};
  bool in_restore{false};
  int sent{0};
  bool finished{false};

  const char *refuse_reason() const override { return refuse; }
  void prepare_start(uint32_t now) override { prepared_at = now; log.push_back("prepare@" + std::to_string(now)); }
  bool prepare_done(uint32_t now) override { return now - prepared_at >= prepare_ms; }
  bool step_applies(const StepDef &s) const override { return !(white_only && s.color_only); }
  void step_start(const StepDef &s, uint32_t now) override {
    started_at = now;
    in_restore = false;
    sent++;
    log.push_back(std::string("step:") + s.name + "@" + std::to_string(now));
  }
  bool restore_start(uint32_t now) override {
    if (!restore_known) return false;
    started_at = now;
    in_restore = true;
    log.push_back("restore@" + std::to_string(now));
    return true;
  }
  bool poll(uint32_t now, StepRecord &rec) override {
    if (!in_restore && sent - 1 == never_answer_step) return false;
    if (now - started_at < answer_after) return false;
    rec = StepRecord{};  // drivers fill the whole record (the runner keeps the name)
    rec.sent = true;
    rec.result = in_restore ? Result::CONFIRMED : Result::CONFIRMED;
    rec.attempts = 1;
    rec.replies = 1;
    rec.ms = static_cast<int32_t>(now - started_at);
    return true;
  }
  void timeout(uint32_t now, StepRecord &rec) override {
    log.push_back("timeout@" + std::to_string(now));
    rec = StepRecord{};
    rec.sent = true;
    rec.result = Result::NO_REPLY;
    rec.note = "timeout";
  }
  bool interrupted() const override { return interrupt; }
  Sent step_sent() const override { return sent_state; }
  const char *interrupt_note() const override { return interrupt ? interrupt_word : nullptr; }
  void describe(std::vector<std::string> &lines) const override { lines.push_back("lamp: fake"); }
  const char *protocol() const override { return "fake"; }
  std::string label() const override { return "light 1"; }
  void finish() override { finished = true; log.push_back("finish"); }
};

static uint32_t run(Runner &r, uint32_t from, uint32_t until, int *finished_count = nullptr) {
  uint32_t t = from;
  for (; t < until && r.running(); t += 10)
    if (r.loop(t) && finished_count) (*finished_count)++;
  return t;
}

static void test_tables() {
  CHECK(STEP_COUNT == 7, "seven steps");
  const char *names[] = {"on", "red", "green", "blue", "dim25", "bright100", "off"};
  for (size_t i = 0; i < STEP_COUNT; i++) CHECK(strcmp(step_def(i).name, names[i]) == 0, "step order");
  CHECK(step_def(1).color_only && step_def(2).color_only && step_def(3).color_only, "color steps marked");
  CHECK(!step_def(0).color_only && !step_def(4).color_only && !step_def(6).on, "white and off steps");
  CHECK(percent_to_255(25) == 64 && percent_to_255(100) == 255 && percent_to_255(0) == 0 && percent_to_255(50) == 128,
        "percent to 0..255");
  CHECK(step_def(4).percent == 25 && step_def(5).percent == 100, "dim and bright levels");
}

static void test_checksums() {
  CHECK(crc32("123456789") == 0xCBF43926u, "CRC-32 check value");
  CHECK(crc32("") == 0, "CRC-32 of nothing");
  CHECK(sha_hex("abc") == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", "SHA-256 abc");
  CHECK(sha_hex("") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", "SHA-256 empty");
  CHECK(sha_hex("abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq") ==
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1",
        "SHA-256 two blocks");
  std::string m(1000, 'a');
  CHECK(sha_hex(m) == "41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3", "SHA-256 1000 x a");
}

static void test_privacy_helpers() {
  const uint8_t mac[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x01};
  const uint8_t mac2[6] = {0xBE, 0x28, 0x4A, 0x00, 0x00, 0x02};
  uint8_t salt[SALT_LEN], salt2[SALT_LEN];
  for (size_t i = 0; i < SALT_LEN; i++) { salt[i] = static_cast<uint8_t>(i * 7 + 1); salt2[i] = static_cast<uint8_t>(i * 7 + 2); }
  CHECK(address_oui(mac) == "BE:28:4A", "OUI is the first three bytes");
  const std::string id = lamp_id(salt, "melk", mac);
  CHECK(id.size() == 8 && id.find_first_not_of("0123456789abcdef") == std::string::npos, "lamp ID is 8 hex digits");
  CHECK(id == lamp_id(salt, "melk", mac), "same lamp, same bridge: same ID");
  CHECK(id != lamp_id(salt2, "melk", mac), "another bridge (salt): another ID");
  CHECK(id != lamp_id(salt, "melk", mac2), "another lamp: another ID");
  CHECK(id != lamp_id(salt, "fastcon", mac), "protocol is part of the ID");
  // The ID is the first 4 bytes of SHA-256(salt | "melk" | 0 | address).
  std::vector<uint8_t> in(salt, salt + SALT_LEN);
  for (char c : std::string("melk")) in.push_back(static_cast<uint8_t>(c));
  in.push_back(0);
  in.insert(in.end(), mac, mac + 6);
  uint8_t d[32];
  sha256(in.data(), in.size(), d);
  CHECK(id == hex(d, 4), "lamp ID = SHA-256 prefix");
  CHECK(name_token("MELK-OA21   2A") == "MELK-OA21", "name: suffix cut");
  CHECK(name_token("MELK-OA21\n2A") == "MELK-OA21", "name: newline cuts");
  CHECK(name_token("Kitchen lamp") == "Kitchen", "name: first token only");
  CHECK(name_token("ABCDEFGHIJKLMNOPQRSTUVWXYZ") == "ABCDEFGHIJKLMNOP", "name: at most 16");
  CHECK(clean_value("a\nb\x01" "c", 64) == "a?b?c", "control characters replaced");
  CHECK(clean_value(std::string(300, 'x'), 64).size() == 64, "value cut");
}

static void test_runner_full_sequence() {
  FakeDriver d;
  Runner r;
  r.set_config(RunnerConfig{2500, 12000, 8000});
  const char *why = nullptr;
  CHECK(r.start(&d, 1000, &why), "starts");
  int done = 0;
  run(r, 1010, 100000, &done);
  CHECK(done == 1, "loop reports the end exactly once");
  CHECK(!r.running() && r.phase() == Runner::Phase::DONE, "done");
  CHECK(r.steps().size() == STEP_COUNT, "seven step records");
  for (const auto &s : r.steps()) CHECK(s.result == Result::CONFIRMED, "every step confirmed");
  for (size_t i = 0; i < r.steps().size(); i++) CHECK(r.steps()[i].name == step_def(i).name, "records carry the step name");
  CHECK(r.restore().name == "restore", "restore record name");
  CHECK(r.restore().result == Result::CONFIRMED, "restored");
  CHECK(r.outcome() == "complete", "outcome complete");
  CHECK(d.finished, "driver finished");
  // Pacing: steps start at least step_interval apart, and the first after prepare.
  std::vector<uint32_t> at;
  for (const auto &l : d.log)
    if (l.compare(0, 5, "step:") == 0) at.push_back(static_cast<uint32_t>(std::stoul(l.substr(l.find('@') + 1))));
  CHECK(at.size() == STEP_COUNT, "seven steps started");
  CHECK(!at.empty() && at[0] >= 1100, "first step after prepare");
  for (size_t i = 1; i < at.size(); i++) CHECK(at[i] - at[i - 1] >= 2500 && at[i] - at[i - 1] < 2600, "paced 2.5 s");
  CHECK(d.log.back() == "finish" && d.log[d.log.size() - 2].compare(0, 8, "restore@") == 0, "restore last, then finish");
  // Starting again after the end works.
  FakeDriver d2;
  CHECK(r.start(&d2, 200000, &why), "a new test after the end");
}

static void test_refusals() {
  FakeDriver d, d2;
  Runner r;
  const char *why = nullptr;
  d.refuse = "busy pairing";
  CHECK(!r.start(&d, 0, &why) && strcmp(why, "busy pairing") == 0, "driver refusal passed on");
  CHECK(!r.running() && d.log.empty(), "nothing started on refusal");
  d.refuse = nullptr;
  CHECK(r.start(&d, 0, &why), "starts");
  CHECK(!r.start(&d2, 10, &why) && strstr(why, "already running") != nullptr, "second test refused while one runs");
  CHECK(d2.log.empty(), "the refused one did nothing");
}

static void test_timeout_and_skip() {
  FakeDriver d;
  d.white_only = true;
  d.never_answer_step = 1;  // the second sent step (dim25 for a white lamp)
  Runner r;
  r.set_config(RunnerConfig{2500, 12000, 8000});
  const char *why = nullptr;
  r.start(&d, 0, &why);
  run(r, 10, 200000);
  CHECK(r.steps().size() == STEP_COUNT, "skipped steps still recorded");
  CHECK(r.steps()[1].result == Result::SKIPPED && r.steps()[2].result == Result::SKIPPED &&
            r.steps()[3].result == Result::SKIPPED,
        "color steps skipped on a white lamp");
  CHECK(r.steps()[1].note == "not_applicable", "skip note");
  CHECK(r.steps()[4].result == Result::NO_REPLY && r.steps()[4].note == "timeout", "silent step times out");
  CHECK(r.steps()[5].result == Result::CONFIRMED, "the test goes on after a timeout");
  const Counts c = count_results(r.steps());
  CHECK(c.skipped == 3 && c.no_reply == 1 && c.confirmed == 3, "counts");
}

static void test_prepare_timeout() {
  FakeDriver d;
  d.prepare_ms = 60000;  // never ready in time
  Runner r;
  r.set_config(RunnerConfig{2500, 12000, 8000});
  const char *why = nullptr;
  r.start(&d, 0, &why);
  run(r, 10, 9000);
  CHECK(r.phase() == Runner::Phase::STEP, "prepare gives up after its timeout and the steps begin");
}

static void test_restore_unknown() {
  FakeDriver d;
  d.restore_known = false;
  Runner r;
  const char *why = nullptr;
  r.start(&d, 0, &why);
  run(r, 10, 100000);
  CHECK(r.restore().result == Result::SKIPPED && r.restore().note == "state_before_unknown", "unknown state: no restore");
  for (const auto &l : d.log) CHECK(l.compare(0, 8, "restore@") != 0, "nothing sent for restore");
}

static void test_cancel() {
  FakeDriver d;
  Runner r;
  r.set_config(RunnerConfig{2500, 12000, 8000});
  const char *why = nullptr;
  r.start(&d, 0, &why);
  run(r, 10, 2700);  // step 2 started at ~2610 and has no result yet
  r.cancel();
  run(r, 2700, 100000);
  CHECK(r.outcome() == "cancelled", "outcome cancelled");
  CHECK(r.steps().size() == 2 && r.steps().back().result == Result::INTERRUPTED && r.steps().back().note == "cancelled",
        "current step ends as interrupted");
  CHECK(r.steps().back().sent_unknown && !r.steps().back().sent, "a driver that can't tell: sent unknown");
  CHECK(step_line("x", r.steps().back()).find(": sent=unknown result=interrupted") != std::string::npos,
        "printed as sent=unknown");
  CHECK(r.restore().result == Result::CONFIRMED, "cancel still restores");
  size_t steps = 0;
  for (const auto &l : d.log) steps += l.compare(0, 5, "step:") == 0;
  CHECK(steps == 2, "no step started after cancel");
  // A cancel while a step that already has its result waits out its interval keeps that result.
  FakeDriver d2;
  Runner r2;
  r2.set_config(RunnerConfig{2500, 12000, 8000});
  r2.start(&d2, 0, &why);
  run(r2, 10, 4000);
  r2.cancel();
  run(r2, 4000, 100000);
  CHECK(r2.steps().size() == 2 && r2.steps().back().result == Result::CONFIRMED, "finished step keeps its result");
  CHECK(r2.outcome() == "cancelled", "cancelled");
}

// A cancel while preparing: nothing was changed yet, so no step is recorded and no restore is sent.
static void test_cancel_during_prepare() {
  FakeDriver d;
  d.prepare_ms = 60000;
  Runner r;
  r.set_config(RunnerConfig{2500, 12000, 8000});
  const char *why = nullptr;
  r.start(&d, 0, &why);
  run(r, 10, 500);
  CHECK(r.phase() == Runner::Phase::PREPARE, "still preparing");
  r.cancel();
  int done = 0;
  run(r, 500, 100000, &done);
  CHECK(done == 1 && r.outcome() == "cancelled", "cancelled");
  CHECK(r.steps().empty(), "no step recorded");
  CHECK(r.restore().result == Result::SKIPPED && r.restore().note == "not_needed" && !r.restore().sent,
        "restore not needed");
  for (const auto &l : d.log) CHECK(l.compare(0, 8, "restore@") != 0 && l.compare(0, 5, "step:") != 0, "nothing sent");
  CHECK(d.finished, "driver finished");
}

static void test_interrupt() {
  FakeDriver d;
  Runner r;
  r.set_config(RunnerConfig{2500, 12000, 8000});
  const char *why = nullptr;
  r.start(&d, 0, &why);
  run(r, 10, 5200);
  d.interrupt = true;
  int done = 0;
  run(r, 5200, 100000, &done);
  CHECK(done == 1 && r.outcome() == "interrupted", "outcome interrupted");
  CHECK(r.steps().size() == 3 && r.steps().back().result == Result::INTERRUPTED &&
            r.steps().back().note == "commanded_elsewhere",
        "the step without a result ends as interrupted");
  CHECK(r.steps()[1].result == Result::CONFIRMED, "earlier steps keep their results");
  CHECK(r.restore().result == Result::SKIPPED && r.restore().note == "interrupted", "no restore after interruption");
  for (const auto &l : d.log) CHECK(l.compare(0, 8, "restore@") != 0, "nothing sent to restore over someone else's change");
  CHECK(d.finished, "driver finished");
  // The driver's own word for the interruption is kept, and whether the step's command went out.
  FakeDriver n;
  n.interrupt_word = "changed_elsewhere";
  n.sent_state = Driver::Sent::YES;
  Runner rn;
  rn.set_config(RunnerConfig{2500, 12000, 8000});
  rn.start(&n, 0, &why);
  run(rn, 10, 5200);
  n.interrupt = true;
  run(rn, 5200, 100000);
  CHECK(rn.steps().size() == 3 && rn.steps().back().result == Result::INTERRUPTED &&
            rn.steps().back().note == "changed_elsewhere",
        "driver's note kept");
  CHECK(rn.steps().back().sent && !rn.steps().back().sent_unknown, "interrupted step that aired: sent=yes");
  // A cancel of a step the driver says did not go out.
  FakeDriver q;
  q.sent_state = Driver::Sent::NO;
  Runner rq;
  rq.set_config(RunnerConfig{2500, 12000, 8000});
  rq.start(&q, 0, &why);
  run(rq, 10, 2700);
  rq.cancel();
  run(rq, 2700, 100000);
  CHECK(!rq.steps().back().sent && !rq.steps().back().sent_unknown, "cancelled step not sent: sent=no");
  // Interrupted during restore: the restore record says whether its command went out.
  FakeDriver w;
  w.sent_state = Driver::Sent::YES;
  w.answer_after = 1000000;  // nothing ever answers: every step times out, then restore waits
  Runner rw;
  rw.set_config(RunnerConfig{100, 200, 100});
  rw.start(&w, 0, &why);
  for (uint32_t t = 10; t < 100000 && rw.phase() != Runner::Phase::RESTORE; t += 10) rw.loop(t);
  CHECK(rw.phase() == Runner::Phase::RESTORE, "restoring");
  w.interrupt = true;
  run(rw, 100000, 200000);
  CHECK(rw.restore().result == Result::INTERRUPTED && rw.restore().sent, "interrupted restore keeps sent=yes");
  // Interrupted while preparing.
  FakeDriver e;
  e.interrupt = true;
  Runner r2;
  r2.start(&e, 0, &why);
  run(r2, 10, 1000);
  CHECK(r2.outcome() == "interrupted" && r2.steps().empty(), "interrupted before any step");
}

static ReportInput sample() {
  ReportInput in;
  in.firmware = "v0.3.1-12-gabcdef0";
  in.esphome = "2026.10.1";
  in.chip = "esp32s3 rev 0.2 cores 2";
  in.protocol = "fastcon";
  in.lamp_lines = {"lamp: light_id=5 kind=color kind_from=default", "readback: status_query"};
  for (size_t i = 0; i < STEP_COUNT; i++) {
    StepRecord s;
    s.name = step_def(i).name;
    s.sent = true;
    s.result = i == 3 ? Result::MISMATCH : Result::CONFIRMED;
    s.attempts = 1;
    s.replies = 2;
    s.ms = 812;
    in.steps.push_back(s);
  }
  in.restore.name = "restore";
  in.restore.sent = true;
  in.restore.result = Result::CONFIRMED;
  in.restore.from = "reply";
  in.outcome = "complete";
  in.elapsed_ms = 23456;
  return in;
}

static void test_report() {
  ReportInput in = sample();
  uint32_t crc = 0;
  const std::string rep = build_report(in, &crc);
  printf("%s", rep.c_str());
  CHECK(rep.compare(0, strlen(REPORT_BEGIN), REPORT_BEGIN) == 0, "begin marker");
  CHECK(rep.size() > 14 && rep.substr(rep.size() - 14) == "---- end ----\n", "end marker");
  CHECK(rep.find("\nformat: 1\n") != std::string::npos, "format line");
  CHECK(rep.find("\nstep 4 blue: sent=yes result=mismatch attempts=1 replies=2 ms=812\n") != std::string::npos,
        "step line");
  CHECK(rep.find("\nrestore: sent=yes result=confirmed from=reply\n") != std::string::npos, "restore line");
  CHECK(rep.find("\noutcome: complete elapsed_ms=23456\n") != std::string::npos, "outcome line");
  CHECK(rep.find("\nsummary: steps=7 confirmed=6 mismatch=1 no_reply=0") != std::string::npos, "summary line");
  // The check line is the CRC of exactly the lines between the begin marker and itself.
  const size_t b = rep.find('\n') + 1;
  const size_t c = rep.find("check: crc32=");
  char want[32];
  snprintf(want, sizeof(want), "check: crc32=%08x\n", (unsigned) crc32(rep.substr(b, c - b)));
  CHECK(rep.compare(c, strlen(want), want) == 0 && crc == crc32(rep.substr(b, c - b)), "check line covers the body");
  // Changing one character changes the check.
  ReportInput in2 = sample();
  in2.steps[0].ms = 813;
  uint32_t crc2 = 0;
  build_report(in2, &crc2);
  CHECK(crc2 != crc, "edit changes the check");
  // Same input, same report.
  CHECK(build_report(sample()) == rep, "deterministic");
  // Values cannot break lines.
  ReportInput in3 = sample();
  in3.firmware = "v1\nformat: 9";
  in3.lamp_lines.push_back("evil\r\nsummary: steps=0");
  const std::string rep3 = build_report(in3);
  CHECK(rep3.find("\nformat: 9") == std::string::npos && rep3.find("\nsummary: steps=0") == std::string::npos,
        "no injected lines");
  // A note is a single token.
  ReportInput in4 = sample();
  in4.steps[0].note = "a b=c";
  CHECK(build_report(in4).find("note=a\n") != std::string::npos, "note cut at the first space");
  in4.steps[0].note = "commanded_elsewhere_and_more_words_here";
  CHECK(build_report(in4).find("note=commanded_elsewhere_and_more_wor\n") != std::string::npos, "note up to 32");
  // Summary fits a text sensor.
  const std::string sum = build_summary(in, "light 5", crc);
  CHECK(sum.size() < 255, "summary under 255 characters");
  char crc_hex[12];
  snprintf(crc_hex, sizeof(crc_hex), "%08x", (unsigned) crc);
  CHECK(sum.find("6 of 7 confirmed") != std::string::npos && sum.find(crc_hex) != std::string::npos, "summary text");
  ReportInput m = sample();
  m.protocol = "elk_bledom";
  for (auto &s : m.steps) s.result = Result::SENT;
  CHECK(build_summary(m, "lamp 1a2b3c4d", 0).find("7 of 7 sent (no readback)") != std::string::npos, "MELK summary");
}

int main() {
  test_tables();
  test_checksums();
  test_privacy_helpers();
  test_runner_full_sequence();
  test_refusals();
  test_timeout_and_skip();
  test_prepare_timeout();
  test_restore_unknown();
  test_cancel();
  test_cancel_during_prepare();
  test_interrupt();
  test_report();
  if (failures) {
    printf("%d failure(s)\n", failures);
    return 1;
  }
  printf("self-test core: all passed\n");
  return 0;
}
