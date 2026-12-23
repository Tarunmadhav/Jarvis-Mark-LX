"""How JARVIS talks: no stock phrases, short spoken replies, the right name, warmth when it counts."""
import json

import pytest

from jarvis import persona
from jarvis.config import Config
from jarvis.agents.orchestrator import STOP, YES, fast_intent
from jarvis.plain import to_you

BANNED = ["as an ai", "happy to help", "certainly!", "great question", "hope this helps"]


@pytest.mark.parametrize("raw, spoken", [
    ("Certainly! The file is in Downloads. I hope this helps!", "The file is in Downloads."),
    ("As an AI, I don't have feelings. It's raining in Leeds.", "It's raining in Leeds."),
    ("Great question! It's Tuesday.", "It's Tuesday."),
    ("I'd be happy to help. Notepad is open. Is there anything else I can help you with?", "Notepad is open."),
    ("Of course, it's done. Let me know if you need anything else.", "It's done."),
    ("Your disk is 92.5 percent full. Want me to find the big files?", "Your disk is 92.5 percent full. Want me to find the big files?"),
    ("How can I assist you?", "Done."),
    ("Not really. I'm always ready to help with that. What's on your mind?", "Not really."),
    ("It's nearly full \u2014 I'll clear it.", "It's nearly full, I'll clear it."),
    ("1. Intake \u2014 Air goes in. Sir.", "1. Intake: Air goes in."),
    ("441", "That's 441."),
])
def test_stock_phrases_are_removed_and_the_answer_stays(raw, spoken):
    out = persona.humanize(raw)
    assert out == spoken
    assert not any(b in out.lower() for b in BANNED)


def test_spoken_replies_are_three_sentences_unless_detail_was_asked_for():
    long = " ".join(f"This is sentence number {i}." for i in range(1, 9))
    assert persona.spoken_part(long, "what's up").count(".") == 3
    assert persona.spoken_part(long, "explain that in detail") == long


def test_prompt_follows_persona_and_form_of_address(tmp_path):
    cfg = Config(tmp_path / "c.json")
    prompt = persona.system_prompt(cfg)
    assert "You are Jarvis" in prompt and 'Call them "Sir"' in prompt
    cfg.update_from({"persona": {"active": "friday", "address": ""}})
    prompt = persona.system_prompt(cfg)
    assert "You are Friday" in prompt and "Don't use a name or title" in prompt
    assert persona.greeting(cfg, 9).startswith("Good morning. ")
    assert persona.PERSONAS["friday"]["design"] != persona.PERSONAS["jarvis"]["design"]


def test_acknowledgements_vary_and_tiredness_is_noticed():
    last = ""
    for _ in range(20):
        new = persona.acknowledge("act", last)
        assert new != last and len(new.split()) <= 4
        last = new
    assert persona.WEARY.search("I'm exhausted, long day")
    assert not persona.WEARY.search("what's the weather")


def test_old_settings_file_is_carried_over(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"city": "leeds", "voice": {"tts_voice": "en_GB-alan-medium", "wake_word": "jarvis"},
                                "permissions": {"auto_modify": ["app_launch"]}, "routes": {"quick": ["ollama"]},
                                "models": {"vision": {"ollama": "", "nim": "mine"}}}))
    cfg = Config(path)
    assert cfg["models"]["vision"]["ollama"] == "qwen3-vl:2b" and cfg["models"]["vision"]["nim"] == "mine"
    assert cfg["city"] == "leeds" and "auto_modify" not in cfg["permissions"] and cfg["permissions"]["ask_first"] == []
    assert cfg["routes"]["quick"][0] == "nim" and cfg["routes"]["quick"][-1] == "ollama"


def test_spoken_commands_reach_the_right_action():
    for text, expected in {
        "Jarvis, play some jazz on YouTube": ("play", {"query": "some jazz", "service": "YouTube"}),
        "pause": ("media_control", {"operation": "pause"}), "next song": ("media_control", {"operation": "next"}),
        "turn it down a bit": ("volume_set", {"change": -10}), "volume 40": ("volume_set", {"level": "40"}),
        "what is this?": ("camera_scan", {}), "suit status": ("diagnostics", {}), "good morning": ("morning_brief", {}),
        "Good evening, Jarvis": ("scene_run", {"name": "good evening"}), "show me the schematic": ("model_open", {}),
        "rotate it left": ("model_view", {"operation": "rotate", "amount": "left"}), "explode the view": ("model_view", {"operation": "explode"}),
        "zoom in": ("model_view", {"operation": "zoom in"}), "switch to Friday": ("persona_set", {"name": "Friday"}),
        "call me boss": ("address_set", {"address": "boss"}), "delete my face data": ("face_delete_all", {}),
        "open youtube": ("app_launch", {"name": "youtube"}), "find the big files on the C drive": ("files_big", {"folder": "C drive"}),
        "clear the temp files": ("fix_run", {"name": "temp files"}), "any threats?": ("threat_report", {}),
    }.items():
        assert fast_intent(text) == expected, text
    for text in ("play", "open the file on my desktop", "rotate the photos in my folder by date", "call me when it is done tomorrow at five o'clock please"):
        assert fast_intent(text) is None, (text, fast_intent(text))
    assert STOP.fullmatch("stop") and STOP.fullmatch("that's enough.") and not STOP.fullmatch("stop the spooler service")
    assert YES.fullmatch("yes please") and YES.fullmatch("fix it") and not YES.fullmatch("yes and also open notepad")


def test_memories_are_said_back_to_the_person():
    assert to_you("I take my coffee black") == "you take your coffee black"
    assert to_you("I'm allergic to nuts, and I was born in May") == "you're allergic to nuts, and you were born in May"
