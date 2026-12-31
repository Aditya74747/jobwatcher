"""Daily review queue. Only a human runs add-many."""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from datetime import date
from urllib.parse import urlsplit

from . import discover, http, market, robots, sources
from .config import Company, Filters, fold, place_text
from .report import careers_link
from .store import same_job_key

MAX_NAMES = 20
MAX_REQUESTS = 150
STATE = "discovery.json"
REPORT = "NEW-EMPLOYERS.md"
READY = "new-employers.txt"
# Only these platforms are guessed. Other supported readers require a registry entry.
GUESSES = ("greenhouse", "ashby", "lever")
OWNER_HOSTS = {"ashby": "jobs.ashbyhq.com", "lever": "jobs.lever.co"}
SUPPORTED = set(GUESSES) | {"join", "personio", "recruitee", "smartrecruiters", "teamtailor"}
SLUG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}")


def key(name):
    return "".join(market._name_words(name))


def safe_name(name):
    return bool(re.fullmatch(r"[\w .&'’+(),/-]{2,130}", name)) and bool(key(name))


def clean(text):
    return " ".join(re.sub(r"\S*@\S*|https?://\S+|[<>\[\]|]", " ", text).split())[:150]


def exclusions(root):
    for filename in ("NOT-WATCHED.md", "CAREER-SITES.md"):
        for line in (root / filename).read_text(encoding="utf-8").splitlines():
            if line.startswith("- "):
                yield from re.findall(r"\[([^]]+)\]\(https?://", line)
            if line.startswith("- **"):
                label, _, rest = line[4:].partition("**")
                words = label.rstrip(":").split()
                # "**HUK-COBURG:** the host refused": an employer. "**Refuse automated visits:** A, B": a heading.
                if label.endswith(":") and rest.strip()[:1].islower() and all(w[0].isupper() for w in words):
                    yield label[:-1]
                elif label.endswith(":"):
                    for part in re.split(r"[,;] |\. ", rest.strip()):
                        name = re.split(r" \(|: | uses | lists ", part)[0].strip(" .")
                        if safe_name(name):
                            yield name
                elif key(label):
                    yield label
            if line.startswith("|"):
                cell = line.split("|")[1].strip()
                cell = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", cell).replace("*", "")
                for part in re.split(r" / |, | and ", cell):
                    if key(part):
                        yield part
                yield cell


def registry(path):
    boards = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        name, platform, slug = line.split("\t")
        if platform in SUPPORTED and SLUG.fullmatch(slug):
            boards[key(name)].append((platform, slug))
    return boards


def board(platform, slug, name, filters):
    if platform == "teamtailor":
        return Company(name, "rss", {"url": discover._teamtailor_feed(slug)}, filters)
    return Company(name, platform, {discover.PLATFORMS[platform]: slug}, filters)


def watched_boards(companies):
    result = set()
    for c in companies:
        if c.type in SUPPORTED:
            result.add((c.type, str(c.options.get(discover.PLATFORMS[c.type], "")).lower()))
        if c.type == "rss" and (host := urlsplit(str(c.options.get("url", ""))).hostname):
            if host.endswith(".teamtailor.com"):
                result.add(("teamtailor", host.split(".")[0]))
    return result


def candidates(lines, companies, excluded, include_fulltime=False):
    watched = {c.name: [str(c.options[k]) for k in ("board", "site", "account", "company")
                        if c.options.get(k)] for c in companies}
    watched.update({name: [] for name in excluded if key(name)})
    lines = [r for r in lines if r.get("watcher", "student") == "student"
             or (include_fulltime and r.get("watcher") == "fulltime")]
    names, _ = market.unwatched(lines, watched)
    examples = defaultdict(list)
    for row in lines:
        if row.get("source") in market.MANY_EMPLOYERS and not row.get("status", "").startswith("not alerted"):
            name = market._AFTER_LEGAL_FORM.sub(r"\1", (row.get("employer") or "").strip())
            examples[key(name)].append(row)
    return {key(n): (n, count, examples[key(n)]) for n, count, _ in names
            if safe_name(n) and not re.search(r"\b(?:randstad|adecco|hays|manpower|personalvermittlung|"
                                              r"personaldienst\w*|recruitment|talent acquisition)\b", fold(n))}


def due(record, today):
    if not record:
        return True
    days = (today - date.fromisoformat(record["date"])).days
    return (record["result"] in ("nothing found", "retry") or record.get("incomplete", False)) and days >= (
        60 if record["result"] == "nothing found" else 1)


def queue(names, boards, records, today, limit):
    def priority(k):
        old = records.get(k, {})
        return (old.get("date", ""), not boards.get(k), -names[k][1], k)
    return sorted((k for k in names if due(records.get(k), today)), key=priority)[:min(MAX_NAMES, limit)]


