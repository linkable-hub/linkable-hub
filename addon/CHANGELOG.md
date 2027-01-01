# What's new

The short version, for the app. Everything, with the bridge firmware: [the full changelog](https://github.com/linkable-hub/linkable-hub/blob/beta/CHANGELOG.md).

## 0.2.0-beta.3

**New**
- **Back up and start over:** save all settings in one file, empty the app, and add your bridges again. The file has your mesh keys, so keep it private.
- **Bridges found:** a new bridge waits there until you add it.
- **OpenStreetMap** for the network map, next to the satellite pictures. Off until you choose it.
- **Choose which bridge sends** to a lamp, if you have two linked bridges. Needs new bridge firmware.
- **The firmware version of each bridge,** and a note when there is a newer one. Needs new bridge firmware.
- **Lamps can be devices of their own,** so Home Assistant shows "Mailbox" and not "Garden bridge Mailbox". Please follow [the two steps](https://github.com/linkable-hub/linkable-hub/blob/beta/docs/protocols/fastcon.md#a-device-for-each-lamp), or your lights lose their names and areas.

**Better**
- The pages for lamps, groups and effects are much shorter on a phone.
- A lamp's page no longer says "what was asked for" when nothing was asked there.

**Before you update the bridges:** light shows no longer have the field `acknowledge_flashes`. Take it out of your automations.

## 0.2.0-beta.2

- **Smaller bridge cards:** one card for each bridge with its lights and signals; the rest is behind an arrow.
