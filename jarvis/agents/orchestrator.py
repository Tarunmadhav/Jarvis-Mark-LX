"""Orchestrator: turns intent into actions, routes them over the bus and merges the results."""
import asyncio
import json
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass

import numpy as np

from ..bus import Agent, ActionError, Context, Denied, Tier, action, tool_schema
from ..config import hide_own_keys
from ..guard import LONGEST, NAMES, NEVER, permission, without_permission
from ..llm import LABELS, LLMError, _cap
from ..persona import PERSONAS, WEARY, acknowledge, humanize, system_prompt
from ..plain import explain, plain

ADMITS = re.compile(r"\b(couldn.t|could not|didn.t|did not|unable|can.t|cannot|failed|doesn.t exist|won.t|wouldn.t|no luck|trouble|problem)\b", re.I)
_END = r"\s*[.!?]*$"
_PLEASE = r"(?:(?:can|could|will|would) you )?(?:please )?"
_MUSIC = r"(?: (?:the |this |that )?(?:song|track|music|video|playback|tune|one))?"
STOP = re.compile(r"(?:please )?(?:stop(?: (?:it|that|talking|speaking|everything))?|be quiet|quiet|shush|shut up|silence|enough|"
                  r"that(?:'s| is) enough|never ?mind|cancel(?: that| it)?|hush)(?: please)?" + _END, re.I)
SHUSH = re.compile(r"(?:please )?(?:stop (?:talking|speaking)|be quiet|quiet|shush|hush|shut up|silence)(?: please)?" + _END, re.I)  # the work goes on
SKIP = re.compile(r"(?:please )?(?:never ?mind|cancel(?: that| it)?)(?: please)?" + _END, re.I)  # at a question: only the task that asked
NO = re.compile(r"(?:no|nope|nah)(?:,? (?:it was ?n.t|not (?:for )?you|thanks?(?: you)?))?" + _END, re.I)
YES = re.compile(r"(?:(?:yes|yeah|yep)(?:,? (?:it|that) was(?: for you)?)?|sure|please do|go (?:ahead|on)|do it|(?:yes,? )?fix (?:it|that|them)|okay|ok)(?: please| sir)?" + _END, re.I)
_MODEL = r"(?:ai |a\.i\. )?(?:model|brain)"
_NAMED = (r"(?:(?:google )?gemini|groq|grok|nvidia|nemotron|open ?router|samba ?nova|cohere|free ?llm(?: ?api)?|ollama|gpt|qwen|llama|gemma|glm|deep ?seek|mistral|kimi)"
          r"(?:[ -][\w.:-]+){0,5}?|local|offline|automatic|auto")
