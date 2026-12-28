"""Offline regression checks for the daily report and per-site budgets."""
import runpy
import subprocess
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest

from jobwatcher import config, report, watcher
from jobwatcher.models import Job
from jobwatcher.store import Store


def test_indexed_recent_preserves_manual_case_insensitive_search(tmp_path):
    with closing(Store(tmp_path / "jobs.db")) as store:
        jobs = [Job(str(i), "Title", "https://example.org") for i in range(5)]
        store.record("Company", jobs)
        assert store.recent(3, "Company", exact=True) == store.recent(3, "company")
        assert not store.recent(3, "company", exact=True)
        assert len(store.recent(3, "Company", exact=True)) == 3


@pytest.mark.parametrize("failure", ["timeout", "wrong day", "empty"])
def test_daily_health_repairs_stale_marker_and_backs_off(tmp_path, monkeypatch, failure):
    main = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/daily_health.py"))["main"]
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    today = datetime.now(timezone.utc).date().isoformat()
    board = config.Company("Example", "greenhouse", {"board": "example"}, config.Filters())
    result = report.Verified(board.name, unchecked="time limit")
    fresh = report.companies_markdown([board], {board.name: result}, quick=True)
    assert "1 skipped or inconclusive" in fresh and "Unchecked (time limit)" in fresh
    stale = fresh.replace(today, "2000-01-01")
    report_file, stamp = Path("HEALTH.md"), Path("health-date.txt")
    report_file.write_text(stale, encoding="utf-8")
    stamp.write_text(today)
    calls = []

    def generate(args, check):
        calls.append(args)
        assert check and args[-1] != str(report_file)
        if len(calls) == 1:
            if failure == "timeout":
                Path(args[-1]).write_text(fresh, encoding="utf-8")
                raise subprocess.CalledProcessError(124, args)
            Path(args[-1]).write_text(stale if failure == "wrong day" else "", encoding="utf-8")
        else:
            Path(args[-1]).write_text(fresh, encoding="utf-8")

    monkeypatch.setattr(subprocess, "run", generate)
    main()
    main()
    assert len(calls) == 1 and not stamp.exists()
    assert report_file.read_text(encoding="utf-8") == stale
    Path("health-attempt.txt").write_text("1")
    main()
    main()
    assert len(calls) == 2 and stamp.read_text().strip() == today
    assert report_file.read_text(encoding="utf-8") == fresh


def test_small_boards_fit_without_raising_request_budget(monkeypatch, tmp_path):
    boards = [config.Company(str(i), "smartrecruiters", {}, config.Filters()) for i in range(6)]
    monkeypatch.setattr(watcher, "company_lane", lambda c: ("shared", 2))
    with closing(Store(tmp_path / "jobs.db")) as store:
        for c in boards:
            store.note_listed(c.name, [])
        sizes = store.listed_sizes()
    assert len(watcher.within_budget(boards, {}, {}, budget=12)[0]) == 3
    assert len(watcher.within_budget(boards, {}, {}, budget=12, sizes=sizes)[0]) == 6
    assert [watcher.check_cost(boards[0], n) for n in (0, 100, 101, 200, 201, 500)] == [1, 1, 2, 2, 3, 3]


def test_overdue_rotation_and_priority_share_the_same_budget(monkeypatch):
    boards = [config.Company(str(i), "greenhouse", {}, config.Filters()) for i in range(10)]
    monkeypatch.setattr(watcher, "company_lane", lambda c: ("shared", 2))
    groups = {c.name: "active" for c in boards[3:]}
    last = {c.name: 1 for c in boards}
    overdue = {c.name: 4200 - i * 100 if i < 3 else 0 for i, c in enumerate(boards)}
    now, later = watcher.within_budget(boards, groups, last, budget=12, priority=frozenset({"9"}), overdue=overdue)
    assert len(now) == 6 and len(later) == 4
    assert {c.name for c in now} == {"0", "1", "3", "4", "5", "9"}
    now, _ = watcher.within_budget(boards, groups, last, budget=12, overdue=dict.fromkeys(last, 0))
    assert len([c for c in now if c.name not in groups]) == 1


def test_smartrecruiters_cost_tiebreak_respects_age_and_priority(monkeypatch):
    boards = [config.Company(str(i), "smartrecruiters", {}, config.Filters()) for i in range(8)]
    monkeypatch.setattr(watcher, "company_lane", lambda c: ("shared", 2))
    sizes = {c.name: 1 if i >= 3 else 200 for i, c in enumerate(boards)}
    overdue = {c.name: 1801 if i == 1 else 0 for i, c in enumerate(boards)}
    now, _ = watcher.within_budget(boards, {}, {}, budget=12, priority=frozenset({"2"}),
                                   sizes=sizes, overdue=overdue)
    assert [c.name for c in now] == ["2", "1", "3", "4"]
    result = watcher.CheckResult()
    result.deferred = ["0", "5"]
    result.deferred_lanes = {"shared": (2, 70, 1)}
    assert "| shared | 2 | 70 | 1 |" in report.run_summary(result, 8)


def test_long_interval_does_not_penalize_an_already_due_board(tmp_path, monkeypatch):
    from dataclasses import replace
    import time

    cfg = config.load(Path("config.toml"))
    boards = [config.Company("Slow", "personio", {"check_every_minutes": 240}, cfg.filters),
              config.Company("Fast", "personio", {"check_every_minutes": 30}, cfg.filters)]
    cfg = replace(cfg, companies=boards, market_log=None)
    with closing(Store(tmp_path / "jobs.db")) as store:
        now = time.time()
        store.mark_checked("Slow", now - 250 * 60, success_at=now - 250 * 60)
        store.mark_checked("Fast", now - 50 * 60, success_at=now - 50 * 60)
        captured = {}

        def inspect_due(due, groups, last, **kwargs):
            captured.update(kwargs["overdue"])
            return [], due

        monkeypatch.setattr(watcher, "within_budget", inspect_due)
        watcher.check_once(cfg, store, [])
        assert captured["Slow"] > captured["Fast"]
