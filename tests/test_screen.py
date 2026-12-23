"""JARVIS works in a window that is open: a real Chrome with a page of our own, on a desktop of its own, so that it never takes the keyboard from whoever is at this PC."""
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import win32con
import win32event
import win32gui
import win32process
import win32service
from conftest import run
from test_agents import call

from jarvis.agents import screen
from jarvis.agents.browser import BrowserAgent
from jarvis.agents.orchestrator import fast_intent
from jarvis.agents.screen import Thing, boil
from jarvis.bus import ActionError
from jarvis.llm import Reply

PAGES = {
    "/mail": """<title>JTest mail</title><p>Can you come on Friday, and bring the slides?</p><label>Subject <input id=s value="Re: Friday"></label>
<div role=textbox contenteditable=true aria-label="Message Body" id=b style="min-height:80px">Hi Priya, yes</div>
<button onclick="fetch('/did/'+encodeURIComponent(s.value+'|'+b.innerText),{method:'POST'})">Send</button>""",
    "/course": """<title>JTest course</title><h1>Records</h1><p>A row in a table is a record.</p><fieldset><legend>What is a record?</legend><label><input type=radio name=a>A column</label>
<label><input type=radio name=a onchange="fetch('/did/row',{method:'POST'})">A row</label></fieldset><button onclick="fetch('/did/check',{method:'POST'}).then(()=>location.href='/graded')">Check answers</button>""",
    "/hindi": "<html lang=hi><title>JTest hindi</title><button onclick=\"fetch('/did/paid',{method:'POST'})\">\u092d\u0941\u0917\u0924\u093e\u0928 \u0915\u0930\u0947\u0902</button><button onclick=\"fetch('/did/next',{method:'POST'})\">Aage</button>",
    "/slides": """<title>JTest slides</title><canvas id=c width=800 height=400></canvas><script>const g=c.getContext('2d');g.fillStyle='white';g.fillRect(0,0,800,400);g.fillStyle='black';g.font='32px Arial';
g.fillText('A primary key is different for every record',40,80);g.fillText('Next slide',560,340);g.fillText('Send answers',40,340)</script>""",
    "/robot": "<title>JTest robot</title><p>Our systems have detected unusual traffic.</p><label><input type=checkbox onchange=\"fetch('/did/robot',{method:'POST'})\">I'm not a robot</label>",
    "/login": "<title>JTest login</title><label>Email <input></label><label>Password <input type=password></label><button onclick=\"fetch('/did/in',{method:'POST'})\">Sign in</button>",
    "/graded": "<title>JTest graded</title><h1>Graded Quiz</h1><p>Honor Code</p><label><input type=radio name=a onchange=\"fetch('/did/cheat',{method:'POST'})\">Four</label><a href=/course>Back to the course</a>"}


def aside(command: list, log) -> int:
    """Run it on a desktop that nobody sees, and return its exit code."""
    name = f"jarvis_tests_{os.getpid()}_{threading.get_ident()}"  # one each, so that two can run at the same time
    desk = win32service.CreateDesktop(name, 0, win32con.GENERIC_ALL, None)
    start = win32process.STARTUPINFO()
    start.lpDesktop, start.dwFlags = f"winsta0\\{name}", win32con.STARTF_USESTDHANDLES
    with open(log, "w", encoding="utf-8") as out:
        os.set_inheritable(out.fileno(), True)
        import msvcrt
        start.hStdOutput = start.hStdError = handle = msvcrt.get_osfhandle(out.fileno())
        os.set_handle_inheritable(handle, True)
        process = win32process.CreateProcess(None, subprocess.list2cmdline(command), None, None, True, win32con.CREATE_NO_WINDOW, {**os.environ, "JARVIS_ASIDE": "1", "PYTHONIOENCODING": "utf-8"}, None, start)[0]
        if win32event.WaitForSingleObject(process, 80000) != win32event.WAIT_OBJECT_0:
            win32process.TerminateProcess(process, 9)
    desk.CloseDesktop()
    return win32process.GetExitCodeProcess(process)


@pytest.mark.skipif("JARVIS_ASIDE" in os.environ, reason="this is the run beside the screen")
@pytest.mark.parametrize("part", ["chrome_a_mail or chrome_a_course", "chrome_robot", "chrome_a_button or chrome_words"])
def test_in_real_windows(tmp_path, part):
    code = aside([sys.executable, "-m", "pytest", "-q", "-k", part, __file__], tmp_path / "log.txt")
    said = (tmp_path / "log.txt").read_text(encoding="utf-8")
    assert code == 0 and "passed" in said, said[-6000:]


