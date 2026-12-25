"""Three results per source, complete, incomplete and failed, each with its reason (2026-12-25)."""

import pytest

from jobwatcher import sources, watcher
from jobwatcher.config import Company, Config, Filters
from jobwatcher.http import FetchError
from jobwatcher.models import Job
from jobwatcher.report import run_summary
from jobwatcher.sources import JobList, fetch_jobs
from jobwatcher.store import Store
from jobwatcher.watcher import CheckResult, check_once


def company(kind, **options):
    return Company("Acme", kind, options, Filters())


def smart(ids, total):
    return {"content": [{"id": i, "name": f"Job {i}"} for i in ids], "totalFound": total}


def test_a_list_cut_off_says_so_and_a_whole_one_does_not(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url: smart(range(2), 900))
    c = company("smartrecruiters", company="a", max_pages=1)
    assert fetch_jobs(c).newest == [("", {"0", "1"})]
    monkeypatch.setattr(sources, "get_json", lambda url: smart(range(2), 2))
    found = fetch_jobs(c)
    assert (len(found), found.newest, found.gaps, found.left_out) == (2, [], [], 0)


def test_page_limits_failed_feeds_and_unreadable_entries_are_gaps(monkeypatch):
    monkeypatch.setattr(sources, "agency_page", lambda p: ([{"referenznummer": f"{p['page']}-{i}", "titel": "x"} for i in range(100)], 777))
    assert fetch_jobs(company("arbeitsagentur", search=["KI"], max_pages=2)).gaps == ["page limit reached: 200 of 777 jobs read for 'KI'"]

    def feed(url):
        if "broken" in url:
            raise FetchError("HTTP 500 from broken")
        return b"<rss><channel><item><title>A</title><link>https://a/1</link></item></channel></rss>"
    monkeypatch.setattr(sources, "request", feed)
    assert fetch_jobs(company("rss", url="https://a", more_urls=["https://broken"])).gaps == ["1 of 2 feeds failed: HTTP 500 from broken"]
    assert fetch_jobs(company("rss", url="https://a", more_urls=["https://b"])).gaps == []

    rows = [{"id": i, "position": "x", "jobPublicationURL": "u" if i < 5 else ""} for i in range(1, 7)]
    monkeypatch.setattr(sources, "get_json", lambda url: rows)
    assert fetch_jobs(company("dvinci", url="https://a")).gaps == ["2 entries without id, title or link left out"]


def test_notes_do_not_leak_into_the_next_company(monkeypatch):
    def broken(c):
        sources._gap("x")
        raise FetchError("HTTP 500")
    monkeypatch.setitem(sources.READERS, "lever", broken)
    monkeypatch.setitem(sources.READERS, "ashby", lambda c: [Job("1", "A", "u")])
    with pytest.raises(FetchError):
        fetch_jobs(company("lever"))
    assert fetch_jobs(company("ashby")).gaps == []
    sources._gap("outside a check")    # a reader called by itself: noted nowhere, no error


def listing(ids, newest=False, gaps=()):
    found = JobList(Job(str(i), f"Job {i}", "u", "Berlin") for i in ids)
    found.gaps += gaps
    if newest:
        found.newest.append(("", {j.id for j in found}))
    return found


@pytest.fixture()
def world(tmp_path, monkeypatch):
    store, lists = Store(tmp_path / "x.db"), {}
    cfg = Config(tmp_path / "c.toml", 15, tmp_path / "x.db", False, 2, 2, False, False, {}, [], Filters(), {},
                 [Company(n, "smartrecruiters", {"company": n}, Filters()) for n in ("A", "B", "C")])

    def fetch(c):
        if isinstance(lists[c.name], Exception):
            raise lists[c.name]
        return lists[c.name]
    monkeypatch.setattr(watcher, "fetch_jobs", fetch)
    yield cfg, store, lists
    store.close()


def test_each_source_is_complete_incomplete_or_failed(world):
    cfg, store, lists = world
    lists.update(A=listing(range(3), newest=True), B=listing([1], gaps=["page limit reached"]), C=FetchError("HTTP 500"))
    first = check_once(cfg, store, [], force_all=True)
    assert (first.complete, first.incomplete, first.failed) == (1, {"B": ["page limit reached"]}, {"C": "HTTP 500"})
    # The newest jobs still reach down to one we know: nothing can have slipped through below them.
    lists["A"] = listing(range(2, 5), newest=True)
    assert "A" not in check_once(cfg, store, [], force_all=True).incomplete
    lists["A"] = listing(range(5, 8), newest=True)
    late = check_once(cfg, store, [], force_all=True)
    assert late.incomplete["A"] == ["all 3 newest jobs were new to us: there may be more"]
    text = run_summary(late, 3)
    assert "0 complete, 2 incomplete, 1 failed" in text and "| B | page limit reached |" in text
    lists["B"] = listing([1])
    assert check_once(cfg, store, [], force_all=True).complete == 2


def test_a_long_pause_between_rounds_is_named(world):
    cfg, store, lists = world
    lists.update(A=[], B=[], C=[])
    assert check_once(cfg, store, [], force_all=True).pause_minutes == 0     # the first round ever
    assert check_once(cfg, store, [], force_all=True).pause_minutes == 0
    store.db.execute("UPDATE last_round SET at = at - 5400")
    late = check_once(cfg, store, [], force_all=True)
    assert "No round for 1.5 hours before this one" in run_summary(late, 3)
    assert "No round" not in run_summary(CheckResult(), 3)


def test_a_list_without_titles_or_places_is_a_warning(world):
    cfg, store, lists = world
    placed = [Job(str(i), f"Job {i}", "u", "Berlin") for i in range(10)]
    bare = [Job(str(i), f"Job {i}", "u", "") for i in range(10)]
    lists.update(A=placed, B=bare, C=[Job(str(i), "", "u", "Berlin") for i in range(10)])
    untitled = {"C": ["10 of 10 jobs have no title"]}
    assert check_once(cfg, store, [], force_all=True).incomplete == {"B": ["10 of 10 jobs name no place (told only once)"], **untitled}
    # B's list never names places: nothing changed there. A's used to.
    lists["A"] = placed[:4] + bare[4:]
    assert check_once(cfg, store, [], force_all=True).incomplete == {"A": ["6 of 10 jobs name no place, unlike before"], **untitled}
    lists["A"], lists["C"] = placed[:5] + bare[5:], placed          # half of them is no warning
    assert check_once(cfg, store, [], force_all=True).incomplete == {}
    lists["A"] = bare[:4]                                           # nor is a handful of jobs
    assert check_once(cfg, store, [], force_all=True).incomplete == {}
