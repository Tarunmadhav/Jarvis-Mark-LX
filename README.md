# JARVIS

A personal AI assistant for a Windows PC. You talk to it, it answers in a calm British voice, and it does things:
opens apps and sites, plays music, finds and moves files, reads your mail and calendar, watches the PC, shows 3D models,
remembers what you tell it. A team of agents works behind one permission guard, with a 3D holographic screen in front.

It runs fully offline with Ollama. Free cloud models make it faster and smarter if you add a key.

## Install (Windows 10/11)

You need **Python 3.11 or newer**, **Node 20 or newer**, 16 GB of memory and about 15 GB of free disk. An NVIDIA card with
4 GB or more makes the voice quick; without one it falls back to a lighter voice.

```powershell
winget install Python.Python.3.11 OpenJS.NodeJS.LTS   # skip what you already have
.\start_jarvis.bat
```

The first run installs everything, builds the screen and starts the setup wizard. The wizard explains each key, tests it with
a real request and keeps it in the Windows Credential Manager. Every key is optional. Run it again any time with
`.\start_jarvis.bat --setup`.

### Starting, and staying on

After that first run you have **`jarvis.exe`**. It starts JARVIS without a black window and puts an icon next to the clock:

- **It starts by itself when you sign in to Windows**, without opening the screen. Say "Jarvis" after about a minute.
- Double-click the icon, or `jarvis.exe`, to open the screen. Closing the screen doesn't stop JARVIS.
- Right-click the icon for **Start with Windows** (on or off) and **Quit JARVIS**.
- If JARVIS crashes it is started again, at most three times in ten minutes. What went wrong is in `data\jarvis.log`.

`jarvis.exe` is small and only starts the JARVIS in its own folder, so leave it there. It holds no keys and needs no administrator
rights. It is built on your PC from `scripts\launcher\jarvis.cs`, so it has no publisher's signature. The first run also makes the
folder yours: other accounts on the PC can't read or change it. To undo that: `icacls <the folder> /reset`.

## Talking to it

Say **"Jarvis"** and then what you want, in one breath or after a pause. Say **"Jarvis"** while it is talking and it stops and
listens. You can also type, or hold **Ctrl+Alt+J**. If it asks you something, just answer; no need to say the name again.

Anything goes. These work at once, even with no AI model:

| Say | What happens |
|---|---|
| "open Chrome", "close Notepad", "open youtube.com" | Apps and sites |
| "play Bohemian Rhapsody", "pause", "next song", "volume 40", "mute" | Music and video in any app |
| "how's the computer?", "suit status", "find big files", "clear temp files" | Health check and fixes |
| "any threats?" | Security report |
| "will it rain in Goa tomorrow?", "what time is it in Tokyo?" | Weather and world clock, no key needed |
| "good morning" | Brief: calendar, mail, weather, news, PC |
| "show me the schematic", "rotate", "explode", "section", "zoom in" | 3D viewer (STL, OBJ, GLB) |
| "what is this?" | Looks through the webcam, names the object, reads the text on it |
| "remember that ...", "what do you know about ...", "forget ..." | Memory, with where and when each thing came from |
| "good evening" | Runs the scene you set up: lights, music, focus, files |
| "switch to Friday", "call me boss" | Second character, form of address |
| "switch to Gemini", "use the local model", "use GPT OSS 120B on Groq", "which model are you using?", "go back to automatic" | Changes the AI it thinks with, at once |
| "open my C drive", "what's eating my storage?", "open YouTube in Chrome" | Folders, storage, a browser of your choice |
| "map my system" | Learns your drives, folders, programs and projects, so you can ask about them later |
| "lock the screen", "remind me to stretch in 20 minutes", "read my screen" | Everyday things |

For everything else it works out a way itself, with an AI model: it can look up nearly anything on the PC, install apps, run
PowerShell, or work a program by reading the screen, clicking and typing. If one way fails, it tries another.

If it isn't sure that you were talking to it, it asks "Was that for me?" and keeps your words on screen, so nothing gets lost.

**Kill switch: Ctrl+Alt+Shift+K.** Stops every action, the voice, the microphone, the camera and any phone session.
Press Re-arm on the screen to carry on.

### Several things at once

Give it a new request whenever you like; it doesn't have to finish the last one first. Each request runs on its own.

- What is running is listed above the text box, each with its own Stop button. Or ask "what are you working on?"
- A question doesn't hold up the rest. Leave it open, say **"Jarvis"** and give it something else; it repeats the question afterwards.
- Answers never talk over each other or over you. One that comes late starts with what it was about.
- "Open Notepad, mute and lock the screen" does all three.

| Say | What stops |
|---|---|
| "no" | Only the step it asked about |
| "cancel" or "never mind", at a question | The whole task that asked |
| "cancel the laptop task" | That task |
| "be quiet" | Only the talking; the work goes on |
| "stop" | Everything |

