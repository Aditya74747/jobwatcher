from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from jobwatcher import detect, sources
from jobwatcher.config import fold, Company, ConfigError, Filters, load
from jobwatcher.models import Job
from jobwatcher.notify import Notifier
from jobwatcher.store import Store
from jobwatcher.watcher import check_once


def company(kind: str, **options) -> Company:
    return Company(name="Acme", type=kind, options=options, filters=Filters())


# --- http retries ------------------------------------------------------------

def test_rate_limited_site_is_left_alone_for_the_run(monkeypatch):
    import urllib.error
    from jobwatcher import http

    calls = []
    def fake_urlopen(req, timeout):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {"Retry-After": "2"}, None)
    slept = []
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "_open", fake_urlopen)
    monkeypatch.setattr(http.time, "sleep", slept.append)
    http.reset_stats()
    with pytest.raises(http.FetchError, match="not contacting x again in this run"):
        http.get_json("https://x/api")
    with pytest.raises(http.FetchError, match="asked for a pause earlier"):
        http.get_json("https://x/other")
    assert len(calls) == 1 and slept == []    # no retry, no second request to that site
    http.reset_stats()


def test_queued_request_stops_if_another_tenant_is_rate_limited(monkeypatch):
    from jobwatcher import http

    monkeypatch.setattr(http, "_paused_until", {})
    monkeypatch.setattr(http, "MIN_GAP", 5.0)
    monkeypatch.setattr(http, "_last_request", {"oracle": http.time.monotonic()})
    monkeypatch.setattr(http.time, "sleep", lambda seconds: http._pause_lane("a.fa.oraclecloud.com", 3600))
    monkeypatch.setattr(http, "_open", lambda *a, **kw: pytest.fail("sent while paused"))
    with pytest.raises(http.FetchError, match="oracle asked for a pause"):
        http.request("https://b.fa.oraclecloud.com/jobs")


def test_busy_server_is_retried(monkeypatch):
    import io
    import urllib.error
    from jobwatcher import http

    calls = []
    def fake_urlopen(req, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError(req.full_url, 503, "Busy", {}, None)
        return io.BytesIO(b'{"ok": true}')
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "_open", fake_urlopen)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    assert http.get_json("https://y/api") == {"ok": True} and len(calls) == 2


# --- filters ---------------------------------------------------------------

def test_filters_include_exclude_location():
    f = Filters(include=["engineer"], exclude=["senior"], locations=["remote", "pune"])
    assert f.matches(Job("1", "Software Engineer", "u", "Pune, India"))
    assert f.matches(Job("2", "Data ENGINEER", "u", ""))  # unknown location is kept
    assert not f.matches(Job("3", "Senior Software Engineer", "u", "Remote"))
    assert not f.matches(Job("4", "Product Manager", "u", "Remote"))
    assert not f.matches(Job("5", "Engineer", "u", "London"))
    assert Filters().matches(Job("6", "Anything", "u", "Anywhere"))


# --- platform readers (network replaced with sample responses) ---------------

def test_greenhouse(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url: {"jobs": [
        {"id": 11, "title": " Backend Engineer ", "absolute_url": "https://x/11",
         "location": {"name": "Remote"}, "first_published": "2026-12-01"},
    ]})
    [job] = sources.fetch_jobs(company("greenhouse", board="acme"))
    assert job == Job("11", "Backend Engineer", "https://x/11", "Remote", "2026-12-01")


def test_lever(monkeypatch):
    calls = []
    def fake(url):
        calls.append(url)
        return [{"id": "abc", "text": "QA", "hostedUrl": "https://l/abc",
                 "categories": {"location": "Pune"}, "createdAt": 1765000000000}]
    monkeypatch.setattr(sources, "get_json", fake)
    [job] = sources.fetch_jobs(company("lever", site="acme", region="eu"))
    assert calls[0].startswith("https://api.eu.lever.co/v0/postings/acme")
    assert (job.id, job.title, job.location) == ("abc", "QA", "Pune")
    assert job.posted.startswith("2025-12-06")


def test_ashby_skips_unlisted_and_marks_remote(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url: {"jobs": [
        {"id": "a", "title": "Dev", "location": "Berlin", "isRemote": True, "jobUrl": "https://a/a"},
        {"id": "b", "title": "Hidden", "isListed": False, "jobUrl": "https://a/b"},
    ]})
    jobs = sources.fetch_jobs(company("ashby", board="acme"))
    assert [(j.id, j.location) for j in jobs] == [("a", "Berlin, Remote")]


def test_markdown_job_tables_from_a_github_list(monkeypatch):
    readme = ("# Opportunities\n## Internship Positions\n|company|title|location|link|\n|---|---|---|---|\n"
              "|company|title|location|link|\n|---|---|---|---|\n"
              "|apple|internship - machine learning research|munich, bavaria, germany|[🔗](https://www.linkedin.com/jobs/view/1)||\n"
              "|**ABB**|Intern data|baden, switzerland|https://x.example/2|\n\nSome text\n|a|b|\n|---|---|\n|x|y|\n")
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: readme)
    jobs = sources.fetch_jobs(company("markdown", url="https://raw.githubusercontent.com/o/r/main/README.md"))
    assert [(j.id, j.employer, j.title, j.location) for j in jobs] == [
        ("https://www.linkedin.com/jobs/view/1", "Apple", "internship - machine learning research", "munich, bavaria, germany"),
        ("https://x.example/2", "ABB", "Intern data", "baden, switzerland")]   # other tables ignored


def test_social_posts_need_a_european_place(monkeypatch):
    feed = ('<rss><channel>'
            '<item><guid>a</guid><link>https://m.example/@a/1</link><description>&lt;p&gt;Wir suchen Werkstudent:in '
            'Data in Heidelberg #fedihire&lt;/p&gt;</description></item>'
            '<item><guid>b</guid><link>https://m.example/@b/2</link><description>Data internship in San Francisco, then '
            'Berlin later</description></item>'
            '<item><guid>c</guid><link>https://m.example/@c/3</link><description>Werkstudent Data, DM me</description></item>'
            '</channel></rss>')
    monkeypatch.setattr(sources, "request", lambda url, **kw: feed.encode())
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: feed)
    c = Company("M", "rss", {"url": "https://m.example/tags/x.rss", "place_in_text": True, "many_employers": True},
                Filters(locations=["heidelberg", "berlin"], outside=["san francisco"]))
    jobs = sources.fetch_jobs(c)
    assert [(j.id, j.location) for j in jobs] == [("a", "Heidelberg")]   # US first: out; no place: out
    assert jobs[0].title.startswith("Wir suchen Werkstudent:in Data in Heidelberg")


def test_hacker_news_who_is_hiring(monkeypatch):
    def fake(url, **kw):
        if "search_by_date" in url:
            return {"hits": [{"objectID": "9", "title": "Ask HN: Who wants to be hired?"},
                             {"objectID": "7", "title": "Ask HN: Who is hiring? (December 2026)"}]}
        assert url.endswith("/items/7")
        return {"children": [
            {"id": 1, "created_at": "2026-12-01", "text": "Acme | Backend Engineer | Berlin | ONSITE<p>We also take a working student for data."},
            {"id": 2, "created_at": "2026-12-01", "text": "Foo | Intern | Austin, TX<p>Email jobs@foo.example"}]}
    monkeypatch.setattr(sources, "get_json", fake)
    c = Company("HN", "hn_hiring", {"place_in_text": True}, Filters(include=["working student*", "intern"],
                                                                    locations=["berlin"], outside=["austin"]))
    [job] = sources.fetch_jobs(c)
    assert (job.id, job.employer, job.location) == ("hn-1", "Acme", "Berlin")
    assert job.title == "Acme | Backend Engineer | Berlin | ONSITE · also: working student"
    assert job.url == "https://news.ycombinator.com/item?id=1"


def test_pagewatch_alerts_only_new_topic_blocks(tmp_path, monkeypatch):
    menu = "<nav><ul><li>Startseite of the chair and more menu text</li></ul></nav>"
    page = [menu + "<ul><li>MT: Graph neural networks for traffic forecasting</li>"
                   "<li>BT: Explainable AI for medical images, contact Dr. X</li></ul><footer><p>Impressum und Datenschutz hier</p></footer>"]
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: page[0])
    c = Company("Chairs", "pagewatch", {"url": "https://uni.example/theses", "location": "Germany"}, Filters())
    jobs = sources.fetch_jobs(c)
    assert [j.title for j in jobs] == ["Thesis topic: MT: Graph neural networks for traffic forecasting",
                                       "Thesis topic: BT: Explainable AI for medical images, contact Dr. X"]
    assert all(j.url == "https://uni.example/theses" and j.location == "Germany" for j in jobs)
    # In a real check: first check silent, a new topic alerts, a redesign (many new blocks) doesn't.
    cfg = load(write_config(tmp_path))
    cfg.companies[0].type, cfg.companies[0].options = "pagewatch", {"url": "https://uni.example/theses"}
    cfg.companies[0].filters = Filters(include=["*thesis*"])
    store, rec = Store(cfg.database), Recorder()
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda co: sources.pagewatch(co))
    check_once(cfg, store, [rec])
    page[0] = page[0].replace("</ul><footer>", "<li>MT: LLM agents for code review in industry</li></ul><footer>")
    check_once(cfg, store, [rec])
    assert [j.title for _, sent in rec.sent for j in sent] == ["Thesis topic: MT: LLM agents for code review in industry"]
    page[0] = "<ul>" + "".join(f"<li>Completely new layout block number {i} with text</li>" for i in range(30)) + "</ul>"
    check_once(cfg, store, [rec])
    assert len(rec.sent) == 1   # redesign saved silently
    store.close()


def test_germany_only_keeps_remote_jobs_elsewhere_in_europe():
    f = Filters(include=["intern*", "werkstudent*"], locations=["berlin", "germany", "paris", "france", "wien", "europe"],
                outside=["usa"], home=["berlin", "germany", "am rhein"], abroad=["paris", "france", "wien", "linz", "europe"],
                remote=["remote", "home office", "homeoffice", "mobiles arbeiten", "teletravail"])
    def ok(title, place):
        return f.matches(Job("x", title, "u", place))
    assert ok("Werkstudent Data", "Berlin, Germany") and ok("Werkstudent Data", "Weiterstadt")   # unknown town: kept
    assert not ok("Intern Data", "Paris, France")                       # on site elsewhere in Europe: dropped
    assert ok("Intern Data (Remote)", "Paris, France") and ok("Intern Data", "Remote - Europe")
    assert ok("Intern Data", "Lyon, France, Télétravail")              # remote in another language
    # Some days at home are an open question, not remote work: such a job in Vienna is on site.
    for title, place in (("Werkstudent Data (Homeoffice möglich)", "Wien"), ("Werkstudent Data", "Wien; mobiles Arbeiten möglich"),
                         ("Werkstudent Data mit Option auf Home-Office", "Wien"), ("Werkstudent Data - 50 % Home Office", "Wien"),
                         ("Werkstudent Data, 2 Tage Homeoffice", "Wien"), ("Werkstudent Data (kein Home-Office)", "Wien")):
        assert not ok(title, place), title
        assert ok(title, "Berlin"), title                              # in Germany it changes nothing
    for title, place in (("Werkstudent Data (100 % Homeoffice möglich)", "Wien"), ("Intern Data (télétravail complet possible)", "Paris"),
                         ("Werkstudent Data", "Wien, Home-Office"), ("Werkstudent Data (remote möglich)", "Wien"),
                         ("Werkstudent Data (full-time, home office)", "Wien")):
        assert ok(title, place), title
    assert ok("Werkstudent Data", "Berlin; Wien") and ok("Werkstudent Data", "Linz am Rhein")
    assert ok("Intern Data", "")                                       # no place: kept, as before
    assert Filters(include=["intern"], locations=["paris"], abroad=[]).matches(Job("x", "Intern", "u", "Paris"))


def test_permanently_broken_boards_rest_a_day():
    from jobwatcher.watcher import Backoff, PERMANENT_SKIP_ROUNDS
    b = Backoff()
    waits = [b.failed("Gone", "HTTP 404 from https://x/api") for _ in range(3)]
    assert waits[:2] == [0, 1] and waits[2] == PERMANENT_SKIP_ROUNDS
    c = Backoff()
    assert [c.failed("Busy", "Timed out fetching https://x") for _ in range(3)] == [0, 1, 3]   # passing trouble


def test_oversized_responses_are_not_read(monkeypatch):
    from jobwatcher import http
    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, n=-1): return b"x" * (n if n > 0 else 10)
    monkeypatch.setattr(http, "MAX_RESPONSE_BYTES", 100)
    monkeypatch.setattr(http, "_open", lambda req, timeout, **kw: Resp())
    monkeypatch.setattr(http, "_last_request", {})
    with pytest.raises(http.FetchError, match="larger than"):
        http.request("https://big.example/feed")


def test_workday_finds_its_site_in_robots_txt(monkeypatch):
    from jobwatcher import http
    def fake(url, **kw):
        if url.endswith("/robots.txt"):
            return "Sitemap: https://acme.wd3.myworkdayjobs.com/AcmeCareers/siteMap.xml\nUser-agent: *\n"
        if "/AcmeCareers/" in url:
            return "<urlset><url><loc>https://acme.wd3.myworkdayjobs.com/AcmeCareers/job/Berlin/Intern-Data_R1</loc></url></urlset>"
        raise http.FetchError(f"HTTP 404 from {url}")
    monkeypatch.setattr(sources, "get_text", fake)
    [job] = sources.fetch_jobs(company("workday", url="https://acme.wd3.myworkdayjobs.com/OldSite"))
    assert job.url == "https://acme.wd3.myworkdayjobs.com/AcmeCareers/job/Berlin/Intern-Data_R1"


def test_off_hours_postings_are_held_back_except_theses():
    from jobwatcher.watcher import off_hours
    def when(posted, title="Werkstudent Data"):
        return off_hours(Job("x", title, "u", posted=posted))
    assert when("2026-12-19T22:30:00+01:00") == "Sat 22:30"                 # Saturday night
    assert when("2026-12-19T14:30:00+01:00") == when("2026-12-20T09:05:00+01:00") == ""   # a weekend's day alerts (owner, 2026-12-27)
    assert when("2026-12-16T02:15:00Z") == "Wed 03:15"                      # 02:15 UTC = 03:15 in winter
    assert when("2026-12-16T10:15:00Z") == ""                               # Wednesday morning
    assert when("2026-07-15T21:30:00Z") == "Wed 23:30"                      # summer time: UTC+2
    assert when("2026-12-15T00:00:00.000+0000") == ""                       # a date alone (Phenom)
    assert when("Fri, 18 Dec 2026 0:00:00 GMT") == "" and when("2026-12-19") == ""
    assert when("2026-12-19T22:30:00+01:00", "Masterarbeit KI-Agenten") == ""   # theses are exempt
    # SuccessFactors' nightly batch time is a date alone too (seven BMW jobs were held back, 2026-12-24)
    assert when("Thu, 24 Dec 2026 2:00:00 GMT") == "" and when("Sun, 06 Dec 2026 2:01:00 GMT") == ""
    assert when("Sat, 19 Dec 2026 2:02:00 GMT") == ""
    assert when("Thu, 24 Dec 2026 2:17:00 GMT") == "Thu 03:17"              # a real night time still counts
    assert when("Thu, 24 Dec 2026 12:00:00 GMT") == "" and when("Thu, 24 Dec 2026 22:00:00 GMT") == "Thu 23:00"


def test_workday_reads_the_sitemap(monkeypatch):
    sitemap = ('<urlset><url><loc>https://acme.wd5.myworkdayjobs.com/External/job/Berlin/Working-Student--Data-Science--m-f-d-_R12</loc>'
               '<xhtml:link rel="alternate" hreflang="de-DE" href="https://acme.wd5.myworkdayjobs.com/de-DE/External/job/Berlin/x_R12"/></url>'
               '<url><loc>https://acme.wd5.myworkdayjobs.com/External/job/Multiple-Locations/XMLNAME--Intern-AI_R13-1</loc></url>'
               '<url><loc>https://acme.wd5.myworkdayjobs.com/Other/job/Pune/Engineer_R14</loc></url></urlset>')
    urls = []
    def fake(url, **kw):
        urls.append(url)
        return sitemap
    monkeypatch.setattr(sources, "get_text", fake)
    jobs = sources.fetch_jobs(company("workday", url="https://acme.wd5.myworkdayjobs.com/en-US/External"))
    assert urls == ["https://acme.wd5.myworkdayjobs.com/External/siteMap.xml"]   # one request
    assert [(j.id, j.title, j.location) for j in jobs] == [
        ("/job/Berlin/Working-Student--Data-Science--m-f-d-_R12", "Working Student Data Science m f d", "Berlin"),
        ("/job/Multiple-Locations/XMLNAME--Intern-AI_R13-1", "Intern AI", "")]   # another site's job left out
    assert jobs[0].url == "https://acme.wd5.myworkdayjobs.com/External/job/Berlin/Working-Student--Data-Science--m-f-d-_R12"


