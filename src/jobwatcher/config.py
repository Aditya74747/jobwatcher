"""Load and validate config.toml."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tomllib
import unicodedata
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import http
from .models import Job

log = logging.getLogger(__name__)

DEFAULT_CONFIG = "config.toml"
# The full-time search (fulltime.toml, next to config.toml): same companies, own filters and alerts.
FULLTIME_CONFIG = "fulltime.toml"
# A site that must be asked for words gets a second, full-time search, saved under its own name.
FULLTIME_SUFFIX = " [full-time]"
SOURCE_TYPES = ("careerkit", "level_index", "ats_index", "public_jobs", "nrw", "greenhouse", "lever", "ashby", "workday", "smartrecruiters", "workable",
                "personio", "recruitee", "breezy", "eightfold", "phenom", "rss", "embedded", "arbeitsagentur", "arbeitnow", "germany_index", "tech_index", "join",
                "softgarden", "dvinci", "onlyfy", "beesite", "html", "jibe", "eures", "deel",
                "successfactors", "bite", "hibob", "cornerstone", "concludis", "umantis", "oracle", "dynatrace", "bsh", "deutschebahn", "markdown", "xmljobs", "hn_hiring", "pagewatch", "remoteboard")
# Platforms that can search on their side; they get [settings].search_terms unless a company sets "search".
# SmartRecruiters is left out on purpose: one paged download of the whole board (100 jobs per
# request) is far lighter than one search per word (617 requests per round when it was searched).
SEARCHABLE = ("deutschebahn", "html", "eightfold", "phenom", "rss", "embedded", "arbeitsagentur", "eures")
# Boards listing many employers: the same title there is usually another employer's job.
SNAPSHOT_TYPES = {"germany_index", "tech_index", "careerkit", "level_index", "ats_index"}
MANUAL_LINK_TYPES = SNAPSHOT_TYPES | {"markdown"}
MANY_EMPLOYERS = {"arbeitsagentur", "arbeitnow", "eures", "nrw"} | SNAPSHOT_TYPES


class ConfigError(Exception):
    pass


def base_name(company: str) -> str:
    """The company's own name, for its normal and its full-time search alike."""
    return company.removesuffix(FULLTIME_SUFFIX)


# Letters that Unicode does not split into "base letter + accent".
_FOLD = str.maketrans({"ø": "o", "Ø": "o", "æ": "ae", "Æ": "ae", "œ": "oe", "Œ": "oe", "ł": "l", "Ł": "l",
                       "đ": "d", "Đ": "d", "ı": "i", "þ": "th", "ð": "d"})


_OWN_HOME = r"(?:home[- ]?office|teletravail|teletrabajo|telelavoro|thuiswerk|telearbeit)"
_HOME = rf"(?:remote|{_OWN_HOME}|mobiles? arbeit\w*)"
_NOT_REMOTE = re.compile(rf"\b(?:no|not|non|nicht|kein\w*|ohne|without|pas de|sans|sin|senza|geen|niet)(?: \w+){{0,2}} {_HOME}"
                         rf"|{_HOME}(?: work(?:ing)?)?\s*[:-]?\s*(?:is |ist )?(?:leider |currently |derzeit )?(?:not?\b|isn['’]?t\b|nicht|nein|non\b)[\w ]*|\bremote[- ](?:sensing|control\w*)")
# "Homeoffice möglich", "mobiles Arbeiten", "50 % remote": some days from home, how many is an open question. Not
# remote work, unless the words around it say all of it ("100 % Homeoffice", "télétravail complet possible").
_SOME_DAYS = re.compile(rf"\b{_OWN_HOME}(?:[- ]\w+){{0,2}}[- ](?:moglich\w*|optional\w*|option\w*|nach absprache|possible|available|posible|possibile)\b"
                        rf"|\b(?:option\w*|moglichkeit\w*|zeitweise\w*|teilweise\w*|anteilig\w*|tage?|days?|jours?|mit|inkl\w*)\.? (?:\w+ )?{_OWN_HOME}\b"
                        rf"|\bmobiles? arbeiten\b|\b[1-9]\d? ?(?:%|prozent) (?:von )?{_HOME}\b")
_ALL_DAYS = re.compile(r"\b100 ?(?:%|prozent)|\b(?:fully|full(?![- ]time)|vollstandig\w*|komplett\w*|ausschliesslich|complet\w*)\b")
# Not a senior role; "(Senior) Data Analyst" is open to both.
_NO_LEVEL = re.compile(r"\blead[- ]gen(?:eration)?\b|\bsenior living\b|\bhead ?office\b|\((?:senior|sr\.?|lead)\)")
_JUNIOR = re.compile(r"\b(?:junior\w*|jr|entry[- ]level|einsteiger\w*|berufseinsteiger\w*|absolvent\w*|graduate\w*|trainee\w*)\b")
_HYBRID = re.compile(r"\b(?:hybrid\w*|hibrido|ibrido|teilweise|teils|partially|partly|partiel\w*|parcial\w*)\b"
                     r"|\b[1-4](?: ?- ?[1-5])? (?:tage?|days?) (?:\w+ ){0,2}(?:remote|home)")


