"""The full-time search (fulltime.toml): one project, each site read once, two sets of filters and alerts."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobwatcher import config, watcher
from jobwatcher.alert_text import describe, is_junior
from jobwatcher.config import FULLTIME_CONFIG, add_fulltime, load
from jobwatcher.models import Job
from jobwatcher.notify import Notifier
from jobwatcher.store import Store
from jobwatcher.watcher import check_once

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def cfg():
    """The real files with the whole full-time search switched on, whatever fulltime.toml says."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("JOBWATCHER_NTFY_TOPIC", "student-topic")
        cfg = load(ROOT / "config.toml")
        add_fulltime(cfg, ROOT / FULLTIME_CONFIG, force=True)
        assert cfg.fulltime and not cfg.fulltime.page_only, cfg.fulltime_problem
        return cfg


@pytest.fixture(scope="module")
def filters(cfg):
    return next(c.fulltime for c in cfg.companies if c.fulltime)


@pytest.mark.parametrize("title,place", [
    ("Software Engineer (m/w/d)", "Berlin, Germany"),
    ("Junior Data Scientist", "München"),
    ("Python Developer", "Wien, Austria"),
    ("Data Engineer", "Zürich, Switzerland"),
    ("Développeur Full Stack", "Paris, France"),
    ("DevOps Engineer", "Remote - Europe"),
    ("IT-Administrator (m/w/d)", "Weiterstadt"),
    ("SAP Berater FI/CO", "Walldorf"),
    ("Machine Learning Engineer", "Lausanne"),
    ("Fachinformatiker Anwendungsentwicklung (m/w/d)", "Stuttgart"),
    ("Backend Entwickler Java", ""),
])
def test_wanted(filters, title, place):
    assert filters.matches(Job("x", title, "u", place))


@pytest.mark.parametrize("title,place", [
    ("Werkstudent Software Engineering", "Berlin"),
    ("Internship Data Science", "Munich"),
    ("Masterarbeit KI", "Stuttgart"),
    ("Stage Développeur", "Paris"),
    ("Ausbildung Fachinformatiker", "Köln"),
    ("Software Engineer", "Amsterdam, Netherlands"),   # elsewhere in Europe, on site
    ("Software Engineer", "Austin, TX, United States"),
    ("Software Engineer", "London, United Kingdom"),
    ("Sales Manager DACH", "Berlin"),
    ("Mechanical Engineer", "Stuttgart"),
    ("Cyber Security Engineer", "Berlin"),
])
def test_not_wanted(filters, title, place):
    assert not filters.matches(Job("x", title, "u", place))


@pytest.mark.parametrize("title", ["Senior Software Engineer", "Lead Data Engineer", "Head of Data",
                                   "Teamleiter IT (m/w/d)", "Solution Architect Cloud", "Principal ML Engineer"])
def test_senior_roles_are_logged_not_alerted(filters, title):
    job = Job("x", title, "u", "Berlin")
    assert not filters.matches(job) and filters.matches(job, ignore_level=True)
    assert not filters.student_candidate(job)      # and their Workday pages stay closed


@pytest.mark.parametrize("title, senior", [
    ("Junior Data Engineer (Head Office)", False), ("Data Analyst - Lead Generation", False),
    ("Junior Software Engineer - Architect Team", False), ("Senior Manager Data Graduate Program", True),
    ("Lead Data Engineer, Lead Generation", True)])
def test_the_first_level_word_decides(filters, title, senior):
    assert filters.matches(Job("x", title, "u", "Berlin")) is not senior


def test_a_file_saved_by_powershell_still_loads(tmp_path):
    from jobwatcher.config import load
    from test_jobwatcher import write_config
    path = write_config(tmp_path)
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())       # its UTF-8 starts with a byte-order mark
    assert load(path).companies


def test_a_workday_page_is_opened_only_for_it_titles(filters):
    assert filters.student_candidate(Job("x", "Data Engineer", "u", "Berlin"))
    assert not filters.student_candidate(Job("x", "Nurse", "u", "Berlin"))


def test_the_student_search_is_unchanged(cfg):
    assert cfg.filters.matches(Job("x", "Werkstudent Software Engineering", "u", "Berlin"))
    assert not cfg.filters.matches(Job("x", "Software Engineer", "u", "Berlin"))


