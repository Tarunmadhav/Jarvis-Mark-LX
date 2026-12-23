"""Conversation behaviour with fake ears and a silent speaker: stopping at once, approvals, room talk, and the voice fallback chain."""
import asyncio
import threading
import time

import numpy as np
import pytest
from conftest import run
from test_agents import ScriptedLLM

from jarvis import tts
from jarvis.agents.voice import finished
from jarvis.config import Config
from jarvis.llm import Reply
from jarvis.speech import Speaker

QUIET = np.zeros(1280, np.int16)
WAKE, LOUD = QUIET.copy(), QUIET.copy()
WAKE[0] = 7
LOUD[:] = 4000


class Ears:
    device, confidence = "fake", 0.9

    def __init__(self, *texts):
        self.texts = list(texts)

    def clean(self, frame, far):
        return frame

    def wake_score(self, frame):
        return 0.99 * (frame[0] == 7)

    def speech(self, frame):
        return float(abs(int(frame[1])) > 100)

    def transcribe(self, audio):
        return self.texts.pop(0) if self.texts else ""


class Mouth:
    name, first_ms, cache = "fake", 5, {}

    def __init__(self):
        self.said = []

    def _key(self, text):
        return text

    def synthesize(self, text):
        self.said.append(text)
        yield np.full(24000, 900, np.int16), 24000  # one second each

    def recover(self):
        pass

    def wake(self, on=True):
        self.awake = on

    def warm_one(self):
        pass

    def close(self):
        pass


def ready(h, *heard):
    voice = h.app.voice
    voice.ears, voice.mouth, voice.speaker, voice.state = Ears(*heard), Mouth(), Speaker(False, voice._first_sound), "idle"
    threading.Thread(target=voice._speak_loop, daemon=True).start()
    return voice


async def until(check, seconds=4):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.01)


def feed(voice, *frames):
    for frame in frames:
        voice.process(frame)


def test_wake_word_then_command(make):
    async def go():
        async with make() as h:
            voice = ready(h, "Jarvis, trigger a critical alert.")
            feed(voice, WAKE)
            assert voice.state == "listening"
            feed(voice, *[LOUD] * 5, *[QUIET] * 5)  # 0.4 s after the last word is enough for a finished sentence
            await until(lambda: any(a["level"] == "critical" for a in h.seen("alert")))
            await until(lambda: any("test critical" in t.lower() for t in voice.mouth.said))

    run(go())


def test_saying_the_name_stops_speech_at_once_and_the_old_reply_stays_quiet(make):
    async def go():
        async with make() as h:
            voice = ready(h)
            h.app.bus.publish("user", {"turn": "a", "text": "tell me a story", "source": "voice"})
            h.app.bus.publish("token", {"turn": "a", "text": "Once upon a time. There was a fox. It was "})
            await until(lambda: voice.speaker.buffered() >= 2)
            voice.speaker.next_block()
            feed(voice, WAKE)  # one 80 ms frame
            assert voice.speaker.buffered() == 0 and voice.state == "listening" and not voice.speaker.next_block().any()
            h.app.bus.publish("token", {"turn": "a", "text": "clever. The end. "})
            h.app.bus.publish("reply", {"turn": "a", "text": "Once upon a time. The end.", "asked": "tell me a story"})
            await asyncio.sleep(0.15)
            assert voice.speaker.buffered() == 0 and voice.mouth.said == ["Once upon a time.", "There was a fox."]

    run(go())


def test_talking_over_it_pauses_then_takes_the_request_or_carries_on(make):
    async def go():
        async with make() as h:
            voice = ready(h, "um", "open the pod bay doors")
            voice.on_command = lambda text, source: asyncio.sleep(0, h.events.append(("command", text)))
            voice.judge = lambda text: asyncio.sleep(0, True)
            voice.say("A long explanation.")
            await until(lambda: voice.speaker.buffered() > 0.9)
            feed(voice, *[QUIET] * 6, *[LOUD] * 3)
            assert voice.speaker.held and not voice.speaker.next_block().any()  # silent within 0.24 s
            feed(voice, *[QUIET] * 16)
            assert not voice.speaker.held and voice.speaker.next_block().any() and not h.seen("command")  # it was only a murmur
            feed(voice, *[LOUD] * 6, *[QUIET] * 5)
            await until(lambda: h.seen("command"))
            assert h.seen("command") == ["open the pod bay doors"] and voice.speaker.buffered() == 0

    run(go())


