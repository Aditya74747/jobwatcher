"""Two German job systems whose list is a page of its own: concludis and Umantis (2026-12-25)."""

import pytest

from jobwatcher import detect, sources
from jobwatcher.config import Company, Filters
from jobwatcher.http import FetchError

F = Filters(home=["berlin", "bielefeld"], locations=["germany", "berlin", "bielefeld"])
CON = Company("X", "concludis", {"url": "https://x.concludis.de"}, F)
UMA = Company("Y", "umantis", {"url": "https://recruitingapp-1.de.umantis.com"}, F)


def _row(number, title, more=""):
    return (f"""<div onclick="cJobboard.openJob('https://x.concludis.de/prj/shw/abc_0/{number}/Titel.htm?b=0&lang=en_GB');" id="line_{number}">"""
            f'<span class="headerlink stellenlink">{title}</span>{more}</div>')


def _pages(monkeypatch, pages):
    asked = []

    def get(url, **_):
        asked.append(url)
        return pages[url]
    monkeypatch.setattr(sources, "get_text", get)
    return asked


def test_concludis_reads_every_page(monkeypatch):
    lst = "https://x.concludis.de/prj/lst/1/Liste.htm?b=0&page="
    pager = f"""<a onclick="cJobboard.loadPage('{lst}2')">2</a><a onclick="cJobboard.loadPage('{lst}3')">&gt;|</a>"""
    asked = _pages(monkeypatch, {
        "https://x.concludis.de/": "cJobboard" + _row(7, "Werkstudent Data &amp; AI (m/w/d)", '<span class="kurzb"><br /> am Standort Bielefeld</span>') + pager,
        lst + "2": "cJobboard" + _row(8, "Buchhalter") + pager, lst + "3": "cJobboard" + _row(9, "Praktikum IT") + _row(7, "Werkstudent Data &amp; AI (m/w/d)")})
    jobs = sources.fetch_jobs(CON)
    assert [j.id for j in jobs] == ["7", "8", "9"] and len(asked) == 3 and not jobs.gaps
    assert (jobs[0].title, jobs[0].url, jobs[0].category) == ("Werkstudent Data & AI (m/w/d)", "https://x.concludis.de/prj/shw/abc_0/7/Titel.htm", "am Standort Bielefeld")


def test_concludis_says_when_jobs_are_missing(monkeypatch):
    _pages(monkeypatch, {"https://x.concludis.de/": "cJobboard <div>3 Stellen gefunden</div>" + _row(7, "Werkstudent")})
    assert "3 jobs" in sources.fetch_jobs(CON).gaps[0]
    _pages(monkeypatch, {"https://x.concludis.de/": "<html>Karriere bei X</html>"})
    with pytest.raises(FetchError):
        sources.fetch_jobs(CON)


def test_umantis_follows_the_next_page(monkeypatch):
    base = "https://recruitingapp-1.de.umantis.com"

    def row(n, title, *beside):
        return (f'<a href="/Vacancies/{n}/Description/1" class="HSTableLinkSubTitle">{title}</a></span>'
                + "".join(f'<span class="tableaslist_text tableaslist_element_{i}">&nbsp;|&nbsp;{x}</span>' for i, x in enumerate(beside)))
    asked = _pages(monkeypatch, {
        base + "/Jobs/All": row(5, "Abschlussarbeit Elektronik", "Stellennummer: 5", "Arbeitsort: Berlin", "Entwicklung")
        + row(6, "Einkäufer", "Paris") + '<a href="?tc11=p2&amp;_search_token11=99#connectortable_11">2</a>',
        base + "/Jobs/All?tc11=p2&_search_token11=99": row(7, "Werkstudent IT") + '<a href="?tc11=p1&amp;_search_token11=99">1</a>'})
    jobs = sources.fetch_jobs(UMA)
    assert [(j.id, j.title, j.location) for j in jobs] == [("5", "Abschlussarbeit Elektronik", "Berlin"), ("6", "Einkäufer", ""), ("7", "Werkstudent IT", "")]
    assert "Entwicklung" in jobs[0].category and "Paris" not in jobs[0].category
    assert jobs[0].url == base + "/Vacancies/5/Description/1" and len(asked) == 2


def test_umantis_page_that_is_something_else(monkeypatch):
    _pages(monkeypatch, {"https://recruitingapp-1.de.umantis.com/Jobs/All": "<html>Wartung</html>"})
    with pytest.raises(FetchError):
        sources.fetch_jobs(UMA)


def test_addresses_are_recognised():
    assert detect.from_url("https://amazone.concludis.de/prj/shw/1/2/x.htm").value == "https://amazone.concludis.de"
    assert detect.from_url("https://recruitingapp-5021.de.umantis.com/Vacancies/3/Description/1").value == "https://recruitingapp-5021.de.umantis.com"


def test_title_and_place_from_a_sitemap_address(monkeypatch):
    c = Company("Z", "html", {"url": "https://z.example/sitemap.xml", "link_pattern": r"/vacancies/J\w+/[^/]+/(?P<title>[^/]+)/(?P<place>[^/]+/[^/]+/[^/]+)$"}, F)
    _pages(monkeypatch, {"https://z.example/sitemap.xml": "<urlset><url><loc>https://z.example/vacancies/J1/it/ai-engineer/dusseldorf/north-rhine-westphalia/germany</loc></url></urlset>"})
    job = sources.fetch_jobs(c)[0]
    assert (job.title, job.location) == ("ai engineer", "Dusseldorf, North Rhine Westphalia, Germany")
