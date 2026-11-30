# Deploying Pixi to Render (24/7)

Goal: Pixi runs on Render all the time, so your reminders arrive even when your laptop is off.

```
Your phone (Telegram)  <->  Render Background Worker  <->  Render PostgreSQL
                              (python src/bot.py)          (your data)
                                      |
                                      +--> GitHub API (reads your projects)
```

| Piece | What it does |
|---|---|
| Background Worker | Runs `python src/bot.py` non-stop. It has no web address, it just talks to Telegram. |
| PostgreSQL | Stores your NeetCode progress, settings, project list and project cards. Render's own disk is wiped on every restart, so nothing important may live in files. |
| GitHub API | The bot reads your repos through GitHub. Nothing is cloned. |
| Telegram Bot API | How Pixi sends and receives messages. |

**Cost (check Render's pricing page, prices change):** Worker "Starter" about $7/month + Postgres "Basic-256mb" about $6/month = about $13/month. Your $150 of credits last until **May 1, 2027**, which covers roughly 5 months (about $65). Credits that are unused on that date are lost, and after it the same setup bills your card.

---

## Step 0: Before you start

- [ ] You have these files from me in your project: `src/bot.py`, `src/scanner.py`, `src/store.py`, `requirements.txt`, `render.yaml`, `data/problems.json`.
- [ ] Optional sanity check on your laptop (uses a local SQLite file, no Render needed): `pip install -r requirements.txt` then `python src/bot.py`, send `/today`, then press Ctrl+C.
- [ ] **Stop the bot on your laptop.** Two copies talking to one Telegram bot cause a "Conflict" error. (Tip: for future local testing, make a second bot with @BotFather and use its token only on your laptop.)
- [ ] Have your three secrets ready, **do not paste them anywhere except Render's form**:
  - `TELEGRAM_TOKEN` (from @BotFather)
  - `TELEGRAM_CHAT_ID` (your number from earlier)
  - `GITHUB_TOKEN` (fine-grained, read-only, Contents access to the repos you want)

## Step 1: Put the project on GitHub (safely)

Make sure `.gitignore` contains at least:

```
.env
venv/
.venv/
__pycache__/
*.db
*.sqlite3
data/cards/
data/projects.json
client_secret*.json
token.json
```

Then:

```bash
git add .
git status
```

**Check the `git status` list.** `.env` and any `.db` file must NOT appear. If `.env` shows up, stop and fix `.gitignore` first. A secret pushed to GitHub counts as leaked, even if you delete it later, and you would have to make new tokens.

```bash
git commit -m "Pixi: ready for Render"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/pixi.git
git push -u origin main
```

Create the empty repo on GitHub first (a **private** one is best). `data/problems.json` must be committed, because the bot reads it.

## Step 2: Render account

1. Sign up at render.com (signing in with GitHub is simplest). The free "Hobby" workspace is fine.
2. Open Billing and confirm your **$150 credit** shows, valid until May 1, 2027. Render may ask for a payment method before it lets you create paid services; the credit is applied to your invoice.
3. When Render asks to connect GitHub, allow access to **only the `pixi` repo** if you can.

## Step 3: Deploy with the Blueprint

1. Render Dashboard, **New**, **Blueprint**.
2. Pick your `pixi` repo. Render finds `render.yaml` and shows what it will create: a database `pixi-db` and a worker `pixi`, both in **Singapore**. (A service's region can't be changed later.)
3. It asks you for three values: `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, `GITHUB_TOKEN`. Paste them here.
4. Click **Apply**. Wait for the database to show **Available** and the worker to show **Live**. The first build takes a few minutes.

If the Blueprint gives an error, build it by hand instead:
1. New, **Postgres**: name `pixi-db`, region Singapore, plan Basic-256mb, storage 1 GB. When it's Available, copy its **Internal Database URL**.
2. New, **Background Worker**: connect the repo, runtime Python 3, same region (Singapore), instance type Starter, build command `pip install -r requirements.txt`, start command `python src/bot.py`.
3. Environment variables on the worker: `PYTHON_VERSION=3.12`, `REMINDER_TIMES=09:00,16:00,20:00`, `DATABASE_URL` (the Internal URL), `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, `GITHUB_TOKEN`.

Use the **internal** database URL. It only works when the database and worker are in the same region, which is why both say Singapore.

## Step 4: Check that it is running

- Worker page, **Logs**: you should see the bot start with no red errors.
- In Telegram send `/today`. You should get a problem with Done and Skip buttons.

## Step 5: One-time setup in Telegram

1. `/tokenexpiry 90 1` (or `/tokenexpiry 2027-02-25` with the exact date GitHub shows). This starts your token-renewal reminders.
2. Add your projects. Easiest: send `/repos`, which lists your GitHub repos as buttons. Tap one to add it, or tap **Add all of these** (up to 12 at a time). For a single repo you can also send `/addrepo YOUR-USERNAME/REPO-NAME short-name`. The bot reads each one from GitHub and tells you how many start commands and ports it found. **A new server starts with an empty project list**, because Render's database is separate from the one on your laptop.
3. `/projects` to see the list, `/project short-name` to see a card.
4. Optional, add the new commands to Telegram's menu: message @BotFather, send `/setcommands`, pick your bot, paste:

```
today - Next NeetCode problem
progress - NeetCode progress
checkin - What's blocking me
resetprogress - Restart NeetCode from problem 1
projects - List my projects
repos - Pick GitHub repos to add
emails - Email to-dos
opportunities - Jobs and internships in email
gmail - Check Gmail now
clearemails - Delete what Pixi stored about my email
setresume - Save my resume skills
resume - Show my saved skills
addskill - Add a skill
removeskill - Remove a skill
fit - Compare a job description with my skills
project - Show a project card
addrepo - Add a GitHub project
removeproject - Stop tracking a project
tokenexpiry - GitHub token expiry
```

## Step 6: Prove your data survives restarts (the most important test)

1. Tap **Done** on a problem. Send `/progress` and note the number.
2. On Render, open the worker, **Manual Deploy**, **Deploy latest commit** (this restarts it).
3. When it's Live again, send `/progress` and `/projects`. The numbers and project list must be unchanged.

If they reset, the bot isn't using the database. Check that `DATABASE_URL` is set on the worker.

## Step 7: Test the daily schedule

1. Worker, **Environment**, set `REMINDER_TIMES` to a single time **3 minutes from now** (India time, 24-hour, like `14:07`). Save. The worker redeploys.
2. At that minute you should get your daily message (a problem, or the check-in question if you've been idle 3 days).
3. Set `REMINDER_TIMES` back to `09:00,16:00,20:00` (or your own list, separated by commas). The **first** time is the main daily message and the token reminder. The **later** times only send a "⏰ Still waiting" reminder if you haven't tapped Done or Skip on anything that day, and not at all if the morning message was the check-in question. Project cards refresh by themselves every night at 3 AM India time.

---

## Everyday use

| Task | How |
|---|---|
| Change the code | Commit and push to GitHub. Render redeploys. (In the worker's Settings, check Auto-Deploy is on.) |
| Renew the GitHub token | Make a new token on GitHub, worker, **Environment**, edit `GITHUB_TOKEN`, save. Then send `/tokenexpiry 90` in Telegram. |
| Change reminder times | Edit `REMINDER_TIMES` in Environment, for example `08:30,13:00,21:00`. |
| See what's happening | Worker, **Logs**. |
| Add or remove a project | `/repos`, `/addrepo` and `/removeproject` in Telegram. |

## Troubleshooting

| What you see | Likely cause and fix |
|---|---|
| `Conflict: terminated by other getUpdates request` | Another copy of the bot is running, usually on your laptop. Stop it. A single line right after a deploy can happen briefly and clear itself. |
| `KeyError: 'TELEGRAM_TOKEN'` in logs | An environment variable is missing on the worker. |
| `OperationalError` or can't connect to the database | `DATABASE_URL` is wrong, the DB isn't Available yet, or it's not in the same region. Use the Internal URL. |
| No daily message | Check `REMINDER_TIMES` looks like `09:00,16:00,20:00` (HH:MM, commas), that it's India time, and that the worker is Live. |
| "No projects yet" after deploying | Normal on a new server. Send `/repos` and add your projects. Projects that only existed as folders on your laptop can't be read from Render, so add them as GitHub repos. |
| "GitHub rejected the token" | Token expired or wrong. Renew it. |
| "repo not found, or your token can't see it" | The token doesn't include that repo. Edit the token's repository list on GitHub. |
| "GitHub rate limit reached" | Wait, or check that `GITHUB_TOKEN` is set. |
| Build fails with a Python error | Make `PYTHON_VERSION` match your laptop (`python --version`). |
| A card shows no ports | `.env` files aren't on GitHub. Add a `.env.example` with the port numbers. |

## Security

- Secrets live only in Render's Environment page. Never put them in code or in GitHub.
- By default a Render database accepts outside connections from any IP address if the password is right. Your worker uses the internal URL, so for extra safety open the database's **Networking** section and turn off external access. You can turn it back on if you ever need to connect from your laptop.
- Paid Render databases include point-in-time recovery backups.
- Deleting a database on Render is permanent. Render keeps no backups of a deleted database.

## Limits to know

- Only GitHub projects work on Render. A folder on your laptop can't be read from the cloud.
- Cards only show what is on GitHub (pushed code). `.env` files and unpushed work aren't visible.
- The worker bills continuously while it runs. To stop billing, suspend or delete the worker and the database in the Render dashboard (deleting the database erases your data).

---

## Optional: Gmail

To have Pixi read your Gmail for action items and deadlines, follow `GMAIL_SETUP.md`. The simplest way adds two environment variables to the worker (`GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD`). `COMMANDS.md` lists every command.

## Optional: resume and job fit

See `RESUME_FIT.md`. It needs no extra settings. It adds the `pypdf` package, so redeploy after pushing the new `requirements.txt`.