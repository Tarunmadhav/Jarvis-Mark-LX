"""Build long audio streams with known 'Jarvis' times, plain and through the echo canceller, then embed them."""
import sys, time, glob, random; sys.path.insert(0, r"D:\Jarvis")
import numpy as np
from faster_whisper.audio import decode_audio
from scipy.signal import fftconvolve, resample_poly
from jarvis.speech import add_cuda_dlls
add_cuda_dlls()
import onnxruntime as ort; ort.set_default_logger_severity(3)
from kokoro_onnx import Kokoro
from openwakeword.utils import AudioFeatures
from jarvis.persona import PERSONAS
T0 = time.time(); rng = np.random.default_rng(7); random.seed(7); SR = 16000
V = r"D:\Jarvis\data\voices"
o = ort.SessionOptions(); o.log_severity_level = 3
k = Kokoro.from_session(ort.InferenceSession(V + r"\kokoro-v1.0.onnx", o, providers=[("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC"}), "CPUExecutionProvider"]), V + r"\voices-v1.0.bin")
def koko(t, v, speed=1.0):
    w, _ = k.create(t, voice=v, speed=speed, lang="en-gb"); w = resample_poly(w, 2, 3); return (w / np.abs(w).max() * 9000).astype(np.float32)
LINES = ["I've checked your calendar, and you have two meetings tomorrow. The first one starts at half past nine.", "Your C drive is almost full, Sir. Want me to find the big files?",
         "Right, I've opened that for you. It looks like the weather will hold until the evening.", "The processor is at twelve percent and memory is almost full, so closing a few programs would help.",
         "That was a long one. In short, the build passed, two tests were skipped, and nothing needs your attention.", "I couldn't reach the internet just then, but everything on the PC still works."]
own = {p: np.concatenate([np.concatenate([koko(l, sum(k.get_voice_style(v) * w for v, w in PERSONAS[p]["kokoro"].items())), np.zeros(4000)]) for l in LINES]) for p in PERSONAS}
np.savez("own.npz", **own)
np.savez("unseen.npz", **{v: koko("Jarvis.", v, float(rng.uniform(0.85, 1.15))) for v in k.get_voices()}); print("voices", round(time.time() - T0), "s")
