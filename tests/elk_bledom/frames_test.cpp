// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
#include <cstdio>
#include <string>
#include "elk_bledom_frames.h"
using namespace esphome::elk_bledom;
typedef std::vector<uint8_t> F;
int fails = 0;
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)
static ElkBledomJob job(uint8_t last, uint8_t tag, uint8_t b0 = 0) {
  ElkBledomJob j; for (int i = 0; i < 6; i++) j.mac[i] = 0xBE; j.mac[5] = last; j.tag = tag; j.frames.push_back(F{b0}); return j;
}
int main() {
  CHECK(elk_bledom_frame_power(true) == (F{0x7E,0x04,0x04,0xF0,0x00,0x01,0xFF,0x00,0xEF}));
  CHECK(elk_bledom_frame_power(false) == (F{0x7E,0x04,0x04,0x00,0x00,0x00,0xFF,0x00,0xEF}));
  CHECK(elk_bledom_frame_rgb(1,2,3) == (F{0x7E,0x07,0x05,0x03,1,2,3,0x10,0xEF}));
  CHECK(elk_bledom_frame_brightness(100) == (F{0x7E,0x04,0x01,100,0x01,0xFF,0xFF,0x00,0xEF}));
  CHECK(elk_bledom_frame_brightness(250)[3] == 100);
  CHECK(elk_bledom_frame_scene(11) == (F{0x7E,0x05,0x31,11,0x07,0xFF,0xFF,0x01,0xEF}));
  CHECK(elk_bledom_frame_scene(0)[3] == 1 && elk_bledom_frame_scene(99)[3] == 28);
  CHECK(elk_bledom_frame_symphony(212) == (F{0x7E,0x05,0x03,212,0x06,0xFF,0xFF,0x00,0xEF}));
  CHECK(elk_bledom_frame_symphony(0)[3] == 1);
  CHECK(elk_bledom_frame_speed(50) == (F{0x7E,0x04,0x02,50,0xFF,0xFF,0xFF,0x00,0xEF}));
  CHECK(elk_bledom_u8(0) == 0 && elk_bledom_u8(1) == 255 && elk_bledom_u8(0.5f) == 128 && elk_bledom_u8(-1) == 0 && elk_bledom_u8(2) == 255);
  CHECK(elk_bledom_percent(0.004f, true) == 1 && elk_bledom_percent(0, true) == 1 && elk_bledom_percent(0, false) == 0);
  CHECK(elk_bledom_percent(1, true) == 100 && elk_bledom_percent(0.555f, true) == 56);
  // snapshots: color unscaled by brightness, scaled by color_brightness; pct min 1
  ElkBledomSnap sn = elk_bledom_snap(1, 0.5f, 0, 0.5f, 1);
  CHECK(sn.r == 255 && sn.g == 128 && sn.b == 0 && sn.pct == 50);
  ElkBledomSnap cbs = elk_bledom_snap(1, 1, 1, 1, 0.5f);   // color_brightness must scale the color, brightness must not
  CHECK(cbs.r == 128 && cbs.pct == 100);
  CHECK(elk_bledom_snap(1, 1, 1, 0.001f, 1).pct == 1 && elk_bledom_snap(1, 1, 1, 0.001f, 1).r == 255);
  auto off = elk_bledom_light_frames(false, sn);
  CHECK(off.size() == 1 && off[0] == elk_bledom_frame_power(false));
  auto on = elk_bledom_light_frames(true, elk_bledom_snap(1, 0, 0, 0.5f, 1));
  CHECK(on.size() == 3 && on[0] == elk_bledom_frame_power(true) && on[1] == elk_bledom_frame_rgb(255, 0, 0) &&
        on[2] == elk_bledom_frame_brightness(50));
  // effect handling decisions
  ElkBledomSnap red = elk_bledom_snap(1, 0, 0, 1, 1), blue = elk_bledom_snap(0, 0, 1, 1, 1), dim = elk_bledom_snap(1, 0, 0, 0.3f, 1);
  CHECK(elk_bledom_light_action(false, false, true, red, blue) == ElkBledomAction::LIGHT_FRAMES);
  CHECK(elk_bledom_light_action(false, true, true, red, blue) == ElkBledomAction::LIGHT_FRAMES);   // effect just ended: send color
  CHECK(elk_bledom_light_action(true, true, true, red, blue) == ElkBledomAction::NOTHING);         // effect just started
  CHECK(elk_bledom_light_action(true, false, true, red, red) == ElkBledomAction::NOTHING);
  CHECK(elk_bledom_light_action(true, false, true, red, blue) == ElkBledomAction::END_EFFECT);
  CHECK(elk_bledom_light_action(true, false, true, red, dim) == ElkBledomAction::BRIGHTNESS_ONLY);
  // L7: switched off (brightness 0 without explicit off) while an effect is selected
  CHECK(elk_bledom_light_action(true, false, false, red, dim) == ElkBledomAction::OFF_END_EFFECT);
  CHECK(elk_bledom_light_action(true, true, false, red, red) == ElkBledomAction::OFF_END_EFFECT);
  CHECK(elk_bledom_light_action(false, false, false, red, red) == ElkBledomAction::LIGHT_FRAMES);
  CHECK(elk_bledom_light_action(true, false, true, red, elk_bledom_snap(1, 0, 0.01f, 0.3f, 1)) == ElkBledomAction::END_EFFECT);
  // effects
  auto ef = elk_bledom_effect_frames(true, 11);
  CHECK(ef.size() == 2 && ef[0] == elk_bledom_frame_power(true) && ef[1] == elk_bledom_frame_scene(11));
  CHECK(elk_bledom_effect_frames(false, 5)[1] == elk_bledom_frame_symphony(5));
  // mac
  uint8_t m[6];
  CHECK(elk_bledom_parse_mac("BE:28:4A:00:00:2A", m) && m[0] == 0xBE && m[5] == 0x2A);
  CHECK(!elk_bledom_parse_mac("BE:28:4A:00:00", m) && !elk_bledom_parse_mac("BE:28:4A:00:00:2A:00", m) && !elk_bledom_parse_mac("", m));
  // coalescing
  std::deque<ElkBledomJob> q;
  CHECK(elk_bledom_enqueue(q, job(1, 1, 10), 4) == ElkBledomEnqueue::ADDED);
  CHECK(elk_bledom_enqueue(q, job(1, 1, 11), 4) == ElkBledomEnqueue::REPLACED);   // pending, same lamp+tag: replaced
  CHECK(q.size() == 1 && q[0].frames[0][0] == 11);
  CHECK(elk_bledom_enqueue(q, job(2, 1, 20), 4) == ElkBledomEnqueue::ADDED);     // other lamp: own job
  CHECK(elk_bledom_enqueue(q, job(1, 1, 12), 4) == ElkBledomEnqueue::REPLACED);  // other lamp's job in between is irrelevant
  CHECK(q.size() == 2 && q[0].frames[0][0] == 12);
  // L4: a raw write queued after the light job blocks replacing it; the new state goes behind the raw write
  CHECK(elk_bledom_enqueue(q, job(1, 0, 30), 4) == ElkBledomEnqueue::ADDED);
  CHECK(elk_bledom_enqueue(q, job(1, 1, 13), 4) == ElkBledomEnqueue::ADDED);
  CHECK(q.size() == 4 && q[0].frames[0][0] == 12 && q[2].frames[0][0] == 30 && q[3].frames[0][0] == 13);
  CHECK(elk_bledom_enqueue(q, job(1, 1, 14), 4) == ElkBledomEnqueue::REPLACED);  // replace works even when full
  CHECK(q.size() == 4 && q[3].frames[0][0] == 14 && q[0].frames[0][0] == 12);
  CHECK(elk_bledom_enqueue(q, job(3, 1, 40), 4) == ElkBledomEnqueue::FULL);
  CHECK(elk_bledom_enqueue(q, job(1, 0, 32), 4) == ElkBledomEnqueue::FULL);
  // a different tag after it (brightness-only job) also blocks replacing the older light job
  q.clear();
  CHECK(elk_bledom_enqueue(q, job(1, 1, 1), 8) == ElkBledomEnqueue::ADDED);
  CHECK(elk_bledom_enqueue(q, job(1, 2, 2), 8) == ElkBledomEnqueue::ADDED);
  CHECK(elk_bledom_enqueue(q, job(1, 1, 3), 8) == ElkBledomEnqueue::ADDED && q.size() == 3);
  // a started job is never touched; the newest state queues behind it, later ones replace that
  q.clear();
  q.push_back(job(1, 1, 50)); q.front().frames.push_back(F{51}); q.front().next = 1;
  CHECK(elk_bledom_enqueue(q, job(1, 1, 52), 4) == ElkBledomEnqueue::ADDED);
  CHECK(q.size() == 2 && q[0].frames.size() == 2 && q[0].frames[0][0] == 50);
  CHECK(elk_bledom_enqueue(q, job(1, 1, 53), 4) == ElkBledomEnqueue::REPLACED);
  CHECK(q.size() == 2 && q[0].frames[0][0] == 50 && q[1].frames[0][0] == 53);
  // two eligible jobs (a retry reset the front job's next): the NEWEST is replaced, the older one is left alone
  q.clear();
  q.push_back(job(1, 1, 60)); q.push_back(job(1, 1, 61));
  CHECK(elk_bledom_enqueue(q, job(1, 1, 62), 4) == ElkBledomEnqueue::REPLACED);
  CHECK(q[0].frames[0][0] == 60 && q[1].frames[0][0] == 62);
  // L3: replacing resets attempts and next
  q.clear();
  q.push_back(job(1, 1, 70)); q[0].attempts = 2;
  CHECK(elk_bledom_enqueue(q, job(1, 1, 71), 4) == ElkBledomEnqueue::REPLACED && q[0].attempts == 0 && q[0].next == 0);
  // a read job for the lamp is not replaced and does not replace
  q.clear();
  ElkBledomJob r = job(1, 1, 0); r.read = true; q.push_back(r);
  CHECK(elk_bledom_enqueue(q, job(1, 1, 60), 4) == ElkBledomEnqueue::ADDED && q.size() == 2);
  // ---- latency: frame selection from what was last sent on this connection ----
  {
    ElkBledomSnap red50 = elk_bledom_snap(1, 0, 0, 0.5f, 1), blue50 = elk_bledom_snap(0, 0, 1, 0.5f, 1),
             red80 = elk_bledom_snap(1, 0, 0, 0.8f, 1), blue80 = elk_bledom_snap(0, 0, 1, 0.8f, 1);
    ElkBledomLanded unknown, on_red50, off_red50;
    on_red50.valid = true; on_red50.on = true; on_red50.snap = red50;
    off_red50.valid = true; off_red50.on = false; off_red50.snap = red50;
    // already on: no power frame; color only
    auto c = elk_bledom_state_frames(on_red50, true, blue50);
    CHECK(c.size() == 1 && c[0] == elk_bledom_frame_rgb(0, 0, 255));
    // brightness only
    auto br = elk_bledom_state_frames(on_red50, true, red80);
    CHECK(br.size() == 1 && br[0] == elk_bledom_frame_brightness(80));
    // both: color first, then brightness, still no power frame
    auto both = elk_bledom_state_frames(on_red50, true, blue80);
    CHECK(both.size() == 2 && both[0] == elk_bledom_frame_rgb(0, 0, 255) && both[1] == elk_bledom_frame_brightness(80));
    // the same state again: full sequence, so re-asserting a state repairs a lamp changed by its remote/app
    auto again = elk_bledom_state_frames(on_red50, true, red50);
    CHECK(again.size() == 3 && again[0] == elk_bledom_frame_power(true) && again[1] == elk_bledom_frame_rgb(255, 0, 0) &&
          again[2] == elk_bledom_frame_brightness(50));
    // off -> on: power on first, then color and brightness (even if the color did not change)
    auto up = elk_bledom_state_frames(off_red50, true, red50);
    CHECK(up.size() == 3 && up[0] == elk_bledom_frame_power(true) && up[1] == elk_bledom_frame_rgb(255, 0, 0) &&
          up[2] == elk_bledom_frame_brightness(50));
    // off -> on with a new color and brightness: still power on first
    auto up2 = elk_bledom_state_frames(off_red50, true, blue80);
    CHECK(up2.size() == 3 && up2[0] == elk_bledom_frame_power(true) && up2[1] == elk_bledom_frame_rgb(0, 0, 255) &&
          up2[2] == elk_bledom_frame_brightness(80));
    // unknown state (new connection, after an effect / raw write / failure): full sequence
    auto full = elk_bledom_state_frames(unknown, true, blue50);
    CHECK(full.size() == 3 && full[0] == elk_bledom_frame_power(true) && full[1] == elk_bledom_frame_rgb(0, 0, 255));
    // valid=false wins even if the stale fields say on with the same color
    ElkBledomLanded stale = on_red50; stale.valid = false;
    CHECK(elk_bledom_state_frames(stale, true, red50).size() == 3);
    // off is always sent, whatever was sent before
    CHECK(elk_bledom_state_frames(on_red50, false, red50) == (std::vector<F>{elk_bledom_frame_power(false)}));
    CHECK(elk_bledom_state_frames(off_red50, false, red50) == (std::vector<F>{elk_bledom_frame_power(false)}));
    // the legacy full builder is the unknown-state case
    CHECK(elk_bledom_light_frames(true, blue50) == full);

    // what is known after a job
    ElkBledomJob lj = job(1, ELK_BLEDOM_TAG_LIGHT); lj.frames.clear(); lj.light = true; lj.on = true; lj.snap = blue80;
    ElkBledomLanded after = elk_bledom_landed_after(lj, unknown);
    CHECK(after.valid && after.on && after.snap == blue80);
    lj.on = false;
    after = elk_bledom_landed_after(lj, on_red50);
    CHECK(after.valid && !after.on);
    ElkBledomJob raw = job(1, ELK_BLEDOM_TAG_NONE);   // raw write / effect frames: state unknown afterwards
    CHECK(!elk_bledom_landed_after(raw, on_red50).valid);
    ElkBledomJob eff = job(1, ELK_BLEDOM_TAG_LIGHT);  // an effect job is a frames job with the light tag
    CHECK(!elk_bledom_landed_after(eff, on_red50).valid);
    ElkBledomJob rd = job(1, ELK_BLEDOM_TAG_NONE); rd.frames.clear(); rd.read = true;   // a read changes nothing
    CHECK(elk_bledom_landed_after(rd, on_red50).valid && elk_bledom_landed_after(rd, on_red50).snap == red50);
    ElkBledomJob ka = job(1, ELK_BLEDOM_TAG_KEEPALIVE); ka.frames.clear();             // reconnect job changes nothing
    CHECK(elk_bledom_landed_after(ka, on_red50).valid);

    // coalescing a light-state job copies the desired state and resets planning
    std::deque<ElkBledomJob> q2;
    ElkBledomJob a = job(1, ELK_BLEDOM_TAG_LIGHT); a.frames.clear(); a.light = true; a.on = true; a.snap = red50; a.planned = true;
    q2.push_back(a);
    ElkBledomJob b = job(1, ELK_BLEDOM_TAG_LIGHT); b.frames.clear(); b.light = true; b.on = false; b.snap = blue80;
    CHECK(elk_bledom_enqueue(q2, std::move(b), 4) == ElkBledomEnqueue::REPLACED);
    CHECK(q2.size() == 1 && q2[0].light && !q2[0].on && q2[0].snap == blue80 && !q2[0].planned);
    // an effect (frames, light tag) replacing a pending state job is a frames job again
    ElkBledomJob e2 = job(1, ELK_BLEDOM_TAG_LIGHT, 0x7E);
    CHECK(elk_bledom_enqueue(q2, std::move(e2), 4) == ElkBledomEnqueue::REPLACED);
    CHECK(!q2[0].light && q2[0].frames.size() == 1 && q2[0].frames[0][0] == 0x7E);
    // a keepalive job queued last for the lamp blocks replacing an older light job (order kept)
    q2.clear();
    q2.push_back(a);
    ElkBledomJob k = job(1, ELK_BLEDOM_TAG_KEEPALIVE); k.frames.clear(); q2.push_back(k);
    ElkBledomJob c2 = job(1, ELK_BLEDOM_TAG_LIGHT); c2.frames.clear(); c2.light = true;
    CHECK(elk_bledom_enqueue(q2, std::move(c2), 4) == ElkBledomEnqueue::ADDED && q2.size() == 3);
  }
  // ---- latency: planning a job when it starts on a connection ----
  {
    ElkBledomSnap red50 = elk_bledom_snap(1, 0, 0, 0.5f, 1), red80 = elk_bledom_snap(1, 0, 0, 0.8f, 1);
    ElkBledomLanded l;                                   // fresh connection: unknown
    ElkBledomJob s1 = job(1, ELK_BLEDOM_TAG_LIGHT); s1.frames.clear(); s1.light = true; s1.on = true; s1.snap = red50;
    elk_bledom_plan_job(s1, l);
    CHECK(s1.planned && s1.frames.size() == 3);
    l = elk_bledom_landed_after(s1, l);                   // written in full
    ElkBledomJob s2 = s1; s2.planned = false; s2.snap = red80;
    elk_bledom_plan_job(s2, l);
    CHECK(s2.frames.size() == 1 && s2.frames[0] == elk_bledom_frame_brightness(80));
    l = elk_bledom_landed_after(s2, l);
    ElkBledomJob s3 = s2; s3.planned = false;            // same state again: full sequence
    elk_bledom_plan_job(s3, l);
    CHECK(s3.frames.size() == 3 && l.valid);
    ElkBledomJob fx = job(1, ELK_BLEDOM_TAG_LIGHT, 0x7E);      // an effect starts: state forgotten before it is written
    elk_bledom_plan_job(fx, l);
    CHECK(!l.valid && fx.frames.size() == 1);
    ElkBledomJob s4 = s2; s4.planned = false;            // next state after the effect: full sequence again
    elk_bledom_plan_job(s4, l);
    CHECK(s4.frames.size() == 3 && s4.frames[0] == elk_bledom_frame_power(true));
    ElkBledomLanded keep; keep.valid = true; keep.on = true; keep.snap = red50;
    ElkBledomJob rd = job(1, ELK_BLEDOM_TAG_NONE); rd.frames.clear(); rd.read = true;
    elk_bledom_plan_job(rd, keep);
    CHECK(keep.valid);                              // a read keeps what is known
  }
  // ---- latency: frame pacing ----
  CHECK(!elk_bledom_write_due(1099, 1000, 100));
  CHECK(elk_bledom_write_due(1100, 1000, 100));
  CHECK(elk_bledom_write_due(1020, 1000, 20));
  CHECK(!elk_bledom_write_due(1019, 1000, 20));
  CHECK(elk_bledom_write_due(1000, 1000, 0));               // 0 = no pause between frames
  CHECK(elk_bledom_write_due(50, 0xFFFFFFF0u, 60));         // millis() wraparound
  CHECK(!elk_bledom_write_due(40, 0xFFFFFFF0u, 60));
  // ---- latency: idle disconnect and stay-connected ----
  CHECK(!elk_bledom_idle_expired(10000, 10000, 0));
  CHECK(elk_bledom_idle_expired(10000, 10001, 0));
  CHECK(!elk_bledom_idle_expired(0, 0xFFFFFFFFu, 0));       // 0 = never disconnect for idleness
  CHECK(!elk_bledom_idle_expired(0, 1, 0));
  CHECK(elk_bledom_reconnect_delay_ms(0) == 1000 && elk_bledom_reconnect_delay_ms(1) == 2000 && elk_bledom_reconnect_delay_ms(5) == 32000);
  CHECK(elk_bledom_reconnect_delay_ms(6) == 60000 && elk_bledom_reconnect_delay_ms(255) == 60000);
  CHECK(elk_bledom_keepalive_due(0, true, true, 5000, 5000));
  CHECK(!elk_bledom_keepalive_due(0, true, true, 4999, 5000));            // backoff not over
  CHECK(!elk_bledom_keepalive_due(10000, true, true, 5000, 5000));        // idle timeout set: no keepalive
  CHECK(!elk_bledom_keepalive_due(0, false, true, 5000, 5000));           // no lamp reached yet / explicit disconnect
  CHECK(!elk_bledom_keepalive_due(0, true, false, 5000, 5000));           // a real job is queued: it connects itself
  CHECK(elk_bledom_keepalive_due(0, true, true, 10, 0xFFFFFFF0u));       // wraparound
  // drops: a lamp that accepts the link and drops it soon keeps backing off; a good link starts over
  CHECK(elk_bledom_failures_after_drop(0, true, true, 2500) == 1);
  CHECK(elk_bledom_failures_after_drop(3, true, true, 29999) == 4);
  CHECK(elk_bledom_failures_after_drop(3, true, true, 30000) == 0);
  CHECK(elk_bledom_failures_after_drop(3, true, false, 99999) == 4);      // dropped before the link was usable
  CHECK(elk_bledom_failures_after_drop(3, false, true, 100) == 3);        // a close the bridge asked for
  CHECK(elk_bledom_failures_after_drop(255, true, true, 1) == 255);
  // ---- transition repeats (ElkBledomLight::write_state) ----
  {
    bool fading = false;
    CHECK(elk_bledom_write_kind(true, false, fading) == ElkBledomWrite::SEND);   // a repeat command, no transition
    CHECK(elk_bledom_write_kind(true, true, fading) == ElkBledomWrite::SKIP);    // a transition pass that repeats
    CHECK(!fading);
    CHECK(elk_bledom_write_kind(false, true, fading) == ElkBledomWrite::SEND && fading);  // a step that changes
    CHECK(elk_bledom_write_kind(true, true, fading) == ElkBledomWrite::SKIP && fading);
    CHECK(elk_bledom_write_kind(true, false, fading) == ElkBledomWrite::FADE_END && !fading);  // the fade's final write
    CHECK(elk_bledom_write_kind(true, false, fading) == ElkBledomWrite::SEND);   // the next repeat command
    fading = true;
    CHECK(elk_bledom_write_kind(false, false, fading) == ElkBledomWrite::FADE_END && !fading);
    fading = false;
    CHECK(elk_bledom_write_kind(true, true, fading) == ElkBledomWrite::SKIP);    // repeat with a transition ...
    CHECK(elk_bledom_write_kind(true, false, fading) == ElkBledomWrite::SEND);   // ... sent in full when it ends
    ElkBledomSnap a = elk_bledom_snap(1, 0, 0, 0.5f, 1), b = elk_bledom_snap(1, 0, 0, 0.6f, 1);
    CHECK(elk_bledom_same_write(true, a, true, a) && elk_bledom_same_write(false, a, false, a));
    CHECK(!elk_bledom_same_write(false, a, true, a) && !elk_bledom_same_write(true, a, false, a));  // on/off counts
    CHECK(!elk_bledom_same_write(true, b, true, a));
  }
  // ---- a transition's final write is dropped only if exactly that state reached the lamp ----
  {
    ElkBledomSnap r50 = elk_bledom_snap(1, 0, 0, 0.5f, 1), r51 = elk_bledom_snap(1, 0, 0, 0.51f, 1);
    ElkBledomLanded at51; at51.valid = true; at51.on = true; at51.snap = r51;
    ElkBledomJob fe = job(1, ELK_BLEDOM_TAG_LIGHT); fe.frames.clear(); fe.light = true; fe.on = true; fe.snap = r51;
    fe.fade_end = true;
    ElkBledomLanded l = at51;
    CHECK(!elk_bledom_plan_job(fe, l) && fe.frames.empty() && fe.planned);   // already there: nothing
    ElkBledomLanded at50 = at51; at50.snap = r50;                             // the step to 51 never landed
    ElkBledomJob fe2 = fe; fe2.planned = false;
    CHECK(elk_bledom_plan_job(fe2, at50) && fe2.frames == (std::vector<F>{elk_bledom_frame_brightness(51)}));
    ElkBledomLanded unk;                                                      // unknown (failed write, new link)
    ElkBledomJob fe3 = fe; fe3.planned = false;
    CHECK(elk_bledom_plan_job(fe3, unk) && fe3.frames.size() == 3);
    ElkBledomLanded off51 = at51; off51.on = false;                           // lamp is off, fade ends on
    ElkBledomJob fe4 = fe; fe4.planned = false;
    CHECK(elk_bledom_plan_job(fe4, off51) && fe4.frames.size() == 3);
    ElkBledomJob fo = fe; fo.planned = false; fo.on = false; fo.snap = r50;   // fade to off, lamp already off
    ElkBledomLanded off = off51;
    CHECK(!elk_bledom_plan_job(fo, off));
    ElkBledomJob fo2 = fo; fo2.planned = false;                               // fade to off, lamp on: power off
    ElkBledomLanded on = at51;
    CHECK(elk_bledom_plan_job(fo2, on) && fo2.frames == (std::vector<F>{elk_bledom_frame_power(false)}));
    ElkBledomJob fo3 = fo; fo3.planned = false;                               // fade to off on a new link (state
    ElkBledomLanded unk2;                                                     // unknown): power off is sent
    CHECK(elk_bledom_plan_job(fo3, unk2) && fo3.frames == (std::vector<F>{elk_bledom_frame_power(false)}));
    ElkBledomJob plain = fe; plain.planned = false; plain.fade_end = false;   // not a fade end: full repeat
    ElkBledomLanded l2 = at51;
    CHECK(elk_bledom_plan_job(plain, l2) && plain.frames.size() == 3);
    std::deque<ElkBledomJob> q3;                                              // a fresh command replacing a
    ElkBledomJob pend = fe; pend.planned = false; q3.push_back(pend);         // pending fade end clears the flag
    ElkBledomJob fresh = job(1, ELK_BLEDOM_TAG_LIGHT); fresh.frames.clear(); fresh.light = true; fresh.on = true;
    fresh.snap = r51;
    CHECK(elk_bledom_enqueue(q3, std::move(fresh), 4) == ElkBledomEnqueue::REPLACED && !q3[0].fade_end);
    std::deque<ElkBledomJob> q4;                                              // a fade end replacing a pending
    ElkBledomJob step = fe; step.planned = false; step.fade_end = false;      // step keeps the fade-end flag
    q4.push_back(step);
    ElkBledomJob end = fe; end.planned = false;
    CHECK(elk_bledom_enqueue(q4, std::move(end), 4) == ElkBledomEnqueue::REPLACED && q4[0].fade_end);
  }
  // ---- raw-write allowlist (allow_persistent_commands gate) ----
  {
    uint8_t op = 0xEE;
    char w[64];
    auto gated = [&](const F &f) { return elk_bledom_gate_reason(f, op, w, sizeof(w)) != nullptr; };
    // live commands pass, whatever their data bytes
    CHECK(!gated(elk_bledom_frame_power(true)) && op == 0);
    CHECK(!gated(elk_bledom_frame_power(false)));
    CHECK(!gated(elk_bledom_frame_rgb(0x21, 0x81, 0x83)));
    CHECK(!gated(elk_bledom_frame_brightness(50)));
    CHECK(!gated(elk_bledom_frame_speed(50)));
    CHECK(!gated(elk_bledom_frame_symphony(3)));
    CHECK(!gated(elk_bledom_frame_scene(11)));
    CHECK(!gated(F{0x7E,0x07,0x36,0xFF,0xFF,0xFF,0xFF,0x00,0xEF}));  // DIY support query
    // named gated commands, any LL
    CHECK(gated(F{0x7E,0x07,0x21,0x35,0x00,0x00,0xFF,0x00,0xEF}) && op == 0x21 &&
          std::string(w) == "the pixel count command (0x21)");
    CHECK(gated(F{0x7E,0x06,0x81,0x01,0x02,0x03,0xFF,0x00,0xEF}) && op == 0x81 &&
          std::string(w) == "the wire order command (0x81)");
    CHECK(gated(F{0x7E,0x07,0x83,12,0,0,0,0xFF,0xEF}) && op == 0x83 && std::string(w) == "the clock sync command (0x83)");
    CHECK(gated(F{0x7E,0x04,0x21,0x35,0x00,0x00,0xFF,0x00,0xEF}) && op == 0x21);
    CHECK(gated(F{0x7E,0x35,0x21,0x35,0x00,0x00,0xFF,0x00,0xEF}) && op == 0x21);  // LL 0x35 is not a DIY frame
    CHECK(gated(F{0x7E,0x31,0x81,0x01,0x02,0x03,0xFF,0x00,0xEF}) && op == 0x81);  // nor is LL 0x31
    // undocumented commands are refused (default-deny)
    CHECK(gated(F{0x7E,0x04,0x99,0x00,0x00,0x00,0xFF,0x00,0xEF}) && op == 0x99 &&
          std::string(w) == "an unknown command (0x99)");
    CHECK(gated(F{0x7E,0x04,0x00,0x00,0x00,0x00,0xFF,0x00,0xEF}) && op == 0x00);
    // scene DIY: byte 2 is data (length, color, mode), never a command
    CHECK(!gated(F{0x7E,0x33,0x21,0x81,0x00,0x21,0x81,0x00,0x01}));
    CHECK(!gated(F{0x7E,0x32,0x81,0x00,0x00,0x00,0xFF,0xFF,0xEF}));
    CHECK(!gated(F{0x7E,0x34,0x99,0x00,0x00,0xFF,0xFF,0xFF,0xEF}));
    F enc(21, 0x00); enc[0] = 0xAA; enc[20] = 0x55;
    CHECK(gated(enc) && op == 0);
  }
  // ---- write errors in stay-connected mode ----
  CHECK(elk_bledom_close_after_write_error(true, 1));
  CHECK(!elk_bledom_close_after_write_error(false, 1) && !elk_bledom_close_after_write_error(false, 2));
  CHECK(elk_bledom_close_after_write_error(false, 3));

  // a lamp that yields moves behind the others; the order within each lamp stays
  q.clear();
  for (int i = 0; i < 5; i++) q.push_back(job(i % 2 ? 2 : 1, 0, 80 + i));  // lamps 1 2 1 2 1
  const uint8_t yields[6] = {q[0].mac[0], q[0].mac[1], q[0].mac[2], q[0].mac[3], q[0].mac[4], q[0].mac[5]};
  std::vector<F> before;
  for (auto &j : q) before.push_back(j.frames[0]);
  elk_bledom_yield_lamp(q, yields);
  const int order[] = {1, 3, 0, 2, 4};
  for (int i = 0; i < 5; i++) CHECK(q[i].frames[0] == before[order[i]]);
  printf(fails ? "FAILED %d\n" : "frames: all ok\n", fails);
  return fails;
}
