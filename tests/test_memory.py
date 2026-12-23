from conftest import run

from jarvis.agents.memory import classify


def test_types():
    assert classify("I prefer dark mode") == "preference"
    assert classify("my sister is called Ana") == "person"
    assert classify("the bins go out every Tuesday") == "recurring"
    assert classify("I am working on a robot") == "project"
    assert classify("my car is blue") == "fact"


def test_remember_recall_forget(make):
    async def go():
        async with make() as h:
            said = await h.run("memory_remember", text="my favourite editor is Neovim")
            assert said == "Noted. Your favourite editor is Neovim."
            await h.run("memory_remember", text="my favourite editor is Neovim")  # no duplicate
            await h.run("memory_remember", text="the garage code is kept in the blue notebook")
            assert len(h.app.db.query("SELECT id FROM memories WHERE type != 'action'")) == 2
            found = await h.run("memory_recall", query="editor")
            assert "Neovim" in found and "garage" not in found
            assert "from " in found and "saved " in found  # every memory shows where it came from and when
            assert "garage" in await h.run("memory_recall", query="me")
            h.approve = True
            assert "forgotten" in await h.run("memory_forget", query="editor")
            assert "Neovim" in h.seen("confirm")[-1]["reason"]  # shown before anything is deleted
            assert "anything saved" in await h.run("memory_recall", query="editor")

    run(go())


def test_graph_and_consolidate(make):
    async def go():
        async with make() as h:
            await h.run("memory_remember", text="project rocket uses the solid fuel engine")
            await h.run("memory_remember", text="project rocket engine test is planned")
            graph = h.app.memory.graph()
            assert len(graph["nodes"]) == 2 and len(graph["edges"]) == 1 and graph["nodes"][0]["source"]
            row = h.app.db.query("SELECT * FROM memories LIMIT 1")[0]
            row.pop("id")
            h.app.db.insert("memories", **row)
            assert "Removed 1" in await h.app.memory.consolidate()

    run(go())


def test_closing_while_another_thread_writes_does_not_crash(tmp_path):
    import sqlite3
    import threading

    from jarvis.db import DB
    for i in range(5):
        db, stopped = DB(tmp_path / f"{i}.db"), []

        def write():
            try:
                while True:
                    db.insert("messages", ts=1.0, payload="x" * 500)
            except sqlite3.ProgrammingError:  # closed: a clean error, not an access violation
                stopped.append(True)

        threads = [threading.Thread(target=write) for _ in range(4)]
        for t in threads:
            t.start()
        db.close()
        for t in threads:
            t.join(5)
        assert len(stopped) == 4


def test_a_passing_remark_without_a_subject_is_not_kept():
    from jarvis.agents.orchestrator import ABOUT_ME
    assert ABOUT_ME.search("I like filter coffee") and ABOUT_ME.search("I like it when you keep it short")
    assert not ABOUT_ME.search("No, I can't talk, I like that. I don't need that") and not ABOUT_ME.search("I love it")
