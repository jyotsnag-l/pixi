# Resume and job fit

When an opportunity shows up (a job alert email, a friend's message, a posting you found), Pixi can compare the job description with the skills on your resume and tell you what's missing.

## One-time setup

Give Pixi your resume once, either way:

- **Paste it:** send `/setresume` followed by your resume text in the same message.
- **Send a file:** send your resume as a **PDF** (or `.txt`) with the caption `/setresume`.

Pixi finds the skills in it and saves **only the skill names**. The resume text and the file are read, then thrown away. Nothing else from your resume (phone, address, marks) is stored.

Then check the list with `/resume`:

- Something wrong or missing? `/addskill python, docker, sklearn`
- Something that shouldn't be there? `/removeskill excel`

## Using it

1. Open the posting (on LinkedIn, Wellfound, the company page, wherever) and copy the description.
2. Send `/fit` followed by the pasted description, or paste it first and then reply to your own message with `/fit`.
3. You get, for example:

```
🎯 Fit: you have 3 of 5 required skills (60%)
✅ You have: Git, Python, SQL
❌ Missing (required): Docker, REST APIs
➕ Missing (nice to have): AWS, Kubernetes
ℹ️ Looks open to freshers or interns · Mentions a minimum CGPA or percentage: check it against your marks
```

followed by short resume tips. On an opportunity email from `/opportunities`, the **🎯 Check fit** button reminds you of these steps.

## Why you paste the description yourself

Job alert emails only contain a title and a link, not the requirements. Pixi doesn't open job pages for you: LinkedIn's rules forbid automated access, and other sites change often. Copying the description takes ten seconds and always works.

## What it can and can't do

- It matches keywords from a fixed list of about 100 common skills (Python, SQL, Docker, React, AWS, and so on). A skill that isn't on the list is invisible to it. `/addskill` tells you when it doesn't know a name.
- Words that are also normal English (React, Excel, Swift, Rust, Spark, Ruby) only count when written like a name, with a capital letter. "React quickly" is ignored, "React" is a skill.
- It sorts skills into **required** and **nice to have** using words like "preferred", "plus" and "good to have". Weird formatting can fool it.
- It can't judge how good your projects are, whether you meet a CGPA cut-off, or how a recruiter will read your resume. Treat it as a checklist of gaps, not a score to trust blindly.
- Only claim skills you could talk about in an interview. The tips say this on purpose.

## Telegram menu

Add these in @BotFather with `/setcommands`:

```
setresume - Save my resume skills
resume - Show my saved skills
addskill - Add a skill
removeskill - Remove a skill
fit - Compare a job description with my skills
```