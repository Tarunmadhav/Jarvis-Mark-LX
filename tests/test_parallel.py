"""Several requests at once: none of them may block, silence, repeat or approve another."""
import asyncio

import pytest
from conftest import run
from test_agents import call
from test_voice import LOUD, QUIET, WAKE, feed, ready, until

from jarvis.agents.files import program_part
from jarvis.agents.orchestrator import fast_intent, fast_parts
from jarvis.bus import ActionError, Denied
from jarvis.guard import PROGRAM
from jarvis.llm import Reply


class Desk:
    """A model that answers by request, so requests can overlap. A script item is a Reply, or a wait in seconds."""

    def __init__(self, **scripts):
        self.scripts, self.seen = {k.replace("_", " "): list(v) for k, v in scripts.items()}, []

    async def chat(self, messages, **kw):
        asked = [m["content"] for m in messages if m["role"] == "user"][-1]
        self.seen.append((asked, messages[0]["content"], {t["function"]["name"] for t in kw.get("tools") or []}))
        script = next(v for k, v in self.scripts.items() if k in asked)
        while isinstance(script[0], (int, float)):
            await asyncio.sleep(script.pop(0))
        reply = script.pop(0)
        if kw.get("on_token") and reply.content:
            kw["on_token"](reply.content)
        return reply

    def chain(self, task):
        return []

    def usage_totals(self):
        return []

    async def close(self):
        pass


def shell(text):
    return Reply(tool_calls=[call("powershell_run", command=f"echo {text}")])


def test_a_new_request_is_done_while_an_old_one_waits_for_a_yes(make, tmp_path):
    llm = Desk(old_job=[shell("one"), Reply(content="Old job finished.")],
               new_job=[Reply(tool_calls=[call("file_create", path=str(tmp_path / "new.txt"))]), Reply(content="New job finished.")])

    async def go():
        async with make(llm=llm) as h:
            h.approve = None
            h.app.cfg["permissions"]["confirm_timeout"] = 10
            old = h.app.submit("the old job")
            await until(lambda: h.app.guard.pending)
            assert await h.app.submit("the new job") == "New job finished."
            assert (tmp_path / "new.txt").exists() and h.app.guard.pending and not old.done()
            note = next(system for asked, system, _ in llm.seen if "new job" in asked)
            assert '"the old job"' in note  # it knows what is already in hand, so it does not do that again
            assert h.seen("tasks")[-1]["tasks"][0]["text"] == "the old job"
            h.app.submit("yes")
            assert await old == "Old job finished."
            await until(lambda: h.seen("tasks")[-1]["tasks"] == [])
    run(go())


def test_mouse_and_keyboard_wait_while_a_question_is_open(make):
    """Otherwise JARVIS could click "Yes" on its own question."""
    async def go():
        async with make() as h:
            typed = []
            spec, _ = h.app.system.actions["input_type"]
            assert spec.hands and h.app.system.actions["ui_click"][0].hands and h.app.system.actions["powershell_run"][0].hands
            h.app.system.actions["input_type"] = (spec, lambda **kw: typed.append(kw) or "Typed.")
            h.approve = None
            asking = asyncio.create_task(h.run("powershell_run", command="echo one"))
            await until(lambda: h.app.guard.pending)
            typing = asyncio.create_task(h.run("input_type", window="some notes", text="hello"))
            await asyncio.sleep(0.2)
            assert not typed
            h.app.guard.answer(next(iter(h.app.guard.pending)), False)
            with pytest.raises(Denied):
                await asking
            assert await typing == "Typed."
    run(go())


def test_what_was_allowed_is_checked_again_after_waiting(make, tmp_path):
    """A new file needs no yes; if another task has made that file meanwhile, it must not be overwritten silently."""
    async def go():
        async with make() as h:
            target = tmp_path / "a.txt"
            await h.app.system.changing.acquire()
            job = asyncio.create_task(h.run("file_create", path=str(target), content="new"))
            await until(lambda: h.app.system.changing._waiters)
            target.write_text("precious")
            h.app.system.changing.release()
            with pytest.raises(ActionError, match="changed"):
                await job
            assert target.read_text() == "precious"
    run(go())


