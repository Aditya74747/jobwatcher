"""Direct employer listings from the December 27 review of NOT-WATCHED.md."""

from pathlib import Path

import pytest

from jobwatcher import config, sources
from jobwatcher.http import FetchError


@pytest.fixture(scope="module")
def boards():
    cfg = config.load(Path(__file__).resolve().parents[1] / "config.toml")
    return {c.name: c for c in cfg.companies}


def test_dm_sitemap_skips_school_internships_and_keeps_stable_ids(boards, monkeypatch):
    board = boards["dm-drogerie markt"]
    page = """<urlset>
        <url><loc>https://www.dm-jobs.de/job/schuelerpraktikum-dm-markt-in-bonn/1/</loc></url>
        <url><loc>https://www.dm-jobs.de/job/praktikum-data-science/2/</loc></url>
        <url><loc>https://www.dm-jobs.de/job/praktikum-data-science-neu/2/</loc></url>
        <url><loc>https://www.dm-jobs.de/job/software-engineer/3/</loc></url>
        <url><loc>https://example.org/job/werkstudent-it/4/</loc></url>
    </urlset>"""
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    internship, regular = sources.fetch_jobs(board)
    assert (internship.id, internship.title, internship.location) == ("2", "praktikum data science", "Germany")
    assert internship.url.endswith("/praktikum-data-science/2/")
    assert (regular.id, regular.title) == ("3", "software engineer")
    assert board.filters.matches(internship)


def test_cancom_skips_the_index_and_separates_id_from_title(boards, monkeypatch):
    board = boards["CANCOM"]
    url = "https://karriere.cancom.de/jobs/werkstudent-it-de-j3559/"
    page = f"<urlset><loc>https://karriere.cancom.de/jobs/</loc><loc>{url}</loc></urlset>"
    monkeypatch.setattr(sources, "get_text", lambda address: page)
    job, = sources.fetch_jobs(board)
    assert (job.id, job.title, job.url) == ("3559", "werkstudent it", url)
    assert board.options["page_details"] is True


def test_fortiss_thesis_label_is_outside_the_link(boards, monkeypatch):
    board = boards["fortiss München"]
    page = """
        <p>Masterarbeit</p><h5><a href="/karriere/masterarbeit-ml"><span>Machine Learning</span></a></h5>
        <h5><a href="/karriere/masterarbeit-ai">Masterarbeit in AI</a></h5>
        <a href="/karriere/stellenangebote">Alle Stellen</a>"""
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    first, second = sources.fetch_jobs(board)
    assert first.title == "Masterarbeit – Machine Learning"
    assert first.location == "München, Germany"
    assert board.filters.matches(first)
    assert second.title == "Masterarbeit in AI"
    assert second.id == second.url


@pytest.mark.parametrize("name", ["CANCOM", "dm-drogerie markt", "fortiss München"])
def test_missing_list_is_an_error(boards, monkeypatch, name):
    monkeypatch.setattr(sources, "get_text", lambda url: "<html>Maintenance</html>")
    with pytest.raises(FetchError, match="No job links"):
        sources.fetch_jobs(boards[name])


def test_united_internet_checks_all_cards_but_skips_ionos(boards, monkeypatch):
    def card(key, company, title, place):
        return f"""
        <a href="/jobs-karriere/stellenangebot/{key}-job/">
            <div class="joboffer-title hide-for-large">{title}</div>
            <div class="joboffer-title show-for-large">{title}</div>
            <div><i class="far fa-building"></i>{company}</div>
            <div><i class="far fa-map-marker-alt"></i>{place}</div>
        </a>"""

    board = boards["United Internet"]
    page = "Es wurden 3 Ergebnisse gefunden."
    page += card("sf-6030", "1&amp;1 AG", "Werkstudent Master Data Management", "Frankfurt, Montabaur")
    page += card("5084354101", "GMX", "Software Engineer", "Berlin")
    page += card("50234", "IONOS SE", "Developer", "Berlin")
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    student, regular = sources.fetch_jobs(board)
    assert (student.id, student.employer, student.location) == ("sf-6030", "1&1 AG", "Frankfurt, Montabaur")
    assert student.title == "Werkstudent Master Data Management"
    assert board.filters.matches(student)
    assert regular.id == "5084354101"
    assert regular.url.endswith("/5084354101-job/")
    for broken in (page.replace("3 Ergebnisse", "4 Ergebnisse"), page.replace("fa-building", "other"), ""):
        monkeypatch.setattr(sources, "get_text", lambda url, broken=broken: broken)
        with pytest.raises(FetchError):
            sources.fetch_jobs(board)