# Characters nobody sees, which split words for a search: soft hyphens, zero-width spaces and marks
# ("Werk\u00adstudent:in"; about 130 saved titles had one on 2026-12-24), and hyphens that aren't "-".
_FOLD.update({ord(ch): None for ch in "\u00ad\u034f\u180e\u200b\u200c\u200d\u200e\u200f\u2060\u2061\u2062\u2063\u2064\ufeff"})
_FOLD.update({ord(ch): "-" for ch in "\u2010\u2011\u2012\u2212"})


def fold(text: str) -> str:
    """Lower-case text without accents, so spelling variants match each other.

    "München" -> "munchen", "Prácticas" -> "practicas", "Stażysta" -> "stazysta",
    "Ørsted" -> "orsted", "Straße" -> "strasse".
    """
    text = unicodedata.normalize("NFKD", text.translate(_FOLD))
    return "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()


def _some_days(text: str) -> list[re.Match[str]]:
    return [m for m in _SOME_DAYS.finditer(text) if not _ALL_DAYS.search(text[max(0, m.start() - 15):m.end()])]


def home_office_open(text: str) -> bool:
    """True if folded text offers some work from home ("Homeoffice möglich") without saying that all of it is."""
    return bool(_some_days(_NOT_REMOTE.sub(" ", text)))


def says_remote(words: re.Pattern[str], text: str) -> bool:
    """True if folded text names remote work with one of `words`, neither denied ("kein Homeoffice") nor only possible."""
    text = _NOT_REMOTE.sub(" ", text)
    for m in reversed(_some_days(text)):
        text = f"{text[:m.start()]} {text[m.end():]}"
    return bool(words.search(text))


US_STATES = frozenset("AL AK AZ AR CA CO CT FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH "
                      "OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())   # DE is left out: Germany
_STATES = {**dict.fromkeys(US_STATES, "USA"), **dict.fromkeys(("ON", "QC", "BC"), "Canada")}
# Country codes in places ("Auckland, NZ", "NL Boxmeer", "Leeds GBR") and the names the word lists know.
# Left out: codes that mean something else in Germany (BW, BY, HE, TH... are states, SG is St. Gallen,
# IT a department, SE, AG and KG legal forms, AT and CH as in "D-A-CH").
_COUNTRIES = {code: name for name, codes in {
    "Argentina": "ARG", "Australia": "AU AUS NSW VIC QLD", "Brazil": "BR BRA", "Canada": "CAN MB", "Chile": "CHL",
    "China": "CN CHN", "Colombia": "COL", "Costa Rica": "CRI", "Ecuador": "EC ECU", "Egypt": "EG EGY", "Guatemala": "GTM",
    "Hong Kong": "HK HKG", "India": "IND", "Indonesia": "IDN", "Israel": "ISR", "Japan": "JP JPN", "Jordan": "JOR",
    "Kosovo": "XK XKX", "Kuwait": "KWT", "Malaysia": "MY MYS", "Mexico": "MX MEX", "New Zealand": "NZ NZL",
    "Pakistan": "PK PAK", "Peru": "PE", "Philippines": "PH PHL", "Qatar": "QAT", "Saudi Arabia": "KSA SAU",
    "Serbia": "RS SRB", "Singapore": "SGP", "South Africa": "ZA ZAF", "Korea": "KR KOR", "Taiwan": "TW TWN",
    "Thailand": "THA", "Turkey": "TR TUR", "Ukraine": "UA UKR", "United Arab Emirates": "AE ARE",
    "United Kingdom": "GB GBR UK", "Uruguay": "URY", "USA": "USA NYC", "Vietnam": "VN VNM",
    "Denmark": "DK DNK", "France": "FR FRA", "Hungary": "HU HUN", "Ireland": "IE IRL", "Netherlands": "NL NLD",
    "Poland": "PL POL", "Portugal": "PT PRT", "Spain": "ES ESP",
}.items() for code in codes.split()}
_PLACE_END = re.compile(r"(?:[\s,]+(?:remote|hybrid|[\d-]*\d))+$", re.IGNORECASE)   # ", Remote", " 60123"
_CODE_END = re.compile(r"(?:^|(?<!&)(?:[,.-]\s*|\s))([A-Z]{2,3})$")
_CODE_START = re.compile(r"([A-Z]{2,3})(\s*-\s*|\s+)(?=[A-Z]\w*[^\W\dA-Z])")   # "CHN Hebei", not "RIO CLARO"


_PLACE_PARTS = re.compile(r"[;|,/()]|\s[-–—]\s|\r|\n")


def town_key(folded: str) -> str:
    """A town's name as towns.txt spells it: no postcode, hyphens and apostrophes as spaces ("78140 Vélizy-Villacoublay")."""
    return " ".join(re.sub(r"\b[\d-]*\d\b|\bcedex\b|[-'’.]", " ", folded).split())


@lru_cache(maxsize=1)
def _towns() -> dict[str, str]:
    """Town -> country (towns.txt, from GeoNames). A foreign town whose name a German place has too is not in it."""
    towns = {}
    for line in Path(__file__).with_name("towns.txt").read_text(encoding="utf-8").splitlines():
        country, tab, names = line.partition("\t")
        if tab and not line.startswith("#"):
            towns.update(dict.fromkeys(names.split("|"), country))
    return towns


def countries_of(text: str) -> list[str]:
    """The countries of the towns that stand alone in a place or title ("Stage Data H/F - Cholet"): only a
    whole part between commas, brackets or dashes counts, so a town's name inside other words says nothing."""
    towns = _towns()
    return list(dict.fromkeys(towns[k] for part in _PLACE_PARTS.split(fold(text)) if (k := town_key(part)) in towns))


_UK_POSTCODE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]? \d[A-Z]{2}\b")   # "Winnersh, Berkshire, RG41 5TP"


