# How this was built

I wanted an AI agent to be able to try things on real lamps without me standing next to them. So I gave Claude a test
bench, and most of what this project knows about these lamps came out of that loop, on top of the community work in
[CREDITS.md](../CREDITS.md).

## The bench

| Part | What it was for |
|---|---|
| An Android phone over ADB, with Bluetooth HCI snoop logging | Run the official app and record exactly what it sent |
| A Bluetooth sniffer (nRF52) | See what was really in the air, from the phone, the bridge and the lamps |
| A webcam pointed at the lamps | Check whether a lamp actually changed, and when |
| A smart switch on the lamp's outlet | Cut the power and see what the lamp remembered |
| An ESP32 that can be updated over Wi-Fi | Try a firmware change on a real lamp within minutes |

## The loop

1. Record one action in the app, or form a guess about what a byte means.
2. Build that frame in the firmware, and test the code on a computer first.
3. Update the ESP32 and send the command to one lamp.
4. Let the webcam, the sniffer and the lamp's own reply say what happened.
5. Write down what was seen and how sure we are, then go again.

Claude ran much of this unattended. I approved anything risky, and went to look at the lamps myself when the camera
couldn't settle it. Code changes were checked by a second agent that hadn't written them.

I also studied the official apps to understand their messages. For BRMesh that included decompiling the Android app and
looking into its native library. What was taken from it, and what was not, is in
[CREDITS.md](../CREDITS.md#studying-the-vendor-app).

## Who decided what

I set the direction, put the bench together and came up with many of the main design ideas. Claude did most of the
analysis and the coding, worked out the details, and proposed ideas of its own.

Ideas that came from me:

- **Ask the lamp.** I wasn't convinced that these lamps couldn't report their state, so we kept looking. Claude then
  found and decoded the status query.
- **Send, then check.** Send a command directly, read the lamp back, and ask the other lamps to relay it only when there
  is no answer.
- **The newest command wins.** A new command for a lamp, or for a group it is in, ends everything older for that lamp.
- **Change keys one lamp at a time,** so a lamp that fails is still reachable on the old key.
- **One firmware for several kinds of lamps,** with a module per protocol and a list of tested models.
- **More than one bridge,** with one of them coordinating and another able to take over. This is still being worked on.
- **One bridge mostly listening.** I suspected that the radio can't send and listen at the same time. Claude confirmed
  it, so I had us try a second bridge that mostly listens while the first one sends.

How to space out repeats, and most of the safety rules for risky commands, came from Claude.

We were both wrong at times. Claude concluded that the older lamps have no timers, until I pointed out that we had already
run timers on them. I guessed that some lamps needed a wake-up message first, and the two we tested didn't. The lamps
settled it.

What helped most was not asking for "make it work". It was describing what I saw the lamps do, saying what I thought the
reason was, and testing it.

## What it found

- **Reading a lamp's state back.** Lamps often miss a single question. In one test, two outdoor lamps were each asked
  eight times, two seconds apart: one answered seven times and the other five. A single question to the first lamp had
  gone unanswered. That is why the bridge asks more than once.
- **Timers live in the lamp.** One lamp turned itself on at the time set in the app, with nothing being sent.
- **What a power cut does to them.** A lamp loses its clock when the power goes. In the test, sending it the time again
  was enough for its saved timer to run.

## What fooled us

- **"The new firmware is broken."** One lamp ignored every color, on the new version and on the old one. Switching the
  lamp itself off and on fixed it. We couldn't make it happen again, and the cause is still unknown.
- **"The command was lost."** In a run of 48 commands none were lost, but some took 2.5 to more than 8 seconds. The delay
  was the ESP32's weak Wi-Fi, not Bluetooth. Tests now wait before they judge a color.
- **"That lamp is cyan."** The webcam sees this lamp's green as cyan, so colors are judged by ranges measured with that
  camera.
- **"That lamp never answers."** One lamp was written off as never reporting its state. Later it answered.

The lesson was to never trust one source. A log that says "sent" only proves that the ESP32 tried.

## The limits

Everything was tested on lamps I own, in my own home. Commands that could unpair, reset or re-key a lamp were tried on
one lamp set aside for it first, on a switched outlet. Raw captures stay private because they can reveal a mesh key.

To do this with your own lamp, start with [ADD_YOUR_LAMP.md](ADD_YOUR_LAMP.md). It has a prompt for your own AI agent.
You don't need the whole bench: an Android phone with snoop logging is enough to begin.