def test_aiven_uses_card_location_and_id(boards, monkeypatch):
    page = """
    <a href="https://careers.aiven.io/openings/123?gh_jid=123">
      <p class="text-primary font-heading-sm!">Backend Engineer</p>
      <p class="font-body-md! text-secondary">Germany</p>
    </a>"""
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    job, = sources.fetch_jobs(boards["Aiven"])
    assert (job.id, job.title, job.location) == ("123", "Backend Engineer", "Germany")


def test_tuv_keeps_both_id_types_and_ignores_alternate_languages(boards, monkeypatch):
    page = """<urlset>
    <url><loc>https://jobs.tuv.com/de/job/Werkstudentin-Data-Berlin/123</loc>
        <xhtml:link href="https://jobs.tuv.com/en/job/Working-Student-Data-Berlin/123"/></url>
    <url><loc>https://jobs.tuv.com/de/job/Engineer-Koeln/c123</loc></url>
    </urlset>"""
    front = """Mehr laden (2 von 3)
    <a href="/en/job/New-Intern/456"><span class="lg:hidden">Bonn | </span>
      <p class="text-primary">Software Intern</p></a>
    <a href="/en/job/Working-Student-Data-Berlin/123"><span class="lg:hidden">Berlin | </span>
      <p class="text-primary">Working Student Data</p></a>"""
    board = boards["TÜV Rheinland"]
    monkeypatch.setattr(sources, "get_text", lambda url: page if url.endswith(".xml") else front)
    jobs = sources.fetch_jobs(board)
    assert not jobs.gaps
    assert [(j.id, j.title, j.location) for j in jobs] == [
        ("456", "Software Intern", "Bonn"), ("123", "Working Student Data", "Berlin"), ("c123", "Engineer Koeln", "")]
    front = front.replace("2 von 3", "2 von 4")
    assert sources.fetch_jobs(board).gaps
    front = ""
    with pytest.raises(FetchError):
        sources.fetch_jobs(board)


def test_dfki_research_intern_is_a_student_candidate(boards, monkeypatch):
    page = """<urlset>
    <loc>https://av.dfki.de/jobs/forschungspraktikanten-in-3d-computer-vision-und-ki/</loc>
    <loc>https://av.dfki.de/jobs/student-assistant-scientific-dissemination-social-media/</loc>
    </urlset>"""
    board = boards["DFKI Augmented Vision"]
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    job, = sources.fetch_jobs(board)
    assert board.filters.matches(job)
    assert job.location == "Kaiserslautern, Germany"


def test_bending_spoons_excludes_events_and_registration_forms(boards, monkeypatch):
    board = boards["Bending Spoons"]
    page = """<script id="__NEXT_DATA__" type="application/json">
    {"props":{"pageProps":{"list":[
        {"id":"abc123","jobTitle":"Software engineer, summer intern","status":"active","isEvent":false,
         "officeLocations":[{"title":"Milan (Italy)"},{"title":"Madrid (Spain)"}]},
        {"id":"2","jobTitle":"Registration of interest - Software engineer","status":"active","isEvent":false},
        {"id":"3","jobTitle":"Workshop","status":"active","isEvent":true},
        {"id":"4","jobTitle":"Software engineer","status":"closed","isEvent":false}
    ]}}}</script>"""
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    job, = sources.fetch_jobs(board)
    assert job.location == "Milan (Italy); Madrid (Spain)"
    assert job.url == "https://opportunities.bendingspoons.com/positions/abc123"
    assert job.posted == ""
    for broken in ("", page.replace('"list"', '"menu"'), page.replace('"id":"abc123"', '"id":""')):
        monkeypatch.setattr(sources, "get_text", lambda url, broken=broken: broken)
        with pytest.raises(FetchError):
            sources.fetch_jobs(board)
