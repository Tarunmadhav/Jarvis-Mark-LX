"""Long-term memory: SQLite rows with sentence-transformer embeddings, searched with sqlite-vec."""
import asyncio
import json
import os
import re
import stat
import time
import winreg

import numpy as np
import psutil

from ..bus import Agent, ActionError, Tier, action
from ..config import IMPORT_LOCK, redact
from ..plain import to_you
from .files import known_folder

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


MAP = "the map of this PC"
PROJECT = {".git", "package.json", "pyproject.toml", "requirements.txt", "Cargo.toml", "go.mod", "pom.xml", "build.gradle"}


def in_pieces(start: str, names: list[str], size: int = 600) -> list[str]:
    """Several short memories rather than one long one: they are found more precisely, and make for quicker answers."""
    out, line = [], ""
    for name in names:
        if line and len(line) + len(name) > size:
            out.append(start + line + ".")
            line = ""
        line += (", " if line else "") + name
    return out + ([start + line + "."] if line else [])


def subfolders(path: str) -> list[str]:
    try:
        with os.scandir(path) as it:
            return sorted((e.name for e in it if e.is_dir(follow_symlinks=False) and e.name[0] not in ".$"
                           and not e.stat(follow_symlinks=False).st_file_attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)), key=str.lower)
    except OSError:
        return []


def installed_programs() -> list[str]:
    names, where = set(), r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, view in ((winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY), (winreg.HKEY_CURRENT_USER, 0)):
        try:
            with winreg.OpenKey(hive, where, 0, winreg.KEY_READ | view) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                        values = {n: v for n, v, _ in (winreg.EnumValue(key, j) for j in range(winreg.QueryInfoKey(key)[1]))}
                    if (name := str(values.get("DisplayName", "")).strip()) and not values.get("SystemComponent") and not values.get("ParentKeyName"):
                        names.add(name)
        except OSError:
            continue
    return sorted(names, key=str.lower)


def find_projects(roots: list[str], seconds: float = 8) -> list[str]:
    """Folders that hold a code project, up to four levels down. Folders inside a project are not looked into."""
    found, level, end = [], list(dict.fromkeys(roots)), time.monotonic() + seconds
    for _ in range(4):
        below = []
        for path in level:
            if time.monotonic() > end:
                return found
            try:
                here = set(os.listdir(path))
            except OSError:
                continue
            if here & PROJECT and path not in roots:
                found.append(path)
            else:
                below += [os.path.join(path, n) for n in subfolders(path) if n.lower() not in ("appdata", "node_modules", "windows", "program files", "program files (x86)")]
        level = below
    return found


class MiniLM:
    """all-MiniLM-L6-v2: a text becomes 384 numbers, and texts that mean the same get close ones. Without PyTorch, which took 20 seconds longer to load."""

    def __init__(self):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        from ..models import fetch
        self.words = Tokenizer.from_file(str(fetch("models/minilm.json")))
        self.words.enable_truncation(256)
        self.words.no_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads, options.enable_cpu_mem_arena = 4, False
        self.net = ort.InferenceSession(str(fetch("models/minilm.onnx")), options, providers=["CPUExecutionProvider"])

    def __call__(self, text: str) -> np.ndarray:
        ids = np.array([self.words.encode(text).ids])
        v = self.net.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids), "token_type_ids": np.zeros_like(ids)})[0][0].mean(0)
        return v / np.linalg.norm(v)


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
                self._embedder = MiniLM()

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
        kept = to_you(self.db.query("SELECT text FROM memories WHERE id=?", (rid,))[0]["text"]).rstrip(".")
        return f"Noted. {kept[:1].upper() + kept[1:]}."

    @action(Tier.MODIFY, "Map this PC into long-term memory: hardware, drives, folders, installed programs and projects", timeout=90)
    def pc_map(self):
        facts, gb = [], 2**30
        try:
            box = json.loads(self.bus.guard.powershell(
                "$c=Get-CimInstance Win32_ComputerSystem;$o=Get-CimInstance Win32_OperatingSystem;[pscustomobject]@{pc=\"$($c.Manufacturer) $($c.Model)\";"
                "cpu=(Get-CimInstance Win32_Processor|Select-Object -First 1).Name;gpu=((Get-CimInstance Win32_VideoController).Name -join ' and ');"
                "ram=[math]::Round($c.TotalPhysicalMemory/1GB);os=$o.Caption}|ConvertTo-Json -Compress"))
            facts.append(f"This PC is a {box['pc']} with {box['os']}, an {box['cpu'].strip()} processor, {box['ram']} GB of memory and {box['gpu']} graphics.")
        except (RuntimeError, TimeoutError, ValueError, KeyError):
            pass  # the rest of the map is still worth having
        drives = [d.mountpoint for d in psutil.disk_partitions() if "fixed" in d.opts]
        facts.append("Drives on this PC: " + "; ".join(f"{d[0]} drive, {(u := psutil.disk_usage(d)).total / gb:.0f} GB with {u.free / gb:.0f} GB free" for d in drives) + ".")
        places = [os.path.expanduser("~"), *(known_folder(f) for f in ("Desktop", "Documents", "Downloads")), *(d for d in drives if d[0].upper() != os.environ.get("SystemDrive", "C:")[0])]
        for place in dict.fromkeys(places):
            if names := subfolders(place):
                facts += in_pieces(f"Folders in {place}: ", names[:120])
        programs = installed_programs()
        facts += in_pieces("Programs installed on this PC: ", programs)
        projects = find_projects([places[0], *(d for d in drives if d in places)])
        facts += in_pieces("Code projects on this PC: ", projects)
        self.db.query("DELETE FROM memories WHERE source=?", (MAP,))  # the old map
        for fact in facts:
            self.store(fact, "fact", MAP)
        return (f"Done, your PC is mapped. I found {len(drives)} drive{'s' * (len(drives) != 1)}, {len(programs)} programs and "
                f"{len(projects)} project{'s' * (len(projects) != 1)}. It's all in my memory now, so just ask.")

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
