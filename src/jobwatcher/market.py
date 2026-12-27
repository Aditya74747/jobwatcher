"""The job-market log: one line of JSON per new matching job, kept to learn from later.

Each line records what the job is (title, company, place, kind, role family, level), the
technologies its title and description name, whether German is asked for, remote work, a salary
when one is stated, a piece of the description, and what happened to it (alerted, or why not).
Other projects read it too: which skills are asked for most (for the CV), which companies hire,
how many jobs ask for German.

Size limits (the files live on the `state` branch; GitHub refuses files over 100 MB and every run
uploads what changed):
- one file per day, `market/YYYY-MM-DD.jsonl.gz`, appended to as a new gzip member each run
  (gzip readers read all members as one file). Only today's file changes, so a run uploads a
  small file, never the whole history;
- descriptions are cut to DESC_CHARS characters;
- a day stops taking lines at MAX_DAY_BYTES compressed (a warning is logged);
- `prune()` deletes the oldest days while the folder is over MAX_TOTAL_BYTES.
"""

from __future__ import annotations

import gzip
import json
import logging
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from .config import MANY_EMPLOYERS, fold, home_office_open, says_remote
from .models import Job
from .store import name_key, same_job_key

log = logging.getLogger(__name__)

DESC_CHARS = 1200
MAX_DAY_BYTES = 4_000_000        # compressed; about 5,000 jobs
MAX_TOTAL_BYTES = 60_000_000     # all days together, compressed (about a year for student jobs)
PAGES_PER_RUN = 20               # job pages opened per run for a description (politeness)

# Technologies, as named in titles and descriptions (accents and case ignored).
TECH: dict[str, str] = {
    "Python": r"python", "Java": r"java(?!\s*script)", "JavaScript": r"javascript|js", "TypeScript": r"typescript|ts",
    "C++": r"c\+\+|cpp", "C#": r"c#|c sharp", ".NET": r"\.net|dotnet|asp\.net",
    "Go": r"golang", "Rust": r"rust", "Kotlin": r"kotlin", "Swift": r"swift",
    "Scala": r"scala", "R": r"rstudio|(?<=python, )r|(?<=python/)r|(?<=python und )r|(?<=python and )r|(?<=python or )r|r(?= (and|und|or|oder) python)",
    "PHP": r"php", "Ruby": r"ruby|rails", "MATLAB": r"matlab", "VBA": r"vba", "ABAP": r"abap", "Bash": r"bash|shell scripting",
    "SQL": r"sql|t-sql|pl/sql", "PostgreSQL": r"postgres\w*", "MySQL": r"mysql", "Oracle DB": r"oracle (db|database|datenbank)",
    "MongoDB": r"mongo\w*", "Redis": r"redis", "Elasticsearch": r"elastic\w*", "Snowflake": r"snowflake",
    "Databricks": r"databricks", "Spark": r"spark|pyspark", "Kafka": r"kafka", "Airflow": r"airflow", "dbt": r"dbt",
    "Hadoop": r"hadoop", "ETL": r"etl|elt", "Data warehouse": r"data ?warehous\w*|dwh", "Pandas": r"pandas",
    "NumPy": r"numpy", "scikit-learn": r"scikit-?learn|sklearn", "PyTorch": r"pytorch|torch",
    "TensorFlow": r"tensorflow|keras", "LLM": r"llms?|large language models?|sprachmodell\w*", "GenAI": r"genai|generative ai|generative ki",
    "RAG": r"rag|retrieval augmented", "LangChain": r"langchain|langgraph", "NLP": r"nlp|natural language",
    "Computer vision": r"computer vision|bildverarbeitung|opencv", "Machine learning": r"machine learning|maschinelle\w* lernen\w*|ml",
    "Deep learning": r"deep learning", "MLOps": r"mlops", "Statistics": r"statisti\w*",
    "Power BI": r"power ?bi", "Tableau": r"tableau", "Excel": r"excel", "Qlik": r"qlik\w*",
    "AWS": r"aws|amazon web services", "Azure": r"azure", "GCP": r"gcp|google cloud", "Docker": r"docker|container\w*",
    "Kubernetes": r"kubernetes|k8s|openshift", "Terraform": r"terraform", "Ansible": r"ansible", "CI/CD": r"ci/cd|ci cd|cicd|jenkins|github actions|gitlab ci",
    "Git": r"git|github|gitlab", "Linux": r"linux|unix", "Microservices": r"microservice\w*|micro-services?",
    "REST API": r"rest(ful)?(\s*-?api\w*)?|apis?", "GraphQL": r"graphql", "React": r"react(\.js|js)?", "Angular": r"angular",
    "Vue": r"vue(\.js|js)?", "Node.js": r"node(\.js|js)?", "Spring": r"spring( boot)?", "Django": r"django",
    "FastAPI": r"fastapi", "Flask": r"flask", "HTML/CSS": r"html5?|css3?", "iOS": r"ios", "Android": r"android",
    "SAP": r"sap|s/4 ?hana|s4hana", "Salesforce": r"salesforce", "ServiceNow": r"servicenow", "Jira": r"jira|confluence",
    "Agile/Scrum": r"agil\w*|scrum|kanban", "Embedded": r"embedded", "Microcontroller": r"microcontroller|mikrocontroller",
    "AUTOSAR": r"autosar", "ROS": r"ros2?", "Simulink": r"simulink", "LabVIEW": r"labview", "PLC": r"sps|plc",
    "Testing": r"test ?automat\w*|testautomatis\w*|selenium|playwright|cypress|pytest|junit", "Security": r"security|sicherheit",
    "Cloud": r"cloud", "Power Platform": r"power (apps|automate|platform)|powerapps", "UX/UI": r"ux|ui|figma|user experience",
}
_TECH = {name: re.compile(rf"(?<![\w.+#]){pattern}(?![\w+#])") for name, pattern in TECH.items()}