@lru_cache(maxsize=50000)
def place_text(location: str) -> str:
    """A job's place, folded, with the countries its codes stand for added: "Buffalo NY" is in the USA,
    "Auckland, NZ" in New Zealand. Only capital codes at the start or end of a place count, and an unknown
    one changes nothing, so a small German town stays a place that no list knows (such jobs are kept)."""
    found = []
    for place in re.split(r"[;|]", location):
        place = _PLACE_END.sub("", place.strip())
        end, start = _CODE_END.search(place), _CODE_START.match(place)
        if end and end[1] in _STATES and end.start():
            found.append(_STATES[end[1]])
        elif end and not (len(end[1]) == 2 and end[0].startswith(" ")):   # "Leitende ohne BR" is not in Brazil
            found.append(_COUNTRIES.get(end[1], ""))
        if start:   # a state needs its dash: "TX - Frisco"
            found.append(_COUNTRIES.get(start[1]) or ("-" in start[2] and _STATES.get(start[1])) or "")
    if _UK_POSTCODE.search(location):
        found.append("united kingdom")
    found += countries_of(location)
    # "Geiselhöring, In Schicht" is not in Indiana.
    text = re.sub(r",\s*[Ii]n\s+(?=\w)", " ", location)
    return fold("; ".join([text, *dict.fromkeys(f for f in found if f)]))


def keyword_regex(keywords: list[str]) -> re.Pattern[str] | None:
    """Match keywords as whole words, ignoring case.

    A * at either end allows more letters there: "werkstud*" matches "Werkstudent:in"
    and "Werkstudierende", "*praktikum" matches "Pflichtpraktikum". Without a *, "intern"
    matches "Intern (m/w/d)" but not "International". A space also matches - _ or /.
    A leading = means the whole text must be exactly that: "=remote" matches "Remote"
    but not "Remote - US". Accents are ignored on both sides (see fold): the pattern
    must be searched in fold()-ed text.
    """
    return _keyword_regex(tuple(keywords))


# Nearly every company has the same word lists: built once, not once per company (loading the config
# took 44 s at 4,439 companies).
@lru_cache(maxsize=1024)
def _keyword_regex(keywords: tuple[str, ...]) -> re.Pattern[str] | None:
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


_COMPANY_TAGLINE = re.compile(r"\|\s*(?:legal\s+)?ai(?:\s+tech)?\s+scale[\s‑–-]?up\s*(?=\||$)")
_CONTENT_WORK = re.compile(r"\b(?:content[\s-]+(?:marketing|creator|management)|social[\s-]+media)\b")


# German "Personal" is HR, English "personal" isn't; planning crews and shifts is operations. Taken out before `avoid` is searched.
_NOT_HR = re.compile(r"\bpersonal(?:is|iz|ity|ly|einsatz|kapazit|trainer|verantwort|pool|center)\w*|\bpeople advisory\b"
                     r"|\bpersonal[\s-]+(?=(?:care|insurance|lending|clients?|income|tax|brands|protection|injuries|finance|banking|wealth|loans?|lines|credit|computer|computing|workspace|devices?|electronics|data|assistants?"
                     r"|trainer|training|safety|protective|equipment|mobility|robot\w*|health|growth|brand|shopper|shopping|injury|ai|digital|technology|products?"
                     r"|meeting|talk|contact|conversation|interests?|preferences?|development|experiences?|information|use|projects?|and professional)\b)")


def field_title(text: str) -> str:
    """Remove misleading field words from a folded title. Keep the original for display and remote checks."""
    if "|" in text:
        text = _COMPANY_TAGLINE.sub(" ", text)
    if "seo" in text and _CONTENT_WORK.search(text):
        text = re.sub(r"\bseo\b", " ", text)
    if "digitalisierung" in text:
        # HR process digitisation alone does not establish a technical role.
        text = re.sub(r"\bhr[\s/-]+digitalisierung\b", "hr", text)
    return text


