"""Home agent: scenes such as "Good evening", the morning brief, and Home Assistant when it is set up."""
import asyncio
import os
import re
import time
from xml.etree import ElementTree

import httpx

from ..bus import Agent, ActionError, Denied, Tier, action
from ..config import get_secret, trusted
from ..persona import greeting
from ..plain import explain


def headlines(xml: bytes, count: int) -> list[str]:
    if b"<!DOCTYPE" in xml[:2000] or b"<!ENTITY" in xml[:5000]:
        raise ValueError("unexpected feed format")
    return [t.strip() for t in (i.findtext("title") or "" for i in ElementTree.fromstring(xml).iter("item")) if t.strip()][:count]


class HomeAgent(Agent):
    name = "home"
    runner = None  # async (text): runs a request through the orchestrator

    async def start(self):
        self.bus.spawn(self._daily(), guard_exempt=True)

    async def _daily(self):
        """The morning brief, unasked, at the time picked in Settings."""
        done = ""
        while True:
            today, now = time.strftime("%Y-%m-%d"), time.strftime("%H:%M")
            if self.cfg["brief"]["daily_at"] == now and done != today and self.runner and not self.bus.guard.halted:
                done = today
                self.bus.spawn(self.runner("brief me"))
            await asyncio.sleep(20)

    # -- Home Assistant (optional) ---------------------------------------------------------
    def _assistant(self, method, path, **kw):
        url, token = self.cfg["home"]["url"].rstrip("/"), get_secret("HOME_ASSISTANT_TOKEN")
        if not url or not token:
            raise ActionError("Home Assistant isn't set up. Add its address and token in Settings if you have one")
        r = httpx.request(method, f"{url}/api/{path}", headers={"Authorization": f"Bearer {token}"}, timeout=10, **kw, verify=trusted())
        if r.status_code >= 400:
            raise ActionError("Home Assistant didn't accept that. Check the token in Settings")
        return r.json()

    @action(Tier.READ, "List smart home devices and their state (Home Assistant)", untrusted=True, filter="str?:light, switch, climate or part of a name")
    def home_list(self, filter=""):
        rows = [f"{s['attributes'].get('friendly_name', s['entity_id'])} [{s['entity_id']}]: {s['state']}" for s in self._assistant("GET", "states")
                if s["entity_id"].split(".")[0] in ("light", "switch", "climate", "fan", "cover", "media_player", "scene", "lock")]
        return "\n".join(r for r in rows if filter.lower() in r.lower())[:4000] or "No matching devices."

    @action(Tier.MODIFY, "Control a smart home device (Home Assistant): lights, switches, fans, scenes", ask=True,
            device="str:entity id such as light.desk, or all lights", state="str:on, off or toggle", brightness="int?:0-100 for lights")
    def home_control(self, device, state, brightness=None):
        device = "all" if device.lower() in ("all lights", "the lights", "lights", "all") else device
        if device != "all" and not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", device):
            found = [s["entity_id"] for s in self._assistant("GET", "states")
                     if device.lower() in str(s["attributes"].get("friendly_name", "")).lower()]
            if len(found) != 1:
                raise ActionError(f"I found {len(found) or 'no'} devices called {device}")
            device = found[0]
        verb = {"on": "turn_on", "off": "turn_off", "toggle": "toggle"}.get(state.lower())
        if not verb:
            raise ValueError("say on, off or toggle")
        data = {"entity_id": device} | ({"brightness_pct": max(1, min(100, brightness))} if brightness is not None and verb == "turn_on" else {})
        self._assistant("POST", f"services/{'light' if device == 'all' else device.split('.')[0]}/{verb}", json=data)
        return f"{'The lights are' if device == 'all' else device.split('.')[1].replace('_', ' ').capitalize() + ' is'} {state.lower()}."

    # -- scenes ------------------------------------------------------------------------------
    @action(Tier.MODIFY, "Set up a scene such as 'good evening': lights, music, focus mode and files to open", name="str:scene name",
            lights="str?:on or off", music="str?:what to play", focus="bool?:quiet notifications", open="list?:files, folders, apps or sites to open")
    def scene_save(self, name, lights="", music="", focus=False, open=None):
        self.cfg["scenes"][name.lower().strip()] = {"lights": lights.lower(), "music": music, "focus": focus, "open": [str(o) for o in open or []][:10]}
        self.cfg.save()
        return f"Saved. Say '{name}' and I'll set it up."

    @action(Tier.MODIFY, "Run a scene such as 'good evening'", composite=True, timeout=180, name="str:scene name")
    async def scene_run(self, name, ctx=None):
        scene = self.cfg["scenes"].get(name.lower().strip())
        if scene is None:
            raise ActionError(f"I don't have a scene called {name}")
        done, missed = [], []

        async def step(label, action_name, **args):
            try:
                await self.bus.request(action_name, args, src=self.name, ctx=ctx)
                done.append(label)
            except Denied:
                missed.append(f"left {label} alone")
            except (ActionError, ValueError, OSError) as e:
                missed.append(explain(e).rstrip(".").lower() if "set up" not in str(e) else "")

        if scene["lights"] and self.cfg["home"]["url"]:
            await step("the lights", "home_control", device="all lights", state=scene["lights"])
        if scene["focus"]:
            await step("focus mode", "focus_mode")
        for item in scene["open"]:
            kind = "file_open" if re.search(r"[\\/:]|\.\w{2,5}$", item) and not item.startswith("http") else "open_website" if "." in item else "app_launch"
            await step(os.path.basename(item) or item, kind, **{{"file_open": "path", "open_website": "url", "app_launch": "name"}[kind]: item})
        if scene["music"]:
            await step("the music", "play", query=scene["music"])
        hello = greeting(self.cfg, time.localtime().tm_hour) if name.lower().startswith("good ") else f"{name.capitalize()} is set."
        extra = f" I've sorted {' and '.join(done)}." if done else ""
        problems = " ".join(m[:1].upper() + m[1:] + "." for m in missed if m)
        if not done and not problems and not any((scene["music"], scene["open"], scene["focus"])):
            extra = " There's nothing in this scene yet. Tell me what you'd like it to open or play."
        return f"{hello}{extra} {problems}".strip()

    @action(Tier.MODIFY, "Open Windows focus settings, to quiet notifications")
    def focus_mode(self):
        os.startfile("ms-settings:quiethours")  # shortcut: Windows has no public switch for this, so its page is opened
        return "I've opened Focus. One click and it's quiet."

    # -- the morning brief ------------------------------------------------------------------------
    @action(Tier.READ, "News headlines", untrusted=True, count="int?:how many")
    def news(self, count=5):
        out = []
        for feed in self.cfg["brief"]["feeds"][:4]:
            if not str(feed).startswith("https://"):
                continue
            out += headlines(httpx.get(feed, timeout=10, follow_redirects=True, verify=trusted()).raise_for_status().content[:2_000_000], count)
        return "\n".join(out[:max(1, min(count, 15))]) or "No headlines right now."

    @action(Tier.READ, "Morning brief: calendar, weather, news, unread mail and PC status together", composite=True, timeout=90, untrusted=True)
    async def morning_brief(self, ctx=None):
        async def get(name, **args):
            try:
                return str(await self.bus.request(name, args, src=self.name, ctx=ctx))
            except Exception as e:
                return e

        calendar, weather, news, mail, status = await asyncio.gather(get("calendar_list", count=6, days=7), get("weather", today_only=True), get("news", count=3),
                                                                     get("mail_search", query="is:unread is:important newer_than:2d", count=4), get("system_status"))
        if not self.cfg["city"]:
            weather = ValueError("no city set")
        off = []

        def part(value, missing):
            if isinstance(value, Exception):
                off.append(missing)
                return ""
            return value

        if isinstance(mail, str) and not mail.startswith("No "):
            mail = "\n".join(re.sub(r" <[^>]*>:", ":", line.split(" | ")[0], count=1) for line in mail.splitlines())  # who and what is enough here
        cards = {"Calendar": part(calendar, "calendar"), "Weather": part(weather, "weather"), "News": part(news, "news"),
                 "Priority mail": part(mail, "mail"), "This PC": part(status, "system status")}
        self.bus.publish("brief", {"cards": {k: v for k, v in cards.items() if v}, "missing": off}, self.name)
        hour = 8 if ctx and "morning" in ctx.user_text.lower() else time.localtime().tm_hour  # whoever says good morning at 3 am means it
        words = [greeting(self.cfg, hour).split(". ")[0] + ". It's " + time.strftime("%A, %#d %B") + "."]
        if v := cards["Calendar"]:
            events = v.splitlines()
            words.append("Nothing on the calendar this week." if v.startswith("Nothing") else
                         ("One thing on the calendar this week: " if len(events) == 1 else f"{len(events)} things on the calendar this week. First up, ")
                         + events[0].replace(": ", ", ", 1) + ".")
        if todo := self.bus.db.query("SELECT text FROM todos WHERE done IS NULL ORDER BY id"):
            words.append(f"On your list: {todo[0]['text']}" + (f", and {len(todo) - 1} more." if len(todo) > 1 else "."))
        if v := cards["Weather"]:
            words.append(v.split(", humidity")[0] + ".")
        if v := cards["Priority mail"]:
            words.append("No priority mail." if v.startswith("No ") else "One priority message is waiting." if "\n" not in v else f"{len(v.splitlines())} priority messages are waiting.")
        if v := cards["News"]:
            words.append("In the news: " + "; ".join(v.splitlines()[:3]) + ".")
        if v := cards["This PC"]:
            words.append(v.split(". ")[0] + ".")
        if off:
            words.append(f"I left out {' and '.join(off)}, because {'it is' if len(off) == 1 else 'they are'} not set up.")
        return " ".join(words)
