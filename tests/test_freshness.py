"""Use only synthetic snapshots and a temporary copy of the old database schema."""

import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from jobwatcher import alert_text, config, http, open_page, report, sources, watcher
from jobwatcher.models import Job
from jobwatcher.store import Store


def test_existing_state_and_old_notification_survive_upgrade(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE jobs(company,job_id,title,url,location,posted,first_seen,PRIMARY KEY(company,job_id));
        INSERT INTO jobs VALUES ('Muster','1','Werkstudent Data','u','Berlin','2026-10-01','2026-10-02');
    """)
    db.close()
    store = Store(path)
    job = Job("1", "Werkstudent Data", "u", "Berlin", "2026-10-01")
    old = dict(id="1", title=job.title, url="u", location="Berlin", posted=job.posted,
               employer="", category="", tags="", note="", fulltime=False)
    store.db.execute("INSERT INTO unsent VALUES ('phone','Muster',?,'2026-10-02')", (json.dumps(old, sort_keys=True),))
    store.drop_unsent("phone", "Muster", store.unsent()[0][2])
    assert not store.unsent()
    assert not store.record("Muster", [replace(job, posted="2026-12-20", updated="2026-12-21")])
    store.close()
    store = Store(path)
    [(seen, _, saved)] = store.recent()
    assert (seen, saved.posted, saved.updated) == ("2026-10-02", "2026-10-01", "2026-12-21")
    store.close()


def test_edits_and_copies_do_not_refresh_the_opening(monkeypatch):
    now = datetime(2026, 12, 27, 11, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(sources, "get_json", lambda url: {"jobs": [
        {"id": 1, "title": "Werkstudent Software", "absolute_url": "u", "updated_at": now.isoformat()}]})
    [j] = sources.greenhouse(config.Company("Muster", "greenhouse", {"board": "muster"}, config.Filters()))
    assert j.updated == now.isoformat() and not j.posted
    j = replace(j, first_seen="2026-12-01T10:00:00Z")
    copy = replace(j, id="b", employer="Muster", board_posted="2026-12-27", first_seen=now.isoformat())
    rows = [(j.first_seen, "Muster", j), (copy.first_seen, "Board", copy)]
    [out] = json.loads(open_page.data(rows, config.Filters(), now=now))["jobs"]
    assert out["day"] == "2026-12-01" and out["seen"] == j.first_seen
    assert out["timestamps"][0]["updated"] == j.updated and out["timestamps"][1]["board_posted"] == "2026-12-27"
    assert [t["id"] for t in out["timestamps"]] == out["ids"]
    assert "01.12.2026 11:00" in open_page.page(rows, config.Filters(), now=now)
    assert "first seen 26 days ago" in alert_text.describe("Muster", j, now=now)[1]
    assert "listed today" in alert_text.describe("Board", copy, now=now)[1]
    assert "posted 17 min ago" in alert_text.describe("Muster", replace(j, posted="2026-12-27T10:43:00Z"), now=now)[1]
    assert "posted today" in alert_text.describe("Muster", replace(j, posted="2026-12-27T00:00:00Z"), now=now)[1]


def test_germany_snapshot_rounds(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text("""
[settings]
market_log = "market"
[filters]
include = ["werkstudent"]
only_field = true
field = ["software", "data"]
[[company]]
name = "Board"
type = "germany_index"
""", encoding="utf-8")
    cfg = config.load(path)
    c = cfg.companies[0]
    store = Store(tmp_path / "test.db")
    now = datetime.now(timezone.utc)
    recent = now - timedelta(minutes=10)
    row = dict(source="jobspy_indeed", title="Werkstudent Software", company="Muster", location="Berlin, BE",
               url="https://de.indeed.com/viewjob?jk=0123456789abcdef", posted_at=recent.date().isoformat(),
               first_seen=recent.isoformat())
    rows = [row, dict(row, source="other"), dict(row, url="https://de.indeed.com/viewjob?jk=1111111111111111",
                                                posted_at=(now - timedelta(days=8)).date().isoformat()),
            dict(row, url="https://de.indeed.com/viewjob?jk=2222222222222222",
                 first_seen=(now - timedelta(hours=25)).isoformat())]
    stamp = recent.strftime("%Y-%m-%d %H:%M UTC")
    calls = []

    def answer(url, **kw):
        assert url.startswith("https://raw.githubusercontent.com/ashishtiwari03/work-in-germany/main/data/")
        calls.append(url.rsplit("/", 1)[1])
        if calls[-1] == "stats.json":
            return {"total_jobs": len(rows), "last_updated": stamp}
        return {"metadata": {"total": len(rows), "last_updated": stamp}, "jobs": rows}

    def no_visit(*args, **kw):
        pytest.fail("A board link must never be opened")

    monkeypatch.setattr(sources, "get_json", answer)
    for fn in ("_with_description", "_with_page_location", "page_facts", "page_posting"):
        monkeypatch.setattr(watcher, fn, no_visit)
    monkeypatch.setattr(report, "check_link", no_visit)

    def run():
        return watcher.check_once(cfg, store, [], force_all=True)

    first = run()
    assert first.baselined == {"Board": 1} and not first.alerted
    assert "unchanged" in run().snapshots["Board"]
    assert calls == ["stats.json", "jobs.json", "stats.json"]
    stamp = (now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M UTC")
    rows.extend([dict(row, title="Werkstudent Data", url="https://de.indeed.com/viewjob?jk=3333333333333333"),
                 dict(row, title="Werkstudent", url="https://de.indeed.com/viewjob?jk=4444444444444444"),
                 dict(row, url="https://de.indeed.com.evil.example/viewjob?jk=5555555555555555")])
    second = run()
    [new] = second.alerted["Board"]
    assert new.title == "Werkstudent Data" and new.indexed == recent.isoformat() and new.first_seen
    assert not second.lost and "Board" in second.incomplete
    assert not run().alerted and len(store.open_jobs()) == 2
    stamp = now.strftime("%Y-%m-%d %H:%M UTC")
    rows.append(dict(row, title="Werkstudent Data", url="https://de.indeed.com/viewjob?jk=eeeeeeeeeeeeeeee"))
    repeat = run()
    assert not repeat.alerted and repeat.duplicates["Board"]
    assert not report.verify_company(c, cfg.filters).problem
    assert report.quick_verify(c, store.recent(), {}).unchecked
    assert not store.pages_to_read(10)
    store.close()


def test_bad_snapshot_never_means_empty(monkeypatch):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    c = config.Company("Board", "germany_index", {}, config.Filters())
    stats = {"total_jobs": 2, "last_updated": stamp}
    for bad in [{}, {"jobs": []}, {"jobs": [{}], "metadata": {"total": 2, "last_updated": stamp}},
                {"jobs": [{}, {}], "metadata": {"total": 2, "last_updated": stamp}}]:
        monkeypatch.setattr(sources, "get_json", lambda url, bad=bad, **kw: stats if url.endswith("stats.json") else bad)
        with pytest.raises(http.FetchError):
            sources.fetch_jobs(c)
    monkeypatch.setattr(sources, "get_json", lambda *a, **kw: dict(stats, last_updated="2000-01-01 01:00 UTC"))
    with pytest.raises(http.FetchError, match="stale"):
        sources.fetch_jobs(c)


@pytest.mark.parametrize("host", ["de.indeed.com", "www.stepstone.de", "xing.com"])
def test_board_links_are_manual_only(monkeypatch, host):
    monkeypatch.setattr(http.urllib.request, "urlopen", lambda *a, **kw: pytest.fail("unexpected network request"))
    with pytest.raises(http.FetchError, match="Manual job link"):
        http.request("https://" + host + "/test")
