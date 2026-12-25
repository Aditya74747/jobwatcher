"""One job, one alert, also across job boards (2026-12-25: 5 of 28 alerts were copies of jobs already read on
the employer's own site)."""

import pytest

from jobwatcher import watcher
from jobwatcher.config import load
from jobwatcher.models import Job
from jobwatcher.notify import Notifier
from jobwatcher.sources import rss_jobs
from jobwatcher.store import Store, same_opening
from jobwatcher.watcher import check_once

AGENCY = "Jobbörse Arbeitsagentur"


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "jobs.db")
    yield s
    s.close()


def test_the_five_real_copies_are_held(store):
    store.record("TYTAN Technologies GmbH", [Job("a1", "Working Student – Data Engineering & MLOps (m/f/d)", "u", "Munich, Bayern, Germany")])
    store.record("Celonis", [Job("a2", "Working Student - Query Engine / Database Systems", "u", "Munich, Germany")])
    store.record("Teampicnic", [Job("a3", "Working Student - Business Analyst", "u", "Amsterdam, North Holland, Netherlands"),
                                Job("a4", "Working Student - Business Analyst (m/w/d)", "u", "Düsseldorf, North Rhine-Westphalia, Germany")])
    store.record("Voith", [Job("a5", "Werkstudent (m|w|d) Engineering Management &amp; Reporting (Heidenheim, BW (DE))", "u"),
                           Job("a6", "Working Student (m|f|d) Engineering Standardization &amp; Data Management (Heidenheim, BW (DE))", "u")])
    for title, place, employer, own in (
        ("Working Student – Data Engineering & MLOps (m/f/d)", "Munich, Bayern, Germany", "TYTAN Technologies GmbH", "TYTAN Technologies GmbH"),
        ("Working Student - Query Engine / Database Systems", "Munich", "celonis", "Celonis"),
        ("Working Student - Business Analyst (m/w/d)", "Düsseldorf, North Rhine-Westphalia", "Teampicnic", "Teampicnic"),
        ("Werkstudent (m|w|d) Engineering Management & Reporting", "Heidenheim an der Brenz, Germany", "Voith SE & Co. KG", "Voith"),
        ("Werkstudent (m|w|d) Engineering Standardization & Data Management", "Heidenheim an der Brenz, Germany", "Voith SE & Co. KG", "Voith"),
    ):
        assert store.listed_by_employer("Arbeitnow", Job("b", title, "u", place, employer=employer)) == own, title


def test_other_jobs_still_alert(store):
    store.record("Voith", [Job("1", "Werkstudent Engineering Management & Reporting", "u", "Heidenheim, Germany")])
    store.record("Teampicnic", [Job("2", "Working Student - Business Analyst", "u", "Amsterdam, Netherlands")])
    for title, employer in (("Werkstudent Engineering Management", "Voith SE & Co. KG"), ("Werkstudent Engineering Management & Reporting", "Andere GmbH"),
                            ("Werkstudent Reporting", "")):
        assert store.listed_by_employer(AGENCY, Job("b", title, "u", "Heidenheim", employer=employer)) is None, (title, employer)
    # The employer's own copy is only abroad, where nothing is alerted: the job in Düsseldorf is news.
    job = Job("b", "Working Student - Business Analyst", "u", "Düsseldorf", employer="Picnic")
    assert store.listed_by_employer("Arbeitnow", job, wanted=lambda saved: "Netherlands" not in saved.location) is None
    assert store.listed_by_employer("Arbeitnow", job) == "Teampicnic"


def test_a_saved_title_may_carry_the_place_but_nothing_else():
    job = Job("b", "Werkstudent Data Analytics (m/w/d)", "u", "München, Germany")
    assert same_opening("München Werkstudent Data Analytics (mwd)", "", job)
    assert same_opening("Werkstudent Data Analytics (Munchen, BY (DE))", "", job)
    assert not same_opening("Werkstudent Data Analytics Vertrieb", "München", job)
    assert not same_opening("Werkstudent Data Analytics II", "München", job)
    assert not same_opening("Senior Werkstudent Data Analytics", "", job)
    assert same_opening("Werkstudent R&amp;D Data (m/w/d)", "", Job("b", "Werkstudent R&D Data", "u"))


