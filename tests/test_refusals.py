"""Refusals that look like normal pages (bot check, "sorry" page, HTTP 200): a refusal, never "0 jobs" (2026-12-25)."""

import io
import time
import urllib.error
import urllib.response
from email.message import Message
from email.utils import formatdate

import pytest

from jobwatcher import cli, http, sources
from jobwatcher.config import Company, Filters
from jobwatcher.http import FetchError, refusal_in
from jobwatcher.models import Job
from jobwatcher.report import run_summary
from jobwatcher.store import Store
from jobwatcher.watcher import CheckResult, _with_description

CLOUDFLARE = '<!DOCTYPE html><html><head><title>Just a moment...</title></head><body><script>window._cf_chl_opt={}</script></body></html>'
REFUSALS = [
    CLOUDFLARE,
    "<html><head><title>Attention Required! | Cloudflare</title></head></html>",
    "<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>You don't have permission. Reference #18.x</BODY></HTML>",
    "<html><title>Request Rejected</title><body>The requested URL was rejected. Please consult with your administrator.</body></html>",
    '<html><body>Request unsuccessful. Incapsula incident ID: 443000</body></html>',
    "<html><script src='https://geo.captcha-delivery.com/captcha/?x=1'></script></html>",
    '{"errors": [{"message": "slow down", "extensions": {"code": "TOO_MANY_REQUESTS"}}], "data": null}',
    r'<html>' + "x" * 90_000 + r'self.push("{\"errors\":[{\"extensions\":{\"code\":\"TOO_MANY_REQUESTS\"}}]}")</html>',
]
ORDINARY = [
    "<html><title>Jobs at Acme</title><script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script><a href='/job/1'>A</a></html>",
    "<html><title>Werkstudent Bot Detection: Cloudflare, DataDome, reCAPTCHA</title><p>You build captchas. Please verify you are human.</p></html>",
    "<html><title>Access Denied Analyst (m/w/d) | Acme</title></html>",
    "<html><title>Jobs</title>" + "x" * 90_000 + "geo.captcha-delivery.com/captcha</html>",
    '{"jobs": [{"id": 1, "title": "Intern", "content": "Our API answers TOO_MANY_REQUESTS; Access denied; Incapsula incident ID"}]}',
    '{"jobs": []}', "", "<rss><channel><item><title>Just a moment</title></item></channel></rss>",
]


@pytest.mark.parametrize("page", REFUSALS)
def test_refusals_are_recognised(page):
    assert refusal_in(page.encode())


@pytest.mark.parametrize("page", ORDINARY)
def test_ordinary_answers_are_not(page):
    assert not refusal_in(page.encode())


def test_addresses_and_headers():
    asked = "https://europa.eu/eures/api/search"
    assert refusal_in(b"<html>", asked, "https://europa.eu/sorry.html") and refusal_in(b"<html>", asked, "https://sorry.ec.europa.eu/")
    assert not refusal_in(b"<html>", asked, "https://europa.eu/eures/jobs/challenge-manager-12")
    assert not refusal_in(b"<html>", "https://a.com/captcha/jobs", "https://a.com/captcha/jobs")   # asked for it
    assert refusal_in(b"", asked, asked, {"x-amzn-waf-action": "challenge"}) and refusal_in(b"", asked, asked, {"cf-mitigated": "challenge"})
    assert not refusal_in(b"", asked, asked, {"server": "cloudflare"})


class Answer:
    headers: dict = {}

    def __init__(self, url, page):
        self.url, self.page = url, page

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n):
        return self.page.encode()

    def geturl(self):
        return self.url


@pytest.fixture()
def web(monkeypatch):
    pages, sent = {}, []

    def urlopen(req, timeout, **kw):
        sent.append(req.full_url)
        if isinstance(pages.get(req.full_url), Exception):
            raise pages[req.full_url]
        return Answer(req.full_url, pages.get(req.full_url, "<html><a href='/x'>x</a></html>"))
    monkeypatch.setattr(http, "_open", urlopen)
    monkeypatch.setattr(http, "MIN_GAP", 0.0)
    monkeypatch.setattr(http, "SHARED_LANES", {".platform.example": ("platform", None)})
    monkeypatch.setattr(http, "_own_addresses", set())
    http.reset_stats()
    yield pages, sent
    http.reset_stats()


