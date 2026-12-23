"""Remote agent: reach JARVIS from a phone through a private Telegram bot. Off until a phone has been paired on this PC."""
import asyncio
import hmac
import io
import re
import secrets
import time

import httpx

from ..bus import Agent, ActionError, Tier, action
from ..config import get_secret, trusted
from ..plain import explain


LONG = 300  # seconds of work after which the phone hears that it is finished


class RemoteAgent(Agent):
    name = "remote"
    ears = None  # speech recognition for voice messages, set by the app

    def __init__(self, bus, on_command, stop_turns):
        super().__init__(bus)
        self.on_command, self.stop_turns = on_command, stop_turns
        self.code, self.code_until, self.wrong = "", 0.0, 0
        self.offset, self.skip = 0, True  # skip whatever was sent while nobody was listening
        self.poll: asyncio.Task | None = None
        self.shown: dict[str, int] = {}  # approvals waiting on the phone: id -> message

    @property
    def me(self) -> int:
        return self.cfg["remote"]["chat_id"]

    async def start(self):
        self.bus.subscribe("halted", self._on_halted)
        self.bus.subscribe("confirm", self._on_confirm)
        self.bus.subscribe("confirm_done", self._on_confirm_done)
        self.bus.subscribe("alert", self._on_alert)
        self.bus.subscribe("reply", self._on_reply)
        self.bus.guard.on_phone = self._ask
        self.bus.spawn(self._loop(), guard_exempt=True)

    async def _call(self, method: str, **params) -> dict | list:
        """The bot token is part of the address, so errors must never carry the address."""
        token = get_secret("TELEGRAM_BOT_TOKEN")
        if not token:
            raise ActionError("there's no Telegram bot token saved")
        try:
            async with httpx.AsyncClient(timeout=40, verify=trusted()) as web:
                r = await web.post(f"https://api.telegram.org/bot{token}/{method}", json=params)
                body = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise ActionError(f"I couldn't reach Telegram ({type(e).__name__})") from None
        if not body.get("ok"):
            raise ActionError("Telegram didn't accept that. Check the bot token")
        return body["result"]

    def _listening(self) -> bool:
        return not self.bus.guard.halted and (self.cfg["remote"]["enabled"] or time.time() < self.code_until)

    async def _loop(self):
        live = False
        while True:
            if self._listening() != live:
                live = not live
                self.skip = live
                self.bus.publish("remote", {"on": live, "paired": bool(self.me)}, self.name)
            if not live:
                await asyncio.sleep(1)
                continue
            try:
                self.poll = asyncio.create_task(self._call("getUpdates", offset=-1 if self.skip else self.offset, timeout=0 if self.skip else 25,
                                                           allowed_updates=["message", "callback_query"]))
                updates = await self.poll
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
                continue  # the kill switch cut the line
            except ActionError as e:
                self.bus.publish("error", {"message": f"The phone link has a problem: {e}."}, self.name)
                await asyncio.sleep(30)
                continue
            for update in updates:
                self.offset = max(self.offset, update["update_id"] + 1)
                if not self.skip:
                    try:
                        await self.receive(update)
                    except ActionError as e:
                        self.bus.publish("error", {"message": f"The phone link has a problem: {e}."}, self.name)
            self.skip = False

    async def receive(self, update: dict) -> None:
        if tap := update.get("callback_query"):
            if self.me and tap["from"]["id"] == self.me and not self.bus.guard.halted:
                verdict, _, cid = str(tap.get("data", "")).partition(":")
                self.bus.guard.answer(cid, verdict == "y")
                await self._call("answerCallbackQuery", callback_query_id=tap["id"])
            return
        message = update.get("message") or {}
        chat, text = message.get("chat", {}), str(message.get("text", "")).strip()
        note = message.get("voice") or message.get("audio")
        if chat.get("type") != "private" or not (text or note):
            return
        if note and self.me and chat["id"] == self.me:
            self.bus.spawn(self._hear(note))
            return
        if self.me and chat["id"] == self.me:
            if text.lower() in ("/kill", "/stop"):
                self.bus.guard.trip("phone") if text.lower() == "/kill" else self.stop_turns()
                await self._call("sendMessage", chat_id=self.me, text="Everything is halted. Re-arm me at the PC." if text.lower() == "/kill" else "Stopped.")
            else:
                self.bus.spawn(self._run(text))
        elif self.code and time.time() < self.code_until:
            if hmac.compare_digest(text.encode(), self.code.encode()):
                self.code, self.code_until = "", 0.0
                self.cfg.update_from({"remote": {"enabled": True, "chat_id": chat["id"]}})
                self.bus.guard.audit("remote", "phone_paired", {"name": chat.get("first_name", "")}, Tier.MODIFY, "approved", "paired with the code shown on this PC")
                self.bus.publish("notice", {"text": "Your phone is paired."}, self.name)
                await self._call("sendMessage", chat_id=chat["id"], text="We're connected. Ask me anything, /stop to stop me, /kill to halt everything.")
            else:
                self.wrong += 1
                if self.wrong >= 5:
                    self.code, self.code_until = "", 0.0
                    self.bus.publish("alert", {"level": "warning", "title": "Pairing cancelled", "message": "Someone sent my phone bot five wrong codes, so I stopped pairing."}, self.name)
        # Anyone else gets no answer at all, so the bot does not reveal what it is.

    async def _hear(self, note: dict):
        """A voice message: written down on this PC, then handled like a typed one."""
        try:
            if note.get("duration", 0) > 180 or note.get("file_size", 0) > 10_000_000:
                raise ActionError("that message is too long. Keep it under three minutes")
            place = (await self._call("getFile", file_id=note["file_id"]))["file_path"]
            sound = await self._download(place)
            text = await asyncio.to_thread(lambda: " ".join(p.text.strip() for p in self.ears.write_down(io.BytesIO(sound))[0]))
            if not re.search(r"\w", text):
                raise ActionError("I couldn't make out any words in that")
        except Exception as e:
            self._send(text=f"Sorry, {explain(e)}")
            return
        self._send(text=f"I heard: {text[:500]}")
        await self._run(text)

    async def _download(self, place: str) -> bytes:
        """The address holds the bot token, so errors must never carry it."""
        try:
            async with httpx.AsyncClient(timeout=40, verify=trusted()) as web:
                r = await web.get(f"https://api.telegram.org/file/bot{get_secret('TELEGRAM_BOT_TOKEN')}/{place}")
                r.raise_for_status()
                return r.content
        except httpx.HTTPError as e:
            raise ActionError(f"I couldn't fetch that from Telegram ({type(e).__name__})") from None

    async def _run(self, text: str):
        reply = await self.on_command(text[:2000], "remote")
        await self._call("sendMessage", chat_id=self.me, text=(reply or "Done.")[:4000])

    def _send(self, **params):
        async def go():
            try:
                return await self._call("sendMessage", chat_id=self.me, **params)
            except ActionError as e:
                self.bus.publish("error", {"message": f"The phone link has a problem: {e}."}, self.name)
        return self.bus.spawn(go())

    def _on_confirm(self, _t, event):
        if event.get("source") == "remote":  # everything else is asked at the PC first
            self._ask(event)

    def _ask(self, event) -> bool:
        """Put a question to the paired phone. False if there is none."""
        if not self.me or not self.cfg["remote"]["enabled"] and event.get("source") != "remote":
            return False
        if event["id"] not in self.shown:
            self.shown[event["id"]] = 1
            paths = event["args"].get("path")
            every = "\n" + "\n".join(p[-180:] for p in map(str, paths)) if isinstance(paths, list) and len(paths) > 1 else ""  # no yes to something not shown
            self._send(text=f"{event['question']}?{every}"[:4000], reply_markup={"inline_keyboard": [[
                {"text": "Yes, do it", "callback_data": f"y:{event['id']}"}, {"text": "No", "callback_data": f"n:{event['id']}"}]]})
        return True

    def _on_reply(self, _t, event):
        """A long job is done, and they may have left the PC long ago."""
        if event.get("took", 0) > LONG and event.get("source") != "remote" and self.me and self.cfg["remote"]["enabled"]:
            self._send(text=f"Done with: {event['asked'][:200]}\n\n{'It is on the screen of your PC.' if event.get('private') else event['text']}"[:4000])

    def _on_confirm_done(self, _t, event):
        if self.shown.pop(event["id"], None):
            self._send(text="Right, doing it." if event["approved"] else "Left alone.")

    def _on_alert(self, _t, event):
        if (event["level"] == "critical" or event.get("phone")) and self.me and self.cfg["remote"]["enabled"] and not self.bus.guard.halted:
            self._send(text=f"{event['title']}. {event['message']}"[:1000])

    def _on_halted(self, _t, event):
        if event["halted"] and self.poll:
            self.poll.cancel()

    @action(Tier.MODIFY, "Pair a phone so it can control this PC through your Telegram bot", ask=True)
    def remote_pair(self):
        if not get_secret("TELEGRAM_BOT_TOKEN"):
            raise ActionError("I need a Telegram bot token first. In Telegram, message BotFather, send /newbot, and paste the token into Settings")
        self.code, self.code_until, self.wrong = f"{secrets.randbelow(10**6):06d}", time.time() + 300, 0
        self.bus.publish("pairing", {"code": self.code, "until": self.code_until}, self.name)
        return f"Open your bot in Telegram and send it this code: {self.code}. It works for five minutes."

    @action(Tier.MODIFY, "Disconnect the phone and stop remote control")
    def remote_off(self):
        self.code, self.code_until = "", 0.0
        self.cfg.update_from({"remote": {"enabled": False, "chat_id": 0}})
        return "The phone link is off."
