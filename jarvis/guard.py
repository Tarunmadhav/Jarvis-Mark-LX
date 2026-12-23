"""Permission tiers, confirmations, audit log, kill switch and path rules."""
import asyncio
import json
import os
import re
import subprocess
import time
import unicodedata
import uuid
from functools import partial

import psutil

from .bus import ActionError, Agent, Context, Denied, Message, Tier, action
from .config import DATA, ROOT, redact
from .plain import NAME_TOO

APPROVE = {"confirm", "yes", "yeah", "yep", "yes please", "please do", "sure", "approve", "approved", "yes confirm", "confirm it",
           "confirmed", "yes do it", "do it", "go ahead", "yes go ahead", "yeah go ahead", "sure go ahead", "ok go ahead", "okay go ahead",
           "go for it", "yes go for it", "yeah go for it", "yeah do it", "yes yes", "yeah sure", "yes sure", "yup", "of course", "that is fine",
           "thats fine", "okay", "ok", "affirmative", "permission granted"}
DENY = {"no", "nope", "deny", "denied", "cancel", "stop", "abort", "no cancel", "do not", "dont", "no thanks", "no thank you",
        "never mind", "nevermind", "leave it", "dont do it", "do not do it", "no dont", "no do not", "not now", "no leave it", "no way"}

EXEC_EXT = {".exe", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi",
            ".msix", ".scr", ".com", ".pif", ".lnk", ".url", ".reg", ".hta", ".cpl", ".jar", ".py", ".pyw"}
PROGRAM = "this looks like part of an installed program, which could stop working"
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


def bare(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", str(url).strip().lower()).rstrip("/")


def carries_data_out(spec, args: dict, ctx, agreed=frozenset()) -> bool:
    """After a stranger's text has been read, a fresh address is the way it could send private data away. `agreed`: those the user gave or said yes to."""
    texts = [str(v) for v in args.values() if isinstance(v, str)]
    if any(t.strip().strip('"').replace("/", "\\").startswith("\\\\") for t in texts):
        return True  # opening a network share hands over the Windows login
    if not spec.egress or not (url := bare(args.get("url", ""))):
        return False
    known = {bare(u) for u in ctx.urls} | agreed
    return url not in known and url not in ctx.user_text.lower() and not re.fullmatch(r"[\w-]{1,24}\.(?:com|org|net|in|co\.uk|io)", url)


# "You have my permission": only ever looked for in what the person says or types, never in a page, mail or file.
_P = r"(?:permi\w*ion\w*|approval|authori[sz]ation)"
_ALL = r"(?:(?:my|full|the|all|every|complete|total|a|permanent|standing) )*"
GIVES = re.compile(rf"""(?<!\bdo\ )(?<!\bdid\ )(?<!\bif\ )(?<!\bwhen\ )(?<!\buntil\ )(?<!\bonce\ )(?<!\bwhether\ )(?<!\bthink\ )(?<!\bsay\ )(?:
    \b(?:you|u)(?:\ (?:always|now|already))*(?:['’]?ve|\ have|\ got|\ have\ got|['’]ve\ (?:always\ )?got)(?:\ (?:always|now|already))*\ {_ALL.replace(" ", chr(92) + " ")}{_P}
    |\b(?:you|u)(?:['’]re|\ are|\ r)(?:\ (?:always|now|fully))*\ (?:allowed|permitted|authori[sz]ed)\b
    |\bi\ (?:always\ )?(?:give|grant)\ (?:you|u)\ {_ALL.replace(" ", chr(92) + " ")}{_P}|\b{_P}\ granted\b|\bwith\ my\ {_P}
    |\bwithout\ asking(?:\ me|\ for|\ my|\ any|\ first|\ again|\ {_P})*
    |\b(?:no\ need\ to|don['’]?t|do\ not|never)\ ask(?:\ me)?(?=\ (?:again|first|for|any)|\W*$)(?:\ for|\ my|\ any|\ first|\ again|\ {_P})*)""", re.I | re.X)
# "Don't delete anything without asking me" is the opposite, and "but not the photos" is more than code can judge: then it asks as usual.
_LIMITS = re.compile(r"\b(?:but|except|unless|only)\b|\b(?:don['’]?t|do not|never|not|no|nothing|won['’]?t|can['’]?t|shouldn['’]?t)\b[^.!?]*\bwithout asking", re.I)
_LASTING = re.compile(r"\balways\b|\bfrom now on\b|\bpermanent|\bforever\b|\bevery time\b|\bask(?: me)? again\b|\bnever ask\b", re.I)
_FILL = set("yes yeah yep ok okay sure go ahead do it that this them all of the rest for to and so just please now then with one jarvis friday sir proceed carry on "
            "continue because since always from forever permanently every time".split())
_ANYTHING = re.compile(r"(?:(?:anything|everything|whatever|what)(?: (?:you|i|we|want|need|like|ask|say|on|my|pc|computer|system|is|needed|necessary))*)?"
                       r"(?: ?(?:next|a|an|one|two|three|four|five|six|eight|ten|twelve|half|\d+|hours?|minutes?|today|tonight|day))*")
_NUMBER = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "ten": 10, "twelve": 12}
LONGEST = 12  # hours of doing everything without asking


