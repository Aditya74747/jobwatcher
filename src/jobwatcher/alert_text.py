"""What one job alert says: built to be read in two seconds on a lock screen, by someone applying
to many jobs in a row.

    Title:   🎓 Thesis · Bosch
    Message: Masterarbeit: KI-gestützte Bildverarbeitung
             🤖 AI · 💻 Software
             📍 Renningen, Germany · 🕒 posted 2 h ago (under 6 hours)
             🗓 Start: Summer 2027
             ⚠️ Pflichtpraktikum: usually only if your degree requires an internship

The order is what decides whether to apply now: kind of job and company first, then the exact
title, the field, place and freshness, then anything that could rule the job out.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from .config import field_title, fold, home_office_open, says_remote
from .models import Job

# (emoji, label, words), checked in order; a title can name two kinds ("Praktikum / Werkstudent").
KINDS = [
    ("🎓", "Thesis", r"thesis|abschlussarbeit|masterarbeit|bachelorarbeit|diplomarbeit|master ?arbeit"
                    r"|tfm|tfg|memoire|tesi|praca dyplomowa|examensarbeit|abschlussthesis"),
    ("🔬", "HiWi", r"hiwi|hilfskraft|tutor|research assistant|studentische assistenz|student research"),
    ("🧪", "Internship", r"praktik\w*|pflichtpraktik\w*|intern|interns|internship\w*|stage|stagiaire|tirocin\w*"
                        r"|practicas|practica|praktykant\w*|staz\w*|stazysta|stagair\w*|praktikant\w*|placement"),
    ("💼", "Werkstudent", r"werkstudent\w*|working student|studentische\w* (mitarbeit\w*|aushilfe)"
                         r"|student (job|worker|employee|assistant)|studentenjob|minijob|student\w* mitarbeiter\w*"),
]
FULLTIME_KINDS = [
    ("🌱", "Full-time junior", r"junior|jr|entry[- ]level|einsteiger\w*|berufseinsteiger\w*|absolvent\w*|graduate\w*"
                               r"|trainee\w*|young professional\w*|debutant\w*|jeune diplome\w*"),
]
FIELDS = [
    ("🤖", "AI", r"ai|ki|ia|artificial intelligence|kunstliche intelligenz|machine learning|ml|deep learning|llm\w*"
                r"|genai|generative|computer vision|nlp|neural|data science|data scientist"),
    ("📊", "Data", r"data|daten\w*|analytics|analyst\w*|analys\w*|business intelligence|bi|statisti\w*|reporting"
                  r"|power bi|sql|tableau|dashboard\w*"),
    ("💻", "Software", r"software\w*|develop\w*|entwickl\w*|programm\w*|backend|frontend|full ?stack|devops"
                      r"|cloud|web|app|apps|it|informatik|coding|python|java"),
]
_REMOTE = re.compile(r"(?<!\w)(remote|hybrid|home[- ]?office|mobiles arbeiten|teletravail|telelavoro)(?!\w)")
_MANDATORY = re.compile(r"pflichtpraktik\w*|mandatory internship|curricular|stage obligatoire")
_START = re.compile(
    r"(?:summer|winter|spring|fall|autumn|sommer|fruhjahr|herbst|ws|ss)\s*(?:semester\s*)?(?:20)?\d\d(?:/\d\d)?(?!\d)"
    r"|(?:ab|from|start(?:ing)?(?: in)?|starting|beginn)\s+(?:\w+\s+)?20\d\d"
    r"|(?:jan|feb|mar|marz|apr|may|mai|jun|jul|aug|sep|oct|okt|nov|dec|dez)\w*\.?\s+20\d\d"
    r"|(?:q[1-4])\s*20\d\d")
_DURATION = re.compile(r"(?<!\w)(\d{1,2})\s*(?:-\s*\d{1,2}\s*)?(monate?n?|months?|mois|mesi|meses|miesi\w*)(?!\w)")


# University job portals: the poster is a department, so the heading names the university instead.
UNIVERSITIES = {"tu-berlin": "TU Berlin", "fu-berlin": "FU Berlin", "htw-berlin": "HTW Berlin",
                "bht-berlin": "BHT Berlin", "berlin-university-alliance": "Berlin University Alliance",
                "europa-uni": "Viadrina Frankfurt (Oder)", "uni-hannover": "Leibniz Uni Hannover",
                "tu-braunschweig": "TU Braunschweig", "ostfalia": "Ostfalia", "hawk": "HAWK",
                "hwr-berlin": "HWR Berlin", "udk-berlin": "UdK Berlin", "th-brandenburg": "TH Brandenburg",
                "htwk-leipzig": "HTWK Leipzig", "eah-jena": "EAH Jena"}
_DEPARTMENT = re.compile(r"^(fakult\w*|faculty|institut\w*|lehrstuhl|fachgebiet|fg |chair|zentrum|zentrale|"
                         r"abteilung|department|universit\w*|hochschul\w*|zuv\b|stabsstelle|referat|dezernat)", re.I)


def _university(url: str) -> str:
    host = re.sub(r"^https?://([^/]+).*", r"\1", url)
    return next((name for key, name in UNIVERSITIES.items() if key in host), "")


def _unit(department: str) -> str:
    """The most specific part of "Fakultät IV - …, Institut für … – FG Datenbanksysteme": the chair."""
    parts = [p.strip() for p in re.split(r"\s[–-]\s|,\s", department) if p.strip()]
    specific = [p for p in parts if not re.match(r"(fakult|faculty)", p, re.I)]
    return (specific or parts or [department])[-1][:80]


def _find(table: list[tuple[str, str, str]], text: str) -> list[tuple[str, str]]:
    return [(emoji, label) for emoji, label, words in table if re.search(rf"(?<!\w)({words})(?!\w)", text)]


def _when(posted: str, now: datetime, detail: bool) -> str:
    """Use hour ranges only for timestamps with a known time and time zone."""
    if not posted:
        return ""
    try:
        when = datetime.fromisoformat(posted.replace("Z", "+00:00").replace(" UTC", "+00:00"))
    except ValueError:
        try:
            when = parsedate_to_datetime(posted)
        except (TypeError, ValueError, OverflowError):
            return ""
    if when.tzinfo is None or when.time() == datetime.min.time() or re.search(r"\s2:0[0-2]:00 GMT$", posted):
        days = (now.date() - when.date()).days
        return "" if days < 0 else "today (time unknown)" if days == 0 else \
            "yesterday (time unknown)" if days == 1 else f"{days} days ago"
    seconds = (now - when).total_seconds()
    if seconds < 0:
        return ""
    if seconds >= 86400:
        days = int(seconds // 86400)
        return "24+ hours ago" if days == 1 else f"{days} days ago"
    bucket = "under 1 hour" if seconds < 3600 else "under 6 hours" if seconds < 21600 else "under 24 hours"
    if not detail:
        return f"{bucket} ago"
    elapsed = "just now" if seconds < 60 else f"{int(seconds // 60)} min ago" if seconds < 3600 else f"{int(seconds // 3600)} h ago"
    return f"{elapsed} ({bucket})"


def freshness(job: Job, now: datetime | None = None, *, detail: bool = False) -> str:
    """Never use an edit or the index's batch timestamp to infer a publication time."""
    now = now or datetime.now(timezone.utc)
    if job.earlier_listing:
        return f"also listed {job.earlier_listing}"
    for label, stamp in (("posted", job.posted), ("listed", job.board_posted), ("first seen", job.first_seen)):
        if age := _when(stamp, now, detail):
            return f"{label} {age}"
    if job.observed_by:
        return f"already listed by {job.observed_by[:10]} (posting date unknown)"
    return "age unknown"


