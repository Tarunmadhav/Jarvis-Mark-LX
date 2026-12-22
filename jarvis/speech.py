"""The three local models: wake word, speech-to-text (faster-whisper), text-to-speech (Piper)."""
import os
import sys
from collections import deque
from pathlib import Path

import numpy as np

from .config import IMPORT_LOCK, get_secret
from .plain import speech
from .models import download_voice, voice_path

RATE, FRAME = 16000, 1280  # 80 ms, the frame openWakeWord expects
PRETRAINED = {"jarvis", "hey jarvis"}


def add_cuda_dlls() -> None:
    """Make the pip-installed CUDA libraries visible to CTranslate2."""
    for folder in Path(sys.prefix, "Lib", "site-packages", "nvidia").glob("*/bin"):
        os.add_dll_directory(str(folder))
        os.environ["PATH"] = str(folder) + os.pathsep + os.environ["PATH"]


class Ears:
    """Wake word score, voice activity and transcription for 16 kHz int16 frames."""

    def __init__(self, cfg, report=lambda msg: None):
        self.cfg, self.report = cfg["voice"], report
        self._stt = self._vad = self._wake = self._porcupine = None
        self.device = ""
        self._pending = np.empty(0, np.int16)

    def load(self):
        with IMPORT_LOCK:
            self._load()

    def _load(self):
        from openwakeword.model import Model
        from openwakeword.vad import VAD
        self._vad = VAD()
        self._wake = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        if self.cfg["wake_engine"] == "porcupine":
            try:
                import pvporcupine
                self._porcupine = pvporcupine.create(access_key=get_secret("PICOVOICE_ACCESS_KEY"), keywords=["jarvis"])
            except Exception as e:
                self.report(f"Porcupine unavailable, using openWakeWord: {e}")
        self._load_stt()

    def _load_stt(self):
        add_cuda_dlls()
        from faster_whisper import WhisperModel
        want = self.cfg["stt_device"]
        tries = [("cuda", "int8_float16"), ("cpu", "int8")]
        for device, compute in [t for t in tries if want in ("auto", t[0])] or tries[1:]:
            try:
                for local in (True, False):  # cached copy first so this works offline
                    try:
                        model = WhisperModel(self.cfg["stt_model"], device=device, compute_type=compute,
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

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self._stt.transcribe(audio.astype(np.float32) / 32768, language="en", beam_size=3,
                                           vad_filter=True, initial_prompt="Jarvis, open Notepad.",
                                           condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.7).strip()

    def speech(self, frame: np.ndarray) -> float:
        return float(self._vad.predict(frame))

    def wake_score(self, frame: np.ndarray) -> float:
        if self._porcupine:
            self._pending = np.concatenate([self._pending, frame])
            hit, n = 0.0, self._porcupine.frame_length
            while len(self._pending) >= n:
                if self._porcupine.process(self._pending[:n]) >= 0:
                    hit = 1.0
                self._pending = self._pending[n:]
            return hit
        return float(self._wake.predict(frame)["hey_jarvis"])

    def reset(self):
        self._wake.reset()


class Mouth:
    """Piper synthesis. Voices are switched by name; missing ones are downloaded once."""

    def __init__(self, cfg):
        self.cfg = cfg["voice"]
        self._voice, self._name = None, ""

    def synthesize(self, text: str):
        text = speech(text)
        """Yields (int16 samples, sample rate) a sentence at a time."""
        name = self.cfg["tts_voice"]
        if name != self._name:
            with IMPORT_LOCK:
                download_voice(name)
                from piper_tts import PiperVoice
                self._voice, self._name = PiperVoice.load(voice_path(name)), name
        for chunk in self._voice.synthesize(text):
            yield np.frombuffer(chunk.audio_int16_bytes, np.int16), chunk.sample_rate
