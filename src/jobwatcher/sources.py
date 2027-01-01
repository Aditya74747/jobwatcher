"""Read the current job list for a company, one reader per hiring platform.

Most career pages are hosted by an applicant-tracking system (ATS) that also
publishes the same jobs as JSON. Reading that JSON is faster and far more
reliable than scraping the page, and shows a posting as soon as it goes live.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import threading
import zlib
from collections.abc import Collection, Iterable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlencode, urljoin, urlparse
from xml.etree import ElementTree

from . import indexes
from .breezy import breezy
from .config import US_STATES, Company, ConfigError, fold
from .degree import plain
from .degree import quote as degree_quote
from .http import FetchError, final_url, get_json, get_text, post_json, request
from .models import Job
from .public_jobs import public_jobs

MAX_PAGES = 50  # safety cap on pagination


class JobList(list):
    """The jobs of one check, and what the reader noticed about the list. `gaps`: why it is not complete.
    `newest`: (what, job ids) of lists that show only their newest jobs though the site has more: if all of
    them are new to us, there may be new ones below them too. `left_out`: entries without id, title or link."""

    def __init__(self, jobs: Iterable[Job] = ()) -> None:
        super().__init__(jobs)
        self.gaps: list[str] = []
        self.newest: list[tuple[str, set[str]]] = []
        self.left_out = 0
        self.snapshot = ""
        self.coverage = ""
        self.unchanged = False
        self.history: list[Job] = []  # older index rows for comparison only


_noted = threading.local()   # the JobList of the check that runs in this thread


def _note() -> JobList:
    """Where a reader notes what it noticed (nowhere, when it is called outside fetch_jobs)."""
    found = getattr(_noted, "list", None)
    return JobList() if found is None else found


def _gap(reason: str) -> None:
    _note().gaps.append(reason)


def _newest(ids: Collection[str], what: str = "") -> None:
    _note().newest.append((what, set(ids)))


def _left_out() -> None:
    _note().left_out += 1


def fetch_jobs(company: Company, *, previous_snapshot: str = "") -> JobList:
    reader = READERS[company.type]
    found = _noted.list = JobList()
    try:
        jobs = reader(company, previous_snapshot) if previous_snapshot else reader(company)
    finally:
        _noted.list = None
    # De-duplicate by id, keeping the first.
    unique: dict[str, Job] = {}
    for job in jobs:
        if "&" in job.title and ";" in job.title:   # "Reporting &amp; Data" (859 saved titles, 2026-12-25)
            job = replace(job, title=html_lib.unescape(job.title))
        if not job.location and company.options.get("default_place"):   # an employer in one country whose list names no places
            job = replace(job, location=str(company.options["default_place"]))
        unique.setdefault(job.id, job)
    found.extend(unique.values())
    if found.left_out * 10 > len(found) + found.left_out:
        found.gaps.append(f"{found.left_out} entries without id, title or link left out")
    return found


# Readers give every place of a job: the filter must see a German one that comes fourth (2026-12-24).
# The alert shortens the list (alert_text.short_places).
def _join(*parts: object) -> str:
    return ", ".join(str(p).strip() for p in parts if p and str(p).strip())


# --- Greenhouse -----------------------------------------------------------

def _rows(data: object, key: str, source: str) -> list[dict]:
    """The job list of an answer. A missing or wrong-typed list means the format changed, which must
    not look like a board without jobs; an empty list is a board without jobs."""
    rows = data.get(key) if isinstance(data, dict) else None
    if not isinstance(rows, list):
        found = ", ".join(list(data)[:6]) if isinstance(data, dict) else type(data).__name__
        raise FetchError(f"{source} answered without its list {key!r} (found: {found})")
    return rows


def _lists_nothing(page: str, key: str) -> bool:
    """True if a page has the list `key` and it is empty: the site itself says there are no jobs. A page
    without the list (an error in HTTP 200, a login page, another format) says nothing."""
    return bool(re.search(rf'\\?"{re.escape(key)}\\?"\s*:\s*\[\s*\]', page))


def greenhouse(c: Company) -> list[Job]:
    board = c.require("board")
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{quote(board)}/jobs")
    return [
        Job(
            id=str(j["id"]),
            title=(j.get("title") or "").strip(),
            url=j.get("absolute_url") or "",
            location=((j.get("location") or {}).get("name") or "").strip(),
            posted=j.get("first_published") or "",
            updated=j.get("updated_at") or "",
        )
        for j in _rows(data, "jobs", "Greenhouse")
    ]


# --- Lever ----------------------------------------------------------------

def lever(c: Company) -> list[Job]:
    site = c.require("site")
    host = "api.eu.lever.co" if str(c.options.get("region", "")).lower() == "eu" else "api.lever.co"
    data = get_json(f"https://{host}/v0/postings/{quote(site)}?mode=json")
    if not isinstance(data, list):
        raise FetchError(f"Lever answered without a job list for {site}")
    jobs = []
    for j in data:
        cats = j.get("categories") or {}
        created = j.get("createdAt")
        posted = (
            datetime.fromtimestamp(created / 1000, tz=timezone.utc).isoformat()
            if isinstance(created, (int, float)) else ""
        )
        jobs.append(Job(
            id=str(j["id"]),
            title=(j.get("text") or "").strip(),
            url=j.get("hostedUrl") or "",
            location=_join("; ".join(cats.get("allLocations") or []) or cats.get("location"),
                           "Remote" if j.get("workplaceType") == "remote" else ""),
            posted=posted,
            ad=" ".join([str(j.get("description") or ""), *(str((x or {}).get("content") or "") for x in j.get("lists") or [])]),
        ))
    return jobs


# --- Ashby ----------------------------------------------------------------

def ashby(c: Company) -> list[Job]:
    board = c.require("board")
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{quote(board)}")
    jobs = []
    for j in _rows(data, "jobs", "Ashby"):
        if j.get("isListed") is False:
            continue
        loc = "; ".join(dict.fromkeys(x.strip() for x in [j.get("location") or "", *(
            (s or {}).get("location") or "" for s in j.get("secondaryLocations") or [])] if x.strip()))
        # `isRemote` is also true for hybrid jobs (all 46 of Taktile's, 2026-12-24): the workplace decides.
        remote = j["workplaceType"] == "Remote" if j.get("workplaceType") else j.get("isRemote")
        if remote and "remote" not in loc.lower():
            loc = _join(loc, "Remote")
        jobs.append(Job(
            id=str(j.get("id") or j.get("jobUrl")),
            title=(j.get("title") or "").strip(),
            url=j.get("jobUrl") or j.get("applyUrl") or "",
            location=loc,
            posted=j.get("publishedAt") or "",
            ad=j.get("descriptionPlain") or j.get("descriptionHtml") or "",
        ))
    return jobs


# --- HiBob (Volocopter, Choco, Deliverect) --------------------------------

def hibob(c: Company) -> list[Job]:
    """A careers site on HiBob: every open job in one request, with date, places and text. The list wants the
    board's name in a header, the same that stands in the address (without it: 401). No login, no key."""
    base = c.require("url").rstrip("/")
    data = get_json(f"{base}/api/job-ad", headers={"companyidentifier": (urlparse(base).hostname or "").split(".")[0]})
    jobs = []
    for j in _rows(data, "jobAdDetails", "HiBob"):
        site, land = str(j.get("site") or "").strip(), str(j.get("country") or "").strip()
        towns = {}
        for p in j.get("postingLocations") or []:
            if isinstance(p, dict):   # an office's name says little ("Volocopter Technologies GmbH"), its town does
                towns[str(p.get("name") or "").strip()] = _join(p.get("city") or p.get("name"), p.get("country"))
        places = [towns.pop(site, "") or _join(site, land if land.lower() not in site.lower() else ""), *towns.values()]
        remote = str(j.get("workspaceTypeId") or "") == "remote"
        text = _plain(" ".join(str(j.get(k) or "") for k in ("description", "responsibilities", "requirements")))
        jobs.append(Job(
            id=str(j["id"]),
            title=str(j.get("title") or "").strip(),
            url=f"{base}/jobs/{j['id']}",
            location="; ".join(dict.fromkeys(x for x in [*places, "Remote" if remote and "remote" not in site.lower() else ""] if x)),
            posted=str(j.get("publishedAt") or ""),
            category=_PRIVACY.sub(" ", text)[:3000],
            ad=text,
        ))
    return jobs


# --- concludis (AMAZONE, Aon, Schunk, BridgingIT) and Umantis -------------

CONCLUDIS_PAGES = 12   # of 10 to 25 jobs, or everything on the first


def concludis(c: Company) -> list[Job]:
    """A job board on concludis, `url = "https://NAME.concludis.de"` (or the employer's own address of it). Its start page
    lists the jobs, all at once or 10 to 25 a page; the links stand in scripts (openJob, loadPage). The list names a place
    only sometimes, in free text; each new job that may match gets its page opened (JobPosting data: title, place, date)."""
    base = c.require("url").rstrip("/") + "/"
    jobs: dict[str, Job] = {}
    page, number, last, count = get_text(base, headers=_HTML), 1, 1, 0
    if "cJobboard" not in page:
        raise FetchError(f"No concludis job list at {base}")
    more = {}
    while True:
        for link, row in re.findall(r"""openJob\('([^']+)'\);?"[^>]*>(.*?)</div>""", page, re.DOTALL):
            m = re.search(r"/prj/shw/[^/]+/(\d+)/", link)
            title = re.search(r'<span[^>]*stellenlink[^>]*>(.*?)</span>', row, re.DOTALL)
            if not m or not title:
                _left_out()
                continue
            url = urljoin(base, html_lib.unescape(link)).split("?")[0]
            jobs.setdefault(m.group(1), Job(id=m.group(1), title=_plain(title.group(1)), url=url, category=_plain(row.replace(title.group(0), " "))[:200]))
        count = count or int((re.search(r"(\d+) Stellen? gefunden", page) or [0, 0])[1])
        for link in re.findall(r"loadPage\('([^']+[?&](?:amp;)?page=\d+)'\)", page):
            more[int(link.rsplit("=", 1)[1])] = urljoin(base, html_lib.unescape(link))
        last = max([last, *more])
        number += 1
        if number > min(last, CONCLUDIS_PAGES):
            break
        first = more.get(number) or re.sub(r"page=\d+$", f"page={number}", more[last])
        page = get_text(first, headers=_HTML)
    if last > CONCLUDIS_PAGES:
        _gap(f"only the first {CONCLUDIS_PAGES} of {last} pages were read")
    elif count > len(jobs):
        _gap(f"the site names {count} jobs, its list held {len(jobs)}")
    return list(jobs.values())


UMANTIS_PAGES = 15   # of 10 to 50 jobs


def _umantis_place(parts: list[str], c: Company) -> str:
    """The parts of a row that name a European place ("Geschäftsstelle Bern"); "" if none does."""
    return "; ".join(dict.fromkeys(re.sub(r"^(?:Arbeitsort|Standort|Einsatzort|Ort|Location)\s*:\s*", "", x) for x in parts if len(x) <= 80 and c.filters.place_in(x)))


def umantis(c: Company) -> list[Job]:
    """A job board on Umantis (Haufe), `url = "https://recruitingapp-2660.umantis.com"`: `/Jobs/All` lists every open job in
    pages; the address of the next page carries a mark of its own, so it is taken from the page. What stands beside the
    title (place, field, start) differs by employer: a place in it is found by the filters."""
    base = c.require("url").rstrip("/")
    address, seen, jobs = base + "/Jobs/All", set(), {}
    for number in range(1, UMANTIS_PAGES + 1):
        page = get_text(address, headers=_HTML)
        if number == 1 and "tableaslist" not in page and "/Vacancies/" not in page and "umantis" not in page.lower():
            raise FetchError(f"No Umantis job list at {address}")
        seen.add(address)
        found = [m for m in re.finditer(r'<a\s[^>]*href="(?:https?://[^"/]+)?/Vacancies/(\d+)/Description/[^"]*"[^>]*>(.*?)</a>', page, re.DOTALL) if _plain(m.group(2))]
        for i, m in enumerate(found):
            if m.group(1) in jobs:
                continue
            beside = page[m.end():found[i + 1].start() if i + 1 < len(found) else m.end() + 3000]
            parts = [x for x in (_plain(y).strip(" |") for y in re.findall(r'<span class="tableaslist_\w+[^>]*>(.*?)</span>', beside, re.DOTALL)) if x]
            jobs[m.group(1)] = Job(id=m.group(1), title=_plain(m.group(2)), url=f"{base}/Vacancies/{m.group(1)}/Description/1", location=_umantis_place(parts, c), category=" | ".join(parts)[:300])
        after = next((x for x in re.findall(r'href="(\?tc\d+=p' + str(number + 1) + r'\b[^"]*)"', page)), "")
        address = urljoin(base + "/Jobs/All", html_lib.unescape(after).split("#")[0]) if after else ""
        if not address or address in seen:
            break
    else:
        _gap(f"only the first {UMANTIS_PAGES} pages were read")
    return list(jobs.values())


# --- Cornerstone OnDemand (OHB, Linde, netgo, Simon-Kucher) ----------------

CORNERSTONE_PAGES = 3   # of 100 jobs, newest first


def cornerstone(c: Company) -> list[Job]:
    """A career site on Cornerstone, `url = "https://NAME.csod.com/ux/ats/careersite/4"`: its start page carries
    the visitor's pass that every reader of the page gets (no login), its search then lists the newest jobs first."""
    base = c.require("url").rstrip("/")
    parts = urlparse(base)
    corp, site = (parts.hostname or "").split(".")[0], int(base.rsplit("/", 1)[1])
    page = get_text(f"{base}/home?c={corp}", headers=_HTML)
    token = re.search(r'"token"\s*:\s*"([\w.-]+)"', page)
    if not token:
        raise FetchError(f"No visitor's pass on {base}/home?c={corp}")
    jobs: dict[str, Job] = {}
    for number in range(1, int(c.options.get("max_pages") or CORNERSTONE_PAGES) + 1):
        data = post_json(f"{parts.scheme}://{parts.netloc}/services/x/career-site/v1/search", {
            "careerSiteId": site, "careerSitePageId": site, "pageNumber": number, "pageSize": 100, "cultureId": 1,
            "cultureName": "en-US", "searchText": "", "states": [], "countryCodes": [], "cities": [], "placeID": "",
            "radius": None, "postingsWithinDays": None, "customFieldCheckboxKeys": [], "customFieldDropdowns": [],
            "customFieldRadios": []}, headers={"Authorization": f"Bearer {token[1]}"})
        rows = _rows(data.get("data") or {}, "requisitions", "Cornerstone")
        for j in rows:
            day = re.fullmatch(r"(\d+)/(\d+)/(\d{4})", str(j.get("postingEffectiveDate") or ""))   # 12/23/2026
            jobs[str(j["requisitionId"])] = Job(
                id=str(j["requisitionId"]),
                title=_plain(str(j.get("displayJobTitle") or "")),
                url=f"{base}/home/requisition/{j['requisitionId']}?c={corp}",
                location="; ".join(dict.fromkeys(p for p in (
                    _join(x.get("city"), _COUNTRY_CODES.get(str(x.get("country")), x.get("country"))) for x in j.get("locations") or []) if p)),
                posted=f"{day[3]}-{int(day[1]):02}-{int(day[2]):02}" if day else "",
            )
        if len(rows) < 100 or number * 100 >= int((data.get("data") or {}).get("totalCount") or 0):
            break
    else:
        _newest(list(jobs))
    return list(jobs.values())


# --- SmartRecruiters ------------------------------------------------------

def _as_list(value: object) -> list[str]:
    """A setting that may be one value or a list; [""] when unset (meaning: no restriction)."""
    if not value:
        return [""]
    return [str(value)] if isinstance(value, str) else [str(v) for v in value]


def _search_terms(c: Company) -> list[str]:
    """Search words to send to the platform; [""] means fetch everything."""
    s = c.options.get("search")
    if not s:
        return [""]
    return [s] if isinstance(s, str) else [str(t) for t in s]


SMARTRECRUITERS_PAGES = 3   # newest 300 postings per board: about 3 days of Bosch, more for others


def smartrecruiters(c: Company) -> list[Job]:
    company_id = c.require("company")
    # SmartRecruiters lists postings newest first, so the newest pages are enough to catch every new
    # job each round: Bosch (5,000+ jobs, ~100 new a day) took 51 requests per round to download whole.
    max_pages = int(c.options.get("max_pages") or SMARTRECRUITERS_PAGES)
    jobs: list[Job] = []
    for country, term in [(co.lower(), t) for co in _as_list(c.options.get("country"))
                          for t in _search_terms(c)]:
        offset, limit, start = 0, 100, len(jobs)
        for _ in range(max_pages):
            params = {"limit": limit, "offset": offset}
            if term:
                params["q"] = term
            if country:
                params["country"] = country
            data = get_json(f"https://api.smartrecruiters.com/v1/companies/{quote(company_id)}/postings?"
                            + urlencode(params))
            page = _rows(data, "content", "SmartRecruiters")
            for j in page:
                loc = j.get("location") or {}
                location = loc.get("fullLocation") or _join(loc.get("city"), loc.get("region"), loc.get("country"))
                if loc.get("remote") and "remote" not in location.lower():
                    location = _join(location, "Remote")
                jobs.append(Job(
                    id=str(j["id"]),
                    title=(j.get("name") or "").strip(),
                    url=f"https://jobs.smartrecruiters.com/{quote(company_id)}/{j['id']}",
                    location=location,
                    posted=j.get("releasedDate") or "",
                ))
            offset += limit
            if not page or offset >= int(data.get("totalFound", 0)):
                break
        else:
            _newest([j.id for j in jobs[start:]], term)
    return jobs


