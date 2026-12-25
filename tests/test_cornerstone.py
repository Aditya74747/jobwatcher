"""Cornerstone career sites (OHB, Linde): the start page's visitor pass, then the newest jobs."""

import pytest

from jobwatcher import detect, http, report, sources
from jobwatcher.config import Company, Filters
from jobwatcher.http import FetchError

C = Company("X", "cornerstone", {"url": "https://x-ag.csod.com/ux/ats/careersite/4"}, Filters())


def answers(monkeypatch, total):
    asked = []

    def post(url, payload, headers):
        asked.append((url, payload["pageNumber"], payload["careerSiteId"], headers["Authorization"]))
        first = (payload["pageNumber"] - 1) * 100
        rows = [{"requisitionId": 9000 - i, "displayJobTitle": "Werkstudent KI &amp; Daten", "postingEffectiveDate": "12/3/2026",
                 "locations": [{"city": "Bremen", "country": "DE"}, {"city": None, "country": "DE"}]} for i in range(first, min(first + 100, total))]
        return {"data": {"totalCount": total, "requisitions": rows}}

    monkeypatch.setattr(sources, "get_text", lambda url, **kw: 'csod.context = {"token":"ab.c-d_1"}')
    monkeypatch.setattr(sources, "post_json", post)
    return asked


@pytest.mark.parametrize("total, pages", [(0, 1), (31, 1), (100, 1), (250, 3), (900, 3)])
def test_newest_jobs_first_and_no_page_too_many(monkeypatch, total, pages):
    asked = answers(monkeypatch, total)
    jobs = sources.fetch_jobs(C)
    assert len(jobs) == min(total, 300) and len(asked) == pages
    assert bool(getattr(jobs, "newest", ())) == (total > 300)      # only then may there be more below
    if total:
        assert asked[0] == ("https://x-ag.csod.com/services/x/career-site/v1/search", 1, 4, "Bearer ab.c-d_1")
        j = jobs[0]
        assert (j.title, j.location, j.posted) == ("Werkstudent KI & Daten", "Bremen, Germany; Germany", "2026-12-03")
        assert j.url == "https://x-ag.csod.com/ux/ats/careersite/4/home/requisition/9000?c=x-ag"


def test_a_changed_page_or_answer_is_an_error(monkeypatch):
    answers(monkeypatch, 1)
    monkeypatch.setattr(sources, "post_json", lambda url, payload, headers: {"status": "ok"})
    with pytest.raises(FetchError):
        sources.cornerstone(C)
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: "<html></html>")
    with pytest.raises(FetchError):
        sources.cornerstone(C)


def test_detected_with_its_own_slow_lane():
    found = detect.detect("https://x-ag.csod.com/ux/ats/careersite/4/home?c=x-ag")
    assert (found.type, found.value) == ("cornerstone", C.options["url"])
    assert http.lane_of("x-ag.csod.com") == ("cornerstone", 10.0)
    assert report.careers_link(C) == "https://x-ag.csod.com/ux/ats/careersite/4/home?c=x-ag"