def test_page_posting_without_type_marker(monkeypatch):
    page = ('<script type="application/ld+json">{"jobLocation": {"address": {"addressCountry": "Romania",'
            ' "addressLocality": "Bucharest"}}, "datePosted": "2026-12-16", "title": "Working Student (Data)"}</script>')
    seen = {}
    def fake(url, **kw):
        seen.update(kw)
        return page
    monkeypatch.setattr(sources, "get_text", fake)
    assert sources.page_posting("https://x/job/1") == {"title": "Working Student (Data)",
                                                       "location": "Bucharest, Romania", "posted": "2026-12-16"}
    assert "text/html" in seen["headers"]["Accept"]   # Workday answers a JSON request with a redirect stub


def test_workday_url_needs_site():
    with pytest.raises(ConfigError):
        sources.workday_endpoint("https://acme.wd5.myworkdayjobs.com/")


def test_smartrecruiters_paginates(monkeypatch):
    def fake(url):
        offset = int(url.rsplit("offset=", 1)[1])
        n = 100 if offset == 0 else 5
        return {"totalFound": 105, "content": [
            {"id": f"{offset + i}", "name": "Role", "location": {"city": "Pune", "country": "in"}}
            for i in range(n)]}
    monkeypatch.setattr(sources, "get_json", fake)
    jobs = sources.fetch_jobs(company("smartrecruiters", company="Acme"))
    assert len(jobs) == 105
    assert jobs[0].location == "Pune, in"


def test_workable_follows_next_page(monkeypatch):
    def fake_post(url, payload):
        if "token" not in payload:
            return {"results": [{"shortcode": "A1", "title": "One"}], "nextPage": "t2"}
        return {"results": [{"shortcode": "B2", "title": "Two", "remote": True}]}
    monkeypatch.setattr(sources, "post_json", fake_post)
    jobs = sources.fetch_jobs(company("workable", account="acme"))
    assert [j.id for j in jobs] == ["A1", "B2"]
    assert jobs[1].location == "Remote"
    assert jobs[0].url == "https://apply.workable.com/acme/j/A1/"


def test_html_collects_job_links():
    page = """
      <a href="/careers">Careers</a>
      <a href="/careers/jobs/123-python-dev">  Python
         Developer </a>
      <a href="https://acme.com/careers/jobs/456#apply">QA Lead</a>
      <a href="/about">About</a>
      <a href="mailto:hr@acme.com">Mail</a>
    """
    jobs = sources.html_links("https://acme.com/careers", page, None)
    assert [(j.title, j.url) for j in jobs] == [
        ("Python Developer", "https://acme.com/careers/jobs/123-python-dev"),
        ("QA Lead", "https://acme.com/careers/jobs/456"),
    ]


def test_html_custom_pattern():
    page = '<a href="/x/role?id=7">Role</a><a href="/careers/team">Team</a>'
    jobs = sources.html_links("https://acme.com/", page, r"role\?id=\d+")
    assert [j.title for j in jobs] == ["Role"]


def test_html_asks_for_the_page_not_its_data(monkeypatch):
    """KIT, DKFZ, Krones and Köln answer with JSON when JSON is preferred: no links, "no job links found" (2026-12-29)."""
    asked = []

    def answer(url, headers=None, **kw):
        asked.append((headers or {}).get("Accept", ""))
        return '<a href="/de/jobs/12/role">Werkstudent IT</a>' if asked[-1].startswith("text/html") else '[{"id": 12}]'

    monkeypatch.setattr(sources, "get_text", answer)
    company = Company(name="X", type="html", options={"url": "https://x.example/de/jobs", "link_pattern": r"/jobs/\d+/"}, filters=Filters())
    assert [j.title for j in sources.html(company)] == ["Werkstudent IT"]
    assert len(asked) == 1


# --- platform detection ------------------------------------------------------------

@pytest.mark.parametrize("url, expected", [
    ("https://boards.greenhouse.io/acme", ("greenhouse", "acme")),
    ("https://job-boards.greenhouse.io/acme/jobs/123", ("greenhouse", "acme")),
    ("https://boards.greenhouse.io/embed/job_board?for=acme", ("greenhouse", "acme")),
    ("https://jobs.lever.co/acme", ("lever", "acme")),
    ("https://jobs.ashbyhq.com/acme", ("ashby", "acme")),
    ("https://apply.workable.com/acme/", ("workable", "acme")),
    ("https://careers.smartrecruiters.com/Acme1", ("smartrecruiters", "Acme1")),
    ("https://acme.wd5.myworkdayjobs.com/en-US/External",
     ("workday", "https://acme.wd5.myworkdayjobs.com/en-US/External")),
])
def test_detect_from_url(url, expected):
    found = detect.from_url(url)
    assert (found.type, found.value) == expected


def test_detect_lever_eu_region():
    found = detect.from_url("https://jobs.eu.lever.co/acme")
    assert found.options() == {"site": "acme", "region": "eu"}


def test_detect_from_page(monkeypatch):
    page = '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acmeco"></script>'
    monkeypatch.setattr(detect, "get_text", lambda url: page)
    found = detect.detect("https://acme.com/careers")
    assert (found.type, found.value) == ("greenhouse", "acmeco")


def test_detect_nothing(monkeypatch):
    monkeypatch.setattr(detect, "get_text", lambda url: "<html>no jobs here</html>")
    assert detect.detect("https://acme.com/careers") is None


# --- the check loop: alert only on new, matching jobs ---------------------------

class Recorder(Notifier):
    name = "recorder"

    def __init__(self):
        self.sent: list[tuple[str, list[Job]]] = []

    def send(self, company, jobs):
        self.sent.append((company, jobs))


def write_config(tmp_path: Path, extra: str = "") -> Path:
    path = tmp_path / "config.toml"
    path.write_text(f"""
[settings]
database = "test.db"
{extra}
[filters]
exclude = ["intern"]

[[company]]
name = "Acme"
type = "greenhouse"
board = "acme"
""", encoding="utf-8")
    return path


def test_first_check_is_silent_then_alerts_on_new(tmp_path, monkeypatch):
    cfg = load(write_config(tmp_path))
    assert cfg.database == tmp_path / "test.db"
    store = Store(cfg.database)
    rec = Recorder()
    listing = [Job("1", "Engineer", "u1")]
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: list(listing))

    first = check_once(cfg, store, [rec])
    assert first.baselined == {"Acme": 1} and rec.sent == []

    listing += [Job("2", "Designer", "u2"), Job("3", "Summer Intern", "u3")]
    check_once(cfg, store, [rec])
    assert rec.sent == [("Acme", [Job("2", "Designer", "u2")])]

    check_once(cfg, store, [rec])  # nothing new the third time
    assert len(rec.sent) == 1
    store.close()


def test_approved_discovery_starts_silently(tmp_path, monkeypatch):
    from jobwatcher.cli import _append_company
    path = write_config(tmp_path)
    cfg = load(path)
    store = Store(cfg.database)
    rec = Recorder()
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: [Job("1", "Engineer", "u1")])
    check_once(cfg, store, [rec])
    assert _append_company(path, "New", "greenhouse", {"board": "new"})
    assert check_once(load(path), store, [rec]).baselined == {"New": 1}
    assert not rec.sent


def test_notify_existing_on_first_run(tmp_path, monkeypatch):
    cfg = load(write_config(tmp_path, "notify_existing_on_first_run = true"))
    store = Store(cfg.database)
    rec = Recorder()
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: [Job("1", "Engineer", "u1")])
    check_once(cfg, store, [rec])
    assert rec.sent == [("Acme", [Job("1", "Engineer", "u1")])]
    store.close()


def test_failing_site_does_not_stop_others(tmp_path, monkeypatch):
    path = write_config(tmp_path)
    path.write_text(path.read_text() + '\n[[company]]\nname = "Beta"\ntype = "lever"\nsite = "beta"\n')
    cfg = load(path)
    store = Store(cfg.database)

    def fake(c):
        if c.name == "Acme":
            raise sources.FetchError("HTTP 404")
        return [Job("x", "Dev", "u")]
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", fake)
    result = check_once(cfg, store, [])
    assert result.failed == {"Acme": "HTTP 404"}
    assert result.baselined == {"Beta": 1}
    store.close()


def test_a_round_stops_starting_checks_when_its_time_is_up(tmp_path, monkeypatch):
    # 2026-12-16: one round took 20 minutes despite the per-site budgets (slow replies aren't counted).
    import jobwatcher.watcher as w
    path = write_config(tmp_path)
    path.write_text(path.read_text() + '\n[[company]]\nname = "Beta"\ntype = "lever"\nsite = "beta"\n')
    cfg = load(path)
    store = Store(cfg.database)
    monkeypatch.setattr(w, "ROUND_LIMIT_SHARE", 0.0)            # time is up at once
    monkeypatch.setattr(w, "fetch_jobs", lambda c: [Job("x", "Dev", "u")])
    result = check_once(cfg, store, [])
    assert sorted(result.deferred) == ["Acme", "Beta"] and result.baselined == {}
    assert store.last_checked() == {}                              # still due: first in line next round
    assert check_once(cfg, store, [], force_all=True).baselined == {"Acme": 1, "Beta": 1}  # no limit
    store.close()


def test_checks_running_past_the_round_stop_and_wait_for_the_next(tmp_path, monkeypatch):
    # 2026-12-16: a round still took 16 min: checks started before the stop kept sending requests.
    import time as _t
    from jobwatcher import http
    monkeypatch.setattr(http, "_wait_turn", lambda host: None)
    http.set_round_deadline(_t.monotonic() - 1)
    try:
        with pytest.raises(http.RoundOver):
            http.request("https://example.invalid/jobs")
        sent = []
        monkeypatch.setattr(http, "_open", lambda *a, **k: sent.append(1) or (_ for _ in ()).throw(OSError("x")))
        http.exempt_this_thread()                       # job-page lookups are never cut off
        with pytest.raises(http.FetchError) as err:
            http.request("https://example.invalid/page")
        assert not isinstance(err.value, http.RoundOver)
        assert sent
    finally:
        http.set_round_deadline(None)
        http.exempt_this_thread(False)
    cfg = load(write_config(tmp_path))
    store = Store(cfg.database)
    from jobwatcher.watcher import Backoff
    backoff = Backoff(store)
    def late(c):
        raise http.RoundOver("round time is up")
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", late)
    result = check_once(cfg, store, [], backoff)
    assert result.deferred == ["Acme"] and result.failed == {} and backoff.due("Acme")
    assert store.last_checked() == {} and http._round_deadline[0] is None
    store.close()


