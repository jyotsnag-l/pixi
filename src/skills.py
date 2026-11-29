"""Finds skills in text, and compares a job description with your resume.

Rules only (no AI, no network). It matches keywords from a list of common skills, so it
can't judge how good your projects are. Only skill NAMES from your resume are stored,
never the resume text itself.
"""
import io
import re

# canonical name -> the ways it is written (lowercase)
SKILLS = {
    # languages
    "Python": ["python"], "Java": ["java"], "JavaScript": ["javascript", "js", "ecmascript"],
    "TypeScript": ["typescript"], "C++": ["c++", "cpp"], "C#": ["c#", "csharp"],
    "C": ["c programming", "c language", "embedded c"], "Go": ["golang"], "Rust": ["rust"],
    "Kotlin": ["kotlin"], "Swift": ["swift"], "PHP": ["php"], "Ruby": ["ruby"],
    "R": ["r programming", "rstudio"], "MATLAB": ["matlab"], "Bash/Shell": ["bash", "shell scripting", "shell script"],
    # web
    "HTML": ["html", "html5"], "CSS": ["css", "css3"], "React": ["react", "reactjs", "react.js"],
    "Next.js": ["next.js", "nextjs"], "Vue": ["vue", "vue.js", "vuejs"], "Angular": ["angular"],
    "Node.js": ["node.js", "nodejs", "node js"], "Express": ["express.js", "expressjs"],
    "Tailwind": ["tailwind", "tailwindcss"], "REST APIs": ["rest api", "rest apis", "restful"],
    "GraphQL": ["graphql"], "FastAPI": ["fastapi"], "Flask": ["flask"], "Django": ["django"],
    "Spring Boot": ["spring boot", "springboot"],
    # data / ML
    "Machine Learning": ["machine learning", "ml"], "Deep Learning": ["deep learning"],
    "NLP": ["nlp", "natural language processing"], "Computer Vision": ["computer vision", "opencv"],
    "LLMs": ["llm", "llms", "large language model", "large language models", "generative ai", "genai"],
    "RAG": ["rag", "retrieval augmented generation", "retrieval-augmented generation"],
    "TensorFlow": ["tensorflow"], "PyTorch": ["pytorch"], "Keras": ["keras"],
    "Scikit-learn": ["scikit-learn", "sklearn", "scikit learn"], "Pandas": ["pandas"], "NumPy": ["numpy"],
    "Data Analysis": ["data analysis", "data analytics", "exploratory data analysis", "eda"],
    "Data Visualization": ["data visualization", "data visualisation", "matplotlib", "seaborn"],
    "Power BI": ["power bi", "powerbi"], "Tableau": ["tableau"], "Excel": ["excel", "ms excel"],
    "Statistics": ["statistics", "statistical"], "Spark": ["spark", "pyspark", "apache spark"],
    "Hadoop": ["hadoop"], "Airflow": ["airflow"], "ETL": ["etl", "data pipelines", "data pipeline"],
    "Kafka": ["kafka"],
    # databases
    "SQL": ["sql", "mysql", "t-sql", "pl/sql"], "PostgreSQL": ["postgresql", "postgres"],
    "MongoDB": ["mongodb", "mongo"], "Redis": ["redis"], "SQLite": ["sqlite"],
    # devops / cloud / tools
    "Git": ["git"], "GitHub": ["github"], "Docker": ["docker"], "Kubernetes": ["kubernetes", "k8s"],
    "AWS": ["aws", "amazon web services"], "Azure": ["azure"], "GCP": ["gcp", "google cloud"],
    "CI/CD": ["ci/cd", "cicd", "continuous integration", "continuous deployment"],
    "GitHub Actions": ["github actions"], "Jenkins": ["jenkins"], "Linux": ["linux", "unix"],
    "Terraform": ["terraform"], "OpenTelemetry": ["opentelemetry", "otel"], "Prometheus": ["prometheus"],
    "Grafana": ["grafana"], "Postman": ["postman"],
    # computer science
    "Data Structures & Algorithms": ["data structures", "algorithms", "dsa", "data structures and algorithms"],
    "OOP": ["oop", "object oriented", "object-oriented"], "System Design": ["system design"],
    "Microservices": ["microservices", "microservice"], "Agile": ["agile", "scrum"],
    "Testing": ["unit testing", "pytest", "junit", "jest", "test automation", "selenium"],
    "Operating Systems": ["operating systems"], "Networking": ["computer networks", "networking"],
    "Cybersecurity": ["cybersecurity", "cyber security", "infosec", "security testing"],
}

_ALIAS = {}
for _name, _aliases in SKILLS.items():
    _ALIAS[_name.lower()] = _name
    for _a in _aliases:
        _ALIAS.setdefault(_a.lower(), _name)

# Words that are also ordinary English ("react to feedback", "excel at", "swift response").
# These only count when written like a name: React, Excel, REACT.
AMBIGUOUS = {"react", "excel", "swift", "rust", "spark", "ruby", "express"}


def _pattern(alias):
    edge = r"(?<![A-Za-z0-9+#.])" + "{}" + r"(?![A-Za-z0-9+#])"
    if alias in AMBIGUOUS:
        return re.compile(edge.format("(?:" + alias.title() + "|" + alias.upper() + ")"))
    return re.compile(edge.format(re.escape(alias)), re.I)


# One regex per alias, so "java" doesn't match inside "javascript", and "c++" works
_PATTERNS = {alias: _pattern(alias) for alias in _ALIAS}