# Role family by the title, first match wins (the more specific families first).
ROLES = [
    ("Data engineering", r"data ?engineer\w*|datenengineer\w*|etl|data platform\w*|data architect\w*|data ops|dataops"),
    ("AI / ML / data science", r"data scien\w*|machine learning|ml|mlops|ai|ki|kunstliche\w* intelligenz|deep learning|llm\w*"
                               r"|genai|nlp|computer vision|applied scien\w*|artificial intelligence|ia"),
    ("Data / BI analytics", r"analyst\w*|analytics|analys\w*|business intelligence|bi|power bi|reporting|controlling|data"),
    ("DevOps / cloud / platform", r"devops|cloud|platform engineer\w*|sre|site reliability|kubernetes|infrastruct\w*|systems? engineer\w*"),
    ("Mobile", r"ios|android|mobile|app ?entwickl\w*|app developer"),
    ("Frontend", r"frontend\w*|front-end\w*|front end|web ?entwickl\w*|web developer|ui developer"),
    ("Backend", r"backend\w*|back-end\w*|back end"),
    ("Full stack", r"full ?stack\w*|full-stack\w*"),
    ("Embedded / hardware-near", r"embedded|firmware|mikrocontroller|microcontroller|autosar"),
    ("SAP / ERP", r"sap|erp|abap|s/4"),
    ("QA / testing", r"qa|test\w*|quality assurance|qualitatssicherung"),
    ("Product / UX", r"product (owner|manager)|produktmanag\w*|ux|ui|user experience|design\w*"),
    ("IT consulting", r"consult\w*|berater\w*|beratung"),
    ("IT operations / support", r"administrat\w*|admin|support|service ?desk|helpdesk|it|netzwerk\w*|network\w*"),
    ("Software engineering", r"software\w*|developer\w*|entwickler\w*|programmier\w*|engineer\w*|ingenieur\w*|informatik\w*"),
]
_ROLES = [(name, re.compile(rf"(?<!\w)({pattern})(?!\w)")) for name, pattern in ROLES]

LEVELS = [
    ("lead / head", r"head of|leiter\w*|leitung|director|direktor\w*|vp|vice president|chief|cto|cio|teamlead\w*|team lead\w*"
                    r"|lead|principal|staff engineer|bereichsleit\w*|abteilungsleit\w*"),
    ("senior", r"senior|sr|expert\w*|experte|experienced|erfahren\w*|architect\w*|architekt\w*"),
    ("junior / graduate", r"junior|jr|entry|entry-level|einsteiger\w*|berufseinsteiger\w*|absolvent\w*|graduate\w*|trainee\w*"
                          r"|young professional\w*|associate|nachwuchs\w*|debutant\w*|jeune diplome\w*"),
]
_LEVELS = [(name, re.compile(rf"(?<!\w)({pattern})(?!\w)")) for name, pattern in LEVELS]

