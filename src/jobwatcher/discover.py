"""Find which hiring platform each company uses, by trying likely board names.

Given company names, try each on the platforms that have public job APIs and keep
the boards that exist and list at least one job in Europe (per the location filter). Platforms are tried in
parallel; requests to any one platform still respect the per-site gap.
"""

from __future__ import annotations

import html
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import quote

from .config import _FOLD, Company, Filters, fold
from .http import FetchError, get_json, get_text
from .models import Job
from .sources import _HTML, fetch_jobs
from .store import name_key

# Platform -> config setting. Order matters: the first hit per company wins.
PLATFORMS = {
    "greenhouse": "board",
    "ashby": "board",
    "lever": "site",
    "personio": "account",
    "smartrecruiters": "company",
    "recruitee": "account",
    "join": "company",
    "teamtailor": "url",      # read as an RSS feed: https://NAME.teamtailor.com/jobs.rss
}
# Workable is left out: it rate-limits quickly (a day-long pause after a few hundred guesses).
# Companies on Workable can still be added one by one with `jobwatcher add`.

# "GmbH & Co. KG" goes as a whole, before & becomes "and"; otherwise "Boge GmbH & Co. KG" gives "boge-and".
_LEGAL_PAIR = r"\b(gmbh|ag|se|ug|mbh)?\s*(&|\+|und|u\.)\s*co\b\.?(\s*(kgaa|kg|ohg)\b)?|\(haftungsbeschr\w*\)|\be\.\s?[vg]\."
_LEGAL = r"\b(gmbh|ggmbh|mbh|ag|se|ug|ohg|kgaa|kg|co(?!-)|inc|ltd|group|gruppe|holding|deutschland|germany)\b"


@dataclass
class Hit:
    name: str
    platform: str
    slug: str
    jobs: int
    in_germany: int
    students: int
    doubt: str = ""    # why the board may belong to another company; add-many skips such a line

    def line(self) -> str:
        if self.doubt:
            return f"# {self.doubt}: {self.name} | {self.slug} | {self.platform}"
        if self.platform == "teamtailor":
            return f"{self.name} | {_teamtailor_feed(self.slug)} | rss"
        return f"{self.name} | {self.slug} | {self.platform}"


# A guessed board can belong to another company with the same short name (AGENTS.md: Allegro, Revolut...).
# These platforms name a board's owner.
OWNER_NAMED = ("greenhouse", "ashby", "lever")


def board_owner(platform: str, slug: str, region: str = "") -> str:
    """The company a board says it belongs to: Greenhouse's board name, or the title of the public page
    ("DeepL Jobs"). "" if it names none. One request."""
    if platform == "greenhouse":
        data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{quote(slug)}")
        return str(data.get("name") or "").strip() if isinstance(data, dict) else ""
    host = "jobs.ashbyhq.com" if platform == "ashby" else "jobs.eu.lever.co" if region == "eu" else "jobs.lever.co"
    title = re.search(r"<title[^>]*>(.*?)</title>", get_text(f"https://{host}/{quote(slug)}", headers=_HTML), re.S)
    return re.sub(r"\s+(jobs|careers)$", "", html.unescape(title[1]).strip(), flags=re.I) if title else ""


def same_owner(owner: str, employer: str) -> bool:
    """True if two names are one company: equal without legal form ("GmbH & Co. KG"), a leading "the", accents
    and a web ending. Part of a name isn't enough: Mercury is not Mercury Systems."""
    def keys(name: str) -> set[str]:
        name = re.sub(r"\s*[\[(][^\])]*[\])]\s*$", "", name)            # "Acme (Germany)"
        name = re.sub(r"(?i)^the\s+|(?<=\w)\.(com|io|ai|de|eu|org|net|co)\b", "", re.sub(_LEGAL_PAIR, " ", name, flags=re.I))
        name = re.sub(r"(?i)\b(and|und|et)\b", " ", name)                  # "Rohde & Schwarz"
        plain = name.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"}))
        return {name_key(x) or re.sub(r"\W", "", fold(x)) for x in (name, plain)} - {""}
    return bool(keys(owner) & keys(employer))


def owner_doubt(platform: str, slug: str, employer: str, region: str = "") -> str:
    """"" if the board's owner is this employer, else what is wrong."""
    try:
        owner = board_owner(platform, slug, region)
    except FetchError as e:
        return f"owner not checked ({str(e).split(' from ')[0]})"
    return "" if same_owner(owner, employer) else f'board of "{owner}"' if owner else "the board names no owner"


def _teamtailor_feed(slug: str) -> str:
    return f"https://{slug}.teamtailor.com/jobs.rss"