@pytest.mark.parametrize("word, other_survives", [("Jarvis, stop.", False), ("cancel", True)])
def test_stop_at_a_question_ends_the_task_and_not_only_the_question(make, word, other_survives):
    """Seen for real: nineteen questions in a row, and "stop" only answered one of them."""
    llm = Desk(clean_up=[shell("one"), shell("two"), shell("three")], look_around=[1.5, Reply(content="Looked.")])

    async def go():
        async with make(llm=llm) as h:
            h.approve = None
            h.app.cfg["permissions"]["confirm_timeout"] = 10
            other, asking = h.app.submit("look around"), h.app.submit("clean up")
            await until(lambda: h.app.guard.pending)
            await h.app.submit(word)
            await until(asking.done)
            await until(lambda: not h.app.guard.pending)
            assert asking.cancelled() and len(h.seen("confirm")) == 1
            if other_survives:
                assert await other == "Looked."
            else:
                await until(other.done)
                assert other.cancelled()
    run(go())


def test_a_stopped_task_does_nothing_more(make, tmp_path):
    llm = Desk(write_it=[Reply(tool_calls=[call("file_create", path=str(tmp_path / "late.txt"))])])

    async def go():
        async with make(llm=llm) as h:
            await h.app.system.changing.acquire()
            job = h.app.submit("write it")
            await until(lambda: h.app.system.changing._waiters)
            await h.app.submit("stop")
            h.app.system.changing.release()
            await until(job.done)
            await asyncio.sleep(0.2)
            assert not (tmp_path / "late.txt").exists()
    run(go())


def test_tasks_can_be_listed_and_stopped_by_name(make):
    llm = Desk(biggest_files=[30], best_laptop=[30])

    async def go():
        async with make(llm=llm) as h:
            files, laptop = h.app.submit("find my biggest files please and sort them"), h.app.submit("research the best laptop")
            await until(lambda: len(llm.seen) == 2)
            said = await h.app.submit("what are you working on?")
            assert "biggest files" in said and "best laptop" in said and "working on" not in said.lower()
            assert "laptop" in await h.app.submit("cancel the laptop task")
            await until(laptop.done)
            assert laptop.cancelled() and not files.done()
            assert "biggest files" in await h.app.submit("stop the holiday task")  # no such task: says what there is
            assert not files.done()
            h.app.orchestrator.stop_turns()
            await until(files.done)
    run(go())


def test_several_commands_in_one_sentence_all_happen(make, monkeypatch):
    async def go():
        async with make() as h:
            asked = []

            async def request(name, args, ctx=None):
                asked.append((name, args))
                if name == "volume_set":
                    raise ActionError("no sound device")
                return f"{name} done."
            monkeypatch.setattr(h.app.bus, "request", request)
            reply = await h.app.orchestrator.handle("Jarvis, open notepad, mute and then lock the screen please")
            assert asked == [("app_launch", {"name": "notepad"}), ("volume_set", {"mute": True}), ("lock_screen", {})]
            assert "app_launch done." in reply and "lock_screen done." in reply and "sound" in reply.lower()
            asked.clear()
            await h.app.orchestrator.handle("play salt and pepper")
            assert asked == [("play", {"query": "salt and pepper"})]
    run(go())


def test_the_tools_offered_fit_the_new_request_and_not_the_old_one(make):
    async def go():
        async with make(llm=Desk(files=[Reply(content="Right.")], volume=[Reply(content="Right.")])) as h:
            await asyncio.to_thread(h.app.memory.load)
            llm = h.app.llm
            await h.app.orchestrator.handle("find the biggest files filling a drive")
            await h.app.orchestrator.handle("volume percent of the speakers")
            fresh = set(h.app.orchestrator.pick_tools("volume percent of the speakers", 14))
            assert fresh <= llm.seen[-1][2]
    run(go())


def test_many_files_are_one_question(make, tmp_path):
    files = [tmp_path / f"old{i}.log" for i in range(4)]
    for f in files:
        f.write_text("x")

    async def go():
        async with make() as h:
            h.approve = True
            said = await h.run("file_delete", path=[str(f) for f in files] + [str(tmp_path / "missing.log")])
            assert [e["question"] for e in h.seen("confirm")] == [f"Delete 5 files or folders: old0.log in {tmp_path.name} and 4 more"]
            assert not any(f.exists() for f in files) and "4" in said and "missing.log" in said
            with pytest.raises(ActionError, match="20"):
                await h.run("file_delete", path=[f"x{i}" for i in range(21)])
    run(go())


