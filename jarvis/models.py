"""Fetch the local speech and embedding models once; afterwards JARVIS needs no network for them."""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys

from .config import DATA, ROOT, Config, trusted

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
MINILM = "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/"
FILES = {  # name: (address, sha256)
    "voices/kokoro-v1.0.onnx": (KOKORO + "kokoro-v1.0.onnx", "7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5"),
    "models/face_detection_yunet_2023mar.onnx": (ZOO + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
                                                 "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "models/face_recognition_sface_2021dec.onnx": (ZOO + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
                                                   "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
    "models/hand_landmarker.task": ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
                                    "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"),
    "models/campplus_voxceleb.onnx": ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
                                       "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"),
    "models/minilm.onnx": (MINILM + "onnx/model.onnx", "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452"),
    "models/minilm.json": (MINILM + "tokenizer.json", "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037"),
    "voices/voices-v1.0.bin": (KOKORO + "voices-v1.0.bin", "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
}


def fetch(name: str):
    """Download once, check the fingerprint, and only then put the file in place."""
    import httpx
    url, digest = FILES[name]
    path = DATA / name
    if path.exists():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    part, seen = path.with_suffix(".part"), hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=60, verify=trusted()) as r, open(part, "wb") as f:
        r.raise_for_status()
        for chunk in r.iter_bytes(1 << 20):
            f.write(chunk)
            seen.update(chunk)
    if seen.hexdigest() != digest:
        part.unlink()
        raise RuntimeError(f"{name} did not match its fingerprint, so I threw it away")
    os.replace(part, path)
    return path


def kokoro_paths():
    return DATA / "voices" / "kokoro-v1.0.onnx", DATA / "voices" / "voices-v1.0.bin"


def download_kokoro() -> None:
    fetch("voices/kokoro-v1.0.onnx")
    fetch("voices/voices-v1.0.bin")


def voice_path(name: str):
    return DATA / "voices" / f"{name}.onnx"


def download_voice(name: str) -> None:
    if not voice_path(name).exists():
        from piper_tts.download_voices import download_voice as get
        (DATA / "voices").mkdir(parents=True, exist_ok=True)
        get(name, DATA / "voices")


BIG_VOICES = {"qwen": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", "maya": "maya-research/maya1"}


def split_weights(source: str, folder: str, limit: int = 400_000_000) -> None:
    """Cut a .safetensors file into small ones: Windows must be able to promise memory for each whole file while it loads."""
    index_path = os.path.join(folder, "model.safetensors.index.json")
    index = json.load(open(index_path, encoding="utf-8"))["weight_map"] if os.path.exists(index_path) else {}
    stem = os.path.basename(source).removesuffix(".safetensors")
    with open(source, "rb") as f:
        size = struct.unpack("<Q", f.read(8))[0]
        head = json.loads(f.read(size))
        head.pop("__metadata__", None)
        start, groups, used = 8 + size, [[]], 0
        for name, info in sorted(head.items(), key=lambda kv: kv[1]["data_offsets"][0]):
            length = info["data_offsets"][1] - info["data_offsets"][0]
            if used + length > limit and groups[-1]:
                groups.append([])
                used = 0
            groups[-1].append((name, info, length))
            used += length
        for i, group in enumerate(groups):
            part, at, header = f"{stem}-part{i:03d}.safetensors", 0, {"__metadata__": {"format": "pt"}}
            for name, info, length in group:
                header[name] = {**info, "data_offsets": [at, at + length]}
                index[name], at = part, at + length
            blob = json.dumps(header).encode()
            blob += b" " * (-len(blob) % 8)
            with open(os.path.join(folder, part), "wb") as out:
                out.write(struct.pack("<Q", len(blob)) + blob)
                for _, info, left in group:
                    f.seek(start + info["data_offsets"][0])
                    while left:
                        chunk = f.read(min(left, 1 << 24))
                        if not chunk:
                            raise RuntimeError(f"{source} is cut short")
                        out.write(chunk)
                        left -= len(chunk)
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump({"metadata": {}, "weight_map": index}, f)


def install_big_voice(engine: str, log=print) -> None:
    """Qwen3-TTS or Maya1, in an environment of its own. About 5 GB for the libraries and 4 to 7 GB for the model."""
    target, venv = DATA / "voices" / engine, ROOT / ".venv-voice"
    python = venv / "Scripts" / "python.exe"
    if (target / "model.safetensors.index.json").exists():
        return
    if shutil.disk_usage(ROOT).free < 20e9:
        raise RuntimeError("that voice needs about 20 gigabytes free on this drive")
    env = {**os.environ, "PIP_CACHE_DIR": str(ROOT / ".cache" / "pip"), "HF_HOME": str(DATA / "hf")}
    if not python.exists():
        log("  building the voice environment ...")
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        subprocess.run([str(python), "-m", "pip", "install", "torch", "torchaudio", "--index-url", "https://download.pytorch.org/whl/cu126"], check=True, env=env)
    subprocess.run([str(python), "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements-voice.txt")], check=True, env=env)
    log(f"  downloading {BIG_VOICES[engine]} ...")
    if engine == "maya":  # its sound decoder; fetched now so the voice also works offline
        subprocess.run([str(python), "-c", "from snac import SNAC; SNAC.from_pretrained('hubertsiuzdak/snac_24khz')"], check=True, env=env)
    raw = target.with_name(engine + "-download")
    subprocess.run([str(python), "-c", "import sys; from huggingface_hub import snapshot_download as d; d(sys.argv[1], local_dir=sys.argv[2], "
                    "allow_patterns=['*.json', '*.txt', '*.jinja', '*.md', '*.safetensors'])", BIG_VOICES[engine], str(raw)], check=True, env=env)
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    weights = []
    for folder, dirs, files in os.walk(raw):
        dirs[:] = [d for d in dirs if d != ".cache"]
        place = target / os.path.relpath(folder, raw)
        place.mkdir(exist_ok=True)
        for name in files:
            path = os.path.join(folder, name)
            if name.endswith(".safetensors") and os.path.getsize(path) > 1e9:
                weights.append(path)
            elif name != "model.safetensors.index.json":
                shutil.move(path, place / name)
    for path in weights:
        split_weights(path, str(target))
        os.unlink(path)
    shutil.rmtree(raw)


def download_all(cfg, log=print) -> list[str]:
    """Returns the list of things that failed, so the caller can say what is missing."""
    failed = []

    def step(label, fn):
        log(f"  downloading {label} ...")
        try:
            fn()
        except Exception as e:
            failed.append(f"{label}: {e}")
            log(f"  FAILED {label}: {e}")

    def wake():
        import openwakeword.utils
        openwakeword.utils.download_models(model_names=["none"])

    def whisper():
        from faster_whisper.utils import download_model
        download_model(cfg["voice"]["stt_model"])

    from .agents.lab import install_sandbox

    step("wake word and voice activity models", wake)
    step("voice Kokoro", download_kokoro)
    step("backup voice", lambda: download_voice("en_GB-alan-medium"))
    step(f"speech recognition {cfg['voice']['stt_model']}", whisper)
    step("sandbox for running code", install_sandbox)
    for name in FILES:
        if not name.startswith("voices/"):
            step(name.split("/")[-1], lambda name=name: fetch(name))
    return failed


if __name__ == "__main__":
    raise SystemExit(1 if download_all(Config()) else 0)