COUNTRIES = [
    ("Germany", r"germany|deutschland|deu|, de$|, de,|(?:, (?:bw|by|be|bb|hb|hh|he|mv|ni|nw|nrw|rp|sl|sn|st|sh|th), de)"
                r"|berlin|munchen|munich|hamburg|frankfurt|koln|cologne|stuttgart|dusseldorf|leipzig|dresden|hannover"
                r"|nurnberg|nuremberg|karlsruhe|mannheim|bonn|essen|dortmund|bremen|heidelberg|darmstadt|aachen|walldorf"),
    ("Austria", r"austria|osterreich|, at$|wien|vienna|graz|linz|salzburg|innsbruck|klagenfurt"),
    ("Switzerland", r"switzerland|schweiz|suisse|svizzera|, ch$|zurich|geneva|geneve|genf|basel|bern|lausanne|zug|lugano"),
    ("France", r"france|frankreich|, fr$|paris|lyon|toulouse|marseille|nantes|bordeaux|lille|grenoble|strasbourg|sophia antipolis"),
    ("Netherlands", r"netherlands|nederland|amsterdam|rotterdam|eindhoven|utrecht|den haag|the hague|delft"),
    ("Other Europe", r"europe|eu|spain|espana|madrid|barcelona|italy|italia|milan|milano|rome|poland|polska|warsaw|krakow"
                     r"|czech\w*|prague|praha|portugal|lisbon|ireland|dublin|belgium|brussels|sweden|stockholm|denmark"
                     r"|copenhagen|finland|helsinki|norway|oslo|hungary|budapest|romania|bucharest|luxembourg"),
]
_COUNTRIES = [(name, re.compile(rf"(?<!\w)({pattern})(?!\w)")) for name, pattern in COUNTRIES]

_GERMAN_REQUIRED = re.compile(
    r"(sehr gute|fliessende|verhandlungssichere|ausgezeichnete|gute) deutsch\w*|deutsch\w* (in wort und schrift|fliessend"
    r"|verhandlungssicher|auf c1|c1|c2|b2|muttersprach\w*)|deutsch(kenntnisse)?\s*\(?(c1|c2|b2)"
    r"|(fluent|business[- ]fluent|very good|excellent|native)[^.]{0,25}german|german[^.]{0,20}(c1|c2|b2|fluent|required|mandatory|is a must)")
_GERMAN_PLUS = re.compile(r"german[^.]{0,30}(plus|advantage|nice to have|beneficial|a bonus)|deutschkenntnisse[^.]{0,30}(von vorteil|wunschenswert|ein plus)")
_ENGLISH = re.compile(r"(fluent|very good|good|excellent|business)[^.]{0,20}english|englisch\w*")
_REMOTE = re.compile(r"(?<!\w)(remote|home[- ]?office|mobiles? arbeit\w*|work from home|teletravail|anywhere)(?!\w)")
_HYBRID = re.compile(r"(?<!\w)(hybrid\w*)(?!\w)")
# Pay per hour or month in either order; a longer number ("EUR 120.000.000 in funding") is no salary.
_SALARY = re.compile(r"(?:€|eur)\s?\d[\d.,]*\s?(?:/|pro|per|an?)\s?(?:h|std|stunde|hour|monat|month)\b"
                     r"|(?<![\d.,])\d[\d.,]*\s?(?:€|eur)\s?(?:brutto\s?)?(?:/|pro|per|im)\s?(?:monat|month)\b"
                     r"|(?:€|eur|chf)\s?\d{2,3}[.,']?\d{3}(?![.,']?\d)(?:\s?(?:-|–|bis|to)\s?(?:€|eur|chf)?\s?\d{2,3}[.,']?\d{3})?"
                     r"|\d{2,3}[.,']?\d{3}\s?(?:-|–|bis|to)\s?\d{2,3}[.,']?\d{3}\s?(?:€|eur|chf)"
                     r"|\d{2,3}\s?k\s?(?:-|–|to)\s?\d{2,3}\s?k\s?(?:€|eur|chf)?|\d{1,3}(?:[.,]\d{1,2})?\s?(?:€|eur)\s?(?:/|pro|per)\s?(?:h|std|stunde|hour)")
_STOP_DE = re.compile(r"(?<!\w)(und|wir|sie|die|der|das|mit|fur|ihre|deine|bei|eine?)(?!\w)")
_STOP_EN = re.compile(r"(?<!\w)(and|we|you|the|with|for|your|our|will|are)(?!\w)")
_STOP_FR = re.compile(r"(?<!\w)(et|nous|vous|les|des|pour|avec|une|vos|notre)(?!\w)")


def _first(rules: list[tuple[str, re.Pattern[str]]], text: str, default: str = "") -> str:
    for name, pattern in rules:
        if pattern.search(text):
            return name
    return default


def technologies(text: str) -> list[str]:
    folded = fold(text)
    return [name for name, pattern in _TECH.items() if pattern.search(folded)]


def role(title: str) -> str:
    return _first(_ROLES, fold(title), "Other")


def level(title: str) -> str:
    return _first(_LEVELS, fold(title), "not stated")