def kind_of(job: Job) -> str:
    """"Internship", "Thesis / Werkstudent", "Full-time junior"...: for the market log."""
    found = _find(FULLTIME_KINDS if job.fulltime else KINDS, fold(job.title))
    return " / ".join(label for _, label in found[:2]) or ("Full-time" if job.fulltime else "")


def is_junior(title: str) -> bool:
    return bool(_find(FULLTIME_KINDS, fold(title)))


def short_places(location: str, most: int = 5) -> str:
    places = location.split("; ")
    return "; ".join(places[:most]) + (f" (+{len(places) - most} more)" if len(places) > most else "")


def describe(company: str, job: Job, openings: int = 1, now: datetime | None = None) -> tuple[str, str]:
    """(title, message) of the alert for one job."""
    now = now or datetime.now(timezone.utc)
    text = fold(job.title)
    kinds = _find(FULLTIME_KINDS if job.fulltime else KINDS, text)
    if len(kinds) > 1 and kinds[0][1] == "Thesis":
        kinds = kinds[:1]                      # "Praktikum mit Abschlussarbeit" is a thesis
    university = _university(job.url)
    department = job.employer if university and _DEPARTMENT.match(job.employer or "") else ""
    if job.fulltime:
        kinds = kinds or [("🏛" if department else "💼", "Full-time")]
    elif department and (not kinds or kinds[0][1] == "Werkstudent"):
        kinds = [("🔬", "HiWi")]               # a student job at a university department
    emoji = kinds[0][0] if kinds else "📌"
    kind = " / ".join(label for _, label in kinds[:2]) or "Student job"
    employer = university if department else (job.employer or company)
    title = f"{emoji} {kind} · {employer}"

    # "Copy of" is left by some job systems when a job is posted again; it says nothing to you.
    lines = [re.sub(r"^\s*(copy of|kopie von)\s+", "", job.title, flags=re.I)]
    if department:
        lines.append(f"🏛 {_unit(department)}")
    fields = _find(FIELDS, field_title(text) + " " + fold(job.category))
    if fields:
        lines.append(" · ".join(f"{e} {label}" for e, label in fields))
    elif job.degree:
        lines.append(f"🧩 Other field, open to: {job.degree if len(job.degree) <= 170 else '…' + job.degree[-170:].partition(' ')[2]}")
    where = []
    if job.location:
        where.append(f"📍 {short_places(job.location)}")
    spots = (text, fold(job.location))
    if any(says_remote(_REMOTE, x) for x in spots):
        where.append("🏠 remote/hybrid")
    elif any(home_office_open(x) for x in spots):
        where.append("🏠 home office possible, ask how many days")
    where.append(f"🕒 {freshness(job, now, detail=True)}")
    lines.append(" · ".join(where))
    timing = []
    # Show the words as the title writes them, unless folding changed its length (e.g. "ß").
    shown = job.title if len(job.title) == len(text) else text
    start = _START.search(text)
    if start:
        timing.append(f"🗓 Start: {shown[start.start():start.end()].strip()}")
    duration = _DURATION.search(text)
    if duration:
        timing.append(f"⏳ {shown[duration.start():duration.end()].strip()}")
    if timing:
        lines.append(" · ".join(timing))
    if openings > 1:
        lines.append(f"👥 {openings} openings like this")
    if _MANDATORY.search(text):
        lines.append("⚠️ Mandatory internship: usually only if your degree requires one")
    if job.note:
        lines.append(job.note)
    if job.employer and not department:
        lines.append(f"via {company}")
    return title, "\n".join(lines)
