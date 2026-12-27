"""Job sitemaps published by the Bundesbank and Hamburg's public service."""

import re
from xml.etree import ElementTree

from .config import Company
from .http import FetchError, get_text
from .models import Job


def public_jobs(c: Company) -> list[Job]:
    """Keep only the employer's own public job links. The watcher reads titles
    and posting dates from JobPosting once, as for BITE. Ignore sitemap lastmod.
    """
    base = c.require("url").rstrip("/")
    url = f"{base}/sitemap.xml"
    try:
        root = ElementTree.fromstring(get_text(url))
    except ElementTree.ParseError as exc:
        raise FetchError(f"Invalid sitemap at {url}") from exc
    if root.tag.rsplit("}", 1)[-1] != "urlset":
        raise FetchError(f"No sitemap at {url}")
    pattern = re.compile(re.escape(base) + r"/index\.php\?ac=jobad&id=([0-9]+)")
    jobs = {}
    for row in root.findall("{*}url"):
        link = (row.findtext("{*}loc") or "").strip()
        if not link:
            raise FetchError(f"Missing sitemap location at {url}")
        if "ac=jobad" not in link:  # navigation, contact forms, job subscriptions
            continue
        match = pattern.fullmatch(link)
        if not match:
            raise FetchError(f"Unexpected vacancy address in {url}")
        key = match[1]
        jobs[key] = Job(id=key, title="", url=link)
    if not jobs:
        raise FetchError(f"No vacancy addresses in {url}")
    return list(jobs.values())
