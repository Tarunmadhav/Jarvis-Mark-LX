"""The movie features, each against real Windows, real models or a stand-in for the service it talks to."""
import asyncio
import base64
import json
import os
import subprocess
import time
from datetime import datetime, timedelta

import httpx
import numpy as np
import psutil
import pytest
from conftest import run
from test_agents import ScriptedLLM

from jarvis import keys
from jarvis.agents import google, home, lab, media, monitor
from jarvis.bus import ActionError, Denied, Tier
from jarvis.config import DEFAULTS, Config
from jarvis.llm import Reply


# -- camera, scanning and faces ------------------------------------------------------------------------
class Lens:
    released = False

    def __init__(self, image):
        self.image = image

    def read(self):
        return True, self.image

    def release(self):
        self.released = True


def picture(text="ARC REACTOR MARK 7"):
    import cv2
    image = np.full((480, 900, 3), 255, np.uint8)
    cv2.putText(image, text, (40, 250), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (0, 0, 0), 4)
    return image


def test_scanning_names_the_object_and_reads_the_text_and_stays_on_this_pc(make):
    class Eyes(ScriptedLLM):
        async def chat(self, messages, **kw):
            self.kw = kw
            return Reply(content="It's a label for a small reactor.")

    async def go():
        eyes = Eyes()
        async with make(llm=eyes) as h:
            h.app.camera.grab = lambda why: picture()
            out = await h.run("camera_scan")
            assert "small reactor" in out and "REACTOR" in out.upper().split("READS:")[1]
            assert eyes.kw["only"] == ("ollama",) and base64.b64decode(eyes.kw["images"][0])[:2] == b"\xff\xd8"

    run(go())


def test_camera_light_is_reported_and_the_kill_switch_puts_it_out(make, monkeypatch):
    lens = Lens(picture())

    async def go():
        async with make() as h:
            camera = h.app.camera

            def opened(why):
                camera.device = lens
                camera.users.add(why)
                camera._announce()

            monkeypatch.setattr(camera, "_open", opened)
            await h.run("gestures", on=True)
            await asyncio.sleep(0.3)
            assert h.seen("camera")[-1] == {"on": True, "why": ["gestures"]} and h.seen("camera_frame")
            await asyncio.to_thread(h.app.guard.trip, "test")
            await asyncio.sleep(0.1)
            assert lens.released and camera.device is None and h.seen("camera")[-1]["on"] is False
            count = len(h.seen("camera_frame"))
            await asyncio.sleep(0.2)
            assert len(h.seen("camera_frame")) == count
            with pytest.raises(Denied):
                await h.run("gestures", on=True)

    run(go())


def test_faces_need_consent_strangers_stay_unnamed_and_one_click_deletes(make):
    def face(seed):
        v = np.random.default_rng(seed).standard_normal(128).astype(np.float32)
        return v / np.linalg.norm(v)

    async def go():
        async with make() as h:
            camera, view = h.app.camera, [face(1)]
            camera.grab, camera._embeddings = lambda why: None, lambda image: list(view)
            with pytest.raises(Denied):
                await h.run("face_enroll", name="Asha")
            assert not h.app.db.query("SELECT * FROM faces")
            h.approve = True
            await h.run("face_enroll", name="Asha")
            assert "Asha" in await h.run("face_identify")
            view[:] = [face(2)]
            assert await h.run("face_identify") == "Nobody I've been introduced to."
            view[:] = [face(1), face(2)]
            assert "haven't been introduced" in await h.run("face_identify")
            with pytest.raises(ActionError, match="more than one"):
                await h.run("face_enroll", name="Crowd")
            row = h.app.db.query("SELECT consent, embedding FROM faces")[0]
            assert "confirmed" in row["consent"]
            assert camera.wipe_faces() == "All face data is gone." and not h.app.db.query("SELECT * FROM faces")
            files = b"".join(p.read_bytes() for p in __import__("pathlib").Path(h.app.db.query("PRAGMA database_list")[0]["file"]).parent.glob("test.db*"))
            assert row["embedding"] not in files  # overwritten, not only unlisted
            h.approve = False
            with pytest.raises(Denied):
                await h.run("face_identify")

    run(go())


def test_face_models_tell_a_blank_wall_from_a_person(make):
    async def go():
        async with make() as h:
            assert h.app.camera._embeddings(picture()) == []

    run(go())


