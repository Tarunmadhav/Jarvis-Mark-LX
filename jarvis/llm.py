"""One interface over Ollama (native API) and OpenAI-compatible providers, with fallback and switching."""
import asyncio
import json
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from .config import OWN_SERVICE, get_secret, redact, set_secret, trusted
from .persona import PERSONAS

LABELS = {"ollama": "the model on this PC", "nim": "NVIDIA", "groq": "Groq", "openrouter": "OpenRouter", "gemini": "Google Gemini",
          "sambanova": "SambaNova", "cohere": "Cohere", "freellmapi": "FreeLLMAPI", "custom": "your own AI service"}
# What people call them, and what speech recognition makes of it.
SPOKEN = {"ollama": r"ollama|(?:the )?local|offline|this (?:pc|computer|laptop)", "nim": r"nvidia|nemotron|nim", "groq": r"groq|grok|grock",
          "openrouter": r"open ?router", "gemini": r"(?:google )?gemini|google", "sambanova": r"samba ?nova", "cohere": r"cohere|co here",
          "freellmapi": r"free ?(?:llm|l l m)(?: ?a\.?p\.?i\.?)?", "custom": r"custom|my own"}
AUTOMATIC = re.compile(r"(?:auto(?:matic)?|default|normal|usual|the best)(?: one)?", re.I)
NOT_CHAT = re.compile(r"embed|whisper|tts|speech|image|imagen|veo|guard|rerank|transcri|live|audio|translate|robotics|safety|orpheus|lyria|banana", re.I)


class LLMError(Exception):
    def __init__(self, message, rest: float = 0):
        super().__init__(message)
        self.rest = rest  # seconds before asking this service again makes sense


class Overtaken(Exception):
    """Another service answered first."""


def why_not(error) -> str:
    """Why a service didn't answer, for a sentence."""
    said = str(error)
    return ("its key was refused" if re.search(r"HTTP 40[13]", said) else "its free limit is used up for now" if "HTTP 429" in said
            else "it doesn't know that model" if "HTTP 40" in said or "HTTP 422" in said else "it didn't answer")


