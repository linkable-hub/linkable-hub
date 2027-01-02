# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""Which show runs, since when, and how long shows take.

Bridges that tell it: the light shows of packages/light_shows.yaml (the event esphome.light_show, and light_show_list to hear it again).
A bridge with shows of its own can do the same with esphome.lamp_show and lamp_show_list; `show` is then the number for lamp_show_pick.
Older ones tell at most that a show came to its end (esphome.lamp_intro_done). Then the add-on knows only the shows it started itself,
and a length only once it has seen that show from the start to the end.
"""
import logging
import re

from . import world
from .calls import SHOW_HOLD_S, Call

LOG = logging.getLogger("lampui.shows")
LIGHT, OWN = "light_show", "lamp_show"           # the shows of light_shows, and those of a firmware with its own
EVENTS = {"esphome.light_show": LIGHT, "esphome.lamp_show": OWN}
DONE = "esphome.lamp_intro_done"
ASK = {LIGHT: f"{LIGHT}_list", OWN: f"{OWN}_list"}
LIST_MS = 10_000             # a bridge tells its list within this time; what is older is from a firmware before
SHOWS_PER_BRIDGE = 32
LENGTH_MAX_S = 86_400
PAUSE_MAX_MS = 3_600_000     # no bridge pauses longer: the longest time a show may run
BEHIND_MS = -2000, 15_000   # a show that a script starts begins this long after the script
LATE_MS = 15_000             # a show may end this much later than its length says
MEASURED_S = 3, 3600         # shorter is no show; longer is a restart in between
KEYS = {str(number): key for key, (number, *_) in world.SHOWS.items()}


def _seconds(value):
    found = world.number_or_none(value)
    return found if found is not None and 0 <= found <= LENGTH_MAX_S else None


class Shows:
    def __init__(self, hub):
        self.hub = hub
        self.listed = {}         # (bridge, kind) -> {show: {"name", "length", "at"}}
        self.runs = {}           # (bridge, kind) -> {"show", "name", "startedAt", "pausedAt", "length", "told": whether the bridge said so}; startedAt moves on with each pause, beganAt does not
        self.matched = None      # (script, when it started) whose show a bridge told
        self.cut_at = 0          # when a show was last stopped or replaced from here, or paused: how long one from before it ran is not its length

    # -- what the bridges tell -----------------------------------------------------------------------------------------

    def on_event(self, kind, bridge, data, at):
        """Whether it was about a show."""
        if kind == DONE:
            run = self.runs.pop((bridge, OWN), None)
            if run and not run["told"] and not run["pausedAt"]:
                self._measured(f"{bridge}/{run['show']}", at - run["startedAt"])
            return True
        if kind not in EVENTS:
            return False
        kind, state, show = EVENTS[kind], data.get("state"), data.get("show")
        if kind == OWN:
            show = KEYS.get(str(show))
        if not isinstance(show, str) or not re.fullmatch(r"[a-z0-9_]{1,40}", show):
            show = None
        name, length = world.text_or_none(data.get("name"), 80), _seconds(data.get("length_s"))
        length = {"s": round(length), "by": "bridge", "untilStopped": data.get("until_stopped") == "true"} if length else None
        if state == "listed":
            there = self.listed.setdefault((bridge, kind), {})
            if show and (show in there or len(there) < SHOWS_PER_BRIDGE):
                there[show] = {"name": name, "length": length, "at": at}
            return True
        self._drop_old(bridge, kind)
        if state == "paused":
            self.cut_at = max(self.cut_at, at)       # a script that waits for its show now takes longer than the show
        if state in ("playing", "paused"):
            if show:
                before, elapsed = self.runs.get((bridge, kind)), _seconds(data.get("elapsed_s")) or 0
                started = round(at - elapsed * 1000)
                began = before["beganAt"] if before and before["show"] == show and elapsed >= 1 else started
                self.runs[bridge, kind] = {"show": show, "name": name, "startedAt": started, "beganAt": began,
                                           "pausedAt": at if state == "paused" else None, "length": length, "told": True}
        elif state in ("restoring", "off"):
            self.runs.pop((bridge, kind), None)
        return True

    def _drop_old(self, bridge, kind):
        there = self.listed.get((bridge, kind))
        if there:
            newest = max(s["at"] for s in there.values())
            self.listed[bridge, kind] = {k: s for k, s in there.items() if s["at"] >= newest - LIST_MS}

    def script_ended(self, script):
        """A show script came to its end. Whether somebody stopped it is only known if that was done here or with the script that stops."""
        took = self._took(script)
        if took:
            self._measured(script, took)

    def _took(self, script):
        """How long the last run of a script was in ms, if it was not cut short as far as we know."""
        there = self.hub.world
        state, stop = there.states.get(script), there.states.get(there.stop_script())
        if not state or state["state"] != "off":
            return None
        started, ended = (world.millis(v) for v in (state["attributes"].get("last_triggered"), state.get("last_changed")))
        cut = max(self.cut_at, world.millis(stop["attributes"].get("last_triggered")) or 0 if stop else 0)
        return ended - started if started and ended and not started < cut <= ended + 1000 else None

    def _measured(self, key, ms):
        low, high = MEASURED_S
        if low <= ms / 1000 <= high:
            self.hub.store["lengths"][key] = round(ms / 1000)
            self.hub.store.dirty = True

    # -- what the user does --------------------------------------------------------------------------------------------

    def replaced(self, show, now):
        """A show script is about to start, and may end another. Home Assistant forgets how long its last run was."""
        self.cut_at = now
        if show["length"] and show["length"]["by"] == "last":
            self._measured(show["script"], show["length"]["s"] * 1000)

    def started(self, show, now):
        """A show of a bridge was started from here. One that tells it says so itself."""
        if show["script"] is None and show["kind"] == OWN:
            self.runs[show["bridge"], OWN] = {"show": show["key"], "name": None, "startedAt": now, "beganAt": now, "pausedAt": None, "length": None, "told": False}

    def stopped(self):
        """Stop has reached everything. Bridges that tell it say so themselves, once the lamps have got back what they showed."""
        self.runs = {k: run for k, run in self.runs.items() if run["told"]}

    def start_call(self, show):
        prefix = self.hub.there().prefix[show["bridge"]]
        if show["kind"] == LIGHT:
            return Call("esphome", f"{prefix}_light_show_start", {"show": show["key"], "seconds": 0, "light_ids": []})
        return Call("esphome", f"{prefix}_lamp_show_pick", {"show": world.SHOWS[show["key"]][0], "hold_s": SHOW_HOLD_S})

    async def pause(self, show_id, pause, now):
        """Whether there is something to pause, or to go on with; nothing is sent if it is so already. The page shows it once the bridge has told it: a show that is fading out no longer pauses."""
        show = next((s for s in self.view(now) if s["id"] == show_id), None)
        if show is None or not show["canPause"]:
            return False
        if bool(show["pausedAt"]) is pause:
            return True
        await self.hub.call(Call("esphome", f"{self.hub.there().prefix[show['bridge']]}_{show['kind']}_{'pause' if pause else 'resume'}", {}))
        return True

    # -- for the page --------------------------------------------------------------------------------------------------

    def _running(self, bridge, kind, now):
        run = self.runs.get((bridge, kind))
        if run is None or self.hub.world.online(bridge) is False:
            return None
        length = run["length"] or self._last(f"{bridge}/{run['show']}")
        over = run["startedAt"] + (length["s"] * 1000 + LATE_MS if length else world.MAX_RUN_S * 1000)
        if run["pausedAt"]:
            over = run["pausedAt"] + PAUSE_MAX_MS + LATE_MS
        if now > over and not (run["told"] and not length and not run["pausedAt"]):       # its end was missed
            del self.runs[bridge, kind]
            return None
        return run

    def plays_at(self, bridge, now):
        """Whether this bridge plays a show, or may: a script does not say which bridge it uses."""
        return any(s["playing"] and s["bridge"] in (None, bridge) for s in self.view(now)) or any(self._running(bridge, kind, now) for kind in (LIGHT, OWN))

    def _can_pause(self, bridge, kind):
        there = self.hub.there()
        return all(f"{there.prefix[bridge]}_{kind}_{what}" in there.services for what in ("pause", "resume"))

    def _behind(self, scripts, now):
        """One script runs, and one bridge tells of a show that began when the script did: that is the script's, and the bridge can pause it."""
        playing = [s for s in scripts if s["playing"]]
        runs = [(key, run) for key in list(self.runs) if key[0] in self.hub.there().prefix and (run := self._running(*key, now)) and run["told"]]
        if len(playing) != 1:
            return
        show, began = playing[0], playing[0]["startedAt"]
        if not runs and self.matched == (show["script"], began):
            show.update(startedAt=None, length=None)         # the show is over and the script is not: both times were those of the show
        if len(runs) == 1 and began and BEHIND_MS[0] <= runs[0][1]["beganAt"] - began <= BEHIND_MS[1]:
            (bridge, kind), run = runs[0]
            self.matched = show["script"], began
            show.update(bridge=bridge, kind=kind, startedAt=run["startedAt"], pausedAt=run["pausedAt"], length=run["length"] or show["length"],
                        canPause=self._can_pause(bridge, kind))

    def _last(self, key):
        took = self.hub.store["lengths"].get(key)
        return {"s": took, "by": "last", "untilStopped": False} if took else None

    def view(self, now):
        """Every show that can be started, and every one that runs: the scripts if there are any, else what the bridges have.
        why: "nokey" if it can't be started because its bridge has no key yet. A script does not say which bridge it uses, so there it takes all of them."""
        there, rows = self.hub.there(), self._rows(now)
        for row in rows:
            bridges = [row["bridge"]] if row["bridge"] else list(there.prefix)
            row["why"] = "nokey" if bridges and all(there.no_key(b) for b in bridges) else None
            row["usable"] = row["usable"] and not row["why"]
        return rows

    def _rows(self, now):
        there = self.hub.there()
        ready = there.shows()
        scripts = [s for s in ready if s["script"]]
        for show in scripts:
            last = show.pop("lastRun")
            show.update(kind=None, bridge=None, pausedAt=None, canPause=False, length=self._last(show["script"]))
            if show["length"] is None and last and self._took(show["script"]):        # what Home Assistant knows from before
                show["length"] = {"s": last, "by": "last", "untilStopped": False}
        if any(s["playing"] for s in scripts):
            self._behind(scripts, now)
            return scripts           # what a bridge plays now is most likely that script's show
        rows, several = [*scripts], sum(f"{p}_{LIGHT}_start" in there.services for p in there.prefix.values()) > 1
        for bridge, prefix in sorted(there.prefix.items(), key=lambda item: there.bridge_name(item[0]).lower()):
            for kind in (OWN, LIGHT):
                run, listed = self._running(bridge, kind, now), self.listed.get((bridge, kind), {})
                startable = [] if scripts else [s["key"] for s in ready] if kind == OWN and prefix == there.show_bridge() else \
                    list(listed) if kind == LIGHT and f"{prefix}_{LIGHT}_start" in there.services else []
                for key in [*startable, *([run["show"]] if run and run["show"] not in startable else [])]:
                    mine, known = run if run and run["show"] == key else None, listed.get(key, {})
                    if kind == OWN:
                        _, name = world.SHOWS[key]
                    else:
                        name = known.get("name") or mine and mine["name"] or key
                        name = f"{name}, {there.bridge_name(bridge)}" if several else name
                    rows.append({
                        "id": f"pick:{key}" if kind == OWN and prefix == there.show_bridge() else f"{kind}:{bridge}:{key}", "key": key,
                        "script": None, "kind": kind, "bridge": bridge, "name": name, "text": None, "usable": key in startable,
                        "playing": bool(mine), "startedAt": mine and mine["startedAt"], "pausedAt": mine and mine["pausedAt"],
                        "length": mine and mine["length"] or known.get("length") or self._last(f"{bridge}/{key}"),
                        "canPause": bool(mine) and self._can_pause(bridge, kind)})
        return rows

    def by(self, rows):
        """Who plays them, for the line above the list."""
        return None if not rows else "scripts" if rows[0]["script"] else "bridge" if any(r["kind"] == OWN for r in rows) else "light_shows"

    def can_miss(self):
        """Whether a show can run that no row shows: a bridge that does not tell."""
        there = self.hub.there()
        return any(f"{there.prefix[bridge]}_{ASK[kind]}" not in there.services for bridge, action, _ in there.stop_actions()
                   for kind in (LIGHT, OWN) if action == f"{there.prefix[bridge]}_{kind}_stop")