@pytest.mark.parametrize("host", ["de.Indeed.com.:443", "indeed.de", "uk.indeed.co.uk", "www.xing.com",
                                  "jobs.stepstone.de", "stepstone.com", "glassdoor.com", "remotive.com"])
def test_manual_sites_cannot_be_fetched_even_through_redirects(web, host):
    pages, sent = web
    start, link = "https://a.example/start", f"https://{host}/jobs"
    pages[start] = urllib.error.HTTPError(start, 302, "", {"Location": link}, None)
    for url in (link, start):
        with pytest.raises(FetchError, match="no automated visits"):
            http.get_text(url)
    assert sent == [start]


def test_urllib_cannot_follow_a_redirect_before_the_guard(monkeypatch):
    # Exercise the actual opener, replacing the transport before it can open any socket.
    def redirect(handler, req):
        assert req.get_header("User-agent").startswith("jobwatcher/")
        headers = Message()
        headers["Location"] = "https://de.indeed.com/job"
        response = urllib.response.addinfourl(io.BytesIO(), headers, req.full_url, 302)
        response.msg = "Found"
        return response

    monkeypatch.setattr(urllib.request, "getproxies", lambda: {})
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", redirect)
    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", lambda *a: pytest.fail("unguarded visit"))
    with pytest.raises(FetchError, match="no automated visits"):
        http.get_text("http://origin.example/jobs")


def test_each_redirect_uses_the_destination_lane_and_drops_private_headers(web, monkeypatch):
    first, last = "https://origin.example/a", "https://b.platform.example/jobs"
    seen = []

    def transport(req, timeout):
        seen.append((req.full_url, req.get_header("Authorization")))
        if req.full_url == first:
            raise urllib.error.HTTPError(first, 301, "", {"Location": last}, None)
        return Answer(last, "data")

    monkeypatch.setattr(http, "_open", transport)
    assert http.get_text(first, headers={"Authorization": "example"}) == "data"
    assert http.final_url(first) == last
    assert seen == [(first, "example"), (last, None)]
    assert http.stats()[0] == {"origin.example": 1, "platform": 1}


@pytest.mark.parametrize("code, headers", [(302, {"Location": "/captcha/"}), (503, {"cf-mitigated": "challenge"}),
                                           (403, {}), (429, {})])
def test_refusal_prevents_further_requests_in_shared_lane(web, code, headers):
    pages, sent = web
    url = "https://a.platform.example/jobs"
    pages[url] = urllib.error.HTTPError(url, code, "", headers, None)
    with pytest.raises(FetchError):
        http.get_text(url)
    with pytest.raises(http.SitePaused):
        http.get_text("https://b.platform.example/jobs")
    assert sent == [url]
    assert http.get_text("https://unrelated.example/jobs")


def test_github_snapshot_never_redirects_to_another_site(web):
    pages, sent = web
    url = "https://raw.githubusercontent.com/example/data"
    pages[url] = urllib.error.HTTPError(url, 302, "", {"Location": "https://other.example/"}, None)
    with pytest.raises(FetchError, match="different host"):
        http.get_text(url)
    assert sent == [url]


def test_busy_response_with_challenge_is_never_retried(web):
    pages, sent = web
    url = "https://a.example/jobs"
    pages[url] = urllib.error.HTTPError(url, 503, "", {}, io.BytesIO(CLOUDFLARE.encode()))
    with pytest.raises(FetchError, match="bot check"):
        http.get_text(url)
    assert http.is_paused(url) and sent == [url]


def test_retry_after_survives_the_next_runner_and_expires(web, tmp_path):
    pages, sent = web
    url = "https://a.platform.example/jobs"
    deadline = int(time.time()) + 7200
    pages[url] = urllib.error.HTTPError(url, 429, "", {"Retry-After": formatdate(deadline, usegmt=True)}, None)
    db = tmp_path / "round.db"
    with pytest.raises(FetchError), cli._with_site_pauses(Store(db)):
        http.get_text(url)
    http.reset_stats()
    with cli._with_site_pauses(Store(db)) as store:
        store.save_pauses({"platform": time.time() + 30})  # can't shorten a longer pause
        assert store.load_pauses() == {"platform": pytest.approx(deadline, abs=1, rel=0)}
        with pytest.raises(http.SitePaused):
            http.get_text("https://b.platform.example/jobs")
    assert sent == [url]
    http.reset_stats()
    http.restore_pauses({"platform": time.time() - 1})
    assert http.get_text("https://b.platform.example/jobs")


