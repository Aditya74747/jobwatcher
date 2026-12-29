"""Fixes of 2026-12-24: places and remote marks of several readers, and answers that changed their format."""
from __future__ import annotations

import io
import urllib.error

import pytest

from jobwatcher import http, sources
from jobwatcher.config import Company, Filters
from jobwatcher.http import FetchError
from jobwatcher.models import Job
from jobwatcher.store import Store, same_job_key
from jobwatcher.watcher import company_groups


def company(kind: str, **options) -> Company:
    return Company(name="Acme", type=kind, options=options, filters=Filters())


DB_CARD = """<a href="/de-de/Suche/Werkstudent-in-IT-14120106?jobId=647825&amp;x=1" class="m-search-hit" data-job-id="647825">
 <span class="m-search-hit__title-text">Werkstudent:in IT /
   Anwendungsentwicklung</span><li><i aria-label="Arbeitsort"></i> Berlin, Deutschland </li></a>"""


def test_deutsche_bahn(monkeypatch):
    pages = {"Werkstudent": f'<div data-count="1">{DB_CARD}</div>', "Thesis": '<div data-count="0"></div>'}
    monkeypatch.setattr(sources, "get_text", lambda url, headers=None, **kw: next(p for t, p in pages.items() if f"query={t}" in url))
    jobs = sources.deutschebahn(company("deutschebahn", search=["Werkstudent", "Thesis"]))
    assert [(j.id, j.title, j.location) for j in jobs] == [
        ("647825", "Werkstudent:in IT / Anwendungsentwicklung", "Berlin, Deutschland")]
    assert jobs[0].url == "https://db.jobs/de-de/Suche/Werkstudent-in-IT-14120106?jobId=647825&x=1"
    # A page that says it has jobs but shows none is broken, also after a word that worked.
    pages["Thesis"] = '<div data-count="12"></div>'
    with pytest.raises(FetchError, match="Thesis"):
        sources.deutschebahn(company("deutschebahn", search=["Werkstudent", "Thesis"]))


def test_ashby_workplace_decides_and_all_places_count(monkeypatch):
    def job(i, **kw):
        return {"id": i, "title": "T", "jobUrl": "u", "location": "Paris", **kw}
    monkeypatch.setattr(sources, "get_json", lambda url: {"jobs": [
        job("1", isRemote=True, workplaceType="Hybrid"), job("2", isRemote=True, workplaceType="Remote"),
        job("3", isRemote=True), job("4", secondaryLocations=[{"location": "Berlin"}, {"location": "Paris"}])]})
    assert [j.location for j in sources.ashby(company("ashby", board="x"))] == \
        ["Paris", "Paris, Remote", "Paris, Remote", "Paris; Berlin"]


def test_lever_all_places_and_remote(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url: [
        {"id": "1", "text": "T", "hostedUrl": "u", "categories": {"location": "Wien", "allLocations": ["Wien", "Berlin"]}},
        {"id": "2", "text": "T", "hostedUrl": "u", "categories": {"location": "Madrid"}, "workplaceType": "remote"}])
    assert [j.location for j in sources.lever(company("lever", site="x", company="x", board="x"))] == \
        ["Wien; Berlin", "Madrid, Remote"]


def test_teamtailor_fully_remote():
    feed = """<rss xmlns:tt="https://teamtailor.com/locations"><channel><item><title>T</title><link>https://a/1</link><guid>1</guid><remoteStatus>%s</remoteStatus>
    <tt:locations><tt:location><tt:city>Madrid</tt:city><tt:country>Spain</tt:country></tt:location></tt:locations></item></channel></rss>"""
    assert sources.rss_jobs((feed % "fully").encode())[0].location == "Madrid, Spain, Remote"
    assert sources.rss_jobs((feed % "hybrid").encode())[0].location == "Madrid, Spain"


@pytest.mark.parametrize("kind,options", [("greenhouse", {"board": "x"}), ("ashby", {"board": "x"}),
                                          ("smartrecruiters", {"company": "x"})])
def test_an_answer_without_its_list_is_an_error_not_an_empty_board(monkeypatch, kind, options):
    monkeypatch.setattr(sources, "get_json", lambda url: {"message": "moved"})
    with pytest.raises(FetchError, match="answered without its list"):
        sources.READERS[kind](company(kind, **options))


