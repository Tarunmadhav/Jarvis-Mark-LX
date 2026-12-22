"""Fetch the local speech and embedding models once; afterwards JARVIS needs no network for them."""
from .config import DATA, Config

VOICES = ["en_GB-alan-medium", "en_GB-northern_english_male-medium", "en_US-ryan-medium", "en_US-amy-medium"]


def voice_path(name: str):
    return DATA / "voices" / f"{name}.onnx"


def download_voice(name: str) -> None:
    if not voice_path(name).exists():
        from piper_tts.download_voices import download_voice as fetch
        (DATA / "voices").mkdir(parents=True, exist_ok=True)
        fetch(name, DATA / "voices")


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
        openwakeword.utils.download_models(model_names=["hey_jarvis"])

    def whisper():
        from faster_whisper.utils import download_model
        download_model(cfg["voice"]["stt_model"])

    def embed():
        from sentence_transformers import SentenceTransformer
        SentenceTransformer(cfg["memory"]["embed_model"], device="cpu")

    step("wake word and voice activity models", wake)
    step(f"voice {cfg['voice']['tts_voice']}", lambda: download_voice(cfg["voice"]["tts_voice"]))
    step(f"speech recognition {cfg['voice']['stt_model']}", whisper)
    step("memory embedding model", embed)
    return failed


if __name__ == "__main__":
    raise SystemExit(1 if download_all(Config()) else 0)
