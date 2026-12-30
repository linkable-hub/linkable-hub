# Reverse engineering a lamp protocol

A safe, general workflow for lamps you own.

1. **Capture the official app's traffic.**
   - **Android.** In Developer options, enable "Enable Bluetooth HCI snoop log" (if it offers a choice, pick the full
     log, not "filtered") and "USB debugging". Switch Bluetooth off and on so it takes effect. Use the app (power,
     color, brightness, each effect, one at a time). Connect the phone to a computer and run `adb bugreport` in a folder
     outside the repo.
     **The zip holds logs from your whole phone, not only Bluetooth.** Take out only the Bluetooth log (usually
     `btsnoop_hci.log`; the name and folder differ per phone), delete the rest, and don't give the zip to a cloud AI
     agent. Open the log in Wireshark and save only the lamp's messages. Turn both settings off when you're done.
   - **iPhone.** Recording the app is possible but takes more setup (Apple's Bluetooth logging profile, with
     PacketLogger on a Mac or `idevicebtlogger`). Borrowing an Android phone or using a sniffer is usually easier.
   - **nRF52 sniffer.** Captures advertisements and connections from any app.
2. **Decode.** Find the GATT service and characteristic the app writes to (and any notify
   characteristic), whether the lamp advertises a name or service data, and the frame layout. Change one
   setting at a time in the app and diff the frames to find which byte means what.
3. **Replay carefully.** Test on a lamp you own, one lamp at a time, from a phone tool (nRF Connect) or a
   small script before writing firmware. Start with harmless commands: power, a color, brightness.
4. **Never send commands that persistently change device settings** (pixel count, wire/color order,
   pairing or reset, keys, firmware update) without knowing exactly what they do. A wrong value can leave
   a lamp misconfigured. If you must test one, say so in your notes and expect to need the app to undo it.
5. **Keep notes.** Record each frame, what you saw the lamp do, and how sure you are. Mark facts
   verified on hardware, seen in app traffic, or unverified.
6. **Keep the repo clean.** Do not commit decompiled vendor code or captures that contain device
   addresses or credentials. Describe the protocol in your own words with example frames.
7. **Respect terms and ownership.** Check the app's terms of use. Do not probe, scan for, or send
   commands to devices you do not own.
