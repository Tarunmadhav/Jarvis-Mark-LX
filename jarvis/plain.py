"""Words for people: paths, speech and errors in everyday English."""
import re

_SEP = r"[\\/]"
_NAME = r'[^\\/:*?"<>|\r\n]'
_PATH = re.compile(
    rf"(?<![A-Za-z])([A-Za-z]):{_SEP}((?:(?!\s){_NAME}+{_SEP})*)"   # drive and folders (which may hold spaces)
    rf"((?!\s){_NAME}*?\.[A-Za-z]\w{{0,4}}\b|[^\\/:*?\"<>|\r\n\s,;'()\[\]]*)")  # file, or one bare word
_REGISTRY = re.compile(r"\bHK(?:CU|LM|CR|U|CC|EY_[A-Z_]+):?\\(?:[^\\\r\n,;'\"]+\\)*([^\\\s,;'\"]+)")


def _path(m) -> str:
    drive, tail = m[1].upper(), ""
    leaf = m[3]
    if leaf.endswith("."):
        leaf, tail = leaf.rstrip("."), "."
    parts = [p for p in re.split(_SEP, m[2] + leaf) if p]
    mine = len(parts) >= 2 and parts[0].lower() == "users"
    if mine:
        parts = parts[2:]  # the user's own folders need no address
    file = parts.pop() if parts and re.search(r"\.[A-Za-z0-9]{1,5}$", parts[-1]) else ""
    folder = ", ".join(parts)
    if mine:
        where = f"your {folder} folder" if folder else "your user folder"
    else:
        where = f"the {folder} folder on {drive} drive" if folder else f"{drive} drive"
    if not file:
        return where + tail
    return f"{file} {'in' if folder or mine else 'on'} {where}{tail}"


def plain(text: str) -> str:
    """For anything a person reads or hears: 'C drive', not 'C colon backslash'."""
    text = re.sub(r"</?untrusted>\n?", "", str(text))
    text = _REGISTRY.sub(lambda m: f"the {m[1]} registry setting", text)
    text = _PATH.sub(_path, text)
    text = re.sub(r"\b([C-Z]):(?:\s*drive\b|(?=\s+(?:is|has|at)\b))", r"\1 drive", text)
    text = re.sub(r"\b([A-Z]) drive drive\b", r"\1 drive", text)
    return text.replace("°C", " degrees")


def to_you(text: str) -> str:
    """'I take my coffee black' said back: 'you take your coffee black'."""
    for old, new in ((r"\bi am\b|\bi'm\b", "you're"), (r"\bi was\b", "you were"), (r"\bi\b|\bme\b", "you"), (r"\bi'(ve|d|ll)\b", r"you'\1"),
                     (r"\bmy\b", "your"), (r"\bmine\b", "yours"), (r"\bmyself\b", "yourself")):
        text = re.sub(old, new, text, flags=re.I)
    return text


def speech(text: str) -> str:
    """For the voice only: also drop what nobody wants read aloud."""
    text = plain(text)
    text = re.sub(r"\s*\(saved [^()]*\)", "", text)  # where a memory came from stays on screen
    text = re.sub(r"https?://(?:www\.)?([^/\s]+)\S*", r"a link on \1", text)
    for unit, word in (("KB", "kilobytes"), ("MB", "megabytes"), ("GB", "gigabytes"), ("TB", "terabytes")):
        text = re.sub(rf"(?<=\d) ?{unit}\b", " " + word, text)
    text = re.sub(r"\b([A-Za-z][\w-]+)\.exe\b", r"\1", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"[*`#\\]+", " ", text).replace("_", " ").replace("->", " to ")
    return re.sub(r"[ \t]{2,}", " ", text).strip()


_KNOWN = [  # (what the raw error looks like, what to tell the person)
    (r"kill switch", "I'm paused because the kill switch is on. Press Re-arm when you want me to carry on."),
    (r"did not approve", "you didn't say yes to it."),
    (r"FileNotFoundError|cannot find the (?:file|path)|No such file", "I couldn't find that file or folder."),
    (r"PermissionError|Access is denied|WinError 5\b|requires elevation",
     "Windows wouldn't let me. It may need administrator rights."),
    (r"Timeout|timed out|ran longer than", "it took too long, so I stopped waiting. Please try again."),
    (r"ConnectError|ConnectionError|getaddrinfo|Max retries",
     "I couldn't connect. Please check your internet connection."),
    (r"(?i:no language model)",
     "I couldn't reach any of my AI models. Check your internet, or make sure Ollama is running."),
    (r"\b429\b", "that service says I'm asking too often. Give it a minute and try again."),
]


def explain(error) -> str:
    """One everyday sentence for an exception or raw error string. The raw text stays in the logs."""
    raw = f"{type(error).__name__}: {error}" if isinstance(error, BaseException) else str(error)
    for pattern, words in _KNOWN:
        if re.search(pattern, raw):
            return words[0].upper() + words[1:]
    kind, message = re.match(r"(?:(?:\w+(?:Error|Exception|Warning): )*(\w+(?:Error|Exception|Warning)): )?(.*)",
                             raw, re.S).groups()
    if kind in (None, "ActionError", "ValueError"):  # our own messages are already sentences
        message = plain(message).strip()
        return message[:1].upper() + message[1:300] + ("" if message.endswith((".", "?", "!")) else ".")
    return "Something went wrong on my side. Please try again."