def slugs(name: str, platform: str) -> list[str]:
    """Likely board names for a company on a platform; "Müller" is tried as "muller" and "mueller"."""
    name = unicodedata.normalize("NFC", name)
    if re.search("[äöüÄÖÜ]", name):
        short = name.translate(str.maketrans("äöüÄÖÜ", "aouAOU"))
        long = name.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"}))
        return list(dict.fromkeys(slugs(short, platform) + slugs(long, platform)))
    # Letters such as "Ø" and "Ł" have no base letter in Unicode and used to vanish ("rsted").
    plain = unicodedata.normalize("NFKD", re.sub(_LEGAL_PAIR, " ", name, flags=re.I).replace("ß", "ss").replace("&", " and ").translate(_FOLD))
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    words = re.sub(_LEGAL, " ", plain, flags=re.I).split()
    words = [re.sub(r"[^A-Za-z0-9]", "", w) for w in words]
    words = [w for w in words if w]
    if not words:
        return []
    joined = "".join(words).lower()
    hyphen = "-".join(words).lower()
    if platform == "smartrecruiters":
        camel = "".join(w[:1].upper() + w[1:] for w in words)
        out = [camel, camel + "GmbH", camel + "AG"]
    elif platform == "join":
        out = [hyphen, joined]
    elif platform == "personio":
        out = [joined, hyphen, f"{hyphen}-gmbh"]
    else:
        out = [joined, hyphen]
    return list(dict.fromkeys(out))


# Only "not found" means that a company has no board there. After one of these we don't know.
_NOT_ASKED = re.compile(r"HTTP (401|403|429|5\d\d)|timed out|asked for a pause", re.I)


class NotAsked(Exception):
    """The platform gave no answer to a guess (refused, busy, timed out)."""


def _try(name: str, platform: str, slug: str, filters: Filters, germany: Filters) -> Hit | None:
    if platform == "teamtailor":
        kind, options = "rss", {"url": _teamtailor_feed(slug)}
    else:
        kind, options = platform, {PLATFORMS[platform]: slug}
    try:
        jobs: list[Job] = fetch_jobs(Company(name, kind, options, filters))
    except Exception as e:  # noqa: BLE001 - most guesses simply do not exist
        if _NOT_ASKED.search(str(e)):
            raise NotAsked(str(e)) from e
        return None
    if not jobs:
        return None
    with_location = [j for j in jobs if j.location]
    in_germany = sum(1 for j in with_location if germany.matches(j))
    if with_location and not in_germany:
        return None
    return Hit(name, platform, slug, len(jobs), in_germany or len(jobs),
               sum(1 for j in jobs if filters.matches(j)),
               owner_doubt(platform, slug, name) if platform in OWNER_NAMED else "")


def discover(names: list[str], filters: Filters, progress=print, on_hit=None,
             platforms: list[str] | None = None) -> list[Hit]:
    germany = Filters(locations=filters.locations, outside=filters.outside)
    found: dict[str, Hit] = {}
    doubtful: list[Hit] = []

    def run_platform(platform: str) -> list[Hit]:
        hits, unknown = [], []
        for name in names:
            for slug in slugs(name, platform):
                try:
                    hit = _try(name, platform, slug, filters, germany)
                except NotAsked as e:
                    unknown.append(name)
                    if re.search("429|asked for a pause", str(e)):   # the platform had enough: no more guesses today
                        progress(f"  {platform} refused; not checked there: {', '.join(names[names.index(name):])}")
                        return hits
                    continue
                if hit and hit.doubt:   # look on: the right board may have another short name
                    progress(f"  not {name}? {platform} '{slug}': {hit.doubt}")
                    doubtful.append(hit)
                    continue
                if hit:
                    if on_hit:
                        on_hit(hit)
                    progress(f"  found {name}: {platform} '{slug}', {hit.jobs} jobs, "
                             f"{hit.in_germany} in Europe, {hit.students} student jobs now")
                    hits.append(hit)
                    break
        if unknown:
            progress(f"  {platform} gave no answer for: {', '.join(dict.fromkeys(unknown))}")
        return hits

    # One worker per platform: platforms run side by side, each one's requests stay spaced.
    chosen = [p for p in PLATFORMS if not platforms or p in platforms]
    with ThreadPoolExecutor(max_workers=len(chosen)) as pool:
        results = dict(zip(chosen, pool.map(run_platform, chosen), strict=True))
    for platform in chosen:           # keep the first platform per company, in PLATFORMS order
        for hit in results[platform]:
            found.setdefault(hit.name.lower(), hit)
    # Boards of another owner are listed too, commented out, for a person to look at.
    return list(found.values()) + [h for h in doubtful if h.name.lower() not in found]