def test_config_errors(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[[company]]\nname = "X"\ntype = "monster"\n')
    with pytest.raises(ConfigError, match="type"):
        load(path)
    path.write_text('[[company]]\nname = "X"\ntype = "lever"\n[[company]]\nname = "x"\ntype = "lever"\n')
    with pytest.raises(ConfigError, match="unique"):
        load(path)


def test_company_filters_override_global(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[filters]\ninclude = ["engineer"]\nlocations = ["india"]\n'
                    '[[company]]\nname = "X"\ntype = "lever"\nsite = "x"\ninclude = ["designer"]\n')
    [c] = load(path).companies
    assert c.filters.include == ["designer"]
    assert c.filters.locations == ["india"]
    assert c.options == {"site": "x"}


# --- student-job keywords and politeness -------------------------------------------

def test_keywords_are_whole_words_with_wildcards():
    f = Filters(include=["werkstud*", "intern", "internship*", "*praktikum*", "abschlussarbeit*", "thesis",
                         "working student*"],
                exclude=["schüler*", "duales studium"])
    yes = ["Werkstudent:in Software (m/w/d)", "Werkstudierende im Marketing", "Intern (m/f/d) Finance",
           "Pflichtpraktikum Controlling", "Praktikumsstelle HR", "Abschlussarbeiten im Bereich KI",
           "Master Thesis: Battery Aging", "Working Students - Data", "Working-Student Sales"]
    no = ["International Sales Manager", "Internal Auditor", "Schülerpraktikum Technik",
          "Duales Studium Informatik", "Senior Engineer"]
    assert [t for t in yes if not f.matches(Job("x", t, "u"))] == []
    assert [t for t in no if f.matches(Job("x", t, "u"))] == []


def test_location_words():
    f = Filters(locations=["germany", "münchen", "munich"])
    assert f.matches(Job("1", "x", "u", "München, Bayern"))
    assert f.matches(Job("2", "x", "u", "Munich, Germany"))
    assert not f.matches(Job("3", "x", "u", "Paris, France"))


def test_requests_to_one_site_are_spaced(monkeypatch):
    from jobwatcher import http
    clock = [100.0]
    monkeypatch.setattr(http, "MIN_GAP", 2.0)
    monkeypatch.setattr(http, "_last_request", {})
    monkeypatch.setattr(http.time, "monotonic", lambda: clock[0])
    waits = []
    def fake_sleep(s):
        waits.append(round(s, 2)); clock[0] += s
    monkeypatch.setattr(http.time, "sleep", fake_sleep)
    http._wait_turn("a.example")
    http._wait_turn("b.example")   # different site: no wait
    clock[0] += 0.5
    http._wait_turn("a.example")   # same site 0.5 s later: waits the rest of the gap
    assert waits == [1.5]


def test_backoff_rests_failing_sites():
    from jobwatcher.watcher import Backoff
    b = Backoff()
    pattern = []
    for _ in range(12):
        if b.due("x"):
            pattern.append("try")
            b.failed("x")
        else:
            pattern.append("rest")
    # skips 0, 1, 3, 7 rounds after the 1st, 2nd, 3rd, 4th failure
    assert pattern == ["try", "try", "rest", "try", "rest", "rest", "rest", "try", "rest", "rest", "rest", "rest"]
    b.succeeded("x")
    assert b.due("x")


def test_smartrecruiters_search_and_country(monkeypatch):
    urls = []
    def fake(url):
        urls.append(url)
        return {"totalFound": 1, "content": [{"id": "1", "name": "Werkstudent", "location": {"city": "Berlin"}}]}
    monkeypatch.setattr(sources, "get_json", fake)
    sources.fetch_jobs(company("smartrecruiters", company="BoschGroup", country="de", search=["Werkstudent"]))
    assert "q=Werkstudent" in urls[0] and "country=de" in urls[0]


def test_personio(monkeypatch):
    xml = b"""<?xml version="1.0" encoding="UTF-8"?><workzag-jobs>
      <position><id>123</id><name>Werkstudent Marketing (m/w/d)</name><office>Berlin</office>
        <additionalOffices><office>Hamburg</office></additionalOffices><createdAt>2026-12-01</createdAt></position>
      <position><id>456</id><name>Praktikum HR</name><office>Berlin</office></position>
    </workzag-jobs>"""
    monkeypatch.setattr(sources, "request", lambda url: xml)
    jobs = sources.fetch_jobs(company("personio", account="acme"))
    assert jobs[0] == Job("123", "Werkstudent Marketing (m/w/d)", "https://acme.jobs.personio.de/job/123",
                          "Berlin, Hamburg", "2026-12-01")
    assert len(jobs) == 2


def test_recruitee(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url: {"offers": [
        {"id": 7, "title": "Intern", "location": "Berlin, Germany", "careers_url": "https://a/7", "status": "published"},
        {"id": 8, "title": "Old", "status": "closed"}]})
    assert [j.id for j in sources.fetch_jobs(company("recruitee", account="acme"))] == ["7"]


def test_recruitee_at_the_employers_own_address(monkeypatch):
    from jobwatcher import cli, config, http
    asked = []
    monkeypatch.setattr(sources, "get_json", lambda url: asked.append(url) or {"offers": [{"id": 7, "title": "Intern", "slug": "intern"}]})
    own = company("recruitee", url="https://jobs.acme.example/")
    assert [j.url for j in sources.fetch_jobs(own)] == ["https://jobs.acme.example/o/intern"]
    assert asked == ["https://jobs.acme.example/api/offers/"]
    config.share_successfactors_lane([own])
    assert http.lane_of("jobs.acme.example")[0] == http.lane_of("x.recruitee.com")[0]
    assert cli.board_key("recruitee", own.options) != cli.board_key("recruitee", {"url": "https://jobs.other.example"})


@pytest.mark.parametrize("url, expected", [
    ("https://acme-gmbh.jobs.personio.de/", {"account": "acme-gmbh"}),
    ("https://acme.jobs.personio.com/job/1", {"account": "acme", "domain": "jobs.personio.com"}),
    ("https://acme.recruitee.com/o/intern", {"account": "acme"}),
])
def test_detect_personio_recruitee(url, expected):
    assert detect.from_url(url).options() == expected


def test_add_many(tmp_path, monkeypatch, capsys):
    from jobwatcher import cli
    cfg = write_config(tmp_path)
    listing = tmp_path / "companies.txt"
    listing.write_text("# comment\nAcme | https://boards.greenhouse.io/acme\n"
                       "Beta | https://jobs.lever.co/beta\nGamma | gamma | personio\n"
                       "Delta | https://jobs.lever.co/delta\nbroken line\n"
                       "Eps | https://e.com/jobs | html | link_pattern=/(job|stelle)/ | page_details=true | check_every_minutes=60\n"
                       "Zeta | https://z.com/jobs | html | link_pattern=(unclosed\n", encoding="utf-8")
    def fake_fetch(c):
        if c.name == "Delta":
            raise sources.FetchError("HTTP 404")
        if "link_pattern" in c.options:
            import re
            re.compile(c.options["link_pattern"])   # like the real reader: a bad pattern raises
        return [Job("1", "Werkstudent", "u")]
    from jobwatcher import report as report_mod
    monkeypatch.setattr(report_mod, "fetch_jobs", fake_fetch)
    monkeypatch.setattr(report_mod, "request", lambda url, timeout=30: b"ok")
    report = tmp_path / "failed.txt"
    assert cli.main(["-c", str(cfg), "add-many", str(listing), "--report", str(report)]) == 0
    names = [c.name for c in load(cfg).companies]
    assert names == ["Acme", "Beta", "Gamma", "Eps"]   # Acme was already there, not added twice
    assert load(cfg).companies[3].options["link_pattern"] == "/(job|stelle)/"
    assert load(cfg).companies[3].options["page_details"] is True and load(cfg).companies[3].options["check_every_minutes"] == 60
    assert load(cfg).companies[2].options == {"account": "gamma"}
    report_text = report.read_text(encoding="utf-8")
    assert "Delta | lever: HTTP 404" in report_text and "Zeta |" in report_text


# --- Eightfold, Phenom, search pages, single instance ---------------------------------

def test_location_country_code_suffix():
    f = Filters(locations=[", de", "germany"])
    assert f.matches(Job("1", "x", "u", "Regensburg, BY, DE"))
    assert not f.matches(Job("2", "x", "u", "Madrid, Comunidad de Madrid, ES"))


def test_eightfold(monkeypatch):
    urls = []
    def fake(url):
        urls.append(url)
        start = int(url.split("start=")[1].split("&")[0])
        page = [{"id": start + i, "name": f"Werkstudent {start + i}", "standardizedLocations": ["Munich, BY, DE"],
                 "postedTs": 1797251288, "positionUrl": f"/careers/job/{start + i}"} for i in range(10 if start == 0 else 2)]
        return {"data": {"count": 12, "positions": page}}
    monkeypatch.setattr(sources, "get_json", fake)
    jobs = sources.fetch_jobs(company("eightfold", url="https://jobs.acme.com", domain="acme.com",
                                      location="Germany", search=["Werkstudent"]))
    assert len(jobs) == 12 and len(urls) == 2
    assert "domain=acme.com" in urls[0] and "location=Germany" in urls[0] and "query=Werkstudent" in urls[0]
    assert jobs[0].url == "https://jobs.acme.com/careers/job/0" and jobs[0].location == "Munich, BY, DE"


def test_bsh_list(monkeypatch):
    from jobwatcher import http

    url = "https://jobs.bsh-group.de/index?count=100&persist_lang=de"
    page = """<tr><td><a href="/46462-ki/de/job.html">Pflichtpraktikant KI &amp; Data</a></td>
    <td><span title="Deutschland: Berlin">Berlin</span></td>
    <td class="index-job-portal-valid-from">16.12.2026</td></tr>"""
    monkeypatch.setattr(sources, "get_text", lambda u: page)
    job, = sources.fetch_jobs(company("bsh", url=url))
    assert job == Job("46462", "Pflichtpraktikant KI & Data", "https://jobs.bsh-group.de/46462-ki/de/job.html",
                      "Deutschland: Berlin", "2026-12-16")
    assert http.lane_of("jobs.bsh-group.de")[1] >= 10


def test_plone_joboffer(monkeypatch):
    url = "https://example.org/++api++/jobs"
    item = {"@type": "Joboffer", "@id": "https://example.org/jobs/01", "title": "Master Thesis AI",
            "effective": "1969-12-31T00:00:00+00:00"}
    monkeypatch.setattr(sources, "get_json", lambda u: {
        "items": [{"@type": "Folder"}, item, {**item, "@id": "https://other.org/job"}]})
    job, = sources.fetch_jobs(company("embedded", url=url, json_type="Joboffer"))
    assert job == Job(item["@id"], item["title"], item["@id"])


def test_oracle_board(monkeypatch):
    from jobwatcher import http
    from jobwatcher.watcher import is_old_posting

    base = "https://a.fa.oraclecloud.com/hcmUI/CandidateExperience/de/sites/"
    assert detect.from_url(base + "CX_42/job/10").value == base + "CX_42/jobs"
    monkeypatch.setattr(detect, "get_text", lambda url: '<body data-sitenumber="CX_42">')
    options = detect.detect(base + "Example/jobs?q=data").options()
    assert options == {"url": base + "Example/jobs", "site_number": "CX_42"}
    assert http.lane_of("a.fa.oraclecloud.com") == http.lane_of("b.fa.oraclecloud.com")
    calls = []

    def fetch(url):
        calls.append(url)
        row = {"Id": 123, "Title": "Intern Data &amp; AI", "PostedDate": "2001-01-01",
               "PrimaryLocation": "Boston, USA", "secondaryLocations": [{"Name": "Bonn, Germany"}]}
        return {"items": [{"requisitionList": [row, row, {"Id": 124, "Title": None}]}]}

    monkeypatch.setattr(sources, "get_json", fetch)
    board = company("oracle", **options)
    job, = sources.fetch_jobs(board)
    assert len(calls) == 1
    assert "siteNumber=CX_42,sortBy=POSTING_DATES_DESC,limit=100,offset=0" in calls[0]
    assert job.url == base + "Example/job/123"
    assert job.title == "Intern Data & AI" and job.location == "Boston, USA; Bonn, Germany"
    assert is_old_posting(board, job)
    monkeypatch.setattr(sources, "get_json", lambda url: {"items": [{}]})
    with pytest.raises(sources.FetchError):
        sources.fetch_jobs(board)


def test_dynatrace(monkeypatch):
    url = "https://www.dynatrace.com/careers/jobs/"
    row = {"title": "Software Intern", "uri": url + "123/",
           "raw": {"office_locations": ["Linz"], "country": ["Austria"]}}
    monkeypatch.setattr(sources, "post_json", lambda u, body: {
        "results": [row, {"uri": "https://example.com/123/"}, {"uri": url + "overview/"}]})
    job, = sources.fetch_jobs(company("dynatrace", url=url))
    assert job == Job("123", "Software Intern", url + "123/", "Linz, Austria")


def test_jibe(monkeypatch):
    urls = []
    def fake(url):
        urls.append(url)
        page = int(url.split("page=")[1].split("&")[0])
        items = [{"data": {"slug": str(page * 100 + i), "title": f"Intern {i}", "full_location": "Amsterdam, Netherlands",
                           "posted_date": "2026-12-16T14:35:00+0000"}} for i in range(10 if page == 1 else 3)]
        return {"totalCount": 13, "jobs": items}
    monkeypatch.setattr(sources, "get_json", fake)
    jobs = sources.fetch_jobs(company("jibe", url="https://jobs.booking.com/booking/jobs"))
    assert len(jobs) == 13 and len(urls) == 2
    assert urls[0].startswith("https://jobs.booking.com/api/jobs?page=1&sortBy=posted_date&descending=true")
    assert jobs[0].url == "https://jobs.booking.com/booking/jobs/100" and jobs[0].location == "Amsterdam, Netherlands"


def test_eures_keeps_only_jobs_created_lately_outside_germany(monkeypatch):
    import time as _t
    sent = []
    now = _t.time() * 1000
    def fake(url, payload):
        sent.append(payload)
        return {"numberRecords": 3, "jvs": [
            {"id": "A1", "title": "Werkstudent", "creationDate": str(now - 3600_000), "locationMap": {"NL": ["NL32B"]},
             "employer": "None", "description": "<p>Python &amp; machine learning team.</p>"},
            {"id": "B2", "title": "Internship HR", "creationDate": str(now - 40 * 86_400_000),   # edited, not new
             "locationMap": {"NL": [None]}, "employer": None, "description": ""},
            {"id": "C3", "title": "Stage Data", "creationDate": str(now - 86_400_000), "locationMap": {"FR": []},
             "employer": {"name": "Acme SA"}, "description": ""}]}
    monkeypatch.setattr(sources, "post_json", fake)
    jobs = sources.fetch_jobs(company("eures", search=["werkstudent"], published_days=3))
    assert [j.id for j in jobs] == ["A1", "C3"]
    assert "de" not in sent[0]["locationCodes"] and sent[0]["keywords"][0]["specificSearchCode"] == "TITLE"
    assert jobs[0].location == "Netherlands" and jobs[0].employer == "" and "machine learning" in jobs[0].category
    assert jobs[1].employer == "Acme SA" and jobs[1].url.endswith("/jv-details/C3?lang=en")


def test_generic_titles_are_judged_by_their_description(monkeypatch):
    # Item 5 (owner, 2026-12-16): "Werkstudent (m/w/d)" names no field; its description may.
    page = """<script type="application/ld+json">{"@type": "JobPosting", "title": "Werkstudent (m/w/d)",
      "description": "<p>Du entwickelst Machine-Learning-Modelle in Python.</p> Wir verarbeiten
      personenbezogene Daten gemäß DSGVO."}</script><nav>Software Data Cloud</nav>"""
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: page)
    text = sources.page_description("https://x/job/1")
    assert "Machine-Learning" in text and "personenbezogene" not in text and "Cloud" not in text
    f = Filters(include=["werkstudent"], field=["machine learning", "data"], only_field=True)
    generic = Job("1", "Werkstudent (m/w/d)", "https://x/job/1", "Berlin")
    assert not f.matches(generic) and f.needs_description(generic)
    assert f.matches(replace(generic, category=text))
    assert not f.needs_description(Job("2", "Werkstudent Marketing", "u"))   # names its field: no page read
    assert not f.needs_description(Job("3", "Senior Engineer", "u"))          # not a student job


def test_deel(monkeypatch):
    import json as _j
    data = {"jobPostings": [{"id": "18d2f158", "jobId": "b06d", "title": "Working Student Data", "createdAt": "2026-12-01T10:00:00Z",
                             "job": {"jobLocations": [{"location": {"name": "Stockholm", "country": {"name": "Sweden"}}}]}}]}
    flight = _j.dumps(_j.dumps(data))   # Next.js flight data: the JSON sits escaped inside a string
    monkeypatch.setattr(sources, "get_text", lambda url, headers=None: f"<script>self.__next_f.push([1,{flight}])</script>")
    jobs = sources.fetch_jobs(company("deel", url="https://jobs.deel.com/klarna"))
    assert [(j.id, j.location) for j in jobs] == [("18d2f158", "Stockholm, Sweden")]
    assert jobs[0].url == "https://jobs.deel.com/klarna/job-details/18d2f158/overview"
    assert detect.from_url("https://jobs.deel.com/job-boards/klarna").value == "https://jobs.deel.com/klarna"


def test_html_job_cards_are_cut_to_their_title(monkeypatch):
    page = ('<a href="/de/jobs/it/ref1-werkstudent?career_levels=studentin">Werkstudent (m/w/d) Data Steuer '
            'Teilen Steuer Dortmund Was Du mitbringst: Python</a>')
    monkeypatch.setattr(sources, "get_text", lambda url, headers=None: page)
    jobs = sources.fetch_jobs(company("html", url="https://jobs.check24.de/de/jobs/?career_levels=studentin",
                                      link_pattern=r"/de/jobs/[^/?]+/[^/?]+\?career_levels",
                                      title_end=r"\s+Teilen\b", location="Germany"))
    assert [(j.title, j.location) for j in jobs] == [("Werkstudent (m/w/d) Data Steuer", "Germany")]


def test_html_title_from_the_part_of_the_card_with_that_class(monkeypatch):
    page = ('<a href="/jobs/1"><div><p class="over">Entwicklung</p><p class="text-body1">AI <b>Transformation</b><br> '
            'Specialist</p><div class="text-body1"><div>Praktikum</div> Damme</div><span>Direkteinstieg</span></div></a>'
            '<a href="/jobs/2"><p>Werkstudent Data</p></a>')
    monkeypatch.setattr(sources, "get_text", lambda url, headers=None: page)
    jobs = sources.fetch_jobs(company("html", url="https://x.example/jobs", link_pattern=r"/jobs/\d+", title_class="text-body1"))
    assert [j.title for j in jobs] == ["AI Transformation Specialist Praktikum Damme", "Werkstudent Data"]
    jobs = sources.fetch_jobs(company("html", url="https://x.example/jobs", link_pattern=r"/jobs/\d+"))
    assert jobs[0].title.startswith("EntwicklungAI Transformation")


def test_phenom(monkeypatch):
    def page(jobs, total):
        import json as _j
        return ('<script>phApp.ddo = {"eagerLoadRefineSearch":' +
                _j.dumps({"status": 200, "totalHits": total, "data": {"jobs": jobs}}) + ', "other": 1};</script>')
    def fake(url, headers=None):
        if "from=" not in url:
            return page([{"jobId": f"A{i}", "title": "Praktikum", "location": "Bonn, Germany"} for i in range(10)], 11)
        return page([{"jobId": "A10", "title": "Werkstudent", "city": "Köln", "country": "Germany"}], 11)
    monkeypatch.setattr(sources, "get_text", fake)
    jobs = sources.fetch_jobs(company("phenom", url="https://careers.acme.com/global/en", search="Praktikum"))
    assert len(jobs) == 11
    assert jobs[0].url == "https://careers.acme.com/global/en/job/A0"
    assert jobs[-1].location == "Köln, Germany"


def test_html_search_template(monkeypatch):
    fetched = []
    def fake(url, headers=None):
        fetched.append(url)
        n = len(fetched)
        return f'<a href="/job/Berlin-Werkstudent-{n}/10{n}/">Werkstudent {n}</a>'
    monkeypatch.setattr(sources, "get_text", fake)
    jobs = sources.fetch_jobs(company("html", url="https://jobs.acme.com/search/?q={search}",
                                      link_pattern=r"/job/[^/]+/\d+/?$", search=["Working Student", "Praktikum"]))
    assert fetched == ["https://jobs.acme.com/search/?q=Working%20Student", "https://jobs.acme.com/search/?q=Praktikum"]
    assert [j.title for j in jobs] == ["Werkstudent 1", "Werkstudent 2"]


def test_phenom_later_pages_keep_the_word(monkeypatch):
    import json
    import re
    asked = []

    def page(url, **_):
        asked.append(url)
        start = int(re.search(r"from=(\d+)", url).group(1)) if "from=" in url else 0
        total = 900 if "s=1" in url or ("forgets" in url and start) else 25
        jobs = [{"jobId": f"{total}-{n}", "title": f"Werkstudent {n}", "location": "Bonn"} for n in range(start, min(start + 10, total))]
        return '"eagerLoadRefineSearch":' + json.dumps({"totalHits": total, "data": {"jobs": jobs}})

    monkeypatch.setattr(sources, "get_text", page)
    jobs = sources.fetch_jobs(company("phenom", url="https://a", search="Werkstudent"))
    assert len(jobs) == 25 and len(asked) == 3 and not any("s=1" in u for u in asked) and not jobs.gaps
    jobs = sources.fetch_jobs(company("phenom", url="https://forgets", search="Werkstudent"))
    assert len(jobs) == 10 and "forgot the word" in jobs.gaps[0]


