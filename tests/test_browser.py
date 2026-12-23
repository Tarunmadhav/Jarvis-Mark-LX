"""The web agent does whole jobs on a small course site of its own, in a real (invisible) Chrome."""
import asyncio
import io
import re
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import run
from test_agents import call

from jarvis.agents.browser import CHROMES, COOKIES, COUNTS, SECRET, BrowserAgent, in_english, site_of
from jarvis.bus import ActionError, Context, Denied
from jarvis.llm import LLMError, Reply

LESSON = """<main><h1>Lesson 1</h1><video width=400 height=300 src=/a.wav><track kind=captions srclang=en src=/a.vtt default></video>
<button onclick="fetch('/did/lesson',{method:'POST'}).then(()=>this.innerText='Completed')">Mark as read</button><a href=/graded>Next</a></main>"""
PAGES = {"/": "<title>Python course</title><div>We use cookies <button onclick='this.remove()'>Accept all</button></div>"
              "<main><h1>Python course</h1><a href=/lesson>Lesson 1</a></main>",
         "/lesson": LESSON,
         "/graded": "<main><h1>Graded Quiz</h1><p>Honor Code</p><label><input type=radio name=a>Four</label><button>Submit</button></main>",
         "/practice": "<nav>Graded Quiz</nav><main><h1>Practice</h1><label><input type=radio name=a onclick=\"fetch('/did/practice',{method:'POST'})\">Four</label>"
                      "<button onclick=\"location.href=location.href.replace('127.0.0.1','localhost').replace('practice','form')\">Partner</button></main>",
         "/hindi": "<html lang=hi><main><label>\u0938\u0902\u0926\u0947\u0936 <textarea></textarea></label><button onclick=\"fetch('/did/next',{method:'POST'})\">\u0906\u0917\u0947</button>"
                   "<button onclick=\"fetch('/did/sent',{method:'POST'})\">\u092d\u0947\u091c\u0947\u0902</button><button onclick=\"fetch('/did/paid',{method:'POST'})\">Pagar ahora</button></main>",
         "/welcome": "<main><button onclick=\"fetch('/did/menu',{method:'POST'})\">Login</button></main>",
         "/form": "<main><label>Message <textarea></textarea></label><label>Password <input type=password></label>"
                  "<button onclick=\"if(confirm('Sure?'))fetch('/did/'+document.querySelector('textarea').value,{method:'POST'})\">Send message</button></main>"}


@pytest.fixture(scope="module")
def site():
    done, sound = [], io.BytesIO()
    with wave.open(sound, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000), w.writeframes(bytes(2 * 8000 * 2))

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            body, kind = (sound.getvalue(), "audio/wav") if self.path == "/a.wav" else \
                (b"WEBVTT\n\n00:00.000 --> 00:02.000\nA list keeps its order.\n", "text/vtt") if self.path == "/a.vtt" else (PAGES.get(self.path, "").encode(), "text/html; charset=utf-8")
            self.send_response(200)
            self.send_header("Content-Type", kind)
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
    yield f"http://127.0.0.1:{server.server_port}", done
    server.shutdown()


class Hands:
    """A model that follows a script. A step names the element by its label, and its ref is read off the page as a model would."""

    def __init__(self, *steps):
        self.steps, self.seen = list(steps), []

    async def chat(self, messages, **kw):
        page = messages[-1]["content"]
        self.seen.append(page)
        name, label, more = (*self.steps.pop(0), "", {})[:3]
        if name == "sleep":
            await asyncio.sleep(30)
        if label:
            hit = re.search(rf'{re.escape(label)}[^\n]*?\[ref=(\w+)\]', page)
            assert hit, f"{label} is not on the page:\n{page}"
            more = {"ref": hit[1], **(more or {})}
        return Reply(tool_calls=[call(name, **(more or {}))])

    def chain(self, task): return []

    def usage_totals(self): return []

    async def close(self): pass


@pytest.fixture
def web(make, tmp_path, monkeypatch):
    try:
        BrowserAgent._chrome()
    except ActionError:
        pytest.skip("no Chrome or Edge here")
    monkeypatch.setattr(BrowserAgent, "hidden", True)
    monkeypatch.setattr("jarvis.agents.browser.DATA", tmp_path)
    monkeypatch.setattr("jarvis.agents.browser.check_public", lambda url: None)
    monkeypatch.setattr("jarvis.agents.browser.resolve", lambda p: str(tmp_path / p))
    return make