def _is_generic(title: str, student_words: re.Pattern[str] | None) -> bool:
    """True for titles like "Werkstudent (m/w/d)" that name no field at all."""
    rest = re.sub(r"\([^)]*\)|\b[mwdfx]\s*/\s*[mwdfx](\s*/\s*[mwdfx])?\b", " ", title)
    # Working hours say nothing about the field: "Studentische Beschäftigung mit 40 Monatsstunden".
    rest = re.sub(r"\b(mit|bis zu|ca|pro|je)?\s*\d+\s*(monats|wochen)?(stunden|std|h)\b\.?(\s*(pro|im|/)\s*(monat|woche))?"
                  r"|\b(teilzeit|vollzeit|befristet|unbefristet)\b"
                  r"|\b(beschaftigung|research(er)?|assistant|assistenz|mitarbeit\w*|kraft|stelle|stellen|position|job)\b", " ", rest)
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
    # Title words of other languages ("Stage", "Stagiaire", "Praktyki"): such a job is abroad unless its place
    # or title names Germany, whatever its place says ("Tout", "Remote" or nothing).
    abroad_titles: list[str] = field(default_factory=list)
    # Only fully remote jobs, also in `home` (the full-time search, owner's choice 2026-12-25). `home` then
    # holds the countries whose remote jobs count, `abroad` all others.
    remote_only: bool = False
    # Of those, the words of each country and region, by its name: where one may live for the job. See live_in.
    areas: dict[str, list[str]] = field(default_factory=dict)
    # With remote_only, student jobs are judged by filters of their own: `student` is the student search (what it
    # takes stands in its list already), `interns` the same rules for remote jobs of all chosen countries.
    student: Filters | None = None
    interns: Filters | None = None
    # Seniority words ("senior", "lead"): such a job isn't alerted, but the market log still records
    # it (matches(job, ignore_level=True)). Empty for student jobs.
    level: list[str] = field(default_factory=list)
    # Broader tech words ("digital", "simulation", "automation"): they make a job count as a wanted
    # field, but don't rescue one in an avoided field ("Production Technology Assembly").
    broad: list[str] = field(default_factory=list)
    # Kinds of other fields that aren't wanted even then, by words of the title: such an ad isn't read at all. A title that
    # also has a `degree_keep` word is a wanted kind of work in that sector ("Einkauf Chemie").
    degree_avoid: list[str] = field(default_factory=list)
    degree_keep: list[str] = field(default_factory=list)
    # Wanted fields: technology, software, AI and data words.
    field: list[str] = field(default_factory=list)
    # When true, a job must mention a `field` word (used for job boards of all employers).
    only_field: bool = False
    # With only_field: a job of another field counts too when its own ad accepts a comparable degree
    # (Job.degree, see degree.py). It goes onto the page of open jobs, never to the phone.
    open_degree: bool = False
    # The company's own name is not a field word: "SAP iXp Intern - Marketing" at SAP is marketing.
    own_name: str = ""

    def __post_init__(self) -> None:
        self._include = keyword_regex(self.include)
        self._exclude = keyword_regex(self.exclude)
        self._locations = keyword_regex(self.locations)
        self._outside = keyword_regex(self.outside)
        self._avoid = keyword_regex(self.avoid)
        self._degree_avoid = keyword_regex(self.degree_avoid)
        self._degree_keep = keyword_regex(self.degree_keep)
        self._field = keyword_regex(self.field)
        self._home = keyword_regex(self.home)
        self._abroad = keyword_regex(self.abroad)
        self._remote = keyword_regex(self.remote)
        self._broad = keyword_regex(self.broad)
        self._level = keyword_regex(self.level)
        self._abroad_titles = keyword_regex(self.abroad_titles)
        self._areas = {name: keyword_regex(words) for name, words in self.areas.items()}

    def in_field(self, job: Job, strong_only: bool = False) -> bool:
        """Does the job mention a wanted field? Its title counts; so do the search words that found
        it (e.g. "Werkstudent KI"), and its listed occupation when the title says nothing more than
        "Werkstudent (m/w/d)" (occupations can be wrong, so only then)."""
        if not self._field:
            return False
        title = field_title(fold(job.title))
        if self.own_name:
            title = re.sub(rf"(?<!\w){re.escape(fold(self.own_name))}(?!\w)", " ", title)
        if self._field.search(title) or (not strong_only and self._broad and self._broad.search(title)):
            return True
        # Found by a field search ("Werkstudent KI"), unless title or occupation is an unwanted field.
        unwanted = self._avoided(title) or self._avoided(fold(job.category))
        if job.tags and not unwanted and self._field.search(fold(job.tags)):
            return True
        return bool(job.category and _is_generic(title, self._include) and self._field.search(fold(job.category)))

    def _avoided(self, text: str) -> re.Match[str] | None:
        """The unwanted field of work that folded text names."""
        return self._avoid.search(_NOT_HR.sub(" ", text) if "pe" in text else text) if self._avoid else None

    def unwanted_kind(self, title: str) -> str:
        """The word of a folded title that makes a job of another field an unwanted one; "" if none."""
        word = self._degree_avoid.search(title) if self._degree_avoid else None
        return word[0] if word and not (self._degree_keep and self._degree_keep.search(title)) else ""

    def worth_reading(self, job: Job) -> bool:
        """May the ad of a job of another field still be read, by its title? False for a kind that became unwanted while it waited."""
        title = fold(job.title)
        return self.open_degree and not self._avoided(title) and not self.unwanted_kind(title) and not (self._exclude and self._exclude.search(title))

    def location_ok(self, location: str) -> bool:
        """True if a job at this location is wanted. An empty location is always kept."""
        if not self._locations or not location:
            return True
        place = place_text(location)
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

    def places_in(self, text: str) -> list[str]:
        """Every wanted place named in a short text."""
        folded = fold(text)
        return [text[m.start():m.end()] if len(text) == len(folded) else m.group(0)
                for m in self._locations.finditer(folded)] if self._locations else []

    def needs_degree(self, job: Job) -> bool:
        """Only its field speaks against this job: its ad may accept a comparable degree, so it is worth reading."""
        return self.open_degree and self.only_field and not job.degree and self.dropped_by(job) == "field" \
            and self.matches(replace(job, degree="?"))

    def needs_description(self, job: Job) -> bool:
        """True for a job that fails only because its title names no field ("Werkstudent (m/w/d)",
        "Internship"): its description may show it is a data or software job."""
        title = fold(job.title)
        if not self.only_field or job.category or not self._field:
            return False
        if self._include and not self._include.search(title):
            return False
        if (self._exclude and self._exclude.search(title)) or self._avoided(title):
            return False
        return _is_generic(title, self._include) and not self.in_field(job) and self.location_ok(job.location) \
            and self.abroad_ok(job)   # no description makes an on-site job in Milan fit

    def student_candidate(self, job: Job) -> bool:
        """A student job by its title words alone (the field is not checked). For titles taken from a
        link, where letters like ü are lost ("Knstliche Intelligenz"), so the field check waits for
        the job's own page."""
        title = fold(job.title)
        if self._include and not self._include.search(title):
            return False
        # Without student words (the full-time search) every job would be a candidate, so there the
        # link's title must already name the field, and no senior role gets its page opened.
        if not self._include and self.only_field and not self.in_field(job):
            return False
        if self._senior(title) or (self.remote_only and not self.fully_remote(job)):
            return False
        return not (self._exclude and self._exclude.search(title)) and self.location_ok(job.location)

    def _senior(self, title: str) -> bool:
        """True if a folded title names a senior level. The first level word decides: "Junior Data
        Engineer (Head Office)" is a junior role, "Senior Manager Graduate Program" a senior one."""
        found = self._level.search(_NO_LEVEL.sub(lambda m: "." * len(m[0]), title)) if self._level else None
        junior = _JUNIOR.search(title)
        return bool(found) and not (junior and junior.start() < found.start())

    def abroad_ok(self, job: Job) -> bool:
        """False for an on-site job elsewhere in Europe while `abroad` is set (Germany only). A place
        that names Germany too ("München; Wien"), any remote job, and an unknown place are kept. When the
        place says nothing ("Tout", "In-Office", empty), a town in the title counts ("Stage Data - Annecy")."""
        if self.remote_only and not self.fully_remote(job):
            return False
        if not self._abroad:
            return True
        place, title = place_text(job.location), fold(job.title)
        if self._home and self._home.search(place):
            return True
        if self._abroad_titles and self._abroad_titles.search(title):
            return bool(self._home and self._home.search(place_text(job.title)))
        if not self._abroad.search(place):
            if (self._locations and self._locations.search(place)) or (self._outside and self._outside.search(place)):
                return True
            towns = countries_of(job.title)
            if not towns or "Germany" in towns or (self._home and self._home.search(place_text(job.title))):
                return True
        if self.remote_only:
            return False
        # Some days on site abroad are not remote, "kein Homeoffice" and "Homeoffice möglich" aren't either,
        # and "Remote Sensing" is a subject.
        if _HYBRID.search(place) or _HYBRID.search(title):
            return False
        return bool(self._remote and any(says_remote(self._remote, x) for x in (place, title)))

    def fully_remote(self, job: Job) -> bool:
        """True if the place or the title calls the job remote, not hybrid and not only for some days."""
        texts = fold(job.location), fold(job.title)
        if not self._remote or not any(self._remote.search(x) for x in texts):   # most jobs end here
            return False
        return not any(_HYBRID.search(x) for x in texts) and any(says_remote(self._remote, x) for x in texts)

    def _from_germany(self, job: Job) -> bool:
        """False for a remote job that is only for people living elsewhere: of other fields those are too many."""
        live = self.live_in(job) if self.remote_only else []
        return not live or bool({"Germany", "Europe", "Worldwide"} & set(live))

    def live_in(self, job: Job) -> list[str]:
        """Where one may live for this remote job: the countries and regions (`areas`) that its place names, or else its
        title ("Remote - US": USA). "Elsewhere" if it names only others, empty if it doesn't say."""
        for text in (place_text(job.location), place_text(job.title)):
            if named := [name for name, words in self._areas.items() if words and words.search(text)]:
                return named
            if self._abroad and self._abroad.search(text):
                return ["Elsewhere"]
        return []

    def matches(self, job: Job, ignore_level: bool = False) -> bool:
        return not self.why_not(job, ignore_level)

    def why_not(self, job: Job, ignore_level: bool = False) -> str:
        """Which filter drops this job, in words; "" if it passes them all."""
        return self._drop(job, ignore_level)[1]

    def dropped_by(self, job: Job) -> str:
        """The name of the filter that drops this job (include, exclude, level, avoid, field, outside,
        abroad); "" if it passes them all."""
        return self._drop(job)[0]

    def _drop(self, job: Job, ignore_level: bool = False) -> tuple[str, str]:
        if self.remote_only and not self.fully_remote(job):   # first, because it settles most jobs
            return "remote", "neither its place nor its title says that it is fully remote (fulltime.toml, remote_only)"
        title = fold(job.title)
        if self.student and self.interns and self.student._include and self.student._include.search(title):
            return ("student", "it stands in the student list") if self.student.matches(job) else self.interns._drop(job)
        if self._include and not self._include.search(title):
            return "include", "its title has no student word (filters.include)"
        if self._exclude and (word := self._exclude.search(title)):
            return "exclude", f'its title has the unwanted word "{word[0]}" (filters.exclude)'
        if not ignore_level and self._senior(title):
            return "level", "its title names a senior level (filters.level)"
        if (word := self._avoided(title)) and not self.in_field(job, strong_only=True):
            return "avoid", f'"{word[0]}" in its title is an unwanted field, and no strong tech word outweighs it (filters.avoid, filters.field)'
        if self.only_field and not self.in_field(job):
            if not (self.open_degree and job.degree and self._from_germany(job)):
                return "field", "its title names no software, AI, data or tech word (filters.field, filters.broad)"
            if word := self.unwanted_kind(title):
                return "field", f'"{word}" in its title is a kind of other field that isn\'t wanted (filters.degree_avoid)'
        if not self.location_ok(job.location):
            return "outside", f'its place "{job.location}" is outside Europe (filters.outside)'
        if self.remote_only and self.live_in(job) == ["Elsewhere"]:
            return "abroad", "it is only for people living in other countries (fulltime.toml, remote_only.countries)"
        if not self.abroad_ok(job):
            return "abroad", f'its place "{job.location}" is not in Germany, and the job isn\'t remote (filters.abroad)'
        return "", ""


