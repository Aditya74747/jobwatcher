"""Check every company once, or keep checking on a timer."""

from __future__ import annotations

import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from . import http
from .config import Company, Config
from .models import Job
from .notify import Notifier, send_all
from .sources import fetch_jobs, page_location
from .store import Store

log = logging.getLogger(__name__)

MAX_SKIP_ROUNDS = 12  # a failing site is retried at least every 12 rounds (2 hours at 10 minutes)


@dataclass
class CheckResult:
    alerted: dict[str, list[Job]] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    baselined: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    not_due: list[str] = field(default_factory=list)   # heavy platforms waiting for their next slot
    reposts: dict[str, list[tuple[Job, int]]] = field(default_factory=dict)  # dropped: (job, days since first copy)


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

    def failed(self, name: str) -> int:
        n = self.failures.get(name, 0) + 1
        self.failures[name] = n
        self.wait_rounds[name] = min(2 ** (n - 1) - 1, MAX_SKIP_ROUNDS)  # skip 0, 1, 3, 7, 12... rounds
        self._save(name)
        return self.wait_rounds[name]

    def succeeded(self, name: str) -> None:
        had = name in self.failures or name in self.wait_rounds
        self.failures.pop(name, None)
        self.wait_rounds.pop(name, None)
        if had:
            self._save(name)


def check_every_minutes(company: Company, cfg: Config) -> float:
    """How often this company is checked: per company, else per platform, else every round."""
    value = company.options.get("check_every_minutes") or cfg.check_every.get(company.type) or 0
    return max(float(value), cfg.interval_minutes)


def is_due(company: Company, cfg: Config, last_checked: float | None, now: float) -> bool:
    """Heavy, search-based platforms (Workday, Eightfold, Phenom...) are checked every 30-60 minutes
    instead of every round. Student jobs stay open for weeks, so this costs nothing in practice,
    and it keeps every round short and light on those sites."""
    every = check_every_minutes(company, cfg)
    if every <= cfg.interval_minutes or last_checked is None:
        return True
    # Half a round of slack, so a run that starts a little early still counts.
    return now - last_checked >= (every - cfg.interval_minutes / 2) * 60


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
CAPPED_TYPES = {"rss", "smartrecruiters", "eightfold", "onlyfy", "beesite", "embedded"}
OLD_JOB_DAYS = 21


def _date(text: str) -> datetime | None:
    """A source's posting date (ISO 8601 or RSS style) or a first-seen time; None if unreadable."""
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def is_old_posting(company: Company, job: Job, now: datetime | None = None) -> bool:
    """True if a capped source itself dates this job weeks back. Unknown dates count as new."""
    if company.type not in CAPPED_TYPES:
        return False
    posted = _date(job.posted)
    return posted is not None and (now or datetime.now(timezone.utc)) - posted > timedelta(days=OLD_JOB_DAYS)


# A job taken down and put up again under a new id is a repost. If the first copy went up this
# long ago, the job is likely a ghost job (always open, rarely filled), so it is not alerted.
REPOST_MAX_DAYS = 30
# Boards listing many employers: the same title there is usually another employer's job.
MANY_EMPLOYERS = {"arbeitsagentur", "arbeitnow"}


def repost_age_days(store: Store, company: Company, job: Job, skip_ids: set[str],
                    now: datetime | None = None) -> int | None:
    """Days since the first copy of this job went up, if it is a repost; None if it is not."""
    if company.type in MANY_EMPLOYERS or company.options.get("many_employers"):
        return None
    dates = [d for posted, seen in store.earlier_copies(company.name, job, skip_ids)
             for d in (_date(posted), _date(seen)) if d is not None]
    if not dates:
        return None
    return ((now or datetime.now(timezone.utc)) - min(dates)).days


