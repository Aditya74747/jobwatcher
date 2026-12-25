"""HiBob careers sites: one request, the board's name in a header."""

import pytest

from jobwatcher import detect, sources
from jobwatcher.config import Company, Filters
from jobwatcher.http import FetchError

BOB = Company("X", "hibob", {"url": "https://x-air.careers.hibob.com"}, Filters())


def ad(**more):
    return {"id": "1", "title": "Working Student", "site": "X Technologies GmbH", "country": "Germany", "publishedAt": "2026-12-21T16:41:33Z",
            "workspaceTypeId": "on_site", "postingLocations": None, "description": "<p>You write <b>Python</b>.</p>We process personal data.", **more}


def town(name, city, country):
    return {"name": name, "city": city, "country": country}


@pytest.mark.parametrize("more, place", [
    ({}, "X Technologies GmbH, Germany"),
    ({"postingLocations": [town("X Technologies GmbH", "Bruchsal", "Germany")]}, "Bruchsal, Germany"),
    ({"site": "Madrid", "country": "Spain", "postingLocations": [town("Ulm", "Ulm", "Germany")]}, "Madrid, Spain; Ulm, Germany"),
    ({"site": "Berlin", "workspaceTypeId": "remote"}, "Berlin, Germany; Remote"),
    ({"site": "Remote | Germany", "workspaceTypeId": "remote"}, "Remote | Germany"),
])
def test_places(monkeypatch, more, place):
    asked = []
    monkeypatch.setattr(sources, "get_json", lambda url, **kw: asked.append((url, kw)) or {"jobAdDetails": [ad(**more)]})
    job, = sources.hibob(BOB)
    assert asked == [("https://x-air.careers.hibob.com/api/job-ad", {"headers": {"companyidentifier": "x-air"}})]
    assert (job.location, job.url, job.posted) == (place, "https://x-air.careers.hibob.com/jobs/1", "2026-12-21T16:41:33Z")
    assert "Python" in job.category and "personal data" not in job.category and "<" not in job.category


def test_an_answer_without_the_list_is_an_error(monkeypatch):
    monkeypatch.setattr(sources, "get_json", lambda url, **kw: {"error": "no"})
    with pytest.raises(FetchError):
        sources.hibob(BOB)


def test_detected():
    assert detect.detect("https://x-air.careers.hibob.com/jobs/12/apply").options() == {"url": "https://x-air.careers.hibob.com"}
