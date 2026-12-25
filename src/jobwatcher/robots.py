"""Does every site's robots.txt allow what jobwatcher reads there? (`jobwatcher robots`)

The addresses are the ones the readers really ask for, found without contacting the site. On platforms where
every employer has a subdomain (Personio, Recruitee...), three subdomains stand for all of them."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from . import http
from .config import Company
from .sources import fetch_jobs

NAME = "jobwatcher"
PER_PLATFORM = 3


@dataclass
class Site:
    host: str
    urls: dict[str, str] = field(default_factory=dict)    # address -> company
    stands_for: int = 0                                   # companies on this site or its platform
    forbidden: dict[str, tuple[str, str]] = field(default_factory=dict)   # address -> (company, rule)
    crawl_delay: float = 0
    error: str = ""


def rules_for(text: str, name: str = NAME) -> tuple[list[tuple[bool, str]], float]:
    """The rules of robots.txt that count for us, as (allowed?, pattern), and the crawl-delay asked for. A group
    that names us counts alone, else the one for everybody."""
    groups: list[tuple[list[str], list[tuple[bool, str]], list[float]]] = []
    open_group = False
    for line in text.lstrip("\ufeff").splitlines():
        key, _, value = line.split("#", 1)[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if not open_group:
                groups.append(([], [], []))
            groups[-1][0].append(value.lower())
            open_group = True
        elif key in ("allow", "disallow", "crawl-delay") and groups:
            open_group = False
            if key == "crawl-delay":
                if re.fullmatch(r"\d+(\.\d+)?", value):
                    groups[-1][2].append(float(value))
            elif value:
                groups[-1][1].append((key == "allow", value))
    ours = [g for g in groups if name in g[0]] or [g for g in groups if "*" in g[0]]
    return [r for g in ours for r in g[1]], max((d for g in ours for d in g[2]), default=0)


def forbidding(rules: list[tuple[bool, str]], url: str) -> str:
    """The rule that forbids this address, "" if it may be read: the longest fitting rule decides, and
    "allow" wins a tie (RFC 9309)."""
    parts = urlsplit(url)
    path = unquote(parts.path or "/") + (f"?{unquote(parts.query)}" if parts.query else "")
    best, allowed = "", True
    for allow, pattern in rules:
        end = pattern.endswith("$")
        regex = ".*".join(re.escape(unquote(p)) for p in pattern.rstrip("$").split("*"))
        if re.match(regex + ("$" if end else ""), path) and (len(pattern) > len(best) or (len(pattern) == len(best) and allow)):
            best, allowed = pattern, allow
    return "" if allowed else best


def sites_of(companies: list[Company]) -> list[Site]:
    sites: dict[str, Site] = {}
    lanes: dict[str, list[str]] = {}
    for c in companies:
        for url in dict.fromkeys(http.requests_of(lambda c=c: fetch_jobs(c))):
            host = urlsplit(url).netloc
            lane = http.lane_of(host)[0]
            hosts = lanes.setdefault(lane, [])
            if host not in sites:
                # Employers' own addresses on shared servers (SuccessFactors, BITE), and Umantis and concludis addresses, each have a robots.txt of their own.
                if lane != host and lane not in ("successfactors", "bite", "umantis", "concludis") and len(hosts) >= PER_PLATFORM:
                    sites[hosts[0]].stands_for += 1
                    continue
                hosts.append(host)
                sites[host] = Site(host)
            sites[host].urls.setdefault(url, c.name)
            sites[host].stands_for += 1
    return list(sites.values())


def check_site(site: Site) -> Site:
    try:
        text = http.get_text(f"https://{site.host}/robots.txt")
    except http.FetchError as e:
        # No robots.txt means no rules; a site that can't be asked stays unknown.
        if not re.search(r"HTTP (400|401|404|410)\b", str(e)):
            site.error = str(e)
        return site
    if re.match(r"\s*<(!doctype|html)", text, re.I):   # a web page instead: no rules
        return site
    rules, site.crawl_delay = rules_for(text)
    for url, company in site.urls.items():
        rule = forbidding(rules, url)
        if rule:
            site.forbidden[url] = (company, rule)
    return site


def check_sites(companies: list[Company], limit: int = 0) -> list[Site]:
    sites = sites_of(companies)
    with ThreadPoolExecutor(max_workers=12) as pool:
        return list(pool.map(check_site, sites[:limit] if limit else sites))


def report(sites: list[Site]) -> str:
    cell = lambda s: str(s).replace("|", "%7C")   # noqa: E731
    forbidden = [s for s in sites if s.forbidden]
    slow = [s for s in sites if s.crawl_delay > http.lane_of(s.host)[1]]
    unknown = [s for s in sites if s.error]
    lines = ["# What robots.txt allows", "", f"{len(sites)} sites asked: {len(sites) - len(forbidden) - len(unknown)} allow what is read there, "
             f"{len(forbidden)} forbid it, {len(unknown)} gave no answer.", ""]
    if forbidden:
        lines += ["## Forbidden", "", "| Site | Companies | Rule | Address | Example |", "|---|---:|---|---|---|"]
        for s in sorted(forbidden, key=lambda s: -s.stands_for):
            url, (company, rule) = next(iter(s.forbidden.items()))
            lines.append(f"| {s.host} | {s.stands_for} | `{cell(rule)}` | {cell(url)[:140]} | {cell(company)} |")
        lines.append("")
    if slow:
        lines += ["## A longer pause is asked for", "", "| Site | Asked for | Ours | Example |", "|---|---:|---:|---|"]
        lines += [f"| {s.host} | {s.crawl_delay:g} s | {http.lane_of(s.host)[1]:g} s | {cell(next(iter(s.urls.values())))} |" for s in slow]
        lines.append("")
    if unknown:
        lines += ["## No answer", "", "| Site | Error |", "|---|---|"] + [f"| {s.host} | {cell(s.error)[:160]} |" for s in unknown] + [""]
    return "\n".join(lines)