# --- Personio (common at German startups and mid-sized companies) ------------

def personio(c: Company) -> list[Job]:
    account = c.require("account")
    domain = str(c.options.get("domain") or "jobs.personio.de")
    base = f"https://{quote(account)}.{domain}"
    if c.options.get("feed") == "page":
        return personio_page(base)
    try:
        root = ElementTree.fromstring(request(f"{base}/xml?language=en"))
    except FetchError as e:
        # An employer can switch the XML feed off; its board's page still lists the jobs.
        if "HTTP 404" not in str(e):
            raise
        return personio_page(base)
    except ElementTree.ParseError as e:
        raise FetchError(f"{base}/xml did not return a job list") from e
    if root.tag != "workzag-jobs":
        raise FetchError(f"{base}/xml did not return a job list (found <{root.tag}>)")
    jobs = []
    def text(pos: ElementTree.Element, tag: str) -> str:
        el = pos.find(tag)
        return (el.text or "").strip() if el is not None and el.text else ""

    for pos in root.iter("position"):
        job_id = text(pos, "id")
        if not job_id:
            _left_out()
            continue
        offices = [text(pos, "office")] + [
            (o.text or "").strip() for o in pos.findall("additionalOffices/office") if o.text
        ]
        jobs.append(Job(
            id=job_id,
            title=text(pos, "name"),
            url=f"{base}/job/{job_id}",
            location=_join(*dict.fromkeys(o for o in offices if o)),
            posted=text(pos, "createdAt"),
            ad=" ".join(x.text or "" for x in pos.findall("jobDescriptions/jobDescription/value")),
        ))
    return jobs


def personio_page(base: str) -> list[Job]:
    """The jobs on a Personio board's own page: each card has the title, the places and the contract."""
    page = get_text(f"{base}/", headers=_HTML)
    jobs = []
    for card in re.split(r'<a\s[^>]*?(?=href="/job/\d+)', page)[1:]:
        card = card.split("</a>")[0]
        title = re.search(r'jb-title[^>]*>(.*?)</h\d>', card, re.S)
        place = re.search(r'jobMetaText[^>]*>(.*?)</span>', card, re.S)
        job_id = re.match(r'href="/job/(\d+)', card)[1]
        if title:
            jobs.append(Job(id=job_id, title=_plain(title[1]), url=f"{base}/job/{job_id}",
                            location=_plain(place[1]) if place else ""))
        else:
            _left_out()
    if not jobs and "/job/" in page:
        raise FetchError(f"No job cards on {base} (the page changed)")
    return jobs


# --- Recruitee --------------------------------------------------------------

def recruitee(c: Company) -> list[Job]:
    # `url`: an employer that shows its Recruitee jobs at its own address only (https://careers.toku.co).
    base = str(c.options.get("url") or "").rstrip("/") or f"https://{quote(c.require('account'))}.recruitee.com"
    url = f"{base}/api/offers/"
    data = get_json(url, max_bytes=40_000_000) if c.options.get("large_feed") is True else get_json(url)
    jobs = []
    for j in _rows(data, "offers", "Recruitee"):
        if j.get("status") not in (None, "published"):
            continue
        # `location` names one place, and for a remote job none ("Remote job", "Werken op afstand");
        # `locations` has them all. An entry can say it in its name only ("Remote in Germany").
        places = [_join(p.get("name") if "remote" in str(p.get("name")).lower() or not p.get("city") else "",
                        p.get("city"), p.get("state"), p.get("country")) for p in j.get("locations") or []]
        main = j.get("location") or _join(j.get("city"), j.get("country"))
        if not (j.get("remote") and any(places)):
            places.insert(0, main)
        location = "; ".join(dict.fromkeys(p for p in places if p))
        if j.get("remote") and "remote" not in location.lower():
            location = _join(location, "Remote")
        jobs.append(Job(
            id=str(j["id"]),
            title=(j.get("title") or "").strip(),
            url=j.get("careers_url") or f"{base}/o/{j.get('slug', '')}",
            location=location,
            posted=j.get("published_at") or "",
            ad=f"{j.get('description') or ''} {j.get('requirements') or ''}".strip(),
        ))
    return jobs


# --- Workable -------------------------------------------------------------

def workable(c: Company) -> list[Job]:
    account = c.require("account")
    url = f"https://apply.workable.com/api/v3/accounts/{quote(account)}/jobs"
    payload: dict = {"query": "", "location": [], "department": [], "worktype": [], "remote": []}
    jobs: list[Job] = []
    for _ in range(MAX_PAGES):
        data = post_json(url, payload)
        for j in _rows(data, "results", "Workable"):
            places = [_join(p.get("city"), p.get("region"), p.get("country"))
                      for p in [j.get("location") or {}, *(j.get("locations") or [])] if isinstance(p, dict)]
            location = "; ".join(dict.fromkeys(p for p in places if p))
            if j.get("remote") and "remote" not in location.lower():
                location = _join(location, "Remote")
            jobs.append(Job(
                id=str(j["shortcode"]),
                title=(j.get("title") or "").strip(),
                url=f"https://apply.workable.com/{quote(account)}/j/{j['shortcode']}/",
                location=location,
                posted=j.get("published") or "",
            ))
        token = data.get("nextPage")
        if not token:
            break
        payload = {**payload, "token": token}
    else:
        _gap(f"page limit reached: {len(jobs)} jobs read, the site has more")
    return jobs


# --- Workday --------------------------------------------------------------

_LOCALE = re.compile(r"^[a-z]{2}-[a-z]{2}$", re.IGNORECASE)   # en-US, de-DE, also en-en


def workday_endpoint(careers_url: str) -> tuple[str, str, str]:
    """Return (host, site, api_url) for a *.myworkdayjobs.com careers URL."""
    parsed = urlparse(careers_url)
    host = parsed.netloc
    if not host.endswith(".myworkdayjobs.com"):
        raise ConfigError(f"{careers_url} is not a myworkdayjobs.com address")
    tenant = host.split(".")[0]
    segments = [s for s in parsed.path.split("/") if s and not _LOCALE.match(s)]
    if not segments:
        raise ConfigError(
            f"{careers_url} has no site name; use the full careers URL, "
            "for example https://company.wd5.myworkdayjobs.com/External"
        )
    site = segments[0]
    return host, site, f"https://{host}/wday/cxs/{tenant}/{site}/jobs"


def _slug_words(slug: str) -> str:
    """'Working-Student--Data-Science--m-f-d-' -> 'Working Student Data Science m f d'."""
    return re.sub(r"\s+", " ", unquote(slug).replace("-", " ")).strip()


WORKDAY_SITEMAP_JOBS = 100   # a sitemap lists the newest 100


def workday(c: Company) -> list[Job]:
    """A Workday career site, read from the sitemap its robots.txt names (`/<site>/siteMap.xml`).
    Workday's job API (/wday/cxs/...) has refused automated readers since November 2026; the sitemap
    keeps answering. It lists the newest 100 postings (a small site: all of them), each as
    /<site>/job/<place>/<title>_<id>, so one request per check is enough. Title and place come from
    the link; a new job that passes the filters gets its own page opened once for the exact title,
    place and date (watcher.PAGE_DETAIL_TYPES). The id (/job/...) is the same as the job API's."""
    host, site, _ = workday_endpoint(c.require("url"))
    try:
        text = get_text(f"https://{host}/{site}/siteMap.xml")
    except FetchError as e:
        if "HTTP 404" not in str(e):
            raise
        text = ""
    if "<urlset" not in text:
        # The configured address names no site (".../en-en") or an old one: the host's robots.txt
        # lists the sitemap of every career site it has; use it when there is just one.
        robots = get_text(f"https://{host}/robots.txt")
        sites = re.findall(rf"(?im)^sitemap:\s*https://{re.escape(host)}/([^/\s]+)/siteMap\.xml", robots)
        if len(set(sites)) != 1:
            raise FetchError(f"No sitemap at https://{host}/{site}/siteMap.xml (robots.txt lists {sorted(set(sites)) or 'none'})")
        site = sites[0]
        text = get_text(f"https://{host}/{site}/siteMap.xml")
    jobs: list[Job] = []
    prefix = f"https://{host}/{site}"
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text):
        loc = html_lib.unescape(loc)
        if not loc.startswith(prefix + "/job/"):
            continue
        path = loc[len(prefix):]
        parts = path.split("/")   # ["", "job", place, title_id]
        if len(parts) < 4:
            continue
        title = _slug_words(parts[-1].rsplit("_", 1)[0])
        title = re.sub(r"^XMLNAME\s*", "", title)   # a stray prefix some sites put in their slugs
        place = _slug_words(parts[2]) if len(parts) == 4 else ""
        if re.fullmatch(r"(?i)(\d+ )?(multiple )?locations?|xmlname.*", place):
            place = ""   # unknown here; the job's page names it
        jobs.append(Job(id=path, title=title, url=loc, location=place))
    if len(jobs) >= WORKDAY_SITEMAP_JOBS:
        _newest([j.id for j in jobs])
    return jobs


# --- SuccessFactors career sites (SAP): the sitemap ---------------------------

_SF_JOB = re.compile(r"/job/([^/]+)/(\d+)/?$")


def _sf_words(slug: str) -> list[str]:
    # The links write a dot as "_" ("Industrie 4_0") and a job without a place as "DefaultSFJobLocation".
    text = html_lib.unescape(unquote(slug)).replace("_", ".")
    return [w for w in re.split(r"[-\s]+", text) if w and w != "DefaultSFJobLocation"]


def _sf_tail(words: list[str]) -> tuple[list[str], str]:
    """The link's words without the state and postcode at the end, and the place these name:
    "Elgin Sales Engineer Intern IL 60123" -> "IL" is in the USA, "NW 32339" in Germany."""
    rest = words[:-1] if len(words) > 2 and re.fullmatch(r"\d{4,6}", words[-1]) else words
    state = rest[-1] if len(rest) > 2 else ""
    if state in _GERMAN_STATES:
        return rest[:-1], "Germany"
    if state in US_STATES and len(words[-1]) == 5 and rest is not words:
        return rest[:-1], "USA"
    return rest, ""


_SF_FIELD = {tag: re.compile(rf"<{tag}>(.*?)</{tag}>", re.S) for tag in ("title", "link", "g:id", "g:location")}


def _sf_feed(text: str) -> list[Job]:
    """Some sites (Halliburton, Alstom, ExxonMobil) answer /sitemap.xml with a job feed instead of a list of links: the
    title ends with its place, "HR Trainee (Pune, MH, IN, 411001)", and <g:location> says the place alone."""
    jobs: dict[str, Job] = {}
    text = re.sub(r"(?s)<description>\s*<!\[CDATA\[.*?\]\]>", "", text)   # an ad's text may hold tags of its own
    for item in text.split("<item>")[1:]:
        title, link, ident, place = (html_lib.unescape(m[1]).strip() if (m := rx.search(item)) else "" for rx in _SF_FIELD.values())
        if not (title and link and ident):
            continue
        title = title.removesuffix(f"({place})").strip() or title
        parts = [p.strip() for p in place.split(",")]
        at = next((i for i in range(len(parts) - 1, 0, -1) if re.fullmatch("[A-Z]{2}", parts[i])), 0)   # the postcode stands behind it
        if at:
            place = _join(parts[0], _COUNTRY_CODES.get(parts[at], parts[at]))
        jobs.setdefault(ident, Job(id=ident, title=title, url=link, location=place))
    return list(jobs.values())


def successfactors(c: Company) -> list[Job]:
    """An SAP SuccessFactors career site, read from its sitemap: every open job in one request, as
    /job/<place>-<title>-<state>-<postcode>/<id>/. Its feed and job API lie under /services/, which the
    sites' robots.txt disallows, and cost one request per search word. The sitemap is live (its
    `lastmod` dates are not). A new job that may match gets its own page opened once for the exact
    title, place and date (watcher.PAGE_DETAIL_TYPES). `path` keeps one brand of a shared site ("/HPI/")."""
    base = c.require("url").rstrip("/")
    path = str(c.options.get("path") or "/")
    texts = [get_text(f"{base}/sitemap.xml")]
    if "<rss" in texts[0][:500]:
        return [j for j in _sf_feed(texts[0]) if urlparse(j.url).path.startswith(path)]
    if "<sitemapindex" in texts[0]:
        parts = re.findall(r"<loc>\s*([^<\s]+)", texts[0])
        if len(parts) > 5:
            _gap(f"only 5 of {len(parts)} sitemaps read")
        texts = [get_text(html_lib.unescape(u)) for u in parts[:5]]
    if not any("<urlset" in t for t in texts):
        raise FetchError(f"No sitemap at {base}/sitemap.xml")
    jobs: dict[str, Job] = {}
    for loc in (u for t in texts for u in re.findall(r"<loc>\s*([^<\s]+)", t)):
        url = html_lib.unescape(loc)
        m = _SF_JOB.search(urlparse(url).path)
        if not m or not urlparse(url).path.startswith(path):
            continue
        words, country = _sf_tail(_sf_words(m[1]))
        # Where the place ends and the title begins isn't marked, so the title keeps the place here.
        jobs.setdefault(m[2], Job(id=m[2], title=" ".join(words), url=url, location=country))
    return list(jobs.values())


_BITE_JOB = re.compile(r"/jobposting/([0-9a-f]{40})/?$")


def bite(c: Company) -> list[Job]:
    """An employer's own address on the job system BITE (universities, research institutes, cities, companies in
    Germany), read from the sitemap its robots.txt names: every open job in one request, but only as a number.
    Title, place and date stand on the job's own page, which the watcher opens once (watcher.UNTITLED_TYPES)."""
    base = c.require("url").rstrip("/")
    data = request(f"{base}/sitemap.xml.gz")
    if data[:2] == b"\x1f\x8b":   # sent packed by some servers, unpacked by others
        data = zlib.decompressobj(31).decompress(data, 25_000_000)
    text = data.decode("utf-8", errors="replace")
    if "<urlset" not in text:
        raise FetchError(f"No sitemap at {base}/sitemap.xml.gz")
    jobs = {}
    for loc in re.findall(r"<loc>\s*([^<\s]+)", text):
        url = html_lib.unescape(loc)
        if m := _BITE_JOB.search(urlparse(url).path):
            jobs[m[1]] = Job(id=m[1], title="", url=url)
    return list(jobs.values())


def _sf_posting(url: str, page: str) -> dict:
    """Title, place and date on a SuccessFactors job page. Newer sites state no place in the page's
    data; there it is what the link says besides the title."""
    m = _SF_JOB.search(urlparse(url).path)
    title = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]*)"', page)
    if not m or not title or not title[1].strip():
        return {}
    title = html_lib.unescape(title[1]).strip()
    data: dict[str, str] = {}
    places = []
    for block in page.split('itemprop="jobLocation"'):   # one block per place
        found = dict(re.findall(r'<meta itemprop="(streetAddress|addressLocality|addressRegion|addressCountry|datePosted)" content="([^"]*)"',
                                block))
        data |= found
        place = _join(found.get("addressLocality"), found.get("addressRegion"), found.get("addressCountry")) \
            or found.get("streetAddress") or ""
        parts = [p for p in re.split(r"\s*,\s*", html_lib.unescape(place)) if p and not re.fullmatch(r"[\d -]+", p)]
        if parts:   # "Koblenz, RP, DE" -> "Koblenz, RP, Germany"
            parts[-1] = _COUNTRY_CODES.get(parts[-1], parts[-1])
            places.append(", ".join(parts))
    place = "; ".join(dict.fromkeys(places))
    if not place:
        words, country = _sf_tail(_sf_words(m[1]))
        def key(w: str) -> str:
            return re.sub(r"\W", "", w).lower()
        known = [k for k in (key(w) for w in re.split(r"[-\s]+", title)) if k]
        slug = [key(w) for w in words]
        start = next((i for i in range(1, len(slug)) if known and slug[i] == known[0] and slug[i + 1:i + 2] == known[1:2]), 0)
        place = _join(" ".join(words[:start]), country)
    posted = ""
    try:   # "Tue Dec 15 02:00:00 UTC 2026": the hour is a nightly batch's, so only the day counts
        posted = datetime.strptime(data.get("datePosted", ""), "%a %b %d %H:%M:%S UTC %Y").strftime("%Y-%m-%d")
    except ValueError:
        pass
    return {"title": title, "location": place, "posted": posted}


# Addresses of pages that aren't a job, also when they still carry its number ("/login?next=/job/123").
_NO_JOB_ADDRESS = re.compile(r"/(?:log-?in|sign-?in|anmeld\w*|error\w*|404|not-?found|expired|job-?search|search(?:-results)?|suche|jobs|careers?|karriere)"
                             r"(?:\.\w+)?/?$", re.IGNORECASE)
_CLOSED = re.compile(r"(?:job|position|posting|vacancy|role|stelle|stellenanzeige|stellenangebot|ausschreibung)\b[^.!?<>]{0,60}"
                     r"(?:no longer (?:available|active|open|exists)|has (?:been filled|expired|closed)|nicht (?:mehr|länger) (?:verfügbar|aktiv|online|ausgeschrieben)"
                     r"|(?:bereits|schon) besetzt|abgelaufen)|no longer accepting applications", re.IGNORECASE)


