"""Old jobs on a newly added board: never alerted, but always on the page of open jobs (2026-12-25)."""

from datetime import datetime, timedelta, timezone

import pytest

from jobwatcher import http, watcher
from jobwatcher.config import load
from jobwatcher.http import FetchError
from jobwatcher.models import Job
from jobwatcher.store import Store
from jobwatcher.watcher import check_once

CONFIG = """
[settings]
database = "jobs.db"
request_gap_seconds = 0
[filters]
include = ["werkstudent", "praktikum"]
field = ["data"]
only_field = true
locations = ["berlin", "paris"]
home = ["berlin"]
abroad = ["paris"]
[[company]]
name = "Acme"
type = "smartrecruiters"
company = "acme"
"""
OLD = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()


class Phone:
    name = "phone"

    def __init__(self):
        self.sent = []

    def send(self, company, jobs):
        self.sent += [j.id for j in jobs]


@pytest.fixture()
def world(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    cfg, store, listing, pages, asked = load(tmp_path / "config.toml"), Store(tmp_path / "jobs.db"), [], {}, []

    def description(url):
        asked.append(url)
        if isinstance(pages.get(url), Exception):
            raise pages[url]
        return pages.get(url, "")
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: list(listing))
    monkeypatch.setattr(watcher, "page_description", description)
    monkeypatch.setattr(watcher, "page_location", lambda url: "")
    phone = Phone()

    def round_():
        asked.clear()
        check_once(cfg, store, [phone], force_all=True)
        return sorted(j.id for _, _, j in store.open_jobs())
    yield listing, pages, asked, phone, store, round_
    store.close()


def J(i, title="Werkstudent Data", place="Berlin", posted=""):
    return Job(i, title, f"https://x.example/{i}", place, posted)


def test_an_old_job_that_moves_into_view_stays_on_the_page_without_an_alert(world):
    listing, _, _, phone, store, round_ = world
    listing[:] = [J("1")]
    assert round_() == ["1"]
    listing[:] = [J("1"), J("old", posted=OLD), J("new", "Praktikum Data Science"), J("sales", "Werkstudent Vertrieb", posted=OLD)]
    assert round_() == ["1", "new", "old"]      # until 2026-12-25 "old" was marked as not fitting
    assert round_() == ["1", "new", "old"]
    assert phone.sent == ["new"]


def test_generic_titles_of_a_first_check_are_judged_by_their_page_and_never_alerted(world):
    listing, pages, asked, phone, store, round_ = world
    generic = "Werkstudent (m/w/d)"
    listing[:] = [J("data", generic), J("sales", generic), J("down", generic), J("gone", generic), J("paris", generic, "Paris")]
    pages.update({"https://x.example/data": "Data pipelines", "https://x.example/sales": "Vertrieb",
                  "https://x.example/down": FetchError("HTTP 503"), "https://x.example/gone": FetchError("HTTP 404 from x")})
    assert round_() == ["data"]
    assert len(asked) == 4                                     # not the one in Paris: no description makes it fit
    assert round_() == ["data"] and asked == ["https://x.example/down"]
    pages["https://x.example/down"] = "Data"
    assert round_() == ["data", "down"]
    assert round_() == ["data", "down"] and asked == []        # each page is read once
    assert phone.sent == []
    assert store.counts() == {"Acme": 5}                       # all of them stay known


def test_an_unreadable_page_is_given_up(world):
    listing, pages, asked, phone, _, round_ = world
    listing[:] = [J("down", "Praktikum")]
    pages["https://x.example/down"] = FetchError("HTTP 503")
    tries = 0
    for _ in range(8):
        round_()
        tries += len(asked)
    assert tries == watcher.PAGE_TRIES and phone.sent == []


def test_a_big_new_board_costs_few_pages_a_round_and_a_paused_site_none(world, monkeypatch):
    listing, pages, asked, _, _, round_ = world
    listing[:] = [J(str(i), "Praktikum") for i in range(25)]
    counts = []
    for _ in range(4):
        round_()
        counts.append(len(asked))
    assert counts == [10, 10, 5, 0]
    listing.append(J("x", "Praktikum", posted=OLD))
    monkeypatch.setattr(http, "is_paused", lambda url: True)
    round_()
    assert asked == []


def test_a_saved_job_whose_german_place_is_read_only_now_reaches_the_page_not_the_phone(world):
    listing, _, _, phone, store, round_ = world
    listing[:] = [J("1", place="Paris")]            # the reader gave only the first place
    assert round_() == []
    listing[:] = [J("1", place="Paris; Berlin")]
    assert round_() == ["1"] and store.open_jobs()[0][2].location == "Paris; Berlin"
    assert phone.sent == []


def test_the_pages_are_read_although_the_round_used_all_its_time(world, monkeypatch, tmp_path):
    """Until 2026-12-25 they only got the time that was left, which was none with 5,000 employers."""
    listing, pages, asked, _, store, round_ = world
    listing[:] = [J("data", "Werkstudent (m/w/d)"), J("where", place="")]
    pages["https://x.example/data"] = "Data pipelines"
    for step in ("read_first_check_pages", "read_missing_facts"):
        monkeypatch.setattr(watcher, step, lambda *a: 0)
    round_()
    monkeypatch.undo()
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: list(listing))
    monkeypatch.setattr(watcher, "page_description", lambda url: pages.get(url, ""))
    monkeypatch.setattr(watcher, "page_facts", lambda url: ("Berlin", ""))
    monkeypatch.setattr(watcher, "ROUND_LIMIT_SHARE", 0)
    result = check_once(load(tmp_path / "config.toml"), store, [])
    assert result.late_pages == (1, 2)
    assert {j.id: j.location for _, _, j in store.open_jobs()} == {"data": "Berlin", "where": "Berlin"}
