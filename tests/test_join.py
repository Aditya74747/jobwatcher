"""JOIN boards: the direct list (one request, with dates) instead of pages of 5 jobs."""

from datetime import datetime, timezone

import pytest

from jobwatcher import sources, watcher
from jobwatcher.config import Company, Filters
from jobwatcher.models import Job

PAGE = '<script id="island-page-data">{"pageData":{"company":{"name":"Acme","id":77,"x":1}}, "items":[%s], "pagination":{"rowCount":%d}}</script>'


def board(**options):
    return Company("Acme", "join", {"company": "acme", **options}, Filters())


def world(monkeypatch, total, page=PAGE % ("", 0)):
    asked = []

    def post(url, payload, **kw):
        i = payload["variables"]["input"]
        number, size = i["paginationPage"]["page"], i["paginationPage"]["pageSize"]
        asked.append((i["companyId"], number))
        rows = [{"id": n, "idParam": f"{n}-intern", "title": "Intern", "createdAt": "2026-12-23T18:18:00Z", "workplaceType": "REMOTE",
                 "city": {"cityName": "Ulm", "countryName": "Germany"}} for n in range((number - 1) * size + 1, min(number * size, total) + 1)]
        return {"data": {"publicJobs": {"items": rows, "pageInfo": {"pageCount": -(-total // size)}}}}

    monkeypatch.setattr(sources, "post_json", post)
    monkeypatch.setattr(sources, "get_text", lambda url, **kw: asked.append(url) or page)
    return asked


def test_one_request_when_the_number_is_known(monkeypatch):
    asked = world(monkeypatch, 29)
    jobs = sources.join(board(company_id=5))
    assert asked == [(5, 1)] and len(jobs) == 29
    assert (jobs[0].url, jobs[0].location, jobs[0].posted) == ("https://join.com/companies/acme/1-intern", "Ulm, Germany, Remote", "2026-12-23")


def test_the_number_is_read_from_the_page_and_long_lists_have_more_pages(monkeypatch):
    asked = world(monkeypatch, 250)
    assert len(sources.join(board())) == 250
    assert asked == ["https://join.com/companies/acme", (77, 1), (77, 2), (77, 3)]


def test_an_empty_list_is_checked_on_the_page(monkeypatch):
    world(monkeypatch, 0)
    assert sources.join(board(company_id=5)) == []
    world(monkeypatch, 0, page="<h1>Company not found</h1>")
    with pytest.raises(sources.FetchError):
        sources.join(board(company_id=5))


def test_the_number_is_no_change_of_settings():
    assert board().fingerprint() == board(company_id=5).fingerprint()
    assert (watcher.check_cost(board()), watcher.check_cost(board(company_id=5))) == (2, 1)


@pytest.mark.parametrize("day, old", [("2024-07-12", True), ("2026-11-20", True), ("2026-12-01", False), ("", False)])
def test_an_ad_switched_on_again_is_not_new(day, old):
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    assert watcher.is_old_posting(board(), Job("1", "Intern", "u", posted=day), now) == old
