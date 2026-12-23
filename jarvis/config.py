"""Paths, settings (data/config.json) and secrets (Windows Credential Manager)."""
import copy
import ctypes
import functools
import json
import os
import re
import shutil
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
    "NVIDIA_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "SAMBANOVA_API_KEY", "COHERE_API_KEY",
    "FREELLMAPI_KEY", "CUSTOM_API_KEY", "HF_TOKEN",
    "BRAVE_API_KEY", "OPENWEATHER_API_KEY", "PICOVOICE_ACCESS_KEY",
    "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN", "TELEGRAM_BOT_TOKEN", "HOME_ASSISTANT_TOKEN",
]

VERSION = 5
EMPTY_CHOICE = {"provider": "", "model": ""}  # the model each character was last told to use
DEFAULTS = {
    "version": VERSION,
    "setup_done": False,
    "providers": {
        "ollama": {"kind": "ollama", "url": "http://127.0.0.1:11434", "key": "", "enabled": True},
        "nim": {"kind": "openai", "url": "https://integrate.api.nvidia.com/v1", "key": "NVIDIA_API_KEY", "enabled": True},
        "groq": {"kind": "openai", "url": "https://api.groq.com/openai/v1", "key": "GROQ_API_KEY", "enabled": True},
        "openrouter": {"kind": "openai", "url": "https://openrouter.ai/api/v1", "key": "OPENROUTER_API_KEY", "enabled": True},
        "gemini": {"kind": "openai", "url": "https://generativelanguage.googleapis.com/v1beta/openai", "key": "GEMINI_API_KEY", "enabled": True},
        "sambanova": {"kind": "openai", "url": "https://api.sambanova.ai/v1", "key": "SAMBANOVA_API_KEY", "enabled": True},
        "cohere": {"kind": "openai", "url": "https://api.cohere.ai/compatibility/v1", "key": "COHERE_API_KEY", "enabled": True},
        # A router the user runs, which holds the keys of many free services: https://github.com/tashfeenahmed/freellmapi
        "freellmapi": {"kind": "openai", "url": "http://localhost:3001/v1", "key": "FREELLMAPI_KEY", "enabled": True},
        # Anything else that speaks the OpenAI format: LM Studio, a company server, another service.
        "custom": {"kind": "openai", "url": "", "key": "CUSTOM_API_KEY", "enabled": True},
    },
    "prefer": {"provider": "", "model": ""},  # "switch to Gemini": asked first; empty means the order in routes
    "models": {
        "quick": {
            "ollama": "nemotron-3-nano:4b",
            "nim": "nvidia/nemotron-3.5-lightning-30b-a3b",
            "groq": "openai/gpt-oss-20b",
            "openrouter": "nvidia/nemotron-3.5-lightning:free",
            "gemini": "gemini-3.5-flash-lite",
            "sambanova": "gpt-oss-120b",
            "cohere": "command-a-plus-05-2026",
            "freellmapi": "auto:fast",
            "custom": "",
        },
        "plan": {
            "ollama": "nemotron-3-nano:4b",
            "nim": "nvidia/nemotron-3.5-super-vl-120b-a12b",  # 1 to 3 seconds and every step right; the 550b one needed 18 and more on 2026-12-23
            "groq": "openai/gpt-oss-120b",
            "openrouter": "nvidia/nemotron-3.5-super-vl:free",
            "gemini": "gemini-helium",
            "sambanova": "gpt-oss-120b",
            "cohere": "command-a-plus-05-2026",
            "freellmapi": "auto:smart",
            "custom": "",
        },
        "vision": {
            "ollama": "qwen3-vl:2b",
            "nim": "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "groq": "",
            "openrouter": "nvidia/nemotron-3.5-super-vl:free",
            "gemini": "gemini-helium",
        },
    },
    # The fastest capable model first; the local one is the offline fallback, and enough on its own.
    "routes": {
        "quick": ["nim", "gemini", "cohere", "custom", "freellmapi", "sambanova", "groq", "openrouter", "ollama"],
        "plan": ["nim", "gemini", "cohere", "custom", "freellmapi", "sambanova", "groq", "openrouter", "ollama"],
        "vision": ["ollama", "nim", "gemini", "openrouter"],
    },
    # Friday thinks with other ones: the quick services first, Jarvis's only when all of these are out.
    # "groq: a model" is a second model there, with a free limit of its own.
    "friday_routes": {
        "quick": ["groq", "groq: qwen/qwen3.8-27b", "sambanova", "freellmapi", "custom", "cohere", "gemini", "nim", "openrouter", "ollama"],
        "plan": ["groq", "groq: qwen/qwen3.8-27b", "sambanova", "freellmapi", "custom", "cohere", "gemini", "nim", "openrouter", "ollama"],
    },
    "voice": {
        "enabled": True,
        "wake_word": "jarvis",
        "wake_engine": "openwakeword",  # or "porcupine"
        "wake_threshold": 0.5,
        "stt_model": "small.en",
        "language": "en",  # or "hi" or "te": understood and spoken next to English
        "stt_device": "auto",
        "engine": "auto",  # auto, qwen, kokoro, maya or piper
        "latency_target_ms": 600,  # auto drops to the next engine when first audio is slower than this
        "expressive": False,  # Maya1, with emotion tags
        "speed": 1.0,
        "pitch": 0,  # semitones
        "speak_replies": True,
        "barge_in": True,
        "conversational": False,
        "ptt_hotkey": "ctrl+alt+j",
        "input_device": "",
        "output_device": "",
    },
    "hotkeys": {"kill": "ctrl+alt+shift+k", "selection": "ctrl+alt+h"},
    "permissions": {
        # Everyday changes run without asking. Name one here to be asked first. DESTRUCTIVE always asks.
        "ask_first": [],
        "granted": [],  # "you always have permission to ...": these don't ask any more, although they are heavy
        "confirm_timeout": 45,
    },
    "monitor": {
        "interval": 2, "cooldown": 300,
        "cpu_warn": 85, "cpu_crit": 96, "ram_warn": 88, "ram_crit": 96,
        "disk_warn": 90, "disk_crit": 97, "gpu_temp_warn": 82, "gpu_temp_crit": 90,
    },
    "memory": {"consolidate_minutes": 60},
    "vision": {"cloud": False},
    "persona": {"active": "jarvis", "address": "Sir", "brains": {"jarvis": EMPTY_CHOICE, "friday": EMPTY_CHOICE}},
    "camera": {"index": 0, "cloud": False},
    "sentinel": {"enabled": True, "interval": 5},
    "brief": {"feeds": ["https://feeds.bbci.co.uk/news/world/rss.xml"], "daily_at": ""},
    "home": {"url": ""},
    "web": {"sites": []},  # where JARVIS may do jobs by itself; each was approved once
    "remote": {"enabled": False, "chat_id": 0},
    "scenes": {"good evening": {"lights": "on", "music": "", "focus": False, "open": []}},
    "ui": {"port": 8765, "performance_mode": False, "sounds": True, "launch": True},
    "city": "",
}