def midnight() -> float:
    return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def squash(text: str) -> str:
    """"GPT OSS 120 billion" and "openai/gpt-oss-120b" are the same thing, said and written."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"(\d+)\s*(?:billion|b)\b", r"\1b", text.lower()))


@dataclass
class Reply:
    content: str = ""
    tool_calls: list = field(default_factory=list)  # {"id", "name", "args": dict, "extra": what Gemini wants back}
    provider: str = ""
    model: str = ""
    usage: dict = field(default_factory=dict)

    def as_message(self) -> dict:
        msg = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                  "function": {"name": c["name"], "arguments": json.dumps(c["args"])},
                                  **({"extra_content": c["extra"]} if c.get("extra") else {})}
                                 for c in self.tool_calls]
        return msg


class HiddenBlocks:
    """Keep <think> and stray <tool_call> blocks off the screen, even when a tag is split across chunks."""

    PAIRS = (("<think>", "</think>"), ("<tool_call>", "</tool_call>"))

    def __init__(self):
        self.buffer, self.closing = "", ""

    def feed(self, text: str, final: bool = False) -> str:
        self.buffer += text
        out = ""
        while True:
            tags = [self.closing] if self.closing else [o for o, _ in self.PAIRS]
            found = min(((self.buffer.find(t), t) for t in tags if t in self.buffer), default=None)
            if not found:
                break
            at, tag = found
            out += "" if self.closing else self.buffer[:at]
            self.buffer = self.buffer[at + len(tag):]
            self.closing = "" if self.closing else dict(self.PAIRS)[tag]
        keep = 0
        if not final:  # hold back a possible partial tag
            keep = max((n for t in tags for n in range(1, len(t)) if self.buffer.endswith(t[:n])), default=0)
        cut = len(self.buffer) - keep
        if not self.closing:
            out += self.buffer[:cut]
        self.buffer = self.buffer[cut:]
        return out


def text_tool_calls(raw: str, tools: list | None) -> list[dict]:
    """A small model sometimes writes a call as text that the server fails to parse."""
    names = {t["function"]["name"] for t in tools or []}
    body = re.sub(r"<think>.*?</think>", "", raw, flags=re.S).strip()
    if not body.startswith("<tool_call>"):
        return []
    calls = []
    for name, inner in re.findall(r"<function=(\w+)>(.*?)(?=<function=|</tool_call>|\Z)", body, re.S):
        if name in names:
            args = {k: v.strip() for k, v in re.findall(r"<parameter=(\w+)>(.*?)</parameter>", inner, re.S)}
            calls.append({"id": uuid.uuid4().hex[:10], "name": name, "args": args})
    return calls


def _args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


# "step": one step of a job in a window. The models of "plan", without the long thinking.
PATIENCE = {"quick": 8, "step": 12, "plan": 20, "vision": 30}  # seconds of silence from a cloud model before it is given up on
HEAD_START = {"quick": 1.3, "step": 4, "plan": 6}  # and before a second one is asked as well; the first to answer wins


def fit(name: str, model: str, task: str, messages: list) -> tuple[dict, list]:
    """Each service's own way of saying "don't think it over at length", and what it can't take."""
    extra = {}
    if task in ("quick", "step"):
        if name == "nim":
            extra = {"chat_template_kwargs": {"enable_thinking": False}}
        elif name == "openrouter":  # thinking used up the whole answer: ten seconds, and then nothing
            extra = {"reasoning": {"enabled": False} if "nemotron" in model else {"effort": "low"}}
        elif name == "cohere" or name == "groq" and "qwen" in model:
            extra = {"reasoning_effort": "none"}
        elif name == "gemini" or "gpt-oss" in model and name in ("groq", "sambanova"):
            extra = {"reasoning_effort": "low"}
    out = []
    for m in messages:
        if m.get("tool_calls"):
            calls = [{k: v for k, v in c.items() if k != "extra_content" or name == "gemini"} for c in m["tool_calls"]]
            if name == "gemini" and "extra_content" not in calls[0]:  # a call another model made: Google documents this value for it
                calls[0]["extra_content"] = {"google": {"thought_signature": "skip_thought_signature_validator"}}
            m = {**m, "tool_calls": calls}
        out.append(m)
    return extra, out


