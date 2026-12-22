"""Loopback-only HTTP + WebSocket server for the HUD. A random token guards the socket."""
import asyncio
import json
import secrets

from aiohttp import WSMsgType, web

from . import keys
from .agents.google import sign_in, why_sign_in_failed
from .bus import Tier
from .config import DATA, ROOT, SECRET_NAMES, get_secret
from .models import VOICES
from .plain import explain

EDITABLE = ("voice", "models", "routes", "permissions", "monitor", "ui", "city", "vision")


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

    @property
    def port(self):
        return self.cfg["ui"]["port"]

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}/#token={self.token}"

    async def start(self):
        web_app = web.Application(middlewares=[self._local_only])
        web_app.router.add_get("/ws", self.websocket)
        dist = ROOT / "ui" / "dist"
        if (dist / "index.html").exists():

            async def index(_request):
                return web.FileResponse(dist / "index.html")

            web_app.router.add_get("/", index)
            web_app.router.add_static("/assets", dist / "assets")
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

    async def websocket(self, request):
        origin = request.headers.get("Origin")
        if origin and origin != f"http://{request.host}":
            raise web.HTTPForbidden()
        if not secrets.compare_digest(request.query.get("token", "").encode(), self.token.encode()):
            raise web.HTTPForbidden()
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
            "keys": {name: bool(get_secret(name)) for name in SECRET_NAMES},
            "voices": VOICES,
            "modify_actions": sorted(s.name for s in self.bus.specs() if s.tier == Tier.MODIFY),
            "voice_running": voice is not None and voice.state != "off",
            "providers": {n: self.app.llm.available(n) for n in self.cfg["providers"]},
        }

    def audit_rows(self):
        return self.bus.db.query("SELECT ts, agent, action, args, tier, decision, result FROM audit ORDER BY id DESC LIMIT 100")

    def snapshot(self) -> dict:
        guard = self.bus.guard
        return {
            "agents": [{"name": n, "busy": a.active > 0} for n, a in self.bus.agents.items()],
            "halted": guard.halted,
            "voice_state": self.app.voice.state if self.app.voice else "off",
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
            guard.answer(str(data.get("id")), data.get("approved") is True)
        elif kind == "kill":
            guard.trip("ui button")
        elif kind == "rearm":
            guard.rearm()
        elif kind == "ptt" and self.app.voice:
            self.app.voice.held = lambda: False
            self.app.voice.listen("push to talk")
        elif kind == "get_graph":
            await self.send(ws, "graph", await asyncio.to_thread(self.app.memory.graph))
        elif kind == "forget":
            self.bus.spawn(self.app.direct("memory_forget", {"id": int(data["id"])}))
        elif kind == "get_usage":
            await self.send(ws, "usage_totals", self.app.llm.usage_totals())
        elif kind == "set_settings":
            patch = {k: v for k, v in data.items() if k in EDITABLE}
            allowed = set(self.settings()["modify_actions"])
            if "permissions" in patch:
                chosen = patch["permissions"].get("auto_modify")
                if chosen is not None:
                    patch["permissions"]["auto_modify"] = [a for a in chosen if a in allowed]
            self.cfg.update_from(patch)
            guard.audit("guard", "settings_change", patch, Tier.MODIFY, "allowed", "changed in the UI")
            await self.send(ws, "settings", self.settings())
        elif kind == "set_key":  # in the background: the kill button and approvals must stay responsive
            name, value = str(data.get("name")), str(data.get("value", "")).strip()
            self.bus.spawn(self._report(ws, name, keys.test_and_save, self.cfg, name, value), guard_exempt=True)
        elif kind == "google_sign_in":
            client = (str(data.get("client_id", "")).strip(), str(data.get("client_secret", "")).strip())
            self.bus.spawn(self._report(ws, "GOOGLE", _google_sign_in, *client), guard_exempt=True)

    async def _report(self, ws, name, work, *args):
        ok, detail = await asyncio.to_thread(work, *args)
        await self.send(ws, "key_result", {"name": name, "ok": ok, "detail": detail})
        await self.send(ws, "settings", self.settings())
