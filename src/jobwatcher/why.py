"""Why a job found by hand got no alert (`jobwatcher why LINK`). Answers from the config and the saved jobs;
opens at most the job's own page, and changes nothing."""

from __future__ import annotations

import html
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote, urlsplit

from .alert_text import is_junior
from .config import FULLTIME_SUFFIX, MANUAL_LINK_TYPES, Company, Config, Filters, base_name
from .detect import from_url
from .models import Job
from .report import careers_link
from .sources import _search_terms, page_description, page_posting, workday_endpoint
from .store import Store, name_key
from .watcher import (CAPPED_TYPES, DUPLICATE_DAYS, MANY_EMPLOYERS, OLD_JOB_DAYS, REPOST_MAX_DAYS, _date, check_every_minutes,
                      company_groups, is_old_posting, off_hours, repost_age_days)

# Restricted sites and the internship tracker's employer links are for manual visits only.
_NEVER_READ = re.compile(r"(^|\.)(?:(linkedin|xing|stepstone|indeed|glassdoor)\.[a-z.]+|amazon\.jobs|metacareers\.com|careers\.microsoft\.com|careers\.ibm\.com)$")
_SAME_SITE = re.compile(r"^(www|careers?|jobs?|karriere|stellen|join|apply|boards?)\.")


def _plain_url(url: str) -> str:
    """A job link without what differs between two visits: http(s), language, tracking, "/apply"."""
    parts = urlsplit(unquote(html.unescape(url)).strip())
    path = re.sub(r"/[a-z]{2}-[A-Za-z]{2}(?=/)", "", parts.path)
    return parts.netloc.lower().removeprefix("www.") + re.sub(r"/(apply|application)$", "", path.rstrip("/"))


def _ids(url: str) -> list[str]:
    return re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f-]{22}|\d{6,}", unquote(url))


def saved_job(store: Store, url: str, company: str | None = None) -> tuple[str, str, Job] | None:
    """(company, first seen, job) of the saved job behind this link: by its address, else by its number."""
    wanted, words = _plain_url(url), re.findall(r"[A-Za-z0-9]{3,}", unquote(urlsplit(url).path))
    columns = "SELECT company, first_seen, job_id, title, url, location, posted, board_posted, indexed_at FROM jobs WHERE "
    query = urlsplit(url).query
    rows = store.db.execute(columns + "url LIKE ?", (f"%{max(words, key=len)}%",)).fetchall() if words else []
    rows = [r for r in rows if _plain_url(r[4]) == wanted]
    # "?id=123" names the job on some sites: then the addresses alone say too little.
    if len(rows) > 1:
        rows = [r for r in rows if urlsplit(html.unescape(r[4])).query == query] or \
               [r for r in rows if r[2] in _ids(url)] or (rows if len({r[4] for r in rows}) == 1 else [])
    if not rows:
        for number in reversed(_ids(url)):
            found = store.db.execute(columns + "job_id = ?", (number,)).fetchall()
            rows = [r for r in found if r[0] == company or urlsplit(r[4]).netloc == urlsplit(url).netloc] or \
                (found if len(found) == 1 and len(number) >= 9 else [])
            if rows:
                break
    if not rows:
        return None
    comp, seen, jid, title, link, place, posted, board, indexed = min(rows, key=lambda r: r[1])
    return comp, seen, Job(id=jid, title=title, url=link, location=place, posted=posted, board_posted=board, indexed=indexed)


def watched_by(companies: list[Company], url: str) -> list[Company]:
    """The watched companies whose board this link belongs to."""
    from .cli import board_key
    found, host = from_url(url), urlsplit(url).netloc.lower()
    if found and found.type == "workday":
        def site(address: str) -> tuple[str, str]:
            return tuple(x.lower() for x in workday_endpoint(address)[:2])
        return [c for c in companies if c.type == "workday" and site(str(c.options["url"])) == site(found.value)]
    if found and found.type in ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "personio", "recruitee", "join", "deel"):
        key = board_key(found.type, found.options())
        return [c for c in companies if board_key(c.type, c.options) == key]
    return [c for c in companies if host in {urlsplit(str(u)).netloc.lower() for u in
                                             (c.options.get("url"), careers_link(c), *(c.options.get("more_urls") or []))}]


def _time(when: datetime) -> str:
    return when.astimezone().strftime("%Y-%m-%d %H:%M")


