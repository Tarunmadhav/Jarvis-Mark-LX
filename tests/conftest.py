"""Tests run against a throwaway database and data folder, with a fake model and embedder."""
import asyncio
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis import config as config_module  # noqa: E402
from jarvis.app import App  # noqa: E402
from jarvis.config import Config  # noqa: E402


def fake_embed(text: str) -> np.ndarray:
    """Bag of words: texts sharing words are close. Deterministic and instant."""
    v = np.zeros(256, dtype=np.float32)
    for word in re.findall(r"\w+", text.lower()):
        v[int(hashlib.md5(word.encode()).hexdigest(), 16) % 256] += 1
    return v / (np.linalg.norm(v) or 1)


class Harness:
    """An App plus a record of its events. `approve` decides how confirmations are answered."""

    def __init__(self, app):
        self.app, self.events, self.approve = app, [], False
        app.bus.subscribe("*", self.record)

    def record(self, topic, payload):
        self.events.append((topic, payload))
        if topic == "confirm" and self.approve is not None:
            asyncio.get_running_loop().call_soon(self.app.guard.answer, payload["id"], self.approve)

    def seen(self, topic):
        return [p for t, p in self.events if t == topic]

    async def run(self, action, /, **args):
        return await self.app.bus.request(action, args)


@pytest.fixture
def make(tmp_path, monkeypatch):
    """Returns an async context manager factory: `async with make() as h:`."""
    import contextlib
    for name in config_module.SECRET_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config_module, "_dotenv", lambda: {})
    monkeypatch.setattr("keyring.get_password", lambda *a: None)
    monkeypatch.setattr("jarvis.config._known", [])

    @contextlib.asynccontextmanager
    async def factory(llm=None):
        cfg = Config(tmp_path / "config.json")
        cfg["permissions"]["confirm_timeout"] = 1
        cfg["monitor"].update(disk_warn=101, disk_crit=101)  # this PC's own alerts would talk into the voice tests
        cfg["providers"]["ollama"]["enabled"] = False  # nor the real model on this PC, which would make the tests slow and different each time
        app = App(cfg, db_path=tmp_path / "test.db", llm=llm, embedder=fake_embed)
        await app.start()
        try:
            yield Harness(app)
        finally:
            await app.stop()

    return factory


def run(coro):
    return asyncio.run(coro)


def ndjson(*chunks):
    return "\n".join(json.dumps(c) for c in chunks)
