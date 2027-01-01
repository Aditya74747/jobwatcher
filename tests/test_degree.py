"""Jobs of other fields whose ad accepts a comparable degree: found by the ad's words, on a page of their own, alerted once if new."""

import json
import time
from dataclasses import asdict
from pathlib import Path

import pytest

from jobwatcher import http, watcher
from jobwatcher.config import load
from jobwatcher.degree import quote, worth_reading
from jobwatcher.models import Job
from jobwatcher.open_page import data, pages
from jobwatcher.sources import page_degree
from jobwatcher.store import Store
from jobwatcher.watcher import check_once

CONFIG = """
[settings]
database = "jobs.db"
request_gap_seconds = 0
skip_off_hours = false
degree_alerts_since = "2026-01-01"
[filters]
include = ["werkstudent", "praktikum"]
exclude = ["ausbildung"]
avoid = ["hr"]
field = ["data", "ki"]
only_field = true
open_degree = true
locations = ["berlin"]
home = ["berlin"]
abroad = ["paris"]
outside = ["india"]
[[company]]
name = "Muster AG"
type = "greenhouse"
board = "muster"
"""
YES = "Du studierst BWL, Kommunikation oder einen vergleichbaren Studiengang."
NO = "Du studierst Architektur oder einen vergleichbaren Studiengang."


@pytest.mark.parametrize("text", [
    "Laufendes Studium im Bereich BWL, Wirtschaftswissenschaften, Wirtschaftsingenieurwesen oder vergleichbar",
    "Eingeschriebener Student/in im Studiengang Maschinenbau oder vergleichbarer technischer Studiengang",
    "Studium in einem technischen oder naturwissenschaftlichen Fachgebiet, wie z. B. Physik oder vergleichbar",
    "Studierende der Fachrichtungen Logistik, Marketing oder vergleichbarer Studienrichtungen",
    "We welcome students from all degree disciplines and backgrounds",
    "You are enrolled in a Bachelor's degree in Marketing, Business or a related field",
    "<li>Studium der Betriebswirtschaft (m/w/d) oder &auml;hnliches</li>",
    "Die Studienrichtung ist egal, wichtig ist Neugier",
])
def test_the_ad_accepts_a_comparable_degree(text):
    assert quote("Deine Aufgaben: viel. " + text)


@pytest.mark.parametrize("text", [
    "Erfahrung in einer vergleichbaren Position",
    "Experience in a similar area is a plus",
    "Studium der Humanmedizin oder ein vergleichbarer Studiengang",
    "Fachhochschulreife oder vergleichbarer Abschluss",
    "Du bist Student der Informatik",
    # Comparable, but no studies (found in the first 2,900 real ads, 2027-01-01).
    "Als Student bei uns: Erste Erfahrung in Sales, Beratung oder vergleichbaren Rollen ist von Vorteil",
    "Werkstudent gesucht. Abgeschlossene Berufsausbildung im Bereich Büromanagement oder gleichwertige Kenntnisse",
    "Student job. Previous experience in consulting, a startup or similar dynamic environment",
    "For students. We empower our people to stay resilient and relevant in a changing world",
    "Immatrikulierter Studierender, erster Kontakt mit AutoCAD oder vergleichbarer Software wünschenswert",
    NO,
    "",
])
def test_the_ad_does_not(text):
    assert quote(text) == ""


def test_the_quote_names_the_subjects():
    assert quote("Wir bieten viel. Dein Profil: " + YES) == YES.rstrip(".")


def test_work_nobody_studies_for_is_not_read():
    assert not worth_reading("Werkstudent Lager (m/w/d)")
    assert not worth_reading("Aushilfe Kasse")
    assert worth_reading("Kassel Werkstudent Projektmanagement")
    assert worth_reading("Praktikum Marketing")


@pytest.mark.parametrize("page", [
    '<script type="application/ld+json">' + json.dumps({"@type": "JobPosting", "title": "x", "description": "<p>" + "Text. " * 100 + YES + "</p>"}) + "</script>",
    "<nav>Studium</nav><main>" + "Text. " * 100 + YES + "</main><footer>alle Studienrichtungen</footer>",
    "<div id=app></div><script>window.job = " + json.dumps({"text": YES}) + "</script>",
])
def test_the_ad_is_read_from_data_text_or_script(monkeypatch, page):
    monkeypatch.setattr("jobwatcher.sources.get_text", lambda url, **k: page)
    monkeypatch.setattr("jobwatcher.sources.final_url", lambda url: url)
    assert "vergleichbaren Studiengang" in page_degree("https://muster.example/job/1")