def _job_key(url: str) -> str:
    """What names the job in its address: the longest part with a digit, else the last word group."""
    parts = urlparse(url)
    for text in (parts.path, parts.query):
        numbers = [w for w in re.findall(r"[a-z0-9]{4,}", unquote(text).lower()) if re.search(r"\d", w)]
        if numbers:
            return max(numbers, key=len)
    return next((p for p in reversed(unquote(parts.path).lower().split("/")) if p), "")


def leads_elsewhere(url: str, final: str) -> bool:
    """True if a job's address led to another document: a list, the start page, a login, an error page. The
    address of the same job elsewhere (another language, the hiring platform) still has its number or name."""
    if final == url:
        return False
    old, new = urlparse(url), urlparse(final)
    # SuccessFactors redirects a numeric sitemap ID to a different localized ID.
    # Accept only the exact same employer and decoded vacancy slug.
    sf = _SF_JOB.fullmatch(old.path)
    localized = re.fullmatch(r"/job/([^/]+)/[0-9]+-[a-z]{2}_[A-Z]{2}/?", new.path)
    if (sf and localized and old.netloc == new.netloc and old.scheme == new.scheme
            and unquote(sf[1]) == unquote(localized[1])):
        return False
    if _NO_JOB_ADDRESS.search(unquote(new.path)) and not _NO_JOB_ADDRESS.search(unquote(old.path)) and not new.query:
        return True
    if re.search(r"/(?:log-?in|sign-?in|anmeld\w*|error\w*)(?:[/.]|$)", new.path, re.IGNORECASE) and old.path != new.path:
        return True
    return _job_key(url) not in unquote(final).lower()


def _job_page(url: str) -> tuple[str, dict]:
    """A job's own page, and the one schema.org JobPosting on it ({} if it has none). ("", {}) if the address
    leads elsewhere or the page is about several jobs: their place or description would be another job's."""
    page = get_text(url, headers=_HTML)
    postings = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(block.strip(), strict=False)   # pages often break lines inside texts
        except ValueError:
            continue
        for item in data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []:
            if _is_posting(item):
                postings.append(item)
    final = final_url(url)
    # Another site may well show the same job (the hiring platform behind a careers page): there its data decides.
    if leads_elsewhere(url, final) and (not postings or urlparse(final).netloc == urlparse(url).netloc):
        return "", {}
    titles = lambda items: {fold(str(p.get("title") or "")).strip() for p in items}   # noqa: E731
    if len(titles(postings)) > 1:   # similar jobs, or a list: only the one that names this job's number
        key = _job_key(url)
        postings = [p for p in postings if key and key in str([p.get(k) for k in ("url", "@id", "identifier", "mainEntityOfPage")]).lower()]
        if len(titles(postings)) != 1:
            return "", {}
    if not postings:
        return page, {}
    # One title several times: one posting per place.
    places = [pl for p in postings for pl in (p.get("jobLocation") if isinstance(p.get("jobLocation"), list) else [p.get("jobLocation")]) if pl]
    return page, {**postings[0], "jobLocation": places}


def page_posting(url: str) -> dict:
    """The schema.org JobPosting on a job's own page: {"title", "location", "posted"} (empty if none)."""
    page, item = _job_page(url)
    if item:
        return {"title": html_lib.unescape(str(item.get("title") or "")).strip(),
                "location": posting_location(item),
                "posted": str(item.get("datePosted") or "")}
    return _detail_fields(url, page)


def _detail_fields(url: str, page: str) -> dict:
    if urlparse(url).hostname != "careers.servicenow.com":
        return _sf_posting(url, page)
    title = re.search(r'<h1 class="hero-heading"[^>]*>(.*?)</h1>', page, re.S)
    if not title:
        return {}
    places = re.findall(r'<span class="job-location-item">(.*?)</span>', page, re.S)
    date = re.search(r'#calendar-clock"[^>]*></use></svg>\s*<time datetime="(\d{4}-\d{2}-\d{2})"', page)
    return {"title": _plain(title[1]), "location": "; ".join(dict.fromkeys(_plain(p) for p in places)),
            "posted": date[1] if date else ""}


# --- Eightfold (Infineon, Deutsche Telekom, Vodafone, ...) ------------------

def eightfold(c: Company) -> list[Job]:
    base = c.require("url").rstrip("/")
    domain = c.require("domain")
    # Results come newest first (sort_by=timestamp), so a few pages per search catch every new job.
    max_pages = int(c.options.get("max_pages") or 2)
    jobs: list[Job] = []
    # Eightfold searches one place at a time ("Europe" finds nothing), so location may be a list of countries.
    for location, term in [(loc, t) for loc in _as_list(c.options.get("location")) for t in _search_terms(c)]:
        start, before = 0, len(jobs)
        for _ in range(max_pages):
            params = {"domain": domain, "query": term, "start": start, "sort_by": "timestamp"}
            if location:
                params["location"] = location
            data = get_json(f"{base}/api/pcsx/search?" + urlencode(params)).get("data") or {}
            page = _rows(data, "positions", "Eightfold")
            for j in page:
                locs = j.get("standardizedLocations") or j.get("locations") or []
                posted = j.get("postedTs")
                jobs.append(Job(
                    id=str(j["id"]),
                    title=(j.get("name") or "").strip(),
                    url=base + (j.get("positionUrl") or f"/careers/job/{j['id']}"),
                    location="; ".join(locs),
                    posted=datetime.fromtimestamp(posted, tz=timezone.utc).isoformat()
                    if isinstance(posted, (int, float)) else "",
                ))
            start += len(page)
            if not page or start >= int(data.get("count") or 0):
                break
        else:
            _newest([j.id for j in jobs[before:]], " in ".join(x for x in (term, location) if x))
    return jobs


# --- Phenom (DHL, Merck, Siemens Healthineers, PwC, ...) --------------------

def phenom_jobs(page_html: str) -> tuple[list[dict], int]:
    """The search results Phenom embeds in its search page, and the total number of hits."""
    i = page_html.find('"eagerLoadRefineSearch"')
    if i < 0:
        raise FetchError("page has no Phenom search results (has the site moved?)")
    obj, _ = json.JSONDecoder().raw_decode(page_html, page_html.index("{", i))
    return _rows(obj.get("data"), "jobs", "Phenom"), int(obj.get("totalHits") or 0)


def phenom(c: Company) -> list[Job]:
    site = c.require("url").rstrip("/")  # e.g. https://careers.dhl.com/global/en
    jobs: list[Job] = []
    for term in _search_terms(c):
        offset, first, total = 0, 0, 0
        seen_ids = set()
        for page in range(25):
            if page >= 15 and total > 250:
                _gap(f"page limit reached: {offset} of {total} hits read{f' for {term!r}' if term else ''}")
                break
            # Never add the page's own "s=1": with it these sites drop the word and list every job (all 50 until 2026-12-25).
            params = {"keywords": term, **({"from": offset} if offset else {})}
            found, total = phenom_jobs(get_text(f"{site}/search-results?" + urlencode(params)))
            first = first or total
            if total > 2 * first + 10:
                _gap(f"the site forgot the word {term!r} on a later page: {total} hits instead of {first}")
                break
            if page and offset < first and (not found or all(str(j.get("jobId") or j.get("reqId")) in seen_ids for j in found)):
                _gap(f"no further unique results for {term!r} after {len(seen_ids)} of {first}")
                break
            for j in found:
                job_id = str(j.get("jobId") or j.get("reqId") or "")
                if not job_id:
                    _left_out()
                    continue
                seen_ids.add(job_id)
                jobs.append(Job(
                    id=job_id,
                    title=(j.get("title") or "").strip(),
                    url=f"{site}/job/{quote(job_id)}",
                    # `location` is only the first place: Cisco's internship in Eschborn is also in Berlin and Munich.
                    location="; ".join(dict.fromkeys(str(p) for p in j.get("multi_location") or [] if p))
                    or j.get("location") or _join(j.get("city"), j.get("country")),
                    posted=j.get("postedDate") or j.get("dateCreated") or "",
                ))
            offset += len(found)
            if not found or offset >= total:
                break
        else:
            _gap(f"page limit reached: {offset} of {total} hits read{f' for {term!r}' if term else ''}")
    return jobs


# --- RSS feeds (SuccessFactors career sites that build their pages with JavaScript) ---

_COUNTRY_CODES = {
    "DE": "Germany", "AT": "Austria", "CH": "Switzerland", "NL": "Netherlands", "BE": "Belgium",
    "LU": "Luxembourg", "FR": "France", "IT": "Italy", "ES": "Spain", "PT": "Portugal", "IE": "Ireland",
    "DK": "Denmark", "SE": "Sweden", "NO": "Norway", "FI": "Finland", "PL": "Poland", "CZ": "Czechia",
    "SK": "Slovakia", "HU": "Hungary", "RO": "Romania", "BG": "Bulgaria", "GR": "Greece", "HR": "Croatia",
    "SI": "Slovenia", "EE": "Estonia", "LV": "Latvia", "LT": "Lithuania", "GB": "United Kingdom",
    "US": "United States", "IN": "India", "CN": "China",
}
# German federal-state codes that some German employers' feeds give instead of a country.
# Left out because the same code also means a Chinese province or another country:
# SH (Shanghai), HE (Hebei), HB (Hubei), SN (Shaanxi), BE (Belgium).
_GERMAN_STATES = {"BW", "BY", "BB", "HH", "MV", "NI", "NW", "RP", "SL", "ST", "TH"}
# "Werkstudent Analytics (m/w/d) (Berlin, DE, 10557)": the last bracket holds city, country code, postcode.
_RSS_PLACE = re.compile(r"\s*\(([^()]*?),\s*([A-Z]{2})(?:,\s*[^()]*)?\)\s*$")


# Voith writes "(Heidenheim, BW (DE))" and "(Garching (DE))": 134 jobs had the place in the title and none of their own.
_RSS_PLACE_NESTED = re.compile(r"\s*\(([^()]*?)(?:,\s*[^(),]{2,30})?\s*\(([A-Z]{2})\)\)\s*$")


def rss_jobs(xml: bytes) -> list[Job]:
    # SuccessFactors' "no jobs" feed leaves the & in a company name ("MAN Truck & Bus") unescaped.
    xml = re.sub(rb"&(?!#?\w+;)", b"&amp;", xml)
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as e:
        raise FetchError("feed is not valid RSS") from e
    if root.tag.rsplit("}", 1)[-1] not in ("rss", "feed", "RDF"):   # a web page can be valid XML too
        raise FetchError(f"feed is not valid RSS (found <{root.tag}>)")
    jobs = []
    for item in root.iter("item"):
        def text(tag: str, item=item) -> str:
            el = item.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""
        link, title = text("link"), text("title")
        if not title:   # Mastodon posts have no title: their text is the post
            title = _plain(text("description"))[:200]
        guid = text("guid") or link
        if not link or guid == "0":   # "No jobs currently available" placeholder
            continue
        location = ""
        title = _RSS_PLACE_NESTED.sub(r" (\1, \2)", title)
        m = _RSS_PLACE.search(title)
        if m:
            city, code = m.group(1).strip(), m.group(2)
            country = "Germany" if (city, code) == ("Berlin", "BE") else _COUNTRY_CODES.get(code) or ("Germany" if code in _GERMAN_STATES else code)
            location = f"{city}, {country}"
            title = title[:m.start()].strip()
        if not location:   # Teamtailor: <tt:location><tt:city>..</tt:city><tt:country>..</tt:country>
            places = []
            for el in item.iter():
                if isinstance(el.tag, str) and el.tag.endswith("}location"):
                    part = {ch.tag.rsplit("}", 1)[-1]: (ch.text or "").strip() for ch in el}
                    places.append(_join(part.get("city") or part.get("name"), part.get("country"))
                                  or (el.text or "").strip())   # WP Job Manager: the place as plain text
            location = "; ".join(dict.fromkeys(p for p in places if p))
            if text("remoteStatus") == "fully" and "remote" not in location.lower():
                location = _join(location, "Remote")
        # The description (often the department, e.g. "Fachbereich Informatik") is the category,
        # which the field filter reads only when the title is generic ("Studentische Hilfskraft").
        about = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_lib.unescape(text("description")))).strip()
        employer = next((el.text.strip() for el in item
                         if isinstance(el.tag, str) and el.tag.endswith("}company") and el.text), "")
        jobs.append(Job(id=guid, title=title, url=link, location=location, posted=text("pubDate"), employer=employer,
                        category=about[:400]))
    return jobs + atom_jobs(root)


_ATOM = "{http://www.w3.org/2005/Atom}"


def atom_jobs(root: ElementTree.Element) -> list[Job]:
    """Entries of an Atom feed (e.g. TU Berlin). Universities often give student jobs a generic
    title ("Studentische Beschäftigung mit 40 Monatsstunden"), so the department (author) and the
    task summary become the job's category, which the field filter reads when a title is generic."""
    jobs = []
    for entry in root.iter(f"{_ATOM}entry"):
        def text(path: str, entry=entry) -> str:
            el = entry.find(path)
            return re.sub(r"\s+", " ", el.text or "").strip() if el is not None else ""
        link = next((el.get("href", "") for el in entry.findall(f"{_ATOM}link")
                     if el.get("rel", "alternate") == "alternate"), "")
        if not link:
            continue
        summary = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_lib.unescape(text(f"{_ATOM}summary")))).strip()
        # The faculty ("Fakultät IV - Elektrotechnik und Informatik,") is too broad to say the field;
        # the institute, chair and tasks after it are specific.
        unit = re.sub(r"^(Fakult\w*|Faculty)\s+[IVXLC\d]+\s*[-–:]\s*[^,–]+[,–]\s*", "", text(f"{_ATOM}author/{_ATOM}name"))
        category = " – ".join(x for x in (unit, summary[:400]) if x)
        # Portals sharing one system (Stellenticket) show the same vacancy under their own host.
        ident = text(f"{_ATOM}id") or link
        vacancy = re.search(r"Vacancy/(\d+)$", ident)
        jobs.append(Job(id=f"Vacancy/{vacancy.group(1)}" if vacancy else ident, title=text(f"{_ATOM}title"),
                        url=link, posted=text(f"{_ATOM}published"), updated=text(f"{_ATOM}updated"), category=category,
                        employer=text(f"{_ATOM}author/{_ATOM}name")))
    return jobs


def rss(c: Company) -> list[Job]:
    """An RSS job feed. {search} in the URL is replaced by each search term, e.g.
    https://jobs.example.com/services/rss/job/?keywords=({search})"""
    template = c.require("url")
    if "{search}" in template:
        urls = [template.replace("{search}", quote(t)) for t in _search_terms(c) if t]
    else:
        # `more_urls`: further feeds of the same network, read one after another; a job on several
        # of them (same id) counts once. A feed that fails is skipped while others still work.
        urls = [template] + [u for u in _as_list(c.options.get("more_urls")) if u]
    jobs: dict[str, Job] = {}
    errors = []
    for url in urls:
        try:
            found = rss_jobs(request(url))
        except FetchError as e:
            if len(urls) == 1 or "429" in str(e):
                raise
            errors.append(e)
            continue
        if len(found) >= 10:   # a feed doesn't say whether the site has more
            _newest([j.id for j in found], "a feed")
        for job in found:
            jobs.setdefault(job.id, job)
    if errors and not jobs:
        raise errors[0]
    if errors:
        _gap(f"{len(errors)} of {len(urls)} feeds failed: {errors[0]}")
    # Only boards of many employers (`many_employers = true`) name the employer in alerts.
    many = bool(c.options.get("many_employers"))
    return _placed(c, [j if many else replace(j, employer="") for j in jobs.values()])


# --- Job lists embedded as JSON in a page (e.g. SAP's Next.js careers site) ----------

_ID_KEYS = ("id", "jobId", "jobID", "reqId", "requisitionId", "slug")
_TITLE_KEYS = ("title", "name", "jobTitle", "position")
_URL_KEYS = ("url", "absoluteUrl", "jobUrl", "jobDetailUrl", "applyUrl", "link", "path", "jobDetailPageUrl", "jobPublicationUrl")
_LOCATION_KEYS = ("locations", "location", "city", "locationsText", "place")


def embedded_jobs(page_html: str, key: str = "jobs", need: str = "") -> list[dict]:
    """The first JSON list named `key` whose items are objects, from anywhere in a page
    (also inside escaped strings such as Next.js flight data). With `need`, only a list whose
    first item has that field counts."""
    for text in (page_html, page_html.replace('\\"', '"').replace("\\\\", "\\")):
        for m in re.finditer(rf'"{re.escape(key)}"\s*:\s*\[', text):   # with or without spaces
            try:
                value, _ = json.JSONDecoder().raw_decode(text, m.end() - 1)
            except ValueError:
                continue
            if isinstance(value, list) and value and isinstance(value[0], dict) and (not need or need in value[0]):
                return value
    return []


def _first(obj: dict, keys: tuple[str, ...]) -> object:
    for k in keys:
        if obj.get(k) not in (None, "", []):
            return obj[k]
    return ""


def _place(value: object) -> str:
    if isinstance(value, list):
        return "; ".join(_place(v) for v in value if v)
    if isinstance(value, dict):
        country = value.get("country")
        return _join(value.get("city") or value.get("name") or value.get("label") or value.get("displayName"),
                     _COUNTRY_CODES.get(str(country), country))
    return str(value or "")


