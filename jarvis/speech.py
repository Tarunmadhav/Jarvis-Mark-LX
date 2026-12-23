"""Hearing and the loudspeaker: wake word, voice activity, echo removal, speech-to-text, playback."""
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from .config import IMPORT_LOCK, ROOT, get_secret
from .plain import LANGUAGES

RATE, FRAME = 16000, 1280  # 80 ms, the frame openWakeWord expects
WAKE_FRAMES = 10


def add_cuda_dlls() -> None:
    """Make the pip-installed CUDA libraries visible to CTranslate2 and ONNX Runtime."""
    for folder in Path(sys.prefix, "Lib", "site-packages", "nvidia").glob("*/bin"):
        if str(folder) not in os.environ["PATH"]:
            os.add_dll_directory(str(folder))
            os.environ["PATH"] = str(folder) + os.pathsep + os.environ["PATH"]


class WakeHead:
    """Our own small network over openWakeWord's speech features. It hears a bare "Jarvis", not only "Hey Jarvis".
    Trained on synthetic voices and openly licensed speech: see scripts/wake/."""

    def __init__(self, path=ROOT / "jarvis" / "assets" / "jarvis_wake.npz"):
        self.p = {k: v.astype(np.float32) for k, v in np.load(path).items()}

    def __call__(self, features: np.ndarray) -> float:
        p = self.p
        x = ((features[-WAKE_FRAMES:] - p["mu"]) / p["sd"]).reshape(-1)
        x = p["w0"] @ x + p["b0"]
        x = (x - x.mean()) / np.sqrt(x.var() + 1e-5) * p["lw"] + p["lb"]
        x = np.maximum(p["w1"] @ np.maximum(x, 0) + p["b1"], 0)
        return float(1 / (1 + np.exp(-(p["w2"] @ x + p["b2"])[0])))