def _schedule(cfg: Config, store: Store, c: Company) -> tuple[list[str], datetime | None]:
    """How often a company is checked, whether it rests, and its last check."""
    if not c.enabled:
        return [f"{c.name} is switched off (enabled = false)."], None
    at = store.last_checked().get(c.name)
    if at is None:
        return [f"{c.name} has not been checked yet."], None
    last = datetime.fromtimestamp(at, timezone.utc)
    quiet = company_groups([c], store, cfg.retire)[c.name] == "quiet"
    every = check_every_minutes(c, cfg, quiet)
    lines = [f"{c.name} is checked about every {f'{every / 60:g} hours' if every >= 120 else f'{every:g} minutes'}{' (quiet: no matching job yet)' if quiet else ''}; last check about {_time(last)}."]
    failures, wait = (x.get(c.name, 0) for x in store.load_backoff())
    if failures:
        lines.append(f"Its last {failures} check(s) failed, so its jobs are unknown since then"
                     + (f"; it rests for about {wait} more rounds." if wait else "."))
    return lines, last


def _dropped(store: Store, c: Company, job: Job, filters: Filters, fulltime: bool, seen: datetime,
             skip_off_hours: bool, open_page: bool) -> str:
    """The rule that keeps this job from alerting, in the order of a real check (watcher.judge); "" if none."""
    if is_old_posting(c, job, seen):
        if c.type in {"careerkit", "level_index", "ats_index"}:
            return "the listing was outside the alert window (24 hours, or today/yesterday for day-only dates)"
        if c.type == "tech_index":
            return "the posting or its first listing in the internship tracker was older than yesterday"
        return f"its board shows only its newest jobs, and this one was dated more than {OLD_JOB_DAYS} days back when it was found"
    said = store.degrees(c.name).get(job.id)
    if said:
        job = replace(job, degree=said)
    why = filters.why_not(job)
    if why and filters.needs_degree(job):
        return why + ("; its ad accepts no comparable degree either" if said == "" else "; its ad has not been read for a comparable degree")
    if why and open_page and c.type not in MANUAL_LINK_TYPES and filters.needs_description(job):
        try:
            text = page_description(job.url)
        except Exception as e:  # noqa: BLE001 - the page is only a help here
            return f"{why}; its page, which may name the field, can't be read ({e})"
        if filters.matches(Job(job.id, job.title, job.url, job.location, category=text)):
            why = ""
        elif text:
            why = "its title names no field, and neither does the description on its page"
    if why:
        return why
    many = c.type in MANY_EMPLOYERS or bool(c.options.get("many_employers"))
    when = off_hours(job) if skip_off_hours and not many else ""
    if when:
        return f"it is dated at night ({when} German time; settings.skip_off_hours)"
    first_seen = {co: s for co, s in store.db.execute("SELECT company, first_seen FROM jobs WHERE job_id = ?", (job.id,))}
    other = store.seen_elsewhere(c.name, job)
    if other and (_date(first_seen.get(other, "")) or seen) <= seen:
        return f"{other} had listed the same job before, and one job alerts once"
    other = store.same_requisition(c.name, job, set(), wanted=lambda saved: filters.location_ok(saved.location) and filters.abroad_ok(saved),
                                   before=seen.isoformat(timespec="seconds"))
    if other:
        return f"{other} had listed the same Workday requisition before, and one job alerts once"
    board = store.alerted_by_board(c.name, job, "fulltime" if fulltime else "student")
    if board:
        return f"{board} had listed the same job before and alerted it"
    later = {i for (i,) in store.db.execute("SELECT job_id FROM jobs WHERE company = ? AND first_seen >= ?",
                                            (c.name, seen.isoformat(timespec="seconds")))}
    age = repost_age_days(store, c, job, later | {job.id}, seen)
    if age is not None and age < DUPLICATE_DAYS:
        return f"the company had listed the same title {age} day(s) before (posted twice)"
    if age is not None and age >= REPOST_MAX_DAYS:
        return f"it is a repost: the first copy went up {age} days before (likely a ghost job)"
    return ""


