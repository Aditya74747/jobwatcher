"""An answer without a job list is an error ("not checked"), only the site's own empty list is "0 jobs" (2026-12-25)."""

import json

import pytest

from jobwatcher import sources
from jobwatcher.config import Company, Filters
from jobwatcher.http import FetchError
from jobwatcher.report import run_summary
from jobwatcher.watcher import CheckResult

LIMIT = {"errors": [{"extensions": {"code": "TOO_MANY_REQUESTS"}}]}
ITEMS = '<script>{"jobs":{"items":[%s],"total":%d}}</script>'
# type, options, an answer that says "no jobs", an answer that says nothing about jobs
CASES = [
    ("lever", {"site": "a"}, [], {"ok": False, "error": "x"}),
    ("recruitee", {"account": "a"}, {"offers": []}, {"error": "x"}),
    ("workable", {"account": "a"}, {"results": []}, {"error": "x"}),
    ("arbeitnow", {}, {"data": []}, LIMIT),
    ("eightfold", {"url": "https://a", "domain": "a.com"}, {"data": {"positions": [], "count": 0}}, {"status": 200, "data": {}}),
    ("beesite", {"url": "https://a"}, {"SearchResult": {"SearchResultItems": []}}, {"SearchResult": None}),
    ("arbeitsagentur", {"search": ["Werkstudent"]}, {"maxErgebnisse": 0, "page": 1}, {"maxErgebnisse": 7, "stellen": []}),
    ("arbeitsagentur", {"search": ["Werkstudent"]}, {"ergebnisliste": [], "maxErgebnisse": 0}, {"messages": ["x"]}),
    ("join", {"company": "a"}, ITEMS % ("", 0), json.dumps(LIMIT)),
    ("embedded", {"url": "https://a?q={search}", "search": ["x", "y"]}, r'self.push("{\"jobs\":[],\"totalJobs\":0}")', "<h1>Sign in</h1>"),
    ("personio", {"account": "a"}, "<workzag-jobs/>", "<html><body>Maintenance</body></html>"),
    ("rss", {"url": "https://a"}, "<rss><channel/></rss>", "<html><body>Maintenance</body></html>"),
    ("phenom", {"url": "https://a"}, '"eagerLoadRefineSearch":{"totalHits":0,"data":{"jobs":[]}}', '"eagerLoadRefineSearch":{"status":500}'),
]


@pytest.mark.parametrize("kind, options, empty, broken", CASES)
def test_only_an_empty_list_means_no_jobs(monkeypatch, kind, options, empty, broken):
    c = Company("Acme", kind, options, Filters())

    def answer(value):
        for name in ("get_json", "post_json", "get_text", "request"):
            data = value.encode() if name == "request" and isinstance(value, str) else value
            monkeypatch.setattr(sources, name, lambda *a, data=data, **kw: data)
    answer(empty)
    assert sources.fetch_jobs(c) == []
    answer(broken)
    with pytest.raises(FetchError):
        sources.fetch_jobs(c)


def test_agency_page_past_the_last_one_is_no_error(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url, headers=None: {"maxErgebnisse": 99, "page": 2})
    assert sources.agency_page({"was": "x", "size": 100, "page": 2}) == ([], 99)   # hits vanished between two pages


def test_join_pages_after_the_first_say_so_too(monkeypatch):
    pages = {1: ITEMS % ('{"id": 1, "title": "Intern", "idParam": "1-intern"}', 1), 2: ITEMS % ("", 1)}
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: pages[2 if "page=2" in url else 1])
    assert [j.id for j in sources.join(Company("Acme", "join", {"company": "a"}, Filters()))] == ["1"]


def test_the_report_says_how_often_a_site_failed():
    text = run_summary(CheckResult(failed={"A": "HTTP 500", "B": "HTTP 500"}, in_a_row={"A": 3, "B": 2}), 5)
    assert "| A | HTTP 500 **(3 times in a row)** |" in text and "| B | HTTP 500 |" in text and "not checked" in text
