# JARVIS

A personal AI assistant for Windows: voice and text, a swarm of agents over a message bus, a sci-fi HUD,
long-term memory, and control of the PC behind a permission guard. Runs offline with Ollama alone.

## Install (Windows 10/11)

Needs **Python 3.11+**, **Node 20+**, 16 GB of RAM and about 12 GB of free disk (4 GB Python packages with
CUDA, 1 GB speech models and HUD, 6 GB Ollama and model). An NVIDIA GPU is optional. With the local model
loaded, JARVIS uses about 7 GB of RAM.

```powershell
winget install Python.Python.3.11 OpenJS.NodeJS.LTS   # skip what you already have
.\start_jarvis.bat
```

The first run creates `.venv`, installs packages, builds the HUD and starts the setup wizard. The wizard
asks for each key (all optional), tests it with a real request before saving it to Windows Credential
Manager, offers to install Ollama and pull `nemotron-3-nano:4b`, and downloads the speech models.
With no keys and no Ollama, only the fixed commands below work.

By hand:

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pip install -r requirements-gpu.txt     # NVIDIA only
cd ui; npm install; npm run build; cd ..
.venv\Scripts\python -m jarvis --setup
.venv\Scripts\python -m jarvis                        # --no-voice, --no-ui
```

## Using it

Say **"Jarvis"** or **"Hey Jarvis"**, type in the HUD or console, or press **Ctrl+Alt+J** (push to talk).

These run instantly and need no model: "system status" · "open / close <app>" · "remember <fact>" ·
"forget <topic>" · "what do you know about <topic>" · "set volume to 40" · "mute" · "lock the screen" ·
"remind me to <thing> in 10 minutes" · "what time is it" · "read my screen" · "trigger a critical alert" ·
"cancel shutdown". Anything else goes to the model, which picks from about 60 tools.

**Kill switch: Ctrl+Alt+Shift+K** stops all actions, input control and speech. Re-arm with the HUD button
or `/rearm` in the console.

## Safety model

| Tier | Examples | What happens |
|---|---|---|
| READ | status, search, read a file | Runs |
| MODIFY | open an app, volume, create a file / move files, type, click | Low-risk ones run; the rest ask |
| DESTRUCTIVE | delete, overwrite, registry write, network radios, PowerShell, send mail, system folders, programs | Always asks, on screen and aloud |

- By voice, a destructive action needs the word **"confirm"**. No answer within 45 s means no.
- After the model has read outside content (web page, file, email, screen, clipboard, window titles),
  changes that normally run automatically ask first, except trivial ones (volume, reminders, focusing
  a window, opening an installed app).
- Deletes go to the Recycle Bin. Keyboard and mouse input is never sent to the JARVIS window.
- Every action is in the audit log (HUD, and the `audit` table in `data\jarvis.db`); every agent message
  is in `messages`. Known secret formats are redacted. High-rate UI telemetry is not logged.
- Keys live in Windows Credential Manager or an untracked `.env`.

This lowers risk, it does not remove it. Read a confirmation before approving it.

**What leaves the PC:** requests to the model providers you set up, web searches and pages you ask for,
and weather or Google calls if configured. Screenshots stay local unless you turn on cloud vision.
Model files are downloaded once from Hugging Face and GitHub.

## Models

`data\config.json` (or Settings) sets models and the order they are tried. Quick commands go to local
Ollama first, then NIM, Groq, OpenRouter. Planning goes to the large cloud models first and falls back
to the local one, because a 6 GB GPU cannot run a large Nemotron.

## Tests

```powershell
.venv\Scripts\python -m pytest                # unit and agent tests, no network or model needed
.venv\Scripts\python scripts\e2e.py           # real speech, apps, alerts and kill switch (opens Calculator)
```

## Troubleshooting

| Problem | Fix |
|---|---|
| "No language model answered" | Is Ollama running (`ollama list`)? Or add a key: `python -m jarvis --setup` |
| First reply is slow | The local model loads on first use (about 20 s); later ones are a few seconds |
| Speech recognition says `cpu` and is slow | `.venv\Scripts\pip install -r requirements-gpu.txt`, or set the recognition model to `base.en` |
| Wake word misses you | Lower "Wake threshold" in Settings, or use push to talk. Check the Windows default microphone |
| Jarvis interrupts itself | Use headphones, or raise "Barge-in loudness ratio" (or turn barge-in off) |
| "hotkey not registered" | Another program (or a second JARVIS) has it; change `hotkeys.kill` in `data\config.json` |
| Typing or clicking does nothing in an admin window | Windows blocks input into elevated apps unless JARVIS runs as admin |
| HUD is blank or missing | `cd ui; npm install; npm run build`. Text mode works without it |
| Choppy animation | Turn on Performance mode |
| "Port 8765 is busy" | JARVIS is already running, or change `ui.port` |
| Low disk space on C: | Set `OLLAMA_MODELS` to another drive. JARVIS keeps its own models under `data\` |

## Known limits

- CPU temperature is not reported: Windows does not expose it without an admin-level driver.
- Barge-in has no echo cancellation; it compares loudness, so speakers and microphone matter.
- Research and weather need the internet; everything else works offline once models are downloaded.
- Email and calendar need your own Google OAuth client (Desktop app type, both APIs on, your email under Test
  users). Sign in from Settings, API keys; if it fails it says why and you can simply try again. "Email a draft" opens your mail app without sending.
- Service control and some settings need JARVIS to run as administrator.

See `THIRD_PARTY.md` for credits and licences.
"# Jarvis-Mark-LX" 
