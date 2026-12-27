import pytest

from jobwatcher import public_jobs, watcher
from jobwatcher.config import Company, Filters
from jobwatcher.http import FetchError
from jobwatcher.store import Store


BOARD = Company("Sample", "public_jobs", {"url": "https://jobs.example/"}, Filters())


def test_sitemap_returns_only_stable_vacancy_ids(monkeypatch):
    seen = []

    def get(url):
        seen.append(url)
        return """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
        <url><loc>https://jobs.example/index.php?ac=jobabo</loc></url>
        <url><loc>https://jobs.example/index.php?ac=jobad&amp;id=212</loc><lastmod>2026-11-12</lastmod></url>
        <url><loc>https://jobs.example/index.php?ac=jobad&amp;id=212</loc></url>
        <url><loc>https://jobs.example/index.php?ac=jobad&amp;id=300</loc></url>
        </urlset>"""

    monkeypatch.setattr(public_jobs, "get_text", get)
    jobs = public_jobs.public_jobs(BOARD)
    assert seen == ["https://jobs.example/sitemap.xml"]
    assert [j.id for j in jobs] == ["212", "300"]
    assert jobs[0].url == "https://jobs.example/index.php?ac=jobad&id=212"
    assert all(not job.title and not job.posted for job in jobs)


@pytest.mark.parametrize("body", [
    "<html>Unavailable</html>",
    "<urlset><url>",
    "<urlset><url/></urlset>",
    "<urlset><url><loc>https://jobs.example/index.php?ac=contact</loc></url></urlset>",
    "<urlset><url><loc>https://other.example/index.php?ac=jobad&amp;id=321</loc></url></urlset>",
    "<urlset><url><loc>https://jobs.example/index.php?ac=jobad&amp;id=invalid</loc></url></urlset>",
])
def test_bad_public_sitemaps_cannot_look_like_empty_boards(monkeypatch, body):
    monkeypatch.setattr(public_jobs, "get_text", lambda url: body)
    with pytest.raises(FetchError):
        public_jobs.public_jobs(BOARD)


def test_unread_job_waits_for_page_budget_and_gets_original_date(tmp_path, monkeypatch):
    assert BOARD.type in watcher.UNTITLED_TYPES
    body = """<urlset><url>
        <loc>https://jobs.example/index.php?ac=jobad&amp;id=212</loc><lastmod>2026-12-27</lastmod>
    </url></urlset>"""
    monkeypatch.setattr(public_jobs, "get_text", lambda url: body)
    jobs = public_jobs.public_jobs(BOARD)
    store = Store(tmp_path / "jobs.db")
    store.record(BOARD.name, jobs)
    monkeypatch.setattr(watcher, "page_posting", lambda url: {
        "title": "Werkstudent IT", "location": "Hamburg", "posted": "2026-11-02",
    })
    assert watcher.read_titles(store, BOARD, jobs, [0]) == ([], {"212"})
    (job,), unread = watcher.read_titles(store, BOARD, jobs, [1])
    assert not unread
    assert (job.id, job.title, job.location, job.posted) == ("212", "Werkstudent IT", "Hamburg", "2026-11-02")
