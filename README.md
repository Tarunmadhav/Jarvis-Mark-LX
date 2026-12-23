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
| "switch to Friday", "call me boss" | The other character (see below), form of address |
| "quiz me", "quiz me on photosynthesis" | Questions one by one, from the notes it wrote for you, a file, or what it knows. What you miss comes back next time |
| "what's on my to-do list?" | Your list. Add and tick off in your own words |
| "dictation" | Types what you say into the window you are in, until "stop dictation" or three quiet minutes |
| "learn my voice" | After that a spoken yes only counts when it's you |
| "switch to Gemini", "use the local model", "use GPT OSS 120B on Groq", "which model are you using?", "go back to automatic" | Changes the AI it thinks with, at once |
| "open my C drive", "what's eating my storage?", "open YouTube in Chrome" | Folders, storage, a browser of your choice |
| "map my system" | Learns your drives, folders, programs and projects, so you can ask about them later |
| "lock the screen", "remind me to stretch in 20 minutes", "read my screen" | Everyday things |
| "take notes of this meeting", then "stop taking notes" | Writes down what is said, then sums it up and offers the to-dos. See below |
| "what should I study today?" | Today's topic of your exam plan |
| "where did my money go?" | An overview of the bank statement you downloaded. See below |
| "speak Hindi", "speak Telugu", "only English" | The languages it understands and speaks. See below |
| "read it aloud" | The selected text, or what is on the clipboard |
| "complete this mail in Chrome", "reply to this email and say yes", "fill in this form" | Writes in the window you have open. It never sends by itself; say "send it" when you're happy. See below |
| "what went wrong today?", "what went wrong this week?" | Reads its own log and says what failed, why, what was slowest and whether the PC was full. Needs no AI |
| "complete the course I have open in Chrome", "do it in my Chrome" | Works through it there, where you're signed in |
| "ignore the memory warnings" | No more of those for a day |

And with an AI model, for example: "every weekday at 8 in the evening do an hour of my course", "tell me when this page shows a price below 500", "write down what is said in
lecture.mp4", "look in my documents: how long is my notice period?", "how much is 250 dollars in rupees?", "what did we do today?", "what did we do this week?"

For everything else it works out a way itself, with an AI model: it can look up nearly anything on the PC, install apps, run
PowerShell, or work a program by reading the screen, clicking and typing. If one way fails, it tries another.

If it isn't sure that you were talking to it, it asks "Was that for me?" and keeps your words on screen, so nothing gets lost.

**Kill switch: Ctrl+Alt+Shift+K.** Stops every action, the voice, the microphone, the camera and any phone session.
Press Re-arm on the screen to carry on.

### Documents, notes and exams

- **Documents:** "make a PowerPoint about solar energy", "write that down as a report in Word", "make an Excel sheet for my monthly budget". Real files, in Documents, Jarvis. It
  never writes over an existing one. Read them before you hand them in: an AI wrote them.
- **Meetings and classes:** it hears what your microphone hears, so put a call on the loudspeaker. The strip on screen shows that it is writing. Tell the others first and ask if they mind: in many places that is the law.
  The recording isn't kept, only the text. The text goes to your AI service for the summary.
- **Exams:** "I have a physics exam on 5 January about optics, heat and waves, help me prepare every day at 6". It spreads the topics over the days, quizzes you on them, and gives more time to what you get wrong.

### Text you have selected

Select text in any program and press **Ctrl+Alt+H**. Then say or type what you want: "explain this", "translate this", "make this polite and put it back", or press a button on the strip. Only
what you ask to change is changed, and Ctrl+Z in that program brings the old text back. It doesn't work in command windows, where the copy key stops the program. Other keys: Settings, Listening.

### Your money

Download the statement from your bank as a CSV, Excel or text PDF file and ask "where did my money go?". You see what went where, month by month, the biggest payments and what comes back every month. If something is in
the wrong place, say "count Ravi Kumar as rent"; it remembers that. The figures stay on this PC: no AI service and no phone gets them, and so the AI can't answer further questions about them either.

### WhatsApp

"Ravi's WhatsApp number is +91 98765 43210", and from then on "tell Ravi on WhatsApp that I'm late". It asks before every message and shows the number and the text. It uses the WhatsApp app on
this PC, one message at a time. If it can't be sure that the right chat is open, it leaves the sending to you. WhatsApp doesn't like programs that send messages and can block an account: use it for a message now and then.

### Hindi and Telugu

"Speak Hindi" lets it understand and speak Hindi next to English. The first time it downloads about 1.6 GB. Hindi works well. **Telugu is a trial**: in tests it got 67 to 96 percent right, and it mishears short commands.
Yes, no and stop work in both languages.

### Jarvis and Friday

Two characters, and everything about them differs. Switch with the button at the top left, or say "switch to Friday".