def test_detect_eightfold_and_phenom_pages(monkeypatch):
    pages = {
        "https://jobs.acme.com/": '<div id="pcsx-data">{&#34;domain&#34;: &#34;acme.com&#34;}</div>',
        "https://careers.beta.com/": '<script>phApp.x=1</script><a href="/global/en/job/1">x</a>'
                                     '<a href="https://careers.beta.com/global/en/c/it">y</a>',
    }
    monkeypatch.setattr(detect, "get_text", lambda url, headers=None: pages[url])
    assert detect.detect("https://jobs.acme.com/").options() == {
        "url": "https://jobs.acme.com", "domain": "acme.com", "location": "Germany"}
    assert detect.detect("https://careers.beta.com/").options() == {"url": "https://careers.beta.com/global/en"}


def test_only_one_watcher_at_a_time(tmp_path):
    from jobwatcher.cli import _single_instance
    first = _single_instance(tmp_path / "x.lock")
    assert first is not None
    assert _single_instance(tmp_path / "x.lock") is None
    first.close()
    again = _single_instance(tmp_path / "x.lock")
    assert again is not None
    again.close()


def test_remove_companies(tmp_path):
    from jobwatcher import cli
    path = write_config(tmp_path)
    path.write_text(path.read_text() + '\n[[company]]\nname = "Beta"\ntype = "lever"\nsite = "beta"\n'
                    '\n[[company]]\nname = "Gamma"\ntype = "lever"\nsite = "gamma"\n')
    assert cli.main(["-c", str(path), "remove", "beta", "Nope"]) == 1
    cfg = load(path)
    assert [c.name for c in cfg.companies] == ["Acme", "Gamma"]
    assert cfg.filters.exclude == ["intern"]   # other sections untouched


def test_export_matching_jobs(tmp_path, monkeypatch):
    from jobwatcher import cli
    path = write_config(tmp_path)
    cfg = load(path)
    store = Store(cfg.database)
    store.record("Acme", [Job("1", "Werkstudent Data", "u1", "Berlin", "2026-12-10", board_posted="2026-12-11",
                              updated="2026-12-13", indexed="2026-12-12"), Job("2", "Summer Intern", "u2", "Berlin")])
    store.close()
    out = tmp_path / "jobs.csv"
    assert cli.main(["-c", str(path), "export", str(out)]) == 0
    text = out.read_text(encoding="utf-8-sig")
    assert "Werkstudent Data" in text and "Summer Intern" not in text   # "intern" is excluded in this config
    assert text.splitlines()[0] == "Company;Title;Location;Link;First seen;Posted;Board posted;Updated;Indexed"
    assert text.splitlines()[1].endswith(";2026-12-10;2026-12-11;2026-12-13;2026-12-12")


def test_backoff_survives_between_check_runs(tmp_path):
    from jobwatcher.watcher import Backoff
    store = Store(tmp_path / "s.db")
    b = Backoff(store)
    b.failed("x"); b.failed("x")          # 2nd failure: rest 1 round
    again = Backoff(Store(tmp_path / "s.db"))   # a new run, like the next GitHub Actions job
    assert again.failures == {"x": 2} and not again.due("x") and again.due("x")
    again.succeeded("x")
    assert Backoff(Store(tmp_path / "s.db")).failures == {}


def test_no_desktop_alerts_on_ci(monkeypatch):
    from jobwatcher import notify
    monkeypatch.setenv("CI", "true")
    assert notify.build({"desktop": {"enabled": True}}) == []
    monkeypatch.delenv("CI")
    monkeypatch.setenv("JOBWATCHER_NO_DESKTOP", "1")
    assert notify.build({"desktop": {"enabled": True}}) == []


# --- verification and reports --------------------------------------------------------

def test_verify_company_checks_germany_and_link(monkeypatch):
    from jobwatcher import report
    germany = Filters(locations=["germany", "berlin"])
    c = Company("Acme", "lever", {"site": "a"}, Filters(include=["werkstud*"], locations=["germany", "berlin"]))
    monkeypatch.setattr(report, "fetch_jobs", lambda c: [Job("1", "Engineer", "u1", "Paris, France")])
    assert "none of its 1 jobs is in Europe" in report.verify_company(c, germany).problem

    jobs = [Job("1", "Engineer", "u1", "Berlin, Germany"), Job("2", "Werkstudent IT", "u2", "Berlin")]
    monkeypatch.setattr(report, "fetch_jobs", lambda c: jobs)
    opened = []
    def fake_request(url, timeout=30):
        opened.append(url)
        raise sources.FetchError(f"HTTP 404 from {url}")
    monkeypatch.setattr(report, "request", fake_request)
    v = report.verify_company(c, germany)
    assert opened == ["u2", "u1"]                 # the student job first, then others
    assert "job links do not open: HTTP 404" in v.problem

    monkeypatch.setattr(report, "request", lambda url, timeout=30: (_ for _ in ()).throw(
        sources.FetchError(f"HTTP 403 from {url}")))
    v = report.verify_company(c, germany)
    assert v.ok and v.matching == 1 and v.in_germany == 2 and "403" in v.link_note


def test_run_summary_lists_new_jobs_and_errors():
    from jobwatcher.report import run_summary
    from jobwatcher.watcher import CheckResult
    r = CheckResult(alerted={"Acme": [Job("1", "Werkstudent | Data", "https://a/1", "Berlin")]},
                    failed={"Beta": "HTTP 403 from https://b"}, skipped=["Gamma"])
    md = run_summary(r, 3)
    assert "[Werkstudent / Data](https://a/1) (Berlin)" in md
    assert "| Beta | HTTP 403 from https://b |" in md and "Gamma" in md


# --- discover ----------------------------------------------------------------------------

def test_discover_slugs():
    from jobwatcher.discover import slugs
    assert slugs("Würth Elektronik GmbH", "greenhouse") == [
        "wurthelektronik", "wurth-elektronik", "wuerthelektronik", "wuerth-elektronik"]
    assert slugs("Ørsted", "greenhouse") == ["orsted"]                          # was "rsted"
    assert slugs("Co-op Group", "greenhouse") == ["coop"]                       # was "op", another company
    assert slugs("Rohde & Schwarz", "lever") == ["rohdeandschwarz", "rohde-and-schwarz"]
    assert slugs("Deutsche Börse", "smartrecruiters")[0] == "DeutscheBorse"
    assert slugs("Trade Republic", "personio") == ["traderepublic", "trade-republic", "trade-republic-gmbh"]


def test_discover_keeps_boards_with_german_jobs(monkeypatch):
    from jobwatcher import discover as d
    boards = {
        ("greenhouse", "acme"): [Job("1", "Werkstudent", "u", "Berlin, Germany")],
        ("greenhouse", "globex"): [Job("2", "Engineer", "u", "Paris, France")],     # exists, no German jobs
        ("ashby", "globex"): [Job("3", "Praktikum", "u", "München")],
        ("personio", "initech"): [Job("4", "Thesis", "u", "")],                     # no locations given
    }
    def fake_fetch(c):
        key = (c.type, next(iter(c.options.values())))
        if key not in boards:
            raise sources.FetchError("HTTP 404")
        return boards[key]
    monkeypatch.setattr(d, "fetch_jobs", fake_fetch)
    monkeypatch.setattr(d, "board_owner", lambda platform, slug, region="": slug)
    f = Filters(include=["werkstud*", "praktikum", "thesis"], locations=["germany", "münchen", "berlin"])
    hits = {h.name: h for h in d.discover(["Acme", "Globex", "Initech", "Nobody"], f, progress=lambda *_: None)}
    assert set(hits) == {"Acme", "Globex", "Initech"}
    assert (hits["Globex"].platform, hits["Globex"].students) == ("ashby", 1)
    assert hits["Initech"].line() == "Initech | initech | personio"


def test_exact_location_keywords():
    f = Filters(locations=["germany", "=remote", "=remote / hybrid"])
    assert f.matches(Job("1", "x", "u", "Remote"))
    assert f.matches(Job("2", "x", "u", " remote/hybrid "))
    assert not f.matches(Job("3", "x", "u", "Remote - US"))
    assert not f.matches(Job("4", "x", "u", "Remote (US)"))


def test_verify_tolerates_one_closed_job(monkeypatch):
    from jobwatcher import report
    c = Company("Acme", "lever", {"site": "a"}, Filters(locations=["berlin"]))
    monkeypatch.setattr(report, "fetch_jobs", lambda c: [Job("1", "A", "dead", "Berlin"), Job("2", "B", "live", "Berlin")])
    monkeypatch.setattr(report, "request", lambda url, timeout=30: (_ for _ in ()).throw(
        sources.FetchError(f"HTTP 404 from {url}")) if url == "dead" else b"ok")
    v = report.verify_company(c, Filters(locations=["germany"]))
    assert v.ok and v.link == "live"


def test_company_without_location_rule_is_not_rejected(monkeypatch):
    from jobwatcher import report
    c = Company("Cargo", "personio", {"account": "c"}, Filters(locations=[]))
    monkeypatch.setattr(report, "fetch_jobs", lambda c: [Job("1", "Werkstudent", "u", "Cargo GmbH")])
    monkeypatch.setattr(report, "request", lambda url, timeout=30: b"ok")
    assert report.verify_company(c, Filters(locations=["germany"])).ok


# --- the real config.toml: multilingual student titles and European locations -----------

STUDENT_TITLES = [
    "Werkstudent:in Data (m/w/d)", "Werkstudierende Einkauf", "Pflichtpraktikum Marketing", "Praktikant*in Controlling",
    "Ferialpraktikum Technik", "Diplomarbeit: Batteriealterung", "Semesterarbeit Robotik",
    "Studentische Hilfskraft (HiWi)", "Masterthesis AI", "Bachelor Thesis", "Working Student Sales",
    "Summer Intern 2027", "Internship – Finance", "Stage de fin d'études - Data",
    "Stagiaire Contrôle de gestion (H/F)", "Stage / Alternance - Data", "Stage apprentissage automatique", "Job étudiant", "Tirocinio Marketing",
    "Stagista Ufficio Acquisti", "Tesi di laurea in ingegneria", "Prácticas en Finanzas", "Becario/a IT",
    "Estágio em Engenharia", "Afstudeerstage Data Science", "Stagiair Marketing", "Stażysta ds. finansów",
    "Praktyki letnie", "Exjobb: Machine Learning", "Examensarbete inom AI", "Studentermedhjælper til IT",
    "Harjoittelija, talous", "Diplomityö: robotiikka", "Gyakornok - Marketing", "Summer Analyst Program",
    "Industrial Placement Year 2027", "Student Assistant", "Thesis student",
]
NOT_STUDENT_TITLES = [
    "International Sales Manager", "Internal Auditor", "Duales Studium BWL", "Ausbildung Industriekaufmann",
    "Schülerpraktikum", "Early Stage Investor", "Stage Manager", "Student Recruitment Manager",
    "Senior Data Engineer", "Lehrling Elektrotechnik", "Apprentice Engineer", "Clinical Stage Lead",
    "Dualer Student Informatik", "Specialist Finance", "Alternance - Chargé de projet", "Apprenti développeur (H/F)",
]
EUROPE = ["München, Bayern", "Regensburg, BY, DE", "Oberhausen, NRW, DE", "Berlin, DEU", "Wien, Österreich", "Zürich, Switzerland",
          "Genève", "Amsterdam, Netherlands", "Paris, France", "Milano, Italia", "Madrid, Spain", "Kraków, Polska",
          "Praha, Česko", "Stockholm, Sverige", "København", "Remote", "Remote - EU", "Europe",
          "Lisboa, Portugal", "Bucharest, RO", "Porto, Portugal", "Athens, Greece", "Hannover"]
NOT_EUROPE = ["Wilmington, DE", "Newark, DE, US", "Long Island, NY", "Porto Alegre, Brazil", "Athens, GA",
              "Naples, FL", "Remote - US", "Bengaluru, India", "London, UK", "Hanover, NH", "New York, NY",
              # Employers' German sites name the country in German (owner's report, 2026-12-21: Mercedes-Benz).
              "San Jose, Vereinigte Staaten von Amerika", "Sunnyvale, Kalifornien", "Toronto, Kanada", "Pune, Indien",
              "Peking, Volksrepublik China", "Seoul, Südkorea", "Tuscaloosa, Alabama", "Ciudad de México, México, Estados Unidos Mexicanos"]


def test_real_config_filters(monkeypatch):
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "test")
    from dataclasses import replace
    f = replace(load(Path(__file__).parent.parent / "config.toml").filters, only_field=False)   # student words only
    assert [t for t in STUDENT_TITLES if not f.matches(Job("x", t, "u", "Berlin"))] == []      # a French title without a place counts as abroad
    assert [t for t in NOT_STUDENT_TITLES if f.matches(Job("x", t, "u"))] == []
    # Still recognised as Europe (all of Europe comes back with abroad = []) ...
    assert [l for l in EUROPE if not f.location_ok(l)] == []
    # ... but for now on-site jobs outside Germany are dropped, remote ones kept (owner's choice, 2026-12-19).
    abroad_only = [l for l in EUROPE if not f._home.search(fold(l)) and f._abroad.search(fold(l))
                   and not f._remote.search(fold(l))]
    assert abroad_only and not any(f.matches(Job("x", "Werkstudent", "u", l)) for l in abroad_only)
    assert all(f.matches(Job("x", "Werkstudent (remote)", "u", l)) for l in abroad_only)
    assert [l for l in NOT_EUROPE if f.matches(Job("x", "Werkstudent", "u", l))] == []


def test_fold_accents():
    from jobwatcher.config import fold
    assert fold("München Prácticas Stażysta Ørsted Straße Œuvre Łódź") == "munchen practicas stazysta orsted strasse oeuvre lodz"


def test_companies_markdown_links():
    from jobwatcher.report import Verified, careers_link, companies_markdown
    cs = [Company("Acme", "greenhouse", {"board": "acme"}, Filters()),
          Company("Beta", "html", {"url": "https://b.com/search/?q={search}"}, Filters()),
          Company("Gamma", "personio", {"account": "gamma", "domain": "jobs.personio.com"}, Filters()),
          Company("Delta", "lever", {"site": "d", "region": "eu"}, Filters(), enabled=False)]
    assert careers_link(cs[1]) == "https://b.com/search/?q=Werkstudent"
    assert careers_link(cs[2]) == "https://gamma.jobs.personio.com"
    assert careers_link(cs[3]) == "https://jobs.eu.lever.co/d"
    md = companies_markdown(cs, {"Acme": Verified("Acme", jobs=5, in_germany=3, matching=1),
                                 "Beta": Verified("Beta", problem="HTTP 404 | x")})
    assert "| Acme | greenhouse | [job-boards.greenhouse.io/acme](https://job-boards.greenhouse.io/acme) | 5 | 3 | 1 | OK |" in md
    assert "PROBLEM: HTTP 404 / x" in md and "| Delta | lever |" in md and "paused" in md


def test_dropped_connection_becomes_fetch_error(monkeypatch):
    from jobwatcher import http
    calls = []
    def reset(req, timeout):
        calls.append(1)
        raise ConnectionResetError(10054, "forcibly closed")
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "_open", reset)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    with pytest.raises(http.FetchError, match="Connection to https://x failed: ConnectionResetError"):
        http.request("https://x")
    assert len(calls) == 2   # retried once


def test_dropped_connection_retry_can_succeed(monkeypatch):
    import io
    from jobwatcher import http
    calls = []
    def flaky(req, timeout):
        calls.append(1)
        if len(calls) == 1:
            raise http.http.client.RemoteDisconnected("closed")
        return io.BytesIO(b"fine")
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "_open", flaky)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    assert http.request("https://x") == b"fine"


def test_workday_hosts_get_openssl_standard_ciphers():
    from jobwatcher import http
    ctx = http._context_for("acme.wd3.myworkdayjobs.com")
    assert ctx is not None and len(ctx.get_ciphers()) > len(__import__("ssl").create_default_context().get_ciphers())
    assert ctx.verify_mode == __import__("ssl").CERT_REQUIRED   # certificates still checked
    assert http._context_for("boards-api.greenhouse.io") is None   # every other site: Python's default


