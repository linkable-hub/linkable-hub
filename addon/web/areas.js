// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (c) 2026 Chris Valentino
// Areas belong to Home Assistant. The add-on shows them and can put a light into one; it keeps none and makes none.
import {choose, toast} from "./util.js";

export function pickArea({view, act}, lamps) {
  if (!lamps.length) return;
  if (!view.allAreas.length) { toast("No areas yet. Add them in Home Assistant's settings."); return; }
  const own = l => l.ways?.length ? l.ways.every(w => own(w) === own(l.ways[0])) ? own(l.ways[0]) : undefined : l.areaOwn ? l.areaId : null;
  choose("Area in Home Assistant", [[null, "No area of its own", "Mostly its bridge's area then"], ...view.allAreas.map(a => [a.id, a.name])],
    lamps.every(l => own(l) === own(lamps[0])) ? own(lamps[0]) : undefined, area => act.area(lamps.map(l => l.id), area));
}
