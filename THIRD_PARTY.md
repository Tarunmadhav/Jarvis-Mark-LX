# Third-party work

## The four source repositories

JARVIS was written from scratch after auditing these. **No source code was copied from any of them.**
They informed the design and are credited for that.

| Repository | License | What it informed |
|---|---|---|
| [freefall](https://github.com/walidboulanouar/freefall) | MIT, Freefall contributors | A gate in front of every computer action; local-only event logs |
| [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) | Apache-2.0, The OpenJarvis Authors | Local-first model routing with cloud fallbacks. Its analytics and leaderboard were not carried over |
| [OpenUltron](https://github.com/codeWithNitish01/OpenUltron) | Apache-2.0, Nitish Singh, derived from OpenJarvis | Which Windows controls to offer; fencing tool output as untrusted data; approval before side effects |
| [Jarvis-Mark-LI](https://github.com/Tarunmadhav/Jarvis-Mark-LI) | CC BY-NC 4.0, FatihMakes | Nothing was taken. It runs model-written code and installs packages on a model's say-so, which this project avoids |

## Dependencies

Python: httpx (BSD), aiohttp (Apache-2.0), psutil (BSD), pywin32 (PSF), keyring (MIT), NumPy (BSD),
Pillow (HPND), PyAutoGUI (BSD), Send2Trash (BSD), pycaw and comtypes (MIT), nvidia-ml-py (BSD), ddgs (MIT),
pypdf (BSD), sqlite-vec (MIT/Apache-2.0), sentence-transformers (Apache-2.0), PyTorch (BSD),
faster-whisper and CTranslate2 (MIT), openWakeWord (Apache-2.0), ONNX Runtime (MIT), sounddevice (MIT),
piper-tts (**GPL-3.0**), google-auth-oauthlib (Apache-2.0), PyWinRT (MIT), pytest (MIT).

UI: React (MIT), three.js (MIT), Vite (MIT), Electron (MIT).

Runtime: Ollama (MIT). Embedding model all-MiniLM-L6-v2 (Apache-2.0). Whisper small.en (MIT).

## Flags: free of charge, but not fully open source

| Item | Terms |
|---|---|
| Nemotron models | NVIDIA's open-model licences: open weights, not an OSI open-source licence |
| openWakeWord pre-trained models (`hey_jarvis`) | CC BY-NC-SA 4.0: non-commercial use only |
| Piper voice files | Each voice has its own licence, see its model card on `rhasspy/piper-voices` |
| `requirements-gpu.txt` (CUDA libraries) | NVIDIA proprietary EULA. Optional: CPU works without them |
| Picovoice Porcupine (`pvporcupine`) | Proprietary, not installed by default; its free tier reportedly ended in June 2026 |
| NIM, Groq, OpenRouter, Brave, OpenWeatherMap, Google | Hosted services with their own terms. All optional |