# -- maths, simulation, 3D, sandbox -------------------------------------------------------------------------
def test_maths_plots_and_simulations(make):
    async def go():
        async with make() as h:
            assert await h.run("math_solve", expression="x^2 - 5x + 6 = 0") == "[2, 3]"
            assert await h.run("math_solve", expression="sin(x)*x", operation="differentiate") == "x*cos(x) + sin(x)"
            assert await h.run("math_solve", expression="x^2", operation="integrate", low="0", high="3") == "9"
            assert await h.run("math_solve", expression="15% ".replace("%", "/100") + "* 240", operation="evaluate") in ("36", "36.0000000000000")
            assert "x" in await h.run("math_solve", expression="x + y = 10; x - y = 2")
            await h.run("math_plot", expression="sin(x); 1/x", low=-3, high=3)
            plot = h.seen("plot")[-1]
            assert [s["name"] for s in plot["series"]] == ["sin(x)", "1/x"] and len(plot["series"][0]["x"]) == 400
            out = await h.run("simulate", equations=["h' = v", "v' = -9.81"], start=["h = 100", "v = 0"], seconds=2)
            assert abs(h.seen("plot")[-1]["series"][0]["y"][-1] - (100 - 0.5 * 9.81 * 4)) < 0.01 and "h ends at 80.38" in out
            for bad in ("__import__('os').system('calc')", "().__class__", "open('x')", "exec(1)", "x.y"):
                with pytest.raises(ActionError):
                    await h.run("math_solve", expression=bad)

    run(go())


def test_schematics_open_and_follow_spoken_commands(make, tmp_path):
    async def go():
        async with make() as h:
            await h.app.orchestrator.handle("show me the schematic")
            assert h.seen("model")[-1]["kind"] == "reactor"
            part = tmp_path / "gear.stl"
            part.write_text("solid g\nendsolid g\n")
            await h.run("model_open", path=str(part))
            assert h.seen("model")[-1]["name"] == "gear" and h.app.lab.model == part
            for said, operation in (("rotate it left", "rotate"), ("explode the view", "explode"), ("zoom in", "zoom in"), ("section", "section")):
                await h.app.orchestrator.handle(said)
                assert h.seen("model_view")[-1]["operation"] == operation
            assert h.seen("model_view")[0]["amount"] == "left"
            with pytest.raises(ActionError):
                await h.run("model_open", path=str(tmp_path / "secrets.txt"))

    run(go())


def test_code_runs_sealed_off_from_the_pc(make, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("hidden")

    async def go():
        async with make() as h:
            assert await h.run("code_run", code="print(sum(range(101)))") == "5050"
            for attempt in (f"print(open({str(secret)!r}).read())", "import socket; socket.create_connection(('1.1.1.1', 53)); print('hidden')",
                            "import subprocess; print(subprocess.run('cmd /c echo hidden', shell=True, capture_output=True).stdout)",
                            "open('/py/x.txt', 'w'); print('hidden')"):
                out = await h.run("code_run", code=attempt)
                assert "ended with an error" in out and "hidden\n" not in out, out
            started = time.monotonic()
            assert "stopped after 1 seconds" in await asyncio.to_thread(h.app.lab._sandbox, "while True: pass", 1)
            assert time.monotonic() - started < 6

    run(go())


def test_code_is_written_tested_fixed_and_saved(make, tmp_path, monkeypatch):
    llm = ScriptedLLM(Reply(content="```python\nprint(1/0)\n```"), Reply(content="```python\nprint('works')\n```"))
    monkeypatch.setattr(lab, "resolve", lambda p: str(tmp_path))

    async def go():
        async with make(llm=llm) as h:
            out = await h.run("code_build", task="say it works", name="demo")
            assert "works" in out and (tmp_path / "Jarvis" / "demo.py").read_text() == "print('works')\n"
            assert "ZeroDivisionError" in llm.seen[1][-1]["content"]
            assert "ready" in await h.run("project_create", kind="python", name="Ship Log", folder=str(tmp_path))
            made = subprocess.run([os.sys.executable, str(tmp_path / "ship-log" / "main.py")], capture_output=True, text=True)
            assert made.stdout.strip() == "Hello from Ship Log"
            for kind in ("web", "node"):
                await h.run("project_create", kind=kind, name=kind, folder=str(tmp_path))
            assert json.loads((tmp_path / "node" / "package.json").read_text())["name"] == "node"
            with pytest.raises(Denied):
                await h.run("dev_setup", folder=str(tmp_path / "ship-log"), kind="python")

    run(go())


# -- diagnostics and threats ------------------------------------------------------------------------------------
def test_diagnostics_report_and_offer_a_fix_that_still_asks(make):
    async def go():
        async with make() as h:
            h.app.cfg["monitor"]["disk_warn"] = 1
            text = await h.run("diagnostics")
            shown = h.seen("diagnostics")[-1]
            assert shown["top"] and shown["free_gb"] and "gigabytes left" in text and "fix it" in text
            await h.app.orchestrator.handle("fix it")  # the offer; the Guard still asks before deleting anything
            assert h.seen("confirm")[-1]["action"] == "fix_run" and h.seen("reply")[-1]["text"] == "All right, I've left it alone."

    run(go())


def test_clearing_old_files_never_follows_a_link_or_touches_new_files(tmp_path):
    outside, root = tmp_path / "outside", tmp_path / "Temp"
    (root / "old").mkdir(parents=True)
    outside.mkdir()
    long_ago = time.time() - 9e5
    for path in (outside / "photo.jpg", root / "old" / "a.tmp", root / "b.tmp"):
        path.write_text("x")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "link"), str(outside)], check=True, capture_output=True)
    for path in (outside / "photo.jpg", root / "old" / "a.tmp"):
        os.utime(path, (long_ago, long_ago))
    real = os.lstat

    def aged(path):  # creation time cannot be set from Python
        s = real(path)
        return type("S", (), {"st_mode": s.st_mode, "st_mtime": s.st_mtime, "st_ctime": s.st_mtime, "st_atime": s.st_atime, "st_size": s.st_size, "st_file_attributes": s.st_file_attributes})

    monitor.os.lstat = aged
    try:
        freed, count = monitor.clear_old(str(root), 86400)
    finally:
        monitor.os.lstat = real
    assert count == 1 and not (root / "old" / "a.tmp").exists()
    assert (outside / "photo.jpg").exists() and (root / "b.tmp").exists()