@dataclass
class Company:
    name: str
    type: str
    options: dict[str, Any]
    filters: Filters
    enabled: bool = True
    # The full-time search, while it is on: its filters for this company's jobs (None: not judged for
    # it), whether the student search reads them too, and whether only junior titles are alerted.
    fulltime: Filters | None = None
    student: bool = True
    fulltime_junior_only: bool = False

    def judges(self) -> list[tuple[bool, Filters]]:
        """The searches this company's jobs are judged by, as (full-time?, filters)."""
        return ([(False, self.filters)] if self.student else []) + ([(True, self.fulltime)] if self.fulltime else [])

    def wants(self, job: Job) -> bool:
        return any(f.matches(job) for _, f in self.judges())

    def fingerprint(self) -> str:
        """Short id of what is fetched for this company. When it changes (other board, search words,
        countries), the next check records the jobs it now sees without alerting, like a first check."""
        what = {"type": self.type,
                "options": {k: v for k, v in self.options.items() if k not in ("check_every_minutes", "careers_url", "keep", "company_id")}}
        if self.type == "workday":  # read from its sitemap since 2026-12-16: the first such check saves silently
            what["reader"] = "sitemap"
        if self.type == "phenom":   # later pages follow the search word since 2026-12-25: older jobs come into view
            what["reader"] = "pages"
        return hashlib.sha256(json.dumps(what, sort_keys=True, default=str).encode()).hexdigest()[:16]

    def require(self, key: str) -> str:
        value = self.options.get(key)
        if not value:
            raise ConfigError(f'Company "{self.name}" (type {self.type}) needs a "{key}" setting')
        return str(value)