While a question is open JARVIS never clicks or types, so it can't answer its own question. Those jobs wait; the others go on.

### Whole jobs on websites

"Complete this Python course on Coursera", "fill in this form with my details", "find a cheaper flight and take it up to the payment". JARVIS opens a Chrome window
of its own and works through the job step by step, for hours if need be. You can carry on with something else, and "stop" ends it.

- **One yes per site**, the first time. After that it asks only before it pays, orders, sends, posts, submits, agrees to or deletes something.
- **Signing in is yours.** It opens an ordinary window; sign in, close it, and JARVIS carries on. It never types passwords, codes or card numbers. The sign-in is kept in `data\browser`; delete that folder to forget it.
- **Courses:** it plays the videos to the end (silently, unless you say you want to listen), reads, does the practice quizzes, and writes notes in Documents, in the folder Jarvis. Graded tests and assignments are left for you: the certificate says that you passed them.
- Some sites forbid robots or stop them with a check. JARVIS doesn't trick such checks: it hands you the window. Whether to use it on such a site is your decision, since it's your account.
- The text of the pages it works on goes to the AI model you use. With "use the local model" it stays here, but long jobs go much less well.
- To take back a site, remove it under `web` in `data\config.json`.

## What it asks before doing

It just does everyday things, and it can read anything you ask it to. It asks first, aloud and on screen, for heavy ones.
A plain "yes" is enough. No answer in 45 seconds means no.

| Runs straight away | Always asks |
|---|---|
| Reading and searching files, mail, calendar, screen, web | Deleting files, or overwriting them |
| Opening apps, sites and files; typing; clicking | Sending email |
| Read-only look-ups: devices, network, updates, event log | Installing, updating or removing apps |
| Creating and moving files, drafts, reminders | PowerShell commands, registry, services, scheduled tasks |
| Volume, media, windows, brightness | Shutting down, ending a program, Wi-Fi and Bluetooth |
| Showing models, plots, simulations | Anything in Windows or program folders |
| Running generated code in the sandbox | Learning or checking a face, smart home devices, pairing a phone, Google sign-in |

- Settings, Permissions has a list where each other action is "Just do it" or "Ask me first". A question that comes from that list
  also has a "Yes, and stop asking for this" button.
- After JARVIS has read something written by a stranger (web page, email, file), it asks before opening a new web address
  that could carry your data out.
- After you say no to something, it doesn't ask for that again, and anything else in that request that changes the PC has to ask too.
- Several files to delete are one question, with the whole list on screen, 20 at most. It warns you when one looks like part of an installed program.
- Deleted files go to the Recycle Bin, and take up space until you empty it. The audit log on screen shows every action. Lamps show when the microphone or camera is on.

This lowers the risk, it does not remove it. Read a question before you say yes.

### "You have my permission"

Normally it asks. Say that it has permission, and it doesn't:

| Say | What it covers |
|---|---|
| "delete the old installers, you have my permission" | That whole task |
| "you have permission", at a question | That question and the rest of the same task |
| "you have permission", after a no or a missed question | The task it left alone in the last ten minutes: it does it now |
| "you have full permission for the next two hours" | Everything, for 12 hours at most. It takes one yes, and the top of the screen shows it the whole time |
| "you always have permission to open apps" | That kind of thing, for good. It takes one yes, and it is listed in Settings, Permissions |
| "ask me first again" | Takes all of it back. So does the kill switch, except for what you gave for good |

Only what you say or type yourself counts, never something in a web page, mail or file, and not a message from the phone. "You have permission, but not the photos" is too subtle
for a safety rule, so then it simply asks.

It still asks, whatever you said, before: commands that delete for good, format, download or switch off protection; anything in Windows' own folders, an installed program or
a file with passwords; paying, sending or deleting on a website when you didn't mention that; something you didn't mention that comes up after it has read outside text;
pairing a phone and learning a face.

When something fails it looks again and tries another way before it gives up.

## AI models

JARVIS works with several AI services at once. It asks the first; if that one is slow to start it also asks the next, and whoever
answers first is used. When one is down or used up, the others take over. Add keys in Settings, AI models, or in the setup wizard.