def test_stop_ends_the_speech_and_the_work(make):
    class Slow(ScriptedLLM):
        async def chat(self, messages, **kw):
            await asyncio.sleep(30)

    async def go():
        async with make(llm=Slow()) as h:
            voice = ready(h, "Jarvis, stop.")
            task = h.app.submit("write me a long essay about ships", "voice")
            await until(lambda: h.app.orchestrator.running)
            feed(voice, WAKE, *[LOUD] * 3, *[QUIET] * 5)
            await until(lambda: task.done())
            assert task.cancelled() and h.seen("reply")[-1]["text"] == "Stopped." and not h.app.guard.halted

    run(go())


def test_a_spoken_yes_answers_the_prompt_while_it_is_still_being_read_out(make):
    async def go():
        async with make() as h:
            voice = ready(h, "Yes.")
            h.approve = None
            h.app.cfg["permissions"]["confirm_timeout"] = 5
            task = h.app.submit("clear the temp files", "voice")
            h.app.monitor.FIXES = {"temp files": ""}
            import jarvis.agents.monitor as monitor
            monitor.clear_old, before = (lambda root, age: (2e9, 40)), monitor.clear_old
            try:
                await until(lambda: voice.speaker.buffered() > 0)
                assert len(voice.mouth.said[0]) < 160  # short enough to answer without waiting
                feed(voice, *[QUIET] * 6, *[LOUD] * 4, *[QUIET] * 5)
                assert "Cleared 40" in await task
                await until(lambda: any("Cleared 40" in t for t in voice.mouth.said))
            finally:
                monitor.clear_old = before

    run(go())


def test_room_talk_is_ignored(make):
    async def go():
        async with make() as h:
            voice = ready(h, "so then she went to the shops with her brother")
            voice.on_command = lambda text, source: asyncio.sleep(0, h.events.append(("command", text)))
            voice.judge = lambda text: asyncio.sleep(0, False)
            voice.say("Here is the answer.")
            await until(lambda: voice.speaker.buffered() > 0)
            feed(voice, *[QUIET] * 6, *[LOUD] * 6, *[QUIET] * 5)
            await until(lambda: h.seen("overheard"))
            assert not h.seen("command") and "shops" not in str(h.seen("overheard"))

    run(go())


def test_kill_switch_shuts_the_microphone_and_the_mouth(make):
    async def go():
        async with make() as h:
            voice, opened = ready(h), []

            class Stream:
                stop = close = lambda self: opened.append("closed")

            voice.stream = Stream()
            voice._open_mic = lambda: opened.append("opened")
            voice.say("Something long.")
            await until(lambda: voice.speaker.buffered() > 0)
            await asyncio.to_thread(h.app.guard.trip, "test")
            assert voice.stream is None and "closed" in opened and voice.speaker.buffered() == 0
            feed(voice, WAKE)
            assert voice.state != "listening"
            h.app.guard.rearm()
            await until(lambda: "opened" in opened)

    run(go())


def test_only_a_finished_sentence_ends_the_turn_early():
    assert finished("Jarvis, open Notepad.") and finished("what time is it")
    assert not finished("open Notepad and") and not finished("remind me to") and not finished("")


# -- which voice speaks ------------------------------------------------------------------------------
class Engine:
    def __init__(self, delay=0.0, broken=False):
        self.delay, self.broken, self.lines, self.closed = delay, broken, [], False

    def speak(self, text, persona, speed, pitch):
        if self.broken and text != "Ready.":
            raise RuntimeError("out of memory")
        time.sleep(self.delay)
        self.lines.append(text)
        yield np.ones(100, np.int16), 24000

    def close(self):
        self.closed = True


@pytest.fixture
def mouth(tmp_path, monkeypatch):
    monkeypatch.setattr(tts, "BENCH", tmp_path / "bench.json")
    monkeypatch.setattr(tts, "cramped", lambda *need: False)  # however full this PC is right now

    def build(**engines):
        cfg, log = Config(tmp_path / "c.json"), []

        def maker(name):
            def make_engine():
                if isinstance(engines.get(name), Engine):
                    return engines[name]
                raise RuntimeError(f"{name} is not installed")
            return make_engine
        return tts.Mouth(cfg, log.append, {n: maker(n) for n in tts.MAKERS}), cfg, log
    return build


