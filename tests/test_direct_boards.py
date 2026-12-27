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
