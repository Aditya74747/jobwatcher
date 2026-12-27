"""Coverage, scheduling and timestamp regressions. Offline only."""
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from jobwatcher import alert_text, config, http, open_page, report, sources, watcher
from jobwatcher.models import Job
from jobwatcher.store import Store


@pytest.fixture(scope="module")
def cfg():
    return config.load(Path(__file__).resolve().parents[1] / "config.toml")


@pytest.fixture(scope="module")
def boards(cfg):
    return {c.name: c for c in cfg.companies}


def test_tuebingen_published_feed_and_department(boards, monkeypatch):
    c = boards["Universität Tübingen"]
    base = "https://uni-tuebingen.de/universitaet/karriere/freie-stellen/"
    calls = []

    def feed(url):
        calls.append(url)
        return b"""<rss><channel><item><guid>42</guid><title>Studentische Hilfskraft</title>
        <description>Fachbereich Informatik</description><link>https://uni-tuebingen.de/article/42/</link>
        <pubDate>Tue, 22 Dec 2026 14:56:25 +0100</pubDate></item></channel></rss>"""

    monkeypatch.setattr(sources, "request", feed)
    job, = sources.fetch_jobs(c)
    assert calls == [base + "feed.xml"] and c.require("careers_url") == base
    assert job.id == "42" and "Informatik" in job.category
    assert watcher._date(job.posted) == datetime(2026, 12, 22, 13, 56, 25, tzinfo=timezone.utc)


def test_german_index_extends_existing_ids_without_extra_requests(boards, monkeypatch, tmp_path):
    c = next(c for c in boards.values() if c.type == "germany_index")
    stamp = datetime.now(timezone.utc)
    day = stamp.date().isoformat()
    job = dict(company="Example", title="Software Intern", location="Berlin, Germany",
               posted_at=day, first_seen=stamp.isoformat())
    rows = [dict(job, source="jobspy_indeed", url="https://de.indeed.com/viewjob?jk=0123456789abcdef"),
            dict(job, source="jobspy_linkedin", url="https://www.linkedin.com/jobs/view/123"),
            dict(job, source="jobspy_glassdoor", url="https://www.glassdoor.de/job-listing/j?jl=123"),
            dict(job, source="jobspy_linkedin", url="https://www.linkedin.com.evil.example/jobs/view/123")]
    meta = dict(total=len(rows), last_updated=stamp.strftime("%Y-%m-%d %H:%M UTC"))
    calls = []

    def answer(url, **kw):
        assert url.startswith(sources._GERMANY_DATA)
        calls.append(url.split("/")[-1])
        return dict(total_jobs=len(rows), **meta) if calls[-1] == "stats.json" else dict(jobs=rows, metadata=meta)

    monkeypatch.setattr(sources, "get_json", answer)
    jobs = sources.fetch_jobs(c)
    assert jobs.gaps and [j.id for j in jobs] == ["indeed:0123456789abcdef", "linkedin:123", "glassdoor:123"]
    assert sources.fetch_jobs(c, previous_snapshot=jobs.snapshot).unchanged
    assert calls == ["stats.json", "jobs.json", "stats.json"]
    store = Store(tmp_path / "test.db")
    store.mark_index_copies(c.name, jobs, jobs.history)
    assert sum(bool(j.earlier_listing) for j in jobs) == 2
    store.close()
    monkeypatch.setattr(http, "_open", lambda *a, **kw: pytest.fail("manual link"))
    for j in jobs:
        with pytest.raises(http.FetchError, match="Manual job link"):
            http.request(j.url)
    rows[1]["url"] += "?next=anything"
    with pytest.raises(http.FetchError, match="linkedin"):
        sources.fetch_jobs(c)


def test_priority_and_long_wait_without_raising_site_budget(cfg, boards, monkeypatch):
    assert cfg.priority_companies <= boards.keys()
    monkeypatch.setattr(watcher, "company_lane", lambda c: ("site", 2))
    companies = [config.Company(f"x{i}", "greenhouse", {}, cfg.filters) for i in range(10)]
    last = {c.name: i for i, c in enumerate(companies)}
    active = {c.name: "active" for c in companies[1:-1]}
    now, later = watcher.within_budget(companies, active, last, budget=12, priority=frozenset({"x9"}))
    assert {c.name for c in now} == {"x0", "x1", "x2", "x3", "x4", "x9"}
    assert len(later) == 4


def test_priority_runs_first_but_respects_cooldown_and_reports_real_time(cfg, tmp_path, monkeypatch):
    boards = [config.Company(n, "greenhouse", {}, cfg.filters) for n in ("Other", "SAP", "Google")]
    cfg = replace(cfg, companies=boards, market_log=None, max_parallel=1)
    store = Store(tmp_path / "test.db")
    calls = []

    def fetch(c):
        calls.append(c.name)
        if c.name == "Other":
            raise http.SitePaused("wait")
        return [Job("1", "Other title", "https://example.org")]

    store.mark_checked("Google", datetime.now(timezone.utc).timestamp())
    boards[2].options["check_every_minutes"] = 120
    monkeypatch.setattr(watcher, "fetch_jobs", fetch)
    result = watcher.check_once(cfg, store, [])
    assert calls == ["SAP", "Other"] and result.not_due == ["Google"]
    assert result.site_paused == ["Other"] and result.priority_times == {"SAP": 0}
    assert "Priority boards due this round: 1. Deferred: 0" in report.run_summary(result, 3)
    assert "Other" not in store.last_success()
    store.close()