def _swm(url: str) -> list[Job]:
    """SWM embeds publication records in a Vue attribute. Read fields without executing any JS."""
    page = get_text(url)
    block = re.search(r':job-items="(.*?)"', page, re.S)
    if not block:
        raise FetchError("SWM page has no job list")
    text = html_lib.unescape(block[1])
    starts = list(re.finditer(r"\bid:\s*(\d+),\s*status:\s*'([^']+)'", text))
    if not starts or len(starts) != text.count("jobAdTitle:"):
        raise FetchError("SWM job IDs and titles do not agree")
    jobs = []
    for i, start in enumerate(starts):
        row = text[start.end():starts[i + 1].start() if i + 1 < len(starts) else len(text)]
        title = re.search(r"jobAdTitle:\s*'((?:\\.|[^'\\])*)'", row)
        place = re.search(r"name:'Ort',.{0,300}?valueTranslations:\{\s*de:'([^']+)'", row, re.S)
        day = re.search(r"postingStartDate:\s*(\d{13})\b", row)
        if start[2] != "Published" or not title or not title[1].strip() or not place or not day:
            raise FetchError(f"Unexpected SWM listing {start[1]}")
        # The posting period begins at German midnight, not an exact publication hour.
        stamp = datetime.fromtimestamp(int(day[1]) / 1000, tz=timezone.utc)
        date = (stamp + timedelta(hours=2)).date().isoformat()
        jobs.append(Job(id=start[1], title=title[1].strip().replace("\\'", "'"), location=place[1],
                        url=f"{url}?id={start[1]}", posted=date))
    return jobs


def _factorial(url: str) -> list[Job]:
    """Factorial groups openings by city. The anchor contains only an Apply button."""
    page = get_text(url)
    cards = re.findall(r"<li\b([^>]*\bdata-job-postings-url=[^>]*)>(.*?)</li>", page, re.S)
    if not cards:
        # The job section with its filters, but no town to choose and no vacancy link: nothing is open right now.
        if re.search(r"""data-controller=['"]job-filters\b""", page) and not re.search(r"job-offer-item|/job_posting/|value=['\"]city:", page):
            return []
        raise FetchError("No Factorial job cards")
    jobs = []
    for tag, card in cards:
        attrs = dict(re.findall(r"""\bdata-([\w-]+)=['"]([^'"]*)['"]""", tag))
        link = html_lib.unescape(attrs.get("job-postings-url", ""))
        vacancy = re.fullmatch(re.escape(url.rstrip("/")) + r"/job_posting/[^/]+-(\d+)/?", link)
        title = re.search(r'<div class="[^"]*factorial__headingFontFamily[^"]*">(.*?)</div>', card, re.S)
        place = attrs.get("location-key", "").removeprefix("city:").replace("-", " ").title()
        if not vacancy or not title or not _plain(title[1]) or not place:
            raise FetchError("Incomplete Factorial job card")
        if attrs.get("is-remote") == "true":
            place = _join(place, "Remote")
        jobs.append(Job(id=vacancy[1], title=_plain(title[1]), url=link, location=place))
    return jobs


def _needle(url: str) -> list[Job]:
    """Needle uses identical spans for the city and the start date. Only take the globe field."""
    page = get_text(url)
    total = re.search(r"Open Positions \((\d+)\)", page.replace("<!-- -->", ""))
    path = re.escape(urlparse(url).path.rstrip("/"))
    cards = re.findall(rf'<a\b[^>]*href="{path}/([0-9a-f-]{{36}})"[^>]*>(.*?)</a>', page, re.S)
    if not total or int(total[1]) != len({key for key, _ in cards}):   # "Open Positions (0)" without links: none open
        raise FetchError("Needle job links disagree with the advertised count")
    jobs = {}
    for key, card in cards:
        title = re.search(r"<h4\b[^>]*>(.*?)</h4>", card, re.S)
        city = re.search(r'lucide-globe\b.*?</svg>\s*<span[^>]*>(.*?)</span>', card, re.S)
        if not title or not _plain(title[1]) or not city or not _plain(city[1]):
            raise FetchError("Incomplete Needle job card")
        jobs[key] = Job(id=key, title=_plain(title[1]), url=f"{url.rstrip('/')}/{key}", location=_plain(city[1]))
    return list(jobs.values())


def _kromberg(url: str) -> list[Job]:
    """The employer supplies a different signed relative link for each results page."""
    pages = [url]
    jobs = []
    for address in pages:
        page = get_text(address)
        for href in re.findall(r'href="(/jobs\?tx_jobapplications_frontend[^"]+)"', page):
            if not (number := re.search(r"%5Bpage%5D=(\d+)", href)) or int(number[1]) <= 1:
                continue
            link = urljoin(url, html_lib.unescape(href))
            if link not in pages:
                if len(pages) >= 10:
                    raise FetchError("Kromberg & Schubert pagination limit exceeded")
                pages.append(link)
        cards = re.findall(r'<a href="(/jobs/id/[^"]+)"[^>]*>(.*?)</a>', page, re.S)
        if not cards:
            raise FetchError("No Kromberg & Schubert job cards")
        for path, card in cards:
            title = re.search(r'class="jli-title">\s*([^<]+)', card)
            city = re.search(r'Standort:</span>\s*<span class="jli-info-value">(.*?)</span>', card, re.S)
            if not title or not city:
                raise FetchError("Incomplete Kromberg & Schubert job card")
            jobs.append(Job(id=path, title=_plain(title[1]), url=urljoin(url, path),
                            location=_plain(city[1]).replace("(DE)", "(Germany)")))
    return jobs


def _bending_spoons(url: str) -> list[Job]:
    """The public Next.js list includes events and advance registrations alongside open jobs."""
    data = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', get_text(url), re.S)
    if not data:
        raise FetchError("Missing Bending Spoons page data")
    try:
        props = json.loads(data[1])["props"]["pageProps"]
    except (ValueError, KeyError, TypeError) as error:
        raise FetchError("Invalid Bending Spoons page data") from error
    jobs = []
    for row in _rows(props, "list", "Bending Spoons"):
        title = (row.get("jobTitle") or "").strip()
        if not title or not row.get("status") or not isinstance(row.get("isEvent"), bool):
            raise FetchError("Incomplete Bending Spoons listing")
        if row["status"] != "active" or row["isEvent"] or title.lower().startswith("registration of interest"):
            continue
        key = str(row.get("id") or "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", key):
            raise FetchError("Missing or invalid Bending Spoons position ID")
        places = [office["title"] for office in _rows(row, "officeLocations", "Bending Spoons")]
        # A country's eligibility flag alone does not mean a position is fully remote.
        jobs.append(Job(id=key, title=title, url=urljoin(url, f"positions/{key}"),
                        location="; ".join(dict.fromkeys(places))))
    return jobs


def embedded(c: Company) -> list[Job]:
    """A page that carries its job list as JSON. {search} in the URL is replaced by each search
    term; `page_param` (e.g. "page") is added to step through result pages until one is empty.
    With `payload` (JSON text, {search} replaced too) the request is a POST, for job search APIs. `id_key` names
    the field with the job's id, and `link` builds its address from the fields ("https://x/{slug}-{id}.html"), for
    lists that give none."""
    template = c.require("url")
    if c.options.get("json_type") == "bending_spoons":
        return _bending_spoons(template)
    if c.options.get("json_type") == "swm":
        return _swm(template)
    if c.options.get("json_type") == "Joboffer":
        # Plone lists its public vacancies as direct children. Other "items" lists
        # contain navigation links. The effective date can be a 1969 placeholder.
        data = get_json(template)
        if not isinstance(data.get("items"), list):
            raise FetchError(f"No Plone items on {template}")
        return [Job(id=j["@id"], title=j["title"].strip(), url=j["@id"])
                for j in data["items"] if j.get("@type") == "Joboffer"
                and urlparse(j["@id"]).netloc == urlparse(template).netloc]
    key = str(c.options.get("json_key") or "jobs")
    page_param = c.options.get("page_param")
    max_pages = int(c.options.get("max_pages") or 10)
    payload = str(c.options.get("payload") or "")
    id_keys = (str(c.options["id_key"]),) if c.options.get("id_key") else _ID_KEYS
    link_form = str(c.options.get("link") or "")
    terms = [t for t in _search_terms(c) if t] if "{search}" in template + payload else [""]
    jobs: list[Job] = []
    answered = False
    for term in terms:
        url = template.replace("{search}", quote(term))
        seen_first: set[str] = set()
        start = len(jobs)
        for page in range(1, (max_pages if page_param else 1) + 1):
            page_url = url if page == 1 else f"{url}{'&' if '?' in url else '?'}{page_param}={page}"
            body = json.loads(payload.replace("{search}", json.dumps(term)[1:-1])) if payload else None
            text = request(page_url, payload=body).decode("utf-8", "replace") if body else get_text(page_url)
            items = embedded_jobs(text, key)
            answered = answered or bool(items) or _lists_nothing(text, key)
            ids = {str(_first(j, id_keys)) for j in items}
            if not items or ids <= seen_first:   # empty, or the site repeats its last page
                break
            seen_first = ids
            for j in items:
                link = re.sub(r"\{(\w+)\}", lambda m, j=j: quote(str(j.get(m[1]) or "")), link_form) or str(_first(j, _URL_KEYS))
                job_id = str(_first(j, id_keys) or link)
                if not job_id:
                    _left_out()
                    continue
                jobs.append(Job(
                    id=job_id,
                    title=str(_first(j, _TITLE_KEYS)).strip(),
                    url=urljoin(page_url, link) if link else page_url,
                    location=_place(_first(j, _LOCATION_KEYS)),
                    posted=str(j.get("displayDate") or j.get("postedDate") or j.get("datePosted") or j.get("onlineFrom") or ""),
                ))
        else:
            if page_param:
                _newest([j.id for j in jobs[start:]], term)
    if not answered:
        raise FetchError(f"No list {key!r} on {template} (the page changed)")
    return jobs


# --- Bundesagentur für Arbeit (Jobbörse): jobs of all German employers ------------------

AGENCY_API = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
AGENCY_HEADERS = {"X-API-Key": "jobboerse-jobsuche"}   # the public client id used by the Jobbörse web app


def agency_page(params: dict) -> tuple[list[dict], int]:
    data = get_json(f"{AGENCY_API}?{urlencode(params)}", headers=AGENCY_HEADERS)
    items, total = data.get("ergebnisliste") or data.get("stellenangebote"), data.get("maxErgebnisse")
    if not isinstance(items, list):
        # Without a hit the Agency leaves the list out and says maxErgebnisse = 0.
        if total is None or (params.get("page", 1) - 1) * params.get("size", 100) < int(total):
            _rows(data, "ergebnisliste", "The Agency")
        items = []
    return items, int(total or 0)


def agency_job(j: dict, term: str) -> Job | None:
    ref = str(j.get("referenznummer") or j.get("refnr") or "")
    if not ref:
        _left_out()
        return None
    places = []
    for loc in j.get("stellenlokationen") or [j.get("arbeitsort") or {}]:
        a = loc.get("adresse", loc) if isinstance(loc, dict) else {}
        land = str(a.get("land") or "")
        country = "Germany" if land.upper() in ("DEUTSCHLAND", "") else land.title()
        if a.get("ort"):
            places.append(f"{a['ort']}, {country}")
    return Job(
        id=ref,
        title=str(j.get("stellenangebotsTitel") or j.get("titel") or "").strip(),
        url=f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{ref}",
        location="; ".join(dict.fromkeys(places)),
        posted=str(j.get("datumErsteVeroeffentlichung") or ""),
        board_posted=str(j.get("aktuelleVeroeffentlichungsdatum") or ""),
        updated=str(j.get("modifikationsTimestamp") or ""),
        employer=str(j.get("firma") or j.get("arbeitgeber") or "").strip(),
        category=str(j.get("hauptberuf") or j.get("beruf") or ""),
        tags=term,
    )


def arbeitsagentur(c: Company) -> list[Job]:
    """Jobs of all employers in Germany from the Federal Employment Agency's Jobbörse, searched per
    word and limited to the last `published_days` days (newest jobs only; checked every round).
    Temp agencies and private recruiters are left out."""
    days = int(c.options.get("published_days") or 1)
    max_pages = int(c.options.get("max_pages") or 5)
    jobs: list[Job] = []
    base = {"veroeffentlichtseit": days, "size": 100, "zeitarbeit": "false", "pav": "false",
            **(c.options.get("params") or {})}
    searches = [(term, {**base, "was": term}) for term in _search_terms(c) if term]
    # Whole categories, without a word: 34 = internships and trainees. It finds what no word does
    # ("Praktikant Digitale Vermögensverwaltung": the search for "Praktikum" leaves it out).
    searches += [("", {**base, "angebotsart": kind}) for kind in c.options.get("offer_types") or []]
    for term, params in searches:
        for page in range(1, max_pages + 1):
            items, total = agency_page({**params, "page": page})
            jobs += [job for job in (agency_job(j, term) for j in items) if job]
            if len(items) < 100 or page * 100 >= total:
                break
        else:
            _gap(f"page limit reached: {max_pages * 100} of {total} jobs read for {term or 'a whole category'!r}")
    return jobs


# --- JOIN (join.com): common at German start-ups and small companies ----------------------

_JOIN_API = "https://join.com/candidate-api/graphql"
_JOIN_QUERY = ("query PublicJobsList($input: PublicJobsQueryInput!) { publicJobs(input: $input) { items { id idParam title createdAt "
               "workplaceType remoteType city { cityName countryName } country { name } } pageInfo { pageCount } } }")


def _join_job(base: str, j: dict) -> Job:
    city = j.get("city") or {}
    location = _join(city.get("cityName"), city.get("countryName")) if isinstance(city, dict) else str(city)
    if not location and isinstance(j.get("country"), dict):
        location = str(j["country"].get("name") or "")
    if "remote" in str(j.get("workplaceType") or j.get("remoteType") or "").lower():
        location = _join(location, "Remote")
    # Only the day: the hour is when the ad was written, not when it went online, so it says nothing about night postings.
    return Job(id=str(j["id"]), title=str(j["title"]).strip(), url=f"{base}/{j.get('idParam') or j['id']}", location=location,
               posted=str(j.get("createdAt") or "")[:10])


def join(c: Company) -> list[Job]:
    """A company's JOIN board, https://join.com/companies/NAME, read from the list its page asks for when a visitor
    turns the pages: 100 jobs a request, with dates (the page itself holds 5). That list wants the company's number,
    `company_id`; without it the page is read first. An empty list is checked on the page, which says if the board is gone."""
    slug = c.require("company")
    base = f"https://join.com/companies/{quote(slug)}"
    number, first = c.options.get("company_id"), None
    if not number:
        first = get_text(base)
        m = re.search(r'"company(?:Id)?"\s*:\s*(?:\{[^{}]*?"id"\s*:\s*)?(\d+)', first)
        number = m and m[1]
    jobs: list[Job] = []
    for page in range(1, 11) if number else ():
        data = post_json(_JOIN_API, {"operationName": "PublicJobsList", "query": _JOIN_QUERY, "variables": {
            "input": {"companyId": int(number), "paginationPage": {"page": page, "pageSize": 100}, "filters": {}}}})
        found = (data.get("data") or {}).get("publicJobs") or {}
        items = _rows(found, "items", "JOIN")
        for j in items:
            if j.get("id") and j.get("title"):
                jobs.append(_join_job(base, j))
            else:
                _left_out()
        if len(items) < 100 or page >= int((found.get("pageInfo") or {}).get("pageCount") or 0):
            break
    else:
        if number:
            _gap(f"page limit reached: {len(jobs)} jobs read")
    return jobs or _join_pages(base, first)


def _join_pages(base: str, first: str | None) -> list[Job]:
    """The jobs in the board's own pages, 5 each."""
    jobs: list[Job] = []
    seen: set[str] = set()
    for page in range(1, 11):
        text = first if page == 1 and first else get_text(base if page == 1 else f"{base}?page={page}")
        items = embedded_jobs(text, "items")
        if not items and not _lists_nothing(text, "items"):
            raise FetchError(f"No job list on {base} (page {page})")
        ids = {str(j.get("id")) for j in items}
        if not items or ids <= seen:      # empty, or the same jobs again: no more pages
            break
        seen |= ids
        for j in items:
            if not j.get("id") or not j.get("title"):
                _left_out()
                continue
            jobs.append(_join_job(base, j))
    else:
        _gap(f"page limit reached: {len(jobs)} jobs read")
    return jobs


# --- softgarden: very common in the German Mittelstand -----------------------------------

_SOFTGARDEN_ROW = re.compile(
    r'class="matchElement"\s+id="job_id_(\d+)"(.*?)(?=class="matchElement"|\Z)', re.S)


def softgarden_list(page: str, base: str) -> list[Job]:
    """Jobs in the older softgarden list page, https://NAME.softgarden.io/de/vacancies."""
    jobs = []
    for job_id, row in _SOFTGARDEN_ROW.findall(page):
        title = re.search(rf'href="[^"]*/job/{job_id}/[^"]*"[^>]*>(.*?)</a>', row, re.S)
        if not title:
            _left_out()
            continue
        places = [html_lib.unescape(p).strip(" ,\n\t\r") for p in re.findall(r'class="location-view-item">([^<]*)', row)]
        jobs.append(Job(
            id=job_id,
            title=" ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", title.group(1))).split()),
            url=f"{base}/job/{job_id}",
            location="; ".join(dict.fromkeys(p for p in places if p)),
        ))
    return jobs


def softgarden_feed(data: dict) -> list[Job]:
    """Jobs in the schema.org feed of newer softgarden career sites, https://HOST/jobs.feed.json."""
    jobs = []
    for entry in data.get("dataFeedElement") or []:
        j = entry.get("item") or {}
        link = str(j.get("url") or j.get("@id") or "").split("#")[0]
        number = re.search(r"/jobs?/(\d+)", link)
        if not link or not j.get("title"):
            _left_out()
            continue
        jobs.append(Job(
            id=number.group(1) if number else link,
            title=html_lib.unescape(str(j["title"])).strip(),
            url=link,
            location=posting_location(j),
            posted=str(j.get("datePosted") or ""),
        ))
    return jobs


