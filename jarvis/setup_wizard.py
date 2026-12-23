"""First-run wizard: who JARVIS is, keys (tested before saving), Ollama, local models, voices."""
import getpass
import os
import shutil
import subprocess
from pathlib import Path

import httpx

from . import keys
from .config import set_secret
from .models import BIG_VOICES, download_all, install_big_voice
from .persona import PERSONAS

INTRO = """
 This is the PC version of the films' JARVIS, so some things are honest stand-ins:
   - The suit itself (flight, armour, assembly, combat) can't exist on a PC, and nothing here pretends otherwise.
   - Suit status is a full health check of this computer.
   - Combat assistance is security monitoring: new programs, USB drives, startup changes, failed logins, odd connections.
   - Holograms are floating 3D panels on the screen, which you can move with your hands through the webcam.
   - The voice is an original one with that manner. It is not a copy of the actor's voice.
"""


def ask(question: str) -> bool:
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def find_ollama() -> str:
    places = [shutil.which("ollama"), r"D:\Ollama\ollama.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")]
    return next((p for p in places if p and Path(p).exists()), "")


def setup_ollama(cfg) -> None:
    print("\nOllama (no key) - https://ollama.com\n  Runs Nemotron on this PC so JARVIS works with no internet and no keys.")
    model = cfg["models"]["quick"]["ollama"]
    exe = find_ollama()
    if not exe:
        if not ask("  Install Ollama now (winget) and pull the model?"):
            print("  Skipped: no offline mode. You need at least one cloud key for free-form requests.")
            return
        command = ["winget", "install", "--id", "Ollama.Ollama", "-e", "--accept-package-agreements",
                   "--accept-source-agreements"]
        folder = input("  Install folder (blank = default on C:): ").strip()
        if folder:
            command += ["--location", folder]
            models = str(Path(folder) / "models")
            os.environ["OLLAMA_MODELS"] = models
            subprocess.run(["setx", "OLLAMA_MODELS", models], capture_output=True)
        subprocess.run(command)
        exe = find_ollama() or (str(Path(folder) / "ollama.exe") if folder else "")
        if not Path(exe or "?").exists():
            print("  Ollama was not found after install. Open a new terminal and run setup again.")
            return
    try:
        have = [m["name"] for m in httpx.get(cfg["providers"]["ollama"]["url"] + "/api/tags", timeout=5).json()["models"]]
    except (httpx.HTTPError, KeyError, ValueError):
        print("  Ollama is installed but not running. Start it from the Start menu, then run setup again.")
        return
    if model in have:
        print(f"  Ready: {model} is already pulled.")
    elif ask(f"  Pull {model} (about 3 GB)?"):
        subprocess.run([exe, "pull", model])


def setup_persona(cfg) -> None:
    names = " or ".join(p["name"] for p in PERSONAS.values())
    pick = input(f"\nWho should answer, {names}? [{PERSONAS[cfg['persona']['active']]['name']}]: ").strip().lower()
    if pick in PERSONAS:
        cfg["persona"]["active"] = pick
    who = input(f"What should I call you (Sir, boss, mate, your name, or 'none')? [{cfg['persona']['address'] or 'none'}]: ").strip()
    if who:
        cfg["persona"]["address"] = "" if who.lower() == "none" else who[:24]


def setup_voice(cfg) -> None:
    from .tts import bench_results, benchmark
    target, known = cfg["voice"]["latency_target_ms"], bench_results()
    print(f"\nVoice. The goal is to start speaking within {target} ms, so each voice is timed on this PC and the best one that is quick enough is used.")
    try:
        print("  Timing Kokoro ...")
        print(f"  Kokoro starts after {benchmark('kokoro')['first_ms']} ms.")
    except Exception as e:
        print(f"  Kokoro did not run ({type(e).__name__}: {e}). The lighter Piper voice will be used.")
    for engine, label in (("qwen", "Qwen3-TTS (the richest voice, wants a graphics card with 8 GB or more)"),
                          ("maya", "Maya1 (laughs, sighs and whispers, wants 8 GB or more)")):
        if engine in known:
            print(f"  {label}: already timed, it starts after {known[engine]['first_ms']} ms.")
            continue
        if not ask(f"  Install {label}? About 10 GB to download, from {BIG_VOICES[engine]}"):
            continue
        try:
            install_big_voice(engine)
            print(f"  It starts after {benchmark(engine)['first_ms']} ms.")
        except Exception as e:
            print(f"  That didn't work ({type(e).__name__}: {str(e)[:200]}). Kokoro stays in charge.")


def setup_google() -> None:
    from .agents.google import sign_in, why_sign_in_failed

    label, link, lose = keys.GOOGLE_HELP
    print(f"\n{label} - {link}\n  Create an OAuth client of type 'Desktop app', enable the Gmail, Calendar and Drive APIs,\n"
          "  and add your own email under Test users on the OAuth consent screen.")
    if keys.saved("GOOGLE_REFRESH_TOKEN") and not ask("  Already signed in. Sign in again?"):
        return
    while True:
        have = keys.saved("GOOGLE_CLIENT_ID") and keys.saved("GOOGLE_CLIENT_SECRET")
        client_id = input(f"  Client ID (Enter to {'use the saved one' if have else 'skip'}): ").strip()
        client_secret = ""
        if client_id:
            client_secret = getpass.getpass("  Client secret: ").strip()
        elif not have or not ask("  Sign in with the saved client now?"):
            print(f"  Skipped. You won't have {lose}.")
            return
        try:
            print("  Your browser will open so you can give permission ...")
            sign_in(client_id, client_secret)
            print("  All set. You're signed in to Google.")
            return
        except Exception as e:
            print(f"  {why_sign_in_failed(e)}")
            if not ask("  Try again?"):
                return


def setup_keys(cfg) -> None:
    print("\nPaste each key and press Enter (input is hidden). Just press Enter to skip.")
    for name, label, link, lose in keys.SERVICES:
        print(f"\n{label} - {link}")
        if keys.saved(name):
            print("  A key is already saved. Press Enter to keep it.")
        while True:
            value = getpass.getpass("  Key: ").strip()
            if not value:
                if not keys.saved(name):
                    print(f"  Skipped. You lose: {lose}.")
                break
            print("  Testing with a real request ...")
            ok, detail = keys.test_and_save(cfg, name, value)
            print(f"  {'OK' if ok else 'FAILED'}: {detail}")
            if ok or not ask("  Try again?"):
                if not ok:
                    print(f"  Not saved. You lose: {lose}.")
                break


def run_wizard(cfg) -> None:
    print("=" * 60 + "\n JARVIS setup\n" + "=" * 60 + INTRO)
    try:
        setup_persona(cfg)
        address = input(f"\nHome Assistant address, if you have one [{cfg['home']['url'] or 'none'}]: ").strip()
        if address.startswith(("http://", "https://")):
            cfg["home"]["url"] = address
        setup_keys(cfg)
        setup_google()
        setup_ollama(cfg)
        city = input(f"\nDefault city for weather [{cfg['city'] or 'none'}]: ").strip()
        if city:
            cfg["city"] = city
        print("\nLocal speech and memory models:")
        failed = download_all(cfg)
        if failed:
            print("Some downloads failed; run setup again when online.")
        setup_voice(cfg)
    except (KeyboardInterrupt, EOFError):
        print("\nSetup interrupted. Run it again with: python -m jarvis --setup")
        return
    cfg["setup_done"] = True
    cfg.save()
    print("\nSetup complete.")
