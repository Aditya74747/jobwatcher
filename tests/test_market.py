import gzip
from datetime import datetime, timezone

from jobwatcher import market
from jobwatcher.config import Filters
from jobwatcher.models import Job


def test_entry_reads_tech_role_level_and_german():
    job = Job("1", "Junior Data Engineer (m/w/d)", "https://x/1", "München, Germany",
              category="Wir suchen dich mit Python, SQL, Spark und AWS. Sehr gute Deutschkenntnisse "
                       "in Wort und Schrift. Hybrid. 55.000 - 65.000 € und mit uns.")
    e = market.entry("fulltime", "X", "greenhouse", job, "alerted")
    assert e["tech"] == ["Python", "SQL", "Spark", "AWS"]
    assert (e["role"], e["level"], e["country"]) == ("Data engineering", "junior / graduate", "Germany")
    assert (e["german"], e["remote"], e["language"]) == ("required", "hybrid", "de")
    assert e["salary"] == "55.000 - 65.000 €"


def test_roles_and_levels():
    assert market.role("Senior Software Engineer Backend (Java)") == "Backend"
    assert market.level("Senior Software Engineer Backend (Java)") == "senior"
    assert market.role("Werkstudent KI") == "AI / ML / data science"
    assert market.role("SAP Berater") == "SAP / ERP"
    assert market.level("Head of Data") == "lead / head"
    assert market.technologies("Java Developer") == ["Java"]
    assert market.technologies("JavaScript Developer") == ["JavaScript"]


def test_log_appends_daily_reads_and_prunes(tmp_path):
    day1 = datetime(2026, 12, 1, tzinfo=timezone.utc)
    day2 = datetime(2026, 12, 2, tzinfo=timezone.utc)
    mlog = market.MarketLog(tmp_path, "student")
    for when in (day1, day1, day2):
        mlog.add("Bosch", "smartrecruiters", Job("1", "Werkstudent Python", "u", "Stuttgart"), "alerted", "Werkstudent")
        mlog.flush(when)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2026-12-01.jsonl.gz", "2026-12-02.jsonl.gz"]
    with gzip.open(tmp_path / "2026-12-01.jsonl.gz", "rt", encoding="utf-8") as f:
        assert len(f.readlines()) == 2          # two runs, two gzip members, read as one file
    assert len(market.read(tmp_path)) == 3
    text = market.summary(market.read(tmp_path), 30)
    assert "Python" in text and "Bosch" in text
    removed = market.prune(tmp_path, limit=1)
    assert removed == ["2026-12-01.jsonl.gz"]   # the newest day always stays


def test_level_filter_holds_back_senior_roles():
    f = Filters(include=["developer*", "engineer*"], level=["senior", "lead"])
    senior = Job("1", "Senior Developer", "u")
    assert not f.matches(senior) and f.matches(senior, ignore_level=True)
    assert f.matches(Job("2", "Developer", "u"))


def test_off_folder_writes_nothing():
    mlog = market.MarketLog(None, "student")
    mlog.add("X", "rss", Job("1", "t", "u"), "alerted")
    assert mlog.flush() == 0


def test_check_round_writes_market_log(tmp_path, monkeypatch):
    from dataclasses import replace as dc_replace
    from jobwatcher.config import load
    from jobwatcher.store import Store
    from jobwatcher.watcher import check_once
    from test_jobwatcher import Recorder, write_config

    cfg = load(write_config(tmp_path))
    cfg = dc_replace(cfg, market_log=tmp_path / "market", watcher="fulltime")
    c = cfg.companies[0]
    c.type, c.options = "greenhouse", {"company": "acme"}
    c.filters = Filters(include=["developer*"], level=["senior"])
    jobs = [Job("1", "Developer", "https://a/1", "Berlin")]
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda co: list(jobs))
    monkeypatch.setattr("jobwatcher.watcher.page_description", lambda url: "Python und Docker, sehr gute Deutschkenntnisse")
    store, rec = Store(cfg.database), Recorder()
    check_once(cfg, store, [rec])                       # first check: saved silently, not logged
    assert not (tmp_path / "market").exists()
    jobs += [Job("2", "Python Developer", "https://a/2", "Berlin"), Job("3", "Senior Developer", "https://a/3", "Berlin")]
    check_once(cfg, store, [rec])
    lines = {x["title"]: x for x in market.read(tmp_path / "market")}
    assert lines["Python Developer"]["status"] == "alerted"
    assert lines["Python Developer"]["tech"] == ["Python", "Docker"]       # read from its page
    assert lines["Senior Developer"]["status"] == "not alerted: senior or lead role"
    assert [j.title for _, sent in rec.sent for j in sent] == ["Python Developer"]
    store.close()


