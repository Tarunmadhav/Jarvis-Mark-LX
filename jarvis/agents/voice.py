"""Voice agent: listening, the wake word, interruptions, spoken replies and spoken approvals."""
import asyncio
import queue
import re
import threading
import time
from collections import deque

import numpy as np

from ..bus import ActionError, Agent, Context, Denied, Tier, action
from ..guard import APPROVE, PROGRAM, is_answer, plain_answer
from ..hotkeys import is_down, parse
from ..owner import Voiceprint
from ..persona import BACKCHANNELS, PERSONAS, humanize, robotic, spoken_part, DETAIL
from ..plain import LANGUAGES, NAME_TOO, explain
from ..speech import FRAME, RATE, Ears, Speaker
from ..tts import Mouth
from .orchestrator import DO, STOP, clean, fast_intent

SENTENCE = re.compile(r"(.+?[.!?।][\"')\]]*)(?:\s+|$)", re.S)
SILENT = 5  # seconds without a single frame; a quiet room still sends frames
RAMBLE = 25  # words; nobody here ever asked for something in more without saying the name, but films talk like that
DRAFT, EARLY, LATE, NO_SPEECH, MAX_FRAMES = 3, 5, 14, 75, 250  # frames of 80 ms: 0.24 s, 0.4 s, 1.1 s, 6 s, 20 s
# What speech recognition writes down when someone says the name with an accent, from a distance, or quickly.
NAMEISH = re.compile(r"\b(?:jarvis|friday|[jdgctz]h?[aeou]+r?[vwb][ieau]+[sczx]{1,2}e?|travis|javis|jarvi|service)\b|" + NAME_TOO, re.I)
UNFINISHED = re.compile(r"\b(?:and|or|but|so|because|then|to|the|a|an|of|with|for|in|on|at|from|by|my|your|is|are|if|when|that|which|"
                        r"um|uh|er|like|also|about|called)\W*$", re.I)
END_NOTES = re.compile(r"\W*(?:please )?(?:stop|end|finish) (?:taking |making )?(?:the |my |meeting )?notes?\b.{0,20}", re.I | re.S)
END_TYPING = re.compile(r"^\W*(?:(?:hey )?(?:jarvis|friday)\W+)?(?:stop|end|finish)(?: the)? (?:dictation|dictating|typing|writing)\b", re.I)


ALWAYS = float("inf")


def finished(text: str) -> bool:
    """Does this sound like a complete request, or did they only pause for breath?"""
    return bool(clean(text)) and not UNFINISHED.search(text) and not text.rstrip().endswith((",", "...", "-"))


def brief(text: str) -> str:
    return " ".join(clean(text).split()[:9]).rstrip(".,;:!?")


