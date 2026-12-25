"""The title filters against 338 titles (tests/titles.tsv): 311 drawn at random from the saved jobs in Germany on
2026-12-25, each with the answer a person gave before seeing the filter's, and some that once went wrong."""

from pathlib import Path

import pytest

from jobwatcher import config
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
