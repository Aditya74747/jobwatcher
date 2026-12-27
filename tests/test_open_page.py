"""The page of open jobs (`jobwatcher open`): what is on it, when a job leaves it, and how ages are told."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from jobwatcher import watcher
from jobwatcher.config import load
from jobwatcher.models import Job
from jobwatcher.open_page import page
from jobwatcher.store import Store
from jobwatcher.watcher import check_once

CONFIG = """
[settings]
database = "jobs.db"
request_gap_seconds = 0
skip_off_hours = false
[filters]
include = ["werkstudent", "praktikum"]
field = ["data", "ki"]
only_field = true
locations = ["berlin", "paris"]
home = ["berlin"]
abroad = ["paris", "austria"]
outside = ["india"]
[[company]]
name = "Muster AG"
type = "greenhouse"
board = "muster"
[[company]]
name = "Feed GmbH"
type = "rss"
url = "https://feed.example/jobs.rss"
"""


@pytest.fixture()
def world(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    cfg, store, lists = load(tmp_path / "config.toml"), Store(tmp_path / "jobs.db"), {"Muster AG": [], "Feed GmbH": []}
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: list(lists[c.name]))
    monkeypatch.setattr(watcher, "_with_page_location", lambda job: job)
    monkeypatch.setattr(watcher, "_with_description", lambda job, unread=None: Job(job.id, job.title, job.url, job.location, category="data") if job.id == "generic" else job)

    def round_():
        check_once(cfg, store, [], force_all=True)
        with store.db:   # the first check was an hour before the next one
            store.db.execute("UPDATE companies SET baselined_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', baselined_at, '-1 hour')")
            store.db.execute("UPDATE jobs SET first_seen = strftime('%Y-%m-%dT%H:%M:%S+00:00', first_seen, '-1 hour')")
        return page(store.open_jobs(), cfg.filters)
    yield lists, store, round_
    store.close()


def J(i, title, place="Berlin", **more):
    return Job(i, title, f"https://x.example/{i}", place, **more)


def test_only_open_fitting_jobs_are_on_the_page(world):
    lists, store, round_ = world
    lists["Muster AG"] = [J("1", "Werkstudent Data"), J("2", "Werkstudent Einkauf"), J("3", "Senior Data Engineer"), J("4", "Praktikum KI", "Paris"), J("5", "Praktikum KI", "Delhi, India")]
    text = round_()
    assert "1 open jobs" in text and "Werkstudent Data" in text and "Older, or age unknown (1)" in text   # there before the first check
    lists["Muster AG"] = [J("6", "Praktikum KI (m/w/d)"), J("generic", "Werkstudent (m/w/d)"), J("7", "Werkstudent (w/m/d)")]
    text = round_()
    assert "Werkstudent Data" not in text                                  # taken down
    assert "New in the last 24 hours (2)" in text and "/6)" in text and "/generic)" in text and "/7)" not in text
    assert "/generic)" in round_()                                         # its description isn't read again
    lists["Muster AG"] = [J("1", "Werkstudent Data")]
    assert "/1)" in round_()                                               # and up again


def test_a_job_whose_page_shows_a_foreign_place_stays_off(world, monkeypatch):
    lists, store, round_ = world
    round_()
    monkeypatch.setattr(watcher, "_with_page_location", lambda job: J(job.id, job.title, "Delhi, India"))
    lists["Muster AG"] = [J("1", "Werkstudent Data", "")]
    assert "0 open jobs" in round_()
    assert "0 open jobs" in round_()


def test_a_feed_shows_only_its_newest_so_its_jobs_stay_for_two_weeks(world):
    lists, store, round_ = world
    lists["Feed GmbH"] = [J("1", "Werkstudent Data")]
    round_()
    lists["Feed GmbH"] = [J("2", "Praktikum KI")]
    assert "2 open jobs" in round_()
    with store.db:
        store.db.execute("UPDATE open_jobs SET last_listed = ? WHERE job_id = '1'", ((datetime.now(timezone.utc) - timedelta(days=15)).isoformat(),))
    text = round_()
    assert "1 open jobs" in text and "/2)" in text
    assert store.db.execute("SELECT closed != '' FROM open_jobs WHERE job_id = '1'").fetchone()[0]   # kept: when was it last listed?


def test_one_line_per_opening_and_clean_cells(world):
    _, store, _ = world
    filters = load(store_path(store)).filters
    now = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    rows = [("2026-12-25T08:00:00+00:00", "Agency", J("a", "Werkstudent Data", employer="Muster AG")),
            ("2026-12-25T09:00:00+00:00", "Muster AG", J("b", "Werkstudent (m/w/d) Data", "Berlin, Germany")),
            ("2026-12-10T09:00:00+00:00", "Andere GmbH", Job("c", "Praktikum | KI [Berlin]", "https://x.example/a (1)?utm_source=J2W&id=5&utm_medium=rss", "")),
            ("", "Alt GmbH", J("d", "Praktikum Data")), ("", "Foto GmbH", J("e", "Praktikum Data Austria", ""))]
    text = page(rows, filters, now=now)
    assert "3 open jobs" in text and "(2 openings) | Muster AG" in text and "x.example/b)" in text and "x.example/a)" not in text
    assert "[Praktikum / KI (Berlin)](https://x.example/a%20(1%29?id=5)" in text and "| 10.12.2026 |" in text
    assert "Austria" not in text and "|  | Internship | [Praktikum Data]" in text


def store_path(store):
    return Path(store.db.execute("PRAGMA database_list").fetchone()[2]).with_name("config.toml")


def test_the_list_for_programs_keeps_every_copy_and_has_no_limit(world, monkeypatch):
    from jobwatcher.open_page import data
    _, store, _ = world
    filters = load(store_path(store)).filters
    now = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
    monkeypatch.setattr("jobwatcher.open_page.MOST_BYTES", 10)
    rows = [("2026-12-25T08:00:00+00:00", "Agency", J("a", "Werkstudent Data", employer="Muster AG")),
            ("2026-12-25T09:00:00+00:00", "Muster AG", J("b", "Werkstudent (m/w/d) Data &amp; KI", "Berlin, Germany")),
            ("2026-12-25T09:00:00+00:00", "Muster AG", J("a2", "Werkstudent (m/w/d) Data", "Berlin, Germany; Remote")),
            ("", "Alt GmbH", J("d", "Praktikum KI")), ("", "Foto GmbH", J("e", "Praktikum Data Austria", ""))]
    d = json.loads(data(rows, filters, now=now))
    assert d["count"] == 3 == len(d["jobs"]) and d["search"] == "student" and d["written"] == "2026-12-25T12:00Z"
    by = {j["title"]: j for j in d["jobs"]}
    both = by["Werkstudent (m/w/d) Data"]
    assert both["openings"] == 2 == len(set(both["ids"])) and not both["board"] and both["remote"] and both["employer"] == "Muster AG"
    assert both["kind"] == "Werkstudent" and both["field"] == ["Data"] and both["seen"] == "2026-12-25T08:00:00+00:00"
    old = by["Praktikum KI"]
    assert old["seen"] == "" and old["day"] == "" and "best" not in old and by["Werkstudent (m/w/d) Data & KI"]["field"] == ["AI", "Data"]


def test_missing_places_and_dates_come_from_the_jobs_own_pages(world, monkeypatch):
    lists, store, round_ = world
    asked = []
    pages = {"1": ("Berlin, Germany", "2026-12-20"), "2": ("Delhi, India", ""), "4": ("Paris", "2026-12-21")}

    def facts(url):
        asked.append(url[-1])
        if url.endswith("3"):
            raise OSError("no answer")
        return pages[url[-1]]
    monkeypatch.setattr(watcher, "page_facts", facts)
    monkeypatch.setattr(watcher, "FACT_PAGES_PER_SITE", 3)
    lists["Muster AG"] = [J("1", "Werkstudent Data", ""), J("2", "Praktikum KI", ""), J("3", "Praktikum Data", ""), J("4", "Werkstudent KI", "Berlin")]
    text = round_()
    assert len(asked) == 3 and "4" not in asked                             # two or three a site and round, those without a place first
    assert "| Berlin, Germany |" in text and "20.12.2026" in text and "/2)" not in text and "/3)" in text
    text = round_()
    assert sorted(asked) == ["1", "2", "3", "4"] and "| Berlin |" in text   # the list's own place stays
    round_()
    assert len(asked) == 4                                                  # each page once, also the one that failed
    assert store.share_with_place("Muster AG") == 0.25                      # what the list says is untouched


def test_a_word_excluded_later_counts_for_jobs_noted_before(world):
    from jobwatcher.config import Filters
    from jobwatcher.open_page import _fitting

    rows = [("Muster AG", "", J("1", "Schulpraktikum Data")), ("Muster AG", "", J("2", "Praktikum Data"))]
    old, new = (Filters(include=["*praktikum"], exclude=x, locations=["berlin"]) for x in ([], ["schulpraktik*"]))
    assert len(_fitting(rows, old)) == 2
    assert [r[2].id for r in _fitting(rows, new)] == ["2"]


def test_a_town_glued_to_the_title_becomes_the_place(world):
    """STIHL and TÜV Rheinland, 2026-12-27: titles read from the job's address."""
    from jobwatcher.open_page import without_glued_town as tidy
    assert tidy("Waiblingen Praktikum Data Analytics", "Waiblingen, BW, Germany", "start") == "Praktikum Data Analytics"
    assert tidy("Studentische Aushilfe Data w m d Koeln", "Köln, Nordrhein-Westfalen, Deutschland", "end") == "Studentische Aushilfe Data (w/m/d)"
    assert tidy("Virginia Beach Data Engineer", "Norfolk, VA, USA; Virginia Beach, VA, USA", "start") == "Data Engineer"
    for title, place, where in (("Waiblingen Praktikum Data", "Germany", "start"), ("Praktikum Data Kiel", "Kiel, Germany", "start"),
                                ("Berlin Praktikum", "Berlin", "start"), ("Praktikum Data", "", "end")):
        assert tidy(title, place, where) == title                # not known, not at that end, or too little left
    lists, store, round_ = world
    lists["Muster AG"] = [J("1", "Werkstudent Data", "Germany"), J("2", "Werkstudent KI", "Berlin"), J("3", "Praktikum Data", "Germany")]
    round_()
    store.note_facts("Muster AG", "1", "Berlin, BE, Germany", "")
    store.note_facts("Muster AG", "2", "Hamburg, HH, Germany", "")
    store.note_facts("Muster AG", "3", "-, -, Germany", "")
    assert {j.id: j.location for _, _, j in store.open_jobs()} == {"1": "Berlin, BE, Germany", "2": "Berlin", "3": "Germany"}
