import asyncio
import os

import pytest
from conftest import run

from jarvis.bus import ActionError, Context, Denied, Tier
from jarvis.config import ROOT, redact
from jarvis.guard import is_protected, is_sensitive, write_risk


def test_protected_and_sensitive_paths(tmp_path):
    windir = os.environ["SystemRoot"]
    for path in (windir + r"\System32\x.txt", windir.lower() + r"\notepad.exe", "C:\\", str(ROOT / "jarvis" / "guard.py"),
                 str(tmp_path) + "\\.." * 12 + r"\Windows\a.txt", windir + ".\\a.txt",
                 windir + "\\System32\\x.txt. . ", r"C:\PROGRA~1\new-file.txt", r"\\?\C:\Windows\x", "C:/Windows/x"):
        assert is_protected(path), path
    assert not is_protected(str(tmp_path / "notes.txt"))
    for path in (r"~\.ssh\id_rsa", r"C:\p\.env", r"C:\p\server.pem", r"C:\x\User Data\Default\Login Data"):
        assert is_sensitive(path), path
    assert write_risk(str(tmp_path / "run.bat"))[0] == Tier.DESTRUCTIVE
    assert write_risk(str(tmp_path / "notes.txt")) is None


def test_destructive_needs_approval_and_runs_once(make, tmp_path):
    target = tmp_path / "keep.txt"
    target.write_text("old")

    async def go():
        async with make() as h:
            with pytest.raises(Denied):
                await h.run("file_create", path=str(target), content="new")  # overwrite, refused
            assert target.read_text() == "old"
            h.approve = True
            await h.run("file_create", path=str(target), content="new")
            assert target.read_text() == "new"
            assert [c["tier"] for c in h.seen("confirm")] == ["DESTRUCTIVE", "DESTRUCTIVE"]
            rows = h.app.db.query("SELECT decision FROM audit WHERE action='file_create' ORDER BY id")
            assert [r["decision"] for r in rows] == ["denied", "allowed"]

    run(go())


def test_low_risk_is_automatic_until_outside_content_is_read(make, tmp_path):
    async def go():
        async with make() as h:
            await h.run("file_create", path=str(tmp_path / "a.txt"))
            assert not h.seen("confirm")
            ctx = Context(tainted=True)
            with pytest.raises(Denied):
                await h.app.bus.request("file_create", {"path": str(tmp_path / "b.txt")}, ctx=ctx)
            with pytest.raises(Denied):  # a new address after reading outside text could leak data
                await h.app.bus.request("web_read", {"url": "https://example.com/?d=secret"}, ctx=ctx)
            await h.app.bus.request("reminder_add", {"text": "stretch", "in_minutes": 5}, ctx=ctx)

    run(go())


def test_no_answer_means_no(make):
    async def go():
        async with make() as h:
            h.approve = None  # nobody answers
            with pytest.raises(Denied):
                await h.run("powershell_run", command="echo hi")

    run(go())


def test_voice_needs_the_word_confirm_for_destructive(make):
    async def go():
        async with make() as h:
            h.approve = None
            task = asyncio.create_task(h.run("powershell_run", command="echo approved-by-voice"))
            while not h.app.guard.pending:
                await asyncio.sleep(0.01)
            assert not h.app.guard.answer_text("yes", voice=True)
            assert not h.app.guard.answer_text("To approve, say confirm. Otherwise, say no.", voice=True)
            assert h.app.guard.answer_text("Confirm.", voice=True)
            assert "approved-by-voice" in await task

    run(go())


def test_kill_switch_cancels_work_and_blocks_more(make):
    async def go():
        async with make() as h:
            h.approve = True
            slow = asyncio.create_task(h.run("powershell_run", command="Start-Sleep 30; echo late"))
            while not h.app.guard.procs:
                await asyncio.sleep(0.05)
            proc = next(iter(h.app.guard.procs))
            await asyncio.to_thread(h.app.guard.trip, "test")  # from another thread, like the hotkey
            with pytest.raises((Denied, ActionError)):
                await asyncio.wait_for(slow, 10)
            await asyncio.to_thread(proc.wait, 5)  # killed, not left to finish its 30 s sleep
            for _ in range(100):  # the worker thread drops it from the list just after
                if not h.app.guard.procs:
                    break
                await asyncio.sleep(0.05)
            assert not h.app.guard.procs
            with pytest.raises(Denied):
                await h.run("system_status")
            assert h.app.submit("open notepad") is not None
            await asyncio.sleep(0.1)
            assert "kill switch" in h.seen("reply")[-1]["text"].lower()
            h.app.guard.rearm()
            assert "CPU" in await h.run("system_status")

    run(go())


def test_only_one_confirmation_and_no_action_slips_past_it(make, tmp_path):
    async def go():
        async with make() as h:
            h.approve = None
            a = asyncio.create_task(h.run("powershell_run", command="echo one"))
            while not h.app.guard.pending:
                await asyncio.sleep(0.01)
            b = asyncio.create_task(h.run("file_create", path=str(tmp_path / "c.txt")))  # normally automatic
            await asyncio.sleep(0.2)
            assert not b.done() and not (tmp_path / "c.txt").exists()
            for cid in list(h.app.guard.pending):
                h.app.guard.answer(cid, False)
            with pytest.raises(Denied):
                await a
            await b

    run(go())


def test_secrets_are_redacted(make):
    fake = "nvapi-" + "A1b2C3d4" * 4
    assert fake not in redact(f"key is {fake} and Bearer abcdefabcdefabcdef123")

    async def go():
        async with make() as h:
            await h.run("memory_remember", text=f"my key is {fake}")
            dump = str(h.app.db.query("SELECT payload FROM messages")) + str(h.app.db.query("SELECT * FROM audit"))
            assert fake not in dump
            assert fake not in await h.run("memory_recall", query="key")

    run(go())
