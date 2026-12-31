import io
import json
import time
import urllib.error
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from jobwatcher import discovery as d, http
from jobwatcher.config import Company, Filters
from jobwatcher.models import Job

TODAY = date(2026, 12, 30)
FILTERS = Filters(locations=["Berlin", "Hamburg", "Germany"])
EXAMPLES = [("Working Student Data", "Berlin, Germany")]
JOB = Job("1", "Working Student Data", "https://example.org", location="Berlin")


def row(name, watcher="student"):
    return dict(employer=name, watcher=watcher, title=JOB.title, location=JOB.location,
                source="germany_index", url="https://linkedin.com/never-open")


def test_names_and_registry(tmp_path):
    (tmp_path / "NOT-WATCHED.md").write_text("| **Blocked** | x |\n- **Refused:** Crowe, Omio.")
    (tmp_path / "CAREER-SITES.md").write_text("| [Manual](https://example.org) | x |")
    companies = [Company("Muster Tech", "greenhouse", {"board": "known"}, FILTERS)]
    lines = [row(n) for n in ("Muster", "Muster Tech Labs", "Known", "Blocked GmbH", "Crowe", "Manual",
                              "Foo Recruiting GmbH", "Foo Staffing", "New AG", "New GmbH", "Bad | malicious")]
    lines.append(row("Other AG", "fulltime"))
    assert set(d.candidates(lines, companies, d.exclusions(tmp_path))) == {"new"}
    assert "other" in d.candidates(lines, companies, [], True)
    path = tmp_path / "boards"
    path.write_text("New GmbH\tjoin\tnew-eu\nNew\tworkable\tbad\nNew\tlever\t../bad")
    assert d.registry(path)["new"] == [("join", "new-eu")]


def test_an_employer_with_its_reason_is_excluded(tmp_path):
    (tmp_path / "NOT-WATCHED.md").write_text(
        "- **HUK-COBURG:** the Oracle host refused the check (403).\n- **Other:** Foo Tech (gone); Bar Labs.\n"
        "- **Board empty when checked:** Baz Systems, Qux.")
    (tmp_path / "CAREER-SITES.md").write_text("")
    names = [row(n) for n in ("HUK - COBURG", "Oracle", "Other Side", "Board Makers", "Foo Tech GmbH", "Qux AG")]
    assert set(d.candidates(names, [], d.exclusions(tmp_path))) == {"oracle", "otherside", "boardmakers"}


@pytest.mark.parametrize("code,read", [(400, True), (401, True), (404, True), (410, True), (403, False), (429, False), (500, False)])
def test_without_a_robots_file_there_are_no_rules(network, monkeypatch, code, read):
    """Ashby answers 401 for robots.txt: every name ended as "retry" (2026-12-31). A refusal still stops."""
    def serve(req, timeout):
        if req.full_url.endswith("/robots.txt"):
            raise urllib.error.HTTPError(req.full_url, code, "error", {}, io.BytesIO())
        return io.BytesIO(b"fine")
    monkeypatch.setattr(http, "_open", serve)
    scan = d.Scan(20)

    def ask():
        return scan.read("ashby", lambda: http.get_text("https://api.ashbyhq.com/board"))
    if read:
        assert ask() == "fine"
        return
    with pytest.raises(http.FetchError):
        ask()
    assert ("ashby" in scan.stopped) == (code in (403, 429))


def test_owner_and_opening():
    assert d.evidence("Mercury GmbH", "Mercury", [JOB], [])[0]
    assert not d.evidence("Mercury Systems", "Mercury", [JOB], EXAMPLES)[0]
    assert d.evidence("Mercury", "", [JOB], EXAMPLES)[0]
    for place in ("", "Hamburg", "Germany", "Remote"):
        assert not d.evidence("Mercury", "", [JOB], [(JOB.title, place)])[0]
    assert not d.evidence("Mercury", "", [JOB], [("Other", "Berlin")])[0]


def test_daily_and_sixty_day_limit():
    names = {str(i): ("name", 1, []) for i in range(50)}
    assert len(d.queue(names, {}, {}, TODAY, 100)) == 20
    record = dict(date=TODAY.isoformat(), result="nothing found")
    assert not d.due(record, TODAY + timedelta(days=59))
    assert d.due(record, TODAY + timedelta(days=60))
    record["result"] = "retry"
    assert d.due(record, TODAY + timedelta(days=1))


@pytest.fixture
def network(monkeypatch):
    http.reset_stats()
    monkeypatch.setattr(http, "MIN_GAP", 0)
    monkeypatch.setattr(http, "RETRY_DELAYS", [0])
    calls = []

    def serve(req, timeout):
        calls.append(req.full_url)
        if req.full_url.endswith("/robots.txt"):
            return io.BytesIO(b"User-agent: *\nDisallow: /private")
        raise urllib.error.HTTPError(req.full_url, serve.code,
                                     "error", {}, io.BytesIO())
    serve.code = 403
    monkeypatch.setattr(http, "_open", serve)
    yield calls, serve
    http.reset_stats()


