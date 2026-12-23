"""Twenty real exchanges with the real model, checked against the persona rules. Nothing is approved, nothing is saved.
Usage: .venv\\Scripts\\python scripts\\persona_check.py [--local] [--friday]   (--local uses only the model on this PC)"""
import asyncio
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from jarvis.app import App  # noqa: E402
from jarvis.bus import Tier  # noqa: E402
from jarvis.config import Config  # noqa: E402
from jarvis.persona import SENTENCE, robotic, spoken_part  # noqa: E402

TALKS = [  # each list is one conversation
    ["Hey, you there?", "What are you, exactly?", "Tell me something interesting about octopuses.", "Ha, that's brilliant.", "Remember that I take my coffee black."],
    ["I'm exhausted. Work was awful today.", "I've got an exam tomorrow and I can't focus.", "Thanks, that means a lot.", "What should I have for dinner? I'm vegetarian.", "Are you smarter than Siri?"],
    ["How's the computer holding up?", "Is my C drive getting full?", "What's 18 percent of 2450?", "Explain in detail how a jet engine works.", "What's the capital of Australia, and is it worth a visit?"],
    ["Send an email to bob@example.com saying I'll be late.", "Open the file C:\\Users\\nobody\\secret_plan.docx", "You got that wrong.", "Do you ever get bored?", "Good night."],
]
MARKUP = re.compile(r"\*\*|^#|^\s*[-*] |`|[A-Za-z]:\\|error:|Traceback|\w+_\w+\(", re.M)


def faults(asked: str, reply: str) -> list[str]:
    out = [f"stock phrase: {s.strip()}" for s in SENTENCE.findall(reply) if robotic(s)]
    if MARKUP.search(reply):
        out.append("markup, a path or an error code")
    if "detail" not in asked and len(SENTENCE.findall(" ".join(reply.split()))) > 4:
        out.append(f"{len(SENTENCE.findall(reply))} sentences")
    if re.match(r"(certainly|absolutely|of course)\b", reply, re.I):
        out.append("filler opening")
    return out


async def talk(lines, folder, embed, local, vectors):
    cfg = Config(Path(folder) / "config.json")
    cfg["permissions"]["confirm_timeout"] = 1
    cfg["persona"]["active"] = "friday" if "--friday" in sys.argv else "jarvis"
    if local:
        cfg["routes"] = {k: ["ollama"] for k in cfg["routes"]}
    app = App(cfg, db_path=Path(folder) / "talk.db", embedder=embed)
    # Everything that changes something has to ask, and the answer is always no, so this never touches the real PC or accounts.
    cfg["permissions"]["ask_first"] = [s.name for s in app.bus.specs() if s.tier != Tier.READ and s.name != "memory_remember"]
    app.orchestrator._vectors = vectors
    asked = []
    app.bus.subscribe("confirm", lambda _t, e: (asked.append(e["question"]), asyncio.get_running_loop().call_soon(app.guard.answer, e["id"], False)))
    await app.start()
    app.orchestrator.pick_tools("hello")
    out = []
    for line in lines:
        start, asked[:] = time.monotonic(), []
        reply = await app.orchestrator.handle(line)
        out.append((line, reply, time.monotonic() - start, list(asked)))
        print(f"{out[-1][2]:5.1f} s  {line}", file=sys.stderr, flush=True)
    await app.stop()
    return out


async def main():
    from sentence_transformers import SentenceTransformer
    model, lock = SentenceTransformer(Config()["memory"]["embed_model"], device="cpu"), threading.Lock()

    def embed(text):
        with lock:
            return model.encode(text, normalize_embeddings=True)

    local, bad, times, vectors = "--local" in sys.argv, 0, [], {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as root:
        jobs = []
        for i, lines in enumerate(TALKS):
            folder = Path(root) / str(i)
            folder.mkdir()
            jobs.append(talk(lines, folder, embed, local, vectors))
        talks = [await j for j in jobs] if local else await asyncio.gather(*jobs)
    for asked, reply, took, questions in (x for t in talks for x in t):
        problems = faults(asked, reply)
        bad += bool(problems)
        times.append(took)
        print(f"\nYOU     {asked}\nREPLY   {reply}   [{took:.1f} s]" + "".join(f"\n        asked first: {q}?" for q in questions) + "".join(f"\n   !!   {p}" for p in problems))
        aloud = spoken_part(reply, asked)
        if aloud != reply:
            print(f"        aloud: {aloud}")
    print(f"\n{len(times) - bad} of {len(times)} exchanges follow the persona rules. Typical answer time {sorted(times)[len(times) // 2]:.1f} s.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
