// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Which lamps the primary asks about, and when (fastcon_readback.h).
#include <algorithm>
#include <vector>
#include "check.h"
#include "fastcon_readback.h"

using esphome::fastcon::Readback;
int g_failed = 0, g_checks = 0;
using Ids = std::vector<int>;

struct R {
  Readback r;
  uint32_t now;
  explicit R(uint32_t poll = 0, Ids lights = {7, 8, 9, 10, 11, 12}, uint32_t start = 1000) : now(start) {
    r.setup(5000, poll);
    for (int i : lights)
      r.add_light(i);
  }
  Ids next() {
    uint8_t out[8];
    const uint8_t n = r.next(now, out, 8);
    return Ids(out, out + n);
  }
  Ids ask() {  // as the primary does: the query goes out
    uint8_t out[8];
    const uint8_t n = r.next(now, out, 8);
    if (n > 0)
      r.asked(out, n, now);
    return Ids(out, out + n);
  }
};

static void test_after_a_command() {
  R t;
  CHECK(t.next().empty());  // nothing by itself without polling
  t.r.commanded(9, t.now);
  CHECK(!t.r.fresh(9));
  t.now += 4999;
  CHECK(t.next().empty());
  t.r.commanded(9, t.now);  // dimming: the wait starts again
  t.now += 4999;
  CHECK(t.next().empty());
  t.now += 1;
  CHECK((t.ask() == Ids{9}) && t.r.fresh(9) && !t.r.fresh(8));
  t.r.answered(9);
  t.now += 600000;
  CHECK(t.next().empty());
}

// The clock goes on while a loop pass runs: a question asked from a callback is a little later than the pass.
static void test_later_than_the_pass() {
  R t;
  t.r.commanded(9, t.now);
  t.now += 5000;
  for (int i = 0; i < Readback::SILENT; i++) {
    CHECK((t.ask() == Ids{9}));
    if (i == Readback::SILENT - 1)
      CHECK(!t.r.silent(9, t.now - 1));  // it can still be answered
    t.now += Readback::RETRY_MS;
  }
  CHECK(t.r.silent(9, t.now));
}

static void test_retries_then_gives_up() {
  R t;
  t.r.commanded(11, t.now);
  t.now += 5000;
  for (int i = 0; i < 3; i++) {
    CHECK((t.ask() == Ids{11}));
    CHECK(!t.r.silent(11, t.now));  // the last question may still be answered
    t.now += Readback::RETRY_MS - 1;
    CHECK(t.next().empty());
    t.now += 1;
  }
  CHECK(t.next().empty() && t.r.silent(11, t.now));
  // Known not to answer: one question per command, and the others don't wait for it.
  t.r.commanded(11, t.now);
  t.now += 100;
  t.r.commanded(9, t.now);
  t.now += 4900;
  CHECK((t.ask() == Ids{11}));
  t.now += 100;
  CHECK((t.ask() == Ids{9}));
  t.r.answered(9);
  t.now += 60000;
  CHECK(t.next().empty());
  t.r.answered(11);
  CHECK(!t.r.silent(11, t.now));
}

static void test_old_answers_do_not_count() {
  R t;
  t.r.commanded(9, t.now);
  t.now += 5000;
  t.ask();
  t.now += 1000;
  t.r.commanded(9, t.now);  // a new command while the question is out
  CHECK(!t.r.fresh(9));
  t.now += 5000;
  CHECK((t.ask() == Ids{9}) && t.r.fresh(9));
  t.now += 1000;
  t.r.commanded(9, t.now);
  t.r.answered(9);  // the lamp is alive, but it was not asked about this command yet
  t.now += 5000;
  CHECK((t.ask() == Ids{9}));
  // Questions cut short by the next command are no missed answers.
  for (int i = 0; i < 5; i++) {
    t.r.commanded(9, t.now);
    t.now += 5000;
    CHECK((t.ask() == Ids{9}));
  }
  t.now += Readback::RETRY_MS;
  CHECK(!t.r.silent(9, t.now));
}

