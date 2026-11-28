# Personal AI Agent

A proactive personal assistant for my digital work life. It remembers my projects, watches my email and job alerts, nudges me on placement prep, and messages me on my phone, so I don't have to manage the assistant myself.

> Status: planning. Nothing is built yet.

---

## Why I'm building this

| Problem | What the assistant does |
|---|---|
| I forget how to start my projects and which ports they use | Keeps a short **project card** per project (start command, ports, last work, what's unfinished). I ask, it answers in a second without re-reading files. |
| I lose track of emails | Reads my email, pulls out action items and deadlines, and reminds me. |
| I miss opportunities and haven't applied | Reads job alert emails (LinkedIn, Wellfound, YC), then tells me the deadline, requirements, and what my resume is missing. |
| A project deployment failed silently on a submission | Checks that a submitted project link actually works before the deadline. |
| I haven't started NeetCode 150 | Sends one problem a day on my phone, tracks progress, checks in if I skip 3 days. |

---

## How it works

One assistant from my side, built from separate parts.

```
Laptop                          Cloud (free tier)               Phone
------                          -----------------               -----
Scanner  --(project cards)-->   Brain (main agent)  <--chat-->  Telegram
(runs quietly)                  + stored memory
                                + scheduled jobs
```

### The parts

- **Brain (main agent):** decides what to do when I message it. It has tools: read email, look up a project card, check a link, send a Telegram message.
- **Scheduled jobs:** run on a timer by themselves (daily NeetCode reminder, email check). They wake the brain only when thinking is needed.
- **Scanner (on my laptop):** a small invisible script, no window or app. Creates and updates project cards.
- **Telegram bot:** my chat with the assistant. It sends nudges, and I reply "done", "skip", or ask a question.
- **Memory:** project cards, tasks, deadlines, NeetCode progress, opportunities.

### What needs AI and what doesn't

- **AI:** deciding if an email is an action item, comparing a job post to my resume, answering questions from project cards, choosing what I should focus on today.
- **Plain code (no AI):** the scanner, fixed-time reminders and progress tracking, the link check, Telegram sending and receiving.

Plain code is cheaper, faster and more reliable, so AI is used only where thinking is needed.

### One agent, not many

Start with one main agent with tools. Splitting into several agents costs more and is harder to debug. If the agent ends up with too many tools and starts picking the wrong one, that's the moment to split.

---

## The scanner

It reads my project folders once, then only what changed.

1. I give it the folder that holds my projects.
2. It looks for clue files, not all the code: `package.json`, `README`, `requirements.txt`, `docker-compose.yml`, `.env`. Ports and start commands usually live there.
3. It remembers each file's last-changed time, so next run it only looks at changed files.
4. It reads git info (recent commits and uncommitted changes) to show where I left off, including unpushed work.
5. For changed projects, it sends only the small clue files to the AI once, which writes the card.
6. The card is saved as a small text file and synced to the cloud.

**Example card**

```
Digital Twin
Start: backend `npm run dev` | frontend `npm start`
Ports: backend 3000, frontend 5173 (found in .env, vite config)
Last worked on: telemetry parser (2 days ago)
Uncommitted: changes in simulator/
Last scanned: 2 days ago
```

**How it runs**
1. Automatically, once a day or when files change (main way)
2. Manually from the terminal with a `scan` command (build this first)
3. From my phone by messaging "rescan" (build last; the laptop checks in every few minutes for requests)

**Limits**
- Ports set in unusual ways (hidden environment variables, Docker mappings) may be missed, so each card says where the info was found.
- A card shows what's written in files, not what's running now.
- If the laptop was off, cards are only as fresh as the last scan.

---

## Build order

Each step is useful on its own. Finish one before starting the next.

- [ ] **1. NeetCode 150 reminders over Telegram** (easiest, builds the habit)
- [ ] **2. Project cards and the scanner**
- [ ] **3. Email → action items and deadlines**
- [ ] **4. Opportunity tracker with resume gap check**
- [ ] **5. Daily "what to focus on" message, and the deployment link check**
- [ ] **6. Voice and a laptop hotkey** (only if I still want them)

---

## Suggested stack (not final)

- Python for everything
- SQLite for storing tasks, progress and cards (light, no server)
- A Telegram bot library for phone chat
- Gmail API for email (college email may block apps, so this needs checking)
- An online AI model through an API, **not** a model running on my laptop (a local model would slow the laptop)

---

## Rules the assistant follows

- It **suggests and reminds**. It never sends emails or applies to jobs on its own.
- It suggests resume changes. It doesn't edit my resume itself.
- It doesn't scrape LinkedIn (against its rules). It reads job alert emails instead.
- Passwords and secret keys never go into project cards or get sent to the AI.
- It logs everything it does so I can see why it made a bad call.

---

## Testing

- Use 50 to 100 **fake emails** first (deadlines, newsletters, spam, tricky wording), not my real inbox.
- Keep a list of correct answers and track how often the assistant matches. Report this number.
- Use a cheap filter first ("is this even important?"), then a stronger model only when needed, to control cost.
- Keep memory clean: summarize old items and delete stale ones.
- Build each part separately (email reader, scanner, planner, notifier) so one can be fixed without breaking the rest.

---

## Risks and trade-offs

- **Scope creep** is the biggest risk. Finish step 1 before step 2.
- **Privacy:** emails and project summaries go to a cloud server and an AI provider. Fine for a personal project, but be careful what is included.
- **Cost:** the cloud server can use a free tier (check current limits), but AI calls usually cost a little.
- **More moving parts** than a single script. Build the laptop-only version of each feature first, then move it to the cloud.

---

## Open decisions

- [ ] Which email: personal Gmail or college email
- [ ] Which AI service (affects cost)
- [ ] Which free cloud host

---

## What I'll learn

Agents that use tools, memory design, incremental indexing (updating only what changed), email and Telegram APIs, scheduling and background services, structured extraction from messy text, and testing AI output.