"""SuccessFactors career sites, read from their sitemap (one request, every open job)."""
from __future__ import annotations

import pytest

from jobwatcher import detect, sources, watcher
from jobwatcher.config import Company, Config, Filters
from jobwatcher.http import FetchError
from jobwatcher.models import Job
from jobwatcher.store import Store
from jobwatcher.watcher import check_once

SITEMAP = """<?xml version="1.0"?><urlset>
<url><loc>https://jobs.x.de/job/Espelkamp-Werkstudent-Daten-&amp;amp;-KI-%28mwd%29-NW-32339/11/</loc><lastmod>2026-12-19</lastmod></url>
<url><loc>https://jobs.x.de/job/Elgin-Data-Intern-IL-60123/12/</loc></url>
<url><loc>https://jobs.x.de/HPI/job/Potsdam-Werkstudent-Industrie-4_0/13/</loc></url>
<url><loc>https://jobs.x.de/job/DefaultSFJobLocation-Werkstudent-%28mwd%29/14/</loc></url>
<url><loc>https://jobs.x.de/go/Studenten/99/</loc></url></urlset>"""


def company(**options) -> Company:
    return Company("X", "successfactors", {"url": "https://jobs.x.de", **options}, Filters())


def test_sitemap(monkeypatch):
    asked = []
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: asked.append(url) or SITEMAP)
    assert [(j.id, j.title, j.location) for j in sources.fetch_jobs(company())] == [
        ("11", "Espelkamp Werkstudent Daten & KI (mwd)", "Germany"), ("12", "Elgin Data Intern", "USA"),
        ("13", "Potsdam Werkstudent Industrie 4.0", ""), ("14", "Werkstudent (mwd)", "")]
    assert asked == ["https://jobs.x.de/sitemap.xml"]
    assert [j.id for j in sources.fetch_jobs(company(path="/HPI/"))] == ["13"]    # one brand of a shared site


FEED = """<?xml version="1.0" encoding="UTF-8" ?><rss version="2.0" xmlns:g="http://base.google.com/ns/1.0"><channel><title>Jobs at X</title>
<item><title>Trainee (HR &amp; Admin) (Pune, MH, IN, 411001)</title><description><![CDATA[a <title>no</title> <item> text]]></description>
<link>https://jobs.x.de/job/Pune-Trainee-MH-411001/21/</link><g:id>21</g:id><g:location>Pune, MH, IN, 411001</g:location></item>
<item><title>Signaling Manager (Toronto, ON, CA)</title><description>b</description><link>https://jobs.x.de/HPI/job/Toronto/22/</link><g:id>22</g:id><g:location>Toronto, ON, CA</g:location></item>
<item><title>Commercial Manager</title><description>c</description><link>https://jobs.x.de/job/M/23/</link><g:id>23</g:id></item></channel></rss>"""


def test_a_job_feed_at_the_sitemaps_address(monkeypatch):
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: FEED)
    assert [(j.id, j.title, j.location) for j in sources.fetch_jobs(company())] == [
        ("21", "Trainee (HR & Admin)", "Pune, India"), ("22", "Signaling Manager", "Toronto, CA"), ("23", "Commercial Manager", "")]
    assert [j.id for j in sources.fetch_jobs(company(path="/HPI/"))] == ["22"]


def test_a_site_without_a_sitemap_is_an_error(monkeypatch):
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: "<html>moved</html>")
    with pytest.raises(FetchError, match="No sitemap"):
        sources.fetch_jobs(company())


OG = '<meta property="og:title" content="Werkstudent Daten &amp; KI (m/w/d)" />'


@pytest.mark.parametrize("url,page,place,posted", [
    ("https://a/job/Koblenz-Werkstudent-Daten-RP/1/",
     '<meta itemprop="addressLocality" content="Koblenz"><meta itemprop="addressRegion" content="RP">'
     '<meta itemprop="addressCountry" content="DE"><meta itemprop="datePosted" content="Tue Dec 15 02:00:00 UTC 2026">',
     "Koblenz, RP, Germany", "2026-12-15"),
    ("https://a/job/x/1/", '<meta itemprop="streetAddress" content="Hamburg oder Dortmund, DE, 44139">',
     "Hamburg oder Dortmund, Germany", ""),
    ("https://a/job/x/1/", '<meta itemprop="streetAddress" content="ES">', "Spain", ""),
    # No data on the page: the link's words before the title are the place.
    ("https://a/job/Bad-Kreuznach-Werkstudent-Daten-%26-KI-%28mwd%29-NW-32339/1/", "", "Bad Kreuznach, Germany", ""),
    ("https://a/job/Werkstudent-Daten-%26-KI-%28mwd%29/1/", "", "", ""),
])
def test_job_page(monkeypatch, url, page, place, posted):
    monkeypatch.setattr(sources, "get_text", lambda u, **kw: OG + page)
    assert sources.page_posting(url) == {"title": "Werkstudent Daten & KI (m/w/d)", "location": place, "posted": posted}


def test_detected():
    page = '<script src="https://rmkcdn.successfactors.com/a.js"></script>'
    assert detect._detect_platform_page("https://jobs.x.de/search/", page).options() == {"url": "https://jobs.x.de"}


