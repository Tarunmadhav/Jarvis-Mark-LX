from jarvis.plain import explain, plain, speech


def test_paths_are_said_like_a_person_would():
    assert plain("C:\\ is at 98% full") == "C drive is at 98% full"
    assert plain("C:/") == "C drive"
    assert plain(r"Moved to Recycle Bin: C:\Users\sam\Downloads\old notes.txt") == \
        "Moved to Recycle Bin: old notes.txt in your Downloads folder"
    assert plain(r"D:\Jarvis\data.") == "the Jarvis, data folder on D drive."
    assert plain("See C: drive and D: is fine") == "See C drive and D drive is fine"
    assert plain(r"C:\Program Files\App\app.exe") == "app.exe in the Program Files, App folder on C drive"
    assert plain("Option C: restart") == "Option C: restart" and "https://x.io/a" in plain("https://x.io/a")


def test_speech_skips_what_nobody_wants_read_out():
    said = speech("- tea (saved 2026-12-22 22:22, from you, by voice)\nsee https://www.example.com/a/b **now**")
    assert said == "tea\nsee a link on example.com now"


def test_errors_are_explained_in_everyday_words():
    assert "kill switch" in explain("kill switch engaged")
    assert explain(FileNotFoundError("x")) == "I couldn't find that file or folder."
    assert explain("RuntimeError: There is no current event loop in thread 'x'") == \
        "Something went wrong on my side. Please try again."
    assert explain("ActionError: no open window matches 'paint'") == "No open window matches 'paint'."
    assert explain(ValueError("ActionError: no such app")) == "No such app."
    assert explain(ValueError("RuntimeError: boom")).startswith("Something went wrong")
    assert "internet" in explain("ConnectError: [Errno 11001] getaddrinfo failed")


def test_units_and_program_names_are_spoken_as_words():
    assert speech("Chrome.exe uses 2,414 MB of 16GB.") == "Chrome uses 2,414 megabytes of 16 gigabytes."
