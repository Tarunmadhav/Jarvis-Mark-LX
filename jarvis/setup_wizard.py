"""First-run wizard: keys (tested before saving), Ollama, local models."""
import getpass
import os
import shutil
import subprocess
from pathlib import Path

import httpx

from . import keys
from .config import set_secret
from .models import download_all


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


def setup_google() -> None:
    from .agents.google import sign_in, why_sign_in_failed

    label, link, lose = keys.GOOGLE_HELP
    print(f"\n{label} - {link}\n  Create an OAuth client of type 'Desktop app', enable the Gmail and Calendar APIs,\n"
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
    print("=" * 60 + "\n JARVIS setup\n" + "=" * 60)
    try:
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
    except (KeyboardInterrupt, EOFError):
        print("\nSetup interrupted. Run it again with: python -m jarvis --setup")
        return
    cfg["setup_done"] = True
    cfg.save()
    print("\nSetup complete.")
