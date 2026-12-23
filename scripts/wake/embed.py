import sys, time, glob; sys.path.insert(0, r"D:\\Jarvis")
import numpy as np
from jarvis.speech import add_cuda_dlls
add_cuda_dlls()
import onnxruntime as ort; ort.set_default_logger_severity(3)
from openwakeword.utils import AudioFeatures
F = AudioFeatures(inference_framework="onnx", device="gpu"); T0 = time.time(); X, meta, test = [], [], []
def embed(x): return np.asarray(F._get_embeddings(x), np.float32)
for i in range(6):
    d = np.load(f"mix{i}.npz", allow_pickle=True)
    X += [embed(s) for s in d["S"] if s is not None]; meta += [m for m in d["meta"] if m is not None]
    test += [(r[0], 0, embed(r[1]), embed(r[2])) for r in d["test"] if r is not None]
real = [a for i in range(4) for a in np.load(f"real{i}.npz", allow_pickle=True)["a"] if a is not None]
for i in range(0, len(real), 8): X.append(embed(np.concatenate(real[i:i + 8]))); meta.append((False, []))
A = lambda r: np.array(r + [None], object)
np.savez("features.npz", X=A(X), meta=A(meta), test=A(test)); print("embedded", len(X), "streams, test voices", len(test), round(time.time() - T0), "s")
