"""End-to-end check on the real app: real speech models, real Windows actions, real hotkey.

Piper speaks each command and the audio goes into the voice agent exactly where the microphone would.
It opens Calculator (and closes it if it was not already open), uses a throwaway database, and asks
for nothing outside this PC. Run from the project folder:  .venv\\Scripts\\python scripts\\e2e.py
"""
import asyncio
import ctypes
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
from scipy.signal import resample_poly

from jarvis.agents.system import find_windows
from jarvis.app import App
from jarvis.bus import Denied
from jarvis.config import Config
from jarvis.hotkeys import Hotkeys
from jarvis.speech import FRAME, Mouth

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  [{detail}]" if detail else ""), flush=True)


async def until(condition, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return False


async def main():
    cfg = Config()
    cfg["voice"]["wake_word"] = "jarvis"
    temp = Path(tempfile.mkdtemp(prefix="jarvis-e2e-"))
    cfg.path = temp / "config.json"  # never touch the real settings
    app = App(cfg, db_path=temp / "e2e.db")
    events = []
    app.bus.subscribe("*", lambda t, p: events.append((t, p, time.monotonic())))
    await app.start()
    app.bus.spawn(app.orchestrator.warm_up(), guard_exempt=True)
    voice = app.voice

    def seen(topic, since=0.0):
        return [p for t, p, at in events if t == topic and at >= since]

    spoken = []
    mouth, user = Mouth(cfg), Mouth(Config())

    def play(text, sd):  # synthesize for real, but stay silent on the speakers
        samples = sum(len(s) for s, _ in mouth.synthesize(text))
        spoken.append((text, samples))

    voice.play = play
    await asyncio.to_thread(voice.ears.load)
    voice.ears.report = print
    await asyncio.to_thread(app.memory.load)
    print(f"speech recognition device: {voice.ears.device}")
    import threading
    voice.state = "idle"
    threading.Thread(target=voice._speak_loop, daemon=True).start()

    def audio(text):
        parts = list(user.synthesize(text))
        a = np.concatenate([p for p, _ in parts]).astype(np.float32)
        a = resample_poly(a, 16000, parts[0][1]).clip(-32768, 32767).astype(np.int16)
        return np.concatenate([np.zeros(12800, np.int16), a, np.zeros(19200, np.int16)])

    async def hear(text):
        """Speak into the 'microphone' and return the time it started."""
        await until(lambda: not voice.speaking.is_set() and voice.say_queue.empty(), 60)
        clip = audio(text)
        start = time.monotonic()

        def feed():
            for i in range(0, len(clip) - FRAME, FRAME):
                voice.process(clip[i:i + FRAME])

        await asyncio.to_thread(feed)
        return start

    async def reply_after(start):
        await until(lambda: seen("reply", start))
        return seen("reply", start)[-1]["text"] if seen("reply", start) else ""

    # 1. wake word on its own, then the request
    t = await hear("Jarvis.")
    check("wake word detected", bool(seen("wake", t)) and voice.state == "listening", f"state={voice.state}")
    t = await hear("What is the system status?")
    reply = await reply_after(t)
    check("spoken system status", "CPU" in reply, reply[:70])
    check("reply turned into speech", await until(lambda: any(n > 10000 for _, n in spoken), 30))

    # 2. wake word and command in one breath; open an app
    was_open = bool(find_windows("calculator"))
    t = await hear("Hey Jarvis, open calculator.")
    reply = await reply_after(t)
    opened = await until(lambda: bool(find_windows("calculator")), 20)
    check("open an app by voice", opened and "opened" in reply, reply[:70])
    if opened and not was_open:
        await app.bus.request("app_close", {"name": "calculator"})
        check("close that app again", await until(lambda: not find_windows("calculator"), 15))

    # 3. memory: save and recall
    t = await hear("Jarvis, remember that my favorite fruit is mango.")
    reply = await reply_after(t)
    check("save a memory by voice", "mango" in reply.lower() and "saved " in reply, reply[:80])
    t = await hear("Jarvis, what do you know about my favorite fruit?")
    reply = await reply_after(t)
    check("recall it", "mango" in reply.lower(), reply[:80])

    # 4. critical alert
    t = await hear("Jarvis, trigger a critical alert.")
    await until(lambda: any(a["level"] == "critical" for a in seen("alert", t)), 60)
    check("critical alert", any(a["level"] == "critical" for a in seen("alert", t)))

    # spoken approval of a destructive action
    doomed = temp / "doomed.txt"
    doomed.write_text("x")
    t = time.monotonic()
    job = asyncio.create_task(app.bus.request("file_delete", {"path": str(doomed)}))
    await until(lambda: seen("confirm", t), 10)
    check("destructive action asks first", doomed.exists() and seen("confirm", t)[-1]["tier"] == "DESTRUCTIVE")
    await until(lambda: any("say confirm" in s for s, _ in spoken), 30)
    check("prompt is spoken", any("say confirm" in s for s, _ in spoken))
    await hear("Confirm.")
    try:
        await asyncio.wait_for(job, 40)
        check("approve by saying confirm", not doomed.exists())
    except (Denied, asyncio.TimeoutError) as e:
        check("approve by saying confirm", False, repr(e))

    # free-form request through the model
    if app.llm.chain("quick"):
        t = time.monotonic()
        app.submit("How much is the CPU being used right now? Check, then tell me in one sentence.")
        reply = await reply_after(t)
        used = [p["action"] for p in seen("audit", t)]
        check("model picks and runs a tool", "system_status" in used or "process_list" in used, f"{used} {reply[:60]}")
    else:
        print("SKIP  no language model configured")

    # 5. kill switch, through the real global hotkey
    keys = Hotkeys([(cfg["hotkeys"]["kill"], app.guard.trip)])
    keys.start()
    keys.ready.wait(5)
    if keys.failed:
        check("kill switch hotkey registered", False, "; ".join(keys.failed) + " (close other JARVIS windows)")
    else:
        app.guard.on_halt.append(lambda: None)
        down = [0x11, 0x12, 0x10, ord("K")]  # ctrl alt shift K
        for vk in down:
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        for vk in reversed(down):
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
        check("kill switch hotkey halts", await until(lambda: app.guard.halted, 5))
        try:
            await app.bus.request("system_status")
            check("actions refused while halted", False)
        except Denied:
            check("actions refused while halted", True)
        app.guard.rearm()
        check("re-arm restores", "CPU" in await app.bus.request("system_status"))
    keys.stop()

    logged = app.db.query("SELECT COUNT(*) n FROM messages")[0]["n"]
    audited = app.db.query("SELECT COUNT(*) n FROM audit")[0]["n"]
    check("messages and actions are logged", logged > 20 and audited > 5, f"{logged} messages, {audited} audit rows")
    await app.stop()
    shutil.rmtree(temp, ignore_errors=True)
    print(f"\n{sum(RESULTS)}/{len(RESULTS)} checks passed")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(asyncio.run(main()))
