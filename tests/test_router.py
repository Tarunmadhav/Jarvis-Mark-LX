import asyncio
import json
import time

import httpx
import pytest
from conftest import ndjson, run

from jarvis import llm as llm_module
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
    assert hosts == ["integrate.api.nvidia.com", "api.groq.com"]
    assert (reply.provider, reply.content, "".join(tokens)) == ("groq", "Hello", "Hello")
    assert llm.usage_totals() == [{"provider": "groq", "calls": 1, "prompt": 7, "completion": 2}]


def test_plan_uses_the_big_cloud_model_and_providers_without_keys_are_skipped(tmp_path, monkeypatch):
    llm = make_llm(tmp_path, monkeypatch, lambda r: httpx.Response(200), keys=("OPENROUTER_API_KEY",))
    assert [n for n, _ in llm.chain("quick")] == ["openrouter", "ollama"]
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


def test_a_silent_cloud_model_is_given_up_on_quickly(tmp_path, monkeypatch):
    asked = []

    def handler(request):
        asked.append((request.url.host, request.extensions["timeout"]["read"]))
        if "nvidia" in request.url.host:
            raise httpx.ReadTimeout("silence")
        return httpx.Response(200, text=sse({"content": "Here."}))

    llm = make_llm(tmp_path, monkeypatch, handler)
    for _ in range(2):
        assert run(llm.chat([{"role": "user", "content": "hi"}])).content == "Here."
    assert asked == [("integrate.api.nvidia.com", 8), ("api.groq.com", 8), ("api.groq.com", 8)]  # and it rests before being tried again


def test_a_model_that_only_says_still_working_is_given_up_on(tmp_path, monkeypatch):
    class Busy(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(200):
                yield b": still working\n\n"
                await asyncio.sleep(0.02)

    def handler(request):
        return httpx.Response(200, stream=Busy()) if "nvidia" in request.url.host else httpx.Response(200, text=sse({"content": "Here."}))

    monkeypatch.setitem(llm_module.PATIENCE, "quick", 0.2)
    started = time.monotonic()
    reply = run(make_llm(tmp_path, monkeypatch, handler).chat([{"role": "user", "content": "hi"}]))
    assert reply.provider == "groq" and time.monotonic() - started < 2


ALL = ("NVIDIA_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY")


def test_a_slow_service_is_overtaken_by_the_next_one_and_only_one_speaks(tmp_path, monkeypatch):
    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(0.4)
            yield sse({"content": "Late."}).encode()

    def handler(request):
        return httpx.Response(200, stream=Slow()) if "nvidia" in request.url.host else httpx.Response(200, text=sse({"content": "Quick."}))

    monkeypatch.setitem(llm_module.HEAD_START, "quick", 0.05)
    llm, tokens = make_llm(tmp_path, monkeypatch, handler), []
    reply = run(llm.chat([{"role": "user", "content": "hi"}], on_token=tokens.append))
    assert reply.provider == "groq" and tokens == ["Quick."]
    assert not llm.resting  # slow once is no reason to skip it next time


def test_switching_models_by_name(tmp_path, monkeypatch):
    asked = []

    def handler(request):
        if request.url.path.endswith("/models"):
            names = {"api.groq.com": ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "whisper-large-v3"]}.get(request.url.host, ["models/gemini-helium"])
            return httpx.Response(200, json={"data": [{"id": n} for n in names]})
        asked.append((request.url.host, json.loads(request.content)["model"]))
        if "nvidia" in request.url.host and len(asked) > 3:
            return httpx.Response(401, text="bad key")
        return httpx.Response(200, text=sse({"content": "ready"}))

    async def go():
        llm = make_llm(tmp_path, monkeypatch, handler, keys=ALL)
        first = llm.now()["provider"]
        assert await llm.use("Gemini") == ("gemini", "") and llm.chain("plan")[0] == ("gemini", "gemini-helium")
        assert await llm.use("GPT OSS 120 billion on Grok") == ("groq", "openai/gpt-oss-120b")
        assert Config(tmp_path / "c.json")["prefer"]["model"] == "openai/gpt-oss-120b"  # and it is remembered
        for said, why in (("whisper large", "can.t find a model"), ("Cohere", "isn't set up yet"), ("flying unicorn", "can't find a model")):
            with pytest.raises(LLMError, match=why):
                await llm.use(said)
        assert llm.now()["model"] == "openai/gpt-oss-120b"
        assert await llm.find("openrouter: nvidia/nemotron:free") == ("openrouter", "nvidia/nemotron:free")
        assert (await llm.find("GPT OSS 20B from Groq"))[1] == "openai/gpt-oss-20b"
        await llm.use("nvidia")
        with pytest.raises(LLMError):  # it no longer answers, so nothing changes
            await llm.use("nvidia")
        assert await llm.use("automatic") == ("", "") and llm.now()["provider"] == first
    run(go())
    assert asked[0][0] == "generativelanguage.googleapis.com"


