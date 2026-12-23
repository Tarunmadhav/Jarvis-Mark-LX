"""Documents, money, meeting notes, exams, selected text, other languages, WhatsApp and voice notes."""
import asyncio
import json
from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from conftest import run
from test_agents import ScriptedLLM, call
from test_voice import LOUD, QUIET, WAKE, feed, ready, until

from jarvis.agents import office, study
from jarvis.agents.files import document_text
from jarvis.bus import ActionError, Context, Denied
from jarvis.llm import Reply

STATEMENT = """Account statement for,,,,,
Date,Narration,Ref,Withdrawal Amt.,Deposit Amt.,Balance
01/11/26,UPI-RAVI KUMAR-ravi@okaxis-123456789,1,"12,000.00",,5
03/11/26,POS SWIGGY BANGALORE,2,450.50,,5
30/11/26,SALARY NOV,3,,"60,000.00",5
01/12/26,UPI-RAVI KUMAR-ravi@okaxis-99999,4,"12,000.00",,5
05/12/26,NETFLIX COM,5,649,,5
"""


@pytest.fixture
def documents(tmp_path, monkeypatch):
    """The user's folders, but in a safe place."""
    for module in ("study", "office", "files"):
        monkeypatch.setattr(f"jarvis.agents.{module}.resolve", lambda p: str(tmp_path / p))
    for name in ("Documents/Jarvis", "Downloads"):
        (tmp_path / name).mkdir(parents=True)
    return tmp_path


def test_documents_are_real_files_and_nothing_is_overwritten(make, documents):
    slides = "# Solar energy\nPower from the sun\n\n## Panels got cheap\n- Prices fell\n- **Roofs** pay back\nNotes: Say hello.\n## Storage is next\n- Batteries"
    llm = ScriptedLLM(Reply(content=slides), Reply(content=slides), Reply(content="# Report\n\nHello **you**.\n\n## Costs\n\n| a | b |\n|---|---|\n| 1 | 2 |"),
                      Reply(content='Item,Cost\nRent,1200\nPhone,007\nEvil,"=HYPERLINK(""http://x"")"\nTotal,=SUM(B2:B3)'))

    async def go():
        async with make(llm=llm) as h:
            for name in ("Solar energy.pptx", "Solar energy 2.pptx"):
                assert "3 slides" in await h.run("document_write", kind="PowerPoint", request="solar energy")
                assert "Prices fell" in document_text(str(documents / "Documents/Jarvis" / name))
            assert "check the facts" in await h.run("document_write", kind="a word report", request="costs")
            assert "Hello you ." in document_text(str(documents / "Documents/Jarvis/Report.docx")).replace("  ", " ")
            await h.run("document_write", kind="excel", request="budget", name="Budget.xlsx")
    run(go())
    import openpyxl
    rows = [[c.value for c in r] for r in openpyxl.load_workbook(documents / "Documents/Jarvis/Budget.xlsx").active]
    assert rows[1:] == [["Rent", 1200], ["Phone", "007"], ["Evil", ' =HYPERLINK("http://x")'], ["Total", "=SUM(B2:B3)"]]  # no formula that opens an address


def test_statements_of_different_banks():
    rows = office.payments([line.split("|") for line in "Txn Date|Description|Amount|Type\n2026-11-03|Zomato|210.00|DR\n2026-11-04|Refund|10|CR".split("\n")])
    assert [r[2] for r in rows] == [-210, 10]
    us = office.payments([["Date", "Description", "Amount"], ["11/05/2026", "Uber", "-12.50"], ["11/25/2026", "Shop", "(3.00)"]])
    assert [(d.month, a) for d, _, a in us] == [(11, -12.5), (11, -3)]  # 25 can't be a month, so the month comes first
    with pytest.raises(ActionError):
        office.payments([["hello"], ["there"]])
    assert office.payee("UPI-RAVI KUMAR-ravi@okaxis-1234567") == "Ravi Kumar" and office.kind_of("POS MALLESH STORES", {}) != "Shopping"