@pytest.fixture()
def world(tmp_path: Path, monkeypatch):
    (tmp_path / "config.toml").write_text(CONFIG, encoding="utf-8")
    cfg = load(tmp_path / "config.toml")
    w = type("World", (), {})()
    w.cfg, w.jobs, w.ads, w.asked, w.sent = cfg, [], {}, [], []

    def ad(url):
        w.asked.append(url)
        if isinstance(w.ads[url], Exception):
            raise w.ads[url]
        return quote(w.ads[url])

    def fetch(company, **k):
        while w.ads and len(w.asked) < w.expect:     # the ads are read while the checks run
            time.sleep(0.01)
        return list(w.jobs)

    class Phone:
        name = "phone"

        def send(self, company, jobs):
            w.sent += [j.title for j in jobs]

    w.expect = 0
    monkeypatch.setattr(watcher, "page_degree", ad)
    monkeypatch.setattr(watcher, "fetch_jobs", fetch)
    monkeypatch.setattr(watcher, "page_facts", lambda url: ("", ""))
    monkeypatch.setattr(watcher, "page_description", lambda url: "")
    monkeypatch.setattr(watcher, "page_location", lambda url: "")
    w.store = Store(cfg.database)

    def round(expect=0):
        w.expect = len(w.asked) + expect
        return check_once(cfg, w.store, [Phone()], force_all=True)
    w.round = round
    w.open = lambda: sorted(j.title for _, _, j in w.store.open_jobs())
    yield w
    w.store.close()


def _job(i, title, **more):
    return Job(str(i), title, f"https://muster.example/{i}", "Berlin", "2026-12-30", **more)


def _first_check(world):
    """The first check, an hour ago."""
    world.round()
    with world.store.db:
        for what in ("companies SET baselined_at = strftime('%Y-%m-%dT%H:%M:%S+00:00', baselined_at, '-1 hour')",
                     "jobs SET first_seen = strftime('%Y-%m-%dT%H:%M:%S+00:00', first_seen, '-1 hour')"):
            world.store.db.execute("UPDATE " + what)


def test_from_the_queue_to_the_page_and_the_phone(world):
    _first_check(world)
    world.jobs = [_job(1, "Werkstudent Marketing"), _job(2, "Werkstudent Architektur"), _job(3, "Werkstudent Data"), _job(4, "Werkstudent HR"),
                  _job(5, "Werkstudent Lager"), _job(6, "Praktikum Ausbildung"), _job(7, "Koch")]
    world.ads = {"https://muster.example/1": YES, "https://muster.example/2": NO}
    world.round()
    assert world.sent == ["Werkstudent Data"] and world.open() == ["Werkstudent Data"] and not world.asked
    result = world.round(expect=2)
    assert sorted(world.asked) == ["https://muster.example/1", "https://muster.example/2"] and result.degree_pages == (2, 1)
    assert world.open() == ["Werkstudent Data", "Werkstudent Marketing"] and world.sent == ["Werkstudent Data", "Werkstudent Marketing"]
    world.round()
    assert len(world.sent) == 2
    assert len(world.asked) == 2     # each ad once
    rows = world.store.open_jobs()
    listed = {j["title"]: j for j in json.loads(data(rows, world.cfg.filters))["jobs"]}
    assert listed["Werkstudent Marketing"]["degree"] == YES.rstrip(".") and "degree" not in listed["Werkstudent Data"]
    normal, other = pages(rows, world.cfg.filters)[0], pages(rows, world.cfg.filters, degree=True)[0]
    assert "Marketing" not in normal and "Data" in normal
    assert "Marketing" in other and "vergleichbaren Studiengang" in other and "Werkstudent Data" not in other
    # Switched off, or with a new unwanted word, they leave the page at once.
    world.cfg.filters.open_degree = False
    assert [j["title"] for j in json.loads(data(rows, world.cfg.filters))["jobs"]] == ["Werkstudent Data"]


def test_the_next_sentence_about_studies_counts():
    assert "related field" in quote("For students: Canva or similar design tools. You study Marketing, Business or a related field")
    assert quote("Studying business administration, engineering or similar Previous project experience")


