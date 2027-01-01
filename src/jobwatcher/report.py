"""Check that a company's board really works, and write run reports."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import MANUAL_LINK_TYPES, SNAPSHOT_TYPES, Company, Filters
import time
from urllib.parse import quote, urlsplit

from .http import FetchError, get_json, request
from .http import paused_sites
from .http import stats as http_stats
from .sources import fetch_jobs


@dataclass
class Verified:
    name: str
    jobs: int = 0
    in_germany: int = 0       # jobs whose location matches the location filter
    with_location: int = 0    # jobs that state a location at all
    matching: int = 0         # jobs that pass all filters (student jobs in Europe)
    link: str = ""            # the job link that was opened
    link_note: str = ""       # what happened when it was opened
    problem: str = ""         # empty when everything is fine
    sample: str = ""          # a matching job title, if any
    unchecked: str = ""       # why the links were not opened this time (not a problem)

    @property
    def ok(self) -> bool:
        return not self.problem


def check_link(url: str) -> tuple[bool, str]:
    """Open a job link. False only when the job is clearly gone or the link is wrong."""
    try:
        request(url, timeout=30)
        return True, "opens"
    except FetchError as e:
        text = str(e)
        if text.startswith(("HTTP 404", "HTTP 410")):
            return False, text.split(" from ")[0]
        # 403/429/5xx usually mean the site does not like automated visits, not a missing job.
        return True, f"could not be opened automatically ({text.split(' from ')[0]})"


# Platforms searched only for student words: an empty result can simply mean no student job
# is open today. For these, 0 results is fine if the board itself is real.
_SEARCHED_PLATFORMS = ("smartrecruiters", "rss", "phenom", "eightfold", "workday")


def _board_answers_without_jobs(company: Company) -> bool:
    if company.type in ("bite", "public_jobs", "nrw") or company.type in SNAPSHOT_TYPES:
        return True
    if company.type not in _SEARCHED_PLATFORMS or not company.options.get("search"):
        return False
    if company.type == "smartrecruiters":   # an unknown company id also answers, with 0 postings
        data = get_json(f"https://api.smartrecruiters.com/v1/companies/{quote(company.require('company'))}"
                        "/postings?limit=1")
        return int(data.get("totalFound") or 0) > 0
    return True   # the feed/site answered with a valid, empty result (errors raise before this)


def no_start_page(company: Company) -> bool:
    """Some softgarden boards (AIXTRON) have a job feed and job pages, but answer 404 at their start page:
    the employer shows the jobs on its own site. A job link that opens is proof enough there. So do some BITE addresses."""
    return company.type in ("bite", "public_jobs") or company.type == "softgarden" and _host(str(company.options.get("url", ""))).endswith(".career.softgarden.de")


def verify_company(company: Company, germany: Filters, open_link: bool = True,
                   require_germany: bool = True) -> Verified:
    v = Verified(company.name)
    try:
        jobs = fetch_jobs(company)
    except Exception as e:  # noqa: BLE001 - reported, not raised
        v.problem = str(e)
        return v
    v.jobs = len(jobs)
    if not jobs:
        if _board_answers_without_jobs(company):
            v.link_note = "board works; no student jobs listed right now"
        else:
            v.problem = "found 0 jobs (wrong board name, or the site has moved)"
        return v
    if (company.filters.locations, company.filters.outside) != (germany.locations, germany.outside):
        germany = Filters(locations=company.filters.locations, outside=company.filters.outside)
    v.with_location = sum(1 for j in jobs if j.location)
    # A SuccessFactors link names the place inside the title; only a few jobs have it apart (ams OSRAM was refused).
    in_title = company.type == "successfactors"
    v.in_germany = sum(1 for j in jobs if (j.location and germany.matches(j)) or (in_title and not j.location and germany.location_ok(j.title)))
    matching = [j for j in jobs if company.filters.matches(j)]
    v.matching = len(matching)
    if matching:
        v.sample = matching[0].title
    if require_germany and germany.locations and v.with_location and not v.in_germany:
        v.problem = f"none of its {v.jobs} jobs is in Europe (per the location filter)"
        return v
    if company.type in MANUAL_LINK_TYPES:
        origin = "Stapply" if company.type == "ats_index" else "GitHub"
        v.link_note = f"{origin} snapshot checked. Board links are for manual use only."
    elif open_link:
        # A feed can still list a job that closed minutes ago, so one dead link is not enough.
        tried = []
        for job in list(dict.fromkeys(matching + jobs))[:3]:
            v.link = job.url
            ok, v.link_note = check_link(job.url)
            if ok:
                break
            tried.append(job.url)
        else:
            v.problem = f"job links do not open: {v.link_note} ({', '.join(tried)})"
            return v
        # The careers page people open from COMPANIES.md must work too.
        page = careers_link(company)
        if page and page not in tried and page != v.link and not no_start_page(company):
            page_ok, page_note = check_link(page)
            if not page_ok:
                v.problem = f"careers page does not open: {page_note} ({page})"
    return v


def quick_verify(company: Company, saved: list, problems: dict[str, str],
                 deadline: float | None = None) -> Verified:
    """Light daily health check: use the jobs the last check saved (`saved`: rows from
    Store.recent) instead of downloading them again. Opens the newest saved job link and the
    careers page (at most 2-4 requests). Past `deadline` (time.monotonic()), nothing is opened:
    the company is marked as not checked, so the health check always ends in time."""
    v = Verified(company.name)
    if company.name in problems:
        v.problem = problems[company.name]
        return v
    v.jobs = len(saved)
    if company.type in MANUAL_LINK_TYPES:
        origin = "Stapply" if company.type == "ats_index" else "GitHub"
        v.unchecked = f"Board links are for manual use only. The scheduled check verifies the {origin} snapshot."
        return v
    if company.type == "workday":
        # All Workday sites share one strict rate limit; the round itself proves the board works.
        v.unchecked = "Workday: links not opened (shared rate limit); the last check worked"
        return v
    if deadline is not None and time.monotonic() > deadline:
        v.unchecked = "not reached before the time limit; the last check worked"
        return v
    if saved:
        tried = []
        for _, _, job in saved:
            ok, v.link_note = check_link(job.url)
            v.link = job.url
            if ok:
                if v.link_note != "opens":
                    v.unchecked = v.link_note
                break
            tried.append(job.url)
        else:
            v.problem = f"job links do not open: {v.link_note} ({', '.join(tried)})"
            return v
    page = careers_link(company)
    # A job link that opened on the careers page's own site (e.g. a Greenhouse board) shows the
    # board works: skip the second request, which matters on sites many companies share.
    if page and page != v.link and not (v.link_note == "opens" and (_host(page) == _host(v.link) or no_start_page(company))):
        page_ok, page_note = check_link(page)
        if not page_ok:
            v.problem = f"careers page does not open: {page_note} ({page})"
        elif page_note != "opens":
            v.unchecked = page_note
    return v


def _host(url: str) -> str:
    return urlsplit(url).netloc.lower()


SHRUNKEN_SHOWN = 30
INCOMPLETE_SHOWN = 30
WENT_SHOWN = 25
# The names of the filters (Filters.dropped_by) in words; the other counts say it themselves.
WENT = {"include": "no student word", "exclude": "unwanted word", "level": "senior", "avoid": "unwanted field",
        "field": "no tech word", "outside": "outside Europe", "abroad": "abroad, not remote"}


def _said(counts: Counter) -> str:
    return ", ".join(f"{n} {WENT.get(what, what)}" for what, n in counts.most_common())


def went_lines(result) -> list[str]:
    """How many new jobs each source had and where each of them went, so that no filter loses any unseen."""
    went = getattr(result, "went", None) or {}
    lines = []
    for fulltime in (False, True):
        total = sum((counts for (_, full), counts in went.items() if full == fulltime), Counter())
        if total:
            lines.append(f"- {'Full-time' if fulltime else 'Student'} search, where the {total.total()} new jobs went: {_said(total)}")
    for company, jobs in sorted((getattr(result, "lost", None) or {}).items()):
        lines.append(f"- **Lost without a reason (a bug): {len(jobs)} new job(s) of {company}, e.g. [{jobs[0].title.replace('|', '/')}]({jobs[0].url})**")
    return lines


def went_table(result) -> list[str]:
    went = sorted((getattr(result, "went", None) or {}).items(), key=lambda kv: (-kv[1].total(), kv[0]))
    if not went:
        return []
    lines = ["", "<details><summary>New jobs by source, and where they went</summary>", "",
             "| Company | Saved before | New | Where the new ones went |", "|---|---:|---:|---|"]
    for (company, fulltime), counts in went[:WENT_SHOWN]:
        name = company + (" (full-time)" if fulltime and not company.endswith("[full-time]") else "")
        lines.append(f"| {name} | {result.known[company]} | {counts.total()} | "
                     f"{_said(counts)} |")
    if len(went) > WENT_SHOWN:
        lines.append(f"\n... and {len(went) - WENT_SHOWN} more sources")
    return lines + ["", "</details>"]


def run_summary(result, companies: int, interval_note: str = "") -> str:
    """Markdown report of one check round (shown on the GitHub Actions run page)."""
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    new = sum(len(v) for v in result.alerted.values())
    lines = [
        f"## jobwatcher check, {when}",
        "",
        f"- Companies: {companies}, of which {len(result.failed)} failed and {len(result.skipped)} are resting after errors",
        f"- New student jobs in Europe: **{new}**",
    ]
    fulltime = getattr(result, "fulltime", None) or {}
    if fulltime:
        lines.append(f"- New full-time jobs (own alert channel): **{sum(len(v) for v in fulltime.values())}**")
    over = getattr(result, "over_limit", None) or {}
    if getattr(result, "page_only", 0) or over:
        lines.append(f"- Other new full-time jobs, not alerted: {getattr(result, 'page_only', 0)} on the page of open jobs (OPEN-FULLTIME.md)"
                     + (f", and **{sum(len(v) for v in over.values())} good ones over the day's limit**, first on that page" if over else ""))
    if getattr(result, "fulltime_note", ""):
        lines.append(f"- **{result.fulltime_note}**")
    if getattr(result, "by_backup", 0):
        lines.append(f"- {result.by_backup} alert(s) went out by Telegram, because ntfy refused them"
                     + (f"; {result.in_doubt} of them got no answer and may be missing" if result.in_doubt else ""))
    if getattr(result, "unsent", 0):
        lines.append(f"- **{result.unsent} alert(s) could not be sent; the next round sends them again**")
    incomplete = getattr(result, "incomplete", None) or {}
    complete = getattr(result, "complete", 0)
    if complete or incomplete:
        lines.append(f"- Lists read this round: {complete} complete, {len(incomplete)} incomplete, {len(result.failed)} failed")
    for name, snapshot in getattr(result, "snapshots", {}).items():
        lines.append(f"- {name} snapshot: {snapshot}")
    if getattr(result, "pause_minutes", 0):
        lines.append(f"- **No round for {result.pause_minutes / 60:.1f} hours before this one** (they should start every 15 minutes)")
    lines += went_lines(result)
    if interval_note:
        lines.append(f"- {interval_note}")
    groups = getattr(result, "groups", None)
    if groups:
        lines.append(f"- Groups: {groups.get('active', 0)} active (listed a matching student job), "
                     f"{groups.get('trial', 0)} on trial (first 14 days), "
                     f"{groups.get('quiet', 0)} quiet (none yet, checked once a day), "
                     f"{groups.get('retired', 0)} retired (none in 60 days, not checked)")
    if result.baselined:
        lines.append(f"- First check (no alerts) for: {', '.join(sorted(result.baselined))}")
    for heading, found in (("New jobs", result.alerted), ("New full-time jobs", fulltime)):
        if found:
            lines += ["", f"### {heading}", "", "| Company | Job |", "|---|---|"]
        for company, jobs in sorted(found.items()):
            for j in jobs:
                title = j.title.replace("|", "/")
                loc = f" ({j.location.replace('|', '/')})" if j.location else ""
                lines.append(f"| {company} | [{title}]({j.url}){loc} |")
    if over:
        lines += ["", "### Full-time jobs over the day's limit, not alerted (first on OPEN-FULLTIME.md)", "", "| Company | Job |", "|---|---|"]
        lines += [f"| {company} | [{j.title.replace('|', '/')}]({j.url}) |" for company, jobs in sorted(over.items()) for j in jobs]
    if getattr(result, "reposts", None):
        lines += ["", "### Reposted jobs, not alerted (first copy up 30+ days ago, likely ghost jobs)", "",
                  "| Company | Job | First up |", "|---|---|---|"]
        for company, items in sorted(result.reposts.items()):
            for j, age in items:
                lines.append(f"| {company} | [{j.title.replace('|', '/')}]({j.url}) | {age} days ago |")
    if getattr(result, "off_hours", None):
        lines += ["", "### Dated at night, not alerted (owner's choice; theses are exempt)", "",
                  "| Company | Job | Dated (German time) |", "|---|---|---|"]
        for company, items in sorted(result.off_hours.items()):
            for j, when in items:
                lines.append(f"| {company} | [{j.title.replace('|', '/')}]({j.url}) | {when} |")
    if getattr(result, "duplicates", None):
        lines += ["", "### Same job listed twice (two sites, or posted again), duplicate held back", "",
                  "| Company | Job | Already listed by |", "|---|---|---|"]
        for company, items in sorted(result.duplicates.items()):
            for j, first in items:
                lines.append(f"| {company} | [{j.title.replace('|', '/')}]({j.url}) | {first.replace('|', '/')} |")
    if result.failed:
        lines += ["", "### Sites that failed (not checked; their jobs are unknown)", "", "| Company | Error |", "|---|---|"]
        in_a_row = getattr(result, "in_a_row", None) or {}
        for company, err in sorted(result.failed.items()):
            times = f" **({in_a_row[company]} times in a row)**" if in_a_row.get(company, 0) >= 3 else ""
            lines.append(f"| {company} | {err.replace('|', '/')}{times} |")
    if incomplete:
        lines += ["", "### Incomplete or odd lists (some of their jobs may be missing or misread)", "", "| Company | Why |", "|---|---|"]
        lines += [f"| {company} | {'; '.join(why).replace('|', '/')[:300]} |" for company, why in sorted(incomplete.items())[:INCOMPLETE_SHOWN]]
        if len(incomplete) > INCOMPLETE_SHOWN:
            lines.append(f"\n... and {len(incomplete) - INCOMPLETE_SHOWN} more")
    titles, facts = getattr(result, "late_pages", None) or (0, 0)
    lines += ["", f"Jobs' own pages read after the checks: {titles} for a generic title, {facts} for a missing place or date"]
    ads, open_to_all = getattr(result, "degree_pages", None) or (0, 0)
    if ads:
        lines += ["", f"Ads of other fields read during the checks: {ads}, of which {open_to_all} accept a comparable degree"]
    if named := getattr(result, "title_pages", 0):
        lines += ["", f"Pages read for jobs whose list gives no title (first checks): {named}"]
    shrunken = getattr(result, "shrunken", None) or []
    if shrunken:
        lines += ["", "### Boards that suddenly lost half their jobs or more (moved, or read wrongly?)", "",
                  "| Company | Before | Now | Since | Lists now (or listed last) |", "|---|---:|---:|---|---|"]
        for company, before, now, since, sample in shrunken[:SHRUNKEN_SHOWN]:
            lines.append(f"| {company} | {before} | {now} | {since[:10]} | {sample.replace('|', '/')[:300]} |")
        if len(shrunken) > SHRUNKEN_SHOWN:
            lines.append(f"\n... and {len(shrunken) - SHRUNKEN_SHOWN} more")
    if result.skipped:
        lines += ["", f"Resting this round: {', '.join(sorted(result.skipped))}"]
        paused = getattr(result, "site_paused", [])
        if paused:
            lines += ["", f"Of these, {len(paused)} waited for a site pause and "
                      f"{len(result.skipped) - len(paused)} for a company cooldown."]
    if due := getattr(result, "priority_due", []):
        waiting = sorted(set(due).intersection(result.deferred))
        lines += ["", f"Priority boards due this round: {len(due)}. Deferred: {len(waiting)}."
                  + (" " + ", ".join(waiting) if waiting else "")]
    if times := getattr(result, "priority_times", {}):
        lines += ["", "<details><summary>Priority boards · minutes since last successful response</summary>", "",
                  "| Board | Minutes |", "|---|---:|"]
        lines.extend(f"| {n} | {age} |" for n, age in sorted(times.items(), key=lambda row: -row[1]))
        lines += ["", "</details>"]
    if getattr(result, "retired", None):
        lines += ["", f"Retired, not checked (no matching student job in 60 days; `jobwatcher prune` removes them): "
                      f"{', '.join(result.retired)}"]
    if getattr(result, "deferred", None):
        lines += ["", f"Waiting for the next round (each site gets at most 9 minutes per round, and no new check starts after 10½ minutes): {len(result.deferred)} companies"]
    if lanes := getattr(result, "deferred_lanes", {}):
        lines += ["", "| Waiting by site | Boards | Longest since success (min) | No recorded success |",
                  "|---|---:|---:|---:|"]
        for lane, (count, oldest, unknown) in sorted(lanes.items(), key=lambda row: -row[1][0]):
            lines.append(f"| {lane} | {count} | {oldest if count > unknown else '—'} | {unknown} |")
    if getattr(result, "not_due", None):
        lines += ["", f"Checked less often (heavy sites), not due this round: {len(result.not_due)} companies"]
    lines += went_table(result)
    requests, refusals = http_stats()
    if requests:
        busiest = sorted(requests.items(), key=lambda kv: -kv[1])[:8]
        lines += ["", f"### Load: {sum(requests.values())} requests to {len(requests)} sites",
                  "", "Busiest sites: " + ", ".join(f"{site} {n}" for site, n in busiest)]
        if refusals:
            lines.append("**Refused (site said slow down / no):** " + ", ".join(
                f"{site} " + "/".join(f"{n}x HTTP {code}" + (" with a bot check or refusal page" if code == 200 else "") for code, n in codes.items())
                for site, codes in sorted(refusals.items())))
        else:
            lines.append("No site refused a request (no HTTP 403 or 429, no bot check).")
        if paused_sites():
            lines.append("**Left alone for the rest of this run (asked for a long pause):** "
                         + ", ".join(paused_sites()))
    return "\n".join(lines) + "\n"


def careers_link(company: Company) -> str:
    """A page a person can open in a browser to see this company's jobs."""
    o = company.options
    t = company.type
    if o.get("careers_url"):   # set when the platform's own board page is hidden or moved
        return str(o["careers_url"])
    if t == "greenhouse":
        return f"https://job-boards.greenhouse.io/{o['board']}"
    if t == "lever":
        return f"https://jobs.{'eu.' if str(o.get('region', '')).lower() == 'eu' else ''}lever.co/{o['site']}"
    if t == "ashby":
        return f"https://jobs.ashbyhq.com/{o['board']}"
    if t == "personio":
        return f"https://{o['account']}.{o.get('domain') or 'jobs.personio.de'}"
    if t == "recruitee":
        return str(o.get("url") or f"https://{o['account']}.recruitee.com")
    if t == "workable":
        return f"https://apply.workable.com/{o['account']}"
    if t == "smartrecruiters":
        return f"https://jobs.smartrecruiters.com/{o['company']}"
    if t == "eightfold":
        return f"{str(o['url']).rstrip('/')}/careers"
    if t == "join":
        return f"https://join.com/companies/{o['company']}"
    if t == "arbeitnow":
        return "https://www.arbeitnow.com/?search=werkstudent"
    if t == "arbeitsagentur":
        return "https://www.arbeitsagentur.de/jobsuche/suche?angebotsart=1&was=Werkstudent%20Informatik"
    if t == "phenom":
        return f"{str(o['url']).rstrip('/')}/search-results?keywords=Werkstudent"
    if t == "eures":
        return "https://europa.eu/eures/portal/jv-se/search?lang=en&keywordsEverywhere=internship"
    url = str(o.get("url", ""))
    if t == "beesite":   # the search address is an API; the jobs themselves open on the career site
        return "https://" + re.sub(r"^https?://", "", url).split("/")[0]
    if t == "softgarden" and ".softgarden.io" in url:
        return f"{url.rstrip('/')}/de/vacancies"
    if t == "cornerstone":
        return f"{url.rstrip('/')}/home?c={_host(url).split('.')[0]}"
    if t == "successfactors":
        return url.rstrip("/") + str(o.get("path") or "/") + "search/?q=Werkstudent"
    if t == "rss" and "/services/rss/" in url:   # the feed's own search page
        return url.split("/services/rss/")[0] + "/search/?q=Werkstudent"
    return url.replace("{search}", "Werkstudent")


