"""Wires the agents together."""
import asyncio
import threading
import time

from .plain import explain, plain
from .agents.automation import AutomationAgent
from .agents.browser import BrowserAgent
from .agents.screen import ScreenAgent
from .agents.camera import CameraAgent
from .agents.chat import ChatAgent
from .agents.google import GoogleAgent
from .agents.home import HomeAgent
from .agents.lab import LabAgent
from .agents.media import MediaAgent
from .agents.memory import MemoryAgent
from .agents.monitor import MonitorAgent
from .agents.office import OfficeAgent
from .agents.orchestrator import STOP, Orchestrator, clean
from .agents.remote import RemoteAgent
from .agents.research import BackupSearchAgent, ResearchAgent
from .agents.sentinel import SentinelAgent
from .agents.study import StudyAgent
from .agents.system import SystemAgent
from .agents.vision import VisionAgent
from .agents.voice import VoiceAgent
from .bus import ActionError, Bus, Context, Denied
from .config import DATA
from .db import DB
from .guard import Guard
from .llm import LLM
from .persona import greeting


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
        self.automation = AutomationAgent(bus, self.llm)
        GoogleAgent(bus)
        MediaAgent(bus)
        self.browser = BrowserAgent(bus, self.llm)
        self.camera = CameraAgent(bus, self.llm)
        self.lab = LabAgent(bus, self.llm)
        self.home = HomeAgent(bus)
        self.sentinel = SentinelAgent(bus)
        self.orchestrator = Orchestrator(bus, self.llm, self.memory)
        self.voice = VoiceAgent(bus, self.orchestrator.handle)
        self.voice.judge = self.orchestrator.addressed
        self.remote = RemoteAgent(bus, self.orchestrator.handle, self.orchestrator.stop_turns)
        self.study = StudyAgent(bus, self.llm, self.memory, self.voice.ears)
        self.study.voice = self.voice
        OfficeAgent(bus, self.llm)
        ChatAgent(bus, self.system)
        self.screen = ScreenAgent(bus, self.llm, self.system)
        self.orchestrator.quizzing = self.study.question
        self.orchestrator.picked = self.system.fresh_pick
        self.remote.ears = self.voice.ears
        self.automation.runner = self.home.runner = lambda step, words="": self.orchestrator.handle(step, "routine", words)
        self.automation.stop_job = self.orchestrator.stop_job

    async def start(self):
        await self.bus.start()

    async def preload(self, voice: bool):
        """Load the local models after the HUD is up. Order matters: ears first."""
        self.bus.spawn(self.orchestrator.warm_up(), guard_exempt=True)
        if voice:
            try:
                await asyncio.to_thread(self.voice.open)
                self.bus.publish("notice", {"text": f"Listening for '{self.cfg['voice']['wake_word']}' "
                                            f"(speech recognition on {self.voice.ears.device}, voice: {self.voice.mouth.name})."})
                hello = greeting(self.cfg, time.localtime().tm_hour)
                self.voice.say(hello)
                self.bus.publish("reply", {"turn": "hello", "text": hello, "spoken": True}, "orchestrator")
            except Exception as e:
                self.bus.publish("error", {"message": "I can't use the microphone or speaker, so voice is off. " + explain(e),
                                            "detail": repr(e)})
        try:
            await asyncio.to_thread(self.memory.load)
            self.bus.publish("notice", {"text": "Memory is ready."})
            await asyncio.to_thread(self.orchestrator.pick_tools, "hello")  # these two make the first request slow otherwise
            await asyncio.to_thread(self.lab._math, kind="plot", expression="sin(x)", low=0, high=1)
            self.screen.thread.submit(int)  # and this the first job in a window
        except Exception as e:
            self.bus.publish("error", {"message": "I couldn't load my memory, so I won't remember things for now. " + explain(e),
                                        "detail": repr(e)})

        self.browser.unfinished()

    async def stop(self):
        self.voice.close()
        self.camera.off()
        self.lab.close()
        await self.bus.stop()
        await self.browser.close()
        await self.llm.close()
        self.db.close()

    def pick_selection(self):
        """The hotkey for selected text: take it, show it, and listen for what to do with it. Called from the hotkey thread."""
        def go():
            picked = {} if self.guard.halted else self.system.pick()
            self.voice._emit("selection", {"text": picked.get("text", "")[:300], "title": picked.get("title", "")})
            if picked:
                self.voice.listen()
        threading.Thread(target=go, daemon=True, name="selection").start()

    def submit(self, text: str, source: str = "text"):
        """A typed or spoken line: the answer to a pending confirmation, or a new request."""
        if not STOP.fullmatch(clean(text)) and self.guard.answer_text(text):
            return None
        return self.bus.spawn(self.orchestrator.handle(text, source))

    async def direct(self, name: str, args: dict):
        """A UI button that maps straight to one action (still through the Guard)."""
        try:
            result = await self.bus.request(name, args, src="ui", ctx=Context(source="ui"))
        except (Denied, ActionError) as e:
            result = explain(e)
        self.bus.publish("reply", {"turn": "ui", "text": plain(result)}, "orchestrator")
