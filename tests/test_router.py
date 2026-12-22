import json

import httpx
import pytest
from conftest import ndjson, run

from jarvis.config import Config
from jarvis.db import DB
from jarvis.llm import LLM, HiddenBlocks, LLMError, text_tool_calls

TOOLS = [{"type": "function", "function": {"name": "window_list", "parameters": {}}}]


def make_llm(tmp_path, monkeypatch, handler, keys=("NVIDIA_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY")):
    monkeypatch.setattr("jarvis.llm.get_secret", lambda name: "k" if name in keys else "")
    return LLM(Config(tmp_path / "c.json"), DB(":memory:"), transport=httpx.MockTransport(handler))


def sse(*deltas, usage=None):
    lines = [f"data: {json.dumps({'choices': [{'delta': d}]})}" for d in deltas]
    if usage:
        lines.append(f"data: {json.dumps({'choices': [], 'usage': usage})}")
    return "\n\n".join(lines + ["data: [DONE]"])


def test_fallback_order_and_usage(tmp_path, monkeypatch):
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if request.url.host == "127.0.0.1":
            raise httpx.ConnectError("ollama is down")
        if request.url.host == "integrate.api.nvidia.com":
            return httpx.Response(500)
        return httpx.Response(200, text=sse({"content": "Hel"}, {"content": "lo"},
                                            usage={"prompt_tokens": 7, "completion_tokens": 2}))

    llm, tokens = make_llm(tmp_path, monkeypatch, handler), []
    reply = run(llm.chat([{"role": "user", "content": "hi"}], on_token=tokens.append))
    assert hosts == ["127.0.0.1", "integrate.api.nvidia.com", "api.groq.com"]
    assert (reply.provider, reply.content, "".join(tokens)) == ("groq", "Hello", "Hello")
    assert llm.usage_totals() == [{"provider": "groq", "calls": 1, "prompt": 7, "completion": 2}]


def test_plan_uses_the_big_cloud_model_and_providers_without_keys_are_skipped(tmp_path, monkeypatch):
    llm = make_llm(tmp_path, monkeypatch, lambda r: httpx.Response(200), keys=("OPENROUTER_API_KEY",))
    assert [n for n, _ in llm.chain("quick")] == ["ollama", "openrouter"]
    assert [n for n, _ in llm.chain("plan")] == ["openrouter", "ollama"]


def test_ollama_stream_with_tool_call(tmp_path, monkeypatch):
    def handler(request):
        body = json.loads(request.content)
        assert body["think"] is False and body["options"]["num_ctx"] >= 8192
        return httpx.Response(200, text=ndjson(
            {"message": {"content": "", "tool_calls": [{"function": {"name": "window_list", "arguments": {}}}]}},
            {"done": True, "prompt_eval_count": 5, "eval_count": 1, "message": {"content": ""}}))

    reply = run(make_llm(tmp_path, monkeypatch, handler).chat([{"role": "user", "content": "x"}], tools=TOOLS))
    assert reply.tool_calls[0]["name"] == "window_list" and reply.usage == {"prompt": 5, "completion": 1}


def test_split_streamed_tool_arguments_are_joined(tmp_path, monkeypatch):
    def handler(request):
        return httpx.Response(200, text=sse(
            {"tool_calls": [{"index": 0, "id": "a", "function": {"name": "app_launch", "arguments": '{"na'}}]},
            {"tool_calls": [{"index": 0, "function": {"arguments": 'me": "paint"}'}}]}))

    llm = make_llm(tmp_path, monkeypatch, handler)
    llm.cfg["providers"]["ollama"]["enabled"] = False
    assert run(llm.chat([{"role": "user", "content": "x"}])).tool_calls == [
        {"id": "a", "name": "app_launch", "args": {"name": "paint"}}]


def test_nothing_configured_says_so(tmp_path, monkeypatch):
    llm = make_llm(tmp_path, monkeypatch, lambda r: httpx.Response(200), keys=())
    llm.cfg["providers"]["ollama"]["enabled"] = False
    with pytest.raises(LLMError, match="run setup"):
        run(llm.chat([{"role": "user", "content": "x"}]))


def test_hidden_blocks_across_chunks():
    f = HiddenBlocks()
    out = "".join(f.feed(c) for c in ["a<th", "ink>secret</thi", "nk>b<tool_", "call>x</tool_call>c <"])
    assert out + f.feed("", final=True) == "abc <"


def test_tool_call_written_as_text():
    calls = text_tool_calls("<tool_call>\n<function=window_list>", TOOLS)
    assert [c["name"] for c in calls] == ["window_list"]
    assert text_tool_calls("<tool_call><function=powershell_run>", TOOLS) == []  # not offered
    assert text_tool_calls("The page says <tool_call><function=window_list>", TOOLS) == []  # quoted text
