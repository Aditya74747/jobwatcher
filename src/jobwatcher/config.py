"""Load and validate config.toml."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import Job

DEFAULT_CONFIG = "config.toml"
SOURCE_TYPES = ("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable",
                "personio", "recruitee", "eightfold", "phenom", "rss", "embedded", "arbeitsagentur", "arbeitnow", "join",
                "softgarden", "dvinci", "onlyfy", "beesite", "html", "jibe", "eures", "deel",
                "oracle", "dynatrace", "bsh", "markdown", "xmljobs", "hn_hiring", "pagewatch")
# Platforms that can search on their side; they get [settings].search_terms unless a company sets "search".
# SmartRecruiters is left out on purpose: one paged download of the whole board (100 jobs per
# request) is far lighter than one search per word (617 requests per round when it was searched).
SEARCHABLE = ("html", "eightfold", "phenom", "rss", "embedded", "arbeitsagentur", "eures")


class ConfigError(Exception):
    pass


# Letters that Unicode does not split into "base letter + accent".
_FOLD = str.maketrans({"ø": "o", "Ø": "o", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ł": "l", "Ł": "l",
                       "đ": "d", "Đ": "d", "ı": "i", "þ": "th", "ð": "d"})


def fold(text: str) -> str:
    """Lower-case text without accents, so spelling variants match each other.

    "München" -> "munchen", "Prácticas" -> "practicas", "Stażysta" -> "stazysta",
    "Ørsted" -> "orsted", "Straße" -> "strasse".
    """
    text = unicodedata.normalize("NFKD", text.translate(_FOLD))
    return "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()


def keyword_regex(keywords: list[str]) -> re.Pattern[str] | None:
    """Match keywords as whole words, ignoring case.

    A * at either end allows more letters there: "werkstud*" matches "Werkstudent:in"
    and "Werkstudierende", "*praktikum" matches "Pflichtpraktikum". Without a *, "intern"
    matches "Intern (m/w/d)" but not "International". A space also matches - _ or /.
    A leading = means the whole text must be exactly that: "=remote" matches "Remote"
    but not "Remote - US". Accents are ignored on both sides (see fold): the pattern
    must be searched in fold()-ed text.
    """
    parts = []
    for raw in keywords:
        k = fold(raw.strip())
        if k.startswith("="):  # "=remote": the whole text must be exactly this
            exact = r"[\s\-_/]+".join(re.escape(w) for w in re.split(r"[\s\-_/]+", k[1:]) if w)
            if exact:
                parts.append(rf"^\s*{exact}\s*$")
            continue
        core = k.strip("*")
        if not core:
            continue
        if "*" in core:
            raise ConfigError(f'Keyword "{k}": * works only at the start or end of a keyword, not inside it')
        body = r"[\s\-_/]+".join(re.escape(w) for w in re.split(r"[\s\-_/]+", core) if w)
        # Word boundaries apply only where the keyword itself starts/ends with a letter or digit,
        # so ", de" still matches the end of "Regensburg, BY, DE".
        start = r"\w*" if k.startswith("*") else (r"(?<!\w)" if re.match(r"\w", core) else "")
        end = r"\w*" if k.endswith("*") else (r"(?!\w)" if re.search(r"\w$", core) else "")
        parts.append(start + body + end)
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


def _is_generic(title: str, student_words: re.Pattern[str] | None) -> bool:
    """True for titles like "Werkstudent (m/w/d)" that name no field at all."""
    rest = re.sub(r"\([^)]*\)|\b[mwdfx]\s*/\s*[mwdfx](\s*/\s*[mwdfx])?\b", " ", title)
    # Working hours say nothing about the field: "Studentische Beschäftigung mit 40 Monatsstunden".
    rest = re.sub(r"\b(mit|bis zu|ca|pro|je)?\s*\d+\s*(monats|wochen)?(stunden|std|h)\b\.?(\s*(pro|im|/)\s*(monat|woche))?"
                  r"|\b(teilzeit|vollzeit|befristet|unbefristet)\b"
                  r"|\b(beschaftigung|assistant|assistenz|mitarbeit\w*|kraft|stelle|stellen|position|job)\b", " ", rest)
    if student_words:
        rest = student_words.sub(" ", rest)
    return len(re.sub(r"[^a-z]", "", rest)) < 4


@dataclass
class Filters:
    """Which new jobs are worth an alert. Empty lists mean 'allow everything'."""

    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    # Places that are clearly NOT wanted (e.g. "usa", "india", "london"). When this list is set,
    # a location that matches neither list (a small town such as "Weiterstadt") is kept rather
    # than dropped: missing a job is worse than one stray alert.
    outside: list[str] = field(default_factory=list)
    # Fields of work that are not wanted (e.g. mechanical, production, electrical). A job whose
    # title mentions one is dropped, unless the title also mentions a `field` word (a data or AI
    # job in a production setting is kept).
    avoid: list[str] = field(default_factory=list)
    # Germany only, for now (owner's choice, 2026-12-19): a job whose place is in `abroad` (other
    # European countries and cities) and names no `home` (German) place is dropped, unless the
    # job is remote (a `remote` word in its place or title). Empty `abroad` = all of Europe again.
    home: list[str] = field(default_factory=list)
    abroad: list[str] = field(default_factory=list)
    remote: list[str] = field(default_factory=list)
    # Seniority words ("senior", "lead"): such a job isn't alerted, but the market log still records
    # it (matches(job, ignore_level=True)). Empty for student jobs.
    level: list[str] = field(default_factory=list)
    # Broader tech words ("digital", "simulation", "automation"): they make a job count as a wanted
    # field, but don't rescue one in an avoided field ("Production Technology Assembly").
    broad: list[str] = field(default_factory=list)
    # Wanted fields: technology, software, AI and data words.
    field: list[str] = field(default_factory=list)
    # When true, a job must mention a `field` word (used for job boards of all employers).
    only_field: bool = False
    # The company's own name is not a field word: "SAP iXp Intern - Marketing" at SAP is marketing.
    own_name: str = ""

    def __post_init__(self) -> None:
        self._include = keyword_regex(self.include)
        self._exclude = keyword_regex(self.exclude)
        self._locations = keyword_regex(self.locations)
        self._outside = keyword_regex(self.outside)
        self._avoid = keyword_regex(self.avoid)
        self._field = keyword_regex(self.field)
        self._home = keyword_regex(self.home)
        self._abroad = keyword_regex(self.abroad)
        self._remote = keyword_regex(self.remote)
        self._broad = keyword_regex(self.broad)
        self._level = keyword_regex(self.level)

    def in_field(self, job: Job, strong_only: bool = False) -> bool:
        """Does the job mention a wanted field? Its title counts; so do the search words that found
        it (e.g. "Werkstudent KI"), and its listed occupation when the title says nothing more than
        "Werkstudent (m/w/d)" (occupations can be wrong, so only then)."""
        if not self._field:
            return False
        title = fold(job.title)
        if self.own_name:
            title = re.sub(rf"(?<!\w){re.escape(fold(self.own_name))}(?!\w)", " ", title)
        if self._field.search(title) or (not strong_only and self._broad and self._broad.search(title)):
            return True
        # Found by a field search ("Werkstudent KI"), unless title or occupation is an unwanted field.
        unwanted = self._avoid and (self._avoid.search(title) or self._avoid.search(fold(job.category)))
        if job.tags and not unwanted and self._field.search(fold(job.tags)):
            return True
        return bool(job.category and _is_generic(title, self._include) and self._field.search(fold(job.category)))

    def location_ok(self, location: str) -> bool:
        """True if a job at this location is wanted. An empty location is always kept."""
        if not self._locations or not location:
            return True
        place = fold(location)
        if self._locations.search(place):
            return True
        if self._outside:
            return not self._outside.search(place)
        return False

    def place_in(self, text: str) -> str:
        """The first wanted (European) place named anywhere in free text, "" if none, or if the text
        also names a place outside Europe first. For posts on forums and social sites, where the
        place is somewhere in the text, not in a field of its own."""
        if not self._locations:
            return ""
        folded = fold(text)
        inside = self._locations.search(folded)
        if not inside:
            return ""
        outside = self._outside.search(folded) if self._outside else None
        if outside and outside.start() < inside.start():
            return ""
        return text[inside.start():inside.end()] if len(text) == len(folded) else inside.group(0)

    def needs_description(self, job: Job) -> bool:
        """True for a job that fails only because its title names no field ("Werkstudent (m/w/d)",
        "Internship"): its description may show it is a data or software job."""
        title = fold(job.title)
        if not self.only_field or job.category or not self._field:
            return False
        if self._include and not self._include.search(title):
            return False
        if (self._exclude and self._exclude.search(title)) or (self._avoid and self._avoid.search(title)):
            return False
        return _is_generic(title, self._include) and not self.in_field(job) and self.location_ok(job.location)

    def student_candidate(self, job: Job) -> bool:
        """A student job by its title words alone (the field is not checked). For titles taken from a
        link, where letters like ü are lost ("Knstliche Intelligenz"), so the field check waits for
        the job's own page."""
        title = fold(job.title)
        if self._include and not self._include.search(title):
            return False
        return not (self._exclude and self._exclude.search(title)) and self.location_ok(job.location)

    def abroad_ok(self, job: Job) -> bool:
        """False for an on-site job elsewhere in Europe while `abroad` is set (Germany only). A place
        that names Germany too ("München; Wien"), any remote job, and an unknown place are kept."""
        if not self._abroad or not job.location:
            return True
        place = fold(job.location)
        if not self._abroad.search(place) or (self._home and self._home.search(place)):
            return True
        return bool(self._remote and (self._remote.search(place) or self._remote.search(fold(job.title))))

    def matches(self, job: Job, ignore_level: bool = False) -> bool:
        title = fold(job.title)
        if self._include and not self._include.search(title):
            return False
        if self._exclude and self._exclude.search(title):
            return False
        if not ignore_level and self._level and self._level.search(title):
            return False
        if self._avoid and self._avoid.search(title) and not self.in_field(job, strong_only=True):
            return False
        if self.only_field and not self.in_field(job):
            return False
        return self.location_ok(job.location) and self.abroad_ok(job)


