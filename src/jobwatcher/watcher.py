"""Check every company once, or keep checking on a timer."""

from __future__ import annotations

import logging
import random
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from itertools import zip_longest
from urllib.parse import urlsplit

from . import http, market
from .alert_text import is_junior, kind_of
from .config import MANUAL_LINK_TYPES, MANY_EMPLOYERS, SNAPSHOT_TYPES, Company, Config, Filters, FullTime, base_name, fold
from .degree import misread, quote, worth_reading
from .models import Job
from .notify import UNCLEAR, Notifier, send_all
from .sources import fetch_jobs, is_place, page_degree, page_description, page_facts, page_location, page_posting
from .store import Store

log = logging.getLogger(__name__)

MAX_SKIP_ROUNDS = 12  # a failing site is retried at least every 12 rounds (2 hours at 10 minutes)
# Errors that mean the board itself is gone or has changed, not a passing hiccup: after
# PERMANENT_AFTER failures in a row such a company is tried once a day (96 rounds of 15 minutes).
PERMANENT_ERROR = re.compile(r"HTTP (404|410)\b|No sitemap|No job links|No job table|not valid (RSS|XML)|"
                             r"found 0 jobs|larger than \d+ MB|No .* entries|No text blocks", re.IGNORECASE)
PERMANENT_AFTER = 3
PERMANENT_SKIP_ROUNDS = 96


@dataclass
class CheckResult:
    alerted: dict[str, list[Job]] = field(default_factory=dict)
    fulltime: dict[str, list[Job]] = field(default_factory=dict)   # alerted by the full-time search
    page_only: int = 0                                             # full-time jobs that went only onto the page of open jobs
    over_limit: dict[str, list[Job]] = field(default_factory=dict)  # worth an alert, but over the day's limit
    fulltime_note: str = ""                                        # why the full-time search is off, if it should be on
    failed: dict[str, str] = field(default_factory=dict)      # no usable answer: not checked, never "0 jobs"
    in_a_row: dict[str, int] = field(default_factory=dict)    # how many checks of a failed company failed in a row
    baselined: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    site_paused: list[str] = field(default_factory=list)
    priority_due: list[str] = field(default_factory=list)
    priority_times: dict[str, int] = field(default_factory=dict)
    not_due: list[str] = field(default_factory=list)   # heavy platforms waiting for their next slot
    reposts: dict[str, list[tuple[Job, int]]] = field(default_factory=dict)  # dropped: (job, days since first copy)
    off_hours: dict[str, list[tuple[Job, str]]] = field(default_factory=dict)  # held back: (job, "Sat 23:10")
    groups: dict[str, int] = field(default_factory=dict)   # trial / active / quiet / retired: companies in each
    retired: list[str] = field(default_factory=list)       # not checked any more (see `group`)
    deferred: list[str] = field(default_factory=list)      # due, but over their site's time budget: next round
    deferred_lanes: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    duplicates: dict[str, list[tuple[Job, str]]] = field(default_factory=dict)  # (job, company that listed it first)
    shrunken: list[tuple[str, int, int, str, str]] = field(default_factory=list)  # boards that lost half their jobs (Store.shrunken)
    title_pages: int = 0      # pages of jobs saved without a title, read during the round
    late_pages: tuple[int, int] = (0, 0)      # pages read after the checks: for generic titles, for a missing place or date
    degree_pages: tuple[int, int] = (0, 0)    # ads of other fields read, and how many accept a comparable degree
    unsent: int = 0                                        # alerts still to be sent (tried again next round)
    by_backup: int = 0                                     # alerts ntfy refused that went to the backup channel
    in_doubt: int = 0                                      # of those, without an answer: perhaps not delivered
    # Three results per source: failed (above), incomplete (why some of its jobs may be missing), complete.
    incomplete: dict[str, list[str]] = field(default_factory=dict)
    complete: int = 0
    snapshots: dict[str, str] = field(default_factory=dict)
    # Where each source's new jobs went, by (company, full-time search?): listed = known + the counts here.
    went: dict[tuple[str, bool], Counter] = field(default_factory=dict)
    known: Counter = field(default_factory=Counter)        # jobs a source lists that were saved before
    lost: dict[str, list[Job]] = field(default_factory=dict)   # new jobs that a rule dropped without saying so: a bug
    pause_minutes: float = 0                               # since the last round, if it is unusually long


class Backoff:
    """Check a site that keeps failing less and less often, instead of every round.

    With a store, the counts are saved in the database, so separate `check` runs
    (Task Scheduler, GitHub Actions) back off as well as one long `watch`.
    """

    def __init__(self, store: Store | None = None) -> None:
        self.store = store
        self.failures: dict[str, int] = {}
        self.wait_rounds: dict[str, int] = {}
        if store is not None:
            self.failures, self.wait_rounds = store.load_backoff()

    def _save(self, name: str) -> None:
        if self.store is not None:
            self.store.save_backoff(name, self.failures.get(name, 0), self.wait_rounds.get(name, 0))

    def due(self, name: str) -> bool:
        left = self.wait_rounds.get(name, 0)
        if left > 0:
            self.wait_rounds[name] = left - 1
            self._save(name)
            return False
        return True

    def failed(self, name: str, error: str = "") -> int:
        n = self.failures.get(name, 0) + 1
        self.failures[name] = n
        self.wait_rounds[name] = min(2 ** (n - 1) - 1, MAX_SKIP_ROUNDS)  # skip 0, 1, 3, 7, 12... rounds
        if n >= PERMANENT_AFTER and PERMANENT_ERROR.search(error):
            # The board is gone or changed (404, no sitemap, no job links): asking every 3 hours
            # only costs requests. Once a day still notices when it comes back.
            self.wait_rounds[name] = PERMANENT_SKIP_ROUNDS
        self._save(name)
        return self.wait_rounds[name]

    def succeeded(self, name: str) -> None:
        had = name in self.failures or name in self.wait_rounds
        self.failures.pop(name, None)
        self.wait_rounds.pop(name, None)
        if had:
            self._save(name)


# Companies earn their place (owner's choice, 2026-12-16). A new company is checked at full speed
# for a trial. One that never lists a matching student job is then checked once a day, and after
# RETIRE_DAYS it is not checked at all (`jobwatcher prune` takes it out of config.toml). A matching
# job at any check puts it back to full speed for good.
TRIAL_DAYS = 14
QUIET_EVERY_MINUTES = 24 * 60
RETIRE_DAYS = 60


def group(company: Company, watched_since: str | None, last_match: str | None,
          now: datetime | None = None) -> str:
    """trial, active, quiet or retired (see TRIAL_DAYS)."""
    if last_match or company.type in MANY_EMPLOYERS or company.options.get("many_employers") \
            or str(company.options.get("keep", "")).lower() == "true":
        return "active"
    since = _date(watched_since or "")
    if since is None:
        return "trial"          # not checked yet (or never successfully)
    days = ((now or datetime.now(timezone.utc)) - since).days
    return "trial" if days < TRIAL_DAYS else "quiet" if days < RETIRE_DAYS else "retired"


def check_every_minutes(company: Company, cfg: Config, quiet: bool = False) -> float:
    """How often this company is checked: per company, else per platform, else every round;
    at least once a day for a quiet company."""
    value = company.options.get("check_every_minutes") or cfg.check_every.get(company.type) or 0
    every = max(float(value), cfg.interval_minutes)
    return max(every, QUIET_EVERY_MINUTES) if quiet else every


def is_due(company: Company, cfg: Config, last_checked: float | None, now: float,
           quiet: bool = False) -> bool:
    """Heavy, search-based platforms (Workday, Eightfold, Phenom...) are checked every 30-60 minutes
    instead of every round. Student jobs stay open for weeks, so this costs nothing in practice,
    and it keeps every round short and light on those sites."""
    every = check_every_minutes(company, cfg, quiet)
    if every <= cfg.interval_minutes or last_checked is None:
        return True
    # Half a round of slack, so a run that starts a little early still counts.
    return now - last_checked >= (every - cfg.interval_minutes / 2) * 60