def test_a_course_is_worked_through_after_one_yes(web, site, tmp_path):
    address, done = site
    llm = Hands(("click", "Accept all"), ("click", "Lesson 1"), ("watch",), ("click", "Mark as read"), ("note", "", {"text": "Lists keep their order."}),
                ("click", "Next"), ("click", "Four"), ("click", "Submit"), ("ask", "", {"question": "The graded quiz is waiting for you."}))

    async def go():
        async with web(llm=llm) as h:
            h.approve = True
            done.clear()
            said = await h.run("web_task", goal="Complete the Python course please", url=address)
            assert said.startswith("The graded quiz is waiting for you.") and "Only the user" in said and "written already" in said
            assert [e["action"] for e in h.seen("confirm")] == ["web_task"]  # one yes for the whole job
            assert done == ["lesson"]
            assert "played to the end" in llm.seen[3] and "A list keeps its order." in llm.seen[3]  # there to write the notes from
            assert (tmp_path / "Documents/Jarvis/Complete the Python course.md").read_text(encoding="utf-8").startswith("Lists keep")
            assert llm.seen[-1].count("the person's own") == 2  # neither the answer nor the button of a graded test
            llm.steps = [("done", "", {"report": "Nothing left."})]
            assert await h.run("web_task", goal="carry on") == "Nothing left."
            assert "Mark as read" in llm.seen[-1] and len(h.seen("confirm")) == 1  # it knows what it did, and the site is known
    run(go())


def test_what_counts_is_asked_and_secrets_are_left_alone(web, site):
    address, done = site
    form = [("type", "Message", {"text": "hello"}), ("type", "Password", {"text": "guess"}), ("click", "Send message")]
    llm = Hands(*form, ("done", "", {"report": "Not sent."}))

    async def go():
        async with web(llm=llm) as h:
            h.app.cfg["web"]["sites"].append(site_of(address))
            done.clear()
            await h.run("web_task", goal="write to them", url=address + "/form")
            asked = h.seen("confirm")
            assert [e["action"] for e in asked] == ["web_confirm"] and "Send message" in asked[0]["question"] and "hello" in asked[0]["args"]["filled"]
            assert "sign_in or ask" in llm.seen[-1] and "didn't say yes" in llm.seen[-1] and not done
            h.approve, llm.steps = True, [*form, ("done", "", {"report": "Sent."})]
            assert await h.run("web_task", goal="write to them", url=address + "/form") == "Sent."
            assert done == ["hello"]  # the page's own "Sure?" was covered by the same yes
            done.clear()
            llm.steps = [("click", "Four"), ("click", "Partner"), ("type", "Message", {"text": "hi"}),
                         ("done", "", {"report": "ok"})]
            h.approve = False
            before = len(h.seen("confirm"))
            await h.run("web_task", goal="practise", url=address + "/practice")
            assert done == ["practice"]  # a list beside it that names a graded quiz changes nothing
            assert len(h.seen("confirm")) == before + 1 and "localhost" not in h.app.cfg["web"]["sites"]
            with pytest.raises((ActionError, Denied)):
                await h.run("web_confirm", button="Pay")
    run(go())


def test_a_job_stops_when_told_and_never_spins(web, site):
    address, _ = site
    llm = Hands(("watch",))

    async def go():
        async with web(llm=llm) as h:
            h.app.cfg["web"]["sites"].append(site_of(address))
            ctx = Context()
            job = asyncio.create_task(h.app.bus.request("web_task", {"goal": "watch it", "url": address + "/lesson"}, ctx=ctx))
            while not (h.app.browser.window and await h.app.browser._video(h.app.browser.window.pages[-1])
                       and not (await h.app.browser._video(h.app.browser.window.pages[-1]))["paused"]):
                await asyncio.sleep(0.05)
            with pytest.raises(ActionError, match="still busy"):
                await h.run("web_task", goal="another", url="https://somewhere.example.org")
            assert not h.seen("confirm")  # refused at once, not after a yes that is worth nothing
            h.app.guard.drop(ctx)
            with pytest.raises((Denied, ActionError)):
                await job
            assert (await h.app.browser._video(h.app.browser.window.pages[-1]))["paused"] and not h.app.browser.job
            llm.steps = [("back",)] * 40
            with pytest.raises(ActionError, match="stuck"):
                await h.run("web_task", goal="spin", url=address + "/graded")
    run(go())


def test_a_bare_login_button_hands_over_to_the_person(web, site, monkeypatch):
    address, done = site
    asked = []

    async def sign_in(self, page, ctx):
        asked.append(page.url)
        return "the person has closed the sign-in window"
    monkeypatch.setattr(BrowserAgent, "_sign_in", sign_in)
    llm = Hands(("click", "Login"), ("done", "", {"report": "In."}))

    async def go():
        async with web(llm=llm) as h:
            h.approve = True
            done.clear()
            assert await h.run("web_task", goal="look around", url=address + "/welcome") == "In."
            assert asked == [address + "/welcome"] and not done  # the button itself only opens a menu on some sites
    run(go())