def softgarden(c: Company) -> list[Job]:
    """`url` is the career site: https://NAME.softgarden.io, or any site with a /jobs.feed.json."""
    base = c.require("url").rstrip("/")
    if urlparse(base).netloc.endswith(".softgarden.io"):
        page = get_text(f"{base}/de/vacancies")
        if "matchContainer" not in page and "matchElement" not in page:
            raise FetchError(f"{base}/de/vacancies is not a softgarden job list (has the site moved?)")
        return softgarden_list(page, base)
    data = get_json(f"{base}/jobs.feed.json")
    if not isinstance(data, dict) or "dataFeedElement" not in data:
        raise FetchError(f"{base}/jobs.feed.json is not a softgarden job feed")
    return softgarden_feed(data)


# --- d.vinci ------------------------------------------------------------------------------

def dvinci(c: Company) -> list[Job]:
    """`url` is the career site, e.g. https://NAME.dvinci-hr.com. The list is a few MB and also holds
    recruiters' contact details: only the job's own fields are kept."""
    base = c.require("url").rstrip("/")
    data = get_json(f"{base}/jobPublication/list.json")
    if not isinstance(data, list):
        raise FetchError(f"{base}/jobPublication/list.json is not a d.vinci job list")
    jobs = []
    for j in data:
        opening = j.get("jobOpening") or {}
        places = [_join(p.get("name"), (p.get("country") or {}).get("name"))
                  for p in opening.get("locations") or [] if isinstance(p, dict)]
        # A board can switch its job pages off: then only the form's address is given ("…/jobs/12/apply").
        link = str(j.get("jobPublicationURL") or re.sub(r"/apply/?$", "", str(j.get("applicationFormURL") or "")))
        if not j.get("id") or not link:
            _left_out()
            continue
        jobs.append(Job(
            id=str(j["id"]),
            title=str(j.get("position") or j.get("pageTitle") or "").strip(),
            url=link,
            location="; ".join(places) or str(opening.get("location") or ""),
            posted=str(j.get("startDate") or ""),
        ))
    return jobs


# --- onlyfy (formerly Prescreen) -------------------------------------------------------------

ONLYFY_PAGES = 5   # 10 jobs per page, newest first


def onlyfy(c: Company) -> list[Job]:
    """`url` is https://NAME.onlyfy.jobs; each page embeds its ten jobs as JSON."""
    base = c.require("url").rstrip("/")
    jobs: list[Job] = []
    seen: set[str] = set()
    for page in range(1, int(c.options.get("max_pages") or ONLYFY_PAGES) + 1):
        text = get_text(f"{base}/de?page={page}")
        if page == 1 and "jobsData" not in text:
            raise FetchError(f"{base} has no onlyfy job list (has the site moved?)")
        items = [j for j in embedded_jobs(text, "data", need="jobAdUrl") if j.get("id")]
        ids = {str(j["id"]) for j in items}
        if not items or ids <= seen:
            break
        seen |= ids
        jobs += [Job(id=str(j["id"]), title=str(j.get("title") or "").strip(), url=str(j["jobAdUrl"]),
                     location=str(j.get("cityName") or ""), posted=str(j.get("publishedAt") or ""))
                 for j in items if j.get("jobAdUrl")]
        if len(items) < 10:
            break
    else:
        _newest(seen)
    return jobs


# --- Beesite "Global Jobboard" (Mercedes-Benz, Porsche, Commerzbank, Lufthansa, KfW, ...) --------

BEESITE_FIELDS = ["ID", "PositionID", "PositionTitle", "PositionURI", "PositionLocation.CountryName",
                  "PositionLocation.CityName", "PublicationStartDate"]


def beesite(c: Company) -> list[Job]:
    """`url` is the site's public search address; `codes` are its career-level codes for student jobs
    (they differ per employer). Newest first, 100 per request."""
    base = c.require("url")
    codes = [x for x in _as_list(c.options.get("codes")) if x]
    criteria = [{"CriterionName": "CareerLevel.Code", "CriterionValue": codes}] if codes else []
    size, jobs = 100, []
    for page in range(int(c.options.get("max_pages") or 5)):
        query = {"LanguageCode": "DE",
                 "SearchParameters": {"FirstItem": page * size + 1, "CountItem": size,
                                      "Sort": [{"Criterion": "PublicationStartDate", "Direction": "DESC"}],
                                      "MatchedObjectDescriptor": BEESITE_FIELDS},
                 "SearchCriteria": criteria}
        result = get_json(f"{base}?data={quote(json.dumps(query))}").get("SearchResult")
        items = _rows(result, "SearchResultItems", "Beesite")
        for item in items:
            j = item.get("MatchedObjectDescriptor") or {}
            if not j.get("PositionURI"):
                _left_out()
                continue
            places = [_join(p.get("CityName"), p.get("CountryName")) for p in j.get("PositionLocation") or []]
            jobs.append(Job(
                id=str(j.get("PositionID") or j.get("ID")),   # Mercedes posts one job under several IDs
                title=str(j.get("PositionTitle") or "").strip(),
                url=str(j["PositionURI"]),
                location="; ".join(dict.fromkeys(p for p in places if p)),
                posted=str(j.get("PublicationStartDate") or ""),
            ))
        if len(items) < size or (page + 1) * size >= int(result.get("SearchResultCountAll") or 0):
            break
    else:
        _newest([j.id for j in jobs])
    return jobs


# --- Arbeitnow: free public job API, Germany-focused, newest first, updated hourly -------------

def arbeitnow(c: Company) -> list[Job]:
    """The newest jobs of all companies on Arbeitnow (https://www.arbeitnow.com/api/job-board-api).
    Its terms ask not to abuse the free API: read only the newest pages, about once an hour."""
    max_pages = int(c.options.get("max_pages") or 2)
    jobs: list[Job] = []
    for page in range(1, max_pages + 1):
        data = get_json(f"https://www.arbeitnow.com/api/job-board-api?page={page}")
        for j in _rows(data, "data", "Arbeitnow"):
            slug = str(j.get("slug") or j.get("url") or "")
            if not slug:
                _left_out()
                continue
            location = str(j.get("location") or "")
            if j.get("remote") and "remote" not in location.lower():
                location = _join(location, "Remote")
            created = j.get("created_at")
            jobs.append(Job(
                id=slug,
                title=str(j.get("title") or "").strip(),
                url=str(j.get("url") or f"https://www.arbeitnow.com/view/{slug}"),
                location=location,
                board_posted=datetime.fromtimestamp(created, tz=timezone.utc).isoformat()
                if isinstance(created, (int, float)) else "",
                employer=str(j.get("company_name") or "").strip(),
                ad=str(j.get("description") or ""),
            ))
        if not (data.get("links") or {}).get("next"):
            break
    else:
        _newest([j.id for j in jobs])
    return jobs


# --- Location of a single job, read from its own page (for sources that list none) ---------

_LOCATION_LABEL = re.compile(
    r"\b(?:Location\(s\)|(?:Locations?|Job location|Standorte?|Arbeitsort|Einsatzort|Dienstort|Lieu)\b)(?: der Stelle| of the job)?\s*(:?)\s*"
    r"([^<>|\n]{3,120}?)(?=\s{2,}|\s(?:Job ID|Job Family|Company|Organization|Unternehmen|Bereich|Department)\b|$)",
    re.IGNORECASE)


# Words of a search form next to such a label are no place: "Nach Standort suchen" (Fraunhofer) and
# "Search by Location  Clear" (Nordex, a job in Spain) were alerted as places (2026-12-24).
_FORM_WORDS = re.compile(r"(?:\W|\b(?:suchen?|search|find(?:en)?|clear|reset|zurucksetzen|select|auswahlen|wahlen|andern|change|filter\w*|"
                         r"show|anzeigen|more|mehr|less|weniger|options?|optionen|all|alle|jobs?|by|nach|locations?|standorte?)\b)+")


# What follows "Standort" is often the rest of a sentence or a menu ("Standorte und Divisionen", "Location  Join our Talent
# Network", "am Standort Köln für einen Zeitraum von 6 Monaten"): 72 jobs had such a place (2026-12-26).
_BEFORE_PLACE = re.compile(r"(?:(?:ist|is|are|sind|befindet sich|located|in|at)\b\s*)+")
_SENTENCE = re.compile(r"\b(?:wir|uns|unser\w*|sie|ihre?[mnrs]?|du|dich|dir|deine?\w*|join|submit|apply|only|we|our|us|you|your|the|this|that|as|for|fur|eine?[mnrs]?|mit|with|sich|ist|is|"
                       r"sind|are|werden|wird|will|bieten|haben|has|have|und idealerweise|und im|sowie|zum|zur|ab)\b")
_NO_TOWN = re.compile(r"(?:search|nach|unterstutzung|about|prepare|afficher|a propos|carriere|gekommen|req id|job id)\b")
# A menu entry or a field's name that stood next to "Standorte" (EDEKA IT "Energiemanagement", Apple "Teams", EY "Gehalt", 2026-12-28).
_MENU_WORDS = re.compile(r"(?:teams?|products?|produkte?|studierende|schuler\w*|\w*management|gehalt|salary|typ|type|state|tout|reinitialiser|"
                         r"mein \w+|.*\bfaqs?|contact forms?|kontaktformular\w*|(?:messen|engagement|events?) (?:&|und|and) \w+)")
_SMALL_WORDS = re.compile(r"(?:nahe|an|am|im|in|der|den|dem|die|bei|ob|vor|auf|und|and|oder|or|de|del|della|di|da|do|la|le|les|sur|sous|en|et|upon|on|near|of|"
                          r"remote|hybrid|home|office|homeoffice|deutschlandweit|bundesweit|europaweit|v\.?\s?d\.?|a\.?\s?[dm]\.?)")


def _as_place(text: str, labelled: bool) -> str:
    """The place in what follows a label; "" for a sentence or a menu. Without a colon (`labelled`) every word must look like a name."""
    text = re.sub(r"\s+", " ", text).split(" . ")[0].strip(" -,:")
    text = text[_BEFORE_PLACE.match(text).end():] if _BEFORE_PLACE.match(text) else text
    if m := next((m for m in _SENTENCE.finditer(text.lower().replace("ü", "u")) if not text[m.start():m.end()].isupper()), None):   # "US" is a country
        text = text[:m.start()]
    if not labelled:
        for m in re.finditer(r"[^\s,/]+", text):
            if m[0][0].islower() and not _SMALL_WORDS.fullmatch(m[0]):
                text = text[:m.start()]
                break
    words = text.strip(" -,:./").split(" ")
    while words and words[-1][:1].islower() and not re.match(r"remote|hybrid|\w+weit$|homeoffice|office", words[-1]):
        words.pop()                                      # "Mönchengladbach und"
    text = " ".join(words).strip(" -,:./")
    if text and not (text[0].isupper() or text[0].isdigit() or re.match(r"remote|\w+weit\b", text)) or _NO_TOWN.match(fold(text)) or _MENU_WORDS.fullmatch(fold(text)):
        return ""
    return text


def is_place(text: str) -> bool:
    """Not a sentence or a menu that was taken for a place before 2026-12-28."""
    return _as_place(text, True) == text.strip(" -,:./")


# Job pages are read as HTML: some sites (Workday) answer an "Accept: application/json" request
# for a page with a small redirect stub instead.
_HTML = {"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8"}


def _is_posting(item: object) -> bool:
    """A schema.org JobPosting, also when the page leaves out its @type (Workday does)."""
    return isinstance(item, dict) and ("JobPosting" in str(item.get("@type"))
                                       or ("title" in item and ("datePosted" in item or "jobLocation" in item)))


def posting_location(item: dict) -> str:
    """The places in a schema.org JobPosting."""
    places = item.get("jobLocation") or []
    found = []
    for pl in places if isinstance(places, list) else [places]:
        address = pl.get("address") if isinstance(pl, dict) else None
        for addr in address if isinstance(address, list) else [address]:
            if not isinstance(addr, dict):
                continue
            # Rheinmetall gives each part as a list: ["Kassel"], ["Germany"].
            addr = {k: ", ".join(str(x) for x in v if isinstance(x, str) and x) if isinstance(v, list) else v for k, v in addr.items()}
            country = addr.get("addressCountry")
            country = country.get("name") if isinstance(country, dict) else country
            country = _COUNTRY_CODES.get(str(country).strip().upper(), country)   # BITE writes "de"
            found.append(_join(addr.get("addressLocality"), addr.get("addressRegion"), country))
    return "; ".join(dict.fromkeys(f for f in found if f))


def page_location(url: str) -> str:
    """Where a job is, read from its own page: schema.org JobPosting data, else a "Location:" label."""
    page, item = _job_page(url)
    return _location_on(page, item, "" if item else _detail_fields(url, page).get("location", ""))


def page_facts(url: str) -> tuple[str, str]:
    """(place, posting date) of a job from its own page, in one request; "" for what it doesn't say."""
    page, item = _job_page(url)
    rough = {} if item else _detail_fields(url, page)
    return _location_on(page, item, rough.get("location", "")), str((item or {}).get("datePosted") or "") or rough.get("posted", "")


def _location_on(page: str, item: dict | None, rough: str = "") -> str:
    """The page's data, else a label with a colon ("Arbeitsort: München"), else `rough` (what the address says), else
    "am Standort Köln" in a sentence."""
    found = posting_location(item)
    if found:
        return found
    # Visible text only: scripts and styles often contain words like "location".
    visible = re.sub(r"<(script|style|noscript)\b.*?</\1>", " ", page, flags=re.S | re.I)
    visible = html_lib.unescape(re.sub(r"<[^>]+>", "  ", visible))
    if not item and _CLOSED.search(visible):   # what else it says is about other jobs
        return rough
    loose = ""
    for m in _LOCATION_LABEL.finditer(visible):
        value = re.sub(r"\s+", " ", m.group(2)).strip(" -,:")
        if re.search(r"[=;{}()]|https?:", value) or not re.match(r"\w", value):   # code, a link or a sentence's end
            continue
        if value.islower() and "remote" not in value:   # "type" (ANDRITZ): a place has a capital letter
            continue
        value = _as_place(value, bool(m[1]))
        if len(value) < 3 or _FORM_WORDS.fullmatch(fold(value)):
            continue
        if m[1]:
            return value
        if re.match(r"(?:Standorte|Locations)\b", m[0], re.I):   # a menu of towns: "Standorte  Augsburg  Berlin ..." (CHECK24)
            continue
        loose = loose or value
    return rough or loose


_PRIVACY = re.compile(r"[^.!?]*(personal data|personenbezogen|datenschutz|data protection|privacy|gdpr|dsgvo"
                      r"|donnees personnelles|cookies?)[^.!?]*[.!?]?", re.I)


def page_description(url: str) -> str:
    """The job's own description, read from its page: schema.org JobPosting data, else the page's
    summary (meta description). Menus and footers are not read: they name fields on every page.
    Sentences about data protection are dropped ("we process your personal data")."""
    page, item = _job_page(url)
    text = " ".join(str(item.get(k) or "") for k in ("description", "qualifications", "responsibilities",
                                                     "skills", "occupationalCategory", "industry")).strip()
    if not text:
        m = re.search(r'<meta[^>]+(?:name|property)="(?:og:)?description"[^>]+content="([^"]*)"', page, re.I)
        text = m.group(1) if m else ""
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", html_lib.unescape(text)))
    return re.sub(r"\s+", " ", _PRIVACY.sub(" ", text)).strip()[:3000]


def page_degree(url: str) -> str:
    """The words with which the ad on a job's own page accepts a comparable degree (degree.quote), "" if it doesn't."""
    page, item = _job_page(url)
    text = " ".join(str(item.get(k) or "") for k in ("description", "qualifications", "responsibilities", "skills", "educationRequirements", "experienceRequirements"))
    if len(plain(text)) < 400:     # no data about the job, or only a summary: what the page shows
        text = re.sub(r"<(script|style|nav|header|footer)\b.*?</\1>", " ", page, flags=re.S | re.I)
        if len(plain(text)) < 400:     # the text waits in a script
            text = page
    return degree_quote(text)


# --- Any other page: collect links that look like job postings ------------

DEFAULT_LINK_PATTERN = (
    r"/(jobs?|careers?|positions?|openings?|opportunit(y|ies)|vacanc(y|ies)|requisitions?|roles?)"
    r"/[^/?#]+"
)


