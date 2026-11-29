# Connecting your Gmail to Pixi (read-only)

After this, Pixi checks your inbox every 30 minutes, finds emails that need action or have deadlines, tells you about urgent ones straight away, and includes a summary in your 9 AM message.

**What Pixi can do with Gmail:** read only. It cannot send, delete, or change anything.
**What Pixi stores:** for each to-do, the sender, subject, a 160-character snippet, the deadline and a status. It also remembers the ids of emails it has already looked at (ids only). It never stores whole emails.
**What it does NOT do:** send your emails to any AI service. In this version everything is simple rules running on your own Render server.

Google's menus change from time to time. If a name below doesn't match what you see, search the page for the key words (for example "OAuth consent screen").

---

## Part 1: Set up Google (about 15 minutes, once)

1. Go to **console.cloud.google.com** and sign in with the Gmail you want Pixi to read.
2. Top bar, project picker, **New project**. Name it `pixi` and create it. Make sure it is the selected project.
3. **APIs & Services**, **Library**, search **Gmail API**, click it, then **Enable**.
4. Open the **OAuth consent screen** (it may be called **Google Auth Platform**). If it asks you to get started:
   - App name: `Pixi`. Support email: your Gmail.
   - Audience: **External**.
   - Contact email: your Gmail. Accept the terms and create.
   - On the **Branding** page, only the app name, support email and developer contact email are needed. **Leave "Application home page", "privacy policy", "terms of service" and "Authorised domains" empty.** Those are for Google's optional review of public apps, not for publishing. Click **Save** (the bottom says "No changes made" if nothing was saved).
5. **Data access** (or "Scopes"), **Add or remove scopes**, and add this one scope:
   `https://www.googleapis.com/auth/gmail.readonly`
   Save.
6. **Audience**, **Test users**, add your own Gmail address. Save.
7. **Important: publish the app.** Open the **Audience** page (left menu), find **Publishing status: Testing**, click **Publish app**, and confirm. The status must now say **In production**. You do **not** need to submit it for verification.
   Why: while an app is in "Testing" status, Google makes every login and refresh token expire after **7 days**, and Pixi would lose Gmail access every week. Publishing avoids that. Because you won't submit it for Google's review, you will see a "Google hasn't verified this app" warning in step 11, once. For your own account that is expected. Unverified apps are limited to 100 users in total, and you will use one.
   **Do this before step 11.** A login made while the app was still in Testing keeps its 7-day limit, so after publishing, run step 11 again to get a fresh token and update Render.
8. **Clients** (or "Credentials"), **Create client**, application type **Desktop app**, name it `pixi-desktop`, create.
9. **Download JSON** for that client. Save it in your Pixi project folder as `client_secret.json`.
10. Add these two lines to `.gitignore` **before** your next commit, so it is never uploaded:
    ```
    client_secret*.json
    token.json
    ```

## Part 2: Log in once on your laptop

11. In a terminal in the project folder (with your venv on):
    ```
    pip install google-auth-oauthlib
    python scripts/gmail_auth.py client_secret.json
    ```
    Your browser opens. Choose your Gmail. You will see **"Google hasn't verified this app"**: click **Advanced**, then **Go to Pixi (unsafe)**, then allow the **read-only** Gmail permission.
12. The terminal prints three lines:
    ```
    GMAIL_CLIENT_ID=...
    GMAIL_CLIENT_SECRET=...
    GMAIL_REFRESH_TOKEN=...
    ```
    Keep this window private. These behave like passwords. Don't paste them into chat or GitHub.

## Part 3: Give them to Render

13. Render dashboard, your **pixi** worker, **Environment**, add those three variables with the exact names and values. Save. The worker redeploys.
14. In Telegram send `/gmail`. You should get "Connected as your-address@gmail.com" and a count of emails checked.
    - The first check only looks at the last 2 days and stays quiet (no alerts). Your next 9 AM message includes a summary.
15. Send `/emails` to see your to-dos, and `/opportunities` for job and internship emails.

