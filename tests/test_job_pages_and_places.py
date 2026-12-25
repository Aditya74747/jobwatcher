"""Every reader gives all places of a job, and a job's page counts only if it is really that job's (2026-12-25)."""

import json

import pytest

from jobwatcher import http, sources
from jobwatcher.config import Company, Filters
from jobwatcher.sources import fetch_jobs, leads_elsewhere, page_description, page_location, page_posting


def company(kind, filters=None, **options):
    return Company("Acme", kind, options, filters or Filters())


def test_phenom_reads_all_places(monkeypatch):
    # Cisco, 2026-12-25: `location` is only the first of them.
    rows = [{"jobId": "1", "title": "Intern", "location": "Milan, Italy", "multi_location": ["Milan, Italy", "Berlin, Germany", "Milan, Italy"]},
            {"jobId": "2", "title": "Intern", "location": "Bonn, Germany"}, {"jobId": "3", "title": "Intern", "city": "Jena", "multi_location": []}]
    monkeypatch.setattr(sources, "get_text", lambda url: '"eagerLoadRefineSearch":' + json.dumps({"totalHits": 3, "data": {"jobs": rows}}))
    assert [j.location for j in fetch_jobs(company("phenom", url="https://a"))] == ["Milan, Italy; Berlin, Germany", "Bonn, Germany", "Jena"]


def test_workable_reads_all_places(monkeypatch):
    rome, berlin = {"city": "Rome", "country": "Italy"}, {"city": "Berlin", "country": "Germany"}
    monkeypatch.setattr(sources, "post_json", lambda url, payload: {"results": [
        {"shortcode": "A", "title": "x", "location": rome, "locations": [rome, berlin]}, {"shortcode": "B", "title": "x", "location": rome, "remote": True}]})
    assert [j.location for j in fetch_jobs(company("workable", account="a"))] == ["Rome, Italy; Berlin, Germany", "Rome, Italy, Remote"]


def test_xml_export_and_successfactors_page_with_several_places(monkeypatch):
    xml = "<jobs><job><title>T</title><url>https://a/1</url><location>Paris</location><location>Berlin</location></job></jobs>"
    monkeypatch.setattr(sources, "request", lambda url: xml.encode())
    assert fetch_jobs(company("xmljobs", url="https://a"))[0].location == "Paris; Berlin"
    place = '<span itemprop="jobLocation"><meta itemprop="addressLocality" content="{}"><meta itemprop="addressCountry" content="{}"></span>'
    page = '<meta property="og:title" content="Intern">' + place.format("Koblenz", "DE") + place.format("Wien", "AT")
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: page)
    assert page_posting("https://a/job/Koblenz-Intern/123456/")["location"] == "Koblenz, Germany; Wien, Austria"


def test_a_forum_post_that_names_a_german_town_second():
    filters = Filters(locations=["paris", "berlin", "germany"], outside=["usa"], home=["berlin", "germany"], abroad=["paris"])
    c = company("hn_hiring", filters, place_in_text=True)
    J = lambda title, more="": sources.Job("1", title, "u", category=more)   # noqa: E731
    found = sources._placed(c, [J("Acme | Intern | Paris or Berlin"), J("Acme | Intern | Paris", "our customers in Germany"), J("Acme | USA, Berlin")])
    assert [(j.location, filters.abroad_ok(j)) for j in found] == [("Paris; Berlin", True), ("Paris", False)]


JOB = "https://a.example/jobs/werkstudent-data-4711"


@pytest.mark.parametrize("url, final, elsewhere", [
    (JOB, JOB, False), (JOB, "https://www.a.example/de/jobs/werkstudent-data-4711/", False),
    (JOB, "https://boards.example/apply?job=4711", False), (JOB, "https://a.example/jobs", True), (JOB, "https://a.example/", True),
    (JOB, "https://a.example/login?next=/jobs/werkstudent-data-4711", True), (JOB, "https://a.example/jobs/koch-4712", True),
    ("https://jobs.dlr.de/job/Oldenburg-Masterarbeit/1401328833/", "https://jobs.dlr.de/errorpage/?errortype=Exception", True),   # seen live
    ("https://a.example/jobs/data-intern", "https://a.example/en/jobs/data-intern", False), ("https://a.example/jobs/data-intern", "https://a.example/en/jobs", True),
    ("https://a.example/jobs/4012345?gh_src=ab12cd34ef56", "https://b.example/careers/?gh_jid=4012345", False),
    ("https://a.example/view?id=99887", "https://a.example/view", True)])
def test_where_a_job_address_leads(url, final, elsewhere):
    assert leads_elsewhere(url, final) is elsewhere


def posting(title, city, **more):
    data = {"@type": "JobPosting", "title": title, "description": f"{title} in {city}", "jobLocation": {"address": {"addressLocality": city}}, **more}
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


@pytest.fixture()
def page(monkeypatch):
    def show(text, final=JOB):
        monkeypatch.setattr(sources, "get_text", lambda url, **kw: text)
        monkeypatch.setattr(sources, "final_url", lambda url: final)
        return page_location(JOB), page_description(JOB), page_posting(JOB).get("title", "")
    return show


def test_a_page_that_is_not_this_job_gives_nothing(page):
    label = "<p>Standort: Delhi</p><meta name='description' content='x'>" + '<meta name="description" content="Data jobs">'
    assert page(label) == ("Delhi", "Data jobs", "")                                      # the job's own page
    assert page(label, "https://a.example/jobs") == ("", "", "")                          # a list
    assert page(posting("Koch", "Delhi"), "https://a.example/jobs/koch-4712") == ("", "", "")     # another job
    # The platform behind a careers page shows the same job under its own number.
    assert page(posting("Data", "Bonn"), "https://x.platform.example/o/98765") == ("Bonn", "Data in Bonn", "Data")


def test_a_page_about_several_jobs(page):
    others = posting("Koch", "Delhi", url="https://a.example/jobs/koch-4712")
    assert page(others + posting("Fahrer", "Rom")) == ("", "", "")
    assert page(others + posting("Data", "Bonn", url=JOB)) == ("Bonn", "Data in Bonn", "Data")     # similar jobs next to it
    assert page(posting("Data", "Bonn") + posting("Data", "Jena")) == ("Bonn; Jena", "Data in Bonn", "Data")   # one per place


def test_a_closed_job_page_names_no_place(page):
    assert page("<p>This position has been filled.</p><p>Location: Delhi</p>")[0] == ""
    assert page("<p>Die Stelle ist leider nicht mehr verfügbar.</p><p>Standort: Rom</p>")[0] == ""
    assert page("<p>We closed our seed round. The role is open.</p><p>Location: Bonn</p>")[0] == "Bonn"


def test_final_address_is_only_known_for_the_last_request(monkeypatch):
    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return b"<html></html>"

        def geturl(self):
            return "https://a.example/list"
    monkeypatch.setattr(http.urllib.request, "urlopen", lambda *a, **kw: Answer())
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    http.get_text("https://a.example/1")
    assert http.final_url("https://a.example/1") == "https://a.example/list" and http.final_url("https://a.example/2") == "https://a.example/2"