def test_a_bot_check_stops_the_site_for_the_run_and_is_reported(web):
    pages, sent = web
    pages["https://a.platform.example/jobs"] = CLOUDFLARE
    search = Company("Acme", "html", {"url": "https://a.platform.example/jobs?q={search}", "search": ["x", "y"]}, Filters())
    pages["https://a.platform.example/jobs?q=x"] = CLOUDFLARE
    with pytest.raises(FetchError, match="Refused with a refusal page .*Just a moment"):
        sources.fetch_jobs(search)
    with pytest.raises(FetchError, match="asked for a pause"):
        http.get_text("https://b.platform.example/jobs")
    assert sent == ["https://a.platform.example/jobs?q=x"]        # no second try, no second word, no neighbour
    http.get_text("https://elsewhere.example/")
    assert "platform 1x HTTP 200 with a bot check or refusal page" in run_summary(CheckResult(), 1)


def test_an_employers_own_check_does_not_stop_the_others_in_its_lane(web):
    pages, sent = web
    for host in ("jobs.one.example", "jobs.two.example"):
        http.share_lane(host, "successfactors", 0.0)
    pages["https://jobs.one.example/sitemap.xml"] = CLOUDFLARE
    with pytest.raises(FetchError, match="not contacting jobs.one.example"):
        http.get_text("https://jobs.one.example/sitemap.xml")
    with pytest.raises(FetchError, match="asked for a pause"):
        http.get_text("https://jobs.one.example/job/1")
    assert http.is_paused("https://jobs.one.example/job/1") and not http.is_paused("https://jobs.two.example/")
    assert "href" in http.get_text("https://jobs.two.example/sitemap.xml") and len(sent) == 2


def test_a_job_page_behind_a_bot_check_is_read_again_later(web):
    pages, _ = web
    pages["https://a.example/1"] = CLOUDFLARE
    unread = set()
    job = Job("1", "Werkstudent", "https://a.example/1")
    assert _with_description(job, unread) == job and unread == {"1"}


@pytest.mark.parametrize("page, says", [("<html><title>Sign in | Acme</title><a href='/'>home</a></html>", "login"), ("<html></html>", "no links"), ("", "no links")])
def test_a_search_that_did_not_answer_is_not_zero_jobs(monkeypatch, page, says):
    c = Company("Acme", "html", {"url": "https://a/jobs?q={search}", "search": ["x", "y"]}, Filters())
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: page)
    with pytest.raises(FetchError, match=says):
        sources.fetch_jobs(c)
    # One word that answers is worth keeping: the list is incomplete, not failed.
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: page if url.endswith("x") else "<a href='/jobs/1'>Intern</a>")
    found = sources.fetch_jobs(c)
    assert len(found) == 1 and "1 of its pages" in found.gaps[0]
    # A page of the site that found nothing is still "0 jobs".
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: "<title>Jobs</title><a href='/about'>About</a> No results. <a href='/login'>Sign in</a>")
    assert sources.fetch_jobs(c) == []


def test_a_refused_company_counts_as_failed_and_keeps_its_jobs(web, tmp_path):
    from jobwatcher.config import Config
    from jobwatcher.watcher import check_once
    pages, _ = web
    cfg = Config(tmp_path / "c.toml", 15, tmp_path / "x.db", False, 0, 1, False, False, {}, [], Filters(), {},
                 [Company("Acme", "html", {"url": "https://a.example/jobs?q={search}", "search": ["x"]}, Filters())])
    store = Store(tmp_path / "x.db")
    pages["https://a.example/jobs?q=x"] = "<html><a href='/jobs/1'>Intern</a></html>"
    check_once(cfg, store, [], force_all=True)
    pages["https://a.example/jobs?q=x"] = CLOUDFLARE
    result = check_once(cfg, store, [], force_all=True)
    assert "Acme" in result.failed and store.counts() == {"Acme": 1} and len(store.open_jobs()) == 1
    http.reset_stats()
    pages["https://a.example/jobs?q=x"] = "<html><a href='/jobs/1'>Intern</a></html>"
    back = check_once(cfg, store, [], force_all=True)
    assert not back.alerted and not back.went      # the same jobs are back: nothing is new
    store.close()