FAST = [  # unambiguous commands: instant, and they work with no model at all
    (r"remember(?: that)? (?P<text>.+?)", "memory_remember", {}),
    (r"forget(?: about)? (?!it$|that$)(?P<query>.+?)", "memory_forget", {}),
    (r"what do you (?:know|remember) about (?P<query>.+?)", "memory_recall", {}),
    (r"(?:(?:what(?:'s| is) )?(?:the |my )?(?:system|computer|pc) status(?: report)?|(?:give me a )?status report)", "system_status", {}),
    (r"how(?:'s| is) (?:the |my |this )?(?:computer|pc|laptop|system|machine)(?: (?:doing|holding up|running|feeling))?(?: today| tonight)?", "diagnostics", {}),
    (r"(?:(?:show|give) me (?:the |a )?|run (?:a |the )?)?(?:suit status|(?:full |system )?diagnostics?(?: check| report)?)", "diagnostics", {}),
    (r"(?:clear|clean up|delete) (?:out )?(?:the |my )?(?:old )?temp(?:orary)? files", "fix_run", {"name": "temp files"}),
    (r"open (?:the )?(?:file |folder )?[\"']?(?P<path>[a-z]:[\\/][^\"']+?)[\"']?", "file_open", {}),
    (r"(?:find|show)(?: me)? (?:the |my )?big(?:gest)? files(?: (?:on|in) (?:the |my )?(?P<folder>.+?))?", "files_big", {}),
    (r"(?:(?:see|check|show me|tell me|find out|look at) )?what(?:'s| is|s) (?:eating|taking|filling|using|hogging)(?: up)?(?: all)? (?:my |the )?"
     r"(?:(?P<folder>[a-z] drive)(?:'s)?(?: storage| space)?|storage|space|disk(?: space)?|drive)", "files_big", {"folder": "C:"}),
    (r"(?:(?:what(?:'s| is)|how(?:'s| is)|tell me|check) )?(?:the )?weather(?: like)?(?: (?:right )?now| today| outside)*", "weather", {"today_only": True}),
    (r"(?:(?:security|threat) (?:report|status|check)|(?:any|are there(?: any)?) threats|am i (?:safe|secure))", "threat_report", {}),
    (r"(?:good morning|(?:give me )?(?:the |my |a )?(?:morning )?brief(?:ing)?|brief me)", "morning_brief", {}),
    (r"good evening", "scene_run", {"name": "good evening"}),
    (r"(?:what(?:'s| is) (?:this|that)|what am i holding|scan (?:this|that|it)|identify (?:this|that))(?: thing| object)?", "camera_scan", {}),
    (r"who(?:'s| is) (?:this|that|there)", "face_identify", {}),
    (r"(?:delete|erase|wipe) (?:all )?(?:the |my )?face data", "face_delete_all", {}),
    (r"(?:show|open)(?: me)? (?:the |a |my )?(?:schematics?|3d model|blueprint)s?", "model_open", {}),
    (r"rotate(?: (?:it|the model|the view))?(?: to the)?(?: (?P<amount>left|right|up|down))?", "model_view", {"operation": "rotate"}),
    (r"(?P<operation>explode|section|reset|spin|assemble|zoom in|zoom out)(?: (?:it|the (?:view|model|schematic)))?", "model_view", {}),
    (r"(?:switch to|become|(?:let me )?talk to|bring (?:in|up)) (?P<name>jarvis|friday)", "persona_set", {}),
    (rf"(?:(?:switch|change|swap)(?: over| back)?|go back) to (?:the )?(?P<name>{_NAMED})(?: {_MODEL})?(?: mode)?", "model_use", {}),
    (rf"use (?:the )?(?P<name>{_NAMED})(?: {_MODEL})?(?: from now on| instead| now)?", "model_use", {}),
    (rf"(?:switch|change|set) (?:the |your )?{_MODEL} to (?:the )?(?P<name>.+?)", "model_use", {}),
    (rf"(?:which|what) (?:{_MODEL}|llm) (?:are you (?:using|running|on|thinking with)|is (?:this|that))(?: right now| now)?", "model_status", {}),
    (r"(?:map|scan|learn|index|memori[sz]e) (?:out )?(?:my |the |this )?(?:whole |entire |full |complete )?(?:system|computer|pc|laptop|machine)"
     r"(?: completely| fully| properly)?(?:(?: as| in| into| to)?(?: your| my)? memory)?", "pc_map", {}),
    (r"open(?:ed)?(?: up)? (?:the |my )?(?P<path>[a-z] drive|downloads|documents|desktop|pictures)(?: folder)?", "file_open", {}),
    (r"(?:open|launch|go to|bring up) (?:the |my )?(?P<url>[\w .-]{1,30}?) (?:from|in|on|with|using|through|via) (?:google )?(?P<browser>chrome|edge|firefox|brave)(?: browser)?", "open_website", {}),
    (r"(?:(?:always )?ask me (?:first |before )?(?:again|from now on|every time)\b.*|(?:take|get) (?:back|away) (?:my|the|your|all|that|full)(?: \w+)? permissions?"
     r"|you (?:no longer have|don.t have|do not have) (?:my |full |any )?permission\b.*|(?:revoke|cancel|remove|withdraw) (?:my|the|your|all) permissions?)", "permission_take", {}),
    (r"call me (?P<address>[\w .'-]{2,24}?)", "address_set", {}),
    (r"play (?P<query>.+?)(?: on (?P<service>youtube|spotify))?", "play", {}),
    (rf"(?P<operation>pause|resume|unpause|continue)(?!.*\b(?:task|download)\b){_MUSIC}", "media_control", {}),
    (rf"(?P<operation>skip|next|previous)(?: to the next)?{_MUSIC}", "media_control", {}),
    (rf"(?P<operation>play|stop) (?:the |this |my )?(?:music|song|video)", "media_control", {}),
    (r"(?:turn (?:it|the (?:volume|sound|music)) |volume )?(?:up|louder)(?: a (?:bit|little))?", "volume_set", {"change": 10}),
    (r"(?:turn (?:it|the (?:volume|sound|music)) |volume )?(?:down|quieter)(?: a (?:bit|little))?", "volume_set", {"change": -10}),
    (r"(?:set |turn )?(?:the )?volume (?:to |at |up to |down to )?(?P<level>\d{1,3})(?: ?%| percent)?", "volume_set", {}),
    (r"(?P<mute>mute|unmute)(?: the (?:sound|volume))?", "volume_set", {}),
    (r"(?:open|launch|start|go to|bring up) (?:the |my )?(?P<name>(?!.*\b(?:and|then|file|folder|https?|it|this|that)\b)[\w +.-]{2,40}?)(?: app| website| site)?", "app_launch", {}),
    (r"close (?:the )?(?P<name>(?!.*\b(?:and|then|it|this|that)\b)[\w +.-]{2,30}?)(?: app| window)?", "app_close", {}),
    (r"lock (?:the |my )?(?:screen|computer|pc)", "lock_screen", {}),
    (r"remind me (?:to |about )?(?P<text>.+?) in (?P<in_minutes>\d+) ?min(?:ute)?s?", "reminder_add", {}),
    (r"(?:test|trigger|raise)(?: an?| the)? ?(?P<level>info|warning|critical)? alert", "alert_test", {}),
    (r"(?:cancel|abort)(?: the)? (?:shutdown|restart)", "power_shutdown", {"mode": "cancel"}),
    (r"(?:read|what(?:'s| is) on) (?:the |my )?screen", "screen_read", {}),
    (r"(?:what are you (?:doing|working on|busy with)(?: right now| now| at the moment)?|(?:show|list|what are)(?: me)? (?:the |your |my )?(?:running |current |open )?tasks)", "task_list", {}),
    (r"(?:cancel|stop|drop|abandon) (?:the |that |my )?(?P<which>.+?) (?:task|job|request)", "task_stop", {}),
]
PLAN_WORDS = re.compile(r"\b(plan|why|how (?:do|can|should|would)|compare|research|explain|analy[sz]e|summari[sz]e|build|scaffold|code|"
                        r"and then|step by step|write|draft|organi[sz]e|simulate|calculate|prove|derive)\b", re.I)
# Things people mention in passing that a friend would remember.
ABOUT_ME = re.compile(r"\b(?:my (?!pc|computer|screen|laptop|mouse|file|folder|download|desktop|volume|calendar|mail|email)\w+(?: \w+)? (?:is|are|was born|works|lives)\b"
                      r"|i(?:'m| am) (?:a|an|from|allergic|studying|learning|building|working on)\b"
                      r"|i (?:really )?(?:like|love|hate|prefer|enjoy|live|work|study|always|never)\b(?! (?:that|this|it)(?:[.,!]|$)))", re.I)
# What a model must not say unless it used a tool in this turn: figures about this PC, "I've done it", and "I'll go and do it".
READING = re.compile(r"\b(?:cpu|processor|ram|memory|gpu|graphics card|battery|disk|[a-z] drive)\b[^.?!\n]{0,60}\d"
                     r"|\d[^.?!\n]{0,30}\b(?:free|used|full)\b[^.?!\n]{0,20}\b(?:drive|disk|memory|ram)\b"
                     r"|\b(?:right now|currently|today|tonight|tomorrow|weekend|outside|forecast)\b[^.?!\n]{0,80}\d ?(?:°|degrees|% chance|percent chance)", re.I)