def test_buttons_in_other_languages_are_asked_about_too(web, site, monkeypatch):
    address, done = site
    monkeypatch.setattr("jarvis.agents.browser._meanings", {})
    words = {"\u0906\u0917\u0947": "Next", "\u092d\u0947\u091c\u0947\u0902": "Send", "\u0938\u0902\u0926\u0947\u0936": "Message"}

    class Bilingual(Hands):
        async def chat(self, messages, **kw):
            if "Translate this label" in messages[0]["content"]:
                label = messages[1]["content"]
                if label not in words:
                    raise LLMError("no language model answered")
                return Reply(content=words[label])
            return await super().chat(messages, **kw)
    llm = Bilingual(("click", "\u0906\u0917\u0947"), ("click", "\u092d\u0947\u091c\u0947\u0902"), ("click", "Pagar ahora"), ("done", "", {"report": "ok"}))

    async def go():
        async with web(llm=llm) as h:
            h.app.cfg["web"]["sites"].append(site_of(address))
            done.clear()
            await h.run("web_task", goal="go on", url=address + "/hindi")
            asked = [e["question"] for e in h.seen("confirm")]
            assert done == ["next"] and len(asked) == 2 and "(Send)" in asked[0] and "can't tell" in asked[1]  # what nobody could translate is asked too
    run(go())


def test_what_counts_in_hindi_and_telugu_needs_no_model():
    class Silent:
        async def chat(self, *a, **kw):
            raise LLMError("no language model answered")
    say = lambda label: run(in_english(Silent(), label))
    for label in ("भेजें", "अभी भुगतान करें", "खरीदें", "हटाएं", "सबमिट करें", "पुष्टि करें", "पोस्ट करें", "పంపండి", "పంపు", "ఇప్పుడే చెల్లించండి", "కొనండి", "కొనుగోలు చేయండి", "తొలగించు", "తీసివేయండి", "సమర్పించండి", "ఆర్డర్ చేయండి"):
        assert COUNTS.search(say(label)), label
    assert COOKIES.search(say("सभी कुकीज़ स्वीकार करें")) and SECRET.search(say("పాస్‌వర్డ్")) and SECRET.search(say("पासवर्ड"))
    assert say("Send") == "Send" and say("→ 12") == "→ 12"


def test_a_page_is_boiled_down_to_what_can_be_read_or_used():
    page = ["- generic [ref=e1]:", "  - link \"Lesson 1\" [ref=e2] [cursor=pointer]:", "    - /url: https://x.org/1", "  - generic [ref=e3] [cursor=pointer]: Open me",
            "  - paragraph [ref=e4]: Some text", "  - textbox \"Name\" [ref=e5]", "  - img [ref=e6]"]
    assert [s for line in page if (s := BrowserAgent._short(line))] == ["- link \"Lesson 1\" [ref=e2]:", "- generic [ref=e3]: Open me", "- paragraph: Some text", "- textbox \"Name\" [ref=e5]"]


def test_which_buttons_need_a_yes():
    for text in ("Pay now", "Start free trial", "Send message", "Delete my account", "Place order", "Submit", "Subscribe"):
        assert COUNTS.search(text), text
    for text in ("Next lesson", "Mark as complete", "Order history", "Post-lecture quiz", "Apply filters", "12 comments", "Enroll for free", "Resume"):
        assert not COUNTS.search(text), text
    assert SECRET.search("Card number") and SECRET.search("UPI ID") and not SECRET.search("Occupied rooms")
    assert site_of("https://www.udemy.com/x") == site_of("https://udemy.com") == "udemy.com"
    assert site_of("https://learning.edx.org") == "edx.org" and site_of("https://a.shop.co.uk") == "shop.co.uk"
    assert set(CHROMES) == {"chrome", "msedge"}


def test_a_job_goes_on_after_a_restart(web, site):
    address, done = site
    llm = Hands(("click", "Accept all"), ("click", "Lesson 1"), ("sleep",))

    async def go():
        async with web(llm=llm) as h:
            h.approve = True
            job = asyncio.create_task(h.run("web_task", goal="Complete the Python course", url=address))
            while len(llm.seen) < 3:
                await asyncio.sleep(0.05)
                assert not job.done()
        await asyncio.gather(job, return_exceptions=True)  # JARVIS was closed in the middle
        done.clear()
        llm.steps = [("click", "Mark as read"), ("done", "", {"report": "Finished."})]
        async with web(llm=llm) as h:
            h.app.browser.unfinished()
            assert "Complete the Python course" in h.seen("alert")[-1]["message"] and h.app.orchestrator.offer[0].startswith("Carry on")
            assert await h.run("web_task", goal="carry on") == "Finished." and done == ["lesson"]
            assert "Accept all" in llm.seen[-1] or "clicked" in llm.seen[-1]  # it remembers the first part
            h.events.clear()
            h.app.browser.unfinished()
            assert not h.seen("alert")
    run(go())