def check_once(cfg: Config, store: Store, notifiers: list[Notifier],
               backoff: Backoff | None = None, force_all: bool = False) -> CheckResult:
    result = CheckResult()
    http.set_min_gap(cfg.request_gap_seconds)
    companies = [c for c in cfg.companies if c.enabled]
    if not companies:
        log.warning("No companies to watch. Add one with `jobwatcher add <careers page URL>`.")
        return result
    if backoff:
        result.skipped = [c.name for c in companies if not backoff.due(c.name)]
        companies = [c for c in companies if c.name not in result.skipped]
    if not force_all:
        last = store.last_checked()
        now = time.time()
        due = [c for c in companies if is_due(c, cfg, last.get(c.name), now)]
        result.not_due = [c.name for c in companies if c not in due]
        companies = due
    if not companies:
        return result

    last_seen = store.last_checked()
    # Shuffle so no site is always first in line; fetch in parallel, save and alert one at a time.
    random.shuffle(companies)
    with ThreadPoolExecutor(max_workers=min(cfg.max_parallel, len(companies))) as pool:
        futures = {pool.submit(fetch_jobs, c): c for c in companies}
        for fut in as_completed(futures):
            company = futures[fut]
            try:
                jobs = fut.result()
            except Exception as e:  # noqa: BLE001 - one broken site must not stop the rest
                # Count the attempt too, so a failing heavy site is still tried only every N minutes.
                store.mark_checked(company.name, time.time())
                result.failed[company.name] = str(e)
                if backoff:
                    rounds = backoff.failed(company.name)
                    later = f" Next try in {rounds + 1} rounds." if rounds else ""
                    log.error("%s: %s.%s", company.name, e, later)
                else:
                    log.error("%s: %s", company.name, e)
                continue
            if backoff:
                backoff.succeeded(company.name)
            every = check_every_minutes(company, cfg)
            checked_at = time.time()
            if every > cfg.interval_minutes and company.name not in last_seen:
                # First time: spread heavy companies over the rounds instead of all in the same one.
                checked_at -= random.uniform(0, (every - cfg.interval_minutes) * 60)
            store.mark_checked(company.name, checked_at)

            fingerprint = company.fingerprint()
            seen_before = store.is_baselined(company.name)
            first_run = not store.is_baselined(company.name, fingerprint)
            new = store.record(company.name, jobs)

            if first_run:
                store.mark_baselined(company.name, fingerprint)
                result.baselined[company.name] = len(jobs)
                if not cfg.notify_existing_on_first_run or seen_before:
                    what = "settings changed" if seen_before else "first check"
                    log.info("%s: %s, %d jobs saved without alerts. Alerts start from the next new one.",
                             company.name, what, len(jobs))
                    continue

            matching = [j for j in new if company.filters.matches(j) and not is_old_posting(company, j)]
            matching = [j for j in (_with_page_location(j) for j in matching) if company.filters.location_ok(j.location)]
            new_ids = {j.id for j in new}
            fresh = []
            for j in matching:
                age = repost_age_days(store, company, j, new_ids)
                if age is not None and age >= REPOST_MAX_DAYS:
                    result.reposts.setdefault(company.name, []).append((j, age))
                    log.info("REPOST (first up %d days ago, not alerted)  %s | %s", age, company.name, j.title)
                elif age is not None:
                    when = "today" if age == 0 else "1 day ago" if age == 1 else f"{age} days ago"
                    fresh.append(replace(j, note=f"↻ Reposted: first copy went up {when}"))
                else:
                    fresh.append(j)
            matching = fresh
            skipped = len(new) - len(matching)
            if matching:
                result.alerted[company.name] = matching
                for j in matching:
                    log.info("NEW  %s | %s | %s | %s", company.name, j.title, j.location or "-", j.url)
                send_all(notifiers, company.name, matching)
            if skipped:
                log.debug("%s: %d new job(s) did not match your filters", company.name, skipped)
            if not new:
                log.debug("%s: no new jobs (%d listed)", company.name, len(jobs))
    return result


def watch(cfg: Config, store: Store, notifiers: list[Notifier], interval_minutes: float) -> None:
    seconds = max(60.0, interval_minutes * 60)
    backoff = Backoff(store)
    log.info("Watching %d companies every %g minutes. Press Ctrl+C to stop.",
             sum(c.enabled for c in cfg.companies), seconds / 60)
    while True:
        started = time.monotonic()
        try:
            result = check_once(cfg, store, notifiers, backoff)
            total_new = sum(len(v) for v in result.alerted.values())
            log.info("Round done in %.0fs: %d new matching job(s), %d site error(s), %d site(s) resting.",
                     time.monotonic() - started, total_new, len(result.failed), len(result.skipped))
        except Exception:  # noqa: BLE001 - keep watching; the next round may well work
            log.exception("Round failed unexpectedly; trying again next round")
        took = time.monotonic() - started
        # A little randomness so requests don't land at exactly the same second each time.
        delay = seconds * random.uniform(0.9, 1.1) - took
        time.sleep(max(30.0, delay))
