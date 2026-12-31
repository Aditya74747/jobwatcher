"""Merge discovery refusals before the next check, before uv is installed."""
import json
import sqlite3
import time
from pathlib import Path


def restore(state, database):
    pauses = json.loads(state.read_text(encoding="utf-8"))["pauses"]
    rows = [(host, until) for host, until in pauses.items() if until > time.time()]
    if rows:
        db = sqlite3.connect(database)
        try:
            with db:
                db.executemany("INSERT INTO site_pauses(site, until) VALUES (?, ?) ON CONFLICT(site) "
                               "DO UPDATE SET until = max(until, excluded.until)", rows)
        finally:
            db.close()


if __name__ == "__main__":
    restore(Path("discovery.json"), "jobwatcher.db")
