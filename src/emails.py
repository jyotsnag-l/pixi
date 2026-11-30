"""Reads your inbox through Gmail, finds to-dos with extractor.py, and remembers them.

What is stored: sender, subject, a 160-character snippet, the deadline and a status.
What is NOT stored: full email bodies (they are read in memory and thrown away).
"""
import datetime
import json
from zoneinfo import ZoneInfo

import extractor
import gmail_client
import store

IST = ZoneInfo("Asia/Kolkata")
QUERY = "in:inbox newer_than:2d"
PRIORITY_ORDER = {"high": 0, "normal": 1, "low": 2}
OPPORTUNITY_DAYS = 7  # /opportunities only shows opportunities from the last week
OPPORTUNITY_LIMIT = 5


def today_ist():
    return datetime.datetime.now(IST).date()


# ---------------------------------------------------------------- muted senders
def muted():
    try:
        return set(json.loads(store.kv_get("email_muted") or "[]"))
    except ValueError:
        return set()


def mute(address):
    addresses = muted() | {address.lower()}
    store.kv_set("email_muted", json.dumps(sorted(addresses)))


# ---------------------------------------------------------------- scanning
def scan_inbox(client=None, today=None, limit=50):
    """Look at new emails. Returns {"checked", "items" (newly found), "first_scan"}."""
    client = client or gmail_client.connect()
    try:
        return _scan(client, today or today_ist(), limit)
    finally:
        client.close()


def _scan(client, today, limit):
    ids = client.list_message_ids(QUERY, limit)
    with store.connect() as c:
        seen = {row[0] for row in c.execute("SELECT gmail_id FROM email_seen").fetchall()}
        first_scan = c.execute("SELECT value FROM meta WHERE key = ?", ("gmail_scanned",)).fetchone() is None
    new_ids = [i for i in ids if i not in seen]

    skip = muted()
    found = []
    for message_id in new_ids:
        mail = client.get_message(message_id)
        item = extractor.extract(mail, muted=skip, today=today)
        with store.connect() as c:
            c.execute(
                "INSERT INTO email_seen (gmail_id, seen) VALUES (?, ?) ON CONFLICT (gmail_id) DO NOTHING",
                (message_id, today.isoformat()),
            )
            if item:
                c.execute(
                    "INSERT INTO email_items (gmail_id, sender, sender_addr, subject, received, snippet, "
                    "kind, priority, deadline, why, status, created) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (gmail_id) DO NOTHING",
                    (
                        message_id, item["sender"], item["sender_addr"], item["title"],
                        mail["received"].isoformat(), item["snippet"], item["kind"],
                        item["priority"], item["deadline"], ", ".join(item["why"]), "new",
                        today.isoformat(),
                    ),
                )
        if item:
            found.append({**item, "gmail_id": message_id})

    cutoff = (today - datetime.timedelta(days=30)).isoformat()
    with store.connect() as c:  # forget old ids, they can't come back in a 2-day search
        c.execute("DELETE FROM email_seen WHERE seen < ?", (cutoff,))
        c.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            ("gmail_scanned", datetime.datetime.now(IST).isoformat()),
        )
    return {"checked": len(new_ids), "items": found, "first_scan": first_scan}


# ---------------------------------------------------------------- reading items
COLUMNS = "gmail_id, sender, sender_addr, subject, received, snippet, kind, priority, deadline, why, status"


def _row(r):
    keys = COLUMNS.replace(" ", "").split(",")
    return dict(zip(keys, r))


def get_item(gmail_id):
    with store.connect() as c:
        row = c.execute(f"SELECT {COLUMNS} FROM email_items WHERE gmail_id = ?", (gmail_id,)).fetchone()
    return _row(row) if row else None


