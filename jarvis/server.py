"""Loopback-only HTTP + WebSocket server for the HUD. A random token guards the socket."""
import asyncio
import json
import re
import secrets
from urllib.parse import urlsplit

from aiohttp import WSMsgType, web

from . import keys
from .agents.google import sign_in, why_sign_in_failed
from .bus import Tier
from .config import DATA, ROOT, SECRET_NAMES, get_secret
from .models import fetch
from .persona import PERSONAS
from .plain import explain
from .tts import bench_results

EDITABLE = ("voice", "models", "routes", "friday_routes", "permissions", "monitor", "ui", "city", "vision", "persona", "camera", "sentinel", "brief", "home", "hotkeys")


UI_ACTIONS = {"gestures", "model_open", "diagnostics", "morning_brief", "threat_report", "camera_scan", "face_enroll", "remote_pair", "remote_off",
              "persona_set", "fix_run", "scene_run", "media_control", "model_use", "permission_take", "voice_enroll", "voice_forget"}


def _address(url: str) -> str:
    """Where an AI service lives. A key must not cross the internet unencrypted."""
    url = url.strip().rstrip("/").removesuffix("/chat/completions")
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host or parts.username:
        raise ValueError("That isn't a web address. It should look like http://localhost:3001/v1")
    near = host.endswith(".local") or re.fullmatch(r"[\w-]+|(?:127|10)\.[\d.]+|192\.168\.[\d.]+|172\.(?:1[6-9]|2\d|3[01])\.[\d.]+", host)
    if parts.scheme == "http" and not near:
        raise ValueError("Use an address that starts with https, or your key would travel unprotected.")
    return url


def _google_sign_in(client_id: str, client_secret: str) -> tuple[bool, str]:
    try:
        sign_in(client_id, client_secret)
        return True, "You're signed in to Google."
    except Exception as e:
        return False, why_sign_in_failed(e)


