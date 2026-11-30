"""A small read-only Gmail client (standard library only). Two ways to log in:

  A) App password over IMAP (simplest, never expires):
         GMAIL_ADDRESS, GMAIL_APP_PASSWORD
  B) Google OAuth (needs a Google Cloud project; see GMAIL_SETUP.md):
         GMAIL_CLIENT_ID, GMAIL_CLIENT_SECRET, GMAIL_REFRESH_TOKEN
         (made once by scripts/gmail_auth.py)

If both are set, the app password is used.
Error messages never contain passwords, tokens or email text, so they are safe to show.
"""
import base64
import datetime
import email
import email.policy
import email.utils
import imaplib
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


IMAP_HOST, IMAP_PORT = "imap.gmail.com", 993


def oauth_configured() -> bool:
    return all(
        os.environ.get(k) for k in ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN")
    )


def imap_configured() -> bool:
    return bool(os.environ.get("GMAIL_ADDRESS") and os.environ.get("GMAIL_APP_PASSWORD"))


def configured() -> bool:
    return imap_configured() or oauth_configured()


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
        if not oauth_configured():
            raise GmailError(
                "Gmail isn't connected yet (set GMAIL_ADDRESS and GMAIL_APP_PASSWORD, or the "
                "three GMAIL_CLIENT_* / GMAIL_REFRESH_TOKEN settings)."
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

    def close(self):
        pass  # nothing to close: each request is separate


def _category_labels(text):
    """Gmail's tab categories, found in the X-GM-LABELS text of an IMAP reply."""
    low = text.lower()
    found = []
    for word, label in (
        ("promotions", "CATEGORY_PROMOTIONS"), ("social", "CATEGORY_SOCIAL"),
        ("updates", "CATEGORY_UPDATES"), ("forums", "CATEGORY_FORUMS"),
    ):
        if word in low:
            found.append(label)
    return found


def parse_rfc822(raw, label_text=""):
    """A raw email (bytes) -> the same small dict that parse_message() makes."""
    msg = email.message_from_bytes(bytes(raw), policy=email.policy.default)

    def body_of(kind):
        part = msg.get_body(preferencelist=(kind,))
        if part is None:
            return ""
        try:
            return part.get_content()
        except Exception:  # odd character set
            return (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")

    body = body_of("plain")
    if not body.strip():
        body = html_to_text(body_of("html"))
    try:
        sent = email.utils.parsedate_to_datetime(str(msg["date"]))
        if sent.tzinfo is None:
            sent = sent.replace(tzinfo=datetime.timezone.utc)
        received = sent.astimezone(IST).date()
    except (TypeError, ValueError):
        received = datetime.datetime.now(IST).date()
    return {
        "from": str(msg["from"] or ""),
        "subject": str(msg["subject"] or ""),
        "body": " ".join(body.split())[:MAX_BODY],
        "labels": _category_labels(label_text),
        "list_unsubscribe": msg["list-unsubscribe"] is not None,
        "received": received,
    }


class ImapClient:
    """Reads your inbox with an app password. It only ever opens INBOX read-only."""

    def __init__(self, address, app_password):
        self.address = address.strip()
        self.password = app_password.replace(" ", "")  # Google shows it in groups of four
        self._conn = None
        self._uids = {}

    @classmethod
    def from_env(cls):
        if not imap_configured():
            raise GmailError("Gmail isn't connected yet (GMAIL_ADDRESS / GMAIL_APP_PASSWORD not set).")
        return cls(os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"])

    def _connect(self):
        if self._conn is not None:
            return self._conn
        try:
            conn = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=30)
            conn.login(self.address, self.password)
            conn.select("INBOX", readonly=True)  # look, never change
        except imaplib.IMAP4.error:
            raise GmailError(
                "Gmail refused the address or app password. Check GMAIL_ADDRESS, make sure "
                "2-Step Verification is on, and create a fresh app password (see GMAIL_SETUP.md). "
                "If it still fails, check IMAP is enabled in Gmail settings."
            ) from None
        except (OSError, TimeoutError):
            raise GmailError("could not reach Gmail (network problem).") from None
        self._conn = conn
        return conn

    def close(self):
        if self._conn is not None:
            try:
                self._conn.logout()
            except Exception:
                pass
            self._conn = None

    def profile(self):
        self._connect()
        return self.address

    def list_message_ids(self, query, limit=50):
        conn = self._connect()
        q = query.replace("in:inbox", "").strip()  # we already opened INBOX
        try:
            typ, data = conn.uid("SEARCH", "X-GM-RAW", f'"{q}"')
            uids = (data[0].split() if typ == "OK" and data and data[0] else [])[-limit:]
            if not uids:
                return []
            typ, data = conn.uid("FETCH", b",".join(uids).decode(), "(X-GM-MSGID)")
        except (imaplib.IMAP4.error, OSError, TimeoutError):
            raise GmailError("Gmail search failed (network problem or Gmail was busy).") from None
        ids = []
        for item in data or []:
            line = item[0] if isinstance(item, tuple) else item
            if not isinstance(line, (bytes, bytearray)):
                continue
            text = bytes(line).decode("ascii", errors="ignore")
            msgid, uid = re.search(r"X-GM-MSGID (\d+)", text), re.search(r"UID (\d+)", text)
            if msgid and uid:
                hex_id = format(int(msgid.group(1)), "x")  # the same id the Gmail web link uses
                self._uids[hex_id] = uid.group(1)
                ids.append(hex_id)
        return ids

    def get_message(self, message_id):
        conn = self._connect()
        uid = self._uids.get(message_id)
        if uid is None:
            raise GmailError("Gmail message id not found (list the inbox first).")
        try:
            typ, data = conn.uid("FETCH", uid, "(X-GM-LABELS BODY.PEEK[])")  # PEEK: stays unread
        except (imaplib.IMAP4.error, OSError, TimeoutError):
            raise GmailError("could not read an email (network problem).") from None
        raw, header = None, ""
        for item in data or []:
            if isinstance(item, tuple) and len(item) >= 2:
                header, raw = bytes(item[0]).decode("ascii", errors="ignore"), item[1]
        if raw is None:
            raise GmailError("Gmail returned an empty email.")
        return {"id": message_id, **parse_rfc822(raw, header)}


def connect():
    """The client for whichever login is configured (app password wins)."""
    return ImapClient.from_env() if imap_configured() else Client.from_env()