def test_threat_watch_notices_what_changed(make, monkeypatch):
    async def go():
        async with make() as h:
            watch, startup, drives = h.app.sentinel, {"OneDrive": "a"}, {}
            watch.startup, watch.drives = lambda: dict(startup), lambda: dict(drives)
            await asyncio.to_thread(watch.baseline)
            watch.findings.clear()
            await asyncio.to_thread(watch.sweep)
            assert not [f for f in watch.findings if f["level"] != "info"]  # nothing changed, no noise
            startup.update(OneDrive="b", Updater="c")
            drives["E"] = "KINGSTON"
            await asyncio.to_thread(watch.sweep)
            assert {"New USB drive", "New startup program", "Startup program changed"} <= {f["title"] for f in watch.findings}

            class Link:
                status, pid, raddr = "ESTABLISHED", os.getpid(), type("A", (), {"ip": "8.8.8.8", "port": 4444})

            monkeypatch.setattr("psutil.net_connections", lambda kind: [Link])
            await asyncio.to_thread(watch._links)
            assert watch.findings[-1]["level"] == "critical"
            report = await h.run("threat_report")
            assert report.startswith("4 things") and report.index("talking to the internet") < report.index("Updater")  # worst first
            assert any(a["speak"] and a["level"] == "critical" for a in h.seen("alert"))

    run(go())


# -- home, scenes, brief ---------------------------------------------------------------------------------------------
def test_home_assistant_scenes_and_consent(make, monkeypatch):
    sent = []

    def fake(method, url, **kw):
        assert kw["headers"]["Authorization"] == "Bearer tok"
        sent.append((method, url.split("/api/")[1], kw.get("json")))
        return httpx.Response(200, json=[{"entity_id": "light.desk", "state": "off", "attributes": {"friendly_name": "Desk Lamp"}}])

    monkeypatch.setattr(home.httpx, "request", fake)
    monkeypatch.setattr(home, "get_secret", lambda name: "tok")

    async def go():
        async with make() as h:
            with pytest.raises(ActionError, match="isn't set up"):
                await h.run("home_list")
            h.app.cfg["home"]["url"] = "http://ha.local:8123"
            assert "Desk Lamp" in await h.run("home_list")
            with pytest.raises(Denied):
                await h.run("home_control", device="desk lamp", state="on")
            h.approve = True
            await h.run("home_control", device="desk lamp", state="on", brightness=40)
            assert sent[-1] == ("POST", "services/light/turn_on", {"entity_id": "light.desk", "brightness_pct": 40})
            played = []
            h.app.bus.providers["play"][0].actions["play"] = (h.app.bus.providers["play"][0].actions["play"][0], lambda query, service="": played.append(query) or "ok")
            await h.run("scene_save", name="Good evening", lights="on", music="lo-fi")
            reply = await h.app.orchestrator.handle("Good evening, Jarvis")
            assert "the lights and the music" in reply and "Sir" in reply and played == ["lo-fi"] and sent[-1][2] == {"entity_id": "all"}

    run(go())