def test_workday_sites_share_one_slow_lane(monkeypatch):
    from jobwatcher import http
    clock = [100.0]
    waits = []
    monkeypatch.setattr(http, "MIN_GAP", 2.0)
    monkeypatch.setattr(http, "_last_request", {})
    monkeypatch.setattr(http.time, "monotonic", lambda: clock[0])
    def fake_sleep(s):
        waits.append(round(s, 2)); clock[0] += s
    monkeypatch.setattr(http.time, "sleep", fake_sleep)
    http._wait_turn("db.wd3.myworkdayjobs.com")
    http._wait_turn("accenture.wd103.myworkdayjobs.com")   # another company, same Workday lane: waits 15 s
    http._wait_turn("acme.jobs.personio.de")
    http._wait_turn("beta.jobs.personio.de")                # shared Personio lane: waits 2 s
    http._wait_turn("boards-api.greenhouse.io")              # its own lane: no wait
    assert waits == [15.0, 2.0]


def test_changed_settings_record_silently(tmp_path, monkeypatch):
    cfg = load(write_config(tmp_path))
    store = Store(cfg.database)
    rec = Recorder()
    listing = [Job("1", "Engineer", "u1")]
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: list(listing))
    check_once(cfg, store, [rec])                       # first check: silent
    cfg.companies[0].options["search"] = ["Werkstudent"]  # settings change, e.g. new search words
    listing += [Job("2", "Werkstudent A", "u2"), Job("3", "Werkstudent B", "u3")]
    result = check_once(cfg, store, [rec])
    assert rec.sent == [] and result.baselined == {"Acme": 3}   # no flood of "new" jobs
    listing.append(Job("4", "Werkstudent C", "u4"))
    check_once(cfg, store, [rec])
    assert rec.sent == [("Acme", [Job("4", "Werkstudent C", "u4")])]   # alerts resume
    store.close()


def test_old_database_is_upgraded(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE companies (name TEXT PRIMARY KEY, baselined_at TEXT NOT NULL);"
                      "INSERT INTO companies VALUES ('Acme', '2026-12-14');")
    con.commit(); con.close()
    store = Store(db)
    assert store.is_baselined("Acme") and not store.is_baselined("Acme", "abc")   # unknown settings: re-record once
    store.mark_baselined("Acme", "abc")
    assert store.is_baselined("Acme", "abc")
    store.close()


def test_request_stats_count_per_site_and_refusals(monkeypatch):
    import io
    import urllib.error
    from jobwatcher import http
    from jobwatcher.report import run_summary
    from jobwatcher.watcher import CheckResult
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "SHARED_LANES", {".myworkdayjobs.com": ("workday", 0.0)})
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    http.reset_stats()
    def fake(req, timeout, **kw):
        if "blocked" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)
        return io.BytesIO(b"{}")
    monkeypatch.setattr(http, "_open", fake)
    http.get_json("https://a.myworkdayjobs.com/x"); http.get_json("https://b.myworkdayjobs.com/x")
    with pytest.raises(http.FetchError):
        http.get_json("https://blocked.example/x")
    requests, refusals = http.stats()
    assert requests == {"workday": 2, "blocked.example": 1} and refusals == {"blocked.example": {403: 1}}
    md = run_summary(CheckResult(), 1)
    assert "3 requests to 2 sites" in md and "blocked.example 1x HTTP 403" in md
    http.reset_stats()


def test_site_asking_for_long_pause_is_left_alone(monkeypatch):
    import urllib.error
    from jobwatcher import http
    calls = []
    def limited(req, timeout):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {"Retry-After": "83853"}, None)
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "_open", limited)
    slept = []
    monkeypatch.setattr(http.time, "sleep", slept.append)
    http.reset_stats()
    with pytest.raises(http.FetchError, match="pause of 23.3 h"):
        http.get_json("https://apply.workable.com/api/a")
    with pytest.raises(http.FetchError, match="asked for a pause earlier"):
        http.get_json("https://apply.workable.com/api/b")
    assert len(calls) == 1 and slept == []          # asked once, no waiting, no second request
    assert http.paused_sites() == ["apply.workable.com"]
    http.reset_stats()


def test_rss_feed(monkeypatch):
    feed = b"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>
      <item><title><![CDATA[Werkstudent Analytics (m/w/d) (Berlin, DE, 10557)]]></title>
        <link>https://jobs.k.de/job/Berlin-Werkstudent/123/</link><guid>https://jobs.k.de/job/Berlin-Werkstudent/123/</guid>
        <pubDate>Mon, 14 Dec 2026 10:00:00 GMT</pubDate></item>
      <item><title>Praktikum Audit (Wien, AT)</title><link>https://jobs.k.de/job/x/124/</link></item>
    </channel></rss>"""
    empty = b"<rss><channel><item><title>No jobs currently available</title><link>https://x</link><guid>0</guid></item></channel></rss>"
    urls = []
    def fake(url):
        urls.append(url)
        return feed if "Werkstudent" in url else empty
    monkeypatch.setattr(sources, "request", fake)
    jobs = sources.fetch_jobs(company("rss", url="https://jobs.k.de/services/rss/job/?keywords=({search})",
                                      search=["Werkstudent", "Working Student"]))
    assert urls == ["https://jobs.k.de/services/rss/job/?keywords=(Werkstudent)",
                    "https://jobs.k.de/services/rss/job/?keywords=(Working%20Student)"]
    assert [(j.title, j.location) for j in jobs] == [("Werkstudent Analytics (m/w/d)", "Berlin, Germany"),
                                                     ("Praktikum Audit", "Wien, Austria")]
    from jobwatcher.report import careers_link
    c = company("rss", url="https://jobs.k.de/services/rss/job/?keywords=({search})")
    assert careers_link(c) == "https://jobs.k.de/search/?q=Werkstudent"


def test_rss_german_state_codes():
    xml = b"""<rss><channel>
      <item><title>Werkstudent A (Schierling, BY)</title><link>https://x/1</link></item>
      <item><title>Intern B (Shanghai, SH)</title><link>https://x/2</link></item>
      <item><title>Intern C (Kearney, NE)</title><link>https://x/3</link></item></channel></rss>"""
    assert [j.location for j in sources.rss_jobs(xml)] == ["Schierling, Germany", "Shanghai, SH", "Kearney, NE"]


def test_append_company_never_duplicates(tmp_path):
    from jobwatcher.cli import _append_company
    path = write_config(tmp_path)
    assert _append_company(path, "Beta", "lever", {"site": "beta"})
    assert not _append_company(path, "beta", "lever", {"site": "beta"})   # same name, any case: skipped
    assert [c.name for c in load(path).companies] == ["Acme", "Beta"]


def test_unknown_small_towns_are_kept(monkeypatch):
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "test")
    f = load(Path(__file__).parent.parent / "config.toml").filters
    for town in ["Weiterstadt", "Schönaich", "Lohr am Main", "Neubiberg / Remote", "Bietigheim-Bissingen"]:
        assert f.matches(Job("x", "Werkstudent Data", "u", town)), town
    for place in ["Gurgaon, HR, India", "Toronto, ON", "Austin, TX", "Remote - US", "Shenzhen"]:
        assert not f.matches(Job("x", "Werkstudent Data", "u", place)), place


def test_outside_list_only_applies_when_set():
    strict = Filters(locations=["germany"])
    lenient = Filters(locations=["germany"], outside=["usa"])
    town = Job("x", "x", "u", "Kleinstdorf")
    assert not strict.matches(town) and strict.matches(Job("x", "x", "u", "Weiterstadt")) and lenient.matches(town)
    assert not lenient.matches(Job("x", "x", "u", "Denver, USA"))
    assert lenient.matches(Job("x", "x", "u", "Berlin, Germany; Denver, USA"))   # Europe wins


def test_board_without_student_jobs_today_is_accepted(monkeypatch):
    from jobwatcher import report
    c = Company("Acme", "smartrecruiters", {"company": "Acme", "search": ["Werkstudent"]}, Filters())
    monkeypatch.setattr(report, "fetch_jobs", lambda c: [])
    monkeypatch.setattr(report, "get_json", lambda url: {"totalFound": 12})
    v = report.verify_company(c, Filters(locations=["germany"]))
    assert v.ok and "no student jobs" in v.link_note
    monkeypatch.setattr(report, "get_json", lambda url: {"totalFound": 0})   # unknown id: still rejected
    assert "found 0 jobs" in report.verify_company(c, Filters()).problem
    html = Company("H", "html", {"url": "https://h/{search}", "search": ["x"]}, Filters())
    assert "found 0 jobs" in report.verify_company(html, Filters()).problem   # html stays strict


def test_embedded_liebherr_city_and_link(monkeypatch):
    page = '{"jobs":[{"jobId":"42","title":"Werkstudent IT","city":{"label":"Rostock"},"jobDetailPageUrl":"/jobs/42"}]}'
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    job, = sources.fetch_jobs(company("embedded", url="https://example.org/de/jobs"))
    assert job == Job("42", "Werkstudent IT", "https://example.org/jobs/42", "Rostock")


def test_embedded_msg_position_and_publication_url(monkeypatch):
    page = ('{"companies":[{"displayName":"msg"}],"results":[{"position":"Werkstudent AI (all genders)",'
            '"jobPublicationUrl":"https://jobs.example.org/de/jobs/171/werkstudent-ai",'
            '"locations":[{"displayName":"Berlin"},{"displayName":"Hamburg"}]}]}')
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    job, = sources.fetch_jobs(company("embedded", url="https://example.org/list", json_key="results"))
    url = "https://jobs.example.org/de/jobs/171/werkstudent-ai"
    assert job == Job(url, "Werkstudent AI (all genders)", url, "Berlin; Hamburg")


def test_embedded_json_jobs(monkeypatch):
    import json as _j
    def page(items):   # like Next.js flight data: JSON inside an escaped string
        inner = _j.dumps({"jobs": items}).replace('"', '\\"')
        return f'<script>self.__next_f.push([1,"{inner}"])</script>'
    p1 = [{"id": "1", "title": "Working Student A", "url": "/en/jobs/1/a/", "locations": "Walldorf, Germany"},
          {"id": "2", "title": "Intern B", "url": "/en/jobs/2/b/", "locations": "Austin, TX"}]
    p2 = [{"id": "3", "title": "Werkstudent C", "url": "/en/jobs/3/c/", "locations": ["Berlin, Germany", "Remote"]}]
    fetched = []
    def fake(url):
        fetched.append(url)
        return page(p1) if "page=" not in url else page(p2) if url.endswith("page=2") else page([])
    monkeypatch.setattr(sources, "get_text", fake)
    jobs = sources.fetch_jobs(company("embedded", url="https://jobs.x.com/en/jobs/?search={search}",
                                      page_param="page", search=["working student"]))
    assert fetched == ["https://jobs.x.com/en/jobs/?search=working%20student",
                       "https://jobs.x.com/en/jobs/?search=working%20student&page=2",
                       "https://jobs.x.com/en/jobs/?search=working%20student&page=3"]
    assert [(j.id, j.url, j.location) for j in jobs] == [
        ("1", "https://jobs.x.com/en/jobs/1/a/", "Walldorf, Germany"),
        ("2", "https://jobs.x.com/en/jobs/2/b/", "Austin, TX"),
        ("3", "https://jobs.x.com/en/jobs/3/c/", "Berlin, Germany; Remote")]


def test_verify_reports_broken_careers_page(monkeypatch):
    from jobwatcher import report
    c = Company("Acme", "greenhouse", {"board": "acme"}, Filters())
    monkeypatch.setattr(report, "fetch_jobs", lambda c: [Job("1", "Werkstudent", "https://job/1", "Berlin")])
    def fake_request(url, timeout=30):
        if "job-boards.greenhouse.io" in url:
            raise sources.FetchError(f"HTTP 404 from {url}")
        return b"ok"
    monkeypatch.setattr(report, "request", fake_request)
    v = report.verify_company(c, Filters())
    assert "careers page does not open: HTTP 404" in v.problem


# --- efficiency: heavy platforms checked less often, light health check -------------------

def test_heavy_platforms_are_checked_less_often(tmp_path, monkeypatch):
    from jobwatcher.watcher import is_due
    path = tmp_path / "c.toml"
    path.write_text('[settings]\ninterval_minutes = 15\ncheck_every_minutes = { workday = 60 }\n'
                    '[[company]]\nname = "W"\ntype = "workday"\nurl = "https://w.wd3.myworkdayjobs.com/Ext"\n'
                    '[[company]]\nname = "G"\ntype = "greenhouse"\nboard = "g"\n', encoding="utf-8")
    cfg = load(path)
    w, g = cfg.companies
    now = 100_000.0
    assert is_due(w, cfg, None, now)                    # never checked: due
    assert not is_due(w, cfg, now - 20 * 60, now)       # 20 min ago: not due yet
    assert is_due(w, cfg, now - 55 * 60, now)           # ~an hour ago (half-round slack): due
    assert is_due(g, cfg, now - 60, now)                # normal platforms: every round


def test_check_skips_companies_not_due(tmp_path, monkeypatch):
    path = write_config(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("[filters]", "check_every_minutes = { greenhouse = 60 }\n[filters]"),
                    encoding="utf-8")
    cfg = load(path)
    store = Store(cfg.database)
    calls = []
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: calls.append(c.name) or [Job("1", "x", "u")])
    check_once(cfg, store, [])
    check_once(cfg, store, [])                    # right after: an hourly company is not due
    assert calls == ["Acme"] or len(calls) == 1
    check_once(cfg, store, [], force_all=True)    # --all checks it anyway
    assert len(calls) == 2
    store.close()


def test_quick_health_check_uses_saved_links(monkeypatch):
    from jobwatcher import report
    opened = []
    monkeypatch.setattr(report, "request", lambda url, timeout=30: opened.append(url) or b"ok")
    c = Company("Acme", "greenhouse", {"board": "acme"}, Filters())
    saved = [("2026-12-15", "Acme", Job("1", "Werkstudent", "https://job/1"))]
    v = report.quick_verify(c, saved, {})
    assert v.ok and opened == ["https://job/1", "https://job-boards.greenhouse.io/acme"]
    failing = report.quick_verify(c, saved, {"Acme": "last checks failed (3x in a row)"})
    assert "3x in a row" in failing.problem and len(opened) == 2   # no requests for a known failure


def test_quick_health_check_keeps_to_its_time_limit_and_spares_workday(monkeypatch):
    from jobwatcher import report
    opened = []
    monkeypatch.setattr(report, "request", lambda url, timeout=30: opened.append(url) or b"ok")
    saved = [("2026-12-15", "Acme", Job("1", "Werkstudent", "https://job-boards.greenhouse.io/acme/jobs/1"))]
    gh = Company("Acme", "greenhouse", {"board": "acme"}, Filters())
    v = report.quick_verify(gh, saved, {})
    assert v.ok and opened == ["https://job-boards.greenhouse.io/acme/jobs/1"]   # same site: one request
    late = report.quick_verify(gh, saved, {}, deadline=0)
    assert late.ok and "time limit" in late.unchecked and len(opened) == 1
    wd = Company("Big", "workday", {"url": "https://big.wd3.myworkdayjobs.com/Careers"}, Filters())
    w = report.quick_verify(wd, saved, {})
    assert w.ok and "Workday" in w.unchecked and len(opened) == 1
    md = report.companies_markdown([gh], {"Acme": late})
    assert "OK (not reached before the time limit" in md


def test_smartrecruiters_reads_only_newest_pages(monkeypatch):
    offsets = []
    def fake(url):
        offsets.append(int(url.split("offset=")[1].split("&")[0]))
        return {"totalFound": 5000, "content": [{"id": f"{offsets[-1]}-{i}", "name": "x", "location": {}} for i in range(100)]}
    monkeypatch.setattr(sources, "get_json", fake)
    jobs = sources.fetch_jobs(company("smartrecruiters", company="BoschGroup"))
    assert offsets == [0, 100, 200] and len(jobs) == 300


def test_search_terms_by_platform(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[settings]\nsearch_terms = ["A", "B", "C"]\nsearch_terms_by_type = { eightfold = ["A"] }\n'
                    '[[company]]\nname = "E"\ntype = "eightfold"\nurl = "https://e.eightfold.ai"\ndomain = "e.com"\n'
                    '[[company]]\nname = "P"\ntype = "phenom"\nurl = "https://p.com/global/en"\n'
                    '[[company]]\nname = "W"\ntype = "workday"\nurl = "https://w.wd3.myworkdayjobs.com/Ext"\n', encoding="utf-8")
    e, p, w = load(path).companies
    assert e.options["search"] == ["A"] and p.options["search"] == ["A", "B", "C"]
    assert "search" not in w.options   # Workday is read from its sitemap, not searched