# Generic titles ("Werkstudent (m/w/d)") name no field; their pages are read for the description,
# at most this many per run so a big new batch cannot cost hundreds of requests.
DESCRIPTION_PAGES_PER_RUN = 30
# A new job that can only be judged by its own page is judged again on the next checks when that page
# could not be read (timeout, 5xx, a pause, the limit above); it used to be saved as seen and lost.
PAGE_TRIES = 5
# Jobs of a company's first check are saved without being judged, so a generic title among them would
# never reach the page of open jobs. Their pages are read after the round's checks, this many a round.
FIRST_CHECK_PAGES_PER_RUN = 10
FIRST_CHECK_PAGES_SECONDS = 60
# These two steps come after all checks and have their own time. A round uses its whole 10½ minutes since we watch 5,000
# employers: until 2026-12-25 they only got what was left of it, so they never ran.
LATE_PAGES_SECONDS = 45
# Ads of other fields, read once for "or a comparable degree" while the round's checks run (degree.py): about 200 new ones a
# day. Few on one site, so its checks hardly wait.
DEGREE_PAGES_PER_RUN = 150
DEGREE_PAGES_PER_SITE = 8
DEGREE_READERS = 6
# Their pages show nothing without a script, or aren't one job's page, or must be left alone.
NO_AD_PAGE = {"workday", "pagewatch", "hn_hiring", "workable", "oracle", "cornerstone", "nrw", "remoteboard", "arbeitnow"} | set(MANUAL_LINK_TYPES)
FACT_PAGES_PER_RUN = 20   # both kinds of pages together; about 1,900 a day
FACT_PAGES_PER_SITE = 2


def _unreadable(error: Exception, job: Job, unread: set[str] | None) -> None:
    """Note a page worth another try; one that is gone (HTTP 404/410) is not."""
    if unread is not None and not re.match(r"HTTP (404|410)\b", str(error)):
        unread.add(job.id)


def _with_description(job: Job, unread: set[str] | None = None) -> Job:
    """The job with its page's description as its category (so the field check can read it)."""
    try:
        text = page_description(job.url)
    except Exception as error:  # noqa: BLE001 - a page that cannot be read leaves the job as it was
        _unreadable(error, job, unread)
        return job
    return replace(job, category=text) if text else job


# Sources whose list gives only a rough title and place (Workday's sitemap: words from the link).
# A new job that passes the filters gets its own page opened once for the exact title, place and
# date; the filters then run again on those.
PAGE_DETAIL_TYPES = {"workday", "successfactors", "concludis"}   # and companies with `page_details = true` (BWI)
# Sources whose list names no title at all (BITE: only numbers). Every new job's page is opened once, before any
# filter; those of a company's first check during the rounds after it, for the page of open jobs.
UNTITLED_TYPES = {"bite", "public_jobs"}
TITLE_PAGES_PER_RUN = 40
FIRST_CHECK_TITLES_PER_RUN = 120
PAGEWATCH_MAX_NEW = 10   # more new text blocks on one watched page at once means the page was redesigned


def _rough_titles(company: Company) -> bool:
    return company.type not in MANUAL_LINK_TYPES and (company.type in PAGE_DETAIL_TYPES or company.options.get("page_details") is True)


def _needs_place(company: Company) -> bool:
    """Worldwide sitemaps give a title but no country. Resolve before showing or alerting."""
    return company.options.get("format") == "vacancy_sitemap"


def titles_from_links(company: Company) -> str:
    """Where the town stands in a title that was read from the job's address: "start" (SuccessFactors: "Waiblingen
    Praktikum Data"), "end" (a sitemap read with (?P<title>...): "... Data Management w m d Koeln"), else ""."""
    if company.type == "successfactors":
        return "start"
    return "end" if company.type == "html" and "(?P<title>" in str(company.options.get("link_pattern") or "") else ""


def _with_page_details(job: Job, unread: set[str] | None = None) -> Job:
    try:
        found = page_posting(job.url)
    except Exception as error:  # noqa: BLE001 - keep the job as the list gave it when its page cannot be read
        _unreadable(error, job, unread)
        return job
    return replace(job, title=found.get("title") or job.title, location=found.get("location") or job.location,
                   posted=found.get("posted") or job.posted)


def read_titles(store: Store, company: Company, new: list[Job], pages_left: list[int]) -> tuple[list[Job], set[str]]:
    """The new jobs of a list without titles, as their own pages name them, and the ids of those whose page
    could not be read this time (they are tried again)."""
    named: list[Job] = []
    unread: set[str] = set()
    for job in new:
        if pages_left[0] <= 0:
            unread.add(job.id)
            continue
        pages_left[0] -= 1
        found = _with_page_details(job, unread)
        if job.id in unread:
            continue
        if found.title.strip():
            store.refine(company.name, found)
        named.append(found)    # without a title (the job is gone): the filters drop it
    return named, unread


def _with_page_location(job: Job) -> Job:
    """A new job with no location (some career sites list none) gets the one stated on its own page,
    so a job in the US is not sent as if it might be in Europe. One request, only for new matching jobs;
    if the page states no location, the job is kept."""
    if job.location or not job.url:
        return job
    try:
        location = page_location(job.url)
    except Exception:  # noqa: BLE001 - keep the job when its page cannot be read
        return job
    return replace(job, location=location) if location else job


# These sources show only the newest jobs (20 per word in a SuccessFactors feed, 300 on SmartRecruiters).
# When a job closes, an older one moves up into view: never seen by us, but not new.
CAPPED_TYPES = {"rss", "smartrecruiters", "eightfold", "onlyfy", "beesite", "embedded", "jibe", "oracle", "bsh", "deutschebahn",
                "workday", "cornerstone"}
OLD_JOB_DAYS = 21


def _date(text: str) -> datetime | None:
    """A source's posting date (ISO 8601 or RSS style) or a first-seen time; None if unreadable."""
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00").replace(" UTC", "+00:00"))
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


# Theses are exempt from the off-hours rule (owner's choice): companies post them more loosely.
_THESIS = re.compile(r"thesis|theses|abschlussarbeit|masterarbeit|bachelorarbeit|diplomarbeit|master arbeit|"
                     r"bachelor arbeit|masterand|bachelorand|diplomand|\btesi\b|\btfm\b|\btfg\b|afstudeer|exjobb|"
                     r"examensarbete|praca magisterska|praca dyplomowa|diplomova prace|bakalarska prace|fin d etudes")


def _german_time(when: datetime) -> datetime:
    """The time in Germany: CET, or CEST from the last Sunday of March to the last Sunday of October
    (01:00 UTC both times)."""
    utc = when.astimezone(timezone.utc)
    def last_sunday(month: int) -> datetime:
        d = datetime(utc.year, month, 31, 1, tzinfo=timezone.utc)
        return d - timedelta(days=(d.weekday() + 1) % 7)
    summer = last_sunday(3) <= utc < last_sunday(10)
    return utc.astimezone(timezone(timedelta(hours=2 if summer else 1)))


# SuccessFactors feeds (BMW, Nestlé, adidas...) stamp jobs "2:00:00 GMT", some 2:01 or 2:02, written
# without a leading zero: the time of a nightly batch, not of the posting.
_BATCH_STAMP = re.compile(r"\s2:0[0-2]:00 GMT$")


