"""Chat agent: WhatsApp messages from the user's own account, through WhatsApp's own "click to chat" link. Each one needs a yes."""
import os
import re
import time
import winreg
from urllib.parse import quote

from ..bus import ActionError, Agent, Tier, action


def phone_number(text: str) -> str:
    """"+91 98765 43210" -> "919876543210", or "" if it isn't a full number with its country code."""
    digits = re.sub(r"[\s().-]", "", text)
    return m[1] if (m := re.fullmatch(r"(?:\+|00)([1-9]\d{7,14})", digits)) else ""


def app_installed() -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "whatsapp"))
        return True
    except OSError:
        return False


class ChatAgent(Agent):
    name = "chat"

    def __init__(self, bus, system):
        super().__init__(bus)
        self.system = system

    def _contact(self, name: str) -> tuple[str, str]:
        if number := phone_number(name):
            return name, number
        book, words = self.bus.db.get("contacts", {}), name.lower().split()
        hits = [n for n in book if n.lower() == name.lower()] or [n for n in book if all(w in n.lower().split() for w in words)]
        if len(hits) != 1:
            raise ActionError(f"I know more than one {name}: {', '.join(hits)}. Which one" if hits else
                              f"I don't have a number for {name}. Tell me, with the country code, like: {name}'s number is +91 98765 43210"
                              + (f". The numbers I have are for {', '.join(book)}" if book else ""))
        return hits[0], book[hits[0]]

    def _new_number(self, args):
        old = self.bus.db.get("contacts", {}).get(str(args.get("name", "")).strip())
        if old and old != phone_number(str(args.get("number", ""))):
            return Tier.DESTRUCTIVE, f"this replaces the number you gave me before, +{old}"

    @action(Tier.MODIFY, "Save someone's phone number, for WhatsApp messages", escalate="_new_number", name="str:who", number="str:with the country code, like +91 98765 43210")
    def contact_save(self, name, number):
        if not (digits := phone_number(number)):
            raise ActionError("I need the whole number with its country code, like +91 98765 43210")
        self.bus.db.put("contacts", {**self.bus.db.get("contacts", {}), name.strip(): digits})
        return f"Saved: {name.strip()}, +{digits}."

    @action(Tier.MODIFY, "Send a WhatsApp message to someone, in the language they want, written as if the user typed it. The user is asked before it goes", composite=True, timeout=900,
            to="str:the name of a saved contact, or a number with country code", text="str:the message, ready to send")
    async def whatsapp_send(self, to, text, ctx=None):
        name, number = self._contact(to)
        return await self.bus.request("whatsapp_deliver", {"to": name, "number": f"+{number}", "text": text[:3000]}, src=self.name, ctx=ctx)

    @action(Tier.DESTRUCTIVE, "Send a WhatsApp message (the last step of whatsapp_send, so call that one instead)", hands=True, timeout=90, to="str:who", number="str:number", text="str:message")
    def whatsapp_deliver(self, to, number, text):
        link = f"send?phone={phone_number(number)}&text={quote(text)}"
        os.startfile(f"whatsapp://{link}" if app_installed() else f"https://web.whatsapp.com/{link}")
        for _ in range(40):  # WhatsApp in a browser takes its time
            self.bus.guard.check_halted()
            time.sleep(1)
            if button := self._send_button(text):
                button()
                return f"Sent to {to}."
        return f"The message to {to} is ready in WhatsApp, but I couldn't press Send myself. Have a look at it, and press Enter if it's right."

    def _send_button(self, text: str):
        """How to press Send, but only when the window in front is WhatsApp and exactly this message is in its text box."""
        import uiautomation as auto
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if "whatsapp" not in win32gui.GetWindowText(hwnd).lower():
            return None

        def squash(s):
            return re.sub(r"\W+", "", s)

        with auto.UIAutomationInitializerInThread():
            controls = self.system._controls(hwnd)
            boxes = [c for c in controls if c.ControlTypeName == "EditControl"]
            send = next((c for c in controls if c.ControlTypeName == "ButtonControl" and re.fullmatch(r"(?i)send|भेजें|పంపు", c.Name.strip())), None)
            if not send or not any(squash(_typed(b)) == squash(text) for b in boxes):
                return None
            pattern = send.GetPattern(auto.PatternId.InvokePattern)
            return pattern.Invoke if pattern else None


def _typed(box) -> str:
    import uiautomation as auto
    for kind in (auto.PatternId.ValuePattern, auto.PatternId.TextPattern):
        try:
            pattern = box.GetPattern(kind)
            if text := (pattern.Value if kind == auto.PatternId.ValuePattern else pattern.DocumentRange.GetText(5000)) if pattern else "":
                return text
        except Exception:  # this program doesn't tell it that way
            continue
    return ""