def permission(text: str) -> tuple[str, float]:
    """What the person gives permission for: "" nothing, "task" what else they say here, "this" what is going on, "all" everything for some hours, "always" one kind of thing."""
    if not GIVES.search(text) or _LIMITS.search(text):
        return "", 0
    left = " ".join(w for w in re.sub(r"[^\w ]", " ", GIVES.sub(" ", text.lower())).split() if w not in _FILL)
    lasting = bool(_LASTING.search(text))
    if not left:
        return "this", 0
    if _ANYTHING.fullmatch(left):
        m = re.search(r"(\w+) (hour|minute)", left)
        n = (_NUMBER.get(m[1]) or float(m[1]) if m[1].isdigit() or m[1] in _NUMBER else 1) if m else LONGEST if lasting or "today" in left or "day" in left else 1
        return "all", min(LONGEST, n / 60 if m and m[2] == "minute" else n)
    return ("always" if lasting else "task"), 0


def without_permission(text: str) -> str:
    """The request itself: "you have my permission to clear the temp files" is "clear the temp files"."""
    return re.sub(r"^(?:to|and|so)\s+|[\s,;]*(?:\b(?:and|because|since|as|so))?[\s,;.!]*$", "", GIVES.sub(" ", text).strip(" ,;.!"), flags=re.I).strip()


# Once something from outside has been read, a permission covers only what the person's own words name: the page may have put the rest into the model's head.
NAMES = {name: re.compile(rf"\b(?:{words})\b", re.I) for name, words in {
    "mail_send": r"e-?mail\w*|mail|send|reply|write to|tell", "file_delete": r"delete|remove|erase|clean\w*|clear|bin|get rid|free up", "file_create": r"write|save|create|make|note\w*|file|update|report",
    "file_move": r"move|rename|sort|organi[sz]e|tidy|put", "file_organize": r"sort|organi[sz]e|tidy|clean\w*", "file_open": r"open|run|start|launch", "fix_run": r"fix|repair|clean\w*|clear|temp\w*",
    "app_manage": r"(?:un)?install\w*|update\w*|upgrade|remove|get rid", "dev_setup": r"set ?up|environment|project|install", "process_kill": r"kill|end|stop|close|force", "service_control": r"service|restart",
    "power_shutdown": r"shut ?down|restart|reboot|turn off|power off", "radio_set": r"wi-?fi|bluetooth", "registry_write": r"registry|setting\w*|tweak", "home_control": r"lights?|lamps?|fans?|heat\w*|plugs?|home|scene|room",
    "wintask_create": r"schedul\w*|task|every (?:day|week|morning)", "wintask_delete": r"schedul\w*|task", "routine_delete": r"routine|reminder", "memory_forget": r"forget|memor\w+",
    "google_connect": r"google|gmail|calendar|drive|mail", "powershell_run": r"run|command|powershell|script|fix|repair|set ?up|configure|setting\w*|change|turn|install|update|tweak",
    "ui_click": r"click|press|send|post|submit|buy|order|delete|fill|book", "input_hotkey": r"press|key\w*|shortcut|close", "input_type": r"type|write|fill|run|enter",
    "web_task": r"complete|finish|do|course|fill|book|buy|order|apply|website|site|online|sign up|shop"}.items()}

