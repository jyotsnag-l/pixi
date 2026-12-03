import asyncio
import datetime
import html
import json
import logging
import os
import re
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import emails  # src/emails.py (to-dos found in Gmail)
import gmail_client  # src/gmail_client.py
import scanner  # src/scanner.py (project cards)
import skills  # src/skills.py (resume vs job description)
import store  # src/store.py (PostgreSQL on Render, SQLite on your laptop)

logging.basicConfig(level=logging.INFO)
# httpx prints full request URLs, and Telegram URLs contain your token
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

load_dotenv()
TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = int(os.environ["TELEGRAM_CHAT_ID"])

TZ = ZoneInfo("Asia/Kolkata")


def parse_reminder_time(text):
    """'09:30' -> a time in India time, or None if it isn't a valid HH:MM."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", text or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return None
    return datetime.time(int(m.group(1)), int(m.group(2)), tzinfo=TZ)


# Times of day (India time, 24-hour) for the NeetCode reminders. The first one is the
# main daily message; the later ones only nudge you if you haven't marked anything yet.
# Change them with the REMINDER_TIMES setting, for example: 09:00,16:00,20:00
DEFAULT_REMINDER_TIMES = "09:00,16:00,20:00"


def parse_reminder_times(text):
    """'09:00,16:00,20:00' -> list of times, earliest first. Bad entries are skipped."""
    times = []
    for part in (text or "").split(","):
        parsed = parse_reminder_time(part)
        if parsed is None:
            if part.strip():
                logger.warning("Ignoring bad reminder time %r (use HH:MM)", part.strip())
            continue
        if parsed not in times:
            times.append(parsed)
    return sorted(times, key=lambda x: (x.hour, x.minute))


REMINDER_TIMES = (
    parse_reminder_times(os.environ.get("REMINDER_TIMES"))
    or parse_reminder_times(DEFAULT_REMINDER_TIMES)
)
REMINDER_TIME = REMINDER_TIMES[0]  # main daily message, token reminder

CHECKIN_AFTER_DAYS = 3

PROBLEMS_FILE = "data/problems.json"

# Check-in answers: key -> (button label, what the bot replies)
REASONS = {
    "busy": (
        "⏰ No time",
        "Fair. Shrink the goal: 10 minutes today. Read today's problem (the message "
        "right after the question) and write your approach in plain words, even if you "
        "don't code it. Send /today to see it again.",
    ),
    "hard": (
        "😵 Too hard",
        "Normal, these get hard fast. Watch the video explanation first, then "
        "code it yourself the next day. Your problem is the message right after the "
        "question, or send /today.",
    ),
    "low": (
        "😶 Lost motivation",
        "Then lower the bar: one problem, and stop there. A small win "
        "restarts the habit better than a big plan. Your problem is the message right "
        "after the question, or send /today.",
    ),
    "resume": (
        "▶️ Just send the next one",
        "Good. Your problem is the message right after the question. Tap Done when "
        "you finish it, or send /today to see it again.",
    ),
}


def today_ist() -> datetime.date:
    # Always India date, even when this runs on a server in another timezone
    return datetime.datetime.now(TZ).date()


def db():
    return store.connect()


def get_meta(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_meta(conn, key, value):
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def load_problems():
    with open(PROBLEMS_FILE, encoding="utf-8") as f:
        return json.load(f)


def next_problem():
    """The current problem: the first one in the list that isn't marked Done.
    Skipping does NOT move you on. You stay on the same problem until you finish it."""
    problems = load_problems()
    with db() as conn:
        status = dict(conn.execute("SELECT slug, status FROM progress"))
    for p in problems:
        if status.get(p["slug"]) != "done":
            return p
    return None


def should_check_in(today=None) -> bool:
    """True if nothing was marked Done for CHECKIN_AFTER_DAYS days, and we
    haven't already asked within that window."""
    today = today or today_ist()
    with db() as conn:
        last_done = conn.execute(
            "SELECT MAX(updated) FROM progress WHERE status = 'done'"
        ).fetchone()[0]
        started = get_meta(conn, "started")
        last_checkin = get_meta(conn, "last_checkin")

    last_active = last_done or started
    if last_active is None:
        return False
    idle_days = (today - datetime.date.fromisoformat(last_active)).days
    if idle_days < CHECKIN_AFTER_DAYS:
        return False
    if last_checkin:
        since_ask = (today - datetime.date.fromisoformat(last_checkin)).days
        if since_ask < CHECKIN_AFTER_DAYS:
            return False
    return True