def test_a_long_title_without_an_employer_is_found_with_umlauts(store):
    title = "Masterarbeit – Künstliche Intelligenz für die Prognose von Lastflüssen"
    store.record("Forschungszentrum Jülich", [Job("j1", title, "u")])
    assert store.listed_by_employer("hochschul-job.de", Job("h", title.replace("–", "-"), "u")) == "Forschungszentrum Jülich"


def test_the_board_first_and_the_employers_site_later(store):
    board = Job("b1", "Werkstudent Business Analytics (m/w/d)", "u", "München, Germany", employer="Muster Handels GmbH")
    store.board_alerted(AGENCY, board, "student")
    own = Job("o1", "Working Student Business Analytics (f/m/d)", "u", "Munich, Bavaria")
    assert store.alerted_by_board("Muster Handels", own, "student") == AGENCY
    assert store.alerted_by_board("Muster Handels", Job("o2", own.title, "u", "Hamburg"), "student") is None     # another town
    assert store.alerted_by_board("Muster Handels", Job("o3", own.title, "u", ""), "student") == AGENCY          # unknown place
    assert store.alerted_by_board("Muster Handels", own, "fulltime") is None                                     # the other search
    assert store.alerted_by_board("Anders AG", own, "student") is None
    assert store.alerted_by_board("Arbeitnow", Job("o4", own.title, "u", "München", employer="Muster Handels"), "student") == AGENCY   # two boards
    assert store.alerted_by_board(AGENCY, board, "student") is None                                              # its own alert
    store.board_alerted(AGENCY, Job("b2", "Werkstudent Data", "u", "Berlin"), "student")                         # no employer named: nothing kept
    assert store.db.execute("SELECT count(*) FROM board_alerts").fetchone()[0] == 1


@pytest.mark.parametrize("title, want, place", [
    ("Werkstudent Reporting (Heidenheim, BW (DE))", "Werkstudent Reporting", "Heidenheim, Germany"),
    ("Praktikant (m/w/d) Data (Garching (DE))", "Praktikant (m/w/d) Data", "Garching, Germany"),
    ("Buyer (Brossard, Quebec (CA))", "Buyer", "Brossard, CA"),
    ("Werkstudent Data (m/w/d)", "Werkstudent Data (m/w/d)", ""),
    ("Working Student Master Data (Berlin, BE, DE)", "Working Student Master Data", "Berlin, Germany"),
    ("Intern Data (Gent, BE)", "Intern Data", "Gent, Belgium"),
])
def test_places_in_feed_titles(title, want, place):
    job = rss_jobs(f"<rss><channel><item><title>{title}</title><link>https://x/1</link></item></channel></rss>".encode())[0]
    assert (job.title, job.location) == (want, place)


class Phone(Notifier):
    name = "phone"

    def __init__(self):
        self.got = []

    def send(self, company, jobs):
        self.got += [(company, j.title) for j in jobs]


def test_whole_rounds_alert_once_whoever_lists_the_job_first(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text("""
[filters]
include = ["werkstudent", "working student"]
[[company]]
name = "Board"
type = "arbeitnow"
[[company]]
name = "Muster"
type = "greenhouse"
board = "muster"
""", encoding="utf-8")
    cfg = load(tmp_path / "config.toml")
    listed = {"Board": [], "Muster": []}
    monkeypatch.setattr(watcher, "fetch_jobs", lambda c: list(listed[c.name]))
    store, phone = Store(tmp_path / "x.db"), Phone()

    def run():
        return check_once(cfg, store, [phone], force_all=True)
    run()
    # The board first, the employer's own site a round later.
    listed["Board"].append(Job("b-0001", "Werkstudent Data Analytics (m/w/d)", "u1", "Berlin", employer="Muster GmbH"))
    run()
    listed["Muster"] += [Job("m-0001", "Working Student Data Analytics", "u2", "Berlin, Germany"),
                         Job("m-0002", "Working Student Data Analytics", "u3", "Hamburg, Germany"),
                         Job("m-0003", "Working Student Software", "u4", "Berlin, Germany")]
    held = run().duplicates
    assert [j.id for j, _ in held["Muster"]] == ["m-0001"]
    # The employer first, the board later.
    listed["Board"].append(Job("b-0002", "Werkstudent Software", "u5", "Berlin", employer="Muster GmbH"))
    assert [j.id for j, _ in run().duplicates["Board"]] == ["b-0002"]
    assert phone.got == [("Board", "Werkstudent Data Analytics (m/w/d)"), ("Muster", "Working Student Data Analytics"), ("Muster", "Working Student Software")]
    store.close()