def test_the_same_question_is_not_asked_again_after_a_no(make):
    """Seen with the real model: told no, it simply asked once more, with the files in another order."""
    def delete(*names):
        return Reply(tool_calls=[call("file_delete", path=list(names))])

    async def go():
        async with make(llm=Desk(tidy=[delete("a.log", "b.log"), delete("b.log", "a.log"), Reply(content="Left them.")])) as h:
            assert await h.app.orchestrator.handle("tidy up") == "All right, I've left it alone."
            assert len(h.seen("confirm")) == 1
    run(go())


def test_parts_of_programs_are_not_called_waste(make, tmp_path):
    """Seen for real: asked for waste, JARVIS offered the insides of installed programs, and a Linux disk."""
    home = r"C:\Users\someone"
    for path in (r"\AppData\Roaming\npm\node_modules\opencode-ai\bin\opencode.exe", r"\AppData\Local\wsl\{15e321f8}\ext4.vhdx",
                 r"\AppData\Roaming\OnVUE\lib\jxbrowser.jar", r"\code\app\.git\objects\pack\pack-60.pack"):
        assert program_part(home + path), path
    for path in (r"\Downloads\setup.exe", r"\Videos\holiday.mp4", r"\AppData\Local\Temp\big.tmp"):
        assert not program_part(home + path), path

    async def go():
        async with make() as h:
            part = tmp_path / "node_modules" / "thing" / "big.bin"
            part.parent.mkdir(parents=True)
            part.write_bytes(b"x" * 4096)
            assert "leave it alone" in await h.run("files_big", folder=str(tmp_path))
            with pytest.raises(Denied):
                await h.run("file_delete", path=str(part))
            assert h.seen("confirm")[-1]["reason"] == PROGRAM
    run(go())


# -- the same, by voice --------------------------------------------------------------------------------
def test_a_new_spoken_request_is_not_thrown_away_during_a_question(make):
    async def go():
        async with make(llm=Desk(clean_up=[shell("one"), Reply(content="All clean.")])) as h:
            voice = ready(h, "people chatting in the room", "Jarvis, trigger an info alert.", "Yes.")
            voice.judge = lambda text: asyncio.sleep(0, False)
            h.approve = None
            h.app.cfg["permissions"]["confirm_timeout"] = 20
            job = h.app.submit("clean up", "voice")
            await until(lambda: voice.speaker.buffered() > 0 and h.app.guard.pending)
            feed(voice, *[QUIET] * 6, *[LOUD] * 4, *[QUIET] * 14)
            await until(lambda: h.seen("unsure") and voice.speaker.buffered() > 0)  # it stays on screen, and the question is asked again
            assert len(h.seen("user")) == 1 and "Was that for me?" not in voice.mouth.said  # a yes to that would approve the command
            feed(voice, WAKE, *[LOUD] * 5, *[QUIET] * 5)
            await until(lambda: any(a["level"] == "info" for a in h.seen("alert")))
            assert h.app.guard.pending
            voice.speaker.clear()
            await until(lambda: sum("Yes or no?" in t for t in voice.mouth.said) == 3 or voice.speaker.clear())  # asked again afterwards
            await until(lambda: voice.speaker.buffered() > 0)
            feed(voice, *[QUIET] * 6, *[LOUD] * 4, *[QUIET] * 5)
            assert await job == "All clean."
    run(go())


def test_a_yes_counts_only_for_the_question_it_was_said_to(make):
    async def go():
        async with make() as h:
            voice = ready(h, "Yes.")
            h.approve = None
            h.app.cfg["permissions"]["confirm_timeout"] = 5
            first = asyncio.create_task(h.run("powershell_run", command="echo one"))
            await until(lambda: h.app.guard.pending and voice.speaker.buffered() > 0)
            second = asyncio.create_task(h.run("powershell_run", command="echo two"))
            one = next(iter(h.app.guard.pending))
            feed(voice, WAKE, *[LOUD] * 2)  # they start answering the first question...
            h.app.guard.answer(one, False)  # ...which is settled on screen, and the second one comes up
            await until(lambda: h.app.guard.pending and one not in h.app.guard.pending)
            await asyncio.sleep(0.05)
            feed(voice, *[LOUD] * 3, *[QUIET] * 5)
            await asyncio.sleep(0.1)
            assert h.app.guard.pending and not second.done()
            h.app.guard.answer(next(iter(h.app.guard.pending)), False)
            for job in (first, second):
                with pytest.raises(Denied):
                    await job
    run(go())