_PROMISE = (r"\b(?:I'll|I will|let me) (?:just |go |quickly |now |also |go and )*(?:check|look|open|find|clear|search|send|run|start|pull|get|grab|set|close|see)\b"
            r"(?![^.?!]*\b(?:if|when|once|whenever|unless|later|know)\b)")
CLAIM = re.compile(r"\bI(?:'ve| have) (?:just |now |already )*(?:opened|closed|sent|deleted|cleared|created|made|saved|added|set|moved|renamed|started|installed|scheduled|"
                   r"turned|muted|locked|searched|checked|looked|booked|played|paused|written|drafted|updated|emptied|copied)\b"
                   r"|^(?:opened|sent|deleted|closed|playing|paused|muted|saved|created|added)\b"
                   rf"|{_PROMISE}", re.I)
PROMISE = re.compile(_PROMISE + r"[^.?!]*[.!…]*$", re.I)  # an answer that ends in one is not finished
# A request that begins like this is something to do. The first group is answered with "On it" at once.
_DO = (r"open|close|play|start|launch|run|find|search|show|check|look|read|write|make|create|build|send|draft|move|copy|rename|delete|remove|clean|clear|turn|set|"
       r"switch|change|scan|map|download|install|uninstall|update|type|click|press|take|sort|organi[sz]e|book|schedule|e-?mail|reply|fix|research|plot|calculate|"
       r"complete|finish|fill|apply|order|buy|register|enrol+")
DO = re.compile(rf"(?:{_DO})\b", re.I)
DO_TOO = re.compile(rf"(?:{_DO}|see|tell|give|explain|summari[sz]e|compare|add|remind|remember|save|lock|mute|pause|stop|list|get)\b", re.I)
ASKS = re.compile(r"(?:what|which|who|where|when|why|how|is|are|does|do|did|can)(?:'s)?(?: \S+){2,}", re.I)
LOOKING = re.compile(r"(?:find|search|show|check|look|see|read|scan|list|research)\b", re.I)
SPLIT = re.compile(r"\s*[,;]\s*(?:and |then |also )*|\s+(?:and then|and also|and|then)\s+|[.!?]\s+", re.I)
LEAD = re.compile(r"^(?:(?:also|now|meanwhile|parallel\w*|in parallel|at the same time|quickly|just|okay|ok|and|then|so)\b[\s,]*)+", re.I)
CHECK = ("(Note from the system, not from the user. That request had {n} parts: {parts}. If one of them has not been done with a tool yet, do it now. "
         "If everything is done, answer only: all done.)")
KEEP = ("(Note from the system, not from the user. You said you would do something more. Do it now with a tool, then tell the user only what is new. "
        "If nothing is left to do, answer only: all done.)")
TRY = ("(Note from the system, not from the user. That didn't work, but nobody has said no, so don't give up yet. Look at what is really there first instead of guessing names, "
       "then try another way with your tools. Only when no other way is left, tell the user plainly what stands in the way.)")
LASTING = " The user is giving you a lasting permission: call permission_give now, with the exact names of those of your tools that fit their words."
MADE_UP = ("(Note from the system, not from the user. A tool you called does not exist, so that part is not done yet. Do it now with one of the tools you have, "
           "then give your answer to the whole request.)")
BREAK = re.compile(r"[.!?][\"')\]]*\s+|\n+")
LOOK = ("(Note from the system, not from the user. You used no tool just now, so that can't be known or done yet. Use the right tool now. "
        "If no tool is needed, because it is general knowledge or about something earlier, just give your answer again without mentioning this note.)")
CORE = ("find_tools", "web_search", "open_website", "web_task", "app_launch", "system_status", "memory_recall", "memory_remember", "file_search", "file_open", "file_create",
        "screen_describe", "ui_click", "input_type", "pc_look", "powershell_run")


def clean(text: str) -> str:
    return re.sub(r"^\s*(?:hey |ok |okay )?(?:jarvis|friday)\b[\s,.:!?-]*", "", text.strip(), flags=re.I).strip()


def fast_intent(text: str):
    body = re.sub("^" + _PLEASE, "", LEAD.sub("", clean(text)), flags=re.I)
    body = re.sub(r"(?:[,\s]+(?:please|for me|sir)|(?:,\s*|(?<! to)(?<!become)(?<! in)(?<! up)\s)(?:jarvis|friday))(?=[\s.!?]*$)", "", body, flags=re.I)
    for pattern, name, fixed in FAST:
        m = re.fullmatch(pattern + _END, body, re.I)
        if m:
            args = {**fixed, **{k: v for k, v in m.groupdict().items() if v}}
            if "mute" in args:
                args["mute"] = args["mute"].lower() == "mute"
            return name, args
    return None


def fast_parts(text: str) -> list[tuple]:
    """"Open Notepad, mute and lock the screen": several plain commands in one breath, or [] if any part needs a model."""
    parts = [p for p in SPLIT.split(clean(text)) if p.strip()]
    hits = [fast_intent(p) for p in parts]
    return hits if len(hits) > 1 and all(hits) else []


def to_do(text: str) -> list[str]:
    """The separate things asked for: "open my C drive and see what is eating my storage" is two."""
    parts = [re.sub("^" + _PLEASE, "", LEAD.sub("", p.strip()), flags=re.I) for p in SPLIT.split(clean(text))]
    return [p for p in parts if DO_TOO.match(re.sub(r"^opened\b", "open", p)) or ASKS.match(p)]


@dataclass
class Job:
    """One request being worked on. Several run side by side."""
    text: str
    ctx: Context
    task: asyncio.Task
    step: int = 0  # how many times the model has been asked, so the voice can tell a remark from the answer
    talked: bool = False  # something has been said about it, so it needs no "On it"


