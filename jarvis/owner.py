"""Whose voice is that? A small model (3D-Speaker CAM++, runs here) turns speech into numbers; close numbers are the same person."""
import threading

import numpy as np

from .bus import ActionError

RATE = 16000


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v)


def voiced(audio: np.ndarray) -> np.ndarray:
    """Without the pauses, which only blur the picture."""
    frames = audio[:len(audio) // 1280 * 1280].reshape(-1, 1280)
    loud = np.sqrt((frames.astype(np.float32) ** 2).mean(1))
    return frames[loud > 0.15 * np.percentile(loud, 95)].ravel() if len(frames) else audio[:0]


class Voiceprint:
    def __init__(self):
        self._model, self._lock = None, threading.Lock()

    def load(self) -> None:
        with self._lock:
            if not self._model:
                import onnxruntime as ort
                from .models import fetch
                options = ort.SessionOptions()
                options.intra_op_num_threads = 2
                self._model = ort.InferenceSession(str(fetch("models/campplus_voxceleb.onnx")), options, providers=["CPUExecutionProvider"])

    def learn(self, audio: np.ndarray) -> np.ndarray:
        """The print of one person, from 12 seconds or more of them talking."""
        size = 3 * RATE
        parts = np.stack([self.of(audio[i:i + size]) for i in range(0, len(audio) - size + 1, size)])
        for i, part in enumerate(parts):
            if part @ unit(np.delete(parts, i, 0).mean(0)) < 0.4:
                raise ActionError("that sounded like more than one voice, or there was too much noise. Try again when it's quieter")
        return unit(parts.mean(0))

    def same(self, owner: np.ndarray, audio: np.ndarray) -> bool:
        """Measured with 17 people in a noisy room: from 1.2 s of speech on, 4% of their own words are missed and under 1% of a stranger's pass.
        Half a second ("yes") is hard: a quarter is missed, and 3% pass."""
        audio = voiced(audio)
        if len(audio) < 0.3 * RATE:
            return False
        return float(self.of(audio) @ owner) >= (0.35 if len(audio) > RATE else 0.25)

    def of(self, audio: np.ndarray) -> np.ndarray:
        """16 kHz int16 speech -> a vector of length one."""
        import kaldi_native_fbank as knf
        self.load()
        options = knf.FbankOptions()
        options.frame_opts.dither, options.frame_opts.samp_freq, options.mel_opts.num_bins = 0, RATE, 80
        bank = knf.OnlineFbank(options)
        bank.accept_waveform(RATE, (audio.astype(np.float32) / 32768).tolist())
        bank.input_finished()
        x = np.stack([bank.get_frame(i) for i in range(bank.num_frames_ready)]).astype(np.float32)
        out = self._model.run(None, {"x": (x - x.mean(0))[None]})[0][0]
        return unit(out)
