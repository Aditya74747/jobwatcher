"""Work out which hiring platform a careers page uses."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlparse

from .http import get_text


@dataclass(frozen=True)
class Detected:
    type: str
    key: str     # the config setting name, e.g. "board"
    value: str   # its value, e.g. "stripe"
    extra: tuple[tuple[str, str], ...] = ()  # more settings, e.g. (("region", "eu"),)

    def options(self) -> dict[str, str]:
        return {self.key: self.value, **dict(self.extra)}


# Path words that are never a company's board name.
_RESERVED = {"www", "app", "embed", "js", "api", "v1", "v0", "v3", "jobs", "job_board", "posting-api", "static", "assets", "careers", "oauth"}

# Servers of the platforms themselves, not a customer's career site.
_PLATFORM_HOSTS = {"www", "app", "api", "certificate", "matomo", "static", "static-app", "cdn", "assets", "help",
                   "support", "career", "scripts", "images", "tracking", "docs", "status", "media", "login"}

_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("oracle", "url", re.compile(r"(https://[a-z0-9.-]+\.oraclecloud(?:[1-9]\d?)?\.com/hcmUI/CandidateExperience/"
                                r"[a-zA-Z-]+/sites/CX(?:_\d+)?)(?![\w-])")),
    ("greenhouse", "board", re.compile(r"greenhouse\.io/embed/job_board(?:/js)?\?(?:[^\"'\s<>]*&(?:amp;)?)?for=([A-Za-z0-9_-]+)")),
    ("greenhouse", "board", re.compile(r"boards-api\.greenhouse\.io/v1/boards/([A-Za-z0-9_-]+)")),
    ("greenhouse", "board", re.compile(r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/([A-Za-z0-9_-]+)")),
    ("lever", "site", re.compile(r"jobs\.(eu\.)?lever\.co/([A-Za-z0-9_.-]+)")),
    ("lever", "site", re.compile(r"api\.(eu\.)?lever\.co/v0/postings/([A-Za-z0-9_.-]+)")),
    ("ashby", "board", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)")),
    ("ashby", "board", re.compile(r"posting-api/job-board/([A-Za-z0-9_.%-]+)")),
    ("workable", "account", re.compile(r"apply\.workable\.com/([A-Za-z0-9_-]+)")),
    ("smartrecruiters", "company", re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9_-]+)")),
    ("personio", "account", re.compile(r"([a-z0-9][a-z0-9-]*)\.jobs\.personio\.(de|com)")),
    ("breezy", "url", re.compile(r"https://([a-z0-9][a-z0-9-]*\.breezy\.hr)(?=[/?#\"'\s<>]|$)")),
    ("recruitee", "account", re.compile(r"([a-z0-9][a-z0-9-]*)\.recruitee\.com")),
    ("join", "company", re.compile(r"join\.com/companies/([a-z0-9][a-z0-9-]*)")),
    ("softgarden", "url", re.compile(r"(?:https?://)?([a-z0-9][a-z0-9-]*\.(?:softgarden\.io|career\.softgarden\.de))")),
    ("dvinci", "url", re.compile(r"(?:https?://)?([a-z0-9][a-z0-9-]*\.dvinci-(?:hr|easy)\.com)")),
    ("onlyfy", "url", re.compile(r"(?:https?://)?([a-z0-9][a-z0-9-]*\.onlyfy\.jobs)")),
    ("rss", "url", re.compile(r"(?:https?://)?([a-z0-9][a-z0-9-]*\.teamtailor\.com)")),
    ("hibob", "url", re.compile(r"(?:https?://)?([a-z0-9][a-z0-9-]*\.careers\.hibob\.com)")),
    ("concludis", "url", re.compile(r"(?:https?://)?([a-z0-9][a-z0-9-]*\.concludis\.de)")),
    ("umantis", "url", re.compile(r"(?:https?://)?(recruitingapp-\d+(?:\.[a-z]{2})?\.umantis\.com)")),
    ("cornerstone", "url", re.compile(r"(https://[a-z0-9-]+\.csod\.com/ux/ats/careersite/\d+)\b")),
    ("deel", "url", re.compile(r"jobs\.deel\.com/(?:job-boards/)?([a-z0-9][a-z0-9-]*)")),
    ("workday", "url", re.compile(r"https?://[A-Za-z0-9-]+\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?[A-Za-z0-9_-]+")),
]


# A job page of BITE stands at the employer's own address; nothing else has this form.
_BITE = re.compile(r"(https://[a-z0-9.-]+)/jobposting/[0-9a-f]{40}\b")


def _scan(text: str) -> list[Detected]:
    found: list[Detected] = []
    for kind, key, pattern in _PATTERNS:
        for m in pattern.finditer(text):
            extra: tuple[tuple[str, str], ...] = ()
            if kind == "workday":
                value = m.group(0)
            elif kind == "lever":
                value = m.group(2)
                extra = (("region", "eu"),) if m.group(1) else ()
            elif kind == "personio":
                value = m.group(1)
                extra = (("domain", "jobs.personio.com"),) if m.group(2) == "com" else ()
            else:
                value = m.group(1)
            value = unquote(value).rstrip(".")
            if kind == "oracle":
                value += "/jobs"
            elif kind == "deel":
                if value in ("job-boards", "_next", "api"):
                    continue
                value = f"https://jobs.deel.com/{value}"
            elif kind in ("breezy", "softgarden", "dvinci", "onlyfy", "rss", "hibob", "concludis", "umantis"):   # the setting is the site's address
                if value.split(".")[0] in _PLATFORM_HOSTS:
                    continue
                value = f"https://{value}" + ("/jobs.rss" if kind == "rss" else "")
            if kind != "workday" and value.lower() in _RESERVED:
                continue
            found.append(Detected(kind, key, value, extra))
    return found


def from_url(url: str) -> Detected | None:
    """Detect from the URL alone, without fetching anything."""
    query = parse_qs(urlparse(url).query)
    if "greenhouse.io" in url and "for" in query:
        return Detected("greenhouse", "board", query["for"][0])
    if m := _BITE.match(url):
        return Detected("bite", "url", m[1])
    hits = _scan(url)
    return hits[0] if hits else None


def detect(url: str) -> Detected | None:
    """Detect from the URL, or failing that, from links and scripts in the page."""
    direct = from_url(url)
    if direct:
        return direct
    page = get_text(url)
    hits = _scan(page)
    if not hits:
        return _detect_platform_page(url, page)
    # The platform mentioned most often on the page is the likeliest one.
    return Counter(hits).most_common(1)[0][0]


_Q = r"(?:&#34;|&quot;|\")"


def _detect_platform_page(url: str, page: str) -> Detected | None:
    """Career sites that are themselves an Eightfold or Phenom site."""
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    # Branded Oracle URLs can use a name instead of the site number required by the API.
    board = re.match(r"/hcmUI/CandidateExperience/[a-zA-Z-]+/sites/[\w-]+", parsed.path)
    site = re.search(r'data-sitenumber="(CX(?:_\d+)?)"', page)
    if board and site and re.search(r"\.oraclecloud(?:[1-9]\d?)?\.com$", parsed.hostname or ""):
        return Detected("oracle", "url", origin + board.group() + "/jobs", (("site_number", site[1]),))
    if re.search(r"pcw-(?:font)?cdn\.softgarden\.de", page):   # a career site built with softgarden
        return Detected("softgarden", "url", origin)
    if "rmkcdn.successfactors.com" in page or re.search(r"\bj2w\.\w", page):   # SAP SuccessFactors
        return Detected("successfactors", "url", origin)
    if m := _BITE.search(page):
        return Detected("bite", "url", m[1])
    if "jibecdn.com" in page:   # an iCIMS Jibe career site; its job list is /<client>/jobs
        m = re.search(r'href="(?:https?://[^/"]+)?/([a-z0-9-]+)/jobs"', page)
        path = parsed.path.rstrip("/")
        if not path.endswith("/jobs"):
            path = f"/{m.group(1)}/jobs" if m else "/jobs"
        return Detected("jibe", "url", origin + path)
    if "pcsx-data" in page:
        m = re.search(_Q + r"domain" + _Q + r"\s*:\s*" + _Q + r"([a-z0-9.\-]+)", page)
        if m:
            return Detected("eightfold", "url", origin, (("domain", m.group(1)), ("location", "Germany")))
    if "eagerLoadRefineSearch" in page or "phenompeople" in page or "phApp." in page:
        # Phenom sites live under a locale path such as /global/en or /de/de.
        host = re.escape(parsed.netloc)
        prefixes = re.findall(rf"(?:https?://{host})?/([a-z]{{2,6}}/[a-z]{{2}})/(?:job|c|search-results|home)\b", page)
        if prefixes:
            return Detected("phenom", "url", f"{origin}/{Counter(prefixes).most_common(1)[0][0]}")
    return None


def suggest_name(url: str, detected: Detected | None) -> str:
    if detected and detected.type == "breezy":
        base = urlparse(detected.value).hostname.split(".")[0]
    elif detected and detected.type != "workday":
        base = detected.value
    else:
        host = urlparse(url).netloc.lower()
        parts = [p for p in host.split(".") if p not in ("www", "careers", "jobs", "com", "co", "in", "io", "org", "net")]
        base = parts[0] if parts else host
        if detected and detected.type == "workday":
            base = host.split(".")[0]
    return re.sub(r"[-_]+", " ", base).strip().title() or "Company"
