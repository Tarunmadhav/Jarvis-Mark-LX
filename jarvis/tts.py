"""Speech output: Qwen3-TTS, Maya1, Kokoro and Piper behind one interface, with automatic fallback."""
import ctypes
import json
import re
import subprocess
import threading
import time

import numpy as np

from .config import DATA, IMPORT_LOCK, ROOT, full_speed
from .models import download_kokoro, download_voice, kokoro_paths, voice_path
from .persona import ACKS, BACKCHANNELS, PERSONAS
from .plain import speech
from .speech import add_cuda_dlls

WORKER = ROOT / ".venv-voice" / "Scripts" / "python.exe"
BENCH = DATA / "voice_bench.json"
TAGS = re.compile(r"\s*[<\[](?:laugh|laugh_harder|whisper|sigh|chuckle|giggle|gasp|angry|excited|cry|sing)[>\]]\s*", re.I)
ORDER = {"auto": ["qwen", "kokoro", "piper"], "qwen": ["qwen", "kokoro", "piper"], "kokoro": ["kokoro", "piper"],
         "maya": ["maya", "kokoro", "piper"], "piper": ["piper"]}


def bench_results() -> dict:
    try:
        return json.loads(BENCH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_bench(name: str, first_ms: int) -> None:
    BENCH.write_text(json.dumps({**bench_results(), name: {"first_ms": first_ms, "when": time.strftime("%Y-%m-%d %H:%M")}}), encoding="utf-8")


def pieces(text: str) -> list[str]:
    """Sentences; a long opening sentence is cut at its first natural pause so the voice starts sooner."""
    out = [s.strip() for s in re.findall(r".+?(?:[.!?]+[\"')\]]*(?=\s|$)|$)", " ".join(text.split())) if s.strip()]
    if out and len(out[0]) > 45 and (m := re.search(r"^.{14,70}?[,;:](?=\s)", out[0])):
        out[:1] = [out[0][:m.end()], out[0][m.end():].strip()]
    return out


def stretch(x: np.ndarray, speed: float, rate: int) -> np.ndarray:
    """Change tempo and keep pitch (WSOLA), for engines without a speed control."""
    n = int(rate * 0.03) // 2 * 2
    hop, seek, window = n // 2, n // 4, np.hanning(n)
    if abs(speed - 1) < 0.02 or len(x) < 4 * n:
        return x
    x = x.astype(np.float32)
    out, weight = np.zeros(int(len(x) / speed) + 2 * n), np.zeros(int(len(x) / speed) + 2 * n)
    at = 0
    for k in range(int((len(x) - 2 * n - seek) / (hop * speed))):
        want = int(k * hop * speed)
        if k:
            target = x[at + hop:at + hop + n]  # what would follow naturally
            lo = max(0, want - seek)
            scores = np.correlate(x[lo:want + seek + n], target, "valid")
            want = lo + int(np.argmax(scores))
        at = want
        out[k * hop:k * hop + n] += x[at:at + n] * window
        weight[k * hop:k * hop + n] += window
    return out / np.maximum(weight, 1e-3)


class Kokoro:
    """Fast. Needs a graphics card to beat real time on this kind of laptop."""

    def __init__(self):
        with IMPORT_LOCK:
            add_cuda_dlls()
            import onnxruntime as ort
            ort.set_default_logger_severity(3)  # errors only: it warns at every sentence
            from kokoro_onnx import Kokoro as Model
            download_kokoro()
            model, voices = kokoro_paths()
            options = ort.SessionOptions()
            options.log_severity_level = 3
            gpu = "CUDAExecutionProvider" in ort.get_available_providers()
            # Searching for the best method again at every new sentence length cost 0.2 s of silence each time.
            providers = [("CUDAExecutionProvider", {"cudnn_conv_algo_search": "DEFAULT", "arena_extend_strategy": "kNextPowerOfTwo"})] if gpu else []
            session = ort.InferenceSession(str(model), options, providers=[*providers, "CPUExecutionProvider"])
            self.gpu = session.get_providers()[0].startswith("CUDA")
            self.model = Model.from_session(session, str(voices))
            self._sums = ort.InferenceSession(str(ROOT / "jarvis" / "assets" / "matmul.onnx"), options, providers=[*providers, "CPUExecutionProvider"]) if self.gpu else None
        self._until, self._waking = 0.0, threading.Lock()

    def wake(self, on: bool = True) -> None:
        """Keep the graphics card out of power saving while a reply is on its way. Measured here: first sound after 0.3 s instead of 0.55 to 1.8 s."""
        self._until = time.monotonic() + 15 if on and self._sums else 0.0
        if self._until and self._waking.acquire(blocking=False):
            threading.Thread(target=self._stay_awake, daemon=True, name="gpu-wake").start()

    def _stay_awake(self):
        try:
            grid = np.full((2048, 2048), 1e-3, np.float32)
            while time.monotonic() < self._until:
                self._sums.run(None, {"x": grid})  # pointless sums, just enough to count as work
                time.sleep(0.015)
        finally:
            self._waking.release()

    def speak(self, text, persona, speed, pitch):
        self._until = 0.0
        style = sum(self.model.get_voice_style(v) * w for v, w in PERSONAS[persona]["kokoro"].items())
        shift = 2 ** (pitch / 12)
        audio, rate = self.model.create(TAGS.sub(" ", text), voice=style, speed=float(np.clip(speed / shift, 0.5, 2)), lang="en-gb")
        yield (np.clip(audio, -1, 1) * 32767).astype(np.int16), int(rate * shift)


class Piper:
    """Last resort: light enough for any processor."""

    def __init__(self):
        with IMPORT_LOCK:
            from piper_tts import PiperVoice
            self.voices = {}
            for persona, name in (("jarvis", "en_GB-alan-medium"), ("friday", "en_US-amy-medium")):
                try:
                    download_voice(name)
                    self.voices[persona] = PiperVoice.load(voice_path(name))
                except Exception:
                    if persona == "jarvis":
                        raise

    def speak(self, text, persona, speed, pitch):
        shift = 2 ** (pitch / 12)
        for chunk in self.voices.get(persona, self.voices["jarvis"]).synthesize(TAGS.sub(" ", text)):
            audio = stretch(np.frombuffer(chunk.audio_int16_bytes, np.int16), speed / shift, chunk.sample_rate)
            yield audio.astype(np.int16), int(chunk.sample_rate * shift)


NEEDS_GB = {"qwen": 6.5, "maya": 6}


def free_memory() -> float:
    """What Windows can still promise, page file included. Running this out crashes other programs, not just this one."""
    status = (ctypes.c_uint64 * 8)(64)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(status)
    return status[4] / 2**30


class Worker:
    """Qwen3-TTS or Maya1 in their own process and environment: their libraries clash with ours."""

    def __init__(self, engine: str):
        if not WORKER.exists() or not (DATA / "voices" / engine / "model.safetensors.index.json").exists():
            raise RuntimeError(f"{engine} is not installed (run setup, voice step)")
        if (free := free_memory()) < NEEDS_GB[engine]:
            raise RuntimeError(f"{engine} needs {NEEDS_GB[engine]} GB of free memory and there is {free:.1f}")
        self.lock, log = threading.Lock(), open(DATA / "voice_worker.log", "wb")
        self.proc = subprocess.Popen([str(WORKER), "-u", str(ROOT / "jarvis" / "voice_worker.py"), engine], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
        full_speed(int(self.proc._handle))
        hello = json.loads(self.proc.stdout.readline() or b"{}")
        if not hello.get("ready"):
            raise RuntimeError(hello.get("error", f"{engine} did not start, see data/voice_worker.log"))
        self.engine = engine

    def speak(self, text, persona, speed, pitch):
        shift = 2 ** (pitch / 12)
        if self.engine != "maya":
            text = TAGS.sub(" ", text)
        with self.lock:  # always read to the end, or the next request would get this one's audio
            self.proc.stdin.write(json.dumps({"text": text, "design": PERSONAS[persona]["design"], "persona": persona}).encode() + b"\n")
            self.proc.stdin.flush()
            while True:
                head = json.loads(self.proc.stdout.readline() or b'{"error": "the voice process stopped"}')
                if "error" in head:
                    raise RuntimeError(head["error"])
                if not head["bytes"]:
                    return
                raw = np.frombuffer(self.proc.stdout.read(head["bytes"]), np.int16)
                yield stretch(raw, speed / shift, head["rate"]).astype(np.int16), int(head["rate"] * shift)

    def close(self):
        self.proc.kill()


MAKERS = {"qwen": lambda: Worker("qwen"), "maya": lambda: Worker("maya"), "kokoro": Kokoro, "piper": Piper}


TOO_SLOW = 3000  # ms of silence before a sentence that nobody should have to sit through, whatever voice was picked


class Mouth:
    """Picks the best voice that is quick enough, and drops to the next one if it fails or lags."""

    def __init__(self, cfg, report=lambda event: None, makers=None):
        self.cfg, self.report, self.makers = cfg, report, makers or MAKERS
        self.engine, self.name = None, ""
        self.failed: set[str] = set()
        self.slow = 0
        self.cache: dict[tuple, list] = {}
        self.first_ms = 0
        self.lock = threading.RLock()

    def order(self) -> list[str]:
        v = self.cfg["voice"]
        wanted = "maya" if v["expressive"] else v["engine"]
        names = [n for n in ORDER.get(wanted, ORDER["auto"]) if n not in self.failed]
        if wanted == "auto":  # known from the last measurement on this PC to be too slow
            names = [n for n in names if n in ("kokoro", "piper")
                     or 0 < bench_results().get(n, {}).get("first_ms", 0) <= v["latency_target_ms"]]
        elif wanted in ("qwen", "maya"):
            names = [n for n in names if bench_results().get(n, {}).get("first_ms", 0) <= TOO_SLOW]
        return names or ["piper"]

    def load(self) -> str:
        with self.lock:
            for name in self.order():
                if name == self.name:
                    return name
                try:
                    engine = self.makers[name]()
                    list(engine.speak("Ready.", self.cfg["persona"]["active"], 1.0, 0))  # first run compiles; do it now
                except Exception as e:
                    self.failed.add(name)
                    self.report({"engine": name, "ok": False, "detail": f"{type(e).__name__}: {e}"[:200]})
                    continue
                if hasattr(self.engine, "close"):
                    self.engine.close()
                self.engine, self.name, self.slow = engine, name, 0
                self.report({"engine": name, "ok": True, "detail": ""})
                return name
        raise RuntimeError("no voice could be loaded")

    def warm_one(self) -> bool:
        """Keep the short acknowledgements ready, so they play the instant they are needed. One per call, in quiet moments:
        a new pitch, speed or persona makes the old ones useless. True while there may be more to do."""
        with self.lock:
            text = next((t for t in [*ACKS["act"], *ACKS["look"], *BACKCHANNELS] if self._key(t) not in self.cache), None)
            if not self.name or text is None:
                return False
            try:
                self.cache[self._key(text)] = list(self._speak(text))
            except Exception:  # said the ordinary way when needed, which also reports what is wrong
                self.cache[self._key(text)] = []
            return True

    def wake(self, on: bool = True) -> None:
        if hasattr(self.engine, "wake"):
            self.engine.wake(on)

    def _key(self, text):
        v = self.cfg["voice"]
        return self.name, self.cfg["persona"]["active"], v["speed"], v["pitch"], text

    def _speak(self, text):
        v = self.cfg["voice"]
        return self.engine.speak(text, self.cfg["persona"]["active"], v["speed"], v["pitch"])

    def synthesize(self, text: str):
        """Yields (int16 samples, sample rate), a sentence at a time."""
        text = speech(text)
        for piece in pieces(text):
            if not re.search(r"\w", piece):
                continue
            with self.lock:
                self.load()
                if ready := self.cache.get(self._key(piece)):
                    yield from ready
                    continue
                started, first, spoken = time.perf_counter(), 0, False
                try:
                    for samples, rate in self._speak(piece):
                        first = first or max(1, int((time.perf_counter() - started) * 1000))
                        spoken = True
                        yield samples, rate
                except Exception as e:
                    self.failed.add(self.name)
                    self.report({"engine": self.name, "ok": False, "detail": f"{type(e).__name__}: {e}"[:200]})
                    self.name = ""
                    if not spoken:  # say it with the next voice instead
                        self.load()
                        yield from self._speak(piece)
                    continue
                self.first_ms = first
                self._judge(first)

    def _judge(self, first_ms: int) -> None:
        """Two slow starts in a row and the next, faster voice takes over. A voice picked by hand gets more patience."""
        v = self.cfg["voice"]
        if self.name == "piper":
            return
        self.slow = self.slow + 1 if first_ms > (v["latency_target_ms"] * 1.5 if v["engine"] == "auto" and not v["expressive"] else TOO_SLOW) else 0
        if self.slow >= 2 and self.name != "kokoro":
            save_bench(self.name, first_ms)
            self.failed.add(self.name)
            self.load()

    def close(self):
        if hasattr(self.engine, "close"):
            self.engine.close()


def benchmark(engine: str, rounds: int = 3) -> dict:
    """First-audio time for a typical short sentence, measured on this PC."""
    voice = MAKERS[engine]()
    try:
        list(voice.speak("Ready when you are.", "jarvis", 1.0, 0))
        times, ratio = [], 0
        waits = hasattr(voice, "wake")
        for line in ["Good evening, Sir. All systems are up and running.", "Right, opening that now.",
                     "You have two meetings tomorrow, and the first is at half past nine."][:rounds]:
            if waits:  # as in use: it wakes up while the reply is being thought out
                voice.wake()
                time.sleep(1.5)
            start, first, seconds = time.perf_counter(), 0, 0
            for samples, rate in voice.speak(pieces(line)[0], "jarvis", 1.0, 0):
                first = first or (time.perf_counter() - start) * 1000
                seconds += len(samples) / rate
            times.append(first)
            ratio = max(ratio, (time.perf_counter() - start) / max(seconds, 0.1))
        result = {"first_ms": int(sorted(times)[len(times) // 2]), "slowest_ms": int(max(times)), "realtime": round(ratio, 2)}
        save_bench(engine, result["first_ms"])
        return result
    finally:
        if hasattr(voice, "close"):
            voice.close()