class _LinkCollector(HTMLParser):
    """The links of a page with their text. With `title_class`, only the text of the elements inside the link
    whose class matches it: cards that glue department, title and place together ("ServiceTeamleiter"). With
    `place_class`, `places` holds the texts of such elements in or after each link, by the link's number."""

    def __init__(self, title_class: str = "", place_class: str = "", text_attribute: str = "class") -> None:
        super().__init__(convert_charrefs=True)
        self._text_attribute = text_attribute
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []
        self._class = re.compile(title_class) if title_class else None
        self._named: list[str] = []
        self._inside: tuple[str, int] | None = None   # the tag being read, and how many of its kind are open
        self._place_class = re.compile(place_class) if place_class else None
        self._place_tag = ""
        self.places: dict[int, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._place_class and self._place_class.search(dict(attrs).get(self._text_attribute) or ""):
            self._place_tag = tag
            self.places.setdefault(len(self.links) - (self._href is None), []).append("")
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text, self._named, self._inside = [], [], None
        elif self._class and self._href is not None:
            if self._inside:
                if tag == self._inside[0]:
                    self._inside = (tag, self._inside[1] + 1)
            elif self._class.search(dict(attrs).get(self._text_attribute) or ""):
                self._inside = (tag, 1)
                self._named.append(" ")

    def handle_data(self, data: str) -> None:
        if self._place_tag:
            self.places[max(self.places)][-1] += data
        if self._href is not None:
            self._text.append(data)
            if self._inside:
                self._named.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == self._place_tag:
            self._place_tag = ""
        if self._inside and tag == self._inside[0]:
            self._inside = (tag, self._inside[1] - 1) if self._inside[1] > 1 else None
        if tag == "a" and self._href is not None:
            # A link without that class keeps its whole text: an untidy title is better than none.
            self.links.append((self._href, " ".join("".join(self._named).split()) or " ".join("".join(self._text).split())))
            self._href = None


_LINK_LOCATION = re.compile(r"\s+(?:Location|Standort|Ort|Lieu)\s*:\s*(.+?)(?:\s+(?:Category|Kategorie|Bereich|Job ID)\s*:.*)?$",
                            re.IGNORECASE)


def _item_list(page: str) -> list[str]:
    """The addresses of a schema.org ItemList in a page (BWI: every open job, while the page shows links to 15)."""
    found: list[str] = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(block.strip(), strict=False)
        except ValueError:
            continue
        for item in data if isinstance(data, list) else [data]:
            entity = (item.get("mainEntity") if isinstance(item.get("mainEntity"), dict) else item) if isinstance(item, dict) else {}
            if entity.get("@type") == "ItemList" and isinstance(entity.get("itemListElement"), list):
                found += [str(e["url"]) for e in entity["itemListElement"] if isinstance(e, dict) and e.get("url")]
    return found


def html_links(page_url: str, html: str, pattern: str | None, title_class: str = "", place_class: str = "",
               place_before: bool = False, text_attribute: str = "class") -> list[Job]:
    regex = re.compile(pattern or DEFAULT_LINK_PATTERN, re.IGNORECASE)
    collector = _LinkCollector(title_class, place_class, text_attribute)
    if re.match(r"\s*(<\?xml[^>]*>\s*)*<urlset", html.lstrip("\ufeff")):   # a sitemap: addresses without text
        collector.links = [(html_lib.unescape(u.strip()), "") for u in re.findall(r"<loc>(.*?)</loc>", html, re.S)]
    elif "title" in regex.groupindex and (listed := _item_list(html)):
        collector.links = [(u, "") for u in listed]
    else:
        collector.feed(html)
    base = page_url.split("#")[0].rstrip("/")
    jobs: dict[str, Job] = {}
    for number, (href, text) in enumerate(collector.links):
        if not href or href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(page_url, href).split("#")[0]
        if not absolute.startswith("http") or absolute.rstrip("/") == base:
            continue
        found = regex.search(absolute)
        if not found:
            continue
        # In a sitemap or an item list the address names the job; the pattern says where: ".../job/[^/]+/(?P<title>[^/]+)/\\d+".
        named = found["title"] if "title" in regex.groupindex else ""
        title = text.strip("\ufeff ") or " ".join(re.sub(r"[-_]", " ", unquote(named) or absolute.rstrip("/").rsplit("/", 1)[-1]).split())
        # fortiss puts the thesis label outside the link, but also in its URL.
        if "kind" in regex.groupindex and (kind := found["kind"]) and fold(kind) not in fold(title):
            title = f"{kind.capitalize()} – {title}"
        location = "; ".join(dict.fromkeys(p for x in collector.places.get(number - place_before, []) if (p := " ".join(x.split()))))
        if not location and "place" in regex.groupindex and found["place"]:   # ".../dusseldorf/north-rhine-westphalia/germany"
            location = ", ".join(re.sub(r"[-_]", " ", unquote(x)).title() for x in found["place"].split("/"))
        m = _LINK_LOCATION.search(title)
        if m:   # "Intern X Location: Ghent, Belgium Category: R&D" -> title + location
            location = m.group(1).strip()
            title = title[:m.start()].strip()
        # A renamed sitemap slug can still point to the same vacancy.
        key = (found["id"] or absolute) if "id" in regex.groupindex else absolute
        if key not in jobs or (text and not jobs[key].title):
            jobs[key] = Job(id=key, title=title[:200], url=absolute, location=location)
    return list(jobs.values())


_LOGIN_TITLE = re.compile(r"<title[^>]*>[^<]*\b(?:log ?in|sign ?in|anmelden|anmeldung|einloggen)\b", re.IGNORECASE)


def _no_result_page(page: str) -> str:
    """Why a search page without job links is no answer to the search; "" if it may just have found nothing."""
    if _LOGIN_TITLE.search(page):
        return "it asks for a login"
    return "" if re.search(r"<a\s|<loc>|<urlset", page, re.IGNORECASE) else "it has no links at all"


def _united_internet(url: str, page: str) -> list[Job]:
    """All brands share a list. Validate the whole page before excluding the IONOS board."""
    total = re.search(r"Es wurden\s+(\d+)\s+Ergebnisse gefunden", page)
    if not total:
        raise FetchError("United Internet did not report its result count")
    cards = re.findall(
        r'<a\b[^>]*href="(/jobs-karriere/stellenangebot/((?:sf-)?\d+)-[^"/]+/)"[^>]*>(.*?)</a>',
        page, re.S | re.I,
    )
    if len({key for _, key, _ in cards}) != int(total[1]):
        raise FetchError(f"United Internet expected {total[1]} distinct job cards, found {len(cards)} links")
    jobs = []
    for path, key, card in cards:
        # The title occurs twice (mobile and desktop). Locations can name several cities.
        title = re.search(r'<div class="joboffer-title[^"]*">(.*?)</div>', card, re.S)
        company = re.search(r'fa-building"></i>(.*?)</div>', card, re.S)
        place = re.search(r'fa-map-marker-alt"></i>(.*?)</div>', card, re.S)
        if not title or not company or not place or not all(_plain(m[1]) for m in (title, company, place)):
            raise FetchError(f"Incomplete United Internet job card {key}")
        employer = _plain(company[1])
        if employer != "IONOS SE":
            jobs.append(Job(id=key, title=_plain(title[1]), url=urljoin(url, path),
                            location=_plain(place[1]), employer=employer))
    return jobs


def _schindler(address: str, text: str, pattern: str) -> list[Job]:
    # Each row links to the same job twice (desktop and mobile). The city follows
    # the second link. Associate it with the row, not with the preceding anchor.
    jobs = []
    for row in re.findall(r'<tr class="data-row"[^>]*>(.*?)</tr>', text, re.S):
        found = html_links(address, row, pattern)
        place = re.search(r'<span class="jobLocation">(.*?)</span>', row, re.S)
        posted = re.search(r'<span class="jobDate">(.*?)</span>', row, re.S)
        if len(found) != 1 or not place:
            raise FetchError("Incomplete Schindler job row")
        try:
            day = datetime.strptime(_plain(posted[1]), "%b %d, %Y").date().isoformat() if posted else ""
        except ValueError:
            day = ""
        city = re.sub(r", DE$", ", Germany", _plain(place[1]))
        jobs.append(replace(found[0], location=city, posted=day))
    if len(jobs) != len(html_links(address, text, pattern)):
        raise FetchError("Schindler row count disagrees with job links")
    return jobs


def _vacancy_sitemap(c: Company) -> list[Job]:
    """The public sitemap contains every vacancy, even when search repeats page one."""
    root = c.require("url")
    pattern = re.compile(c.require("link_pattern"))
    jobs = {}

    def read(address: str) -> ElementTree.Element:
        try:
            return ElementTree.fromstring(get_text(address))
        except ElementTree.ParseError as exc:
            raise FetchError("Malformed vacancy sitemap") from exc

    index = read(root)
    maps = [index]
    if index.tag.rsplit("}", 1)[-1] == "sitemapindex":
        urls = [(e.findtext("{*}loc") or "").strip() for e in index.findall("{*}sitemap")]
        prefix = re.escape(root.rsplit("/", 1)[0])
        if not 1 <= len(urls) <= 8 or any(not re.fullmatch(prefix + r"/sitemap[0-9]+\.xml", u) for u in urls):
            raise FetchError("Unexpected sitemap index links")
        maps = [read(u) for u in dict.fromkeys(urls)]
    for sitemap in maps:
        if sitemap.tag.rsplit("}", 1)[-1] != "urlset":
            raise FetchError("No vacancy list in sitemap")
        for entry in sitemap.findall("{*}url"):
            url = (entry.findtext("{*}loc") or "").strip()
            if not url:
                raise FetchError("Missing address in sitemap")
            found = pattern.fullmatch(url)
            if not found:
                if re.search(r"/(?:job/|jobs/jbr)[^/]+", url):
                    raise FetchError("Unexpected job address in sitemap")
                continue
            title = " ".join(re.sub("[-_]", " ", unquote(found["title"])).split())
            jobs.setdefault(found["id"], Job(id=found["id"], title=title, url=url))
    if not jobs:
        raise FetchError("No job links in vacancy sitemap")
    return list(jobs.values())


def _tuv_rheinland(c: Company) -> list[Job]:
    """The visible first page can be newer than the sitemap. Both use the same vacancy IDs."""
    front = c.require("careers_url")
    pattern = c.require("link_pattern")
    page = get_text(front)
    recent = html_links(front, page, pattern, title_class=r"\btext-primary\b", place_class=r"^lg:hidden$")
    total = re.search(r"Mehr laden\s*\((\d+) von (\d+)\)", page)
    if not recent or (total and len(recent) != int(total[1])):
        raise FetchError("TÜV Rheinland search page is missing job cards")
    sitemap = c.require("url")
    listed = html_links(sitemap, get_text(sitemap), pattern)
    if not listed:
        raise FetchError("TÜV Rheinland sitemap has no vacancies")
    jobs = {j.id: replace(j, location=j.location.rstrip(" |")) for j in recent}
    for job in listed:
        jobs.setdefault(job.id, job)
    if total and len(jobs) != int(total[2]):
        _gap(f"TÜV Rheinland lists {total[2]} results, found {len(jobs)} IDs on the first page and sitemap")
    return list(jobs.values())


def html(c: Company) -> list[Job]:
    """Read job links from a page. A {search} in the URL is replaced by each search term in turn,
    e.g. https://jobs.example.com/search/?q={search}&sortColumn=referencedate&sortDirection=desc
    The page can also be a sitemap; then `link_pattern` names the job's title in the address (?P<title>...)."""
    template = c.require("url")
    if c.options.get("format") == "vacancy_sitemap":
        return _vacancy_sitemap(c)
    if c.options.get("format") == "united_internet":
        return _united_internet(template, get_text(template))
    if c.options.get("format") == "tuv_rheinland":
        return _tuv_rheinland(c)
    if c.options.get("format") == "factorial":
        return _factorial(template)
    if c.options.get("format") == "needle":
        return _needle(template)
    if c.options.get("format") == "kromberg":
        return _kromberg(template)
    pattern = c.options.get("link_pattern")
    if "{search}" in template:
        terms = c.options.get("search") or []
        terms = [terms] if isinstance(terms, str) else list(terms)
        if not terms:
            raise ConfigError(f'Company "{c.name}" has {{search}} in its url but no search terms')
        urls = [template.replace("{search}", quote(str(t))) for t in terms]
    else:
        urls = [template]
    jobs: list[Job] = []
    no_answer: list[str] = []
    # A list in pages (Avature: always 6 jobs a page): `page_param` is the site's offset parameter.
    # Where it is a page number (Diehl, Apple), `first_page` is the number of the first page.
    param, size, first = c.options.get("page_param"), int(c.options.get("page_size") or 6), c.options.get("first_page")
    for url in urls:
        seen: set[str] = set()
        for page in range(int(c.options.get("max_pages") or 10) if param else 1):
            address = f"{url}{'&' if '?' in url else '?'}{param}={page * size if first is None else int(first) + page}" if page else url
            try:
                # The page, not its data: KIT, DKFZ, Krones and Köln answered with JSON from 23 December 2026 on.
                text = get_text(address, headers=_HTML)
            except FetchError as e:
                if page and "HTTP 404" in str(e):   # past the last page (Diehl)
                    break
                raise
            if c.options.get("format") == "schindler":
                found = _schindler(address, text, c.require("link_pattern"))
            else:
                found = html_links(address, text, pattern, str(c.options.get("title_class") or ""),
                                   str(c.options.get("place_class") or ""), c.options.get("place_before") is True,
                                   str(c.options.get("text_attribute") or "class"))
            if c.options.get("count_pattern"):
                total = re.search(c.require("count_pattern"), text)
                if not total or len(found) != int(total[1]):
                    raise FetchError(f"Job count disagrees with {len(found)} links at {address}")
            if not found and (why := _no_result_page(text)):
                no_answer.append(f"{address}: {why}")
            jobs += [j for j in found if j.id not in seen]
            if len(found) < size or seen.issuperset(j.id for j in found):   # the last page, or the same again
                break
            seen.update(j.id for j in found)
        else:
            if param:
                _gap(f"page limit reached: {len(seen)} jobs read from {url}")
    # Some sites wrap a whole job card in its link: `title_end` cuts the title where the card's other
    # text starts (CHECK24: "<title> Teilen <unit> <city> Was Du mitbringst ..."). `location` names the
    # place of every job, for sites whose jobs are all in one country. `title_class` reads the title from the
    # elements of the card with that class (Grimme), `place_class` its places (ServiceNow); `place_before = true`: they stand before each link (Saab).
    end = c.options.get("title_end")
    place = str(c.options.get("location") or "")
    if end or place:
        jobs = [replace(j, title=re.split(str(end), j.title, maxsplit=1)[0].strip() if end else j.title,
                        location=j.location or place) for j in jobs]
    if no_answer and jobs:
        _gap(f"{len(no_answer)} of its pages had no search results, e.g. {no_answer[0]}")
    elif len(no_answer) >= len(urls) and "{search}" in template:
        raise FetchError(f"No search results on {no_answer[0]}")
    if not jobs and "{search}" not in template:
        raise FetchError(
            f"No job links found on {template}. The page may load its jobs with JavaScript: "
            f"try `jobwatcher detect {template}`, or set link_pattern for this company."
        )
    return jobs


# --- EURES: the EU's own job portal (public employment services of 31 countries) -------------------

EURES_API = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"
EURES_JOB = "https://europa.eu/eures/portal/jv-se/jv-details/{id}?lang=en"
# Germany is left out by default: nearly all its EURES jobs come from the Federal Employment Agency,
# which is read directly (type "arbeitsagentur").
EURES_COUNTRIES = ["at", "be", "bg", "hr", "cy", "cz", "dk", "ee", "fi", "fr", "gr", "hu", "ie", "is", "it",
                   "lv", "li", "lt", "lu", "mt", "nl", "no", "pl", "pt", "ro", "sk", "si", "es", "se", "ch"]
COUNTRY_NAMES = {"at": "Austria", "be": "Belgium", "bg": "Bulgaria", "hr": "Croatia", "cy": "Cyprus",
                 "cz": "Czechia", "dk": "Denmark", "ee": "Estonia", "fi": "Finland", "fr": "France",
                 "de": "Germany", "gr": "Greece", "el": "Greece", "hu": "Hungary", "ie": "Ireland",
                 "is": "Iceland", "it": "Italy", "lv": "Latvia", "li": "Liechtenstein", "lt": "Lithuania",
                 "lu": "Luxembourg", "mt": "Malta", "nl": "Netherlands", "no": "Norway", "pl": "Poland",
                 "pt": "Portugal", "ro": "Romania", "sk": "Slovakia", "si": "Slovenia", "es": "Spain",
                 "se": "Sweden", "ch": "Switzerland"}


def eures(c: Company) -> list[Job]:
    """Search words in job titles, newest first, in `countries` (default: the EU/EEA and Switzerland
    without Germany). EURES re-dates old jobs when they are edited, so only jobs created in the last
    `published_days` count. The description is kept as the job's category, so a generic title
    ("Internship") can still match on its field. Its robots.txt asks for 10 s between requests."""
    countries = [x for x in _as_list(c.options.get("countries")) if x] or EURES_COUNTRIES
    days = float(c.options.get("published_days") or 3)
    newest = datetime.now(timezone.utc).timestamp() * 1000 - days * 86_400_000
    jobs: dict[str, Job] = {}
    for term in [t for t in _search_terms(c) if t]:
        payload = {"resultsPerPage": 50, "page": 1, "sortSearch": "MOST_RECENT",
                   "keywords": [{"keyword": term, "specificSearchCode": "TITLE"}],
                   "publicationPeriod": "LAST_WEEK" if days > 1 else "LAST_DAY",
                   "occupationUris": [], "skillUris": [], "requiredExperienceCodes": [],
                   "positionScheduleCodes": [], "sectorCodes": [], "educationAndQualificationLevelCodes": [],
                   "positionOfferingCodes": [], "locationCodes": countries, "euresFlagCodes": [],
                   "otherBenefitsCodes": [], "requiredLanguages": [], "minNumberPost": None,
                   "sessionId": "jobwatcher"}
        data = post_json(EURES_API, payload)
        if not isinstance(data, dict) or "jvs" not in data:
            raise FetchError("EURES answered without a job list (has the search moved?)")
        if len(data["jvs"] or []) >= payload["resultsPerPage"]:
            _newest([str(j.get("id") or "") for j in data["jvs"]], term)
        for j in data.get("jvs") or []:
            jid, created = str(j.get("id") or ""), j.get("creationDate")
            try:
                created = float(created)
            except (TypeError, ValueError):
                created = None
            if not jid or jid in jobs or (created is not None and created < newest):
                continue
            places = []
            for country in j.get("locationMap") or {}:
                name = COUNTRY_NAMES.get(str(country).lower(), str(country))
                if name not in places:
                    places.append(name)
            employer = j.get("employer")
            if isinstance(employer, dict):
                employer = employer.get("name") or ""
            description = re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", str(j.get("description") or ""))))
            jobs[jid] = Job(id=jid, title=str(j.get("title") or "").strip(), url=EURES_JOB.format(id=jid),
                            location=", ".join(places),
                            board_posted=datetime.fromtimestamp(created / 1000, tz=timezone.utc).isoformat()
                            if created else "",
                            employer="" if re.fullmatch(r"(?i)\s*(none|null|n/?a|non renseign\w*|not specified|"
                                                        r"nicht angegeben|onbekend|-)?\s*", str(employer or ""))
                            else str(employer),
                            category=description[:600], tags=term)
    return list(jobs.values())


# --- Deel job boards (Klarna, ...): https://jobs.deel.com/NAME ------------------------------------

def deel(c: Company) -> list[Job]:
    """`url` is https://jobs.deel.com/NAME. The page carries every open job as JSON ("jobPostings");
    robots.txt allows the pages (only /api/ is disallowed). One request per check."""
    base = c.require("url").rstrip("/")
    items = embedded_jobs(get_text(base), "jobPostings", need="title")
    if not items:
        raise FetchError(f"{base} has no Deel job list (has the board moved?)")
    jobs = []
    for j in items:
        places = []
        for loc in (j.get("job") or {}).get("jobLocations") or []:
            where = loc.get("location") or {} if isinstance(loc, dict) else {}
            country = (where.get("country") or {}).get("name") if isinstance(where.get("country"), dict) else ""
            place = ", ".join(x for x in (str(where.get("name") or ""), str(country or "")) if x)
            if place and place not in places:
                places.append(place)
        if str((j.get("job") or {}).get("workArrangementEnum") or "").upper() == "REMOTE":
            places.append("Remote")
        jobs.append(Job(id=str(j["id"]), title=str(j.get("title") or "").strip(),
                        url=f"{base}/job-details/{j['id']}/overview", location="; ".join(places),
                        posted=str(j.get("createdAt") or "")))
    return jobs


# --- Jibe (iCIMS career sites: Booking.com, ...) ---------------------------------

JIBE_PAGES = 5


def jibe(c: Company) -> list[Job]:
    """`url` is the site's job list, e.g. https://jobs.booking.com/booking/jobs; a job opens at
    `url`/<slug>. The site's own /api/jobs lists the newest first, 10 per page."""
    base = c.require("url").rstrip("/")
    parts = urlparse(base)
    api = f"{parts.scheme}://{parts.netloc}/api/jobs"
    extra = str(c.options.get("params") or "")
    jobs: list[Job] = []
    for page in range(1, int(c.options.get("max_pages") or JIBE_PAGES) + 1):
        data = get_json(f"{api}?page={page}&sortBy=posted_date&descending=true&internal=false"
                        + (f"&{extra}" if extra else ""))
        if not isinstance(data, dict) or "jobs" not in data:
            raise FetchError(f"{api} is not a Jibe job list (has the site moved?)")
        items = [j.get("data") or {} for j in data.get("jobs") or []]
        for d in items:
            slug = str(d.get("slug") or d.get("req_id") or "")
            if not slug:
                _left_out()
                continue
            place = str(d.get("full_location") or "") or ", ".join(
                str(d[k]) for k in ("city", "state", "country") if d.get(k))
            jobs.append(Job(id=slug, title=str(d.get("title") or "").strip(), url=f"{base}/{slug}",
                            location=place, posted=str(d.get("posted_date") or "")))
        if len(items) < 10 or page * 10 >= int(data.get("totalCount") or 0):
            break
    else:
        _newest([j.id for j in jobs])
    return jobs


def bsh(c: Company) -> list[Job]:
    """BSH's German list includes dates and locations, saving a visit to each posting."""
    url = c.require("url")
    jobs = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", get_text(url), re.I | re.S):
        link = re.search(r'href="(/(\d+)-[^"/]+/de/job\.html)"[^>]*>(.*?)</a>', row, re.S)
        if not link:
            continue
        places = re.findall(r'<span\b[^>]*\btitle="([^"]+)"', row)
        date = re.search(r'index-job-portal-valid-from"[^>]*>\s*(\d{2})\.(\d{2})\.(\d{4})', row)
        jobs.append(Job(id=link[2], url=urljoin(url, link[1]),
                        title=html_lib.unescape(re.sub(r"<[^>]+>", "", link[3])).strip(),
                        location=html_lib.unescape("; ".join(dict.fromkeys(places))),
                        posted=f"{date[3]}-{date[2]}-{date[1]}" if date else ""))
    if not jobs:
        raise FetchError(f"No BSH job rows on {url}")
    return jobs


DB_SEARCH = "https://db.jobs/service/search/de-de/5441588?qli=true&query={term}&sort=pubExternalDate_tdt&itemsPerPage=100&pageNum=0"


def deutschebahn(c: Company) -> list[Job]:
    """Deutsche Bahn's own search, newest first, one page of 100 per word. The generic link reader took
    the whole card as the title and found no place (all 51 saved jobs, 2026-12-24)."""
    clean = lambda s: re.sub(r"\s+", " ", html_lib.unescape(re.sub(r"<[^>]+>", " ", s))).strip()   # noqa: E731
    jobs: dict[str, Job] = {}
    for term in [t for t in _search_terms(c) if t]:
        page = get_text(DB_SEARCH.format(term=quote(term)), headers=_HTML)
        count = re.search(r'data-count="([\d.]+)"', page)
        cards = re.split(r'<a\s+href="(?=/de-de/Suche/)', page)[1:]
        ids: list[str] = []
        for card in cards:
            link, jid = re.match(r'([^"]+)"', card), re.search(r'data-job-id="(\d+)"', card)
            title = re.search(r'm-search-hit__title-text"\s*>(.*?)</span>', card, re.S)
            if not (link and jid and title):
                _left_out()
                continue
            ids.append(jid[1])
            place = re.search(r'aria-label="Arbeitsort"></i>(.*?)</li>', card, re.S)
            jobs.setdefault(jid[1], Job(id=jid[1], title=clean(title[1]), url="https://db.jobs" + html_lib.unescape(link[1]),
                                        location=clean(place[1]) if place else ""))
        # One posting the site can't show blanks the whole page: no cards and no count is a broken
        # answer, only a count of 0 means no jobs.
        if not count or (count[1] != "0" and not cards):
            raise FetchError(f"No Deutsche Bahn job cards for {term!r}")
        if int(count[1].replace(".", "")) > len(cards):
            _newest(ids, term)
    return list(jobs.values())


def oracle(c: Company) -> list[Job]:
    """Oracle Recruiting's public Candidate Experience board, newest 100 in one request."""
    board = c.require("url").rstrip("/").removesuffix("/jobs")
    site = c.options.get("site_number") or board.rsplit("/", 1)[-1]
    api = urljoin(board, "/hcmRestApi/resources/latest/recruitingCEJobRequisitions")
    data = get_json(f"{api}?onlyData=true&expand=requisitionList.secondaryLocations"
                    f"&finder=findReqs;siteNumber={quote(str(site), safe='')},sortBy=POSTING_DATES_DESC,limit=100,offset=0")
    items = data.get("items") or []
    if not items or not isinstance(items[0].get("requisitionList"), list):
        raise FetchError(f"No Oracle requisition list for {c.name}")
    jobs = []
    for row in items[0]["requisitionList"]:
        # Hermès sometimes returns an unpublished title alongside valid postings.
        # Leave it unseen so it can be matched when the title becomes available.
        if not row.get("Id") or not (row.get("Title") or "").strip():
            continue
        job_id = str(row["Id"])
        places = [row.get("PrimaryLocation") or row.get("PrimaryLocationCountry")]
        places.extend(loc.get("Name") or loc.get("CountryCode") for loc in row.get("secondaryLocations") or [])
        jobs.append(Job(id=job_id, title=html_lib.unescape(row["Title"]).strip(),
                        url=f"{board}/job/{quote(job_id, safe='')}",
                        location="; ".join(dict.fromkeys(p for p in places if p)),
                        posted=row.get("PostedDate") or "", category=row.get("ShortDescriptionStr") or ""))
    if len(items[0]["requisitionList"]) >= 100:
        _newest([j.id for j in jobs])
    return jobs


def dynatrace(c: Company) -> list[Job]:
    """The career site's own Coveo query. Only accept links to its job pages."""
    board = c.require("url").rstrip("/") + "/"
    data = post_json(urljoin(board, "/api/coveo/search/"), {
        "q": None, "numberOfResults": 1000, "wildcards": True,
        "fieldsToInclude": ["office_locations", "country", "job_id"], "facets": [],
    })
    jobs = []
    for row in data["results"]:
        link = row["uri"].rstrip("/")
        if not link.startswith(board) or not link[len(board):].isdigit():
            continue
        raw = row["raw"]
        places = (raw.get("office_locations") or []) + (raw.get("country") or [])
        jobs.append(Job(id=link[len(board):], title=row["title"], url=link + "/", location=_join(*places)))
    if not jobs:
        raise FetchError("No Dynatrace job links in search response")
    return jobs


def _plain(html_text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_lib.unescape(html_text or ""))).strip()


