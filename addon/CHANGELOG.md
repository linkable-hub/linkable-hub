# What's new

The short version, for the app. Everything, with the bridge firmware: [the full changelog](https://github.com/linkable-hub/linkable-hub/blob/beta/CHANGELOG.md).

## 0.2.0-beta.12

**New**
- **Install a bridge from a web page:** [install.linkablehub.com](https://install.linkablehub.com). No ESPHome, no YAML. New, can have faults.
- **Automatic pairing for 5 minutes:** a bridge's page has Never, Ask first and Automatic. Automatic shows the time left, with Stop and Start again. It can't be without an end any more.

**Better**
- **The config file names its version.** If something wasn't imported because it is different here, the page says what, with a way to use the file's.

## 0.2.0-beta.11

**Better**
- **"Set up" finds the bridge's actions by itself,** also if its `friendly_name` and `name` in ESPHome differ. Needs new bridge firmware. With older firmware it asks for the name, right there.
- **Two bridges with the same name in Home Assistant and older firmware:** choose the ESPHome name of each once, on its page. Until then pairing, shows and checking lamps don't work there. On, off and color do. Updating their firmware does it too.
- **Two bridges without a key and older firmware:** "Set up" asks you to update the firmware first, so that no key goes to the wrong one.
- **"Set up" and pairing into a lamp slot were tried for real:** one bridge (ESP32-S3), one RGBW lamp, also through a firmware update. Changing the network afterwards was tested in simulation only.

**Fixed**
- **A lamp that you just paired** no longer shows up as "New lamp found".

## 0.2.0-beta.10

**New**
- **Start with new lamps, without BRMesh:** a bridge without a key shows "Set up". One tap makes a network, and you go on to your first lamp. Wrong network? Until then you can choose another one on the bridge's page. Needs new bridge firmware. Tried on one real bridge; changing the network: simulation only.

**Better**
- **A new lamp keeps the name you type** when its bridge has a free lamp slot. Tried with one real lamp.

## 0.2.0-beta.9

**New**
- **A page for each bridge:** tap it under Bridges. Name, area, what it does with new lamps and a restart are at the top, then its lights, firmware and details.

**Better**
- **A bridge that is up to date says so.** "Update" is there only if there is a newer version. "Install from file" is for files of your own.
- **Bridges with many lights need less memory right after a start.** A plain ESP32 with more than 20 lights and every option ran out of it. Needs new bridge firmware. Tested in simulation only.
- **A lamp that gets power hours after its bridge started is found too:** the bridge keeps asking, about every 15 minutes. Needs new bridge firmware. Tested in simulation only.

## 0.2.0-beta.8

**Better**
- **Lights and Groups are plain lists:** name, state and area, and a warning only if something is wrong. How sure a state is, signals and when a lamp was heard are on the light's page; the table below the network map has signal and last heard of all lamps. Sorting by signal and last heard, the filters for them and "Ask" for several lamps are gone.
- **Shows have pictures instead of sentences:** a film strip of what each one looks like.
- **Bridges take less room:** one line each, with bars for Wi-Fi and the link. The numbers are behind the arrow. Wi-Fi said "Not known yet" on bridges without that sensor: now it is left out, and the documentation says how to add it.
- Titles stay on one line, also with large text on a phone.

## 0.2.0-beta.7

**Better**
- **Lights of lamp slots keep working when you flash a bridge with its new key.** They stopped after that flash. A lamp whose bridge was never told that it moved stays off until you assign its key. Needs new bridge firmware. Tested in simulation only. Did it happen to you? See "Where the keys are" in the documentation.
- **A wrongly typed key is noticed:** "Get the key from …" stays until a bridge has told the same key. If it has another one, the page says so and lets you choose.
- "Get the key" has now been tried on a real bridge: it told the right key and all 14 lamps.

## 0.2.0-beta.6

**New**
- **Add and remove lights and bridges:** + at the top of Lights and Bridges adds one, and each has "Remove" at the end of its page. The dialog says what happens, and a removed light can come back without a reset. Removing a lamp from a bridge was tested with made-up bridges only.
- **Import and export your config:** one file with everything, at the end of the Bridges page. Importing it adds your bridges too, also in a newly installed Home Assistant. It also reads your older backups and exports, and files from BRMesh.
- **See your network's key:** Show and Copy on the network's page, or type it in if none is saved. "Lines for ESPHome" has it too.
- **Get the key from a bridge** that you set up in ESPHome: one tap on the page Networks. Needs new bridge firmware, and has not been tried with a real bridge yet.

**Better**
- "Backup and start over" is gone. Use Export, Import and "Reset app" at the end of the Bridges page.

## 0.2.0-beta.5

**New**
- **Update a bridge from the app:** tap "Firmware … is available". You get the steps for ESPHome Device Builder, or install a firmware file over Wi-Fi. Tried on one bridge so far.

**Better**
- **Much less text:** every page now shows titles, buttons and what matters right now. The explanations are in the documentation.
- A bridge that only listens for lamps is no longer shown as pairing.

## 0.2.0-beta.4

**New**
- **Pause a show,** and see how far it is and about how long it takes. Needs new bridge firmware, and has not been tried with real lamps yet.
- **Place lamps and bridges:** the button is now above every network map, and works for bridges without lamps too.

**Better**
- Pause and Stop are in the row of the show that runs, not at the bottom of the page.
- The network map and the other pages no longer jump while you scroll.

## 0.2.0-beta.3

**New** (what needs new bridge firmware has hardly been tried on real bridges yet)
- **Back up and start over:** save all settings in one file, empty the app, and add your bridges again. The file has your mesh keys, so keep it private. Tested with a simulated Home Assistant only.
- **Bridges found:** a new bridge waits there until you add it.
- **OpenStreetMap** for the network map, next to the satellite pictures. Off until you choose it.
- **Choose which bridge sends** to a lamp, if you have two linked bridges. Needs new bridge firmware.
- **The firmware version of each bridge,** and a note when there is a newer one. Needs new bridge firmware.
- **Lamps can be devices of their own,** so Home Assistant shows "Mailbox" and not "Garden bridge Mailbox". Please follow [the two steps](https://github.com/linkable-hub/linkable-hub/blob/beta/docs/protocols/fastcon.md#a-device-for-each-lamp), or your lights lose their names and areas.

**Better**
- The pages for lamps, groups and effects are much shorter on a phone.
- A lamp's page no longer says "what was asked for" when nothing was asked there.

**After you update a bridge with light shows:** take the field `acknowledge_flashes` out of your automations and scripts. It is gone.

## 0.2.0-beta.2

- **Smaller bridge cards:** one card for each bridge with its lights and signals; the rest is behind an arrow.
