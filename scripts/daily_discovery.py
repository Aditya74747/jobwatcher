"""Run from the repository root with uv run --frozen python scripts/daily_discovery.py."""
import argparse
import gzip
import os
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from jobwatcher import config, discovery, http, market

ROOT = Path.cwd()


def trial_inputs(folder):
    """Read only the saved log and pause deadlines, never a job URL."""
    def git(*args):
        return subprocess.check_output(["git", *args])

    logs = folder / "market"
    logs.mkdir()
    for path in git("ls-tree", "--name-only", "origin/state", "market/").decode().splitlines():
        if path.endswith(".jsonl.gz"):
            (logs / Path(path).name).write_bytes(git("show", "origin/state:" + path))
    (folder / "jobwatcher.db").write_bytes(gzip.decompress(git("show", "origin/state:jobwatcher.db.gz")))
    if "discovery.json" in git("ls-tree", "--name-only", "origin/state").decode().splitlines():
        (folder / discovery.STATE).write_bytes(git("show", "origin/state:discovery.json"))


def execute(args, folder):
    today = datetime.now(timezone.utc).date()
    if args.trial:
        trial_inputs(folder)
    state = discovery.load_state(folder / discovery.STATE)
    if args.recover:
        if state["day"] != today.isoformat():
            raise SystemExit("No checkpoint from today. Keeping previous files.")
        discovery.write(folder, state)
        return
    if state["day"] >= today.isoformat():
        return
    os.environ["JOBWATCHER_NTFY_TOPIC"] = "unused"
    cfg = config.load(ROOT / "config.toml")
    http.set_min_gap(max(2, cfg.request_gap_seconds))
    db = sqlite3.connect((folder / "jobwatcher.db").as_uri() + "?mode=ro", uri=True)
    try:
        http.restore_pauses(dict(db.execute("SELECT site, until FROM site_pauses")))
    finally:
        db.close()
    scan = discovery.Scan(args.seconds, 45 if args.trial else discovery.MAX_REQUESTS)
    count = discovery.run(ROOT, folder, cfg, market.read(folder / "market", 30), today, scan,
                          10 if args.trial else discovery.MAX_NAMES, args.include_fulltime)
    print(f"{count} employers, {scan.sent} requests.")
    if args.trial:
        print((folder / discovery.REPORT).read_text(encoding="utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--recover", action="store_true", help="rebuild reports from today's checkpoint offline")
    parser.add_argument("--trial", action="store_true", help="temporary local review of at most ten employers")
    parser.add_argument("--seconds", type=int, default=240)
    parser.add_argument("--include-fulltime", action="store_true", help="include full-time market names too")
    args = parser.parse_args()
    if args.trial:
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            execute(args, Path(temp))
    else:
        execute(args, ROOT)