def country(location: str) -> str:
    return _first(_COUNTRIES, fold(location))


def language(text: str) -> str:
    folded = fold(text)
    scores = {"de": len(_STOP_DE.findall(folded)), "en": len(_STOP_EN.findall(folded)), "fr": len(_STOP_FR.findall(folded))}
    best = max(scores, key=scores.get)
    return best if scores[best] >= 3 else ""


def entry(watcher: str, company: str, source: str, job: Job, status: str, kind: str = "",
          now: datetime | None = None) -> dict:
    """One line of the log."""
    now = now or datetime.now(timezone.utc)
    desc = re.sub(r"\s+", " ", job.category or "").strip()
    text = f"{job.title} {desc}"
    folded = fold(text)
    german = "required" if _GERMAN_REQUIRED.search(folded) else "plus" if _GERMAN_PLUS.search(folded) else ""
    where = (fold(f"{job.title} {job.location}"), fold(desc)[:600])
    remote = "remote" if any(says_remote(_REMOTE, x) for x in where) else "hybrid" if _HYBRID.search(folded) \
        else "home office possible" if any(home_office_open(x) for x in where) else ""
    salary = _SALARY.search(folded)
    return {
        "seen": now.strftime("%Y-%m-%dT%H:%MZ"), "watcher": watcher, "status": status,
        "company": company, "employer": job.employer or company, "source": source,
        "title": job.title, "kind": kind, "role": role(job.title), "level": level(job.title),
        "location": job.location, "country": country(job.location), "remote": remote,
        "posted": job.posted, "board_posted": job.board_posted, "updated": job.updated,
        "first_seen": job.first_seen, "indexed": job.indexed, "url": job.url,
        "tech": technologies(text), "german": german, "english": bool(_ENGLISH.search(folded)),
        "language": language(desc), "salary": salary.group(0) if salary else "",
        "desc": desc[:DESC_CHARS],
    }


class MarketLog:
    """Appends lines to this month's file. Nothing is written when `folder` is empty."""

    def __init__(self, folder: Path | None, watcher: str):
        self.folder = folder
        self.watcher = watcher
        self.lines: list[dict] = []

    def add(self, company: str, source: str, job: Job, status: str, kind: str = "") -> None:
        if self.folder:
            self.lines.append(entry("fulltime" if job.fulltime else self.watcher, company, source, job, status, kind))

    def flush(self, now: datetime | None = None) -> int:
        if not self.folder or not self.lines:
            return 0
        now = now or datetime.now(timezone.utc)
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{now:%Y-%m-%d}.jsonl.gz"
        if path.exists() and path.stat().st_size > MAX_DAY_BYTES:
            log.warning("Market log %s is over %d MB: %d lines not written", path.name, MAX_DAY_BYTES // 1_000_000,
                        len(self.lines))
            self.lines = []
            return 0
        data = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in self.lines)
        with gzip.open(path, "at", encoding="utf-8", compresslevel=9) as f:   # a new gzip member
            f.write(data)
        written, self.lines = len(self.lines), []
        return written


