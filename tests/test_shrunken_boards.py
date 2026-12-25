"""Boards that suddenly lost half their jobs or more are named in the run report (2026-12-25)."""

import pytest

from jobwatcher.config import Company, Config, Filters
from jobwatcher.models import Job
from jobwatcher.report import run_summary
from jobwatcher.store import Store
from jobwatcher.watcher import check_once


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "jobs.db")
    yield s
    s.close()


def jobs(n, start=0):
    return [Job(str(i), f"Job {i}", "u", "Berlin") for i in range(start, start + n)]


def test_a_sudden_loss_is_remembered_until_it_recovers(store):
    for n, shown in ((40, None), (38, None), (19, (38, 19)), (15, (38, 15)), (30, None), (0, (30, 0))):
        store.note_listed("Acme", jobs(n))
        assert [(row[1], row[2]) for row in store.shrunken()] == ([shown] if shown else []), n
    store.note_listed("Slow", jobs(40))
    for n in (30, 20, 14, 10):   # closes jobs little by little: each step is less than half
        store.note_listed("Slow", jobs(n))
    store.note_listed("Tiny", jobs(6))
    store.note_listed("Tiny", jobs(1))
    assert [row[0] for row in store.shrunken()] == ["Acme"]


def test_after_a_week_the_new_number_is_normal(store):
    store.note_listed("Acme", jobs(40))
    store.note_listed("Acme", jobs(10))
    store.db.execute("UPDATE listed SET since = '2026-01-01T00:00:00+00:00'")
    assert store.shrunken() == []
    store.note_listed("Acme", jobs(9))
    assert store.shrunken() == [] and store.db.execute("SELECT before FROM listed").fetchone() == (9,)


def test_the_round_reports_it_with_samples(tmp_path, monkeypatch, store):
    cfg = Config(tmp_path / "c.toml", 15, tmp_path / "x.db", False, 2, 2, False, False, {}, [], Filters(), {},
                 [Company("Acme", "greenhouse", {"board": "a"}, Filters()), Company("Board", "arbeitnow", {}, Filters())])
    listing = jobs(20)
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: list(listing))
    assert check_once(cfg, store, [], force_all=True).shrunken == []
    listing[:] = [Job("99", "Finance | Manager", "u", "Zug")] + jobs(3)
    result = check_once(cfg, store, [], force_all=True)
    assert [row[:3] for row in result.shrunken] == [("Acme", 20, 4)]   # a job board's number means nothing
    assert "| Acme | 20 | 4 | " in run_summary(result, 2) and "Finance / Manager (Zug); Job 0 (Berlin)" in run_summary(result, 2)
    listing.clear()
    assert "Finance / Manager (Zug)" in run_summary(check_once(cfg, store, [], force_all=True), 2)   # listed last
    # Another board or other search words: a new start, not a loss.
    cfg.companies[0].options["board"] = "b"
    assert check_once(cfg, store, [], force_all=True).shrunken == []