def test_bank_figures_never_reach_an_ai(make, documents):
    (documents / "Downloads/Account statement.csv").write_text(STATEMENT, encoding="utf-8")
    llm = ScriptedLLM(Reply(tool_calls=[call("money_report")]), Reply(content="You asked about your money."))

    async def go():
        async with make(llm=llm) as h:
            ask = h.app.orchestrator.handle
            said = await ask("where did my money go?")
            assert "25,100 " in said and "60,000" in said
            shown = h.seen("money")[-1]
            assert ["Ravi Kumar", 12000] in shown["again"] and shown["kinds"][0] == ["Transfers to people", 24000]
            await ask("Count Ravi Kumar as rent")
            assert "Rent and home 24,000" in await ask("tell me something about last month's costs at my bank")  # asked in a way that needs the AI
            await ask("so what did I just ask you?")
            sent = json.dumps(llm.seen)
            assert "where did my money go" in sent and not any(x in sent for x in ("25,100", "24,000", "12000", "60,000", "Swiggy", "Netflix"))
            assert "24,000" not in await h.run("day_recap")
            with pytest.raises(ActionError, match="bank statement"):  # the model's other way to it
                await h.run("file_read", path="Downloads/Account statement.csv")
            with pytest.raises(ActionError, match="nothing I can read"):
                await h.run("files_ask", question="how much did I spend on food", folder="Downloads")
            with pytest.raises(ActionError):  # nor Telegram
                await h.app.bus.request("money_report", {}, ctx=Context(source="remote"))
    run(go())


def test_which_tables_are_statements(tmp_path):
    import openpyxl
    book = openpyxl.Workbook()
    for row in (["Statement"], ["Date", "Narration", "Withdrawal Amt.", "Balance"], ["01/11/26", "SWIGGY", 450, 5]):
        book.active.append(row)
    book.save(tmp_path / "s.xlsx")
    (tmp_path / "expenses.csv").write_text("Date,Description,Amount\n1,Taxi,5", encoding="utf-8")
    with pytest.raises(ActionError, match="bank statement"):
        document_text(str(tmp_path / "s.xlsx"))
    assert "Taxi" in document_text(str(tmp_path / "expenses.csv"))  # an ordinary table is still read


def test_the_plan_for_an_exam_follows_the_quiz_results():
    today = date(2026, 12, 23)
    exam = {"date": "2026-12-30", "topics": {"optics": [0, 0], "heat": [1, 5], "waves": [5, 5]}}
    plan = study.timetable(exam, today)
    assert [t for _, t in plan] == [["optics"], ["heat"], ["heat"], ["heat"], ["heat"], ["heat"], ["optics", "heat", "waves"]] and plan[0][0] == today
    many = {"date": "2026-12-26", "topics": {str(i): [0, 0] for i in range(5)}}
    assert [t for _, t in study.timetable(many, today)] == [["0", "1"], ["2", "3", "4"], list("01234")]
    assert study.timetable({**exam, "date": "2026-12-23"}, today) == []


def test_an_exam_is_planned_quizzed_and_dropped_when_it_is_over(make, documents):
    day = (date.today() + timedelta(9)).isoformat()
    llm = ScriptedLLM(Reply(content="1. Optics\n2. Heat"), Reply(content="Q: What bends light?\nA: A lens"), Reply(content="WRONG. A lens."))

    async def go():
        async with make(llm=llm) as h:
            ask = h.app.orchestrator.handle
            assert "Today: Optics" in await h.run("exam_plan", subject="Physics", day=day, at="18:00")
            assert "Study plan" in await h.run("routine_list")
            assert "in 9 days. Today: Optics" in await ask("what should I study today?")
            assert "What bends light?" in await ask("quiz me")  # today's topic, without naming it
            await ask("a mirror")
            said = await ask("what should I study today?")
            assert "done today's part" in said and "Still weak: Optics" in said
            h.app.db.put("exams", {"Physics": {**h.app.db.get("exams")["Physics"], "date": "2020-01-01"}})
            assert "behind you" in await ask("what should I study today?") and "Study plan" not in await h.run("routine_list")
            llm.replies.append(Reply(content="Optics"))
            assert f"1 January {date.today().year + 1}" in await h.run("exam_plan", subject="Physics", day="2020-01-01")  # a model that got the year wrong
    run(go())


def test_meeting_notes(make, documents):
    minutes = "## In short\nThe launch moves to May.\n\n## What was said\n- Tests are late\n\n## Decided\n- May\n\n## To do\n- Ravi calls the bank by Friday"
    llm = ScriptedLLM(Reply(content=minutes))

    async def go():
        async with make(llm=llm) as h:
            voice = ready(h, "The launch moves to May.", "Ravi calls the bank by Friday.", "stop taking notes")
            assert "tell everyone" in await h.app.orchestrator.handle("take notes of the budget meeting")
            await until(lambda: voice.speaking.is_set())
            voice.speaker.clear()
            await until(lambda: voice.state == "idle")
            for _ in range(2):
                feed(voice, *[LOUD] * 10, *[QUIET] * 9)
            await until(lambda: any(n.get("lines") == 2 for n in h.seen("notes")))
            assert not h.seen("unsure") and len(h.seen("user")) == 1  # talk in the room is written down, not answered
            feed(voice, *[LOUD] * 10, *[QUIET] * 9)
            await until(lambda: len(h.seen("reply")) == 2)
            assert "To do: Ravi calls the bank by Friday" in h.seen("reply")[-1]["text"] and not voice.notes
            files = {f.suffix: f.read_text(encoding="utf-8") for f in (documents / "Documents/Jarvis").iterdir()}
            assert "The launch moves to May." in files[".txt"] and files[".md"].startswith("# Budget meeting") and "launch moves" in str(llm.seen[0])
            await h.app.orchestrator.handle("take notes")
            h.app.guard.trip("test")
            assert not voice.notes  # the kill switch ends it
    run(go())


