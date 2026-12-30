# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 Chris Valentino
"""What waits to be sent, and which goes next.

- The newest command for a lamp replaces the older one. Lamps take turns, so one busy lamp does not hold up the others.
- Nobody confirms an advert, so every command goes out REPEATS times, with a pause in between.
- After a command the lamp is asked what it shows now, and asked again if no answer is heard.
- One sequence number per frame, the same for its repeats: 1 to 254 in turn, from a random start, so that a restarted add-on does not
  begin with the numbers it used last time. (What lamps do with the number is not known: docs/protocols/fastcon.md, "Frame header".)

The mesh key is in the frames only. It is never logged, and no error tells it.
"""
import asyncio
import logging
import random
import time
from dataclasses import dataclass, field

from . import frames

LOG = logging.getLogger("lampui.bluetooth")
REPEATS = 3
SPACING_S = 0.2              # between the repeats for one lamp
ASK_AFTER_S = 1.0            # after the last repeat of a command
QUESTIONS = 3                # a bench lamp answered 4 of 10 single questions
ANSWER_S = 1.5               # wait for an answer, then ask again
LAMPS_PER_QUESTION = 8
SAME_REPLY_S = 3             # a lamp repeats one reply about 17 times in 2 s
KEEP_S = 30                  # without Bluetooth, a command waits this long; later nobody expects it any more
RETRY_S = 5


class LinkError(Exception):
    """Bluetooth cannot be used right now. The text says why, for people."""


@dataclass
class _Command:
    state: frames.State
    since: float
    due: float
    left: int = REPEATS
    powered: bool = False                          # whether the power command was part of it
    steps: list = field(default_factory=list)      # what is still to be sent of this repeat
    built: dict = field(default_factory=dict, repr=False)


@dataclass
class _Question:
    due: float
    left: int = QUESTIONS
    since: float = 0.0
    waiting: list = field(default_factory=list)
    hope: frames.State | None = None               # sent without the power command, because we took the lamp to be on


