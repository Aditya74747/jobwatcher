"""BWI, Aldi Nord, ETH Zurich and Google's job file (2026-12-25), read with the entries of the real config.toml."""

import json
from pathlib import Path

import pytest

from jobwatcher import alert_text, sources
from jobwatcher.config import Company, Filters, load
from jobwatcher.http import FetchError
from jobwatcher.models import Job
from jobwatcher.watcher import _rough_titles


@pytest.fixture(scope="module")
def watched() -> dict[str, Company]:
    with pytest.MonkeyPatch.context() as m:
        m.setenv("JOBWATCHER_NTFY_TOPIC", "test")
        cfg = load(Path(__file__).parent.parent / "config.toml")
    return {c.name: c for c in cfg.companies}


def bwi_page(*links: str) -> str:
    rows = [{"@type": "ListItem", "position": i, "url": "https://www.bwi.de" + u} for i, u in enumerate(links, 1)]
    data = {"@context": "https://schema.org", "@type": "ItemList", "itemListElement": rows}
    return ('<script type="application/ld+json">{"@type": "Organization", "url": "https://www.bwi.de"}</script>'
            f'<script type="application/ld+json">{json.dumps(data)}</script>'
            '<a href="/karriere/stellenangebote/job/only-shown-m-w-d-11111">Only shown</a>')


def test_bwi_reads_the_whole_list_in_the_page_not_the_few_links_shown(watched, monkeypatch):
    c = watched["BWI"]
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: bwi_page(
        "/karriere/stellenangebote/job/werkstudent-data-science-m-w-d-60123",
        "/karriere/stellenangebote/job/it-architekt-2-level-61234", "/karriere/ueber-uns"))
    assert [(j.title, j.url.rsplit("-", 1)[1]) for j in sources.fetch_jobs(c)] == [
        ("werkstudent data science", "60123"), ("it architekt 2 level", "61234")]
    assert _rough_titles(c) and not _rough_titles(watched["ETH Zürich"])   # only BWI's titles come from links


def test_a_broken_or_empty_list_in_the_page_is_an_error(watched, monkeypatch):
    for page in ("<html>no list</html>", '<script type="application/ld+json">{broken</script>', bwi_page().split("<a")[0]):
        monkeypatch.setattr(sources, "get_text", lambda url, page=page, **kw: page)
        with pytest.raises(FetchError):
            sources.fetch_jobs(watched["BWI"])


def test_aldi_nord_builds_the_link_from_the_fields(watched, monkeypatch):
    sent = []
    row = {"postingId": 313762, "slugTitle": "werkstudent-im-data-management", "title": "Werkstudent (m/w/d) im Data Management",
           "location": {"city": "Herten"}, "onlineFrom": "2026-12-20T00:00:00Z", "id": "internal"}

    def answer(url, payload=None, **kw):
        sent.append(payload)
        return json.dumps({"results": [row], "total": 1}).encode()
    monkeypatch.setattr(sources, "request", answer)
    [job] = sources.fetch_jobs(watched["Aldi Nord"])
    assert (job.id, job.posted[:10]) == ("313762", "2026-12-20")
    assert job.url == "https://www.aldi-nord.de/karriere/detail/werkstudent-im-data-management-313762.html"
    assert len(sent) == 1 and sent[0]["page"] == 60


def test_eth_takes_only_the_title_of_the_card(watched, monkeypatch):
    card = ('<a href="/job/view/JOPG_ethz_{0}"><div class="job-ad__item__title">{1}</div>'
            '<div class="job-ad__item__details">80%-100%, Zurich, fixed-term</div></a>')
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: card.format("a1", "Data Engineer") + '<a href="/job/faq">Help</a>')
    [job] = sources.fetch_jobs(watched["ETH Zürich"])
    assert (job.title, job.location, job.url) == ("Data Engineer", "Switzerland", "https://jobs.ethz.ch/job/view/JOPG_ethz_a1")


GOOGLE = """<?xml version="1.0"?><jobs><updated>2026-12-25</updated>
<job><published>2026-10-07T11:09:48Z</published><jobid>86733</jobid><title>Student Researcher, 2027</title>
<url>https://careers.google.com/jobs/results/86733-student/</url><isRemote>No</isRemote>
<categories><category>SOFTWARE_ENGINEERING</category></categories><locations>
<location><city>Zürich</city><state/><country>Switzerland</country></location>
<location><city>Munich</city><state/><country>Germany</country></location></locations></job>
<job><jobid>9</jobid><title>Account Manager &amp;amp; Sales</title><isRemote>Yes</isRemote><categories/>
<locations><location><city>Austin</city><state>TX</state><country>USA</country></location></locations></job></jobs>"""