def test_two_answers_are_spoken_one_after_the_other(make):
    async def go():
        async with make() as h:
            voice, bus = ready(h), h.app.bus
            for turn, text in (("a", "tell me about ships"), ("b", "tell me about trains")):
                bus.publish("user", {"turn": turn, "text": text, "source": "voice"})
            bus.publish("token", {"turn": "b", "step": 1, "text": "Trains run on rails. "})
            bus.publish("token", {"turn": "a", "step": 1, "text": "Ships float. They are "})
            bus.publish("token", {"turn": "b", "step": 1, "text": "Some are fast. "})
            bus.publish("reply", {"turn": "b", "step": 1, "text": "Trains run on rails. Some are fast."})
            bus.publish("token", {"turn": "a", "step": 1, "text": "large. "})
            bus.publish("reply", {"turn": "a", "step": 1, "text": "Ships float. They are large."})
            await until(lambda: len(voice.mouth.said) == 3 or voice.speaker.clear())
            assert voice.mouth.said[:2] == ["Trains run on rails.", "Some are fast."]
            assert "tell me about ships" in voice.mouth.said[2] and voice.mouth.said[2].endswith("Ships float. They are large.")
    run(go())


def test_typing_something_new_does_not_make_it_repeat_itself(make):
    async def go():
        async with make() as h:
            voice, bus = ready(h), h.app.bus
            bus.publish("user", {"turn": "a", "text": "tell me about ships", "source": "voice"})
            bus.publish("token", {"turn": "a", "step": 1, "text": "Ships float. They "})
            bus.publish("user", {"turn": "b", "text": "tell me about trains", "source": "text"})
            bus.publish("token", {"turn": "a", "step": 1, "text": "are large. "})
            bus.publish("reply", {"turn": "a", "step": 1, "text": "Ships float. They are large."})
            bus.publish("reply", {"turn": "b", "step": 1, "text": "Trains roll."})
            await until(lambda: len(voice.mouth.said) == 3 or voice.speaker.clear())
            assert voice.mouth.said == ["Ships float.", "They are large.", "Trains roll."]
    run(go())


def test_a_routine_is_not_introduced_as_a_request(make):
    async def go():
        async with make() as h:
            voice, bus = ready(h), h.app.bus
            for turn, text, source in (("a", "tell me about ships", "voice"), ("r", "what's the time", "routine")):
                bus.publish("user", {"turn": turn, "text": text, "source": source})
                bus.publish("reply", {"turn": turn, "text": f"Answer {turn}.", "asked": text, "source": source})
            await until(lambda: len(voice.mouth.said) == 2 or voice.speaker.clear())
            assert voice.mouth.said == ["Answer a.", "Answer r."]
    run(go())


def test_a_task_that_was_talked_over_still_reports_its_result(make):
    async def go():
        async with make() as h:
            voice, bus = ready(h), h.app.bus
            bus.publish("user", {"turn": "a", "text": "find big files", "source": "voice"})
            bus.publish("token", {"turn": "a", "step": 1, "text": "Let me see what is there. "})
            await until(lambda: voice.speaker.buffered() > 0)
            voice.silence()  # they talk over it and ask for something else
            bus.publish("user", {"turn": "b", "text": "open notepad", "source": "voice"})
            bus.publish("reply", {"turn": "b", "text": "Notepad's open."})
            bus.publish("token", {"turn": "a", "step": 2, "text": "Your films take the most. "})
            bus.publish("reply", {"turn": "a", "step": 2, "text": "Your films take the most."})
            await until(lambda: any("films" in t for t in voice.mouth.said) or voice.speaker.clear())
    run(go())


