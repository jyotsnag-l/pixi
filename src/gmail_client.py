"""A small read-only Gmail client (standard library only).

It needs three settings (environment variables), made once by scripts/gmail_auth.py:
    GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REFRESH_TOKEN

Error messages never contain tokens or email text, so they are safe to show or log.
"""
import base64
import datetime
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
IST = ZoneInfo("Asia/Kolkata")
MAX_BODY = 4000  # characters of each email we ever look at


class GmailError(Exception):
    """Something went wrong talking to Gmail. The message is safe to show."""


def configured() -> bool:
    return all(
        os.environ.get(k) for k in ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN")
    )


class _TextExtractor(HTMLParser):
    """Turns an HTML email into plain text."""

    def __init__(self):
        super().__init__()
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("br", "p", "div", "tr", "li"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw):
    parser = _TextExtractor()
    try:
        parser.feed(raw)
        parser.close()
    except Exception:  # broken HTML: fall back to stripping tags
        return re.sub(r"<[^>]+>", " ", raw)
    return " ".join("".join(parser.parts).split())


def _decode(data):
    if not data:
        return ""
    data += "=" * (-len(data) % 4)  # Gmail drops the base64 padding
    return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")


def _find_part(payload, mime):
    """First part (searching nested parts) with this MIME type."""
    if payload.get("mimeType") == mime and payload.get("body", {}).get("data"):
        return _decode(payload["body"]["data"])
    for part in payload.get("parts") or []:
        found = _find_part(part, mime)
        if found:
            return found
    return ""


def parse_message(msg):
    """A Gmail API message -> the small dict the extractor works with."""
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    body = _find_part(payload, "text/plain")
    if not body.strip():
        body = html_to_text(_find_part(payload, "text/html"))
    millis = int(msg.get("internalDate", "0") or 0)
    received = datetime.datetime.fromtimestamp(millis / 1000, IST).date()
    return {
        "id": msg["id"],
        "from": headers.get("from", ""),
        "subject": headers.get("subject", ""),
        "body": " ".join(body.split())[:MAX_BODY],
        "labels": msg.get("labelIds", []),
        "list_unsubscribe": "list-unsubscribe" in headers,
        "received": received,
    }


class Client:
    def __init__(self, client_id, client_secret, refresh_token):
        self.client_id, self.client_secret, self.refresh_token = client_id, client_secret, refresh_token
        self._token, self._expires = None, 0.0

    @classmethod
    def from_env(cls):
        if not configured():
            raise GmailError(
                "Gmail isn't connected yet (GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET and "
                "GMAIL_REFRESH_TOKEN are not all set)."
            )
        return cls(
            os.environ["GMAIL_CLIENT_ID"],
            os.environ["GMAIL_CLIENT_SECRET"],
            os.environ["GMAIL_REFRESH_TOKEN"],
        )

    # ---- login
    def _access_token(self, force=False):
        if self._token and not force and time.time() < self._expires - 60:
            return self._token
        data = urllib.parse.urlencode(
            {
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "refresh_token": self.refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode()
        request = urllib.request.Request(TOKEN_URL, data=data, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                reason = json.loads(e.read().decode("utf-8", errors="replace")).get("error", "")
            except ValueError:
                reason = ""
            if reason == "invalid_grant":
                raise GmailError(
                    "Gmail login expired or was revoked. Run scripts/gmail_auth.py again and "
                    "update GMAIL_REFRESH_TOKEN. (If it keeps expiring after a week, the Google "
                    "app is still in Testing mode: publish it.)"
                ) from None
            if reason in ("invalid_client", "unauthorized_client"):
                raise GmailError(
                    "Google rejected GMAIL_CLIENT_ID / GMAIL_CLIENT_SECRET. Check they match."
                ) from None
            raise GmailError(f"Google login failed ({e.code}).") from None
        except (urllib.error.URLError, TimeoutError, ValueError):
            raise GmailError("could not reach Google to log in (network problem).") from None
        self._token = body.get("access_token")
        self._expires = time.time() + int(body.get("expires_in", 3600))
        if not self._token:
            raise GmailError("Google didn't return a login token.")
        return self._token

    # ---- requests
    def _get(self, path, params=None, _retry=True):
        url = GMAIL_API + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._access_token()}"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401 and _retry:
                self._access_token(force=True)
                return self._get(path, params, _retry=False)
            if e.code == 403:
                raise GmailError(
                    "Gmail refused access (403). Check the Gmail API is enabled and that you "
                    "allowed the read-only Gmail permission."
                ) from None
            if e.code == 429:
                raise GmailError("Gmail says too many requests right now. Try again later.") from None
            raise GmailError(f"Gmail error {e.code}.") from None
        except (urllib.error.URLError, TimeoutError, ValueError):
            raise GmailError("could not reach Gmail (network problem).") from None

    def profile(self):
        """The Gmail address this login belongs to."""
        return self._get("/profile").get("emailAddress", "")

    def list_message_ids(self, query, limit=50):
        data = self._get("/messages", {"q": query, "maxResults": limit})
        return [m["id"] for m in data.get("messages", [])]

    def get_message(self, message_id):
        return parse_message(
            self._get(f"/messages/{urllib.parse.quote(message_id)}", {"format": "full"})
        )