# What a permission doesn't cover, because it can't be put right afterwards or gives someone else a way in.
NEVER = {"permission_give", "remote_pair", "face_enroll", "voice_enroll", "voice_forget"}
PHONE_WAIT = 600  # seconds for an answer from the phone, when nobody is at the PC
_STILL = re.compile(r"system or JARVIS folder|passwords or keys|installed program|network path|without asking you")
_SHELLS = {"powershell_run", "input_type", "wintask_create"}
_GRAVE = re.compile(r"\b(?:remove-\w+|ri|rm|rmdir|rd|del|erase|clear-(?:content|recyclebin|disk|item)|format-volume|format(?:\.com)?\s+[a-z]:|diskpart|initialize-disk|bcdedit|"
                    r"vssadmin|wbadmin|cipher|takeown|icacls|set-(?:executionpolicy|mppreference|acl)|add-mppreference|disable-\w+|uninstall-\w+|net1?\s+(?:user|localgroup)|"
                    r"new-localuser|add-localgroupmember|invoke-expression|iex|downloadstring|invoke-webrequest|iwr|invoke-restmethod|irm|curl|wget|start-bitstransfer|\w+\.webclient|\w+\.tcpclient|reg(?:\.exe)?\s+delete)(?!\w)|\s-e(?:nc?|ncodedcommand)?\s|::delete\(", re.I)


_YES = "हाँ|हां|हा|हाँ जी|हां जी|जी हाँ|जी हां|जी|ठीक है|कर दो|हाँ कर दो|हां कर दो|भेज दो|అవును|సరే|చెయ్యి|చేయి|చేయండి|అవును చెయ్యి|పంపు|పంపించు"
_NO = "नहीं|नही|जी नहीं|ना|न|मत करो|नहीं मत करो|रहने दो|रुको|వద్దు|కాదు|లేదు|వద్దులే|ఆపు"


def plain_answer(text: str) -> str:
    if permission(text)[0] == "this":
        return "permission granted"
    said = re.sub(r"[\s।.,!?]+", " ", unicodedata.normalize("NFC", text)).strip()
    said = re.sub(rf"^{NAME_TOO} | {NAME_TOO}$", "", said)
    if said in map(partial(unicodedata.normalize, "NFC"), _YES.split("|")):
        return "yes"
    if said in map(partial(unicodedata.normalize, "NFC"), _NO.split("|")):
        return "no"
    words = " ".join(re.sub(r"[^a-z ]", " ", text.lower().replace("'", "")).split())
    return re.sub(r"^(?:jarvis|friday) | (?:sir|jarvis|friday|please)$", "", words)


def is_answer(text: str) -> bool:
    return plain_answer(text) in APPROVE | DENY


def question(spec, args: dict) -> str:
    """The short question a person hears. The screen shows the exact details."""
    what, more = spec.desc.split(" (")[0].split(";")[0], ""
    if spec.name == "file_delete" and isinstance(paths := args["path"], list):
        if len(paths) > 1:
            what, more = f"Delete {len(paths)} files or folders", f" and {len(paths) - 1} more"
        args = {"path": paths[0]}
    value = next((str(v) for k, v in args.items() if isinstance(v, (str, int)) and str(v).strip()), "")
    if re.match(r"[a-z]:[\\/]|~", value, re.I):  # nobody wants a whole path read out
        where = value.replace("/", "\\").rstrip("\\").split("\\")
        value = f"{where[-1]} in {where[-2]}" if len(where) > 2 else where[-1].replace(":", " drive")
    if spec.name == "permission_give":
        hours = args.get("hours") or 0
        what = "doing anything" if "everything" in args["actions"] else ", ".join(a.replace("_", " ") for a in args["actions"])
        return f"Stop asking you before {what}, " + (f"for the next {hours:g} hour{'s' * (hours != 1)}" if hours else "from now on")
    joint = " to " if spec.name in ("mail_send", "whatsapp_deliver") else ": "
    return f"{what}{joint + value[:70] if value else ''}{more}"


