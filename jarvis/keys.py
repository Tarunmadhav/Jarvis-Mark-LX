"""API keys: what each service is for, a real request to prove a key, then save it."""
import re

import httpx

from .config import get_secret, redact, set_secret, trusted
from .llm import fit

# name, label, signup link, what you lose without it
SERVICES = [
    ("NVIDIA_API_KEY", "NVIDIA NIM (Nemotron)", "https://build.nvidia.com",
     "the large Nemotron cloud models for planning, and cloud vision"),
    ("GROQ_API_KEY", "Groq", "https://console.groq.com", "Groq as a fallback model provider"),
    ("OPENROUTER_API_KEY", "OpenRouter", "https://openrouter.ai", "OpenRouter's free models as the last fallback"),
    ("GEMINI_API_KEY", "Google Gemini (free tier; Google may use what you send to improve its products)", "https://aistudio.google.com/apikey",
     "Google's Gemini models, and switching to them by voice"),
    ("SAMBANOVA_API_KEY", "SambaNova (optional, free for 20 requests a day)", "https://cloud.sambanova.ai/apis", "one more stand-in when the others are busy"),
    ("COHERE_API_KEY", "Cohere (optional, free trial key for personal use, about 1,000 requests a month)", "https://dashboard.cohere.com/api-keys",
     "one more stand-in when the others are busy"),
    ("FREELLMAPI_KEY", "FreeLLMAPI (optional: a free app you run on this PC that joins the free tiers of many services)",
     "https://github.com/tashfeenahmed/freellmapi", "one key for many free services"),
    ("HF_TOKEN", "Hugging Face (optional)", "https://huggingface.co/settings/tokens",
     "faster, authenticated model downloads only"),
    ("BRAVE_API_KEY", "Brave Search (optional, needs a card)", "https://brave.com/search/api",
     "Brave results; web search still works without it, through free sources"),
    ("OPENWEATHER_API_KEY", "OpenWeatherMap (optional)", "https://openweathermap.org/api", "OpenWeatherMap's weather; without it the free Open-Meteo is used"),
    ("TELEGRAM_BOT_TOKEN", "Telegram bot (optional)", "https://t.me/BotFather", "reaching JARVIS from your phone"),
    ("HOME_ASSISTANT_TOKEN", "Home Assistant (optional)", "https://www.home-assistant.io/docs/authentication", "smart home control"),
    ("PICOVOICE_ACCESS_KEY", "Picovoice (optional, not open source; free tier reportedly ended June 2026)",
     "https://console.picovoice.ai", "the Porcupine wake word; openWakeWord is used instead"),
]
GOOGLE_HELP = ("Google Cloud OAuth (optional)", "https://console.cloud.google.com", "Gmail, Google Calendar and Drive search")


def _request(cfg, name: str, value: str) -> httpx.Response:
    bearer = {"Authorization": f"Bearer {value}"}
    if name == "OPENROUTER_API_KEY":
        return httpx.get("https://openrouter.ai/api/v1/key", headers=bearer, timeout=20, verify=trusted())
    if provider := next((n for n, p in cfg["providers"].items() if p["key"] == name), ""):
        url, model = cfg["providers"][provider]["url"], cfg["models"]["quick"].get(provider) or cfg["providers"][provider].get("model", "")
        if not url or not model:
            raise ValueError("fill in the address and the model name first, and save them")
        messages = [{"role": "user", "content": "hi"}]
        return httpx.post(url + "/chat/completions", headers=bearer, timeout=60, verify=trusted(),
                          json={"model": model, "max_tokens": 16, "messages": messages, **fit(provider, model, "quick", messages)[0]})
    if name == "HF_TOKEN":
        return httpx.get("https://huggingface.co/api/whoami-v2", headers=bearer, timeout=20, verify=trusted())
    if name == "BRAVE_API_KEY":
        return httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": "test", "count": 1},
                         headers={"X-Subscription-Token": value}, timeout=20, verify=trusted())
    if name == "OPENWEATHER_API_KEY":
        return httpx.get("https://api.openweathermap.org/data/2.5/weather", params={"q": "London", "appid": value}, timeout=20, verify=trusted())
    if name == "TELEGRAM_BOT_TOKEN":
        if not re.fullmatch(r"\d+:[\w-]{30,}", value):  # it becomes part of an address
            raise ValueError("that doesn't look like a bot token; BotFather gives you one like 123456:ABC-DEF")
        return httpx.get(f"https://api.telegram.org/bot{value}/getMe", timeout=20, verify=trusted())
    if name == "HOME_ASSISTANT_TOKEN":
        if not cfg["home"]["url"]:
            raise ValueError("save the Home Assistant address first, under Home and brief")
        return httpx.get(cfg["home"]["url"].rstrip("/") + "/api/", headers=bearer, timeout=20, verify=trusted())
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
        if r.status_code in (401, 403) or r.status_code == 400 and re.search(r"api.?key", r.text, re.I):
            return False, "that key was refused. Copy all of it, with no spaces, or make a new one"
        if r.status_code in (400, 404, 422):
            return False, "the service answered, but it doesn't know that model. The model name may have changed"
        return False, f"the service has a problem of its own right now (code {r.status_code}). Try again in a few minutes"
    except (httpx.ConnectError, httpx.ConnectTimeout):
        return False, "nothing answered at that address. If it's an app on this PC, start it first; otherwise check your internet"
    except httpx.TimeoutException:
        return False, "it took too long to answer. Try again in a moment"
    except Exception as e:
        return False, redact(str(e).replace(value, "[redacted]"))[:200]


def test_and_save(cfg, name: str, value: str) -> tuple[bool, str]:
    if name not in [*(s[0] for s in SERVICES), "CUSTOM_API_KEY", *(p["key"] for n, p in cfg["providers"].items() if n.startswith("own_") and p["key"])]:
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
