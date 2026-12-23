"""Gmail and Google Calendar over REST. OAuth tokens live in Windows Credential Manager."""
import base64
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime

import httpx

from ..bus import Agent, ActionError, Tier, action
from ..config import get_secret, set_secret, trusted
from ..plain import explain

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.compose",
          "https://www.googleapis.com/auth/calendar.events", "https://www.googleapis.com/auth/drive.metadata.readonly"]
DRIVE = "https://www.googleapis.com/drive/v3/files"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def sign_in(client_id: str = "", client_secret: str = "") -> str:
    """Browser consent, proven against Gmail. Blank arguments reuse the saved client, so a retry is one click."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    client_id = client_id or get_secret("GOOGLE_CLIENT_ID")
    client_secret = client_secret or get_secret("GOOGLE_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise ActionError("I need both the client ID and the client secret")
    set_secret("GOOGLE_CLIENT_ID", client_id)  # kept even if consent fails
    set_secret("GOOGLE_CLIENT_SECRET", client_secret)
    flow = InstalledAppFlow.from_client_config({"installed": {
        "client_id": client_id, "client_secret": client_secret, "redirect_uris": ["http://localhost"],
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token"}}, SCOPES)
    # prompt=consent makes Google hand out a refresh token again on a second attempt
    creds = flow.run_local_server(port=0, timeout_seconds=180, open_browser=True, prompt="consent")
    httpx.get(f"{GMAIL}/profile", headers={"Authorization": f"Bearer {creds.token}"}, timeout=15, verify=trusted()).raise_for_status()
    set_secret("GOOGLE_REFRESH_TOKEN", creds.refresh_token)
    return creds.refresh_token


def why_sign_in_failed(e: Exception) -> str:
    text = f"{type(e).__name__}: {e}"
    if "WSGITimeout" in text:
        return ("I didn't hear back from Google in three minutes. If the page said access was blocked, open Google "
                "Cloud, go to the OAuth consent screen, add your own email under Test users, and try again.")
    if "access_denied" in text or "AccessDenied" in text:
        return ("Google said no. If you didn't press Cancel, add your own email under Test users on the OAuth "
                "consent screen, then try again.")
    if "Scope has changed" in text:
        return "Some permissions were left unticked. Try again and tick every box on Google's page."
    if "invalid_client" in text:
        return "Google didn't accept the client ID or secret. Please copy both again."
    if "client ID and the client secret" in text:
        return "Google isn't set up yet. Open Settings, then Other keys, and I'll walk you through it."
    if "403" in text:
        return ("You signed in, but Google blocked Gmail. In Google Cloud, switch on the Gmail API and the "
                "Google Calendar API, then try again.")
    return "Google sign-in didn't work. " + explain(e)


def body_text(part: dict) -> str:
    """The readable text of a message, from however deep it is nested."""
    if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(part["body"]["data"] + "==").decode("utf-8", "replace")
    return "\n".join(filter(None, map(body_text, part.get("parts", []))))


def when(day: date, at: datetime | None = None) -> str:
    """'Tomorrow at 3:30 pm', the way a person says it."""
    ahead = (day - date.today()).days
    name = {-1: "Yesterday", 0: "Today", 1: "Tomorrow"}.get(ahead) or f"{day:%A} {day.day} {day:%B}" + (f" {day.year}" if abs(ahead) > 300 else "")
    return name + (at.strftime(" at %I:%M %p").replace(" 0", " ").replace(":00", "").lower() if at else "")


class GoogleAgent(Agent):
    name = "google"
    _token = ("", 0.0)

    def _headers(self) -> dict:
        token, expires = self._token
        if time.time() > expires - 60:
            fields = {k: get_secret(f"GOOGLE_{k.upper()}") for k in ("client_id", "client_secret", "refresh_token")}
            if not all(fields.values()):
                raise ActionError("Gmail and Calendar aren't set up yet. Open Settings, then Other keys, and sign in with Google")
            r = httpx.post("https://oauth2.googleapis.com/token", data={**fields, "grant_type": "refresh_token"}, timeout=15, verify=trusted())
            if r.status_code != 200:
                raise ActionError("Your Google sign-in has expired. Open Settings, then Other keys, and sign in again")
            token = r.json()["access_token"]
            self._token = (token, time.time() + r.json().get("expires_in", 3600))
        return {"Authorization": f"Bearer {token}"}

    def _api(self, method, url, **kw) -> dict:
        r = httpx.request(method, url, headers=self._headers(), timeout=20, **kw, verify=trusted())
        if r.status_code >= 400:
            raise ActionError("Google refused that request. Check the Gmail and Calendar APIs are switched on, "
                              f"or sign in again (code {r.status_code})")
        return r.json()

    @action(Tier.READ, "List recent or matching emails", untrusted=True, query="str?:Gmail search, default is:unread",
            count="int?:how many")
    def mail_search(self, query="is:unread", count=5):
        found = self._api("GET", f"{GMAIL}/messages", params={"q": query, "maxResults": max(1, min(count, 15))})

        def line(m):
            d = self._api("GET", f"{GMAIL}/messages/{m['id']}",
                           params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
            h = {x["name"]: x["value"] for x in d["payload"]["headers"]}
            name, address = parseaddr(h.get("From", ""))
            try:
                sent = parsedate_to_datetime(h.get("Date", "")).astimezone()
                sent = when(sent.date(), sent)
            except ValueError:
                sent = "no date"
            who = f"{name or address} <{address}>: {h.get('Subject', '(no subject)')}".replace("|", "-")
            text = f"{who} | {sent} | {d.get('snippet', '')[:150]}"
            return " ".join(text.split()) + f" [id {m['id']}]"

        messages = found.get("messages", [])
        with ThreadPoolExecutor(5) as pool:
            return "\n".join(pool.map(line, messages)) or "No matching mail."

    @action(Tier.READ, "Read one email in full, to summarise it or answer it", untrusted=True, id="str:the id shown by mail_search")
    def mail_read(self, id):
        if not id.isalnum():
            raise ValueError("that isn't an email id")
        d = self._api("GET", f"{GMAIL}/messages/{id}", params={"format": "full"})
        h = {x["name"]: x["value"] for x in d["payload"]["headers"]}
        return f"From {h.get('From')}, {h.get('Date')}. Subject: {h.get('Subject')}\n{(body_text(d['payload']) or d.get('snippet', ''))[:5000]}"

    @staticmethod
    def _message(to, subject, body) -> dict:
        msg = EmailMessage()
        msg["To"], msg["Subject"] = to, subject
        msg.set_content(body)
        return {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}

    @action(Tier.MODIFY, "Write an email and leave it in Gmail's drafts, without sending it", to="str:recipient", subject="str:subject", body="str:message")
    def mail_draft(self, to, subject, body):
        self._api("POST", f"{GMAIL}/drafts", json={"message": self._message(to, subject, body)})
        return f"The draft to {to} is in your Gmail."

    @action(Tier.DESTRUCTIVE, "Send an email (from the user's Gmail, cannot be undone)", to="str:recipient",
            subject="str:subject", body="str:message")
    def mail_send(self, to, subject, body):
        self._api("POST", f"{GMAIL}/messages/send", json=self._message(to, subject, body))
        return f"Sent to {to}."

    @action(Tier.READ, "Find files in Google Drive by name", untrusted=True, name="str:part of the file name", count="int?:how many")
    def drive_search(self, name, count=8):
        safe = name.replace("\\", "").replace("'", "")
        found = self._api("GET", DRIVE, params={"q": f"name contains '{safe}' and trashed = false", "pageSize": max(1, min(count, 20)),
                                                "fields": "files(name,modifiedTime,webViewLink)", "orderBy": "modifiedTime desc"})
        return "\n".join(f"{f['name']} (changed {f['modifiedTime'][:10]}) {f.get('webViewLink', '')}" for f in found.get("files", [])) or "Nothing in Drive matches that."

    @action(Tier.MODIFY, "Sign in to Google again, for Gmail, Calendar and Drive (opens the browser)", ask=True, timeout=200)
    def google_connect(self):
        try:
            self._token = ("", 0.0)
            self._headers()
            return "You're already signed in to Google. To use another account, open Settings, then Other keys."
        except ActionError:
            pass  # not signed in, or it has expired
        try:
            sign_in()
        except Exception as e:
            raise ActionError(why_sign_in_failed(e)) from e
        self._token = ("", 0.0)
        return "You're signed in to Google."

    @action(Tier.READ, "List upcoming calendar events", untrusted=True, count="int?:how many", days="int?:only this many days ahead")
    def calendar_list(self, count=8, days=0):
        now = datetime.now(timezone.utc)
        until = {"timeMax": (now + timedelta(days=min(days, 366))).isoformat()} if days > 0 else {}
        data = self._api("GET", CALENDAR, params={"timeMin": now.isoformat(), "singleEvents": True, "orderBy": "startTime",
                                                  "maxResults": max(1, min(count, 25)), **until})

        def line(e):
            start = e["start"]
            at = datetime.fromisoformat(start["dateTime"]).astimezone() if "dateTime" in start else None
            return f"{when(at.date() if at else date.fromisoformat(start['date']), at)}: {e.get('summary', '(no title)')}"

        return "\n".join(map(line, data.get("items", []))) or (f"Nothing in the next {days} days." if days > 0 else "Nothing upcoming.")

    @action(Tier.MODIFY, "Add a calendar event", title="str:event title", start="str:YYYY-MM-DDTHH:MM local",
            end="str:YYYY-MM-DDTHH:MM local")
    def calendar_add(self, title, start, end):
        iso = lambda s: datetime.fromisoformat(s).astimezone().isoformat()
        self._api("POST", CALENDAR, json={"summary": title, "start": {"dateTime": iso(start)},
                                           "end": {"dateTime": iso(end)}})
        return f"Added '{title}' at {start}."