class SpeechDetector:
    """Is someone talking? Silero v6, which comes with faster-whisper, fed as a live stream in the 32 ms steps it was made for."""

    def __init__(self):
        import faster_whisper
        import onnxruntime as ort
        ort.set_default_logger_severity(3)  # errors only: it warns at every sentence
        options = ort.SessionOptions()
        options.inter_op_num_threads = options.intra_op_num_threads = 1
        self.net = ort.InferenceSession(str(Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"), options, providers=["CPUExecutionProvider"])
        self.h = self.c = np.zeros((1, 1, 128), np.float32)
        self.wait = np.zeros(64, np.float32)  # the last 64 samples go in again as context

    def __call__(self, frame: np.ndarray) -> float:
        """The highest chance of speech in this frame."""
        self.wait, best = np.concatenate([self.wait, frame.astype(np.float32) / 32768]), 0.0
        while len(self.wait) >= 576:
            out, self.h, self.c = self.net.run(None, {"input": self.wait[None, :576], "h": self.h, "c": self.c})
            self.wait, best = self.wait[512:], max(best, float(np.ravel(out)[0]))
        return best


ABROAD = {"cuda": "large-v3-turbo", "cpu": "small"}  # the models that know more than English


class Ears:
    """Echo removal, wake word score, voice activity and transcription for 16 kHz int16 frames."""

    def __init__(self, cfg, report=lambda msg: None):
        self.cfg, self.report = cfg["voice"], report
        self._stt = self._vad = self._features = self._head = self._aec = self._porcupine = None
        self.device = ""
        self.confidence = 0.0
        self._pending = np.empty(0, np.int16)

    def load(self):
        with IMPORT_LOCK:
            self._load()

    def _load(self):
        add_cuda_dlls()
        import openwakeword.utils
        import pywebrtc_audio
        openwakeword.utils.download_models(model_names=["none"])  # only the shared feature models
        self._vad = SpeechDetector()
        self._features = openwakeword.utils.AudioFeatures(inference_framework="onnx")
        self._head = WakeHead()
        self._aec = pywebrtc_audio.EchoCanceller()
        if self.cfg["wake_engine"] == "porcupine":
            try:
                import pvporcupine
                self._porcupine = pvporcupine.create(access_key=get_secret("PICOVOICE_ACCESS_KEY"), keywords=["jarvis"])
            except Exception as e:
                self.report(f"Porcupine unavailable, using the built-in wake word: {e}")
        self._load_stt()

    def _load_stt(self):
        from faster_whisper import WhisperModel
        want = self.cfg["stt_device"]  # also when memory is short: on the processor it takes 2.5 GB instead of 1.7, and 3 s a sentence instead of 0.3
        tries = [("cuda", "int8_float16"), ("cpu", "int8")]
        for device, compute in [t for t in tries if want in ("auto", t[0])] or tries[1:]:
            try:
                for local in (True, False):  # cached copy first so this works offline
                    try:
                        model = WhisperModel(self.cfg["stt_model"] if self.cfg["language"] == "en" else ABROAD[device], device=device, compute_type=compute,
                                             local_files_only=local)
                        break
                    except Exception:
                        if not local:
                            raise
                list(model.transcribe(np.zeros(RATE, np.float32), language="en")[0])  # CUDA fails here, not above
                self._stt, self.device = model, device
                return
            except Exception as e:
                self.report(f"Speech recognition on {device} failed: {e}")
        raise RuntimeError("speech recognition could not start")

    def relearn(self):
        """Another language: another model. The old one listens until the new one is there."""
        with IMPORT_LOCK:
            self._load_stt()

    def write_down(self, path):
        """The words of a recording: (parts, info). Works with the microphone off too."""
        if not self._stt:
            with IMPORT_LOCK:
                add_cuda_dlls()
                self._load_stt()
        return self._stt.transcribe(path if hasattr(path, "read") else str(path), vad_filter=True, beam_size=1, condition_on_previous_text=False)

    def clean(self, frame: np.ndarray, far: np.ndarray) -> np.ndarray:
        """Take what the speakers are playing (far) out of what the microphone heard."""
        return np.asarray(self._aec.process(frame, far)).astype(np.int16)

    def transcribe(self, audio: np.ndarray) -> str:
        """`confidence` holds the average certainty of the last result, 0 to 1."""
        sound, own = audio.astype(np.float32) / 32768, self.cfg["language"]

        def hear(language):
            return self._stt.transcribe(sound, language=language, beam_size=1, vad_filter=True, initial_prompt=LANGUAGES[language or own].get("prompt", "Jarvis, open Notepad."),
                                        condition_on_previous_text=False, without_timestamps=True,
                                        temperature=[0.0, 0.4] if own == "en" else 0.0)  # more tries took up to 3 s more and were no better, in quiet and in noise
        segments, info = hear("en" if own == "en" or not self._stt.model.is_multilingual else None)
        if info.language not in ("en", own):  # it took Hindi for Urdu, or guessed something further away
            chance = dict(info.all_language_probs or [])
            segments, info = hear("en" if chance.get("en", 0) > 0.5 else own)
        kept = [s for s in segments if s.no_speech_prob < 0.7]
        self.confidence = float(np.exp(np.mean([s.avg_logprob for s in kept]))) if kept else 0.0
        return " ".join(s.text.strip() for s in kept).strip()

    def speech(self, frame: np.ndarray) -> float:
        return self._vad(frame)

    def wake_score(self, frame: np.ndarray) -> float:
        self._features(frame)
        if self._porcupine:
            self._pending = np.concatenate([self._pending, frame])
            hit, n = 0.0, self._porcupine.frame_length
            while len(self._pending) >= n:
                if self._porcupine.process(self._pending[:n]) >= 0:
                    hit = 1.0
                self._pending = self._pending[n:]
            return hit
        return self._head(self._features.feature_buffer[-WAKE_FRAMES:])


class Speaker:
    """One always-open output stream: starts at once, stops at once, and remembers what it played
    so the echo canceller can subtract it from the microphone."""
    RATE, BLOCK = 24000, 480  # 20 ms

    def __init__(self, device=None, on_first=lambda: None):
        self.on_first = on_first
        self.lock = threading.Lock()
        self.clips: deque = deque()
        self.at = 0
        self.held = False
        self.level = 0.0
        self.played: deque = deque(maxlen=60)  # 16 kHz copies of the last blocks, 1.2 s
        self._fresh = True
        self.stream = None
        if device is not False:  # False: silent, for tests
            import sounddevice as sd
            self.stream = sd.OutputStream(samplerate=self.RATE, channels=1, dtype="int16", blocksize=self.BLOCK,
                                          latency="low", device=device or None, callback=self._fill)
            self.stream.start()

    def _fill(self, out, frames, *_):
        block = self.next_block(frames)
        out[:, 0] = block

    def next_block(self, frames: int = BLOCK) -> np.ndarray:
        block, n, first = np.zeros(frames, np.int16), 0, False
        with self.lock:
            while n < frames and self.clips and not self.held:
                clip = self.clips[0]
                part = clip[self.at:self.at + frames - n]
                block[n:n + len(part)] = part
                n += len(part)
                self.at += len(part)
                if self.at >= len(clip):
                    self.clips.popleft()
                    self.at = 0
            if n and self._fresh:
                self._fresh, first = False, True
            x = block.astype(np.float32)
            self.level = float(np.sqrt(np.mean(x * x))) / 32768 if n else 0.0
            # 24 kHz to 16 kHz: every 3 samples become 2
            y = x[: len(x) // 3 * 3].reshape(-1, 3)
            self.played.append(np.stack([y[:, 0], (y[:, 1] + y[:, 2]) / 2], 1).reshape(-1).astype(np.int16))
        if first:
            self.on_first()
        return block

    def reference(self, samples: int) -> np.ndarray:
        """The next `samples` of what was played, for the echo canceller. Silence if the output lags."""
        got = []
        with self.lock:
            while len(self.played) * (self.BLOCK * 2 // 3) > samples * 4:  # fell behind: skip ahead
                self.played.popleft()
            while self.played and sum(map(len, got)) < samples:
                got.append(self.played.popleft())
        x = np.concatenate(got) if got else np.empty(0, np.int16)
        return np.pad(x, (0, max(0, samples - len(x))))[:samples]

    def write(self, samples: np.ndarray, rate: int) -> None:
        if rate != self.RATE:
            from fractions import Fraction

            from scipy.signal import resample_poly
            ratio = Fraction(self.RATE, rate).limit_denominator(100)  # a pitch setting makes odd rates; the exact ratio took a quarter of a second
            samples = resample_poly(samples.astype(np.float32), ratio.numerator, ratio.denominator).clip(-32768, 32767).astype(np.int16)
        with self.lock:
            self.clips.append(samples)

    def buffered(self) -> float:
        with self.lock:
            return (sum(map(len, self.clips)) - self.at) / self.RATE

    def hold(self, on: bool) -> None:
        self.held = on

    def clear(self) -> None:
        with self.lock:
            self.clips.clear()
            self.at = 0
            self.held = False
            self._fresh = True

    def fresh(self) -> None:
        """What comes next is a new remark, so report its first sound again."""
        with self.lock:
            self._fresh = True

    def chime(self, *notes: float, volume: float = 0.05) -> None:
        """A soft cue: hearing you, done listening, needs a yes."""
        t = np.arange(int(self.RATE * 0.09)) / self.RATE
        tone = np.concatenate([np.sin(2 * np.pi * f * t) * np.sin(np.pi * t / t[-1]) ** 2 for f in notes])
        with self.lock:
            self.clips.appendleft((tone * volume * 32767).astype(np.int16)) if not self.at else self.clips.append(
                (tone * volume * 32767).astype(np.int16))

    def close(self):
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None


def now_ms() -> int:
    return int(time.perf_counter() * 1000)