def test_googles_file(watched, monkeypatch):
    c = watched["Google"]
    monkeypatch.setattr(sources, "request", lambda url, **kw: GOOGLE.encode())
    student, sales = sources.fetch_jobs(c)
    assert (student.id, student.location, student.posted[:10]) == ("86733", "Zürich, Switzerland; Munich, Germany", "2026-10-07")
    assert student.url == "https://www.google.com/about/careers/applications/jobs/results/86733"
    assert (sales.title, sales.location) == ("Account Manager & Sales", "Remote - Austin, TX, USA")
    assert c.filters.matches(student) and not c.filters.matches(sales)   # judged by its category: the title names no field
    assert not c.filters.matches(Job("1", "Student Researcher, 2027", "u", "Munich, Germany", category="LEGAL"))


def test_a_file_without_jobs_is_an_error(watched, monkeypatch):
    monkeypatch.setattr(sources, "request", lambda url, **kw: b"<jobs><updated>2026-12-25</updated></jobs>")
    with pytest.raises(FetchError):
        sources.fetch_jobs(watched["Google"])


def test_helmholtz_file_keeps_its_ids(watched, monkeypatch):
    xml = ("<jobs><job><title>Masterarbeit KI</title><url>https://h.example/1</url><location>Jülich</location>"
           "<institute>FZJ</institute><position>Diplom &amp;amp; Master</position></job></jobs>")
    monkeypatch.setattr(sources, "request", lambda url, **kw: xml.encode())
    [helmholtz] = [c for c in watched.values() if c.type == "xmljobs" and c.name != "Google"]
    assert sources.fetch_jobs(helmholtz) == [Job("https://h.example/1", "Masterarbeit KI", "https://h.example/1", "Jülich")]
    [job] = sources.fetch_jobs(helmholtz)
    assert (job.employer, job.category) == ("FZJ", "Diplom & Master")


@pytest.mark.parametrize("title, place, line", [
    ("Werkstudent KI, Homeoffice möglich", "Berlin", "home office possible, ask how many days"),
    ("Werkstudent KI", "Remote - Germany", "remote/hybrid"),
    ("Werkstudent KI (100% Homeoffice)", "Berlin", "remote/hybrid"),
    ("Werkstudent KI (kein Homeoffice)", "Berlin", ""),
    ("Werkstudent KI", "Berlin", ""),
])
def test_the_alert_says_what_is_known_about_home_office(title, place, line):
    _, text = alert_text.describe("Muster AG", Job("1", title, "u", place))
    assert (f"🏠 {line}" in text) if line else ("🏠" not in text)


def servicenow_card(number: int, title: str, *places: str) -> str:
    where = "".join(f'<span class="job-location-item">{p}</span> ' for p in places)
    return (f'<div class="card"><h2><a href="/jobs/jbr{number}/x/">{title}</a></h2><button>Save {title}</button>'
            f'<ul><li><span class="job-locations">{where}</span></li></ul></div>')


def test_html_takes_the_places_beside_each_link(monkeypatch):
    pages = {"1": '<span class="job-location-item">Filter: Paris</span><a href="/teams/">Teams</a>'
                  + servicenow_card(1, "Intern AI", "Munich", "Berlin", "Munich") + servicenow_card(2, "Data Engineer"),
             "2": servicenow_card(3, "Consultant", "D&#xFC;sseldorf")}
    asked = []

    def fake(url, **kw):
        asked.append(url.split("&page=")[1].split("&")[0])
        return pages.get(asked[-1], "<html>No jobs</html>")
    monkeypatch.setattr(sources, "get_text", fake)
    board = Company("Sample", "html", {"url": "https://example.org/jobs/?k=x&page={search}",
                    "search": ["1", "2", "3", "4"], "place_class": "job-location-item",
                    "link_pattern": r"/jobs/jbr\d+/"}, Filters())
    assert [(j.title, j.location) for j in sources.fetch_jobs(board)] == [
        ("Intern AI", "Munich; Berlin"), ("Data Engineer", ""), ("Consultant", "Düsseldorf")]   # not the next card's place
    assert asked == ["1", "2", "3", "4"]


def test_vattenfall_reads_its_own_sitemap(watched, monkeypatch):
    c = watched["Vattenfall"]
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: "<urlset>" + "".join(
        f"<url><loc>https://careers.vattenfall.com/global/{x}</loc></url>" for x in
        ("job/werkstudent-in-im-it-bereich-in-berlin-jid-48405", "jobs", "job/no-number")) + "</urlset>")
    [job] = sources.fetch_jobs(c)
    assert job.title == "werkstudent in im it bereich in berlin" and job.url.endswith("-jid-48405")
    assert _rough_titles(c) and c.filters.matches(job)


def test_the_full_time_search_reads_page_numbers_as_pages_not_words(watched):
    from jobwatcher.config import is_searched
    for name in ("ServiceNow", "Vattenfall", "BWI", "Aldi Nord", "ETH Zürich", "Google", "Hexagon"):
        assert not is_searched(watched[name].type, watched[name].options), name   # one reading serves both searches
