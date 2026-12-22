"""One interface over Ollama (native API) and OpenAI-compatible providers, with fallback."""
import json
import re
import time
import uuid
from dataclasses import dataclass, field

import httpx

from .config import get_secret, redact

LABELS = {"ollama": "Ollama (local)", "nim": "NVIDIA NIM", "groq": "Groq", "openrouter": "OpenRouter"}


class LLMError(Exception):
    pass


@dataclass
class Reply:
    content: str = ""
    tool_calls: list = field(default_factory=list)  # {"id", "name", "args": dict}
    provider: str = ""
    model: str = ""
    usage: dict = field(default_factory=dict)

    def as_message(self) -> dict:
        msg = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                  "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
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


class LLM:
    def __init__(self, cfg, db, publish=lambda *a: None, transport=None):
        self.cfg, self.db, self.publish = cfg, db, publish
        self.http = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(120, connect=4))

    def available(self, name: str) -> bool:
        p = self.cfg["providers"].get(name)
        return bool(p and p["enabled"] and (not p["key"] or get_secret(p["key"])))

    def chain(self, task: str) -> list[tuple[str, str]]:
        models = self.cfg["models"].get(task, {})
        return [(n, models[n]) for n in self.cfg["routes"].get(task, []) if models.get(n) and self.available(n)]

    async def chat(self, messages, tools=None, task="quick", on_token=None, images=None, max_tokens=0) -> Reply:
        errors, emitted = [], False

        def emit(text):
            nonlocal emitted
            if text and on_token:
                emitted = True
                on_token(text)

        for name, model in self.chain(task):
            provider = self.cfg["providers"][name]
            call = self._ollama if provider["kind"] == "ollama" else self._openai
            try:
                reply = await call(name, provider, model, messages, tools, task, emit, images,
                                   max_tokens or (1024 if task == "quick" else 4096))
                if not reply.content.strip() and not reply.tool_calls and max_tokens != 1:
                    raise LLMError("empty reply")
            except (httpx.HTTPError, LLMError, KeyError, ValueError) as e:
                errors.append(f"{LABELS.get(name, name)}: {redact(str(e))[:200] or type(e).__name__}")
                if emitted:  # half an answer is on screen; switching models now would garble it
                    break
                continue
            reply.provider, reply.model = name, model
            if not reply.usage:
                reply.usage = {"prompt": len(json.dumps(messages)) // 4, "completion": len(reply.content) // 4}
            self.db.insert("usage", ts=time.time(), provider=name, model=model, task=task,
                           prompt_tokens=reply.usage["prompt"], completion_tokens=reply.usage["completion"])
            self.publish("usage", {"provider": name, "model": model, **reply.usage}, "llm")
            return reply
        raise LLMError("No language model answered. " + ("; ".join(errors) if errors else
                       "None is configured: run setup to add a key or install Ollama."))

    def usage_totals(self) -> list[dict]:
        return self.db.query("SELECT provider, COUNT(*) calls, SUM(prompt_tokens) prompt, "
                             "SUM(completion_tokens) completion FROM usage GROUP BY provider")

    async def _ollama(self, name, provider, model, messages, tools, task, emit, images, max_tokens) -> Reply:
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
                "keep_alive": "30m", "options": {"num_ctx": 12288, "temperature": 0.3, "num_predict": max_tokens}}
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
                    reply.tool_calls.append({"id": uuid.uuid4().hex[:10], "name": c["function"]["name"],
                                             "args": _args(c["function"].get("arguments"))})
                if data.get("done"):
                    reply.usage = {"prompt": data.get("prompt_eval_count", 0), "completion": data.get("eval_count", 0)}
        reply.tool_calls = reply.tool_calls or text_tool_calls(raw, tools)
        return reply

    async def _openai(self, name, provider, model, messages, tools, task, emit, images, max_tokens) -> Reply:
        if images:
            last = messages[-1]
            content = [{"type": "text", "text": last["content"]}] + [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{i}"}} for i in images]
            messages = [*messages[:-1], {**last, "content": content}]
        body = {"model": model, "messages": messages, "stream": True, "temperature": 0.3,
                "max_tokens": max_tokens, "stream_options": {"include_usage": True}}
        if tools:
            body["tools"] = tools
        if name == "nim" and task == "quick":
            body["chat_template_kwargs"] = {"enable_thinking": False}
        headers = {"Authorization": f"Bearer {get_secret(provider['key'])}"} if provider["key"] else {}
        reply, think, calls = Reply(), HiddenBlocks(), {}
        async with self.http.stream("POST", provider["url"] + "/chat/completions", json=body, headers=headers) as r:
            await self._raise_for_status(r)
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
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
                        slot = calls.setdefault(c.get("index", 0), {"id": "", "name": "", "args": ""})
                        slot["id"] = c.get("id") or slot["id"]
                        fn = c.get("function") or {}
                        slot["name"] = fn.get("name") or slot["name"]
                        slot["args"] += fn.get("arguments") or ""
        tail = think.feed("", final=True)
        reply.content += tail
        emit(tail)
        reply.tool_calls = [{"id": s["id"] or uuid.uuid4().hex[:10], "name": s["name"], "args": _args(s["args"])}
                            for _, s in sorted(calls.items()) if s["name"]]
        return reply

    @staticmethod
    async def _raise_for_status(response):
        if response.status_code >= 400:
            body = (await response.aread()).decode(errors="replace")[:300]
            raise LLMError(f"HTTP {response.status_code} {body}")

    async def close(self):
        await self.http.aclose()