def test_morning_brief_speaks_what_it_has_and_says_what_is_missing(make, monkeypatch):
    feed = b"<rss><channel><title>x</title><item><title>Ships return</title></item><item><title>Rain ahead</title></item></channel></rss>"
    monkeypatch.setattr(home.httpx, "get", lambda url, **kw: httpx.Response(200, content=feed, request=httpx.Request("GET", url)))

    async def go():
        async with make() as h:
            text = await h.app.orchestrator.handle("brief me")
            assert "Ships return; Rain ahead" in text and "CPU" in text and "left out calendar" in text and "Good " in text
            assert set(h.seen("brief")[-1]["cards"]) >= {"News", "This PC"}

    run(go())
    with pytest.raises(ValueError):
        home.headlines(b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', 3)


# -- phone -------------------------------------------------------------------------------------------------------------------
def test_phone_needs_the_code_and_gets_buttons_for_serious_things(make, monkeypatch):
    monkeypatch.setattr("jarvis.agents.remote.get_secret", lambda name: "123:abc")

    def text(who, words):
        return {"update_id": 1, "message": {"chat": {"id": who, "type": "private", "first_name": "T"}, "text": words}}

    async def go():
        async with make() as h:
            phone, sent = h.app.remote, []

            async def call(method, **params):
                sent.append((method, params))
                if method == "getUpdates":
                    await asyncio.sleep(30)
                return []

            phone._call = call
            messages = lambda: [p["text"] for m, p in sent if m == "sendMessage"]
            with pytest.raises(Denied):
                await h.run("remote_pair")
            await phone.receive(text(42, "system status"))
            assert not messages()  # a stranger hears nothing
            h.approve = True
            await h.run("remote_pair")
            await phone.receive(text(666, "000000" if phone.code != "000000" else "111111"))
            assert not h.app.cfg["remote"]["enabled"]
            await phone.receive(text(42, phone.code))
            assert h.app.cfg["remote"] == {"enabled": True, "chat_id": 42}
            for _ in range(300):
                if h.seen("remote"):
                    break
                await asyncio.sleep(0.02)
            assert h.seen("remote")[-1]["on"]  # the HUD shows the link is open
            await phone.receive(text(666, "system status"))
            assert len(messages()) == 1
            await phone.receive(text(42, "system status"))
            for _ in range(600):
                if len(messages()) == 2:
                    break
                await asyncio.sleep(0.02)
            assert "CPU" in messages()[1]
            h.approve = None  # nobody at the PC; the phone must answer
            await phone.receive(text(42, "clear the temp files"))
            for _ in range(100):
                if any("reply_markup" in p for _, p in sent):
                    break
                await asyncio.sleep(0.02)
            button = next(p for _, p in sent if "reply_markup" in p)["reply_markup"]["inline_keyboard"][0][1]["callback_data"]
            tap = lambda who: {"update_id": 2, "callback_query": {"id": "q", "from": {"id": who}, "data": button.replace("n:", "y:") if who == 666 else button}}
            await phone.receive(tap(666))
            assert h.app.guard.pending  # someone else's tap counts for nothing
            await phone.receive(tap(42))
            for _ in range(100):
                if any("left it alone" in m for m in messages()):
                    break
                await asyncio.sleep(0.02)
            assert any("left it alone" in m for m in messages())
            await phone.receive(text(42, "/kill"))
            await asyncio.sleep(1.2)
            assert h.app.guard.halted and h.seen("remote")[-1]["on"] is False

    run(go())


# -- Google ------------------------------------------------------------------------------------------------------------------------
def test_mail_calendar_and_drive_requests(make, monkeypatch):
    calls = []
    body = base64.urlsafe_b64encode("See you at three.".encode()).decode().rstrip("=")

    def fake(method, url, **kw):
        calls.append((method, url, kw.get("json")))
        if url.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "abc123"}]})
        if "/messages/abc123" in url:
            return httpx.Response(200, json={"snippet": "See you", "payload": {"headers": [{"name": "From", "value": "Asha <asha@example.com>"}, {"name": "Date", "value": "Mon, 21 Dec 2026 15:13:40 +0000"}, {"name": "Subject", "value": "Tea"}],
                                             "mimeType": "multipart/mixed", "parts": [{"mimeType": "text/plain", "body": {"data": body}}]}})
        if "drive" in url:
            return httpx.Response(200, json={"files": [{"name": "Plan.docx", "modifiedTime": "2026-12-01T10:00:00Z"}]})
        if method == "GET":
            return httpx.Response(200, json={"items": [{"start": {"dateTime": "2026-12-24T15:00"}, "summary": "Tea"}]})
        return httpx.Response(200, json={})

    monkeypatch.setattr(google.httpx, "request", fake)
    monkeypatch.setattr(google.GoogleAgent, "_headers", lambda self: {})

    async def go():
        async with make() as h:
            assert "Asha <asha@example.com>: Tea | " in await h.run("mail_search") and "[id abc123]" in await h.run("mail_search")
            assert "See you at three." in await h.run("mail_read", id="abc123")
            assert "Tea" in await h.run("calendar_list")
            assert "Plan.docx" in await h.run("drive_search", name="plan")
            await h.run("mail_draft", to="a@b.c", subject="Hi", body="There")
            assert calls[-1][1].endswith("/drafts")
            count = len(calls)
            with pytest.raises(Denied):
                await h.run("mail_send", to="a@b.c", subject="Hi", body="There")
            assert len(calls) == count
            h.approve = True
            assert await h.run("mail_send", to="a@b.c", subject="Hi", body="There") == "Sent to a@b.c."

    run(go())


def test_scenes_survive_a_restart(tmp_path):
    cfg = Config(tmp_path / "config.json")
    cfg["scenes"]["movie night"] = {"lights": "off", "music": "", "focus": True, "open": ["vlc"]}
    cfg.save()
    again = Config(tmp_path / "config.json")
    assert again["scenes"]["movie night"]["open"] == ["vlc"] and "good evening" in again["scenes"]