| | Jarvis | Friday |
|---|---|---|
| Manner | Calm, thorough, adds the one thing behind the answer | Quick, casual, a sentence or two |
| Voice | A lower British man's voice, unhurried | A bright American woman's voice, a tenth faster |
| Thinks with | NVIDIA's models first, then Gemini, Cohere and others | Groq first, with two models there, then SambaNova and others |
| Screen | Navy and cyan, a reactor | Plum, violet and mint, a crystal |

Each remembers the AI model you picked for them. Memory, tasks, permissions and settings are shared. While you use the local model, both do. The orders can be changed in Settings, AI models.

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

### In the window you have open

"Complete this mail in Chrome", "finish the course I have open", "write a polite no here". JARVIS looks at the window itself: Chrome, Edge, Outlook, or another program you have open. If the page is in
another tab of that window, it goes there by its name. A mail takes a few seconds, a course a few seconds per step.

- **Writing never sends.** Read the text over, then say "send it": JARVIS shows the text once more and asks. Ctrl+Z takes the text back.
- What it can't know (who comes, what it costs), it is told not to make up. Read it over all the same.
- It asks before it sends, pays, orders, posts, submits, agrees to or deletes something. Graded tests, passwords, codes, signing in and robot checks stay with you, as below.
- **Other languages:** it translates a button before it decides whether to ask you. The important words in Hindi and Telugu are built in, so no AI can get those wrong. What it can't translate, it asks about.
- **Pages that are only a picture** (slides, drawings): it reads the words in the picture on this PC and can press them. The mouse moves there for a moment and goes back. Drawings without words it doesn't understand.
- What earlier pages said is kept for the length of the job, so "go through these slides and tell me what a foreign key is" works.
- It doesn't pull the window in front of you while it clicks. For writing it does, for a moment, so don't type just then.
- If Windows doesn't let it bring the window to the front, it says so and doesn't press Send: some mail pages don't notice text that wasn't typed. Type a space in it, and send it yourself.
- It keeps out of windows that run commands, and out of its own.
- Leave the window open and don't minimise it. Chrome lets pages fall asleep that can't be seen; JARVIS then brings the window to the front.

### Whole jobs on websites

"Complete this Python course on Coursera", "fill in this form with my details", "find a cheaper flight and take it up to the payment". JARVIS opens a Chrome window
of its own and works through the job step by step, for hours if need be. You can carry on with something else, and "stop" ends it.

- **One yes per site**, the first time. After that it asks only before it pays, orders, sends, posts, submits, agrees to or deletes something.
- **Signing in is yours.** It opens an ordinary window; sign in, close it, and JARVIS carries on. It never types passwords, codes or card numbers. The sign-in is kept in `data\browser`; delete that folder to forget it.
- **Courses:** it plays the videos to the end (silently, unless you say you want to listen), reads, does the practice quizzes, and writes notes in Documents, in the folder Jarvis. Graded tests and assignments are left for you: the certificate says that you passed them.
- Some sites forbid robots or stop them with a check. JARVIS doesn't trick such checks: it hands you the window. Whether to use it on such a site is your decision, since it's your account.
- The text of the pages it works on goes to the AI model you use. With "use the local model" it stays here, but long jobs go much less well.
- The list above the text box shows the step it is at. If the PC is switched off in the middle, JARVIS offers to carry on after the next start.
- **At set times:** "every weekday at 8 in the evening do an hour of my course on Coursera, you have my permission". It takes one yes, which shows what it may do. Then it works without asking, inside the limits below, and stops when the time is over.
- To take back a site, remove it under `web` in `data\config.json`.

## What it asks before doing

It just does everyday things, and it can read anything you ask it to. It asks first, aloud and on screen, for heavy ones.
A plain "yes" is enough. No answer in 45 seconds means no (Settings, Permissions, to change the time). With a phone paired, the question then goes to your phone for ten minutes, before it counts as no.
You also hear on the phone when a job of more than five minutes is done, and get your reminders there.

**Your voice only:** at first a "yes" from anyone in the room counts. Say "learn my voice" (or Settings, Listening) and talk for about twenty seconds. From then on a spoken yes or
a permission counts only from you; others can still ask for things. A very short "yes" is sometimes not recognised: say "yes, go ahead", or press the button. It is a filter against films
and other people, not a lock: a good recording of you could pass. What it learnt stays in `data\jarvis.db`.

| Runs straight away | Always asks |
|---|---|
| Reading and searching files, mail, calendar, screen, web | Deleting files, or overwriting them |
| Opening apps, sites and files; typing; clicking | Sending email |
| Read-only look-ups: devices, network, updates, event log | Installing, updating or removing apps |
| Creating and moving files, drafts, reminders | PowerShell commands, registry, services, scheduled tasks |
| Volume, media, windows, brightness | Shutting down, ending a program, Wi-Fi and Bluetooth |
| Word, PowerPoint and Excel files; meeting notes | Sending a WhatsApp message, changing a saved number |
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
| Your own, as many as you like | Anything that works like OpenAI: Mistral, Cerebras, GitHub Models, Hugging Face, LM Studio, LiteLLM, a second account at Groq. **Some of these cost money** |

