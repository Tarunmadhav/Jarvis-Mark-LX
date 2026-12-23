"""Media agent: websites, YouTube, Spotify and the media keys that every player listens to."""
import json
import os
import re
import shutil
from urllib.parse import quote, urlsplit

import httpx
import win32api
import win32con

from ..bus import Agent, ActionError, Tier, action
from ..config import trusted

SITES = {"youtube": "youtube.com", "google": "google.com", "gmail": "mail.google.com", "calendar": "calendar.google.com",
         "google calendar": "calendar.google.com", "drive": "drive.google.com", "google drive": "drive.google.com",
         "maps": "google.com/maps", "google maps": "google.com/maps", "whatsapp": "web.whatsapp.com", "instagram": "instagram.com",
         "facebook": "facebook.com", "twitter": "x.com", "x": "x.com", "linkedin": "linkedin.com", "github": "github.com",
         "reddit": "reddit.com", "netflix": "netflix.com", "amazon": "amazon.in", "flipkart": "flipkart.com", "spotify": "open.spotify.com",
         "chatgpt": "chatgpt.com", "claude": "claude.ai", "wikipedia": "wikipedia.org", "hotstar": "hotstar.com", "prime video": "primevideo.com",
         "stack overflow": "stackoverflow.com", "outlook": "outlook.live.com", "onedrive": "onedrive.live.com", "news": "bbc.com/news",
         "coursera": "coursera.org", "udemy": "udemy.com", "edx": "edx.org", "khan academy": "khanacademy.org"}
KEYS = {"play": win32con.VK_MEDIA_PLAY_PAUSE, "pause": win32con.VK_MEDIA_PLAY_PAUSE, "toggle": win32con.VK_MEDIA_PLAY_PAUSE,
        "next": win32con.VK_MEDIA_NEXT_TRACK, "previous": win32con.VK_MEDIA_PREV_TRACK, "stop": 0xB2}
BROWSERS = {"chrome": "chrome.exe", "edge": "msedge.exe", "firefox": "firefox.exe", "brave": "brave.exe"}
SAME = {"resume": "play", "unpause": "play", "continue": "play", "skip": "next", "back": "previous"}


def site_for(name: str) -> str:
    """A web address for a site's everyday name, or nothing."""
    n = re.sub(r"^the | (?:website|site|page)$", "", name.lower().strip())
    if n in SITES:
        return "https://" + SITES[n]
    return "https://" + n if re.fullmatch(r"(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?", n) else ""


async def playing() -> bool | None:
    """Is anything playing right now? None when no player is open."""
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    session = (await Manager.request_async()).get_current_session()
    return None if session is None else session.get_playback_info().playback_status == 4


class MediaAgent(Agent):
    name = "media"

    @action(Tier.MODIFY, "Open a website in the browser; also a web search page", egress=True, url="str:address or everyday name of the site",
            browser="str?:chrome, edge, firefox or brave; leave out for the usual one")
    def open_website(self, url, browser=""):
        address = site_for(url) or url.strip()
        if not re.match(r"https?://", address, re.I):
            address = "https://www.google.com/search?q=" + quote(address)
        if urlsplit(address).scheme not in ("http", "https") or not urlsplit(address).hostname:
            raise ValueError("that isn't a web address")
        if browser:
            if browser.lower() not in BROWSERS:
                raise ValueError("I can use Chrome, Edge, Firefox or Brave")
            try:  # the address becomes part of a command line, so nothing in it may end the argument
                os.startfile(BROWSERS[browser.lower()], arguments=re.sub(r"[^\w\-.~:/?#@!$&()*+,;=%\[\]]", lambda m: quote(m[0]), address))
            except FileNotFoundError:
                raise ActionError(f"{browser.title()} isn't installed here")
        else:
            os.startfile(address)
        return f"Right, opening {urlsplit(address).hostname.removeprefix('www.')}."

    @action(Tier.MODIFY, "Play a song, artist, video or playlist on YouTube or Spotify", timeout=30, query="str:what to play",
            service="str?:youtube or spotify, default youtube")
    def play(self, query, service="youtube"):
        if "spotify" in service.lower():
            if not shutil.which("spotify") and not self._registered("spotify"):
                raise ActionError("Spotify isn't installed here. I can play it on YouTube instead")
            os.startfile("spotify:search:" + quote(query))
            return f"I've brought up {query} in Spotify. Press play on the one you want."
        page = httpx.get("https://www.youtube.com/results", params={"search_query": query}, timeout=12, follow_redirects=True,
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept-Language": "en"},
                         cookies={"SOCS": "CAI"}, verify=trusted()).text
        hit = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', page, re.S)
        if not hit:  # shortcut: relies on the page's current layout, falls back to the results page
            os.startfile("https://www.youtube.com/results?search_query=" + quote(query))
            return f"I've pulled up {query} on YouTube. Take your pick."
        os.startfile(f"https://www.youtube.com/watch?v={hit[1]}")
        title = re.sub(r"\s*[\[(|].*$", "", json.loads(f'"{hit[2]}"')).strip()
        return f"Playing {title or query}."

    @staticmethod
    def _registered(scheme: str) -> bool:
        import winreg
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, scheme))
            return True
        except OSError:
            return False

    @action(Tier.MODIFY, "Play, pause, skip, go back or stop whatever is playing in any app", operation="str:play, pause, next, previous or stop")
    async def media_control(self, operation):
        op = SAME.get(operation.lower().strip(), operation.lower().strip())
        if op not in KEYS:
            raise ValueError("say play, pause, next, previous or stop")
        state = await playing()
        if state is None:
            raise ActionError("nothing is open that plays music or video")
        if (op == "play" and state) or (op in ("pause", "stop") and not state):
            return "It's already playing." if state else "It's already paused."
        win32api.keybd_event(KEYS[op], 0, 0, 0)
        win32api.keybd_event(KEYS[op], 0, win32con.KEYEVENTF_KEYUP, 0)
        return {"play": "Playing.", "pause": "Paused.", "next": "Next one.", "previous": "Back one.", "stop": "Stopped."}.get(op, "Done.")