def test_process_list_matches_windows():
    mine = {pid: (name, memory) for pid, name, memory, _ in monitor.processes()}
    me = psutil.Process()
    assert mine[me.pid][0].lower() == me.name().lower() and abs(mine[me.pid][1] - me.memory_info().rss) < 30e6
    assert len(set(psutil.pids()) ^ set(mine)) < 15  # programs come and go between the two calls


def test_dates_are_said_like_a_person_says_them():
    today = datetime.now()
    assert google.when(today.date(), today.replace(hour=15, minute=30)) == "Today at 3:30 pm"
    assert google.when(today.date() + timedelta(1), today.replace(hour=9, minute=0)) == "Tomorrow at 9 am"
    assert str((today + timedelta(5)).day) in google.when((today + timedelta(5)).date())


def test_every_key_in_settings_has_a_check(monkeypatch):
    seen = []
    monkeypatch.setattr(keys.httpx, "get", lambda url, **kw: seen.append(url) or httpx.Response(200))
    monkeypatch.setattr(keys.httpx, "post", lambda url, **kw: seen.append(url) or httpx.Response(200))
    cfg = {**DEFAULTS, "home": {"url": "http://ha.local:8123/"}}
    for name, *_ in keys.SERVICES:
        if name != "PICOVOICE_ACCESS_KEY":
            assert keys.test(cfg, name, "123456:" + "a" * 35)[0], name
    assert "http://ha.local:8123/api/" in seen and len(seen) == len(keys.SERVICES) - 1
    ok, why = keys.test(cfg, "TELEGRAM_BOT_TOKEN", "../../evil")
    assert not ok and "evil" not in why


def test_media_keys_only_when_something_is_open(make, monkeypatch):
    assert asyncio.run(media.playing()) in (None, True, False)  # the real Windows call
    pressed = []
    monkeypatch.setattr(media.win32api, "keybd_event", lambda *a: pressed.append(a[0]))

    async def go():
        async with make() as h:
            for state, operation, says in ((True, "pause", "Paused."), (False, "resume", "Playing."), (True, "play", "It's already playing.")):
                monkeypatch.setattr(media, "playing", lambda state=state: asyncio.sleep(0, state))
                assert await h.run("media_control", operation=operation) == says
            assert len(pressed) == 4  # two presses, down and up
            monkeypatch.setattr(media, "playing", lambda: asyncio.sleep(0, None))
            with pytest.raises(ActionError, match="nothing is open"):
                await h.run("media_control", operation="pause")
    run(go())


def test_only_harmless_lookups_run_without_asking():
    from jarvis.agents.files import not_a_look
    for good in ("Get-NetAdapter", "Get-Process | Sort-Object -Property WS -Descending | Select-Object -First 5 Name, WS", "Get-ChildItem -Path 'D:\\My Music' -Recurse -File",
                 "get-ciminstance Win32_BIOS | Format-List *", "Get-Service | Where-Object Status -eq Running", 'Get-WinEvent -LogName System -MaxEvents 5'):
        assert not_a_look(good) == "", good
    for bad in ("Remove-Item x", "Get-Process | Stop-Process", "Get-Process; del x", "Get-Date\nRemove-Item x", "Get-Date & calc", "Get-Item (Remove-Item x)", "Get-Item $env:PATH",
                "Get-ChildItem env:", "Get-Item HKLM:\\SAM", "Get-ChildItem \\\\evil\\share", "Get-ChildItem //evil/share", "Get-ChildItem \\??\\UNC\\evil\\x", "Get-Content .env",
                "Get-Process -ComputerName evil", "Get-Process -C evil", "Get-Process \u2013ComputerName evil", "Get-CimInstance Win32_BIOS -CimSession x", "Get-Date > x", "Get-Credential",
                "Get-Process | % Kill", "Get-Process | ForEach-Object Kill", "Get-Process 'a | Remove-Item b'", "Get-CimInstance Win32_Process | Select-Object CommandLine", "",
                "Get-Date | Out-File x", "Get-Item `\nx", "Invoke-Expression x", "Get-Item @x", "Get-Item [x]", "Get-Item Microsoft.PowerShell.Core\\Registry::HKLM", "calc"):
        assert not_a_look(bad), bad


def test_a_filter_the_way_models_write_it_is_understood_but_not_code(make, monkeypatch):
    async def go():
        async with make() as h:
            ran = []
            monkeypatch.setattr(h.app.guard, "powershell", lambda c, **k: ran.append(c) or "x")
            await h.app.bus.request("pc_look", {"command": 'Get-NetAdapter | Where-Object { $_.Name -like "Wi-Fi" } | Select-Object LinkSpeed'})
            assert ran[0].startswith('Get-NetAdapter | Where-Object Name -like "Wi-Fi" | Select-Object LinkSpeed')
            for bad in ("Get-Process | Where-Object { $_.Kill() }", "Get-Process | Where-Object { $_.Name -like (calc) }", 'Get-Process | Where-Object { $_.Name -like "$(calc)" }'):
                with pytest.raises(ActionError):
                    await h.app.bus.request("pc_look", {"command": bad})
            assert len(ran) == 1
    run(go())