def test_no_homeoffice_is_not_remote_and_funding_is_no_salary():
    def line(text):
        return market.entry("student", "Acme", "html", Job("1", "Werkstudent Data", "", "Berlin", category=text), "new")
    assert line("Kein Homeoffice möglich.")["remote"] == ""
    assert line("Homeoffice möglich.")["remote"] == "home office possible"      # how many days?
    assert line("Mobiles Arbeiten und flexible Zeiten.")["remote"] == "home office possible"
    assert line("100 % Homeoffice möglich.")["remote"] == "remote"
    assert line("Hybrid, Homeoffice möglich.")["remote"] == "hybrid"
    assert line("We raised EUR 120.000.000 in funding")["salary"] == ""
    assert line("EUR 55.000 bis 65.000 im Jahr")["salary"] == "eur 55.000 bis 65.000"
    assert line("Du bekommst 1.200 € pro Monat")["salary"] == "1.200 € pro monat"
    assert line("We pay €17.50 per hour")["salary"] == "€17.50 per hour"
    for text in ("Remote work is not possible", "Remote work not available", "Remote isn't possible", "Homeoffice ist leider nicht möglich"):
        assert line(text)["remote"] == "", text
    assert line("Remote work is possible")["remote"] == "remote"


def test_job_whose_page_cannot_be_read_is_judged_again(tmp_path, monkeypatch):
    from jobwatcher.config import load
    from jobwatcher.http import FetchError
    from jobwatcher.store import Store
    from jobwatcher.watcher import PAGE_TRIES, check_once
    from test_jobwatcher import Recorder, write_config

    cfg = load(write_config(tmp_path))
    c = cfg.companies[0]
    c.type, c.options = "greenhouse", {"company": "acme"}
    c.filters = Filters(include=["werkstudent*"], field=["python"], only_field=True)
    jobs, error, asked = [], ["HTTP 503 from https://a"], []

    def page(url):
        asked.append(url)
        if error[0]:
            raise FetchError(error[0])
        return "Python"

    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda co: list(jobs))
    monkeypatch.setattr("jobwatcher.watcher.page_description", page)
    store, rec = Store(cfg.database), Recorder()

    def titles():
        return [j.id for _, sent in rec.sent for j in sent]
    check_once(cfg, store, [rec])
    jobs.append(Job("1", "Werkstudent (m/w/d)", "https://a/1", "Berlin"))
    check_once(cfg, store, [rec])
    assert titles() == []
    error[0] = ""
    for _ in range(3):
        check_once(cfg, store, [rec])
    assert titles() == ["1"]                                    # second try worked; alerted once only
    for job_id, error[0], tries in (("2", "HTTP 404 from https://a", 1), ("3", "Timed out", PAGE_TRIES)):
        asked.clear()
        jobs.append(Job(job_id, "Werkstudent (m/w/d)", f"https://a/{job_id}", "Berlin"))
        for _ in range(PAGE_TRIES + 3):
            check_once(cfg, store, [rec])
        assert len(asked) == tries
    store.close()


