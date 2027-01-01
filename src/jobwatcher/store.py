"""Remember which jobs have already been seen, in a local SQLite file."""

from __future__ import annotations

import html
import json
import re
import sqlite3
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urlsplit

from .config import base_name, fold
from .models import Job

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    company     TEXT NOT NULL,
    job_id      TEXT NOT NULL,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    location    TEXT NOT NULL DEFAULT '',
    posted      TEXT NOT NULL DEFAULT '',
    first_seen  TEXT NOT NULL,
    board_posted TEXT NOT NULL DEFAULT '',
    updated      TEXT NOT NULL DEFAULT '',
    indexed_at   TEXT NOT NULL DEFAULT '',
    earlier_listing TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (company, job_id)
);
CREATE TABLE IF NOT EXISTS snapshots (
    company TEXT PRIMARY KEY,
    version TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_by_id ON jobs (job_id);
CREATE TABLE IF NOT EXISTS companies (
    name          TEXT PRIMARY KEY,
    baselined_at  TEXT NOT NULL,
    fingerprint   TEXT
);
CREATE TABLE IF NOT EXISTS checked (
    name  TEXT PRIMARY KEY,
    at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS last_success (
    name  TEXT PRIMARY KEY,
    at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS useful (
    name        TEXT PRIMARY KEY,
    last_match  TEXT NOT NULL      -- last time this company listed a job that passed its filters
);
CREATE TABLE IF NOT EXISTS unsent (
    channel  TEXT NOT NULL,        -- alerts that could not be sent; tried again every round
    company  TEXT NOT NULL,
    job      TEXT NOT NULL,        -- the whole job as JSON
    since    TEXT NOT NULL,
    PRIMARY KEY (channel, company, job)
);
CREATE TABLE IF NOT EXISTS board_alerts (
    employer  TEXT NOT NULL,       -- alerts of job boards: the employer's own site may list the job later
    title     TEXT NOT NULL,
    place     TEXT NOT NULL,
    search    TEXT NOT NULL,       -- student or full-time: each has its own alerts
    board     TEXT NOT NULL,
    at        TEXT NOT NULL,
    PRIMARY KEY (employer, title, place, search)
);
CREATE TABLE IF NOT EXISTS page_facts (
    company   TEXT NOT NULL,       -- place and date of open jobs whose list names none, from their own pages; asked for once.
    job_id    TEXT NOT NULL,       -- Kept apart from `jobs`, so a list without places isn't taken for one that has changed
    location  TEXT NOT NULL,
    posted    TEXT NOT NULL,
    PRIMARY KEY (company, job_id)
);
CREATE TABLE IF NOT EXISTS unread (
    company  TEXT NOT NULL,        -- new jobs whose own page could not be read yet, and how often it was tried
    job_id   TEXT NOT NULL,
    tries    INTEGER NOT NULL,
    PRIMARY KEY (company, job_id)
);
CREATE TABLE IF NOT EXISTS listed (
    name    TEXT PRIMARY KEY,
    jobs    INTEGER NOT NULL,      -- how many jobs the last check listed
    before  INTEGER NOT NULL,      -- how many it listed before it lost half of them or more, else the same
    since   TEXT NOT NULL,         -- when it lost them
    sample  TEXT NOT NULL          -- three of the jobs it lists now
);
CREATE TABLE IF NOT EXISTS open_jobs (
    company      TEXT NOT NULL,    -- jobs that pass a search's filters, and when they were last listed
    job_id       TEXT NOT NULL,
    search       TEXT NOT NULL,    -- student or full-time
    employer     TEXT NOT NULL,    -- named by a job board
    wanted       INTEGER NOT NULL, -- 0: its own page showed that it doesn't fit; below 0: its page must still be read (-2: tried once); -100 and below: its ad must be read for the degrees it accepts
    last_listed  TEXT NOT NULL,
    closed       TEXT NOT NULL,    -- when it was found gone; '' while it is open
    PRIMARY KEY (company, search, job_id)
);
CREATE TABLE IF NOT EXISTS degrees (
    company  TEXT NOT NULL,        -- open jobs of other fields whose ad was read once for "or a comparable degree" (degree.py)
    job_id   TEXT NOT NULL,
    said     TEXT NOT NULL,        -- the ad's own words; '' if it doesn't accept one
    PRIMARY KEY (company, job_id)
);
CREATE TABLE IF NOT EXISTS fulltime_alerts (
    company  TEXT NOT NULL,        -- full-time jobs worth an alert, to keep to the day's limit
    job_id   TEXT NOT NULL,
    at       TEXT NOT NULL,
    alerted  INTEGER NOT NULL,     -- 0: over the limit, so it is only on the page of open jobs
    PRIMARY KEY (company, job_id)
);
CREATE TABLE IF NOT EXISTS alerts (
    company  TEXT NOT NULL,        -- every job that went to the phone, for the list of phone alerts (open-jobs.json)
    job_id   TEXT NOT NULL,
    search   TEXT NOT NULL,        -- student / fulltime
    at       TEXT NOT NULL,
    PRIMARY KEY (company, job_id)
);
CREATE TABLE IF NOT EXISTS last_round (
    id  INTEGER PRIMARY KEY CHECK (id = 1),   -- one row: when the last round started
    at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS backoff (
    name      TEXT PRIMARY KEY,
    failures  INTEGER NOT NULL,
    wait      INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS site_pauses (
    site TEXT PRIMARY KEY,
    until REAL NOT NULL
);
"""


@lru_cache(maxsize=20000)
def name_key(name: str) -> str:
    """An employer's name without legal form, country or group words, for comparing names:
    "Telefónica Germany GmbH & Co. OHG" and "Telefonica Germany" both become "telefonica"."""
    text = re.sub(r"\b(gmbh|ag|se|kgaa|kg|co|ohg|ug|mbh|ggmbh|e ?v|inc|ltd|llc|plc|bv|nv|sa|sas|srl|spa|ab|as|oy"
                  r"|holding|deutschland|germany|group|gruppe|international|haftungsbeschrankt)\b", " ",
                  re.sub(r"[^a-z0-9]+", " ", fold(name)))
    return re.sub(r"[^a-z0-9]", "", text)


@lru_cache(maxsize=50000)
def same_job_key(text: str) -> str:
    """Title or place reduced for comparing postings: accents, case, punctuation and a
    "Copy of" prefix (left by some job systems when a job is posted again) don't count."""
    # "Werkstudent:in", "Werkstudent*in", "Praktikant/-in" are the same words with another ending.
    text = re.sub(r"(?<=\w)[:*_/·](?:-)?(?:innen|in|r|n|e)\b", "", fold(text))
    # Gender tags in words: NEURA posts each job as "(Mensch)" and as "(human)" (owner's report, 2026-12-25).
    text = re.sub(r"\((?:mensch\w*|humans?|all humans)\)", " ", text)
    # C, C++ and C# are three different jobs.
    text = re.sub(r"(?<![a-z0-9])([cf])(\+\+|#)", lambda m: m[1] + ("pp" if m[2] == "++" else "sharp"), text)
    text = re.sub(r"\W+", " ", text).strip()
    text = re.sub(r"^(copy of|kopie von) |( (copy|kopie))+( \d+)?$", "", text)
    # The same job in two languages, or with other gender tags, is the same job (SAP posted
    # "Werkstudent (f/m/d) - X" and "Working Student (f/m/d) - X" 11 minutes apart, 2026-12-16).
    text = re.sub(r"\b[mwfdx] [mwfdx]( (?:[mwfdx]|div))?( [mwfdx])?\b|\((?:gn)\)|\bgn$|\b[mwfdx]{3,4}\b|\b(all genders?|alle geschlechter)\b", " ", text)
    for words, same in ((r"werkstudent(in|innen|en)?|working students?|student assistant", "werkstudent"),
                        (r"praktikum|praktikant(in)?|pflichtpraktikum|internship|intern|stage|stagiaire|tirocinio", "intern"),
                        (r"abschlussarbeit|masterarbeit|bachelorarbeit|(master |bachelor )?thesis", "thesis")):
        text = re.sub(rf"\b({words})\b", same, text)
    return re.sub(r"\s+", " ", text).strip()


def workday_link(url: str) -> tuple[str, str, str]:
    """(site, requisition number, title in the link) of a Workday job: ".../Data-Analyst_JR_2024_00123-1" is
    JR_2024_00123-1, all after the first "_". Empty for other links, and for a number too short to name one job."""
    parts = urlsplit(url)
    words, _, number = parts.path.rstrip("/").rsplit("/", 1)[-1].lower().partition("_")
    if not parts.netloc.endswith((".myworkdayjobs.com", ".myworkdaysite.com")) or len(re.findall(r"\d", _without_copy(number))) < 3:
        return "", "", ""
    # Many employers share myworkdaysite.com: there the path names the employer (/en-US/recruiting/<employer>/...).
    employer = re.search(r"/recruiting/([^/]+)/", parts.path) if parts.netloc.endswith(".myworkdaysite.com") else None
    return parts.netloc + (f"/{employer[1].lower()}" if employer else ""), number, words


def _without_copy(number: str) -> str:
    """Workday numbers the copies of a job on other sites: R0456000-1 and R0456000-2 are R0456000."""
    return re.sub(r"-\d{1,2}$", "", number)


def same_employer(a: str, b: str) -> bool:
    """True if two name_key()s are one employer: "voith" and "voithhydro"."""
    return len(a) >= 3 and len(b) >= 3 and (a in b or b in a)


@lru_cache(maxsize=50000)
def _without_umlauts(title: str) -> str:
    """Workday's links lose these letters: "Digitale Vermgensverwaltung" is "Digitale Vermögensverwaltung" (ING, 2026-12-25)."""
    return same_job_key(re.sub(r"[^\x00-\x7f]", lambda m: "" if m[0].isalpha() else m[0], html.unescape(title)))


def same_opening(saved: str, saved_place: str, job: Job) -> bool:
    """True if a saved title is this job's, also when the saved one carries the place, as some feeds
    write it: "Werkstudent Reporting (Heidenheim, BW (DE))" is "Werkstudent Reporting" in Heidenheim."""
    a, b = same_job_key(html.unescape(saved)), same_job_key(html.unescape(job.title))
    if a == b or _without_umlauts(saved) == _without_umlauts(job.title) != "":
        return True
    if len(b.split()) < 3 or f" {b} " not in f" {a} ":
        return False
    extra = f" {a} ".replace(f" {b} ", " ", 1).split()
    place = set(same_job_key(f"{job.location} {saved_place}").split())
    return any(w in place for w in extra) and all(w in place or len(w) == 2 or w in ("germany", "deutschland") for w in extra)


_CITY = {"munich": "munchen", "cologne": "koln", "nuremberg": "nurnberg", "vienna": "wien", "hanover": "hannover", "brunswick": "braunschweig"}


def _cities(location: str) -> set[str]:
    """The town words of each place: "Munich, Bayern, Germany; Köln" gives munchen and koln."""
    towns = (fold(p).split(",")[0] for p in re.split(r"[;|]", location or ""))
    return {_CITY.get(w, w) for t in towns for w in re.findall(r"[a-z]{4,}", t)} - {"germany", "deutschland", "remote", "hybrid"}


def _places(location: str) -> frozenset[str]:
    """The places of a job in any order: "Berlin; Munich" is "Munich; Berlin"."""
    return frozenset(k for k in (same_job_key(p) for p in re.split(r"[;|]", location or "")) if k)


def _index_key(job: Job) -> tuple[str, str, str] | None:
    """Keep title qualifiers and the whole town name. Partial employer or town matches are unsafe."""
    employer = name_key(job.employer)
    town = same_job_key(job.location.split(",")[0])
    title = same_job_key(html.unescape(job.title))
    if town in {"remote", "germany", "deutschland", "hybrid"}:
        town = same_job_key(job.location)
    if len(employer) < 3 or not title or not town:
        return None
    return employer, title, _CITY.get(town, town)


# A board that suddenly lists half its jobs or fewer has often moved, or is read wrongly now. Small
# boards halve all the time. After SHRUNK_DAYS the new number is taken as normal.
SHRUNK_MIN_JOBS = 10
SHRUNK_DAYS = 7
# Open jobs (note_open).
OPEN_CAPPED_DAYS = 14
STALE_DAYS = 14
KEEP_CLOSED_DAYS = 400
# open_jobs.wanted of a job of another field whose ad must still be read (degree.py); -101: tried once.
ASK_DEGREE = -100


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _queued(job: Job) -> str:
    # The serialized job is part of the key. Old pending alerts lack the optional timestamps.
    fields = asdict(replace(job, ad=""))
    del fields["ad"]
    for key in ("first_seen", "board_posted", "updated", "indexed", "earlier_listing", "observed_by", "degree"):
        if not fields[key]:
            del fields[key]
    return json.dumps(fields, sort_keys=True)


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(_SCHEMA)
        # Databases from older versions lack the settings fingerprint; add it (NULL = unknown settings).
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(companies)")}
        if "fingerprint" not in columns:
            with self.db:
                self.db.execute("ALTER TABLE companies ADD COLUMN fingerprint TEXT")
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}
        for column in ("board_posted", "updated", "indexed_at", "earlier_listing"):
            if column not in columns:
                self.db.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")

    def close(self) -> None:
        self.db.close()

    def is_baselined(self, company: str, fingerprint: str | None = None) -> bool:
        """True if this company was checked before with the same settings (fingerprint)."""
        row = self.db.execute("SELECT fingerprint FROM companies WHERE name = ?", (company,)).fetchone()
        if row is None:
            return False
        return fingerprint is None or row[0] == fingerprint

    def mark_baselined(self, company: str, fingerprint: str | None = None) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO companies (name, baselined_at, fingerprint) VALUES (?, ?, ?) "
                "ON CONFLICT(name) DO UPDATE SET baselined_at = excluded.baselined_at, "
                "fingerprint = excluded.fingerprint",
                (company, _now(), fingerprint),
            )

    def snapshots(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT company, version FROM snapshots"))

    def save_snapshot(self, company: str, version: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO snapshots VALUES (?, ?)", (company, version))

    def mark_index_copies(self, company: str, jobs: list[Job], history: list[Job]) -> None:
        """Mark changed IDs using this snapshot, previous rounds (including baseline) and this batch."""
        if not jobs:
            return
        since = (datetime.now(timezone.utc) - timedelta(days=60)).date().isoformat()
        saved = self.db.execute(
            "SELECT DISTINCT j.job_id, j.title, j.location, j.board_posted, o.employer FROM jobs j "
            "JOIN open_jobs o USING(company, job_id) WHERE j.company IN (SELECT company FROM snapshots UNION SELECT ?) "
            "AND j.board_posted >= ? AND o.wanted = 1",
            (company, since))
        prior = [Job(i, title, "", place, employer=who, board_posted=day) for i, title, place, day, who in saved]
        employers = {name_key(j.employer) for j in jobs}
        earliest: dict[tuple[str, str, str], Job] = {}
        for j in prior + history:
            if name_key(j.employer) not in employers:
                continue
            key = _index_key(j)
            if key and (key not in earliest or j.board_posted < earliest[key].board_posted):
                earliest[key] = j
        # Pick one representative even if two brand-new IDs arrived together.
        for n, j in sorted(enumerate(jobs), key=lambda pair: (pair[1].board_posted, pair[1].indexed, pair[1].id)):
            key = _index_key(j)
            if key:
                previous = earliest.setdefault(key, j)
                if previous.id != j.id:
                    jobs[n] = replace(j, earlier_listing=min(previous.board_posted, j.board_posted)[:10])

    def record(self, company: str, jobs: list[Job]) -> list[Job]:
        """Save jobs and return the ones not seen before."""
        new: list[Job] = []
        now = _now()
        with self.db:
            for job in jobs:
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO jobs (company, job_id, title, url, location, posted, first_seen, board_posted, updated, indexed_at, earlier_listing) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (company, job.id, job.title, job.url, job.location, job.posted, now, job.board_posted, job.updated, job.indexed, job.earlier_listing),
                )
                if cur.rowcount:
                    new.append(replace(job, first_seen=now))
                elif job.board_posted or job.updated or job.posted:
                    if job.earlier_listing:
                        self.db.execute("UPDATE jobs SET earlier_listing=? WHERE company=? AND job_id=? "
                                        "AND (earlier_listing='' OR earlier_listing>?)",
                                        (job.earlier_listing, company, job.id, job.earlier_listing))
                    # A refresh cannot move the original publication or first sighting forward.
                    self.db.execute(
                        "UPDATE jobs SET board_posted=CASE WHEN board_posted='' OR (?1!='' AND ?1<board_posted) "
                        "THEN ?1 ELSE board_posted END, "
                        "updated=coalesce(nullif(?2,''),updated), posted=CASE WHEN posted='' THEN ?3 ELSE posted END "
                        "WHERE company=?4 AND job_id=?5 AND ((?1!='' AND board_posted!=?1) OR "
                        "(?2!='' AND updated!=?2) OR (posted='' AND ?3!=''))",
                        (job.board_posted, job.updated, job.posted, company, job.id))
        return new

    def keep_unsent(self, company: str, unsent: list[tuple[str, Job]]) -> None:
        with self.db:
            for channel, job in unsent:
                self.db.execute("INSERT OR IGNORE INTO unsent (channel, company, job, since) VALUES (?, ?, ?, ?)",
                                (channel, company, _queued(job), _now()))

    def unsent(self) -> list[tuple[str, str, Job, str]]:
        """(channel, company, job, since) of every alert still to be sent, oldest first."""
        rows = self.db.execute("SELECT channel, company, job, since FROM unsent ORDER BY since, rowid").fetchall()
        return [(channel, company, Job(**json.loads(job)), since) for channel, company, job, since in rows]

    def drop_unsent(self, channel: str, company: str, job: Job) -> None:
        with self.db:
            self.db.execute("DELETE FROM unsent WHERE channel = ? AND company = ? AND job = ?",
                            (channel, company, _queued(job)))

    def unsent_unclear(self, channel: str, now: str, company: str, job: Job) -> None:
        """This waiting alert may have arrived after all: from now on it waits under the name `now`."""
        with self.db:
            self.db.execute("UPDATE OR REPLACE unsent SET channel = ? WHERE channel = ? AND company = ? AND job = ?",
                            (now, channel, company, _queued(job)))

    def judge_again(self, company: str, job_ids: set[str], most: int) -> int:
        """Forget these new jobs, so the next check judges them again: they need their own page to be
        judged and it could not be read. After `most` tries a job stays as it is. Returns how many."""
        again = 0
        with self.db:
            for job_id in job_ids:
                row = self.db.execute("SELECT tries FROM unread WHERE company = ? AND job_id = ?", (company, job_id)).fetchone()
                tries = (row[0] if row else 0) + 1
                if tries >= most:
                    self.db.execute("DELETE FROM unread WHERE company = ? AND job_id = ?", (company, job_id))
                    self.db.execute("UPDATE open_jobs SET wanted = 0 WHERE company = ? AND job_id = ? AND wanted < 0", (company, job_id))
                    continue
                self.db.execute("INSERT OR REPLACE INTO unread (company, job_id, tries) VALUES (?, ?, ?)", (company, job_id, tries))
                self.db.execute("DELETE FROM jobs WHERE company = ? AND job_id = ?", (company, job_id))
                again += 1
        return again

    def refine(self, company: str, job: Job) -> None:
        """Replace a title and place taken from a link by the exact ones of the job's own page, so
        reposts and other sites' copies of the job are recognised by them. A date the page doesn't name stays."""
        with self.db:
            self.db.execute("UPDATE jobs SET title = ?, location = ?, posted = CASE WHEN ? = '' THEN posted ELSE ? END "
                            "WHERE company = ? AND job_id = ?", (job.title, job.location, job.posted, job.posted, company, job.id))

    def seen_elsewhere(self, company: str, job: Job, before: str = "") -> str | None:
        """Another watched company that already listed this very job (same id and title), if any. `before`: when this one was
        first seen, if it is judged later than that: of two copies only the later one is held back, never both.
        Two entries can read the same board (SAP's own site and its SmartRecruiters board), and group
        sites share jobs (Meyer Werft, Hörmann); the job should alert only once."""
        if len(job.id) < 6:   # short ids ("12") are only unique within one board
            return None
        title = same_job_key(job.title)
        for other, t, seen in self.db.execute(
            "SELECT company, title, first_seen FROM jobs WHERE job_id = ? AND company != ?", (job.id, company)
        ):
            if before and (seen, other) > (before, company):
                continue
            # A company's normal and full-time searches find the same jobs; neither one's copy counts.
            if same_job_key(t) == title and base_name(other) != base_name(company):
                return other
        return None

    def same_requisition(self, company: str, job: Job, skip_ids: set[str], days: int = 60,
                         wanted: Callable[[Job], bool] | None = None, before: str = "9999") -> str | None:
        """The company that already listed this Workday job, if any: on another career site of the same employer
        (Deutsche Bank and Postbank share jobs as R0456000-1 and -2), or on its own under another place, because the
        link names only the first one. Its number and title must be the same; numbers alone are shared by several
        jobs. `wanted` as in listed_by_employer: a copy in Madrid doesn't hold back the one in Berlin."""
        site, number, words = workday_link(job.url)
        if not site:
            return None
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        title = same_job_key(job.title)
        for other, i, t, url, place in self.db.execute(
            "SELECT company, job_id, title, url, location FROM jobs WHERE url LIKE ? AND first_seen >= ? AND first_seen < ?",
            (f"https://{urlsplit(job.url).netloc}/%{_without_copy(number)}%", since, before)):
            own = base_name(other) == base_name(company)
            if own and (other != company or i == job.id or i in skip_ids):
                continue
            # On its own site "-1" is a job posted again, which the repost rules judge.
            same = (lambda n: n) if own else _without_copy
            there, found, their_words = workday_link(url)
            if there != site or same(found) != same(number):
                continue
            # A saved title may still be the link's, without its umlauts; then the links are compared.
            if (same_job_key(t) == title or their_words == words) and (not wanted or wanted(Job("", t, "", place))):
                return other
        return None

    def listed_by_employer(self, company: str, job: Job, days: int = 60,
                           wanted: Callable[[Job], bool] | None = None) -> str | None:
        """A watched company whose own site listed this job (same title) in the last `days`, when a
        job board names it as the employer. The Agency gives every job its own id, so its copy of a
        Telefónica or BMW job alerted again (owner's report, 2026-12-17). `wanted` says whether a saved
        copy is in a place that is alerted at all: one that is only in Amsterdam doesn't hold back the
        job in Düsseldorf."""
        employer = name_key(job.employer)
        title = same_job_key(job.title)
        # Not the words same_job_key() has made equal: the saved title may say "Working Student" where
        # this one says "werkstudent" (5 of 28 alerts were such copies, 2026-12-25).
        words = sorted((w for w in re.findall(r"[a-z0-9]{4,}", title) if w not in ("werkstudent", "intern", "thesis")),
                       key=len, reverse=True)
        # Without an employer (hochschul-job.de's feed names none), only a long, specific title
        # counts: "Masterarbeit – Modellierung und Optimierung zukünftiger Strommärkte…" is one job
        # wherever it appears, "Werkstudent Data Analytics" isn't.
        anyone = len(employer) < 3 and len(title) >= 40
        if len(employer) < 3 and not (anyone and words):
            return None
        since = datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() - days * 86400, timezone.utc).isoformat()
        if anyone:   # letters that may carry an accent in the saved title match any one letter
            rows = self.db.execute(
                "SELECT company, title, location FROM jobs WHERE company != ? AND first_seen >= ? AND title LIKE ?",
                (company, since, "%" + re.sub(r"[aeioucnszyl]", "_", words[0]) + "%"))
        else:
            names = [n for (n,) in self.db.execute("SELECT name FROM companies UNION SELECT DISTINCT company FROM jobs")
                     if n != company and same_employer(name_key(base_name(n)), employer)]
            rows = (r for n in names for r in self.db.execute(
                "SELECT company, title, location FROM jobs WHERE company = ? AND first_seen >= ?", (n, since)))
        for other, t, place in rows:
            if base_name(other) == base_name(company) or not same_opening(t, place, job):
                continue
            if job.indexed or job.board_posted:
                here, there = _cities(job.location), _cities(place)
                if here and there and here.isdisjoint(there):
                    continue
            if wanted is None or wanted(Job("", t, "", place)):
                return other
        return None

    def board_alerted(self, board: str, job: Job, search: str) -> None:
        """Remember that a job board's job was alerted, by its employer, title and place."""
        if len(name_key(job.employer)) < 3:
            return
        with self.db:
            self.db.execute("DELETE FROM board_alerts WHERE at < ?",
                            ((datetime.now(timezone.utc) - timedelta(days=60)).isoformat(),))
            self.db.execute("INSERT OR REPLACE INTO board_alerts VALUES (?, ?, ?, ?, ?, ?)",
                            (name_key(job.employer), same_job_key(html.unescape(job.title)), job.location, search, board, _now()))

    def alerted_by_board(self, company: str, job: Job, search: str) -> str | None:
        """The job board whose alert already named this job of this employer, if any. The town must fit:
        the same title in another town is another opening."""
        employer, title, towns = name_key(job.employer or base_name(company)), same_job_key(html.unescape(job.title)), _cities(job.location)
        for who, place, board, at in self.db.execute(
            "SELECT employer, place, board, at FROM board_alerts WHERE title = ? AND search = ?", (title, search)):
            if datetime.now(timezone.utc) - datetime.fromisoformat(at) >= timedelta(days=60):
                continue
            there = _cities(place)
            # The index sometimes gives a repost a new id. Keep separate employers and towns distinct.
            if board == company:
                if (job.indexed or job.board_posted) and who == employer and _places(place) == _places(job.location):
                    return board
            elif same_employer(who, employer) and (not towns or not there or towns & there):
                return board
        return None

    def earlier_copies(self, company: str, job: Job, skip_ids: set[str], before: str = "") -> list[tuple[str, str]]:
        """Earlier jobs of this company with the same title (and place, when both name one),
        as (posted, first_seen). A job posted again under a new id shows up here."""
        title, place = same_job_key(job.title), _places(job.location)
        found = []
        for jid, t, loc, posted, seen in self.db.execute(
            "SELECT job_id, title, location, posted, first_seen FROM jobs WHERE company = ?", (company,)
        ):
            if jid in skip_ids or (before and (seen, jid) > (before, job.id)) or same_job_key(t) != title:
                continue
            other = _places(loc)
            if place and other and other != place:
                continue
            found.append((posted, seen))
        return found

    def recent(self, limit: int = 30, company: str | None = None, *, exact: bool = False) -> list[tuple[str, str, Job]]:
        """Most recently discovered jobs, as (first_seen, company, job)."""
        sql = "SELECT first_seen, company, job_id, title, url, location, posted, board_posted, updated, indexed_at FROM jobs"
        params: list[object] = []
        if company:
            # Configured names match the primary key. NOCASE scans the entire index per board.
            sql += " WHERE company = ?" if exact else " WHERE company = ? COLLATE NOCASE"
            params.append(company)
        sql += " ORDER BY first_seen DESC, rowid DESC LIMIT ?"
        params.append(limit)
        return [
            (seen, comp, Job(jid, t, u, loc, p, board_posted=board, updated=updated, first_seen=seen, indexed=indexed))
            for seen, comp, jid, t, u, loc, p, board, updated, indexed in self.db.execute(sql, params)
        ]

    def load_pauses(self) -> dict[str, float]:
        return dict(self.db.execute("SELECT site, until FROM site_pauses"))

    def save_pauses(self, deadlines: dict[str, float]) -> None:
        with self.db:
            self.db.execute("DELETE FROM site_pauses WHERE until <= ?", (datetime.now(timezone.utc).timestamp(),))
            self.db.executemany("INSERT INTO site_pauses VALUES (?, ?) ON CONFLICT(site) DO UPDATE "
                                "SET until = max(until, excluded.until)", deadlines.items())

    def load_backoff(self) -> tuple[dict[str, int], dict[str, int]]:
        rows = self.db.execute("SELECT name, failures, wait FROM backoff").fetchall()
        return {n: f for n, f, _ in rows}, {n: w for n, _, w in rows}

    def save_backoff(self, name: str, failures: int, wait: int) -> None:
        with self.db:
            if failures or wait:
                self.db.execute("INSERT OR REPLACE INTO backoff (name, failures, wait) VALUES (?, ?, ?)",
                                (name, failures, wait))
            else:
                self.db.execute("DELETE FROM backoff WHERE name = ?", (name,))

    def note_listed(self, name: str, jobs: list[Job], reset: bool = False) -> None:
        """Remember how many jobs a board lists. A sudden loss of half or more keeps the earlier number for
        SHRUNK_DAYS, so shrunken() can report it; a board that shrinks slowly is never reported."""
        row = self.db.execute("SELECT jobs, before, since FROM listed WHERE name = ?", (name,)).fetchone()
        before, since, sample = len(jobs), _now(), ""
        if row and not reset and row[1] >= SHRUNK_MIN_JOBS and len(jobs) <= row[1] / 2:
            lost_at = row[2] if row[0] < row[1] else since
            if lost_at >= self._shrunk_since():
                before, since = row[1], lost_at
                shown = jobs[:3] or [j for _, _, j in self.recent(3, name, exact=True)]
                sample = "; ".join(f"{j.title} ({j.location})" if j.location else j.title for j in shown)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO listed (name, jobs, before, since, sample) VALUES (?, ?, ?, ?, ?)",
                            (name, len(jobs), before, since, sample))

    def note_open(self, company: str, search: str, listed: set[str], fitting: list[Job], capped: bool = False,
                  unclear: list[Job] | None = None, exact: bool = True) -> None:
        """Remember which fitting jobs a board lists now. One that is gone is closed; a capped source shows only
        its newest jobs, so there a job closes OPEN_CAPPED_DAYS after it was last listed. Closed jobs are kept
        KEEP_CLOSED_DAYS: only the day a job was last listed tells a new opening from a repost.
        `unclear` jobs fit only if their own page says so (see pages_to_read). `exact`: the list names the places
        rightly, so a job that fits only now (its reader gives all places since) gets them saved."""
        now, today = _now(), datetime.now(timezone.utc)
        old = (today - timedelta(days=OPEN_CAPPED_DAYS)).isoformat(timespec="seconds")
        known = dict(self.db.execute("SELECT job_id, last_listed FROM open_jobs WHERE company = ? AND search = ?", (company, search)))
        with self.db:
            self.db.executemany("UPDATE open_jobs SET last_listed = ?, closed = '' WHERE company = ? AND search = ? AND job_id = ?",
                                [(now, company, search, i) for i in known if i in listed])
            self.db.executemany("UPDATE open_jobs SET closed = ? WHERE company = ? AND search = ? AND job_id = ? AND closed = ''",
                                [(now, company, search, i) for i, last in known.items() if i not in listed and (not capped or last < old)])
            self.db.executemany("INSERT OR IGNORE INTO open_jobs VALUES (?, ?, ?, ?, 1, ?, '')",
                                [(company, j.id, search, j.employer, now) for j in fitting if j.id not in known])
            if exact:
                self.db.executemany("UPDATE jobs SET location = ? WHERE company = ? AND job_id = ? AND location != ?",
                                    [(j.location, company, j.id, j.location) for j in fitting if j.id not in known and j.location])
            self.db.executemany("INSERT OR IGNORE INTO open_jobs VALUES (?, ?, ?, ?, -1, ?, '')",
                                [(company, j.id, search, j.employer, now) for j in unclear or [] if j.id not in known])
            self.db.execute("DELETE FROM page_facts WHERE company = ? AND job_id IN (SELECT job_id FROM open_jobs WHERE company = ? AND closed != '')", (company, company))
            self.db.execute("DELETE FROM open_jobs WHERE company = ? AND closed != '' AND closed < ?",
                            (company, (today - timedelta(days=KEEP_CLOSED_DAYS)).isoformat(timespec="seconds")))
            # Kept as long as the job itself: listed again, it must still be known as one of another field.
            self.db.execute("DELETE FROM degrees WHERE company = ? AND job_id NOT IN (SELECT job_id FROM open_jobs WHERE company = ?)", (company, company))

    def degrees(self, company: str) -> dict[str, str]:
        """What the ads of this company's open jobs of other fields said about comparable degrees."""
        return dict(self.db.execute("SELECT job_id, said FROM degrees WHERE company = ?", (company,)))

    def forget_degrees(self, wrong: Callable[[str], bool]) -> int:
        """After a better rule: ads whose saved words turn out to say something else are read once more, they may accept a
        comparable degree further down. Not those already on the phone, which would come twice."""
        again = [(c, i) for c, i, said in self.db.execute("SELECT company, job_id, said FROM degrees WHERE said != ''").fetchall() if wrong(said)]
        with self.db:
            for key in again:
                sent = self.db.execute("SELECT 1 FROM alerts WHERE company = ? AND job_id = ?", key).fetchone()
                if sent:
                    self.db.execute("UPDATE degrees SET said = '' WHERE company = ? AND job_id = ?", key)
                else:
                    self.db.execute("DELETE FROM degrees WHERE company = ? AND job_id = ?", key)
                self.db.execute("UPDATE open_jobs SET wanted = ? WHERE company = ? AND job_id = ? AND wanted = 1", (0 if sent else ASK_DEGREE, *key))
        return len(again)

    def note_degrees(self, company: str, search: str, read: list[Job], unread: list[Job]) -> None:
        """Jobs of other fields: those whose list carried the ad (`degree` says what was found), and those whose ad must be read first."""
        now = _now()
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO degrees VALUES (?, ?, ?)", [(company, j.id, j.degree) for j in read])
            self.db.executemany("INSERT INTO open_jobs VALUES (?, ?, ?, ?, 1, ?, '') ON CONFLICT DO UPDATE SET wanted = 1 WHERE wanted <= 0",
                                [(company, j.id, search, j.employer, now) for j in read if j.degree])
            # A title without a field ("Praktikum") whose page named none either (0) may still accept any degree.
            self.db.executemany(f"INSERT INTO open_jobs VALUES (?, ?, ?, ?, {ASK_DEGREE}, ?, '') ON CONFLICT DO UPDATE SET wanted = {ASK_DEGREE} WHERE wanted = 0",
                                [(company, j.id, search, j.employer, now) for j in unread])

    def degrees_to_read(self, limit: int) -> list[tuple[str, Job]]:
        """Open jobs of other fields whose ad nobody has read yet, the newest first."""
        since = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
        rows = self.db.execute("SELECT o.company, j.job_id, j.title, j.url, j.location, j.posted, max(o.employer), j.first_seen FROM open_jobs o "
                               "JOIN jobs j ON j.company = o.company AND j.job_id = o.job_id "
                               "WHERE o.wanted <= ? AND o.closed = '' AND o.last_listed >= ? "
                               "GROUP BY o.company, j.job_id ORDER BY max(o.wanted) DESC, j.first_seen DESC, j.job_id LIMIT ?", (ASK_DEGREE, since, limit))
        return [(company, Job(i, title, url, place, posted, employer=employer, first_seen=seen)) for company, i, title, url, place, posted, employer, seen in rows]

    def degree_read(self, company: str, job_id: str, said: str | None, most: int) -> None:
        """The ad's words ("" if it accepts no comparable degree). None: not readable now, tried `most` times in all."""
        with self.db:
            if said is None:
                self.db.execute("UPDATE open_jobs SET wanted = wanted - 1 WHERE company = ? AND job_id = ? AND wanted <= ?", (company, job_id, ASK_DEGREE))
                if not self.db.execute("SELECT 1 FROM open_jobs WHERE company = ? AND job_id = ? AND wanted <= ?", (company, job_id, ASK_DEGREE - most)).fetchone():
                    return
            self.db.execute("INSERT OR REPLACE INTO degrees VALUES (?, ?, ?)", (company, job_id, said or ""))
            self.db.execute("UPDATE open_jobs SET wanted = ? WHERE company = ? AND job_id = ? AND wanted <= ?", (int(bool(said)), company, job_id, ASK_DEGREE))

    def judged(self, company: str, search: str, passed: dict[str, str], failed: set[str]) -> None:
        """What a new job's own page or description decided: `passed` maps ids to employers."""
        now = _now()
        with self.db:
            self.db.executemany("INSERT INTO open_jobs VALUES (?, ?, ?, ?, ?, ?, '') ON CONFLICT DO UPDATE SET wanted = excluded.wanted",
                                [(company, i, search, employer, 1, now) for i, employer in passed.items()]
                                + [(company, i, search, "", 0, now) for i in failed])

    def pages_to_read(self, limit: int, untitled: bool = False) -> list[tuple[str, str, Job]]:
        """(company, search, job) of open jobs whose title names no field and whose page nobody has read:
        those of a company's first check, which are saved without being judged. Least tried first.
        `untitled`: instead those whose list gave no title at all (BITE)."""
        since = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
        rows = self.db.execute("SELECT o.company, o.search, j.job_id, j.title, j.url, j.location, j.posted FROM open_jobs o "
                               "JOIN jobs j ON j.company = o.company AND j.job_id = o.job_id "
                               f"WHERE o.wanted < 0 AND o.wanted > {ASK_DEGREE} AND o.closed = '' AND o.last_listed >= ? AND (trim(j.title) = '') = ? ORDER BY o.wanted DESC, o.last_listed DESC LIMIT ?",
                               (since, untitled, limit))
        return [(company, search, Job(i, title, url, place, posted)) for company, search, i, title, url, place, posted in rows]

    def facts_to_read(self, limit: int) -> list[tuple[str, Job]]:
        """Open jobs whose list names no place, then those without a date, newest first: their own pages may."""
        rows = self.db.execute("SELECT o.company, j.job_id, j.title, j.url, j.location, j.posted FROM open_jobs o "
                               "JOIN jobs j ON j.company = o.company AND j.job_id = o.job_id "
                               "LEFT JOIN page_facts p ON p.company = o.company AND p.job_id = o.job_id "
                               "WHERE o.wanted = 1 AND o.closed = '' AND p.job_id IS NULL AND j.url != '' AND j.indexed_at = '' "
                               "AND (trim(j.location) = '' OR (trim(j.posted) = '' AND trim(j.board_posted) = '')) "
                               "GROUP BY o.company, j.job_id ORDER BY trim(j.location) != '', j.first_seen DESC, j.job_id LIMIT ?", (limit,))
        return [(company, Job(i, title, url, place, posted)) for company, i, title, url, place, posted in rows]

    def note_facts(self, company: str, job_id: str, location: str, posted: str) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO page_facts VALUES (?, ?, ?, ?)", (company, job_id, location, posted))

    def forget_wrong_places(self, is_place: Callable[[str], bool]) -> int:
        """Once per database (its mark goes to 3): sentences and menus saved as places until 2026-12-28 are taken out, so these pages are read again."""
        if self.db.execute("PRAGMA user_version").fetchone()[0] not in (1, 2):
            return 0
        wrong = [r[:2] for r in self.db.execute("SELECT company, job_id, location FROM page_facts WHERE trim(location) != ''") if not is_place(r[2])]
        with self.db:
            self.db.executemany("DELETE FROM page_facts WHERE company = ? AND job_id = ?", wrong)
        self.db.execute("PRAGMA user_version = 3")
        self.db.commit()
        return len(wrong)

    def page_unread(self, company: str, search: str, job_id: str, most: int) -> None:
        """The page could not be read: tried again in a later round, `most` times in all."""
        with self.db:
            self.db.execute("UPDATE open_jobs SET wanted = CASE WHEN wanted <= ? THEN 0 ELSE wanted - 1 END "
                            "WHERE company = ? AND search = ? AND job_id = ?", (-most, company, search, job_id))

    # The place from the job's own page when its list names none, or only the country of it ("Germany": "Waiblingen, BW, Germany").
    _PLACE = ("CASE WHEN trim(j.location) = '' OR (coalesce(p.location, '') LIKE '%, ' || trim(j.location) AND p.location NOT LIKE '-%') "
              "THEN coalesce(p.location, '') ELSE j.location END")

    def open_jobs(self, search: str = "student") -> list[tuple[str, str, Job]]:
        """(first_seen or "" if it was there before, company, job) of every open job that fits. One not listed for STALE_DAYS isn't shown:
        its board can't be read, so nobody knows."""
        since = (datetime.now(timezone.utc) - timedelta(days=STALE_DAYS)).isoformat(timespec="seconds")
        # A job saved by a company's first check (or the first after a settings change) was there before: its age
        # is unknown, so first_seen is "".
        rows = self.db.execute("SELECT CASE WHEN abs(julianday(j.first_seen) - julianday(c.baselined_at)) < 0.002 THEN '' ELSE j.first_seen END, "
                               f"j.company, j.job_id, j.title, j.url, {self._PLACE}, "
                              "CASE WHEN trim(j.posted) = '' THEN coalesce(p.posted, '') ELSE j.posted END, o.employer, "
                              "j.board_posted, j.updated, j.first_seen, j.indexed_at, j.earlier_listing, coalesce(d.said, '') FROM open_jobs o "
                               "JOIN jobs j ON j.company = o.company AND j.job_id = o.job_id LEFT JOIN companies c ON c.name = o.company "
                               "LEFT JOIN page_facts p ON p.company = o.company AND p.job_id = o.job_id "
                               "LEFT JOIN degrees d ON d.company = o.company AND d.job_id = o.job_id "
                               "WHERE o.search = ? AND o.wanted = 1 AND o.closed = '' AND o.last_listed >= ?", (search, since))
        return [(seen, company, Job(i, title, url, place, posted, employer=employer, board_posted=board,
                                   updated=updated, first_seen=first, indexed=indexed, earlier_listing=earlier, degree=said))
                for seen, company, i, title, url, place, posted, employer, board, updated, first, indexed, earlier, said in rows]

    def note_alerts(self, company: str, jobs: list[Job], search: str, at: str = "") -> None:
        """Remember what went to the phone."""
        old = (datetime.now(timezone.utc) - timedelta(days=KEEP_CLOSED_DAYS)).isoformat(timespec="seconds")
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO alerts VALUES (?, ?, ?, ?)", [(company, j.id, search, at or _now()) for j in jobs])
            self.db.execute("DELETE FROM alerts WHERE at < ?", (old,))

    def alerts_from_log(self, read: Callable[[], Iterable[dict]]) -> int:
        """Once per database: the alerts sent before the table existed (2026-12-25), from the job-market log.
        A mark in the database says it is done: "while the table is empty" missed them when a new alert came first."""
        if self.db.execute("PRAGMA user_version").fetchone()[0] >= 1:
            return 0
        n = 0
        for x in read():
            if x.get("status") != "alerted" or x.get("watcher") != "student" or not x.get("url"):
                continue
            row = self.db.execute("SELECT job_id FROM jobs WHERE company = ? AND url = ?", (x.get("company"), x["url"])).fetchone()
            if row:
                self.note_alerts(x["company"], [Job(row[0], "", "")], "student", str(x.get("seen") or ""))
                n += 1
        self.db.execute("PRAGMA user_version = 1")
        self.db.commit()
        return n

    def alerts(self, search: str, days: float) -> list[tuple[str, bool, str, Job]]:
        """(when, taken down?, company, job) of the phone alerts of the last days, newest first."""
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.db.execute("SELECT a.at, coalesce(o.closed, '') != '', a.company, a.job_id, j.title, j.url, "
                               f"{self._PLACE}, j.posted, coalesce(o.employer, '') "
                               "FROM alerts a JOIN jobs j ON j.company = a.company AND j.job_id = a.job_id "
                               "LEFT JOIN open_jobs o ON o.company = a.company AND o.job_id = a.job_id AND o.search = a.search "
                               "LEFT JOIN page_facts p ON p.company = a.company AND p.job_id = a.job_id "
                               "WHERE a.search = ? AND a.at >= ? ORDER BY a.at DESC", (search, since))
        return [(at, bool(gone), company, Job(i, title, url, place, posted, employer=employer)) for at, gone, company, i, title, url, place, posted, employer in rows]

    def note_fulltime_alerts(self, company: str, jobs: list[Job], alerted: bool) -> None:
        now, old = _now(), (datetime.now(timezone.utc) - timedelta(days=KEEP_CLOSED_DAYS)).isoformat(timespec="seconds")
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO fulltime_alerts VALUES (?, ?, ?, ?)",
                                [(company, j.id, now, int(alerted)) for j in jobs])
            self.db.execute("DELETE FROM fulltime_alerts WHERE at < ?", (old,))

    def fulltime_alerts_since(self, since: datetime) -> int:
        return self.db.execute("SELECT count(*) FROM fulltime_alerts WHERE alerted = 1 AND at >= ?",
                               (since.astimezone(timezone.utc).isoformat(timespec="seconds"),)).fetchone()[0]

    def over_limit(self) -> set[tuple[str, str]]:
        """(company, job id) of the full-time jobs that the day's limit kept from alerting."""
        return set(self.db.execute("SELECT company, job_id FROM fulltime_alerts WHERE alerted = 0"))

    def share_with_place(self, company: str) -> float:
        """Which part of a company's saved jobs names a place."""
        return self.db.execute("SELECT coalesce(avg(trim(location) != ''), 0) FROM jobs WHERE company = ?", (company,)).fetchone()[0]

    def saved_places(self, company: str) -> dict[str, tuple[str, str]]:
        """Saved (title, place) by job id: for links that name them roughly, the job's own page has been read."""
        return {i: (t, p) for i, t, p in self.db.execute("SELECT job_id, title, location FROM jobs WHERE company = ?", (company,))}

    def shrunken(self) -> list[tuple[str, int, int, str, str]]:
        """Boards that suddenly lost half their jobs or more: (name, before, now, since, sample), biggest loss first."""
        return self.db.execute("SELECT name, before, jobs, since, sample FROM listed WHERE before > jobs AND since >= ? "
                               "ORDER BY before - jobs DESC, name", (self._shrunk_since(),)).fetchall()

    @staticmethod
    def _shrunk_since() -> str:
        return (datetime.now(timezone.utc) - timedelta(days=SHRUNK_DAYS)).isoformat(timespec="seconds")

    def start_round(self, now: float) -> float | None:
        """Remember that a round starts now. Returns the minutes since the one before (None: the first)."""
        row = self.db.execute("SELECT at FROM last_round").fetchone()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO last_round (id, at) VALUES (1, ?)", (now,))
        return (now - row[0]) / 60 if row else None

    def last_checked(self) -> dict[str, float]:
        return dict(self.db.execute("SELECT name, at FROM checked"))

    def last_success(self) -> dict[str, float]:
        """Real response times, independent of the random scheduling offset and failed attempts."""
        return dict(self.db.execute("SELECT name, at FROM last_success"))

    def mark_checked(self, name: str, at: float, *, success_at: float | None = None) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO checked (name, at) VALUES (?, ?)", (name, at))
            if success_at is not None:
                self.db.execute("INSERT OR REPLACE INTO last_success (name, at) VALUES (?, ?)", (name, success_at))

    def watched_since(self) -> dict[str, str]:
        """When each company was first checked with its current settings (ISO time)."""
        return dict(self.db.execute("SELECT name, baselined_at FROM companies"))

    def last_matches(self) -> dict[str, str]:
        """When each company last listed a job that passed its filters (ISO time)."""
        return dict(self.db.execute("SELECT name, last_match FROM useful"))

    def mark_useful(self, name: str, at: str | None = None) -> None:
        with self.db:
            self.db.execute("INSERT INTO useful (name, last_match) VALUES (?, ?) ON CONFLICT(name) "
                            "DO UPDATE SET last_match = max(last_match, excluded.last_match)",
                            (name, at or _now()))

    def saved_jobs(self) -> dict[str, list[tuple[str, Job]]]:
        """Every saved job by company, as (first_seen, job)."""
        out: dict[str, list[tuple[str, Job]]] = {}
        for comp, jid, t, u, loc, p, seen in self.db.execute(
                "SELECT company, job_id, title, url, location, posted, first_seen FROM jobs"):
            out.setdefault(comp, []).append((seen, Job(id=jid, title=t, url=u, location=loc, posted=p)))
        return out

    def listed_sizes(self) -> dict[str, int]:
        return dict(self.db.execute("SELECT name, jobs FROM listed"))

    def counts(self) -> dict[str, int]:
        return dict(self.db.execute("SELECT company, COUNT(*) FROM jobs GROUP BY company"))
