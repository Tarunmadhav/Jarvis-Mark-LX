"""Global hotkeys through RegisterHotKey, on their own thread so a busy app cannot block the kill switch."""
import ctypes
import threading
from ctypes import wintypes

MODS = {"alt": 0x1, "ctrl": 0x2, "shift": 0x4, "win": 0x8}
NAMED = {"space": 0x20, "enter": 0x0D, "escape": 0x1B, "tab": 0x09, "pause": 0x13, **{f"f{i}": 0x6F + i for i in range(1, 25)}}
WM_HOTKEY, WM_QUIT, MOD_NOREPEAT = 0x0312, 0x0012, 0x4000


def parse(combo: str) -> tuple[int, int]:
    *mods, key = [p.strip().lower() for p in combo.split("+")]
    if any(m not in MODS for m in mods) or not (key in NAMED or (len(key) == 1 and key.isalnum())):
        raise ValueError(f"bad hotkey '{combo}'")
    return sum(MODS[m] for m in set(mods)), NAMED.get(key) or ord(key.upper())


def is_down(vk: int) -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class Hotkeys(threading.Thread):
    def __init__(self, bindings: list[tuple[str, object]]):
        super().__init__(daemon=True, name="hotkeys")
        self.bindings = bindings  # (combo, callback)
        self.failed: list[str] = []
        self.ready = threading.Event()
        self.tid = 0

    def run(self):
        user32 = ctypes.windll.user32
        self.tid = ctypes.windll.kernel32.GetCurrentThreadId()
        callbacks = {}
        for i, (combo, callback) in enumerate(self.bindings, 1):
            try:
                mods, vk = parse(combo)
                if not user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                    raise OSError("already taken by another program")
                callbacks[i] = callback
            except (ValueError, OSError) as e:
                self.failed.append(f"{combo}: {e}")
        self.ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in callbacks:
                callbacks[msg.wParam]()
        for i in callbacks:
            user32.UnregisterHotKey(None, i)

    def stop(self):
        if self.tid:
            ctypes.windll.user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