@dataclass
class FullTime:
    """The full-time search (fulltime.toml): its own alert channel, and the extra searches it needs."""

    notify: dict[str, dict[str, Any]]
    searches: list[Company]
    filters: Filters                          # which jobs count at all: they go onto the page of open jobs
    alert: Filters = field(default_factory=Filters)   # which of those are also alerted ([alert]); empty: all
    max_per_day: int = 0                      # alerts a day at most; 0: no limit
    page_only: bool = False                   # no phone alerts at all, only the page of open jobs ([remote_only])


@dataclass
class Config:
    path: Path
    interval_minutes: float
    database: Path
    notify_existing_on_first_run: bool
    request_gap_seconds: float
    max_parallel: int
    # True: an employer's job dated at night (22:00-06:00 German time) is held back, except theses
    # (watcher.off_hours). Off since 2026-12-27, the owner's word: every hour and day alerts.
    skip_off_hours: bool
    retire: bool             # False: a company without matching jobs is still checked once a day, never dropped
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
    fulltime: FullTime | None = None   # None: switched off
    fulltime_problem: str = ""         # why it is off although it should be on
    priority_companies: frozenset[str] = frozenset()
    # Jobs of other fields that accept a comparable degree (Filters.open_degree) go to the phone if they came after this
    # moment (ISO time); "": never, they are only on the page.
    degree_alerts_since: str = ""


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
        exclude=(_str_list(table["exclude"], f"{where}.exclude") if "exclude" in table else fallback.exclude)
                + _str_list(table.get("exclude_more"), f"{where}.exclude_more"),
        locations=_str_list(table["locations"], f"{where}.locations") if "locations" in table else fallback.locations,
        outside=_str_list(table["outside"], f"{where}.outside") if "outside" in table else fallback.outside,
        avoid=_str_list(table["avoid"], f"{where}.avoid") if "avoid" in table else fallback.avoid,
        field=_str_list(table["field"], f"{where}.field") if "field" in table else fallback.field,
        broad=_str_list(table["broad"], f"{where}.broad") if "broad" in table else fallback.broad,
        only_field=bool(table["only_field"]) if "only_field" in table else fallback.only_field,
        open_degree=bool(table["open_degree"]) if "open_degree" in table else fallback.open_degree,
        degree_avoid=_str_list(table["degree_avoid"], f"{where}.degree_avoid") if "degree_avoid" in table else fallback.degree_avoid,
        degree_keep=_str_list(table["degree_keep"], f"{where}.degree_keep") if "degree_keep" in table else fallback.degree_keep,
        home=_str_list(table["home"], f"{where}.home") if "home" in table else fallback.home,
        abroad=_str_list(table["abroad"], f"{where}.abroad") if "abroad" in table else fallback.abroad,
        remote=_str_list(table["remote"], f"{where}.remote") if "remote" in table else fallback.remote,
        abroad_titles=_str_list(table["abroad_titles"], f"{where}.abroad_titles") if "abroad_titles" in table else fallback.abroad_titles,
        own_name=str(table.get("name") or ""),
        level=_str_list(table["level"], f"{where}.level") if "level" in table else fallback.level,
    )


