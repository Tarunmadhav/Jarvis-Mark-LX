"""Typed messages over asyncio queues, plus the Agent base class.

Every action an agent exposes is reached only through Bus.request, and Agent._handle asks the
Guard before running it.
"""
import asyncio
import inspect
import json
import time
import uuid
from dataclasses import dataclass, field
from enum import IntEnum

from .config import redact


class Tier(IntEnum):
    READ = 0
    MODIFY = 1
    DESTRUCTIVE = 2


class Denied(Exception):
    pass


class ActionError(Exception):
    pass


@dataclass
class Context:
    """State for one user request. `tainted` = the model has seen text a stranger could have written."""
    user_text: str = ""
    source: str = "text"
    tainted: bool = False
    granted: bool = False  # the person said "you have my permission" with this request
    named: set = field(default_factory=set)  # actions that permission covers although something from outside has been read
    refused: bool = False  # the person has said no to something in this request
    stopped: bool = False  # the person called this request off: nothing more may start
    urls: set = field(default_factory=set)
    busy: int = 0  # actions running for it right now
    guest: bool = False  # it was said in a voice that isn't the owner's: done as usual, but no permission comes from it
    standing: bool = False  # a routine that the person set up together with their permission; user_text holds their words
    private: bool = False  # the answer holds something no AI service may see, such as bank figures: it is shown, and not kept in the conversation
    now: str = ""  # what it is doing at this moment, for the screen
    said_no: set = field(default_factory=set)  # exact calls the person refused, so the same question never comes twice


@dataclass
class Message:
    type: str  # request | response | error | event
    src: str
    dst: str
    action: str
    payload: dict
    reply_to: str = ""
    ctx: Context | None = None  # in-process only, never logged
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: float = field(default_factory=time.time)


@dataclass
class Spec:
    name: str
    tier: Tier
    desc: str
    params: dict  # name -> (type, required, description)
    escalate: object = None  # args -> (Tier, reason) | None
    composite: bool = False  # only calls other actions, so takes no lock of its own
    untrusted: bool = False  # result may contain attacker-controlled text
    internal: bool = False  # not offered to the model, not guarded
    egress: bool = False  # sends its url argument to an arbitrary host
    ask: bool = False  # always needs a yes, whatever its tier
    hands: bool = False  # can press keys or click: never while a question is open, or it could answer it
    timeout: float = 60


def action(tier, desc, *, escalate=None, composite=False, untrusted=False, internal=False, egress=False, ask=False, hands=False,
           timeout=60, **params):
    """Mark a method as an action. params: name="type:description", type ending in ? = optional."""
    parsed = {}
    for name, text in params.items():
        typ, _, about = text.partition(":")
        parsed[name] = (typ.rstrip("?"), not typ.endswith("?"), about)

    def wrap(fn):
        fn._spec = Spec(fn.__name__, tier, desc, parsed, escalate, composite, untrusted, internal, egress, ask, hands, timeout)
        return fn

    return wrap


def validate(spec: Spec, args: dict) -> dict:
    out = {}
    for name, (typ, required, _) in spec.params.items():
        value = (args or {}).get(name)
        if value is None or value == "":
            if required:
                raise ValueError(f"{spec.name}: missing '{name}'")
            continue
        if typ == "int":
            value = int(float(value))
        elif typ == "num":
            value = float(value)
        elif typ == "bool":
            value = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
        elif typ == "list":
            if isinstance(value, str):
                value = json.loads(value) if value.startswith("[") else [value]
        else:
            value = str(value) if name in ("content", "text", "body", "data") else str(value).strip()
        out[name] = value
    return out


def tool_schema(spec: Spec) -> dict:
    types = {"str": "string", "int": "integer", "num": "number", "bool": "boolean", "list": "array"}
    props = {}
    for name, (typ, _, about) in spec.params.items():
        props[name] = {"type": types[typ], "description": about}
        if typ == "list":
            props[name]["items"] = {"type": "string"}
    required = [n for n, (_, req, _) in spec.params.items() if req]
    return {"type": "function", "function": {"name": spec.name, "description": spec.desc,
            "parameters": {"type": "object", "properties": props, "required": required}}}