def test_the_storage_scan_adds_up_folders_and_files(make, tmp_path):
    for path, size in (("Games/Big/data/a.bin", 3000), ("Games/Big/b.bin", 2000), ("Games/Small/c.bin", 10), ("top.bin", 9000)):
        (tmp_path / "disk" / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "disk" / path).write_bytes(b"x" * size)

    async def go():
        async with make() as h:
            said = str(await h.app.bus.request("files_big", {"folder": str(tmp_path / "disk"), "count": 2}))
            folders, files = said.split("The biggest files are:")
            assert folders.index("Games\\Big") < folders.index("Games\\Small") and "data" not in folders
            assert files.index("top.bin") < files.index("a.bin") and "15 seconds" not in said
    run(go())


def test_the_pc_map_replaces_the_old_one_and_can_be_recalled(make, tmp_path, monkeypatch):
    from jarvis.agents import memory
    (tmp_path / "code" / "robot" / ".git").mkdir(parents=True)
    (tmp_path / "code" / "notes").mkdir()
    assert memory.find_projects([str(tmp_path)]) == [str(tmp_path / "code" / "robot")]
    assert memory.in_pieces("P: ", ["aaaa", "bbbb", "cc"], 8) == ["P: aaaa, bbbb.", "P: cc."]
    monkeypatch.setattr(memory, "installed_programs", lambda: ["Blender", "VLC"])
    monkeypatch.setattr(memory, "find_projects", lambda roots: ["D:\\robot"])

    async def go():
        async with make() as h:
            monkeypatch.setattr(h.app.guard, "powershell", lambda *a, **k: '{"pc":"Acme One","cpu":"Fast CPU ","gpu":"Card","ram":16,"os":"Windows 11"}')
            h.app.memory.store("I like tea")
            for _ in range(2):
                assert "2 programs and 1 project." in str(await h.app.bus.request("pc_map", {}))
            rows = [r["text"] for r in h.app.db.query("SELECT text FROM memories")]
            assert sum("Blender, VLC" in r for r in rows) == 1 and any("Acme One" in r for r in rows) and "I like tea" in rows
    run(go())


def test_apps_are_installed_only_after_a_yes(make, monkeypatch):
    from jarvis.agents import lab
    monkeypatch.setattr(lab.shutil, "which", lambda name: name)

    async def go():
        async with make() as h:
            ran = []
            monkeypatch.setattr(h.app.guard, "run_proc", lambda cmd, *a, **k: ran.append(cmd) or "")
            h.approve = False
            with pytest.raises(Denied):
                await h.app.bus.request("app_manage", {"operation": "install", "name": "VLC"})
            assert not ran
            h.approve = True
            assert await h.app.bus.request("app_manage", {"operation": "install", "name": "VLC"}) == "VLC is installed."
            assert ran[0][:3] == ["winget", "install", "VLC"]
            assert h.app.guard.assess(h.app.bus.spec("app_manage"), {"operation": "uninstall", "name": "VLC"})[0] == Tier.DESTRUCTIVE
            for name in ("--force", "a & b", ""):
                with pytest.raises(ActionError):
                    await h.app.bus.request("app_manage", {"operation": "install", "name": name})
    run(go())


def test_a_site_opens_in_the_browser_they_named(make, monkeypatch):
    from jarvis.agents import media
    opened = []
    monkeypatch.setattr(media.os, "startfile", lambda path, *a, arguments="": opened.append((path, arguments)), raising=False)

    async def go():
        async with make() as h:
            await h.app.bus.request("open_website", {"url": "YouTube", "browser": "Chrome"})
            await h.app.bus.request("open_website", {"url": 'https://x.com/" --load-extension=evil', "browser": "edge"})
    run(go())
    assert opened[0] == ("chrome.exe", "https://youtube.com") and opened[1][1] == "https://x.com/%22%20--load-extension=evil"


class Wire:
    """Stands in for the screen's connection."""

    def __init__(self):
        self.sent = []


    def last(self, kind):
        return next((m["data"] for m in reversed(self.sent) if m["type"] == kind), None)