EMPTY_SCENE = {"lights": "", "music": "", "focus": False, "open": []}


def full_speed(process: int = -1) -> bool:
    """Ask Windows not to put a process on its power-saving cores, which it does to programs without a window.
    Measured here: that made every spoken sentence take 1.3 s instead of 0.4 s. -1 is this process."""
    state = (ctypes.c_ulong * 3)(1, 1, 0)  # version, "execution speed", not throttled
    return bool(ctypes.windll.kernel32.SetProcessInformation(ctypes.c_void_p(process), 4, state, 12))


def free_memory() -> float:
    """What Windows can still promise, page file included, in GB. Running this out crashes other programs, not just this one."""
    status = (ctypes.c_uint64 * 8)(64)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(status)
    return status[4] / 2**30


def cramped(need: float = 3.8) -> bool:
    """No room for the good voice next to hearing (3.8 GB in all, 2.1 with the light one), or for something else that needs so many GB. Windows would enlarge its page file, by 8 GB at once on this PC,
    and drive C hasn't got that. It does so a little before the last of it is used, so 1.7 GB stay free."""
    return free_memory() < need + 1.7 and shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\").free < 14 * 2**30


@functools.cache
def trusted():
    """The certificates that web requests are checked against. Loading them can take seconds, so it happens once."""
    import httpx
    return httpx.create_ssl_context()