def test_an_ad_saved_as_misread_is_read_once_more(world):
    world.jobs = [_job(1, "Werkstudent Marketing"), _job(2, "Werkstudent Vertrieb"), _job(3, "Werkstudent Events")]
    world.ads = {f"https://muster.example/{i}": text for i, text in ((1, YES), (2, NO), (3, YES))}
    _first_check(world)
    world.round(expect=3)
    wrong = "Erste Erfahrung in Sales oder vergleichbaren Rollen ist"
    with world.store.db:
        world.store.db.execute("UPDATE degrees SET said = ? WHERE job_id IN ('1', '3')", (wrong,))
    world.store.note_alerts("Muster AG", [_job(3, "Werkstudent Events")], "student")       # already on the phone: never again
    world.round(expect=1)
    assert world.asked[3:] == ["https://muster.example/1"] and world.open() == ["Werkstudent Marketing"]
    world.round()
    assert len(world.asked) == 4 and not world.sent


def test_an_unwanted_kind_is_neither_read_nor_shown(world):
    _first_check(world)
    world.jobs = [_job(1, "Werkstudent Hochbau"), _job(2, "Werkstudent Marketing"), _job(3, "Praktikum Einkauf Hochbau"), _job(4, "Werkstudent Data Hochbau")]
    world.ads = {f"https://muster.example/{i}": YES for i in (1, 2, 3)}
    world.round()                                              # all wait to be read
    world.cfg.filters.degree_avoid, world.cfg.filters.degree_keep = ["*hochbau"], ["einkauf*"]
    world.cfg.filters.__post_init__()
    for c in world.cfg.companies:
        c.filters.degree_avoid, c.filters.degree_keep = ["*hochbau"], ["einkauf*"]
        c.filters.__post_init__()
    world.round(expect=2)
    assert sorted(world.asked) == ["https://muster.example/2", "https://muster.example/3"]
    assert world.open() == ["Praktikum Einkauf Hochbau", "Werkstudent Data Hochbau", "Werkstudent Marketing"]
    world.jobs.append(_job(5, "Praktikum Hochbau"))
    world.round()
    world.round()
    assert len(world.asked) == 2 and "Praktikum Hochbau" not in world.sent


def test_jobs_open_before_never_go_to_the_phone(world):
    world.jobs = [_job(1, "Werkstudent Marketing"), _job(2, "Werkstudent Vertrieb", ad=YES)]
    world.ads = {"https://muster.example/1": YES}
    _first_check(world)
    world.round(expect=1)
    assert world.open() == ["Werkstudent Marketing", "Werkstudent Vertrieb"] and not world.sent


def test_the_setting_decides_about_alerts(world):
    world.cfg.degree_alerts_since = ""
    _first_check(world)
    world.jobs = [_job(1, "Werkstudent Marketing"), _job(2, "Werkstudent Vertrieb", ad=YES)]
    world.ads = {"https://muster.example/1": YES}
    world.round()
    world.round(expect=1)
    assert world.open() == ["Werkstudent Marketing", "Werkstudent Vertrieb"] and not world.sent


def test_of_two_copies_seen_together_one_is_alerted(world):
    _first_check(world)
    world.jobs = [_job(1, "Werkstudent Marketing"), _job(2, "Werkstudent Marketing (m/w/d)")]
    world.ads = {"https://muster.example/1": YES}
    world.round()
    world.ads["https://muster.example/2"] = http.FetchError("HTTP 500")      # read only a round later
    world.round(expect=2)
    world.ads["https://muster.example/2"] = YES
    world.round(expect=1)
    assert len(world.sent) == 1
    # The same job id on two watched sites: only the later one is held back.
    world.store.db.execute("INSERT INTO jobs (company, job_id, title, url, location, posted, first_seen) VALUES ('Zwei', '1234567', 'Praktikum Einkauf', 'u', '', '', '2026-12-31T10:00:00+00:00')")
    copy = Job("1234567", "Praktikum Einkauf", "u")
    assert store_says(world, "Muster AG", copy, "2026-12-31T10:00:00+00:00") is None
    assert store_says(world, "Muster AG", copy, "2026-12-31T10:15:00+00:00") == "Zwei"


def store_says(world, company, job, before):
    return world.store.seen_elsewhere(company, job, before)


def test_the_alert_shows_the_words_of_the_ad():
    from jobwatcher.alert_text import describe
    title, text = describe("Muster AG", _job(1, "Werkstudent Marketing", degree="Studium BWL oder vergleichbar"))
    assert "Werkstudent" in title and "🧩 Other field, open to: Studium BWL oder vergleichbar" in text


