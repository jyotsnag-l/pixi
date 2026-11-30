"""Decides whether an email needs action, and finds its deadline.

Pure functions: no network, no database, no AI. Everything is simple rules, so it is
free, private and predictable. It will not be perfect: it is a first filter, and
`scripts/eval_extractor.py` measures how well it does on a set of example emails.

An "email" here is a dict:
    {"id", "from", "subject", "body", "labels": [...], "list_unsubscribe": bool,
     "received": datetime.date}
"""
import datetime
import re

OPPORTUNITY_DOMAINS = (
    "linkedin.com", "wellfound.com", "angel.co", "ycombinator.com", "workatastartup.com",
    "internshala.com", "naukri.com", "indeed.com", "glassdoor.com", "unstop.com",
    "devpost.com", "hackerearth.com", "hackerrank.com", "devfolio.co", "letsintern.com",
    "foundit.in", "cutshort.io", "instahyre.com", "hirist.com",
)
OPPORTUNITY_WORDS = (
    "internship", "hiring", "job alert", "jobs for you", "new jobs", "openings", "career",
    "hackathon", "campus drive", "placement", "recruit", "we're hiring", "apply now",
    "job opportunity", "opportunity", "new roles", "job matches", "jobs matching",
    "contest", "competition", "prizes",
)
# Mail that is never a to-do: codes, security notices, receipts
NOISE_WORDS = (
    "verification code", "one-time password", "your otp", "otp is", "security alert",
    "new sign-in", "new login", "password reset", "your receipt", "order confirmed",
    "has been shipped", "out for delivery", "invoice for", "payment received",
)

STRONG = (  # worth 3 points each
    "interview", "shortlisted", "selected for", "your selection", "offer letter", "assessment", "online test",
    "coding test", "action required", "urgent", "final reminder", "last date", "deadline",
    "due date", "last day to",
)
MEDIUM = (  # worth 2 points each
    "due", "overdue", "submit", "submission", "assignment", "register", "registration",
    "confirm", "confirm your",
    "rsvp", "complete your", "please respond", "reply by", "fee payment", "payment due",
    "viva", "internship offer", "document verification", "hall ticket", "project review",
)
WEAK = (  # worth 1 point each
    "please", "kindly", "required", "reminder", "meeting", "schedule", "invitation",
    "last chance", "don't miss", "expires", "immediately",
)
HIGH_WORDS = (
    "interview", "shortlisted", "selected for", "your selection", "offer letter", "assessment", "online test",
    "coding test", "action required", "urgent", "final reminder",
)

# News about OTHER people (a connection's new job, a classmate winning a hackathon, a
# "placed students" announcement). Never a to-do or an opportunity for you.
ACHIEVEMENT = re.compile(
    r"(congratulat\w*\s+(?:to\s+)?(?!you\b|your\b|on\b)\w+|"
    r"\bproud (?:to announce|moment)|\bwinners?\b|\bwon the\b|\bwinning\b|"
    r"\bsecured (?:first|second|third|1st|2nd|3rd)|\bbagged\b|\bfelicitat\w*|"
    r"\bplaced (?:at|in)\b|\bachievements?\b|"
    r"\bhas (?:a )?new (?:job|role|position)\b|\bstarted a new (?:job|role|position)\b|"
    r"\bnew (?:job|role|position) at\b|\bwork anniversary\b|\bgot promoted\b|"
    r"\bhas been promoted\b|\bcelebrat\w*|\bbirthday\b|\bwants to connect\b|"
    r"\bviewed your profile\b|\bprofile views?\b|\bappeared in \d+ searches\b)",
    re.I,
)
# Wording that shows the email is about YOU, even if it says "congratulations"
ADDRESSED_TO_YOU = re.compile(
    r"\b(you have been|you've been|you are|you were|your (?:selection|application|offer)|"
    r"on your (?:selection|offer|admission|result)|we are pleased to inform you)\b",
    re.I,
)

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4,
    "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11,
    "november": 11, "dec": 12, "december": 12,
}
WEEKDAYS = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4,
    "saturday": 5, "sunday": 6,
}
MONTH_RE = (
    r"(january|february|march|april|may|june|july|august|september|october|november|"
    r"december|sept|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)"
)
DAY_MONTH = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?{MONTH_RE}\b\.?(?:,?\s*(20\d{{2}}))?", re.I
)
MONTH_DAY = re.compile(
    rf"\b{MONTH_RE}\.?\s*(\d{{1,2}})(?!\d)(?:st|nd|rd|th)?(?:,?\s*(20\d{{2}}))?", re.I
)
ISO_DATE = re.compile(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b")
NUMERIC_DATE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](20\d{2}|\d{2})\b")
RELATIVE = re.compile(
    r"\b(today|tonight|tomorrow|day after tomorrow|eod|end of (?:the )?day|"
    r"(?:(this|next|coming)\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"(?:in|within)\s+(\d{1,2})\s+days?)\b",
    re.I,
)
# A date only counts as a deadline if one of these words appears just before it
DEADLINE_CUES = re.compile(
    r"(deadline|due|last date|last day|submit|submission|\bby\b|before|until|till|closes?|"
    r"closing|expires?|expiry|ends?|register|apply|rsvp|valid|scheduled|interview|"
    r"assessment|test|exam|meeting|webinar|session|starts?|\bon\b|within)",
    re.I,
)