def test_new_jobs_are_judged_and_remembered_by_their_own_page(tmp_path, monkeypatch):
    filters = Filters(include=["werkstudent*"], field=["daten"], only_field=True, home=["germany"], abroad=["spain"],
                      remote=["remote"])
    c = Company("X", "successfactors", {"url": "https://jobs.x.de"}, filters)
    cfg = Config(path=tmp_path / "c.toml", interval_minutes=15, database=tmp_path / "x.db",
                 notify_existing_on_first_run=False, request_gap_seconds=2, max_parallel=4, skip_off_hours=True,
                 retire=False, check_every={}, search_terms=[], filters=filters, notify={}, companies=[c])
    listed, opened = [], []
    pages = {"u1": {"title": "Werkstudent Daten (m/w/d)", "location": "Ulm, Germany", "posted": ""},
             "u2": {"title": "Werkstudent Daten", "location": "Madrid, Spain", "posted": ""},
             "u4": {"title": "Werkstudent Daten (w/m/d)", "location": "Ulm, Germany", "posted": ""}}
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: list(listed))
    monkeypatch.setattr(watcher, "page_posting", lambda url: opened.append(url) or pages[url])
    store = Store(cfg.database)
    check_once(cfg, store, [])
    listed += [Job("1000001", "Ulm Werkstudent Daten (mwd)", "u1"), Job("1000002", "Madrid Werkstudent Daten", "u2"),
               Job("1000003", "Ulm Koch", "u3")]
    result = check_once(cfg, store, [], force_all=True)
    assert [(j.title, j.location) for j in result.alerted["X"]] == [("Werkstudent Daten (m/w/d)", "Ulm, Germany")]
    assert opened == ["u1", "u2"]                       # the cook's page is never opened
    # Posted again under a new id: recognised, because the exact title was saved.
    listed.append(Job("1000004", "Ulm Werkstudent Daten (wmd)", "u4"))
    result = check_once(cfg, store, [], force_all=True)
    assert not result.alerted and result.duplicates["X"][0][0].id == "1000004"


def test_successfactors_sites_share_one_lane_and_stop_after_three_timeouts(monkeypatch):
    import urllib.error

    from jobwatcher import config, http
    monkeypatch.setattr(http, "SHARED_LANES", dict(http.SHARED_LANES))
    monkeypatch.setattr(http, "_last_request", {})
    names = ("a", "b", "c", "d")
    config.share_successfactors_lane(
        [Company(n, "successfactors", {"url": f"https://jobs.{n}.example"}, Filters()) for n in names]
        + [Company("feed", "rss", {"url": "https://jobs.f.example/services/rss/job/?keywords=x"}, Filters()),
           Company("other", "rss", {"url": "https://other.example/feed"}, Filters())])
    assert {http.lane_of(f"jobs.{n}.example") for n in (*names, "f")} == {("successfactors", 4.0)}
    assert http.lane_of("other.example")[0] == "other.example"
    asked = []
    def no_answer(req, **kw):
        asked.append(req.full_url)
        raise urllib.error.URLError(TimeoutError("timed out"))
    monkeypatch.setattr(http, "_open", no_answer)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    http.reset_stats()
    try:
        for n in names:
            with pytest.raises(FetchError):
                http.request(f"https://jobs.{n}.example/sitemap.xml")
        assert len(asked) == 3   # the fourth site isn't contacted
    finally:
        http.reset_stats()


def test_a_place_that_stands_only_in_the_title_counts(monkeypatch):
    from jobwatcher import report
    from jobwatcher.config import Company, Filters
    from jobwatcher.models import Job
    filters = Filters(locations=["garching", "germany"], outside=["penang", "malaysia"])
    company = Company(name="X", type="successfactors", options={"url": "https://x.example"}, filters=filters)
    jobs = [Job("1", "Penang Engineer", "u", "Malaysia"), Job("2", "Garching Werkstudent in", "u")]
    monkeypatch.setattr(report, "fetch_jobs", lambda c: jobs)
    assert report.verify_company(company, filters, open_link=False).in_germany == 1
    jobs.pop()
    assert not report.verify_company(company, filters, open_link=False).ok


def test_a_softgarden_board_without_a_start_page_is_not_refused(monkeypatch):
    from jobwatcher import report
    from jobwatcher.config import Company, Filters
    from jobwatcher.models import Job
    filters = Filters(locations=["germany"])
    dead = "https://x.career.softgarden.de"
    company = Company(name="X", type="softgarden", options={"url": dead}, filters=filters)
    monkeypatch.setattr(report, "fetch_jobs", lambda c: [Job("1", "Werkstudent IT", "https://x.softgarden.io/job/1", "Germany")])
    monkeypatch.setattr(report, "check_link", lambda url: (url != dead, "opens" if url != dead else "HTTP 404"))
    assert report.verify_company(company, filters).ok
    monkeypatch.setattr(report, "check_link", lambda url: (False, "HTTP 404"))
    assert "job links do not open" in report.verify_company(company, filters).problem