class LLM:
    def __init__(self, cfg, db, publish=lambda *a: None, transport=None):
        self.cfg, self.db, self.publish = cfg, db, publish
        self.http = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(120, connect=3), verify=trusted())
        self.resting: dict[tuple, float] = {}  # (provider, model) -> when to try it again
        self.last = ("", "")  # who gave the last answer
        self._stood_in = False
        self._offers: dict[str, tuple[float, list]] = {}
        self._refused: dict[tuple, set] = {}  # what a service of their own can't take in a request
        self._day, self._spent = 0.0, {}  # tokens per service since midnight

    def available(self, name: str) -> bool:
        p = self.cfg["providers"].get(name)
        return bool(p and p["enabled"] and p["url"] and (not p["key"] or name == "custom" or get_secret(p["key"])))

    # -- the user's own services ------------------------------------------------------------
    def label(self, name: str) -> str:
        return LABELS.get(name) or self.cfg["providers"].get(name, {}).get("name") or name.removeprefix("own_").replace("_", " ")

    def _spoken(self) -> dict[str, str]:
        own = {n: re.escape(p["name"].lower()).replace(r"\ ", "[ -]?") for n, p in self.cfg["providers"].items() if n.startswith("own_")}
        return {**own, **SPOKEN}  # "Groq 2" before "Groq"

    def named(self, said: str) -> str:
        """The service of their own that is called this."""
        return next((n for n, p in self.cfg["providers"].items() if n.startswith("own_") and squash(p["name"]) == squash(said)), "")

    async def add(self, name: str, url: str, key: str, model: str) -> tuple[bool, str, list]:
        """A service that speaks the OpenAI format. It stays only if it really answers. Without a model it says which there are."""
        slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        if not slug:
            return False, "Give it a name, in English letters.", []
        if self.named(name) or f"own_{slug}" in self.cfg["providers"] or squash(name) in {squash(v) for v in LABELS.values()}:
            return False, f"There is already one called {name}. Take another name, like {name} 2.", []
        own, models, works = f"own_{slug}", [], False
        entry = {**OWN_SERVICE, "name": name, "url": url, "key": f"OWN_KEY_{slug.upper()}" if key else "", "model": model, "enabled": False}  # not for real work yet
        self.cfg.update_from({"providers": {own: entry}})
        try:
            if key:
                await asyncio.to_thread(set_secret, entry["key"], key)
            for address in (url, url + "/v1"):
                self.cfg["providers"][own]["url"] = address
                try:
                    models = await self.offers(own)
                    break
                except (LLMError, httpx.HTTPError, ValueError) as e:
                    if isinstance(e, httpx.TransportError):
                        return False, "Nothing answered at that address. If it's an app on this PC, start it first.", []
                    if re.search(r"HTTP 40[13]", str(e)):
                        return False, "The key was refused. Copy all of it, with no spaces.", []
                    if "HTTP 404" not in str(e) or re.search(r"/v\d", url):
                        break  # some don't tell their models
            else:
                self.cfg["providers"][own]["url"] = url
            if not model:
                return False, "It answers. Now pick one of its models." if models else "It doesn't say which models it has, so type the name of one.", sorted(models)[:300]
            await self.chat([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=300, exactly=(own, model))
            works = True
            self.cfg.update_from({"providers": {own: {"enabled": True}}})
            return True, f"{name} works. Its key is saved in Windows Credential Manager." if key else f"{name} works.", []
        except LLMError as e:
            return False, f"I tried it, but {why_not(e)}.", sorted(models)[:300]
        finally:
            if not works:
                await self.remove(own)

    async def remove(self, own: str) -> None:
        entry = self.cfg["providers"].pop(own)
        for choice in (self.cfg["prefer"], *self.cfg["persona"]["brains"].values()):
            if choice["provider"] == own:
                choice.update(provider="", model="")
        self.cfg.save()
        self._offers.pop(own, None)
        if entry["key"]:
            await asyncio.to_thread(set_secret, entry["key"], "")

    # -- counting --------------------------------------------------------------------------
    def spent(self, name: str) -> int:
        """Tokens since midnight."""
        if self._day != (start := midnight()):
            self._day = start
            self._spent = {r["provider"]: r["n"] for r in self.db.query("SELECT provider, SUM(prompt_tokens + completion_tokens) n FROM usage WHERE ts >= ? GROUP BY provider", (start,))}
        return self._spent.get(name, 0)

    def used_up(self, name: str) -> bool:
        limit = self.cfg["providers"].get(name, {}).get("limit", 0)
        return bool(limit) and self.spent(name) >= limit

    def usage_totals(self) -> list[dict]:
        rows = self.db.query("SELECT provider, COUNT(*) calls, SUM(prompt_tokens) prompt, SUM(completion_tokens) completion, SUM(ts >= :today) calls_today, "
                             "SUM((ts >= :today) * (prompt_tokens + completion_tokens)) today, SUM((ts >= :month) * (prompt_tokens + completion_tokens)) month "
                             "FROM usage GROUP BY provider ORDER BY today DESC, month DESC", {"today": midnight(), "month": midnight() - 29 * 86400})
        return [{**r, "label": self.label(r["provider"])} for r in rows]

    def usage_days(self, days: int = 14) -> list[dict]:
        """One row per day, also for the quiet ones."""
        found = {r["day"]: r for r in self.db.query("SELECT date(ts, 'unixepoch', 'localtime') day, COUNT(*) calls, SUM(prompt_tokens + completion_tokens) tokens "
                                                    "FROM usage WHERE ts >= ? GROUP BY day", (midnight() - days * 86400,))}
        wanted = [datetime.fromtimestamp(midnight() - n * 86400 + 43200).strftime("%Y-%m-%d") for n in reversed(range(days))]
        return [found.get(day, {"day": day, "calls": 0, "tokens": 0}) for day in wanted]

    # -- whom to ask -------------------------------------------------------------------------
    def chain(self, task: str) -> list[tuple[str, str]]:
        friday = self.cfg["persona"]["active"] == "friday" and task != "step"  # her services run into their limits per minute, and made up names in a mail
        task = "plan" if task == "step" else task
        models = self.cfg["models"].get(task, {})
        order = friday and self.cfg["friday_routes"].get(task) or self.cfg["routes"].get(task, [])
        mine = [n for n in self.cfg["providers"] if n.startswith("own_") and task != "vision" and n not in [e.partition(":")[0].strip() for e in order]]
        at = next((i for i, e in enumerate(order) if e in ("custom", "ollama")), len(order))
        usual = lambda n: models.get(n) or self.cfg["providers"].get(n, {}).get("model", "")
        pairs = [(n, own.strip() or usual(n)) for n, _, own in (entry.partition(":") for entry in [*order[:at], *mine, *order[at:]])]
        chain = [(n, model) for n, model in pairs if model and self.available(n) and not self.used_up(n)]
        name, model = self.cfg["prefer"]["provider"], self.cfg["prefer"]["model"]
        if task != "vision" and name and (model := model or usual(name)) and self.available(name) and not self.used_up(name):
            if name == "ollama":  # picked by hand: then nothing may go out to a cloud service, not even when it is slow or fails
                return [(name, model)]
            chain = [(name, model), *(c for c in chain if c != (name, model))]
        return chain

    # -- choosing a model by name ----------------------------------------------------------
    async def offers(self, name: str) -> list[str]:
        """The chat models a service has right now. OpenRouter: only the free ones."""
        if (kept := self._offers.get(name)) and kept[0] > time.monotonic():
            return kept[1]
        p = self.cfg["providers"][name]
        ollama = p["kind"] == "ollama"
        r = await self.http.get(p["url"] + ("/api/tags" if ollama else "/models"), headers=self._headers(p), timeout=8)
        await self._raise_for_status(r)
        rows = r.json().get("models" if ollama else "data") or []
        found = [str(m.get("name" if ollama else "id", "")).removeprefix("models/") for m in rows]
        found = [m for m in found if m and not NOT_CHAT.search(m) and (name != "openrouter" or m.endswith(":free"))]
        self._offers[name] = (time.monotonic() + 600, found)
        return found

    async def find(self, said: str) -> tuple[str, str]:
        """"Gemini", "the local model" or "GPT OSS 120B on Groq" -> (service, model). An empty model means its usual one."""
        if (exact := said.split(": ", 1))[0] in self.cfg["providers"] and len(exact) == 2:  # picked from the list on screen
            return exact[0], exact[1].strip()
        if own := self.named(said):
            return own, ""
        spoken = self._spoken()
        where = re.split(r"\b(?:on|from|with|via)\b", said.lower())[-1]  # "Nemotron on OpenRouter": the service comes last
        said = re.sub(r"\b(?:the|an?|ai|model|brain|please|on|from|with|via)\b", " ", said.lower()).strip(" .!?")
        if AUTOMATIC.fullmatch(said):
            return "", ""
        named = next((n for part in (where, said) for n, words in spoken.items() if re.search(rf"\b(?:{words})\b", part)), "")
        rest = re.sub(rf"\b(?:{spoken[named]})\b", " ", said, count=1).strip() if named else said
        if named and not self.available(named):
            raise LLMError(f"{_cap(self.label(named))} isn't set up yet. Add it in Settings, under AI models.")
        if named and not squash(rest):
            return named, ""
        order = [named] if named else list(dict.fromkeys(n for n, _ in self.chain("quick")))
        lists = await asyncio.gather(*(self.offers(n) for n in order), return_exceptions=True)
        words = [squash(w) for w in re.sub(r"(\d+)\s*(?:billion|b)\b", r"\1b", rest).split() if squash(w)]
        for name, models in zip(order, lists):
            if fits := [m for m in models if all(w in squash(m) for w in words)] if isinstance(models, list) else []:
                return name, min(fits, key=len)
        if named and not any(isinstance(m, list) for m in lists):
            return named, ""  # it would not say what it has
        have = ", ".join(self.label(n) for n in dict.fromkeys(n for n, _ in self.chain("quick")))
        raise LLMError(f"I can't find a model called {rest}. I can use {have}.")

    async def use(self, said: str) -> tuple[str, str]:
        """Switch, but only to something that really answers."""
        name, model = await self.find(said)
        if self.used_up(name):
            raise LLMError(f"{_cap(self.label(name))} has reached the daily limit you set. Raise it in Settings, under Usage.")
        if name:
            model_now = model or self.cfg["models"]["quick"].get(name) or self.cfg["providers"][name].get("model", "")
            self.resting.pop((name, model_now), None)
            await self.chat([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=300, exactly=(name, model_now))
        self.cfg.update_from({"prefer": {"provider": name, "model": model}})
        self._stood_in = False
        self.publish("ai_model", self.now(), "llm")
        return name, model

    def become(self, name: str) -> None:
        """Change character: the other one's choice of model waits until they are back."""
        old, choice = self.cfg["persona"]["active"], dict(self.cfg["prefer"])
        # "Use the local model" means nothing may leave this PC. A change of character must not undo that.
        new = choice if choice["provider"] == "ollama" else self.cfg["persona"]["brains"][name] if name != old else choice
        self.cfg.update_from({"persona": {"active": name, "brains": {old: choice}}, "prefer": dict(new)})
        self._stood_in = False
        self.publish("ai_model", self.now(), "llm")
        self.publish("persona", {"active": name}, "llm")

    def now(self) -> dict:
        chain = self.chain("quick")
        name, model = chain[0] if chain else ("", "")
        return {"provider": name, "label": self.label(name), "model": model, "chosen": bool(self.cfg["prefer"]["provider"])}

    async def chat(self, messages, tools=None, task="quick", on_token=None, images=None, max_tokens=0, only=None, must_use=False,
                   exactly=None) -> Reply:
        """Ask the first service. If it stays silent for a moment the next one is asked as well, and the first to answer is used."""
        errors, winner, emitted = [], None, False

        async def attempt(name, model) -> Reply:
            def alive():
                nonlocal winner
                winner = winner or (name, model)
                if winner != (name, model):
                    raise Overtaken

            def emit(text):
                nonlocal emitted
                if text:
                    alive()
                    if on_token:
                        emitted = True
                        on_token(text)

            provider = self.cfg["providers"][name]
            call = self._ollama if provider["kind"] == "ollama" else self._openai
            while True:
                try:
                    reply = await call(name, provider, model, messages, tools, task, emit, alive, images,
                                       max_tokens or (1024 if task == "quick" else 4096), must_use)
                    break
                except LLMError as e:  # an unknown service may refuse something that the others take: try without it, and remember
                    known = self._refused.setdefault((name, model), set())
                    wrong = next((w for w in ("stream_options", "max_tokens", "temperature", "tool_choice") if w in str(e) and w not in known), "")
                    if not wrong or not re.search(r"HTTP 4(?:00|22)", str(e)) or not (name == "custom" or name.startswith("own_")):
                        raise
                    known.add(wrong)
            if not reply.content.strip() and not reply.tool_calls and max_tokens != 1:
                raise LLMError("empty reply")
            alive()
            reply.provider, reply.model = name, model
            return reply

        chain = [exactly] if exactly else [c for c in self.chain(task) if not only or c[0] in only]
        awake = [c for c in chain if self.resting.get(c, 0) < time.monotonic()]
        waiting, running = deque(awake or chain), {}
        try:
            while waiting or running:
                if waiting and not winner and (not running or waiting[0][0] != "ollama"):
                    who = waiting.popleft()
                    running[asyncio.create_task(attempt(*who))] = who
                # Loading the local model as a mere spare would slow the PC; and what the local model is asked first stays here unless it fails.
                spare = waiting and not winner and not images and "ollama" not in (waiting[0][0], *(name for name, _ in running.values()))
                patience = HEAD_START.get(task, 6) * (4 if chain[0][0] == self.cfg["prefer"]["provider"] else 1)  # they asked for this one
                done, _ = await asyncio.wait(running, timeout=patience if spare else None, return_when=asyncio.FIRST_COMPLETED)
                while not done and winner:  # somebody is talking: hear them out
                    done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_COMPLETED)
                for job in done:
                    who = running.pop(job)
                    try:
                        reply = job.result()
                    except Overtaken:
                        continue
                    except (httpx.HTTPError, TimeoutError, LLMError, KeyError, ValueError) as e:
                        errors.append(f"{self.label(who[0])}: {redact(str(e))[:200] or type(e).__name__}")
                        if rest := 30 if isinstance(e, (httpx.TransportError, TimeoutError)) else getattr(e, "rest", 0):
                            self.resting[who] = time.monotonic() + rest
                        if winner == who:
                            if emitted:  # half an answer is on screen; switching models now would garble it
                                raise LLMError("No language model answered. " + "; ".join(errors))
                            winner = None
                        continue
                    return self._used(reply, messages, task, chain)
        finally:
            for job in running:
                job.cancel()
            await asyncio.gather(*running, return_exceptions=True)
        if not chain and not only and any(self.available(n) and self.used_up(n) for n in self.cfg["providers"]):
            raise LLMError("Every service has reached the daily limit you set.")
        raise LLMError("No language model answered. " + ("; ".join(errors) if errors else
                       "None is configured: run setup to add a key or install Ollama."))

    def _used(self, reply: Reply, messages, task, chain) -> Reply:
        if not reply.usage:
            reply.usage = {"prompt": len(json.dumps(messages)) // 4, "completion": len(reply.content) // 4}
        name, before = reply.provider, self.spent(reply.provider)
        self.db.insert("usage", ts=time.time(), provider=reply.provider, model=reply.model, task=task,
                       prompt_tokens=reply.usage["prompt"], completion_tokens=reply.usage["completion"])
        self._spent[name] = after = before + reply.usage["prompt"] + reply.usage["completion"]
        if (limit := self.cfg["providers"].get(name, {}).get("limit", 0)) and before < limit <= after:
            self.publish("alert", {"level": "info", "title": "Daily limit reached", "message":
                         f"{_cap(self.label(name))} has used the {limit:,} tokens you allow it per day. The others take over until midnight."}, "llm")
        self.publish("usage", {"provider": reply.provider, "model": reply.model, **reply.usage}, "llm")
        self.last = (reply.provider, reply.model)
        if (chosen := self.cfg["prefer"]["provider"]) and task != "vision" and len(chain) > 1:
            if reply.provider != chosen and not self._stood_in:  # said once, not at every answer
                why = "has reached your daily limit" if self.used_up(chosen) else "isn't answering right now"
                self.publish("alert", {"level": "info", "title": "Using a stand-in", "message":
                             f"{_cap(self.label(chosen))} {why}, so I'm using {self.label(reply.provider)} meanwhile."}, "llm")
            self._stood_in = reply.provider != chosen
        return reply

    async def _ollama(self, name, provider, model, messages, tools, task, emit, alive, images, max_tokens, must_use) -> Reply:
        converted = []
        for m in messages:
            m = dict(m)
            if m.get("tool_calls"):
                m["tool_calls"] = [{"function": {"name": c["function"]["name"],
                                                 "arguments": _args(c["function"]["arguments"])}}
                                   for c in m["tool_calls"]]
            if m["role"] == "tool":
                m = {"role": "tool", "content": m["content"], "tool_name": m.get("name", "")}
            converted.append(m)
        if images:
            converted[-1]["images"] = images
        body = {"model": model, "messages": converted, "stream": True, "think": task == "plan",
                # As a stand-in it leaves soon: it holds 5 GB of memory, and that alone can make Windows take 8 GB of drive C.
                "keep_alive": "30m" if (self.chain("quick") or [("ollama", "")])[0][0] == "ollama" else "2m", "options": {"num_ctx": 4096 if images else 12288, "temperature": 0.3, "num_predict": max_tokens}}
        if tools:
            body["tools"] = tools
        reply, think, raw = Reply(), HiddenBlocks(), ""
        async with self.http.stream("POST", provider["url"] + "/api/chat", json=body) as r:
            await self._raise_for_status(r)
            async for line in r.aiter_lines():
                if not line.strip():
                    continue
                data = json.loads(line)
                if data.get("error"):
                    raise LLMError(data["error"])
                msg = data.get("message", {})
                raw += msg.get("content", "")
                text = think.feed(msg.get("content", ""), final=data.get("done", False))
                reply.content += text
                emit(text)
                for c in msg.get("tool_calls") or []:
                    alive()
                    reply.tool_calls.append({"id": uuid.uuid4().hex[:10], "name": c["function"]["name"],
                                             "args": _args(c["function"].get("arguments"))})
                if data.get("done"):
                    reply.usage = {"prompt": data.get("prompt_eval_count", 0), "completion": data.get("eval_count", 0)}
        reply.tool_calls = reply.tool_calls or text_tool_calls(raw, tools)
        return reply

    @staticmethod
    def _headers(provider) -> dict:
        key = provider["key"] and get_secret(provider["key"])
        return {"Authorization": f"Bearer {key}"} if key else {}

    async def _openai(self, name, provider, model, messages, tools, task, emit, alive, images, max_tokens, must_use) -> Reply:
        if images:
            last = messages[-1]
            content = [{"type": "text", "text": last["content"]}] + [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{i}"}} for i in images]
            messages = [*messages[:-1], {**last, "content": content}]
        # A second account at a service we know wants the same treatment: without it NVIDIA thought for 20 seconds about one word.
        like = next((n for n, p in self.cfg["providers"].items() if not n.startswith("own_") and p["url"] and httpx.URL(p["url"]).host == httpx.URL(provider["url"]).host), name)
        extra, messages = fit(like, model, task, messages)
        body = {"model": model, "messages": messages, "stream": True,
                "temperature": PERSONAS[self.cfg["persona"]["active"]]["warmth"] if task == "quick" else 0.3,
                "max_tokens": max_tokens, "stream_options": {"include_usage": True}, **extra}
        if tools:
            body["tools"] = tools
            if must_use:
                body["tool_choice"] = "required"
        for field_ in self._refused.get((name, model), ()):
            value = body.pop(field_, None)
            if field_ == "max_tokens":  # its newer name
                body["max_completion_tokens"] = value
        reply, think, calls = Reply(), HiddenBlocks(), {}
        wait, now = PATIENCE.get(task, 30), asyncio.get_running_loop().time
        # Some services send "still working" lines for minutes, so silence is timed on real data, not on the connection.
        async with asyncio.timeout(wait) as limit, self.http.stream("POST", provider["url"] + "/chat/completions", json=body,
                                                                    headers=self._headers(provider), timeout=httpx.Timeout(wait, connect=3)) as r:
            await self._raise_for_status(r)
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                limit.reschedule(now() + wait)
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                data = json.loads(chunk)
                if data.get("error"):
                    raise LLMError(str(data["error"]))
                if data.get("usage"):
                    reply.usage = {"prompt": data["usage"].get("prompt_tokens", 0),
                                   "completion": data["usage"].get("completion_tokens", 0)}
                for choice in data.get("choices") or []:
                    delta = choice.get("delta") or {}
                    text = think.feed(delta.get("content") or "")
                    reply.content += text
                    emit(text)
                    for c in delta.get("tool_calls") or []:
                        alive()
                        slot = calls.setdefault(c.get("index", 0), {"id": "", "name": "", "args": "", "extra": None})
                        slot["id"] = c.get("id") or slot["id"]
                        slot["extra"] = c.get("extra_content") or slot["extra"]
                        fn = c.get("function") or {}
                        slot["name"] = fn.get("name") or slot["name"]
                        slot["args"] += fn.get("arguments") or ""
        tail = think.feed("", final=True)
        reply.content += tail
        emit(tail)
        reply.tool_calls = [{"id": s["id"] or uuid.uuid4().hex[:10], "name": s["name"], "args": _args(s["args"]), **({"extra": s["extra"]} if s["extra"] else {})}
                            for _, s in sorted(calls.items()) if s["name"]]
        return reply

    @staticmethod
    async def _raise_for_status(response):
        if response.status_code >= 400:
            body = (await response.aread()).decode(errors="replace")[:300]
            code, wait = response.status_code, response.headers.get("retry-after", "")
            rest = 3600 if code == 429 and "per-day" in body else min(int(wait), 3600) if code == 429 and wait.isdigit() else 30 if code == 429 or code >= 500 else 600 if code in (401, 403, 404) else 0
            raise LLMError(f"HTTP {code} {body}", max(rest, 5) if rest else 0)

    async def close(self):
        await self.http.aclose()