Add these to the Telegram menu: message @BotFather, send `/setcommands`, pick your bot, and paste your existing list plus:
```
emails - Email to-dos
opportunities - Jobs and internships in email
gmail - Check Gmail now
clearemails - Delete what Pixi stored about my email
```

---

## How to use it

| What you see | What to do |
|---|---|
| 🔴 **Needs attention** (a message appears on its own) | Urgent: an interview, shortlist, offer, assessment, or something due within 2 days. |
| The 9 AM summary | Lists open to-dos with how many days are left, and how many opportunities are waiting. |
| **✅ Done** | You handled it. |
| **🗑 Dismiss** | Not a real to-do (the rules got it wrong). |
| **🔇 Mute sender** | Stop looking at that sender, and clear their other open items. Use it on newsletters. |
| **📧 Open in Gmail** | Opens the email. |

## How it decides (so you know what to expect)

- **Action:** the email asks you to do something. It looks for words like submit, assignment, register, interview, shortlisted, assessment, offer, due, deadline, and then for a date near words like "by" or "before". Emails with an unsubscribe header or in the Promotions or Social tabs are treated with suspicion.
- **Opportunity:** job alerts and internship emails (LinkedIn, Wellfound, Y Combinator, Internshala and similar), plus anything with words like hiring or hackathon. These go in a list and a count. They don't send alerts.
- **Ignored:** one-time codes, security notices, receipts, delivery updates, and mail with nothing to do.
- **Dates it understands:** `5th December`, `Dec 5`, `30/11/2026`, `2026-12-05`, `tomorrow`, `today`, `by Friday`, `next Monday`, `within 3 days`. It reads numbers day-first, as in India.

**It will make mistakes.** Rules can't understand meaning. Expect to use Dismiss and Mute for a while.

## How accurate is it?

Run `python scripts/eval_extractor.py` (and `python scripts/eval_extractor.py tests/holdout_emails.json`). It checks the rules against example emails I wrote:

- The first set (39 emails) is what I tuned the rules on: all correct. That number is flattering because I wrote the rules and the examples together.
- The second set (24 emails) was written afterwards, without tuning. On its first run the rules got **88%** of the "action / opportunity / ignore" decisions right and 75% of everything (deadline and priority too). I then fixed the three real misses it showed, so that set is no longer blind.

Real emails are messier than my examples. Treat any percentage as a ceiling. To improve it: when Pixi gets one wrong, copy the email into `tests/fake_emails.json` with private details removed (names, numbers, links), write what the right answer is, and send me the failures.

## Privacy and control

- **Read-only access.** You can remove it any time at **myaccount.google.com/permissions** (find Pixi, remove access).
- **`/clearemails`** deletes every to-do and every remembered email id.
- Telegram messages show the subject and sender in your private chat. Your Render logs never contain email text.
- Anyone who gets your three Gmail values could read your mail. If they leak, remove access at the link above and run the login again.

## Troubleshooting

| Message | What to do |
|---|---|
| "Gmail isn't connected yet" | The three variables aren't set on Render, or the worker hasn't redeployed. |
| "Gmail login expired or was revoked" | Run `scripts/gmail_auth.py` again and update `GMAIL_REFRESH_TOKEN`. If it happens about every 7 days, the app is still in Testing: publish it (step 7). |
| "Google rejected GMAIL_CLIENT_ID / GMAIL_CLIENT_SECRET" | The values don't match each other. Copy all three from the same run. |
| "Gmail refused access (403)" | The Gmail API isn't enabled in step 3, or you didn't allow the permission. |
| The script prints no refresh token | Remove Pixi at myaccount.google.com/permissions and run it again. |
| Nothing found on the first check | It only looks at the last 2 days of your inbox. |

## What comes next (not built yet)

- An optional AI second opinion for emails the rules are unsure about. This would send email text to an AI service, so it needs a decision first: the free Gemini tier can use what you send to improve Google's products. A paid tier or another provider avoids that.
- Learning from your Done, Dismiss and Mute taps.
- Calendar events for deadlines.