async def safe(coro, what):
    """Run a Telegram call; a timeout is logged, not fatal."""
    try:
        await coro
    except TelegramError as e:
        logger.warning("%s failed: %s", what, e)


async def send_problem(bot, heading="Today"):
    p = next_problem()
    if p is None:
        await bot.send_message(CHAT_ID, "You've finished every problem on the list!")
        return
    rows = [[
        InlineKeyboardButton("✅ Done", callback_data=f"done:{p['slug']}"),
        InlineKeyboardButton("⏭ Skip today", callback_data=f"skip:{p['slug']}"),
    ]]
    # Help links are buttons, so the answer isn't in your face until you tap
    help_row = []
    if p.get("video_url"):
        help_row.append(InlineKeyboardButton("🎥 Video", url=p["video_url"]))
    if p.get("solution_url"):
        help_row.append(InlineKeyboardButton("📖 Explanation", url=p["solution_url"]))
    if help_row:
        rows.append(help_row)

    meta = f"{p.get('difficulty', '')} · {p.get('topic', '')}".strip(" ·")
    text = f"{heading}: {p['name']}"
    if meta:
        text += f"\n{meta}"
    text += f"\n{p['url']}"
    await bot.send_message(CHAT_ID, text, reply_markup=InlineKeyboardMarkup(rows))


async def send_checkin(bot):
    with db() as conn:
        set_meta(conn, "last_checkin", today_ist().isoformat())
    buttons = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(REASONS["busy"][0], callback_data="why:busy"),
                InlineKeyboardButton(REASONS["hard"][0], callback_data="why:hard"),
            ],
            [
                InlineKeyboardButton(REASONS["low"][0], callback_data="why:low"),
                InlineKeyboardButton(REASONS["resume"][0], callback_data="why:resume"),
            ],
        ]
    )
    await bot.send_message(
        CHAT_ID,
        f"No problem marked Done in {CHECKIN_AFTER_DAYS}+ days. "
        "What's getting in the way?",
        reply_markup=buttons,
    )


def keep_link_buttons(markup):
    """After Done/Skip, drop those two buttons but keep the Video/Explanation links."""
    rows = getattr(markup, "inline_keyboard", None) or []
    kept = [[b for b in row if b.url] for row in rows]
    kept = [row for row in kept if row]
    return InlineKeyboardMarkup(kept) if kept else None


def is_me(update: Update) -> bool:
    chat = update.effective_chat
    return chat is not None and chat.id == CHAT_ID


async def today(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_me(update):
        return
    await send_problem(context.bot)


async def checkin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manual trigger, so you can test the check-in without waiting 3 days."""
    if not is_me(update):
        return
    await send_checkin(context.bot)
    await send_problem(context.bot)


async def progress(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_me(update):
        return
    total = len(load_problems())
    with db() as conn:
        done = conn.execute(
            "SELECT COUNT(*) FROM progress WHERE status = 'done'"
        ).fetchone()[0]
    current = next_problem()
    where = f"\nCurrent problem: {current['name']}" if current else "\nAll done! 🎉"
    await update.message.reply_text(f"Done: {done} of {total}{where}")


def project_buttons(names):
    rows, row = [], []
    for n in names:
        row.append(InlineKeyboardButton(n, callback_data=f"proj:{n}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(rows)


async def build_card(name, rescan=False):
    """Card text + buttons for one project. Scans first if there is no card yet."""
    card = None if rescan else scanner.load_card(name)
    if card is None:
        try:
            card = await asyncio.to_thread(scanner.scan_by_name, name)
        except (KeyError, OSError, scanner.GitHubError) as e:
            back = InlineKeyboardMarkup(
                [[InlineKeyboardButton("⬅ All projects", callback_data="projects:")]]
            )
            reason = str(e.args[0]) if e.args else str(e)
            return f"Couldn't scan <b>{html.escape(name)}</b>: {html.escape(reason, quote=False)}", back
    markup = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("🔄 Rescan", callback_data=f"rescan:{name}"),
            InlineKeyboardButton("⬅ All projects", callback_data="projects:"),
        ]]
    )
    return scanner.render_card(card), markup


async def projects_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_me(update):
        return
    names = sorted(scanner.all_projects())
    if not names:
        await update.message.reply_text(
            "No projects yet.\n"
            "Send /repos to pick from your GitHub repos, or add one with:\n"
            "/addrepo OWNER/REPO short-name"
        )
        return
    await update.message.reply_text("Which project?", reply_markup=project_buttons(names))


async def project_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/project twin  -> card for the project whose name matches."""
    if not is_me(update):
        return
    names = sorted(scanner.all_projects())
    query = " ".join(context.args or []).strip()
    if not query:
        await projects_cmd(update, context)
        return
    matches = scanner.find_project(query, names)
    if not matches:
        await update.message.reply_text(f"No project matching '{query}'. Try /projects")
    elif len(matches) > 1:
        await update.message.reply_text(
            f"Several match '{query}'. Which one?", reply_markup=project_buttons(matches)
        )
    else:
        text, markup = await build_card(matches[0])
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=markup)


