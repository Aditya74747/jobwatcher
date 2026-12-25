"""`jobwatcher why LINK`: why a job found by hand was not alerted."""

import time
from datetime import datetime, timedelta, timezone

import pytest

from jobwatcher import why
from jobwatcher.config import Company, Config, Filters
from jobwatcher.models import Job
from jobwatcher.store import Store

NOW = datetime.now(timezone.utc)
FILTERS = Filters(include=["werkstudent*"], exclude=["*security*"], locations=["germany", "spain"], outside=["usa", "new zealand"],
                  avoid=["produktion"], field=["data", "ki"], broad=["digital"], home=["germany"], abroad=["spain"], remote=["remote"], only_field=True)


@pytest.fixture()
def cfg(tmp_path):
    return Config(tmp_path / "config.toml", 15, tmp_path / "jobs.db", False, 2, 2, True, False, {}, [], FILTERS, {}, [
        Company("Acme", "greenhouse", {"board": "acme"}, FILTERS),
        Company("Beta", "rss", {"url": "https://jobs.beta.de/feed?q={search}", "search": ["Werkstudent"]}, FILTERS),
        Company("Off", "lever", {"site": "off"}, FILTERS, enabled=False)])


@pytest.fixture()
def store(cfg):
    s = Store(cfg.database)
    s.mark_baselined("Acme")
    s.db.execute("UPDATE companies SET baselined_at = ?", ((NOW - timedelta(days=50)).isoformat(timespec="seconds"),))
    yield s
    s.close()


def save(store, number, title, place="Germany", company="Acme", days=1.0, posted=""):
    url = f"https://job-boards.greenhouse.io/{company.lower()}/jobs/{number}"
    store.record(company, [Job(str(number), title, url, place, posted)])
    store.db.execute("UPDATE jobs SET first_seen = ? WHERE job_id = ? AND company = ?",
                     ((NOW - timedelta(days=days)).isoformat(timespec="seconds"), str(number), company))
    return url


def answer(cfg, store, url, **kw):
    return "\n".join(why.explain(cfg, store, url, **{"open_page": False, **kw}))


def test_each_filter_is_named(cfg, store):
    for number, (title, place, reason) in enumerate((
            ("Data Engineer", "Germany", "no student word"), ("Werkstudent Data Security", "Germany", '"security"'),
            ("Werkstudent Produktion", "Germany", '"produktion"'), ("Werkstudent Marketing", "Germany", "no software"),
            ("Werkstudent Data", "Auckland, NZ", "outside Europe"), ("Werkstudent Data", "Spain", "not in Germany")), 1000001):
        assert reason in answer(cfg, store, save(store, number, title, place)), title


def test_rules_after_the_filters(cfg, store):
    save(store, 2000001, "Werkstudent Data", days=45)
    assert "a repost: the first copy went up 44 days" in answer(cfg, store, save(store, 2000002, "Werkstudent Data"))
    save(store, 2000003, "Werkstudent KI", days=3)
    assert "2 day(s) before (posted twice)" in answer(cfg, store, save(store, 2000004, "Werkstudent KI"))
    # The first copy itself is judged as of its own day, not by the copies that came later.
    assert "an alert should have gone out" in answer(cfg, store, "https://job-boards.greenhouse.io/acme/jobs/2000003")
    assert "at night or on a weekend (Sat 23:10" in answer(cfg, store, save(store, 2000005, "Werkstudent Data X", posted="2026-12-19T22:10:00+00:00"))
    save(store, 2000006, "Werkstudent Digital", company="Beta", days=5)
    assert "Beta had listed the same job before" in answer(cfg, store, save(store, 2000006, "Werkstudent Digital"))


def test_a_silent_first_check_and_the_log(cfg, store):
    url = save(store, 3000001, "Werkstudent Data", days=50)
    assert "saves everything without alerts" in answer(cfg, store, url) and "should have" not in answer(cfg, store, url)
    log = [{"url": url, "seen": "2026-12-24T02:07Z", "watcher": "student", "status": "alerted"}]
    assert answer(cfg, store, url.replace("https", "http") + "/?utm_source=x", log=log).endswith("alerted.")


def test_a_job_we_never_saw(cfg, store, monkeypatch):
    board = "https://boards.greenhouse.io/acme/jobs/4000001"
    assert "has not been checked yet" in answer(cfg, store, board)
    store.mark_checked("Acme", time.time() - 600)
    store.save_backoff("Acme", 3, 7)
    text = answer(cfg, store, board)
    assert "last 3 check(s) failed" in text and "rests for about 7 more rounds" in text and "not in the list" in text
    page = {"title": "Werkstudent Data", "location": "Germany", "posted": datetime.now(timezone.utc).isoformat()}
    monkeypatch.setattr(why, "page_posting", lambda url: page)
    text = answer(cfg, store, board, open_page=True)
    assert "the next check may still find it" in text and "it would pass" in text
    page.update(title="Werkstudent Security", posted="2026-01-01")
    assert '"security"' in answer(cfg, store, board, open_page=True)
    assert "switched off" in answer(cfg, store, "https://jobs.lever.co/off/8f14e45f-ceea-467f-9575-1a2b3c4d5e6f")
    store.mark_checked("Beta", time.time())
    assert "asked for words only: Werkstudent" in answer(cfg, store, "https://jobs.beta.de/job/5")


def test_not_watched_and_sites_that_are_never_read(cfg, store, monkeypatch):
    monkeypatch.setattr(why, "page_posting", lambda url: pytest.fail("must not be opened"))
    assert "never read" in answer(cfg, store, "https://de.linkedin.com/jobs/view/123456789", open_page=True)
    assert "Not watched" in answer(cfg, store, "https://karriere.gamma.de/jobs/12")
    assert "Acme is watched, but through https://job-boards.greenhouse.io/acme" in answer(cfg, store, "https://www.acme.com/careers/12")
    assert "whole link" in answer(cfg, store, "acme")


def test_a_generic_title_is_judged_by_its_page(cfg, store, monkeypatch):
    url = save(store, 5000001, "Werkstudent (m/w/d)")
    monkeypatch.setattr(why, "page_description", lambda u: "Du hilfst im Lager.")
    assert "neither does the description" in answer(cfg, store, url, open_page=True)
    monkeypatch.setattr(why, "page_description", lambda u: "Du baust Data Pipelines.")
    assert "should have gone out" in answer(cfg, store, url, open_page=True)