def companies_markdown(companies: list[Company], verified: dict[str, Verified] | None = None,
                       *, quick: bool = False) -> str:
    """COMPANIES.md: every watched company with a link to its careers page."""
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Companies watched by jobwatcher",
        "",
        f"Generated from `config.toml` on {when} by `jobwatcher companies-md`. Do not edit by hand:",
        "change `config.toml` (or run `jobwatcher add` / `add-many` / `remove`) and generate it again.",
        "Career sites that are not watched automatically are listed in [CAREER-SITES.md](CAREER-SITES.md).",
        "",
    ]
    if verified:
        ok = sum(1 for v in verified.values() if v.ok)
        students = sum(v.matching for v in verified.values())
        counted = students or any(v.matching for v in verified.values())
        summary = f"**{ok} of {len(verified)} companies OK"
        summary += f"; {students} student jobs in Europe open at check time.**" if counted else \
            " (links checked; job counts are in the run reports).**"
        if quick:
            skipped = sum(bool(v.unchecked) for v in verified.values())
            summary = (f"**Daily health for {len(verified)} companies. {len(verified) - ok} problems, "
                       f"{skipped} skipped or inconclusive link checks.** See regular run reports for job counts.")
        lines += [summary, "",
                  "| Company | Platform | Careers page | Jobs listed | In Europe | Student jobs now | Check |",
                  "|---|---|---|---:|---:|---:|---|"]
    else:
        lines += ["| Company | Platform | Careers page | Paused |", "|---|---|---|---|"]
    for c in sorted(companies, key=lambda c: c.name.lower()):
        link = careers_link(c)
        page = f"[{link.split('://', 1)[-1][:60]}]({link})" if link else ""
        if verified:
            v = verified.get(c.name)
            if v is None:
                lines.append(f"| {c.name} | {c.type} | {page} |  |  |  | paused |")
                continue
            check = ("PROBLEM: " + v.problem.replace("|", "/")[:120] if not v.ok
                     else f"OK ({v.unchecked})" if v.unchecked else "OK")
            if quick and v.ok and v.unchecked:
                check = f"Unchecked ({v.unchecked})"
            if quick:
                lines.append(f"| {c.name} | {c.type} | {page} | | | | {check} |")
                continue
            lines.append(f"| {c.name} | {c.type} | {page} | {v.jobs} | {v.in_germany} | {v.matching} | {check} |")
        else:
            lines.append(f"| {c.name} | {c.type} | {page} | {'yes' if not c.enabled else ''} |")
    return "\n".join(lines) + "\n"