class Guard(Agent):
    name = "guard"

    def __init__(self, bus):
        super().__init__(bus)
        bus.guard = self
        self.halted = False
        self.hands_lock = asyncio.Lock()  # held by an open question, and by anything that can click or type
        self.confirm_lock = asyncio.Lock()
        self.pending: dict[str, tuple[asyncio.Future, Context | None]] = {}
        self.asking: dict | None = None  # the question on screen, for a HUD that opens in the middle of it
        self.procs: set[subprocess.Popen] = set()
        self.free_until = 0.0  # "you have full permission": nothing asks until then, except what NEVER, _STILL and _GRAVE say
        self.agreed: set[str] = set()  # addresses that the user typed, or said yes to
        self.on_phone = None  # question -> bool: put it to the paired phone too, set by the remote agent
        self.on_halt: list = []  # thread-safe callbacks: stop speech, release keys

    async def check(self, agent: str, spec, args: dict, ctx) -> Tier:
        reply = await self.bus.send(Message("request", agent, "guard", "authorize",
                                            {"action": spec.name, "args": args}, ctx=ctx))
        if reply.type != "response":  # something that broke is not a "no" from the user, but it doesn't run either
            raise (Denied if reply.payload.get("denied") else ActionError)(reply.payload["error"])
        return Tier(reply.payload["result"])

    async def recheck(self, spec, args, tier, ctx) -> None:
        """Just before it runs: things may have changed while it waited for a yes or for its turn."""
        self.check_halted()
        if ctx and ctx.stopped:
            raise Denied("you stopped this")
        if (await asyncio.to_thread(self.assess, spec, args))[0] > tier:
            raise ActionError("something changed while I was waiting, so this needs another look")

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
        if ctx and ctx.guest and action in NEVER:
            raise Denied("that didn't sound like the user's own voice. They can say it again, type it, or use Settings")
        if action == "permission_give" and not (ctx and ctx.source in ("voice", "text") and permission(ctx.user_text)[0]):
            raise Denied("only the user can give permission, in their own words")
        requester = self.bus.providers[action][0].name
        if self.halted:
            self.audit(requester, action, args, spec.tier, "denied", "kill switch engaged")
            raise Denied("kill switch is engaged; re-arm JARVIS first")
        if ctx and ctx.source in ("voice", "text") and not ctx.guest:
            self.agreed |= {bare(u) for u in re.findall(r"https?://\S+", ctx.user_text)}
        tier, reason = await asyncio.to_thread(self.assess, spec, args)  # may touch disk or embeddings
        leak = bool(ctx and ctx.tainted) and carries_data_out(spec, args, ctx, self.agreed)
        if leak:
            reason = "it was asked for after reading outside content, and this address could carry your data out"
        around = bool(ctx and ctx.refused and spec.tier != Tier.READ)  # a model may look for another way round a "no"
        optional = not (tier == Tier.DESTRUCTIVE or spec.ask or leak or around)  # asked only because the user ticked it
        if not optional or action in self.cfg["permissions"]["ask_first"]:
            if not leak and self.permitted(spec, args, reason, ctx, optional):
                self.audit(requester, action, args, tier, "allowed", "you had given permission, so I didn't ask")
                return int(tier)
            if ctx and ctx.tainted and not reason:
                reason = "asked for after reading outside content (web, file, mail, camera or screen)"
            if not await self.confirm(spec, args, tier, reason, ctx, optional):
                if ctx:
                    ctx.refused = True
                self.audit(requester, action, args, tier, "denied", "not approved")
                raise Denied(f"the user did not approve {action}")
            if spec.egress and args.get("url"):
                self.agreed.add(bare(args["url"]))
        if self.halted:
            raise Denied("kill switch is engaged")
        return int(tier)

    def permitted(self, spec, args, reason, ctx, optional) -> bool:
        """Has the person said, in their own words, that this needs no question?"""
        if not ctx or ctx.guest or not ctx.standing and ctx.source not in ("voice", "text") or ctx.refused or spec.name in NEVER:
            return False
        if not (ctx.granted or time.time() < self.free_until or spec.name in self.cfg["permissions"]["granted"]):
            return False
        if optional:
            return True
        if ctx.tainted:
            if spec.name not in ctx.named and not (spec.name in NAMES and NAMES[spec.name].search(ctx.user_text)):
                return False
            if spec.name == "mail_send" and str(args.get("to", "")).lower() not in ctx.user_text.lower():
                return False  # "my sister" was looked up, and a mail can't be called back
        return not (_STILL.search(reason) or spec.name in _SHELLS and _GRAVE.search(json.dumps(args, default=str)))

    def set_free(self, until: float):
        self.free_until = until
        self.bus.publish("permission", {"until": until}, self.name)

    async def confirm(self, spec, args, tier, reason, ctx=None, optional=False) -> bool:
        async with self.confirm_lock, self.hands_lock:
            if self.halted or ctx and ctx.stopped:  # called off while it was waiting to ask
                return False
            cid = uuid.uuid4().hex[:8]
            future = asyncio.get_running_loop().create_future()
            self.pending[cid] = (future, ctx)
            detail = redact(json.dumps(args, default=str, ensure_ascii=False))[:2000]
            timeout = self.cfg["permissions"]["confirm_timeout"]
            self.asking = {"id": cid, "action": spec.name, "desc": spec.desc, "args": args,
                             "detail": detail, "tier": tier.name, "reason": reason, "timeout": timeout, "source": ctx.source if ctx else "",
                             "request": ctx.user_text[:120] if ctx else "", "question": question(spec, args), "optional": optional, "until": time.time() + timeout}
            self.bus.publish("confirm", self.asking, self.name)
            approved = False
            try:
                while not future.done() and (left := self.asking["until"] - time.time()) > 0:
                    await asyncio.wait({future}, timeout=left)
                if not future.done() and self.on_phone and self.on_phone(self.asking):  # nobody is at the PC
                    self.asking.update(timeout=PHONE_WAIT, until=time.time() + PHONE_WAIT)
                    self.bus.publish("confirm_waits", {"id": cid, "timeout": PHONE_WAIT, "phone": True}, self.name)
                    await asyncio.wait({future}, timeout=PHONE_WAIT)
                approved = future.done() and future.result()
            finally:
                self.pending.pop(cid, None)
                self.asking = None
                self.bus.publish("confirm_done", {"id": cid, "approved": approved}, self.name)
            return approved

    def more_time(self):
        """They were asked to say it again: the clock starts anew, once per question."""
        if self.asking and not self.asking.get("again"):
            self.asking.update(again=True, until=time.time() + self.asking["timeout"])
            self.bus.publish("confirm_waits", {"id": self.asking["id"], "timeout": self.asking["timeout"]}, self.name)

    def answer(self, cid: str, approved: bool):
        if cid in self.pending and not self.pending[cid][0].done():
            self.pending[cid][0].set_result(bool(approved) and not self.halted)

    def drop(self, ctx: Context) -> None:
        """This request was called off: it may not ask or change anything any more."""
        ctx.stopped = True
        for cid, (_, owner) in list(self.pending.items()):
            if owner is ctx:
                self.answer(cid, False)

    def answer_text(self, text: str, cid: str = "") -> bool:
        """Treat a whole utterance as the reply to the open question (to `cid` alone, if given). Anything else is not an answer."""
        words = plain_answer(text)
        for cid in [cid] if cid else list(self.pending):
            if words in APPROVE:
                if words == "permission granted" and (owner := self.pending.get(cid, (None, None))[1]):
                    owner.granted = True  # not just this step: the rest of that task too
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
        self.set_free(0)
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