def test_searches(cfg):
    by_name = {c.name: c for c in cfg.companies}
    searches = {config.base_name(c.name): c for c in cfg.fulltime.searches}
    # The Agency is asked for words, so it needs its own search; a board that lists all its jobs doesn't.
    agency = searches["Jobbörse Arbeitsagentur"]
    assert agency.options["params"] == {"angebotsart": 1} and "Data Scientist" in agency.options["search"]
    assert agency.fulltime_junior_only and not agency.student and by_name["Jobbörse Arbeitsagentur"].fulltime is None
    assert by_name["Arbeitnow"].fulltime_junior_only and "Arbeitnow" not in searches
    assert by_name["SAP"].fulltime and "SAP" not in searches          # read without words since 2026-12-25
    assert by_name["Zalando"].fulltime and "Zalando" not in searches   # read from its sitemap since 2026-12-25
    assert searches["Diehl"].options["search"] == ["Software", "Developer", "Entwickler", "Data", "Cloud", "SAP", "KI", "AI"]
    assert by_name["Henkel"].fulltime and "Henkel" not in searches     # its `search` holds page numbers
    assert searches["Mercedes-Benz"].options["codes"] == [] and by_name["Mercedes-Benz"].options["codes"] == ["19", "25", "20"]
    assert by_name["Lufthansa Group"].fulltime and "Lufthansa Group" not in searches     # every level is read once, for both
    for name in ("University chair thesis topics (CS, data, AI)", "Stellenticket (university job portals)"):
        assert by_name[name].fulltime is None and name not in searches
    # Read from a student page in config.toml: the full-time search has its own address, the student one stays.
    for name, student, fulltime in (("CHECK24", "career_levels=studentin", "?page={search}"),
                                    ("Siemens Energy", "SearchJobsStudents", "/jobs/Jobs/"),
                                    ("Brose", "jobs-studenten", "sitemap_de.xml")):
        assert student in by_name[name].options["url"] and fulltime in searches[name].options["url"]
        assert by_name[name].fulltime is None and student not in searches[name].options["url"]
    assert "{search}" not in searches["Siemens Energy"].options["url"]
    offsets = [json.loads(bytes.fromhex(s))["offset"] for s in searches["Fresenius"].options["search"]]
    assert offsets == [0, 20, 40] and searches["Fresenius"].options["search"] != by_name["Fresenius"].options["search"]
    judged = sum(bool(c.fulltime) for c in cfg.companies)
    assert judged > 4000 and 50 < len(searches) < 250
    # Everything else about a search is the company's: only what is fetched for it changes.
    assert searches["Diehl"].options["url"] == by_name["Diehl"].options["url"]


def test_every_name_in_the_file_exists(cfg):
    import tomllib
    data = tomllib.loads((ROOT / FULLTIME_CONFIG).read_text(encoding="utf-8"))
    names = {c.name for c in cfg.companies}
    assert not (set(data["override"]) | set(data["settings"]["student_only"])) - names


def test_alert_wording():
    assert describe("SAP", Job("x", "Software Developer", "u", "Walldorf", fulltime=True))[0] == "💼 Full-time · SAP"
    assert describe("SAP", Job("x", "Junior Software Developer", "u", fulltime=True))[0] == "🌱 Full-time junior · SAP"
    assert is_junior("Berufseinsteiger Data Analyst") and not is_junior("Softwareentwickler (m/w/d)")


# --- one round, two searches ----------------------------------------------------------

STUDENT = """
[settings]
request_gap_seconds = 2
[filters]
include = ["werkstudent*"]
only_field = true
field = ["software*", "data"]
[notify.ntfy]
enabled = true
topic = "env:TOPIC_STUDENT"
[[company]]
name = "Acme"
type = "greenhouse"
board = "acme"
[[company]]
name = "Shop"
type = "html"
url = "https://shop.example/?q={search}"
search = "Werkstudent"
link_pattern = "/job/"
"""
FULLTIME = """
enabled = true
[settings]
search_terms = ["Software"]
[filters]
include = []
level = ["senior"]
[notify.ntfy]
enabled = true
topic = "env:TOPIC_FULLTIME"
"""