class Radio:
    """link: how to send and listen (bluez.py). It has:
        placements        where a frame can land (frames.Placement); one advert is sent for each
        on_data           set by Radio: call it with the data after company number 0xFFF0 of every advert heard
        await check()     raises LinkError if it cannot send
        await send(data)  one advert, back when it is off the air; raises LinkError
        await listen(on)  True: scan, if that is not going on already; raises LinkError. False: stop scanning; always works
        await close()
    """

    def __init__(self, link, clock=time.monotonic, sleep=asyncio.sleep):
        self.link, self.clock, self.sleep = link, clock, sleep
        link.on_data = self._on_data
        self.problem = None              # why nothing can be sent, or None
        self.deaf = None                 # why no answer can be heard, or None
        self._sequence = random.randint(1, 254)
        self._keys = []                  # replies are read with these
        self._commands = {}              # (key, number) -> _Command
        self._questions = {}             # (key, number) -> _Question
        self._power = {}                 # (key, number) -> how often the power command still has to go out
        self._lit = {}                   # (key, number) -> on or off, as far as we know
        self._seen = {}                  # (key, number, sequence) -> when that reply was heard last
        self._callbacks = []
        self._scanning = False
        self._news = asyncio.Event()
        self._task = None

    # -- for everybody -------------------------------------------------------------------------------------------------

    async def available(self):
        """Whether the adapter can be used now. If not, self.problem says why."""
        try:
            await self.link.check()
        except LinkError as err:
            self._trouble(err)
            return False
        self.problem = None
        return True

    def send_light(self, key, number, state):
        """Queues it and returns at once."""
        lamp = self._lamp(key, number)
        if type(state) is not frames.State:
            raise TypeError("state")
        now = self.clock()
        if not state.on:
            self._lit[lamp], self._power[lamp] = False, 0
        elif not self._lit.get(lamp) and not self._power.get(lamp):
            self._power[lamp] = REPEATS
        self._commands[lamp] = _Command(state, now, now)
        if lamp in self._questions:              # it was about the time before this command; asked again afterwards
            self._questions[lamp].due = float("inf")
        self._wake()

    async def ask(self, key, numbers):
        """Asks lamps for their state. Returns {number: Reply, or None without an answer}."""
        lamps = [self._lamp(key, n) for n in dict.fromkeys(numbers)]
        now, answers = self.clock(), []
        for lamp in lamps:
            question = self._questions.get(lamp)
            if question is None:
                question = self._questions[lamp] = _Question(float("inf") if lamp in self._commands else now, since=now)
            answers.append(asyncio.get_running_loop().create_future())
            question.waiting.append(answers[-1])
        self._wake()
        return dict(zip((n for _, n in lamps), await asyncio.gather(*answers)))

    def listen(self, callback):
        """callback(reply) for every reply that is news, asked for or not. The adapter only listens while an answer is awaited.
        Returns a function that ends it."""
        self._callbacks.append(callback)
        return lambda: self._callbacks.remove(callback)

    def know(self, key):
        """Reads the replies under this key too, before anything was sent with it."""
        if frames.check_key(key) not in self._keys:
            self._keys.append(key)

    def busy(self, key, number):
        """Whether a command for this lamp still goes out."""
        return (key, number) in self._commands

    async def stop(self):
        task, self._task = self._task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._commands.clear()
        for lamp in list(self._questions):
            self._answer(lamp, None)
        await self.link.close()

    # -- the queue -----------------------------------------------------------------------------------------------------

    def _lamp(self, key, number):
        self.know(key)
        return key, frames.check_number(number)

    def _wake(self):
        self._news.set()
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._run())

    def _next_sequence(self):
        number, self._sequence = self._sequence, 1 if self._sequence >= 254 else self._sequence + 1
        return number

    async def _run(self):
        while True:
            self._news.clear()
            try:
                wait = await self._once()
            except LinkError as err:
                self._trouble(err)
                self._give_up_old()
                wait = RETRY_S
                self._news.clear()               # a new command does not make Bluetooth work
                await self.sleep(wait)
                continue
            except Exception as err:             # must not end the queue, and its text might tell too much
                LOG.error("the queue stumbled: %s", type(err).__name__)
                self._give_up_old()              # what it was about waits RETRY_S by itself; the others go on
                wait = SPACING_S
            if wait:
                await self._pause(wait)

    async def _pause(self, seconds):
        """Until there is something new, or time is up."""
        news = asyncio.ensure_future(self._news.wait())
        timer = asyncio.ensure_future(self.sleep(min(seconds, 3600)))
        try:
            await asyncio.wait((news, timer), return_when=asyncio.FIRST_COMPLETED)
        finally:
            news.cancel(), timer.cancel()

    async def _once(self):
        """Sends the one frame that is due most. Returns how long there is nothing to do."""
        now = self.clock()
        lamp = min(self._commands, key=lambda i: self._commands[i].due, default=None)
        if lamp and self._commands[lamp].due <= now:
            await self._send_step(lamp, self._commands[lamp])
            return 0
        for i in [i for i, q in self._questions.items() if q.due <= now and not q.left]:
            self._answer(i, None)
        due = [i for i, q in self._questions.items() if q.due <= now]
        if due:
            await self._send_question(due)
            return 0
        if self._scanning and not self._questions:
            await self.link.listen(False)
            self._scanning = False
        times = [c.due for c in self._commands.values()] + [q.due for q in self._questions.values()]
        return max(0.001, min(times, default=now + 3600) - self.clock())

    async def _send_step(self, lamp, command):
        key, number = lamp
        due, command.due = command.due, self.clock() + RETRY_S       # in case it goes wrong
        if not command.steps:
            command.steps = frames.light_steps(command.state, self._power.get(lamp, 0) > 0)
        data = command.steps[0]
        if data not in command.built:
            command.built[data] = frames.light_frame(key, number, self._next_sequence(), data)
        await self._send(command.built[data])
        command.powered = command.powered or len(data) == 1
        if data == frames.POWER_ON and command.state.on and self._power.get(lamp):
            self._power[lamp] -= 1
            self._lit[lamp] = not self._power[lamp]
        if self._commands.get(lamp) is not command:
            return                               # replaced meanwhile
        command.steps.pop(0)
        command.due = due
        if command.steps:
            return
        command.left -= 1
        command.due = self.clock() + SPACING_S
        if not command.left:
            del self._commands[lamp]
            question = self._questions.setdefault(lamp, _Question(0.0))
            question.due = question.since = self.clock() + ASK_AFTER_S
            question.left = QUESTIONS
            question.hope = command.state if command.state.on and not command.powered else None

    async def _send_question(self, due):
        key, first = min(due)
        numbers = sorted(n for k, n in due if k == key and n - first < frames.QUESTION_SPAN)[:LAMPS_PER_QUESTION]
        asked = [self._questions[key, number] for number in numbers]
        for question in asked:                   # counted before anything can go wrong: ask() has to come back
            question.left -= 1
            question.due = self.clock() + ANSWER_S
        self._scanning = True
        try:
            await self.link.listen(True)         # every time: the scan may have ended with Bluetooth's service or with its owner
        except LinkError as err:                 # commands can go out all the same
            if str(err) != self.deaf:
                LOG.warning("Bluetooth cannot listen: %s", err)
            self.deaf = str(err)
            return
        self.deaf = None
        await self._send(frames.question_frame(key, numbers, self._next_sequence()))
        for number, question in zip(numbers, asked):
            if question.due != float("inf") and (key, number) not in self._commands:
                question.due = self.clock() + ANSWER_S

    async def _send(self, frame):
        await self.link.check()                  # the places are known only with the adapter, and it may be a new one
        for placement in self.link.placements:
            await self.link.send(frames.place(frame, placement))
        if self.problem:
            LOG.info("Bluetooth works again")
        self.problem = None

    def _trouble(self, err):
        if str(err) != self.problem:
            LOG.warning("Bluetooth cannot be used: %s", err)
        self.problem = str(err)

    def _give_up_old(self):
        before = self.clock() - KEEP_S
        for lamp in [i for i, c in self._commands.items() if c.since < before]:
            self._drop(lamp)
        for lamp in [i for i, q in self._questions.items() if q.since < before and i not in self._commands]:
            self._answer(lamp, None)

    def _drop(self, lamp):
        """Nobody knows now what the lamp shows."""
        del self._commands[lamp]
        self._lit.pop(lamp, None)
        self._power.pop(lamp, None)
        if lamp in self._questions:
            self._questions[lamp].due = self.clock()

    # -- replies -------------------------------------------------------------------------------------------------------

    def _on_data(self, data):
        reply = frames.read_reply(data, self._keys)
        if reply is None:
            return
        now, lamp = self.clock(), (reply.key, reply.number)
        self._seen = {k: at for k, at in self._seen.items() if now - at < SAME_REPLY_S}
        known = (*lamp, reply.sequence) in self._seen
        self._seen[(*lamp, reply.sequence)] = now
        if known or lamp in self._commands:      # said already, or about the time before the command that goes out now
            return
        self._lit[lamp], self._power[lamp] = reply.on, 0
        question = self._questions.get(lamp)
        if question and question.hope and not reply.on:              # it was off after all, so it ignored the color
            LOG.debug("lamp %d was off; once more with the power command", reply.number)
            self.send_light(*lamp, question.hope)
            return
        self._answer(lamp, reply)
        for callback in list(self._callbacks):
            callback(reply)

    def _answer(self, lamp, reply):
        question = self._questions.pop(lamp, None)
        for future in question.waiting if question else ():
            if not future.done():
                future.set_result(reply)
        self._news.set()