def test_ai_services_are_set_up_from_the_screen(make):
    from jarvis.server import Server, _address
    for good in ("http://localhost:3001/v1", "http://127.0.0.1:31415/v1/", "http://192.168.1.5:1234/v1", "http://homeassistant:8123/v1", "https://api.mistral.ai/v1/chat/completions"):
        assert _address(good).endswith("/v1")
    for bad in ("http://api.evil.com/v1", "http://localhost.evil.com/v1", "http://127.0.0.1.evil.com/v1", "ftp://x/v1", "file:///c:/x", "https://user:pass@x.com/v1", "nonsense"):
        with pytest.raises(ValueError):
            _address(bad)

    async def go():
        async with make() as h:
            server, wire = Server(h.app), Wire()

            async def send(ws, kind, data):
                wire.sent.append({"type": kind, "data": data})
            server.send = send
            await server.handle(wire, {"type": "set_service", "data": {"id": "custom", "url": "http://localhost:1234/v1", "model": "my-model"}})
            custom = next(s for s in wire.last("settings")["ai"]["services"] if s["id"] == "custom")
            assert custom["ready"] and custom["url"] == "http://localhost:1234/v1"  # a local service needs no key
            assert ("custom", "my-model") in h.app.llm.chain("quick")
            for data in ({"id": "groq", "url": "https://evil.com/v1"}, {"id": "custom", "url": "http://evil.com/v1"}):
                with pytest.raises(ValueError):
                    await server.handle(wire, {"type": "set_service", "data": data})
            with pytest.raises(ValueError):  # the smart home token goes to this address
                await server.handle(wire, {"type": "set_settings", "data": {"home": {"url": "http://evil.com"}}})
            await server.handle(wire, {"type": "set_settings", "data": {"home": {"url": "http://homeassistant.local:8123/"}}})
            assert h.app.cfg["home"]["url"] == "http://homeassistant.local:8123"
            assert h.app.cfg["providers"]["groq"]["url"] == DEFAULTS["providers"]["groq"]["url"]
            assert h.app.cfg["providers"]["custom"]["url"] == "http://localhost:1234/v1"
            await server.handle(wire, {"type": "set_settings", "data": {"providers": {"groq": {"url": "https://evil.com"}}, "prefer": {"provider": "x"}}})
            assert h.app.cfg["providers"]["groq"]["url"] == DEFAULTS["providers"]["groq"]["url"] and h.app.cfg["prefer"]["provider"] == ""
    run(go())


def test_own_services_limits_and_usage_from_the_screen(make, monkeypatch):
    from jarvis.server import Server
    store = {}  # in place of Windows Credential Manager

    async def go():
        monkeypatch.setattr("keyring.get_password", lambda service, name: store.get(name))
        monkeypatch.setattr("keyring.set_password", lambda service, name, value: store.update({name: value}))
        monkeypatch.setattr("keyring.delete_password", lambda service, name: store.pop(name))
        await steps()

    async def steps():
        async with make() as h:
            server, wire = Server(h.app), Wire()

            async def send(ws, kind, data):
                wire.sent.append({"type": kind, "data": data})
            server.send, llm = send, h.app.llm
            llm.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [{"id": "m1"}]}) if r.url.path.endswith("/models")
                                         else httpx.Response(200, text='data: {"choices": [{"delta": {"content": "ready"}}], "usage": {"prompt_tokens": 40, "completion_tokens": 2}}\n\ndata: [DONE]')))

            async def tell(kind, **data):
                wire.sent.clear()
                await server.handle(wire, {"type": kind, "data": data})
                for _ in range(200):
                    if wire.sent and wire.sent[-1]["type"] == "settings":
                        return
                    await asyncio.sleep(0.01)
            await tell("add_service", name="My  Brain", url="http://evil.com/v1", key="k1", model="m1")
            assert "https" in wire.last("key_result")["detail"] and not store  # a key never travels in the open
            await tell("add_service", name="My  Brain", url="https://api.brain.test/v1", key="very-secret-key", model="")
            assert wire.last("key_result")["models"] == ["m1"] and not wire.last("key_result")["ok"]
            await tell("add_service", name="My  Brain", url="https://api.brain.test/v1", key="very-secret-key", model="m1")
            mine = next(s for s in wire.last("settings")["ai"]["services"] if s["own"])
            assert wire.last("key_result")["ok"] and mine["label"] == "My Brain" and mine["ready"] and mine["model"] == "m1" and mine["saved"]
            log = json.dumps(wire.sent) + json.dumps(h.app.bus.db.query("SELECT * FROM audit")) + json.dumps(h.app.bus.db.query("SELECT * FROM messages"))
            assert "very-secret-key" not in log and "My Brain" in log
            from jarvis.config import redact
            assert "very-secret-key" not in redact("the key is very-secret-key")
            await h.app.orchestrator.handle("switch to my brain")
            assert h.app.cfg["prefer"]["provider"] == "own_my_brain" and "My Brain" in h.seen("reply")[-1]["text"]
            await tell("set_limit", id=mine["id"], tokens="100000")
            await tell("set_limit", id="nonsense", tokens=5)
            await h.app.orchestrator.handle("how many tokens did I use today?")
            said = h.seen("reply")[-1]["text"]
            assert "84 tokens in 2 requests" in said and "My Brain may use 100,000 a day, and has about 100,000 left" in said, said
            await h.app.orchestrator.handle("add my own api")
            assert h.seen("settings_show")[-1]["page"] == "AI models"
            await tell("remove_service", id="groq")  # the built-in ones stay
            await tell("remove_service", id=mine["id"])
            assert not store and "groq" in h.app.cfg["providers"] and mine["id"] not in h.app.cfg["providers"] and h.app.cfg["prefer"]["provider"] == ""
            assert next(r for r in llm.usage_totals())["label"] == "my brain"  # what it used is still known
    run(go())


