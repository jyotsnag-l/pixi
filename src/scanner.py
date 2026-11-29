"""Project scanner: builds a short "card" for each of your projects.

A project can be a folder on your laptop OR a GitHub repo (read through the
GitHub API, nothing is cloned or downloaded to disk).

It reads only small clue files (package.json, .env, docker-compose.yml, ...).
No AI. It never stores secrets: from .env files it keeps ONLY entries whose
name contains PORT, and only the number.

Run from the project root:
    python src/scanner.py add "C:\\path\\to\\project" --name twin
    python src/scanner.py add-root "C:\\path\\to\\folder-with-projects"
    python src/scanner.py add-github OWNER/REPO --name twin
    python src/scanner.py github-repos          (lists your repos to pick from)
    python src/scanner.py list
    python src/scanner.py scan                  (all)  |  python src/scanner.py scan twin
    python src/scanner.py remove twin

For GitHub projects put a read-only token in .env as GITHUB_TOKEN=...
(public repos work without one, with a low rate limit).
"""
import argparse
import datetime
import html
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import store

ROOT = Path(__file__).resolve().parent.parent

try:  # pick up GITHUB_TOKEN from the project's .env when run from the command line
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass

MAX_NAME = 40  # Telegram button data is limited to 64 bytes
GITHUB_API = "https://api.github.com"
SKIP_DIRS = {
    "node_modules", "venv", ".venv", "env", "__pycache__", "dist", "build",
    ".git", ".idea", ".vscode", ".next", "target",
}
COMPONENT_MARKERS = (
    "package.json", "requirements.txt", "pyproject.toml", "manage.py",
    "docker-compose.yml", "docker-compose.yaml", "Dockerfile",
)
PROJECT_MARKERS = (".git",) + COMPONENT_MARKERS
ENV_FILES = (".env", ".env.example", ".env.sample", ".env.local", ".env.development")
DEFAULT_NODE_PORTS = {
    "vite": 5173, "next": 3000, "react-scripts": 3000, "nuxt": 3000, "@angular/cli": 4200,
}
PORT_LINE = re.compile(
    r"^\s*(?:export\s+)?([A-Za-z0-9_]+)\s*=\s*['\"]?(\d{2,5})['\"]?\s*(?:#.*)?$"
)
PORT_WORD = re.compile(r"(?:^|_)PORT(?:$|_)", re.I)
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")


class GitHubError(Exception):
    """A GitHub request failed. The message is safe to show (never contains the token)."""


# ---------------------------------------------------------------- registry
def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:MAX_NAME] or "project"


def load_registry():
    raw = store.kv_get("registry")
    try:
        reg = json.loads(raw) if raw else {}
    except ValueError:
        reg = {}
    reg.setdefault("roots", [])
    reg.setdefault("projects", [])
    reg.setdefault("ignored", [])
    return reg


def save_registry(reg):
    store.kv_set("registry", json.dumps(reg))


def all_projects():
    """{name: entry}. An entry has either "path" (laptop folder) or "github" (OWNER/REPO)."""
    reg = load_registry()
    found = {}
    for root in reg["roots"]:
        root = Path(root)
        if not root.is_dir():
            continue
        for sub in sorted(root.iterdir()):
            if (
                sub.is_dir()
                and not sub.name.startswith(".")
                and sub.name not in SKIP_DIRS
                and any((sub / m).exists() for m in PROJECT_MARKERS)
            ):
                found[slugify(sub.name)] = {"name": slugify(sub.name), "path": str(sub)}
    for p in reg["projects"]:  # explicit entries win
        found[p["name"]] = p
    for name in reg["ignored"]:
        found.pop(name, None)
    return found


def find_project(query, names):
    """Exact match, else names starting with the query, else names containing it."""
    q = slugify(query)
    if q in names:
        return [q]
    starts = [n for n in names if n.startswith(q)]
    if starts:
        return starts
    return [n for n in names if q in n]


# ------------------------------------------------------------------ helpers
def read_text(path, limit=200_000):
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore")[:limit]
    except OSError:
        return ""


