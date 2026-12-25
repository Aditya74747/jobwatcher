"""Full-time jobs only if fully remote ([remote_only] in fulltime.toml), and the feeds of remote-job boards."""
import json
from pathlib import Path

import pytest

from jobwatcher import open_page, sources, watcher
from jobwatcher.config import Company, countries_of, load
from jobwatcher.models import Job
from jobwatcher.store import Store, same_job_key
from jobwatcher.watcher import check_once

ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="module")
def cfg():
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("JOBWATCHER_NTFY_TOPIC", "student-topic")
        mp.delenv("JOBWATCHER_NTFY_TOPIC_FULLTIME", raising=False)
        return load(ROOT / "config.toml")


@pytest.fixture(scope="module")
def remote(cfg):
    return cfg.fulltime.filters


def test_it_needs_no_topic_and_asks_no_site_twice(cfg):
    assert cfg.fulltime.page_only and not cfg.fulltime_problem and not cfg.fulltime.searches and not cfg.fulltime.notify
    assert sum(bool(c.fulltime) for c in cfg.companies) > 4000


@pytest.mark.parametrize("title,place,live", [
    ("Software Engineer", "Remote - Germany", ["Germany"]),
    ("Data Engineer", "Europe, Remote", ["Europe"]),
    ("Backend Developer", "Remote, worldwide", ["Worldwide"]),
    ("Python Developer", "Remote", []),
    ("Python Developer (Remote)", "", []),
    ("Data Scientist", "Remote - US", ["USA"]),
    ("Software Engineer", "Remote, India", ["India"]),
    ("Machine Learning Engineer", "Toronto, Canada (Remote)", ["Canada"]),
    ("DevOps Engineer", "Remote; Berlin", ["Germany"]),
    ("DevOps Engineer", "Remote - APAC", ["Asia"]),
    ("Data Engineer", "Remote - United States; India", ["USA", "India"]),
    # Internships and other student jobs too, when the student list doesn't have them (owner, 2026-12-25).
    ("Software Engineering Intern", "Remote - US", ["USA"]),
    ("Data Science Intern", "Remote - India", ["India"]),
    ("Master Thesis Machine Learning", "Remote - Canada", ["Canada"]),
])
def test_remote_jobs_in_the_ten_countries_pass(remote, title, place, live):
    job = Job("x", title, "u", place)
    assert remote.why_not(job) == "" and sorted(remote.live_in(job)) == sorted(live)


@pytest.mark.parametrize("title,place", [
    ("Software Engineer", "Berlin"),
    ("Software Engineer", ""),
    ("Software Engineer", "Hybrid Remote - Berlin"),
    ("Software Engineer", "Berlin, 2 days remote"),
    ("Software Engineer", "Remote - Portugal"),
    ("Software Engineer", "Remote - Brazil"),
    ("Software Engineer", "Remote, France"),
    ("Senior Software Engineer", "Remote - Germany"),
    ("Accountant", "Remote - Germany"),
    ("Werkstudent Software Engineering", "Remote - Germany"),
    ("AI Training Contributor", "Remote - US"),
    ("Software Engineer - Brazil", "Remote"),
    ("Software Engineering Intern", "New York"),            # not remote
    ("Marketing Intern", "Remote - US"),                    # no IT
    ("Software Engineering Intern", "Remote - Brazil"),
])
def test_everything_else_stays_out(remote, title, place):
    assert not remote.matches(Job("x", title, "u", place))


def test_a_job_stands_in_one_list_only(cfg, remote):
    for title, place in (("Werkstudent Software Engineering", "Remote - Germany"), ("Data Science Intern", "Remote, France"), ("Data Science Intern", "Remote - US"), ("Software Engineer", "Remote - US")):
        job = Job("x", title, "u", place)
        assert cfg.filters.matches(job) != remote.matches(job), (title, place)


