"""`jobwatcher robots`: reading robots.txt by the standard's rules, for the addresses the readers really use."""

import pytest

from jobwatcher import http, robots
from jobwatcher.config import Company, Filters

TEXT = """\ufeffUser-agent: Googlebot
Disallow: /only-google

User-agent: otherbot
User-agent: *   # everybody
Crawl-delay: 10
Disallow: /api/
Allow: /api/jobs
Disallow: /*?
Disallow: /search$
Disallow:
"""


@pytest.mark.parametrize("path, rule", [
    ("/jobs", ""), ("/only-google", ""), ("/api/users", "/api/"), ("/api/jobs/1", ""), ("/jobs?q=x", "/*?"), ("/search", "/search$"), ("/search/x", ""), ("/%61pi/x", "/api/"), ("", ""),
])
def test_the_longest_rule_decides(path, rule):
    rules, delay = robots.rules_for(TEXT)
    assert delay == 10
    assert robots.forbidding(rules, "https://x.example" + path) == rule


def test_a_group_that_names_us_counts_alone():
    rules, delay = robots.rules_for("User-agent: *\nDisallow: /\n\nUser-agent: jobwatcher\nDisallow: /private\n")
    assert not robots.forbidding(rules, "https://x.example/jobs") and robots.forbidding(rules, "https://x.example/private/1") and delay == 0
    assert robots.forbidding(robots.rules_for("User-agent: *\nDisallow: /")[0], "https://x.example/")


def _company(name, kind, **options):
    return Company(name=name, type=kind, options=options, filters=Filters())


def test_the_readers_own_addresses_are_checked_without_reading_jobs(monkeypatch):
    companies = [_company(f"P{i}", "personio", account=f"p{i}") for i in range(5)] + [_company("Feed", "rss", url="https://feed.example/jobs.rss"), _company("Gone", "rss", url="https://gone.example/x")]
    sites = {s.host: s for s in robots.sites_of(companies)}   # tests have no network: a real request would fail loudly
    assert len([h for h in sites if "personio" in h]) == robots.PER_PLATFORM and "https://feed.example/jobs.rss" in sites["feed.example"].urls
    assert sum(s.stands_for for h, s in sites.items() if "personio" in h) >= 5
    asked = []

    def answer(url, **kw):
        asked.append(url)
        if "gone" in url:
            raise http.FetchError(f"HTTP 503 from {url}")
        return "User-agent: *\nDisallow: /jobs.rss\nCrawl-delay: 30" if "feed" in url else "User-agent: *\nDisallow: /admin"
    monkeypatch.setattr(http, "get_text", answer)
    text = robots.report(robots.check_sites(companies))
    assert all(u.endswith("/robots.txt") for u in asked) and len(asked) == len(sites)
    assert "1 forbid it, 1 gave no answer" in text and "| feed.example | 1 | `/jobs.rss` |" in text and "30 s" in text


def test_every_umantis_address_is_asked():
    """Each has rules of its own: one allows its job list, the next forbids it (2026-12-25)."""
    companies = [_company(f"U{i}", "umantis", url=f"https://recruitingapp-{i}.umantis.com") for i in range(5)]
    assert len(robots.sites_of(companies)) == 5


def test_a_sitemap_can_be_a_companys_job_list(monkeypatch):
    from jobwatcher import sources
    page = ('\ufeff<?xml version="1.0"?><urlset xmlns="x"><url><loc>https://jobs.example/en</loc></url><url><loc>https://jobs.example/en/job/hanau/working-student-ai-m-w-d/3105/46</loc></url>'
            '<url><loc>https://jobs.example/en/job/k%C3%B6ln/praktikum-f%C3%BCr-r-d/3105/47?a=1&amp;b=2</loc></url></urlset>')
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: page)
    c = Company(name="X", type="html", options={"url": "https://jobs.example/sitemap.xml", "link_pattern": r"/en/job/[^/]+/(?P<title>[^/]+)/3105/\d+"}, filters=Filters())
    jobs = sources.fetch_jobs(c)
    assert [(j.title, j.url[-6:]) for j in jobs] == [("working student ai m w d", "105/46"), ("praktikum für r d", "=1&b=2")]


def test_a_sitemap_with_a_stylesheet_line_and_places_before_the_link(monkeypatch):
    from jobwatcher import sources
    pages = {"https://jobs.example/sitemap.xml": '<?xml version="1.0"?><?xml-stylesheet type="text/css" href="//x/y.css"?>\n<urlset xmlns="x"><url><loc>https://jobs.example/jobs/werkstudent-data/</loc></url></urlset>',
             "https://saab.example/jobs": '<a href="/about">About</a><div class="item"><div class="location">Bremen</div><a href="/job/a">Werkstudent IT<span>\ufeff</span></a></div>'
                                          '<div class="item"><div class="location">Halmstad</div><a href="/job/b">Ingenj\u00f6r</a></div>'}
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: pages[url])

    def read(url, **options):
        return [(j.title, j.location) for j in sources.fetch_jobs(Company(name="X", type="html", options={"url": url, **options}, filters=Filters()))]
    assert read("https://jobs.example/sitemap.xml", link_pattern=r"/jobs/(?P<title>[a-z0-9-]+)/") == [("werkstudent data", "")]
    assert read("https://saab.example/jobs", link_pattern="/job/", place_class="^location$", place_before=True) == [("Werkstudent IT", "Bremen"), ("Ingenj\u00f6r", "Halmstad")]


def test_numbered_pages_end_at_a_404(monkeypatch):
    from jobwatcher import sources
    asked = []

    def page(url, **kw):
        asked.append(url)
        n = int(url.split("p=")[1]) if "p=" in url else 1
        if n > 2:
            raise sources.FetchError(f"HTTP 404 from {url}")
        return "".join(f'<a href="/job/{n}{i}">Job {n}{i}</a>' for i in range(2))
    monkeypatch.setattr(sources, "get_text", page)
    c = Company(name="X", type="html", options={"url": "https://x.example/jobs?q={search}", "search": ["a"], "link_pattern": "/job/", "page_param": "p", "first_page": 1, "page_size": 2}, filters=Filters())
    assert [j.title for j in sources.fetch_jobs(c)] == ["Job 10", "Job 11", "Job 20", "Job 21"]
    assert asked == ["https://x.example/jobs?q=a", "https://x.example/jobs?q=a&p=2", "https://x.example/jobs?q=a&p=3"]


def test_underscores_in_addresses_and_places_given_as_lists(monkeypatch):
    from jobwatcher import sources
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: "<urlset><url><loc>https://r.example/de/job/werkstudent_it__m_w_d_/12</loc></url></urlset>")
    c = Company(name="X", type="html", options={"url": "https://r.example/s.xml", "link_pattern": r"/de/job/(?P<title>[^/]+)/\d+"}, filters=Filters())
    assert [j.title for j in sources.fetch_jobs(c)] == ["werkstudent it m w d"]
    assert sources.posting_location({"jobLocation": {"address": {"addressLocality": ["Kassel"], "addressCountry": ["Germany"]}}}) == "Kassel, Germany"
