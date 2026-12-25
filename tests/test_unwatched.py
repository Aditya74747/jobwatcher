"""`jobwatcher unwatched`: employers on the public job boards that no watched company covers."""

import gzip
import json
from datetime import datetime, timedelta, timezone

from jobwatcher import market
from jobwatcher.cli import main


def line(employer, title="Werkstudent Data", source="arbeitsagentur", status="alerted", company="Jobbörse Arbeitsagentur", **more):
    return {"employer": employer, "title": title, "source": source, "status": status, "company": company, **more}


def test_employers_not_watched_are_ranked_by_different_jobs():
    found, guessed = market.unwatched([
        line("Sitegeist GmbH"),
        line("Tchibo GmbH Abteilung HRO/HRO-P", "Werkstudent Business Analytics (m/w/d)"),
        line("Tchibo GmbH", "Praktikum Data Science"),
        line("tchibo", "Praktikum Data Science (m/w/d)", "arbeitnow"),        # the same opening on another board
        line("Tchibo GmbH", "Praktikum Data Science", watcher="fulltime"),    # and for the other search
        line("Tchibo GmbH", "Senior Data Engineer", status="not alerted: senior or lead role"),
        line("Celonis", status="held: same job on another watched site"),
        line("Mistral AI"),
        line("Knorr-Bremse Systeme für Schienenfahrzeuge GmbH"),
        line("REWE Markt GmbH"),
        line("Muster Personaldienstleistungen GmbH"),                         # a recruiter
        line("", source="eures"),                                             # no employer named
        line("EURES (EU job portal)", source="eures", company="EURES (EU job portal)"),
        line("Other GmbH", source="greenhouse", company="Other GmbH"),        # an employer's own board
    ], {"Celonis SE": [], "Mistral": ["mistral.ai"], "Knorr-Bremse": [], "Rewe Group": []})
    assert [(name, n) for name, n, _ in found] == [("Tchibo GmbH", 2), ("Sitegeist GmbH", 1)]
    assert guessed == {"Knorr-Bremse Systeme für Schienenfahrzeuge GmbH": "Knorr-Bremse", "REWE Markt GmbH": "Rewe Group"}


def test_a_shared_first_word_is_not_the_same_employer():
    found, guessed = market.unwatched([line("Deutsche Post AG"), line("Mercury Systems")], {"Deutsche Bahn": [], "Mercedes": []})
    assert [f[0] for f in found] == ["Deutsche Post AG", "Mercury Systems"] and not guessed


def test_the_command_writes_a_list_discover_can_read(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("T", "x")
    config = tmp_path / "config.toml"
    config.write_text('[filters]\ninclude = ["werkstudent"]\n[[company]]\nname = "Acme"\ntype = "greenhouse"\nboard = "acme"\n',
                      encoding="utf-8")
    now = datetime.now(timezone.utc)
    rows = [line(e, seen=(now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%MZ"))
            for e, days in (("Neu GmbH", 1), ("Zweite AG", 2), ("Acme GmbH", 1), ("Alt GmbH", 40))]
    for row in rows:
        with gzip.open(tmp_path / f"{row['seen'][:10]}.jsonl.gz", "at", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    out = tmp_path / "names.txt"
    assert main(["--config", str(config), "unwatched", "--folder", str(tmp_path), "--limit", "1", "--out", str(out)]) == 0
    names = [raw.split("#", 1)[0].strip() for raw in out.read_text(encoding="utf-8").splitlines()]
    assert [n for n in names if n] == ["Neu GmbH"]
    assert "the first 1 of 2" in out.read_text(encoding="utf-8")