class VoiceAgent(Agent):
    name = "voice"

    def __init__(self, bus, on_command, ears=None, mouth=None):
        super().__init__(bus)
        self.on_command = on_command  # async (text, source)
        self.judge = None  # async (text) -> bool: was that meant for JARVIS?
        self.ears = ears or Ears(self.cfg, lambda m: self._emit("error", {"message": m}))
        self.mouth = mouth or Mouth(self.cfg, lambda e: self._emit("voice_engine", e))
        self.speaker = None
        self.stream = None
        self.state = "off"
        self.pre_roll: deque = deque(maxlen=20)
        self.frames: queue.Queue = queue.Queue(maxsize=250)
        self.held = lambda: False
        self.confirming = ""  # the open question's id
        self.question = ""  # and its words
        self.answering = ""  # the question that was open when they began to speak: a "yes" counts for that one only
        self.ask_again = False  # the question got lost under something else, so repeat it when it is quiet
        self.speaking = threading.Event()
        self.say_queue: queue.Queue = queue.Queue()
        self.epoch = 0  # goes up at every interruption; anything from an older epoch is dropped
        self.guard_lock = threading.Lock()
        self.follow_until = 0.0  # a reply may come without the name until then
        self.invited = False  # they began to speak within that time
        self.over_speech = False  # they began while JARVIS was talking
        self.doubt = 0.0  # we asked "was that for me?" and until then only a yes or no counts as invited
        self.why = ""
        self.score = 0.0
        self.print, self.guest = Voiceprint(), False  # was the last thing said by someone else?
        saved = bus.db.get("voiceprint")
        self.owner = np.array(saved, np.float32) if saved else None
        self.learning: list | None = None  # frames of the voice being learnt
        self.dictating = 0.0  # when something was last typed for them; 0 is off
        self.notes: dict = {}  # the meeting being written down: title, path and number of lines
        self.residue: deque = deque(maxlen=40)  # what is left of our own voice after echo removal
        self._spoken: dict[str, str] = {}  # turn -> streamed text not yet spoken
        self._count: dict[str, int] = {}  # turn -> sentences spoken so far
        self._asked: dict[str, str] = {}
        self._muted: dict[str, float] = {}  # turn -> step the user talked over: the rest of that remark stays on screen
        self._step: dict[str, int] = {}  # turn -> the step its last words came from
        self._floor = ""  # the turn whose words are being streamed; other answers wait and are then said whole
        self._latest, self._latest_text = "", ""  # the newest request, whose answer needs no introduction
        self._later: deque = deque()  # answers that came while someone was talking
        self._last_wake = 0.0
        self._heard_at = 0.0
        self._timing: dict = {}
        self._lost = False  # no working microphone at the moment
        self._closing = threading.Event()
        self._reset_buffers()

    def _reset_buffers(self):
        self.buffer, self.quiet, self.waited, self.loud, self.peak = [], 0, 0, 0, 0.0
        self.heard, self.draft = False, None

    # -- lifecycle ---------------------------------------------------------------------
    async def start(self):
        for topic, fn in (("user", self._on_user), ("token", self._on_token), ("reply", self._on_reply), ("ack", self._on_ack),
                          ("hush", self._on_hush), ("alert", self._on_alert), ("confirm", self._on_confirm),
                          ("confirm_done", self._on_confirm_done), ("halted", self._on_halted)):
            self.bus.subscribe(topic, fn)
        self.bus.guard.on_halt.append(self._halt)

    def open(self):
        """Load models and open the devices. Blocking; run in a thread. Text mode works without it."""
        self.ears.load()
        self.mouth.load()
        if self.owner is not None:
            self.print.load()
        for wait in (3, 10, 20, 0):  # just after Windows starts, the sound devices may not be there yet
            try:
                self._open_sound()
                break
            except Exception:
                if not wait or self._closing.wait(wait):
                    raise
        for target in (self._listen_loop, self._speak_loop):
            threading.Thread(target=target, daemon=True).start()
        self._set("idle")

    def _open_sound(self):
        """Speaker and microphone, on the devices that are there now."""
        import sounddevice as sd
        self._close_mic()
        if self.speaker:
            self.speaker.close()  # the object stays, silent, until the new one is there: the voice thread uses it
        sd._terminate()  # it lists the devices only once, when it starts
        sd._initialize()
        self.speaker = Speaker(self.cfg["voice"]["output_device"], self._first_sound)
        self._open_mic()

    def _find_sound(self):
        """No sound has come from the microphone for a while: it was unplugged, or the PC slept. Keep looking for one."""
        try:
            self._open_sound()
            self._lost = False
            if self.bus.guard.halted:  # the kill switch was pressed meanwhile
                self._close_mic()
        except Exception as e:
            if not self._lost:
                self._emit("error", {"message": "I've lost the microphone or the speaker. I'll keep looking for them.", "detail": repr(e)})
            self._lost = True

    def _open_mic(self):
        import sounddevice as sd

        def callback(data, *_):
            try:
                self.frames.put_nowait(data[:, 0].copy())
            except queue.Full:
                pass

        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME, latency="low",
                                     device=self.cfg["voice"]["input_device"] or None, callback=callback)
        self.stream.start()
        self._emit("mic", {"on": True})

    def _close_mic(self):
        if stream := self.stream:
            self.stream = None
            stream.stop()
            stream.close()
            self._emit("mic", {"on": False})

    def _halt(self):
        """Kill switch: nothing is heard or said until re-armed. Called from the hotkey thread."""
        self.dictating = 0.0
        self.take_notes()
        self.silence()
        self._close_mic()

    def close(self):
        self._closing.set()
        self._halt()
        if self.speaker:
            self.speaker.close()
        self.mouth.close()

    def _emit(self, topic, payload):
        """Publish from any thread."""
        loop = self.bus.loop
        if loop and not loop.is_closed():
            loop.call_soon_threadsafe(self.bus.publish, topic, payload, self.name)

    def _set(self, state):
        if state != self.state:
            self.state = state
            self.mouth.wake(state in ("listening", "thinking"))
            self._emit("voice_state", {"state": state})

    # -- hearing -----------------------------------------------------------------------
    def _listen_loop(self):
        count, last = 0, time.monotonic()
        while not self._closing.is_set():
            try:
                frame = self.frames.get(timeout=0.2)
                last = time.monotonic()
            except queue.Empty:
                if (self.stream or self._lost) and not self.bus.guard.halted and time.monotonic() - last > SILENT:
                    self._find_sound()
                    last = time.monotonic()
                continue
            try:
                count += 1
                self.process(frame, self.speaker.reference(len(frame)))
                if count % 2 == 0:
                    level = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) / 32768
                    self._emit("audio_level", {"level": round(min(1.0, level * 8), 3),
                                               "speech": round(min(1.0, self.speaker.level * 5), 3)})
            except Exception as e:
                self._emit("error", {"message": "I had trouble hearing just then.", "detail": repr(e)})
                self._reset_buffers()

    def process(self, frame: np.ndarray, far: np.ndarray | None = None) -> None:
        """One 80 ms frame through the state machine."""
        if self.bus.guard.halted:
            return
        if far is not None:
            frame = self.ears.clean(frame, far)
        self.pre_roll.append(frame)
        phrase = self.cfg["voice"]["wake_word"].lower().strip()
        score = self.ears.wake_score(frame)
        voiced = self.ears.speech(frame)
        rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
        now = time.monotonic()
        if self.learning is not None:
            if voiced > 0.5 and not self.speaking.is_set():
                self.learning.append(frame)
            return
        if self.dictating and now - self.dictating > 180:
            self._stop_typing()
        if phrase in ("jarvis", "hey jarvis") and score >= self.cfg["voice"]["wake_threshold"] and now - self._last_wake > 1.2:
            self._last_wake = now
            if (self.state != "listening" or self.why == "over") and self._really_named(score):
                self.score = score
                self.listen("wake word")
                return
        if self.state == "listening":
            self._capture(frame, voiced, rms)
        elif self.speaking.is_set():
            self._overtalk(voiced, rms)
        elif self.confirming or self.dictating or now < self.follow_until:
            self._overtalk(voiced, rms)
        else:
            self._spot(frame, voiced, phrase)

    def _really_named(self, score) -> bool:
        """The detector is quick but jumpy: go quiet at once, then let speech recognition confirm the name."""
        if self.speaker:
            self.speaker.hold(True)
        sure = score >= 0.93 or bool(NAMEISH.search(self.ears.transcribe(np.concatenate(self.pre_roll))))
        if not sure and self.speaker and self.state != "listening":
            self.speaker.hold(False)
        return sure

    def _overtalk(self, voiced, rms):
        """Someone talks while JARVIS does, or answers without the name: pause at once and hear them out."""
        floor = 350.0
        if self.speaking.is_set():
            if voiced < 0.3:
                self.residue.append(rms)
            floor = max(floor, 3 * float(np.median(self.residue)) if len(self.residue) >= 5 else 700)
            if not self.cfg["voice"]["barge_in"]:
                return
        self.loud = self.loud + 1 if voiced > 0.6 and rms > floor else 0
        if self.loud >= (3 if self.speaking.is_set() else 2):  # "no" is over in a sixth of a second
            if self.speaker:
                self.speaker.hold(True)
            self._begin("over")

    def _spot(self, frame, voiced, phrase):
        """Catch the name when the detector misses it (accents, custom words) by transcribing short bursts."""
        if voiced > 0.5:
            if not self.buffer:
                self.buffer = list(self.pre_roll)[-6:-1]
            self.buffer.append(frame)
            self.quiet = 0
        elif self.buffer:
            self.buffer.append(frame)
            self.quiet += 1
        if self.buffer and (self.quiet >= 8 or len(self.buffer) >= MAX_FRAMES):
            audio = np.concatenate(self.buffer)
            self.guest = self._stranger(audio)
            self._reset_buffers()
            if len(audio) < RATE * 0.5:
                return
            text = self.ears.transcribe(audio)
            names = {phrase, self.cfg["persona"]["active"]} - {""}
            m = re.match(rf"\W*(?:hey |ok |okay )?(?:(?:{'|'.join(map(re.escape, names))})\b|{NAME_TOO})\W*(.*)", text, re.I | re.S)
            if m and self.ears.confidence > 0.35:
                self.why, self.score = "wake word", 1.0
                self._emit("wake", {"how": "phrase"})
                self._heard_at, self.answering = time.monotonic() - 0.6, self.confirming
                if m.group(1).split():
                    self._finish(text)
                else:
                    self.listen("wake word")
            elif self.notes and END_NOTES.fullmatch(text):
                asyncio.run_coroutine_threadsafe(self.on_command("stop taking notes", "voice"), self.bus.loop)
            else:
                self._note(text)

    def listen(self, why: str = "push to talk") -> None:
        """Stop talking and take a command. Safe from any thread."""
        if self.state == "off" or self.bus.guard.halted:
            return
        self.silence()
        self._begin(why)
        self._emit("wake", {"how": why, "score": round(self.score, 2)})

    def _begin(self, why):
        early = list(self.pre_roll) if why in ("wake word", "over") else []
        self._reset_buffers()
        self.why, self.buffer, self.answering = why, early, self.confirming
        self.heard = why == "over"
        self.invited, self.over_speech = time.monotonic() < self.follow_until, self.speaking.is_set()
        self._set("listening")

    def _capture(self, frame, voiced, rms):
        self.buffer.append(frame)
        self.waited += 1
        if voiced > 0.5 and rms > max(120.0, self.peak * 0.12):  # much quieter than the speaker is the room, not them
            self.heard, self.quiet, self.draft = True, 0, None
            self.peak = max(self.peak, rms)
        else:
            self.quiet += 1
        if self.held():  # push-to-talk key still down
            self.quiet = 0
        if self.heard and self.quiet == DRAFT and self.draft is None:  # write it down during the pause, not after it
            self._heard_at = time.monotonic() - DRAFT * 0.08
            self.draft = self.ears.transcribe(np.concatenate(self.buffer))  # while they may still be thinking
            self._timing = {"stt": int((time.monotonic() - self._heard_at) * 1000) - DRAFT * 80}
        if self.quiet == EARLY and clean(self.draft or "") and not finished(self.draft) and self.cfg["voice"]["conversational"] and self.speaker:
            self._backchannel()
        done = self.heard and self.draft is not None and self.frames.empty() and self.quiet >= (EARLY if finished(self.draft) else LATE)
        if done or len(self.buffer) >= MAX_FRAMES:
            text = self.draft if self.draft is not None else self.ears.transcribe(np.concatenate(self.buffer))
            self.guest = self._stranger(np.concatenate(self.buffer))
            self._reset_buffers()
            self._finish(text)
        elif not self.heard and self.waited >= NO_SPEECH:
            self._reset_buffers()
            self._set("idle")

    def _backchannel(self):
        text = BACKCHANNELS[int(time.time()) % len(BACKCHANNELS)]
        for samples, rate in self.mouth.cache.get(self.mouth._key(text), []):
            self.speaker.write((samples * 0.5).astype(np.int16), rate)

    def _finish(self, text: str) -> None:
        command, why = clean(text), self.why
        if self.bus.guard.halted:
            return
        if self.dictating and not self.confirming:
            self._set("idle")
            if END_TYPING.search(text) or STOP.fullmatch(command):
                self._stop_typing()
            elif re.search(r"\w", text) and not self.guest:
                self.dictating = time.monotonic()
                asyncio.run_coroutine_threadsafe(self._type(text.strip()), self.bus.loop)
            return
        if STOP.fullmatch(command):
            self.silence()
            self._set("idle")
            self._emit("transcript", {"text": text})
            asyncio.run_coroutine_threadsafe(self.on_command(command, "voice"), self.bus.loop)
            return
        named = NAMEISH.search(text) or self.score >= 0.97 and why == "wake word"
        if self.notes and not (named or why == "push to talk" or self.confirming or self.invited and is_answer(command)):
            self._note(text)
            self._resume()
            return
        called = "jarvis" in command.lower() or NAMEISH.search(text[:40]) or why == "push to talk" or why == "wake word" and self.score >= 0.97
        if len(command.split()) > RAMBLE and not called and not DO.match(command):  # a film, or people talking: not even the AI hears it
            self._emit("overheard", {"words": len(command.split())})
            self._emit("unsure", {"text": command})
            self._resume()
            return
        loose = self.confirming and not (named or why == "push to talk" or fast_intent(text))  # our own voice may have covered the name
        if self.guest and self.answering and self.answering == self.confirming and plain_answer(command) in APPROVE:
            self._resume()
            self.bus.loop.call_soon_threadsafe(self.bus.guard.more_time)
            self.say("I'm not sure that was you. Say it once more in a longer sentence, like: yes, please go ahead and do it. Or press Yes on the screen.")
            return
        if self.confirming and command:
            if self.answering == self.confirming and self.bus.guard.answer_text(command, self.confirming):
                self.silence(mute=False)  # what they just approved may still report back
                return
            if is_answer(command) or loose and (len(command.split()) < 3 or self.ears.confidence < 0.4):
                self._resume()  # a yes to a question that is already settled, or a scrap of talk in the room
                return
            self.ask_again = True  # something new to do; the question stays open meanwhile
        if not re.sub(r"\W", "", command):
            if NAMEISH.search(text):  # the name on its own: keep listening for the request
                if self.speaker:
                    self.speaker.chime(660, 880)
                self._begin("push to talk")
            else:
                self._resume()
            return
        answer = self.invited and (time.monotonic() > self.doubt or is_answer(command))
        short = len(command.split()) < 2 and not answer and not fast_intent(text)
        if why == "over" and (short or self.ears.confidence < 0.4) and not self.cfg["voice"]["conversational"]:
            self._resume()  # a cough, a door, a murmur
            return
        over = self.over_speech
        self.silence()
        self._set("thinking")
        sure = over and DO.match(command) or not loose and (named or why in ("push to talk", "wake word") or answer or fast_intent(text))
        asyncio.run_coroutine_threadsafe(self._take(text, command, bool(sure), self.guest), self.bus.loop)

    async def _take(self, text, command, sure, guest=False):
        """Run it, unless it was only something said in the room."""
        if not sure and self.judge and not await self.judge(command):
            self.bus.publish("overheard", {"words": len(command.split())}, self.name)
            self._set("idle")
            if len(command.split()) > 2:  # never drop a request without a word: it stays on screen, and we ask, but not all the time
                self.bus.publish("unsure", {"text": command}, self.name)
                if time.monotonic() > self.doubt + 60 and not self.confirming:  # else their yes to this would approve the open question
                    self.doubt, self.follow_until = time.monotonic() + 30, -1.0
                    self.say("Was that for me?")
            return
        self.bus.publish("transcript", {"text": text}, self.name)
        self.follow_until = self.doubt = 0.0
        self.bus.spawn(self.on_command(command, "guest" if guest else "voice"))

    def _resume(self):
        """That was nothing: carry on from where the voice was paused."""
        if self.speaker:
            self.speaker.hold(False)
        self._set("speaking" if self.speaking.is_set() else "idle")

    # -- whose voice it is -----------------------------------------------------------------
    def _stranger(self, audio: np.ndarray) -> bool:
        try:
            return self.owner is not None and not self.print.same(self.owner, audio)
        except Exception as e:  # then nobody can be told apart, so nobody's spoken yes counts
            self._emit("error", {"message": "I can't check whose voice that was, so I'll only take a yes from the screen for now.", "detail": repr(e)})
            return True

    @action(Tier.MODIFY, "Learn the user's own voice, so that a spoken yes or permission only counts from them and not from anyone else in the room", ask=True, timeout=120)
    async def voice_enroll(self):
        if self.state == "off":
            raise ActionError("the microphone is off, so I can't hear you")
        await asyncio.to_thread(self.print.load)
        self.learning, need = [], int(12 / 0.08)
        self.say("Talk to me for about twenty seconds, the way you always do. Tell me about your day, or read something out.")
        try:
            for _ in range(80):
                await asyncio.sleep(1)
                if len(self.learning) >= need:
                    break
            frames = self.learning
        finally:
            self.learning = None
        if len(frames) < need:
            raise ActionError("I didn't hear enough. Come a bit closer, and keep talking for about twenty seconds")
        self.owner = await asyncio.to_thread(self.print.learn, np.concatenate(frames))
        self.bus.db.put("voiceprint", self.owner.tolist())
        self.bus.publish("voiceprint", {"known": True}, self.name)
        return "Got it, I know your voice now. A spoken yes or a permission only counts when it's you. It stays on this PC."

    @action(Tier.DESTRUCTIVE, "Forget the user's voice (then a spoken yes counts from anyone again)")
    def voice_forget(self):
        self.owner = None
        self.bus.db.put("voiceprint", None)
        self.bus.publish("voiceprint", {"known": False}, self.name)
        return "I've forgotten your voice. A spoken yes counts from anyone again."

    # -- dictation ---------------------------------------------------------------------------
    @action(Tier.MODIFY, "Dictation: type what the user says into the window they are working in, until they say stop dictation")
    def dictation(self):
        if self.state == "off":
            raise ActionError("the microphone is off, so I can't hear you")
        self.dictating = time.monotonic()
        return "Go ahead, I'm typing what you say. Say stop dictation when you're done."

    def _stop_typing(self):
        self.dictating = 0.0
        self.say("I've stopped typing.")

    async def _type(self, text: str):
        import win32gui
        try:
            await self.bus.request("input_type", {"window": win32gui.GetWindowText(win32gui.GetForegroundWindow()), "text": text + " "}, src=self.name,
                                   ctx=Context(user_text=text, source="voice"))
        except (Denied, ActionError) as e:
            self.dictating = 0.0
            self.say("I've stopped typing. " + explain(e))

    # -- other languages -----------------------------------------------------------------------
    @action(Tier.MODIFY, "Switch on Hindi or Telugu for good, to understand and speak it next to English, or go back to English only. Not for translating something, or answering once", timeout=3600, name="str:Hindi, Telugu or English")
    async def language_set(self, name, ctx=None):
        code = next((c for c, l in LANGUAGES.items() if l["name"].lower() == name.strip().lower()), None)
        if not code:
            raise ActionError("I can do English, Hindi and Telugu so far")
        before = self.cfg["voice"]["language"]
        if code == before:
            return f"{LANGUAGES[code]['name']} is on already."
        if ctx:
            ctx.now = "Getting my ears ready. The first time that is a download of 1.6 GB"
            self.bus.publish("progress", {}, self.name)
        self.cfg.update_from({"voice": {"language": code}})
        try:
            if self.state != "off":
                await asyncio.to_thread(self.ears.relearn)
            if code != "en":
                await asyncio.to_thread(self.mouth.prepare, code)
        except Exception as e:
            self.cfg.update_from({"voice": {"language": before}})
            raise ActionError(f"I couldn't get {LANGUAGES[code]['name']} ready. {explain(e)}")
        self.bus.publish("language", {"language": code}, self.name)
        return LANGUAGES[code]["ready"][self.cfg["persona"]["active"]] if code != "en" else "Back to English only."

    @action(Tier.READ, "Read text out loud from beginning to end: what the user has selected, or else what is on the clipboard", timeout=30)
    async def read_aloud(self, ctx=None):
        if self.state == "off":
            raise ActionError("my voice is off")
        try:
            text = await self.bus.request("selection_read", {}, src=self.name, ctx=ctx)
        except ActionError:
            text = await self.bus.request("clipboard_read", {}, src=self.name, ctx=ctx)
        self.say(text)
        return "Here it is. Say stop when you've heard enough."

    # -- notes of a meeting --------------------------------------------------------------------
    def take_notes(self, title: str = "", path=None) -> None:
        """Without a title: stop. Safe from any thread."""
        if title or self.notes:
            self.notes = {"title": title, "path": path, "lines": 0} if title else {}
            self._emit("notes", self.noting())

    def noting(self) -> dict:
        return {k: v for k, v in self.notes.items() if k != "path"}

    def _note(self, text: str) -> None:
        notes = self.notes  # another thread may end them meanwhile
        if notes and re.search(r"\w", text) and self.ears.confidence > 0.3:
            with open(notes["path"], "a", encoding="utf-8") as f:  # kept line by line, so nothing is lost if the PC goes off
                f.write(f"[{time.strftime('%H:%M')}] {text.strip()}\n")
            notes["lines"] += 1
            self._emit("notes", {**self.noting(), "last": text.strip()[:140]})

    # -- speaking ------------------------------------------------------------------------
    def say(self, text: str) -> None:
        if text.strip() and self.state != "off" and self.cfg["voice"]["speak_replies"]:
            self.say_queue.put((text.strip(), self.epoch))

    def silence(self, mute: bool = True) -> None:
        """Stop now, and drop everything that was still to be said. Safe from any thread."""
        with self.guard_lock:
            self.epoch += 1
            if self.speaker:
                self.speaker.clear()
        if mute:  # a reply cut off half way stays quiet; work still in progress may speak when it is done
            self._muted.update({t: self._step.get(t, 0) for t in list(self._asked) if self._count.get(t, 0) > 0 and self._muted.get(t) != ALWAYS})
        self._spoken.clear()
        self._floor = ""
        self.speaking.clear()

    def _speak_loop(self):
        while not self._closing.is_set():
            try:
                text, epoch = self.say_queue.get(timeout=0.03)
            except queue.Empty:
                if self.speaking.is_set():
                    if self.speaker.buffered() <= 0:
                        self._done_speaking()
                elif self._later and self.state != "listening":  # nobody is talking now
                    self.say(self._later.popleft())
                elif self.ask_again and self.confirming and self.state == "idle":
                    self.ask_again = False
                    self.say(self.question)
                elif self.state == "idle":
                    self.mouth.recover()
                    self.mouth.warm_one()
                continue
            if epoch != self.epoch:
                continue
            try:
                self.speaking.set()
                if self.state != "listening":
                    self._set("speaking")
                for samples, rate in self.mouth.synthesize(text):
                    while self.speaker.buffered() > 2.5 and epoch == self.epoch and not self._closing.is_set():
                        time.sleep(0.02)
                    with self.guard_lock:
                        if epoch != self.epoch:
                            break
                        self.speaker.write(samples, rate)
            except Exception as e:
                self._emit("error", {"message": "I couldn't say that out loud. Please check your speakers.", "detail": repr(e)})

    def _done_speaking(self):
        self.speaking.clear()
        self.residue.clear()
        self.speaker.fresh()
        if self.state == "speaking":
            if self.follow_until < 0 or self.cfg["voice"]["conversational"]:  # it asked something, or we are chatting
                self.follow_until = time.monotonic() + (10 if self.cfg["voice"]["conversational"] else 7)
            self._set("idle")

    def _first_sound(self):
        """Called by the sound card thread when a reply becomes audible. The screen shows the words from this moment."""
        self._emit("voice_started", {})
        if self._heard_at and self._timing is not None:
            total = int((time.monotonic() - self._heard_at) * 1000)
            self._emit("latency", {**self._timing, "voice": self.mouth.first_ms, "total": total, "engine": self.mouth.name})
            self._heard_at = 0.0

    # -- bus events ------------------------------------------------------------------------
    def _on_user(self, _t, event):
        self._asked[event["turn"]] = event["text"]
        if event["source"] == "remote":  # answered on the phone, not out loud in the room
            self._muted[event["turn"]] = ALWAYS
        elif event["source"] != "routine":
            self._latest, self._latest_text = event["turn"], event["text"]

    def _hushed(self, turn, step) -> bool:
        """They talked over this remark, or it is answered on the phone. A later step of the same work may speak again."""
        if (at := self._muted.get(turn)) is None:
            return False
        if at == ALWAYS or step <= at:
            return True
        del self._muted[turn]
        self._count.pop(turn, None)
        return False

    def _on_ack(self, _t, event):
        if event["turn"] == self._latest and event["turn"] not in self._muted and self.state != "listening":
            self.say(event["text"])

    def _on_hush(self, _t, _event):
        self.silence()
        self._later.clear()
        if self.state != "off":
            self._set("idle")

    def _on_token(self, _t, event):
        turn, step = event["turn"], event.get("step", 0)
        self._step[turn] = step
        if self._hushed(turn, step):
            return
        if self._floor != turn and (self._floor or self._count.get(turn, 0) < 0 or self._latest not in ("", turn)):
            self._count[turn] = -1  # someone else is speaking, or they have moved on: this one is said whole when it is ready
            return
        self._floor = turn
        text = self._spoken.get(turn, "") + event["text"]
        end = 0
        for m in SENTENCE.finditer(text):
            if m.end() < len(text) or text[-1:].isspace():  # "3." of "3.5" is not a sentence end yet
                self._say_sentence(turn, m.group(1))
                end = m.end()
        self._spoken[turn] = text[end:]

    def _say_sentence(self, turn, sentence):
        if robotic(sentence):
            return
        count = self._count.get(turn, 0)
        if count < 3 or DETAIL.search(self._asked.get(turn, "")):
            self._count[turn] = count + 1
            self.say(humanize(sentence))

    def _on_reply(self, _t, event):
        turn = event["turn"]
        rest, asked = self._spoken.pop(turn, ""), self._asked.pop(turn, "")
        muted, streamed = self._hushed(turn, event.get("step", 0)), max(0, self._count.pop(turn, 0))
        self._muted.pop(turn, None), self._step.pop(turn, None)
        if self._floor == turn:
            self._floor = ""
        if muted or event.get("spoken"):
            return
        late = bool(asked) and self._latest not in ("", turn)
        if streamed:
            if rest.strip():
                self._asked[turn] = asked
                self._count[turn] = streamed
                self._say_sentence(turn, rest)
                self._asked.pop(turn, None), self._count.pop(turn, None)
        else:
            text = event["text"] if event.get("whole") else spoken_part(event["text"], asked, PERSONAS[self.cfg["persona"]["active"]]["sentences"])
            if late and event.get("source") != "routine":  # they have asked for something else since, so say what this is about
                text = f"About your earlier request, {brief(asked)}. {text}"
            self._later.append(text) if late or self.state == "listening" else self.say(text)
        if event["text"].rstrip().endswith("?"):
            self.follow_until = -1.0  # opens once the question has been spoken
        if self.state == "thinking" and self.say_queue.empty() and not late:  # after a late one, the newest is still in the works
            self._set("idle")

    def _on_alert(self, _t, event):
        if event["level"] == "critical" or event.get("speak"):
            if not self.bus.guard.halted:
                self.say(f"{event['title']}. {event['message']}"[:300])
                if event.get("offer"):
                    self.follow_until = -1.0

    def _on_confirm(self, _t, event):
        if event.get("source") == "remote":
            return  # that is answered where it was asked, or on screen
        # The last word is "no", so an echo of the prompt's tail can only ever deny.
        warning = " Careful, " + PROGRAM + "." if event.get("reason") == PROGRAM else ""
        asked = event.get("request", "")
        about = f"For your earlier request, {brief(asked)}. " if asked and asked != self._latest_text[:120] else ""
        self.confirming, self.question = event["id"], f"{about}{event['question']}.{warning} Yes or no?"
        self.ask_again = self.state == "listening"  # not over their words
        if not self.ask_again:
            self.say(self.question)

    def _on_confirm_done(self, _t, _event):
        self.confirming, self.ask_again = "", False
        if self.state == "listening" and self.why == "over":  # a late yes or no; a request that began with the name goes on
            self._reset_buffers()
            self._set("thinking")

    def _on_halted(self, _t, event):
        if event["halted"]:
            self.confirming, self.ask_again = "", False
            self._later.clear()
            self._reset_buffers()
            if self.state != "off":
                self._set("idle")
        elif self.state != "off" and self.speaker and not self.stream:
            try:
                self._open_mic()
            except Exception as e:
                self.bus.publish("error", {"message": "I couldn't switch the microphone back on.", "detail": repr(e)})

    def push_to_talk(self):
        """Hotkey callback (hotkey thread). Holding the key keeps the mic open."""
        try:
            vk = parse(self.cfg["voice"]["ptt_hotkey"])[1]
            self.held = lambda: is_down(vk)
        except ValueError:
            self.held = lambda: False
        self.listen("push to talk")

    @action(Tier.READ, "Say something out loud", text="str:what to say")
    def voice_say(self, text):
        if self.state == "off":
            return "Voice is not running; shown on screen instead."
        self.say(text)
        return "Said."