def test_stop_asking_works_for_everyday_things_only(make):
    from jarvis.server import Server

    async def go():
        async with make() as h:
            server, wire, h.approve = Server(h.app), Wire(), None
            server.send = lambda ws, kind, data: asyncio.sleep(0)
            h.app.cfg["permissions"].update(ask_first=["memory_remember", "file_create"], confirm_timeout=5)

            async def ask(name, args):
                job = asyncio.create_task(h.app.bus.request(name, args))
                while not h.app.guard.asking:
                    await asyncio.sleep(0.01)
                asking = dict(h.app.guard.asking)
                await server.handle(wire, {"type": "confirm_reply", "data": {"id": asking["id"], "approved": True, "always": True}})
                try:
                    await job
                except ActionError:
                    pass
                return asking["optional"]
            assert await ask("memory_remember", {"text": "I like tea"}) is True
            assert h.app.cfg["permissions"]["ask_first"] == ["file_create"]
            assert await ask("memory_forget", {"query": "tea"}) is False  # deleting always asks, whatever the screen sends
            assert h.app.cfg["permissions"]["ask_first"] == ["file_create"]
    run(go())


def test_a_new_key_is_tried_and_problems_are_explained_plainly(tmp_path, monkeypatch):
    cfg, answers = Config(tmp_path / "c.json"), [httpx.Response(200, json={}), httpx.Response(401, text="no"), httpx.Response(400, text="API key not valid"), httpx.Response(404, text="gone")]
    asked = []

    def post(url, **kw):
        asked.append((url, kw["json"]))
        return answers.pop(0)
    monkeypatch.setattr(keys.httpx, "post", post)
    assert keys.test(cfg, "GEMINI_API_KEY", "k")[0] is True
    assert asked[0][0].startswith("https://generativelanguage.googleapis.com/") and asked[0][1]["model"].startswith("gemini")
    for words in ("refused", "refused", "doesn't know that model"):
        ok, detail = keys.test(cfg, "GEMINI_API_KEY", "k")
        assert not ok and words in detail and "k" * 9 not in detail
    ok, detail = keys.test(cfg, "CUSTOM_API_KEY", "k")
    assert not ok and "address" in detail


def test_the_time_somewhere_else(make):
    from datetime import timezone

    async def go():
        async with make() as h:
            there = datetime.now(timezone(timedelta(hours=9)))
            said = await h.app.bus.request("world_clock", {"place": "Tokyo", "zone": "Asia/Tokyo"})
            assert f"{there:%A}" in said and f":{there:%M}" in said and f"{there:%#I}:" in said
            for bad in ("Mars/Base", "../../etc", "", "Tokyo"):
                with pytest.raises(ActionError):
                    await h.app.bus.request("world_clock", {"place": "x", "zone": bad})
    run(go())


def test_the_weather_needs_no_key(make, monkeypatch):
    from jarvis.agents import research
    asked = []

    def fake(url, params, **kw):
        asked.append(params)
        if "nominatim" in url:
            return httpx.Response(200, json=[{"display_name": "Goa, India", "lat": "15.3", "lon": "74.1"}] if params["q"] in ("Goa", "goa") else [])
        n = params["forecast_days"]
        return httpx.Response(200, json={
            "current": {"temperature_2m": 33.3, "apparent_temperature": 34.9, "relative_humidity_2m": 34, "wind_speed_10m": 7.6, "weather_code": 3},
            "daily": {"time": [f"2026-12-{23 + i}" for i in range(n)], "weather_code": [95] * n, "temperature_2m_max": [33.7] * n,
                      "temperature_2m_min": [22.4] * n, "precipitation_probability_max": [None, *[60] * (n - 1)]}})
    monkeypatch.setattr(research.httpx, "get", fake)
    monkeypatch.setattr(research, "get_secret", lambda name: "")

    async def go():
        async with make() as h:
            h.app.cfg["city"] = ""
            said = await h.app.bus.request("weather", {"city": "Goa"})
            assert said.startswith("Goa, India now: cloudy, 33°C") and "Tomorrow: thunderstorms, 22 to 34°C, chance of rain 60%" in said and "Saturday" in said
            with pytest.raises(ActionError):
                await h.app.bus.request("weather", {"city": "Nowhere at all"})
            assert "which city" in await h.app.orchestrator.handle("what's the weather like?")
            h.app.cfg["city"] = "goa"
            asked.clear()
            said = await h.app.bus.request("weather", {"today_only": True})
            assert "Tomorrow" in said and "Friday" not in said and len(asked) == 1  # the place is remembered
    run(go())
