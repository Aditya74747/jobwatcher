"""BITE: the list of an employer names only numbers; title, place and date stand on the job's own page."""

import gzip
import time

import pytest

from jobwatcher import config, detect, http, report, sources, watcher
from jobwatcher.config import Company, Config, Filters
from jobwatcher.http import FetchError
from jobwatcher.models import Job
from jobwatcher.store import Store
from jobwatcher.watcher import check_once

A, B, C, D = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)


def sitemap(*ids):
    return ('<?xml version="1.0"?><urlset>' + "".join(f"<url><loc>https://jobs.x.de/jobposting/{i}</loc></url>" for i in ids)
            + "</urlset>").encode()


def company(filters=None):
    return Company("X", "bite", {"url": "https://jobs.x.de"}, filters or Filters())


@pytest.mark.parametrize("pack", [gzip.compress, bytes])
def test_the_list_is_read_packed_or_not(monkeypatch, pack):
    asked = []
    monkeypatch.setattr(sources, "request", lambda url, **kw: asked.append(url) or pack(sitemap(A, B, A)))
    jobs = sources.bite(company())
    assert asked == ["https://jobs.x.de/sitemap.xml.gz"]
    assert [(j.id, j.title, j.url) for j in jobs] == [(i, "", f"https://jobs.x.de/jobposting/{i}") for i in (A, B)]


def test_an_answer_without_a_sitemap_is_an_error_and_an_empty_one_is_not(monkeypatch):
    monkeypatch.setattr(sources, "request", lambda url, **kw: sitemap())
    assert sources.bite(company()) == []
    monkeypatch.setattr(report, "fetch_jobs", lambda c: [])
    assert report.verify_company(company(), Filters()).ok
    monkeypatch.setattr(sources, "request", lambda url, **kw: b"<html>Wartung</html>")
    with pytest.raises(FetchError):
        sources.bite(company())


def test_detected_by_a_job_link():
    found = detect.detect(f"https://jobs.x.de/jobposting/{A}")
    assert (found.type, found.options()) == ("bite", {"url": "https://jobs.x.de"})
    assert detect._detect_platform_page("https://www.x.de/karriere", f'<a href="https://jobs.x.de/jobposting/{A}">').value == "https://jobs.x.de"


def test_all_addresses_share_one_lane():
    config.share_successfactors_lane([Company(n, "bite", {"url": f"https://jobs.{n}.example"}, Filters()) for n in "pq"])
    assert {http.lane_of(f"jobs.{n}.example") for n in "pq"} == {("bite", 2.0)}


PAGES = {A: {"title": "Werkstudent Daten (m/w/d)", "location": "Ulm, Germany", "posted": "2026-12-21"},
         B: {"title": "Koch", "location": "Ulm, Germany", "posted": "2026-12-21"},
         C: {"title": "Studentische Hilfskraft", "location": "Ulm, Germany", "posted": ""}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    filters = Filters(include=["werkstudent*", "studentische hilfskraft"], field=["daten"], only_field=True, home=["germany"],
                      abroad=["spain"], remote=["remote"])
    cfg = Config(path=tmp_path / "c.toml", interval_minutes=15, database=tmp_path / "x.db",
                 notify_existing_on_first_run=False, request_gap_seconds=2, max_parallel=4, skip_off_hours=True,
                 retire=False, check_every={}, search_terms=[], filters=filters, notify={}, companies=[company(filters)])
    listed, opened, broken = [], [], set()

    def page(url):
        opened.append(url[-40:])
        if url[-40:] in broken:
            raise FetchError("timed out")
        return PAGES[url[-40:]]

    monkeypatch.setattr(sources, "request", lambda url, **kw: sitemap(*listed))
    monkeypatch.setattr(watcher, "page_posting", page)
    monkeypatch.setattr(watcher, "page_description", lambda url: "Du hilfst uns mit Daten und Python")
    return cfg, Store(cfg.database), listed, opened, broken


def test_every_new_job_is_named_by_its_page_once(world):
    cfg, store, listed, opened, _ = world
    check_once(cfg, store, [])
    listed += [A, B, C]
    result = check_once(cfg, store, [], force_all=True)
    assert sorted(j.title for j in result.alerted["X"]) == ["Studentische Hilfskraft", "Werkstudent Daten (m/w/d)"]
    assert not result.lost and not result.incomplete
    assert sorted(opened) == [A, B, C]
    assert store.saved_places("X")[B] == ("Koch", "Ulm, Germany")
    assert "X" in store.last_matches()
    assert not check_once(cfg, store, [], force_all=True).alerted
    assert sorted(opened) == [A, B, C]


def test_a_page_that_cannot_be_read_is_tried_again(world):
    cfg, store, listed, opened, broken = world
    check_once(cfg, store, [])
    listed.append(A)
    broken.add(A)
    assert not check_once(cfg, store, [], force_all=True).alerted
    broken.clear()
    assert [j.id for j in check_once(cfg, store, [], force_all=True).alerted["X"]] == [A]


def test_jobs_of_the_first_check_reach_the_page_of_open_jobs_without_an_alert(world, monkeypatch):
    cfg, store, listed, opened, broken = world
    listed += [A, B, C, D]
    broken.add(D)
    result = check_once(cfg, store, [])
    assert not result.alerted
    assert opened == []                              # the next round reads them, while its checks run
    assert not check_once(cfg, store, [], force_all=True).alerted
    assert sorted(opened) == [A, B, C, D]
    wanted = dict(store.db.execute("SELECT job_id, wanted FROM open_jobs"))
    assert wanted == {A: 1, B: 0, C: 1, D: -2}
    assert store.db.execute("SELECT title, posted FROM jobs WHERE job_id = ?", (A,)).fetchone()[:2] == ("Werkstudent Daten (m/w/d)", "2026-12-21")
    assert not check_once(cfg, store, [], force_all=True).alerted
    listed.remove(A)                                 # filled: it leaves the page
    check_once(cfg, store, [], force_all=True)
    assert store.db.execute("SELECT closed != '' FROM open_jobs WHERE job_id = ?", (A,)).fetchone()[0] == 1


def test_only_so_many_pages_a_round(world, monkeypatch):
    cfg, store, listed, opened, _ = world
    monkeypatch.setattr(watcher, "FIRST_CHECK_TITLES_PER_RUN", 1)
    listed += [A, B]
    check_once(cfg, store, [])
    assert check_once(cfg, store, [], force_all=True).title_pages == 1 == len(opened)
    check_once(cfg, store, [], force_all=True)
    assert sorted(opened) == [A, B]
    assert not check_once(cfg, store, [], force_all=True).title_pages


def test_no_page_is_opened_after_the_rounds_time(world):
    cfg, store, listed, opened, _ = world
    waiting = [("X", "student", Job(A, "", "https://jobs.x.de/jobposting/" + A))]
    assert watcher.read_first_titles(waiting, {"X": cfg.companies[0]}, time.monotonic() - 1) == {} and not opened


def test_an_address_without_a_start_page_is_not_refused(monkeypatch):
    job = "https://jobs.x.de/jobposting/" + A
    monkeypatch.setattr(sources, "request", lambda url, **kw: sitemap(A))
    monkeypatch.setattr(report, "check_link", lambda url: (url == job, "opens" if url == job else "HTTP 404"))
    assert report.verify_company(company(), Filters()).ok


def test_a_country_in_small_letters_is_known():
    place = sources.posting_location({"jobLocation": {"address": {"addressLocality": "Wien", "addressCountry": "at"}}})
    assert place == "Wien, Austria"