_LISTS = ("include", "exclude", "locations", "outside", "avoid", "degree_avoid", "degree_keep", "field", "broad", "home", "abroad", "remote", "level")


def _fulltime_filters(table: dict[str, Any], student: Filters, places: list[str]) -> Filters:
    """The student filters with the full-time changes: a list replaces the student one, `NAME_more`
    adds to it and `NAME_less` takes words out, so a word added for one search helps the other.
    `places` are those of the countries that count as home besides Germany."""
    lists = {}
    for key in _LISTS:
        words = _str_list(table[key], f"fulltime filters.{key}") if key in table else list(getattr(student, key))
        less = set(_str_list(table.get(f"{key}_less"), f"fulltime filters.{key}_less"))
        lists[key] = [w for w in words if w not in less] + _str_list(table.get(f"{key}_more"), f"fulltime filters.{key}_more")
    if table.get("exclude_student_jobs", True):
        lists["exclude"] += student.include
    if lists["locations"]:      # empty: every place is wanted
        known = set(lists["locations"])
        lists["locations"] += [w for w in places if w not in known]
    lists["home"], lists["abroad"] = _at_home(lists["home"], lists["abroad"], places)
    return Filters(**lists, only_field=bool(table.get("only_field", student.only_field)),
                   open_degree=bool(table.get("open_degree", student.open_degree)))


def _remote_only(table: dict[str, Any], filters: Filters, student: Filters) -> Filters:
    """[remote_only] of fulltime.toml: only fully remote jobs, and only those for people in the chosen countries
    or regions ("Remote - Europe"). A remote job that names no country is kept. Remote student jobs count too."""
    areas = {name: _str_list(words, f"fulltime remote_only.{part}.{name}") for part in ("regions", "countries") for name, words in (table.get(part) or {}).items()}
    if "Germany" in areas:
        areas["Germany"] += student.home
    home = [w for words in areas.values() for w in words]
    known = {fold(w) for w in home}
    abroad = [w for w in dict.fromkeys(filters.abroad + filters.home + filters.outside + _str_list(table.get("abroad_more"), "fulltime remote_only.abroad_more")) if fold(w) not in known]
    unwanted = _str_list(table.get("exclude_more"), "fulltime remote_only.exclude_more")
    anywhere = {"home": home, "abroad": abroad, "locations": [], "outside": [], "remote_only": True, "areas": areas, "abroad_titles": [],
                "remote": _str_list(table.get("remote"), "fulltime remote_only.remote") or filters.remote}
    interns = replace(student, exclude=student.exclude + unwanted, **anywhere)
    return replace(filters, exclude=filters.exclude + unwanted, student=student, interns=interns, **anywhere)


def _at_home(home: list[str], abroad: list[str], places: list[str]) -> tuple[list[str], list[str]]:
    """`places` move from abroad to home: a country can't be both."""
    home = home + places
    folded = {fold(w) for w in home}
    return home, [w for w in abroad if fold(w) not in folded]


def _alert_rules(table: dict[str, Any], jobs: Filters, student: Filters, countries: dict[str, list[str]]) -> Filters:
    """[alert] of fulltime.toml as filters: which of the jobs that pass `jobs` are worth a phone alert.
    Abroad, not even a remote job is. A place that no list knows (a small German town) counts as Germany."""
    rules = Filters(include=_str_list(table.get("titles"), "fulltime alert.titles"),
                    exclude=_str_list(table.get("titles_not"), "fulltime alert.titles_not"))
    if "countries" in table:
        chosen = [fold(c) for c in _str_list(table["countries"], "fulltime alert.countries")]
        unknown = [c for c in chosen if c not in countries and c != "germany"]
        if unknown or not chosen:
            raise ConfigError(f"alert.countries: use Germany or a name under [countries], not {', '.join(unknown) or 'an empty list'}")
        german = student.home if "germany" in chosen else []
        home, abroad = _at_home(german, jobs.abroad + jobs.home, [w for c in chosen for w in countries.get(c, [])])
        rules = replace(rules, home=home, abroad=abroad)
    return rules


def is_searched(kind: str, options: dict[str, Any]) -> bool:
    """True if the site is asked for words (so another search needs other words), False if it lists
    all its jobs, or if its `search` holds page numbers and not words."""
    if kind not in SEARCHABLE:
        return False
    if kind in ("html", "rss", "embedded") and "{search}" not in json.dumps(
            [options.get("url"), options.get("more_urls"), options.get("payload")]):
        return False
    return not all(t.isdigit() for t in _str_list(options.get("search") or ["words"], "search"))