def _placed(c: Company, jobs: list[Job]) -> list[Job]:
    """Posts from forums and social sites (`place_in_text = true`): kept only if their text names a
    European place, which becomes the job's location."""
    if not c.options.get("place_in_text"):
        return jobs
    out = []
    for j in jobs:
        text = f"{j.title} {j.category}"
        if c.options.get("offer_words") and not _OFFER.search(fold(text)):
            continue   # "finally submitted my #thesis" is a post about a thesis, not an offer
        place = c.filters.place_in(text)
        if place:
            # The first line can name more ("Acme | Paris or Berlin"): a German one must not be missed.
            out.append(replace(j, location="; ".join(dict.fromkeys([place, *c.filters.places_in(j.title)]))))
    return out


# Wording that offers a job or thesis, in German and English (for social posts, `offer_words = true`).
_OFFER = re.compile(r"\b(such(e|en|t)|gesucht|biete[nt]?|angebot\w*|ausgeschrieben|ausschreibung|offene?n? (stelle|thema|themen|position)"
                    r"|zu vergeben|bewerb\w*|melde (dich|euch)|interesse\w*|looking for|we are hiring|hiring|we offer|"
                    r"open (position|thesis|topic|role)s?|available|apply|vacanc\w*|join (us|our)|position)\b")


HN_SEARCH = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=6"


def hn_hiring(c: Company) -> list[Job]:
    """Hacker News' monthly "Ask HN: Who is hiring?" thread, through the free Algolia HN API: one
    search for the newest thread, one request for its posts. Each top-level post is a job; its first
    line ("Company | Role | Place | ...") is the title, the rest the category. Many posts name several
    roles further down: a student word found there is added to the title."""
    hits = get_json(HN_SEARCH).get("hits") or []
    story = next((h for h in hits if str(h.get("title", "")).startswith("Ask HN: Who is hiring?")), None)
    if not story:
        raise FetchError("No 'Who is hiring?' thread found on Hacker News")
    thread = get_json(f"https://hn.algolia.com/api/v1/items/{story['objectID']}")
    student = c.filters._include
    jobs = []
    for post in _rows(thread, "children", "Hacker News"):
        raw = post.get("text") or ""
        if not raw:
            continue
        first, _, rest = raw.partition("<p>")
        title, body = _plain(first)[:200], _plain(rest)
        if student and not student.search(fold(title)):
            m = student.search(fold(body))
            if m:
                title += f" · also: {m.group(0)}"
        jobs.append(Job(id=f"hn-{post['id']}", title=title, url=f"https://news.ycombinator.com/item?id={post['id']}",
                        posted=post.get("created_at") or "", category=body[:3000],
                        employer=title.split("|")[0].strip()[:80]))
    return _placed(c, jobs)


_BLOCK = re.compile(r"<(li|tr|h[2-5]|p|dt|dd)\b[^>]*>(.*?)</\1>", re.I | re.S)
_CHROME = re.compile(r"<(nav|header|footer|script|style|noscript|form|aside)\b.*?</\1>", re.I | re.S)
_BOILER = re.compile(r"(?i)impressum|datenschutz|privacy|cookie|copyright|©|barrierefrei|accessibility|sitemap|"
                     r"kontakt|contact us|newsletter|login|anmelden|startseite|home page")


def page_blocks(page: str) -> list[str]:
    """The text blocks of a page's main content (list items, table rows, headings, paragraphs),
    without menus, headers, footers and scripts: on a chair's "open theses" page, each is one topic."""
    body = _CHROME.sub(" ", page)
    blocks = []
    for _, inner in _BLOCK.findall(body):
        text = _plain(inner)
        if 25 <= len(text) <= 500 and not _BOILER.search(text) and text not in blocks:
            blocks.append(text)
    return blocks


def pagewatch(c: Company) -> list[Job]:
    """Pages that list open thesis topics as text (university chairs: "MT: Learning X, contact Y"),
    not as job links. Each text block is a "job" whose id is its text; the first check saves them all
    silently, so only blocks added later alert, linking to the page. A page redesign shows up as many
    new blocks at once: the watcher saves those without alerting (PAGEWATCH_MAX_NEW)."""
    prefix = str(c.options.get("prefix") or "Thesis topic: ")
    jobs = []
    for url in [c.require("url")] + [u for u in _as_list(c.options.get("more_urls")) if u]:
        for block in page_blocks(get_text(url, headers=_HTML)):
            key = hashlib.sha1(f"{url} {fold(block)}".encode()).hexdigest()[:16]
            jobs.append(Job(id=f"page-{key}", title=prefix + block[:200], url=url,
                            location=str(c.options.get("location") or ""), category=block,
                            employer=urlparse(url).netloc.removeprefix("www.")))
    if not jobs:
        raise FetchError(f"No text blocks found on {c.options.get('url')}")
    return jobs


def xmljobs(c: Company) -> list[Job]:
    """A plain XML job export: <jobs><job><title/><url/><location/>... (Helmholtz's feed for
    hochschul-job.de: all Helmholtz centres in one file, `<institute>` the employer, `<position>`
    the kind of job, e.g. "Diplom & Master" for theses). Element names can be set with `fields`; an element with
    parts is read part by part (Google's <location><city/><country/>). `link` ("https://x/{jobid}") replaces the
    address, and the field `id` names the job's number."""
    names = {"item": "job", "title": "title", "url": "url", "location": "location", "id": "", "posted": "", "remote": "",
             "employer": "institute", "category": "position", **dict(c.options.get("fields") or {})}
    link_form = str(c.options.get("link") or "")
    root = ElementTree.fromstring(request(c.require("url")))
    jobs: dict[str, Job] = {}
    for item in root.iter(names["item"]):
        def text(key: str, item: ElementTree.Element = item) -> str:
            found = item.iterfind(names[key]) if names[key] else ()
            values = [", ".join(p for x in (list(e) or [e]) if (p := (x.text or "").strip())) for e in found]
            return html_lib.unescape("; ".join(dict.fromkeys(v for v in values if v)))
        title = text("title")
        url = re.sub(r"\{(\w+)\}", lambda m, item=item: quote((item.findtext(m[1]) or "").strip()), link_form) or text("url")
        place = text("location")
        if text("remote").lower() in ("yes", "true", "remote"):
            place = f"Remote - {place}" if place else "Remote"
        if url and title:
            jobs.setdefault(url, Job(id=text("id") or url, title=title, url=url, location=place, posted=text("posted"),
                                     category=text("category"), employer=text("employer")))
    if not jobs:
        raise FetchError(f"No <{names['item']}> entries in {c.options.get('url')}")
    return list(jobs.values())


def markdown(c: Company) -> list[Job]:
    """A job list kept as Markdown tables in a public GitHub repository (read from
    raw.githubusercontent.com), with columns company | title | location | link, e.g.
    LorenzoLaCorte/european-tech-internships-2026. Rows of many employers: the company column
    becomes the job's employer. The link is the job's id."""
    text = get_text(c.require("url"))
    jobs: dict[str, Job] = {}
    cols: list[str] = []
    for line in text.splitlines():
        if not line.startswith("|"):
            cols = []
            continue
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        if set("".join(cells)) <= set("-: "):
            continue
        low = [x.lower() for x in cells]
        if "company" in low and "title" in low:
            cols = low
            continue
        if not cols:
            continue
        row = dict(zip(cols, cells, strict=False))   # rows can carry an extra empty cell
        link = re.search(r"\((https?://[^)\s]+)\)", row.get("link", "")) or re.search(r"https?://\S+", row.get("link", ""))
        title = re.sub(r"[*_`]", "", row.get("title", "")).strip()
        if not link or not title:
            continue
        url = link.group(1) if link.lastindex else link.group(0)
        employer = re.sub(r"[*_`]", "", row.get("company", "")).strip()
        jobs.setdefault(url, Job(id=url, title=title, url=url, location=row.get("location", ""),
                                 employer=employer.title() if employer.islower() else employer))
    if not jobs:
        raise FetchError(f"No job table rows (company | title | location | link) in {c.options.get('url')}")
    return list(jobs.values())


