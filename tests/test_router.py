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
    cfg = Config(tmp_path / "c.json")
    for task in ("quick", "plan"):
        cfg["routes"][task] = ["nim", "gemini", "groq", "freellmapi", "custom", "openrouter", "sambanova", "cohere", "ollama"]
    return LLM(cfg, DB(":memory:"), transport=httpx.MockTransport(handler))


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
    assert llm.usage_totals() == [{"provider": "groq", "label": "Groq", "calls": 1, "prompt": 7, "completion": 2, "calls_today": 1, "today": 9, "month": 9}]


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


def test_a_service_of_their_own_is_added_only_when_it_answers(tmp_path, monkeypatch):
    asked, store = [], {}

    def handler(request):
        key, path = request.headers.get("authorization", ""), request.url.path
        asked.append(path)
        if request.url.host != "api.mine.test":
            return httpx.Response(200, text=sse({"content": "from the others"}))
        if not path.startswith("/v1/"):
            return httpx.Response(404, text="not here")
        if key != "Bearer secret-key-123":
            return httpx.Response(401, text="bad key secret-key-999")
        if path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "big-one"}, {"id": "small-one"}, {"id": "whisper-1"}]})
        body = json.loads(request.content)
        if body["model"] != "small-one":
            return httpx.Response(404, text="no such model")
        for field in ("stream_options", "max_tokens"):  # it is as strict as some are
            if field in body:
                return httpx.Response(422, text=f"{field}: extra inputs are not permitted")
        assert body["max_completion_tokens"]
        return httpx.Response(200, text=sse({"content": "ready"}))

    async def go():
        llm = make_llm(tmp_path, monkeypatch, handler)
        monkeypatch.setattr("jarvis.llm.get_secret", lambda name: store.get(name, "k" if name == "GROQ_API_KEY" else ""))
        monkeypatch.setattr("jarvis.llm.set_secret", lambda name, value: store.update({name: value}) if value else store.pop(name, None))
        before = llm.chain("quick")
        for name, key, model, why in (("Mine", "secret-key-999", "small-one", "refused"), ("Mine", "secret-key-123", "gone", "doesn't know that model"), ("Mine", "secret-key-123", "", "pick one"),
                                      ("!!", "k", "m", "a name"), ("groq", "k", "m", "already one")):
            ok, detail, models = await llm.add(name, "https://api.mine.test", key, model)
            assert not ok and why in detail, detail
            assert llm.chain("quick") == before and not store and not [n for n in llm.cfg["providers"] if n.startswith("own_")]  # nothing stays behind
        assert models == [] and (await llm.add("Mine", "https://api.mine.test", "secret-key-123", ""))[2] == ["big-one", "small-one"]
        ok, detail, _ = await llm.add("Mine", "https://api.mine.test", "secret-key-123", "small-one")
        assert ok and llm.cfg["providers"]["own_mine"]["url"] == "https://api.mine.test/v1" and store == {"OWN_KEY_MINE": "secret-key-123"}
        assert ("own_mine", "small-one") in llm.chain("quick") and ("own_mine", "small-one") in llm.chain("plan") and "own_mine" not in dict(llm.chain("vision"))
        assert "secret-key" not in (tmp_path / "c.json").read_text() and Config(tmp_path / "c.json")["providers"]["own_mine"]["model"] == "small-one"  # after a restart too
        assert not (await llm.add("mine", "https://api.mine.test", "", "x"))[0]
        assert await llm.use("mine") == ("own_mine", "") and llm.now()["label"] == "Mine"
        asked.clear()
        assert (await llm.chat([{"role": "user", "content": "hi"}])).provider == "own_mine" and len(asked) == 1  # it remembers what this service can't take
        await llm.remove("own_mine")
        assert not store and llm.cfg["prefer"]["provider"] == "" and llm.chain("quick") == before
    run(go())


def test_a_second_account_at_a_known_service_is_treated_like_the_first(tmp_path, monkeypatch):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, text=sse({"content": "ready"}))
    llm = make_llm(tmp_path, monkeypatch, handler)
    llm.cfg.update_from({"providers": {"own_two": {"name": "NVIDIA 2", "url": llm.cfg["providers"]["nim"]["url"], "model": "m"}, "own_x": {"name": "X", "url": "https://x.test/v1", "model": "m"}}})
    for name in ("own_two", "own_x"):
        run(llm.chat([{"role": "user", "content": "hi"}], exactly=(name, "m")))
        llm.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert bodies[0]["chat_template_kwargs"] == {"enable_thinking": False} and "chat_template_kwargs" not in bodies[1]


def test_a_daily_limit_hands_over_to_the_others(tmp_path, monkeypatch):
    told = []

    async def go():
        llm = make_llm(tmp_path, monkeypatch, lambda r: httpx.Response(200, text=sse({"content": "hello"}, usage={"prompt_tokens": 60, "completion_tokens": 0})), keys=("GROQ_API_KEY", "GEMINI_API_KEY"))
        llm.publish = lambda kind, data, src: kind == "alert" and told.append(data["title"])
        llm.cfg["providers"]["ollama"]["enabled"] = False
        llm.db.insert("usage", ts=time.time() - 2 * 86400, provider="gemini", model="m", task="quick", prompt_tokens=5000, completion_tokens=0)  # another day doesn't count
        llm.cfg.update_from({"providers": {"gemini": {"limit": 100}}})
        ask = lambda: llm.chat([{"role": "user", "content": "hi"}])
        assert [(await ask()).provider for _ in range(4)] == ["gemini", "gemini", "groq", "groq"] and told == ["Daily limit reached"]
        assert llm.spent("gemini") == 120 and llm.usage_totals()[0]["today"] == 120 and {r["provider"]: r["month"] for r in llm.usage_totals()}["gemini"] == 5120
        days = llm.usage_days()
        assert len(days) == 14 and days[-1]["tokens"] == 240 and days[-1]["calls"] == 4 and days[-3]["tokens"] == 5000 and days[-2]["tokens"] == 0
        with pytest.raises(LLMError, match="daily limit you set"):
            await llm.use("gemini")
        llm.cfg.update_from({"providers": {"groq": {"limit": 1}}})
        with pytest.raises(LLMError, match="daily limit you set"):
            await ask()
        llm._day = 1.0  # a new day: counted afresh from the log
        assert llm.spent("gemini") == 120
    run(go())