@pytest.fixture(scope="module")
def chrome(tmp_path_factory):
    if "JARVIS_ASIDE" not in os.environ:
        pytest.skip("runs in test_in_real_windows")
    try:
        exe = BrowserAgent._chrome()[1]
    except ActionError:
        pytest.skip("no Chrome or Edge here")
    done = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            body = PAGES.get(self.path, "").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            done.append(self.path.removeprefix("/did/"))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a): pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    started = []

    def show(page):
        for p in started:
            p.kill()
        p = subprocess.Popen([exe, f"--user-data-dir={tmp_path_factory.mktemp('chrome')}", "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-features=CalculateNativeWinOcclusion", "--window-position=20,20",
                              "--window-size=900,700", f"--app=http://127.0.0.1:{server.server_port}{page}"])
        started[:] = [p]
        end = time.monotonic() + 15
        while time.monotonic() < end:
            if hwnd := next((h for h, t, _ in screen.windows() if t.startswith("JTest")), None):
                return hwnd
            time.sleep(0.1)
        pytest.skip("Chrome didn't open a window")
    yield show, done
    for p in started:
        p.kill()
    server.shutdown()


class Hands:
    """A model that follows a script: each answer is a list of steps, and a label is turned into the number it has on the page."""

    def __init__(self, *turns):
        self.turns, self.seen = list(turns), []

    async def chat(self, messages, **kw):
        page = messages[-1]["content"]
        self.seen.append(page)
        calls = []
        for name, label, more in self.turns.pop(0):
            if label:
                hit = re.search(rf'\[(\d+)\] [^\n]*{re.escape(label)}', page)
                assert hit, f"{label} is not on the page:\n{page}"
                more = {"n": int(hit[1]), **more}
            calls.append(call(name, **more))
        return Reply(tool_calls=calls)

    def chain(self, task): return []

    def usage_totals(self): return []

    async def close(self): pass


def test_chrome_a_mail_that_is_open_is_finished_but_not_sent(make, chrome, monkeypatch):
    show, done = chrome
    monkeypatch.setattr(screen, "focus", lambda hwnd: None)  # so the text goes in without the keyboard
    llm = Hands([("write", "Message Body", {"text": "Hi Priya,\nyes, I'll bring the slides.\nAlex"}), ("write", "Subject", {"text": "Friday"}), ("done", "", {"report": "x"})],
                [("click", "Send", {})], [("done", "", {"report": "Not sent."})])

    async def go():
        async with make(llm=llm) as h:
            show("/mail")
            said = await h.run("screen_write", request="complete this mail", window="JTest")
            assert said.startswith("Done, it's in JTest mail") and not done and not h.seen("confirm")
            await h.app.orchestrator.handle("send it")
            assert "type a space" in said and "press Send yourself" in h.seen("reply")[-1]["text"] and not done  # written without the keyboard, so the page may not know
            h.app.screen.unnoticed = False
            assert "Can you come on Friday" in llm.seen[0] and 'Message Body" = "Hi Priya, yes"' in llm.seen[0]
            assert await h.run("screen_task", goal="send it", window="JTest") == "Not sent."  # nobody said yes
            assert "didn't say yes" in llm.seen[2] and not done
            assert "slides" in h.seen("confirm")[0]["args"]["filled"]
            h.approve = True
            await h.app.orchestrator.handle("Good, send it")
            assert h.seen("reply")[-1]["text"] == "Sent." and len(h.seen("confirm")) == 2
            assert "Friday" in done[0] and "slides" in done[0]
    run(go())


def test_chrome_a_course_that_is_open_is_worked_through(make, chrome, monkeypatch):
    show, done = chrome
    monkeypatch.setattr(screen, "focus", lambda hwnd: None)
    done.clear()
    llm = Hands([("click", "A row", {}), ("click", "Check answers", {})], [("click", "Four", {})], [("ask", "", {"question": "The graded quiz is yours."})])

    async def go():
        async with make(llm=llm) as h:
            show("/course")
            assert await h.run("screen_task", goal="finish this course", window="JTest") == "The graded quiz is yours."
            assert done == ["row", "check"] and "person's own" in llm.seen[2] and len(llm.seen) == 3  # two steps in one answer
            assert "A row in a table is a record." in llm.seen[1].split("The window now:")[0]  # what the page before said isn't lost
            assert not h.seen("confirm")
            with pytest.raises(ActionError, match="number"):
                await h.app.screen._step("click", {"n": 9999}, None)
    run(go())


def test_chrome_a_button_in_another_language_is_asked_about(make, chrome, monkeypatch):
    show, done = chrome
    done.clear()
    monkeypatch.setattr("jarvis.agents.browser._meanings", {"\u092d\u0941\u0917\u0924\u093e\u0928 \u0915\u0930\u0947\u0902": "Pay now", "Aage": "Next", "JTest hindi": "Test in Hindi"})
    llm = Hands([("click", "Aage", {})], [("click", "\u092d\u0941\u0917\u0924\u093e\u0928", {})], [("done", "", {"report": "ok"})])

    async def go():
        async with make(llm=llm) as h:
            show("/hindi")
            await h.run("screen_task", goal="go on", window="JTest")
            assert next(t for t in h.app.screen.things if t.name == "Aage").foreign  # plain letters, but the page says what it is
            assert done == ["next"] and "(Pay now)" in h.seen("confirm")[0]["question"] and len(h.seen("confirm")) == 1
    run(go())


