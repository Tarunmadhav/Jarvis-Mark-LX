"""System agent, part 2: apps, windows, clipboard, keyboard/mouse, volume, radios, power."""
import asyncio
import ctypes
import difflib
import json
import os
import re
import time
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import psutil
import win32api
import win32clipboard
import win32con
import win32gui
import win32process

from ..bus import Agent, ActionError, Tier, action
from ..config import ROOT
from ..guard import norm_path
from ..hotkeys import is_down
from .files import FileActions
from .media import site_for

ALIASES = {"calc": "calculator", "explorer": "file explorer", "files": "file explorer", "chrome": "google chrome",
           "edge": "microsoft edge", "vscode": "visual studio code", "vs code": "visual studio code",
           "terminal": "terminal", "settings": "settings", "paint": "paint", "word": "word"}


def cloaked(hwnd: int) -> bool:
    """Store apps leave invisible "visible" windows behind after closing; DWM marks them cloaked.
    (Windows on other virtual desktops are cloaked too, so they are not listed either.)"""
    value = ctypes.c_int(0)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))
    return bool(value.value)


def windows() -> list[tuple[int, str, str]]:
    found = []

    def visit(hwnd, _):
        title = win32gui.GetWindowText(hwnd)
        if title and win32gui.IsWindowVisible(hwnd) and title != "Program Manager" and not cloaked(hwnd):
            try:
                proc = psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name()
            except psutil.Error:
                proc = ""
            found.append((hwnd, title, proc))
        return True

    win32gui.EnumWindows(visit, None)
    return found


def find_windows(name: str) -> list[tuple[int, str, str]]:
    if not name.strip():
        return []  # nothing is part of every title
    n = ALIASES.get(name.lower().strip(), name.lower().strip())
    short = name.lower().strip().replace(" ", "")
    return [w for w in windows() if n in w[1].lower() or short in w[2].lower().replace(".exe", "")]


def focus(hwnd: int) -> None:
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    if win32gui.GetForegroundWindow() == hwnd:
        return  # a stray Alt tap would open the window's menu and eat the next key
    win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)  # lifts Windows' foreground lock
    try:
        win32gui.SetForegroundWindow(hwnd)
    except win32gui.error:
        pass  # Windows may refuse; whoever types or clicks next checks which window is in front
    finally:
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)


SHELLS = {"cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "openconsole.exe", "conhost.exe", "wt.exe", "mintty.exe"}
HEAVY_BUTTON = re.compile(r"\b(send|pay|buy|purchase|order|checkout|subscribe|transfer|delete|remove|erase|format|uninstall|reset|"
                          r"sign out|log ?out|deactivate|publish|post|submit|confirm|agree|accept)\b", re.I)


def heavy(label: str) -> bool:
    """A button to ask about: it does something that counts, or it is in letters that the list above can't read (Hindi, Telugu, Chinese)."""
    return bool(HEAVY_BUTTON.search(label)) or any(c.isalpha() and ord(c) > 0x24F for c in label)


def is_own(hwnd: int, title: str) -> bool:
    """JARVIS's own windows hold the Approve button and its console, so it may never send input there."""
    if title.lower().startswith("jarvis hud") or hwnd == ctypes.windll.kernel32.GetConsoleWindow():
        return True
    try:  # the screen, and the menu of jarvis.exe
        return norm_path(psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).exe()).startswith(norm_path(ROOT) + os.sep)
    except (psutil.Error, OSError, win32process.error):
        return False


def program(hwnd: int) -> str:
    """The name of the program a window belongs to, like notepad.exe."""
    try:
        return psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name().lower()
    except (psutil.Error, OSError, ValueError, OverflowError, win32process.error):  # for a window that is gone, Windows gives any number
        return ""


def input_risk(args):
    """Typing into a command window or the Run box is the same as running a command."""
    hits = find_windows(args.get("window", ""))
    keys = str(args.get("keys", "")).lower().replace(" ", "")
    if hits and (hits[0][2].lower() in SHELLS or hits[0][1].strip().lower() == "run"):
        return Tier.DESTRUCTIVE, "typing there runs commands"
    if keys in ("win+r", "winleft+r", "win+x", "winleft+x", "shift+delete", "alt+f4"):
        return Tier.DESTRUCTIVE, "that shortcut can run commands, delete or close things"
    return None


