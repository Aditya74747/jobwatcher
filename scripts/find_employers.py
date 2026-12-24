"""Find employers we don't watch yet, with the open-source project career-ops (github.com/career-ops-hq/career-ops):
its public search server names employers with matching jobs, its employer registry (CC BY 4.0) their job boards.

    git clone --depth 1 https://github.com/career-ops-hq/career-ops SOMEWHERE
    uv run python scripts/find_employers.py SOMEWHERE --since 2026-12-24 --out new.txt      (student jobs)
    uv run python scripts/find_employers.py SOMEWHERE --since 2027-01-08 --out new.txt --fulltime
    uv run jobwatcher add-many new.txt --report failed.txt

Run it by hand now and then (every few weeks), never on a timer: at most MAX_REQUESTS requests, one every
two seconds, and it stops at the first refusal. Only search words and the country are sent. The jobs are judged
by our own filters. Read the list before adding it: names on small boards can belong to another company."""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from jobwatcher.config import FULLTIME_CONFIG, add_fulltime, load  # noqa: E402
from jobwatcher.models import Job  # noqa: E402
from jobwatcher.store import name_key  # noqa: E402

SERVER = "https://mcp.career-ops.org/mcp"
MAX_REQUESTS = 24
STUDENT = ["werkstud*", "working student*", "praktik*", "intern", "internship*", "masterarbeit*", "abschlussarbeit*",
           "thesis*", "studentische*"]
FULLTIME = ["software*", "developer*", "entwickler*", "data*", "python", "machine learning", "informatik*", "devops"]
# How a board of the registry is written for add-many. Workable is left out (it once banned us for 23 hours).
LINE = {"join": "{board} | join", "successfactors": "{url} | successfactors", "teamtailor": "{url}/jobs.rss | rss",
        "phenom": "{url}/global/en | phenom", "personio": "{url}", "workday": "{url}", "ashby": "{url}", "lever": "{url}",
        "greenhouse": "{url}", "recruitee": "{url}", "smartrecruiters": "{url}", "oraclecloud": "{url}"}


def search(args: dict, number: int) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": number, "method": "tools/call",
                       "params": {"name": "search_postings", "arguments": args}}).encode()
    req = urllib.request.Request(SERVER, body, {
        "Content-Type": "application/json", "Accept": "application/json", "MCP-Protocol-Version": "2025-06-18",
        "User-Agent": "jobwatcher/1.0"})
    with urllib.request.urlopen(req, timeout=60) as f:
        result = json.load(f)["result"]
    return result.get("structuredContent") or json.loads(result["content"][0]["text"])


def postings(words: list[str], since: str, country: str) -> list[dict]:
    found, sent = {}, 0
    for word in words:
        cursor = None
        while sent < MAX_REQUESTS:
            args = {"query": word, "candidate_country": country, "first_seen_since": f"{since}T00:00:00Z", "limit": 50}
            sent += 1
            answer = search({**args, "cursor": cursor} if cursor else args, sent)
            if "results" not in answer:
                print("The server stopped answering:", str(answer)[:200])
                return list(found.values())
            found.update((job["id"], job) for job in answer["results"])
            cursor = answer.get("next_cursor")
            time.sleep(2)
            if not cursor:
                break
    print(f"{sent} requests, {len(found)} jobs")
    return list(found.values())


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("clone", type=Path, help="folder of a career-ops clone (only its data files are read)")
    p.add_argument("--since", required=True, help="jobs first seen since this day, YYYY-MM-DD")
    p.add_argument("--country", default="DE")
    p.add_argument("--fulltime", action="store_true", help="judge by the full-time filters (fulltime.toml)")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()

    cfg = load(Path("config.toml"))
    filters = cfg.filters
    if a.fulltime:
        if not cfg.fulltime:
            add_fulltime(cfg, Path(FULLTIME_CONFIG), force=True)
        filters = next(c.fulltime for c in cfg.companies if c.fulltime)
    watched = {name_key(c.name) for c in cfg.companies}
    options = " ".join(json.dumps(c.options, ensure_ascii=False).lower() for c in cfg.companies)

    boards: dict[str, list[dict]] = {}
    for file in (a.clone / "employers" / "boards").rglob("*.ndjson"):
        for line in file.read_text(encoding="utf-8").splitlines():
            if line.strip() and not (row := json.loads(line)).get("retired"):
                boards.setdefault(name_key(row["name"]), []).append(row)

    employers: dict[str, list[dict]] = {}
    for job in postings(FULLTIME if a.fulltime else STUDENT, a.since, a.country):
        name = (job.get("employer") or {}).get("name", "")
        if name and name_key(name) not in watched and filters.matches(
                Job(job["id"], job["title"], job["url"], "; ".join(job.get("locations") or []))):
            employers.setdefault(name, []).append(job)
    lines, without = [], []
    for name, jobs in sorted(employers.items()):
        host = urlsplit(jobs[0]["url"]).netloc.lower()
        rows = boards.get(name_key(name), [])
        rows = [r for r in rows if urlsplit(r["careers_url"]).netloc.lower() == host] or rows
        if any(r["careers_url"].lower().rstrip("/") in options or f'"{r["board"].lower()}"' in options for r in rows):
            continue   # its board is watched under another name
        row = next((r for r in rows if r["ats"] in LINE), None)
        if row:
            lines.append(f"{re.sub(r'\s+[|]\s+', ' / ', name)} | "
                         + LINE[row["ats"]].format(board=row["board"], url=row["careers_url"].rstrip("/")))
        else:
            without.append(f"# no readable board: {name} | {jobs[0]['url']}")
    a.out.write_text("\n".join(lines + without) + "\n", encoding="utf-8")
    print(f"{len(lines)} employers to add, {len(without)} without a board we can read: {a.out}")


if __name__ == "__main__":
    main()
