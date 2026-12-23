"""End-to-end check on the real app: real speech models, real Windows actions, the real kill switch hotkey.

A second voice speaks each command into a simulated room, in real time, with JARVIS's own voice leaking back into the
"microphone" as an echo. Nothing is played aloud and the real microphone stays off. It uses throwaway settings and a
throwaway database, reads today's calendar and mail for the brief if Google is signed in, and never sends anything.
The webcam check uses a drawn picture; add --camera to use the real webcam.

Close JARVIS first, then from the project folder:  .venv\\Scripts\\python scripts\\e2e.py [--camera] [--no-vision]
--no-vision leaves out the picture model, which needs about 3 GB of memory more than the rest.
"""
import asyncio
import ctypes
import re
import shutil
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from scipy.signal import resample_poly  # noqa: E402

from jarvis.agents.system import find_windows  # noqa: E402
from jarvis.app import App  # noqa: E402
from jarvis.bus import Context, Denied  # noqa: E402
from jarvis.config import Config, full_speed  # noqa: E402
from jarvis.hotkeys import Hotkeys  # noqa: E402
from jarvis.speech import FRAME, Speaker  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""), flush=True)


async def until(condition, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        await asyncio.sleep(0.02)
    return bool(condition())


class Room:
    """A microphone and a loudspeaker that share the air, run in real time and make no sound."""

    def __init__(self, voice, folder):
        from piper_tts import PiperVoice

        from jarvis.models import voice_path
        self.voice, self.queue, self.closed = voice, deque(), False
        self.person = PiperVoice.load(voice_path("en_US-ryan-medium"))
        self.noise, self.echo = np.random.default_rng(1), np.zeros(FRAME + 960, np.float32)
        voice.speaker = Speaker(False, voice._first_sound)
        for loop in (voice._listen_loop, voice._speak_loop, self._air):
            threading.Thread(target=loop, daemon=True).start()

    def _air(self):
        tick, speaker = time.perf_counter(), self.voice.speaker
        while not self.closed:
            out = np.concatenate([speaker.next_block() for _ in range(4)]).astype(np.float32)
            near = resample_poly(out, 2, 3)[:FRAME]
            self.echo = np.concatenate([self.echo[FRAME:], near])  # arrives 60 ms late
            mic = 0.25 * self.echo[:FRAME] + self.noise.normal(0, 25, FRAME)
            if self.queue:
                mic += self.queue.popleft()
            if not self.voice.bus.guard.halted:  # the kill switch closes the microphone
                try:
                    self.voice.frames.put_nowait(mic.clip(-32768, 32767).astype(np.int16))
                except Exception:
                    pass
            tick += FRAME / 16000
            time.sleep(max(0, tick - time.perf_counter()))

    def say(self, text) -> float:
        """Returns the moment the person stops talking."""
        parts = list(self.person.synthesize(text))
        x = np.concatenate([np.frombuffer(p.audio_int16_bytes, np.int16) for p in parts]).astype(np.float32)
        x = resample_poly(x, 16000, parts[0].sample_rate) * 0.6
        loud = np.flatnonzero(np.abs(x) > 600)
        x = np.pad(x[: loud[-1] + 1], (0, -(loud[-1] + 1) % FRAME))
        self.queue.extend(x.reshape(-1, FRAME))
        return time.monotonic() + len(x) / 16000


def mug():
    """A stand-in for something held up to the webcam."""
    import cv2
    image = np.full((720, 1280, 3), (205, 215, 220), np.uint8)
    cv2.ellipse(image, (850, 370), (95, 120), 0, 0, 360, (40, 40, 190), 34)
    cv2.rectangle(image, (430, 170), (830, 590), (40, 40, 200), -1)
    cv2.ellipse(image, (630, 590), (200, 40), 0, 0, 360, (40, 40, 200), -1)
    cv2.ellipse(image, (630, 170), (200, 40), 0, 0, 360, (30, 30, 150), -1)
    cv2.ellipse(image, (630, 176), (175, 28), 0, 0, 360, (25, 45, 80), -1)
    cv2.putText(image, "GOOD COFFEE", (447, 400), cv2.FONT_HERSHEY_DUPLEX, 1.75, (255, 255, 255), 4, cv2.LINE_AA)
    return image


async def main():
    full_speed()
    temp = Path(tempfile.mkdtemp(prefix="jarvis-e2e-"))
    cfg = Config()
    cfg.path = temp / "config.json"  # never touch the real settings
    cfg["voice"].update(wake_word="jarvis", conversational=False, barge_in=True, speak_replies=True)
    cfg["permissions"]["ask_first"] = []
    app = App(cfg, db_path=temp / "e2e.db")
    voice, events, delays = app.voice, [], []
    app.bus.subscribe("*", lambda t, p: events.append((t, p, time.monotonic())))
    await app.start()

    def seen(topic, since=0.0):
        return [p for t, p, at in events if t == topic and at >= since]

    def when(topic, since):
        return next((at for t, _, at in events if t == topic and at >= since), 0.0)

    await asyncio.to_thread(voice.ears.load)
    await asyncio.to_thread(voice.mouth.load)
    while await asyncio.to_thread(voice.mouth.warm_one):
        pass
    await asyncio.to_thread(app.memory.load)
    await asyncio.to_thread(app.orchestrator.pick_tools, "hello")
    print(f"hearing on {voice.ears.device}, speaking with {voice.mouth.name}")
    room = Room(voice, temp)
    voice._set("idle")
    await asyncio.sleep(1)

    async def quiet(timeout=60):
        await until(lambda: voice.say_queue.empty() and not voice.speaking.is_set() and voice.state != "thinking", timeout)
        voice.follow_until = 0.0

    async def ask(text, timeout=60):
        """Say it, wait for the answer, and return (start, answer)."""
        await quiet()
        start = time.monotonic()
        ends = room.say(text)
        await until(lambda: seen("reply", start), timeout)
        await until(lambda: seen("latency", ends), 8)
        if seen("latency", ends):
            delays.append((when("latency", ends) - ends, text))
        return start, seen("reply", start)[-1]["text"] if seen("reply", start) else ""

    # the six checks of the brief ----------------------------------------------------------------------
    await quiet()
    t = time.monotonic()
    ends = room.say("Jarvis.")
    await until(lambda: seen("wake", t), 6)
    check("say the wake word", seen("wake", t), f"noticed {(when('wake', t) - ends) * 1000:.0f} ms after the word" if seen("wake", t) else "not heard")
    await until(lambda: voice.state == "listening", 3)
    t = time.monotonic()
    ends = room.say("What's the system status?")
    await until(lambda: seen("reply", t))
    reply = seen("reply", t)[-1]["text"] if seen("reply", t) else ""
    check("then ask a question", "CPU" in reply, reply[:60])

    t, reply = await ask("Jarvis, give me my morning brief.", 90)
    check("morning brief", seen("brief", t) and len(reply) > 60, f"{len(reply)} characters, spoken: {bool(seen('latency', t))}")
    voice.silence()

    if "--camera" not in sys.argv:
        app.camera.grab = lambda why: mug()
    if "--no-vision" not in sys.argv:
        t, reply = await ask("Jarvis, what is this?", 120)
        check("scan an object with the webcam", seen("scan", t) and "couldn't make out" not in reply and ("--camera" in sys.argv or "mug" in reply.lower() or "cup" in reply.lower()), reply[:110])
        voice.silence()

    t, reply = await ask("Jarvis, show me the schematic.")
    check("open a 3D model by voice", seen("model", t), reply[:60])
    t, reply = await ask("Jarvis, rotate it to the left.")
    turned = seen("model_view", t)
    check("rotate it by voice", turned and turned[-1]["operation"] == "rotate", str(turned[-1] if turned else reply))

    t, reply = await ask("Jarvis, trigger a critical alert.")
    check("critical alert", await until(lambda: any(a["level"] == "critical" for a in seen("alert", t)), 10))
    voice.silence()

    # the things that went wrong before ------------------------------------------------------------------
    await quiet()
    voice.say("Here is a rather long story about a fox who lived in the woods. Every morning it walked down to the river. "
              "One day the river was frozen, and the fox had to find another way across.")
    await until(lambda: voice.speaker.level > 0.01, 15)
    await asyncio.sleep(2)
    t = time.monotonic()
    ends = room.say("Jarvis.")
    stopped = await until(lambda: voice.speaker.held or voice.speaker.buffered() == 0, 5)
    cut = time.monotonic() - ends
    await until(lambda: seen("wake", t), 3)
    check("say Jarvis while it talks: it stops", stopped and seen("wake", t) and cut < 1, f"quiet {cut * 1000:.0f} ms after the word")
    await until(lambda: voice.state == "idle", 15)

    voice.say("This is a second story, about a quiet village by the sea where nothing much ever happened. The people there "
              "liked it that way, and on most evenings they sat outside and watched the boats come in.")
    await until(lambda: voice.speaker.level > 0.01, 15)
    t = time.monotonic()
    await until(lambda: voice.speaker.buffered() == 0 and voice.say_queue.empty() and not voice.speaking.is_set(), 40)
    check("its own voice does not interrupt it", not seen("wake", t) and not seen("transcript", t))

    await quiet()
    t = time.monotonic()
    room.say("I think we should leave for the station at about ten past four, because the traffic is bad.")
    await asyncio.sleep(9)
    check("talk in the room is ignored", not seen("user", t) and not seen("wake", t))

    t, reply = await ask("Jarvis, remember that my favourite fruit is mango.")
    check("save a memory by voice", "mango" in reply.lower(), reply[:60])
    t, reply = await ask("Jarvis, what do you know about my favourite fruit?")
    check("recall it, with source and time", "mango" in reply.lower() and "saved " in reply, reply[:80])

    was_open = bool(find_windows("calculator"))
    t, reply = await ask("Jarvis, open calculator.")
    opened = await until(lambda: bool(find_windows("calculator")), 20)
    check("open an app without asking permission", opened and not seen("confirm", t), reply[:60])
    if opened and not was_open:
        await app.bus.request("app_close", {"name": "calculator"})
        await until(lambda: not find_windows("calculator"), 15)

    doomed = temp / "doomed.txt"
    doomed.write_text("x")
    for answer, gone in (("No.", False), ("Yes.", True)):
        await quiet()
        t = time.monotonic()
        job = asyncio.create_task(app.bus.request("file_delete", {"path": str(doomed)}))
        await until(lambda: seen("confirm", t), 10)
        await until(lambda: voice.speaker.level > 0.01, 10)
        await until(lambda: voice.speaker.buffered() == 0 and voice.say_queue.empty(), 15)
        room.say(answer)
        try:
            await asyncio.wait_for(job, 30)
        except (Denied, asyncio.TimeoutError):
            pass
        check(f"deleting a file asks; answer '{answer}'", seen("confirm", t) and doomed.exists() != gone)

    # something new while a question is still open: do it, then come back to the question
    await quiet()
    doomed.write_text("x")
    t = time.monotonic()
    job = asyncio.create_task(app.bus.request("file_delete", {"path": [str(doomed)]}, ctx=Context("tidy up the old file", "voice")))
    await until(lambda: seen("confirm", t) and voice.speaker.level > 0.01, 15)
    room.say("Jarvis, what's the time?")
    await until(lambda: seen("reply", t), 30)
    reply = seen("reply", t)[-1]["text"] if seen("reply", t) else ""
    check("a new request during a question is done at once", re.search(r"\d:\d\d", reply) and app.guard.pending and doomed.exists(), reply)
    repeated = await until(lambda: not voice.ask_again and voice.speaker.level > 0.01 and voice.say_queue.empty(), 15)
    await until(lambda: voice.speaker.buffered() == 0 and not voice.speaking.is_set(), 15)
    room.say("Yes.")
    try:
        await asyncio.wait_for(job, 30)
    except (Denied, asyncio.TimeoutError):
        pass
    check("then the question is repeated, and a yes still counts", repeated and not doomed.exists())

    if app.llm.chain("quick"):
        t, reply = await ask("Jarvis, which program is using the most memory right now?")
        used = [p["action"] for p in seen("audit", t)]
        check("the model picks and runs a tool", {"process_list", "system_status", "diagnostics"} & set(used), f"{used} {reply[:70]}")
        voice.silence()

    # the kill switch, through the real global hotkey --------------------------------------------------------
    keys = Hotkeys([(cfg["hotkeys"]["kill"], app.guard.trip)])
    keys.start()
    keys.ready.wait(5)
    if keys.failed:
        check("kill switch hotkey registered", False, "; ".join(keys.failed) + " (close other JARVIS windows)")
    else:
        voice.say("I am in the middle of saying something fairly long, so that there is something to stop.")
        await until(lambda: voice.speaker.level > 0.01, 10)
        down = [0x11, 0x12, 0x10, ord("K")]  # ctrl alt shift K
        t = time.monotonic()
        for vk in down:
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        for vk in reversed(down):
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        halted = await until(lambda: app.guard.halted and voice.speaker.buffered() == 0, 5)
        check("kill switch hotkey stops everything", halted, f"{(time.monotonic() - t) * 1000:.0f} ms")
        try:
            await app.bus.request("system_status")
            check("nothing runs while halted", False)
        except Denied:
            check("nothing runs while halted", True)
        app.guard.rearm()
        check("re-arm brings it back", "CPU" in await app.bus.request("system_status"))
    keys.stop()

    logged = app.db.query("SELECT COUNT(*) n FROM messages")[0]["n"]
    audited = app.db.query("SELECT COUNT(*) n FROM audit")[0]["n"]
    check("messages and actions are logged", logged > 20 and audited > 5, f"{logged} messages, {audited} audit rows")
    room.closed = True
    for problem in {str(p) for p in seen("error") + [e for e in seen("voice_engine") if not e["ok"]]}:
        print("note:", problem[:300])
    if delays:
        print("from your last word to JARVIS's first sound: " + ", ".join(f"{d:.1f} s ({text.split(', ', 1)[-1]})" for d, text in delays))
    await app.stop()
    shutil.rmtree(temp, ignore_errors=True)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} checks passed")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(asyncio.run(main()))