@pytest.mark.parametrize("title,place,kept", [
    ("Intern Data", "Madrid, Remote", True), ("Remote Intern Data", "Madrid", True),
    ("Intern Data", "Hybrid Remote - Madrid", False), ("Intern Data (no remote)", "Paris", False),
    ("Praktikum (kein Homeoffice)", "Wien", False), ("Thesis Remote Sensing", "Madrid", False),
    ("Intern Data", "Wien; Berlin", True), ("Intern Data (hybrid)", "Berlin", True)])
def test_what_counts_as_remote_abroad(title, place, kept):
    f = Filters(home=["berlin"], abroad=["madrid", "paris", "wien"], remote=["remote", "homeoffice"])
    assert f.abroad_ok(Job("1", title, "u", place)) is kept


def test_same_title_with_other_endings_and_places_in_another_order(tmp_path):
    assert same_job_key("Werkstudent:in Data (gn)") == same_job_key("Werkstudent*in Data (m/w/div)") == \
        same_job_key("Working Student Data")
    store = Store(tmp_path / "x.db")
    store.record("Acme", [Job("1", "Intern Data", "u", "Berlin; Munich")])
    assert store.earlier_copies("Acme", Job("2", "Intern Data", "u", "Munich; Berlin"), {"2"})
    assert not store.earlier_copies("Acme", Job("2", "Intern Data", "u", "Hamburg"), {"2"})


def test_retire_false_keeps_every_company(tmp_path):
    store = Store(tmp_path / "x.db")
    c = company("greenhouse", board="x")
    store.mark_baselined("Acme", c.fingerprint())
    with store.db:
        store.db.execute("UPDATE companies SET baselined_at = '2026-01-01T00:00:00+00:00'")
    assert company_groups([c], store) == {"Acme": "retired"}
    assert company_groups([c], store, retire=False) == {"Acme": "quiet"}


def test_a_long_pause_asked_by_a_busy_server_is_not_slept_through(monkeypatch):
    def busy(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 503, "Busy", {"Retry-After": "3600"}, io.BytesIO(b""))
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "_open", busy)
    monkeypatch.setattr(http.time, "sleep", lambda s: pytest.fail("slept"))
    with pytest.raises(FetchError, match="wait 60 min"):
        http.get_json("https://busy.example/api")


def test_personio_board_with_its_feed_switched_off(monkeypatch):
    def no_feed(url, **kw):
        raise FetchError(f"HTTP 404 from {url}")
    card = ('<li><a class="job-box" href="/job/{}"><h3 class="x jb-title">{}</h3><span class="page_jobMetaText__5y">Berlin, '
            'München</span><span class="page_jobMetaText__5y">Teilzeit</span></a></li>')
    pages = {"https://acme.jobs.personio.de/": card.format(11, "Werkstudent:in App &amp; Data") + card.format(12, "Koch")}
    monkeypatch.setattr(sources, "request", no_feed)
    monkeypatch.setattr(sources, "get_text", lambda url, headers=None, **kw: pages[url])
    expected = [Job("11", "Werkstudent:in App & Data", "https://acme.jobs.personio.de/job/11", "Berlin, München"),
                Job("12", "Koch", "https://acme.jobs.personio.de/job/12", "Berlin, München")]
    assert sources.personio(company("personio", account="acme")) == expected
    monkeypatch.setattr(sources, "request", lambda url, **kw: pytest.fail("feed asked"))
    assert sources.personio(company("personio", account="acme", feed="page")) == expected
    pages["https://acme.jobs.personio.de/"] = '<a href="/job/11">new design</a>'
    with pytest.raises(FetchError, match="No job cards"):
        sources.personio(company("personio", account="acme", feed="page"))


def test_agency_reads_whole_categories_too(monkeypatch):
    asked = []
    monkeypatch.setattr(sources, "agency_page", lambda params: asked.append(params) or ([], 0))
    sources.arbeitsagentur(company("arbeitsagentur", search=["Werkstudent"], offer_types=[34]))
    assert [(p.get("was"), p.get("angebotsart")) for p in asked] == [("Werkstudent", None), (None, 34)]