def prune(folder: Path, limit: int = MAX_TOTAL_BYTES) -> list[str]:
    """Delete the oldest day files while the folder is over `limit` bytes. Returns their names."""
    files = sorted(folder.glob("*.jsonl.gz"))
    removed = []
    while len(files) > 1 and sum(f.stat().st_size for f in files) > limit:
        oldest = files.pop(0)
        oldest.unlink()
        removed.append(oldest.name)
        log.warning("Market log over %d MB: deleted the oldest day, %s", limit // 1_000_000, oldest.name)
    return removed


def read(folder: Path, days: float | None = None, now: datetime | None = None) -> list[dict]:
    """All lines of the log (of the last `days` days)."""
    now = now or datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%MZ") if days else ""
    lines = []
    for path in sorted(folder.glob("*.jsonl.gz")):
        if since and path.name[:10] < since[:10]:
            continue
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for raw in f:
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                if line.get("seen", "") >= since:
                    lines.append(line)
    return lines


# Recruiters and temp agencies name themselves so; the employer behind the job stays unknown.
_RECRUITER = re.compile(r"\b(recruit\w*|staffing|headhunt\w*|zeitarbeit|personal(dienst|berat|vermittl|leasing|service|management)\w*"
                        r"|personal (consulting|service|management)|executive search|talent solutions)\b")


# "Tchibo GmbH Abteilung HRO/HRO-P" is "Tchibo GmbH": what follows the legal form is a department or plant.
_AFTER_LEGAL_FORM = re.compile(r"(?i)(?<=\w )((?:gmbh|ag|se)(?:\s*(?:&|und)\s*co\.?\s*(?:kgaa|kg|ohg))?)(?=[\s,]).*")


def _name_words(name: str) -> tuple[str, ...]:
    """A name's words without legal form: "Voith SE & Co. KG" is ("voith",)."""
    words = re.sub(r"[^a-z0-9]+", " ", fold(re.sub(r"\([^)]*\)", " ", name))).split()
    return tuple(w for w in words if name_key(w) and w not in ("the", "und", "and"))


def unwatched(lines: Iterable[dict], watched: dict[str, Iterable[str]]) -> tuple[list[tuple[str, int, str]], dict[str, str]]:
    """Employers the public job boards named that aren't among `watched` (each company's name, with the names its
    board has: "Mistral" is "mistral.ai" on Ashby): (name, matching jobs, a title), most jobs first. Also those taken as watched under a shorter or longer name, with that name, so that a
    wrong guess can be seen ("Knorr-Bremse Systeme für Schienenfahrzeuge" is "Knorr-Bremse")."""
    keys = {"".join(_name_words(x)) for name, boards in watched.items() for x in (name, *boards)}
    full = {_name_words(name): name for name in watched}
    starts = {words[:n]: name for words, name in full.items() for n in range(1, len(words))}
    jobs, names, guessed = {}, {}, {}
    for x in lines:
        employer = _AFTER_LEGAL_FORM.sub(r"\1", (x.get("employer") or "").strip())
        if x.get("source") not in MANY_EMPLOYERS or employer in ("", x.get("company")) \
                or x.get("status", "").startswith("not alerted") or _RECRUITER.search(fold(employer)):
            continue
        words = _name_words(employer)
        key = "".join(words)
        if not key or key in keys:
            continue
        near = next((full[words[:n]] for n in range(len(words) - 1, 0, -1) if words[:n] in full), "") or starts.get(words)
        if near:
            guessed[employer] = near
            continue
        names.setdefault(key, employer)
        # The same opening on two boards, or for both searches, is one job.
        jobs.setdefault(key, {})[same_job_key(x.get("title", ""))] = x.get("title", "")
    found = [(names[k], len(titles), next(iter(titles.values()))) for k, titles in jobs.items()]
    return sorted(found, key=lambda f: (-f[1], f[0].lower())), guessed


def _table(title: str, counts: Counter, total: int, top: int = 15) -> list[str]:
    if not counts:
        return []
    out = ["", f"### {title}", "", "| | Jobs | Share |", "|---|---:|---:|"]
    for name, n in counts.most_common(top):
        out.append(f"| {name or '(not stated)'} | {n} | {100 * n / max(total, 1):.0f}% |")
    return out


def summary(lines: Iterable[dict], days: float, heading: str = "Job market") -> str:
    """Markdown summary: what is asked for, by whom and where."""
    lines = list(lines)
    total = len(lines)
    out = [f"## {heading}: last {days:g} days", "",
           f"{total} new jobs matched the filters (all of them, also those held back: reposts, duplicates,"
           f" senior roles). Data: the `market/` folder of the `state` branch, one JSON line per job."]
    if not total:
        return "\n".join(out) + "\n"
    with_desc = [x for x in lines if x.get("desc")]
    out.append(f"{len(with_desc)} of them have a description; technology and language counts read title and description.")
    out += _table("Status", Counter(x.get("status", "") for x in lines), total)
    out += _table("Technologies named", Counter(t for x in lines for t in x.get("tech", [])), total, 40)
    out += _table("Role family", Counter(x.get("role", "") for x in lines), total)
    out += _table("Kind of job", Counter(x.get("kind", "") for x in lines), total)
    out += _table("Level (from the title)", Counter(x.get("level", "") for x in lines), total)
    out += _table("Country", Counter(x.get("country", "") for x in lines), total)
    out += _table("Place", Counter((x.get("location") or "").split(",")[0].split(";")[0].strip() for x in lines), total, 20)
    out += _table("Employers", Counter(x.get("employer", "") for x in lines), total, 25)
    out += _table("Remote work", Counter(x.get("remote", "") for x in lines), total)
    if with_desc:
        out += _table("German asked for (jobs with a description)", Counter(x.get("german", "") or "not mentioned" for x in with_desc), len(with_desc))
        out += _table("Language of the description", Counter(x.get("language", "") for x in with_desc), len(with_desc))
    per_day = Counter(x.get("seen", "")[:10] for x in lines)
    out += ["", "### Per day", "", "| Day | Jobs |", "|---|---:|"] + [f"| {d} | {n} |" for d, n in sorted(per_day.items())[-14:]]
    return "\n".join(out) + "\n"
