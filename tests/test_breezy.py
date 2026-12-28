"""Direct employer feeds, distinct from the ATS Scrapers Breezy snapshot."""
from dataclasses import replace
from pathlib import Path

import pytest

from jobwatcher import breezy, cli, config, detect, http, report, sources, watcher
from jobwatcher.store import Store

BASE = "https://critical-software.breezy.hr"
ROW = dict(id="abc123", name="Werkstudent Softwareentwicklung", url=BASE + "/p/abc123-software",
           published_date="2026-12-21T17:34:43.826Z",
           location=dict(country=dict(id="DE", name="Alemanha"), city="Munich", is_remote=True,
                         remote_details=dict(value="hybrid")))


@pytest.fixture(scope="module")
def cfg():
    root = Path(__file__).resolve().parents[1]
    result = config.load(root / "config.toml")
    config.add_fulltime(result, root / "fulltime.toml")
    return result


@pytest.fixture(scope="module")
def board(cfg):
    return next(c for c in cfg.companies if c.name == "Critical Software")


def test_detection_and_request(board):
    for url in (BASE, BASE + "/", ROW["url"]):
        found = detect.from_url(url)
        assert found.type == "breezy" and found.options() == {"url": BASE}
        assert detect.suggest_name(url, found) == board.name
        assert cli.board_key(found.type, found.options()) == cli.board_key(board.type, board.options)
    assert not detect.from_url(BASE + ".example.org")
    assert not detect.from_url("https://app.breezy.hr")
    assert report.careers_link(board) == BASE
    assert http.requests_of(lambda: sources.fetch_jobs(board)) == [BASE + "/json"]
    assert watcher.company_lane(board)[0] == "breezy"


def test_modes_and_locations(monkeypatch, board, cfg):
    other = dict(country=dict(id="PT", name="Portugal"), city="Porto")
    monkeypatch.setattr(breezy, "get_json", lambda url: [dict(ROW, locations=[ROW["location"], other])])
    job, = sources.fetch_jobs(board)
    assert job.location == "Munich, Germany (Hybrid); Porto, Portugal"
    assert job.posted == ROW["published_date"] and board.wants(job)
    assert not cfg.fulltime.filters.fully_remote(job)
    for mode in ("remote", "remote-location"):
        remote = dict(ROW["location"], remote_details=dict(value=mode))
        monkeypatch.setattr(breezy, "get_json", lambda url, loc=remote: [dict(ROW, location=loc)])
        job, = sources.fetch_jobs(board)
        assert job.location == "Munich, Germany (Remote)"
        assert cfg.fulltime.filters.fully_remote(job)


@pytest.mark.parametrize("data", [{}, [None], [dict(ROW, id="")], [dict(ROW, url=BASE+"/p/abc12-other")],
                                  [dict(ROW, url="https://other.breezy.hr/p/abc123-software")],
                                  [dict(ROW, locations={})], [dict(ROW, location={"country":"DE"})],
                                  [dict(ROW, published_date=123)]])
def test_bad_feeds_fail_closed(board, monkeypatch, data):
    monkeypatch.setattr(breezy, "get_json", lambda url: data)
    with pytest.raises(http.FetchError):
        sources.fetch_jobs(board)


def test_empty_feed_and_redirect(board, monkeypatch):
    monkeypatch.setattr(breezy, "get_json", lambda url: [])
    assert sources.fetch_jobs(board) == []
    monkeypatch.setattr(breezy, "final_url", lambda url: "https://other.breezy.hr/json")
    with pytest.raises(http.FetchError):
        sources.fetch_jobs(board)
    with pytest.raises(config.ConfigError):
        sources.fetch_jobs(replace(board, options={"url": BASE + ".example.org"}))


def test_silent_initial_check_shared_by_both_searches(cfg, board, tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(breezy, "get_json", lambda url: calls.append(url) or [ROW])
    cfg = replace(cfg, companies=[board], market_log=None, fulltime=replace(cfg.fulltime, searches=[]))
    store = Store(tmp_path / "jobs.db")
    try:
        result = watcher.check_once(cfg, store, [])
        assert not result.failed and not result.alerted and not result.fulltime
        assert result.baselined == {board.name: 1}
        assert calls == [BASE + "/json"] and store.counts()[board.name] == 1
    finally:
        store.close()