def test_an_answer_waits_until_the_person_has_finished_talking(make):
    async def go():
        async with make() as h:
            voice, bus = ready(h, "Jarvis, trigger an info alert."), h.app.bus
            bus.publish("user", {"turn": "a", "text": "find big files", "source": "voice"})
            feed(voice, WAKE, *[LOUD] * 3)
            bus.publish("reply", {"turn": "a", "text": "Your films take the most."})
            await asyncio.sleep(0.15)
            assert not voice.mouth.said  # not over their words
            feed(voice, *[LOUD] * 2, *[QUIET] * 5)
            await until(lambda: any("films" in t for t in voice.mouth.said) or voice.speaker.clear())
    run(go())


def test_a_shortcut_that_misses_is_tried_another_way(make, monkeypatch):
    """"Open YouTube from Chrome" was looked up as the name of an app, and that was the end of it."""
    llm = Desk(unicorn=[Reply(tool_calls=[call("open_website", url="unicorn.com")]), Reply(content="It's open in your browser.")])

    async def go():
        async with make(llm=llm) as h:
            asked = []

            async def request(name, args, ctx=None):
                asked.append(name)
                if name == "app_launch":
                    raise ActionError("I couldn't find an app called unicorn")
                return "opened"
            monkeypatch.setattr(h.app.bus, "request", request)
            assert await h.app.orchestrator.handle("open unicorn") == "It's open in your browser."
            assert asked == ["app_launch", "open_website"]
    run(go())


def test_every_part_of_a_request_is_done(make, monkeypatch):
    """The model did one of two things and called it a day; it is sent back once, and the first part happens at once."""
    llm = Desk(biggest_files=[Reply(content="Your C drive is open."), Reply(tool_calls=[call("files_big", folder="C:")]), Reply(content="The page file is the biggest.")],
               tidy=[Reply(tool_calls=[call("file_list", path="Desktop")]), Reply(content="Here it is."), Reply(content="All done.")])

    async def go():
        async with make(llm=llm) as h:
            asked = []

            async def request(name, args, ctx=None):
                asked.append(name)
                return "ok"
            monkeypatch.setattr(h.app.bus, "request", request)
            said = await h.app.orchestrator.handle("parallelly opened my C drive and look for the biggest files it has")
            assert asked == ["file_open", "files_big"] and said == "Your C drive is open. The page file is the biggest."
            assert await h.app.orchestrator.handle("check the tidy list and show it to me") == "Here it is."  # one tool did both: not said twice
            assert not llm.scripts["tidy"]
    run(go())


def test_words_that_may_not_have_been_for_us_are_kept_for_a_yes(make):
    llm = Desk(weather=[Reply(content="Sunny.")])

    async def go():
        async with make(llm=llm) as h:
            h.app.bus.publish("unsure", {"text": "and how is the weather over there"}, "voice")
            assert await h.app.orchestrator.handle("yes", "voice") == "Sunny."
            h.app.bus.publish("unsure", {"text": "and how is the weather over there"}, "voice")
            assert await h.app.orchestrator.handle("no", "voice") == "" and h.app.orchestrator.offer[0] == ""
            assert not h.app.db.query("SELECT 1 FROM messages WHERE action='unsure'")  # talk in the room is not written down
    run(go())


def test_switching_the_model_by_voice(make):
    for said, name in {"switch to Gemini": "Gemini", "Jarvis, change to the local model": "local", "use GPT OSS 120B on Groq": "GPT OSS 120B on Groq", "switch your brain to nvidia": "nvidia",
                       "go back to automatic": "automatic", "use Grok from now on": "Grok"}.items():
        assert fast_intent(said) == ("model_use", {"name": name}), said
    for said in ("switch to Friday", "switch to the browser window", "use the calculator", "open Gemini"):
        assert (fast_intent(said) or ("",))[0] != "model_use", said
    assert fast_intent("which model are you using right now?")[0] == "model_status"
    assert fast_intent("open YouTube from Chrome") == ("open_website", {"url": "YouTube", "browser": "Chrome"})
    assert fast_intent("open my C drive") == ("file_open", {"path": "C drive"})
    assert fast_parts("parallelly opened my C drive and see what is eating my storage. That is") == []
    assert fast_parts("parallelly opened my C drive and see what is eating my storage") == [("file_open", {"path": "C drive"}), ("files_big", {"folder": "C:"})]
    assert fast_intent("map my system completely as your memory") == ("pc_map", {})

    async def go():
        async with make() as h:  # no service has a key here
            assert "isn't set up yet" in await h.app.orchestrator.handle("switch to Gemini")
            assert "no AI model" in await h.app.orchestrator.handle("which model are you using?")
    run(go())