NOISY = {"audio_level", "token", "stats", "agent_status", "camera_frame", "scan", "plot", "unsure", "voice_started", "progress", "notes", "money"}  # UI telemetry and talk in the room, not logged


class Agent:
    name = "agent"

    def __init__(self, bus: "Bus"):
        self.bus = bus
        self.cfg = bus.cfg
        self.inbox: asyncio.Queue[Message] = asyncio.Queue()
        self.active = 0
        self.changing = asyncio.Lock()  # one change at a time for each agent; different agents work side by side
        self.actions = {}
        for attr in dir(type(self)):
            fn = getattr(type(self), attr, None)
            if callable(fn) and hasattr(fn, "_spec"):
                self.actions[fn._spec.name] = (fn._spec, getattr(self, attr))
        bus.register(self)

    async def start(self):
        """Override for background loops. Called after every agent is registered."""

    async def run(self):
        while True:
            msg = await self.inbox.get()
            self.bus.spawn(self._handle(msg), guard_exempt=self.name == "guard")

    async def _handle(self, msg: Message):
        spec, fn = self.actions[msg.action]
        self.active += 1
        self._status(msg.action)
        kind, payload = "error", {"error": "halted by kill switch", "retryable": False, "denied": True}
        try:
            args = msg.payload if spec.internal else validate(spec, msg.payload)
            if spec.internal:
                result = await self.__call(fn, args, msg.ctx)
            else:
                result = await self._guarded(spec, fn, args, msg.ctx)
            kind, payload = "response", {"result": result}
        except Denied as e:
            payload = {"error": str(e), "retryable": False, "denied": True}
        except asyncio.CancelledError:
            pass  # reply below so the requester is not left waiting
        except Exception as e:
            permanent = isinstance(e, (ValueError, TypeError, KeyError, FileNotFoundError, PermissionError, ActionError))
            payload = {"error": f"{type(e).__name__}: {e}", "retryable": not permanent, "denied": False}
        finally:
            self.active -= 1
            self._status("")
            self.bus.reply(Message(kind, self.name, msg.src, msg.action, payload, reply_to=msg.id))

    async def _guarded(self, spec, fn, args, ctx):
        guard = self.bus.guard
        tier = await guard.check(self.name, spec, args, ctx)
        try:
            if spec.composite or spec.tier == Tier.READ:
                result = await asyncio.wait_for(self.__call(fn, args, ctx), spec.timeout)
            else:  # the question comes first, so that a slow answer holds up nobody else
                async with guard.hands_lock if spec.hands else self.changing:
                    await guard.recheck(spec, args, tier, ctx)
                    result = await asyncio.wait_for(self.__call(fn, args, ctx), spec.timeout)
        except BaseException as e:
            guard.audit(self.name, spec.name, args, tier, "allowed", f"failed: {e!r}")
            raise
        guard.audit(self.name, spec.name, args, tier, "allowed", str(result)[:500])
        if spec.untrusted and ctx:
            ctx.tainted = True
        return result

    async def __call(self, fn, args, ctx):  # two underscores: an agent's own helper must not replace it
        kwargs = dict(args)
        if "ctx" in inspect.signature(fn).parameters:
            kwargs["ctx"] = ctx
        if inspect.iscoroutinefunction(fn):
            return await fn(**kwargs)
        return await asyncio.to_thread(fn, **kwargs)

    def _status(self, current):
        self.bus.publish("agent_status", {"name": self.name, "busy": self.active > 0, "action": current}, self.name)