class Recorder(Notifier):
    name = "recorder"

    def __init__(self):
        self.sent = []

    def send(self, company, jobs):
        self.sent += [(company, j.title) for j in jobs]


def _files(tmp_path, monkeypatch, fulltime=FULLTIME, topic="b"):
    (tmp_path / "config.toml").write_text(STUDENT, encoding="utf-8")
    (tmp_path / "fulltime.toml").write_text(fulltime, encoding="utf-8")
    monkeypatch.setenv("TOPIC_STUDENT", "a")
    if topic:
        monkeypatch.setenv("TOPIC_FULLTIME", topic)
    else:
        monkeypatch.delenv("TOPIC_FULLTIME", raising=False)
    return load(tmp_path / "config.toml")


def test_each_site_is_read_once_and_each_alert_goes_to_its_own_channel(tmp_path, monkeypatch):
    cfg = _files(tmp_path, monkeypatch)
    boards = {"Acme": [], "Shop": [], "Shop [full-time]": []}
    read = []

    def fetch(c):
        read.append(c.name)
        return list(boards[c.name])
    monkeypatch.setattr(watcher, "fetch_jobs", fetch)
    store, student, full = Store(tmp_path / "x.db"), Recorder(), Recorder()

    def run():
        return check_once(cfg, store, [student], force_all=True, fulltime_notifiers=[full])
    run()
    assert sorted(read) == ["Acme", "Shop", "Shop [full-time]"]
    boards["Acme"] = [Job("100001", "Werkstudent Software", "u1"), Job("100002", "Software Engineer", "u2", "Berlin"),
                      Job("100003", "Senior Software Engineer", "u3", "Berlin"), Job("100004", "Cook", "u4", "Berlin")]
    # The site's own search returns both jobs for either word: each search alerts its own kind.
    both = [Job("200001", "Werkstudent Data", "u5", "Berlin"), Job("200002", "Data Engineer", "u6", "Berlin")]
    boards["Shop"], boards["Shop [full-time]"] = both, both
    result = run()
    assert sorted(student.sent) == [("Acme", "Werkstudent Software"), ("Shop", "Werkstudent Data")]
    assert sorted(full.sent) == [("Acme", "Software Engineer"), ("Shop", "Data Engineer")]
    assert not result.duplicates and set(result.alerted) == set(result.fulltime) == {"Acme", "Shop"}
    run()
    assert len(student.sent) == len(full.sent) == 2


@pytest.mark.parametrize("topic,why", [("a", "student topic"), ("", "TOPIC_FULLTIME")])
def test_without_a_topic_of_its_own_it_stays_off(tmp_path, monkeypatch, topic, why):
    cfg = _files(tmp_path, monkeypatch, topic=topic)
    assert cfg.fulltime is None and why in cfg.fulltime_problem
    assert all(c.fulltime is None and c.student for c in cfg.companies)


def test_switched_off_or_broken_it_never_touches_the_student_search(tmp_path, monkeypatch):
    cfg = _files(tmp_path, monkeypatch, FULLTIME.replace("enabled = true\n[settings]", "enabled = false\n[settings]"))
    assert cfg.fulltime is None and not cfg.fulltime_problem
    cfg = _files(tmp_path, monkeypatch, "enabled = tru")
    assert cfg.fulltime is None and cfg.fulltime_problem and len(cfg.companies) == 2


# --- few alerts, the rest on the page of open jobs ([alert]) ---------------------------

@pytest.mark.parametrize("title,place", [
    ("Data Scientist (m/w/d)", "Berlin, Germany"),
    ("Junior Softwareentwickler Java", "Hamburg"),
    ("Machine Learning Engineer", "Zürich; München"),        # Munich is one of its places
    ("Python Developer", "Remote"),
    ("Referent Künstliche Intelligenz", "Weiterstadt"),      # a small town that no list knows
    ("Forward Deployed Engineer", "Munich, Germany"),
    ("Trainee IT (m/w/d)", ""),
])
def test_best_fitting_jobs_alert(cfg, title, place):
    job = Job("x", title, "u", place)
    assert cfg.fulltime.filters.matches(job) and cfg.fulltime.alert.matches(job)