def test_workflow_file_is_strictly_valid():
    """GitHub rejects a workflow with a duplicated key (e.g. two `if:`), which plain YAML parsers accept."""
    import yaml

    class Strict(yaml.SafeLoader):
        pass

    def no_duplicates(loader, node, deep=False):
        keys = [loader.construct_object(k, deep=deep) for k, _ in node.value]
        dupes = {k for k in keys if keys.count(k) > 1}
        assert not dupes, f"duplicate keys {dupes} at line {node.start_mark.line + 1}"
        return yaml.SafeLoader.construct_mapping(loader, node, deep)

    Strict.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, no_duplicates)
    workflow = Path(__file__).parent.parent / ".github" / "workflows" / "watch.yml"
    data = yaml.load(workflow.read_text(encoding="utf-8"), Loader=Strict)
    steps = data["jobs"]["check"]["steps"]
    names = [s.get("name") for s in steps]
    assert "Check the pause switch" in names and "Start the next run (fallback while the schedule is not firing)" in names


# --- alerts: one notification per job, each with its own link ------------------------------

class Pushes:
    def __init__(self):
        from jobwatcher.notify import PushStyle

        class Rec(PushStyle):
            name = "rec"
            def __init__(inner):
                inner.sent = []
            def push(inner, title, message, url):
                inner.sent.append((title, message, url))
        self.channel = Rec()


def test_each_job_gets_its_own_notification_and_link():
    ch = Pushes().channel
    sanofi = [Job("a", "Data Visualization Intern", "https://s/a", "Ghent, Belgium"),
              Job("b", "stage 6 mois automatisation", "https://s/b", "Marcy-l'Étoile, France")] + \
             [Job(f"c{i}", "alternance 12 mois support production", f"https://s/c{i}", "Aramon, France") for i in range(6)]
    ch.send("Sanofi", sanofi)
    assert [(t, u) for t, _, u in ch.sent] == [
        ("🧪 Internship · Sanofi", "https://s/a"),
        ("🧪 Internship · Sanofi", "https://s/b"),
        ("📌 Student job · Sanofi", "https://s/c0")]       # identical openings: one notification
    assert "6 openings" in ch.sent[2][1]


def test_identical_board_titles_at_two_employers_get_separate_alerts():
    ch = Pushes().channel
    ch.send("Board", [Job(company, "Werkstudent IT", company, "Berlin", employer=company)
                      for company in ("Alpha", "Beta")])
    assert [url for _, _, url in ch.sent] == ["Alpha", "Beta"]


def test_more_than_ten_jobs_still_list_every_link():
    ch = Pushes().channel
    jobs = [Job(str(i), f"Werkstudent {i}", f"https://j/{i}", "Berlin") for i in range(13)]
    ch.send("Acme", jobs)
    assert len(ch.sent) == 11                                  # 10 separate + 1 list
    assert [u for _, _, u in ch.sent[:10]] == [f"https://j/{i}" for i in range(10)]
    title, message, _ = ch.sent[10]
    assert title == "3 more new jobs at Acme"
    assert all(f"https://j/{i}" in message for i in (10, 11, 12))


def test_ntfy_list_is_markdown_with_a_link_per_job(monkeypatch):
    from jobwatcher import notify
    sent = []
    monkeypatch.setattr(notify, "post_json", lambda url, payload, headers=None: sent.append(payload))
    n = notify.Ntfy({"topic": "t"})
    n.push_list("2 more", [Job("1", "Intern [AI]", "https://j/1", "Berlin"), Job("2", "Thesis", "https://j/2")])
    assert sent[0]["markdown"] is True
    assert sent[0]["message"] == "- [Intern (AI)](https://j/1) (Berlin) · age unknown\n- [Thesis](https://j/2) · age unknown"


def test_link_text_location_becomes_the_location():
    page = ('<a href="/en/job/aramon/alt/2649/1">alternance 12 mois support Location: Aramon, France '
            'Category: Production</a>')
    [job] = sources.html_links("https://jobs.sanofi.com/en/search-jobs/x/2649/1", page, r"/job/")
    assert (job.title, job.location) == ("alternance 12 mois support", "Aramon, France")


def test_careers_url_override_and_fingerprint():
    from jobwatcher.report import careers_link
    a = Company("G", "greenhouse", {"board": "g"}, Filters())
    b = Company("G", "greenhouse", {"board": "g", "careers_url": "https://g.org/karriere"}, Filters())
    assert careers_link(b) == "https://g.org/karriere"
    assert a.fingerprint() == b.fingerprint()     # setting a link must not re-record the jobs


def test_workday_lane_stops_after_first_refusal(monkeypatch):
    import urllib.error
    from jobwatcher import http
    calls = []
    def refuse(req, timeout, **kw):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many", {}, None)
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "SHARED_LANES", {".myworkdayjobs.com": ("workday", 0.0)})
    monkeypatch.setattr(http, "_open", refuse)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    http.reset_stats()
    with pytest.raises(http.FetchError):
        http.post_json("https://a.wd3.myworkdayjobs.com/wday/cxs/a/x/jobs", {})
    with pytest.raises(http.FetchError, match="asked for a pause earlier"):
        http.post_json("https://b.wd3.myworkdayjobs.com/wday/cxs/b/x/jobs", {})
    assert len(calls) == 1          # no retries, and the other Workday company sends nothing
    http.reset_stats()


def test_failed_heavy_site_waits_its_interval(tmp_path, monkeypatch):
    path = write_config(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace("[filters]", "check_every_minutes = { greenhouse = 240 }\n[filters]"),
                    encoding="utf-8")
    cfg = load(path)
    store = Store(cfg.database)
    calls = []
    def failing(c):
        calls.append(c.name)
        raise sources.FetchError("HTTP 429")
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", failing)
    check_once(cfg, store, [])
    check_once(cfg, store, [])       # failed a moment ago: not tried again until its interval passes
    assert calls == ["Acme"]
    store.close()


# --- Federal Employment Agency source and the tech/AI/data field filter -------------------------

def test_arbeitsagentur_reader(monkeypatch):
    seen = []
    def fake(url, headers=None):
        seen.append((url, headers))
        return {"maxErgebnisse": 1, "ergebnisliste": [{
            "referenznummer": "10001-123-S", "stellenangebotsTitel": "Werkstudent Data Analytics (m/w/d)",
            "firma": "Beispiel GmbH", "hauptberuf": "Informatiker/in",
            "datumErsteVeroeffentlichung": "2026-12-15",
            "stellenlokationen": [{"adresse": {"ort": "München", "land": "DEUTSCHLAND"}}]}]}
    monkeypatch.setattr(sources, "get_json", fake)
    [job] = sources.fetch_jobs(company("arbeitsagentur", search=["Werkstudent"]))
    assert job.url == "https://www.arbeitsagentur.de/jobsuche/jobdetail/10001-123-S"
    assert (job.location, job.employer, job.category) == ("München, Germany", "Beispiel GmbH", "Informatiker/in")
    url, headers = seen[0]
    assert "veroeffentlichtseit=1" in url and "zeitarbeit=false" in url and headers == {"X-API-Key": "jobboerse-jobsuche"}


def test_field_and_avoid_filters():
    f = Filters(include=["werkstud*", "*praktikum*"], avoid=["produktion*", "maschinenbau*", "elektrotechnik*"],
                field=["software*", "ki", "data*", "datenanaly*", "informatik*"], only_field=True)
    keep = [Job("1", "Werkstudent Softwareentwicklung", "u"), Job("2", "Werkstudent Marketing mit KI", "u"),
            Job("3", "Werkstudent Datenanalyse in der Produktion", "u"),                 # data wins over production
            Job("4", "Werkstudent (m/w/d)", "u", category="Informatiker/in"),          # generic title: occupation counts
            Job("5", "Praktikum Vertrieb", "u", tags="Praktikum KI")]                  # found by an AI search
    drop = [Job("6", "Werkstudent Marketing", "u"), Job("7", "Werkstudent Produktion", "u"),
            Job("8", "Werkstudent Lager & Logistik", "u", category="Assistent/in - Informatik"),   # wrong occupation label
            Job("9", "Praktikum Elektrotechnik", "u")]
    assert [j.id for j in keep if not f.matches(j)] == []
    assert [j.id for j in drop if f.matches(j)] == []
    broad = Filters(include=["werkstud*"], avoid=["produktion*"], field=["data*"])   # company boards: no only_field
    assert broad.matches(Job("10", "Werkstudent Marketing", "u")) and not broad.matches(Job("11", "Werkstudent Produktion", "u"))


def test_alert_line_names_the_employer():
    from jobwatcher.notify import _line
    assert _line(Job("1", "Werkstudent IT", "u", "Berlin", employer="Acme GmbH")) == "Werkstudent IT – Acme GmbH (Berlin) · age unknown"


def test_add_many_skips_a_board_already_watched_under_another_name(tmp_path, monkeypatch):
    from jobwatcher import cli
    from jobwatcher import report as report_mod
    cfg = write_config(tmp_path)          # has Acme | greenhouse | board acme
    listing = tmp_path / "l.txt"
    listing.write_text("Acme Corporation | ACME | greenhouse\nBeta | beta | lever\n", encoding="utf-8")
    monkeypatch.setattr(report_mod, "fetch_jobs", lambda c: [Job("1", "Werkstudent", "u")])
    monkeypatch.setattr(report_mod, "request", lambda url, timeout=30: b"ok")
    assert cli.main(["-c", str(cfg), "add-many", str(listing)]) == 0
    assert [c.name for c in load(cfg).companies] == ["Acme", "Beta"]



def test_real_config_alerts_only_tech_ai_data(monkeypatch):
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "test")
    f = load(Path(__file__).parent.parent / "config.toml").filters
    assert f.only_field
    yes = ["Werkstudent Softwareentwicklung (m/w/d)", "Werkstudent Marketing Analytics", "Praktikum KI im Controlling",
           "Working Student Data Engineering", "Pflichtpraktikum IT-Support", "Masterarbeit Machine Learning",
           "Werkstudent Datenanalyse in der Produktion", "Stage Data Analyst (H/F)", "Werkstudent:in Business Intelligence"]
    no = ["Werkstudent Marketing", "Praktikum Einkauf", "Werkstudent Konstruktion", "Praktikum Elektrotechnik",
          "Werkstudent Produktion", "Werkstudent Vertrieb", "Abschlussarbeit Maschinenbau",
          # no cybersecurity, even when the title also mentions data or AI
          "Werkstudent Cyber Security", "Werkstudent (m/w/d) Informationssicherheit", "Praktikum IT-Sicherheit",
          "Working Student Cloud Security", "Werkstudent Cyber Defense", "Thesis: AI for Security Operations",
          "Werkstudent SOC Analyst", "Praktikum Penetration Testing"]
    assert [t for t in yes if not f.matches(Job("x", t, "u", "Berlin"))] == []
    assert [t for t in no if f.matches(Job("x", t, "u", "Berlin"))] == []


def test_arbeitnow_reader(monkeypatch):
    pages = []
    def fake(url):
        pages.append(url)
        return {"data": [{"slug": "werkstudent-data-acme-berlin-1", "title": "Werkstudent Data (m/w/d)",
                          "company_name": "Acme GmbH", "location": "Berlin", "remote": True,
                          "url": "https://www.arbeitnow.com/jobs/companies/acme/werkstudent-data-1",
                          "created_at": 1797332442}],
                "links": {"next": None}}
    monkeypatch.setattr(sources, "get_json", fake)
    [job] = sources.fetch_jobs(company("arbeitnow"))
    assert pages == ["https://www.arbeitnow.com/api/job-board-api?page=1"]   # stops when there is no next page
    assert (job.employer, job.location) == ("Acme GmbH", "Berlin, Remote") and job.board_posted.startswith("2026")
    assert job.posted == ""


def test_join_reader(monkeypatch):
    import json as _j
    def page(items):
        return f'<script>self.__next_f.push([1,{_j.dumps(_j.dumps({"items": items}))}])</script>'
    p1 = [{"id": 1, "title": "Werkstudent Data (m/w/d)", "idParam": "171-werkstudent-data",
           "city": {"cityName": "Berlin", "countryName": "Germany"}, "workplaceType": "HYBRID"}]
    fetched = []
    def fake(url):
        fetched.append(url)
        return page(p1)          # the same jobs on page 2 means there are no more pages
    monkeypatch.setattr(sources, "get_text", fake)
    [job] = sources.fetch_jobs(company("join", company="acme"))
    assert fetched == ["https://join.com/companies/acme", "https://join.com/companies/acme?page=2"]
    assert (job.url, job.location) == ("https://join.com/companies/acme/171-werkstudent-data", "Berlin, Germany")
    from jobwatcher import detect
    assert detect.from_url("https://join.com/companies/acme/171-werkstudent-data").options() == {"company": "acme"}


# --- location read from the job's own page when the source lists none ----------------------------

def test_page_location_from_label_json_ld_and_not_scripts(monkeypatch):
    pages = {
        "https://a/1": '<script>var x = self.location;</script><div>Location(s) Costa Mesa - California - United States of America</div>',
        "https://b/2": '<script type="application/ld+json">{"@type": "JobPosting", "jobLocation": {"@type": "Place", '
                       '"address": {"addressLocality": "Berlin", "addressCountry": "DE"}}}</script>',
        "https://c/3": '<script>location = "x";</script><p>No place mentioned</p>',
    }
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: pages[url])
    assert sources.page_location("https://a/1") == "Costa Mesa - California - United States of America"
    assert sources.page_location("https://b/2") == "Berlin, Germany"
    assert sources.page_location("https://c/3") == ""


def test_us_job_without_location_is_not_alerted(tmp_path, monkeypatch):
    cfg = load(write_config(tmp_path))
    cfg.companies[0].filters = Filters(locations=["germany", "berlin"], outside=["united states", "usa"])
    store = Store(cfg.database)
    rec = Recorder()
    listing = [Job("1", "Engineer", "u1")]
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: list(listing))
    check_once(cfg, store, [rec])                        # first check: silent
    listing += [Job("2", "Werkstudent A", "https://jobs/us"), Job("3", "Werkstudent B", "https://jobs/de"),
                Job("4", "Werkstudent C", "https://jobs/unknown")]
    places = {"https://jobs/us": "Costa Mesa - California - United States of America",
              "https://jobs/de": "Dortmund - Germany", "https://jobs/unknown": ""}
    monkeypatch.setattr("jobwatcher.watcher.page_location", lambda url: places[url])
    check_once(cfg, store, [rec])
    [(company, sent)] = rec.sent
    assert [(j.id, j.location) for j in sent] == [("3", "Dortmund - Germany"), ("4", "")]   # US dropped, unknown kept
    store.close()


def test_workday_new_job_gets_its_page_details(tmp_path, monkeypatch):
    cfg = load(write_config(tmp_path))
    c = cfg.companies[0]
    c.type, c.options = "workday", {"url": "https://w.wd3.myworkdayjobs.com/Ext"}
    c.filters = Filters(include=["werkstudent", "working student"], locations=["germany", "berlin"],
                        outside=["united states"])
    store = Store(cfg.database)
    rec = Recorder()
    listing = [Job("/job/A/Engineer_R1", "Engineer", "https://w/1", "A")]
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: list(listing))
    check_once(cfg, store, [rec])                        # first check: silent
    listing += [Job("/job/Berlin/Working-Student-Data_R2", "Working Student Data", "https://w/2", "Berlin"),
                Job("/job/Remote/Werkstudent-KI_R3", "Werkstudent KI", "https://w/3", "Remote"),
                Job("/job/Berlin/Sales-Manager_R4", "Sales Manager", "https://w/4", "Berlin")]
    pages = {"https://w/2": {"title": "Working Student (Data) (f/m/d)", "location": "Berlin, Germany", "posted": "2026-12-16"},
             "https://w/3": {"title": "Werkstudent KI", "location": "Austin, United States", "posted": "2026-12-16"}}
    opened = []
    def fake_page(url):
        opened.append(url)
        return pages[url]
    monkeypatch.setattr("jobwatcher.watcher.page_posting", fake_page)
    check_once(cfg, store, [rec])
    [(company, sent)] = rec.sent
    assert [(j.title, j.location) for j in sent] == [("Working Student (Data) (f/m/d)", "Berlin, Germany")]
    assert sorted(opened) == ["https://w/2", "https://w/3"]   # only new student jobs
    # A link loses letters like ü: "Knstliche Intelligenz" fails the field check, the page's title passes.
    listing.append(Job("/job/Berlin/Werkstudent-Knstliche-Intelligenz_R5", "Werkstudent Knstliche Intelligenz",
                       "https://w/5", "Berlin"))
    pages["https://w/5"] = {"title": "Werkstudent Künstliche Intelligenz", "location": "Berlin, Germany", "posted": ""}
    c.filters = Filters(include=["werkstudent", "working student"], locations=["germany", "berlin"],
                        outside=["united states"], field=["data", "kunstliche intelligenz"], only_field=True)
    check_once(cfg, store, [rec])
    assert [j.title for j in rec.sent[-1][1]] == ["Werkstudent Künstliche Intelligenz"]
    store.close()