@pytest.mark.parametrize("code", [403, 429])
def test_platform_stops(network, code):
    calls, serve = network
    serve.code = code
    scan = d.Scan(20)
    for host in ("api.ashbyhq.com", "jobs.ashbyhq.com"):
        with pytest.raises(http.FetchError):
            scan.read("ashby", lambda host=host: http.get_text("https://" + host + "/board"))
    assert len(calls) == 2 and "ashby" in scan.stopped
    assert http.pause_deadlines()


def test_retry_budget_and_robots(network):
    calls, serve = network
    serve.code = 503
    scan = d.Scan(20, 2)
    with pytest.raises(http.FetchError, match="robots"):
        scan.read("lever", lambda: http.get_text("https://api.lever.co/private"))
    with pytest.raises(d.Limit):
        scan.read("lever", lambda: http.get_text("https://api.lever.co/public"))
    assert len(calls) == scan.sent == 2
    assert d.Scan(20, 900).limit == 150


def test_resting_platform_and_error(network):
    calls, _ = network
    http.restore_pauses({"api.lever.co": time.time() + 500})
    with pytest.raises(http.SitePaused):
        d.Scan(20).read("lever", lambda: http.get_text("https://api.lever.co/public"))
    assert not calls
    assert d.inspect(d.Scan(20), "Acme", EXAMPLES, [], set(), FILTERS)["result"] == "retry"


def test_corrupt_state(tmp_path):
    path = tmp_path / d.STATE
    assert d.load_state(path)["records"] == {}
    for body in ("{", "[]", '{"day":"2026-01-01","records":{"k":{}}}'):
        path.write_text(body)
        with pytest.raises(ValueError):
            d.load_state(path)
        assert path.read_text() == body


def test_real_reader_paths_and_owner_proof(network, monkeypatch):
    calls, _ = network

    def serve(req, timeout):
        calls.append(req.full_url)
        if req.full_url.endswith("/robots.txt"):
            return io.BytesIO(b"User-agent: *")
        if req.full_url.endswith("/jobs"):
            return io.BytesIO(b'{"jobs":[{"id":1,"title":"Engineer","location":{"name":"Berlin"}}]}')
        return io.BytesIO(b'{"name":"Acme GmbH"}')

    monkeypatch.setattr(http, "_open", serve)
    scan = d.Scan(20)
    assert d.inspect(scan, "Acme", [], [], set(), FILTERS)["result"] == "ready"
    assert len(calls) == scan.sent == 3
    with pytest.raises(http.FetchError):
        scan.guard("https://boards-api.greenhouse.io/unrelated")


def test_deadline_recovery(tmp_path, monkeypatch):
    cfg = SimpleNamespace(companies=[], filters=FILTERS)
    for name in ("NOT-WATCHED.md", "CAREER-SITES.md", "boards-germany-candidates.tsv"):
        (tmp_path / name).write_text("")
    scan = d.Scan(20)

    def interrupted(platform, action):
        raise TimeoutError

    monkeypatch.setattr(scan, "read", interrupted)
    args = (tmp_path, tmp_path, cfg, [row("New GmbH")], TODAY, scan)
    with pytest.raises(TimeoutError):
        d.run(*args)
    assert d.run(*args) == 0
    assert d.load_state(tmp_path / d.STATE)["records"] == {}


def test_pause_handoff(tmp_path):
    import runpy
    import sqlite3
    from pathlib import Path
    restore = runpy.run_path(str(Path(__file__).parents[1] / "scripts/discovery_pauses.py"))["restore"]
    path = tmp_path / d.STATE
    until = time.time() + 7200
    path.write_text(json.dumps({"pauses": {"one": until, "old": 1}}))
    db = tmp_path / "test.db"
    conn = sqlite3.connect(db)
    try:
        conn.execute("CREATE TABLE site_pauses(site TEXT PRIMARY KEY, until REAL)")
        restore(path, db)
        path.write_text(json.dumps({"pauses": {"one": until - 100}}))
        restore(path, db)
        assert conn.execute("SELECT * FROM site_pauses").fetchall() == [("one", until)]
    finally:
        conn.close()


def test_review_and_approval(tmp_path, monkeypatch):
    cfg = SimpleNamespace(companies=[], filters=FILTERS)
    for name in ("NOT-WATCHED.md", "CAREER-SITES.md"):
        (tmp_path / name).write_text("")
    (tmp_path / "boards-germany-candidates.tsv").write_text("New GmbH\tjoin\tnew-eu")
    scan = d.Scan(30)
    calls = []

    def read(platform, action):
        calls.append(platform)
        return [JOB] if platform == "join" else []
    monkeypatch.setattr(scan, "read", read)
    args = (tmp_path, tmp_path, cfg, [row("New GmbH"), row("Other")], TODAY, scan)
    assert d.run(*args) == 2 and calls[0] == "join"
    assert d.run(*args) == 0
    assert (tmp_path / d.READY).read_text().strip() == "New GmbH | new-eu | join"
    assert "linkedin" not in (tmp_path / d.STATE).read_text()
    assert json.loads((tmp_path / d.STATE).read_text())["records"]["other"]["result"] == "nothing found"
    cfg.companies.append(Company("Alias", "join", {"company": "new-eu"}, FILTERS))
    assert d.run(tmp_path, tmp_path, cfg, [], TODAY + timedelta(days=60), scan) == 1
    assert not (tmp_path / d.READY).read_text()
