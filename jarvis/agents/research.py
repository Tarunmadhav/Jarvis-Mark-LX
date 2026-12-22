"""Research agents: web search, page reading, weather."""
import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from ..bus import Agent, ActionError, Tier, action
from ..config import get_secret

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


def duckduckgo(query: str, count: int) -> list[dict]:
    from ddgs import DDGS
    return [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
            for r in DDGS(timeout=10).text(query, max_results=count)]


def brave(query: str, count: int, key: str) -> list[dict]:
    r = httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": query, "count": count},
                  headers={"X-Subscription-Token": key, "Accept": "application/json"}, timeout=10)
    r.raise_for_status()
    return [{"title": x["title"], "url": x["url"], "snippet": x.get("description", "")}
            for x in r.json().get("web", {}).get("results", [])]


def show(results: list[dict], ctx) -> str:
    if ctx:
        ctx.urls.update(r["url"] for r in results)
    return "\n\n".join(f"{r['title']}\n{r['url']}\n{r['snippet'][:300]}" for r in results) or "No results."


class ResearchAgent(Agent):
    name = "research"

    @action(Tier.READ, "Search the web", untrusted=True, query="str:search terms", count="int?:number of results")
    def web_search(self, query, count=5, ctx=None):
        key, count = get_secret("BRAVE_API_KEY"), max(1, min(count, 10))
        return show(brave(query, count, key) if key else duckduckgo(query, count), ctx)

    @action(Tier.READ, "Read the text of a web page", untrusted=True, egress=True, timeout=40, url="str:full address")
    def web_read(self, url):
        with httpx.Client(headers=UA, timeout=15, follow_redirects=False) as http:
            for _ in range(5):
                check_public(url)
                with http.stream("GET", url) as r:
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

    @action(Tier.READ, "Current weather for a city (needs an OpenWeatherMap key)", city="str?:city name")
    def weather(self, city=""):
        key, city = get_secret("OPENWEATHER_API_KEY"), city or self.cfg["city"]
        if not key:
            raise ActionError("weather is off: no OpenWeatherMap key. Add it in Settings or run setup.")
        if not city:
            raise ValueError("which city? Set a default city in Settings")
        r = httpx.get("https://api.openweathermap.org/data/2.5/weather",
                      params={"q": city, "units": "metric", "appid": key}, timeout=10)
        if r.status_code == 404:
            raise ActionError(f"unknown city '{city}'")
        if r.status_code != 200:
            raise ActionError(f"weather service returned {r.status_code}")
        d = r.json()
        return (f"{d['name']}: {d['weather'][0]['description']}, {d['main']['temp']:.0f}°C, feels like "
                f"{d['main']['feels_like']:.0f}°C, humidity {d['main']['humidity']}%, wind {d['wind']['speed']} m/s")


class BackupSearchAgent(Agent):
    """Second provider of web_search: the bus reassigns here when the primary keeps failing."""
    name = "research-backup"

    @action(Tier.READ, "Search the web", untrusted=True, query="str:search terms", count="int?:number of results")
    def web_search(self, query, count=5, ctx=None):
        return show(duckduckgo(query, max(1, min(count, 10))), ctx)