static void test_group_command_asks_all() {
  R t(0, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10});
  t.r.commanded(0, t.now);
  t.now += 5000;
  CHECK((t.ask() == Ids{1, 2, 3, 4, 5, 6, 7, 8}));
  CHECK(t.next().empty());  // the answers first
  for (int i = 1; i <= 8; i++)
    t.r.answered(i);
  CHECK((t.ask() == Ids{9, 10}));
}

static void test_polling_in_turn() {
  R t(60000);
  CHECK((t.ask() == Ids{7, 8, 9, 10}));
  for (int i : {7, 8, 9, 10})
    t.r.answered(i);
  t.now += 59999;
  CHECK(t.next().empty());
  t.now += 1;
  CHECK((t.ask() == Ids{11, 12, 7, 8}));
  // Not while someone uses the lamps, also not with a command stamped a moment ahead of this loop's clock.
  t.now += 60000;
  t.r.commanded(9, t.now + 3);
  CHECK(t.next().empty());
  t.now += 5003;
  CHECK((t.ask() == Ids{9}));
  t.r.answered(9);
  t.now += 59999;
  CHECK(t.next().empty());
  t.now += 1;
  CHECK((t.next() == Ids{9, 10, 11, 12}));
}

static void test_polling_finds_silent_lamps() {
  R t(60000, {7, 8});
  for (int i = 0; i < 3; i++) {
    CHECK((t.ask() == Ids{7, 8}));
    t.r.answered(7);
    t.now += 60000;
  }
  CHECK(t.r.silent(8, t.now) && !t.r.silent(7, t.now));
  t.ask();
  CHECK(t.r.silent(8, t.now));  // also while it is asked once more
}

static void test_refused_queries() {
  R t;
  t.r.commanded(9, t.now);
  t.now += 5000;
  for (int i = 0; i < 6; i++) {  // the secondary is busy: not the lamp's fault, and asked again
    CHECK((t.ask() == Ids{9}));
    t.r.not_asked(t.now + 40);
    CHECK(!t.r.fresh(9) && !t.r.silent(9, t.now + 40));
    t.now += Readback::RETRY_MS + 40;
  }
}

static void test_ask_all_now() {
  R t(0, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10});
  t.r.commanded(2, t.now);
  t.r.ask_all(t.now);
  CHECK((t.ask() == Ids{1, 3, 4, 5, 6, 7, 8, 9}));  // 2 has not settled
  for (int i : {1, 3, 4, 5, 6, 7, 8})
    t.r.answered(i);
  CHECK(t.next().empty());
  t.now += Readback::WAIT_MS;
  CHECK((t.ask() == Ids{2, 10}));
  t.r.answered(2);
  t.r.answered(10);
  t.now += 600000;
  CHECK(t.next().empty());  // each once, also the one that did not answer
  t.r.commanded(9, t.now);
  t.now += 5000;
  CHECK((t.ask() == Ids{9}));
  t.now += Readback::WAIT_MS;
  CHECK(t.next().empty());  // waits for its retry
  t.r.ask_all(t.now);
  CHECK(t.next().size() == 8);
  t.now += Readback::RETRY_MS;
}

static void test_silent_lamps_are_asked_less_and_less() {
  R t(60000, {7, 8});
  std::vector<uint32_t> at;
  for (uint32_t s = 0; s < 6 * 3600; s++) {
    const Ids ids = t.ask();
    if (std::count(ids.begin(), ids.end(), 7))
      t.r.answered(7);
    if (std::count(ids.begin(), ids.end(), 8))
      at.push_back(t.now / 1000);
    t.now += 1000;
  }
  CHECK(at.size() > 24 && at.size() < 34);
  CHECK(at[1] - at[0] == 60 && at[2] - at[1] == 60 && at[3] - at[2] == 120 && at[4] - at[3] == 240);
  CHECK(at.back() - at[at.size() - 2] == Readback::REST_MAX_MS / 1000);
  // A command, or an answer, and it has its turn again.
  t.r.commanded(8, t.now);
  t.now += 5000;
  CHECK((t.ask() == Ids{8}));
  t.r.answered(8);
  t.now += 60000;
  CHECK((t.next() == Ids{7, 8} || t.next() == Ids{8, 7}));
}

