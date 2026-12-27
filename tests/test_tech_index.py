"""GitHub-only European internship listings. No test visits a real job site."""

from datetime import datetime, timedelta, timezone

import pytest

from jobwatcher import config, report, sources, watcher, why
from jobwatcher.http import FetchError
from jobwatcher.store import Store


def snapshot(now):
    today = now.date().isoformat()
    rows = {}
    for employer, link in [
        ("Microsoft", "https://apply.careers.microsoft.com/careers/job/1"),
        ("IBM", "https://careers.ibm.com/careers/JobDetail?jobId=1"),
        ("Meta", "https://www.metacareers.com/jobs/1"),
        ("Amazon", "https://www.amazon.jobs/en/jobs/1/software-intern"),
    ]:
        rows[employer.lower() + ":1"] = dict(
            company=employer, title="Software Intern", active=True, external_id="1", locations=["Berlin, DEU"],
            first_seen=today, last_seen=today, posted=None, url=link)
    return dict(updated_at=now.isoformat(), jobs=rows)


def test_tracker_never_contacts_companies_or_alerts_on_late_imports(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("""
[settings]
market_log = "market"
[filters]
include = ["intern"]
exclude = ["recruiting"]
field = ["software", "data"]
only_field = true
[[company]]
name = "Tracker"
type = "tech_index"
exclude_more = ["business developer", "phd"]
""", encoding="utf-8")
    cfg = config.load(path)
    c = cfg.companies[0]
    assert set(c.filters.exclude) == {"recruiting", "business developer", "phd"}
    store = Store(tmp_path / "state.db")
    now = datetime.now(timezone.utc)
    data = snapshot(now - timedelta(minutes=2))

    def answer(url, **kw):
        assert url == sources._TECH_JOBS and url.startswith("https://raw.githubusercontent.com/")
        return data

    def blocked(*args, **kw):
        pytest.fail("No automated visits to an indexed employer")

    monkeypatch.setattr(sources, "get_json", answer)
    for fn in ("_with_description", "_with_page_location", "page_facts", "page_posting"):
        monkeypatch.setattr(watcher, fn, blocked)
    monkeypatch.setattr(report, "check_link", blocked)
    monkeypatch.setattr(why, "page_posting", blocked)
    monkeypatch.setattr(why, "page_description", blocked)

    def check():
        return watcher.check_once(cfg, store, [], force_all=True)

    first = check()
    assert first.baselined == {"Tracker": 4} and not first.alerted
    assert "4 active listings" in first.snapshots["Tracker"]
    assert not watcher.read_first_titles([("Tracker", "student", store.recent()[0][2])], {"Tracker": c}, None)
    assert "unchanged" in check().snapshots["Tracker"]
    assert report.verify_company(c, cfg.filters).ok
    assert report.quick_verify(c, store.recent(), {}).unchecked
    for row in data["jobs"].values():
        assert why.explain(cfg, store, row["url"])
    assert why.explain(cfg, store, "https://www.amazon.jobs/en/jobs/987/software")
    assert why.explain(cfg, store, "https://www.amazon.jobs:443/en/jobs/987/software")
    data["updated_at"] = now.isoformat()
    old = (now - timedelta(days=30)).date().isoformat()
    ibm = data["jobs"]["ibm:1"]
    for i, changes in enumerate([
        {"title": "Data Intern"},
        {"title": "Software Intern"},  # same employer, title and city with a different ID
        {"title": "Software Testing Intern", "first_seen": old},
        {"title": "Software Engineering Intern", "posted": old},
        {"title": "Intern"},
        {"title": "Software Intern PhD"},
    ], start=2):
        data["jobs"][f"ibm:{i}"] = dict(ibm, external_id=str(i), url=ibm["url"][:-1] + str(i), **changes)
    second = check()
    [new] = second.alerted["Tracker"]
    assert new.id == "ibm:2" and new.location == "Berlin, Germany"
    assert not new.posted and new.indexed == ibm["first_seen"]
    assert second.duplicates["Tracker"] and not second.lost
    assert not check().alerted and not store.pages_to_read(20)
    store.close()


def test_tracker_rejects_bad_snapshots_and_filters_old_or_unsafe_rows(monkeypatch):
    now = datetime.now(timezone.utc)
    c = config.Company("Tech", "tech_index", {}, config.Filters())
    data = snapshot(now)
    monkeypatch.setattr(sources, "get_json", lambda *args, **kw: data)
    data["jobs"]["amazon:1"]["url"] = "https://www.amazon.jobs.example.org/en/jobs/1/bad"
    data["jobs"]["meta:1"]["active"] = False
    old = (now - timedelta(days=5)).date().isoformat()
    data["jobs"]["microsoft:1"].update(first_seen=old, last_seen=old)
    jobs = sources.fetch_jobs(c)
    assert jobs.gaps and [j.id for j in jobs] == ["ibm:1"]
    assert {j.id for j in jobs.history} == {"meta:1", "microsoft:1"}
    with pytest.raises(FetchError, match="backwards"):
        sources.fetch_jobs(c, previous_snapshot=(now + timedelta(minutes=1)).isoformat())
    for bad in ({"jobs": {}}, snapshot(now + timedelta(days=1)), snapshot(now - timedelta(hours=19))):
        data = bad
        with pytest.raises(FetchError):
            sources.fetch_jobs(c)