@dataclass
class Company:
    name: str
    type: str
    options: dict[str, Any]
    filters: Filters
    enabled: bool = True

    def fingerprint(self) -> str:
        """Short id of what is fetched for this company. When it changes (other board, search words,
        countries), the next check records the jobs it now sees without alerting, like a first check."""
        what = {"type": self.type,
                "options": {k: v for k, v in self.options.items() if k not in ("check_every_minutes", "careers_url", "keep")}}
        if self.type == "workday":  # read from its sitemap since 2026-12-16: the first such check saves silently
            what["reader"] = "sitemap"
        return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode()).hexdigest()[:16]

    def require(self, key: str) -> str:
        value = self.options.get(key)
        if not value:
            raise ConfigError(f'Company "{self.name}" (type {self.type}) needs a "{key}" setting')
        return str(value)


@dataclass
class Config:
    path: Path
    interval_minutes: float
    database: Path
    notify_existing_on_first_run: bool
    request_gap_seconds: float
    max_parallel: int
    # Owner's choice (2026-12-19): an employer's job dated at night (22:00-06:00 German time) or on a
    # weekend is held back, except theses (watcher.off_hours).
    skip_off_hours: bool
    # Platform type -> minutes between checks, for heavy search-based platforms (default: every round)
    check_every: dict[str, float]
    search_terms: list[str]
    filters: Filters
    notify: dict[str, dict[str, Any]]
    companies: list[Company]
    # The job-market log (market.py): folder of monthly JSON-lines files, None = off; and the
    # name this watcher writes into each line ("student", "fulltime").
    market_log: Path | None = None
    watcher: str = "student"


