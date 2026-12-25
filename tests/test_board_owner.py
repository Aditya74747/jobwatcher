"""A guessed board must belong to the employer (F61): its owner's name is compared before it is added."""

import pytest

from jobwatcher import discover as d
from jobwatcher import sources
from jobwatcher.cli import main
from jobwatcher.config import Filters
from jobwatcher.http import FetchError
from jobwatcher.models import Job


@pytest.mark.parametrize("owner, employer", [
    ("Müller", "Müller GmbH & Co. KG"), ("Mueller", "Müller SE"), ("The Social Hub", "Social Hub"), ("monday.com", "Monday"),
    ("Celonis SE", "Celonis"), ("ØRSTED", "Orsted Deutschland GmbH"), ("GetYourGuide (Germany)", "Getyourguide"), ("Group AG", "Group AG"),
    ("Verein für Datenkunde e.V.", "Verein für Datenkunde"), ("Rohde & Schwarz", "Rohde und Schwarz GmbH & Co KG"),
])
def test_the_same_company(owner, employer):
    assert d.same_owner(owner, employer)


@pytest.mark.parametrize("owner, employer", [
    ("Mercury Systems", "Mercury"), ("Revolut People", "Revolut"), ("", "Acme"), ("Acme Robotics", "Acme GmbH"), ("AG", "Acme AG"),
])
def test_another_company(owner, employer):
    assert not d.same_owner(owner, employer)


def test_owner_names_of_the_platforms(monkeypatch):
    asked = []
    monkeypatch.setattr(d, "get_json", lambda url: asked.append(url) or {"name": "N26", "content": ""})
    monkeypatch.setattr(d, "get_text", lambda url, headers=None: asked.append(url) or "<title>\nDeepL &amp; Co Jobs</title>")
    assert d.board_owner("greenhouse", "n26") == "N26" and d.board_owner("ashby", "deepl") == "DeepL & Co"
    assert d.board_owner("lever", "x", "eu") == "DeepL & Co"
    assert asked == ["https://boards-api.greenhouse.io/v1/boards/n26", "https://jobs.ashbyhq.com/deepl", "https://jobs.eu.lever.co/x"]


def test_discover_comments_out_a_board_of_another_owner(monkeypatch):
    boards = {("greenhouse", "mercury"), ("personio", "mercury"), ("ashby", "acme"), ("lever", "zeta")}

    def fetch(c):
        if (c.type, next(iter(c.options.values()))) not in boards:
            raise FetchError("HTTP 404 from u")
        return [Job("1", "Werkstudent", "u", "Berlin")]

    def owner(platform, slug, region=""):
        if slug == "zeta":
            raise FetchError("HTTP 503 from u")
        return {"mercury": "Mercury Systems", "acme": "Acme"}[slug]
    monkeypatch.setattr(d, "fetch_jobs", fetch)
    monkeypatch.setattr(d, "board_owner", owner)
    hits = d.discover(["Mercury", "Acme GmbH", "Zeta"], Filters(locations=["berlin"]), progress=lambda *_: None)
    assert [h.line() for h in hits] == ["Acme GmbH | acme | ashby", "Mercury | mercury | personio",
                                        "# owner not checked (HTTP 503): Zeta | zeta | lever"]
    boards.discard(("personio", "mercury"))
    lines = [h.line() for h in d.discover(["Mercury"], Filters(locations=["berlin"]), progress=lambda *_: None)]
    assert lines == ['# board of "Mercury Systems": Mercury | mercury | greenhouse']


def test_a_refusal_is_not_no_board(monkeypatch):
    asked, said = [], []

    def fetch(c):
        asked.append(c.name)
        raise FetchError("HTTP 429 from u: not contacting lever again in this run" if c.name == "B" else
                         "HTTP 500 from u" if c.name == "A" else "HTTP 404 from u")
    monkeypatch.setattr(d, "fetch_jobs", fetch)
    assert d.discover(["A", "B", "C"], Filters(), progress=said.append, platforms=["lever"]) == []
    assert asked == ["A", "B"] and said == ["  lever refused; not checked there: B, C"]
    d.discover(["A", "C"], Filters(), progress=said.append, platforms=["lever"])
    assert said[-1] == "  lever gave no answer for: A"


def test_owners_command_stops_at_a_refusal(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.toml"
    config.write_text("".join(f'[[company]]\nname = "{n}"\ntype = "greenhouse"\nboard = "{n.lower()}"\n' for n in "ABCDE"), encoding="utf-8")
    answers = {"a": "A", "b": "Bee Ltd", "c": "C", "d": None, "e": "E"}

    def ask(url):
        name = answers[url.rsplit("/", 1)[1]]
        if name is None:
            raise FetchError(f"HTTP 429 from {url}")
        return {"name": name}
    monkeypatch.setattr(d, "get_json", ask)
    monkeypatch.setattr(sources, "get_json", lambda *a: pytest.fail("no job lists here"))
    assert main(["-c", str(config), "owners"]) == 0
    out = capsys.readouterr().out
    assert 'B | greenhouse b | board of "Bee Ltd"' in out and "Refused" in out and 'Checked 3 of 5' in out and '--after "C"' in out
    assert "A | " not in out and "E | " not in out
    main(["-c", str(config), "owners", "--after", "d", "--limit", "1"])
    assert "Checked 1 of 1 boards.\n" in capsys.readouterr().out
