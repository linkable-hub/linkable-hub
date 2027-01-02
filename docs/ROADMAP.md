# Roadmap

Unless it says otherwise, none of this is in the firmware yet, and there are no dates. Plans can change.

**0.1.x**
- Bug fixes, and more tries for lamps that don't answer.

**0.2.0: less setup**
- **New lamps without reflashing.** Pair a lamp, and it appears in Home Assistant by itself. Built
  ([Lamp slots](protocols/fastcon.md#lamp-slots)), tried on one real lamp so far.
- **Pairing modes:** never, ask first, or automatic for a set time. Built
  ([Pairing modes](protocols/fastcon.md#pairing-modes)). Changing the modes works on a real bridge, and "ask first" was tried with one lamp; automatic pairing is untested.
- **The lamps' real state after a restart,** also with one bridge. Built
  ([After a start](protocols/fastcon.md#after-a-start-ask_after_start)), tried on one lamp.
- **Confirmed commands for the normal light controls,** not only for groups and actions. Built
  ([Delivery manager](protocols/fastcon.md#delivery-manager-opt-in)), tried on one lamp.
- **Normal light controls through the second bridge,** for lamps the first one can't reach. Built
  ([Two bridges](BRIDGE_LINK.md#lights-that-send-from-the-second-bridge)), tried on five lamps.

**0.3.0: easier to install, plus power, effects and timers**
- **Install from a web page.** Plug the ESP32 into a computer, open a page in the browser and flash ready-made firmware, the way
  WLED does it. No ESPHome setup and no YAML needed. It builds on the lamps without reflashing from 0.2.0. Built, not published and not
  tried on a board ([details](INSTALL.md)).
- **A settings page on the bridge itself.** Open the bridge's address in a browser to set up Wi-Fi, add and name lamps and change
  settings. YAML stays for those who prefer it.
- **Lamps know what powers them.** Home Assistant can say "power is off" instead of showing a lamp that doesn't answer.
  With a smart switch on the circuit, the bridge could power-cycle it and pair its lamps in one step.
- **After a power outage** lamps go back to how they were. Or you choose on, or off
  ([#68](https://github.com/linkable-hub/linkable-hub/issues/68)).
- **Effects** in the light's own controls.
- **Timers** stored in the lamps, set from the bridge.

**0.4.0: more bridges**
- **More than two bridges working together.** Today two fixed bridges can be linked ([Two bridges](STATUS.md#two-bridges)). The bridge
  nearest a lamp should send to it, and another should take over if it fails. Adding a bridge, removing a lost one and
  changing keys all have to be secure.
- **One lamp list everywhere.** Bridges, phone app and Home Assistant each keep the full list and merge their changes when they
  meet, so none of them has to be the master.
- **Bring your own cloud.** Encrypted backups, and syncing between your devices when they aren't on the same network, through
  storage you pick: your own server, a NAS or a cloud drive. Optional: the lamps keep working without it.

**A phone app,** released separately. It controls and pairs lamps near you without a bridge. The app and the bridge should each
work alone, and work together if you add the other one later.

**Exploring, no version yet**
- **Light shows, next steps:** the first version is in the code, experimental ([docs/SHOWS.md](SHOWS.md)). Ideas: a Shows tab in
  the add-on, new shows without new firmware, a place to share them, and lamps in step by their own clocks and timers.
- **WLED and xLights:** let these lamps follow a WLED setup or an xLights sequence, each lamp as one light. Bluetooth allows
  only a few commands per second, so think of slow color changes and scenes, not fast effects. Not supported today.
- **Lights when you come home:** the bridge notices your car or phone nearby and turns on or brightens the lights you choose.
- **Smart switches as bridges:** this firmware on an ESP32 smart switch or wall panel, so one device powers the lamps and talks
  to them.
- **Matter,** for Apple Home, Google Home, Alexa and SmartThings, and a separate look at **Hue**.
- **Changing a lamp's number** without pairing it again.
- **Import from the Magic Home app,** which can already hand its lamp list to Home Assistant for BroadLink's own integration.
- **More ELK-BLEDOM lamps.** Lamps that advertise as `ELK-BLEDOM`, `ELK-BLEDOB` and similar belong to the same family as the MELK
  lamps, but [some commands differ](protocols/elk_bledom.md#the-elk-bledom-family) and none has been tested. Until someone with such a lamp
  tries it, the scan for lamps lists only MELK ones.
- **State from more lamp types,** such as RGB lamps and lamps with only white.