NICE_INLINE = re.compile(
    r"(preferred|nice to have|good to have|bonus|a plus|is a plus|added advantage|"
    r"optional|desirable|familiarity with|exposure to)", re.I
)
HEADER_NICE = re.compile(r"(preferred|nice to have|good to have|bonus|plus|desirable|optional)", re.I)
HEADER_MUST = re.compile(
    r"(required|requirements|must have|must-have|qualifications|responsibilities|what you|"
    r"skills|about the role|eligibility)", re.I
)


def canonical(name):
    """'sklearn' -> 'Scikit-learn'. None if we don't know the skill."""
    return _ALIAS.get((name or "").strip().lower())


def extract_skills(text):
    """The set of known skills mentioned anywhere in the text."""
    return {_ALIAS[a] for a, p in _PATTERNS.items() if p.search(text or "")}


def extract_jd_skills(jd_text):
    """{"must": set, "nice": set}. A skill is 'nice' only if every mention of it sits in
    a nice-to-have section or sentence."""
    mode = "must"
    must, nice = set(), set()
    # split into lines/bullets, and further into sentences, so "Python is required.
    # Docker is a plus." is judged one sentence at a time
    for raw in re.split(r"[\n\r•·▪●]+|(?<=[.;!?])\s+", jd_text or ""):
        line = raw.strip()
        if not line:
            continue
        short = len(line) < 60
        if short and HEADER_NICE.search(line):
            mode = "nice"
        elif short and HEADER_MUST.search(line) and not HEADER_NICE.search(line):
            mode = "must"
        line_is_nice = mode == "nice" or bool(NICE_INLINE.search(line))
        for skill in extract_skills(line):
            (nice if line_is_nice else must).add(skill)
    nice -= must
    return {"must": must, "nice": nice}


def jd_notes(jd_text):
    """Facts about the posting that aren't skills."""
    notes, text = [], jd_text or ""
    m = re.search(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years?|yrs?)\b", text, re.I)
    if m and int(m.group(1)) > 0:
        notes.append(f"Mentions {m.group(0).strip()} of experience")
    if re.search(r"\b(fresher|freshers|entry[- ]level|new grad|graduate|intern|internship|trainee)\b", text, re.I):
        notes.append("Looks open to freshers or interns")
    batch = re.search(r"\b(?:batch(?: of)?\s*(20\d{2})|(20\d{2})\s*(?:batch|graduates?|pass[- ]?outs?))", text, re.I)
    if batch:
        notes.append(f"Mentions the {batch.group(1) or batch.group(2)} batch")
    if re.search(r"\b(cgpa|gpa|percentage|aggregate)\b", text, re.I):
        notes.append("Mentions a minimum CGPA or percentage: check it against your marks")
    return notes


def compare(jd_text, have):
    """Compare a job description with the skills you have (a set of canonical names)."""
    jd = extract_jd_skills(jd_text)
    must, nice = sorted(jd["must"]), sorted(jd["nice"])
    have_must = [s for s in must if s in have]
    have_nice = [s for s in nice if s in have]
    return {
        "must": must, "nice": nice,
        "have_must": have_must, "missing_must": [s for s in must if s not in have],
        "have_nice": have_nice, "missing_nice": [s for s in nice if s not in have],
        "percent": round(100 * len(have_must) / len(must)) if must else None,
        "notes": jd_notes(jd_text),
    }


def render_fit(result):
    """Plain-text answer for Telegram."""
    if not result["must"] and not result["nice"]:
        return (
            "I couldn't find any skills I know in that text. Is it the full job description? "
            "Paste the whole 'Requirements' section."
        )
    lines = []
    if result["percent"] is not None:
        lines.append(
            f"🎯 Fit: you have {len(result['have_must'])} of {len(result['must'])} required "
            f"skills ({result['percent']}%)"
        )
    else:
        lines.append("🎯 Only nice-to-have skills were listed")
    if result["have_must"]:
        lines.append("✅ You have: " + ", ".join(result["have_must"]))
    if result["missing_must"]:
        lines.append("❌ Missing (required): " + ", ".join(result["missing_must"]))
    if result["have_nice"]:
        lines.append("✅ Nice-to-have you have: " + ", ".join(result["have_nice"]))
    if result["missing_nice"]:
        lines.append("➕ Missing (nice to have): " + ", ".join(result["missing_nice"]))
    if result["notes"]:
        lines.append("ℹ️ " + " · ".join(result["notes"]))

    lines += ["", "Resume tips"]
    if result["have_must"]:
        lines.append(
            f"• Put {', '.join(result['have_must'][:4])} near the top of your skills section for this application."
        )
    if result["missing_must"]:
        lines.append(
            "• For a missing skill you HAVE used (even in a college project), add it to your skills "
            "list and to a project line. Only claim what you could discuss in an interview."
        )
        lines.append(
            "• For ones you haven't used: pick one or two small ones to learn first. If most required "
            "skills match, applying anyway is reasonable."
        )
    lines += ["", "This compares keywords only. It can't judge how strong your projects are."]
    return "\n".join(lines)


def render_skills(skills):
    return ", ".join(sorted(skills)) if skills else "none"


def extract_text_from_pdf(data):
    """Plain text from a PDF's bytes. Raises ValueError with a friendly message."""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ValueError("PDF reading isn't installed on this server (pypdf).") from None
    try:
        reader = PdfReader(io.BytesIO(bytes(data)))
        text = "\n".join((page.extract_text() or "") for page in reader.pages[:6])
    except Exception:
        raise ValueError("I couldn't read that PDF.") from None
    if len(text.strip()) < 50:
        raise ValueError(
            "I found almost no text in that PDF. It may be a scanned image. "
            "Paste your resume text after /setresume instead."
        )
    return text[:30000]