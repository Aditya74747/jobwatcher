"""Breezy HR's public /json feed contains all postings in a single list."""

import re

from .config import Company, ConfigError
from .http import FetchError, final_url, get_json
from .models import Job


def _place(location: dict) -> str:
    country = location.get("country")
    details = location.get("remote_details")
    if any(v is not None and not isinstance(v, dict) for v in (country, details)):
        raise FetchError("Breezy returned invalid location details")
    country = country or {}
    if any(v is not None and not isinstance(v, str) for v in
           (country.get("name"), location.get("city"), location.get("name"))):
        raise FetchError("Breezy returned invalid place names")
    # Some German jobs use localised country names such as "Alemanha".
    name = "Germany" if country.get("id") == "DE" else country.get("name")
    city = location.get("city")
    place = ", ".join(dict.fromkeys(text for text in (city, name) if text))
    place = place or location.get("name") or ""
    # is_remote is also true for hybrid roles at Alasco and Critical Software.
    mode = (details or {}).get("value")
    if mode == "hybrid":
        return f"{place} (Hybrid)".strip()
    if mode in ("remote", "remote-location") and (place or mode == "remote"):
        return f"{place} (Remote)".strip()
    return place


def breezy(c: Company) -> list[Job]:
    """Use a verified employer portal, e.g. https://critical-software.breezy.hr."""
    base = c.require("url").rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9][a-z0-9-]*\.breezy\.hr", base):
        raise ConfigError(f"{c.name}: expected a Breezy employer portal URL")
    feed = base + "/json"
    rows = get_json(feed)
    if final_url(feed).rstrip("/") != feed:
        raise FetchError("Breezy redirected away from the employer feed")
    if not isinstance(rows, list):
        raise FetchError("Breezy answered without its list of openings")
    jobs = []
    for row in rows:
        if not isinstance(row, dict):
            raise FetchError("Breezy returned an invalid opening")
        key, title, url = row.get("id"), row.get("name"), row.get("url")
        if not all(isinstance(s, str) and s.strip() for s in (key, title, url)):
            raise FetchError("Breezy opening is missing an ID, title or link")
        # A portal redirect or a link to another board must not mix employers.
        if not re.fullmatch(r"[a-z0-9]+", key) or not re.fullmatch(
                re.escape(base + "/p/" + key + "-") + r"[^/?#\s\\]+", url):
            raise FetchError("Breezy job link does not match the employer and vacancy ID")
        posted = row.get("published_date")
        if posted is not None and not isinstance(posted, str):
            raise FetchError("Breezy returned an invalid posting date")
        locations = row.get("locations")
        if locations is None:
            locations = []
        if not isinstance(locations, list):
            raise FetchError("Breezy opening has an invalid location list")
        primary = row.get("location")
        places = ([primary] if primary is not None else []) + locations
        if not all(isinstance(place, dict) for place in places):
            raise FetchError("Breezy opening has an invalid location")
        jobs.append(Job(id=key, title=title.strip(), url=url,
                        location="; ".join(dict.fromkeys(filter(None, map(_place, places)))),
                        posted=posted or ""))
    return jobs