def join(rel, name):
    return f"{rel}/{name}" if rel else name


def git(path, *args, strip=True):
    try:
        r = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    # status lines start with a space (" M file"), so only trim the end for those
    return r.stdout.strip() if strip else r.stdout.rstrip()


def clean_remote(url):
    """Make a remote URL safe to show: no embedded credentials, ssh turned into https."""
    url = url.strip()
    m = re.match(r"^[\w.-]+@([\w.-]+):(.+?)(?:\.git)?$", url)  # git@github.com:user/repo.git
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    m = re.match(r"^ssh://[\w.-]+@([\w.-]+)(?::\d+)?/(.+?)(?:\.git)?$", url)
    if m:
        return f"https://{m.group(1)}/{m.group(2)}"
    url = re.sub(r"^(https?://)[^/@]+@", r"\1", url)  # drop user:token@
    return re.sub(r"\.git$", "", url)


def git_info(path):
    if git(path, "rev-parse", "--is-inside-work-tree") != "true":
        return None
    info = {"branch": git(path, "rev-parse", "--abbrev-ref", "HEAD")}
    remote = git(path, "remote", "get-url", "origin")
    info["remote"] = clean_remote(remote) if remote else None
    last = git(path, "log", "-1", "--format=%cI|%s")
    if last and "|" in last:
        date, msg = last.split("|", 1)
        info["last_commit_date"], info["last_commit_msg"] = date, msg[:100]
    lines = [
        l for l in (git(path, "status", "--porcelain", strip=False) or "").splitlines() if l.strip()
    ]
    info["uncommitted_count"] = len(lines)
    info["uncommitted"] = [l[3:].strip().strip('"') for l in lines[:8]]
    ahead = git(path, "rev-list", "--count", "@{u}..HEAD")
    info["unpushed_commits"] = int(ahead) if ahead and ahead.isdigit() else None
    return info


def newest_mtime(path, cap=5000):
    newest, seen = 0.0, 0
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            try:
                newest = max(newest, os.stat(os.path.join(dirpath, f)).st_mtime)
            except OSError:
                continue
            seen += 1
            if seen >= cap:
                return newest or None
    return newest or None


# ------------------------------------------------------------------ GitHub access
def _explain_http_error(e):
    if e.code == 401:
        return "GitHub rejected the token (wrong, expired or revoked). Make a new one."
    if e.code == 403:
        if e.headers.get("X-RateLimit-Remaining") == "0":
            return "GitHub rate limit reached. Try again later, or set GITHUB_TOKEN for a higher limit."
        return "GitHub refused access (403). Check the token's permissions."
    if e.code == 404:
        return "repo not found, or your token can't see it (private repos need a token with access to that repo)."
    return f"GitHub error {e.code}."