def recent_opportunities(today=None):
    """Opportunities worth your attention now, best first.
    - only emails from the last OPPORTUNITY_DAYS days
    - only the newest email from each sender (a daily job alert isn't shown 7 times)
    - never ones whose deadline has already passed
    - ones with an upcoming deadline first (soonest first), then the rest, newest first"""
    today = today or today_ist()
    oldest = (today - datetime.timedelta(days=OPPORTUNITY_DAYS)).isoformat()
    with store.connect() as c:
        rows = c.execute(
            f"SELECT {COLUMNS} FROM email_items WHERE status = 'new' AND kind = 'opportunity' AND received >= ?",
            (oldest,),
        ).fetchall()
    newest_per_sender = {}
    for r in map(_row, rows):
        key = r["sender_addr"]
        if key not in newest_per_sender or (r["received"], r["gmail_id"]) > (
            newest_per_sender[key]["received"], newest_per_sender[key]["gmail_id"]
        ):
            newest_per_sender[key] = r
    # a deadline that has already passed means you can't act on it any more
    items = [i for i in newest_per_sender.values() if not i["deadline"] or i["deadline"] >= today.isoformat()]
    upcoming = sorted(
        (i for i in items if i["deadline"] and i["deadline"] >= today.isoformat()),
        key=lambda i: (i["deadline"], i["received"]),
    )
    rest = sorted(
        (i for i in items if not (i["deadline"] and i["deadline"] >= today.isoformat())),
        key=lambda i: (i["received"], i["gmail_id"]),
        reverse=True,
    )
    return upcoming + rest


def pending(kind="action", limit=8):
    """Open items. Actions: most urgent first. Opportunities: see recent_opportunities()."""
    if kind == "opportunity":
        return recent_opportunities()[: min(limit, OPPORTUNITY_LIMIT)]
    with store.connect() as c:
        rows = c.execute(
            f"SELECT {COLUMNS} FROM email_items WHERE status = 'new' AND kind = ?", (kind,)
        ).fetchall()
    items = [_row(r) for r in rows]
    items.sort(key=lambda i: (PRIORITY_ORDER.get(i["priority"], 3), i["deadline"] or "9999", i["received"]))
    return items[:limit]


def count_pending(kind):
    if kind == "opportunity":
        return len(recent_opportunities())
    with store.connect() as c:
        return c.execute(
            "SELECT COUNT(*) FROM email_items WHERE status = 'new' AND kind = ?", (kind,)
        ).fetchone()[0]


def set_status(gmail_id, status):
    with store.connect() as c:
        c.execute("UPDATE email_items SET status = ? WHERE gmail_id = ?", (status, gmail_id))


def dismiss_sender(address):
    with store.connect() as c:
        c.execute(
            "UPDATE email_items SET status = 'dismissed' WHERE sender_addr = ? AND status = 'new'",
            (address,),
        )


def clear_all():
    """Forget everything stored about your email."""
    with store.connect() as c:
        c.execute("DELETE FROM email_items")
        c.execute("DELETE FROM email_seen")
        c.execute("DELETE FROM meta WHERE key = ?", ("gmail_scanned",))


# ---------------------------------------------------------------- wording
def due_label(deadline, today=None):
    if not deadline:
        return ""
    today = today or today_ist()
    days = (datetime.date.fromisoformat(deadline) - today).days
    when = datetime.date.fromisoformat(deadline).strftime("%d %b")
    if days < 0:
        return f"overdue by {-days} day{'s' if days != -1 else ''} ({when})"
    if days == 0:
        return "due today"
    if days == 1:
        return f"due tomorrow ({when})"
    return f"due in {days} days ({when})"


def render_item(item, heading=None, today=None):
    """Plain-text message for one item."""
    lines = []
    if heading:
        lines.append(heading)
    lines.append(item["subject"] if "subject" in item else item["title"])
    meta = [f"From: {item['sender']}"]
    label = due_label(item.get("deadline"), today)
    if label:
        meta.append(label)
    lines.append(" · ".join(meta))
    return "\n".join(lines)


def gmail_link(gmail_id):
    return f"https://mail.google.com/mail/u/0/#all/{gmail_id}"


def digest_text(today=None):
    """The morning summary, or None if there is nothing to say."""
    today = today or today_ist()
    actions = pending("action", limit=6)
    opportunities = count_pending("opportunity")
    if not actions and not opportunities:
        return None
    lines = []
    if actions:
        total = count_pending("action")
        lines.append(f"📬 Emails that need you ({total}):")
        for i in actions:
            label = due_label(i["deadline"], today)
            lines.append(f"• {i['subject'][:60]}" + (f" — {label}" if label else ""))
        if total > len(actions):
            lines.append(f"…and {total - len(actions)} more")
        lines.append("Send /emails to act on them.")
    if opportunities:
        lines.append(f"\n💼 {opportunities} new opportunit{'y' if opportunities == 1 else 'ies'}: /opportunities")
    return "\n".join(lines)