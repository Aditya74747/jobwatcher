"""Find which hiring platform each company uses, by trying likely board names.

Given company names, try each on the platforms that have public job APIs and keep
the boards that exist and list at least one job in Europe (per the location filter). Platforms are tried in
parallel; requests to any one platform still respect the per-site gap.
"""

from __future__ import annotations

import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .config import _FOLD, Company, Filters
from .models import Job
from .sources import fetch_jobs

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

    def line(self) -> str:
        if self.platform == "teamtailor":
            return f"{self.name} | {_teamtailor_feed(self.slug)} | rss"
        return f"{self.name} | {self.slug} | {self.platform}"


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


def _try(name: str, platform: str, slug: str, filters: Filters, germany: Filters) -> Hit | None:
    if platform == "teamtailor":
        kind, options = "rss", {"url": _teamtailor_feed(slug)}
    else:
        kind, options = platform, {PLATFORMS[platform]: slug}
    try:
        jobs: list[Job] = fetch_jobs(Company(name, kind, options, filters))
    except Exception:  # noqa: BLE001 - most guesses simply do not exist
        return None
    if not jobs:
        return None
    with_location = [j for j in jobs if j.location]
    in_germany = sum(1 for j in with_location if germany.matches(j))
    if with_location and not in_germany:
        return None
    return Hit(name, platform, slug, len(jobs), in_germany or len(jobs),
               sum(1 for j in jobs if filters.matches(j)))


def discover(names: list[str], filters: Filters, progress=print, on_hit=None,
             platforms: list[str] | None = None) -> list[Hit]:
    germany = Filters(locations=filters.locations, outside=filters.outside)
    found: dict[str, Hit] = {}

    def run_platform(platform: str) -> list[Hit]:
        hits = []
        for name in names:
            for slug in slugs(name, platform):
                hit = _try(name, platform, slug, filters, germany)
                if hit:
                    if on_hit:
                        on_hit(hit)
                    progress(f"  found {name}: {platform} '{slug}', {hit.jobs} jobs, "
                             f"{hit.in_germany} in Europe, {hit.students} student jobs now")
                    hits.append(hit)
                    break
        return hits

    # One worker per platform: platforms run side by side, each one's requests stay spaced.
    chosen = [p for p in PLATFORMS if not platforms or p in platforms]
    with ThreadPoolExecutor(max_workers=len(chosen)) as pool:
        results = dict(zip(chosen, pool.map(run_platform, chosen), strict=True))
    for platform in chosen:           # keep the first platform per company, in PLATFORMS order
        for hit in results[platform]:
            found.setdefault(hit.name.lower(), hit)
    return list(found.values())
