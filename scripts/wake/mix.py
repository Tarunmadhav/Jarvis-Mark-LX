import sys, time, random; import numpy as np, pywebrtc_audio as pw
from scipy.signal import fftconvolve
me, of = int(sys.argv[1]), int(sys.argv[2]); T0 = time.time(); SR = 16000; rng = np.random.default_rng(100 + me); random.seed(100 + me)
own = dict(np.load("own.npz"))
clips = {n: [np.asarray(c, np.float32) for i in range(3) for c in np.load(f"clips{i}.npz", allow_pickle=True)[n]] for n in ("pos", "near", "talk")}
real = [np.asarray(a, np.float32) for i in range(4) for a in np.load(f"real{i}.npz", allow_pickle=True)["a"] if a is not None]
def room(x, wet):
    n = int(rng.uniform(0.05, 0.25) * SR); r = rng.standard_normal(n) * np.exp(-np.arange(n) / (n / 5)) * wet; r[0] = 1
    return fftconvolve(x, r)[:len(x)]
def level(x, rms): return x * (rms / (np.sqrt((x ** 2).mean()) + 1e-6))
def noise(n, rms):
    w = rng.standard_normal(n + 64)
    if rng.random() < 0.6: w = np.convolve(w, np.ones(12) / 12, "same")  # fan-like
    if rng.random() < 0.3: w += 0.5 * np.sin(np.arange(n + 64) * 2 * np.pi * rng.uniform(80, 900) / SR)
    return level(w[:n], rms)
def cancel(near, far):
    e = pw.EchoCanceller(); near, far = near.clip(-32768, 32767).astype(np.int16), far.clip(-32768, 32767).astype(np.int16)
    return np.asarray(e.process(near, far)).astype(np.float32)
def stream(pool_pos, echo, seconds=30):
    n = seconds * SR; x = np.zeros(n); ends = []; at = int(2.2 * SR)
    while at < n - 2 * SR:
        r = rng.random(); gain = rng.uniform(400, 3000)
        if r < 0.5 and pool_pos: c = pool_pos.pop(); hit = True
        elif r < 0.72: c = random.choice(clips["near"]); hit = False
        elif r < 0.8: c = random.choice(clips["talk"]); hit = False
        elif r < 0.86: c = random.choice(clips["pos"]); c = c[:int(len(c) * rng.uniform(0.35, 0.55))]; hit = False  # 'Jar...' cut short
        else: u = random.choice(real); s = rng.integers(0, max(1, len(u) - 3 * SR)); c = u[s:s + 3 * SR]; hit = False
        c = level(room(c, rng.uniform(0, 0.25)), gain); c = c[:n - at]
        x[at:at + len(c)] += c
        if hit: ends.append((at + len(c)) / SR)
        at += len(c) + int(rng.uniform(0.05, 1.2) * SR)
    x += noise(n, rng.uniform(5, 220))
    if echo:
        v = own[random.choice(list(own))]; far = np.roll(np.tile(v, n // len(v) + 1), rng.integers(0, len(v)))[:n]
        d = int(rng.uniform(0.03, 0.18) * SR); e = np.concatenate([np.zeros(d), room(far, rng.uniform(0.05, 0.25))])[:n]
        x = cancel(x + np.tanh(e * rng.uniform(0.1, 0.8) / 16000) * 16000, far)
    return x.clip(-32768, 32767).astype(np.int16), ends

S, meta = [], []; clips_mine = clips["pos"][me::of]
for echo in (False, True):
    pool = list(clips_mine); random.shuffle(pool)
    while pool and time.time() - T0 < 110: x, ends = stream(pool, echo); S.append(x); meta.append((echo, ends))
test = []
for v, w in list(np.load("unseen.npz").items())[me::of]:
    q = np.zeros(int(4.5 * SR)); q[2 * SR + 8000:2 * SR + 8000 + len(w)] = level(w, 1500)
    f = np.tile(own["jarvis"], 2)[int(rng.integers(0, 60000)):][:len(q) + 3 * SR]; e = np.concatenate([np.zeros(1500), room(f, 0.15)])[:len(f)] * 0.35
    far = np.concatenate([np.zeros(3 * SR), q]); far = far + e + noise(len(far), 30)
    test.append((v, (q + noise(len(q), 30)).astype(np.int16), cancel(far, f)[3 * SR:].astype(np.int16)))
np.savez(f"mix{me}.npz", S=np.array(S + [None], object), meta=np.array(meta + [None], object), test=np.array(test + [None], object))
print(me, len(S), "streams", sum(len(m[1]) for m in meta), "positives", round(time.time() - T0), "s", "left", len(pool))