def test_a_promise_is_kept_and_a_retry_that_worked_is_not_apologised_for(make, monkeypatch):
    llm = Desk(bluetooth=[Reply(tool_calls=[call("radio_status")]), Reply(content="Bluetooth is on. I'll check your wifi speed.")],
               something_more=[Reply(tool_calls=[call("pc_look", command="Get-Wifi")]), Reply(tool_calls=[call("pc_look", command="Get-NetAdapter")]), Reply(content="Your wifi runs at 400.")])

    async def go():
        async with make(llm=llm) as h:
            async def request(name, args, ctx=None):
                if args.get("command") == "Get-Wifi":
                    raise ActionError("that isn't a plain look-up")
                return "ok"
            monkeypatch.setattr(h.app.bus, "request", request)
            assert await h.app.orchestrator.handle("is bluetooth on") == "Bluetooth is on. I'll check your wifi speed. Your wifi runs at 400."
    run(go())


def test_the_parts_of_a_request():
    from jarvis.agents.orchestrator import to_do
    assert len(to_do("is Bluetooth on right now, and how fast is my wifi connection?")) == 2
    assert to_do("what is the difference between cats and dogs") == ["what is the difference between cats"]
    assert to_do("thanks, that was great") == []


def test_a_failed_look_up_that_was_worked_around_is_not_mentioned_but_a_failed_change_is(make, monkeypatch):
    def script(tool, **args):
        return [Reply(tool_calls=[call(tool, **args)]), Reply(tool_calls=[call("system_status")]), Reply(content="It is fine.")]
    llm = Desk(look_up=script("pc_look", command="x"), change=script("file_create", path="Desktop\\\\a.txt"), up_yet=[Reply(content="It is fine.")])  # the last one answers "don't give up yet"

    async def go():
        async with make(llm=llm) as h:
            async def request(name, args, ctx=None):
                if name != "system_status":
                    raise ActionError("it did not work")
                return "ok"
            monkeypatch.setattr(h.app.bus, "request", request)
            assert await h.app.orchestrator.handle("the look up") == "It is fine."
            assert "couldn't create a new text file" in await h.app.orchestrator.handle("the change")
    run(go())


def test_a_made_up_tool_name_does_not_end_the_job(make, tmp_path):
    inside = str(tmp_path / "Trip" / "list.txt")
    llm = Desk(packing=[Reply(tool_calls=[call("file_create", path=str(tmp_path / "Trip") + "\\"), call("file_make", path=inside, content="socks")]),
                        Reply(content="The folder and the list are there.")],
               does_not_exist=[Reply(tool_calls=[call("file_create", path=inside, content="socks")]), Reply(content="Trip is ready, with your list in it.")],
               stubborn=[Reply(tool_calls=[call("system_status"), call("file_make", path=inside)]), Reply(content="All done.")])

    async def go():
        async with make(llm=llm) as h:
            assert await h.app.orchestrator.handle("make a Trip folder with a packing list") == "Trip is ready, with your list in it."
            assert open(inside).read() == "socks"
            assert "file_create" in llm.seen[1][2]
            llm.scripts["does not exist"] = [Reply(content="All done.")]
            assert "couldn't finish one part" in await h.app.orchestrator.handle("the stubborn one")
    run(go())


def test_a_request_over_a_question_counts_even_when_the_name_was_drowned_out(make):
    async def go():
        async with make(llm=Desk(clean_up=[shell("one"), Reply(content="All clean.")], time=[Reply(content="Half past nine.")])) as h:
            voice, judged = ready(h, "What's the time over there?"), []
            voice.judge = lambda text: asyncio.sleep(0, judged.append(text) or True)
            h.approve = None
            h.app.cfg["permissions"]["confirm_timeout"] = 20
            h.app.submit("clean up", "voice")
            await until(lambda: voice.speaker.buffered() > 0 and h.app.guard.pending)
            feed(voice, *[QUIET] * 6, *[LOUD] * 5, *[QUIET] * 5)
            await until(lambda: any(r["text"] == "Half past nine." for r in h.seen("reply")))
            assert judged == ["What's the time over there?"] and h.app.guard.pending  # nothing was approved by it
    run(go())