def test_a_list_that_carries_the_ads_needs_no_page(world):
    _first_check(world)
    world.jobs = [_job(1, "Werkstudent Marketing", ad=YES), _job(2, "Werkstudent Architektur", ad=NO)]
    world.round()
    assert world.sent == ["Werkstudent Marketing"]
    world.round()
    assert world.open() == ["Werkstudent Marketing"] and not world.asked and len(world.sent) == 1


def test_a_job_listed_again_is_still_one_of_another_field(world):
    world.round()
    marketing = _job(1, "Werkstudent Marketing", ad=YES)
    for world.jobs in ([marketing], [], [marketing]):
        world.round()
    assert [bool(j.degree) for _, _, j in world.store.open_jobs()] == [True]


def test_a_page_that_cannot_be_read_is_tried_five_times(world):
    world.jobs = [_job(1, "Werkstudent Marketing")]
    world.ads = {"https://muster.example/1": http.FetchError("HTTP 500")}
    world.round()
    for _ in range(5):
        world.round(expect=1)
    world.round()
    assert len(world.asked) == 5 and world.open() == []


def test_a_generic_title_whose_page_names_no_field_is_read_for_the_degree(world):
    world.round()
    world.jobs = [_job(1, "Praktikum")]
    world.ads = {"https://muster.example/1": YES}
    world.round()      # judged by its page: no field
    world.round()      # so it is queued ...
    world.round(expect=1)
    assert world.open() == ["Praktikum"]


def test_a_waiting_alert_never_carries_the_ad(world):
    from jobwatcher.store import _queued
    assert "ad" not in json.loads(_queued(_job(1, "x", ad="long"))) and asdict(_job(1, "x"))["ad"] == ""


@pytest.mark.parametrize("title, hr", [
    ("Werkstudent Personal (w/m/d)", True), ("Werkstudent (m/w/d) - Bereich Personal", True), ("Working Student (f/m/x) People Operations", True),
    ("Werkstudent/in im Personalamt", True), ("Werkstudent Payroll", True), ("Talent & Culture Intern", True), ("Praktikum im Bereich People & Events", True),
    ("Internship Operational Marketing Personal Care", False), ("Werkstudent:in Personaleinsatzplanung und -steuerung", False), ("Personal Finance Intern", False),
    ("Praktikant Go-To-Market - People Advisory Services Tax", False), ("Lean Intern - NextGen Talent Internship Program", False), ("Hiring People with Disabilities - Internship", False),
])
def test_hr_under_its_other_names(title, hr):
    filters = load(Path(__file__).parent.parent / "config.toml").filters
    assert (filters.dropped_by(Job("1", title, "", "Berlin, Germany", degree="?")) == "avoid") is hr


@pytest.mark.parametrize("title, wanted", [
    ("Werkstudent Hochbau", False), ("Praktikum Entwicklung Fahrwerk", False), ("Werkstudent Arbeitssicherheit", False), ("Pharmazeut im Praktikum", False),
    ("Werkstudent Steuerberatung", False), ("Working Student - Accounting", False), ("Werkstudent Legal", False), ("Praktikant Veranstaltungsmanagement", False),
    ("Working Student PR & Communication", False), ("Industrial Design Intern", False), ("Werkstudent Interne Kommunikation", False),
    ("Werkstudent Grafikdesign", True), ("Praktikum Video und Foto", True), ("Werkstudent Vertrieb", True), ("Werkstudent Nachhaltigkeit", True),
    ("Werkstudent Marketing & Events", True), ("Werkstudent Controlling Immobilien", True), ("Praktikum Einkauf Chemie", True), ("Werkstudent Projektmanagement", True),
    ("Praktikant Projektmanagement Fahrzeugprojekte", True), ("Master's Thesis Localisation of Safety Neurones in Text2Image Models", True),
    ("Masterarbeit Graph Neural Networks für Umweltüberwachung", True), ("Werkstudent Digitales Bauen", True), ("Werkstudent Software Fahrwerk", True),
])
def test_the_kinds_the_owner_took_out(title, wanted):
    filters = load(Path(__file__).parent.parent / "config.toml").filters
    assert filters.matches(Job("1", title, "", "Berlin, Germany", degree="?")) is wanted
