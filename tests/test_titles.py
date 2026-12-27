"""The title filters against tests/titles.tsv: 311 drawn at random from the saved jobs in Germany on
2026-12-25, each with the answer a person gave before seeing the filter's, and some that once went wrong."""

import json
from pathlib import Path

import pytest

from jobwatcher import alert_text, config, open_page
from jobwatcher.models import Job

ROOT = Path(__file__).parent
# Judged wrongly, and left so: a word that would put them right does more harm elsewhere.
KNOWN = {
    "GTM Engineering Intern | Revenue Operations (d/f/m)",                 # dropped
    "Praktikum im Global Technology Center E-Motor (d/m/w)",               # let through: "technology"
    "Augsburg Praktikum im Bereich Roboterbasiertes Rührreibschweißen für die E Mobility (mwd)",   # "robot*"
    "Kalkulator Bau (m/w/d) Data Center",                                  # "data*"
}


@pytest.mark.parametrize("search", ["student", "fulltime"])
def test_titles_get_the_answer_a_person_gives(search, monkeypatch):
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "x")
    cfg = config.load(ROOT.parent / "config.toml")
    config.add_fulltime(cfg, ROOT.parent / "fulltime.toml", force=True)
    filters = cfg.filters if search == "student" else cfg.fulltime.filters
    rows = [line.split("\t") for line in (ROOT / "titles.tsv").read_text(encoding="utf-8").splitlines()]
    mine = [(want == "yes", title) for kind, want, title in rows if kind == search]
    assert len(mine) > 150 and 0.3 < sum(want for want, _ in mine) / len(mine) < 0.6      # both answers are tested
    # In Germany: titles in French, Italian... that name no place count as abroad (test_remote_only.py).
    wrong = {title: filters.why_not(Job("x", title, "u", "Germany")) or "let through" for want, title in mine
             if filters.matches(Job("x", title, "u", "Germany")) != want}
    assert {t: why for t, why in wrong.items() if t not in KNOWN} == {}
    assert {t for _, t in mine if t in KNOWN} == set(wrong)      # one that is judged rightly now leaves KNOWN


def test_branding_and_marketing_on_live_searches_and_saved_pages():
    cfg = config.load(ROOT.parent / "config.toml")
    config.add_fulltime(cfg, ROOT.parent / "fulltime.toml")
    boards = {c.name: c for c in cfg.companies}
    tagline = " | Legal AI Tech Scale-up | Full Remote"
    engineer = Job("1", "Software Engineer" + tagline, "https://example.org/1", "Germany", fulltime=True)
    legal = Job("2", "Rechtsreferendar" + tagline, "https://example.org/2", "Germany", fulltime=True)
    pr = Job("3", "PR Manager" + tagline, "https://example.org/3", "Germany", fulltime=True)
    dm = Job("4", "praktikant glueckskind content marketing seo social media marketing w m d",
             "https://example.org/4", "Germany")
    it = Job("5", "Werkstudent IT dmTECH", "https://example.org/5", "Germany")
    for name, rules, search, jobs in [
        ("Noxtua", cfg.fulltime.filters, "fulltime", [engineer, legal, pr]),
        ("dm-drogerie markt", cfg.filters, "student", [it, dm]),
    ]:
        judge = boards[name].fulltime if search == "fulltime" else boards[name].filters
        assert [j for j in jobs if judge.matches(j)] == jobs[:1]
        rows = [("", name, j) for j in jobs]
        page = open_page.page(rows, rules, search)
        assert jobs[0].url in page and all(j.url not in page for j in jobs[1:])
        item, = json.loads(open_page.data(rows, rules, search))["jobs"]
        assert item["title"] == jobs[0].title
        assert "AI" not in item["field"]
    assert "🤖 AI" not in alert_text.describe("Noxtua", engineer)[1]