def test_tool_calls_travel_between_services(tmp_path, monkeypatch):
    """Google wants its own mark back with every tool call; the others refuse a request that has one."""
    sent = {}

    def handler(request):
        sent[request.url.host] = json.loads(request.content)["messages"]
        return httpx.Response(200, text=sse({"tool_calls": [{"index": 0, "id": "a", "extra_content": {"google": {"thought_signature": "S"}},
                                                             "function": {"name": "window_list", "arguments": "{}"}}]}))

    async def go():
        llm = make_llm(tmp_path, monkeypatch, handler, keys=ALL)
        reply = await llm.chat([{"role": "user", "content": "x"}], tools=TOOLS, exactly=("gemini", "g"))
        other = {"role": "assistant", "content": "", "tool_calls": [{"id": "b", "type": "function", "function": {"name": "window_list", "arguments": "{}"}}]}
        for who in ("gemini", "groq"):
            await llm.chat([other, reply.as_message()], tools=TOOLS, exactly=(who, "m"))
    run(go())
    marks = [m["tool_calls"][0].get("extra_content") for m in sent["generativelanguage.googleapis.com"]]
    assert marks == [{"google": {"thought_signature": "skip_thought_signature_validator"}}, {"google": {"thought_signature": "S"}}]
    assert not any("extra_content" in m["tool_calls"][0] for m in sent["api.groq.com"])


def test_an_untouched_order_of_services_gets_the_new_ones(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"version": 2, "routes": {"quick": ["nim", "groq", "openrouter", "ollama"], "plan": ["groq", "ollama"]}}))
    cfg = Config(path)
    assert "gemini" in cfg["routes"]["quick"] and cfg["routes"]["plan"] == ["groq", "ollama"]


def test_the_local_model_keeps_everything_here_when_it_is_chosen(tmp_path, monkeypatch):
    hosts = []

    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(0.3)
            raise httpx.ReadError("it crashed")
            yield b""

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(200, stream=Slow())

    monkeypatch.setitem(llm_module.HEAD_START, "quick", 0.02)
    llm = make_llm(tmp_path, monkeypatch, handler, keys=ALL)
    llm.cfg["prefer"]["provider"] = "ollama"
    for task in ("quick", "plan"):
        with pytest.raises(LLMError):
            run(llm.chat([{"role": "user", "content": "my secret"}], task=task))
    assert set(hosts) == {"127.0.0.1"}


def test_a_service_picked_by_name_gets_more_time_before_another_steps_in(tmp_path, monkeypatch):
    class Slow(httpx.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.sleep(0.2)
            yield sse({"content": "Mine."}).encode()

    def handler(request):
        return httpx.Response(200, stream=Slow()) if "google" in request.url.host else httpx.Response(200, text=sse({"content": "Other."}))

    monkeypatch.setitem(llm_module.HEAD_START, "quick", 0.1)
    llm = make_llm(tmp_path, monkeypatch, handler, keys=ALL)
    llm.cfg["prefer"]["provider"] = "gemini"
    assert run(llm.chat([{"role": "user", "content": "hi"}])).content == "Mine."
