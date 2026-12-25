"""The page of all open jobs that pass the filters (`jobwatcher open`), so a missed alert is no missed job."""

from __future__ import annotations

import html
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .alert_text import kind_of, short_places
from .config import Filters, base_name
from .models import Job
from .store import name_key, same_employer, same_job_key

MOST_BYTES = 470_000   # GitHub shows Markdown files up to 512 KB
_TRACKING = re.compile(r"(?<=[?&])(utm_\w+|feedId)=[^&#]*&?")


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text)).replace("|", "/").replace("[", "(").replace("]", ")").strip()


def _day(job: Job, seen: str) -> datetime:
    """When the job went up: the site's own date, else when it was first seen."""
    from .watcher import _date
    found = [d for d in (_date(job.posted), _date(seen)) if d is not None]
    return min(found) if found else datetime.min.replace(tzinfo=timezone.utc)


def merged(rows: list[tuple[str, str, Job]]) -> list[tuple[datetime, str, Job, int]]:
    """One line per opening: the same title of one employer in several towns, or also on a job board."""
    groups: dict[str, list[tuple[str, list]]] = {}
    # The employer's own site first, so its link is the one shown.
    for seen, company, job in sorted(rows, key=lambda r: (bool(r[2].employer), r[1], r[2].id)):
        who = name_key(job.employer or base_name(company))
        same = groups.setdefault(same_job_key(job.title), [])
        for key, found in same:
            if key == who or same_employer(key, who):
                found.append((seen, company, job))
                break
        else:
            same.append((who, [(seen, company, job)]))
    out = []
    for same in groups.values():
        for _, found in same:
            seen, company, job = found[0]
            places = dict.fromkeys(p.strip() for _, _, j in found for p in j.location.split(";") if p.strip())
            shown = Job(job.id, job.title, job.url, "; ".join(places), job.posted, employer=job.employer)
            out.append((max((_day(j, s) for s, _, j in found), key=lambda d: d.timestamp() if d.year > 1 else 0), job.employer or base_name(company), shown, len(found)))
    return sorted(out, key=lambda x: (-x[0].timestamp() if x[0].year > 1 else 0, x[1].lower(), x[2].title))


def page(rows: list[tuple[str, str, Job]], filters: Filters, search: str = "student", now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    # The filters may have changed since a job was noted; without a place, the title may name one ("Mladá Boleslav Stáž").
    fits = lambda place, job: filters.location_ok(place) and filters.abroad_ok(replace(job, location=place))   # noqa: E731
    rows = [r for r in rows if fits(r[2].location or r[2].title, r[2])]
    jobs = merged(rows)
    what = "student" if search == "student" else "full-time"
    lines = [f"# Open {what} jobs", "",
             f"{len(jobs)} open jobs that pass the filters, newest first. Written {now:%Y-%m-%d %H:%M} UTC, after every round. "
             "A job disappears when its employer takes it down (on some job boards up to 14 days later).", ""]
    parts = [("New in the last 24 hours", 1), ("Last 7 days", 7), ("Last 30 days", 30), ("Older, or age unknown", None)]
    left, shown, size = jobs, 0, 0
    for title, days in parts:
        part = [j for j in left if days is None or now - j[0] <= timedelta(days=days)]
        left = [j for j in left if j not in part] if days else []
        if not part:
            continue
        if size > MOST_BYTES:
            break
        lines += [f"## {title} ({len(part)})", "", "| Date | Kind | Job | Employer | Place |", "|---|---|---|---|---|"]
        for day, employer, job, copies in part:
            more = f" ({copies} openings)" if copies > 1 else ""
            date = f"{day:%d.%m.%Y}" if day.year > 1 else ""
            job_kind = kind_of(Job(job.id, job.title, job.url, fulltime=search != "student"))
            url = _TRACKING.sub("", job.url).rstrip("?&").replace(" ", "%20").replace(")", "%29").replace("|", "%7C")
            lines.append(f"| {date} | {job_kind} | [{_cell(job.title)}]({url}){more} | {_cell(employer)} | {_cell(short_places(job.location, 3))} |")
            shown += 1
            size += len(lines[-1].encode()) + 1
            if size > MOST_BYTES:
                break
        lines.append("")
    if len(jobs) > shown:
        lines.append(f"... and {len(jobs) - shown} older ones.")
    return "\n".join(lines) + "\n"