for _p in DEFAULTS["providers"].values():
    _p["limit"] = 0  # tokens a day after which the others take over; 0 for no limit
OWN_SERVICE = {"kind": "openai", "url": "", "key": "", "enabled": True, "limit": 0, "name": "", "model": ""}  # one the user added; its id starts with own_
_own_keys: set[str] = set()  # what their keys are saved under


def _merge(base: dict, patch: dict) -> dict:
    """Overlay patch on base, keeping only known keys with a matching type."""
    out = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if key not in out:
            continue
        cur = out[key]
        if key == "scenes" and isinstance(value, dict):  # named by the user, so unknown names are kept
            out[key] = {**cur, **{str(n): _merge(EMPTY_SCENE, v) for n, v in value.items() if isinstance(v, dict)}}
        elif key == "providers" and isinstance(value, dict):  # and so are their own AI services
            out[key] = {**_merge(cur, value), **{n: _merge(cur.get(n, OWN_SERVICE), v) for n, v in value.items() if str(n).startswith("own_") and isinstance(v, dict)}}
        elif isinstance(cur, dict):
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
        if stored.get("version", 1) < 2:  # these defaults changed; the saved copies were only the old defaults
            stored.get("routes", {}).pop("quick", None)
            if not stored.get("models", {}).get("vision", {}).get("ollama", "x"):  # there was no local eye before
                del stored["models"]["vision"]["ollama"]
        if stored.get("version", 1) < 3:  # more AI services: an order nobody changed is replaced by the new one
            old = {"quick": ["nim", "groq", "openrouter", "ollama"], "plan": ["nim", "groq", "openrouter", "ollama"], "vision": ["ollama", "nim", "openrouter"]}
            stored["routes"] = {k: v for k, v in stored.get("routes", {}).items() if v != old.get(k)}
        if stored.get("version", 1) < 4:  # the two characters no longer share one order
            old = [["nim", "groq", "openrouter", "ollama"], ["nim", "gemini", "groq", "freellmapi", "custom", "openrouter", "sambanova", "cohere", "ollama"]]
            stored["routes"] = {k: v for k, v in stored.get("routes", {}).items() if v not in old}
        if stored.get("version", 1) < 5:
            plan = stored.get("models", {}).get("plan", {})
            for name in ("nim", "openrouter"):
                if "nemotron-3-ultra-550b" in str(plan.get(name)):  # it became very slow
                    del plan[name]
        stored["version"] = VERSION
        super().__init__(_merge(DEFAULTS, stored))
        _own_keys.update(p["key"] for n, p in self["providers"].items() if n.startswith("own_") and p["key"])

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
    if name.startswith("OWN_KEY_"):
        _own_keys.add(name)
    elif name not in SECRET_NAMES:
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
    r"(nvapi-[\w-]{10,}|freellmapi-[\w-]{10,}|gsk_\w{10,}|sk-or-[\w-]{10,}|sk-[\w-]{20,}|hf_\w{20,}|gh[pousr]_\w{20,}"
    r"|AIza[\w-]{30,}|AKIA[0-9A-Z]{16}|(?<=Bearer )[\w.~+/=-]{12,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"
    r"|(?i:(?<=password=)|(?<=password: )|(?<=token=)|(?<=api_key=)|(?<=apikey=)|(?<=appid=))[^\s&\"']{4,})"
)


def hide_own_keys(text: str) -> str:
    """JARVIS may read private files for the user, but its own keys never go to a model."""
    if not _known:
        _known.extend(v for v in (get_secret(n) for n in [*SECRET_NAMES, *_own_keys]) if len(v) >= 8)
        _known.append("\0")  # marks the cache as filled
    for value in _known:
        if value != "\0":
            text = text.replace(value, "[redacted]")
    return text


def redact(text: str) -> str:
    """Strip secrets before anything is logged, stored or shown."""
    return _PATTERNS.sub("[redacted]", hide_own_keys(text))