@pytest.mark.parametrize("title,place", [
    ("Java Entwickler (m/w/d)", "Berlin"),                   # no data, AI or beginners' word
    ("Data Engineer", "Wien, Austria"),
    ("Data Engineer", "Remote, Spain"),
    ("Data Center Engineer IT", "Frankfurt"),
    ("AI Product Manager", "Berlin"),
    ("Sales Consultant AI Software", "Berlin"),
])
def test_other_jobs_go_only_onto_the_page(cfg, title, place):
    job = Job("x", title, "u", place)
    assert cfg.fulltime.filters.matches(job) and not cfg.fulltime.alert.matches(job)


@pytest.mark.parametrize("title,wanted", [
    ("Forward Deployed Engineer (f/m/d)", True), ("Founding Engineer", True), ("Junior Solutions Architect", True),
    ("Analytics Engineer", True), ("Prompt Engineer", True), ("Site Reliability Engineer", True), ("MLOps Engineer", True),
    ("Applikationsbetreuer (m/w/d)", True), ("Technical Implementation Engineer", True),
    ("Fachinformatiker Systemintegration", True),
    ("Sales Engineer", False), ("Solution Engineer Elektrotechnik", False), ("Mechanical Test Engineer", False),
    ("Solutions Engineer Cyber Security", False), ("Entwicklungsingenieur Fahrzeugelektrik & Systemintegration", False),
    ("Senior Forward Deployed Engineer", False)])
def test_newer_job_names(filters, title, wanted):
    assert filters.matches(Job("x", title, "u", "Berlin")) is wanted


ALERT = """
[countries]
Austria = ["austria", "wien"]
[alert]
countries = ["Germany"]
titles = ["data", "junior*"]
titles_not = ["manager*"]
max_per_day = %d
"""


def _round(tmp_path, monkeypatch, limit=0, student=None):
    """One company whose first check is done; run(jobs) checks it again and returns what happened."""
    from jobwatcher.open_page import pages
    cfg = _files(tmp_path, monkeypatch, FULLTIME.replace("include = []", 'include = []\nabroad = ["austria", "wien"]') + ALERT % limit)
    cfg.companies, cfg.fulltime.searches, cfg.market_log = cfg.companies[:1], [], tmp_path / "market"
    board = []
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: list(board))
    monkeypatch.setattr(watcher, "_with_page_location", lambda job: job)
    monkeypatch.setattr(watcher, "_with_description", lambda job, unread=None: job)
    store, sent, full = Store(tmp_path / "x.db"), Recorder(), student or Recorder()
    check_once(cfg, store, [sent], force_all=True, fulltime_notifiers=[full])

    def run(*jobs):
        board.extend(jobs)
        result = check_once(cfg, store, [sent], force_all=True, fulltime_notifiers=[full])
        page = pages(store.open_jobs("fulltime"), cfg.fulltime.filters, "fulltime", best=cfg.fulltime.alert, over_limit=store.over_limit())[0]
        return result, page
    return run, sent, full, store


JOBS = [Job("300001", "Data Engineer", "https://x.example/1", "Berlin"), Job("300002", "Software Developer", "https://x.example/2", "Berlin"),
        Job("300003", "Data Analyst", "https://x.example/3", "Wien"), Job("300004", "Data Manager", "https://x.example/4", "Berlin"),
        Job("300005", "Junior Software Developer", "https://x.example/5", "Berlin"), Job("300006", "Werkstudent Data", "https://x.example/6", "Berlin")]


def test_only_the_best_alert_and_the_rest_is_on_the_page_and_in_the_log(tmp_path, monkeypatch):
    from jobwatcher import market
    run, student, full, _ = _round(tmp_path, monkeypatch)
    result, page = run(*JOBS)
    assert student.sent == [("Acme", "Werkstudent Data")]                 # as without [alert]
    assert sorted(full.sent) == [("Acme", "Data Engineer"), ("Acme", "Junior Software Developer")]
    assert result.page_only == 3 and not result.over_limit
    best, others = page.split(": others")
    assert "/1)" in best and "/5)" in best and "(2)" in best
    assert "/2)" in others and "/3)" in others and "/4)" in others and "/6)" not in page
    status = {x["title"]: x["status"] for x in market.read(tmp_path / "market") if x["watcher"] == "fulltime"}
    assert status["Data Engineer"] == "alerted" and status["Software Developer"] == "not alerted: only on the page of open jobs"
    run()
    assert len(full.sent) == 2