def test_a_long_list_of_countries_keeps_the_ones_we_know():
    many = [f"Land {n}" for n in range(30)] + ["India", "Germany"]
    assert sources._live_in(many).startswith("Remote - Germany; India; Land 0") and sources._live_in(many).endswith("and 20 other countries")
    assert sources._live_in([f"Land {n}" for n in range(120)]) == "Remote - Worldwide" == sources._live_in([])


def test_the_student_search_never_takes_a_full_time_job(cfg):
    assert not cfg.filters.matches(Job("x", "Software Engineer", "u", "Remote - Germany"))


# --- the student search: Germany only --------------------------------------------------

@pytest.mark.parametrize("title,place", [
    ("Stage - Développeur logiciel", ""),               # a French ad that names no place (Aisha, 2026-12-25)
    ("Stage Data Analyst", "Villeurbanne"),             # a town that only towns.txt knows
    ("Tirocinio Software Developer", ""),
    ("Data Science Intern", "Boulogne-Billancourt"),
])
def test_student_jobs_abroad_are_dropped(cfg, title, place):
    assert not cfg.filters.matches(Job("x", title, "u", place))


@pytest.mark.parametrize("title,place", [
    ("Werkstudent Softwareentwicklung", ""),
    ("Data Science Intern", ""),
    ("Data Science Intern", "Weiterstadt"),
    ("Stage Data Analyst", "Berlin"),
    ("Data Science Intern", "Remote, France"),
    ("Praktikum Softwareentwicklung - Göppingen, Bade", ""),
])
def test_german_and_remote_student_jobs_stay(cfg, title, place):
    assert cfg.filters.matches(Job("x", title, "u", place))


def test_an_employer_in_one_country_gets_its_place(monkeypatch):
    monkeypatch.setitem(sources.READERS, "umantis", lambda c: [Job("1", "Praktikum IT", "u"), Job("2", "Praktikum IT", "u", "Berlin")])
    jobs = sources.fetch_jobs(Company("BFH", "umantis", {"default_place": "Switzerland"}, None))
    assert [j.location for j in jobs] == ["Switzerland", "Berlin"]


def test_towns_and_their_countries():
    assert countries_of("Villeurbanne") == ["France"] and countries_of("Weiterstadt") == ["Germany"]
    assert countries_of("Internship") == [] and countries_of("Somewhere Else") == []


# --- one job, one line -----------------------------------------------------------------

def test_small_marks_in_a_title_make_no_second_job():
    key = lambda t: same_job_key(t)          # noqa: E731
    assert key("Data Operator Intern (Teleops) (Mensch)") == key("Data Operator Intern (Teleops) (human)")
    assert key("Werkstudent IT - copy") == key("Werkstudent IT") == key("Werkstudent IT (dmwx)")
    assert key("Copy Editor Intern") != key("Editor Intern")


# --- the boards ------------------------------------------------------------------------

def board(site):
    return Company("Board", "remoteboard", {"site": site, "many_employers": True}, None)


def test_a_remote_board_names_the_employer_and_where_you_may_live(monkeypatch):
    answer = [{"legal": "terms"}, {"id": "7", "position": "Data Engineer", "company": "Acme", "location": "Germany",
                                   "url": "https://remoteok.com/7", "date": "2026-12-24T10:00:00+00:00", "description": "x"}]
    monkeypatch.setattr(sources, "get_text", lambda *a, **k: json.dumps(answer))
    [job] = sources.fetch_jobs(board("remoteok"))
    assert (job.title, job.employer) == ("Data Engineer", "Acme") and "germany" in job.location.lower() and "remote" in job.location.lower()


def test_an_unknown_board_is_an_error():
    with pytest.raises(sources.FetchError):
        sources.fetch_jobs(board("elsewhere"))


# --- a whole round: on the page, never on the phone ------------------------------------

STUDENT = """
[settings]
request_gap_seconds = 2
[filters]
include = ["werkstudent*"]
only_field = true
field = ["software*", "data"]
home = ["berlin", "germany"]
[notify.ntfy]
enabled = true
topic = "x"
[[company]]
name = "Acme"
type = "greenhouse"
board = "acme"
"""
FULLTIME = """
enabled = true
[remote_only]
enabled = true
remote = ["remote"]
[remote_only.countries]
USA = ["usa", "us"]
[filters]
include = []
"""