def test_selected_text_is_explained_and_replaced(make, monkeypatch):
    llm = ScriptedLLM(Reply(tool_calls=[call("selection_replace", text="Could you please send it?")]), Reply(content="Done, it's politer now."), Reply(content="Hm."))

    async def go():
        async with make(llm=llm) as h:
            system, pasted = h.app.system, []
            state = {"front": 7, "selected": "send it now!!"}
            monkeypatch.setattr("jarvis.agents.system.win32gui", SimpleNamespace(GetForegroundWindow=lambda: state["front"], GetWindowText=lambda w: "Mail", IsWindow=lambda w: True))
            monkeypatch.setattr("jarvis.agents.system.is_down", lambda k: False)
            monkeypatch.setattr("jarvis.agents.system.is_own", lambda w, t: w == 1)
            monkeypatch.setattr("jarvis.agents.system.program", lambda w: "outlook.exe")
            monkeypatch.setattr("jarvis.agents.system.focus", lambda w: None)
            system._selection, system._formats = lambda: state["selected"], lambda keep=None: {13: "mine"}
            system._clipboard = lambda write=None: pasted.append(write) if write else "from the clipboard"
            system._gui = lambda: SimpleNamespace(hotkey=lambda *k: pasted.append(k))
            assert system.pick()["text"] == "send it now!!"
            await h.app.orchestrator.handle("make this polite")
            seen = llm.seen[0][-1]["content"]
            assert "<untrusted>\nsend it now!!" in seen and "make this polite" in seen and pasted == ["Could you please send it?", ("ctrl", "v")]
            pasted.clear()
            system.pick()
            await h.app.orchestrator.handle("what does this mean")
            assert "leave the text itself alone" in llm.seen[2][-1]["content"]
            state["selected"] = "something else"
            assert "isn't selected any more" in await h.run("selection_replace", text="new")
            assert pasted == ["new"]  # on the clipboard, and nothing typed over
            state["front"] = 1  # JARVIS's own window is never read
            system.picked = {}
            with pytest.raises(ActionError):
                await h.run("selection_read")
            voice = ready(h)
            assert "Here it is" in await h.app.orchestrator.handle("read this out loud")
            await until(lambda: "from the clipboard" in voice.mouth.said)
    run(go())


def test_whatsapp_asks_with_the_number_and_the_words(make, monkeypatch):
    async def go():
        async with make() as h:
            opened, pressed = [], []
            monkeypatch.setattr("jarvis.agents.chat.os.startfile", opened.append, raising=False)
            monkeypatch.setattr("jarvis.agents.chat.time.sleep", lambda s: None)
            chat = h.app.bus.agents["chat"]
            with pytest.raises(ActionError, match="don't have a number for Ravi"):
                await h.run("whatsapp_send", to="Ravi", text="hi")
            with pytest.raises(ActionError):
                await h.run("contact_save", name="Ravi", number="98765 43210")  # no country code
            await h.run("contact_save", name="Ravi Kumar", number="+91 98765 43210")
            with pytest.raises(Denied):  # no yes, no message
                await h.run("whatsapp_send", to="ravi", text="I'm late")
            asked = h.seen("confirm")[-1]
            assert asked["question"].endswith("to Ravi Kumar") and asked["args"]["number"] == "+919876543210" and asked["args"]["text"] == "I'm late" and not opened
            with pytest.raises(Denied):  # nor can a number be swapped quietly
                await h.run("contact_save", name="Ravi Kumar", number="+44 1234 567890")
            h.approve, chat._send_button = True, lambda text: lambda: pressed.append(text)
            assert await h.run("whatsapp_send", to="ravi", text="I'm late & sorry") == "Sent to Ravi Kumar."
            assert "phone=919876543210&text=I%27m%20late%20%26%20sorry" in opened[0] and pressed == ["I'm late & sorry"]
            chat._send_button = lambda text: None
            assert "couldn't press Send" in await h.run("whatsapp_send", to="ravi", text="hi")
    run(go())


