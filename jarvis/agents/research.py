"""Research agents: web search, page reading, weather."""
import ipaddress
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.request import getproxies

import httpx

from ..bus import Agent, ActionError, Tier, action
from ..config import get_secret, trusted

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) assistant/1.0"}


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "template"}

    def __init__(self):
        super().__init__()
        self.depth, self.parts = 0, []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        elif tag in ("p", "br", "div", "li", "tr", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if not self.depth and data.strip():
            self.parts.append(data.strip() + " ")


def html_to_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    return "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())


def check_public(url: str) -> None:
    """Refuse anything that is not a public web address (localhost, LAN, cloud metadata, file:)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ActionError("only http and https addresses can be read")
    for info in socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise ActionError(f"{parts.hostname} is a private or local address")


def free_search(query: str, count: int) -> list[dict]:
    """Free sources each come back empty or slow now and then, so ask them together and take the first good answer."""
    from ddgs import DDGS

    def ask(source):
        found = DDGS(timeout=10).text(query, max_results=count, backend=source)
        # some sources give links that only work on their own page
        return [{"title": r.get("title", ""), "url": r["href"], "snippet": r.get("body", "")} for r in found if r.get("href", "").startswith("http")]

    pool = ThreadPoolExecutor(3)
    try:
        for job in as_completed([pool.submit(ask, source) for source in ("yahoo", "bing", "auto")]):
            if not job.exception() and job.result():
                return job.result()
        return []
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def brave(query: str, count: int, key: str) -> list[dict]:
    r = httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": count},
                  headers={"X-Subscription-Token": key, "Accept": "application/json"}, timeout=10, verify=trusted())
    r.raise_for_status()
    return [{"title": x["title"], "url": x["url"], "snippet": x.get("description", "")}
            for x in r.json().get("web", {}).get("results", [])]


def show(results: list[dict], ctx) -> str:
    if ctx:
        ctx.urls.update(r["url"] for r in results)
    return "\n\n".join(f"{r['title']}\n{r['url']}\n{r['snippet'][:300]}" for r in results) or "No results."


class ResearchAgent(Agent):
    name = "research"
    _places, _finding, _found_at = {}, threading.Lock(), 0.0  # where each city is, so that each is looked up once

    @action(Tier.READ, "Search the web", untrusted=True, query="str:search terms", count="int?:number of results")
    def web_search(self, query, count=5, ctx=None):
        key, count = get_secret("BRAVE_API_KEY"), max(1, min(count, 10))
        return show(brave(query, count, key) if key else free_search(query, count), ctx)

    @action(Tier.READ, "Read the text of a web page", untrusted=True, egress=True, timeout=40, url="str:full address")
    def web_read(self, url):
        with httpx.Client(headers=UA, timeout=15, follow_redirects=False, verify=trusted()) as http:
            for _ in range(5):
                check_public(url)
                with http.stream("GET", url) as r:
                    peer = r.extensions["network_stream"].get_extra_info("server_addr")
                    if peer and not getproxies() and not ipaddress.ip_address(peer[0]).is_global:  # the name was looked up again and now leads here
                        raise ActionError("that page is on a private or local address")
                    if r.is_redirect:
                        url = urljoin(url, r.headers["location"])
                        continue
                    r.raise_for_status()
                    kind = r.headers.get("content-type", "")
                    if not any(t in kind for t in ("text", "json", "xml")):
                        raise ActionError(f"not a readable page ({kind or 'unknown type'})")
                    body = b""
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > 2_000_000:
                            break
                    text = body.decode(r.encoding or "utf-8", errors="replace")
                    return (html_to_text(text) if "html" in kind else text)[:8000]
        raise ActionError("too many redirects")

    @action(Tier.READ, "Convert money from one currency to another at today's rate", amount="num:how much", source="str:three-letter code, like USD", target="str:three-letter code, like INR")
    def currency_convert(self, amount, source, target):
        a, b = source.strip().upper(), target.strip().upper()
        if not (re.fullmatch("[A-Z]{3}", a) and re.fullmatch("[A-Z]{3}", b)):
            raise ValueError("use the three-letter codes, like USD and INR")
        r = httpx.get("https://api.frankfurter.dev/v1/latest", params={"base": a, "symbols": b}, timeout=10, verify=trusted())
        rate = r.json().get("rates", {}).get(b) if r.status_code == 200 else 1 if a == b else None
        if not rate:
            raise ActionError(f"I have no rate from {a} to {b}")
        return f"{amount:,.2f} {a} is {amount * rate:,.2f} {b}, at the rate of {r.json().get('date', 'today')}."

    @action(Tier.READ, "Get the weather for a city or region: now, today and each day of the coming week", city="str?:its name; leave out for the user's own city",
            today_only="bool?:leave out the coming days")
    def weather(self, city="", today_only=False):
        key, city = get_secret("OPENWEATHER_API_KEY"), city or self.cfg["city"]
        if not city:
            return "For which city? You can also set your own in Settings, under General."
        if not key or not today_only:
            return self._forecast(city, 2 if today_only else 8)
        r = httpx.get("https://api.openweathermap.org/data/2.5/weather",
                      params={"q": city, "units": "metric", "appid": key}, timeout=10, verify=trusted())
        if r.status_code == 404:
            raise ActionError(f"unknown city '{city}'")
        if r.status_code != 200:
            raise ActionError(f"weather service returned {r.status_code}")
        d = r.json()
        return (f"{d['name']}: {d['weather'][0]['description']}, {d['main']['temp']:.0f}°C, feels like "
                f"{d['main']['feels_like']:.0f}°C, humidity {d['main']['humidity']}%, wind {d['wind']['speed']} m/s")

    def _forecast(self, city, days):
        """Open-Meteo and OpenStreetMap: free and without a key, for personal use."""
        def get(url, **params):
            r = httpx.get(url, params=params, timeout=10, verify=trusted(), headers={"User-Agent": "desktop-assistant/1.0"})
            if r.status_code != 200:
                raise ActionError(f"weather service returned {r.status_code}")
            return r.json()
        with self._finding:
            if city.lower() not in self._places:
                time.sleep(max(0, self._found_at + 1 - time.monotonic()))  # they allow one search a second
                self._found_at = time.monotonic()
                found = get("https://nominatim.openstreetmap.org/search", q=city, format="jsonv2", limit=1, **{"accept-language": "en"})
                if not found:
                    raise ActionError(f"unknown city '{city}'")
                parts = found[0]["display_name"].split(", ")
                self._places[city.lower()] = ", ".join(dict.fromkeys((parts[0], parts[-1]))), found[0]["lat"], found[0]["lon"]
            place, lat, lon = self._places[city.lower()]
        d = get("https://api.open-meteo.com/v1/forecast", latitude=lat, longitude=lon, timezone="auto", forecast_days=days,
                current="temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
                daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max")
        now, day = d["current"], d["daily"]
        lines = [f"{place} now: {sky(now['weather_code'])}, {now['temperature_2m']:.0f}°C, feels like {now['apparent_temperature']:.0f}°C, "
                 f"humidity {now['relative_humidity_2m']}%, wind {now['wind_speed_10m']:.0f} km/h."]
        for i, date in enumerate(day["time"]):
            name = ("Today", "Tomorrow")[i] if i < 2 else f"{datetime.fromisoformat(date):%A}"
            lines.append(f"{name}: {sky(day['weather_code'][i])}, {day['temperature_2m_min'][i]:.0f} to {day['temperature_2m_max'][i]:.0f}°C, "
                         f"chance of rain {day['precipitation_probability_max'][i] or 0}%.")
        return " ".join(lines)


def sky(code: int) -> str:
    """The weather codes of the World Meteorological Organization, in words."""
    return next(words for top, words in SKY if code <= top)


SKY = ((0, "clear"), (2, "partly cloudy"), (3, "cloudy"), (48, "fog"), (57, "drizzle"), (67, "rain"), (77, "snow"), (82, "rain showers"), (86, "snow showers"), (99, "thunderstorms"))


class BackupSearchAgent(Agent):
    """Second provider of web_search: the bus reassigns here when the primary keeps failing."""
    name = "research-backup"

    @action(Tier.READ, "Search the web", untrusted=True, query="str:search terms", count="int?:number of results")
    def web_search(self, query, count=5, ctx=None):
        return show(free_search(query, max(1, min(count, 10))), ctx)