def gh_get(path, accept="application/vnd.github+json"):
    headers = {
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "personal-ai-agent",
    }
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(GITHUB_API + path, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raise GitHubError(_explain_http_error(e)) from None
    except (urllib.error.URLError, TimeoutError):
        raise GitHubError("could not reach GitHub (network problem).") from None


def gh_json(path):
    try:
        return json.loads(gh_get(path))
    except ValueError:
        raise GitHubError("GitHub sent a reply I couldn't read.") from None


# ------------------------------------------------------------------ sources
class LocalSource:
    """Files in a folder on this laptop."""

    kind = "local"

    def __init__(self, root):
        self.root = Path(root)

    def text(self, rel):
        return read_text(self.root / rel)

    def exists(self, rel):
        return (self.root / rel).exists()

    def isdir(self, rel):
        return (self.root / rel).is_dir()

    def subdirs(self):
        try:
            return sorted(p.name for p in self.root.iterdir() if p.is_dir())
        except OSError:
            return []


class GitHubSource:
    """Files in a GitHub repo, read through the API. Nothing is cloned."""

    kind = "github"

    def __init__(self, repo, ref=None):
        self.repo = repo
        self.meta = gh_json(f"/repos/{repo}")
        self.ref = ref or self.meta.get("default_branch") or "main"
        ref_q = urllib.parse.quote(self.ref, safe="")
        tree = gh_json(f"/repos/{repo}/git/trees/{ref_q}?recursive=1")
        self.truncated = bool(tree.get("truncated"))
        entries = tree.get("tree", [])
        self.files = {t["path"] for t in entries if t.get("type") == "blob"}
        self.dirs = {t["path"] for t in entries if t.get("type") == "tree"}

    def text(self, rel):
        if rel not in self.files:
            return ""
        path = urllib.parse.quote(rel)
        ref_q = urllib.parse.quote(self.ref, safe="")
        try:
            body = gh_get(
                f"/repos/{self.repo}/contents/{path}?ref={ref_q}",
                accept="application/vnd.github.raw+json",
            )
        except GitHubError:
            return ""  # one unreadable file shouldn't fail the whole scan
        return body[:200_000]

    def exists(self, rel):
        return rel in self.files or rel in self.dirs

    def isdir(self, rel):
        return rel in self.dirs

    def subdirs(self):
        return sorted(d for d in self.dirs if "/" not in d)


# ------------------------------------------------------------------ scanning
def component_rels(S):
    """The project root ("") plus direct subfolders that look like their own app."""
    rels = [""]
    for d in S.subdirs():
        if d.startswith(".") or d in SKIP_DIRS:
            continue
        if any(S.exists(join(d, m)) for m in COMPONENT_MARKERS):
            rels.append(d)
    return rels[:11]


def scan_component(S, rel, out):
    def src(name):
        return join(rel, name)

    explicit = []
    defaults = []  # framework default ports, used only if no port is set in files

    def add_port(port, what, source, default=False):
        port = int(port)
        if not 1 <= port <= 65535:
            return
        if any(p["port"] == port and p["source"] == source and p["where"] == rel
               for p in out["ports"]):
            return
        out["ports"].append(
            {"port": port, "what": what, "source": source, "where": rel, "default": default}
        )
        if not default:
            explicit.append(port)

    def add_cmd(kind, cmd, note=None, guess=False):
        item = {"cmd": cmd, "where": rel, "guess": guess}
        if note:
            item["note"] = note
        if item not in out[kind]:
            out[kind].append(item)

    # --- Node
    pkg_text = S.text(src("package.json"))
    if pkg_text:
        out["stack"].add("Node")
        try:
            pkg = json.loads(pkg_text)
        except ValueError:
            pkg = {}
        scripts = pkg.get("scripts") or {}
        deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
        add_cmd("install", "npm install")
        for key in ("dev", "start", "serve"):
            if key in scripts:
                add_cmd("start", "npm start" if key == "start" else f"npm run {key}",
                        note=str(scripts[key])[:60])
        for value in scripts.values():
            for m in re.finditer(r"(?:--port|-p)[ =]+(\d{2,5})|PORT=(\d{2,5})", str(value)):
                add_port(m.group(1) or m.group(2), "set in script", src("package.json"))
        for fw, port in DEFAULT_NODE_PORTS.items():
            if fw in deps:
                defaults.append((port, f"{fw} default"))
        for name in ("vite.config.js", "vite.config.ts", "vite.config.mjs", "vite.config.cjs"):
            for m in re.finditer(r"\bport\s*:\s*(\d{2,5})", S.text(src(name))):
                add_port(m.group(1), "dev server", src(name))

    # --- Python
    req = S.text(src("requirements.txt")).lower()
    pyproject = S.text(src("pyproject.toml")).lower()
    py = {n: S.text(src(n)) for n in ("main.py", "app.py", "server.py", "manage.py")
          if S.exists(src(n))}
    if req or pyproject or py:
        out["stack"].add("Python")
        for v in ("venv", ".venv"):
            if S.isdir(src(f"{v}/Scripts")):
                add_cmd("activate", f"{v}\\Scripts\\activate")
            elif S.isdir(src(f"{v}/bin")):
                add_cmd("activate", f"source {v}/bin/activate")
        if req:
            add_cmd("install", "pip install -r requirements.txt")
        deps_text = req + "\n" + pyproject

        def has(word):
            return re.search(rf"\b{word}\b", deps_text) is not None

        if "manage.py" in py:
            add_cmd("start", "python manage.py runserver")
            defaults.append((8000, "Django default"))
        elif has("fastapi") or has("uvicorn"):
            for fname in ("main.py", "app.py", "server.py"):
                m = re.search(r"^(\w+)\s*=\s*FastAPI\(", py.get(fname, ""), re.M)
                if m:
                    add_cmd("start", f"uvicorn {fname[:-3]}:{m.group(1)} --reload", guess=True)
                    break
            defaults.append((8000, "uvicorn default"))
        elif has("streamlit") and "app.py" in py:
            add_cmd("start", "streamlit run app.py", guess=True)
            defaults.append((8501, "Streamlit default"))
        elif has("flask") and "app.py" in py:
            if "app.run(" in py["app.py"]:
                add_cmd("start", "python app.py", guess=True)
            else:
                add_cmd("start", "flask run", guess=True)
            defaults.append((5000, "Flask default"))
        else:
            for fname in ("main.py", "app.py", "server.py"):
                if "__main__" in py.get(fname, ""):
                    add_cmd("start", f"python {fname}", guess=True)
                    break
        for text in py.values():
            for m in re.finditer(r"(?:app|uvicorn)\.run\([^)]*?port\s*=\s*(\d{2,5})", text):
                add_port(m.group(1), "set in code", src("(python file)"))

    # --- Docker
    for name in ("docker-compose.yml", "docker-compose.yaml"):
        text = S.text(src(name))
        if text:
            out["stack"].add("Docker")
            add_cmd("start", "docker compose up")
            for m in re.finditer(
                r"^\s*-\s*[\"']?(?:\d+\.\d+\.\d+\.\d+:)?(\d{2,5}):(\d{2,5})[\"']?\s*$", text, re.M
            ):
                add_port(m.group(1), f"Docker maps to {m.group(2)}", src(name))
            break
    for m in re.finditer(r"^\s*EXPOSE\s+(.+)$", S.text(src("Dockerfile")), re.M | re.I):
        out["stack"].add("Docker")
        for port in re.findall(r"\d{2,5}", m.group(1)):
            add_port(port, "Dockerfile EXPOSE", src("Dockerfile"))

    # --- .env files: ONLY PORT numbers are kept, never other values
    for name in ENV_FILES:
        for line in S.text(src(name)).splitlines():
            m = PORT_LINE.match(line)
            if m and PORT_WORD.search(m.group(1)):
                add_port(m.group(2), m.group(1), src(name))

    # --- README (project root only)
    if not rel:
        for m in re.finditer(r"(?:localhost|127\.0\.0\.1):(\d{2,5})", S.text("README.md")):
            add_port(m.group(1), "mentioned in README", "README.md")

    if not explicit and defaults:
        port, what = defaults[0]
        add_port(port, what, "not set in files", default=True)


def analyze(S):
    out = {"stack": set(), "install": [], "activate": [], "start": [], "ports": []}
    for rel in component_rels(S):
        scan_component(S, rel, out)
    return {
        "stack": sorted(out["stack"]),
        "install": out["install"],
        "activate": out["activate"],
        "start": out["start"],
        "ports": out["ports"],
    }


def save_card(card):
    store.kv_set(f"card:{card['name']}", json.dumps(card))


def now_iso():
    return datetime.datetime.now().astimezone().isoformat()


def scan_project(name, path):
    """Scan a folder on this laptop."""
    path = Path(path)
    if not path.is_dir():
        raise FileNotFoundError(f"folder not found: {path}")
    mtime = newest_mtime(path)
    card = {
        "name": name,
        "source": "local",
        "path": str(path),
        "scanned_at": now_iso(),
        **analyze(LocalSource(path)),
        "git": git_info(path),
        "last_edited": (
            datetime.datetime.fromtimestamp(mtime).astimezone().isoformat() if mtime else None
        ),
    }
    save_card(card)
    return card


def scan_github(name, repo, ref=None):
    """Scan a GitHub repo through the API (nothing is cloned)."""
    S = GitHubSource(repo, ref)
    commits = gh_json(f"/repos/{repo}/commits?sha={urllib.parse.quote(S.ref, safe='')}&per_page=1")
    git_part = {
        "branch": S.ref,
        "remote": f"https://github.com/{repo}",
        "last_push": S.meta.get("pushed_at"),
        "homepage": (S.meta.get("homepage") or "").strip() or None,
        "private": bool(S.meta.get("private")),
    }
    if commits:
        c = commits[0].get("commit", {})
        git_part["last_commit_msg"] = (c.get("message") or "").splitlines()[0][:100] if c.get("message") else ""
        git_part["last_commit_date"] = (c.get("committer") or {}).get("date")
    card = {
        "name": name,
        "source": "github",
        "repo": repo,
        "path": None,
        "scanned_at": now_iso(),
        **analyze(S),
        "git": git_part,
        "last_edited": None,
        "notes": ["file list was too big for GitHub to return in full"] if S.truncated else [],
    }
    save_card(card)
    return card


def list_github_repos(limit=30):
    """Your repos (the ones GITHUB_TOKEN can see), most recently pushed first."""
    if not os.environ.get("GITHUB_TOKEN"):
        raise GitHubError("GITHUB_TOKEN isn't set on this server.")
    repos = gh_json(f"/user/repos?per_page={min(limit, 100)}&sort=pushed&affiliation=owner")
    return [
        {"full_name": r["full_name"], "private": bool(r.get("private")), "pushed_at": r.get("pushed_at")}
        for r in repos
    ]


def add_github(repo, name=None, ref=None):
    """Scan a GitHub repo and, only if that works, add it to the project list."""
    repo = parse_repo(repo)
    name = slugify(name or repo.split("/")[1])
    card = scan_github(name, repo, ref)  # scan first, so typos aren't saved
    reg = load_registry()
    entry = {"name": name, "github": repo}
    if ref:
        entry["ref"] = ref
    reg["projects"] = [x for x in reg["projects"] if x["name"] != name] + [entry]
    reg["ignored"] = [x for x in reg["ignored"] if x != name]
    save_registry(reg)
    return card


def remove_project(name):
    """Returns 'removed', 'ignored' (it came from a root folder) or 'missing'."""
    reg = load_registry()
    before = len(reg["projects"])
    reg["projects"] = [x for x in reg["projects"] if x["name"] != name]
    if len(reg["projects"]) < before:
        result = "removed"
    elif name in all_projects():
        reg["ignored"].append(name)
        result = "ignored"
    else:
        return "missing"
    save_registry(reg)
    store.kv_set(f"card:{name}", "")  # drop the old card
    return result


def scan_entry(name, entry):
    if entry.get("github"):
        return scan_github(name, entry["github"], entry.get("ref"))
    return scan_project(name, entry["path"])


def scan_by_name(name):
    projects = all_projects()
    if name not in projects:
        raise KeyError(f"no project called '{name}'")
    return scan_entry(name, projects[name])


def load_card(name):
    raw = store.kv_get(f"card:{name}")
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


# ------------------------------------------------------------------ display
def ago(iso):
    try:
        then = datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return "unknown"
    secs = (datetime.datetime.now(then.tzinfo) - then).total_seconds()
    if secs < 90:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86400:
        return f"{int(secs // 3600)} h ago"
    days = int(secs // 86400)
    return f"{days} day{'s' if days != 1 else ''} ago"


def render_card(card):
    esc = lambda s: html.escape(str(s), quote=False)
    where = lambda item: f"{esc(item['where'])}/ → " if item.get("where") else ""
    cmd_line = lambda item: (
        f"{where(item)}<code>{esc(item['cmd'])}</code>" + (" (guess)" if item.get("guess") else "")
    )
    is_github = card.get("source") == "github"

    head = f"<b>{esc(card['name'])}</b>"
    if card.get("stack"):
        head += f"  ({esc(', '.join(card['stack']))})"
    lines = [head, ""]

    if card.get("start"):
        lines.append("<b>Start</b>")
        lines += [cmd_line(s) for s in card["start"]]
    else:
        lines.append("<b>Start</b>\nNo start command found in the project files.")
    if card.get("activate"):
        lines += ["", "<b>Activate environment first</b>"] + [cmd_line(a) for a in card["activate"]]
    if card.get("install"):
        lines += ["", "<b>First time / after pulling</b>"] + [cmd_line(i) for i in card["install"]]

    lines += ["", "<b>Ports</b>"]
    if card.get("ports"):
        for p in card["ports"]:
            if p.get("default"):
                prefix = f"{esc(p['where'])}: " if p.get("where") else ""
                lines.append(f"{p['port']} — {prefix}{esc(p['what'])}, not set in files")
            else:
                lines.append(f"{p['port']} — {esc(p['what'])} ({esc(p['source'])})")
    else:
        lines.append("None found in the project files.")

    g = card.get("git")
    lines.append("")
    if is_github and g:
        lines.append("<b>GitHub</b>")
        if g.get("last_commit_msg"):
            lines.append(
                f"{esc(g.get('branch'))} · last commit “{esc(g['last_commit_msg'])}”"
                f" ({ago(g.get('last_commit_date'))})"
            )
        if g.get("last_push"):
            lines.append(f"Last push {ago(g['last_push'])}")
        if g.get("homepage"):
            lines.append(f"Live: {esc(g['homepage'])}")
        if g.get("remote"):
            lines.append(f"Repo: {esc(g['remote'])}")
    elif g:
        lines.append("<b>Git</b>")
        if g.get("last_commit_msg"):
            lines.append(
                f"{esc(g.get('branch'))} · last commit “{esc(g['last_commit_msg'])}”"
                f" ({ago(g.get('last_commit_date'))})"
            )
        if g.get("uncommitted_count"):
            names = ", ".join(g["uncommitted"])
            more = g["uncommitted_count"] - len(g["uncommitted"])
            lines.append(
                f"Uncommitted ({g['uncommitted_count']}): {esc(names)}"
                + (f" +{more} more" if more > 0 else "")
            )
        else:
            lines.append("No uncommitted changes")
        if g.get("unpushed_commits"):
            lines.append(f"Unpushed commits: {g['unpushed_commits']}")
        elif g.get("unpushed_commits") is None and g.get("remote"):
            lines.append("Can't tell what's unpushed (branch has no upstream set)")
        if g.get("remote"):
            lines.append(f"Repo: {esc(g['remote'])}")
    else:
        lines.append("<b>Git</b>\nNot a git repository.")

    if card.get("last_edited"):
        lines += ["", f"<b>Last edited</b> {ago(card['last_edited'])}"]
    if is_github:
        lines += ["", "<i>Read from GitHub: .env files and unpushed work aren't visible.</i>"]
    for note in card.get("notes") or []:
        lines.append(f"<i>Note: {esc(note)}</i>")
    lines += ["", f"<i>Scanned {ago(card.get('scanned_at'))}</i>"]
    return "\n".join(lines)[:3900]


# ------------------------------------------------------------------ command line
def parse_repo(text):
    """Accept OWNER/REPO or a github.com URL."""
    text = text.strip()
    m = re.match(r"^(?:https?://github\.com/|git@github\.com:)([\w.-]+/[\w.-]+?)(?:\.git)?/?$", text)
    if m:
        return m.group(1)
    if REPO_RE.match(text):
        return re.sub(r"\.git$", "", text)
    raise ValueError("Use the form OWNER/REPO, for example  octocat/hello-world")


def main():
    parser = argparse.ArgumentParser(description="Project scanner")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add", help="register one project folder on this laptop")
    p.add_argument("path")
    p.add_argument("--name", help="short name to use in Telegram")
    p = sub.add_parser("add-root", help="register a folder that CONTAINS projects")
    p.add_argument("path")
    p = sub.add_parser("add-github", help="register a GitHub repo (nothing is cloned)")
    p.add_argument("repo", help="OWNER/REPO or the repo URL")
    p.add_argument("--name", help="short name to use in Telegram")
    p.add_argument("--ref", help="branch to read (default: the repo's default branch)")
    p = sub.add_parser("github-repos", help="list GitHub repos you can register")
    p.add_argument("--user", help="a username (needed only if you have no GITHUB_TOKEN)")
    sub.add_parser("list", help="show registered projects")
    p = sub.add_parser("scan", help="scan all projects, or just one")
    p.add_argument("name", nargs="?")
    p = sub.add_parser("remove", help="stop tracking a project")
    p.add_argument("name")
    args = parser.parse_args()
    reg = load_registry()

    if args.cmd == "add":
        path = Path(args.path).expanduser().resolve()
        if not path.is_dir():
            raise SystemExit(f"Not a folder: {path}")
        name = slugify(args.name or path.name)
        reg["projects"] = [x for x in reg["projects"] if x["name"] != name]
        reg["projects"].append({"name": name, "path": str(path)})
        reg["ignored"] = [x for x in reg["ignored"] if x != name]
        save_registry(reg)
        print(f"Added '{name}' -> {path}")
        card = scan_project(name, path)
        print(f"Scanned. Found {len(card['start'])} start command(s), {len(card['ports'])} port(s).")
    elif args.cmd == "add-root":
        path = Path(args.path).expanduser().resolve()
        if not path.is_dir():
            raise SystemExit(f"Not a folder: {path}")
        if str(path) not in reg["roots"]:
            reg["roots"].append(str(path))
        save_registry(reg)
        print(f"Added root folder {path}")
        print("Projects found inside:", ", ".join(sorted(all_projects())) or "none yet")
    elif args.cmd == "add-github":
        try:
            card = add_github(args.repo, args.name, args.ref)
        except ValueError as e:
            raise SystemExit(str(e))
        except GitHubError as e:
            raise SystemExit(f"Could not read {args.repo}: {e}")
        print(f"Added '{card['name']}' -> github.com/{card['repo']}")
        print(f"Scanned. Found {len(card['start'])} start command(s), {len(card['ports'])} port(s).")
    elif args.cmd == "github-repos":
        if os.environ.get("GITHUB_TOKEN"):
            path = "/user/repos?per_page=100&sort=pushed&affiliation=owner"
        elif args.user:
            path = f"/users/{urllib.parse.quote(args.user)}/repos?per_page=100&sort=pushed"
        else:
            raise SystemExit("Set GITHUB_TOKEN in .env, or pass --user YOUR-USERNAME")
        try:
            repos = gh_json(path)
        except GitHubError as e:
            raise SystemExit(f"GitHub error: {e}")
        for r in repos:
            flag = "private" if r.get("private") else "public "
            print(f"{r['full_name']:45} {flag}  last push {(r.get('pushed_at') or '')[:10]}")
        print(f"\n{len(repos)} repos (most recently pushed first). Add one with:")
        print("  python src/scanner.py add-github OWNER/REPO --name short-name")
    elif args.cmd == "list":
        projects = all_projects()
        for name in sorted(projects):
            card = load_card(name)
            status = f"scanned {ago(card['scanned_at'])}" if card else "not scanned yet"
            where = f"github: {projects[name]['github']}" if projects[name].get("github") else projects[name]["path"]
            print(f"{name:25} {where}  [{status}]")
        if not projects:
            print("No projects yet. Use: python src/scanner.py add-github OWNER/REPO")
    elif args.cmd == "scan":
        projects = all_projects()
        names = [args.name] if args.name else sorted(projects)
        for name in names:
            if name not in projects:
                print(f"{name}: not registered")
                continue
            try:
                card = scan_entry(name, projects[name])
                print(f"{name}: {len(card['start'])} start cmd, {len(card['ports'])} port(s)")
            except (OSError, GitHubError) as e:
                print(f"{name}: FAILED ({e})")
    elif args.cmd == "remove":
        result = remove_project(args.name)
        print({
            "removed": f"Removed '{args.name}'",
            "ignored": f"Stopped tracking '{args.name}' (it was found inside a root folder)",
            "missing": f"No project called '{args.name}'. See: python src/scanner.py list",
        }[result])

if __name__ == "__main__":
    main()