async def addrepo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/addrepo OWNER/REPO [short-name]  -> read it from GitHub and add it to the list."""
    if not is_me(update):
        return
    args = context.args or []
    if not args:
        await update.message.reply_text(
            "Use: /addrepo OWNER/REPO [short-name]\n"
            "Example: /addrepo yourname/digital-twin twin"
        )
        return
    name = args[1] if len(args) > 1 else None
    await update.message.reply_text("Reading it from GitHub...")
    try:
        card = await asyncio.to_thread(scanner.add_github, args[0], name)
    except ValueError as e:
        await update.message.reply_text(str(e))
        return
    except scanner.GitHubError as e:
        await update.message.reply_text(f"Could not read that repo: {e}")
        return
    await update.message.reply_text(
        f"Added {card['name']} (github.com/{card['repo']}).\n"
        f"Found {len(card['start'])} start command(s) and {len(card['ports'])} port(s).\n"
        f"Send /project {card['name']} to see its card."
    )


async def removeproject_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/removeproject NAME  -> stop tracking it (exact name only, to avoid accidents)."""
    if not is_me(update):
        return
    args = context.args or []
    if not args:
        await update.message.reply_text("Use: /removeproject NAME  (see /projects for names)")
        return
    name = scanner.slugify(args[0])
    result = await asyncio.to_thread(scanner.remove_project, name)
    await update.message.reply_text(
        {
            "removed": f"Removed {name}.",
            "ignored": f"Stopped tracking {name}.",
            "missing": f"No project called {name}. See /projects",
        }[result]
    )


async def rescan_all(context: ContextTypes.DEFAULT_TYPE):
    """Nightly: refresh every GitHub project's card so they don't go stale."""
    for name, entry in sorted(scanner.all_projects().items()):
        if not entry.get("github"):
            continue  # folders on a laptop can only be scanned from that laptop
        try:
            await asyncio.to_thread(scanner.scan_entry, name, entry)
        except (OSError, scanner.GitHubError) as e:
            logger.warning("Nightly rescan of %s failed: %s", name, e)


def tracked_repos():
    """GitHub repos already in the project list."""
    return {p["github"] for p in scanner.load_registry()["projects"] if p.get("github")}