def _german_midnight(now: datetime | None = None) -> datetime:
    local = _german_time(now or datetime.now(timezone.utc))
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def off_hours(job: Job) -> str:
    """"Sat 23:10" when the employer's own system dates this job at night (22:00-06:00) in German time,
    else "". The day doesn't matter: jobs of a Saturday or Sunday alert (owner, 2026-12-27). Only an exact time counts: a date alone ("2026-12-15", or midnight UTC,
    as Phenom and Eightfold send, or SuccessFactors' batch time) says nothing about the hour.
    Theses are never held back."""
    text = (job.posted or "").strip()
    if not re.search(r"\d{1,2}:\d{2}", text) or _THESIS.search(fold(job.title)):
        return ""
    if _BATCH_STAMP.search(text):
        return ""
    when = _date(text)
    if when is None or (when.hour, when.minute, when.second) == (0, 0, 0):
        return ""
    local = _german_time(when)
    if local.hour >= 22 or local.hour < 6:
        return local.strftime("%a %H:%M")
    return ""


def is_old_posting(company: Company, job: Job, now: datetime | None = None) -> bool:
    """True if a capped source itself dates this job weeks back. Unknown dates count as new."""
    if company.type in {"careerkit", "level_index", "ats_index"}:
        # A week is useful for browsing. Only dated, recent listings qualify for alerts.
        current = now or datetime.now(timezone.utc)
        stamp = _date(job.board_posted)
        if not stamp:
            return True
        if len(job.board_posted) == 10:
            return not 0 <= (current.date() - stamp.date()).days <= 1
        return not timedelta(0) <= current - stamp <= timedelta(hours=24)
    if company.type == "tech_index":
        # Date-only tracker entries may alert today or yesterday, never on a late import.
        day = (now or datetime.now(timezone.utc)).date()
        return any((day - datetime.fromisoformat(d).date()).days > 1 for d in (job.posted, job.indexed) if d)
    if company.type not in CAPPED_TYPES and company.type != "join" and not _needs_place(company):
        return False
    # JOIN gives the day an ad was written. Some employers there switch years-old ads off and on again (27 of one
    # company's in a week): as old as a repost that isn't alerted, but younger drafts may still be new.
    days = REPOST_MAX_DAYS if company.type == "join" else OLD_JOB_DAYS
    posted = _date(job.posted)
    return posted is not None and (now or datetime.now(timezone.utc)) - posted > timedelta(days=days)


def note_open(store: Store, company: Company, jobs: list[Job], first_run: bool = False) -> None:
    """Remember which of a company's jobs are open and fit, for the page of open jobs (`jobwatcher open`)."""
    listed = {j.id for j in jobs}
    untitled: list[Job] = []
    if company.type in UNTITLED_TYPES:
        saved = store.saved_places(company.name)
        jobs = [replace(j, title=saved.get(j.id, ("",))[0], location=saved.get(j.id, ("", ""))[1]) for j in jobs]
        # Later new ones are judged at once; those of the first check wait for read_first_check_pages.
        untitled = [j for j in jobs if not j.title.strip()] if first_run else []
        jobs = [j for j in jobs if j.title.strip()]
    elif _rough_titles(company):   # the link's title and place are rough: take those of the job's page
        saved = store.saved_places(company.name)
        jobs = [replace(j, title=saved.get(j.id, (j.title,))[0],
                        location=saved.get(j.id, ("", ""))[1] or j.location or ("" if _needs_place(company) else j.title))
                for j in jobs]
    capped = company.type in CAPPED_TYPES or company.type in MANY_EMPLOYERS or bool(company.options.get("many_employers"))
    said = store.degrees(company.name)
    jobs = [replace(j, degree=said[j.id]) if said.get(j.id) else j for j in jobs]
    for fulltime, filters in company.judges():
        fitting, unclear = [], list(untitled)
        for j in jobs:
            if _needs_place(company) and not j.location:
                if first_run and filters.student_candidate(j):
                    unclear.append(j)
                continue
            drop = filters.dropped_by(j)
            if not drop:
                fitting.append(j)
            elif drop == "field" and j.url and company.type != "workday" and company.type not in MANUAL_LINK_TYPES and filters.needs_description(j):
                unclear.append(j)
        search = "fulltime" if fulltime else "student"
        store.note_open(company.name, search, listed, fitting, capped, unclear,
                        exact=not _rough_titles(company) and company.type not in UNTITLED_TYPES)
        if filters.open_degree:
            # Jobs of other fields: their ad says whether they accept a comparable degree.
            other = [j for j in jobs if j.id not in said and (j.location or not _needs_place(company)) and filters.needs_degree(j) and worth_reading(j.title)]
            quoted = [replace(j, degree=quote(j.ad)) for j in other if j.ad]
            store.note_degrees(company.name, search, quoted, [j for j in other if not j.ad and j.url and company.type not in NO_AD_PAGE])
            if any(j.degree for j in quoted):
                store.mark_useful(company.name)


def read_degree_pages(waiting: list[tuple[str, Job]], by_name: dict[str, Company], deadline: float | None,
                      stop: threading.Event) -> tuple[dict[tuple[str, str], str | None], set[str]]:
    """The ads of open jobs of other fields: do they accept a comparable degree? Read while the round's checks run, and
    no longer. Only reads; _save_degrees saves. By (company, job id): the ad's words, "" if it doesn't, None if the page
    can't be read; and the sites that refused."""
    sites: dict[str, list[tuple[str, Job]]] = {}
    for name, job in waiting:
        if name not in by_name or by_name[name].type in NO_AD_PAGE:
            continue
        mine = sites.setdefault(_site(job), [])
        if len(mine) < DEGREE_PAGES_PER_SITE:
            mine.append((name, job))
    # One after another over the sites, so that many get a turn before the round's limit is reached.
    chosen = [x for row in zip_longest(*sites.values()) for x in row if x][:DEGREE_PAGES_PER_RUN]
    turns: dict[str, list[tuple[str, Job]]] = {}
    for name, job in chosen:
        turns.setdefault(_site(job), []).append((name, job))
    read: dict[tuple[str, str], str | None] = {}
    refused: set[str] = set()

    def one_site(site: str) -> None:
        for name, job in turns[site]:
            if stop.is_set() or http.is_paused(job.url) or (deadline is not None and time.monotonic() > deadline):
                return
            try:
                read[name, job.id] = page_degree(job.url)
            except (http.RoundOver, http.SitePaused):
                return
            except Exception as e:  # noqa: BLE001 - one page that can't be read is no reason to stop
                log.debug("%s: ad of %s not read: %s", name, job.id, e)
                gone = re.match(r"HTTP (404|410)\b", str(e))
                read[name, job.id] = "" if gone else None
                if not gone:       # a site in trouble, or one that refuses: enough for this round
                    if http.is_paused(job.url):
                        refused.add(site)
                    return

    with ThreadPoolExecutor(max_workers=DEGREE_READERS) as pool:
        for done in [pool.submit(one_site, s) for s in turns]:
            done.result()
    return read, refused


def _site(job: Job) -> str:
    return http.lane_of((urlsplit(job.url).hostname or "").lower())[0]


def _save_degrees(store: Store, waiting: list[tuple[str, Job]], read: dict[tuple[str, str], str | None], refused: set[str]) -> int:
    """How many of the ads read accept a comparable degree. A refusal counts as a try for every waiting job of that site,
    so a site that always refuses is soon left alone."""
    for name, job in waiting:
        if (name, job.id) in read or _site(job) in refused:
            said = read.get((name, job.id))
            store.degree_read(name, job.id, said, PAGE_TRIES)
            if said:
                store.mark_useful(name)
    return sum(bool(x) for x in read.values())


# An ad that could only be read days later is no news any more.
DEGREE_ALERT_DAYS = 3


def _new_by_degree(store: Store, waiting: list[tuple[str, Job]], read: dict[tuple[str, str], str | None], since: str,
                   now: datetime | None = None) -> dict[str, list[Job]]:
    """The jobs whose ad was read now and accepts a comparable degree, and that are really new: not open before `since`
    (settings.degree_alerts_since) or before their company's first check. By company."""
    oldest = (now or datetime.now(timezone.utc)) - timedelta(days=DEGREE_ALERT_DAYS)
    start, watched, found = _date(since), store.watched_since(), {}
    for name, job in waiting:
        said, came, first_check = read.get((name, job.id)), _date(job.first_seen), _date(watched.get(name, ""))
        if said and start and came and came >= max(start, oldest) and (first_check is None or abs(came - first_check) > timedelta(minutes=3)):
            found.setdefault(name, []).append(replace(job, degree=said))
    return found


