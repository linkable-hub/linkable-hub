# LinkaBLE Hub add-on

Experimental. One page in Home Assistant with the lamps, groups, effects, shows and bridges of LinkaBLE Hub.

## Install

The button does steps 1 and 2 for you: it opens your own Home Assistant, which asks before it adds the repository.

[![Add the repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Flinkable-hub%2Flinkable-hub%23beta)

1. In Home Assistant, open the add-on store (newer versions call add-ons apps), then the menu at the top right, then **Repositories**.
2. Add `https://github.com/linkable-hub/linkable-hub#beta`.
3. Pick **LinkaBLE Hub (beta)**, install it and start it. Home Assistant builds it on your computer, which can take a few minutes.

An [ESP32 bridge](../README.md#quick-start) is recommended. Without one, the add-on can try this computer's own Bluetooth (option `bluetooth`,
[not tried with a real lamp yet](#lamps-without-an-esp32)). That way can't pair a lamp: it needs lamps whose key the add-on has, from an [import](#import).

Stuck? See [Something doesn't work](../docs/TROUBLESHOOTING.md).

## What it does

- **Lights:** single lamps as cards in three sizes, or as a table when the window is wide enough, with search, filters and sorting.
  A row has the name, the state and the area, and a warning only if the lamp can't be reached or shows something else. Everything else is on the lamp's page.
  Choose several lamps to switch them together or put them into an area.
- **A page per lamp:** state, brightness, color and white at the top, then what the lamp is and its signal at each bridge. Arrows show the details, such as
  what you asked for and what the lamp said. "The lamp confirmed this" is about a command from this page, and "The lamp shows something else" stands
  there only if the lamp's answer contradicts that command. "The lamp matches its bridge" or "differs from its bridge" is about everything else: a command from Home Assistant after yours, the state from
  before the bridge restarted, or a color when you only asked for "On".
- **Groups:** lights that stand for several lamps, one row each with On and Off, and its lamps. The arrow shows what each lamp does.
- **Effects:** colors that change by themselves inside each lamp, without the bridge. Choose a group or single lamps, an effect and a speed; Stop sends the look from before the effect.
  Most of the listed effects were not yet tried with a real lamp; the page says which. A new color or off ends an effect in a FastCon lamp (tried
  with one lamp and one effect). A command with only a brightness seems to end it too and brings back the look from before the effect, but the lamp
  did not take the new brightness (tried the same way). The page's brightness slider sends the color along, as Home Assistant does. A MELK light ends its effect with Stop or a new color; a new brightness keeps it running. FastCon lamps do not tell whether an effect runs: the
  page shows what the add-on started, until the add-on sends something else, at most for a day. It is saved, so a restart of the add-on changes nothing. If you
  end an effect some other way, for example in Home Assistant, the page goes on listing it and says that Home Assistant shows something else. A lamp that
  Home Assistant shows as off since the start stays off when you press Stop. A group may hold a lamp without a light of its own in Home Assistant: nobody knows how that one looked before, so check it after Stop.
- **Shows:** played by the bridge across the lamps. Play, pause and stop, with the time it has played and about how long it takes. The bridge tells that. The strip is a drawing of what a show looks like, left to right, with five lamps. Only shows that the add-on knows have one. Pause needs the
  firmware after 0.1.0. Shows from your own scripts can be paused too, while exactly one script and one bridge play and the show began together with the script.
  If the script plays on more bridges and only one of them has that firmware, Pause holds only that one. The script has to wait until the
  bridge says that the show is over, or it goes on without it. Without that firmware there is only Stop, and a length only after
  a show has run once: how long it ran the last time. If you ended it in Home Assistant, that is too short. Stop ends every show that runs, on all bridges. If you have scripts for the shows, the add-on uses those.
- **Bridges:** one compact card each: online or not, lights, the bars for Wi-Fi and for the link, and what needs you. Tap it for the bridge's page: its
  name, area, what it does with new lamps, a restart, its lights, its firmware, and under "Details" the numbers, such as dBm. Name and area are those of the device in Home Assistant, and
  the bridge's actions and entity IDs stay as they are. "Restart" is there if the bridge has [such a button](https://esphome.io/components/button/restart) with its usual icon and a name like "Restart", without words such as "safe", "reset" or "factory". It can't be used while a show,
  a pairing, a key change or an install runs.
  Wi-Fi is there only if the bridge has the sensor `wifi_signal`, as in [the examples](../examples). Without it, add this to its YAML (under your `sensor:`, if there is one):

  ```yaml
  sensor:
  - platform: wifi_signal
    name: "WiFi Signal"
  ```

  Under "what needs you" is also what waits for a new flash of the bridge: newer firmware ([Update a bridge](#update-a-bridge)), a new key, or a paired lamp that has no light yet. The hint
  about the lamp stays away as long as any light on any of your bridges has not told its lamp number, so you never see it if a bridge also has a MELK
  light. Lights that can only be switched on and off, such as a status LED, don't count.
  Bridges that Home Assistant has and the add-on doesn't show yet are under [Bridges found](#add-and-remove-bridges).
- **Network map (experimental):** which bridge hears which lamp, and how well. See [Network map](#network-map).
- **Networks:** the lamps and keys the add-on keeps. Import them from the BRMesh app, pair one lamp, rename, remove, and
  give a network a new key.

What nobody told Home Assistant is left out or reads "Not known yet". The add-on never guesses.

## Add and remove bridges

The page shows and commands only the bridges you added, and their lamps.

- **After an update** all your bridges count as added. In a new installation the first bridges are there at once, too.
- **A bridge that comes later** is under "Bridges found" on the Bridges page, and behind the + there. Press Add, or Add all.
- **Remove bridge** is at the end of a bridge's page. What you set for its lamps is kept for when you add it again.
- Nothing changes in Home Assistant, on the bridge or on a lamp. A removed bridge keeps working, also in your automations.
- A bridge that is linked to one that isn't added, or may be, can't pair a lamp: the add-on couldn't tell which numbers are free.
- Only an added bridge gets a new key. While you [change the key](#change-the-key), the page names the bridges that aren't added, and says so when a lamp
  of that network was paired there. Add such a bridge first. You can't take a bridge off the page until the change is over.
- With more than two linked bridges, the add-on can't tell which ones belong together, added or not. It then treats each one alone, so
  a lamp that two of them reach is there twice. You can say "These are the same lamp". Only for a free lamp number it looks at every bridge that may be
  linked to this one: a number that is in use there isn't free here either.

## Add and remove lights

**+** on the Lights page pairs a new lamp ([Pair a lamp](#pair-a-lamp)) or imports lamps from BRMesh. Lights you removed are listed there too.

**Remove light** is at the end of a light's page. What it does depends on where the light comes from, and the page says so first:

- **The bridge keeps the lamp itself** (a [lamp slot](../docs/protocols/fastcon.md#lamp-slots)): the bridge forgets it and restarts, so its lamps don't
  react for about a minute. The light leaves Home Assistant, too. Nothing is sent to the lamp: it keeps its number and key. The add-on remembers its name,
  type and the number of its key, so **Add** on the page behind the + gives it back to the bridge, without a reset. The bridge restarts again, and Home
  Assistant gets a new light: it may have another entity ID, and its area is gone. Its number stays taken until then, or until you press "Free number". Add
  is refused if the number is another light's by now, all lamp slots are in use or the bridge no longer has that key, for example after you changed it.
  Then reset the lamp and pair it. Removing and adding don't work while the bridge is offline, runs a show, searches, pairs, is updated or a key is
  changed, or with firmware that lacks the action for it (`fastcon_slot_remove`, `fastcon_slot_add`). Removing was tried with one real lamp, adding it back with made-up bridges only.
- **The light is in the bridge's configuration:** it only leaves the add-on, also its groups, effects and map. Home Assistant keeps it. Add brings it back as it was. To
  remove it for good, delete it in the configuration and flash the bridge. The lamp still has its number, so that stays taken until you press "Free number".
- **The light is made from a saved network** (this computer's Bluetooth): it leaves the network's list and Home Assistant. Add brings it back.

An effect that the add-on runs on the lamp is stopped first. If several bridges reach the lamp, all its lights go together. Its number stays taken when you pair
another lamp. A group can't be removed here.

## Update a bridge

Tap the hint "Firmware … is available" on the bridge's card, or "Update" on its page. Both are there only if there is a newer one. "Install from file" on the page of a bridge
that is up to date installs a file of yours. Installing from a file was tried
on one bridge so far, with an OTA password. Home Assistant itself doesn't offer these updates: it only looks at the version of ESPHome.

**With ESPHome Device Builder,** if the bridge's configuration is there: the page shows what to change and has a link, if Home Assistant knows that
Device Builder has this bridge. For a beta, put `refresh: 0s` under the source. Without it, ESPHome may build from a copy that is up to a day old.
If the configuration doesn't use our packages, add `linkable_firmware:` too. Else the bridge can't tell its version.

**From a file** that you built yourself, over Wi-Fi:

1. Download the OTA file in ESPHome (`firmware.ota.bin`), not the factory file, and choose it. The page shows which bridge it is for and its versions.
   It takes no file of another bridge.
2. Check the address. If `<name>.local` isn't found, type the IP address; your router lists it. Only addresses in your home network work.
3. Type the encryption key (`key:` under `api:` or `ota:`) or the OTA password, if the bridge has one. **Without the key, the file goes through your
   network unencrypted,** with the Wi-Fi password and the lamp keys in it.
   A password that is itself base64 of 32 bytes is taken as a key, and doesn't work here. Use Device Builder then.
4. Install. The bridge's lamps can't be controlled for about a minute. You can close the page. At the end it says whether the bridge came back,
   and with which firmware.

- The add-on doesn't keep the old firmware. If the new one crashes in its first minute, most ESP32 bridges go back to the old one by themselves. If it
  runs but can't join your Wi-Fi, they don't: then you need a USB cable.
- It doesn't start during a light show on that bridge, a pairing, a key change or another install.
- If the add-on stops while it sends, the bridge keeps the firmware it has. Start again.
- The file, the key and the password are in memory only, and gone when the file is sent or you leave the page. A file that isn't installed is dropped
  after 15 minutes too.

## Config

At the end of the Bridges page: Import, Export and Reset app.

### Export

One file with your bridges, settings, the picture of the map and all networks with their keys. So don't post it. You can protect
it with a password. Nobody can recover a forgotten one.

- "Without keys" is for a problem report: only the networks, without keys and device IDs, but with the names of lamps, groups and bridges.
- While a key is changed or a lamp is paired, only the networks can be exported: the rest would be half old and half new.
- What a bridge has saved itself isn't in the file, and neither are the events for the [support bundle](#support-bundle).

The format is described in [NETWORKS_FILE.md](../docs/NETWORKS_FILE.md). Not tried in the Home Assistant phone app yet, which may not save files.

### Import a config

Choose the file. The page finds out what it is: a config, an older backup or export of this add-on, or [a file from BRMesh](#import). It shows what is in it
first; nothing is saved before you press Import, and no lamp gets a command.

- **Its bridges are added** if Home Assistant has them. The page names those it doesn't find. They are added when they appear, with their settings. What you change after that stays.
- A bridge you removed comes back only if the file has it.
- A light that you removed after the export stays removed. Lights that were removed in the file are removed here too.
- It replaces what you set for the same lights since; the rest stays.
- **A saved network stays as it is now,** also if the file has another key or more lamps. The page names it: "Not imported, different here". To get the one of the file,
  export your config, press [Reset app](#reset-app) without the tick at "Keep networks and keys", and import the file then.
- Two lights of one bridge never get the same number: then the one in the file is left out, and the page says how many. For a bridge that appears later this is checked then.
- If the map service was on, it is turned on again; the page names its server first.
- Signals and what lamps told aren't imported: the bridges tell it again.
- It also works in a newly installed Home Assistant. There a bridge is known by its hardware address, or by its node name if only one has it, and a light by its name at the bridge.
  What fits twice is not matched; the page names it. Files from before this version go by Home Assistant's IDs only: there, add the bridges yourself.
- Not while you change a key or pair a lamp.

### Reset app

Forgets all bridges, lights, numbers and places here, after you exported the config as it is now. Your networks and keys stay, unless you take away the tick. Then
add your bridges again, or import the config.

- Nothing is removed from Home Assistant or a bridge, no bridge is flashed, and no lamp gets a command. An effect or a show that runs goes on, but the page forgets
  that the add-on started the effect.
- With the option `bluetooth` the networks have to stay if they have lamps, because they make those lights in Home Assistant.
- If you go back to an older version of the add-on, it shows all bridges again and forgets which ones you had removed.

## Lamp numbers

To ask a FastCon lamp for its state, to see its signal or to start an effect, the add-on needs the lamp's number. Newer bridge firmware tells it, also
which lamps belong to a group. With older firmware, type the number (`light_id` in the bridge's configuration) on the lamp's page.
A number you typed counts more than the bridge's; the page shows when they differ.
Two lights of one bridge can't have the same number. If the number you type makes the light the same lamp as another one, because the bridges are linked
or by a saved network, the page says which one and asks first.
A lamp that several bridges reach has a number at each of them. You see and change each one under "bridges reach this lamp".

Signal, last heard and "Confirmed" come from the bridge too (the event `esphome.fastcon_lamp_report`, or older counters). They are on
the lamp's page. Signal and last heard of all lamps are also in the table below the [network map](#network-map).

A lamp's answer is only heard if the bridge listens for it. **A bridge that is not set to listen (`query_listen` is 0, the default) can't hear answers,
so its silence says nothing about the lamp:** it may work well. The page says "Asked, not known" then. "No answer" is there only if a bridge says that it
listened and heard nothing. See `query_listen` in the [FastCon notes](../docs/protocols/fastcon.md).

## One lamp, several bridges

If several bridges can control a lamp, it is **one entry** on the page. This computer's own Bluetooth counts as a bridge too.
The lamp's page shows each bridge with its signal and when it last heard the lamp, and which one is in use.

**Nothing changes in Home Assistant.** It still lists one light per bridge, with its own name.

**Areas:** the area you set on the page goes to all lights of the lamp. If only some of them took it, the page says at which bridges. If their areas differ,
the lamp's page shows each one. After you take a lamp apart, its lights keep the area.

**When are two lights the same lamp?** Only if it is sure:

- the two bridges are linked and have it with the same number, or
- both reach it with the same number in the same saved network: a bridge (or its linked partner) paired it there, or it is this computer's Bluetooth, or
- you said so.

The same number or the same name alone is not enough: two mesh networks can both have a lamp 5. Then both stay on the list and the page asks
"These are the same lamp" or "Not the same lamp". You can also say it on a lamp's page, and undo it there. If an answer takes apart what the
add-on is sure about, it says so and asks first. Lights with different numbers, or of the same bridge, can't be put together. The number that a bridge tells
counts here too, also if you typed another one. A MELK light is asked about too, because its bridge doesn't tell its address to Home Assistant.
Groups are never put together: a bridge tells who is in a group, but not the group's number.

**Which bridge is used?** Each command goes through one bridge, never through two at once. The add-on changes to another bridge

- at once, if the one in use is offline, a command could not be sent through it, or the lamp stopped answering there;
- after 10 minutes at the earliest, if only the other one heard the lamp in the last half hour, or hears it at least 10 dB better.

So it does not go back and forth. The 10 minutes and the 10 dB are estimates, not measured. You can choose a bridge yourself on the lamp's page; another one is then used only while yours can't reach the lamp.
A command that failed is not sent again by itself: the next one takes the other bridge.
If you select a group and a lamp of it together, the lamp goes through the group's bridge. An effect is stopped through the bridge that started it, as long as that one can be reached.

### Choose the bridge for a lamp with one light

Two linked bridges can share a light: it is in the primary's YAML, and either bridge can send its commands. Choose which one on the lamp's page
or on the network map. The primary remembers it, also after a restart, and it counts for Home Assistant and your automations too. You don't need to change the YAML.

- Nothing is sent to the lamp when you choose. The next command takes the new way.
- While the link is down, the primary sends.
- If it can't be chosen, the page says why. For example: you have not added the other bridge, the primary needs newer firmware, the light belongs to the secondary, or the lamp is brightness-only.
- If the lamp has a light at both bridges, your choice sets both: which light the add-on uses, and who sends for the primary's light. "Automatic" takes both back: the add-on
  chooses its light again, and the primary's light sends as its YAML says. If the primary is offline, only the add-on's part is set, and the page tells you to choose again when the primary is back.
  If it needs newer firmware, only the add-on's part is set too.
- Tried with two pairs of real bridges. See [Lights that send from the second bridge](../docs/BRIDGE_LINK.md#lights-that-send-from-the-second-bridge).

### More about one lamp at several bridges

**What the lamp shows:** the newest of all bridges counts, and an answer of the lamp itself more than an older state in Home Assistant.
"Confirmed" needs an answer that came after the command.

**Limits**

- Bridges don't know of each other's commands. If a bridge has `delivery:` on and still resends an older command, for example one of your automations,
  it can put the old state back. So before a command the add-on tells the other bridges of that lamp to stop resending (`fastcon_delivery_cancel`, at most
  once a minute if it worked, and again after something else changed that bridge's light). This does not work if the other bridge is offline in Home Assistant but still running, or if its firmware lacks that action.
- The add-on does not see through which bridge an automation or the BRMesh app sends. Automations keep using the light you gave them.
- Two linked bridges with different mesh keys would be a wrong setup, and the add-on can't see it. Use "Not the same lamp" there.
  While you [change a key](#change-the-key), this is different: the add-on knows which bridge has which lamp's key, and uses one that has it. The lamp stays one entry.
- Tested with made-up lamps only, not yet with real ones.

## Network map

Experimental. Open Bridges, Network map. Tap a lamp, a line or a bridge for its numbers. The same numbers are in the table below the map.

**A line** goes from a lamp to each bridge that has a light for it or has heard it. Its color and width say how many of the bridge's questions the lamp
answered, over the last 16: good from 80%, fair from 50%, poor below that. With fewer than 5 questions the map gives no verdict. These limits are estimates.
The table shows the same last 16; the panel also has all questions. The bridge counts since it was last started. With the last counts of each bridge the add-on keeps their time, the reply times, the bridge's board and its firmware version. Tap a
bridge to see its board and version.

- **Gaps in a line:** the lamp answered none of at least 5 questions that lamps don't pass on, but did answer others. So this bridge reaches it only through
  other lamps. Bridges rarely ask this way by themselves, so for most lamps nobody knows, and the line has no gaps.
- **Gray:** the bridge is offline, or its numbers are more than an hour old.
- **Not heard since restart:** a bridge forgets its counts when it restarts. The add-on remembers when that bridge last heard the lamp, and
  shows the time. "Not counted now": it heard the lamp once, but its counts say nothing about it, and nobody knows why. "Never heard" means that the add-on has no record of it at all.
- **One bridge:** pick it above the map. Then the map, the panel and the table show only what this bridge measured itself. Lamps that it never heard, as
  far as the add-on knows, or not since it started, are below the line. Lamps that only bridges without a link to it have are left out: it can't know them.
- **The place of a lamp in the diagram:** next to the bridge that hears it best. The map shows no distances and no rooms. An answer may have been passed on by another
  lamp, so its signal can be that of the other lamp.

**Place lamps and bridges:** this button above the map puts them where they really are. The diagram has no places, so there it first asks: on a satellite or street map, or on
a picture of your own. Then tap the place of each one. Bridges without lamps and without a link can be placed, too.

**A picture of your property:** choose your own picture from above, such as a drone photo or a screenshot of a satellite map (PNG, JPEG or WebP). Then the
lamps, bridges and lines are drawn on it. "Diagram" goes back to the plain map.

- **Placing:** drag each lamp and bridge to its place, or tap it and then its place. With the keyboard: Tab to it, then the arrow keys; Shift makes
  the steps larger. What has no place yet stands below the picture, without lines. Names, and the words on a bridge link, are left out where they don't fit: tap the lamp or the link.
- **Privacy:** the picture is kept only in the add-on's own folder (`/data/lampui/property.jpg`), so it is part of Home Assistant's backups of the add-on. It is not in
  exports, support bundles or logs, and no map service is asked for it. Your browser makes a new JPEG of it before it is sent, at most 2400 pixels wide or
  high, and the add-on keeps only the picture itself. So the place and the camera that a photo names are gone. What can be seen on the picture stays.
- **Remove picture** deletes it, together with the places. "Replace picture" keeps the places.

**What it can't show:** which lamp reaches which. Lamps pass everything on, without routes, and all of them send from the same address. So the map has no
lines between lamps.

**Measure now** asks the lamps for their state, one after the other, each once or 5 times. It changes nothing on the lamps. Stop ends it, and so does leaving the page.
Every bridge that is online asks. If a question fails, the others still go out, and at the end the page says how many failed. After 3 failures in a row it stops.

**Choose bridge** sets the bridge for a lamp's commands, as on the lamp's page; a pin marks it. While that bridge can't reach the lamp, another one is used, and
the map says so. It needs a light for the lamp at two bridges or more, or [two linked bridges](#choose-the-bridge-for-a-lamp-with-one-light). If it can't be chosen, the map says why. If the add-on changed a lamp's bridge three times or more in the last 24 hours, the lamp gets a mark with two arrows.

### Satellite map

A satellite picture or a street map that you can move and zoom, below the same lamps, bridges and lines. Choose "Satellite or street map" above the map. It is off until you turn on a map
service there. **The map pictures come from that service. It learns your internet address and where your home is, because the map opens there.** Later it sees each area you look at. Nothing is asked before you turn it on.

| Service | Area | Terms |
|---|---|---|
| U.S. Geological Survey | United States. Sharp enough for houses; the closest pictures can take 20 seconds | "Free and in the public domain", with the credit that the map shows: [USGS](https://www.usgs.gov/faqs/what-are-terms-uselicensing-map-services-and-data-national-map) |
| OpenStreetMap | The whole world. A drawn map, no photos: streets, and in many places the houses | Free within its [rules](https://operations.osmfoundation.org/policies/tiles/), with the credit that the map shows. It can turn a user away who loads very much |
| Another map service | What it offers | You need the right to use it. Its pages say so |

- **Another map service:** type a tile address with `{z}`, `{x}` and `{y}`, or a WMS address with `layers=`, and the copyright line that the map has to show. It has to begin with
  https. An address in your home network is only for a map server of your own. The service must also let other web pages read its pictures (CORS). Many WMS servers don't; then the map says that no pictures come.
  If the address has a key of yours in it, that key is in the backups, too.
- **Start:** the map opens at the home location of Home Assistant (Settings, System, General). The add-on has no location of its own. If there is none, move the map to your home.
- **Placing:** "Place lamps and bridges" above the map. First the bridges, then the lamps: zoom in and tap the place of each one. Drag to correct it. Lamps that are close together come apart when you zoom in.
  The add-on never guesses a place. These places are separate from the ones on your own picture.
- **Moving a bridge:** the add-on asks whether you moved the bridge itself or only correct the map. With the arrow keys it asks when you go on to something else. After a real move its
  earlier numbers are gray, until it hears the lamps again. Its totals still include the questions from before; restart the bridge to count anew.
- **Closer than the sharpest pictures:** the last ones are enlarged.
- **Privacy:** the pictures are fetched without cookies, and without telling the service the address of your Home Assistant. **OpenStreetMap is the exception:** its
  rules ask for that address (such as `https://my-home.example:8123`, never the page), so your browser sends it. The page can reach the chosen
  service only. The places are not in exports, support bundles or logs, but they are part of Home Assistant's backups of the add-on. "Turn off" can delete them.

## Areas

Areas belong to Home Assistant; the add-on keeps none. It shows a light's own area, else the area of its device (the bridge, or the lamp's own). When you set an area here, it is
written to Home Assistant, and a change made there shows here at once. New areas are made in Home Assistant.

If a lamp is [a device of its own](../docs/protocols/fastcon.md#a-device-for-each-lamp), Home Assistant keeps the area at that device, so the add-on sets it there.
Other entities on the same device move along. The area of the bridge doesn't count for such a lamp.

A bridge's page sets the area of the bridge. Its lights without an area of their own are then in that area too.

## Networks

A network is a set of lamps that share one key. The add-on keeps several side by side, and two of them may use the same lamp numbers.
They are in `/data/lampui/networks.json`, and so in Home Assistant's backups of the add-on.

A network's page has its **key**: Show, Copy, or type it in with the pencil if none is saved (8 hex digits, for example from a bridge's configuration). Think of it as
a Wi-Fi password: whoever has it and is near your home can control your lamps. Logs and support bundles never have it. A saved key
can't be typed over, because the lamps would keep the old one. To give them another key, [change it](#change-the-key).
If the file is damaged, the page says so and the add-on changes nothing until you press "Reset networks"; then you can import your config. Or restore the
add-on from a Home Assistant backup. Resetting forgets all networks, keys and lamps here, but keeps the damaged file in `/data/lampui`.

An ESP32 bridge gets nothing from here by itself. It needs the key and a `light:` entry per lamp in its own configuration;
"Lines for ESPHome" writes both, ready to paste: the line for `secrets.yaml` and the entries. While you change the key, and for a removed lamp, it leaves the key out.
A bridge's configuration holds one key. If its `mesh_key` is another network's key, leave it: changing it makes the bridge forget its other keys. Only a bridge
without another network gets this key there, under a name of its own in `secrets.yaml` if that has another network's key already. After a key change, this line replaces the one with the old key.
The add-on gives a bridge a key only when you [set it up](#set-up-a-bridge-without-a-key) or [change the key](#change-the-key).

### Set up a bridge without a key

Tried on one real bridge (ESP32-S3) with one RGBW lamp, 2027-01-02, also through a firmware update. Changing the network
afterwards was tested in simulation only. It needs bridge firmware that works without a `mesh_key`, built with
`packages/fastcon_without_key.yaml` (see the [changelog](../CHANGELOG.md)).

For new lamps that were never in BRMesh. Such a bridge shows "No network" under Bridges. Tap **Set up**:

- **New network:** the add-on makes one called "Home" ("Home 2" if there is one) with a random key, saves it, and gives it to the bridge. Then it opens "Add light".
- **A saved network:** the bridge gets the key of that one. Choose this for a second bridge in the same home.
- **I have BRMesh lamps:** opens [Import](#import). After that, tap "Set up" again and choose the imported network.

**Wrong network?** Until the first lamp is paired, the bridge's page has a pencil at "Network", with the same choice. The bridge gets the other key with the next number, and then
forgets the first one. Lights of its ESPHome configuration go to the new key too. Linked bridges are changed one by one. An empty network that "Set up" made goes away by itself
when no bridge uses it. If the bridge still has the old key for lamps that the add-on doesn't know, the page names them and asks first: after that, this bridge can't reach them.

The bridge keeps the key itself, also after a restart, so it needs no line in ESPHome. If you do put it there (`packages/fastcon.yaml` in place of
`packages/fastcon_without_key.yaml`), use this network's key and leave out `mesh_key_kvno`: then the bridge keeps its lamps. Any other key replaces the keys that it has.
Replace the line after every key change: for a bridge set up this way, the page does not remind you.

If no answer comes, the page shows "No network" or "Not confirmed". Try again: the bridge gets the same key, never a second one. A bridge that has another key by then keeps it,
and the page says so. Until a bridge has a key, its lights, groups and shows can't be used.

**"Name in ESPHome":** Home Assistant shows a bridge's `friendly_name`, but its actions begin with the `name:` of its configuration. Newer firmware tells that name in the diagnostic
sensor "LinkaBLE node name", and the page asks nothing. With older firmware, and another name in Home Assistant, "Set up" asks for it once: pick what the configuration says after `name:`.
Before the key is sent, the add-on checks that no bridge with a key of its own answers under that name. After an update, what the bridge says counts.

If Home Assistant has another bridge with older firmware that has no key either, or that is offline, the add-on can't tell the two apart. It sends no key and asks you to update the
firmware of this bridge first. That also goes for a bridge that you have not added here. If no answer comes after you picked a name, the page asks for the name again.
If you disable the sensor "LinkaBLE node name" in Home Assistant, the add-on treats the bridge like one with older firmware. "Two bridges have this name in ESPHome": give one of them
another `name:` and flash it.

After "Remove bridge" the page no longer knows that the bridge was set up here.

[Export](#config) the network: the key is only here and in the bridge. "Reset app" and "Remove bridge" leave it in the bridge, and
[Get the key](#get-the-key-from-a-bridge) brings it back.

### Get the key from a bridge

Tried on one real bridge so far. It needs new firmware on the bridge (see the [changelog](../CHANGELOG.md)).

If you set up a bridge in ESPHome, its key is in the bridge already. **Get the key from …** on the page Networks reads it and saves it here:

- A saved network has that key: it gets the lamps it does not have yet.
- A saved network of this bridge has no key: it gets this one, and the lamps it does not have yet. If it isn't clear which network that is, the page asks.
- You typed the key of a saved network of this bridge, and it is another one: the page says so, and replaces it only if you choose that.
- Else there is a new network with the bridge's name and the lamps the add-on knows from its lights. A linked bridge with the same key adds its lamps to it.
- The bridge has several keys: each gets its own network. A lamp whose key the bridge does not know is left out.

A lamp that is saved already stays as it is. One that you removed stays away until you add it back. A number that is reserved or in doubt in a network of this bridge is left out.
After a [key change](#change-the-key), a bridge that started with the old key again is refused: put the new key in ESPHome first.
If the add-on can't tell whether a bridge has the old key or that of another network, it refuses too. If it is another one, open the network, then "New key: one step left",
and tap "Done" for that bridge. Don't replace its key.

Nothing is sent to a lamp. The add-on asks only when you tap, and not while a key is being changed or this bridge pairs or is being updated.
The button is gone once the key and the lamps are saved; a typed key counts only when a bridge has told the same one. It comes back when the bridge has new lamps or was flashed: the key may be another one then.

Anyone who can call ESPHome actions in Home Assistant can read the key this way, with or without this add-on: treat it like the Wi-Fi password in a
router's settings. Set an [API encryption key](https://esphome.io/components/api/) in ESPHome, or the key is readable on your network when it is asked for.

### Older versions

**From 0.2.0 back to 0.1.0:** your networks, lamp numbers and order stay. 0.1.0 doesn't know the rest, and loses it as soon as it saves: the places on the map, removed lights
and bridges (they are all back), and the map service. It can't read an exported config either. So make a backup in Home Assistant before you update.

Other versions: one that knows networks leaves a newer file alone and says so. Versions from before networks do not know the file at all and
show nothing of it; it stays where it is. To be safe, make a backup before you update, and restore that one to go back.

## Remove a lamp or a network

Open the network, or the lamp's page. Tick several lamps to remove them together.

- **Removing only takes the lamp off the add-on's list.** Nothing is sent and the lamp is not reset: it keeps its network and number, and still
  reacts to the BRMesh app or another bridge. To reset a lamp, delete it in the BRMesh app.
- Its number stays reserved. It is under "Off the list", where you can put it back at any time.
  The old number of a lamp that got another one by an import is there too.
- "Free the number" is for a lamp that was reset or thrown away, and can't be undone. If the lamp still has it, it reacts together with the next lamp that gets it.
  A number that a bridge's configuration still uses stays taken until you delete it there. One that the bridge still names from its last pairing is
  free after the next search. If another saved network has the number too, it stays in use there, and the page says so.
- When you pair a lamp again with a new number, the add-on forgets what it knew of the old one.
- "Numbers in doubt" are from a pairing with no clear end. They stay reserved too, and the same button frees them.
- With an ESP32 bridge, Home Assistant shows the lamp until you delete its entry from the bridge's configuration and flash it.
  The page shows what to delete.
- Removing a network deletes its key here. Without an export or the BRMesh app, nobody can get it back. The add-on also forgets its numbers, except those
  that a light in Home Assistant still uses. The lamps are not reset, so do not give their numbers to other lamps nearby.

## Import

From BRMesh: open Bridges, Import. Choose the file that the BRMesh app on Android exports (`BRMESH_BACKUP…`), or paste the text of its Share QR code.
An older networks file of this add-on goes in the same way.

- You see the lamps, numbers, types and groups first. Nothing is saved until you say so, and nothing is sent to a lamp.
- The lamps keep their numbers. What is saved already stays, unless you choose the lamp of the file. The page asks for each lamp that differs.
- A network with the same key is the same network: only what is new is added. Importing a file twice changes nothing.
- An import never frees a number. The page says which entries leave a list and which numbers stay reserved.
- A light in Home Assistant with exactly the same name as a lamp gets its number, unless you take away the tick.
  If that would make it one lamp with a light of another bridge, the tick is off and the page asks first.
- The Share QR code has no groups. Groups were tested with made-up exports only.
- At most 1 MiB. The [command line importer](../scripts/brmesh_import.py) uses the same [reading code](lampui/brmesh.py).

Other sources go into `READERS` in [importers.py](lampui/importers.py), which describes what a reader returns. The place for an
importer from Zoft123's add-on is there.

## Pair a lamp

Tried with one RGBW lamp on one real bridge. It needs a bridge with the FastCon pairing actions and firmware that lists the lamps a search hears
(see the [changelog](../CHANGELOG.md)). With older firmware the page can only say that something answered.

1. Reset the lamp: delete it in the BRMesh app, then turn its power off and leave it off. A new lamp needs no reset. Close the app.
2. Choose the bridge, the network whose key it uses, and a free number. The add-on does not check here which key a bridge uses.
   It refuses a number that this bridge or its linked partner uses (with more than two linked bridges: any that may be linked to it). Once one of them
   has paired a lamp in a network, that means all numbers of that network.
   If another network has the number and the add-on does not know which bridge reaches that lamp, it only warns.
3. Search, then switch the lamp on: it may answer only for a short time after that. The search lists the lamps that answer and pairs none.
4. Turn the lamp off again. Pick it in the list, name it and confirm, then switch it on. Only that lamp is paired. A new network is saved only now, not by the search.
5. Add the lamp to the bridge's configuration and flash it. Until then Home Assistant does not show the lamp.
   A bridge with a free lamp slot needs neither: it restarts, and the lamp is under Lights with the name you typed (`fastcon_slot_pair`). Such a name has
   at most 40 bytes (40 plain letters; an accent or emoji takes more), and no other lamp slot of the bridge may have it. The bridge leaves out "light" at the end. A bridge without that action calls it "Lamp" and its number.

**A lamp in the list can be a neighbor's, or one already in use** whose power was off. The add-on marks those it knows and asks twice. To check,
turn your lamp off and search again: if it is still in the list, it is not yours. If it is gone, that alone proves little, because a lamp may
answer only shortly after it is switched on. The BRMesh app loses a lamp you pair here, and there is no tested way back.

**Home Assistant records what a search finds.** The bridge puts the device IDs of all lamps that answer, a neighbor's too, into its sensor
"FastCon pairing", and Home Assistant keeps that sensor's history. The pairing mode has a sensor of its own, and it and the lamp slots also send IDs as
events, which are recorded too. The add-on's page shows only the last four characters. To keep the IDs out of the history, add this to
`configuration.yaml` and restart Home Assistant. Do it before your first search, and check the names of your sensors. If you already have `recorder:`,
put the rest under it:

```yaml
recorder:
  exclude:
    entity_globs:
      - sensor.*fastcon_pairing
      - sensor.*fastcon_pairing_offers
    event_types:
      - esphome.fastcon_pairing_offer
      - esphome.fastcon_lamp_slot
```

This does not remove what is recorded already. The action `recorder.purge` with `apply_filter: true` does: it deletes everything that your settings exclude. It
also deletes what is older than `keep_days`, or than your usual retention period if you leave that out.

Pairing a lamp, and accepting or ignoring an offer, send the whole ID in an action, which Home Assistant records too. Excluding `call_service` keeps that
out, but the logbook then no longer shows who did something: see [Change the key](#change-the-key).

A search and a pairing end after one minute, or when you press Stop. If nobody can tell how a pairing ended, for example after a restart, the add-on
says so and keeps the number for that lamp.

### When a new lamp offers itself

Tried with one real lamp: the bridge offered it, and the add-on's search paired it. Automatic pairing was tested in simulation only. If a bridge has the package `fastcon_pairing_mode.yaml`, its page under Bridges shows what it does with "New lamps":
never look for them, ask first, or pair them automatically. The pencil changes it. Automatic ends after 5 minutes, then the choice from before applies again;
**Stop** ends it now, **Start again** gives it 5 new minutes. A neighbor's new lamp could be paired too. The page shows the time left only if you started it there.
A bridge with a beta before 0.2.0 can still show "Automatic, no end": change it with the pencil, or update its firmware. [All modes and limits](../docs/protocols/fastcon.md#pairing-modes).

With "Ask first", a card at the top of Bridges says that a new lamp is offering itself. **Add** asks for a name and a number, then pairs it: switch the
lamp off and on after you confirm. This can take up to 3 minutes. **Ignore** hides this lamp for good; only the bridge's action `fastcon_offer_forget_ignored` brings it back. A lamp that you pair with the search instead is no longer offered here, unless it is reset later. If you reset it within 30 minutes, it can take that long. The add-on does not add a lamp paired this way to its saved networks yet.

## Change the key

**Not tried with a real lamp or bridge yet, only with made-up ones.** If you want to be the first, start with one lamp that you can do without.

You need this if somebody has seen your key, for example because an export or a configuration was posted. Whoever has the key and is near your home can
control your lamps. That only ends for a lamp when it has a new key.

Open Networks, your network, "Change the key". The page leads you through it:

1. **Make a new key.** It is random. Nothing is sent yet; the network's page shows both keys meanwhile.
2. **Save the file with both keys,** and say that you have it. The add-on goes on only after that. Use Export if you want a password on it.
   Later the page tells you when your file is older than the last step. It still has both keys, so there is no hurry.
3. **Give the key to your bridges.** Do the step about Home Assistant's history first, see below. A bridge can hold up to four keys, so it keeps the old one too.
   Choose every bridge that controls these lamps: bridges do not tell each other a key, linked ones neither. The add-on finds out by itself which of a
   bridge's keys is the one of this network. If none is, it takes the new key back from that bridge and says so.
   If that is cut off, for example by a restart, it is the first thing the next try does, and a key that was only there for this check does not count as a
   sign. If a bridge gave no clear answer, or the add-on was restarted a moment ago, the next try begins with a wait of up to three minutes. Home Assistant
   takes almost two minutes to notice that a connection to a bridge is dead, and until then a message can be stuck and arrive late. It would look like
   an answer to the new question. The bridge stays in the list as "Not up to date" meanwhile, and the other bridges and lamps go on without it.
   The add-on waits only when you press "Update it" or end the change, and "Leave it out" ends the wait. Only if the add-on loses its data at that moment, nobody knows any more that it was a check.
4. **Move the lamps, one at a time.** Reset a lamp, search for it, confirm (switch it off and on as in [Pair a lamp](#pair-a-lamp)). It keeps its number, its name and its light in Home Assistant. Allow about five
   minutes for each (an estimate). Lamps that wait keep working with the old key. You can close the page or stop for days; the list of what has
   moved is saved, and a restart of the add-on, of a bridge or of Home Assistant changes nothing.
5. **Forget the old key.** This is offered when every lamp has moved. Or you give up the rest: the page names each of them and asks twice.
6. **Change the bridge's configuration.** The page gives you a file with one line for ESPHome's `secrets.yaml`. Then flash the bridge.

**When does a lamp count as moved?** When it was paired and the bridge confirmed that, or when a bridge heard it and says that it was with the new key. If a pairing
had no clear end, press "Check it". That a lamp answered is not enough: a bridge hears it with any key it has, and only newer firmware tells which one it was.
With older firmware, or if the lamp is too far away to be heard, one bridge after the other tells the lamp to blink with the new key, and you say if you saw it.
The list marks such a lamp with "blinked". Say yes only if you did: at the end nobody reaches a lamp that still has the old key.

**About "force".** A bridge refuses to pair a lamp number that it knows with another key. To give a lamp the new key under its old number, the add-on switches this
check off for that one pairing (`force`). It does that only for the lamp that you picked from the list and confirmed, by its device ID, never for a search.
The check would not help here: if you pick a lamp whose ID the add-on does not know, and it is not yours, that lamp gets your key and this number.

**If something goes wrong**

- A lamp that was reset but not paired does not react to anything until it is paired. Try again, closer to the bridge.
- A bridge that was offline is marked "Not up to date". Press "Update it" when it is back. Until then the add-on uses another bridge for the lamps that have
  moved. A bridge that is broken can be left out. If that happens after a check without a clear answer, it may still have the new key and give it to new lamps:
  the page says so. Flash it with the key of its lamps before you use it again.
- A bridge that was flashed with the old key after it was "Finished" gets the new one again, as long as the change is not over. After that, the add-on does not notice.
- Closing the page, or a connection that breaks, stops nothing: the add-on goes on, and the page shows how far it is.
- A bridge that lost its keys, for example a new board with the old configuration, gets them again with "Update it".
- **This Home Assistant is gone, or the add-on's data:** import the file. It can be from any step. The add-on takes nothing in it for sure, so give the key to your
  bridges again (one that has it keeps it), then press "Check it" for each lamp. The new key can't be thrown away then, because lamps may have it. If you do
  not want to go on, remove the network; the file still has both keys.
- A bridge that you took out of Home Assistant and added again is a new one for the add-on. Leave the old one out and give the new one the key.
- To go back, press "Go back". If no lamp has moved and none is in doubt, everything is as before; a bridge that was flashed with the new key
  too early gets the old one back, but its configuration still has the new key, so change that too. If some have, each of them must be reset and paired again, and **the
  BRMesh app can't reset a lamp that it has lost**. Some lamps reset when their power is turned off and on several times quickly; nobody has a
  list of which do. So there may be no way back for a lamp that has moved.

**What is lost**

- The BRMesh app loses every lamp that you move. We know of no way to give the app a key, so the new network can't be used there.
- A reset lamp forgets the groups that are stored in it. Group lights with `stored_group` in a bridge's configuration then no longer reach it. Delete that line:
  the bridge then selects the lamps of the group itself. Groups made in the bridge's configuration without it go on working.
- Lamps you gave up are under "Off the list". They are still on the old key, which is only in the file you saved. "Put back" does not change that: the add-on can't
  reach them before you reset them and pair them again.

**Where the keys are.** The bridge keeps its keys in its flash. A restart, or flashing the same configuration again, does not change them. If the key in the
configuration changes, or the flash is erased, the bridge forgets all its keys and uses only the one of the configuration. The lamps that were on that key
already stay on it. This means:

- Do not put the new key into the configuration before the end. The lamps that wait would no longer be reached.
- Do put it there after the end. Otherwise a new board, or an erased one, starts with the old key and reaches no lamp.
- Keys that you gave a bridge yourself for another network are gone after that. Give them again.
- Does the bridge have several networks? The line in `secrets.yaml` may be the key of another one. Only replace it if it holds the old key of **this** network: that is
  `key` of the network in the file you saved during the change. If it does not, leave it; the bridge then has the new key only in its memory. New lamps
  that you pair without the add-on get the key that was active there before.
- A bridge keeps one key for each lamp number. If two networks at one bridge both have a lamp 3, the add-on refuses and names the lamps.
  It can do that only for networks that are saved in the add-on. It warns if a bridge has more keys than your saved networks explain: that can be an older key
  of this network, or another network. It can't know the lamps of that one: if they have the same numbers, this bridge no longer reaches them. Import it first.
- The add-on can't edit `secrets.yaml`, so it reminds you until you say that the bridge is flashed. The line is called `fastcon_mesh_key` as in our examples;
  yours may have another name. `mesh_key_kvno` can stay as it is.
- **Do lights of lamp slots no longer work after that flash?** That was an error in the firmware up to 0.2.0-beta.6. Its lamp slot sensor then says
  "light 30: its key 2 is not stored". New firmware prevents it, but can't repair it: the bridge no longer knows which key 2 was. With new firmware it can say
  "its key 1 is not stored": then the bridge was never told that this lamp moved. If that lamp had moved to the new key, call the bridge's action
  `fastcon_set_light_kvno` in Home Assistant with `light_ids: [30]` and, as `kvno`, the first number after `keys=` in the bridge's sensor "FastCon key ring", for
  example 2 for `active=2 keys=2 lights=…`. The light and its history stay. Don't do it for a lamp that had not moved. Do it before you change the key again: a new key can get the missing number. This was tested in simulation only.

**Home Assistant's history keeps the actions that are sent, and the keys are in them.** A key reaches a bridge through an action, and Home Assistant's
recorder writes every action into its database and its backups. To keep the keys out, add this to `configuration.yaml` and restart Home Assistant **before**
you give the key to the bridges. If you already have `recorder:`, put the rest under it; a second one does not work.

```yaml
recorder:
  exclude:
    event_types:
      - call_service
```

This keeps the keys out of the database and the backups only. Whatever listens to Home Assistant's events, such as Node-RED, other integrations or your own
automations, still sees the key at that moment, and so does Home Assistant's own log if you have turned on its debug level.

Leave it in until the key change is over: "Update it" sends the keys again. Then you can take it out. While it is there, the logbook does not show which automation or
person did something.

Did you send a key without it? With the exclusion in place, run the action `recorder.purge` with `apply_filter: true`: it deletes the recorded actions, all of them, not only
these. Backups that were made in between still have the key. Delete them, or change the key again.

**It needs** an ESP32 bridge with firmware that has the key actions (`fastcon_set_key` and the others) and the sensors "FastCon key ring" and "FastCon pairing". A bridge with
older firmware goes on with the old key and does not reach a lamp that has moved, until you update it. A bridge that has four keys has no room; the page says so.
The add-on's own Bluetooth lights use the right key for each lamp by themselves.

## Lamps without an ESP32

**Tried in one home, with 21 lamps and one adapter** (types 43050 and 43169, [report](https://github.com/linkable-hub/linkable-hub/issues/37)).
With the option `bluetooth`, the add-on controls and asks FastCon lamps with the Bluetooth adapter of the computer
that runs Home Assistant. Zoft123 found out that an ordinary adapter can do this ([CREDITS.md](../CREDITS.md)).

One lamp, or a few, worked well. With 20 lamps commanded at once, 11 of 120 commands didn't arrive; one lamp every 2 seconds, 2 of 60. The add-on doesn't
send such a command again, but it asks the lamp, so Home Assistant then shows what the lamp really does. Not tried: days of running, and other adapters.

An ESP32 bridge is still the better choice: it can stand near the lamps, sends faster, and does pairing, shows and groups.

- It needs an MQTT broker, for example the add-on Mosquitto broker, and Home Assistant's MQTT integration with the usual discovery prefix `homeassistant`.
  Each lamp becomes a light there and appears on the Lights page.
- It uses the lamps of your saved networks whose key the add-on has (see Import and Pair a lamp), with numbers up to 254. A new lamp appears within
  a minute. If you remove a lamp from its list, its light goes away.
- A lamp that an ESP32 bridge controls too is still one lamp on the page, if the add-on can be sure: see [One lamp, several bridges](#one-lamp-several-bridges).
- Every command goes out three times, one lamp after the other. By calculation, 10 lamps take 3 to 6 seconds, twice that with an adapter for
  Bluetooth LE only, and much longer (2 seconds or more per advert) if other programs
  advertise with the same adapter.
- After a command the lamp is asked what it shows, and Home Assistant gets the answer. The layout of the answer is known for color-and-white lamps
  and, thanks to Zoft123's test, for color lamps with warm and cold white of type 43050; from others just on, off and
  brightness are used. A lamp of unknown type is taken for a color-and-white lamp.
- Kelvin values are only names for the two ends, warm (2700) and cold (6500). Lamps don't tell their real ones.
- Home Assistant's own Bluetooth keeps working. The add-on listens only while it waits for an answer, and never switches the adapter on or off.
- When you turn the option off, the lights stay in Home Assistant as unavailable. Delete their device under MQTT.

**Try one lamp.** In a shell inside the add-on's container (this asks for the mesh key, 8 hex digits, and does not show it):

```
python3 -m lampui.bluetooth 5 on --color ff8000
python3 -m lampui.bluetooth 5 off
```

A shell in the container runs as root. So this shows that the adapter and the lamp work, but not that the add-on itself, which runs as an
ordinary user, may use Bluetooth: that shows only with the option on.

5 is the lamp's number. It says whether the lamp answered. The option can stay off for this.

## Support bundle

A text file that shows others what your bridges and lamps did, made to be posted in public, for example on Discord.
Open Bridges, "Get help". Without a connection to Home Assistant, the page has "Something not working?" instead.

1. Choose a time: the last 15 minutes, hour or 24 hours, or from and to.
2. Look at the text. It is exactly what you download or copy.
3. Download it as one `.txt` file, or copy it if it is short enough (up to 100,000 characters).
4. Write what happened in your post. Do not put keys or passwords there.

**What is in it:** versions of the add-on, Home Assistant, ESPHome and the bridges' LinkaBLE Hub firmware, the bridges' chips, signal, which actions the bridges offer, how many networks are saved
and whether they have a key, one line per lamp, and the events: commands, effects and their result, state changes, answers and signal, bridges that
went offline, errors, and the add-on's own log.
The file shows when lamps were switched, so it can tell when somebody was at home. All times are UTC. A bridge does not
tell its firmware version if it is offline, if its firmware is older, or if its configuration has neither our packages nor `linkable_firmware:`.
Add the version yourself if you know it.

**What is left out:** keys, passwords, the Wi-Fi name, Bluetooth and network addresses, device IDs, rooms, user names, and the names of lamps, bridges,
networks, groups and shows. A lamp is "Lamp 7", its number at its bridge.
You can include the names of lamps and bridges, nothing else. A name with something in it that looks like an address, a key or your Wi-Fi name is left out.
The add-on writes the file from fixed words and numbers only. Before you see it, it searches the text for the keys, tokens and addresses it knows; if one
is in it, it makes no file and says so. Still, **read the text before you post it.**

**How long:** the add-on keeps events for up to 3 days and 2 MB, whichever ends first. They are in `/data/lampui`, without names or IDs, and are
part of a backup of the add-on. They are written about every 15 minutes, so a power cut loses the last ones; a normal restart does not.
What is older than 3 days also leaves the file, within minutes while the add-on runs, else when it starts again. After a restart the history can be
up to half a day shorter.
In a flood of events of one kind, only the first 60 in a minute are kept, and the file says how many are missing. If the chosen time is not covered,
the page and the file say so.

**Size:** at most 2 MB; if it would be more, the oldest events are left out and the file says so. Calculated with made-up data: 30 lamps that the add-on asks
once a minute give 31 KB for an hour and 0.65 MB for a day. [Discord takes files up to 20 MB](https://support.discord.com/hc/en-us/articles/25444343291031-File-Attachments-FAQ)
without Nitro (checked in December 2026).

**Logs that are not in it:** the ESPHome log of the bridges and the log of Home Assistant. Both are free text that can hold names and addresses, and
the add-on would need more rights or the bridges' API keys to read them. If somebody asks for a bridge's log, copy it from ESPHome yourself and take out the
Wi-Fi name and the addresses first.

If Download does nothing in Home Assistant's phone app, use Copy, or open Home Assistant in a browser. The phone apps are not tested yet.

## Options

`bluetooth`: lamps with this computer's Bluetooth, see above. Off by default.

`show_script_prefix`: the start of your script names. With `garden`, the add-on finds `script.garden_show_*`,
`script.garden_disco_show`, `script.garden_roll_call` and `script.garden_show_stop`. Empty: the bridge's own shows.
Stop runs `script.garden_show_stop` (without a working one it ends the show scripts) and always stops the bridges' own shows too.

## What it may do

It switches the bridges' lights, starts and stops the lamps' own effects from a fixed list, asks and identifies lamps, reads what the bridges know,
tells a bridge to stop resending older commands and which of two linked bridges sends for a lamp, and plays, pauses or stops shows. It pairs the one lamp you have confirmed, with the name you confirmed if the bridge has a free lamp slot, and stops a pairing. By force (although the bridge knows its number with another key) only a
lamp that you move to another key.
While you change a key it tells a bridge the new key, which key a lamp has, and which key to forget. A bridge that says it has no key gets its first one when you set it up.
If you then choose another network before the first lamp is paired, it gets that key instead.
Only exactly the call that such a step needs is let through.
In Home Assistant's registry it changes two things. One is the area of a light it shows, to an area that exists. For a lamp that is a device of its own that is the area of
this device. The other is the name and the area of a bridge that you have added, only from that bridge's page.
It presses one button: the one that restarts a bridge, when you confirm that. It never presses those for a factory reset or the safe mode.
Everything else in Home Assistant is refused in [one place](lampui/calls.py): no raw frames through a bridge, no other keys to a bridge, no lamp settings or resets.
Only administrators see the page, and only through Home Assistant.

When you [install firmware from a file](#update-a-bridge), the add-on connects to the bridge itself, not through Home Assistant: to port 6053 to ask for its name, and to
port 3232 (or the one you type) to send the file. Only then, only to the address you confirmed, and only in your home network.

With the option `bluetooth` it also sends to single FastCon lamps by itself: on, off, brightness, color, white and the question for their state.
This way it cannot address all lamps at once, pair, reset or change what a lamp stores.

Home Assistant shows two rights when you install it. They are only used with the option `bluetooth`, but an add-on cannot ask for them later:

- **D-Bus of the host (`host_dbus`):** the way to the Bluetooth service. It reaches further than that: other system services listen there too. The
  add-on talks to the Bluetooth service only, as an ordinary user and not as root.
- **MQTT (`mqtt:want`):** the address and password of your MQTT broker. Whoever may write to that broker can switch these lamps, as with every MQTT light.

A mesh key is never logged or sent to MQTT. The page shows it only when you ask: [Show, Copy](#networks) and "Lines for ESPHome". Apart from that it leaves the add-on only in
a file that you save with the keys in it (export or backup), and when you set up a bridge or change a key: to the bridges you choose (through Home Assistant, see [its history](#change-the-key))
and in the file for ESPHome.
When you ask for it, the add-on [reads the key of a bridge](#get-the-key-from-a-bridge) through Home Assistant.

## Try it without Home Assistant

```
pip install -r requirements.txt
python3 -m lampui --fixture ../tests/addon/fixture.json --show-prefix garden
```

Run it in this folder and open http://127.0.0.1:8099/. The lamps are made up and nothing is sent.
