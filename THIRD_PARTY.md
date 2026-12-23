# Third-party work

## Repositories that informed the design

JARVIS was written from scratch after auditing these. **No source code was copied from any of them.**

| Repository | License | What it informed |
|---|---|---|
| [freefall](https://github.com/walidboulanouar/freefall) | MIT, Freefall contributors | A gate in front of every computer action; local-only event logs |
| [OpenJarvis](https://github.com/open-jarvis/OpenJarvis) | Apache-2.0, The OpenJarvis Authors | Model routing with fallbacks. Its analytics and leaderboard were not carried over |
| [OpenUltron](https://github.com/codeWithNitish01/OpenUltron) | Apache-2.0, Nitish Singh, derived from OpenJarvis | Which Windows controls to offer; fencing tool output as untrusted data |
| [Jarvis-Mark-LI](https://github.com/Tarunmadhav/Jarvis-Mark-LI) | CC BY-NC 4.0, FatihMakes | Nothing was taken |

## Voices

No real person's voice is cloned. "Jarvis" and "Friday" are described in words (Qwen3-TTS, Maya1) or mixed from stock
voices (Kokoro). They are original characters in a similar style, not the actors from the films.

| Model | License | Used for |
|---|---|---|
| [Kokoro 82M](https://huggingface.co/hexgrad/Kokoro-82M) and [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) | Apache-2.0, MIT | The everyday voice |
| [Qwen3-TTS 1.7B VoiceDesign](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign) | Apache-2.0 | Best quality, for faster graphics cards (optional download) |
| [Maya1](https://huggingface.co/maya-research/maya1) with the [SNAC](https://github.com/hubertsiuzdak/snac) decoder | Apache-2.0, MIT | Expressive mode (optional download, off by default) |
| [Piper](https://github.com/OHF-Voice/piper1-gpl) | **GPL-3.0**; each voice file has its own card | Last resort, light enough for any PC |
| Piper's Telugu voices `venkatesh` and `padmavathi` ([piper-voices](https://huggingface.co/rhasspy/piper-voices)) | Trained on [IndicVoices-R](https://huggingface.co/datasets/ai4bharat/indicvoices_r) by AI4Bharat, CC BY 4.0 | Speaking Telugu (downloaded when you switch it on). Piper's other Telugu and Hindi voices were left out: non-commercial or unclear terms |
| phonemizer and eSpeak NG (used by Kokoro) | **GPL-3.0** | Turns text into sounds |

## Hearing, sight and other models

| Model or data | License | Used for |
|---|---|---|
| Whisper small.en, faster-whisper, Silero VAD | MIT | Speech to text, noticing speech |
| Whisper large-v3-turbo and small | MIT, OpenAI | Speech to text when Hindi or Telugu is on (downloaded then) |
| openWakeWord: code and shared speech features | Apache-2.0 | Input to our own small "Jarvis" detector (`scripts/wake/`). Its CC BY-NC-SA wake word models are **not** used |
| LibriSpeech and Mini LibriSpeech | CC BY 4.0, Panayotov et al. | Training and testing that detector |
| pywebrtc-audio (WebRTC) | Apache-2.0, BSD | Removing JARVIS's own voice from the microphone |
| MediaPipe tasks-vision and its hand model | Apache-2.0, Google | Hand gestures. It tries to send usage figures to Google; the HUD blocks that |
| YuNet, SFace (OpenCV Zoo) | MIT, Apache-2.0 | Finding and recognising enrolled faces |
| Qwen3-VL 2B | Apache-2.0 | Looking at pictures on this PC |
| CAM++ from 3D-Speaker (packaged by sherpa-onnx, Apache-2.0) | Apache-2.0; trained on VoxCeleb (CC BY 4.0) | Telling your voice from others, on this PC |
| all-MiniLM-L6-v2 | Apache-2.0 | Memory search and choosing tools |

## Libraries

FreeLLMAPI (MIT) is optional: JARVIS can talk to it, but none of it is included here.

Python: httpx (BSD), aiohttp (Apache-2.0), psutil (BSD), pywin32 (PSF), keyring (MIT), NumPy, SciPy and SymPy (BSD),
Pillow (HPND), OpenCV (Apache-2.0), PyAutoGUI (BSD), Playwright (Apache-2.0; it drives the Chrome or Edge you already have), uiautomation (Apache-2.0), Send2Trash (BSD), pycaw and comtypes (MIT),
nvidia-ml-py (BSD), ddgs (MIT), pypdf (BSD), python-docx, python-pptx and openpyxl (MIT; they bring lxml and XlsxWriter, BSD), sqlite-vec (MIT/Apache-2.0), tzdata (Apache-2.0), Hugging Face tokenizers (Apache-2.0),
PyTorch (BSD), CTranslate2 (MIT), ONNX Runtime (MIT), kaldi-native-fbank (Apache-2.0), sounddevice (MIT), google-auth-oauthlib (Apache-2.0), PyWinRT (MIT),
Wasmtime (Apache-2.0), pytest (MIT). For the optional voices: Transformers and Accelerate (Apache-2.0), bitsandbytes (MIT).

Code sandbox: CPython (PSF) built for WebAssembly by [cpython-wasi-build](https://github.com/brettcannon/cpython-wasi-build);
the download is checked against a fixed fingerprint.

HUD: React, three.js, Vite and Electron (MIT). Runtime: Ollama (MIT).

## Flags: free of charge, but not fully open source

| Item | Terms |
|---|---|
| Nemotron models | NVIDIA's open-model licences: open weights, not an OSI open-source licence |
| `requirements-gpu.txt` (CUDA libraries) | NVIDIA proprietary EULA. Optional: the processor works without them, more slowly |
| Picovoice Porcupine (`pvporcupine`) | Proprietary, not installed. Only used if you choose it as the wake engine |
| NIM, Groq, OpenRouter, Gemini, SambaNova, Cohere, Brave, OpenWeatherMap, Google, Telegram | Hosted services with their own terms. All optional |
| Open-Meteo | Weather data, CC BY 4.0 by Open-Meteo.com. Free without a key for non-commercial use |
| Frankfurter | Exchange rates of central banks. Free, no key |
| OpenStreetMap (Nominatim) | Finds the place for the weather. Data © OpenStreetMap contributors, ODbL. Free for light personal use, one search a second at most |
