"""No test opens a job's page by accident: every round reads a few pages of jobs without a place."""

import pytest

from jobwatcher import watcher


@pytest.fixture(autouse=True)
def no_job_pages(monkeypatch):
    monkeypatch.setattr(watcher, "page_facts", lambda url: ("", ""))