def read_first_check_pages(store: Store, companies: list[Company], deadline: float | None) -> int:
    """Judge generic titles ("Werkstudent (m/w/d)") that were open before a company's first check by their
    own pages, for the page of open jobs. Never an alert. Runs after the round's checks, so it never waits
    in a site's queue, in time of its own (LATE_PAGES_SECONDS). Returns how many pages were asked for."""
    by_name = {c.name: c for c in companies}
    stop = time.monotonic() + FIRST_CHECK_PAGES_SECONDS
    asked = 0
    sites = Counter()
    for name, search, job in store.pages_to_read(FIRST_CHECK_PAGES_PER_RUN):
        filters = next((f for full, f in by_name[name].judges() if full == (search == "fulltime")), None) if name in by_name else None
        if filters is None:
            continue
        if time.monotonic() > (stop if deadline is None else min(stop, deadline)):
            break
        if _needs_place(by_name[name]) and not job.location:
            if sites[name] >= FACT_PAGES_PER_SITE or http.is_paused(job.url):
                continue
            asked += 1
            sites[name] += 1
            job = _with_page_details(job)
            if not job.location:
                store.page_unread(name, search, job.id, PAGE_TRIES)
                continue
            store.refine(name, job)
        fits = filters.matches(job)      # the word lists may have changed since
        if not fits and by_name[name].type not in MANUAL_LINK_TYPES and filters.needs_description(job):
            if http.is_paused(job.url):
                continue
            asked += 1
            unread: set[str] = set()
            fits = filters.matches(_with_description(job, unread))
            if unread:
                store.page_unread(name, search, job.id, PAGE_TRIES)
                continue
        store.judged(name, search, {job.id: ""} if fits else {}, set() if fits else {job.id})
    return asked


def read_first_titles(waiting: list[tuple[str, str, Job]], by_name: dict[str, Company],
                      deadline: float | None) -> dict[tuple[str, str], tuple[Job, bool]]:
    """The pages of jobs that a first check saved without a title, read while the round's checks run: their site has
    time then, and after the checks there would be none (the first round with 270 BITE employers left 4,312 of them).
    Only reads; judge_first_titles saves. By (company, job id): the job as its page names it, and if a page is still missing."""
    read: dict[tuple[str, str], tuple[Job, bool]] = {}
    per_site = Counter()
    for name, _search, job in waiting:
        if name not in by_name or by_name[name].type in MANUAL_LINK_TYPES:
            continue
        if (name, job.id) in read or http.is_paused(job.url):
            continue
        if deadline is not None and time.monotonic() > deadline:
            break
        if by_name[name].type == "public_jobs" and per_site[name] >= 5:
            continue
        per_site[name] += 1
        unread: set[str] = set()
        found = _with_page_details(job, unread)
        if not unread and any(f.needs_description(found) for _, f in by_name[name].judges()):
            found = _with_description(found, unread)
        read[name, job.id] = (found, bool(unread))
    return read


def judge_first_titles(store: Store, waiting: list[tuple[str, str, Job]], by_name: dict[str, Company],
                       read: dict[tuple[str, str], tuple[Job, bool]]) -> None:
    """Which of them fit, for the page of open jobs. Never an alert."""
    for name, search, job in waiting:
        found, unread = read.get((name, job.id), (None, False))
        filters = next((f for full, f in by_name[name].judges() if full == (search == "fulltime")), None) if found else None
        if found is None or filters is None:
            continue
        if found.title.strip():
            store.refine(name, found)
        if unread:
            store.page_unread(name, search, job.id, PAGE_TRIES)
            continue
        fits = filters.matches(found)
        store.judged(name, search, {job.id: ""} if fits else {}, set() if fits else {job.id})
        if fits:   # its list can't show that it has jobs for us, so it would soon count as quiet
            store.mark_useful(name)


def read_missing_facts(store: Store, companies: list[Company], deadline: float | None, limit: int) -> int:
    """Place and date of open jobs whose list names none, from their own pages, for the page of open jobs. Never
    an alert. A few a round, at most two on one site; a page is asked once, whatever it says."""
    known = {c.name for c in companies if c.type not in ("workday", "pagewatch") and c.type not in MANUAL_LINK_TYPES}
    stop, asked, sites = time.monotonic() + FIRST_CHECK_PAGES_SECONDS, 0, Counter()
    store.forget_wrong_places(is_place)
    for name, job in store.facts_to_read(4000):
        site = urlsplit(job.url).netloc
        if name not in known or sites[site] >= FACT_PAGES_PER_SITE or http.is_paused(job.url):
            continue
        if asked >= limit or time.monotonic() > (stop if deadline is None else min(stop, deadline)):
            break
        asked, sites[site] = asked + 1, sites[site] + 1
        try:
            place, posted = page_facts(job.url)
        except http.RoundOver:
            break
        except Exception as e:  # noqa: BLE001 - one page that can't be read is no reason to stop
            log.debug("%s: page of %s not read: %s", name, job.id, e)
            place = posted = ""
        store.note_facts(name, job.id, place, posted)
    return asked


# A job taken down and put up again under a new id is a repost. If the first copy went up this
# long ago, the job is likely a ghost job (always open, rarely filled), so it is not alerted.
REPOST_MAX_DAYS = 30
# A copy whose first version went up this recently is the same opening posted twice (another
# language, a second location entry): the first was alerted already, so the copy is not.
DUPLICATE_DAYS = 7


def repost_age_days(store: Store, company: Company, job: Job, skip_ids: set[str],
                    now: datetime | None = None, before: str = "") -> int | None:
    """Days since the first copy of this job went up, if it is a repost; None if it is not. `before` as in Store.seen_elsewhere."""
    if company.type in MANY_EMPLOYERS or company.options.get("many_employers"):
        return None
    dates = [d for posted, seen in store.earlier_copies(company.name, job, skip_ids, before)
             for d in (_date(posted), _date(seen)) if d is not None]
    if not dates:
        return None
    return ((now or datetime.now(timezone.utc)) - min(dates)).days


# Each site (lane) gets at most this much request time per round, so a round always ends well inside
# the 15 minutes between runs, however many companies share a site (Greenhouse: 671 on 2026-12-16,
# 22 minutes at one request every 2 s). Companies over the budget go first in the next round.
LANE_BUDGET_SECONDS = 9 * 60

_API_HOSTS = {"greenhouse": "boards-api.greenhouse.io", "lever": "api.lever.co", "ashby": "api.ashbyhq.com",
              "smartrecruiters": "api.smartrecruiters.com", "join": "join.com", "personio": "x.jobs.personio.de",
              "recruitee": "x.recruitee.com", "workable": "apply.workable.com",
              "arbeitsagentur": "rest.arbeitsagentur.de", "arbeitnow": "www.arbeitnow.com",
              "eures": "europa.eu", **dict.fromkeys(SNAPSHOT_TYPES, "raw.githubusercontent.com"),
              "ats_index": "storage.stapply.ai"}


def company_lane(company: Company) -> tuple[str, float]:
    """The lane (site queue) a company's requests go to, and its gap between requests."""
    host = _API_HOSTS.get(company.type) or urlsplit(str(company.options.get("url") or "")).netloc or company.type
    return http.lane_of(host)