Pick one in the top bar, or say "switch to Gemini". JARVIS tries it with a small question first, and stays where it was if that
fails. A key is only ever sent to its own service, and never over an unprotected connection outside your home network.

**Adding your own:** say "add my own API", or open Settings, AI models. Give it a name, its address and your key, leave the model empty and press Test and add: JARVIS shows which models there are.
Pick one and press again. It is only kept if it really answers. The key goes into Windows Credential Manager. After that "switch to" and its name puts it first; until then it helps out after NVIDIA, Gemini and Cohere.

**Tokens:** ask "how many tokens did I use today?", or look in Settings, Usage: every day of the last two weeks, and every service today and in the last 30 days. There you can also set the most tokens a service may
use per day; then the others take over until midnight. One request can go a little over the limit. The numbers are what the services report, or an estimate when one doesn't. When a second service is asked because the first is slow, the slower one's tokens are not counted.

## What leaves this PC

- **Your requests go to the AI provider at the top of your list**, together with whatever JARVIS read to answer them, for example
  the text of an email you asked about, and the things it remembers about you that fit the request. Your own keys and passwords in the usual formats are hidden first. The default order is
  NVIDIA, Gemini, Cohere, the services you added yourself, FreeLLMAPI, SambaNova, Groq, OpenRouter, then the local model; for Friday Groq, SambaNova, FreeLLMAPI, the services you added yourself, Cohere, Gemini, NVIDIA, OpenRouter, then
  the local model. Those without a key are skipped.
  When the first is slow, a second one gets the same request. While the local model is chosen ("use the local model"), no cloud AI is asked at all, not even when it is slow.
- When someone speaks without saying "Jarvis" while it talks or waits for an answer, a short remark goes to the AI too, to find out whether it was
  meant for JARVIS. Longer talk, such as a film, stays on this PC and is ignored.
- Web searches, pages, weather (OpenStreetMap gets the name of the city, Open-Meteo its position), news, exchange rates (Frankfurter gets the two currencies), YouTube, Google and Telegram, when you use them.
  With a phone paired, unanswered questions, reminders and the results of long jobs go through Telegram too.
- When you ask for something in a window you have open, the text of that window goes to the AI at every step, a mail you answer for example. Passwords in it don't.
- Text you select with Ctrl+Alt+H, what was said in a meeting (as text) and what you want written in a document go to the AI too, because it works on them.
- Voice notes you send from your phone come through Telegram, and are turned into text on this PC.
- Bank statements stay on this PC. Asked to read one, JARVIS refuses to pass it to an AI.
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
| Piper | Last resort, runs on anything. Also used while memory and drive C are nearly full, and for Telugu |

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
| Everything is slow | Look at Memory on the screen. Above 90 percent Windows is busy moving memory to the drive, and everything waits. Restart the PC, or close what you don't need. On HP laptops the program "HP App Helper" was found holding 5 GB |
| The voice is slow or sounds simple | Plug in the charger; install `requirements-gpu.txt`; close programs that use the graphics card |
| The screen is blank | Quit JARVIS, delete the folder `ui\dist` and double-click `start_jarvis.bat` |
| The kill switch key is taken | Change `hotkeys.kill` in `data\config.json` |
| Drive C is filling up | JARVIS keeps its models under `data\`. Set `OLLAMA_MODELS` to a folder on another drive. When memory is short, Windows takes room on C for its page file, up to 8 GB at a time, and gives it back later or after a restart. With less than 14 GB free there and little memory left, JARVIS uses its light voice by itself: 2.1 GB of memory instead of 3.8. The good voice comes back by itself when there is room again and nobody has spoken for half a minute |

## Known limits

- No processor temperature: Windows only gives it to an administrator-level driver.
- Windows blocks typing and clicking in programs that run as administrator, unless JARVIS does too.
- Failed logins are only visible when JARVIS runs as administrator.
- Watching a page works where the text is in the page itself. Some shops only show prices to a real browser, and then JARVIS says that it can't see it.
- Free AI plans have limits per minute and per day (OpenRouter: 50 requests a day). When several are used up at once, answers get slower. One more free key, for example Gemini, helps.
- No picture making: on 23 December 2026 NVIDIA's free picture service refused every request, even a bowl of oranges.
- The hand tracker, webcam, Telegram, WhatsApp and Home Assistant were tested with stand-ins, not with real devices or accounts.
- Working in an open window was tested with made-up mails and courses in a real Chrome, not in a signed-in Gmail, Trailhead, Outlook or Word. Pressing words in a picture was tested with a stand-in for the mouse.
- Selected text: files you had copied are not put back on the clipboard after Ctrl+Alt+H; text and pictures are.

Credits and licences: `THIRD_PARTY.md`.