def test_invisible_characters_and_programming_languages_in_titles():
    from jobwatcher.config import fold
    from jobwatcher.store import same_job_key
    assert fold("Werk\u00adstudent:in") == "werkstudent:in"
    assert fold("Working\u2011Student \u200bIT\u2060") == "working-student it"
    keys = {same_job_key(f"Werkstudent {x} (m/w/d)") for x in ("C", "C++", "C#")}
    assert len(keys) == 3
    assert same_job_key("C++ Developer") == same_job_key("C++\u200b Developer (m/f/d)")


def test_real_config_knows_newer_names_for_software_work(monkeypatch):
    from pathlib import Path

    from jobwatcher import config
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "x")
    filters = config.load(Path(__file__).parents[1] / "config.toml").filters
    for title, wanted in (("Forward Deployed Intern (m/f/d)", True), ("Working Student Solution Engineering", True),
                          ("Werkstudent Systemintegration", True), ("Praktikant Site Reliability", True),
                          ("Werkstudent Vertrieb", False), ("Forward Deployed Engineer", False)):
        assert filters.matches(Job("1", title, "", "Berlin")) is wanted, title


def test_html_list_in_pages(monkeypatch):
    asked = []
    def page(url, headers=None):
        asked.append(url)
        start = int(url.split("offset=")[1]) if "offset=" in url else 0
        return "".join(f'<a href="/job/{i}">Werkstudent {i}</a>' for i in range(start, min(start + 6, 14)))
    monkeypatch.setattr(sources, "get_text", page)
    c = company("html", url="https://x.example/list/{search}", search=["Werkstudent"], link_pattern=r"/job/\d+", page_param="offset")
    assert len(sources.html(c)) == 14
    assert asked == ["https://x.example/list/Werkstudent", "https://x.example/list/Werkstudent?offset=6",
                     "https://x.example/list/Werkstudent?offset=12"]
    asked.clear()   # a site that ignores the offset sends the first page again: stop
    monkeypatch.setattr(sources, "get_text", lambda url, headers=None: asked.append(url) or page("https://x.example/list"))
    assert len(sources.html(c)) == 6


def test_wp_job_manager_feed_names_employer_and_place():
    xml = b"""<rss xmlns:job_listing="https://wpjobmanager.com"><channel><item><title>Werkstudent KI</title><link>https://x.example/1</link>
      <job_listing:location><![CDATA[Stuttgart]]></job_listing:location><job_listing:company><![CDATA[Institut A]]></job_listing:company>
      </item></channel></rss>"""
    job = sources.rss_jobs(xml)[0]
    assert (job.location, job.employer) == ("Stuttgart", "Institut A")


def test_every_place_reaches_the_filter_and_the_alert_shortens_them(monkeypatch):
    from jobwatcher import alert_text
    names = ["Budapest", "Timisoara", "Vienna", "Munich"]
    row = {"id": 7, "position": "Werkstudent", "jobPublicationURL": None, "applicationFormURL": "https://a.example/de/jobs/7/apply",
           "jobOpening": {"locations": [{"name": n} for n in names]}}
    monkeypatch.setattr(sources, "get_json", lambda url: [row])
    job = sources.dvinci(company("dvinci", url="https://a.example"))[0]
    assert job.location == "Budapest; Timisoara; Vienna; Munich" and job.url == "https://a.example/de/jobs/7"
    assert alert_text.short_places("A; B; C; D; E; F; G") == "A; B; C; D; E (+2 more)"
    assert alert_text.short_places("Berlin, Germany") == "Berlin, Germany"


def test_deel_remote_jobs_say_so(monkeypatch):
    item = {"id": "x1", "title": "Intern", "job": {"workArrangementEnum": "REMOTE", "jobLocations": [
        {"location": {"name": "Madrid", "country": {"name": "Spain"}}}]}}
    monkeypatch.setattr(sources, "get_text", lambda url, headers=None: "")
    monkeypatch.setattr(sources, "embedded_jobs", lambda *a, **k: [item])
    assert sources.deel(company("deel", url="https://jobs.deel.com/a"))[0].location == "Madrid, Spain; Remote"
