"""One job, one alert, also across job boards (2026-12-25: 5 of 28 alerts were copies of jobs already read on
the employer's own site)."""

import pytest

from jobwatcher import watcher
from jobwatcher.config import load
from jobwatcher.models import Job
from jobwatcher.notify import Notifier
from jobwatcher.sources import rss_jobs
from jobwatcher.store import Store, same_opening, workday_link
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


def _workday(site, place, slug, title, town, host="db.wd3.myworkdayjobs.com"):
    return Job(f"/job/{place}/{slug}", title, f"https://{host}/{site}/job/{place}/{slug}", town)


def test_a_workday_job_on_two_sites_of_one_employer_alerts_once(store):
    # Real: Deutsche Bank and Postbank share a host; the same job is R0456000-2 on one site, R0456000-1 on the other.
    first = _workday("DBWebsite", "Bonn-Kundenallee", "Werkstudent-Data-Analytics--m-w-d-_R0456000-2", "Werkstudent Data Analytics (m/w/d)", "Bonn, Germany")
    store.record("Deutsche Bank", [first])
    copy = _workday("PBWebsite", "Bonn-Kundenallee", "Werkstudent-Data-Analytics--m-w-d-_R0456000-1", "Werkstudent Data Analytics (m/w/d)", "Bonn, Germany")
    assert store.seen_elsewhere("Postbank", copy) is None                       # the ids differ
    assert store.same_requisition("Postbank", copy, {copy.id}) == "Deutsche Bank"
    # The first copy is only in Madrid, where nothing is alerted: the job in Bonn is news.
    assert store.same_requisition("Postbank", copy, set(), wanted=lambda saved: "Germany" not in saved.location) is None
    # Another job under the same number, another number, another employer's host.
    for other in (_workday("PBWebsite", "Bonn", "Werkstudent-Marketing_R0456000-1", "Werkstudent Marketing", "Bonn"),
                  _workday("PBWebsite", "Bonn", "Werkstudent-Data-Analytics--m-w-d-_R0456001", "Werkstudent Data Analytics (m/w/d)", "Bonn"),
                  _workday("PBWebsite", "Bonn", "Werkstudent-Data-Analytics--m-w-d-_R0456000-1", "Werkstudent Data Analytics (m/w/d)", "Bonn", "x.wd3.myworkdayjobs.com")):
        assert store.same_requisition("Postbank", other, set()) is None, other.url
    # A saved title read from the link has lost its umlauts; the links are the same.
    store.record("Deutsche Bank", [_workday("DBWebsite", "Kln", "Werkstudent-Knstliche-Intelligenz_R0456777", "Werkstudent Knstliche Intelligenz", "Kln")])
    assert store.same_requisition("Postbank", _workday("PBWebsite", "Kln", "Werkstudent-Knstliche-Intelligenz_R0456777-1",
                                                       "Werkstudent Künstliche Intelligenz", "Köln"), set()) == "Deutsche Bank"


def test_a_workday_job_whose_link_changes_its_place_alerts_once(store):
    # Real: Aareon's JR101726 moved from /job/Mnchen/ to /job/Dortmund/ after five days.
    host = "aareon.wd103.myworkdayjobs.com"
    slug = "Werkstudent-Data--m-w-d-_JR101726"
    store.record("Aareon", [_workday("Careers", "Mnchen", slug, "Werkstudent Data (m/w/d)", "München; Dortmund", host)])
    moved = _workday("Careers", "Dortmund", slug, "Werkstudent Data (m/w/d)", "Dortmund; München", host)
    assert store.same_requisition("Aareon", moved, {moved.id}) == "Aareon"
    assert store.same_requisition("Aareon", moved, {moved.id, f"/job/Mnchen/{slug}"}) is None    # both new in this round: one must alert
    # Posted again on the same site ("-1") is a matter for the repost rules.
    again = _workday("Careers", "Mnchen", slug + "-1", "Werkstudent Data (m/w/d)", "München", host)
    assert store.same_requisition("Aareon", again, {again.id}) is None


def test_the_number_in_a_workday_link():
    base = "https://acme.wd3.myworkdayjobs.com/en-US/Jobs/job/Berlin/"
    assert workday_link(base + "Data-Analyst_JR_2024_00123")[1:] == ("jr_2024_00123", "data-analyst")     # after the first "_"
    assert workday_link(base + "Data-Analyst_-1")[1] == "" and workday_link(base + "Data-Analyst")[1] == ""    # ista has jobs without a number
    assert workday_link("https://jobs.example.com/job/Data_R0456000") == ("", "", "")
    shared = "https://wd3.myworkdaysite.com/en-US/recruiting/{}/Careers/job/Berlin/Data-Analyst_R12345"
    assert workday_link(shared.format("acme"))[0] != workday_link(shared.format("other"))[0]              # many employers on one host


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


def test_open_list_shows_one_opening_once():
    """The town in the title, or umlauts lost in Workday's links (Voith, ING, Bertelsmann, 2026-12-25)."""
    from jobwatcher import open_page

    def row(company, title, place="", board=""):
        return "", company, Job(id=company + title, title=title, url=f"https://example.com/{len(title)}", location=place, employer=board)

    def shown(*rows):
        return [[c for _, c, _ in found] for found in open_page._openings(list(rows))]

    assert shown(row("Agency", "Werkstudent (m|w|d) Reporting & Data", "Heidenheim an der Brenz, Germany", "Voith SE & Co. KG"),
                 row("Voith", "Werkstudent (m|w|d) Reporting & Data (Heidenheim, BW (DE))")) == [["Voith", "Agency"]]
    assert shown(row("ING", "Praktikant Digitale Vermgensverwaltung w m d", "Frankfurt"),
                 row("Agency", "Praktikant Digitale Vermögensverwaltung (m/w/d)", "Frankfurt am Main", "ING Deutschland")) == [["ING", "Agency"]]
    assert shown(row("Bertelsmann", "Gütersloh Werkstudent Prozessoptimierung mit KI (mwx)"),
                 row("Bertelsmann (international)", "Werkstudent Prozessoptimierung mit KI (m/w/x)", "Gütersloh, Germany")) == [["Bertelsmann", "Bertelsmann (international)"]]
    # Another job, or another employer, stays a line of its own.
    assert len(shown(row("Voith", "Werkstudent Reporting"), row("Voith", "Werkstudent Reporting Controlling"))) == 2
    assert len(shown(row("Voith", "Werkstudent Reporting & Data (Heidenheim)"), row("Agency", "Werkstudent Reporting & Data", "Heidenheim", "Zeiss"))) == 2