def test_voice_falls_back_when_an_engine_is_missing(mouth):
    m, cfg, log = mouth(piper=Engine())
    cfg["voice"]["engine"] = "qwen"
    list(m.synthesize("Hello there."))
    assert m.name == "piper" and [e["engine"] for e in log if not e["ok"]] == ["qwen", "kokoro"]


def test_the_light_voice_is_used_when_the_pc_is_nearly_full(mouth, monkeypatch):
    m, _, log = mouth(kokoro=Engine(), piper=Engine())
    monkeypatch.setattr(tts, "cramped", lambda *need: True)
    assert m.load() == "piper" and "nearly full" in log[0]["detail"]


def test_the_good_voice_comes_back_when_there_is_room(mouth, monkeypatch):
    good, light = Engine(), Engine()
    m, _, log = mouth(kokoro=good, piper=light)
    monkeypatch.setattr(tts, "cramped", lambda *need: True)
    m.load()

    def look():
        m.look_again = 0
        m.recover()
        for t in threading.enumerate():
            if t.name == "voice-back":
                t.join(5)
    look()
    assert m.name == "piper"  # still no room
    monkeypatch.setattr(tts, "cramped", lambda *need: False)
    m.recover()
    assert m.name == "piper"  # it looks once a minute, not all the time
    make, busy = m.makers["kokoro"], []
    m.makers["kokoro"] = lambda: (busy.append(list(m.synthesize("Still talking."))), make())[1]
    look()
    assert m.name == "kokoro" and light.closed and busy[0] and "Still talking." in light.lines  # the light one went on while the other got ready
    list(m.synthesize("Better."))
    assert good.lines[-1] == "Better." and not m.aside


def test_a_good_voice_that_fails_on_the_way_back_changes_nothing(mouth, monkeypatch):
    m, _, log = mouth(piper=Engine())
    monkeypatch.setattr(tts, "cramped", lambda *need: True)
    m.load()
    monkeypatch.setattr(tts, "cramped", lambda *need: False)
    m.look_again = 0
    m.recover()
    [t.join(5) for t in threading.enumerate() if t.name == "voice-back"]
    list(m.synthesize("Hello."))
    assert m.name == "piper" and not log[-1]["ok"] and m.look_again < time.monotonic() + 61
    m.look_again = 0
    m.recover()  # nothing better is left, so it stays with this one for good
    assert m.name == "piper" and not m.aside


def test_auto_skips_a_voice_measured_as_too_slow_and_uses_one_that_is_quick(mouth):
    m, cfg, _ = mouth(qwen=Engine(), kokoro=Engine())
    tts.save_bench("qwen", 7955)
    assert m.load() == "kokoro"
    tts.save_bench("qwen", 450)
    m, cfg, _ = mouth(qwen=Engine(), kokoro=Engine())
    assert m.load() == "qwen"


def test_a_voice_that_turns_slow_is_replaced_and_remembered(mouth):
    slow, quick = Engine(0.05), Engine()
    m, cfg, _ = mouth(qwen=slow, kokoro=quick)
    tts.save_bench("qwen", 20)
    cfg["voice"]["latency_target_ms"] = 25
    list(m.synthesize("One. Two. Three."))
    assert m.name == "kokoro" and slow.closed and quick.lines[-1] == "Three." and tts.bench_results()["qwen"]["first_ms"] > 25


def test_the_graphics_card_is_only_kept_awake_while_a_reply_is_coming():
    k = tts.Kokoro.__new__(tts.Kokoro)
    k._until, k._waking, sums = 0.0, threading.Lock(), []
    k._sums = type("Sums", (), {"run": lambda self, *a: sums.append(1)})()
    k.wake()
    k.wake()  # a second call must not start a second one
    assert sum(t.name == "gpu-wake" for t in threading.enumerate()) == 1
    time.sleep(0.1)
    k.wake(False)
    time.sleep(0.1)
    count = len(sums)
    time.sleep(0.1)
    assert count and len(sums) == count and not k._waking.locked()