def opening(title, location):
    city = same_job_key(re.split(r"[,;|]", location)[0])
    if not city or city in {"remote", "germany", "deutschland", "hybrid", "europe", "eu", "bundesweit",
                           "de", "austria", "switzerland", "france", "netherlands", "worldwide"}:
        return None
    return (same_job_key(title), city) if title.strip() else None


def evidence(name, owner, jobs, examples):
    if owner:
        if not discover.same_owner(owner, name):
            return False, "Different board owner: " + clean(owner)
        return True, "Board names " + clean(owner)
    openings = {opening(t, loc) for t, loc in examples} - {None}
    for job in jobs:
        if opening(job.title, job.location) in openings:
            return True, "Same title and place: " + clean(f"{job.title} ({job.location})")
    return False, "Board address alone, no confirmed owner"


class Limit(Exception):
    pass


class Scan:
    """Sequential requests through the regular HTTP lanes. Budget every actual send."""
    def __init__(self, seconds, requests=MAX_REQUESTS):
        self.end = time.monotonic() + seconds
        self.limit = min(requests, MAX_REQUESTS)
        self.sent = 0
        self.stopped = set()
        self.rules = {}
        self.hosts = set()
        self.paths = set()
        self.failures = set()

    def guard(self, url):
        if self.sent >= self.limit or time.monotonic() >= self.end:
            raise Limit
        parts = urlsplit(url)
        host = parts.netloc
        if parts.scheme != "https" or host not in self.hosts:
            raise http.FetchError("unapproved redirect")
        if parts.path != "/robots.txt":
            if parts.path.rstrip("/") not in self.paths:
                raise http.FetchError("unapproved board path")
            if host not in self.rules or robots.forbidding(self.rules[host], url):
                raise http.FetchError("robots restriction")
        self.sent += 1

    def read(self, platform, action):
        urls = http.requests_of(action)
        if not urls:
            raise http.FetchError("no board request")
        self.hosts = {urlsplit(u).netloc for u in urls}
        self.paths = {urlsplit(u).path.rstrip("/") for u in urls}
        if platform == "join":
            self.paths.add("/candidate-api/graphql")
        if platform == "personio":
            self.paths.add("")  # Public board fallback when the XML feed is disabled.
        if platform in OWNER_HOSTS and http.is_paused("https://" + OWNER_HOSTS[platform]):
            self.stopped.add(platform)
        if platform in self.stopped or self.hosts & self.failures or any(http.is_paused(u) for u in urls):
            raise http.SitePaused("platform resting")
        with http.request_guard(self.guard):
            try:
                for host in self.hosts - self.rules.keys():
                    # Do not keep requesting an unreadable robots file for every name.
                    self.failures.add(host)
                    try:
                        body = http.get_text(f"https://{host}/robots.txt")
                    except http.FetchError as exc:
                        # As in robots.check_site: Ashby answers 401 for the file it doesn't have.
                        if not str(exc).startswith(("HTTP 400 ", "HTTP 401 ", "HTTP 404 ", "HTTP 410 ")):
                            raise
                        body = ""
                    rules, delay = robots.rules_for(body)
                    if delay > http.lane_of(host)[1]:
                        raise http.FetchError("robots delay exceeds lane gap")
                    self.rules[host] = rules
                    self.failures.remove(host)
                return action()
            except http.FetchError as exc:
                if any(http.is_paused(u) for u in urls) or re.search(r"403|429|Refused", str(exc)):
                    self.stopped.add(platform)
                raise


def inspect(scan, name, examples, hints, watched, filters):
    choices = list(hints)
    for platform in GUESSES:
        choices.extend((platform, slug) for slug in discover.slugs(name, platform)[:1])
    unsure = None
    errors = []
    europe = Filters(locations=filters.locations, outside=filters.outside)
    for platform, slug in dict.fromkeys(choices):
        if (platform, slug.lower()) in watched or not SLUG.fullmatch(slug):
            continue
        c = board(platform, slug, name, filters)
        try:
            jobs = scan.read(platform, lambda c=c: sources.fetch_jobs(c))
        except Limit:
            errors.append("daily budget")
            break
        except (http.FetchError, ValueError, KeyError, TypeError) as exc:
            if not str(exc).startswith(("HTTP 404 ", "HTTP 410 ")):
                errors.append(platform)
            continue
        if getattr(jobs, "gaps", None):
            errors.append(platform)
            continue
        local = [j for j in jobs if j.location and europe.place_in(place_text(j.location))
                 and europe.location_ok(j.location)]
        if not local:
            continue
        owner = ""
        if platform in discover.OWNER_NAMED:
            try:
                owner = scan.read(platform, lambda p=platform, s=slug: discover.board_owner(p, s))
            except (http.FetchError, ValueError, Limit):
                errors.append(platform)
                continue
        proven, proof = evidence(name, owner, local, examples)
        result = dict(platform=platform, slug=slug, board=careers_link(c), proof=proof,
                      matches=sum(filters.matches(j) for j in jobs), result="ready" if proven else "unsure")
        if proven:
            return result
        unsure = unsure or result
    if unsure:
        if errors:
            unsure["incomplete"] = True
        return unsure
    if errors:
        return dict(result="retry", proof="Incomplete: " + ", ".join(dict.fromkeys(errors)))
    return dict(result="nothing found", proof="No eligible European board in this scan")