def test_preserve_baseline_and_recover_utc_dates():
    now = datetime(2026, 12, 27, 12, 10, tzinfo=timezone.utc)
    j = Job("10", "Intern", "https://example.org", first_seen="2026-12-10T12:00:00Z")
    rows = [("", "Test", j)]
    data = json.loads(open_page.data(rows, config.Filters(), now=now))["jobs"][0]
    assert data["day"] == data["seen"] == ""
    assert data["freshness"] == "already listed by 2026-12-10 (posting date unknown)"
    assert data["observed_by"] == j.first_seen
    j = replace(j, posted="2026-12-27 12:00:00 UTC")
    assert alert_text.freshness(j, now) == "posted under 1 hour ago"
    assert watcher._date(j.posted).hour == 12


def test_escaped_utf8_redirect_has_to_preserve_the_same_job(monkeypatch):
    u = "https://jobs.example/job/M%C3%BCnchen-Praktikum-%28IT%29/123456/"
    hops = []

    def hop(url, *args):
        hops.append(url)
        if url == u:
            return "/job/München-Praktikum-(IT)/789123-de_DE/".encode().decode("latin-1")
        return b"ok", url

    monkeypatch.setattr(http, "_one_hop", hop)
    assert http.request(u) == b"ok"
    assert hops[-1] == "https://jobs.example/job/M%C3%BCnchen-Praktikum-(IT)/789123-de_DE/"
    assert not sources.leads_elsewhere(u, hops[-1])
    assert sources.leads_elsewhere(u, hops[-1].replace("IT", "Finance"))
    assert sources.leads_elsewhere(u, hops[-1].replace("jobs.example", "other.example"))


def test_sitemaps_and_servicenow_location(boards, monkeypatch):
    board = boards["ServiceNow"]
    url = "https://careers.servicenow.com/jobs/jbr12345/software-intern/"
    page = f"<urlset><url><loc>{url}</loc></url></urlset>"
    monkeypatch.setattr(sources, "get_text", lambda *a, **kw: page)
    j, = sources.fetch_jobs(board)
    assert j.id == "jbr12345" and j.title == "software intern"
    page = """<h1 class="hero-heading">Software Intern</h1>
    <span class="job-location-item"><a>Berlin</a></span>
    <svg><use href="icon#calendar-clock"></use></svg> <time datetime="2026-12-20"></time>"""
    assert sources.page_posting(url) == dict(title="Software Intern", location="Berlin", posted="2026-12-20")
    page = "<sitemapindex><sitemap><loc>https://unrelated.invalid/sitemap1.xml</loc></sitemap></sitemapindex>"
    with pytest.raises(http.FetchError, match="index"):
        sources.fetch_jobs(boards["HPE"])


def test_schindler_mobile_copy_does_not_swallow_location(boards):
    a = '<a href="/abc/job/Berlin-role/1234/">Werkstudent IT</a>'
    page = f'<tr class="data-row">{a}{a}<span class="jobLocation">Berlin, DE</span><span class="jobDate">Dec 26, 2026</span></tr>'
    j, = sources._schindler("https://job.schindler.com", page, boards["Schindler"].require("link_pattern"))
    assert j.location == "Berlin, Germany" and j.posted == "2026-12-26"


def test_nrw_count_guard_and_per_employer_ids(boards, monkeypatch):
    c = boards["Karriere.NRW"]
    row = dict(uuid="12341234-abcd-1234-1234-123456789012", title="Werkstudent Informatik", location="Bonn",
               authority="Example", published="2026-12-18")
    data = dict(count=1, pages=1, items=[row])
    monkeypatch.setattr(sources, "get_json", lambda u: data)
    j, = sources.fetch_jobs(c)
    assert j.employer == "Example" and j.posted == "2026-12-18" and j.url.endswith(row["uuid"])
    assert c.filters.matches(j)
    data.update(count=2, pages=2)
    with pytest.raises(http.FetchError, match="repeated"):
        sources.fetch_jobs(c)
    data.update(pages=1)
    with pytest.raises(http.FetchError, match="1 of 2"):
        sources.fetch_jobs(c)


def test_worldwide_sitemap_waits_for_place_before_alerting(cfg, boards, tmp_path, monkeypatch):
    board = replace(boards["ServiceNow"], filters=config.Filters(include=["intern"], locations=["Berlin"]))
    cfg = replace(cfg, companies=[board], market_log=None)
    store = Store(tmp_path / "test.db")
    jobs = [Job("1", "Software Intern", "https://example.org/1")]
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: jobs)
    monkeypatch.setattr(watcher, "page_posting", lambda u: {})
    assert watcher.check_once(cfg, store, []).baselined == {"ServiceNow": 1}
    assert not store.open_jobs()
    jobs.append(Job("2", "Data Intern", "https://example.org/2"))
    waiting = watcher.check_once(cfg, store, [], force_all=True)
    assert not waiting.alerted and not waiting.lost
    monkeypatch.setattr(watcher, "page_posting", lambda u: {"location": "Berlin" if u.endswith("2") else "Tokyo"})
    resolved = watcher.check_once(cfg, store, [], force_all=True)
    assert [j.id for j in resolved.alerted["ServiceNow"]] == ["2"]
    assert not watcher.check_once(cfg, store, [], force_all=True).alerted
    store.close()


def test_dates_from_repaired_reader_fill_blanks_without_moving_known_day(tmp_path):
    store = Store(tmp_path / "dates.db")
    job = Job("10", "Engineer", "https://example.org")
    assert store.record("Company", [job])
    for day in ("2026-10-01", "2026-12-27"):
        assert not store.record("Company", [replace(job, posted=day)])
    assert store.recent()[0][2].posted == "2026-10-01"
    store.close()
