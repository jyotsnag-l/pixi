"""Measures how well src/extractor.py does on the example emails in tests/fake_emails.json.

Run from the project root:   python scripts/eval_extractor.py                 (tests/fake_emails.json)
                             python scripts/eval_extractor.py tests/holdout_emails.json
Add your own (with private details removed) to tests/fake_emails.json to improve it.
"""
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
import extractor  # noqa: E402

path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "tests" / "fake_emails.json"
emails = json.loads(path.read_text(encoding="utf-8"))
rows, wrong = [], []
for e in emails:
    mail = dict(e, received=datetime.date.fromisoformat(e["received"]))
    got = extractor.extract(mail) or {"kind": "none", "deadline": None, "priority": None}
    want = e["expect"]
    kind_ok = got["kind"] == want["kind"]
    deadline_ok = got["deadline"] == want["deadline"]
    prio_ok = want["priority"] is None or got["priority"] == want["priority"]
    rows.append((kind_ok, deadline_ok, prio_ok, want["kind"]))
    if not (kind_ok and deadline_ok and prio_ok):
        wrong.append((e["id"], e["subject"][:55], want, {k: got[k] for k in ("kind", "deadline", "priority")}))

n = len(rows)
pct = lambda c: f"{100 * c / n:.0f}%"
print(f"\n{n} example emails")
print(f"  right kind (action / opportunity / ignore): {sum(r[0] for r in rows)}/{n} = {pct(sum(r[0] for r in rows))}")
print(f"  right deadline:                             {sum(r[1] for r in rows)}/{n} = {pct(sum(r[1] for r in rows))}")
print(f"  right priority (where one was expected):    {sum(r[2] for r in rows)}/{n} = {pct(sum(r[2] for r in rows))}")
print(f"  everything right:                           {sum(all(r[:3]) for r in rows)}/{n} = {pct(sum(all(r[:3]) for r in rows))}")
if wrong:
    print("\nMismatches:")
    for id, subject, want, got in wrong:
        print(f"  {id}  {subject!r}\n       wanted {want}\n       got    {got}")