def load_state(path):
    if not path.exists():
        return {"day": "", "records": {}, "pauses": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        date.fromisoformat(state["day"])
        for k, row in state["records"].items():
            date.fromisoformat(row["date"])
            if row["source"] not in market.MANY_EMPLOYERS or row["watcher"] not in ("student", "fulltime"):
                raise ValueError
            if not all(isinstance(row[field], str) for field in ("title", "place", "proof", "board")):
                raise ValueError
            if not safe_name(row["name"]) or k != key(row["name"]) or row["result"] not in (
                    "ready", "unsure", "retry", "nothing found"):
                raise ValueError
            if row["result"] in ("ready", "unsure"):
                if row["platform"] not in SUPPORTED or not SLUG.fullmatch(row["slug"]):
                    raise ValueError
                if not row["proof"] or not row["board"]:
                    raise ValueError
        if not all(isinstance(t, (int, float)) for t in state["pauses"].values()):
            raise ValueError
        return state
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Invalid discovery state. Preserve the previous files and inspect manually.") from exc


def write(folder, state):
    lines = ["# Employers for review", "", state["day"] + " UTC. Matches count jobs passing the current filters.",
             "Review ownership before using new-employers.txt. No employers added.", ""]
    ready = []
    for status in ("ready", "unsure", "nothing found", "retry"):
        rows = [r for r in state["records"].values() if r["result"] == status]
        rows.sort(key=lambda r: (r["date"], r.get("matches", 0)), reverse=True)
        lines.extend([f"## {status.capitalize()} ({len(rows)})", ""])
        for i, row in enumerate(rows):
            name = row["name"]
            if status == "ready":
                ready.append(discover.Hit(name, row["platform"], row["slug"], 0, 0, 0).line())
            if i >= 20:
                continue
            link = f"[{name}]({row['board']})" if row.get("board") else name
            matches = f" · {row['matches']} matching" if "matches" in row else ""
            lines.append(f"- {link}{matches} · {row['proof']} ({row['date']})")
        if len(rows) > 20:
            lines.append("More in discovery.json.")
        lines.append("")
    for filename, body in ((REPORT, "\n".join(lines)), (READY, "".join(line + "\n" for line in ready)),
                           (STATE, json.dumps(state, ensure_ascii=False))):
        tmp = folder / (filename + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        tmp.replace(folder / filename)


def run(root, folder, cfg, lines, today, scan, limit=MAX_NAMES, include_fulltime=False):
    state = load_state(folder / STATE)
    if state["day"] >= today.isoformat():
        return 0
    http.restore_pauses(state["pauses"])
    records = state["records"]
    # Negative results outlive the 30-day log. Reapply all exclusions before a retry.
    excluded = list(exclusions(root))
    history = [dict(employer=r["name"], source=r["source"], watcher=r["watcher"],
                    title=r["title"], location=r["place"]) for r in records.values()]
    eligible = candidates(history, cfg.companies, excluded, include_fulltime)
    names = eligible | candidates(lines, cfg.companies, excluded, include_fulltime)
    boards = registry(root / "boards-germany-candidates.tsv")
    watched = watched_boards(cfg.companies)
    # Preserve negative history across the rolling market window. Remove accepted boards.
    for k, row in list(records.items()):
        address = (row.get("platform"), row.get("slug", "").lower())
        if address in watched or k not in names:
            del records[k]
            names.pop(k, None)
        elif row["result"] == "ready":
            watched.add(address)
    state["day"] = today.isoformat()
    # A runner killed in a slow HTTP call must not spend another daily budget next round.
    state["requests"] = 0
    write(folder, state)
    count = 0
    for k in queue(names, boards, records, today, limit):
        if scan.sent >= scan.limit or time.monotonic() >= scan.end:
            break
        name, _, rows = names[k]
        examples = [(r.get("title") or "", r.get("location") or "") for r in rows]
        result = inspect(scan, name, examples, boards.get(k, []), watched, cfg.filters)
        if result["result"] == "ready":
            watched.add((result["platform"], result["slug"].lower()))
        original = rows[0]
        records[k] = dict(name=name, date=state["day"], title=clean(examples[0][0]),
                          place=clean(examples[0][1]), source=original["source"],
                          watcher=original.get("watcher", "student"), **result)
        records[k].setdefault("board", "")
        count += 1
        state["pauses"] = http.pause_deadlines()
        state["requests"] = scan.sent
        write(folder, state)
        print(f"{name}: {result['result']} ({result['proof']})", flush=True)
    return count
