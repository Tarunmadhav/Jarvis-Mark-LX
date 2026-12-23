"""python -m jarvis [--setup] [--no-voice] [--no-ui]. jarvis.exe adds --managed."""
import argparse
import asyncio
import os
import subprocess
import sys
import threading

from .app import App
from .config import DATA, ROOT, Config, full_speed, redact
from .hotkeys import Hotkeys
from .server import Server


def console(app, loop, stop):
    def reader():
        while line := sys.stdin.readline():
            line = line.strip()
            if line in ("/quit", "/exit"):
                break
            if line == "/rearm":
                loop.call_soon_threadsafe(app.guard.rearm)
            elif line:
                loop.call_soon_threadsafe(app.submit, line, "text")
        else:
            return  # no console attached: keep running
        loop.call_soon_threadsafe(stop.set)

    def show(topic, event):
        if topic == "reply":
            print(f"jarvis> {event['text']}")
        elif topic == "transcript":
            print(f"you (voice)> {event['text']}")
        elif topic == "confirm":
            print(f"\n*** {event['question']}? {event['detail']}\n    {event['reason']}\n    Type yes or no ({event['timeout']}s)")
        elif topic == "notice":
            print(f"  {event['text']}")
        elif topic == "alert":
            print(f"[{event['level'].upper()}] {event['title']}: {event['message']}")
        elif topic == "error":
            print(f"[error] {event['message']}")

    app.bus.subscribe("*", show)
    threading.Thread(target=reader, daemon=True).start()


def managed(app, loop, stop, open_window):
    """jarvis.exe is in charge: it sends two commands, and when it goes away JARVIS stops too. The log gets problems only, never what was said."""
    # Libraries look at the standard input while they load, and Windows lets them wait for ever if a thread is reading it. So move it out of sight.
    commands = os.fdopen(os.dup(0), encoding="utf-8", errors="replace")
    with open(os.devnull) as nothing:
        os.dup2(nothing.fileno(), 0)

    def reader():
        for line in commands:
            if line.strip() == "/window":
                loop.call_soon_threadsafe(open_window)
            elif line.strip() == "/quit":
                break
        loop.call_soon_threadsafe(stop.set)

    app.bus.subscribe("error", lambda _topic, event: print(redact(f"[error] {event['message']} {event.get('detail', '')}")))
    threading.Thread(target=reader, daemon=True).start()


def launch_ui(url: str):
    electron = ROOT / "ui" / "node_modules" / "electron" / "dist" / "electron.exe"
    if not electron.exists() or not (ROOT / "ui" / "dist" / "index.html").exists():
        print("UI is not built (cd ui; npm install; npm run build). Text mode still works.")
        return None
    env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
    return subprocess.Popen([str(electron), str(ROOT / "ui")], env={**env, "JARVIS_URL": url})


async def run(cfg, args):
    app = App(cfg)
    await app.start()
    loop, stop = asyncio.get_running_loop(), asyncio.Event()
    server = Server(app)
    try:
        await server.start()
    except OSError:
        print(f"Port {cfg['ui']['port']} is busy. Is JARVIS already running?")
        await app.stop()
        return 3  # jarvis.exe knows this number
    windows = []

    def open_window():
        """A second window only brings the first one to the front; see main.cjs."""
        windows.append(launch_ui(server.url))

    if args.managed:
        managed(app, loop, stop, open_window)
    else:
        console(app, loop, stop)
    hotkeys = Hotkeys([(cfg["hotkeys"]["kill"], app.guard.trip),
                       (cfg["voice"]["ptt_hotkey"], app.voice.push_to_talk),
                       (cfg["hotkeys"]["selection"], app.pick_selection)])
    hotkeys.start()
    hotkeys.ready.wait(5)
    for problem in hotkeys.failed:
        app.bus.publish("error", {"message": f"hotkey not registered: {problem}"})
    if cfg["ui"]["launch"] and not args.no_ui:
        open_window()
    print("Loading speech and memory models in the background (can take a minute) ...")
    app.bus.spawn(app.preload(voice=cfg["voice"]["enabled"] and not args.no_voice), guard_exempt=True)
    print(f"JARVIS is ready. Type a command, or /quit. Kill switch: {cfg['hotkeys']['kill']}")
    if args.no_ui and not args.managed:  # that one writes to a file, where the token has no business
        print(f"HUD (contains a private token): {server.url}")
    try:
        await stop.wait()
    finally:
        hotkeys.stop()
        for window in filter(None, windows):
            window.terminate()
        await server.stop()
        await app.stop()
    return 0


def main():
    parser = argparse.ArgumentParser(prog="jarvis")
    parser.add_argument("--setup", action="store_true", help="run the setup wizard")
    parser.add_argument("--no-voice", action="store_true")
    parser.add_argument("--no-ui", action="store_true")
    parser.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    DATA.mkdir(parents=True, exist_ok=True)
    full_speed()
    cfg = Config()
    # both ends must be a terminal: Windows reports the NUL device as a tty
    if args.setup or (not cfg["setup_done"] and sys.stdin.isatty() and sys.stdout.isatty()):
        from .setup_wizard import run_wizard
        run_wizard(cfg)
        if args.setup:
            return 0
    try:
        return asyncio.run(run(cfg, args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
