"""Permission tiers, confirmations, audit log, kill switch and path rules."""
import asyncio
import json
import os
import re
import subprocess
import time
import uuid

import psutil

from .bus import Agent, Denied, Message, Tier, action
from .config import DATA, ROOT, redact

APPROVE = {"confirm", "yes", "approve", "approved", "yes confirm", "confirm it", "yes do it", "do it"}
APPROVE_STRICT = {"confirm", "yes confirm", "confirm it"}  # what a DESTRUCTIVE action needs by voice
# Too small to be worth a prompt, even after outside content has entered the conversation.
HARMLESS = {"app_launch", "reminder_add", "volume_set", "brightness_set", "window_focus", "window_arrange", "lock_screen"}
DENY = {"no", "deny", "denied", "cancel", "stop", "abort", "no cancel", "do not"}

EXEC_EXT = {".exe", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi",
            ".msix", ".scr", ".com", ".pif", ".lnk", ".url", ".reg", ".hta", ".cpl", ".jar", ".py", ".pyw"}
_SENSITIVE = re.compile(
    r"(\\\.ssh\\|\\\.gnupg\\|\\\.aws\\|\\\.azure\\|\\\.kube\\|\\\.env(\.|$)|\.(pem|key|pfx|p12|kdbx|ppk)$"
    r"|id_(rsa|ed25519|ecdsa)|credentials?($|\.|\\)|\\login data$|\\cookies$|\.git-credentials|\\\.netrc$"
    r"|\\microsoft\\(credentials|vault|protect)\\)", re.I)


def norm_path(path: str) -> str:
    expanded = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
    if expanded.startswith("\\\\?\\"):
        expanded = expanded[4:]
    return os.path.normcase(os.path.realpath(expanded))


def _within(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("\\") + "\\")


