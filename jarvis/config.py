"""Paths, settings (data/config.json) and secrets (Windows Credential Manager)."""
import copy
import json
import os
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("JARVIS_DATA") or ROOT / "data")
# Model downloads stay beside the project (C: is often the small drive).
os.environ.setdefault("HF_HOME", str(DATA / "hf"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

SERVICE = "jarvis"
IMPORT_LOCK = threading.RLock()  # the big ML packages share dependencies; import them one at a time
SECRET_NAMES = [
    "NVIDIA_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "HF_TOKEN",
    "BRAVE_API_KEY", "OPENWEATHER_API_KEY", "PICOVOICE_ACCESS_KEY",
    "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN",
]

DEFAULTS = {
    "setup_done": False,
    "providers": {
        "ollama": {"kind": "ollama", "url": "http://127.0.0.1:11434", "key": "", "enabled": True},
        "nim": {"kind": "openai", "url": "https://integrate.api.nvidia.com/v1", "key": "NVIDIA_API_KEY", "enabled": True},
        "groq": {"kind": "openai", "url": "https://api.groq.com/openai/v1", "key": "GROQ_API_KEY", "enabled": True},
        "openrouter": {"kind": "openai", "url": "https://openrouter.ai/api/v1", "key": "OPENROUTER_API_KEY", "enabled": True},
    },
    "models": {
        "quick": {
            "ollama": "nemotron-3-nano:4b",
            "nim": "nvidia/nemotron-3.5-lightning-30b-a3b",
            "groq": "openai/gpt-oss-20b",
            "openrouter": "nvidia/nemotron-3.5-lightning:free",
        },
        "plan": {
            "ollama": "nemotron-3-nano:4b",
            "nim": "nvidia/nemotron-3-ultra-550b-a55b",
            "groq": "openai/gpt-oss-120b",
            "openrouter": "nvidia/nemotron-3-ultra-550b-a55b:free",
        },
        "vision": {
            "ollama": "",
            "nim": "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "groq": "",
            "openrouter": "nvidia/nemotron-3.5-super-vl:free",
        },
    },
    # quick: local first. plan: the big cloud models first, local as the offline fallback.
    "routes": {
        "quick": ["ollama", "nim", "groq", "openrouter"],
        "plan": ["nim", "groq", "openrouter", "ollama"],
        "vision": ["ollama", "nim", "openrouter"],
    },
    "voice": {
        "enabled": True,
        "wake_word": "jarvis",
        "wake_engine": "openwakeword",  # or "porcupine"
        "wake_threshold": 0.5,
        "stt_model": "small.en",
        "stt_device": "auto",
        "tts_voice": "en_GB-alan-medium",
        "speak_replies": True,
        "barge_in": True,
        "barge_in_ratio": 2.5,  # raise if speakers make Jarvis interrupt itself
        "ptt_hotkey": "ctrl+alt+j",
        "input_device": "",
        "output_device": "",
    },
    "hotkeys": {"kill": "ctrl+alt+shift+k"},
    "permissions": {
        # MODIFY actions that run without asking. DESTRUCTIVE always asks.
        "auto_modify": [
            "app_launch", "app_close", "window_focus", "window_arrange", "volume_set",
            "brightness_set", "clipboard_write", "lock_screen", "open_settings",
            "memory_remember", "reminder_add", "file_create", "file_open",
        ],
        "confirm_timeout": 45,
    },
    "monitor": {
        "interval": 2, "cooldown": 300,
        "cpu_warn": 85, "cpu_crit": 96, "ram_warn": 88, "ram_crit": 96,
        "disk_warn": 90, "disk_crit": 97, "gpu_temp_warn": 82, "gpu_temp_crit": 90,
    },
    "memory": {"embed_model": "sentence-transformers/all-MiniLM-L6-v2", "consolidate_minutes": 60},
    "vision": {"cloud": False},
    "ui": {"port": 8765, "performance_mode": False, "sounds": True, "launch": True},
    "city": "",
}


def _merge(base: dict, patch: dict) -> dict:
    """Overlay patch on base, keeping only known keys with a matching type."""
    out = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if key not in out:
            continue
        cur = out[key]
        if isinstance(cur, dict):
            if isinstance(value, dict):
                out[key] = _merge(cur, value)
        elif isinstance(cur, bool):
            if isinstance(value, bool):
                out[key] = value
        elif isinstance(cur, (int, float)):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                out[key] = value
        elif isinstance(value, type(cur)):
            out[key] = value
    return out


class Config(dict):
    def __init__(self, path: Path | None = None):
        self.path = path or DATA / "config.json"
        stored = {}
        if self.path.exists():
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        super().__init__(_merge(DEFAULTS, stored))

    def update_from(self, patch: dict) -> None:
        self.update(_merge(dict(self), patch))
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self, indent=2), encoding="utf-8")
        tmp.replace(self.path)


def _dotenv() -> dict:
    path = ROOT / ".env"
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8-sig").splitlines()
             if "=" in line and not line.lstrip().startswith("#"))
    return {k.strip(): v.strip().strip("\"'") for k, v in pairs}


def get_secret(name: str) -> str:
    if not name:
        return ""
    value = os.environ.get(name) or _dotenv().get(name)
    if value:
        return value
    try:
        import keyring
        return keyring.get_password(SERVICE, name) or ""
    except Exception:
        return ""


def set_secret(name: str, value: str) -> None:
    if name not in SECRET_NAMES:
        raise ValueError(f"unknown secret {name}")
    import keyring
    if value:
        keyring.set_password(SERVICE, name, value)
    else:
        try:
            keyring.delete_password(SERVICE, name)
        except keyring.errors.PasswordDeleteError:
            pass
    _known.clear()


_known: list[str] = []
_PATTERNS = re.compile(
    r"(nvapi-[\w-]{10,}|gsk_\w{10,}|sk-or-[\w-]{10,}|sk-[\w-]{20,}|hf_\w{20,}|gh[pousr]_\w{20,}"
    r"|AIza[\w-]{30,}|AKIA[0-9A-Z]{16}|(?<=Bearer )[\w.~+/=-]{12,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
    r"|(?i:(?<=password=)|(?<=password: )|(?<=token=)|(?<=api_key=)|(?<=apikey=)|(?<=appid=))[^\s&\"']{4,})"
)


def redact(text: str) -> str:
    """Strip secrets before anything is logged, stored or shown."""
    if not _known:
        _known.extend(v for v in (get_secret(n) for n in SECRET_NAMES) if len(v) >= 8)
        _known.append("\0")  # marks the cache as filled
    for value in _known:
        if value != "\0":
            text = text.replace(value, "[redacted]")
    return _PATTERNS.sub("[redacted]", text)
