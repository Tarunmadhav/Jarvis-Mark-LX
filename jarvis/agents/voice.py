"""Voice agent: microphone, wake word, utterance capture, barge-in, speech output, spoken confirmations."""
import asyncio
import queue
import re
import threading
from collections import deque

import numpy as np

from ..bus import Agent, Tier, action
from ..hotkeys import is_down, parse
from ..speech import FRAME, PRETRAINED, RATE, Ears, Mouth
from .orchestrator import clean

SENTENCE = re.compile(r"(.+?[.!?])(?:\s+|$)", re.S)
SILENCE_FRAMES, NO_SPEECH_FRAMES, MAX_FRAMES = 11, 75, 200  # 0.9 s, 6 s, 16 s


class VoiceAgent(Agent):
    name = "voice"

    def __init__(self, bus, on_command, ears=None, mouth=None):
        super().__init__(bus)
        self.on_command = on_command  # async (text, source)
        self.ears = ears or Ears(self.cfg, lambda m: self._emit("error", {"message": m}))
        self.mouth = mouth or Mouth(self.cfg)
        self.state = "off"
        self.pre_roll: deque = deque(maxlen=20)
        self.buffer: list = []
        self.quiet = self.waited = self.loud = 0
        self.heard = False
        self.confirming = False
        self.held = lambda: False
        self.echo: deque = deque(maxlen=25)
        self.say_queue: queue.Queue = queue.Queue()
        self.stop_speaking = threading.Event()
        self.speaking = threading.Event()
        self.frames: queue.Queue = queue.Queue(maxsize=200)
        self._spoken: dict[str, str] = {}  # turn -> streamed text not yet spoken
        self._streamed: set[str] = set()
        self._closing = threading.Event()

    # -- lifecycle ---------------------------------------------------------------------
    async def start(self):
        for topic, fn in (("token", self._on_token), ("reply", self._on_reply), ("alert", self._on_alert),
                          ("confirm", self._on_confirm), ("confirm_done", self._on_confirm_done),
                          ("halted", self._on_halted)):
            self.bus.subscribe(topic, fn)
        self.bus.guard.on_halt.append(self.silence)

    def open(self):
        """Load models and open the microphone. Blocking; run in a thread. Text mode works without it."""
        import sounddevice as sd
        self.ears.load()
        device = self.cfg["voice"]["input_device"] or None

        def callback(data, *_):
            try:
                self.frames.put_nowait(data[:, 0].copy())
            except queue.Full:
                pass

        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME,
                                     device=device, callback=callback)
        self.stream.start()
        for target in (self._listen_loop, self._speak_loop):
            threading.Thread(target=target, daemon=True).start()
        self._set("idle")

    def close(self):
        self._closing.set()
        self.silence()
        if stream := getattr(self, "stream", None):
            stream.stop()
            stream.close()

    def _emit(self, topic, payload):
        """Publish from any thread."""
        loop = self.bus.loop
        if loop and not loop.is_closed():
            loop.call_soon_threadsafe(self.bus.publish, topic, payload, self.name)

    def _set(self, state):
        if state != self.state:
            self.state = state
            self._emit("voice_state", {"state": state})

    # -- hearing -----------------------------------------------------------------------
    def _listen_loop(self):
        count = 0
        while not self._closing.is_set():
            try:
                frame = self.frames.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                count += 1
                if count % 2 == 0:
                    level = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) / 32768
                    self._emit("audio_level", {"level": round(min(1.0, level * 8), 3)})
                self.process(frame)
            except Exception as e:
                self._emit("error", {"message": f"voice: {e}"})
                self._reset_capture()

    def process(self, frame: np.ndarray) -> None:
        """One 80 ms frame through the state machine."""
        if self.bus.guard.halted:
            return
        if self.speaking.is_set():
            self._barge_in(frame)
        elif self.state == "listening":
            self._capture(frame)
        else:
            self.pre_roll.append(frame)
            phrase = self.cfg["voice"]["wake_word"].lower().strip()
            if phrase in PRETRAINED and self.ears.wake_score(frame) >= self.cfg["voice"]["wake_threshold"]:
                self.listen("wake word")
            else:
                self._spot(frame, phrase)

    def _spot(self, frame, phrase):
        """Catch phrases the wake model misses (custom words, a bare name) by transcribing short bursts."""
        if self.ears.speech(frame) > 0.5:
            if not self.buffer:
                self.buffer = list(self.pre_roll)[-5:]
            self.buffer.append(frame)
            self.quiet = 0
        elif self.buffer:
            self.buffer.append(frame)
            self.quiet += 1
        if self.buffer and (self.quiet >= SILENCE_FRAMES or len(self.buffer) >= MAX_FRAMES):
            audio, self.buffer, self.quiet = np.concatenate(self.buffer), [], 0
            if len(audio) < RATE * 0.5:
                return
            text = self.ears.transcribe(audio)
            m = re.match(rf"\W*(?:hey |ok |okay )?{re.escape(phrase)}\b\W*(.*)", text, re.I | re.S)
            if m:
                self.ears.reset()
                self._emit("wake", {"how": "phrase"})
                if len(m.group(1).split()) >= 1:
                    self._finish(m.group(1))
                else:
                    self.listen("wake word")

    def listen(self, why: str = "push to talk") -> None:
        """Start capturing a command."""
        if self.state == "off" or self.bus.guard.halted:
            return
        self.silence()
        self.buffer = list(self.pre_roll) if why in ("wake word", "barge-in") else []
        self.quiet = self.waited = 0
        self.heard = why == "barge-in"
        self.ears.reset()
        self._emit("wake", {"how": why})
        self._set("listening")

    def _capture(self, frame):
        self.buffer.append(frame)
        self.waited += 1
        if self.ears.speech(frame) > 0.5:
            self.heard, self.quiet = True, 0
        else:
            self.quiet += 1
        if self.held():  # push-to-talk key still down
            self.quiet = 0
        if (self.heard and self.quiet >= SILENCE_FRAMES) or len(self.buffer) >= MAX_FRAMES \
                or (not self.heard and self.waited >= NO_SPEECH_FRAMES):
            audio, heard = np.concatenate(self.buffer), self.heard
            self._reset_capture()
            if heard:
                self._set("thinking")
                self._finish(self.ears.transcribe(audio))
            elif self.confirming:
                self._set("listening")

    def _finish(self, text: str) -> None:
        command = clean(text)
        if command:
            self._emit("transcript", {"text": text})
        if self.confirming:
            if not self.bus.guard.answer_text(command, voice=True):
                self._set("listening")
            return
        if not re.sub(r"\W", "", command):
            # "Jarvis." on its own, then a pause: keep listening for the command
            if re.search(r"jarvis", text, re.I):
                self.listen("push to talk")
            else:
                self._set("idle")
            return
        self._set("thinking")
        asyncio.run_coroutine_threadsafe(self.on_command(command, "voice"), self.bus.loop)

    def _reset_capture(self):
        self.buffer, self.quiet, self.waited, self.heard = [], 0, 0, False
        self.pre_roll.clear()
        self.ears.reset()
        self._set("idle")

    def _barge_in(self, frame):
        v = self.cfg["voice"]
        rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
        self.pre_roll.append(frame)
        # What the mic picks up of our own speech sets the bar a real interruption has to clear.
        baseline = float(np.median(self.echo)) if len(self.echo) >= 5 else None
        interrupted = self.ears.wake_score(frame) >= v["wake_threshold"]
        if v["barge_in"] and baseline is not None and self.ears.speech(frame) > 0.6 \
                and rms > max(600, baseline * v["barge_in_ratio"]):
            self.loud += 1
        else:
            self.loud = 0
            self.echo.append(rms)
        if interrupted or self.loud >= 3:
            self.loud = 0
            self.speaking.clear()
            self.listen("barge-in")

    # -- speaking ------------------------------------------------------------------------
    def say(self, text: str) -> None:
        if text.strip() and self.state != "off" and self.cfg["voice"]["speak_replies"]:
            self.stop_speaking.clear()
            self.say_queue.put(text.strip())

    def silence(self) -> None:
        self.stop_speaking.set()
        while not self.say_queue.empty():
            try:
                self.say_queue.get_nowait()
            except queue.Empty:
                break
        self._spoken.clear()

    def _speak_loop(self):
        import sounddevice as sd
        while not self._closing.is_set():
            try:
                text = self.say_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self.echo.clear()
                self.speaking.set()
                self._set("speaking")
                self.play(text, sd)
            except Exception as e:
                self._emit("error", {"message": "I couldn't play that out loud. Please check your speakers.", "detail": repr(e)})
            finally:
                if self.say_queue.empty():
                    interrupted = self.state == "listening"
                    self.speaking.clear()
                    if not interrupted:
                        self.pre_roll.clear()
                        if self.confirming:  # now that we are quiet, hear the answer
                            self.buffer, self.quiet, self.waited, self.heard = [], 0, 0, False
                            self._set("listening")
                        else:
                            self._set("idle")

    def play(self, text: str, sd) -> None:
        stream = None
        try:
            for samples, rate in self.mouth.synthesize(text):
                if stream is None:
                    stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16",
                                             device=self.cfg["voice"]["output_device"] or None)
                    stream.start()
                for i in range(0, len(samples), rate // 10):
                    if self.stop_speaking.is_set():
                        stream.abort()
                        return
                    stream.write(samples[i:i + rate // 10])
        finally:
            if stream:
                stream.close()

    # -- bus events ------------------------------------------------------------------------
    def _on_token(self, _t, event):
        turn = event["turn"]
        text = self._spoken.get(turn, "") + event["text"]
        end = 0
        for m in SENTENCE.finditer(text):
            if m.end() < len(text):  # "3." of "3.5" is not a sentence end yet
                self.say(m.group(1))
                self._streamed.add(turn)
                end = m.end()
        self._spoken[turn] = text[end:]

    def _on_reply(self, _t, event):
        turn = event["turn"]
        rest = self._spoken.pop(turn, "")
        if turn in self._streamed:
            self._streamed.discard(turn)
            self.say(rest)
        else:
            self.say(event["text"][:700])
        if self.state == "thinking" and self.say_queue.empty():
            self._set("idle")

    def _on_alert(self, _t, event):
        if event["level"] == "critical" or event.get("speak"):
            if not self.bus.guard.halted:
                self.say(f"{event['title']}. {event['message']}"[:300])

    def _on_confirm(self, _t, event):
        self.confirming = True
        values = ", ".join(str(v) for v in event["args"].values())[:160]
        # The last word is "no", so an echo of the prompt's tail can only ever deny.
        answer = "confirm" if event["tier"] == "DESTRUCTIVE" else "yes"
        self.say(f"Quick check before I do this. {event['desc']}: {values}. To go ahead, say {answer}. Otherwise, say no.")

    def _on_confirm_done(self, _t, _event):
        self.confirming = False
        if self.state == "listening":
            self._reset_capture()
            self._set("thinking")

    def _on_halted(self, _t, event):
        if event["halted"]:
            self.silence()
            self.confirming = False
            self.buffer = []
            if self.state != "off":
                self._set("idle")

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