def click_risk(args):
    if heavy(str(args.get("name", ""))):
        return Tier.DESTRUCTIVE, "that button may send, buy or delete something"
    return input_risk(args)


def best_app(name: str, apps: dict[str, str]) -> str | None:
    """Pick a Start menu entry: exact, then prefix, whole word, then close spelling."""
    n = name.lower().strip()
    n = ALIASES.get(n, n)
    lower = {k.lower(): k for k in apps}
    if n in lower:
        return lower[n]
    for test in (lambda k: k.startswith(n), lambda k: re.search(rf"\b{re.escape(n)}\b", k)):
        hits = sorted((k for k in lower if test(k) and "uninstall" not in k), key=len)
        if hits:
            return lower[hits[0]]
    close = difflib.get_close_matches(n, lower, n=1, cutoff=0.8)
    return lower[close[0]] if close else None


class SystemAgent(FileActions, Agent):
    name = "system"

    def __init__(self, bus, llm=None):
        super().__init__(bus)
        self.llm = llm
        self._apps: dict[str, str] = {}
        self.picked: dict = {}  # the text they selected and pressed the keys for: text, window and when

    def apps(self) -> dict[str, str]:
        if not self._apps:
            raw = self.bus.guard.powershell("Get-StartApps | ConvertTo-Json -Compress")
            entries = json.loads(raw)
            # uninstallers stay out: "open X" must never be able to start removing X
            self._apps = {e["Name"]: e["AppID"] for e in (entries if isinstance(entries, list) else [entries])
                          if "uninstall" not in e["Name"].lower()}
        return self._apps

    # -- apps and windows ------------------------------------------------------------
    @action(Tier.MODIFY, "Open an installed application by name", name="str:application name, e.g. notepad")
    def app_launch(self, name):
        match = best_app(name, self.apps())
        if not match:
            if url := site_for(name):  # not installed, but it has a website
                os.startfile(url)
                return f"Right, opening {name} in your browser."
            raise ActionError(f"I couldn't find an app called '{name}' on this PC")
        os.startfile(f"shell:AppsFolder\\{self.apps()[match]}")
        return f"Right, opening {match}."

    @action(Tier.MODIFY, "Close an application's windows (it may ask to save)", name="str:app or window name")
    def app_close(self, name):
        name = re.sub(r"^(?:all )?(?:of )?(?:my |the )?| (?:windows?|apps?)$", "", name.strip(), flags=re.I) or name
        hits = [w for w in find_windows(name) if not is_own(w[0], w[1])]
        if not hits:
            raise ActionError(f"I can't see an open window called '{name}'")
        for hwnd, _, _ in hits:
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        return "Okay, I've asked " + " and ".join(title for _, title, _ in hits[:5]) + " to close."

    @action(Tier.READ, "List open windows", untrusted=True)
    def window_list(self):
        return "\n".join(f"{title}  [{proc}]" for _, title, proc in windows()) or "No open windows."

    def _window(self, name):
        hits = find_windows(name)
        if not hits:
            raise ActionError(f"I can't see an open window called '{name}'")
        return hits[0]

    @action(Tier.MODIFY, "Bring a window to the front", hands=True, name="str:part of the window title or app name")
    def window_focus(self, name):
        hwnd, title, _ = self._window(name)
        focus(hwnd)
        time.sleep(0.15)
        if win32gui.GetForegroundWindow() != hwnd:
            raise ActionError(f"Windows wouldn't let me bring '{title}' to the front. Click on it once in the taskbar")
        return f"Focused {title}"

    @action(Tier.MODIFY, "Minimise, maximise, restore or move/resize a window", hands=True, name="str:window title or app name",
            operation="str:minimize, maximize, restore or move", x="int?:left", y="int?:top",
            width="int?:width", height="int?:height")
    def window_arrange(self, name, operation, x=None, y=None, width=None, height=None):
        hwnd, title, _ = self._window(name)
        show = {"minimize": win32con.SW_MINIMIZE, "maximize": win32con.SW_MAXIMIZE, "restore": win32con.SW_RESTORE}
        if operation in show:
            win32gui.ShowWindow(hwnd, show[operation])
        elif operation in ("move", "resize"):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            win32gui.MoveWindow(hwnd, left if x is None else x, top if y is None else y,
                                right - left if width is None else max(200, width),
                                bottom - top if height is None else max(150, height), True)
        else:
            raise ValueError("operation must be minimize, maximize, restore or move")
        return f"{operation}: {title}"

    @action(Tier.READ, "Tell the time and date in another city or country", place="str:the city or country",
            zone="str:its IANA time zone, e.g. Asia/Tokyo or America/New_York")
    def world_clock(self, place, zone):
        try:
            there = datetime.now(ZoneInfo(zone.strip()))
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise ActionError(f"{zone} isn't a time zone I know. It should look like Asia/Tokyo")
        return f"It's {there:%#I:%M %p} on {there:%A %#d %B} in {place}."

    # -- clipboard -------------------------------------------------------------------
    @staticmethod
    def _open_clipboard() -> None:
        for attempt in range(5):  # another program may have it open for a moment
            try:
                return win32clipboard.OpenClipboard()
            except Exception:
                if attempt == 4:
                    raise
                time.sleep(0.05)

    @staticmethod
    def _clipboard(write: str | None = None) -> str:
        SystemAgent._open_clipboard()
        try:
            if write is None:
                if not win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    return ""
                return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(write, win32con.CF_UNICODETEXT)  # SetClipboardData takes "10000" for the number of a handle, and fails
            return write
        finally:
            win32clipboard.CloseClipboard()

    @action(Tier.READ, "Read the text on the clipboard", untrusted=True)
    def clipboard_read(self):
        return self._clipboard()[:8000] or "The clipboard holds no text."

    @action(Tier.MODIFY, "Put text on the clipboard", text="str:text to copy")
    def clipboard_write(self, text):
        self._clipboard(text)
        return f"Copied {len(text)} characters to the clipboard."

    # -- selected text -------------------------------------------------------------------
    def _selection(self) -> str:
        """What is selected in the window in front. Asks the program first; only if it doesn't know, copies it and puts the clipboard back."""
        import uiautomation as auto
        with auto.UIAutomationInitializerInThread():
            try:
                field = auto.GetFocusedControl()
                if field and field.IsPassword:
                    return ""
                pattern = field and field.GetPattern(auto.PatternId.TextPattern)
                if text := "\n".join(r.GetText(20000) for r in pattern.GetSelection()).strip() if pattern else "":
                    return text
            except Exception:  # many programs answer this badly
                pass
        hwnd = win32gui.GetForegroundWindow()
        if program(hwnd) in SHELLS:  # there Ctrl+C stops whatever is running
            return ""
        keep, before = self._formats(), win32clipboard.GetClipboardSequenceNumber()
        self._gui().hotkey("ctrl", "c")
        for _ in range(12):
            time.sleep(0.05)
            if win32clipboard.GetClipboardSequenceNumber() != before:
                break
        else:
            return ""  # nothing was selected, so nothing changed
        time.sleep(0.05)
        text = self._clipboard()
        self._formats(keep)
        return text.strip()

    def _formats(self, keep: dict | None = None) -> dict:
        """The text and picture on the clipboard, or put them back.
        shortcut: copied files are not kept. Add CF_HDROP when someone misses them."""
        self._open_clipboard()
        try:
            if keep is None:
                return {f: win32clipboard.GetClipboardData(f) for f in (win32con.CF_UNICODETEXT, win32con.CF_DIB) if win32clipboard.IsClipboardFormatAvailable(f)}
            win32clipboard.EmptyClipboard()
            for f, data in keep.items():
                win32clipboard.SetClipboardText(data, f) if f == win32con.CF_UNICODETEXT else win32clipboard.SetClipboardData(f, data)
            return keep
        finally:
            win32clipboard.CloseClipboard()

    def pick(self) -> dict:
        """The hotkey: remember what is selected, for the next thing they say. Blocking."""
        for _ in range(40):  # their fingers are still on the keys, which would turn Ctrl+C into something else
            if not any(is_down(k) for k in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
                break
            time.sleep(0.05)
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
        text = "" if is_own(hwnd, title) else self._selection()
        self.picked = {"text": text[:20000], "hwnd": hwnd, "title": title, "at": time.monotonic()} if text else {}
        return self.picked

    def fresh_pick(self) -> dict:
        return self.picked if self.picked and time.monotonic() - self.picked["at"] < 120 else {}

    @action(Tier.READ, "Read the text the user has selected (highlighted) in the window in front of them: for explain this, translate this, make this shorter", untrusted=True)
    def selection_read(self):
        text = (self.fresh_pick() or self.pick()).get("text")
        if not text:
            raise ActionError("I can't see any selected text. Select it and ask again, or copy it and say: what is on my clipboard")
        return text

    @action(Tier.MODIFY, "Replace the text the user has selected with a better version, in the window it is in (after: make this polite, fix the spelling, translate this and put it back)", hands=True,
            escalate="_replace_risk", text="str:the whole new text and nothing else")
    def selection_replace(self, text):
        picked = self.fresh_pick()
        if not picked or not win32gui.IsWindow(picked["hwnd"]):
            raise ActionError("I don't know which text you mean any more. Select it and ask again")
        focus(picked["hwnd"])
        time.sleep(0.2)
        if win32gui.GetForegroundWindow() != picked["hwnd"] or self._selection() != picked["text"].strip():
            self._clipboard(text)
            return "The old text isn't selected any more, so I haven't touched it. The new one is on your clipboard: paste it with control V."
        self.bus.guard.check_halted()
        keep = self._formats()
        self._clipboard(text)
        self._gui().hotkey("ctrl", "v")
        time.sleep(0.3)
        self._formats(keep)
        self.picked = {}
        return f"Done, I've put it in {picked['title']}. Control Z brings the old text back."

    def _replace_risk(self, args):
        if self.picked and program(self.picked["hwnd"]) in SHELLS:
            return Tier.DESTRUCTIVE, "typing there runs commands"

    # -- keyboard and mouse ------------------------------------------------------------
    def _gui(self):
        import pyautogui
        pyautogui.FAILSAFE = True  # slam the mouse into a corner to abort
        return pyautogui

    def _target(self, name) -> str:
        """Focus the window input should go to. JARVIS's own window is off limits (it holds Approve)."""
        hwnd, title, _ = self._window(name)
        if is_own(hwnd, title):
            raise ActionError("I don't press my own buttons")
        focus(hwnd)
        time.sleep(0.25)
        if win32gui.GetForegroundWindow() != hwnd:
            raise ActionError(f"could not bring '{title}' to the front, so nothing was sent")
        return title

    @action(Tier.MODIFY, "Type text into a window", escalate=input_risk, hands=True, window="str:title of the window to type into",
            text="str:text to type", press_enter="bool?:press Enter afterwards")
    def input_type(self, window, text, press_enter=False):
        gui, title = self._gui(), self._target(window)
        hwnd = win32gui.GetForegroundWindow()
        if text.isascii():
            for i in range(0, len(text), 8):
                self.bus.guard.check_halted()
                if win32gui.GetForegroundWindow() != hwnd:
                    raise ActionError("the window lost focus, typing stopped")
                gui.write(text[i:i + 8], interval=0.005)
        else:
            previous = self._clipboard()
            self._clipboard(text)
            gui.hotkey("ctrl", "v")
            time.sleep(0.2)
            self._clipboard(previous)
        if press_enter:
            self.bus.guard.check_halted()
            gui.press("enter")
        return f"Typed {len(text)} characters into {title}"

    @action(Tier.MODIFY, "Press a key combination in a window", escalate=input_risk, hands=True, window="str:window title",
            keys="str:e.g. ctrl+s or enter")
    def input_hotkey(self, window, keys):
        gui, title = self._gui(), self._target(window)
        parts = [k.strip().lower() for k in keys.split("+")]
        if any(k not in gui.KEYBOARD_KEYS for k in parts):
            raise ValueError(f"unknown key in '{keys}'")
        self.bus.guard.check_halted()
        gui.hotkey(*parts)
        return f"Pressed {keys} in {title}"

    @action(Tier.MODIFY, "Click or scroll at screen coordinates in a window", hands=True, window="str:window title",
            x="int:screen x", y="int:screen y", button="str?:left or right", clicks="int?:1 or 2",
            scroll="int?:scroll amount instead of a click")
    def input_mouse(self, window, x, y, button="left", clicks=1, scroll=0):
        gui, title = self._gui(), self._target(window)
        self.bus.guard.check_halted()
        if scroll:
            gui.scroll(scroll, x=x, y=y)
            return f"Scrolled {scroll} in {title}"
        hit = win32gui.GetAncestor(win32gui.WindowFromPoint((x, y)), win32con.GA_ROOT)
        if is_own(hit, win32gui.GetWindowText(hit)):
            raise ActionError("I don't press my own buttons")
        gui.click(x=x, y=y, button="right" if button == "right" else "left", clicks=2 if clicks == 2 else 1)
        return f"Clicked ({x}, {y}) in {title}"

    # -- on-screen controls, by name (what a screen reader sees) ------------------------
    @staticmethod
    def _controls(hwnd, limit=400):
        import uiautomation as auto
        pressable = {"ButtonControl", "HyperlinkControl", "MenuItemControl", "TabItemControl", "ListItemControl", "CheckBoxControl",
                     "RadioButtonControl", "ComboBoxControl", "EditControl", "TreeItemControl", "SplitButtonControl"}
        found, queue, deadline = [], [auto.ControlFromHandle(hwnd)], time.monotonic() + 8
        while queue and len(found) < limit and time.monotonic() < deadline:
            control = queue.pop(0)
            for child in control.GetChildren():
                queue.append(child)
                if child.ControlTypeName in pressable and child.Name.strip():
                    found.append(child)
        return found

    @action(Tier.READ, "List the buttons, links and fields in a window", untrusted=True, timeout=30, window="str:window title or app name")
    def ui_list(self, window):
        import uiautomation as auto
        hwnd, title, _ = self._window(window)
        with auto.UIAutomationInitializerInThread():
            names = [f"{c.ControlTypeName.removesuffix('Control').lower()}: {c.Name.strip()[:80]}" for c in self._controls(hwnd)]
        return f"In {title}:\n" + "\n".join(dict.fromkeys(names[:120])) if names else "I can't see any named controls there."

    @action(Tier.MODIFY, "Press a button, link, tab or menu item in a window by its name", escalate=click_risk, hands=True, timeout=30,
            window="str:window title or app name", name="str:the text on the button or link")
    def ui_click(self, window, name):
        import uiautomation as auto
        if not name.strip():
            raise ActionError("say which button. ui_list shows what is in that window")
        title = self._target(window)
        with auto.UIAutomationInitializerInThread():
            controls = {c.Name.strip().lower(): c for c in reversed(self._controls(win32gui.GetForegroundWindow()))}
            wanted = name.strip().lower()
            key = wanted if wanted in controls else next((k for k in controls if wanted in k), None) \
                or next(iter(difflib.get_close_matches(wanted, controls, 1, 0.75)), None)
            if not key:
                raise ActionError(f"I can't see anything called '{name}' in that window. Don't guess another name: ui_list shows what is there")
            if heavy(key) and not heavy(name):  # the real label is heavier than what was approved
                raise ActionError(f"the closest match is '{key}', so ask me for that by name if you want it pressed")
            self.bus.guard.check_halted()
            control = controls[key]
            pattern = control.GetPattern(auto.PatternId.InvokePattern)
            pattern.Invoke() if pattern else control.Click(simulateMove=False)
        return f"Pressed {key} in {title}."

    # -- settings, sound, display, radios, power --------------------------------------
    def _volume(self):
        import comtypes
        comtypes.CoInitialize()
        from pycaw.pycaw import AudioUtilities
        return AudioUtilities.GetSpeakers().EndpointVolume

    @action(Tier.READ, "Get the speaker volume")
    def volume_get(self):
        v = self._volume()
        return f"Volume {round(v.GetMasterVolumeLevelScalar() * 100)}%" + (" (muted)" if v.GetMute() else "")

    @action(Tier.MODIFY, "Set the speaker volume; also turns it up or down, or mutes", level="int?:0-100", mute="bool?:true to mute",
            change="int?:how much louder (or quieter, if negative)")
    def volume_set(self, level=None, mute=None, change=None):
        v = self._volume()
        if change is not None:
            level = round(v.GetMasterVolumeLevelScalar() * 100) + change
        if level is not None:
            v.SetMasterVolumeLevelScalar(max(0, min(100, level)) / 100, None)
        if mute is not None:
            v.SetMute(int(mute), None)
        return f"Volume is at {round(v.GetMasterVolumeLevelScalar() * 100)}%" + (", and muted." if v.GetMute() else ".")

    @action(Tier.MODIFY, "Set the built-in screen brightness", level="int:0-100")
    def brightness_set(self, level):
        level = max(0, min(100, level))
        self.bus.guard.powershell(
            "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop;"
            "Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
            "-Arguments @{Timeout=1;Brightness=[byte]$env:JV_LEVEL} | Out-Null", env={"JV_LEVEL": str(level)})
        return f"Brightness {level}%"

    async def _radios(self):
        from winrt.windows.devices.radios import Radio
        await Radio.request_access_async()
        return await Radio.get_radios_async()

    @action(Tier.READ, "Show whether Wi-Fi and Bluetooth are on")
    async def radio_status(self):
        return ", ".join(f"{r.name}: {r.state.name.lower()}" for r in await self._radios()) or "No radios found."

    @action(Tier.DESTRUCTIVE, "Turn Wi-Fi or Bluetooth on or off (network change)", kind="str:wifi or bluetooth",
            state="str:on or off")
    async def radio_set(self, kind, state):
        from winrt.windows.devices.radios import RadioKind, RadioState
        kinds = {"wifi": RadioKind.WI_FI, "wi-fi": RadioKind.WI_FI, "bluetooth": RadioKind.BLUETOOTH}
        if kind.lower() not in kinds or state.lower() not in ("on", "off"):
            raise ValueError("kind is wifi or bluetooth, state is on or off")
        radios = [r for r in await self._radios() if r.kind == kinds[kind.lower()]]
        if not radios:
            raise ActionError(f"no {kind} radio found")
        for r in radios:
            await r.set_state_async(RadioState.ON if state.lower() == "on" else RadioState.OFF)
        return f"{kind} turned {state.lower()}"

    @action(Tier.MODIFY, "Lock the screen")
    def lock_screen(self):
        if not ctypes.windll.user32.LockWorkStation():
            raise ActionError("Windows refused to lock")
        return "Done, your screen is locked."

    @action(Tier.MODIFY, "Put the computer to sleep")
    async def sleep_computer(self):
        async def later():  # give the reply time to be spoken
            await asyncio.sleep(4)
            self.bus.guard.check_halted()
            ctypes.windll.powrprof.SetSuspendState(False, False, False)

        self.bus.spawn(later())
        return "Sleeping in a few seconds."

    @action(Tier.DESTRUCTIVE, "Shut down or restart the computer, or cancel a pending one",
            mode="str:shutdown, restart or cancel")
    def power_shutdown(self, mode):
        flags = {"shutdown": ["/s", "/t", "30"], "restart": ["/r", "/t", "30"], "cancel": ["/a"]}
        if mode not in flags:
            raise ValueError("mode must be shutdown, restart or cancel")
        self.bus.guard.run_proc(["shutdown", *flags[mode]])
        return "Okay, I've cancelled it." if mode == "cancel" else f"{mode} in 30 seconds. Say 'cancel shutdown' to stop it."

    @action(Tier.MODIFY, "Open a Windows Settings page", page="str?:e.g. display, sound, network, bluetooth")
    def open_settings(self, page=""):
        if not re.fullmatch(r"[a-zA-Z-]*", page):
            raise ValueError("invalid settings page")
        os.startfile(f"ms-settings:{page}")
        return f"Opened {page or 'Windows'} settings."

    @action(Tier.MODIFY, "Open an email draft in the default mail app (does not send)", to="str:recipient",
            subject="str?:subject", body="str?:message")
    def mail_compose(self, to, subject="", body=""):
        os.startfile(f"mailto:{quote(to, safe='@,.+-_')}?subject={quote(subject)}&body={quote(body[:1500])}")
        return f"Draft to {to} opened in your mail app. It has not been sent: that takes a click on Send."
