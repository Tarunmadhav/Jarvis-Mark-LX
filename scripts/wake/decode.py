import sys, glob, numpy as np
from faster_whisper.audio import decode_audio
i, n = int(sys.argv[1]), int(sys.argv[2]); files = sorted(glob.glob("libri/**/*.flac", recursive=True))[i::n]
np.savez(f"real{i}.npz", a=np.array([(decode_audio(f) * 32767).astype(np.int16) for f in files] + [None], object)); print(i, len(files))
