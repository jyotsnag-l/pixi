"""
Fetch NeetCode 150 metadata and save it to data/problems.json.
Run from the project root:  python scripts/fetch_problems.py
"""
import json
import urllib.error
import urllib.request
from pathlib import Path

SOURCE_URL = (
    "https://raw.githubusercontent.com/"
    "neetcode-gh/leetcode/main/.problemSiteData.json"
)

# Practice links on NeetCode's own site. Used for the 7 problems that are
# LeetCode Premium (a LeetCode link would hit a paywall). You can add ANY
# problem here later to force a specific link: copy it from the address bar.
NEETCODE_URL_OVERRIDES = {
    "encode-and-decode-strings":
        "https://neetcode.io/problems/string-encode-and-decode?list=neetcode150",
    "walls-and-gates":
        "https://neetcode.io/problems/islands-and-treasure?list=neetcode150",
    "number-of-connected-components-in-an-undirected-graph":
        "https://neetcode.io/problems/count-connected-components?list=neetcode150",
    "graph-valid-tree":
        "https://neetcode.io/problems/valid-tree?list=neetcode150",
    "alien-dictionary":
        "https://neetcode.io/problems/foreign-dictionary?list=neetcode150",
    "meeting-rooms":
        "https://neetcode.io/problems/meeting-schedule?list=neetcode150",
    "meeting-rooms-ii":
        "https://neetcode.io/problems/meeting-schedule-ii?list=neetcode150",
}


def fetch_dataset():
    request = urllib.request.Request(
        SOURCE_URL, headers={"User-Agent": "Mozilla/5.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError) as e:
        raise SystemExit(f"Could not download the dataset: {e}")


def get_problem_url(slug):
    """NeetCode link when we have one, otherwise the problem's own LeetCode page.
    (The dataset only has LeetCode-style slugs, and NeetCode renamed many
    problems, so guessing NeetCode links for all 150 would break some.)"""
    return NEETCODE_URL_OVERRIDES.get(slug) or f"https://leetcode.com/problems/{slug}/"


def main():
    print("Fetching NeetCode dataset...")
    data = fetch_dataset()

    problems = []
    for item in data:
        if not item.get("neetcode150"):
            continue

        slug = item.get("link", "").strip("/")
        if not slug:
            print(f"Skipping missing slug: {item.get('problem')}")
            continue

        video_id = item.get("video")
        problems.append({
            "slug": slug,
            "name": item.get("problem", "Unknown"),
            "url": get_problem_url(slug),
            "topic": item.get("pattern", "Uncategorized"),
            "difficulty": item.get("difficulty", "Unknown"),
            "video_id": video_id,
            # The bot shows these as buttons
            "video_url": (
                f"https://www.youtube.com/watch?v={video_id}" if video_id else None
            ),
            "solution_url": f"https://neetcode.io/solutions/{slug}",
            # No progress field on purpose: progress lives in data/progress.db,
            # so re-running this script can never wipe it.
        })

    # Safety checks: don't overwrite your file if the source changed shape
    if len(problems) != 150:
        raise SystemExit(f"Expected 150 problems, got {len(problems)}. Not saving.")

    for p in problems:
        if len(f"done:{p['slug']}".encode("utf-8")) > 64:
            raise SystemExit(f"Telegram button data too long for: {p['slug']}")

    output = Path(__file__).resolve().parent.parent / "data" / "problems.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as file:
        json.dump(problems, file, indent=4, ensure_ascii=False)

    neetcode_links = sum(1 for p in problems if "neetcode.io" in p["url"])
    print("\n========== FETCH COMPLETE ==========")
    print(f"Total problems:       {len(problems)}")
    print(f"NeetCode practice links: {neetcode_links}")
    print(f"LeetCode links:          {len(problems) - neetcode_links}")
    print(f"Saved to: {output}")
    print("====================================")


if __name__ == "__main__":
    main()