static void test_shorter_wait() {
  R t;
  t.r.setup(5000, 0, 6500);
  t.r.commanded(9, t.now);
  t.now += 2000;
  t.r.commanded(8, t.now);
  t.now += 3000;
  CHECK((t.ask() == Ids{9}));
  t.now += 6499;
  CHECK(t.next().empty());
  t.now += 1;
  CHECK((t.next() == Ids{8}));
}

static void test_known_from_elsewhere() {
  R t;
  t.r.commanded(9, t.now);
  CHECK(t.r.due(9) && !t.r.due(8));
  t.r.done(9);
  t.now += 60000;
  CHECK(!t.r.due(9) && t.next().empty());
}

// One query holds light IDs up to 103 apart.
static void test_far_apart_lamps_are_asked_apart() {
  R t(60000, {1, 104, 105, 250});
  t.r.commanded(0, t.now);
  t.now += 5000;
  CHECK((t.ask() == Ids{1, 104}));
  t.r.answered(1);
  t.r.answered(104);
  CHECK((t.ask() == Ids{105}));
  t.r.answered(105);
  CHECK((t.ask() == Ids{250}));
  t.r.answered(250);
  t.now += 60000;
  CHECK((t.ask() == Ids{1, 104}));  // in turn too
  t.r.answered(1);
  t.r.answered(104);
  t.now += 60000;
  CHECK((t.ask() == Ids{105}));
}

static void test_clock_wrap() {
  R t(60000, {7, 8, 9, 10, 11, 12}, 0xffffffff - 2000);
  t.r.commanded(9, t.now);
  t.now += 4999;
  CHECK(t.next().empty());
  t.now += 1;
  CHECK((t.ask() == Ids{9}));
  t.r.answered(9);
  t.now += 60000;
  CHECK((t.next() == Ids{7, 8, 9, 10}));
}

static const uint32_t DAY = 24u * 3600 * 1000;

// Routine questions go on for ever, also when the last command is more than half the clock's range (24.8 days) ago.
static void test_polling_for_two_months() {
  R t(60000, {7, 8});
  t.r.commanded(7, t.now);
  uint32_t last = t.now, longest = 0;
  for (uint32_t s = 0; s < 60 * 24 * 3600; s += 5) {
    t.now += 5000;
    const Ids ids = t.ask();
    if (ids.empty())
      continue;
    for (int i : ids)
      t.r.answered(i);
    longest = std::max(longest, t.now - last);
    last = t.now;
  }
  CHECK(longest <= 65000 && t.now - last <= 65000);
}

// The link is down for 30 days: a lamp that was due then is asked as soon as it is back, and so is the next turn.
static void test_long_time_without_a_link() {
  R t(60000, {7, 8});
  t.r.commanded(7, t.now);
  for (int h = 0; h < 30 * 24; h++)
    t.r.loop(t.now += DAY / 24);
  CHECK((t.ask() == Ids{7}));
  t.r.answered(7);
  t.now += 60000;
  CHECK((t.ask() == Ids{7, 8}));
}

static void test_no_lights() {
  R t(60000, {});
  t.r.commanded(9, t.now);
  t.now += 5000;
  CHECK(t.next().empty() && !t.r.fresh(9) && !t.r.silent(9, t.now));
}