def resolve_secret(value: Any) -> Any:
    """Values written as "env:NAME" are read from the environment variable NAME."""
    if isinstance(value, str) and value.startswith("env:"):
        name = value[4:]
        resolved = os.environ.get(name)
        if not resolved:
            raise ConfigError(f"Environment variable {name} is not set")
        return resolved
    return value


def config_path(explicit: str | None) -> Path:
    return Path(explicit or os.environ.get("JOBWATCHER_CONFIG") or DEFAULT_CONFIG)


def _str_list(value: Any, where: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return [v for v in value if v.strip()]
    raise ConfigError(f"{where} must be a list of strings")


def _filters(table: dict[str, Any], fallback: Filters, where: str) -> Filters:
    return Filters(
        include=_str_list(table["include"], f"{where}.include") if "include" in table else fallback.include,
        exclude=_str_list(table["exclude"], f"{where}.exclude") if "exclude" in table else fallback.exclude,
        locations=_str_list(table["locations"], f"{where}.locations") if "locations" in table else fallback.locations,
        outside=_str_list(table["outside"], f"{where}.outside") if "outside" in table else fallback.outside,
        avoid=_str_list(table["avoid"], f"{where}.avoid") if "avoid" in table else fallback.avoid,
        field=_str_list(table["field"], f"{where}.field") if "field" in table else fallback.field,
        broad=_str_list(table["broad"], f"{where}.broad") if "broad" in table else fallback.broad,
        only_field=bool(table["only_field"]) if "only_field" in table else fallback.only_field,
        home=_str_list(table["home"], f"{where}.home") if "home" in table else fallback.home,
        abroad=_str_list(table["abroad"], f"{where}.abroad") if "abroad" in table else fallback.abroad,
        remote=_str_list(table["remote"], f"{where}.remote") if "remote" in table else fallback.remote,
        own_name=str(table.get("name") or ""),
        level=_str_list(table["level"], f"{where}.level") if "level" in table else fallback.level,
    )


def load(path: Path) -> Config:
    if not path.exists():
        raise ConfigError(f"No config file at {path}. Run `jobwatcher init` to create one.")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path} is not valid TOML: {e}") from e

    settings = data.get("settings", {})
    global_filters = _filters(data.get("filters", {}), Filters(), "filters")
    search_terms = _str_list(settings.get("search_terms"), "settings.search_terms")
    # Optional shorter word lists for some platforms, e.g. Workday (one slow shared queue).
    terms_by_type = {str(k): _str_list(v, f"settings.search_terms_by_type.{k}")
                     for k, v in (settings.get("search_terms_by_type") or {}).items()}

    companies: list[Company] = []
    seen_names: set[str] = set()
    for i, raw in enumerate(data.get("company", []), start=1):
        name = str(raw.get("name") or "").strip()
        if not name:
            raise ConfigError(f"[[company]] #{i} has no name")
        if name.lower() in seen_names:
            raise ConfigError(f'Two companies are named "{name}"; names must be unique')
        seen_names.add(name.lower())
        kind = str(raw.get("type") or "").lower()
        if kind not in SOURCE_TYPES:
            raise ConfigError(
                f'Company "{name}" has type "{kind}"; use one of: {", ".join(SOURCE_TYPES)}'
            )
        options = {k: v for k, v in raw.items()
                   if k not in ("name", "type", "enabled", "include", "exclude", "locations", "outside",
                                "avoid", "field", "only_field", "home", "abroad", "remote", "level")}
        if kind in SEARCHABLE and "search" not in options and (terms_by_type.get(kind) or search_terms):
            options["search"] = terms_by_type.get(kind) or search_terms
        companies.append(Company(
            name=name,
            type=kind,
            options=options,
            filters=_filters(raw, global_filters, f'company "{name}"'),
            enabled=bool(raw.get("enabled", True)),
        ))

    db = Path(settings.get("database", "jobwatcher.db"))
    if not db.is_absolute():
        db = path.parent / db
    market = Path(str(settings["market_log"])) if settings.get("market_log") else None
    if market and not market.is_absolute():
        market = path.parent / market

    return Config(
        path=path,
        interval_minutes=max(1.0, float(settings.get("interval_minutes", 10))),
        database=db,
        notify_existing_on_first_run=bool(settings.get("notify_existing_on_first_run", False)),
        request_gap_seconds=max(0.5, float(settings.get("request_gap_seconds", 2))),
        max_parallel=min(32, max(1, int(settings.get("max_parallel", 24)))),
        skip_off_hours=bool(settings.get("skip_off_hours", False)),
        check_every={str(k): float(v) for k, v in (settings.get("check_every_minutes") or {}).items()},
        search_terms=search_terms,
        filters=global_filters,
        notify=data.get("notify", {}),
        companies=companies,
        market_log=market,
        watcher=str(settings.get("watcher") or "student"),
    )