def add_fulltime(cfg: Config, path: Path, force: bool = False) -> None:
    """Switch the full-time search on when fulltime.toml says `enabled = true`: every company's jobs
    are then judged twice, and searched sites get a second search with full-time words. Its alerts
    must have their own ntfy topic: with none, or with the student one, it stays off (owner's rule).
    `force` (tests): the whole search as planned for January, whatever `enabled` and [remote_only] say."""
    if not path.exists():
        return
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        if not (data.get("enabled") or force):
            return
        # Only remote jobs for now (owner, 2026-12-25): a page of their own, no phone alerts, no second searches.
        only_remote = data.get("remote_only") or {}
        only_remote = only_remote if only_remote.get("enabled") and not force else {}
        channels = {}
        for name, table in {} if only_remote else (data.get("notify") or {}).items():
            channels[name] = {k: v if force else resolve_secret(v) for k, v in table.items()} \
                if table.get("enabled") else table
        topic = str((channels.get("ntfy") or {}).get("topic") or "")
        student_topic = str((cfg.notify.get("ntfy") or {}).get("topic") or "")
        if topic and topic in (student_topic, "" if force else resolve_secret(student_topic)):
            raise ConfigError("its ntfy topic is the student topic; it needs its own")
        settings = data.get("settings", {})
        countries = {fold(name): _str_list(places, f"fulltime countries.{name}")
                     for name, places in (data.get("countries") or {}).items()}
        filters = _fulltime_filters(data.get("filters", {}), cfg.filters, [w for places in countries.values() for w in places])
        if only_remote:
            filters = _remote_only(only_remote, filters, cfg.filters)
        rules = data.get("alert") or {}
        alert = _alert_rules(rules, filters, cfg.filters, countries)
        terms = _str_list(settings.get("search_terms"), "fulltime settings.search_terms")
        by_type = settings.get("search_terms_by_type") or {}
        every = float(settings.get("check_every_minutes") or 60)
        overrides: dict[str, dict[str, Any]] = data.get("override") or {}
        skip = set(_str_list(settings.get("student_only"), "fulltime settings.student_only"))
        unknown = (set(overrides) | skip) - {c.name for c in cfg.companies}
        if unknown:
            log.warning("fulltime.toml names companies that config.toml doesn't have: %s", ", ".join(sorted(unknown)))

        searches = []
        for c in cfg.companies:
            c.fulltime = None
            if c.name in skip:
                continue
            own = dict(overrides.get(c.name) or {})
            junior = bool(own.pop("junior_only", False))
            judged = replace(filters, own_name=c.name, student=c.filters if filters.student else None)
            if only_remote or (not own and not is_searched(c.type, c.options)):   # remote: also what a search for student words finds
                c.fulltime, c.fulltime_junior_only = judged, junior
                continue
            options = {**c.options, "search": by_type.get(c.type) or terms, **own}
            options["check_every_minutes"] = own.get("check_every_minutes") or max(
                every, float(c.options.get("check_every_minutes") or 0), cfg.check_every.get(c.type, 0))
            searches.append(Company(c.name + FULLTIME_SUFFIX, c.type, options, c.filters, c.enabled,
                                    fulltime=judged, student=False, fulltime_junior_only=junior))
        cfg.fulltime = FullTime(channels, searches, filters, alert, max(0, int(rules.get("max_per_day") or 0)),
                                page_only=bool(only_remote))
    except (ConfigError, ValueError, TypeError, AttributeError) as e:   # a broken file, or a value of the wrong kind
        # Never let the full-time search stop the student one.
        for c in cfg.companies:
            c.fulltime = None
        cfg.fulltime_problem = f"The full-time search is off: {e}"
        log.error("%s", cfg.fulltime_problem)


# Employers' own addresses on SAP's servers (jobs2web.com): one lane for all, or a round where every site
# is due knocks on the same few servers dozens of times at once (2026-12-24: 46 sites got no connection).
SUCCESSFACTORS_GAP = 4.0
BITE_GAP = 2.0
RECRUITEE_GAP = 2.0


def share_successfactors_lane(companies: list[Company]) -> None:
    for c in companies:
        url = str(c.options.get("url") or "")
        host = urlsplit(url).netloc
        if host and (c.type == "successfactors" or "/services/rss/" in url or host == "jobs.esa.int"):
            http.share_lane(host, "successfactors", SUCCESSFACTORS_GAP)
        elif host and c.type == "bite":   # employers' own addresses, all on BITE's servers
            http.share_lane(host, "bite", BITE_GAP)
        elif host and c.type == "recruitee":   # shown at the employer's address, served by Recruitee
            http.share_lane(host, "recruitee", RECRUITEE_GAP)


def load(path: Path) -> Config:
    if not path.exists():
        raise ConfigError(f"No config file at {path}. Run `jobwatcher init` to create one.")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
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

    cfg = Config(
        path=path,
        interval_minutes=max(1.0, float(settings.get("interval_minutes", 10))),
        database=db,
        notify_existing_on_first_run=bool(settings.get("notify_existing_on_first_run", False)),
        request_gap_seconds=max(0.5, float(settings.get("request_gap_seconds", 2))),
        max_parallel=min(32, max(1, int(settings.get("max_parallel", 24)))),
        skip_off_hours=bool(settings.get("skip_off_hours", False)),
        degree_alerts_since=str(settings.get("degree_alerts_since") or ""),
        retire=bool(settings.get("retire", True)),
        check_every={str(k): float(v) for k, v in (settings.get("check_every_minutes") or {}).items()},
        priority_companies=frozenset(_str_list(settings.get("priority_companies"), "settings.priority_companies")),
        search_terms=search_terms,
        filters=global_filters,
        notify=data.get("notify", {}),
        companies=companies,
        market_log=market,
        watcher=str(settings.get("watcher") or "student"),
    )
    add_fulltime(cfg, path.parent / FULLTIME_CONFIG)
    share_successfactors_lane(cfg.companies)
    return cfg