| Service | Free plan |
|---|---|
| The local model (Ollama) | Free, offline, private. Slower |
| NVIDIA, Groq, OpenRouter | Free, each with its own limits |
| Google Gemini | Free with a Google account. **On the free plan Google may use what you send to improve its products** |
| SambaNova | Free for 20 requests a day |
| Cohere | Trial key, about 1,000 requests a month, **personal use only** |
| [FreeLLMAPI](https://github.com/tashfeenahmed/freellmapi) | A free app you run yourself (not included). It joins the free plans of many services behind one key |
| Any other address | Anything that works like OpenAI: LM Studio, Mistral, Cloudflare. Give its address, a model name and a key |

Pick one in the top bar, or say "switch to Gemini". JARVIS tries it with a small question first, and stays where it was if that
fails. A key is only ever sent to its own service, and never over an unprotected connection outside your home network.

## What leaves this PC

- **Your requests go to the AI provider at the top of your list**, together with whatever JARVIS read to answer them, for example
  the text of an email you asked about, and the things it remembers about you that fit the request. Your own keys and passwords in the usual formats are hidden first. The default order is
  NVIDIA, Gemini, Groq, FreeLLMAPI, your own address, OpenRouter, SambaNova, Cohere, then the local model; those without a key are skipped.
  When the first is slow, a second one gets the same request. While the local model is chosen ("use the local model"), no cloud AI is asked at all, not even when it is slow.
- When someone speaks without saying "Jarvis" while it talks or waits for an answer, a short remark goes to the AI too, to find out whether it was
  meant for JARVIS. Longer talk, such as a film, stays on this PC and is ignored.
- Web searches, pages, weather (OpenStreetMap gets the name of the city, Open-Meteo its position), news, YouTube, Google and Telegram, when you use them.
- Webcam pictures, faces, screenshots, your voice and your memories' search index stay on this PC. Pictures go to a cloud model
  only if you switch that on.

## The film features, and what they became

| In the films | Here |
|---|---|
| Suit status | System diagnostics: processor, graphics, memory, heat, battery, disks, network, errors, with a spoken summary and fixes |
| Threat detection in combat | Security watch: new programs, USB devices, start-up entries, failed logins, unexpected connections |
| Holograms moved by hand | Floating panels you can pinch and drag through the webcam, or with the mouse and arrow keys |
| Schematics | A 3D viewer with exploded and cut-away views |
| Scanning objects | Webcam, a local vision model and text recognition |
| Face recognition | Only people you enrol, with their consent; one button deletes all of it. It never guesses who a stranger is |
| Simulations | Exact maths (SymPy), quick simulations and plots |
| Workshop automation | Home Assistant devices and your own scenes |
| Building the suit | Project scaffolding, and code run in a sealed sandbox with no access to your files or the internet |
| Calling him from anywhere | A private Telegram bot paired with a code. Heavy actions still need a yes |
| **Flight, putting on the suit, fighting** | **Not possible on a PC, and not pretended** |

## Voices

Both voices are original. No real person is cloned.

| Voice | When it is used |
|---|---|
| Kokoro | The default on this kind of PC. First sound after about 0.4 s on an RTX 3050 laptop |
| Qwen3-TTS | The most natural. Used by itself only when it starts within 600 ms, which needs a faster card |
| Maya1 | Expressive mode, with laughs and whispers. Off by default; needs 6 GB of free memory |
| Piper | Last resort, runs on anything |

If a voice fails or becomes slow, the next one takes over by itself. Install the big ones from the setup wizard (about 10 GB each).
Pitch, speed, the character and the order are in Settings, Character.

## Checks

```powershell
.venv\Scripts\python -m pytest tests                  # needs no network and no model
.venv\Scripts\python scripts\e2e.py                   # the real thing, silently: voice, webcam scan, 3D, approvals, kill switch
.venv\Scripts\python scripts\persona_check.py         # 20 real conversations against the personality rules
```

Close JARVIS before the second one. It opens Calculator for a moment.

## If something is wrong

| Problem | Try |
|---|---|
| It doesn't start, or keeps stopping | Double-click `start_jarvis.bat`: it repairs what is missing and says what is wrong. With `--no-ui` behind it, it runs in that window with all messages visible |
| It doesn't hear its name | Check the default microphone in Windows. Lower "Wake sensitivity threshold" in Settings, Listening, or hold Ctrl+Alt+J |
| It wakes by mistake | Raise the same threshold |
| "No language model answered" | Is Ollama running? Or add a key: `python -m jarvis --setup` |
| The first "what is this?" takes long | The vision model loads on first use, about 12 s. After that about 1 s |
| Google sign-in failed | Settings, Other keys, and try again as often as you like. It says what went wrong |
| The voice is slow or sounds simple | Plug in the charger; install `requirements-gpu.txt`; close programs that use the graphics card |
| The screen is blank | Quit JARVIS, delete the folder `ui\dist` and double-click `start_jarvis.bat` |
| The kill switch key is taken | Change `hotkeys.kill` in `data\config.json` |
| Drive C is filling up | JARVIS keeps its models under `data\`. Set `OLLAMA_MODELS` to a folder on another drive. Windows' page file grows when memory is short and shrinks after a restart |

## Known limits

- No processor temperature: Windows only gives it to an administrator-level driver.
- Windows blocks typing and clicking in programs that run as administrator, unless JARVIS does too.
- Failed logins are only visible when JARVIS runs as administrator.
- The hand tracker, webcam, Telegram and Home Assistant were tested with stand-ins, not with real devices.

Credits and licences: `THIRD_PARTY.md`.