def explain(cfg: Config, store: Store, url: str, open_page: bool = True, log: list[dict] | None = None) -> list[str]:
    """The answer, line by line. `log` holds lines of the job-market log, which knows what was decided."""
    if not urlsplit(url).netloc:
        return ["Give the job's whole link, starting with https://"]
    companies = cfg.companies + (cfg.fulltime.searches if cfg.fulltime else [])
    boards = watched_by(companies, url)
    saved = saved_job(store, url, boards[0].name if boards else None)
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if _NEVER_READ.search(host):
        open_page = False
    if saved:
        company = next((c for c in companies if c.name == saved[0]), None)
        if company is None:
            return [f"Saved on {saved[1][:16]} from {saved[0]}, which is no longer watched."]
        return _explain_saved(cfg, store, company, saved[2], _date(saved[1]), open_page, log or [])

    out = []
    if not boards:
        name = name_key(_SAME_SITE.sub("", host).split(".")[0])
        same = [c for c in companies if len(name) >= 4 and name_key(base_name(c.name)) == name]
        if _NEVER_READ.search(host):
            out.append(f"{host} is never read automatically. Check the listing manually.")
        elif same:
            out.append(f"{same[0].name} is watched, but through {careers_link(same[0])}, not through this page.")
        else:
            out.append(f"Not watched: no company in {cfg.path.name} reads {host}. "
                       f'To watch it: uv run jobwatcher add "<its careers page>"')
        boards = same
    job, posted = None, None
    if open_page:
        try:
            page = page_posting(url)
            if page.get("title"):
                job, posted = Job("", page["title"], url, page.get("location") or "", page.get("posted") or ""), _date(page.get("posted") or "")
                out.append(f"The page says: {job.title} | {job.location or 'no place'} | {job.posted or 'no date'}")
        except Exception as e:  # noqa: BLE001 - the answer goes on without the page
            out.append(f"The job's page can't be read ({e}).")
    for c in boards[:3]:
        lines, last = _schedule(cfg, store, c)
        out += lines
        if last is None:
            continue
        # A date without a time may be any hour of that day.
        if posted and posted + (timedelta(days=1) if len(job.posted) <= 10 else timedelta()) > last:
            out.append("The job is as new as the last check or newer: the next check may still find it.")
            continue
        out.append("This job was not in the list the last checks read.")
        words = [t for t in _search_terms(c) if t]
        if words:
            out.append(f"That site is asked for words only: {', '.join(words)}.")
        elif c.type in CAPPED_TYPES or c.options.get("page_param"):
            out.append("Only the newest jobs of that site are read.")
    if job:
        for fulltime, filters in boards[0].judges() if boards else [(False, cfg.filters)]:
            why = filters.why_not(job)
            out.append(f"{'Full-time' if fulltime else 'Student'} filters: " + (f"dropped, {why}." if why else "it would pass."))
    return out


def _explain_saved(cfg: Config, store: Store, c: Company, job: Job, seen: datetime, open_page: bool, log: list[dict]) -> list[str]:
    out = [f"Found on {_time(seen)} at {c.name}: {job.title} | {job.location or 'no place'}"]
    noted = [x for x in log if _plain_url(x.get("url", "")) == _plain_url(job.url)]
    if noted:
        return out + [f"The market log says ({x['seen']}, {x['watcher']} search): {x['status']}." for x in noted]
    for _, name, unsent, _ in store.unsent():
        if name == base_name(c.name) and unsent.id == job.id:
            return out + ["Its alert could not be sent yet; every round tries again."]
    first_check = _date(store.watched_since().get(c.name, ""))
    silent = bool(first_check) and timedelta() <= first_check - seen < timedelta(minutes=10)
    if silent:
        out.append(f"It was already open when {c.name} was first checked with its present settings, which saves everything without alerts.")
    elif first_check and seen < first_check:
        out.append(f"The settings of {c.name} changed later ({_time(first_check)}); what held then isn't known.")
    for fulltime, filters in c.judges():
        why = _dropped(store, c, job, filters, fulltime, seen, cfg.skip_off_hours, open_page)
        if not why and fulltime and cfg.fulltime:
            if (c.name, job.id) in store.over_limit():
                why = "the day's limit of alerts was reached (alert.max_per_day in fulltime.toml); it is on the page of open jobs"
            elif not cfg.fulltime.alert.matches(job) or (c.fulltime_junior_only and not is_junior(job.title)):
                why = "it isn't one of the best fitting jobs ([alert] and junior_only in fulltime.toml); it is on the page of open jobs"
        name = "Full-time" if fulltime else "Student"
        if why:
            out.append(f"{name} search: no alert, because {why}.")
        elif not silent:
            many = c.type in MANY_EMPLOYERS or c.options.get("many_employers")
            out.append(f"{name} search: it passes every rule there is now, so an alert should have gone out then"
                       + (", unless the employer's own board had listed it first (saved jobs don't name the employer)." if many
                          else ", unless a rule was changed since."))
        else:
            out.append(f"{name} search: it passes every rule; only the silent first check held it back.")
    if c.name.endswith(FULLTIME_SUFFIX) or not c.judges():
        out.append("The full-time search is " + ("on." if cfg.fulltime else "off."))
    return out