PAST_CUES = re.compile(
    r"(deadline|due|last date|last day|closes?|closed|ended|expired|by|before|until|till)", re.I
)
REQUEST_WORDS = (
    "must", "mandatory", "compulsory", "need to", "kindly", "upload", "required",
    "bring", "carry",
)
OBLIGATION_WORDS = ("submit", "submission", "due", "assignment")


def _safe_date(year, month, day):
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def _with_year(month, day, year, received):
    """A date written without a year: use the received year, or next year if that
    would put it well in the past."""
    if year:
        return _safe_date(int(year), month, day)
    d = _safe_date(received.year, month, day)
    if d and d < received - datetime.timedelta(days=30):
        d = _safe_date(received.year + 1, month, day)
    return d


def find_dates(text, received):
    """All dates in the text as (position, date, self_cued). self_cued means the match
    itself says it is a deadline ("within 3 days")."""
    found = []
    for m in ISO_DATE.finditer(text):
        d = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if d:
            found.append((m.start(), d, False))
    for m in NUMERIC_DATE.finditer(text):
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        y = y + 2000 if y < 100 else y
        day, month = (a, b) if b <= 12 else (b, a)  # day first, as in India
        d = _safe_date(y, month, day) if month <= 12 else None
        if d:
            found.append((m.start(), d, False))
    for m in DAY_MONTH.finditer(text):
        d = _with_year(MONTHS[m.group(2).lower()], int(m.group(1)), m.group(3), received)
        if d:
            found.append((m.start(), d, False))
    for m in MONTH_DAY.finditer(text):
        d = _with_year(MONTHS[m.group(1).lower()], int(m.group(2)), m.group(3), received)
        if d:
            found.append((m.start(), d, False))
    for m in RELATIVE.finditer(text):
        word = m.group(1).lower()
        if word in ("eod",) or word.startswith("end of"):
            before = text[max(0, m.start() - 15):m.start()]
            if re.search(r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                         r"today|tomorrow|\d{1,2}(?:st|nd|rd|th)?)\W{0,3}$", before, re.I):
                continue  # "Friday EOD": EOD only names a time on that date
            d = received
        elif word in ("today", "tonight"):
            d = received
        elif word == "tomorrow":
            d = received + datetime.timedelta(days=1)
        elif word == "day after tomorrow":
            d = received + datetime.timedelta(days=2)
        elif m.group(3):  # weekday name, optionally "this/next/coming"
            delta = (WEEKDAYS[m.group(3).lower()] - received.weekday()) % 7
            if delta == 0 and (m.group(2) or "").lower() == "next":
                delta = 7
            d = received + datetime.timedelta(days=delta)
        else:  # in/within N days
            d = received + datetime.timedelta(days=int(m.group(4)))
        found.append((m.start(), d, word.startswith("within")))
    return found


def find_deadline(text, received):
    """(deadline, past_deadline_mentioned).
    deadline: earliest upcoming date with a deadline-style word just before it, or None.
    past_deadline_mentioned: a clearly worded deadline that has already passed."""
    best, past = None, False
    for pos, d, self_cued in find_dates(text, received):
        before = text[max(0, pos - 50):pos]
        if d < received:
            if PAST_CUES.search(before):
                past = True
            continue
        if d > received + datetime.timedelta(days=365):
            continue
        if not (self_cued or DEADLINE_CUES.search(before)):
            continue
        if best is None or d < best:
            best = d
    return best, past


