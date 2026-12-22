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
            assert "Got it" in said and "from " in said and "saved " in said
            await h.run("memory_remember", text="my favourite editor is Neovim")  # no duplicate
            await h.run("memory_remember", text="the garage code is kept in the blue notebook")
            assert len(h.app.db.query("SELECT id FROM memories WHERE type != 'action'")) == 2
            found = await h.run("memory_recall", query="editor")
            assert "Neovim" in found and "garage" not in found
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