// Lamps the caller can't ask now: the others are asked meanwhile, and these keep their turn.
static void test_skipped_lamps_hold_nobody_up() {
  R t(60000, {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12});
  bool busy = true;
  auto ask = [&]() {
    uint8_t out[8];
    const uint8_t n = t.r.next(t.now, out, 8, [&](uint8_t id) { return busy && id <= 9; });
    if (n > 0)
      t.r.asked(out, n, t.now);
    for (int i = 0; i < n; i++)
      t.r.answered(out[i]);
    return Ids(out, out + n);
  };
  CHECK((ask() == Ids{10, 11, 12}));  // in turn
  t.r.commanded(0, t.now);
  t.now += 5000;
  CHECK((ask() == Ids{10, 11, 12}));  // after a command
  CHECK(ask().empty());
  busy = false;
  CHECK((ask() == Ids{1, 2, 3, 4, 5, 6, 7, 8}));
  CHECK((ask() == Ids{9}));
}

static void test_resends_are_no_commands() {
  // A command every lamp hears of again every 4 s: the question comes `settle` after the command all the same.
  R t(60000);
  t.r.asked(nullptr, 0, t.now);  // the routine question was just out
  t.r.commanded(9, t.now);
  for (int i = 0; i < 4999; i++) {
    t.now++;
    if (i % 1000 == 0)
      t.r.resent(9, t.now);
    CHECK(t.next().empty());
  }
  t.now++;
  t.r.resent(9, t.now);
  CHECK((t.ask() == Ids{9}));
  t.r.resent(9, t.now);
  CHECK(t.r.fresh(9));  // the question still counts
  // No answer: asked three times, with the resends going on, and then not again after a command.
  int asked = 1;
  for (int i = 1; i < 57000; i++) {
    t.now++;
    if (i % 4000 == 0)
      t.r.resent(9, t.now);
    asked += t.ask() == Ids{9};
  }
  CHECK(asked == 3 && t.r.silent(9, t.now));
  // Routine questions go on in between: 60 s after the last one.
  bool routine = false;
  for (int i = 0; i < 60000; i++) {
    t.now++;
    if (i % 4000 == 0)
      t.r.resent(9, t.now);
    routine |= t.ask().size() == 4;
  }
  CHECK(routine);
}

static void test_asked_again_after_a_resend() {
  R t;
  t.r.commanded(9, t.now);
  t.now += 5000;
  CHECK((t.ask() == Ids{9}));
  t.r.answered(9);  // not applied yet, say
  t.r.resent(8, t.now);
  t.now += 3000;
  t.r.resent(9, t.now);  // this one may change the lamp
  t.now += 4000;
  t.r.resent(9, t.now);
  t.now += Readback::RETRY_MS - 4000 - 1;
  CHECK(t.next().empty());
  t.now += 1;
  CHECK((t.ask() == Ids{9}));
  t.r.answered(9);
  t.now += 600000;
  CHECK(t.next().empty());  // no more resends: no more questions
  // A new command after an answer: only its own time counts.
  t.r.commanded(9, t.now);
  t.r.resent(9, t.now);
  t.now += 5000;
  CHECK((t.ask() == Ids{9}));
}

int main() {
  RUN(test_after_a_command);
  RUN(test_later_than_the_pass);
  RUN(test_retries_then_gives_up);
  RUN(test_old_answers_do_not_count);
  RUN(test_resends_are_no_commands);
  RUN(test_asked_again_after_a_resend);
  RUN(test_group_command_asks_all);
  RUN(test_polling_in_turn);
  RUN(test_polling_finds_silent_lamps);
  RUN(test_refused_queries);
  RUN(test_ask_all_now);
  RUN(test_silent_lamps_are_asked_less_and_less);
  RUN(test_shorter_wait);
  RUN(test_known_from_elsewhere);
  RUN(test_far_apart_lamps_are_asked_apart);
  RUN(test_clock_wrap);
  RUN(test_polling_for_two_months);
  RUN(test_long_time_without_a_link);
  RUN(test_no_lights);
  RUN(test_skipped_lamps_hold_nobody_up);
  printf("%d checks, %d failed\n", g_checks, g_failed);
  return g_failed != 0;
}
