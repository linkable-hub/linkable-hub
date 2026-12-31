# Add your lamp, with an AI agent if you like

Your Bluetooth lamp isn't supported yet, and you'd like to find out what it speaks. This page gets you, and the AI agent
you use (Claude Code, Codex, Copilot or another one that can read files and run commands), from "unknown lamp" to
something others can use. You don't have to finish: every step ends in something worth sending.

Much of what we know about the two protocols here came from the same steps.
[HOW_IT_WAS_BUILT.md](HOW_IT_WAS_BUILT.md) tells that story, with what fooled us.

## Start here

1. Clone the repo and open your agent in it (to send a pull request later, fork it on GitHub first and clone your fork):
   ```
   git clone https://github.com/linkable-hub/linkable-hub
   cd linkable-hub
   ```
2. Paste this, with the first lines filled in:

   ```text
   Help me find out how my Bluetooth lamp works, so it can be added to LinkaBLE Hub.

   Lamp: <brand, model, where I bought it>
   Official app: <name, Android or iOS>
   What I have: <Android phone / computer with Bluetooth / ESP32 / nRF52 sniffer / smart plug / webcam>

   Read CLAUDE.md first, then docs/ADD_YOUR_LAMP.md, and follow it step by step.
   I own this lamp. Only contact this one lamp, and ask me before every first use of a new command.
   Never send anything that could change stored settings, pair, reset, re-key or update the lamp unless I say so.
   Don't guess or scan through command numbers.
   Keep recordings and full addresses outside the repo, and never commit them. Don't copy code from the app.
   Mark every fact as verified on hardware, seen in app traffic, or unverified. Don't guess silently.
   Copy templates/lamp-findings.md to docs/protocols/<name>.md and keep notes there. Don't edit the template.
   Start with step 1 and tell me what you need from me.
   ```

An agent without file access can still help: give it this page, [REVERSE_ENGINEERING.md](REVERSE_ENGINEERING.md) and
[templates/lamp-findings.md](../templates/lamp-findings.md).

## What you need

More tools mean less guessing, but a phone is enough to begin.

| You have | You can |
|---|---|
| A phone with a Bluetooth scanner app (such as nRF Connect, free for Android and iPhone) | Identify the lamp: name, services, what it advertises |
| An Android phone with Bluetooth HCI snoop logging | Record what the official app sends |
| nRF Connect, or a computer with Bluetooth and Python's `bleak` | Send a frame yourself, if the lamp takes connections |
| An ESP32 | Send a frame yourself, also to lamps that listen to advertisements (needs firmware you or your agent write) |
| An nRF52 sniffer | See what is really in the air, also from lamps that don't connect |
| A smart plug on the lamp | Cut the power, which may bring back a lamp that stops listening |
| A webcam on the lamp | Let the agent see the result without you standing there |

## The steps

Agents: do them in order, and stop to report after each one.

1. **Is it known already?** Compare the app, the advertised name and the services with
   [SUPPORTED_DEVICES.md](SUPPORTED_DEVICES.md), [protocols/elk_bledom.md](protocols/elk_bledom.md) and
   [protocols/fastcon.md](protocols/fastcon.md). Different brands often sell the same board. If it matches and you
   have an ESP32, try the existing protocol with the [self-test](SELF_TEST.md) (a BRMesh lamp also needs its mesh key)
   and send a compatibility report. Without an ESP32, send a new device report. Either way, you're done.
2. **Identify it.** Make sure it's yours: switch it off at the wall once and see which device disappears, then connect
   only to that address (an iPhone shows its own ID instead: use that). Don't connect to anything else to find out.
   Don't flick the power on and off quickly: some lamps
   reset. Then note the advertised name, services, characteristics and their properties, and whether it connects at all.
   A lamp that obeys without a connection takes its commands from advertisements, as BRMesh does.
3. **Record the app.** One action per recording: on, off, red, green, blue, 100%, 50%, 1%. Write down the time of each
   tap. How to: [REVERSE_ENGINEERING.md](REVERSE_ENGINEERING.md). Save recordings **outside this repo**. A snoop log holds
   everything your phone did over Bluetooth, including other devices' addresses and possibly keys, so switch off your
   other Bluetooth devices first. A cloud AI agent sends what it reads to its provider: give it only the lamp's messages.
4. **Find the bytes.** Compare recordings that differ in one thing. Look for fixed bytes, the value that changed, a
   counter and a checksum. If the same action looks completely different every time, the frame is probably scrambled or
   encrypted: write that down, it's a finding too.
5. **Replay.** Send one recorded, harmless command (off, a color) and check it with your eyes or a camera. Then change a
   value inside it, such as the color, and stay within values the app can set. If the lamp obeys, you probably have that
   command right. Try two or three more values. Never try unknown command numbers one after another: one of them may
   reset the lamp.

   **Lamp controlled by advertisements?** Every lamp in range hears what you send. Don't replay until you know which bytes
   pick out your lamp or your key. If you can't tell, stop and write that down.
6. **Ask it something.** Look for a way to read the state back: notifications, readable characteristics, answers in
   advertisements. Send only questions you saw the app ask.
7. **Write it down.** Finish your notes: `docs/protocols/<name>.md`, copied from
   [the findings template](../templates/lamp-findings.md).
8. **Build it, if you want to:** [ADDING_A_PROTOCOL.md](ADDING_A_PROTOCOL.md) and the skeleton in
   [templates/protocol](../templates/protocol/README.md).

Good files to learn from: [elk_bledom_frames.h](../components/elk_bledom/elk_bledom_frames.h) with its
[tests](../tests/elk_bledom/) is a small protocol over a connection. [components/fastcon](../components/fastcon) is a large one
over advertisements.

## Send it back

Pick what fits. A half-finished finding is welcome; the next person starts where you stopped.

| You have | Send |
|---|---|
| A lamp that works, or doesn't, with a protocol that's here | A [compatibility report](https://github.com/linkable-hub/linkable-hub/issues/new?template=compatibility-report.yml) |
| An unknown lamp and no time to dig | A [new device report](https://github.com/linkable-hub/linkable-hub/issues/new?template=new-device.yml) |
| Findings about a protocol, finished or not | [Protocol findings](https://github.com/linkable-hub/linkable-hub/issues/new?template=protocol-findings.yml): paste the filled-in template |
| Notes as a file, or working code | A pull request, with your notes as `docs/protocols/<name>.md` ([CONTRIBUTING.md](../CONTRIBUTING.md)) |

You can ask your agent to prepare it:

```text
Turn our notes in docs/protocols/<name>.md into a report, in the form of templates/lamp-findings.md.
Leave out my full Bluetooth addresses, keys, network names, raw captures, and frames recorded from a
lamp with a key. List what we did not test. Show me the text before anything is sent; I'll post it myself.
```

**Check it before you post.** Never post a raw capture, an app export, a key or a full Bluetooth address: some lamps can be
controlled by anyone who has them. If the lamp is paired, has a key, or its frames look scrambled, don't post recorded
frames either: a key can sometimes be worked out from them. For files in the repo, `git add` them and run
`python3 scripts/check_secrets.py`. It catches common mistakes, but not every address format, and it can't read binary
files, so read the text yourself too.

**Security problems go another way.** That a lamp has no pairing or encryption is a normal finding. A way to work out a
key, get past pairing, or control lamps you don't own is a security problem: report it privately
([SECURITY.md](../SECURITY.md)), not in an issue or pull request.
