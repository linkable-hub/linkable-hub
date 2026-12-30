# <Lamp or protocol name>: findings

How sure: mark each fact **verified on hardware** (I saw the lamp do it), **seen in app traffic**, or **unverified**.
Leave a section empty rather than guess. Use placeholder addresses such as `02:00:00:00:00:01`.

## Lamp
- Brand, model, listing:
- Official app and version, Android or iOS:
- Lamp type (white, warm/cold, RGB, RGBW, strip):
- Number of lamps tested:

## How to recognize it
- Advertised name (hide the last address bytes):
- First 3 bytes of the address, and is it a public or a random address (an iPhone doesn't show it; leave empty):
- Service UUIDs and manufacturer data (leave out serial numbers and full addresses):

## How it talks
- Over a connection, or over advertisements:
- Service and characteristic used for commands, and with or without response:
- Pairing, login or encryption: yes/no and which kind (never the key itself):

## Frames
Write bytes with spaces: `7e 04 04`. If the lamp is paired, has a key, or its frames look scrambled, don't paste recorded
frames: a key can sometimes be worked out from them. Describe the layout, or use frames built with a made-up key and
address. Check that no bytes are the lamp's address.

| Action | Bytes (hex) | What each byte means | How sure |
|---|---|---|---|
| On | | | |
| Off | | | |
| Red | | | |
| Green | | | |
| Blue | | | |
| Brightness 50% | | | |

- Checksum or counter, and how it is calculated:
- Value ranges (brightness, colors):

## Reading the state back
- Way to ask, and the answer's layout, or "none found" and what was tried:

## Tests
| What was sent | What the lamp did | How it was seen (eyes, camera, lamp's reply) | Tries that worked |
|---|---|---|---|

## Not tested, and what went wrong
-

## Tools
- Phone, sniffer, ESP32, scripts, AI agent (if used):
