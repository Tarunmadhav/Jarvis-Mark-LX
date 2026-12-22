"""Gmail and Google Calendar over REST. OAuth tokens live in Windows Credential Manager."""
import base64
import time
from datetime import datetime, timezone
from email.message import EmailMessage

import httpx

from ..bus import Agent, ActionError, Tier, action
from ..config import get_secret, set_secret
from ..plain import explain

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send",
          "https://www.googleapis.com/auth/calendar.events"]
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
    httpx.get(f"{GMAIL}/profile", headers={"Authorization": f"Bearer {creds.token}"}, timeout=15).raise_for_status()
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
    if "403" in text:
        return ("You signed in, but Google blocked Gmail. In Google Cloud, switch on the Gmail API and the "
                "Google Calendar API, then try again.")
    return "Google sign-in didn't work. " + explain(e)


class GoogleAgent(Agent):
    name = "google"
    _token = ("", 0.0)

    def _headers(self) -> dict:
        token, expires = self._token
        if time.time() > expires - 60:
            fields = {k: get_secret(f"GOOGLE_{k.upper()}") for k in ("client_id", "client_secret", "refresh_token")}
            if not all(fields.values()):
                raise ActionError("Gmail and Calendar aren't set up yet. Open Settings, then API keys, and sign in with Google")
            r = httpx.post("https://oauth2.googleapis.com/token", data={**fields, "grant_type": "refresh_token"}, timeout=15)
            if r.status_code != 200:
                raise ActionError("Your Google sign-in has expired. Open Settings, then API keys, and sign in again")
            token = r.json()["access_token"]
            self._token = (token, time.time() + r.json().get("expires_in", 3600))
        return {"Authorization": f"Bearer {token}"}

    def _call(self, method, url, **kw) -> dict:
        r = httpx.request(method, url, headers=self._headers(), timeout=20, **kw)
        if r.status_code >= 400:
            raise ActionError("Google refused that request. Check the Gmail and Calendar APIs are switched on, "
                              f"or sign in again (code {r.status_code})")
        return r.json()

    @action(Tier.READ, "List recent or matching emails", untrusted=True, query="str?:Gmail search, default is:unread",
            count="int?:how many")
    def mail_search(self, query="is:unread", count=5):
        found = self._call("GET", f"{GMAIL}/messages", params={"q": query, "maxResults": max(1, min(count, 15))})
        lines = []
        for m in found.get("messages", []):
            d = self._call("GET", f"{GMAIL}/messages/{m['id']}",
                           params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
            h = {x["name"]: x["value"] for x in d["payload"]["headers"]}
            lines.append(f"From {h.get('From')}: {h.get('Subject')} ({h.get('Date')}) - {d.get('snippet', '')[:150]}")
        return "\n".join(lines) or "No matching mail."

    @action(Tier.DESTRUCTIVE, "Send an email from the user's Gmail (cannot be undone)", to="str:recipient",
            subject="str:subject", body="str:message")
    def mail_send(self, to, subject, body):
        msg = EmailMessage()
        msg["To"], msg["Subject"] = to, subject
        msg.set_content(body)
        self._call("POST", f"{GMAIL}/messages/send", json={"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()})
        return f"Sent to {to}."

    @action(Tier.READ, "List upcoming calendar events", untrusted=True, count="int?:how many")
    def calendar_list(self, count=8):
        data = self._call("GET", CALENDAR, params={
            "timeMin": datetime.now(timezone.utc).isoformat(), "singleEvents": True, "orderBy": "startTime",
            "maxResults": max(1, min(count, 25))})
        return "\n".join(f"{e['start'].get('dateTime', e['start'].get('date'))}: {e.get('summary', '(no title)')}"
                         for e in data.get("items", [])) or "Nothing upcoming."

    @action(Tier.MODIFY, "Add a calendar event", title="str:event title", start="str:YYYY-MM-DDTHH:MM local",
            end="str:YYYY-MM-DDTHH:MM local")
    def calendar_add(self, title, start, end):
        iso = lambda s: datetime.fromisoformat(s).astimezone().isoformat()
        self._call("POST", CALENDAR, json={"summary": title, "start": {"dateTime": iso(start)},
                                           "end": {"dateTime": iso(end)}})
        return f"Added '{title}' at {start}."
