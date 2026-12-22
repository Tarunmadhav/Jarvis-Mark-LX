"""Long-term memory: SQLite rows with sentence-transformer embeddings, searched with sqlite-vec."""
import asyncio
import re
import time

import numpy as np

from ..bus import Agent, ActionError, Tier, action
from ..config import IMPORT_LOCK, redact

TYPES = ("fact", "preference", "project", "person", "recurring", "action", "summary")


def classify(text: str) -> str:
    t = text.lower()
    if re.search(r"\bevery (day|week|month|morning|evening|night|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|\b(daily|weekly|monthly)\b", t):
        return "recurring"
    if re.search(r"\b(prefer|like|love|hate|dislike|enjoy|favou?rite)s?\b", t):
        return "preference"
    if re.search(r"\b(project|working on|building|repo)\b", t):
        return "project"
    if re.search(r"\b(wife|husband|partner|friend|brother|sister|mom|mum|dad|mother|father|son|daughter|boss|colleague|teacher|named)\b", t):
        return "person"
    return "fact"


def when(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


class MemoryAgent(Agent):
    name = "memory"

    def __init__(self, bus, llm=None, embedder=None):
        super().__init__(bus)
        self.db, self.llm = bus.db, llm
        self._embedder = embedder

    async def start(self):
        self.bus.subscribe("audit", self._note_action)
        self.bus.spawn(self._periodic(), guard_exempt=True)

    def _note_action(self, _topic, row):
        """Keep a history of what was actually done, as 'action' memories."""
        if row["decision"] != "allowed" or row["tier"] == "READ" or row["result"].startswith("failed"):
            return
        if not row["action"].startswith(("memory_", "clipboard_", "alert_", "settings_", "rearm")):
            # off the event loop: the first embedding can take a while
            self.bus.spawn(self._record(row["result"], row["action"]), guard_exempt=True)

    async def _record(self, text, source):
        try:
            await asyncio.to_thread(self.store, text, "action", source)
        except Exception as e:  # history must never break the action itself
            self.bus.publish("error", {"message": f"action memory: {e}"}, self.name)

    async def _periodic(self):
        while True:
            await asyncio.sleep(self.cfg["memory"]["consolidate_minutes"] * 60)
            if not self.bus.guard.halted:
                try:
                    await self.consolidate()
                except Exception as e:
                    self.bus.publish("error", {"message": f"memory consolidation: {e}"}, self.name)

    def load(self):
        with IMPORT_LOCK:
            if self._embedder is None:
                from sentence_transformers import SentenceTransformer
                name = self.cfg["memory"]["embed_model"]
                try:  # cached copy first so this works offline
                    model = SentenceTransformer(name, device="cpu", local_files_only=True)
                except Exception:
                    model = SentenceTransformer(name, device="cpu")
                self._embedder = lambda t: model.encode(t, normalize_embeddings=True, show_progress_bar=False)

    def embed(self, text: str) -> bytes:
        if self._embedder is None:
            self.load()
        return np.asarray(self._embedder(text), dtype=np.float32).tobytes()

    def search(self, query: str, limit: int = 8, max_distance: float = 0.7) -> list[dict]:
        """Semantic matches, plus any memory that contains every content word of the query."""
        rows = self.db.query("SELECT id, ts, type, text, source, vec_distance_cosine(embedding, ?) AS d "
                             "FROM memories ORDER BY d", (self.embed(query),))
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2 and w not in ("the", "that", "about", "and")]
        hits = [r for r in rows if r["d"] <= max_distance
                or (words and all(re.search(rf"\b{re.escape(w)}", r["text"].lower()) for w in words))]
        return hits[:limit]

    def store(self, text: str, type: str = "", source: str = "you said it") -> int:
        text = redact(" ".join(text.split()))[:2000]
        type = type if type in TYPES else classify(text)
        vector = self.embed(text)
        near = self.db.query("SELECT id, vec_distance_cosine(embedding, ?) AS d FROM memories ORDER BY d LIMIT 1", (vector,))
        now = time.time()
        if near and near[0]["d"] < 0.03:  # same thing said again: refresh it
            self.db.query("UPDATE memories SET updated=?, text=?, source=? WHERE id=?", (now, text, source, near[0]["id"]))
            rid = near[0]["id"]
        else:
            rid = self.db.insert("memories", ts=now, updated=now, type=type, text=text, source=source, embedding=vector)
        self.bus.publish("memory_changed", {"id": rid}, self.name)
        return rid

    @action(Tier.MODIFY, "Save something to long-term memory about the user", text="str:what to remember, a full sentence",
            type="str?:fact, preference, project, person or recurring", source="str?:where it came from")
    def memory_remember(self, text, type="", source="", ctx=None):
        tainted = bool(ctx and ctx.tainted)
        source = source or ("outside content, confirmed by you" if tainted else
                            f"you, by {ctx.source}" if ctx else "you")
        rid = self.store(text, type, source)
        row = self.db.query("SELECT type, text, source, ts FROM memories WHERE id=?", (rid,))[0]
        return f"Got it, I'll remember that: {row['text']} (saved {when(row['ts'])}, from {row['source']})"

    @action(Tier.READ, "Look up what is stored in long-term memory", query="str:topic, or 'me' for everything about the user",
            limit="int?:max results")
    def memory_recall(self, query, limit=10):
        if query.lower().strip(" ?.") in ("me", "myself", "my", "everything", "all"):
            rows = self.db.query("SELECT ts, type, text, source FROM memories WHERE type != 'action' "
                                 "ORDER BY updated DESC LIMIT ?", (max(limit, 25),))
        else:
            rows = self.search(query, limit)
        if not rows:
            return f"I don't have anything saved about {query} yet."
        return "Here's what I know:\n" + "\n".join(f"- {r['text']} (saved {when(r['ts'])}, from {r['source']})" for r in rows)

    def _targets(self, query="", id=0) -> list[dict]:
        if id:
            return self.db.query("SELECT id, ts, type, text, source FROM memories WHERE id=?", (id,))
        return self.search(query, limit=10, max_distance=0.45) if query else []

    def preview_forget(self, args):
        rows = self._targets(args.get("query", ""), int(args.get("id") or 0))
        listed = "; ".join(f"'{r['text'][:80]}'" for r in rows) or "nothing matches"
        return Tier.DESTRUCTIVE, f"will permanently delete {len(rows)} {'memory' if len(rows) == 1 else 'memories'}: {listed}"

    @action(Tier.DESTRUCTIVE, "Delete memories matching a topic", escalate="preview_forget",
            query="str?:what to forget", id="int?:exact memory id")
    def memory_forget(self, query="", id=0):
        rows = self._targets(query, id)
        if not rows:
            return f"I don't have anything saved about {query or 'that'}."
        for r in rows:
            self.db.query("DELETE FROM memories WHERE id=?", (r["id"],))
        self.bus.publish("memory_changed", {}, self.name)
        return "Okay, I've forgotten: " + "; ".join(r["text"][:80] for r in rows)

    def context_for(self, text: str) -> str:
        if self._embedder is None:  # still loading: answer now, without memory hints
            return ""
        return "\n".join(f"- {r['text']} ({when(r['ts'])})" for r in self.search(text, limit=5, max_distance=0.65))

    def graph(self, limit: int = 250) -> dict:
        rows = self.db.query("SELECT id, ts, type, text, source, embedding FROM memories ORDER BY updated DESC LIMIT ?", (limit,))
        if not rows:
            return {"nodes": [], "edges": []}
        vectors = np.stack([np.frombuffer(r.pop("embedding"), dtype=np.float32) for r in rows])
        similarity = vectors @ vectors.T
        np.fill_diagonal(similarity, -1)
        edges = {}
        for i in range(len(rows)):
            for j in np.argsort(similarity[i])[::-1][:3]:
                if similarity[i, j] >= 0.35:
                    edges[tuple(sorted((rows[i]["id"], rows[int(j)]["id"])))] = float(similarity[i, j])
        nodes = [{**r, "when": when(r["ts"])} for r in rows]
        return {"nodes": nodes, "edges": [{"a": a, "b": b, "weight": w} for (a, b), w in edges.items()]}

    async def consolidate(self) -> str:
        """Drop near-duplicates (newest wins) and fold old action history into one summary."""
        rows = self.db.query("SELECT id, type, embedding FROM memories ORDER BY updated DESC")
        kept, dropped = [], 0
        for r in rows:
            v = np.frombuffer(r["embedding"], dtype=np.float32)
            if any(r["type"] == t and float(v @ k) > 0.95 for t, k in kept):
                self.db.query("DELETE FROM memories WHERE id=?", (r["id"],))
                dropped += 1
            else:
                kept.append((r["type"], v))
        old = self.db.query("SELECT id, ts, text FROM memories WHERE type='action' AND ts < ? ORDER BY ts LIMIT 100",
                            (time.time() - 7 * 86400,))
        summarized = 0
        if len(old) >= 20 and self.llm:
            listing = "\n".join(f"{when(r['ts'])}: {r['text']}" for r in old)
            reply = await self.llm.chat([
                {"role": "system", "content": "Summarise these past assistant actions in under 80 words. Facts only."},
                {"role": "user", "content": listing}], task="quick")
            if reply.content.strip():
                self.store(reply.content, "summary", f"summary of {len(old)} past actions")
                for r in old:
                    self.db.query("DELETE FROM memories WHERE id=?", (r["id"],))
                summarized = len(old)
        if dropped or summarized:
            self.bus.publish("memory_changed", {}, self.name)
        return f"Removed {dropped} duplicates, summarised {summarized} old actions."

    @action(Tier.MODIFY, "Tidy long-term memory: remove duplicates and summarise old history", composite=True, timeout=180)
    async def memory_consolidate(self):
        return await self.consolidate()
