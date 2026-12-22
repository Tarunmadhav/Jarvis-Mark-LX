"""Wires the agents together."""
import asyncio

from .plain import explain, plain
from .agents.automation import AutomationAgent
from .agents.google import GoogleAgent
from .agents.memory import MemoryAgent
from .agents.monitor import MonitorAgent
from .agents.orchestrator import Orchestrator
from .agents.research import BackupSearchAgent, ResearchAgent
from .agents.system import SystemAgent
from .agents.vision import VisionAgent
from .agents.voice import VoiceAgent
from .bus import ActionError, Bus, Context, Denied
from .config import DATA
from .db import DB
from .guard import Guard
from .llm import LLM


class App:
    def __init__(self, cfg, db_path=None, llm=None, embedder=None):
        self.cfg = cfg
        self.db = DB(db_path or DATA / "jarvis.db")
        self.bus = bus = Bus(cfg, self.db)
        self.guard = Guard(bus)
        self.llm = llm or LLM(cfg, self.db, bus.publish)
        self.memory = MemoryAgent(bus, self.llm, embedder)
        self.system = SystemAgent(bus, self.llm)
        ResearchAgent(bus)
        BackupSearchAgent(bus)
        VisionAgent(bus, self.llm)
        self.monitor = MonitorAgent(bus)
        self.automation = AutomationAgent(bus)
        GoogleAgent(bus)
        self.orchestrator = Orchestrator(bus, self.llm, self.memory)
        self.voice = VoiceAgent(bus, self.orchestrator.handle)
        self.automation.runner = lambda step: self.orchestrator.handle(step, "routine")

    async def start(self):
        await self.bus.start()

    async def preload(self, voice: bool):
        """Load the local models after the HUD is up. Order matters: ears first."""
        self.bus.spawn(self.orchestrator.warm_up(), guard_exempt=True)
        if voice:
            try:
                await asyncio.to_thread(self.voice.open)
                self.bus.publish("notice", {"text": f"Listening for '{self.cfg['voice']['wake_word']}' "
                                            f"(speech recognition on {self.voice.ears.device})."})
            except Exception as e:
                self.bus.publish("error", {"message": "I can't use the microphone or speaker, so voice is off. " + explain(e),
                                            "detail": repr(e)})
        try:
            await asyncio.to_thread(self.memory.load)
            self.bus.publish("notice", {"text": "Memory is ready."})
        except Exception as e:
            self.bus.publish("error", {"message": "I couldn't load my memory, so I won't remember things for now. " + explain(e),
                                        "detail": repr(e)})

    async def stop(self):
        self.voice.close()
        await self.bus.stop()
        await self.llm.close()
        self.db.close()

    def submit(self, text: str, source: str = "text"):
        """A typed or spoken line: the answer to a pending confirmation, or a new request."""
        if self.guard.answer_text(text, voice=source == "voice"):
            return None
        return self.bus.spawn(self.orchestrator.handle(text, source))

    async def direct(self, name: str, args: dict):
        """A UI button that maps straight to one action (still through the Guard)."""
        try:
            result = await self.bus.request(name, args, src="ui", ctx=Context(source="ui"))
        except (Denied, ActionError) as e:
            result = explain(e)
        self.bus.publish("reply", {"turn": "ui", "text": plain(result)}, "orchestrator")