def check_cost(company: Company, listed: int | None = None) -> int:
    """About how many requests one check of this company sends."""
    from .sources import SMARTRECRUITERS_PAGES, _as_list, _search_terms
    t, o = company.type, company.options
    if t == "ats_index":
        return 2
    if t == "nrw":
        return int(o.get("max_pages", 40))
    if t == "html" and o.get("format") == "kromberg":
        return 3
    if t == "smartrecruiters":
        searches = len(_as_list(o.get("country"))) * len(_search_terms(company))
        cap = int(o.get("max_pages") or SMARTRECRUITERS_PAGES)
        if listed is None or searches != 1:
            return searches * min(2, cap)
        # The reader asks for 100 postings per page, including a first request for empty boards.
        return max(1, min(cap, (listed + 99) // 100))
    if t == "join":
        return 1 if o.get("company_id") else 2
    terms = max(1, len([x for x in _search_terms(company) if x]))
    if t == "eightfold":
        return terms * 2
    if t == "workday":
        return 1   # its sitemap; a new matching job's page is opened separately
    if t == "phenom":
        return terms
    if o.get("format") == "vacancy_sitemap" and str(o.get("url")).endswith("sitemap_index.xml"):
        return 9
    if t == "cornerstone":
        return 4
    if t == "arbeitsagentur":
        return (terms + len(o.get("offer_types") or [])) * 2
    feeds = 1 + len([u for u in (o.get("more_urls") or []) if u])
    searched = "{search}" in str(o.get("url") or "") + str(o.get("payload") or "")
    if t == "jibe":
        from .sources import JIBE_PAGES
        return int(o.get("max_pages") or JIBE_PAGES)
    pages = int(o.get("max_pages") or 10) if t in ("embedded", "html") and o.get("page_param") else 1
    return feeds * (terms if searched else 1) * pages


# A hard stop for the whole round, whatever slows it (slow or timing-out sites, location and
# description pages): past this share of the interval, companies not yet started wait for the next
# round, where they go first. On 2026-12-16 one round's check took 20 minutes despite the budgets.
ROUND_LIMIT_SHARE = 0.7
ROUND_GRACE_SECONDS = 90


class _TooLate(Exception):
    """The round's time is up; this company is checked next round."""


def within_budget(companies: list[Company], groups: dict[str, str], last: dict[str, float],
                  budget: float = LANE_BUDGET_SECONDS, priority: frozenset[str] = frozenset(),
                  sizes: dict[str, int] | None = None, overdue: dict[str, float] | None = None
                  ) -> tuple[list[Company], list[Company]]:
    """Prefer priority and active boards. Give long-waiting boards a turn on busy sites."""
    lanes: dict[str, list[Company]] = {}
    gaps: dict[str, float] = {}
    for c in companies:
        lane, gap = company_lane(c)
        lanes.setdefault(lane, []).append(c)
        gaps[lane] = gap
    costs = {c.name: check_cost(c, sizes.get(c.name) if sizes else None) for c in companies}
    now, later = [], []
    for lane, members in lanes.items():
        def wait_seconds(c: Company) -> float:
            return overdue[c.name] if overdue is not None else -last.get(c.name, 0.0)

        members.sort(key=wait_seconds, reverse=True)
        # Give badly overdue checks up to a third of the lane, leaving two thirds for
        # priority and active boards. Keep the usual sixth when the backlog clears.
        reserved = set()
        remaining = budget / 3
        for c in members:
            cost = costs[c.name] * gaps[lane]
            extra = overdue is not None and wait_seconds(c) >= 3600 and c.name in last
            if cost > remaining or (not extra and remaining - cost < budget / 6):
                break
            reserved.add(c.name)
            remaining -= cost
        def order(c: Company, reserved=reserved, wait_seconds=wait_seconds):
            # Fit more small boards among similarly overdue SmartRecruiters checks.
            # Never let cost displace a reserved or priority board.
            cheap = (c.type == "smartrecruiters" and overdue is not None
                     and c.name not in reserved and base_name(c.name) not in priority)
            return (c.name not in reserved, base_name(c.name) not in priority,
                    groups.get(c.name) != "active", -(wait_seconds(c) // 1800) if cheap else 0,
                    costs[c.name] if cheap else 0)

        members.sort(key=order)
        used = 0.0
        for c in members:
            cost = costs[c.name] * gaps[lane]
            if used and used + cost > budget:
                later.append(c)
            else:
                now.append(c)
                used += cost
    return now, later


def company_groups(companies: list[Company], store: Store, retire: bool = True) -> dict[str, str]:
    """Group of each company. The first time (an empty `useful` table), the saved jobs are read
    once to find which companies already listed a matching job."""
    last_match = store.last_matches()
    if not last_match:
        by_name = {c.name: c for c in companies}
        for name, saved in store.saved_jobs().items():
            c = by_name.get(name)
            seen = [s for s, j in saved if c and c.wants(j)]
            if seen:
                store.mark_useful(name, max(seen))
        last_match = store.last_matches()
    since = store.watched_since()
    now = datetime.now(timezone.utc)
    groups = {c.name: group(c, since.get(c.name), last_match.get(c.name), now) for c in companies}
    return groups if retire else {n: "quiet" if g == "retired" else g for n, g in groups.items()}


MISSED_ROUNDS = 3   # a pause longer than this many rounds (45 minutes) is named in the report


MANY_JOBS = 5   # a shorter list says nothing about the reader


def list_gaps(store: Store, company: Company, jobs: list[Job], new: list[Job], first_run: bool) -> list[str]:
    """Why this list may not hold all the jobs the site has, or not be read rightly; empty for a good one."""
    gaps = list(getattr(jobs, "gaps", ()))
    untitled, nowhere = sum(not j.title.strip() for j in jobs), sum(not j.location.strip() for j in jobs)
    if company.type in UNTITLED_TYPES:
        return gaps
    if len(jobs) >= MANY_JOBS and untitled * 2 > len(jobs):
        gaps.append(f"{untitled} of {len(jobs)} jobs have no title")
    if len(jobs) >= MANY_JOBS and nowhere * 2 > len(jobs) and not _rough_titles(company) and company.type != "pagewatch":
        # Some sites never name a place in their lists: worth a word once, on the first check. Later only
        # when the saved jobs do have places, so the site has changed.
        if first_run:
            gaps.append(f"{nowhere} of {len(jobs)} jobs name no place (told only once)")
        elif store.share_with_place(company.name) > 0.5:
            gaps.append(f"{nowhere} of {len(jobs)} jobs name no place, unlike before")
    new_ids = {j.id for j in new}
    for what, ids in [] if first_run else getattr(jobs, "newest", ()):
        # Normally the newest jobs reach down to one we know. If not, there may be new ones below them.
        if ids and ids <= new_ids:
            gaps.append(f"all {len(ids)} newest jobs{f' of {what}' if what else ''} were new to us: there may be more")
    return gaps


UNSENT_DAYS = 3   # an alert that could not be sent for this long is given up


def send_unsent(store: Store, notifiers: list[Notifier], fulltime_notifiers: list[Notifier]) -> None:
    """Send what an earlier round could not. The jobs are saved as seen, so nothing else would ever
    alert them. Full-time jobs go only to the full-time channel, never to the student one."""
    waiting: dict[tuple[str, str, bool], list[Job]] = {}
    for channel, company, job, since in store.unsent():
        if datetime.now(timezone.utc) - _date(since) > timedelta(days=UNSENT_DAYS):
            log.error("Alert given up after %d days: %s | %s", UNSENT_DAYS, company, job.title)
            store.drop_unsent(channel, company, job)
        else:
            waiting.setdefault((channel, company, job.fulltime), []).append(job)
    for (channel, company, fulltime), jobs in waiting.items():
        name = channel.removesuffix(UNCLEAR)
        targets = [n for n in (fulltime_notifiers if fulltime else notifiers) if n.name == name]
        if targets:
            left = send_all(targets, company, jobs, unclear=channel != name)
            for j in jobs:
                now = next((c for c, other in left if other == j), None)
                if now is None:
                    store.drop_unsent(channel, company, j)
                elif now != channel:
                    store.unsent_unclear(channel, now, company, j)


def check_once(cfg: Config, store: Store, notifiers: list[Notifier],
               backoff: Backoff | None = None, force_all: bool = False,
               fulltime_notifiers: list[Notifier] | None = None) -> CheckResult:
    """`notifiers` get the student jobs, `fulltime_notifiers` the full-time ones (fulltime.toml)."""
    result = CheckResult(fulltime_note=cfg.fulltime_problem)
    since_last = store.start_round(time.time())
    if since_last and since_last > MISSED_ROUNDS * cfg.interval_minutes:
        result.pause_minutes = since_last
    http.set_min_gap(cfg.request_gap_seconds)
    send_unsent(store, notifiers, fulltime_notifiers or [])
    searches = cfg.fulltime.searches if cfg.fulltime else []
    companies = [c for c in cfg.companies + searches if c.enabled]
    if not companies:
        log.warning("No companies to watch. Add one with `jobwatcher add <careers page URL>`.")
        return result
    groups = company_groups(companies, store, cfg.retire)
    result.groups = dict(Counter(groups.values()))
    result.retired = sorted(n for n, g in groups.items() if g == "retired")
    companies = [c for c in companies if groups[c.name] != "retired"]
    if backoff:
        result.skipped = [c.name for c in companies if not backoff.due(c.name)]
        companies = [c for c in companies if c.name not in result.skipped]
    if not force_all:
        last = store.last_checked()
        now = time.time()
        due = [c for c in companies if is_due(c, cfg, last.get(c.name), now, groups[c.name] == "quiet")]
        due_names = {c.name for c in due}
        result.not_due = [c.name for c in companies if c.name not in due_names]
        result.priority_due = [c.name for c in due if base_name(c.name) in cfg.priority_companies]
        success = store.last_success()
        # Eligibility already accounts for individual intervals. Subtracting them
        # again here would keep infrequently checked boards at the back of the queue.
        overdue = {c.name: now - success.get(c.name, last.get(c.name, 0.0))
                   - 60 * cfg.interval_minutes for c in due}
        companies, later = within_budget(due, groups, last, priority=cfg.priority_companies,
                                         sizes=store.listed_sizes(), overdue=overdue)
        result.deferred = [c.name for c in later]
    if not companies:
        return result

    last_seen = store.last_checked() if force_all else last
    # Shuffle so no site is always first in line; fetch in parallel, save and alert one at a time.
    random.shuffle(companies)
    companies.sort(key=lambda c: (base_name(c.name) not in cfg.priority_companies,
                                  check_cost(c) if base_name(c.name) in cfg.priority_companies else 0))
    deadline = None if force_all else time.monotonic() + cfg.interval_minutes * 60 * ROUND_LIMIT_SHARE
    # Checks already running when the time is up may send requests for this much longer; then they stop.
    http.set_round_deadline(None if deadline is None else deadline + ROUND_GRACE_SECONDS)
    http.exempt_this_thread()   # this thread only reads job pages for location and description
    try:
        return _run_round(cfg, store, notifiers, fulltime_notifiers or [], backoff, companies, groups, last_seen, deadline, result, force_all)
    finally:
        http.set_round_deadline(None)
        http.exempt_this_thread(False)


def _run_round(cfg: Config, store: Store, notifiers: list[Notifier], fulltime_notifiers: list[Notifier],
               backoff: Backoff | None,
               companies: list[Company], groups: dict[str, str], last_seen: dict[str, float],
               deadline: float | None, result: CheckResult, force_all: bool) -> CheckResult:
    mlog = market.MarketLog(cfg.market_log, cfg.watcher)
    try:
        return _run_companies(cfg, store, notifiers, fulltime_notifiers, backoff, companies, groups, last_seen,
                              deadline, result, mlog)
    finally:
        try:
            written = mlog.flush()
            if written:
                log.info("Market log: %d job(s) added", written)
            if cfg.market_log and cfg.market_log.exists():
                market.prune(cfg.market_log)
        except Exception:  # noqa: BLE001 - the log must never break a round
            log.exception("Market log could not be written")


def _run_companies(cfg: Config, store: Store, notifiers: list[Notifier], fulltime_notifiers: list[Notifier],
                   backoff: Backoff | None,
                   companies: list[Company], groups: dict[str, str], last_seen: dict[str, float],
                   deadline: float | None, result: CheckResult, mlog: market.MarketLog) -> CheckResult:
    pages_left = [DESCRIPTION_PAGES_PER_RUN]
    title_pages_left = [TITLE_PAGES_PER_RUN]
    market_pages = [market.PAGES_PER_RUN]

    def note(company: Company, job: Job, status: str, describe: bool = False) -> None:
        """Add the job to the market log; alerted jobs with no description get their page read once."""
        if not mlog.folder:
            return
        if (describe and not job.category and job.url and market_pages[0] > 0 and company.type != "pagewatch" and company.type not in MANUAL_LINK_TYPES
                and "myworkdayjobs.com" not in job.url):
            market_pages[0] -= 1
            job = _with_description(job)
        mlog.add(base_name(company.name), company.type, job, status, kind_of(job))

    versions = store.snapshots()
    previous = {c.name: versions[c.name] for c in companies if c.name in versions and store.is_baselined(c.name, c.fingerprint())}

    def fetch_in_time(c: Company) -> list[Job]:
        if deadline is not None and time.monotonic() > deadline:
            raise _TooLate()
        if c.type in SNAPSHOT_TYPES and c.name in previous:
            return fetch_jobs(c, previous_snapshot=previous[c.name])
        return fetch_jobs(c)

    def best_only(company: Company, jobs: list[Job], search: FullTime, went: dict[str, str]) -> list[Job]:
        """The full-time jobs to alert: the best fitting ones ([alert] in fulltime.toml), within the day's
        limit. The others are on the page of open jobs already (note_open) and go into the market log."""
        best = [j for j in jobs if search.alert.matches(j)] if not search.page_only else []
        for j in [j for j in jobs if j not in best]:
            result.page_only += 1
            went[j.id] = "page only"
            note(company, j, "not alerted: only on the page of open jobs")
        if not search.max_per_day:
            return best
        best.sort(key=lambda j: not is_junior(j.title))
        left = max(0, search.max_per_day - store.fulltime_alerts_since(_german_midnight()))
        best, over = best[:left], best[left:]
        store.note_fulltime_alerts(company.name, over, alerted=False)
        for j in over:
            went[j.id] = "over the day's limit"
            note(company, j, "not alerted: over the day's limit")
            log.info("OVER THE DAY'S LIMIT (not alerted)  %s | %s", company.name, j.title)
        if over:
            result.over_limit.setdefault(base_name(company.name), []).extend(over)
        return best

    def judge(company: Company, new: list[Job], filters: Filters, fulltime: bool, late: bool = False) -> tuple[set[str], set[str]]:
        """Alert the new jobs that pass one search's filters (student, or full-time). Returns the ids of
        the jobs whose page could not be read, and of those that passed the filters all the same.
        `late`: jobs of an earlier round, whose ad has been read only now (their first_seen says when they came)."""
        listed = new
        unread: set[str] = set()
        went: dict[str, str] = {}                 # job id -> where it went; every new job must be in it at the end
        latest = {j.id: j for j in listed}        # with what its own page said
        if _rough_titles(company):
            # The link gives only a rough title and place, so every new job that may match is judged
            # by its own page, not only those that pass the filters already.
            new = [_with_page_details(j, unread) for j in listed if filters.student_candidate(j)]
            if _needs_place(company):
                unread.update(j.id for j in new if not j.location)
                new = [j for j in new if j.location]
            for j in new:
                store.refine(company.name, j)
            latest.update((j.id, j) for j in new)
        matching = [j for j in new if filters.matches(j)]
        # An old job that moved into view is not alerted, but it is open: it stays on the page of open jobs.
        old = [j for j in matching if is_old_posting(company, j)]
        matching = [j for j in matching if j not in old]
        went.update((j.id, "old date") for j in old)
        described_ids = set()
        for j in new:
            if company.type not in MANUAL_LINK_TYPES and j.url and filters.needs_description(j) and not is_old_posting(company, j):
                if pages_left[0] <= 0:
                    unread.add(j.id)
                    continue
                pages_left[0] -= 1
                described_ids.add(j.id)
                described = _with_description(j, unread)
                if filters.matches(described):
                    log.info("Field found in the description: %s | %s", company.name, j.title)
                    matching.append(described)
        if company.type not in MANUAL_LINK_TYPES:
            matching = [_with_page_location(j) for j in matching]
        latest.update((j.id, j) for j in matching)
        matching = [j for j in matching if filters.location_ok(j.location) and filters.abroad_ok(j)]
        new_ids = {j.id for j in listed}
        passed = {j.id for j in matching}
        went.update((i, "page not read yet") for i in unread - passed)
        if company.type != "pagewatch":
            store.judged(company.name, "fulltime" if fulltime else "student", {j.id: j.employer for j in matching + old},
                         ({j.id for j in listed if filters.matches(j)} | described_ids) - passed - unread - {j.id for j in old})
        fresh = []
        for j in matching:
            if j.earlier_listing:
                result.duplicates.setdefault(company.name, []).append((j, f"{j.employer} (listed {j.earlier_listing})"))
                went[j.id] = "posted twice"
                note(company, j, "held: posted twice")
                continue
            many = company.type in MANY_EMPLOYERS or company.options.get("many_employers")
            when = off_hours(j) if cfg.skip_off_hours and not many else ""
            if when:
                # Owner's choice: a job dated at night is likely not a real new
                # opening. Job boards' and social posts' times aren't the employer's, so they're exempt.
                result.off_hours.setdefault(company.name, []).append((j, when))
                went[j.id] = "night"
                note(company, j, "held: dated at night")
                log.info("OFF HOURS (dated %s, not alerted)  %s | %s", when, company.name, j.title)
                continue
            came = j.first_seen if late else ""
            first = store.seen_elsewhere(company.name, j, came) or store.same_requisition(
                company.name, j, new_ids, before=came or "9999", wanted=lambda saved: filters.location_ok(saved.location) and filters.abroad_ok(saved))
            if not first and (company.type in MANY_EMPLOYERS or company.options.get("many_employers")):
                first = store.listed_by_employer(company.name, j, wanted=lambda saved: filters.location_ok(saved.location) and filters.abroad_ok(saved))
            first = first or store.alerted_by_board(company.name, j, "fulltime" if fulltime else "student")
            if first:
                result.duplicates.setdefault(company.name, []).append((j, first))
                went[j.id] = "on another site"
                note(company, j, "held: same job on another watched site")
                log.info("SAME JOB (already listed by %s, not alerted)  %s | %s", first, company.name, j.title)
                continue
            age = repost_age_days(store, company, j, new_ids, before=came)
            if age is not None and age < DUPLICATE_DAYS:
                result.duplicates.setdefault(company.name, []).append((j, f"{company.name} ({age} d earlier)"))
                went[j.id] = "posted twice"
                note(company, j, "held: posted twice")
                log.info("SAME JOB (same company listed it %d days ago, not alerted)  %s | %s",
                         age, company.name, j.title)
                continue
            if age is not None and age >= REPOST_MAX_DAYS:
                result.reposts.setdefault(company.name, []).append((j, age))
                went[j.id] = "repost"
                note(company, j, "held: repost")
                log.info("REPOST (first up %d days ago, not alerted)  %s | %s", age, company.name, j.title)
            elif age is not None:
                when = "today" if age == 0 else "1 day ago" if age == 1 else f"{age} days ago"
                fresh.append(replace(j, note=f"↻ Reposted: first copy went up {when}"))
            else:
                fresh.append(j)
        matching = fresh
        if fulltime and company.fulltime_junior_only:
            # Job boards list hundreds of full-time IT jobs a day (the Agency: about 470); only junior,
            # graduate and trainee titles are alerted, the rest are on the page of open jobs and in the market log.
            for j in [j for j in matching if not is_junior(j.title)]:
                note(company, j, "not alerted: job board, junior titles only")
                went[j.id] = "page only"
            result.page_only += sum(not is_junior(j.title) for j in matching)
            matching = [j for j in matching if is_junior(j.title)]
        if fulltime and cfg.fulltime:
            matching = best_only(company, matching, cfg.fulltime, went)
        for j in matching:
            went[j.id] = "alerted"
            note(company, j, "alerted", describe=True)
            if company.type in MANY_EMPLOYERS or company.options.get("many_employers"):
                store.board_alerted(company.name, j, "fulltime" if fulltime else "student")
        if mlog.folder and filters.level:
            # Senior and lead roles aren't alerted, but they show what the market asks for.
            for j in listed:
                if (not filters.matches(j) and filters.matches(j, ignore_level=True)
                        and not is_old_posting(company, j)):
                    note(company, j, "not alerted: senior or lead role")
        for j in listed:
            if j.id not in went:
                drop = filters.dropped_by(latest[j.id])
                went[j.id] = drop or "lost"
                if not drop:
                    result.lost.setdefault(company.name, []).append(j)
                    log.error("LOST: no rule says why this new job was dropped  %s | %s", company.name, j.title)
        if went:
            result.went.setdefault((company.name, fulltime), Counter()).update(went.values())
        skipped = len(listed) - len(matching)
        shown = base_name(company.name)
        if matching:
            (result.fulltime if fulltime else result.alerted).setdefault(shown, []).extend(matching)
            for j in matching:
                log.info("%s  %s | %s | %s | %s", "NEW FULL-TIME" if fulltime else "NEW", shown, j.title, j.location or "-", j.url)
            store.note_alerts(company.name, matching, "fulltime" if fulltime else "student")
            store.keep_unsent(shown, send_all(fulltime_notifiers if fulltime else notifiers, shown, matching))
            if fulltime:
                store.note_fulltime_alerts(company.name, matching, alerted=True)
        if skipped:
            log.debug("%s: %d new job(s) did not match your filters", company.name, skipped)
        return unread, passed

    with ThreadPoolExecutor(max_workers=min(cfg.max_parallel, len(companies))) as pool:
        by_name = {c.name: c for c in cfg.companies + (cfg.fulltime.searches if cfg.fulltime else [])}
        untitled = store.pages_to_read(FIRST_CHECK_TITLES_PER_RUN, untitled=True)
        titles = pool.submit(read_first_titles, untitled, by_name, deadline) if untitled else None
        store.forget_degrees(misread)
        degrees = [(name, job) for name, job in store.degrees_to_read(4000) if name in by_name and any(f.worth_reading(job) for _, f in by_name[name].judges())]
        ads_stop, ads_pool = threading.Event(), ThreadPoolExecutor(max_workers=1)
        ads = ads_pool.submit(read_degree_pages, degrees, by_name, deadline, ads_stop) if degrees else None
        futures = {pool.submit(fetch_in_time, c): c for c in companies}
        for fut in as_completed(futures):
            company = futures.pop(fut)      # so that the ads its list carried don't stay in memory
            try:
                jobs = fut.result()
            except (_TooLate, http.RoundOver):
                result.deferred.append(company.name)   # not marked checked: first in line next round
                continue
            except http.SitePaused:
                result.site_paused.append(company.name)
                result.skipped.append(company.name)    # no attempt, so don't penalize this employer again
                continue
            except Exception as e:  # noqa: BLE001 - one broken site must not stop the rest
                # Count the attempt too, so a failing heavy site is still tried only every N minutes.
                store.mark_checked(company.name, time.time())
                result.failed[company.name] = str(e)
                if backoff:
                    rounds = backoff.failed(company.name, str(e))
                    result.in_a_row[company.name] = backoff.failures[company.name]
                    later = f" Next try in {rounds + 1} rounds." if rounds else ""
                    log.error("%s: %s.%s", company.name, e, later)
                else:
                    log.error("%s: %s", company.name, e)
                continue
            if backoff:
                backoff.succeeded(company.name)
            if groups[company.name] != "active" and any(company.wants(j) for j in jobs):
                store.mark_useful(company.name)
            every = check_every_minutes(company, cfg, groups[company.name] == "quiet")
            checked_at = time.time()
            if every > cfg.interval_minutes and company.name not in last_seen:
                # First time: spread heavy companies over the rounds instead of all in the same one.
                checked_at -= random.uniform(0, (every - cfg.interval_minutes) * 60)
            elif every > cfg.interval_minutes:
                # Later: up to a round earlier or later, so companies that were all checked in the same
                # round (e.g. when their interval was raised) drift apart and share the rounds evenly.
                checked_at += random.uniform(-1, 1) * min(every - cfg.interval_minutes, cfg.interval_minutes) * 60
            store.mark_checked(company.name, checked_at, success_at=time.time())

            snapshot = getattr(jobs, "snapshot", "")
            if snapshot:
                label = "active listings" if company.type == "tech_index" else "recent listings"
                status = "unchanged" if jobs.unchanged else f"{len(jobs)} {label}"
                if getattr(jobs, "coverage", ""):
                    status += ", " + jobs.coverage
                portals = company.options.get("portals", [])
                if portals:
                    counts = Counter(j.id.partition(":")[0] for j in jobs)
                    status += ", " + ", ".join(p if jobs.unchanged else f"{p} {counts[p]}" for p in portals)
                result.snapshots[company.name] = f"{snapshot} ({status})"
                if jobs.unchanged:
                    continue
                store.mark_index_copies(company.name, jobs, jobs.history)
                jobs.history.clear()
            fingerprint = company.fingerprint()
            seen_before = store.is_baselined(company.name)
            first_run = not store.is_baselined(company.name, fingerprint)
            new = store.record(company.name, jobs)
            result.known[company.name] = len(jobs) - len(new)
            gaps = list_gaps(store, company, jobs, new, first_run)
            if gaps:
                result.incomplete[company.name] = gaps
                log.info("%s: incomplete (%s)", company.name, "; ".join(gaps))
            else:
                result.complete += 1
            if company.type not in MANY_EMPLOYERS and not company.options.get("many_employers"):
                store.note_listed(company.name, jobs, reset=first_run)   # job boards list only the last days' jobs

            if company.type != "pagewatch":
                note_open(store, company, jobs, first_run)

            if first_run:
                store.mark_baselined(company.name, fingerprint)
                result.baselined[company.name] = len(jobs)
                if not cfg.notify_existing_on_first_run or seen_before or snapshot:
                    what = "settings changed" if seen_before else "first check"
                    log.info("%s: %s, %d jobs saved without alerts. Alerts start from the next new one.",
                             company.name, what, len(jobs))
                    if new:
                        result.went[(company.name, not company.student)] = Counter({what: len(new)})
                    if snapshot:
                        store.save_snapshot(company.name, snapshot)
                    continue

            if company.type == "pagewatch":
                # A redesigned page shows many "new" blocks at once: save them, alert none.
                per_page: dict[str, int] = {}
                for j in new:
                    per_page[j.url] = per_page.get(j.url, 0) + 1
                for url, count in per_page.items():
                    if count > PAGEWATCH_MAX_NEW:
                        log.info("%s: %d new blocks on %s at once (page changed?), saved without alerts",
                                 company.name, count, url)
                changed = [j for j in new if per_page[j.url] > PAGEWATCH_MAX_NEW]
                new = [j for j in new if j not in changed]
                if changed:
                    result.went[(company.name, False)] = Counter({"page changed": len(changed)})
            unread, passed = set(), set()
            if company.type in UNTITLED_TYPES and new:
                new, unread = read_titles(store, company, new, title_pages_left)
                if unread:
                    result.went[(company.name, not company.student)] = Counter({"page not read yet": len(unread)})
                if any(company.wants(j) for j in new):
                    store.mark_useful(company.name)
            if cfg.degree_alerts_since and new:      # the lists that carry the ads: note_open has just read them
                said = store.degrees(company.name)
                new = [replace(j, degree=said[j.id]) if said.get(j.id) else j for j in new]
            for fulltime, filters in company.judges():
                missing, ok = judge(company, [replace(j, fulltime=True) for j in new] if fulltime else new, filters, fulltime)
                unread |= missing
                passed |= ok
            # Never a job that passed one of the searches: it would be alerted twice.
            again = store.judge_again(company.name, unread - passed, PAGE_TRIES)
            if snapshot and not again:
                store.save_snapshot(company.name, snapshot)
            if again:
                log.info("%s: the page of %d new job(s) could not be read; judged again next time", company.name, again)
            if not new:
                log.debug("%s: no new jobs (%d listed)", company.name, len(jobs))
        if titles:
            read_now = titles.result()
            judge_first_titles(store, untitled, by_name, read_now)
            result.title_pages = len(read_now)
        ads_stop.set()
        if ads:
            read_ads, refused = ads.result()
            result.degree_pages = (len(read_ads), _save_degrees(store, degrees, read_ads, refused))
            for name, jobs in _new_by_degree(store, degrees, read_ads, cfg.degree_alerts_since).items():
                for fulltime, filters in by_name[name].judges():
                    judge(by_name[name], [replace(j, fulltime=fulltime) for j in jobs], filters, fulltime, late=True)
        ads_pool.shutdown()
    everyone = cfg.companies + (cfg.fulltime.searches if cfg.fulltime else [])
    late = time.monotonic() + LATE_PAGES_SECONDS
    http.set_round_deadline(None if deadline is None else late + 15)
    read = read_first_check_pages(store, everyone, late)
    result.late_pages = (read, read_missing_facts(store, everyone, late, max(5, FACT_PAGES_PER_RUN - read)))
    watched = {c.name for c in cfg.companies}
    result.shrunken = [row for row in store.shrunken() if base_name(row[0]) in watched]
    now = time.time()
    success = store.last_success()
    waiting = set(result.deferred)
    for c in everyone:
        if c.name in waiting:
            lane = company_lane(c)[0]
            count, oldest, unknown = result.deferred_lanes.get(lane, (0, 0, 0))
            age = int((now - success.get(c.name, now)) / 60)
            result.deferred_lanes[lane] = count + 1, max(oldest, age), unknown + int(c.name not in success)
    result.priority_times = {n: max(0, int((now - stamp) / 60)) for n, stamp in success.items()
                             if base_name(n) in cfg.priority_companies and base_name(n) in watched}
    return result


def watch(cfg: Config, store: Store, notifiers: list[Notifier], interval_minutes: float,
          fulltime_notifiers: list[Notifier] | None = None) -> None:
    seconds = max(60.0, interval_minutes * 60)
    backoff = Backoff(store)
    log.info("Watching %d companies every %g minutes. Press Ctrl+C to stop.",
             sum(c.enabled for c in cfg.companies), seconds / 60)
    while True:
        started = time.monotonic()
        try:
            result = check_once(cfg, store, notifiers, backoff, fulltime_notifiers=fulltime_notifiers)
            total_new = sum(len(v) for found in (result.alerted, result.fulltime) for v in found.values())
            log.info("Round done in %.0fs: %d new matching job(s), %d site error(s), %d site(s) resting.",
                     time.monotonic() - started, total_new, len(result.failed), len(result.skipped))
        except Exception:  # noqa: BLE001 - keep watching; the next round may well work
            log.exception("Round failed unexpectedly; trying again next round")
        took = time.monotonic() - started
        # A little randomness so requests don't land at exactly the same second each time.
        delay = seconds * random.uniform(0.9, 1.1) - took
        time.sleep(max(30.0, delay))