def test_a_round_puts_them_on_their_own_page_only(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text(STUDENT, encoding="utf-8")
    (tmp_path / "fulltime.toml").write_text(FULLTIME, encoding="utf-8")
    cfg = load(tmp_path / "config.toml")
    jobs: list[Job] = []
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: list(jobs))
    sent = []

    class Phone:
        name = "phone"

        def send(self, company, found):
            sent.extend(j.title for j in found)
    store = Store(tmp_path / "x.db")

    def run():
        check_once(cfg, store, [Phone()], force_all=True, fulltime_notifiers=[Phone()])
    run()
    jobs += [Job("100001", "Werkstudent Software", "https://x.example/1", "Berlin"),
             Job("100002", "Software Engineer", "https://x.example/2", "Remote - US"),
             Job("100003", "Data Engineer", "https://x.example/3", "Berlin")]
    run()
    assert sent == ["Werkstudent Software"]
    assert [j.title for _, _, j in store.open_jobs("fulltime")] == ["Software Engineer"]
    store.close()
    from jobwatcher import cli
    out = tmp_path / "OPEN.md"
    assert cli.main(["--config", str(tmp_path / "config.toml"), "open", "--db", str(tmp_path / "x.db"),
                     "--out", str(out), "--json", str(tmp_path / "open-jobs.json")]) == 0
    assert "Software Engineer" not in out.read_text(encoding="utf-8")
    page = (tmp_path / "OPEN-FULLTIME.md").read_text(encoding="utf-8")
    assert "x.example/2" in page and "x.example/1" not in page and "x.example/3" not in page
    [row] = [json.loads(line) for line in (tmp_path / "open-jobs-fulltime.json").read_text(encoding="utf-8").splitlines() if '"title"' in line]
    assert row["from_germany"] is False and row["live"] == ["USA"]


def test_one_ad_per_city_is_one_line():
    assert open_page._without_town("Software Engineer - Boston") == open_page._without_town("Software Engineer - Seattle")


# --- which jobs went to the phone ------------------------------------------------------

def test_the_list_says_what_went_to_the_phone(tmp_path):
    store, now = Store(tmp_path / "x.db"), "2099-01-01T10:00Z"
    jobs = [Job("1", "Werkstudent Data", "https://x.example/1", "Berlin"), Job("2", "Werkstudent KI", "https://x.example/2", "Berlin"),
            Job("3", "Werkstudent Software", "https://x.example/3", "Berlin")]
    store.record("Acme", jobs)
    log = [{"status": "alerted", "watcher": "student", "company": "Acme", "url": "https://x.example/1", "seen": now},
           {"status": "repost", "watcher": "student", "company": "Acme", "url": "https://x.example/3", "seen": now},
           {"status": "alerted", "watcher": "student", "company": "Acme", "url": "https://x.example/gone", "seen": now}]
    store.note_alerts("Acme", jobs[1:2], "student")                                   # a new alert came first (2026-12-25)
    assert store.alerts_from_log(lambda: log) == 1 and store.alerts_from_log(lambda: log) == 0        # only once
    alerts = store.alerts("student", 60)
    assert [j.id for _, _, _, j in alerts] == ["1", "2"] and store.alerts("fulltime", 60) == []
    from jobwatcher.config import Filters
    data = json.loads(open_page.data([("", "Acme", jobs[0]), ("", "Acme", jobs[2])], Filters(), alerts=alerts))
    by = {j["title"]: j for j in data["jobs"]}
    assert by["Werkstudent Data"]["alerted"] == now and "alerted" not in by["Werkstudent Software"]
    assert [j["title"] for j in data["alerts_gone"]] == ["Werkstudent KI"]          # alerted, but not open any more
    store.close()