_LARGE = ("Germany", "United States", "United Kingdom", "Canada", "India", "Netherlands", "Switzerland", "Sweden", "Israel", "Singapore")


def _live_in(places: list[str]) -> str:
    """The place of a remote job from the list of countries whose people may apply (none: everywhere)."""
    places = [p for p in places if p]
    if not places:
        return "Remote - Worldwide"
    if len(places) > 100:
        return "Remote - Worldwide"
    # A long list keeps the countries that the filters know (fulltime.toml, remote_only.countries).
    places = [p for p in _LARGE if p in places] + [p for p in places if p not in _LARGE]
    more = f" and {len(places) - 12} other countries" if len(places) > 12 else ""
    return "Remote - " + "; ".join(places[:12]) + more


def _himalayas(c: Company) -> list[Job]:
    """All remote jobs open to people in Germany and in India, newest first, and the newest of all countries."""
    found: dict[str, Job] = {}
    feeds = (("Germany", "https://himalayas.app/jobs/api/search?country=DE&sort=recent&page={page}"),
             ("India", "https://himalayas.app/jobs/api/search?country=IN&sort=recent&page={page}"),
             ("all countries", "https://himalayas.app/jobs/api?limit=20&cursor={cursor}"))
    for what, form in feeds:
        cursor, ids = "", []
        for page in range(1, int(c.options.get("max_pages") or 5) + 1):
            data = get_json(form.format(page=page, cursor=cursor).removesuffix("&cursor="))
            rows = _rows(data, "jobs", "Himalayas")
            for j in rows:
                link = str(j.get("guid") or j.get("applicationLink") or "")
                ids.append(link)
                found.setdefault(link, Job(
                    id=link, title=str(j.get("title") or "").strip(), url=link, location=_live_in(_as_list(j.get("locationRestrictions"))),
                    posted=_epoch(j.get("pubDate")), employer=str(j.get("companyName") or "").strip(), ad=str(j.get("description") or "")))
            cursor = str(data.get("nextCursor") or "")
            if not rows or ("cursor" in form and not cursor):
                break
        else:
            _newest(ids, what)
    return list(found.values())


def _epoch(value: object) -> str:
    return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat() if str(value or "").isdigit() else ""


def _jobicy(c: Company) -> list[Job]:
    data = get_json("https://jobicy.com/api/jobs?count=100")
    jobs = [Job(id=str(j.get("id")), title=html_lib.unescape(str(j.get("jobTitle") or "")).strip(), url=str(j.get("url") or ""),
                location=_live_in([p.strip() for p in str(j.get("jobGeo") or "").split(",")]),
                posted=str(j.get("pubDate") or ""), employer=html_lib.unescape(str(j.get("companyName") or "")).strip(),
                ad=str(j.get("jobDescription") or ""))
            for j in _rows(data, "jobs", "Jobicy")]
    _newest([j.id for j in jobs])
    return jobs


def _remoteok(c: Company) -> list[Job]:
    """The newest 100. The first row holds the terms: link back and name Remote OK as the source."""
    rows = json.loads(get_text("https://remoteok.com/api"))
    if not isinstance(rows, list) or len(rows) < 2:
        raise FetchError("Remote OK sent no job list")
    jobs = [Job(id=str(j["id"]), title=_repaired(j.get("position")), url=str(j.get("url") or ""),
                location=_live_in([re.sub(r"\s+Only$", "", _repaired(j.get("location")))]),
                posted=str(j.get("date") or ""), employer=_repaired(j.get("company")), ad=_repaired(j.get("description")))
            for j in rows if isinstance(j, dict) and j.get("id") and j.get("position")]
    _newest([j.id for j in jobs])
    return jobs


def _repaired(value: object) -> str:
    """Remote OK sends UTF-8 read as Latin-1 ("MÃ¼nchen")."""
    text = html_lib.unescape(str(value or "")).strip()
    try:
        return text.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return text


def _workingnomads(c: Company) -> list[Job]:
    rows = json.loads(get_text("https://www.workingnomads.com/api/exposed_jobs/"))
    if not isinstance(rows, list):
        raise FetchError("Working Nomads sent no job list")
    return [Job(id=str(j["url"]), title=str(j.get("title") or "").strip(), url=str(j["url"]),
                location=_live_in([str(j.get("location") or "").strip()]), posted=str(j.get("pub_date") or ""),
                employer=str(j.get("company_name") or "").strip(), ad=str(j.get("description") or "")) for j in rows if j.get("url")]


def _weworkremotely(c: Company) -> list[Job]:
    """Its programming feed; a title reads "Employer: Job"."""
    root = ElementTree.fromstring(request("https://weworkremotely.com/categories/remote-programming-jobs.rss"))
    jobs = []
    for item in root.iter("item"):
        employer, colon, title = (item.findtext("title") or "").strip().partition(": ")
        link = (item.findtext("guid") or item.findtext("link") or "").strip()
        region = re.sub(r"\s+Only$", "", (item.findtext("region") or "").strip())
        jobs.append(Job(id=link, title=(title if colon else employer).strip(), url=link,
                        location=_live_in([re.sub(r"(?i)^anywhere in the world$", "", region)]),
                        posted=item.findtext("pubDate") or "", employer=employer if colon else "",
                        ad=item.findtext("description") or ""))
    if not jobs:
        raise FetchError("We Work Remotely sent no jobs")
    return jobs


REMOTE_BOARDS = {"himalayas": _himalayas, "jobicy": _jobicy, "remoteok": _remoteok,
                 "workingnomads": _workingnomads, "weworkremotely": _weworkremotely}


def remoteboard(c: Company) -> list[Job]:
    """Public feeds of job boards for remote work only. The place there says where you may live, not where the office
    is. All of them ask for a link back and a mention: each job links to the board, and the page of jobs names them."""
    site = c.require("site")
    if site not in REMOTE_BOARDS:
        raise FetchError(f"Unknown remote board {site!r}; use one of {', '.join(REMOTE_BOARDS)}")
    return REMOTE_BOARDS[site](c)


_TECH_JOBS = "https://raw.githubusercontent.com/Emjumaev/FAANG-2027-Internships-Tracker-Europe/main/data/jobs.json"
# Only these employers lack a reliable direct source. Never open links supplied by an index.
_TECH_LINKS = {
    "Amazon": r"https://www\.amazon\.jobs/en/jobs/(\d+)/[a-zA-Z0-9_-]+",
    "IBM": r"https://careers\.ibm\.com/careers/JobDetail\?jobId=(\d+)",
    "Microsoft": r"https://apply\.careers\.microsoft\.com/careers/job/(\d+)",
    "Meta": r"https://www\.metacareers\.com/jobs/(\d+)/?",
}


def tech_index(c: Company, previous: str = "") -> list[Job]:
    """European internship tracker. Publication, first appearance and last confirmation are separate."""
    data = get_json(_TECH_JOBS, headers={"User-Agent": "jobwatcher/0.1"}, max_bytes=5_000_000)
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), dict) or not data["jobs"]:
        raise FetchError("Missing European internship index")
    try:
        stamp = datetime.fromisoformat(data["updated_at"].replace("Z", "+00:00"))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise FetchError("Missing internship index timestamp") from error
    now = datetime.now(timezone.utc)
    if not stamp.tzinfo or not -timedelta(minutes=5) <= now - stamp <= timedelta(hours=18):
        raise FetchError("Stale or future-dated internship index")
    version = stamp.astimezone(timezone.utc).isoformat()
    if previous and version < previous:
        raise FetchError("Internship index moved backwards")
    _note().snapshot = version
    if previous == version:
        _note().unchanged = True
        return []
    jobs = []
    observed = set()
    for key, row in data["jobs"].items():
        if not isinstance(row, dict) or not isinstance(row.get("company"), str):
            raise FetchError("Invalid internship index record")
        employer = row["company"]
        if employer not in _TECH_LINKS:
            continue
        observed.add(employer)
        if not isinstance(row.get("active"), bool):
            raise FetchError("Missing internship status")
        link = str(row.get("url") or "")
        found = re.fullmatch(_TECH_LINKS[employer], link)
        places = row.get("locations")
        title = row.get("title")
        if (not found or key != f"{employer.lower()}:{found[1]}" or str(row.get("external_id")) != found[1]
                or not isinstance(title, str) or not title.strip() or not isinstance(places, list)
                or not places or any(not isinstance(p, str) or not p.strip() for p in places)):
            _gap(f"Invalid {employer} internship record")
            continue
        try:
            first = datetime.strptime(row["first_seen"], "%Y-%m-%d").date()
            last = datetime.strptime(row["last_seen"], "%Y-%m-%d").date()
            posted = datetime.strptime(row["posted"], "%Y-%m-%d").date() if row.get("posted") else None
        except (KeyError, ValueError, TypeError) as error:
            raise FetchError("Invalid internship dates") from error
        if not first <= last <= stamp.date() or (posted and posted > now.date()):
            raise FetchError("Inconsistent internship dates")
        # A reactivated listing can still carry an earlier closing date. Do not reset its age.
        job = Job(id=key, title=" ".join(title.split()), url=link, employer=employer,
                  location="; ".join(p.strip() for p in places).replace(", DEU", ", Germany"),
                  posted=posted.isoformat() if posted else "", board_posted=first.isoformat(), indexed=first.isoformat())
        if row["active"] and (stamp.date() - last).days <= 1:
            jobs.append(job)
        elif (stamp.date() - last).days <= 60:
            _note().history.append(job)
    if observed != set(_TECH_LINKS) or not jobs:
        raise FetchError("Internship index missing target employers or current listings")
    return jobs


_GERMANY_DATA = "https://raw.githubusercontent.com/ashishtiwari03/work-in-germany/main/data/"
_INDEED_JOB = re.compile(r"https://de\.indeed\.com/viewjob\?jk=([a-f0-9]{16})")
_GERMANY_LINKS = {
    "indeed": _INDEED_JOB,
    "linkedin": re.compile(r"https://www\.linkedin\.com/jobs/view/([0-9]+)"),
    "glassdoor": re.compile(r"https://www\.glassdoor\.de/job-listing/j\?jl=([0-9]+)"),
}


def germany_index(c: Company, previous: str = "") -> list[Job]:
    """Check the small publication notice each round. Only GitHub is contacted, even for generic titles."""
    headers = {"User-Agent": "jobwatcher/0.1"}
    stats = get_json(_GERMANY_DATA + "stats.json", headers=headers)
    if not isinstance(stats, dict) or not isinstance(stats.get("total_jobs"), int) or stats["total_jobs"] <= 0:
        raise FetchError("Work in Germany has no usable job count")
    try:
        stamp = datetime.strptime(stats["last_updated"], "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
    except (KeyError, ValueError, TypeError) as error:
        raise FetchError("Work in Germany has no usable update time") from error
    now = datetime.now(timezone.utc)
    if not -timedelta(minutes=5) <= now - stamp <= timedelta(hours=18):
        raise FetchError(f"Work in Germany snapshot is stale or future-dated ({stamp.isoformat()})")
    version = stamp.isoformat()
    if previous and version < previous:
        raise FetchError("Work in Germany snapshot moved backwards")
    if previous == version:
        _note().snapshot = version
        _note().unchanged = True
        return []
    data = get_json(_GERMANY_DATA + "jobs.json", headers=headers, max_bytes=50_000_000)
    rows = _rows(data, "jobs", "Work in Germany")
    meta = data.get("metadata") or {}
    if (len(rows) != stats["total_jobs"] or meta.get("total") != len(rows)
            or meta.get("last_updated") != stats["last_updated"]):
        raise FetchError("Work in Germany count or timestamp disagrees with the snapshot")
    jobs = []
    history = _note().history
    portals = set(c.options.get("portals", ["indeed"]))
    if not portals or not portals.issubset(_GERMANY_LINKS):
        raise FetchError("Unknown Work in Germany portal")
    counts = dict.fromkeys(portals, 0)
    invalid = dict.fromkeys(portals, 0)
    for row in rows:
        if not isinstance(row, dict):
            raise FetchError("Work in Germany has an invalid job record")
        source = str(row.get("source") or "")
        portal = source.removeprefix("jobspy_")
        if not source.startswith("jobspy_") or portal not in portals:
            continue
        counts[portal] += 1
        link = _GERMANY_LINKS[portal].fullmatch(str(row.get("url") or ""))
        title, employer, place = (" ".join(row[k].split()) if isinstance(row.get(k), str) else ""
                                  for k in ("title", "company", "location"))
        try:
            day = datetime.strptime(row["posted_at"], "%Y-%m-%d").date()
            indexed = datetime.fromisoformat(row["first_seen"])
        except (KeyError, ValueError, TypeError, OverflowError):
            invalid[portal] += 1
            continue
        if (not link or not title or not employer or not place or not indexed.tzinfo
                or indexed > now or day > now.date()):
            invalid[portal] += 1
            continue
        # Older listings are evidence of a repost even when we never alerted on them.
        # Never put them into the list of open jobs or download their pages.
        age = (now.date() - day).days
        if age > 60:
            continue
        target = jobs if age <= 1 and now - indexed <= timedelta(hours=24) else history
        target.append(Job(id=portal + ":" + link[1], title=title, url=link[0], location=place,
                          board_posted=day.isoformat(), employer=employer, indexed=indexed.isoformat()))
    for portal in sorted(portals):
        if invalid[portal] == counts[portal]:
            raise FetchError(f"Work in Germany has no readable {portal} listings")
        if invalid[portal]:
            _gap(f"{invalid[portal]} of {counts[portal]} {portal} rows had invalid dates, fields or links")
    _note().snapshot = version
    return sorted(jobs, key=lambda j: (j.board_posted, j.indexed), reverse=True)


def nrw(c: Company) -> list[Job]:
    """Published NRW open data. One set of keyword searches serves both job lists."""
    root = c.require("url")
    jobs = {}
    remaining = int(c.options.get("max_pages", 40))
    for term in _search_terms(c):
        seen = set()
        page = 1
        while True:
            if remaining <= 0:
                raise FetchError("Karriere.NRW search exceeds its page budget")
            remaining -= 1
            reply = get_json(root + "?" + urlencode({"text": term, "page": page}))
            items = _rows(reply, "items", "Karriere.NRW")
            total, pages = reply.get("count"), reply.get("pages")
            if not isinstance(total, int) or not isinstance(pages, int) or total < 0 or pages < 0:
                raise FetchError("Karriere.NRW did not report result counts")
            if page == 1:
                count, end = total, pages
            if (total, pages) != (count, end) or (not items and count):
                raise FetchError("Karriere.NRW results changed during pagination")
            for row in items:
                key = row.get("uuid")
                if not re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", str(key)):
                    raise FetchError("Invalid Karriere.NRW vacancy identifier")
                if key in seen:
                    raise FetchError("Karriere.NRW repeated a vacancy on another page")
                seen.add(key)
                title = (row.get("title") or "").strip()
                employer = (row.get("authority") or row.get("contracting_authority") or "").strip()
                try:
                    date = datetime.strptime(row["published"], "%Y-%m-%d").date()
                except (KeyError, ValueError, TypeError) as error:
                    raise FetchError("Missing Karriere.NRW publication day") from error
                if not employer or not title:
                    raise FetchError("Incomplete Karriere.NRW vacancy")
                jobs[key] = Job(id=key, title=title, employer=employer, posted=date.isoformat(),
                                location=_join(row.get("location"), "Nordrhein-Westfalen, Germany"),
                                url=f"https://karriere.nrw/stellenausschreibung/{key}")
            if page >= end:
                if len(seen) != count:
                    raise FetchError(f"Karriere.NRW returned {len(seen)} of {count} vacancies for {term!r}")
                break
            page += 1
    return list(jobs.values())


def published_index(c: Company, previous: str = "") -> list[Job]:
    if c.type == "ats_index":
        snap = indexes.ats(c, previous)
    elif c.type == "careerkit":
        snap = indexes.careerkit(previous)
    else:
        snap = indexes.level(previous)
    note = _note()
    note.snapshot = snap.version
    note.coverage = snap.coverage
    note.unchanged = previous == snap.version
    if note.unchanged:
        return []
    if snap.invalid:
        _gap(f"{snap.invalid} unverified listing links, fields or dates skipped")
    note.history = snap.history
    return snap.jobs


READERS = {
    "careerkit": published_index,
    "level_index": published_index,
    "ats_index": published_index,
    "public_jobs": public_jobs,
    "nrw": nrw,
    "germany_index": germany_index,
    "tech_index": tech_index,
    "remoteboard": remoteboard,
    "markdown": markdown,
    "xmljobs": xmljobs,
    "hn_hiring": hn_hiring,
    "pagewatch": pagewatch,
    "bsh": bsh,
    "deutschebahn": deutschebahn,
    "successfactors": successfactors,
    "bite": bite,
    "hibob": hibob,
    "cornerstone": cornerstone,
    "concludis": concludis,
    "umantis": umantis,
    "oracle": oracle,
    "dynatrace": dynatrace,
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "smartrecruiters": smartrecruiters,
    "workable": workable,
    "workday": workday,
    "personio": personio,
    "recruitee": recruitee,
    "breezy": breezy,
    "eightfold": eightfold,
    "phenom": phenom,
    "rss": rss,
    "embedded": embedded,
    "arbeitsagentur": arbeitsagentur,
    "arbeitnow": arbeitnow,
    "join": join,
    "softgarden": softgarden,
    "dvinci": dvinci,
    "onlyfy": onlyfy,
    "beesite": beesite,
    "html": html,
    "jibe": jibe,
    "eures": eures,
    "deel": deel,
}