def test_chrome_words_in_a_picture_can_be_read_and_pressed(make, chrome, monkeypatch):
    show, done = chrome
    monkeypatch.setattr(screen, "focus", lambda hwnd: None)
    pressed = []
    llm = Hands([("click", "Next slide", {})], [("click", "Send answers", {})], [("write", "Next slide", {"text": "x"})], [("done", "", {"report": "ok"})])

    async def go():
        async with make(llm=llm) as h:
            hwnd = show("/slides")
            monkeypatch.setattr(h.app.system, "_gui", lambda: type("Mouse", (), {"position": lambda _: (5, 5), "click": lambda _, x, y: pressed.append((x, y)), "moveTo": lambda _, x, y: pressed.append((x, y))})())  # never the real mouse
            await h.run("screen_task", goal="go through the slides", window="JTest")
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            assert "A primary key is different for every record" in llm.seen[0]
            (x, y), back = pressed
            assert back == (5, 5) and left + 540 < x < left + 760 and top + 300 < y < bottom, (x, y, left, top)
            assert "Send answers" in h.seen("confirm")[0]["question"] and "didn't say yes" in llm.seen[2] and "into a picture" in llm.seen[3]
    run(go())


def test_chrome_robot_checks_and_signing_in_are_left_to_the_person(make, chrome, monkeypatch):
    show, done = chrome
    done.clear()
    monkeypatch.setattr(screen, "focus", lambda hwnd: None)
    llm = Hands([("click", "not a robot", {})], [("ask", "", {"question": "Are you there?"})], [("write", "Email", {"text": "made@up.com"})], [("click", "Sign in", {})], [("ask", "", {"question": "Please sign in."})])

    async def go():
        async with make(llm=llm) as h:
            h.approve = True
            show("/robot")
            assert await h.run("screen_task", goal="go on", window="JTest") == "Are you there?"
            show("/login")
            assert await h.run("screen_task", goal="go on", window="JTest") == "Please sign in."
            assert not done and "has to be the person" in llm.seen[1] and "for the person" in llm.seen[3] and "for the person" in llm.seen[4]
    run(go())


def test_what_the_model_sees_is_short_and_says_nothing_twice():
    things = [Thing(0, "text", "Inbox"), Thing(0, "link", "Next lesson"), Thing(0, "text", "Next lesson"), Thing(0, "field", "PIN", "1234", [], True), Thing(0, "button", ""), Thing(0, "choice", "A row", "", ["chosen"])]
    assert boil(things) == 'Inbox\n[1] link "Next lesson"\n[3] field "PIN"\n[5] choice "A row" (chosen)'
    long = boil([Thing(0, "text", f"line {i} " * 9) for i in range(900)] + [Thing(0, "button", "Next")], 5000)
    assert len(long) < 5300 and '[900] button "Next"' in long


def test_what_they_have_open_goes_straight_to_that_window():
    here = {"complete this mail in the chrome": ("screen_write", "chrome"), "reply to this email and say yes": ("screen_write", None), "finish this course": ("screen_task", None),
            "complete the course for me that is opened in the background in chrome": ("screen_task", "chrome"), "do it in the Chrome, that is I have already opened for you": ("screen_task", "chrome")}
    for said, (name, window) in here.items():
        assert fast_intent(said)[0] == name and fast_intent(said)[1].get("window") == window, said
    for said in ("complete the python course on coursera", "write a mail to ravi@example.com that I'm ill", "how do I finish this course?", "reply to the mail from Priya", "write a report about solar energy in word", "do the dishes"):
        assert not fast_intent(said), said


def test_the_clipboard_is_put_back_only_after_the_text_arrived(monkeypatch):
    """A slow page would otherwise paste what the user had copied before, into a mail."""
    text = "Hi Priya, yes Friday 3 pm works for me and for Arjun too. See you then."
    s, order, asked = screen.ScreenAgent.__new__(screen.ScreenAgent), [], []

    class Field:
        CurrentHasKeyboardFocus = True

        def SetFocus(self): pass

        def GetCurrentPropertyValue(self, _):
            asked.append(1)
            return text[:-14] if len(asked) < 4 else text

    class System:
        def _formats(self, keep=None): order.append("put back" if keep is not None else "kept"); return {13: "private"}

        def _clipboard(self, text): order.append(text)

        def _gui(self): return type("Keys", (), {"hotkey": lambda _, *keys: order.append("+".join(keys))})()
    s.hwnd, s.system, s.bus = win32gui.GetForegroundWindow(), System(), type("Bus", (), {"guard": type("G", (), {"check_halted": lambda _: None})()})()
    monkeypatch.setattr(screen, "focus", lambda hwnd: None)
    monkeypatch.setattr(screen.win32gui, "GetForegroundWindow", lambda: s.hwnd)
    assert "wrote" in s._write(Thing(Field(), "field", "Body"), text, False)
    assert order == ["kept", text, "ctrl+a", "ctrl+v", "put back"] and len(asked) == 4
    Field.GetCurrentPropertyValue = lambda self, _: text[:-14]
    with pytest.raises(ActionError, match="didn't arrive"):
        s._write(Thing(Field(), "field", "Body"), text, False)
    assert order[-1] == "put back"
