"""The page of all open jobs that pass the filters (`jobwatcher open`), so a missed alert is no missed job."""

from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Collection

from .alert_text import FIELDS, _REMOTE, _find, _university, freshness, kind_of, short_places
from .config import Filters, base_name, countries_of, field_title, fold, says_remote
from .models import Job
from .store import _cities, name_key, same_employer, same_job_key, same_opening

MOST_BYTES = 470_000   # GitHub shows Markdown files up to 512 KB
_TRACKING = re.compile(r"(?<=[?&])(utm_\w+|feedId)=[^&#]*&?")


def _text(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _cell(text: str) -> str:
    return _text(text).replace("|", "/").replace("[", "(").replace("]", ")")


def _day(job: Job, seen: str) -> datetime:
    """When the job went up: the site's own date, else when it was first seen."""
    from .watcher import _date
    found = [d for d in (_date(job.posted), _date(job.board_posted), _date(seen), _date(job.earlier_listing)) if d is not None]
    return min(found) if found else datetime.min.replace(tzinfo=timezone.utc)


def _who(company: str, job: Job) -> str:
    return job.employer or _university(job.url) or base_name(company)


def _without_town(title: str) -> str:
    """"Software Engineer, AI Data - Reno, NV, USA" without its last part: some remote jobs are listed once per town."""
    start, dash, end = title.rpartition(" - ")
    return start if dash and countries_of(end) else title


def without_glued_town(title: str, place: str, where: str) -> str:
    """A title read from the job's address carries the town at its "start" or "end" (watcher.titles_from_links): "Waiblingen Praktikum
    Data" in "Waiblingen, BW, Germany" is "Praktikum Data". Only a town that the job's own page names is taken off."""
    words = title.split()
    plain = lambda w: re.sub(r"[^a-z0-9]", "", fold(w.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")))   # noqa: E731
    for town in (p.split(",")[0].split() for p in re.split(r"[;|]", place)):
        n = len(town)
        if not n or len(words) < n + 2:
            continue
        if [plain(w) for w in (words[:n] if where == "start" else words[-n:])] == [plain(w) for w in town]:
            words = words[n:] if where == "start" else words[:-n]
            break
    return re.sub(r"\b([wmfd]) ([wmfd]) ([dx])$", r"(\1/\2/\3)", " ".join(words))


def _different_towns(a: Job, b: Job) -> bool:
    """A historical index copy in one town must not age a new opening in another."""
    if not (a.indexed or b.indexed or a.board_posted or b.board_posted):
        return False
    here, there = _cities(a.location), _cities(b.location)
    return bool(here and there and here.isdisjoint(there))


def _openings(rows: list[tuple[str, str, Job]]) -> list[list[tuple[str, str, Job]]]:
    """The jobs that are one opening: the same title of one employer in several towns, or also on a job board."""
    groups: dict[str, list[tuple[str, list]]] = {}
    # The employer's own site first, so its link is the one shown.
    for seen, company, job in sorted(rows, key=lambda r: (bool(r[2].employer), r[1], r[2].id)):
        who = name_key(job.employer or base_name(company))
        same = groups.setdefault(same_job_key(_without_town(job.title) if job.fulltime else job.title), [])
        for key, found in same:
            if (key == who or same_employer(key, who)) and not _different_towns(job, found[0][2]):
                found.append((seen, company, job))
                break
        else:
            same.append((who, [(seen, company, job)]))
    return _joined([x for same in groups.values() for x in same])


def _joined(openings: list[tuple[str, list]]) -> list[list[tuple[str, str, Job]]]:
    """Also one opening: a title that carries the town ("Werkstudent Reporting (Heidenheim, BW (DE))") or has lost its
    umlauts, next to the plain one on a job board or a second site of the employer (Voith, ING, Bertelsmann, 2026-12-25)."""
    by_name: dict[str, list[list]] = {}
    for who, found in openings:
        by_name.setdefault(who, []).append(found)
    names = sorted(by_name, key=len)
    for i, who in enumerate(names):
        near = [by_name[who]] + [by_name[other] for other in names[i + 1:] if same_employer(who, other)]
        for mine in by_name[who]:
            for others in near:
                for other in others:
                    if mine and other and other is not mine and _same(mine[0][2], other[0][2]):
                        # The employer's own site stays first, so its link is the one shown.
                        both = sorted(mine + other, key=lambda r: bool(r[2].employer))
                        mine[:], other[:] = both, []
    return [found for _, found in openings if found]


def _same(a: Job, b: Job) -> bool:
    return not _different_towns(a, b) and (same_opening(a.title, a.location, b) or same_opening(b.title, b.location, a))


def _by_degree(found: list[tuple[str, str, Job]]) -> str:
    """The ad's words, if this opening is here only because it accepts a comparable degree: no copy of it is of a wanted field."""
    return found[0][2].degree if all(j.degree for _, _, j in found) else ""


def _line(found: list[tuple[str, str, Job]]) -> tuple[datetime, str, Job, int]:
    from .watcher import _date
    _, company, job = found[0]
    if job.indexed:
        # A previous ID can expire. Keep all IDs for saved marks, but link to the latest listing.
        job = max((j for _, _, j in found if j.indexed), key=lambda j: (j.board_posted, j.indexed))
    places = dict.fromkeys(p.strip() for _, _, j in found for p in j.location.split(";") if p.strip())
    # A later board copy must not put an old opening back at the front. A baseline copy
    # without any publication date cannot establish that the opening is fresh either.
    day, oldest = min(((_day(j, s), j) for s, _, j in found), key=lambda x: x[0])
    # Evidence that an undated opening was already present, never a sorting or posting date.
    observed = min((j.first_seen for s, _, j in found if not s and j.first_seen), default="")
    shown = replace(job, location="; ".join(places), first_seen=min(s for s, _, _ in found),
                    observed_by=observed if day.year == 1 else "",
                    posted=oldest.posted if _date(oldest.posted) == day else "",
                    board_posted=oldest.board_posted if _date(oldest.board_posted) == day else "",
                    earlier_listing=oldest.earlier_listing if _date(oldest.earlier_listing) == day else "",
                    note=next((j.note for _, _, j in found if j.note), ""), degree=_by_degree(found))
    return day, _who(company, job), shown, max(1, sum(not j.earlier_listing for _, _, j in found))


def _newest_first(x: tuple[datetime, str, Job, int]) -> tuple:
    return -x[0].timestamp() if x[0].year > 1 else 0, x[1].lower(), x[2].title


def merged(rows: list[tuple[str, str, Job]]) -> list[tuple[datetime, str, Job, int]]:
    """One line per opening, newest first."""
    return sorted((_line(found) for found in _openings(rows)), key=_newest_first)


def _fitting(rows: list[tuple[str, str, Job]], filters: Filters) -> list[tuple[str, str, Job]]:
    # The filters may have changed since a job was noted; without a place, the title may name one ("Mladá Boleslav Stáž").
    fits = lambda place, job: filters.location_ok(place) and filters.abroad_ok(replace(job, location=place))   # noqa: E731
    def unwanted(job: Job) -> bool:
        # A saved job may have qualified by its page, which is not stored. Revisit field
        # decisions only where field_title identified misleading evidence.
        if job.degree:      # everything that judged it is known
            return filters.dropped_by(job) not in (None, "", "outside", "abroad")
        title = fold(job.title)
        changed = field_title(title) != title
        if filters.student is not None and not changed:
            return False
        reason = filters.dropped_by(job)
        return (filters.student is None and reason == "exclude") or (changed and reason in {"field", "avoid"})

    return [r for r in rows if fits(r[2].location or r[2].title, r[2]) and not unwanted(r[2])]


def _live_in(filters: Filters, found: list[tuple[str, str, Job]]) -> list[str]:
    """Where one may live for the job, by all its copies; empty as soon as one of them doesn't say."""
    said = [filters.live_in(j) for _, _, j in found]
    return list(dict.fromkeys(x for names in said for x in names)) if all(said) else []


def _from_germany(live: list[str]) -> bool | None:
    return True if {"Germany", "Europe", "Worldwide"} & set(live) else False if live else None


def _kind(job: Job, search: str) -> str:
    """The remote list holds student jobs too: "Internship" before "Full-time junior"."""
    full = Job(job.id, job.title, job.url, fulltime=search != "student")
    return (kind_of(Job(job.id, job.title, job.url)) if full.fulltime else "") or kind_of(full)


def _link(job: Job) -> str:
    return _TRACKING.sub("", job.url).rstrip("?&").replace(" ", "%20").replace(")", "%29").replace("|", "%7C")


def _id(company: str, job: Job) -> str:
    return hashlib.sha1(f"{company}|{job.id}".encode()).hexdigest()[:12]


def data(rows: list[tuple[str, str, Job]], filters: Filters, search: str = "student", now: datetime | None = None,
         best: Filters | None = None, alerts: Collection[tuple[str, bool, str, Job]] = ()) -> str:
    """The same jobs for a program (the Apply Assistant's job page), without a limit on their number. Per job: ids (every
    copy, so a mark set on one stays when another becomes the link), title, employer, place, url, day (posted, "" if
    unknown), seen (first seen here, "" if it was there before), kind, field, remote, board (found on a job board),
    openings; one of another field quotes how its ad accepts a comparable degree (degree); full-time jobs also say whether they are worth an alert (best). A job that went to the phone says when
    (alerted). `alerts` (Store.alerts) that are no open job any more stand in a list of their own, "alerts_gone"."""
    now = now or datetime.now(timezone.utc)
    out = []
    sent = {(company, j.id): at for at, _, company, j in alerts}
    for found in sorted(_openings(_fitting(rows, filters)), key=lambda f: _newest_first(_line(f))):
        day, employer, job, copies = _line(found)
        row = {"ids": [_id(c, j) for _, c, j in found],
               "title": _text(job.title), "employer": _text(employer), "place": _text(job.location), "url": _link(job),
               "day": f"{day:%Y-%m-%d}" if day.year > 1 else "", "seen": job.first_seen,
               "kind": _kind(job, search), "freshness": freshness(job, now), "observed_by": job.observed_by,
               "field": [name for _, name in _find(FIELDS, field_title(fold(job.title)))],
               "remote": any(says_remote(_REMOTE, fold(x)) for x in (job.title, job.location)), "board": bool(found[0][2].employer), "openings": copies}
        # Timestamps belong to individual sources. Keep them tied to each stable copy id.
        row["timestamps"] = [
            {"id": _id(c, j), "source": base_name(c), "posted": j.posted, "board_posted": j.board_posted,
             "updated": j.updated, "indexed": j.indexed, "first_seen": j.first_seen or s, "baseline": not s,
             "earlier_listing": j.earlier_listing}
            for s, c, j in found
        ]
        if at := max((sent.pop((c, j.id), "") for _, c, j in found), default=""):
            row["alerted"] = at
        # Another field, but the ad accepts a comparable degree: its words. Never one of the best.
        if job.degree:
            row["degree"] = _text(job.degree)
        if best:
            row["best"] = not job.degree and best.matches(replace(job, location=job.location or job.title))
        if filters.remote_only:      # where one may live for it ([]: it doesn't say), and whether that includes Germany (None: it doesn't say)
            row["live"] = _live_in(filters, found)
            row["from_germany"] = _from_germany(row["live"])
        out.append(row)
    gone = [{"ids": [_id(company, job)], "title": _text(job.title), "employer": _text(job.employer or base_name(company)), "place": _text(job.location),
             "url": _link(job), "alerted": at, "gone": closed, "kind": _kind(job, search), "field": [name for _, name in _find(FIELDS, fold(job.title))]}
            for at, closed, company, job in alerts if (company, job.id) in sent]
    head = {"search": search, "written": f"{now:%Y-%m-%dT%H:%MZ}", "count": len(out), "alerts_gone": gone}
    # One job per line, so git stores only the lines that changed.
    return json.dumps(head)[:-1] + ', "jobs": [\n' + ",\n".join(json.dumps(r, ensure_ascii=False) for r in out) + "\n]}\n"


PARTS = [("New in the last 24 hours", 1), ("Last 7 days", 7), ("Last 30 days", 30), ("Older, or age unknown", None)]


def page(rows: list[tuple[str, str, Job]], filters: Filters, search: str = "student", now: datetime | None = None) -> str:
    return pages(rows, filters, search, now)[0]


def pages(rows: list[tuple[str, str, Job]], filters: Filters, search: str = "student", now: datetime | None = None,
          best: Filters | None = None, over_limit: Collection[tuple[str, str]] = (), most: int = 1, degree: bool = False) -> list[str]:
    """The page, and its continuations when it is too long for one file (at most `most` files).
    `best`: which full-time jobs are worth an alert; they stand first in each part. `over_limit`: those
    the day's limit kept from alerting. `degree`: the page of the jobs of other fields whose ads accept a comparable degree;
    the normal page leaves them out."""
    from .watcher import _date, _german_time
    now = now or datetime.now(timezone.utc)
    rows = _fitting(rows, filters)
    rows = [(seen, company, replace(j, note=" (no alert: over the day's limit)" if (company, j.id) in over_limit else "")) for seen, company, j in rows]
    jobs = [x for x in merged(rows) if bool(x[2].degree) is degree]
    what = "student" if search == "student" else "remote" if filters.remote_only else "full-time"
    lines = [f"# Open {what} jobs", "",
             f"{len(jobs)} open jobs that pass the filters, newest first. Written {now:%Y-%m-%d %H:%M} UTC, after every round. "
             "A job disappears when its employer takes it down (on some job boards up to 14 days later). "
             "The date uses the earliest posting, board listing or first sighting. An edit does not reset it.", ""]
    if filters.remote_only:
        lines += ["Only fully remote jobs: full-time ones, and internships and other student jobs outside Germany. **Most remote jobs are only for people who live in the country they name**; those open to "
                  "people in Germany stand first in each part. Some come from Himalayas, Jobicy, Remote OK, Working Nomads and "
                  "We Work Remotely; their links lead there.", ""]
    if degree:
        lines[0] += " of other fields that accept a comparable degree"
        lines[2:2] = ["Not software, AI or data, but the ad itself takes other subjects too; its words stand under the title.", ""]
    if best:
        lines += ["Only the best fitting jobs are alerted ([alert] in fulltime.toml); they stand first in each part. The others get no alert.", ""]
    out, left, shown, size = [], jobs, 0, 0
    for title, days in PARTS:
        # Newest first, so each part ends where the first older job stands.
        end = next((i for i, j in enumerate(left) if days and now - j[0] > timedelta(days=days)), len(left))
        part, left = left[:end], left[end:]
        groups = [(title, part)]
        if filters.remote_only:
            said = [_from_germany(filters.live_in(j[2])) for j in part]
            groups = [(f"{title}: {name}", [j for j, s in zip(part, said, strict=True) if s is answer]) for answer, name in
                      ((True, "open to people in Germany"), (None, "doesn't say where you must live"), (False, "only for people living elsewhere"))]
        if best:
            good = [best.matches(replace(j[2], location=j[2].location or j[2].title)) for j in part]
            groups = [(f"{title}: best fitting", [j for j, g in zip(part, good, strict=True) if g]), (f"{title}: others", [j for j, g in zip(part, good, strict=True) if not g])]
        for name, group in groups:
            head = [f"## {name} ({len(group)})", "", "| Date | Kind | Job | Employer | Place | Freshness | First seen (Berlin) |", "|---|---|---|---|---|---|---|"]
            if group and size <= MOST_BYTES:
                lines += head
            for day, employer, job, copies in group:
                if size > MOST_BYTES:
                    if len(out) + 1 >= most:
                        break
                    out.append(lines)
                    lines, size = [f"# Open {what} jobs, page {len(out) + 1}", "", *head], 0
                more = f" ({copies} openings)" if copies > 1 else ""
                date = f"{day:%d.%m.%Y}" if day.year > 1 else ""
                job_kind = _kind(job, search)
                seen = _date(job.first_seen)
                local = _german_time(seen).strftime("%d.%m.%Y %H:%M") if seen else ""
                said = f"<br>*{_cell(job.degree)[:220]}*" if degree else ""
                lines.append(f"| {date} | {job_kind} | [{_cell(job.title)}]({_link(job)}){more}{job.note}{said} | {_cell(employer)} | {_cell(short_places(job.location, 3))} | {freshness(job, now)} | {local} |")
                shown += 1
                size += len(lines[-1].encode()) + 1
            if group and size <= MOST_BYTES:
                lines.append("")
    if len(jobs) > shown:
        lines += ["", f"... and {len(jobs) - shown} older ones."]
    out.append(lines)
    if len(out) > 1:
        out[0][4:4] = [f"The list goes on in {len(out) - 1} more file(s) next to this one, named -2, -3...", ""]
    if any(company.startswith("Level (jobsbylevel.com)") for _, company, _ in rows):
        for part in out:
            part += ["", "Includes filtered [Level (jobsbylevel.com)](https://jobsbylevel.com/) listings "
                     "via [AI Jobs List](https://github.com/finalburner/ai-jobs-list) "
                     "under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)."]
    return ["\n".join(x) + "\n" for x in out]