def test_jobs_over_the_days_limit_are_marked_and_counted(tmp_path, monkeypatch):
    from jobwatcher.report import run_summary
    run, student, full, store = _round(tmp_path, monkeypatch, limit=1)
    result, page = run(*JOBS)
    assert full.sent == [("Acme", "Junior Software Developer")]           # beginners' jobs first
    assert [j.title for j in result.over_limit["Acme"]] == ["Data Engineer"] and result.page_only == 3
    assert "[Data Engineer](https://x.example/1) (no alert: over the day's limit)" in page and page.count("over the day's limit") == 1
    summary = run_summary(result, 1)
    assert "3 on the page" in summary and "**1 good ones over the day's limit**" in summary and "x.example/1" in summary
    assert store.over_limit() == {("Acme", "300001")}                    # never saved as alerted
    assert student.sent == [("Acme", "Werkstudent Data")]                 # the limit is the full-time search's own
    run(Job("300007", "Data Steward", "https://x.example/7", "Berlin"))
    assert len(full.sent) == 1
    with store.db:                                                        # the next day
        store.db.execute("UPDATE fulltime_alerts SET at = '2026-01-01T00:00:00+00:00'")
    run(Job("300008", "Data Architect", "https://x.example/8", "Berlin"))
    assert full.sent[1:] == [("Acme", "Data Architect")]


def test_an_alert_that_fails_waits_for_the_full_time_channel(tmp_path, monkeypatch):
    class Broken(Recorder):
        def send(self, company, jobs):
            raise OSError("down")
    run, student, _, store = _round(tmp_path, monkeypatch, limit=5, student=Broken())
    run(JOBS[0])
    assert [(company, j.title, j.fulltime) for _, company, j, _ in store.unsent()] == [("Acme", "Data Engineer", True)]
    run()
    assert not student.sent and store.unsent()                            # never to the student topic


@pytest.mark.parametrize("wrong", ['countries = ["Atlantis"]', "countries = []", 'max_per_day = "many"', "titles = 5"])
def test_a_mistake_in_alert_switches_only_the_full_time_search_off(tmp_path, monkeypatch, wrong):
    cfg = _files(tmp_path, monkeypatch, FULLTIME + "[alert]\n" + wrong)
    assert cfg.fulltime is None and cfg.fulltime_problem and all(c.fulltime is None and c.student for c in cfg.companies)


def test_a_country_can_be_added(tmp_path, monkeypatch):
    text = FULLTIME.replace("include = []", 'include = []\nabroad = ["austria", "wien", "spain"]') + ALERT % 0
    alert = _files(tmp_path, monkeypatch, text.replace('["Germany"]', '["Germany", "Austria"]')).fulltime.alert
    assert alert.matches(Job("x", "Data Engineer", "u", "Wien")) and not alert.matches(Job("x", "Data Engineer", "u", "Madrid, Spain"))


def test_the_committed_file_is_remote_only():
    """Owner, 2026-12-25: full-time jobs only if fully remote. The whole search waits for January and his word."""
    import tomllib
    data = tomllib.loads((ROOT / FULLTIME_CONFIG).read_text(encoding="utf-8"))
    assert data["enabled"] is True and data["remote_only"]["enabled"] is True and len(data["remote_only"]["countries"]) == 10


def test_the_command_writes_both_pages(tmp_path, monkeypatch):
    from jobwatcher import cli
    run, *_, store = _round(tmp_path, monkeypatch)
    run(*JOBS)
    store.close()
    monkeypatch.setattr("jobwatcher.open_page.MOST_BYTES", 150)
    assert cli.main(["--config", str(tmp_path / "config.toml"), "open", "--db", str(tmp_path / "x.db"), "--out", str(tmp_path / "OPEN.md")]) == 0
    assert "Werkstudent Data" in (tmp_path / "OPEN.md").read_text(encoding="utf-8")
    files = sorted(tmp_path.glob("OPEN-FULLTIME*.md"))
    text = "".join(f.read_text(encoding="utf-8") for f in files)
    assert len(files) > 1 and all(text.count(f"x.example/{n})") == 1 for n in range(1, 6)) and "more file(s)" in text
