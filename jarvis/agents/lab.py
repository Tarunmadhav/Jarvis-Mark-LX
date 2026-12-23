"""Lab agent: symbolic maths, simulations and plots, 3D schematics, and code in a sealed sandbox."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from ..bus import Agent, ActionError, Tier, action
from ..config import DATA, ROOT, trusted, full_speed
from .files import FOLDERS, resolve

MODELS_3D = {".stl", ".obj", ".glb"}
VIEWS = {"rotate", "zoom in", "zoom out", "explode", "assemble", "section", "reset", "spin"}
TEMPLATES = {
    "python": {"README.md": "# {name}\n\n{about}\n", "main.py": '"""{about}"""\n\n\ndef main():\n    print("Hello from {name}")\n\n\nif __name__ == "__main__":\n    main()\n',
               "requirements.txt": "", ".gitignore": ".venv/\n__pycache__/\n"},
    "web": {"README.md": "# {name}\n\n{about}\n\nOpen index.html in a browser.\n",
            "index.html": '<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>{name}</title>\n<link rel="stylesheet" href="style.css">\n</head>\n<body>\n<h1>{name}</h1>\n<p>{about}</p>\n<script src="app.js"></script>\n</body>\n</html>\n',
            "style.css": "body {{ font-family: system-ui; margin: 3rem auto; max-width: 40rem; }}\n", "app.js": 'console.log("{name} is running")\n'},
    "node": {"README.md": "# {name}\n\n{about}\n", "index.js": 'console.log("Hello from {name}")\n', ".gitignore": "node_modules/\n",
             "package.json": '{{\n  "name": "{slug}",\n  "version": "0.1.0",\n  "type": "module",\n  "scripts": {{ "start": "node index.js" }}\n}}\n'},
}


class LabAgent(Agent):
    name = "lab"

    def __init__(self, bus, llm=None):
        super().__init__(bus)
        self.llm = llm
        self.model: Path | None = None  # what the 3D viewer is showing
        self._engine = None
        self._maths: subprocess.Popen | None = None
        self._maths_lock = threading.Lock()

    # -- maths ---------------------------------------------------------------------------
    def _math(self, **request) -> object:
        guard = self.bus.guard
        with self._maths_lock:
            proc = self._maths
            if proc is None or proc.poll() is not None:  # kept running: loading the maths library takes seconds
                proc = self._maths = subprocess.Popen([sys.executable, "-I", str(ROOT / "jarvis" / "mathbox.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                      stderr=subprocess.DEVNULL, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW)
                full_speed(int(proc._handle))
            guard.procs.add(proc)  # the kill switch ends it
            limit = threading.Timer(25, proc.kill)
            limit.start()
            try:
                proc.stdin.write(json.dumps(request) + "\n")
                proc.stdin.flush()
                answer = json.loads(proc.stdout.readline() or '{"ok": false, "error": "that one is too hard for me to finish in time"}')
            except OSError as e:
                raise ActionError("the maths stopped half way. Ask me again") from e
            finally:
                limit.cancel()
                guard.procs.discard(proc)
        if not answer["ok"]:
            raise ActionError(answer["error"])
        return answer["result"]

    @action(Tier.READ, "Do exact maths: calculate, solve equations, differentiate, integrate, factor, simplify, limits, series", timeout=30,
            expression="str:e.g. x^2 - 5x + 6 = 0, or two equations joined by ;",
            operation="str?:solve, evaluate, simplify, expand, factor, differentiate, integrate, limit or series",
            variable="str?:e.g. x", low="str?:lower bound, or the point for a limit", high="str?:upper bound")
    def math_solve(self, expression, operation="", variable="", low="", high=""):
        return str(self._math(kind="solve", expression=expression, operation=operation, variable=variable, low=low, high=high))

    @action(Tier.READ, "Plot one or more functions on the HUD", timeout=30, expression="str:e.g. sin(x); cos(x)", low="num?:from", high="num?:to")
    def math_plot(self, expression, low=-10, high=10):
        self.bus.publish("plot", self._math(kind="plot", expression=expression, low=low, high=high), self.name)
        return f"Done. The user is looking at the plot of {expression} now, so there is nothing to check."

    @action(Tier.READ, "Simulate a system over time from its rate equations and plot it (falling, springs, growth, orbits, heat)", timeout=30,
            equations="list:one per quantity, e.g. h' = v and v' = -9.81 - 0.02*v", start="list:starting values, e.g. v = 20",
            seconds="num?:how long", title="str?:a short name")
    def simulate(self, equations, start, seconds=10, title=""):
        result = self._math(kind="simulate", equations=equations, start=start, seconds=seconds, title=title)
        facts = result.pop("facts")
        self.bus.publish("plot", result, self.name)
        return "Done, the user can see the plot now. " + "; ".join(facts) + "."

    # -- 3D schematics ---------------------------------------------------------------------
    @action(Tier.READ, "Show a 3D model or schematic in the viewer (STL, OBJ or GLB file, or the built-in reactor)", path="str?:file path or part of its name")
    def model_open(self, path=""):
        if not path or path.lower().strip() in ("reactor", "arc reactor", "the reactor"):
            self.model = None
            self.bus.publish("model", {"id": f"reactor-{time.time():.0f}", "name": "Arc reactor", "kind": "reactor"}, self.name)
            return "Here's the reactor schematic."
        target = Path(resolve(path))
        if target.suffix.lower() not in MODELS_3D or not target.exists():
            home = Path(os.path.expanduser("~"))
            wanted, target = Path(path).stem.lower(), None
            for folder in (home / f for f in FOLDERS.values()):
                target = target or next((p for ext in MODELS_3D for p in folder.glob(f"**/*{ext}") if wanted in p.stem.lower()), None)
            if not target:
                raise ActionError(f"I couldn't find a 3D model called {path}. I can open STL, OBJ and GLB files")
        if target.stat().st_size > 150_000_000:
            raise ActionError("that model is over 150 megabytes, which is too big for the viewer")
        self.model = target
        self.bus.publish("model", {"id": f"m{time.time():.0f}", "name": target.stem, "kind": target.suffix.lower()[1:]}, self.name)
        return f"Here's {target.stem.replace('_', ' ')}."

    @action(Tier.READ, "Move the 3D view: rotate, zoom, explode it into parts, cut a section, spin or reset",
            operation="str:rotate, zoom in, zoom out, explode, assemble, section, spin or reset", amount="str?:left, right, up, down, or a number")
    def model_view(self, operation, amount=""):
        op = operation.lower().strip()
        op = {"zoom": "zoom in", "exploded": "explode", "cut": "section", "collapse": "assemble"}.get(op, op)
        if op not in VIEWS:
            raise ValueError("I can rotate, zoom, explode, assemble, section, spin or reset the view")
        self.bus.publish("model_view", {"operation": op, "amount": amount.lower()}, self.name)
        return {"rotate": "Turning it.", "explode": "Pulling it apart.", "assemble": "Back together.", "section": "Cutting through it.",
                "reset": "Back to the start.", "spin": "Round it goes."}.get(op, "There.")

    def close(self):
        if self._maths:
            self._maths.kill()

    # -- code --------------------------------------------------------------------------------
    @action(Tier.MODIFY, "Start a new project folder with working starter files", kind="str:python, web or node", name="str:project name",
            about="str?:one sentence on what it is for", folder="str?:where, default Documents")
    def project_create(self, kind, name, about="", folder="Documents"):
        if kind.lower() not in TEMPLATES:
            raise ValueError("I can start python, web or node projects")
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"
        root = Path(resolve(folder)) / slug
        if root.exists():
            raise ActionError(f"there is already a folder called {slug}")
        for file, body in TEMPLATES[kind.lower()].items():
            (root / file).parent.mkdir(parents=True, exist_ok=True)
            (root / file).write_text(body.format(name=re.sub(r'["\\{}<>]', "", name), slug=slug, about=re.sub(r'["\\{}<>]', "", about or name)), encoding="utf-8")
        return f"The {kind} project {slug} is ready in {root.parent}."

    def _sandbox(self, code: str, seconds: int = 20) -> str:
        """Python compiled to WebAssembly: no network, no programs, no files but an empty scratch folder."""
        import wasmtime
        home = DATA / "sandbox"
        wasm = next(home.glob("python-*/python.wasm"), None)
        if not wasm:
            raise ActionError("the code sandbox isn't installed. Run setup and pick the sandbox step")
        if self._engine is None:
            settings = wasmtime.Config()
            settings.epoch_interruption = True
            settings.cache = True
            self._engine = wasmtime.Engine(settings)
            self._python = wasmtime.Module.from_file(self._engine, str(wasm))
        store = wasmtime.Store(self._engine)
        store.set_limits(memory_size=512 * 2**20)
        store.set_epoch_deadline(1)
        with tempfile.TemporaryDirectory(prefix="jarvis-box-") as box:
            Path(box, "main.py").write_text(code, encoding="utf-8")
            wasi = wasmtime.WasiConfig()
            wasi.argv = ["python", "/box/main.py"]
            wasi.env = [("PYTHONHOME", "/py"), ("PYTHONDONTWRITEBYTECODE", "1")]
            wasi.preopen_dir(str(wasm.parent), "/py", False)  # False: read only
            wasi.preopen_dir(box, "/box")
            wasi.stdout_file = wasi.stderr_file = out = str(Path(box, "out.txt"))
            store.set_wasi(wasi)
            linker = wasmtime.Linker(self._engine)
            linker.define_wasi()
            stop = threading.Event()

            def watch():
                end = time.monotonic() + seconds
                while not stop.wait(0.1):
                    if time.monotonic() > end or self.bus.guard.halted:
                        self._engine.increment_epoch()
                        return

            threading.Thread(target=watch, daemon=True).start()
            failed = ""
            try:
                linker.instantiate(store, self._python).exports(store)["_start"](store)
            except wasmtime.ExitTrap as e:
                failed = "" if e.code == 0 else "The program ended with an error.\n"
            except wasmtime.Trap:
                failed = f"The program was stopped after {seconds} seconds.\n"
            finally:
                stop.set()
                store.close()  # lets go of the scratch folder
            text = Path(out).read_text(encoding="utf-8", errors="replace") if os.path.exists(out) else ""
        return (failed + text[-6000:]).strip() or "It ran and printed nothing."

    @action(Tier.READ, "Run Python code in a sealed sandbox (standard library only, no network, no access to files)", timeout=60, untrusted=True,
            code="str:the complete program")
    def code_run(self, code):
        return self._sandbox(code)

    @action(Tier.MODIFY, "Write a Python program from a description, test it in the sandbox until it works, and save it", timeout=240,
            task="str:what the program should do", name="str?:file name")
    async def code_build(self, task, name="program"):
        import asyncio
        messages = [{"role": "system", "content": "Write one complete Python 3 program using only the standard library. No network, no input(), "
                     "no file access. End with a short self-check that prints results. Reply with only a python code block."},
                    {"role": "user", "content": task}]
        for attempt in range(3):
            reply = await self.llm.chat(messages, task="plan")
            found = re.search(r"```(?:python)?\s*\n(.*?)```", reply.content, re.S)
            code = (found[1] if found else reply.content).strip()
            output = await asyncio.to_thread(self._sandbox, code)
            if "Traceback" not in output and "ended with an error" not in output and "was stopped" not in output and "SyntaxError" not in output:
                target = Path(resolve("Documents")) / "Jarvis" / (re.sub(r"[^\w-]+", "_", name.removesuffix(".py"))[:40] + ".py")
                target.parent.mkdir(parents=True, exist_ok=True)
                while target.exists():
                    target = target.with_stem(target.stem + "_new")
                target.write_text(code + "\n", encoding="utf-8")
                return f"It works, and it's saved as {target}. It printed:\n{output[:1500]}"
            messages += [reply.as_message(), {"role": "user", "content": f"It failed:\n{output[-1500:]}\nFix it. Reply with the whole program."}]
        raise ActionError("I couldn't get that program to run after three tries. The last problem was: " + output.splitlines()[-1][:200])

    @action(Tier.MODIFY, "Set up a development environment in a project folder and install packages from the internet", ask=True, timeout=600,
            folder="str:project folder", kind="str:python or node", packages="list?:package names")
    def dev_setup(self, folder, kind, packages=None):
        root, packages = resolve(folder), packages or []
        if not os.path.isdir(root):
            raise FileNotFoundError(root)
        if any(not re.fullmatch(r"@?[A-Za-z0-9][\w.\-/]*(?:\[[\w,]+\])?(?:[=<>~!]=?[\w.]+)?", p) for p in packages):
            raise ValueError("one of those package names doesn't look right")
        run = self.bus.guard.run_proc
        if kind.lower() == "python":
            python = os.path.join(root, ".venv", "Scripts", "python.exe")
            if not os.path.exists(python):
                run([sys.executable, "-m", "venv", os.path.join(root, ".venv")], 120)
            if packages:
                run([python, "-m", "pip", "install", "--disable-pip-version-check", *packages], 500)
        elif kind.lower() == "node":
            env = {"JV_DIR": root, "JV_PACKAGES": " ".join(packages)}
            self.bus.guard.powershell("Set-Location -LiteralPath $env:JV_DIR; if (-not (Test-Path package.json)) { npm.cmd init -y | Out-Null }; "
                                      "if ($env:JV_PACKAGES) { npm.cmd install ($env:JV_PACKAGES -split ' ') }; if ($LASTEXITCODE) { exit 1 }", 500, env)
        else:
            raise ValueError("I can set up python or node")
        return f"The {kind} environment is ready" + (f", with {', '.join(packages)}." if packages else ".")


    @action(Tier.MODIFY, "Install, update or uninstall an app or program (winget); accepts the app's licence", ask=True, timeout=900,
            escalate="_app_risk", operation="str:install, update or uninstall", name="str:the app's name or its exact winget id")
    def app_manage(self, operation, name):
        verb = {"install": "install", "update": "upgrade", "upgrade": "upgrade", "uninstall": "uninstall", "remove": "uninstall"}.get(operation.lower().strip())
        if not verb or not re.fullmatch(r"\w[\w .+-]{1,80}", name):
            raise ValueError("tell me to install, update or uninstall, and the name of one app")
        if not shutil.which("winget"):
            raise ActionError("Windows' package manager isn't on this PC. It comes with App Installer in the Microsoft Store")
        cmd = ["winget", verb, name.strip(), "--source", "winget", "--accept-source-agreements", "--disable-interactivity", "--silent"]
        try:
            self.bus.guard.run_proc(cmd + (["--accept-package-agreements"] if verb != "uninstall" else []), 850, encoding="utf-8")
        except RuntimeError as e:
            text = str(e)
            if "Multiple packages" in text or "Multiple installed" in text:
                raise ActionError("several apps match that name. Pick one by its id: " + " ".join(text.split())[-600:])
            if re.search(r"No (?:installed )?package found|No package", text):
                raise ActionError(f"I couldn't find an app called {name} in Windows' package list")
            if re.search(r"No (?:available|newer|applicable) ", text):
                return f"{name} is already up to date."
            raise ActionError(f"the installer for {name} stopped before it was done. It may need administrator rights")
        return f"{name} is " + {"install": "installed.", "upgrade": "up to date.", "uninstall": "uninstalled."}[verb]

    def _app_risk(self, args):
        return (Tier.DESTRUCTIVE, "removes a program from this PC") if re.match(r"\s*(?:un|remove)", args["operation"], re.I) else None


SANDBOX_URL = "https://github.com/brettcannon/cpython-wasi-build/releases/download/v3.14.11/python-3.14.11-wasi_sdk-24.zip"
SANDBOX_SHA = "b14b2a33a64ab8b48cc21ab0fcc87d6164de8b60edb174d75a031ccea5112a81"


def install_sandbox() -> None:
    import httpx
    home = DATA / "sandbox"
    if next(home.glob("python-*/python.wasm"), None):
        return
    home.mkdir(parents=True, exist_ok=True)
    zipped = home / "python.zip"
    data = httpx.get(SANDBOX_URL, follow_redirects=True, timeout=120, verify=trusted()).raise_for_status().content
    if hashlib.sha256(data).hexdigest() != SANDBOX_SHA:
        raise RuntimeError("the sandbox did not match its fingerprint, so I threw it away")
    zipped.write_bytes(data)
    target = (home / "python-3.14.11").resolve()
    with zipfile.ZipFile(zipped) as z:
        for member in z.namelist():
            if not (target / member).resolve().is_relative_to(target):
                raise RuntimeError("that download looks wrong, so I stopped")
        z.extractall(target)
    zipped.unlink()