def is_protected(path: str) -> bool:
    """System folders, autostart folders, drive roots and JARVIS's own code and data."""
    p = norm_path(path)
    roots = [os.environ.get(v) for v in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData")]
    startup = r"Microsoft\Windows\Start Menu\Programs\Startup"
    if os.environ.get("APPDATA"):
        roots.append(os.path.join(os.environ["APPDATA"], startup))
    roots += [str(ROOT), str(DATA), os.path.join(os.path.expanduser("~"), "Documents", "WindowsPowerShell")]
    drive_root = os.path.splitdrive(p)[1] in ("\\", "")
    return drive_root or any(r and _within(p, norm_path(r)) for r in roots)


def is_sensitive(path: str) -> bool:
    p = norm_path(path)
    return bool(_SENSITIVE.search(p)) or _within(p, norm_path(str(DATA)))


def read_risk(path: str):
    if is_sensitive(path):
        return Tier.DESTRUCTIVE, "this file may hold passwords, keys or private JARVIS data"
    if norm_path(path).startswith("\\\\"):
        return Tier.MODIFY, "network path"
    return None


def write_risk(*paths: str):
    for path in paths:
        if is_protected(path):
            return Tier.DESTRUCTIVE, f"{path} is in a system or JARVIS folder"
        if os.path.splitext(norm_path(path).rstrip(". "))[1] in EXEC_EXT:
            return Tier.DESTRUCTIVE, "this is a program or script"
        if norm_path(path).startswith("\\\\"):
            return Tier.DESTRUCTIVE, "network path"
        if is_sensitive(path):
            return Tier.DESTRUCTIVE, "this file may hold passwords or keys"
    return None


class Guard(Agent):
    name = "guard"

    def __init__(self, bus):
        super().__init__(bus)
        bus.guard = self
        self.halted = False
        self.action_lock = asyncio.Lock()
        self.confirm_lock = asyncio.Lock()
        self.pending: dict[str, tuple[asyncio.Future, Tier]] = {}
        self.procs: set[subprocess.Popen] = set()
        self.on_halt: list = []  # thread-safe callbacks: stop speech, release keys

    async def check(self, agent: str, spec, args: dict, ctx) -> Tier:
        reply = await self.bus.send(Message("request", agent, "guard", "authorize",
                                            {"action": spec.name, "args": args}, ctx=ctx))
        if reply.type != "response":
            raise Denied(reply.payload["error"])
        return Tier(reply.payload["result"])

    def assess(self, spec, args: dict) -> tuple[Tier, str]:
        check = spec.escalate
        if isinstance(check, str):  # a method on the agent that owns the action
            check = getattr(self.bus.providers[spec.name][0], check)
        hit = check(args) if check else None
        if hit and hit[0] >= spec.tier:
            return hit
        return spec.tier, ""

    @action(Tier.READ, "Decide whether an action may run", internal=True, timeout=600,
            action="str:action name", args="str:arguments")
    async def authorize(self, action, args, ctx=None):
        spec = self.bus.spec(action)
        requester = self.bus.providers[action][0].name
        if self.halted:
            self.audit(requester, action, args, spec.tier, "denied", "kill switch engaged")
            raise Denied("kill switch is engaged; re-arm JARVIS first")
        tier, reason = await asyncio.to_thread(self.assess, spec, args)  # may touch disk or embeddings
        tainted = bool(ctx and ctx.tainted) and action not in HARMLESS
        auto = action in self.cfg["permissions"]["auto_modify"]
        url = args.get("url", "") if isinstance(args, dict) else ""
        leak = spec.egress and tainted and url not in ctx.urls and url not in ctx.user_text
        if leak:
            reason = "a new web address, requested after reading outside content, could carry your data out"
        if tier == Tier.DESTRUCTIVE or leak or (tier == Tier.MODIFY and (tainted or not auto)):
            if tainted and not reason:
                reason = "requested after reading outside content (web, file, mail or screen)"
            if not await self.confirm(spec, args, tier, reason):
                self.audit(requester, action, args, tier, "denied", "not approved")
                raise Denied(f"the user did not approve {action}")
        if self.halted:
            raise Denied("kill switch is engaged")
        return int(tier)

    async def confirm(self, spec, args, tier, reason) -> bool:
        async with self.confirm_lock:
            cid = uuid.uuid4().hex[:8]
            future = asyncio.get_running_loop().create_future()
            self.pending[cid] = (future, tier)
            detail = redact(json.dumps(args, default=str, ensure_ascii=False))[:2000]
            timeout = self.cfg["permissions"]["confirm_timeout"]
            self.bus.publish("confirm", {"id": cid, "action": spec.name, "desc": spec.desc, "args": args,
                             "detail": detail, "tier": tier.name, "reason": reason, "timeout": timeout}, self.name)
            approved = False
            try:
                approved = await asyncio.wait_for(future, timeout)
            except asyncio.TimeoutError:
                pass
            finally:
                self.pending.pop(cid, None)
                self.bus.publish("confirm_done", {"id": cid, "approved": approved}, self.name)
            return approved

    def answer(self, cid: str, approved: bool):
        if cid in self.pending and not self.pending[cid][0].done():
            self.pending[cid][0].set_result(bool(approved) and not self.halted)

    def answer_text(self, text: str, voice: bool = False) -> bool:
        """Treat a whole utterance as the reply to a pending prompt. Anything else is ignored."""
        words = " ".join(re.sub(r"[^a-z ]", " ", text.lower()).split()).removeprefix("jarvis ")
        for cid, (_, tier) in list(self.pending.items()):
            strict = voice and tier == Tier.DESTRUCTIVE
            if words in (APPROVE_STRICT if strict else APPROVE):
                self.answer(cid, True)
                return True
            if words in DENY:
                self.answer(cid, False)
                return True
        return False

    def audit(self, agent, action_name, args, tier, decision, result):
        row = dict(ts=time.time(), agent=agent, action=action_name,
                   args=redact(json.dumps(args, default=str, ensure_ascii=False))[:2000],
                   tier=Tier(tier).name, decision=decision, result=redact(str(result))[:500])
        self.bus.db.insert("audit", **row)
        self.bus.publish("audit", row, self.name)

    # -- kill switch -----------------------------------------------------------------
    def trip(self, source: str = "hotkey"):
        """Safe to call from any thread. Stops input and child processes at once, then cancels tasks."""
        self.halted = True
        for proc in list(self.procs):
            _kill_tree(proc)
        for callback in self.on_halt:
            callback()
        if self.bus.loop:
            self.bus.loop.call_soon_threadsafe(self._halt_tasks, source)

    def _halt_tasks(self, source: str):
        for future, _ in list(self.pending.values()):
            if not future.done():
                future.set_result(False)
        self.bus.cancel_running()
        self.audit("guard", "kill_switch", {"source": source}, Tier.DESTRUCTIVE, "engaged", "all agents halted")
        self.bus.publish("halted", {"halted": True}, self.name)
        self.bus.publish("alert", {"level": "critical", "title": "Kill switch engaged",
                                   "message": "I've stopped everything, including the mouse and keyboard. Press Re-arm when you want me back."}, self.name)

    def rearm(self):
        """Only reachable from the UI or console, never exposed as an action."""
        self.halted = False
        self.audit("guard", "rearm", {}, Tier.MODIFY, "allowed", "re-armed by the user")
        self.bus.publish("halted", {"halted": False}, self.name)

    def check_halted(self):
        if self.halted:
            raise Denied("kill switch engaged")

    def run_proc(self, cmd: list, timeout: float = 30, env: dict | None = None, encoding: str = "oem") -> str:
        """subprocess with no shell, killable by the kill switch."""
        self.check_halted()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW, env={**os.environ, **(env or {})})
        self.procs.add(proc)
        if self.halted:  # trip() may have run between Popen and add, and so missed this one
            _kill_tree(proc)
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            proc.communicate()
            raise TimeoutError(f"{cmd[0]} ran longer than {timeout}s")
        finally:
            self.procs.discard(proc)
        text = out.decode(encoding, errors="replace").strip()
        if proc.returncode:
            raise RuntimeError(text[:800] or f"{cmd[0]} exited with {proc.returncode}")
        return text

    def powershell(self, script: str, timeout: float = 30, env: dict | None = None) -> str:
        """Pass values through env (never format them into the script)."""
        prefix = "$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        return self.run_proc(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", prefix + script],
                             timeout, env, "utf-8")


def _kill_tree(proc):
    try:
        parent = psutil.Process(proc.pid)
        for child in [*parent.children(recursive=True), parent]:
            child.kill()
    except psutil.Error:
        pass
