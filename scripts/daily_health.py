"""Publish a complete daily link sample without letting failures delay every round."""
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

REPORT = Path("HEALTH.md")
DATE = Path("health-date.txt")
ATTEMPT = Path("health-attempt.txt")


def current(report: Path, day: str) -> bool:
    if not report.is_file():
        return False
    with report.open(encoding="utf-8", errors="replace") as stream:
        header = [stream.readline() for _ in range(10)]
    return (header[2].startswith(f"Generated from `config.toml` on {day} ")
            and header[6].startswith("**Daily health for ") and header[9].startswith("|---"))


def main():
    today = datetime.now(timezone.utc).date().isoformat()
    if current(REPORT, today):
        DATE.write_text(today + "\n")
        return
    DATE.unlink(missing_ok=True)
    last = ATTEMPT.read_text().strip() if ATTEMPT.exists() else ""
    now = int(time.time())
    if last.isdecimal() and 0 <= now - int(last) < 3600:
        print("Daily health report pending. Waiting an hour before retrying.")
        return
    ATTEMPT.write_text(str(now))
    candidate = Path("HEALTH.pending.md")
    candidate.unlink(missing_ok=True)
    try:
        # GNU timeout stops the entire command group, including uv's child process.
        subprocess.run(["timeout", "5m", "uv", "run", "--frozen", "jobwatcher", "companies-md",
                        "--verify", "--quick", "--minutes", "3", "--out", str(candidate)], check=True)
        if not current(candidate, today):
            raise ValueError("Missing or incorrectly dated health report")
        candidate.replace(REPORT)
        DATE.write_text(today + "\n")
        ATTEMPT.unlink()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"::warning::Daily health report incomplete ({error}). Will retry after one hour.")
        return
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.writelines(REPORT.read_text(encoding="utf-8").splitlines(True)[:8])


if __name__ == "__main__":
    main()