class Bus:
    def __init__(self, cfg, db):
        self.cfg = cfg
        self.db = db
        self.guard = None
        self.agents: dict[str, Agent] = {}
        self.providers: dict[str, list[Agent]] = {}
        self.subscribers: dict[str, list] = {}
        self.pending: dict[str, asyncio.Future] = {}
        self.running: set[asyncio.Task] = set()
        self.loops: list[asyncio.Task] = []
        self.loop: asyncio.AbstractEventLoop | None = None

    def register(self, agent: Agent):
        self.agents[agent.name] = agent
        for name in agent.actions:
            self.providers.setdefault(name, []).append(agent)

    def spec(self, name: str) -> Spec:
        return self.providers[name][0].actions[name][0]

    def specs(self) -> list[Spec]:
        return [s for s in (self.spec(n) for n in self.providers) if not s.internal]

    async def start(self):
        self.loop = asyncio.get_running_loop()
        self.loops = [asyncio.create_task(a.run()) for a in self.agents.values()]
        for agent in list(self.agents.values()):
            await agent.start()

    async def stop(self):
        for task in [*self.loops, *self.running]:
            task.cancel()
        await asyncio.gather(*self.loops, *self.running, return_exceptions=True)

    def spawn(self, coro, guard_exempt=False) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        if not guard_exempt:
            self.running.add(task)  # the kill switch cancels these
            task.add_done_callback(self.running.discard)
        else:  # survives the kill switch, but stop() must still end it before the database closes
            self.loops.append(task)
            task.add_done_callback(lambda t: t in self.loops and self.loops.remove(t))
        return task

    def cancel_running(self):
        for task in list(self.running):
            task.cancel()

    def log(self, msg: Message):
        payload = redact(json.dumps(msg.payload, default=str))[:4000]
        self.db.insert("messages", ts=msg.ts, msg_id=msg.id, reply_to=msg.reply_to, type=msg.type,
                       src=msg.src, dst=msg.dst, action=msg.action, payload=payload)

    def subscribe(self, topic: str, callback):
        self.subscribers.setdefault(topic, []).append(callback)

    def publish(self, topic: str, payload: dict, src: str = "system"):
        """Safe from any thread: subscribers always run on the event loop."""
        if self.loop:
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not self.loop:
                if not self.loop.is_closed():
                    self.loop.call_soon_threadsafe(self.publish, topic, payload, src)
                return
        if topic not in NOISY:
            self.log(Message("event", src, "*", topic, payload))
        for callback in [*self.subscribers.get(topic, []), *self.subscribers.get("*", [])]:
            result = callback(topic, payload)
            if inspect.isawaitable(result):
                asyncio.ensure_future(result)

    async def send(self, msg: Message) -> Message:
        future = asyncio.get_running_loop().create_future()
        self.pending[msg.id] = future
        self.log(msg)
        self.agents[msg.dst].inbox.put_nowait(msg)
        try:
            return await future
        finally:
            self.pending.pop(msg.id, None)

    def reply(self, msg: Message):
        self.log(msg)
        future = self.pending.get(msg.reply_to)
        if future and not future.done():
            future.set_result(msg)

    async def request(self, name: str, args: dict | None = None, *, src="orchestrator", ctx=None, retries=2):
        """Run an action. Reads are retried and reassigned; anything that changes state runs once."""
        agents = self.providers.get(name)
        if not agents or self.spec(name).internal:
            raise ActionError(f"no agent provides '{name}'")
        ctx = ctx or Context()
        safe_to_repeat = self.spec(name).tier == Tier.READ
        error = {}
        for agent in agents if safe_to_repeat else agents[:1]:
            for attempt in range(1 + (retries if safe_to_repeat else 0)):
                if attempt:
                    await asyncio.sleep(0.3 * attempt)
                reply = await self.send(Message("request", src, agent.name, name, args or {}, ctx=ctx))
                if reply.type == "response":
                    return reply.payload["result"]
                error = reply.payload
                if error.get("denied"):
                    raise Denied(error["error"])
                if not error.get("retryable"):
                    break
        raise ActionError(error.get("error", "failed"))