def test_hr_jobs_and_company_names_do_not_pass_as_tech(monkeypatch):
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "test")
    cfg = load(Path(__file__).parent.parent / "config.toml")
    by_name = {c.name: c.filters for c in cfg.companies}
    sap, agency, conti = by_name["SAP"], by_name["Jobbörse Arbeitsagentur"], by_name["Continental"]
    def ok(f, title, **extra):
        return f.matches(Job("x", title, "u", "Berlin, Germany", **extra))
    assert not ok(conti, "Mandatory Internship – People and Culture Development / Learning Team")
    assert not ok(conti, "Werkstudent People & Culture Data Analytics")
    assert not ok(conti, "Werkstudent HR (m/w/d)") and ok(conti, "Praktikum HR Analytics")
    assert not ok(sap, "SAP iXp Intern - People & Culture Local Services")
    assert not ok(sap, "SAP iXp Intern - Marketing") and ok(sap, "SAP iXp Intern - Software Development")
    assert ok(conti, "Werkstudent SAP Basis")                      # SAP is a field word everywhere else
    assert not ok(agency, "Werkstudent Karosserieentwicklung", tags="Werkstudent KI")
    assert not ok(agency, "Werkstudent Entwicklung", tags="Werkstudent KI", category="Ingenieur/in - Fahrzeugtechnik")
    assert ok(agency, "Werkstudent Vertrieb", tags="Werkstudent KI", category="Kaufmann/-frau")


def _company(kind, **options):
    return Company(name="X", type=kind, options=options, filters=Filters())


def test_softgarden_reads_both_site_kinds(monkeypatch):
    row = ('<div class="matchContainer"><div class="matchElement matchHeadline"></div>'
           '<div class="matchElement" id="job_id_7"><a href="../job/7/Dev-?x=1&amp;l=de" target="_blank">Werkstudent R&amp;D</a>'
           '<span class="location-view-item">Burgwedel,</span><span class="location-view-item">Hamburg</span></div>'
           '<div class="matchElement" id="job_id_8"><a href="../job/8/B?l=de">Koch</a></div></div>')
    monkeypatch.setattr(sources, "get_text", lambda url: row)
    jobs = sources.softgarden(_company("softgarden", url="https://kind.softgarden.io"))
    assert [(j.id, j.title, j.url, j.location) for j in jobs] == [
        ("7", "Werkstudent R&D", "https://kind.softgarden.io/job/7", "Burgwedel; Hamburg"),
        ("8", "Koch", "https://kind.softgarden.io/job/8", "")]
    feed = {"dataFeedElement": [{"item": {"title": "Praktikum IT", "url": "https://k.de/jobs/55/Praktikum/",
            "datePosted": "2026-12-01", "jobLocation": {"address": {"addressLocality": "Hartmannsdorf", "addressCountry": "DE"}}}}]}
    monkeypatch.setattr(sources, "get_json", lambda url: feed)
    job = sources.softgarden(_company("softgarden", url="https://k.de"))[0]
    assert (job.id, job.location) == ("55", "Hartmannsdorf, Germany")
    monkeypatch.setattr(sources, "get_text", lambda url: "<html>moved</html>")
    with pytest.raises(sources.FetchError):
        sources.softgarden(_company("softgarden", url="https://kind.softgarden.io"))


def test_dvinci_onlyfy_and_beesite_readers(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url: [{"id": 6, "position": "Werkstudent IT",
        "jobPublicationURL": "https://b.dvinci-hr.com/de/jobs/6/x",
        "jobOpening": {"locations": [{"name": "Kiel", "country": {"name": "Deutschland"}}], "responsibleUser": {"email": "a@b.c"}}}])
    job = sources.dvinci(_company("dvinci", url="https://b.dvinci-hr.com"))[0]
    assert (job.title, job.location) == ("Werkstudent IT", "Kiel, Deutschland") and "a@b.c" not in repr(job)

    page = ('"jobsData\\":{\\"data\\":[{\\"id\\":1,\\"title\\":\\"Werkstudent\\",\\"cityName\\":\\"Kassel\\",'
            '\\"jobAdUrl\\":\\"https://g.onlyfy.jobs/job/a\\"}]')
    page = '{\\"data\\":[{\\"other\\":1}]}' + page
    monkeypatch.setattr(sources, "get_text", lambda url: page)
    job = sources.onlyfy(_company("onlyfy", url="https://g.onlyfy.jobs"))[0]
    assert (job.id, job.location, job.url) == ("1", "Kassel", "https://g.onlyfy.jobs/job/a")

    asked = []
    def search(url):
        asked.append(url)
        one = {"ID": "1", "PositionID": "MER1", "PositionTitle": "Werkstudent KI", "PositionURI": "https://m/1",
               "PositionLocation": [{"CityName": "Stuttgart", "CountryName": "Deutschland"}], "PublicationStartDate": "2026-12-15"}
        n = 100 if len(asked) == 1 else 1
        return {"SearchResult": {"SearchResultCountAll": 101, "SearchResultItems": [{"MatchedObjectDescriptor": one}] * n}}
    monkeypatch.setattr(sources, "get_json", search)
    jobs = sources.fetch_jobs(_company("beesite", url="https://api/search", codes=["19", "25"]))
    assert len(jobs) == 1 and jobs[0].location == "Stuttgart, Deutschland" and len(asked) == 2


def test_teamtailor_feed_has_locations():
    xml = (b'<rss xmlns:tt="https://teamtailor.com/locations"><channel><item><title>Intern</title><link>https://a/1</link>'
           b'<guid>g</guid><tt:locations><tt:location><tt:name>HQ</tt:name><tt:city>Stockholm</tt:city>'
           b'<tt:country>Sweden</tt:country></tt:location></tt:locations></item></channel></rss>')
    assert sources.rss_jobs(xml)[0].location == "Stockholm, Sweden"


def test_embedded_can_post_a_search(monkeypatch):
    sent = []
    def fake(url, payload=None, **kw):
        sent.append(payload)
        return b'{"jobs":[{"id":"GT1","title":"Werkstudent IT","url":"/job/GT1","location":"Heilbronn"}]}'
    monkeypatch.setattr(sources, "request", fake)
    job = sources.embedded(_company("embedded", url="https://s.de/api", payload='{"term":"{search}","page":1}', search=["Werkstudent"]))[0]
    assert sent == [{"term": "Werkstudent", "page": 1}] and job.url == "https://s.de/job/GT1"


def test_detects_german_job_systems():
    assert detect.from_url("https://kind.softgarden.io/de/vacancies").options() == {"url": "https://kind.softgarden.io"}
    assert detect.from_url("https://rath-gruppe.career.softgarden.de/").options() == {"url": "https://rath-gruppe.career.softgarden.de"}
    assert detect.from_url("https://boc.dvinci-hr.com/de/jobs").type == "dvinci"
    assert detect.from_url("https://gwh.onlyfy.jobs/de").type == "onlyfy"
    assert detect.from_url("https://acme.teamtailor.com/jobs").options() == {"url": "https://acme.teamtailor.com/jobs.rss"}
    assert detect.from_url("https://app.softgarden.io/login") is None


def test_old_jobs_sliding_into_a_capped_list_are_not_new():
    from datetime import datetime, timezone
    from jobwatcher.watcher import is_old_posting
    now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    feed, board = _company("rss", url="u"), _company("greenhouse", board="b")
    def job(posted):
        return Job("1", "Werkstudent", "u", posted=posted)
    assert is_old_posting(feed, job("Mon, 02 Nov 2026 02:00:00 GMT"), now)
    assert is_old_posting(feed, job("2026-10-01"), now) and is_old_posting(feed, job("2026-10-01T10:00:00.000Z"), now)
    assert not is_old_posting(feed, job("Mon, 14 Dec 2026 02:00:00 GMT"), now)
    assert not is_old_posting(feed, job(""), now) and not is_old_posting(feed, job("Posted today"), now)
    assert not is_old_posting(board, job("2026-10-01"), now)   # whole board is read: unseen means new


def test_place_prefers_city_and_spells_out_the_country():
    assert sources._place({"name": "Lager Anzing, Gewerbepark 1", "city": "Anzing", "country": "DE"}) == "Anzing, Germany"
    assert sources._place([{"name": "Berlin"}, {"city": "Paris", "country": "France"}]) == "Berlin; Paris, France"


def test_feed_with_a_bare_ampersand_is_still_read():
    xml = (b"<rss><channel><item><title>No jobs at MAN Truck & Bus</title><link>x</link><guid>0</guid></item>"
           b"<item><title>R&amp;D Intern (Munich, DE, 80992)</title><link>https://a/1?x=1&amp;y=2</link><guid>1</guid></item></channel></rss>")
    (job,) = sources.rss_jobs(xml)
    assert (job.title, job.location, job.url) == ("R&D Intern", "Munich, Germany", "https://a/1?x=1&y=2")


def test_board_name_guesses_ignore_the_legal_form():
    from jobwatcher.discover import slugs
    assert slugs("Otto Boge GmbH & Co. KG", "recruitee") == ["ottoboge", "otto-boge"]
    assert slugs("DEPRAG Schulz GmbH u. Co. KG", "join") == ["deprag-schulz", "depragschulz"]
    assert slugs("VEOLO UG (haftungsbeschränkt)", "join") == ["veolo"]
    assert slugs("Weber & Sohn GmbH", "join") == ["weber-and-sohn", "weberandsohn"]
    assert slugs("Waldfriede e. V.", "join") == ["waldfriede"]


def test_jobs_posted_again_long_after_the_first_copy_are_ghost_jobs(tmp_path):
    from datetime import datetime, timezone

    from jobwatcher.config import Company
    from jobwatcher.store import Store
    from jobwatcher.watcher import REPOST_MAX_DAYS, repost_age_days

    store = Store(tmp_path / "jobs.db")
    now = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
    company = Company(name="Acme", type="greenhouse", options={}, filters=Filters())
    store.record("Acme", [
        Job("1", "Werkstudent (w/m/d) IT-Systemadministration (IAM)", "u1", "Stuttgart, BW, Germany",
            "2026-07-20T13:44:40.828Z"),
        Job("2", "Working Student – Software Development", "u2", "St.Leon-Rot, Germany", "2026-12-14T15:13:28Z"),
        Job("3", "Praktikum Data Science", "u3", "Berlin, Germany", "2026-10-01T00:00:00Z"),
    ])
    again = Job("4", "Werkstudent (w/m/d) IT-Systemadministration (IAM)", "u4", "Stuttgart, BW, Germany")
    assert repost_age_days(store, company, again, {"4"}, now) >= REPOST_MAX_DAYS   # up since July: dropped
    copy = Job("5", "Copy of Working Student - Software Development", "u5", "St.Leon-Rot, Germany")
    assert repost_age_days(store, company, copy, {"5"}, now) < REPOST_MAX_DAYS     # 1 day: still alerted
    elsewhere = Job("6", "Praktikum Data Science", "u6", "München, Germany")
    assert repost_age_days(store, company, elsewhere, {"6"}, now) is None          # other city: another job
    brand_new = Job("7", "Praktikum KI", "u7", "Berlin, Germany")
    assert repost_age_days(store, company, brand_new, {"7"}, now) is None
    agency = Company(name="Acme", type="arbeitsagentur", options={}, filters=Filters())
    assert repost_age_days(store, agency, again, {"4"}, now) is None               # many employers share titles


def test_agency_copy_of_a_watched_employers_job_alerts_once(tmp_path):
    # Owner's report, 2026-12-17: Telefónica's own site alerted "Werkstudent Data Analytics (m/w/d)",
    # then the Agency's copy (its own id, employer named) alerted again.
    store = Store(tmp_path / "jobs.db")
    store.record("Telefonica Germany", [Job("https://jobs.telefonica.com/x/1466757433", "Werkstudent Data Analytics (m/w/d)",
                                            "u1", "München, Germany")])
    copy = Job("16470-44636055-1216-S", "Werkstudent Data Analytics (w/m/d)", "u2", "Teltow, Germany",
               employer="Telefónica Germany GmbH & Co. OHG")
    assert store.listed_by_employer("Jobbörse Arbeitsagentur", copy) == "Telefonica Germany"
    other = Job("1-S", "Werkstudent Data Analytics (m/w/d)", "u3", employer="Kleine Firma GmbH")
    assert store.listed_by_employer("Jobbörse Arbeitsagentur", other) is None    # same title, other employer
    assert store.listed_by_employer("Jobbörse Arbeitsagentur",
                                    Job("2-S", "Werkstudent Marketing", "u4", employer="Telefónica Germany")) is None
    assert store.listed_by_employer("Jobbörse Arbeitsagentur", Job("3-S", copy.title, "u5")) is None   # no employer
    # No employer, but a long, specific thesis title: the same job wherever it appears.
    thesis = "Masterarbeit – Modellierung und Optimierung zukünftiger Strommärkte"
    store.record("Forschungszentrum Jülich", [Job("j1", thesis, "u6")])
    assert store.listed_by_employer("hochschul-job.de", Job("h1", thesis.replace("–", "-"), "u7")) == "Forschungszentrum Jülich"
    store.close()


def test_the_same_job_on_two_watched_sites_alerts_once(tmp_path):
    # Owner's report, 2026-12-16: SAP's own site and SAP's SmartRecruiters board both alerted
    # "Working Student - Industry AI - Energy and Natural Resources" (same id 744000167450517).
    from jobwatcher.store import Store

    store = Store(tmp_path / "jobs.db")
    title = "Working Student (f/m/d) - Industry AI - Energy and Natural Resources"
    store.record("SAP IT Business Systeme", [Job("744000167450517", title, "u1", "Garching near Munich, Germany")])
    same = Job("744000167450517", title.replace(" - ", " – "), "u2", "Garching, Germany")
    assert store.seen_elsewhere("SAP", same) == "SAP IT Business Systeme"
    assert store.seen_elsewhere("SAP IT Business Systeme", same) is None              # its own board
    assert store.seen_elsewhere("SAP", Job("744000167450517", "Senior Architect", "u3")) is None  # id clash
    store.record("A", [Job("12", "Werkstudent Data", "u4")])
    assert store.seen_elsewhere("B", Job("12", "Werkstudent Data", "u5")) is None      # short ids aren't unique


def test_one_job_posted_twice_in_two_languages_alerts_once(tmp_path, monkeypatch):
    # Owner's report, 2026-12-16: SAP posted the same job in German and English (REF7918Q) 11 min apart.
    from jobwatcher.store import same_job_key
    de = "Werkstudent (f/m/d) – Software Developer | Customer Industry Solutions (CIS)"
    en = "Working Student (f/m/d) – Software Developer | Customer Industry Solutions (CIS)"
    assert same_job_key(de) == same_job_key(en)
    assert same_job_key("Praktikum Data Science (m/w/d)") == same_job_key("Internship Data Science (all genders)")
    assert same_job_key("Werkstudent Data") != same_job_key("Werkstudent Marketing")
    cfg = load(write_config(tmp_path))
    store = Store(cfg.database)
    rec = Recorder()
    listing = [Job("1", "Engineer", "u1")]
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: list(listing))
    check_once(cfg, store, [rec], force_all=True)                       # first check: saved silently
    listing.append(Job("744000167481639", en, "u2", "Walldorf, , Germany"))
    check_once(cfg, store, [rec], force_all=True)
    listing.append(Job("744000167484607", de, "u3", "Walldorf, , Germany"))
    result = check_once(cfg, store, [rec], force_all=True)
    assert [j.title for _, jobs in rec.sent for j in jobs] == [en]          # one alert, not two
    assert result.duplicates["Acme"][0][0].title == de
    store.close()