def test_the_speech_detector_takes_any_frame_size_and_stays_quiet_in_a_quiet_room():
    from jarvis.speech import SpeechDetector
    heard, noise = SpeechDetector(), np.random.default_rng(0)
    assert max(heard(noise.normal(0, 30, size).astype(np.int16)) for size in [1280] * 40 + [333] * 10) < 0.3
    assert 64 <= len(heard.wait) < 576


def test_a_sentence_is_not_lost_when_the_voice_breaks_half_way(mouth):
    backup = Engine()
    m, cfg, _ = mouth(kokoro=Engine(broken=True), piper=backup)
    assert len(list(m.synthesize("Still here."))) == 1 and backup.lines[-1] == "Still here."


def test_first_piece_is_short_and_nothing_is_lost():
    text = "Well, the first thing to say is that your meeting has moved to three, which gives you an hour. Lunch, then."
    parts = tts.pieces(text)
    assert len(parts[0]) <= 72 and " ".join(parts) == text
    tone = np.sin(np.arange(24000) * 2 * np.pi * 200 / 24000) * 8000
    fast = tts.stretch(tone, 1.25, 24000)
    assert abs(len(fast) / 24000 - 0.8) < 0.08
    middle = fast[4000:12000]
    assert abs(np.argmax(np.abs(np.fft.rfft(middle))) * 24000 / len(middle) - 200) < 8  # quicker, same pitch


def test_a_one_word_answer_and_a_command_over_the_voice_are_never_dropped(make):
    """A "yes" after a question was taken for a cough, and commands spoken over a long answer were judged to be room talk."""
    async def go():
        async with make() as h:
            voice = ready(h, "Banana.", "check my battery level please", "Louder.")
            voice.on_command = lambda text, source: asyncio.sleep(0, h.events.append(("command", text)))
            voice.judge = lambda text: asyncio.sleep(0, False)  # it would throw everything away
            voice.follow_until = time.monotonic() + 1.0  # they start in time, and finish after it
            feed(voice, *[QUIET] * 6, *[LOUD] * 3)
            assert voice.invited
            voice.follow_until = 0.0
            feed(voice, *[QUIET] * 5)
            await until(lambda: h.seen("command") == ["Banana."])
            for n in (2, 3):
                voice._set("idle")
                voice.say("A long explanation.")
                await until(lambda: voice.speaker.buffered() > 0.9)
                feed(voice, *[QUIET] * 6, *[LOUD] * 6, *[QUIET] * 16)
                await until(lambda: len(h.seen("command")) == n)
            assert h.seen("command")[1:] == ["check my battery level please", "Louder."]
    run(go())


def test_when_in_doubt_it_asks_instead_of_dropping_the_request(make):
    async def go():
        async with make() as h:
            voice = ready(h, "the other task I gave you before", "Yes.", "she said it was lovely there", "and then we went home")
            voice.on_command = lambda text, source: asyncio.sleep(0, h.events.append(("command", text)))
            voice.judge = lambda text: asyncio.sleep(0, False)
            voice.say("A long explanation.")
            await until(lambda: voice.speaker.buffered() > 0.9)
            feed(voice, *[QUIET] * 6, *[LOUD] * 6, *[QUIET] * 16)
            await until(lambda: h.seen("unsure") and "Was that for me?" in voice.mouth.said)
            assert h.seen("unsure")[0] == {"text": "the other task I gave you before"} and not h.seen("command")
            voice.speaker.clear()
            await until(lambda: voice.follow_until > time.monotonic())
            feed(voice, *[QUIET] * 6, *[LOUD] * 3, *[QUIET] * 5)
            await until(lambda: h.seen("command") == ["Yes."])  # the orchestrator runs what was kept
    run(go())


def test_the_screen_is_told_when_each_reply_becomes_audible(make):
    async def go():
        async with make() as h:
            voice = ready(h)
            for n in (1, 2):
                voice.say("Hello.")
                await until(lambda: voice.speaker.buffered() > 0.9)
                voice.speaker.next_block()
                await until(lambda: len(h.seen("voice_started")) == n)
                while voice.speaker.buffered() > 0:
                    voice.speaker.next_block()
                await until(lambda: not voice.speaking.is_set())
    run(go())


