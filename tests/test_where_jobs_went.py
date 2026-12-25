"""Each source's new jobs are counted by where they went, so that no filter loses any unseen (2026-12-25)."""

from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from jobwatcher import watcher
from jobwatcher.config import Filters, load
from jobwatcher.http import FetchError
from jobwatcher.models import Job
from jobwatcher.report import run_summary
from jobwatcher.store import Store
from jobwatcher.watcher import CheckResult, check_once

CONFIG = """
[settings]
database = "jobs.db"
request_gap_seconds = 0
skip_off_hours = true
[filters]
include = ["werkstudent", "praktikum"]
exclude = ["security"]
field = ["data"]
avoid = ["mechanical"]
only_field = true
locations = ["berlin", "paris"]
home = ["berlin"]
abroad = ["paris"]
outside = ["india"]
[[company]]
name = "Acme"
type = "smartrecruiters"
company = "acme"
[[company]]
name = "Other"
type = "smartrecruiters"
company = "other"
"""


@pytest.fixture()
def world(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    cfg, store, lists = load(tmp_path / "config.toml"), Store(tmp_path / "jobs.db"), {"Acme": [], "Other": []}

    def description(url):
        if "down" in url:
            raise FetchError("HTTP 503")
        return "data" if "good" in url else "sales"
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: list(lists[c.name]))
    monkeypatch.setattr(watcher, "page_description", description)
    monkeypatch.setattr(watcher, "page_location", lambda url: "Delhi, India" if "far" in url else "")
    yield cfg, store, lists
    store.close()


def J(i, title, place="Berlin", posted=""):
    return Job(i, title, f"https://x.example/{i}", place, posted)


def test_every_new_job_is_counted_once_with_its_reason(world):
    cfg, store, lists = world
    lists["Acme"], lists["Other"] = [J("1", "Werkstudent Data Lake")], [J("shared-id", "Werkstudent Data Mesh")]
    first = check_once(cfg, store, [], force_all=True)
    assert first.went == {("Acme", False): {"first check": 1}, ("Other", False): {"first check": 1}} and first.known["Acme"] == 0
    ago = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()   # noqa: E731
    lists["Acme"] += [
        J("2", "Senior Engineer"), J("3", "Werkstudent Data Security"), J("4", "Werkstudent Mechanical"), J("5", "Werkstudent Sales"),
        J("6", "Werkstudent Data", "Delhi, India"), J("7", "Werkstudent Data", "Paris"), J("far", "Werkstudent Data Far", ""),
        J("bad", "Werkstudent"), J("good", "Praktikum (m/w/d)"), J("down", "Praktikum"), J("old", "Werkstudent Data Old", posted=ago(60)),
        J("sun", "Werkstudent Data Night", posted="2026-12-20T10:15:00+01:00"), J("shared-id", "Werkstudent Data Mesh"),
        J("twice", "Werkstudent Data Lake"), J("ok", "Werkstudent Data Science")]
    result = check_once(cfg, store, [], force_all=True)
    assert result.went[("Acme", False)] == Counter({
        "include": 1, "exclude": 1, "avoid": 1, "field": 2, "outside": 2, "abroad": 1, "page not read yet": 1, "old date": 1,
        "night or weekend": 1, "on another site": 1, "posted twice": 1, "alerted": 2})
    assert result.known["Acme"] + result.went[("Acme", False)].total() == len(lists["Acme"])
    assert not result.lost and ("Other", False) not in result.went
    text = run_summary(result, 2)
    assert "where the 15 new jobs went: " in text and "2 outside Europe" in text and "| Acme | 1 | 15 | " in text and "bug" not in text


def test_a_rule_that_drops_a_job_without_a_word_is_reported(world, monkeypatch):
    cfg, store, lists = world
    check_once(cfg, store, [], force_all=True)
    lists["Acme"] = [J("ok", "Werkstudent Data | AI")]
    asked = []
    # A filter that says no only at the second look: nothing names it, so the count must.
    monkeypatch.setattr(Filters, "location_ok", lambda self, place: asked.append(1) or len(asked) != 3)
    result = check_once(cfg, store, [], force_all=True)
    assert [j.id for j in result.lost["Acme"]] == ["ok"] and result.went[("Acme", False)] == {"lost": 1}
    assert "Lost without a reason (a bug): 1 new job(s) of Acme, e.g. [Werkstudent Data / AI]" in run_summary(result, 2)


def test_a_quiet_round_says_nothing(world):
    cfg, store, _ = world
    check_once(cfg, store, [], force_all=True)
    text = run_summary(check_once(cfg, store, [], force_all=True), 2)
    assert "went" not in text and "went" not in run_summary(CheckResult(), 2)


def test_the_full_time_search_counts_apart(world):
    cfg, store, lists = world
    acme = cfg.companies[0]
    acme.fulltime = Filters(include=["engineer"], level=["senior"])
    check_once(cfg, store, [], force_all=True)
    lists["Acme"] = [J("1", "Werkstudent Data"), J("2", "Data Engineer"), J("3", "Senior Data Engineer")]
    result = check_once(cfg, store, [], force_all=True)
    assert result.went[("Acme", False)] == {"alerted": 1, "include": 2}
    assert result.went[("Acme", True)] == {"include": 1, "alerted": 1, "level": 1}
    assert "Full-time search, where the 3 new jobs went" in run_summary(result, 2)