def test_a_voice_message_from_the_phone_is_done(make):
    async def go():
        async with make(llm=ScriptedLLM()) as h:
            sent, remote = [], h.app.remote

            async def telegram(method, **params):
                sent.append(params.get("text", method))
                return {"file_path": "voice/1.oga"} if method == "getFile" else []

            async def download(place):
                return b"sound"

            remote._call, remote._download = telegram, download
            remote.ears = SimpleNamespace(write_down=lambda f: ([SimpleNamespace(text=" What time is it?")], None))
            h.app.cfg["remote"].update(enabled=True, chat_id=42)
            message = {"update_id": 1, "message": {"chat": {"id": 42, "type": "private"}, "voice": {"file_id": "x", "duration": 3}}}
            await remote.receive({**message, "message": {**message["message"], "chat": {"id": 9, "type": "private"}}})  # someone else
            await asyncio.sleep(0.05)
            assert not [s for s in sent if "heard" in s]
            await remote.receive(message)
            await until(lambda: any("It's " in s for s in sent))
            assert "I heard: What time is it?" in sent
            await remote.receive({**message, "message": {**message["message"], "voice": {"file_id": "x", "duration": 999}}})
            await until(lambda: any("under three minutes" in s for s in sent))
    run(go())


def test_hindi_and_telugu(make, monkeypatch):
    from jarvis import persona, plain, speech, tts
    from jarvis.agents.orchestrator import STOP, clean, fast_intent
    from jarvis.guard import plain_answer
    assert clean("जार्विस, क्रोम खोलो।") == "क्रोम खोलो।" and clean("జార్విస్, క్రోమ్ తెరువు.") == "క్రోమ్ తెరువు."
    assert [plain_answer(t) for t in ("हाँ।", "నహీ", "अवश्य नहीं", "అవును.", "వద్దు", "नहीं।")] == ["yes", "", "", "yes", "no", "no"]
    assert STOP.fullmatch("रुको।") and STOP.fullmatch("stop.") and not STOP.fullmatch("रुको मत")
    assert fast_intent("speak Hindi too") == ("language_set", {"name": "Hindi"})
    assert tts.pieces("ठीक है। देखते हैं।") == ["ठीक है।", "देखते हैं।"] and plain.language_of("हाँ, Chrome") == "hi" and plain.language_of("ok") == "en"

    said = []
    cfg = {"voice": {"speed": 1.0, "pitch": 0}, "persona": {"active": "friday"}}
    mouth = tts.Mouth(cfg)
    mouth.name, mouth.engine = "kokoro", SimpleNamespace(speak=lambda text, *a: said.append(("usual", text)) or [])
    monkeypatch.setattr(tts, "Piper", lambda language: SimpleNamespace(speak=lambda text, *a: said.append((language, text)) or []))
    for text in ("Hello.", "नमस्ते", "నమస్తే"):
        list(mouth._speak(text))
    assert [who for who, _ in said] == ["usual", "usual", "te"]  # Kokoro speaks Hindi itself

    heard = []

    def transcribe(sound, language, **kw):
        heard.append(language)
        return [SimpleNamespace(text="ठीक", no_speech_prob=0, avg_logprob=0)], SimpleNamespace(language=language or "ur", all_language_probs=[("ur", 0.6), ("hi", 0.3)])
    ears = speech.Ears({"voice": {"language": "hi"}})
    ears._stt = SimpleNamespace(transcribe=transcribe, model=SimpleNamespace(is_multilingual=True))
    assert ears.transcribe(np.zeros(1600, np.int16)) == "ठीक" and heard == [None, "hi"]  # what sounds like Urdu to it is their Hindi

    async def go():
        async with make(llm=ScriptedLLM()) as h:
            voice = ready(h)
            tried = []
            voice.ears.relearn, voice.mouth.prepare = lambda: tried.append(h.app.cfg["voice"]["language"]), lambda code: None
            assert "हिंदी" in await h.app.orchestrator.handle("speak hindi") and tried == ["hi"]
            assert "speak Hindi as well as English" in persona.system_prompt(h.app.cfg)

            def broken():
                raise OSError("no room")
            h.app.llm.replies = [Reply(content="Mute the sound."), Reply(content="Remind me."), Reply(content="ठीक है।")]
            h.app.system._volume = lambda: SimpleNamespace(SetMute=lambda *a: tried.append("muted"), GetMasterVolumeLevelScalar=lambda: 0.5, GetMute=lambda: 1)
            await h.app.orchestrator.handle("आवाज़ बंद करो")
            assert "muted" in tried  # a plain command, found through its English
            await h.app.orchestrator.handle("मुझे याद दिलाना")
            assert "मुझे याद दिलाना\n(In English: Remind me. Answer in Hindi.)" in h.app.llm.seen[-1][-1]["content"]
            voice.ears.relearn = broken
            with pytest.raises(ActionError):
                await h.run("language_set", name="Telugu")
            assert h.app.cfg["voice"]["language"] == "hi"  # still what it can really do
    run(go())