def test_an_answer_that_breaks_off_is_an_error(monkeypatch):
    import socket
    import threading
    import pytest
    from jobwatcher import http
    server = socket.create_server(("127.0.0.1", 0))
    bodies = [b"half", b"half", b"half", b"x" * 10]

    def serve():
        for body in bodies:
            con, _ = server.accept()
            con.recv(4096)
            con.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n" + body)
            con.close()
    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(http, "RETRY_DELAYS", [0, 0])
    monkeypatch.setattr(http, "_wait_turn", lambda host: None)
    url = f"http://127.0.0.1:{server.getsockname()[1]}/"
    with pytest.raises(http.FetchError, match="IncompleteRead"):
        http.request(url)
    assert http.request(url) == b"x" * 10          # broke off once, whole at the second try
    server.close()


def test_check_fails_when_every_contacted_site_fails(tmp_path, monkeypatch):
    from jobwatcher import cli
    from jobwatcher.watcher import CheckResult
    from test_jobwatcher import write_config
    path = write_config(tmp_path)
    names = [c.name for c in cli.load(path).companies]
    monkeypatch.setattr(cli, "make_notifiers", lambda *a, **k: [], raising=False)

    def run(**found):
        monkeypatch.setattr(cli, "check_once", lambda *a, **k: CheckResult(**found))
        return cli.main(["--config", str(path), "check"])
    assert run(failed={names[0]: "timed out"}, not_due=names[1:]) == 1
    assert run(failed={}, not_due=names) == 0


def test_every_setting_in_the_config_is_known():
    """A misspelled key ("max_page") would be ignored without a word."""
    import tomllib
    from pathlib import Path
    root = Path(__file__).parent.parent
    code = "".join(p.read_text(encoding="utf-8") for p in (root / "src" / "jobwatcher").glob("*.py"))
    unknown = set()
    for name in ("config.toml", "fulltime.toml"):
        data = tomllib.loads((root / name).read_text(encoding="utf-8-sig"))
        for block in [data.get("settings", {}), *data.get("company", []), *data.get("override", {}).values()]:
            unknown |= {f"{name}: {key}" for key in block if f'"{key}"' not in code and f"'{key}'" not in code}
    assert not unknown


def test_an_alert_that_fails_is_sent_again_once(tmp_path, monkeypatch):
    from dataclasses import replace
    from jobwatcher.config import load
    from jobwatcher.notify import PushStyle
    from jobwatcher.store import Store
    from jobwatcher.watcher import check_once
    from test_jobwatcher import write_config

    class Phone(PushStyle):
        name = "ntfy"

        def __init__(self):
            self.down, self.got = set(), []

        def push(self, title, message, url):
            if url in self.down:
                raise RuntimeError("HTTP 429")
            self.got.append(url)

    cfg = load(write_config(tmp_path))
    c = cfg.companies[0]
    c.type, c.options = "greenhouse", {"company": "acme"}
    c.filters = Filters(include=["werkstudent*"])
    jobs = []
    monkeypatch.setattr("jobwatcher.watcher.fetch_jobs", lambda co: list(jobs))
    store, phone, other = Store(cfg.database), Phone(), Phone()
    check_once(cfg, store, [phone], fulltime_notifiers=[other])
    jobs += [Job("1", "Werkstudent A", "https://a/1", "Berlin"), Job("2", "Werkstudent B", "https://a/2", "Berlin")]
    phone.down = {"https://a/1"}
    check_once(cfg, store, [phone], fulltime_notifiers=[other])
    assert phone.got == ["https://a/2"] and len(store.unsent()) == 1       # the other job still got through
    check_once(cfg, store, [phone], fulltime_notifiers=[other])
    assert len(store.unsent()) == 1                                       # still down: kept
    phone.down = set()
    for _ in range(3):
        check_once(cfg, store, [phone], fulltime_notifiers=[other])
    assert phone.got == ["https://a/2", "https://a/1"] and not store.unsent() and not other.got

    full = replace(jobs[0], fulltime=True)
    store.keep_unsent("Acme", [("ntfy", full)])
    check_once(cfg, store, [phone])                                       # no full-time channel: never the student one
    assert len(phone.got) == 2 and len(store.unsent()) == 1
    store.db.execute("UPDATE unsent SET since = '2026-01-01T00:00:00+00:00'")
    check_once(cfg, store, [phone], fulltime_notifiers=[other])
    assert not store.unsent() and not other.got                           # too old: given up
    store.close()