def test_short_phrases_are_made_again_when_the_voice_changes(mouth):
    m, cfg, _ = mouth(kokoro=Engine())
    m.load()
    while m.warm_one():
        pass
    made = len(m.cache)
    assert made and not m.warm_one()
    cfg["voice"]["pitch"] = 0.5
    assert m.warm_one() and len(m.cache) == made + 1


def test_a_chosen_voice_that_is_hopelessly_slow_is_not_waited_for(mouth):
    m, cfg, _ = mouth(qwen=Engine(), kokoro=Engine())
    cfg["voice"]["engine"] = "qwen"
    tts.save_bench("qwen", 7955)
    assert m.load() == "kokoro"


def test_words_are_written_down_during_the_pause_but_it_waits_for_a_real_one(make):
    async def go():
        async with make() as h:
            voice = ready(h, "open the", "open the calculator", "remind me to")
            voice.cfg["voice"]["conversational"] = True
            hums, done = [], []
            voice._backchannel, voice._finish = lambda: hums.append(voice.quiet), done.append

            def hear(loud, quiet):
                for frame, level in [(LOUD, 4000)] * loud + [(QUIET, 0)] * quiet:
                    voice._capture(frame, level / 4000, level)
            voice._reset_buffers()
            hear(3, 4)  # a breath in the middle: 0.3 s
            assert voice.draft == "open the" and not hums and not done
            hear(3, 4)
            assert not done
            hear(0, 1)
            assert done == ["open the calculator"] and not hums
            hear(3, 13)
            assert hums == [5] and len(done) == 1
            hear(0, 1)
            assert done[1] == "remind me to"
    run(go())


def test_a_lost_microphone_is_looked_for_until_it_is_back(make, monkeypatch):
    from jarvis.agents import voice as module
    monkeypatch.setattr(module, "SILENT", 0.05)

    async def go():
        async with make() as h:
            voice, tries = ready(h), []

            class Stream:
                stop = close = lambda self: None

            def look():
                tries.append(1)
                voice._close_mic()
                if len(tries) < 3:
                    raise OSError("no device")
                voice.stream = Stream()
            voice.stream, voice._open_sound = Stream(), look
            threading.Thread(target=voice._listen_loop, daemon=True).start()
            await until(lambda: len(tries) >= 3 and voice.stream and not voice._lost)
            assert len([e for e in h.seen("error") if "keep looking" in e["message"]]) == 1  # said once, not every time
            h.app.guard.trip("test")
            await asyncio.sleep(0.3)
            before = len(tries)
            await asyncio.sleep(0.6)
            assert len(tries) == before and voice.stream is None  # the kill switch keeps it closed
    run(go())


def test_a_film_in_the_room_does_not_get_answers(make):
    """It talked back at a film for minutes: each answer gave the film something to talk over."""
    film = "I've given over twenty years of law service to this job. If you think you can walk in here, Bennett, and take it all away from me, then you have no idea who you are dealing with."
    order = "open the big report on my desktop and tell me what it says about the sales in the north and the south for each month of the last year please"

    async def go():
        async with make() as h:
            voice, judged = ready(h, film, film, "Jarvis, " + film, order), []
            voice.on_command = lambda text, source: asyncio.sleep(0, h.events.append(("command", text)))
            voice.judge = lambda text: asyncio.sleep(0, judged.append(text) or True)
            voice.say("A long explanation.")
            await until(lambda: voice.speaker.buffered() > 0.9)
            feed(voice, *[QUIET] * 6, *[LOUD] * 6, *[QUIET] * 16)
            assert voice.state == "speaking" and not voice.speaker.held  # it carries on with what it was saying
            voice.speaker.clear()
            await until(lambda: voice.state == "idle")
            voice.follow_until = time.monotonic() + 5  # also right after a question of its own
            feed(voice, *[QUIET] * 6, *[LOUD] * 6, *[QUIET] * 16)
            await until(lambda: len(h.seen("overheard")) == 2)
            assert not judged and not h.seen("command") and "Was that for me?" not in voice.mouth.said
            for n in (1, 2):  # with the name, or when it starts like a request, length doesn't matter
                voice.follow_until = time.monotonic() + 5
                feed(voice, *[QUIET] * 6, *[LOUD] * 6, *[QUIET] * 16)
                await until(lambda: len(h.seen("command")) == n)
                voice._set("idle")
    run(go())