def _sender_parts(raw):
    """'Name <a@b.com>' -> ('Name', 'a@b.com')"""
    m = re.match(r'\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$', raw or "")
    if m:
        name, addr = m.group(1).strip(), m.group(2).strip().lower()
    else:
        name, addr = "", (raw or "").strip().lower()
    return (name or addr), addr


def _clean_subject(subject):
    return re.sub(r"^\s*((re|fwd?)\s*:\s*)+", "", subject or "", flags=re.I).strip()[:90]


def _has(word, text):
    return re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", text) is not None


def _count(words, text):
    return sum(1 for w in words if _has(w, text))


def extract(email, muted=(), today=None):
    """Returns a dict describing the to-do, or None if the email needs nothing."""
    received = email["received"]
    today = today or received
    name, addr = _sender_parts(email.get("from", ""))
    if addr in muted:
        return None

    subject = _clean_subject(email.get("subject", ""))
    body = re.sub(r"\s+", " ", (email.get("body") or "")[:3000])
    low_subject, low_all = subject.lower(), (subject + ". " + body).lower()

    if any(w in low_all[:600] for w in NOISE_WORDS):
        return None

    # Other people's achievements are not for you, unless the email is clearly about you
    # or the subject itself asks you to do something ("Submit your achievements by Friday")
    if ACHIEVEMENT.search(low_all[:700]) and not ADDRESSED_TO_YOU.search(low_all[:700]):
        if _count(STRONG, low_subject) + _count(MEDIUM, low_subject) == 0:
            return None

    domain = addr.split("@")[-1]
    is_opp_sender = any(domain == d or domain.endswith("." + d) for d in OPPORTUNITY_DOMAINS)
    is_opp_text = any(_has(w, low_subject) for w in OPPORTUNITY_WORDS)

    base = 3 * _count(STRONG, low_subject) + 2 * _count(MEDIUM, low_subject) + _count(WEAK, low_subject)
    base += _count(STRONG, low_all[:1500]) + _count(MEDIUM, low_all[:1500]) * 1
    promotional = bool(email.get("list_unsubscribe")) or any(
        l in ("CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL") for l in email.get("labels", [])
    )
    if promotional:
        base -= 3

    deadline, past_deadline = find_deadline(subject + ". " + body, received)
    days_left = (deadline - today).days if deadline else None
    if deadline is None and past_deadline:
        closed = re.search(
            r"\b(was|were|has (?:now )?(?:closed|ended|passed|expired)|have (?:closed|ended)|"
            r"is over|closed|expired)\b", low_all[:600]
        )
        if closed:
            return None  # "the last date was 10 Nov": nothing left to do
        base -= 2  # an overdue reminder: still counts, but less
    if (
        deadline is not None and days_left <= 14 and not promotional
        and any(_has(w, low_all[:800]) for w in REQUEST_WORDS)
    ):
        base += 2  # a dated request ("must upload ... before 1 Dec")
    bonus = 0
    if deadline is not None and base >= 1:
        bonus = 2 if days_left <= 2 else 1 if days_left <= 7 else 0
    score = base + bonus

    high_word = any(_has(w, low_all[:500]) for w in HIGH_WORDS)
    why = []
    if deadline:
        why.append("deadline")
    for w in HIGH_WORDS:
        if _has(w, low_all[:500]):
            why.append(w)
            break

    opp_hint = any(_has(w, low_all[:400]) for w in OPPORTUNITY_WORDS)
    obligation = any(_has(w, low_subject) for w in OBLIGATION_WORDS) and not is_opp_sender
    if (is_opp_text or (is_opp_sender and (score >= 3 or opp_hint))) and not (
        obligation and score >= 3 and not promotional
    ):
        if score >= 4 and high_word and not promotional:
            kind = "action"  # e.g. "You've been shortlisted" from a job site
        else:
            kind = "opportunity"
    elif score >= 3:
        kind = "action"
    else:
        return None

    if kind == "action":
        high = (high_word and not promotional) or (days_left is not None and days_left <= 2)
        priority = "high" if high else "normal"
    else:
        priority = "normal" if days_left is not None and days_left <= 7 else "low"

    return {
        "kind": kind,
        "priority": priority,
        "deadline": deadline.isoformat() if deadline else None,
        "title": subject or "(no subject)",
        "sender": name[:40],
        "sender_addr": addr,
        "why": why,
        "snippet": body[:160],
    }