class Server:
    def __init__(self, app):
        self.app = app
        self.bus, self.cfg = app.bus, app.cfg
        self.token = secrets.token_urlsafe(24)
        self.clients: set[web.WebSocketResponse] = set()
        self.runner = None
        self.bus.subscribe("*", self.broadcast)
        for topic in ("permission", "persona", "voiceprint", "language"):
            self.bus.subscribe(topic, lambda *_: self.broadcast("settings", self.settings()))

    @property
    def port(self):
        return self.cfg["ui"]["port"]

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/#token={self.token}"

    async def start(self):
        web_app = web.Application(middlewares=[self._local_only])
        web_app.router.add_get("/ws", self.websocket)
        web_app.router.add_get("/model/{id}", self.model_file)
        web_app.router.add_get("/hands.task", self.hand_model)
        dist = ROOT / "ui" / "dist"
        if (dist / "index.html").exists():

            async def index(_request):
                return web.FileResponse(dist / "index.html")

            web_app.router.add_get("/", index)
            web_app.router.add_static("/assets", dist / "assets")
            if (dist / "mediapipe").is_dir():
                web_app.router.add_static("/mediapipe", dist / "mediapipe")
        self.runner = web.AppRunner(web_app, access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, "127.0.0.1", self.port).start()
        DATA.mkdir(parents=True, exist_ok=True)
        (DATA / "ui_token").write_text(self.token, encoding="utf-8")

    async def stop(self):
        for ws in list(self.clients):
            await ws.close()
        if self.runner:
            await self.runner.cleanup()
        (DATA / "ui_token").unlink(missing_ok=True)

    @web.middleware
    async def _local_only(self, request, handler):
        # Host check defeats DNS rebinding.
        if request.host not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            raise web.HTTPForbidden()
        return await handler(request)

    def _check(self, request):
        origin = request.headers.get("Origin")
        if origin and origin != f"http://{request.host}":
            raise web.HTTPForbidden()
        if not secrets.compare_digest(request.query.get("token", "").encode(), self.token.encode()):
            raise web.HTTPForbidden()

    async def model_file(self, request):
        """Only ever the one 3D model JARVIS has open; the page cannot name a file."""
        self._check(request)
        if not self.app.lab.model:
            raise web.HTTPNotFound()
        return web.FileResponse(self.app.lab.model, headers={"Content-Type": "application/octet-stream", "Cache-Control": "no-store"})

    async def hand_model(self, request):
        self._check(request)
        return web.FileResponse(await asyncio.to_thread(fetch, "models/hand_landmarker.task"), headers={"Content-Type": "application/octet-stream"})

    async def websocket(self, request):
        self._check(request)
        ws = web.WebSocketResponse(heartbeat=30, max_msg_size=1_000_000)
        await ws.prepare(request)
        self.clients.add(ws)
        try:
            await self.send(ws, "hello", self.snapshot())
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        await self.handle(ws, json.loads(msg.data))
                    except Exception as e:
                        await self.send(ws, "error", {"message": explain(e)})
        finally:
            self.clients.discard(ws)
        return ws

    async def send(self, ws, kind, data):
        try:
            await ws.send_str(json.dumps({"type": kind, "data": data}, default=str))
        except (ConnectionError, RuntimeError):
            self.clients.discard(ws)

    def broadcast(self, topic, payload):
        for ws in list(self.clients):
            asyncio.ensure_future(self.send(ws, topic, payload))

    def settings(self) -> dict:
        voice = self.app.voice
        return {
            "config": {k: self.cfg[k] for k in EDITABLE},
            "keys": {name: bool(get_secret(name)) for name in [*SECRET_NAMES, *(p["key"] for n, p in self.cfg["providers"].items() if n.startswith("own_") and p["key"])]},
            "personas": {k: {"name": p["name"], "about": p["about"]} for k, p in PERSONAS.items()},
            "voice_bench": bench_results(),
            "voice_engine": voice.mouth.name if voice else "",
            "modify_actions": {s.name: s.desc for s in sorted(self.bus.specs(), key=lambda s: s.desc) if s.tier == Tier.MODIFY and not s.ask},
            "granted_actions": {s.name: s.desc.split(" (")[0] for s in self.bus.specs() if s.name in self.cfg["permissions"]["granted"]},
            "knows_voice": self.app.voice.owner is not None,
            "voice_running": voice is not None and voice.state != "off",
            "remote": {"on": self.cfg["remote"]["enabled"], "paired": bool(self.cfg["remote"]["chat_id"])},
            "faces": [r["name"] for r in self.bus.db.query("SELECT name FROM faces ORDER BY ts")],
            "providers": {n: self.app.llm.available(n) for n in self.cfg["providers"]},
            "ai": {"now": self.app.llm.now(), "services": [
                {"id": n, "label": self.app.llm.label(n), "own": n.startswith("own_"), "limit": p["limit"], "ready": self.app.llm.available(n), "key": p["key"], "saved": bool(get_secret(p["key"])),
                 "url": p["url"] if n in ("freellmapi", "custom") or n.startswith("own_") else "", "model": self.cfg["models"]["quick"].get(n) or p.get("model", "")}
                for n, p in sorted(self.cfg["providers"].items(), key=lambda item: item[0] == "ollama")]},
        }

    def audit_rows(self):
        return self.bus.db.query("SELECT ts, agent, action, args, tier, decision, result FROM audit ORDER BY id DESC LIMIT 100")

    def snapshot(self) -> dict:
        guard = self.bus.guard
        return {
            "agents": [{"name": n, "busy": a.active > 0} for n, a in self.bus.agents.items()],
            "halted": guard.halted,
            "free_until": guard.free_until,
            "tasks": self.app.orchestrator.tasks(),
            "confirm": guard.asking,
            "voice_state": self.app.voice.state if self.app.voice else "off",
            "notes": self.app.voice.noting() if self.app.voice else {},
            "mic": bool(self.app.voice and self.app.voice.stream),
            "camera": {"on": self.app.camera.device is not None, "why": sorted(self.app.camera.users)},
            "threats": self.app.sentinel.findings[-20:],
            "audit": self.audit_rows(),
            "usage": self.app.llm.usage_totals(),
            "settings": self.settings(),
        }

    async def handle(self, ws, msg: dict):
        kind, data = msg.get("type"), msg.get("data") or {}
        guard = self.bus.guard
        if kind == "command":
            self.app.submit(str(data.get("text", ""))[:4000], "text")
        elif kind == "confirm_reply":
            asking = guard.asking
            if data.get("always") is True and data.get("approved") is True and asking and asking["id"] == data.get("id") and asking["optional"]:
                left = [a for a in self.cfg["permissions"]["ask_first"] if a != asking["action"]]
                self.cfg.update_from({"permissions": {"ask_first": left}})
                guard.audit("guard", "settings_change", {"no longer asks for": asking["action"]}, Tier.MODIFY, "allowed", "changed in the UI")
                await self.send(ws, "settings", self.settings())
            guard.answer(str(data.get("id")), data.get("approved") is True)
        elif kind == "task_stop":  # the button on one task
            self.app.orchestrator.stop_turns(str(data.get("turn")))
        elif kind == "kill":
            guard.trip("ui button")
        elif kind == "rearm":
            guard.rearm()
        elif kind == "ptt" and self.app.voice:
            self.app.voice.held = lambda: False
            self.app.voice.listen("push to talk")
        elif kind == "face_wipe":  # the one-click delete; the click is the confirmation
            result = await asyncio.to_thread(self.app.camera.wipe_faces)
            guard.audit("camera", "face_delete_all", {}, Tier.DESTRUCTIVE, "approved", result)
            await self.send(ws, "settings", self.settings())
        elif kind == "action":  # a HUD button: same Guard, same prompts as a spoken request
            if data.get("name") in UI_ACTIONS:
                self.bus.spawn(self.app.direct(data["name"], dict(data.get("args") or {})))
        elif kind == "get_graph":
            await self.send(ws, "graph", await asyncio.to_thread(self.app.memory.graph))
        elif kind == "forget":
            self.bus.spawn(self.app.direct("memory_forget", {"id": int(data["id"])}))
        elif kind == "get_usage_days":
            await self.send(ws, "usage_days", self.app.llm.usage_days())
        elif kind == "add_service":  # in the background, like a key
            self.bus.spawn(self._add_service(ws, *(str(data.get(k, "")).strip() for k in ("name", "url", "key", "model"))), guard_exempt=True)
        elif kind == "remove_service":
            if (name := str(data.get("id"))).startswith("own_") and name in self.cfg["providers"]:
                guard.audit("guard", "settings_change", {"removed AI service": self.app.llm.label(name)}, Tier.MODIFY, "allowed", "changed in the UI")
                await self.app.llm.remove(name)
            await self.send(ws, "settings", self.settings())
        elif kind == "set_limit":
            if (name := str(data.get("id"))) in self.cfg["providers"]:
                self.cfg.update_from({"providers": {name: {"limit": max(0, int(data.get("tokens") or 0))}}})
                guard.audit("guard", "settings_change", {"tokens a day": {name: self.cfg["providers"][name]["limit"]}}, Tier.MODIFY, "allowed", "changed in the UI")
            await self.send(ws, "settings", self.settings())
        elif kind == "get_usage":
            await self.send(ws, "usage_totals", self.app.llm.usage_totals())
        elif kind == "set_settings":
            patch = {k: v for k, v in data.items() if k in EDITABLE}
            if url := (patch.get("home") or {}).get("url", ""):  # a token goes there too
                patch["home"] = {**patch["home"], "url": _address(url)}
            (patch.get("voice") or {}).pop("language", None)  # language_set does that, with everything it needs
            if "hotkeys" in patch:  # the kill switch is not for the page to move
                patch["hotkeys"] = {"selection": str(patch["hotkeys"].get("selection") or self.cfg["hotkeys"]["selection"])}
            allowed = set(self.settings()["modify_actions"])
            if "permissions" in patch:
                chosen = patch["permissions"].get("ask_first")
                if chosen is not None:
                    patch["permissions"]["ask_first"] = [a for a in chosen if a in allowed]
                left = patch["permissions"].pop("granted", None)
                if left is not None:  # the page can only take a permission back; giving one takes the user's words and a yes
                    patch["permissions"]["granted"] = [a for a in self.cfg["permissions"]["granted"] if a in left]
            who = (patch.get("persona") or {}).pop("active", self.cfg["persona"]["active"])
            (patch.get("persona") or {}).pop("brains", None)  # the page has an old copy
            self.cfg.update_from(patch)
            if who != self.cfg["persona"]["active"] and who in PERSONAS:
                self.app.llm.become(who)
            guard.audit("guard", "settings_change", patch, Tier.MODIFY, "allowed", "changed in the UI")
            await self.send(ws, "settings", self.settings())
        elif kind == "set_key":  # in the background: the kill button and approvals must stay responsive
            name, value = str(data.get("name")), str(data.get("value", "")).strip()
            self.bus.spawn(self._report(ws, name, keys.test_and_save, self.cfg, name, value), guard_exempt=True)
        elif kind == "set_service":  # the two whose address is up to the user
            name, url, model = str(data.get("id")), str(data.get("url", "")), str(data.get("model", "")).strip()[:120]
            if name not in ("freellmapi", "custom"):
                raise ValueError("That service has a fixed address.")
            patch = {"providers": {name: {"url": _address(url) if url.strip() else ""}}}
            if model:
                patch["models"] = {"quick": {name: model}, "plan": {name: model}}
            who = (patch.get("persona") or {}).pop("active", self.cfg["persona"]["active"])
            (patch.get("persona") or {}).pop("brains", None)  # the page has an old copy
            self.cfg.update_from(patch)
            if who != self.cfg["persona"]["active"] and who in PERSONAS:
                self.app.llm.become(who)
            guard.audit("guard", "settings_change", patch, Tier.MODIFY, "allowed", "changed in the UI")
            await self.send(ws, "settings", self.settings())
        elif kind == "get_models":  # what the chosen service offers, for the list on screen
            self.bus.spawn(self._models(ws, str(data.get("id"))), guard_exempt=True)
        elif kind == "google_sign_in":
            client = (str(data.get("client_id", "")).strip(), str(data.get("client_secret", "")).strip())
            self.bus.spawn(self._report(ws, "GOOGLE", _google_sign_in, *client), guard_exempt=True)

    async def _add_service(self, ws, name, url, key, model):
        try:
            name = " ".join(name.split())[:30]
            ok, detail, models = await self.app.llm.add(name, _address(url), key, model[:120])
        except ValueError as e:
            ok, detail, models = False, str(e), []
        if ok:
            self.bus.guard.audit("guard", "settings_change", {"added AI service": name, "address": url}, Tier.MODIFY, "allowed", "changed in the UI")
        await self.send(ws, "key_result", {"name": "OWN", "ok": ok, "detail": detail, "models": models})
        await self.send(ws, "settings", self.settings())

    async def _models(self, ws, name):
        try:
            models = await self.app.llm.offers(name) if self.app.llm.available(name) else []
        except Exception as e:
            models = []
            await self.send(ws, "error", {"message": f"I couldn't get the list of models. {explain(e)}"})
        await self.send(ws, "models", {"id": name, "models": sorted(models)[:300]})

    async def _report(self, ws, name, work, *args):
        ok, detail = await asyncio.to_thread(work, *args)
        await self.send(ws, "key_result", {"name": name, "ok": ok, "detail": detail})
        await self.send(ws, "settings", self.settings())
