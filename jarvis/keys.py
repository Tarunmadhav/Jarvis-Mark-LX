"""API keys: what each service is for, a real request to prove a key, then save it."""
import httpx

from .config import get_secret, redact, set_secret

# name, label, signup link, what you lose without it
SERVICES = [
    ("NVIDIA_API_KEY", "NVIDIA NIM (Nemotron)", "https://build.nvidia.com",
     "the large Nemotron cloud models for planning, and cloud vision"),
    ("GROQ_API_KEY", "Groq", "https://console.groq.com", "Groq as a fallback model provider"),
    ("OPENROUTER_API_KEY", "OpenRouter", "https://openrouter.ai", "OpenRouter's free models as the last fallback"),
    ("HF_TOKEN", "Hugging Face (optional)", "https://huggingface.co/settings/tokens",
     "faster, authenticated model downloads only"),
    ("BRAVE_API_KEY", "Brave Search (optional, needs a card)", "https://brave.com/search/api",
     "Brave results; web search still works through DuckDuckGo"),
    ("OPENWEATHER_API_KEY", "OpenWeatherMap (optional)", "https://openweathermap.org/api", "the weather command"),
    ("PICOVOICE_ACCESS_KEY", "Picovoice (optional, not open source; free tier reportedly ended June 2026)",
     "https://console.picovoice.ai", "the Porcupine wake word; openWakeWord is used instead"),
]
GOOGLE_HELP = ("Google Cloud OAuth (optional)", "https://console.cloud.google.com", "Gmail and Google Calendar")


def _request(cfg, name: str, value: str) -> httpx.Response:
    bearer = {"Authorization": f"Bearer {value}"}
    if name in ("NVIDIA_API_KEY", "GROQ_API_KEY"):
        provider = "nim" if name == "NVIDIA_API_KEY" else "groq"
        return httpx.post(cfg["providers"][provider]["url"] + "/chat/completions", headers=bearer, timeout=60,
                          json={"model": cfg["models"]["quick"][provider], "max_tokens": 1,
                                "messages": [{"role": "user", "content": "hi"}]})
    if name == "OPENROUTER_API_KEY":
        return httpx.get("https://openrouter.ai/api/v1/key", headers=bearer, timeout=20)
    if name == "HF_TOKEN":
        return httpx.get("https://huggingface.co/api/whoami-v2", headers=bearer, timeout=20)
    if name == "BRAVE_API_KEY":
        return httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": "test", "count": 1},
                         headers={"X-Subscription-Token": value}, timeout=20)
    if name == "OPENWEATHER_API_KEY":
        return httpx.get("https://api.openweathermap.org/data/2.5/weather", params={"q": "London", "appid": value}, timeout=20)
    raise ValueError(f"unknown key {name}")


def test(cfg, name: str, value: str) -> tuple[bool, str]:
    try:
        if name == "PICOVOICE_ACCESS_KEY":
            try:
                import pvporcupine
            except ImportError:
                return False, "install it first: .venv\\Scripts\\pip install pvporcupine"
            pvporcupine.create(access_key=value, keywords=["jarvis"]).delete()
            return True, "key works"
        r = _request(cfg, name, value)
        if r.status_code == 200:
            return True, "key works"
        if r.status_code == 429:
            return True, "key accepted (rate limited right now)"
        return False, redact(f"HTTP {r.status_code}: {r.text[:160]}".replace(value, "[redacted]"))
    except Exception as e:
        return False, redact(f"{type(e).__name__}: {e}".replace(value, "[redacted]"))[:200]


def test_and_save(cfg, name: str, value: str) -> tuple[bool, str]:
    if name not in [s[0] for s in SERVICES]:
        return False, "unknown key"
    if not value:
        set_secret(name, "")
        return True, "removed"
    ok, detail = test(cfg, name, value)
    if ok:
        set_secret(name, value)
        detail += " and saved to Windows Credential Manager"
    return ok, detail


def saved(name: str) -> bool:
    return bool(get_secret(name))