def test_alerts_say_kind_field_place_and_freshness_at_a_glance():
    from datetime import datetime, timezone

    from jobwatcher.alert_text import describe

    now = datetime(2026, 12, 15, 17, 45, tzinfo=timezone.utc)
    title, msg = describe("Bosch", Job("1", "Pflichtpraktikum Agile Softwareentwicklung & KI", "u",
                                       "Abstatt, Germany", "2026-12-15T15:10:06Z"), now=now)
    assert title == "🧪 Internship · Bosch"
    assert msg.splitlines() == [
        "Pflichtpraktikum Agile Softwareentwicklung & KI",
        "🤖 AI · 💻 Software",
        "📍 Abstatt, Germany · 🕒 posted 2 h ago (under 6 hours)",
        "⚠️ Mandatory internship: usually only if your degree requires one"]
    # A thesis inside an internship is a thesis; the Agency names the real employer.
    title, msg = describe("Jobbörse Arbeitsagentur", Job(
        "2", "Praktikum mit Masterarbeit Machine Learning (Summer 27)", "u", "Hamburg", "2026-12-14",
        employer="Otto Group", note="↻ Reposted: first copy went up 12 days ago"), openings=3, now=now)
    assert title == "🎓 Thesis · Otto Group"
    assert "🕒 posted yesterday" in msg and "🗓 Start: Summer 27" in msg and "👥 3 openings like this" in msg
    assert msg.endswith("↻ Reposted: first copy went up 12 days ago\nvia Jobbörse Arbeitsagentur")
    title, msg = describe("SAP", Job("3", "Copy of Working Student Data Engineering – hybrid", "u"), now=now)
    assert title == "💼 Werkstudent · SAP"
    assert msg.splitlines()[0] == "Working Student Data Engineering – hybrid"
    assert "🏠 remote/hybrid" in msg
    title, msg = describe("Sanofi", Job("4", "Stage 6 mois - Data Scientist IA générative", "u", "Lyon"), now=now)
    assert title.startswith("🧪 Internship") and "🤖 AI · 📊 Data" in msg and "⏳ 6 mois" in msg


def test_university_atom_feed_judged_by_department_when_the_title_is_generic():
    feed = b'''<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <id>tag:jobs.example.edu,2023:Vacancy/1</id>
    <published>2026-12-09T10:00:00+01:00</published>
    <link rel="alternate" type="text/html" href="https://jobs.example.edu/en/job-postings/1"/>
    <title>Studentische Besch\xc3\xa4ftigung mit 40
      Monatsstunden</title>
    <summary type="html">&lt;p&gt;Unterst\xc3\xbctzung bei Machine-Learning-Experimenten&lt;/p&gt;</summary>
    <author><name>Fakult\xc3\xa4t IV - Elektrotechnik und Informatik, Institut f\xc3\xbcr Softwaretechnik</name></author>
  </entry>
  <entry>
    <id>tag:jobs.example.edu,2023:Vacancy/2</id>
    <link rel="alternate" href="https://jobs.example.edu/en/job-postings/2"/>
    <title>Studentische Besch\xc3\xa4ftigung mit 80 Monatsstunden</title>
    <summary type="html">Betreuung von Versuchen zur Leistungselektronik</summary>
    <author><name>Fakult\xc3\xa4t IV - Elektrotechnik und Informatik, FG Leistungselektronik</name></author>
  </entry>
</feed>'''
    ml, power = sources.rss_jobs(feed)
    assert (ml.id, ml.url, ml.title) == ("Vacancy/1", "https://jobs.example.edu/en/job-postings/1",
                                         "Studentische Beschäftigung mit 40 Monatsstunden")
    assert ml.category.startswith("Institut für Softwaretechnik – Unterstützung bei Machine-Learning")
    filters = Filters(include=["studentische*", "werkstudent*"], field=["machine learning", "*software*", "informatik"],
                      avoid=["elektrotechnik", "leistungselektronik"], only_field=True)
    assert filters.matches(ml)
    assert not filters.matches(power)       # the faculty name "…und Informatik" alone doesn't count


def test_a_network_of_portals_shows_each_vacancy_once(monkeypatch):
    def feed(host, *ids):
        entries = "".join(
            f'<entry><id>tag:{host},2023:Vacancy/{i}</id><link rel="alternate" href="https://{host}/en/job-postings/{i}"/>'
            f'<title>Werkstudent Data {i}</title><author><name>Acme GmbH</name></author></entry>' for i in ids)
        return f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()
    pages = {"https://a.example/f.atom": feed("a.example", 1, 2), "https://b.example/f.atom": feed("b.example", 2, 3)}
    def fake(url, **kw):
        if url not in pages:
            raise sources.FetchError("HTTP 404")
        return pages[url]
    monkeypatch.setattr(sources, "request", fake)
    company = Company(name="Net", type="rss", filters=Filters(), options={
        "url": "https://a.example/f.atom", "more_urls": ["https://gone.example/f.atom", "https://b.example/f.atom"],
        "many_employers": True})
    jobs = sources.rss(company)
    assert [j.id for j in jobs] == ["Vacancy/1", "Vacancy/2", "Vacancy/3"]      # 2 is on both portals
    assert jobs[0].employer == "Acme GmbH"
    plain = Company(name="Uni", type="rss", filters=Filters(), options={"url": "https://a.example/f.atom"})
    assert sources.rss(plain)[0].employer == ""                                 # a department isn't an employer


def test_teamtailor_boards_are_found_as_feeds():
    from jobwatcher.discover import PLATFORMS, Hit, slugs
    assert "teamtailor" in PLATFORMS and slugs("Too Good To Go", "teamtailor")[0] == "toogoodtogo"
    assert Hit("Acme", "teamtailor", "acme", 3, 3, 1).line() == "Acme | https://acme.teamtailor.com/jobs.rss | rss"


def test_a_single_feed_needs_no_more_urls(monkeypatch):
    asked = []
    def fake(url, **kw):
        asked.append(url)
        return b'<rss><channel><item><title>Werkstudent Data</title><link>https://x/1</link></item></channel></rss>'
    monkeypatch.setattr(sources, "request", fake)
    jobs = sources.rss(Company(name="One", type="rss", filters=Filters(), options={"url": "https://x/jobs.rss"}))
    assert asked == ["https://x/jobs.rss"] and [j.url for j in jobs] == ["https://x/1"]


def test_tech_inside_other_jobs_counts_but_does_not_rescue_unwanted_fields(monkeypatch):
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "test")
    f = load(Path(__file__).parent.parent / "config.toml").filters
    kept = ["Stage Ingénieur Développement - Solutions IA F/H", "Werkstudent Salesforce Center of Excellence (m/w/d)",
            "Intern Digital Business Development", "Student Trainee Tech Advisory",
            "Werkstudent (w/m/d) Digital Transformation, Process Optimization", "Quantum Compilation Intern M/F",
            "Praktikant (m/w/d) Entwicklung Simulation", "Stage - Analyse des données clients",
            "Mandatory Internship Simulation & Digital Twin in Manufacturing", "Werkstudent IT-Anwendungsmanagement",
            "Pflichtpraktikant KI-Fabrikplanung & Umzugsmanagement (m/w/d)"]
    dropped = ["Customer Experience Specialist with Italian - Intern (m/f/d)",
               "Praktikant*in im Bereich Production Technology Assembly (m/w/d)",
               "Werkstudent HR Controlling & Reporting (all genders)", "Praktikant HR Digital Transformation (m/w/d)",
               "Werkstudent Graphic Design & Digital Content Production", "Praktikum Marketing (m/w/d)"]
    assert [t for t in kept if not f.matches(Job("x", t, "u", "Berlin"))] == []
    assert [t for t in dropped if f.matches(Job("x", t, "u"))] == []


def test_german_ai_and_data_compounds_count_but_not_lookalikes(monkeypatch):
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "test")
    f = load(Path(__file__).parent.parent / "config.toml").filters
    kept = ["Praktikant/in Stammdatenmanagement (m/w/d)", "Werkstudent:in Multikopterbefliegung & Geodaten",
            "Masterarbeit Fachkontext für Sprachmodelle im Controlling", "Praktikum Analyse Sensordaten (w/m/d)",
            "Masterarbeit: Reinforcement Learning & Multi-Agenten-Systeme", "Praktikum mit Künstlicher Intelligenz",
            "Werkstudent Maschinelles Lernen", "Abschlussarbeit Datenbankoptimierung", "Werkstudent KI-gestützte Prozesse",
            "Studienbegleitende Tätigkeit Softwareentwicklung (m/w/d)"]
    dropped = ["Werkstudent Kandidatenmanagement (m/w/d)", "Werkstudent Datenschutz (m/w/d)",
               "Praktikum Soldaten-Betreuung", "Werkstudent Kundenservice (m/w/d)"]
    assert [t for t in kept if not f.matches(Job("x", t, "u"))] == []
    assert [t for t in dropped if f.matches(Job("x", t, "u"))] == []


def test_a_star_inside_a_keyword_is_refused():
    import pytest
    from jobwatcher.config import ConfigError, keyword_regex
    with pytest.raises(ConfigError):
        keyword_regex(["kunstlich* intelligenz"])


def test_company_groups_by_age_and_matches():
    from datetime import datetime, timedelta, timezone
    from jobwatcher.watcher import group
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    ago = lambda d: (now - timedelta(days=d)).isoformat()   # noqa: E731
    c = Company("Acme", "greenhouse", {"board": "acme"}, Filters())
    assert group(c, None, None, now) == "trial"           # never checked
    assert group(c, ago(3), None, now) == "trial"
    assert group(c, ago(20), None, now) == "quiet"
    assert group(c, ago(61), None, now) == "retired"
    assert group(c, ago(61), ago(50), now) == "active"     # listed a matching job once: kept for good
    agency = Company("BA", "arbeitsagentur", {"search": ["x"]}, Filters())
    kept = Company("Fav", "greenhouse", {"board": "fav", "keep": True}, Filters())
    assert group(agency, ago(90), None, now) == group(kept, ago(90), None, now) == "active"


def test_quiet_companies_are_checked_daily_and_retired_ones_not_at_all(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    path = write_config(tmp_path)
    path.write_text(path.read_text(encoding="utf-8") + '\n[[company]]\nname = "Dull"\ntype = "greenhouse"\nboard = "dull"\n',
                    encoding="utf-8")
    cfg = load(path)
    store = Store(cfg.database)
    calls = []
    listings = {"Acme": [Job("1", "Werkstudent Data", "u1")], "Dull": [Job("2", "Senior intern manager", "u2")]}
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: calls.append(c.name) or listings[c.name])
    first = check_once(cfg, store, [])
    assert sorted(calls) == ["Acme", "Dull"] and first.groups == {"trial": 2}
    assert set(store.last_matches()) == {"Acme"}            # Dull's only job is filtered out

    def age(days):
        when = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with store.db:
            store.db.execute("UPDATE companies SET baselined_at = ?", (when,))

    age(20)
    calls.clear()
    second = check_once(cfg, store, [])
    assert second.groups == {"active": 1, "quiet": 1}
    assert calls == ["Acme"]                                 # Dull was checked minutes ago: next one in a day
    with store.db:
        store.db.execute("UPDATE checked SET at = at - 86400 WHERE name = 'Dull'")
    calls.clear()
    check_once(cfg, store, [])
    assert sorted(calls) == ["Acme", "Dull"]

    age(61)
    calls.clear()
    third = check_once(cfg, store, [])
    assert third.retired == ["Dull"] and "Dull" not in calls
    store.close()

    from jobwatcher import cli
    assert cli.main(["-c", str(path), "prune", "--dry-run"]) == 0
    assert "Dull" in path.read_text(encoding="utf-8")
    assert cli.main(["-c", str(path), "prune"]) == 0
    assert "Dull" not in path.read_text(encoding="utf-8") and [c.name for c in load(path).companies] == ["Acme"]
    kept = (tmp_path / "retired-companies.toml").read_text(encoding="utf-8")
    assert 'name = "Dull"' in kept and 'board = "dull"' in kept


def test_saved_matching_jobs_count_on_first_use(tmp_path):
    """A database from before the groups existed: companies that listed a matching job are found
    from the saved jobs, so they don't go quiet just because that job has closed."""
    from jobwatcher.watcher import company_groups
    cfg = load(write_config(tmp_path))
    store = Store(cfg.database)
    store.record("Acme", [Job("1", "Werkstudent Data", "u1")])
    assert store.last_matches() == {}
    assert company_groups(cfg.companies, store) == {"Acme": "active"}
    assert set(store.last_matches()) == {"Acme"}
    store.close()


def test_keep_does_not_count_as_a_settings_change():
    a = Company("Acme", "greenhouse", {"board": "acme"}, Filters())
    b = Company("Acme", "greenhouse", {"board": "acme", "keep": True}, Filters())
    assert a.fingerprint() == b.fingerprint()


def test_slower_companies_drift_apart(tmp_path, monkeypatch):
    """Companies checked every 30 minutes that were all checked in one round get spread out,
    so rounds share the load instead of every other round carrying all of it."""
    import random as _random
    _random.seed(1)
    path = write_config(tmp_path, 'interval_minutes = 15\ncheck_every_minutes = { greenhouse = 30 }')
    body = path.read_text(encoding="utf-8")
    for i in range(60):
        body += f'\n[[company]]\nname = "C{i}"\ntype = "greenhouse"\nboard = "c{i}"\n'
    path.write_text(body, encoding="utf-8")
    cfg = load(path)
    store = Store(cfg.database)
    calls = []
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: calls.append(c.name) or [])
    clock = [1_000_000.0]
    monkeypatch.setattr("jobwatcher.watcher.time.time", lambda: clock[0])
    with store.db:   # all checked in the same round, 30 minutes ago
        store.db.executemany("INSERT INTO checked (name, at) VALUES (?, ?)",
                             [(c.name, clock[0] - 1800) for c in cfg.companies])
    sizes = []
    for _ in range(12):
        calls.clear()
        check_once(cfg, store, [])
        sizes.append(len(calls))
        clock[0] += 15 * 60
    store.close()
    assert sizes[0] == 61                       # all due at first
    assert max(sizes[-6:]) < 50                 # later no round carries (nearly) all of them
    assert 140 <= sum(sizes) <= 480             # about one check per company per 30 minutes


def test_check_only_or_skip_platforms_with_own_database(tmp_path, monkeypatch):
    from jobwatcher import cli
    path = write_config(tmp_path)
    path.write_text(path.read_text(encoding="utf-8")
                    + '\n[[company]]\nname = "W"\ntype = "workday"\nurl = "https://w.wd3.myworkdayjobs.com/Ext"\n',
                    encoding="utf-8")
    calls = []
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda c: calls.append(c.name) or [])
    assert cli.main(["-c", str(path), "check", "--skip", "workday"]) == 0
    assert calls == ["Acme"] and (tmp_path / "test.db").exists()
    calls.clear()
    assert cli.main(["-c", str(path), "check", "--only", "workday", "--db", str(tmp_path / "wd.db")]) == 0
    assert calls == ["W"] and (tmp_path / "wd.db").exists()
    assert cli.main(["-c", str(path), "check", "--only", "workdya"]) != 0   # a typo is refused


def test_each_site_gets_a_time_budget_per_round():
    """Many companies on one site: a round checks as many as fit in the site's budget, active ones
    first, then the longest waiting; the rest go first in the next round. Other sites are unaffected."""
    from jobwatcher import http
    from jobwatcher.watcher import within_budget
    http.set_min_gap(2)
    gh = [Company(f"G{i}", "greenhouse", {"board": f"g{i}"}, Filters()) for i in range(400)]
    lv = [Company(f"L{i}", "lever", {"site": f"l{i}"}, Filters()) for i in range(50)]
    groups = {c.name: "trial" for c in gh + lv} | {"G399": "active"}
    last = {c.name: float(i) for i, c in enumerate(gh)}          # G0 waited longest
    now, later = within_budget(gh + lv, groups, last, budget=540)
    names = [c.name for c in now]
    assert len([n for n in names if n.startswith("G")]) == 270    # 540 s / 2 s per request
    assert "G399" in names and "G0" in names and "G398" not in names
    assert len([n for n in names if n.startswith("L")]) == 50     # Lever has its own queue
    assert len(later) == 130
    agency = Company("BA", "arbeitsagentur", {"search": [f"w{i}" for i in range(400)]}, Filters())
    assert [c.name for c in within_budget([agency], {}, {}, budget=540)[0]] == ["BA"]   # never starved


def test_the_real_config_alerts_jobs_dated_at_night():
    """The owner's word (2026-12-27): no job is held back for the hour or the day it is dated."""
    from pathlib import Path

    from jobwatcher.config import load
    assert load(Path(__file__).parents[1] / "config.toml").skip_off_hours is False
