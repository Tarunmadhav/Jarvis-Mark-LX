"""Synthetic clips: many speakers saying 'Jarvis' and things that sound like it."""
import random, sys, time
import numpy as np, onnxruntime as ort
from scipy.signal import resample_poly
from piper_tts import PiperVoice, SynthesisConfig
shard, shards, seconds = int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])
real = ort.InferenceSession
def limited(path, sess_options=None, **kw):
    o = ort.SessionOptions(); o.intra_op_num_threads = 2; return real(path, o, **kw)
ort.InferenceSession = limited
voice = PiperVoice.load("voice.onnx")
rng = random.Random(shard)
POS = ["Jarvis.", "Jarvis!", "Jarvis?", "Jarvis", "Jaarvis.", "Jarwis.", "Hey Jarvis.", "Okay Jarvis."]
NEAR = ["Travis.", "service.", "harvest.", "nervous.", "carve this.", "Java is.", "jealous.", "largest.", "charger.", "archives.", "Davis.",
        "obvious.", "jars.", "harness.", "Marvel.", "Elvis.", "George is.", "starve us.", "John is.", "jar.", "Jaipur.", "drive is.", "jasmine.",
        "chances.", "giant.", "charming.", "Paris.", "novice.", "surface.", "justice.", "Jordan is."]
TALK = ["You have to put your hands in the air.", "I will call you back in ten minutes, okay?", "What time is the meeting tomorrow morning?",
        "The weather looks fine, so we should go outside.", "Can you pass me the charger, please?", "He was watching the match until late at night.",
        "Yes, I think that is a very good idea.", "Open the window and close the door.", "We are building a new project this week.",
        "The processor is at twelve percent and memory is almost full.", "Turn the volume down a little bit.", "My brother is coming home from college."]
pos, near, talk, t0, n = [], [], [], time.time(), 0
speakers = [s for s in range(904) if s % shards == shard]; rng.shuffle(speakers)
def make(text, s):
    cfg = SynthesisConfig(speaker_id=s, length_scale=rng.uniform(0.75, 1.3), noise_scale=rng.uniform(0.5, 0.9), noise_w_scale=rng.uniform(0.6, 1.0))
    a = np.concatenate([c.audio_int16_array for c in voice.synthesize(text, cfg)])
    a = resample_poly(a.astype(np.float32), 320, 441).clip(-32768, 32767)
    loud = np.flatnonzero(np.abs(a) > 0.04 * np.abs(a).max())
    return a[loud[0]:loud[-1] + 1].astype(np.int16)
while time.time() - t0 < seconds:
    s = speakers[n % len(speakers)]; n += 1
    pos += [make(rng.choice(POS), s), make(rng.choice(POS[:4]), s)]; near.append(make(rng.choice(NEAR), s))
    if n % 3 == 0: talk.append(make(rng.choice(TALK), s))
np.savez(f"clips{shard}.npz", pos=np.array(pos, object), near=np.array(near, object), talk=np.array(talk, object))
print(shard, len(pos), len(near), len(talk), "clips in", round(time.time() - t0), "s")