def repo_buttons(names):
    done = tracked_repos()
    rows, row = [], []
    for i, full_name in enumerate(names):
        label = ("✅ " if full_name in done else "") + full_name.split("/")[-1]
        row.append(InlineKeyboardButton(label[:30], callback_data=f"addrepo:{i}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("➕ Add all of these", callback_data="addall:")])
    return InlineKeyboardMarkup(rows)


def repo_choices():
    try:
        return json.loads(store.kv_get("repo_choices") or "[]")
    except ValueError:
        return []


async def repos_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/repos -> your GitHub repos as buttons; tap one to add it."""
    if not is_me(update):
        return
    try:
        repos = await asyncio.to_thread(scanner.list_github_repos, 30)
    except scanner.GitHubError as e:
        await update.message.reply_text(f"Could not list your repos: {e}")
        return
    if not repos:
        await update.message.reply_text(
            "No repos found. Check which repositories your GitHub token can access."
        )
        return
    names = [r["full_name"] for r in repos]
    store.kv_set("repo_choices", json.dumps(names))
    await update.message.reply_text(
        "Your most recently pushed repos. Tap one to add it (✅ = already added):",
        reply_markup=repo_buttons(names),
    )


async def on_repo_button(query, action, value):
    names = repo_choices()
    if action == "addrepo":
        try:
            chosen = [names[int(value)]]
        except (ValueError, IndexError):
            await safe(query.answer("That list is old. Send /repos again."), "query.answer")
            return
    else:  # addall: at most 12 at a time, so it finishes quickly
        done = tracked_repos()
        chosen = [n for n in names if n not in done][:12]
        if not chosen:
            await safe(query.answer("Everything shown is already added."), "query.answer")
            return
    await safe(query.answer("Reading from GitHub..."), "query.answer")

    added, failed = [], []
    for full_name in chosen:
        try:
            card = await asyncio.to_thread(scanner.add_github, full_name)
            added.append(card["name"])
        except (ValueError, scanner.GitHubError) as e:
            failed.append(f"{full_name}: {e}")
    lines = []
    if added:
        lines.append("Added: " + ", ".join(added))
    if failed:
        lines.append("Could not add:\n" + "\n".join(failed))
    lines.append("\nTap another, or send /projects to see your cards.")
    await safe(
        query.edit_message_text("\n".join(lines), reply_markup=repo_buttons(names)),
        "edit_message_text",
    )


# ------------------------------------------------------------------ Gmail to-dos
def email_buttons(item):
    gid = item["gmail_id"]
    last_row = [InlineKeyboardButton("📧 Open in Gmail", url=emails.gmail_link(gid))]
    if item.get("kind") == "opportunity":
        last_row.append(InlineKeyboardButton("🎯 Check fit", callback_data=f"em:fit:{gid}"))
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✅ Done", callback_data=f"em:done:{gid}"),
                InlineKeyboardButton("🗑 Dismiss", callback_data=f"em:dismiss:{gid}"),
                InlineKeyboardButton("🔇 Mute sender", callback_data=f"em:mute:{gid}"),
            ],
            last_row,
        ]
    )


async def send_email_item(bot, item, heading=None):
    await bot.send_message(
        CHAT_ID, emails.render_item(item, heading), reply_markup=email_buttons(item)
    )


GMAIL_NOT_CONNECTED = (
    "Gmail isn't connected yet. Follow GMAIL_SETUP.md (the app-password way is simplest), "
    "add the settings on Render, then send /gmail."
)


async def _list_items(update, context, kind, heading, empty):
    if not is_me(update):
        return
    if not gmail_client.configured():
        await update.message.reply_text(GMAIL_NOT_CONNECTED)
        return
    items = emails.pending(kind, limit=8)
    if not items:
        await update.message.reply_text(empty)
        return
    total = emails.count_pending(kind)
    shown = f" (showing the top {len(items)})" if total > len(items) else ""
    await update.message.reply_text(f"{heading}: {total}{shown}")
    for item in items:
        await send_email_item(context.bot, item)


async def emails_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _list_items(update, context, "action", "📬 Email to-dos", "Nothing in your email needs you right now. ✅")


async def opportunities_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await _list_items(
        update, context, "opportunity", "💼 Latest opportunities (last 7 days, best first)",
        "No new opportunities in the last 7 days.",
    )


async def gmail_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/gmail -> test the connection and check for new email right now."""
    if not is_me(update):
        return
    if not gmail_client.configured():
        await update.message.reply_text(GMAIL_NOT_CONNECTED)
        return
    await update.message.reply_text("Checking Gmail...")
    client = None
    try:
        client = gmail_client.connect()
        address = await asyncio.to_thread(client.profile)
        result = await asyncio.to_thread(emails.scan_inbox, client)
    except gmail_client.GmailError as e:
        await update.message.reply_text(f"Gmail problem: {e}")
        return
    finally:
        if client is not None:
            await asyncio.to_thread(client.close)
    await update.message.reply_text(
        f"Connected as {address}.\n"
        f"Checked {result['checked']} new email(s) from the last 2 days and found "
        f"{len(result['items'])} to-do(s) or opportunities.\n"
        "See them with /emails and /opportunities."
    )


async def clearemails_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/clearemails -> delete everything Pixi stored about your email."""
    if not is_me(update):
        return
    await asyncio.to_thread(emails.clear_all)
    await update.message.reply_text(
        "Deleted every email to-do and every remembered email id. "
        "The next check will look at the last 2 days again."
    )


async def on_email_button(query, value):
    try:
        action, gmail_id = value.split(":", 1)
    except ValueError:
        return
    if action == "fit":
        await safe(
            query.answer(
                "Open the posting, copy the job description, then send /fit and paste it "
                "(or reply to the pasted text with /fit).",
                show_alert=True,
            ),
            "query.answer",
        )
        return
    item = emails.get_item(gmail_id)
    if item is None:
        await safe(query.answer("That one is gone."), "query.answer")
        return
    if action == "done":
        emails.set_status(gmail_id, "done")
        note = "✅ Marked done"
    elif action == "dismiss":
        emails.set_status(gmail_id, "dismissed")
        note = "🗑 Dismissed"
    elif action == "mute":
        emails.mute(item["sender_addr"])
        emails.dismiss_sender(item["sender_addr"])
        note = f"🔇 Muted {item['sender_addr']} (their other open items were dismissed too)"
    else:
        return
    await safe(query.answer(), "query.answer")
    await safe(
        query.edit_message_text(
            f"{query.message.text}\n\n{note}",
            reply_markup=keep_link_buttons(query.message.reply_markup),
        ),
        "edit_message_text",
    )


async def report_gmail_problem(bot, message):
    """Tell you about a Gmail problem at most once a day."""
    today = today_ist().isoformat()
    with db() as conn:
        if get_meta(conn, "gmail_error_date") == today:
            return
        set_meta(conn, "gmail_error_date", today)
    await bot.send_message(CHAT_ID, f"⚠️ Gmail problem: {message}")


async def email_job(context: ContextTypes.DEFAULT_TYPE):
    """Every 30 minutes: look for new email; alert on urgent to-dos."""
    if not gmail_client.configured():
        return
    try:
        result = await asyncio.to_thread(emails.scan_inbox)
    except gmail_client.GmailError as e:
        await report_gmail_problem(context.bot, str(e))
        return
    if result["first_scan"]:
        return  # the first check only builds up a list; the morning summary covers it
    for found in result["items"]:
        if found["kind"] == "action" and found["priority"] == "high":
            item = emails.get_item(found["gmail_id"])
            if item:
                await send_email_item(context.bot, item, heading="🔴 Needs attention")


async def email_digest(bot):
    if not gmail_client.configured():
        return
    text = emails.digest_text()
    if text:
        await bot.send_message(CHAT_ID, text)


# ------------------------------------------------------------------ Resume and job fit
RESUME_KEY = "resume_skills"


def load_resume():
    try:
        data = json.loads(store.kv_get(RESUME_KEY) or "null")
    except ValueError:
        data = None
    return data if isinstance(data, dict) and data.get("skills") else None


def save_resume(skill_set, source):
    store.kv_set(
        RESUME_KEY,
        json.dumps({"skills": sorted(skill_set), "updated": today_ist().isoformat(), "source": source}),
    )


def command_text(update):
    """Everything after the /command in the message ('' if nothing)."""
    text = (update.message.text or update.message.caption or "")
    return re.sub(r"^/\w+(?:@\w+)?\s*", "", text, count=1).strip()


RESUME_HELP = (
    "Send your resume once and I'll remember only the skill names (not the resume itself).\n"
    "• Paste the text right after the command: /setresume <your resume text>\n"
    "• Or send your resume as a PDF with the caption /setresume"
)


def _store_resume_text(text, source):
    found = skills.extract_skills(text)
    if not found:
        return None
    save_resume(found, source)
    return found


async def setresume_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_me(update):
        return
    text = command_text(update)
    if len(text) < 80:
        await update.message.reply_text(RESUME_HELP)
        return
    found = _store_resume_text(text, "pasted text")
    if not found:
        await update.message.reply_text("I didn't recognise any skills in that text. Is it your resume?")
        return
    await update.message.reply_text(
        f"Saved {len(found)} skills: {skills.render_skills(found)}\n\n"
        "The resume text itself was not stored. Fix anything with /addskill and /removeskill, "
        "then try /fit with a job description."
    )


async def resume_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """A PDF or .txt sent with the caption /setresume."""
    if not is_me(update):
        return
    doc = update.message.document
    if doc.file_size and doc.file_size > 5_000_000:
        await update.message.reply_text("That file is too big (limit 5 MB).")
        return
    try:
        file = await context.bot.get_file(doc.file_id)
        data = await file.download_as_bytearray()
        if (doc.mime_type or "") == "application/pdf" or (doc.file_name or "").lower().endswith(".pdf"):
            text = await asyncio.to_thread(skills.extract_text_from_pdf, data)
        else:
            text = bytes(data).decode("utf-8", errors="replace")
    except ValueError as e:
        await update.message.reply_text(str(e))
        return
    found = _store_resume_text(text, "uploaded file")
    if not found:
        await update.message.reply_text("I didn't recognise any skills in that file. Is it your resume?")
        return
    await update.message.reply_text(
        f"Saved {len(found)} skills: {skills.render_skills(found)}\n\n"
        "The file and its text were not stored. Fix anything with /addskill and /removeskill."
    )


async def resume_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_me(update):
        return
    data = load_resume()
    if not data:
        await update.message.reply_text("No resume saved yet.\n\n" + RESUME_HELP)
        return
    await update.message.reply_text(
        f"Skills I have for you ({len(data['skills'])}, from {data['source']}, {data['updated']}):\n"
        f"{', '.join(data['skills'])}\n\n"
        "Wrong or missing? /addskill python, docker   or   /removeskill excel"
    )


def _skill_args(update):
    names = [n.strip() for n in command_text(update).split(",") if n.strip()]
    known, unknown = [], []
    for n in names:
        c = skills.canonical(n)
        (known if c else unknown).append(c or n)
    return known, unknown


async def addskill_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_me(update):
        return
    known, unknown = _skill_args(update)
    if not known and not unknown:
        await update.message.reply_text("Use: /addskill python, docker")
        return
    data = load_resume() or {"skills": []}
    if known:
        save_resume(set(data["skills"]) | set(known), (data.get("source") or "added by hand"))
    msg = f"Added: {', '.join(known)}." if known else "Nothing added."
    if unknown:
        msg += (
            f"\nI don't know these skill names yet: {', '.join(unknown)}. "
            "I only match a fixed list of common skills."
        )
    await update.message.reply_text(msg)


async def removeskill_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_me(update):
        return
    known, unknown = _skill_args(update)
    data = load_resume()
    if not data or not (known or unknown):
        await update.message.reply_text("Use: /removeskill excel   (see your list with /resume)")
        return
    remaining = set(data["skills"]) - set(known)
    removed = sorted(set(data["skills"]) & set(known))
    if remaining:
        save_resume(remaining, data.get("source") or "edited")
    else:
        store.kv_set(RESUME_KEY, "null")
    await update.message.reply_text(
        f"Removed: {', '.join(removed)}." if removed else "None of those were on your list."
    )


async def fit_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/fit <job description>  (or reply to a message containing it with /fit)"""
    if not is_me(update):
        return
    data = load_resume()
    if not data:
        await update.message.reply_text("I need your skills first.\n\n" + RESUME_HELP)
        return
    text = command_text(update)
    replied = getattr(update.message, "reply_to_message", None)
    if len(text) < 60 and replied is not None:
        text = (replied.text or replied.caption or "").strip()
    if len(text) < 60:
        await update.message.reply_text(
            "Paste the job description after the command: /fit <job description>\n"
            "Or reply to a message that contains it with /fit."
        )
        return
    result = skills.compare(text, set(data["skills"]))
    await update.message.reply_text(skills.render_fit(result))


def reset_neetcode():
    """Back to problem 1: forget all NeetCode progress and restart the idle-days clock."""
    with db() as conn:
        conn.execute("DELETE FROM progress")
        set_meta(conn, "started", today_ist().isoformat())
        set_meta(conn, "last_checkin", "")


async def resetprogress_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/resetprogress -> asks first, then restarts NeetCode from problem 1."""
    if not is_me(update):
        return
    await update.message.reply_text(
        "This erases ALL your NeetCode progress and starts again from problem 1. Sure?",
        reply_markup=InlineKeyboardMarkup(
            [[
                InlineKeyboardButton("Yes, reset to problem 1", callback_data="reset:yes"),
                InlineKeyboardButton("Cancel", callback_data="reset:no"),
            ]]
        ),
    )


async def on_reset_button(query, context, value):
    if value != "yes":
        await safe(query.answer(), "query.answer")
        await safe(query.edit_message_text("Cancelled. Your progress is unchanged."), "edit_message_text")
        return
    reset_neetcode()
    await safe(query.answer(), "query.answer")
    await safe(query.edit_message_text("Reset done. Starting again from problem 1."), "edit_message_text")
    await send_problem(context.bot)


async def on_reason(query, context, key):
    if key not in REASONS:
        return
    label, reply = REASONS[key]
    with db() as conn:
        conn.execute(
            "INSERT INTO checkins VALUES (?, ?)", (today_ist().isoformat(), key)
        )
    logger.info("Check-in answer: %s", key)
    await safe(query.answer(), "query.answer")
    await safe(
        query.edit_message_text(f"{query.message.text}\n\nYou said: {label}\n{reply}"),
        "edit_message_text",
    )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if query.message.chat.id != CHAT_ID:
        return
    action, value = query.data.split(":", 1)

    if action == "why":
        await on_reason(query, context, value)
        return

    if action in ("proj", "rescan"):
        text, markup = await build_card(value, rescan=(action == "rescan"))
        await safe(query.answer(), "query.answer")
        await safe(
            query.edit_message_text(text, parse_mode="HTML", reply_markup=markup),
            "edit_message_text",
        )
        return

    if action == "em":
        await on_email_button(query, value)
        return

    if action == "reset":
        await on_reset_button(query, context, value)
        return

    if action in ("addrepo", "addall"):
        await on_repo_button(query, action, value)
        return

    if action == "projects":
        await safe(query.answer(), "query.answer")
        await safe(
            query.edit_message_text(
                "Which project?", reply_markup=project_buttons(sorted(scanner.all_projects()))
            ),
            "edit_message_text",
        )
        return

    slug = value
    status = "done" if action == "done" else "skipped"

    # Save progress FIRST, so a slow network can't lose it
    with db() as conn:
        conn.execute(
            "INSERT INTO progress (slug, status, updated) VALUES (?, ?, ?) "
            "ON CONFLICT (slug) DO UPDATE SET status = excluded.status, updated = excluded.updated",
            (slug, status, today_ist().isoformat()),
        )
    logger.info("Marked %s as %s", slug, status)

    # These two only update what you see in Telegram, so a timeout is not fatal
    await safe(query.answer(), "query.answer")
    await safe(
        query.edit_message_text(
            f"{query.message.text}\n\n"
            + ("Marked as done. ✅" if status == "done" else "Skipped for today. You'll get this same problem again tomorrow."),
            reply_markup=keep_link_buttons(query.message.reply_markup),
        ),
        "edit_message_text",
    )


# ------------------------------------------------------------------ GitHub token reminder
TOKEN_REMIND_LEVELS = (0, 1, 3, 7, 14)  # days before expiry when you get a reminder
TOKEN_USAGE = (
    "Use /tokenexpiry 2027-02-25 (the date GitHub shows)\n"
    "or /tokenexpiry 90 1  (valid 90 days, created 1 day ago)"
)


def parse_token_expiry(args, today=None) -> datetime.date:
    """['2027-02-25'] -> that date.  ['90', '1'] -> created 1 day ago, valid 90 days."""
    today = today or today_ist()
    if len(args) == 1 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", args[0]):
        try:
            return datetime.date.fromisoformat(args[0])
        except ValueError:
            raise ValueError("That isn't a real date.\n" + TOKEN_USAGE) from None
    try:
        lifetime = int(args[0])
        days_ago = int(args[1]) if len(args) > 1 else 0
    except (ValueError, IndexError):
        raise ValueError(TOKEN_USAGE) from None
    if not 1 <= lifetime <= 400 or not 0 <= days_ago <= 400 or len(args) > 2:
        raise ValueError(TOKEN_USAGE)
    return today - datetime.timedelta(days=days_ago) + datetime.timedelta(days=lifetime)


def token_status(today=None):
    """(expiry date, days left) or None if no expiry was saved."""
    with db() as conn:
        raw = get_meta(conn, "token_expires")
    if not raw:
        return None
    today = today or today_ist()
    expires = datetime.date.fromisoformat(raw)
    return expires, (expires - today).days


def save_token_expiry(expires: datetime.date):
    with db() as conn:
        set_meta(conn, "token_expires", expires.isoformat())
        set_meta(conn, "token_last_level", "999")  # reset, so reminders start fresh
        set_meta(conn, "token_last_date", "")


def claim_token_reminder(today=None):
    """Returns (expiry, days_left) if a reminder is due now, and records that it was
    sent so you aren't reminded twice. Missed days are caught up on the next run."""
    today = today or today_ist()
    status = token_status(today)
    if status is None:
        return None
    expires, left = status
    level = next((l for l in TOKEN_REMIND_LEVELS if left <= l), None)  # smallest level >= left
    with db() as conn:
        last_level = int(get_meta(conn, "token_last_level") or 999)
        last_date = get_meta(conn, "token_last_date")
        due = (level is not None and level < last_level) or (
            left < 0 and last_date != today.isoformat()  # expired: remind every day
        )
        if not due:
            return None
        set_meta(conn, "token_last_level", str(level))
        set_meta(conn, "token_last_date", today.isoformat())
    return expires, left


def token_message(expires, left) -> str:
    renew = (
        "To renew: GitHub → Settings → Developer settings → Fine-grained tokens. "
        "Make a new one (or regenerate it), put it in .env as GITHUB_TOKEN, "
        "restart the bot, then send /tokenexpiry 90 to reset this reminder."
    )
    if left < 0:
        return (
            f"⚠️ Your GitHub token expired {-left} day{'s' if left != -1 else ''} ago "
            f"({expires}). GitHub projects can't be scanned until you replace it.\n\n{renew}"
        )
    when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
    return f"🔑 Your GitHub token expires {when} ({expires}).\n\n{renew}"


async def tokenexpiry(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_me(update):
        return
    args = context.args or []
    if not args:
        status = token_status()
        if status is None:
            await update.message.reply_text("No token expiry saved yet.\n" + TOKEN_USAGE)
        else:
            expires, left = status
            await update.message.reply_text(
                f"Your GitHub token expires on {expires} ({left} days left)."
            )
        return
    try:
        expires = parse_token_expiry(args)
    except ValueError as e:
        await update.message.reply_text(str(e))
        return
    save_token_expiry(expires)
    left = (expires - today_ist()).days
    await update.message.reply_text(
        f"Saved. Your token expires on {expires} ({left} days left). "
        "Check that date against the one GitHub shows. "
        "I'll remind you 14, 7, 3 and 1 days before, and on the day."
    )


async def token_check(context: ContextTypes.DEFAULT_TYPE):
    due = claim_token_reminder()
    if due:
        await context.bot.send_message(CHAT_ID, token_message(*due))


def handled_today(today=None) -> bool:
    """True if you tapped Done or Skip today, or told the check-in what's in the way
    (anything except 'just send the next one')."""
    today = (today or today_ist()).isoformat()
    with db() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM progress WHERE updated = ?", (today,)
        ).fetchone()[0]
        answered = conn.execute(
            "SELECT COUNT(*) FROM checkins WHERE day = ? AND reason != ?", (today, "resume")
        ).fetchone()[0]
    return count > 0 or answered > 0


async def nudge(context: ContextTypes.DEFAULT_TYPE):
    """Later reminders: only if you haven't marked anything today."""
    if handled_today():
        return
    await send_problem(context.bot, heading="⏰ Still waiting")


async def daily(context: ContextTypes.DEFAULT_TYPE):
    if should_check_in():
        await send_checkin(context.bot)  # the question first...
    await send_problem(context.bot)  # ...and always today's problem as well
    try:
        await email_digest(context.bot)
    except Exception:  # a Gmail hiccup must never stop the daily message
        logger.exception("email digest failed")


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Error while handling an update:", exc_info=context.error)


def build_app():
    """The bot with all its commands. Used by main() (always-on) and by tick.py (scheduled runs)."""
    builder = (
        Application.builder()
        .token(TOKEN)
        .connect_timeout(20)
        .read_timeout(20)
        .write_timeout(20)
        .pool_timeout(20)
    )
    base_url = os.environ.get("TELEGRAM_API_BASE_URL")  # only for tests / a local Bot API server
    if base_url:
        builder = builder.base_url(base_url)
    app = builder.build()
    app.add_error_handler(on_error)
    app.add_handler(CommandHandler("today", today))
    app.add_handler(CommandHandler("progress", progress))
    app.add_handler(CommandHandler("checkin", checkin))
    app.add_handler(CommandHandler("resetprogress", resetprogress_cmd))
    app.add_handler(CommandHandler("projects", projects_cmd))
    app.add_handler(CommandHandler("project", project_cmd))
    app.add_handler(CommandHandler("tokenexpiry", tokenexpiry))
    app.add_handler(CommandHandler("addrepo", addrepo_cmd))
    app.add_handler(CommandHandler("repos", repos_cmd))
    app.add_handler(CommandHandler("emails", emails_cmd))
    app.add_handler(CommandHandler("opportunities", opportunities_cmd))
    app.add_handler(CommandHandler("gmail", gmail_cmd))
    app.add_handler(CommandHandler("clearemails", clearemails_cmd))
    app.add_handler(CommandHandler("setresume", setresume_cmd))
    app.add_handler(CommandHandler("resume", resume_cmd))
    app.add_handler(CommandHandler("addskill", addskill_cmd))
    app.add_handler(CommandHandler("removeskill", removeskill_cmd))
    app.add_handler(CommandHandler("fit", fit_cmd))
    app.add_handler(
        MessageHandler(
            (filters.Document.PDF | filters.Document.TXT) & filters.CaptionRegex(r"^/setresume"),
            resume_file,
        )
    )
    app.add_handler(CommandHandler("removeproject", removeproject_cmd))
    app.add_handler(CallbackQueryHandler(on_button))
    return app


def ensure_started():
    """Remember the first day the bot ran (the 3-day check-in counts from it)."""
    with db() as conn:
        if get_meta(conn, "started") is None:
            set_meta(conn, "started", today_ist().isoformat())


def main():
    os.makedirs("data", exist_ok=True)
    ensure_started()
    app = build_app()
    app.job_queue.run_daily(daily, REMINDER_TIMES[0])
    app.job_queue.run_daily(token_check, REMINDER_TIMES[0])
    for later in REMINDER_TIMES[1:]:
        app.job_queue.run_daily(nudge, later)
    app.job_queue.run_daily(rescan_all, datetime.time(3, 0, tzinfo=TZ))  # 3 AM India time
    app.job_queue.run_repeating(email_job, interval=1800, first=90)  # every 30 minutes
    app.job_queue.run_once(token_check, when=15)  # also checks shortly after the bot starts
    app.run_polling()


if __name__ == "__main__":
    main()