from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Job:
    """One job posting, as read from a company's career page."""

    id: str
    title: str
    url: str
    location: str = ""
    posted: str = ""