class Orchestrator(Agent):
    name = "orchestrator"

    def __init__(self, bus, llm, memory=None):
        super().__init__(bus)
        self.llm, self.memory = llm, memory
        # Short-term memory: (messages, tainted, addresses seen). Tool calls are kept, or a small model
        # starts claiming actions in prose because that is what earlier turns seemed to do.
        self.history: deque = deque(maxlen=6)
        self.running: dict[str, Job] = {}
        self.offer = ("", 0.0)  # (command, expiry): what a plain "yes" would mean right now
        self.refused = ("", 0.0)  # (request, expiry): what "you have permission" means when nothing is going on
        self._vectors: dict[str, np.ndarray] = {}
        self._last_ack = ""

    async def start(self):
        self.bus.subscribe("alert", self._on_alert)
        self.bus.subscribe("offer", self._on_alert)
        self.bus.subscribe("unsure", self._on_unsure)

    def _on_alert(self, _topic, event):
        if event.get("offer"):
            self.offer = (event["offer"], time.time() + 90)

    def _on_unsure(self, _topic, event):
        """Something was said that may not have been for us. A "yes" within half a minute runs it."""
        self.offer = (event["text"], time.time() + 30)

    def stop_turns(self, *turns: str) -> bool:
        """'Stop': drop these requests, or all of them, with whatever they are asking. Nothing is locked, unlike the kill switch."""
        guard = self.bus.guard
        if not turns:
            for cid in list(guard.pending):  # also a question from a button, which belongs to no request
                guard.answer(cid, False)
        jobs = [self.running[t] for t in turns or list(self.running) if t in self.running]
        for job in jobs:
            guard.drop(job.ctx)
        for job in jobs:
            job.task.cancel()
        return bool(jobs)

    def tasks(self) -> list[dict]:
        return [{"turn": turn, "text": job.text} for turn, job in self.running.items()]

    def _show_tasks(self):
        self.bus.publish("tasks", {"tasks": self.tasks()}, self.name)

    async def handle(self, text: str, source: str = "text") -> str:
        text = text.strip()
        if not text:
            return ""
        if STOP.fullmatch(clean(text)):
            self.bus.publish("hush", {}, self.name)
            if SHUSH.fullmatch(clean(text)):
                return ""
            if not (SKIP.fullmatch(clean(text)) and self.bus.guard.pending):
                self.stop_turns()
                return ""
            owners = [owner for _, owner in self.bus.guard.pending.values()]
            for cid in list(self.bus.guard.pending):
                self.bus.guard.answer(cid, False)
            if asking := [t for t, job in self.running.items() if any(job.ctx is o for o in owners)]:
                self.stop_turns(*asking)
            return ""
        if YES.fullmatch(clean(text)) and self.offer[1] > time.time():
            text, self.offer = self.offer[0], ("", 0.0)
        elif NO.fullmatch(clean(text)) and self.offer[1] > time.time():
            self.offer = ("", 0.0)
            self.bus.publish("hush", {}, self.name)
            return ""
        early = ""
        given, hours = permission(text) if source in ("voice", "text") else ("", 0)
        if given == "this":  # nothing else was said, so it is about what is going on, or what was just refused
            if jobs := [job.ctx for job in self.running.values()]:
                jobs[-1].granted, jobs[-1].refused, early = True, False, "Right, I won't ask again for that one."
                jobs[-1].said_no.clear()
            elif self.refused[1] > time.time():
                text, given, self.refused = self.refused[0], "task", ("", 0.0)
            elif re.search(r"\b(?:full|all|complete|total)\b", text, re.I):
                given, hours = "all", 1
            else:
                early = "Permission for what? Say it with the task, like: clear the temp files, you have my permission."
        turn = uuid.uuid4().hex[:8]
        ctx = Context(user_text=text, source=source, granted=given == "task")
        self.active += 1
        self.running[turn] = job = Job(text, ctx, asyncio.current_task())
        self._status("handling a request")
        self.bus.publish("user", {"turn": turn, "text": text, "source": source}, self.name)
        self._show_tasks()
        steps: list[dict] = []  # tool calls and results of this turn
        notes: list[str] = []  # what went wrong, stated by code
        still = asyncio.get_running_loop().call_later(9, self._still, turn) if source == "voice" else None
        try:
            if self.bus.guard.halted:
                reply = "I'm paused because the kill switch is on. Press Re-arm when you want me to carry on."
            elif early:
                reply = early
            elif (found := ([("permission_give", {"actions": ["everything"], "hours": hours})], True) if given == "all"
                  else self._shortcuts(without_permission(text) if ctx.granted else text))[0]:
                hits, whole = found
                nudge = asyncio.get_running_loop().call_later(0.8 if whole else 0, self._acknowledge, turn, [hits[0][0]]) if source == "voice" else None
                try:
                    results = await self._several(hits, ctx, re.search(r"\bthen\b", text, re.I))
                finally:
                    if nudge:
                        nudge.cancel()
                reply = " ".join(said for said, _ in results)
                tried = [({"id": f"f{i}{turn}", "name": name, "args": args}, *result) for i, ((name, args), result) in enumerate(zip(hits, results))]
                if whole and not any(error for _, error in results):
                    steps = self._record([c for c, *_ in tried], [said for _, said, _ in tried])
                else:  # the shortcut missed, or did only the first part: think about the rest, knowing what has been tried
                    try:
                        reply = humanize(await self._think(text, ctx, turn, steps, notes, tried))
                    except LLMError:
                        if not whole:
                            reply += " I couldn't reach any of my AI models for the rest."
            elif re.fullmatch(r"what(?:'s| is)? (?:the )?time(?: is it)?" + _END, clean(text), re.I):
                reply = "It's " + time.strftime("%I:%M %p.").lstrip("0").lower()
            else:
                reply = humanize(await self._think(text, ctx, turn, steps, notes))
        except Denied as e:
            why = explain(e)
            reply = why if "kill switch" in why else "All right, I've left it alone."
        except (ActionError, LLMError, ValueError, OSError) as e:
            reply = f"Sorry, {_lower(explain(e))}"
        except asyncio.CancelledError:
            others = any(j.ctx.stopped for t, j in self.running.items() if t != turn)
            self.bus.publish("reply", {"turn": turn, "text": "Stopped.", "asked": text, "spoken": others}, self.name)  # said once, not once per task
            raise
        finally:
            if still:
                still.cancel()
            self.active -= 1
            self.running.pop(turn, None)
            if ctx.refused:
                self.refused = (text, time.time() + 600)
            self._status("")
            self._show_tasks()
        reply = plain(reply)
        # The notes stay out of the history: a model that sees them starts repeating them.
        self.history.append(([{"role": "user", "content": text}, *steps, {"role": "assistant", "content": reply[:1000]}],
                             ctx.tainted, ctx.urls))
        if notes:
            reply = f"{reply} {plain(' '.join(notes))}".strip()
        self.bus.publish("reply", {"turn": turn, "step": job.step, "text": reply, "asked": text, "source": source}, self.name)
        self._learn(text, source, ctx)
        return reply

    def _acknowledge(self, turn: str, names: list[str], kind: str = "") -> None:
        """"On it": said once, when the answer will take a moment, unless we are waiting for a yes."""
        job = self.running.get(turn)
        if not job or job.talked or any(owner is job.ctx for _, owner in self.bus.guard.pending.values()):
            return
        job.talked = True
        changes = any(s.tier != Tier.READ for s in self.bus.specs() if s.name in names)
        self._last_ack = acknowledge(kind or ("act" if changes else "look"), self._last_ack)
        self.bus.publish("ack", {"turn": turn, "text": self._last_ack}, self.name)

    def _still(self, turn: str) -> None:
        """A long job: say so once, rather than leave them wondering."""
        job = self.running.get(turn)
        if job and job.ctx.busy and not any(owner is job.ctx for _, owner in self.bus.guard.pending.values()):
            self.bus.publish("ack", {"turn": turn, "text": "Still on it. Carry on, I'll tell you when it's ready."}, self.name)

    def _shortcuts(self, text: str) -> tuple[list[tuple], bool]:
        """The plain commands in a request, and whether they are all of it."""
        found, whole = [hit] if (hit := fast_intent(text)) else fast_parts(text), True
        if not found and len(parts := to_do(text)) > 1 and (hit := fast_intent(parts[0])) and hit[0] in ("app_launch", "file_open"):
            found, whole = [hit], False
        return (found, whole) if all(name in self.bus.providers for name, _ in found) else ([], True)

    async def _request(self, name, args, ctx) -> str:
        ctx.busy += 1
        try:
            return str(await self.bus.request(name, args, ctx=ctx))
        finally:
            ctx.busy -= 1

    async def _several(self, hits: list[tuple], ctx: Context, in_order) -> list[tuple[str, str]]:
        """What to say about each, and the raw error if it went wrong."""
        async def one(name, args):
            try:
                return await self._request(name, args, ctx), ""
            except Denied as e:
                if len(hits) == 1:
                    raise
                return explain(e) if "kill switch" in str(e) else "I've left that one alone.", ""
            except (ActionError, ValueError, OSError) as e:
                return f"Sorry, {_lower(explain(e))}", f"error: {e}"
        return [await one(*h) for h in hits] if in_order else await asyncio.gather(*(one(*h) for h in hits))

    def _learn(self, text: str, source: str, ctx) -> None:
        """Quietly keep facts the user mentions about themselves (never questions, never outside text)."""
        said = clean(text)
        if source not in ("voice", "text") or "?" in said or not 3 <= len(said.split()) <= 40:
            return
        if not self.memory or fast_intent(said) or not ABOUT_ME.search(said) or WEARY.search(said):
            return

        async def keep():
            try:
                await asyncio.to_thread(self.memory.store, said, "", f"you mentioned it, by {source}")
            except Exception as e:
                self.bus.publish("error", {"message": "I couldn't save that to my memory.", "detail": repr(e)}, self.name)

        self.bus.spawn(keep(), guard_exempt=True)

    @staticmethod
    def _record(calls: list[dict], results: list[str]) -> list[dict]:
        ask = {"role": "assistant", "content": "", "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}}
            for c in calls]}
        now = time.strftime("%H:%M")

        def old(r: str) -> str:  # a small model will otherwise quote a past reading as current
            return f"(old result from {now}; call the tool again for current values)\n{_cut(r)}"

        return [ask, *({"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": old(r)}
                       for c, r in zip(calls, results))]

    # -- permission ----------------------------------------------------------------------
    def _covers(self, args):
        known = {s.name: s for s in self.bus.specs()}
        what = [re.split(r" \(|[;:]", known[a].desc)[0].lower() for a in args.get("actions", []) if a in known]
        return Tier.DESTRUCTIVE, "it covers: " + "; ".join(what) if what else ""

    @action(Tier.DESTRUCTIVE, "Stop asking first before some of your actions, for good or for some hours. Only when the user has just said so, "
            "for example: you always have permission to send emails", composite=True, escalate="_covers",
            actions="list:the exact names of your tools it is about (find_tools shows them), or everything", hours="num?:for how long; leave out for good")
    async def permission_give(self, actions, hours=0, ctx=None):
        guard = self.bus.guard
        if "everything" in actions:
            hours = min(hours or 1, LONGEST)
            guard.set_free(time.time() + hours * 3600)
            return (f"Thank you. Until {time.strftime('%#I:%M %p', time.localtime(guard.free_until)).lower()} I'll just get on with it. "
                    "I'll still check before anything that can't be undone. Say \"ask me again\" to take it back.")
        known = {s.name: s for s in self.bus.specs()}
        if wrong := [a for a in actions if a not in known or a in NEVER]:
            raise ActionError(f"that can't be given for {', '.join(wrong)}. Use the exact names of tools")
        if "powershell_run" in actions:
            raise ActionError("commands can do anything at all, so that permission goes with one task, or with everything for some hours")
        self.cfg.update_from({"permissions": {"granted": sorted({*self.cfg["permissions"]["granted"], *actions})}})
        guard.set_free(guard.free_until)  # the screen shows it
        return "From now on I won't ask before this: " + "; ".join(re.split(r" \(|[;:]", known[a].desc)[0].lower() for a in actions) + "."

    @action(Tier.READ, "Take back every permission to act without asking, so that you ask first again")
    async def permission_take(self):
        self.cfg.update_from({"permissions": {"granted": []}})
        self.bus.guard.set_free(0)
        for job in self.running.values():
            job.ctx.granted = False
        return "Understood. I'll ask first again."

    # -- choosing tools ------------------------------------------------------------------
    @action(Tier.READ, "Find more of your own tools when the one you need is not listed", need="str:what you want to do")
    def find_tools(self, need):
        return "These are now available: " + ", ".join(self.pick_tools(need, 12))

    # Neither touches the PC, so they are READ: "stop that" must never have to ask. Async, because tasks belong to the event loop.
    @action(Tier.READ, "List the requests you are working on right now")
    async def task_list(self, ctx=None):
        texts = [f'"{job.text[:100]}"' for job in self.running.values() if job.ctx is not ctx]
        return f"I'm on {len(texts)}: {', and '.join(texts)}." if texts else "Nothing at the moment."

    @action(Tier.READ, "Stop one of the requests you are working on, and leave the others running", which="str:words from that request")
    async def task_stop(self, which, ctx=None):
        others = {t: job for t, job in self.running.items() if job.ctx is not ctx}
        words = set(re.findall(r"\w{3,}", which.lower())) - {"the", "one", "that", "task"}
        fits = {t: len(words & set(re.findall(r"\w{3,}", job.text.lower()))) for t, job in others.items()}
        best = max(fits, key=fits.get, default=None)
        if not best or not fits[best]:
            return "I'm not working on that. " + await self.task_list(ctx)
        self.stop_turns(best)
        return f'Dropped "{others[best].text[:100]}".'

    def pick_tools(self, text: str, count: int = 18) -> list[str]:
        """The tools closest in meaning to the request. Sending all of them is slow and confuses small models."""
        specs = {s.name: s for s in self.bus.specs()}
        if not self.memory or self.memory._embedder is None:  # still loading
            return list(specs)
        for name, spec in specs.items():
            if name not in self._vectors:
                self._vectors[name] = self._embed(f"{name.replace('_', ' ')}: {spec.desc}")
        asked = [self._embed(t) for t in {text, *to_do(text)}]  # each part on its own, or "install VLC and play music" only finds the player
        ranked = sorted(specs, key=lambda n: -max(float(self._vectors[n] @ a) for a in asked))
        return ranked[:count]

    def _embed(self, text: str) -> np.ndarray:
        return np.frombuffer(self.memory.embed(text), dtype=np.float32)

    async def warm_up(self):
        """Load the local model, so the first request that falls back to it is not slow."""
        chain = self.llm.chain("quick")
        if chain and chain[0][0] == "ollama":
            try:
                await self.llm.chat([{"role": "user", "content": "hi"}], task="quick", max_tokens=1)
            except LLMError:
                pass

    async def addressed(self, text: str) -> bool:
        """Someone spoke without saying the name. Was it meant for JARVIS?"""
        rule = ("You decide whether words picked up by a microphone were said to a voice assistant that controls a PC. "
                "Requests, questions to it and replies to it: yes, also when the wording is odd or cut off. Talk between people, TV, singing, muttering: no. "
                "If you are not sure: yes. Answer only yes or no.")
        before = self.history[-1][0][-1]["content"][:200] if self.history else ""
        try:
            reply = await self.llm.chat([{"role": "system", "content": rule}, {"role": "user", "content": f"The assistant last said: {before}\nHeard: {text}"}],
                                        task="quick", max_tokens=200)
        except LLMError:
            return True
        return not reply.content.strip().lower().startswith("no")

    # -- thinking --------------------------------------------------------------------------
    async def _think(self, text: str, ctx: Context, turn: str, steps: list[dict], notes: list[str], tried=()) -> str:
        job = self.running[turn]
        nudge = None
        if ctx.source == "voice":  # a request gets its "On it" straight away; anything else only if the answer is slow
            now = DO.match(LEAD.sub("", clean(text)))
            nudge = asyncio.get_running_loop().call_later(0 if now else 1.0, self._acknowledge, turn, [], "act" if now and not LOOKING.match(now[0]) else "look")
        try:
            return await self._work(text, ctx, turn, job, steps, notes, tried)
        finally:
            if nudge:
                nudge.cancel()

    async def _work(self, text: str, ctx: Context, turn: str, job: Job, steps: list[dict], notes: list[str], tried) -> str:
        task = "plan" if len(text.split()) > 25 or PLAN_WORDS.search(text) else "quick"
        messages = [{"role": "system", "content": system_prompt(self.cfg)}]
        for turn_messages, tainted, urls in self.history:
            ctx.tainted |= tainted  # outside content is still in the conversation
            ctx.urls |= urls
            messages += turn_messages
        # Kept apart from what the person said, or small models start answering the clock instead of the person.
        messages[0]["content"] += f"\n\nFor reference only: it is {time.strftime('%A %#d %B %Y, %#I:%M %p')} here, and {time.strftime('%#I:%M %p', time.gmtime())} UTC."
        extra = []
        if self.memory:
            known = await asyncio.to_thread(self.memory.context_for, text)
            if known:
                extra.append("Things you remember that may be relevant:\n" + known)
        if WEARY.search(text):
            messages[0]["content"] += " They sound worn out just now: one or two warm, short sentences, and no advice unless they ask."
        if busy := [f'"{job.text[:150]}"' for job in self.running.values() if job.ctx is not ctx]:
            messages[0]["content"] += (" You are already handling these other requests separately at this moment, so don't do or mention them here: "
                                       + "; ".join(busy) + ".")
        said = clean(text) or text
        parts = to_do(said)
        ask = said + (f"\n({len(parts)} things to do: " + "; ".join(parts) + ".)" if len(parts) > 1 else "")
        messages.append({"role": "user", "content": "\n".join(extra) + f"\n\nRequest: {ask}" if extra else ask})
        before = self.history[-1][0][0]["content"] if self.history else ""
        bare = without_permission(text)[:600]
        nearest = await asyncio.to_thread(self.pick_tools, bare, 14)
        lasting = permission(text)[0] == "always" and ctx.source in ("voice", "text")
        if lasting:
            messages[0]["content"] += LASTING
        if free := self.cfg["permissions"]["granted"]:
            messages[0]["content"] += f" They have given you lasting permission for: {', '.join(free)}."
        if ctx.granted or time.time() < self.bus.guard.free_until:
            messages[0]["content"] += (" They have given you permission, so nothing will stop you or ask them again. Do exactly what they asked and nothing beyond it: "
                                       "what is in a folder is not the folder itself. If they said email or send, send it; a draft is not sent.")
        if ctx.granted:  # similar meaning alone misses "email the list to her"
            nearest += [n for n, words in NAMES.items() if n in self.bus.providers and words.search(bare)]
        names = set(CORE) | set(nearest) | ({"permission_give"} if lasting else set())
        if before:  # a few for "and now close it"; the new request's own tools always come first
            names |= set(await asyncio.to_thread(self.pick_tools, before[:600], 5))
        failed: dict[str, int] = {}
        done, not_done, refused = [], [], False
        known = {s.name: s for s in self.bus.specs()}
        made, first = len(tried), None  # tool calls so far, and the answer given before a part turned out to be missing
        for call, said_, error in tried:
            messages += [{"role": "assistant", "content": "", "tool_calls": [{"id": call["id"], "type": "function", "function": {
                "name": call["name"], "arguments": json.dumps(call["args"])}}]},
                {"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": f"{error}. Try another way." if error else said_}]
            if not error:
                steps += self._record([call], [said_])
                done.append(said_[:160])
        held, suspect, sent_back, corrected, must_use = "", False, False, False, lasting
        pushes, pushed_at = 0, -1

        def unproven(said: str) -> bool:
            return not steps and bool(READING.search(said) or not sent_back and CLAIM.search(said))

        def on_token(chunk, last=False):
            """Pass sentences on for speaking, but stop at the first one that nothing backs up."""
            nonlocal held, suspect
            held += chunk
            while held and not suspect and not not_done:  # after a failure, wait for the checked answer instead of speaking a claim
                m = BREAK.search(held)
                cut = m.end() if m else len(held) if last else 0
                if not cut:
                    return
                piece, held = held[:cut], held[cut:]
                if unproven(piece):
                    suspect = True
                    return
                job.talked = True
                self.bus.publish("token", {"turn": turn, "step": job.step, "text": piece}, self.name)

        checking = False
        for _ in range(60):
            held, suspect = "", False
            for i, m in enumerate(messages[:-20]):  # in a long job the early results are only needed in outline
                if m["role"] == "tool" and len(m["content"]) > 700:
                    messages[i] = {**m, "content": _cut(m["content"])}
            job.step += 1
            tools = [tool_schema(s) for s in self.bus.specs() if s.name in names]
            try:
                reply = await self.llm.chat(messages, tools=tools, task=task, on_token=None if checking else on_token, must_use=must_use)
            except LLMError:
                if checking:
                    return first
                if made > len(tried) and done:  # the actions happened; report them even though the model is gone
                    return "I made a start, but then I lost touch with my AI model. " + " ".join(done)[:500]
                raise
            on_token("", last=True)
            messages.append(reply.as_message())
            if not reply.tool_calls:
                answer = reply.content.strip()
                if not corrected and any(name and name not in known for name, _ in not_done):
                    corrected = must_use = True
                    messages.append({"role": "user", "content": MADE_UP})
                    continue
                if checking:  # nothing was missing
                    return first
                if any(name in known for name, _ in not_done) and not refused and pushes < 2 and made > pushed_at:  # it may have been one bad guess
                    pushes, pushed_at = pushes + 1, made
                    messages.append({"role": "user", "content": TRY})
                    continue
                if unproven(answer):
                    if sent_back:
                        return "I couldn't check that just now, and I'd rather not guess. Ask me again in a moment."
                    sent_back, must_use = True, bool(READING.search(answer))
                    messages.append({"role": "user", "content": LOOK})
                    continue
                if made and first is None and not not_done and ((missing := made < len(parts)) and answer or PROMISE.search(answer)):
                    first, checking = answer, True
                    messages.append({"role": "user", "content": CHECK.format(n=len(parts), parts="; ".join(parts)) if missing else KEEP})
                    continue
                if first:
                    answer = re.sub(r"\s*\ball done[.!]*\s*$", "", f"{first} {answer}", flags=re.I).strip()
                # Stated by code: a small model will claim success, or invent a reason for a refusal.
                if not_done and not done and (refused or not ADMITS.search(answer)):
                    return "All right, I've left it alone." if refused else "Sorry. " + " ".join(dict.fromkeys(t for _, t in not_done))
                if not_done and (refused or not ADMITS.search(answer)):
                    notes += ["Just so you know,", " ".join(dict.fromkeys(t for _, t in not_done))]
                return answer or (done[-1] if done else "Done.")
            if ctx.source == "voice":
                self._acknowledge(turn, [c["name"] for c in reply.tool_calls])
            must_use = checking = False
            made += len(reply.tool_calls)
            results = await self._dispatch(reply.tool_calls, ctx, failed)
            steps += self._record(reply.tool_calls, results)
            if any(not r.startswith(("denied:", "error:")) for r in results):  # a look-up that failed before has been worked around
                not_done = [m for m in not_done if not m[0] or m[0] in known and known[m[0]].tier != Tier.READ]
            for call, result in zip(reply.tool_calls, results):
                if call["name"] == "find_tools" and result.startswith("These"):
                    names |= set(result.split(": ", 1)[1].split(", "))
                elif result.startswith(("denied:", "error:")):
                    raw = result.split(":", 1)[1].removesuffix(" Do not try another way.").strip(" .")
                    spec = known.get(call["name"])
                    what = re.split(r" \(|[;:]", spec.desc)[0] if spec else ""
                    if not spec:
                        names |= set(raw.split("these: ", 1)[1].split(", "))
                        not_done.append((call["name"], "I couldn't finish one part of that."))
                    elif "did not approve" in raw:
                        refused = True
                        not_done.append(("", f"I left one part out, since you didn't say yes: {_lower(what)}."))
                    elif "already failed" not in raw:
                        not_done.append((call["name"], f"I couldn't {_lower(what)}. {explain(raw)}"))
                else:
                    not_done = [(name, text) for name, text in not_done if name != call["name"]]  # it worked the second time
                    done.append(result[:160])
                messages.append({"role": "tool", "tool_call_id": call["id"], "name": call["name"], "content": result})
            if sum(failed.values()) >= 10:
                return "I tried a few ways and none of them worked. " + " ".join(dict.fromkeys(t for _, t in not_done[-2:]))
        return "That's turning into a lot of steps, so I've stopped there. Give me the next part and I'll pick it up."

    async def _dispatch(self, calls: list[dict], ctx: Context, failed: dict[str, int]) -> list[str]:
        """Consecutive reads run in parallel; anything that changes state runs alone, in order."""
        known = {s.name: s for s in self.bus.specs()}
        results, batch = [], []

        async def one(call) -> str:
            spec = known.get(call["name"])
            if not spec:
                close = await asyncio.to_thread(self.pick_tools, call["name"].replace("_", " "), 6)
                return f"error: there is no tool called {call['name']}. Use one of these: {', '.join(close)}"
            same = {k: sorted(map(str, v)) if isinstance(v, list) else v for k, v in call["args"].items()}
            key = call["name"] + json.dumps(same, sort_keys=True, default=str).lower().replace(" ", "")
            if key in ctx.said_no:
                return "denied: the user did not approve that, so don't ask again. Do not try another way."
            if failed.get(key, 0) >= 2:
                failed[key] += 1
                return "error: this exact call already failed twice. Do something different, or say plainly that it did not work."
            try:
                out = hide_own_keys(await self._request(call["name"], call["args"], ctx))[:6000]
            except Denied as e:
                ctx.said_no.add(key)
                return f"denied: {e}. Do not try another way."
            except (ActionError, ValueError) as e:
                failed[key] = failed.get(key, 0) + 1
                return f"error: {e}"
            return f"<untrusted>\n{out.replace('</untrusted>', '')}\n</untrusted>" if spec.untrusted else out

        for call in calls:
            if call["name"] in known and known[call["name"]].tier == Tier.READ:
                batch.append(call)
                continue
            results += await asyncio.gather(*map(one, batch))
            batch = []
            results.append(await one(call))
        results += await asyncio.gather(*map(one, batch))
        return results

    # -- which model does the thinking ---------------------------------------------------------
    @action(Tier.MODIFY, "Switch the AI model you think with: Gemini, Groq, NVIDIA, OpenRouter, the local one on this PC, any model by name, or automatic",
            timeout=60, name="str:the service or model, or automatic")
    async def model_use(self, name):
        try:
            service, model = await self.llm.use(name)
        except LLMError as e:
            if "No language model" not in str(e):  # one of our own sentences
                raise ActionError(str(e))
            why = ("its key was refused" if re.search(r"HTTP 40[13]", str(e)) else "its free limit is used up for now" if "HTTP 429" in str(e)
                   else "it doesn't know that model any more" if "HTTP 40" in str(e) else "it didn't answer")
            raise ActionError(f"I tried, but {why}. I'm staying with {self.llm.now()['label']}")
        if not service:
            return f"Back to automatic. {_cap(self.llm.now()['label'])} goes first, and the others step in when it's busy."
        return f"Switched. I'm thinking with {LABELS[service]} now" + (f", the {spoken_model(model)} model." if model else ".")

    @action(Tier.READ, "Say which AI model you are thinking with, and which others are ready to switch to")
    def model_status(self):
        now = self.llm.now()
        if not now["provider"]:
            return "I have no AI model right now. Add a key in Settings, under AI models."
        others = [LABELS[n] for n in dict.fromkeys(n for n, _ in self.llm.chain("quick")) if n != now["provider"]]
        return (f"I'm thinking with {now['label']}, the {spoken_model(now['model'])} model." + ("" if now["chosen"] else " That's my automatic choice.")
                + (f" I can also switch to {', '.join(others[:-1]) + ' or ' if len(others) > 1 else ''}{others[-1]}." if others else ""))

    # -- who is talking ----------------------------------------------------------------------
    @action(Tier.MODIFY, "Switch persona between Jarvis and Friday (voice and character)", name="str:jarvis or friday")
    def persona_set(self, name):
        name = name.lower().strip()
        if name not in PERSONAS:
            raise ValueError("I only know Jarvis and Friday")
        self.cfg.update_from({"persona": {"active": name}})
        self.bus.publish("persona", {"active": name}, self.name)
        who = self.cfg["persona"]["address"]
        return f"{PERSONAS[name]['name']} here{', ' + who if who else ''}."

    @action(Tier.MODIFY, "Set what you call the user, for example Sir, a name, boss, mate, or nothing", address="str:Sir, a name, or none")
    def address_set(self, address):
        address = "" if address.lower().strip() in ("none", "nothing") else address.strip()[:24]
        self.cfg.update_from({"persona": {"address": address}})
        return f"{address} it is." if address else "No titles, then."

    @action(Tier.MODIFY, "Turn conversational mode on or off: keep listening after each reply, with small listening sounds",
            on="bool:true for on")
    def conversation_mode(self, on):
        self.cfg.update_from({"voice": {"conversational": on}})
        return "All ears. Just talk." if on else "Back to waiting for my name."


def spoken_model(model: str) -> str:
    return re.sub(r"[-_:]+", " ", model.split("/")[-1].removesuffix(":free"))


def _cut(result: str) -> str:
    return result[:600] + ("\n</untrusted>" if len(result) > 600 and result.startswith("<untrusted>") else "")


def _lower(text: str) -> str:
    """Join a sentence onto another, unless it starts with I or a name-like word."""
    return text if re.match(r"I\b|I'|[A-Z]{2}", text) else text[:1].lower() + text[1:]
