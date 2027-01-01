"""Small HTTP helpers on top of the standard library."""

from __future__ import annotations

import http.client
import json
import math
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from typing import Any

try:
    # Check certificates the way Windows and browsers do. Plain Python rejects some
    # big company sites (Mercedes-Benz, Volkswagen, Allianz) whose servers omit part of their chain.
    import truststore

    truststore.inject_into_ssl()
except ImportError:  # pragma: no cover
    pass

USER_AGENT = "jobwatcher/0.1"
_MANUAL = re.compile(r"(?:^|\.)(?:indeed|linkedin|stepstone|xing|glassdoor|remotive)\.(?:[a-z]{2,}|(?:com|co)\.[a-z]{2})$")
TIMEOUT = 30
MAX_RESPONSE_BYTES = 25_000_000   # d.vinci files reach 7 MB; anything past this is not one company's jobs

# Workday's career sites (behind Cloudflare) refuse a client offering Python's short TLS cipher list
# (17 ciphers) from about its second request, but answer one offering OpenSSL's standard list (60).
# Owner's decision, 2026-12-17: use OpenSSL's standard list for Workday only. The client stays a
# plain script with its own name and user agent: no browser imitation, no other addresses.
WIDE_CIPHER_HOSTS = (".myworkdayjobs.com",)
_wide_ctx: ssl.SSLContext | None = None


def _context_for(host: str) -> ssl.SSLContext | None:
    global _wide_ctx
    if not host.endswith(WIDE_CIPHER_HOSTS):
        return None
    if _wide_ctx is None:
        ctx = ssl.create_default_context()   # certificates checked as usual (truststore)
        ctx.set_ciphers("DEFAULT")
        _wide_ctx = ctx
    return _wide_ctx


# Refusals that arrive as a normal answer (HTTP 200): a bot check, a "sorry" page, "too many requests" as
# JSON. Read as a page they would look like a board without jobs. Whole titles, sentences and names that
# only such a page has: job ads and healthy pages also mention captchas, Cloudflare or DataDome.
_REFUSAL_TITLE = re.compile(
    rb"<title[^>]*>\s*(just a moment\b|attention required! \| cloudflare|access denied\s*<|pardon our interruption|access to this page has been denied|"
    rb"ddos-guard\s*<|robot check\s*<|are you a (?:robot|human)|verify(?:ing)? (?:that )?you are (?:a )?human|bot verification\s*<|"
    rb"request rejected\s*<|you have been blocked|zugriff verweigert\s*<|too many requests|429 too many)", re.IGNORECASE)
_REFUSAL_TEXT = re.compile(
    rb"enable javascript and cookies to continue|checking your browser before accessing|incapsula incident id|_cf_chl_opt|"
    rb"geo\.captcha-delivery\.com/(?:captcha|interstitial)|id=.px-captcha|window\.gokuprops|sucuri_cloudproxy_js|validate\.perfdrive\.com|"
    rb"the requested url was rejected\. please consult with your administrator|detected unusual traffic from your", re.IGNORECASE)
_REFUSAL_JSON = re.compile(rb'\\?"(?:code|error|status|errorCode)\\?"\s*:\s*\\?"(TOO_MANY_REQUESTS|RATE_LIMITED|RATE_LIMIT_EXCEEDED)\\?"', re.IGNORECASE)
_REFUSAL_ADDRESS = re.compile(r"(?:^|[/.])(?:sorry|captcha|access-?denied|blocked|bot-?check|challenge)(?:[/.]|$)", re.IGNORECASE)
_CHECK_PAGE_BYTES = 60_000   # a check page is small; a long page is a real one that only loads such a script


def refusal_in(data: bytes, url: str = "", final: str = "", headers: Any = None) -> str:
    """What refuses us in an answer with status 200, in words; "" for an ordinary answer."""
    if headers and (headers.get("cf-mitigated") == "challenge" or headers.get("x-amzn-waf-action")):
        return "a bot check"
    parts = urllib.parse.urlparse(final)
    if final and _REFUSAL_ADDRESS.search(parts.netloc + parts.path) and not _REFUSAL_ADDRESS.search(url):
        return f"a refusal page ({parts.netloc}{parts.path})"
    if found := _REFUSAL_JSON.search(data):
        return f"{found[1].decode()}"
    start = data[:5000].lower()
    if b"<html" in start or b"<!doctype html" in start or b"<script" in start:
        if found := _REFUSAL_TITLE.search(data[:20_000]):
            return f'a refusal page ("{found[1].decode("utf-8", "replace").strip(" <")}")'
        if len(data) <= _CHECK_PAGE_BYTES and _REFUSAL_TEXT.search(data):
            return "a bot check"
    return ""


_round_deadline: list[float | None] = [None]   # time.monotonic() after which no request is sent


_exempt = threading.local()   # threads whose requests ignore the round deadline


def exempt_this_thread(on: bool = True) -> None:
    """Requests from this thread ignore the round deadline (a few job-page lookups after a check:
    stopping them would save a new job without its location or description and lose it)."""
    _exempt.on = on


def set_round_deadline(when: float | None) -> None:
    """After `when` (time.monotonic()), requests raise RoundOver instead of being sent; None: no limit."""
    _round_deadline[0] = when


class FetchError(Exception):
    """A page or API could not be fetched. `status`: the HTTP error it answered with, 0 without an answer."""

    def __init__(self, message: str = "", status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class NotReached(FetchError):
    """No connection: the site cannot have received anything."""


class RoundOver(FetchError):
    """The round's time is up: this check stops and the company goes first next round."""


class SitePaused(FetchError):
    """No connection was made. A prior refusal already started a pause."""


_answered = threading.local()   # the last answer in this thread: (address asked for, address it came from)


def final_url(url: str) -> str:
    """Where the last request for `url` in this thread ended after redirects; `url` itself if unknown."""
    asked, final = getattr(_answered, "urls", ("", ""))
    return final if asked == url else url


_only_note = threading.local()   # set by requests_of(): addresses are noted, nothing is sent


def requests_of(read: Callable[[], Any]) -> list[str]:
    """The addresses `read` asks for first, without contacting any site: every request fails at once."""
    _only_note.urls = urls = []
    try:
        read()
    except Exception:  # noqa: BLE001 - every reader fails here
        pass
    finally:
        _only_note.urls = None
    return urls


def _host(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
                or re.search(r"[%\\\s]", parts.netloc) or parts.port == 0):
            raise FetchError("Expected an HTTP(S) link without credentials or encoded host")
        return parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    except ValueError as exc:
        raise FetchError("Invalid host in HTTP link") from exc


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Return redirects to the caller as HTTPError. No second connection inside urllib."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(req: urllib.request.Request, timeout: float):
    context = _context_for(_host(req.full_url))
    handlers = [urllib.request.HTTPSHandler(context=context)] if context else []
    return urllib.request.build_opener(_NoRedirect, *handlers).open(req, timeout=timeout)


_guard = threading.local()


@contextmanager
def request_guard(check: Callable[[str], None]):
    """Optional per-thread policy for a bounded scan. Includes redirects and retries."""
    previous = getattr(_guard, "check", None)
    _guard.check = check
    try:
        yield
    finally:
        _guard.check = previous


def request(
    url: str,
    *,
    payload: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float = TIMEOUT,
    max_bytes: int | None = None,
    once: bool = False,
) -> bytes:
    """`once`: never sent a second time by itself, for a message that must not arrive twice."""
    if getattr(_only_note, "urls", None) is not None:
        _only_note.urls.append(url)
        raise FetchError(f"not sent: {url}")
    original = url
    visited = set()
    while True:
        host = _host(url)
        if _MANUAL.search(host):
            raise FetchError(f"Manual job link on {host}: no automated visits")
        if url in visited or len(visited) >= 6:
            raise FetchError(f"Repeated or excessive redirects from {original}")
        visited.add(url)
        # Hold the lane until we know if the site refused. Release before following redirects.
        with _registry_lock:
            lock = _host_locks.setdefault(_lane(host)[0], threading.Lock())
        with lock:
            answer = _one_hop(url, host, payload, headers, timeout, max_bytes, once)
        if isinstance(answer, tuple):
            data, final = answer
            _answered.urls = (original, final)
            return data
        # http.client decodes Location as Latin-1. Preserve raw UTF-8 bytes in paths
        # like München without double-encoding existing percent escapes.
        if not answer.isascii():
            answer = urllib.parse.quote_from_bytes(answer.encode("latin-1"), safe="/:?#[]@!$&'()*+,;=%")
        target = urllib.parse.urljoin(url, answer.replace(" ", "%20"))
        if urllib.parse.urlsplit(url).netloc.lower() != urllib.parse.urlsplit(target).netloc.lower():
            if host in {"raw.githubusercontent.com", "storage.stapply.ai"}:
                raise FetchError("Refusing to follow a dataset link to a different host")
            headers = None   # never pass a token or site-specific headers to another host
        if url.lower().startswith("https:") and not target.lower().startswith("https:"):
            raise FetchError(f"Refusing an insecure redirect from {host}")
        url, payload = target, None


def _one_hop(url: str, host: str, payload: Any, headers: dict[str, str] | None,
             timeout: float, max_bytes: int | None, once: bool = False) -> tuple[bytes, str] | str:
    """Return (response bytes, final URL) or a redirect location while holding the site's lock."""
    max_bytes = MAX_RESPONSE_BYTES if max_bytes is None else max_bytes
    hdrs = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if headers:
        hdrs.update(headers)
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    for attempt in range(len(RETRY_DELAYS) + 1):
        lane = _lane(host)[0]
        with _stats_lock:
            paused = max(_paused_until.get(lane, 0.0), _paused_until.get(host, 0.0)) > time.monotonic()
        if paused:
            raise SitePaused(f"{lane} asked for a pause earlier; not contacting it ({url})")
        _wait_turn(host)
        if (_round_deadline[0] is not None and time.monotonic() > _round_deadline[0]
                and not getattr(_exempt, "on", False)):
            raise RoundOver(f"round time is up; {url} is left for the next round")
        if check := getattr(_guard, "check", None):
            check(url)
        _count(host)
        req = urllib.request.Request(url, data=body, headers=hdrs)
        try:
            with _open(req, timeout=timeout) as resp:
                data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                # One board answered with 90 MB and broke off halfway (Emplyfy, 2026-12-18): a job list
                # that size isn't a company's student jobs, and reading it stalls the round.
                raise FetchError(f"Response from {url} is larger than {max_bytes // 1_000_000} MB: not read")
            left = getattr(resp, "length", None)
            if left:   # read(n) says nothing when the site breaks off; half a list would look like fewer jobs
                raise http.client.IncompleteRead(data[:0], left)
            _timeouts.pop(lane, None)
            final = resp.geturl() if hasattr(resp, "geturl") else url
            if why := refusal_in(data, url, final, getattr(resp, "headers", None)):
                # Like HTTP 429: no second try, and no way around it. At an employer's own address in a
                # platform's lane (SuccessFactors) the check is the employer's, so only that address rests.
                _count(host, refused=200)
                _pause_lane(host, 3600, host_only=host in _own_addresses)
                raise FetchError(f"Refused with {why} instead of {url}: not contacting {host if host in _own_addresses else lane} again in this run")
            return data, final
        except urllib.error.HTTPError as e:
            _timeouts.pop(lane, None)
            wait = _retry_after(e)
            with e:
                # A challenge may be served as a temporary error. Check before considering a retry.
                try:
                    page = e.read(_CHECK_PAGE_BYTES) if e.code in (502, 503, 504) else b""
                except (OSError, http.client.HTTPException) as exc:
                    _pause_lane(host, max(wait or 0, 3600))
                    raise FetchError(f"Unreadable HTTP {e.code} from {host}: not retrying") from exc
            if e.code not in (403, 429) and refusal_in(page, headers=e.headers):
                _count(host, refused=e.code)
                _pause_lane(host, max(wait or 0, 3600), host_only=host in _own_addresses)
                raise FetchError(f"Refused with a bot check from {host}: not retrying") from e
            if e.code in (301, 302, 303, 307, 308) and e.headers and e.headers.get("Location"):
                target = e.headers["Location"]
                if refusal_in(b"", url, urllib.parse.urljoin(url, target), e.headers):
                    _count(host, refused=200)
                    _pause_lane(host, max(wait or 0, 3600), host_only=host in _own_addresses)
                    raise FetchError(f"Refused with a bot-check redirect from {host}: not following it") from e
                if wait:
                    _pause_lane(host, wait)
                    raise FetchError(f"Redirect from {host} requests a pause: not following it") from e
                if payload is not None and e.code in (307, 308):
                    raise FetchError(f"Refusing to resend a POST on redirect from {host}") from e
                return target
            if e.code in (403, 429):
                _count(host, refused=e.code)
                own = e.code == 403 and host in _own_addresses
                _pause_lane(host, max(wait or 0, 3600), host_only=own)
                asked = f" (the site asks for a pause of {wait / 3600:.1f} h)" if wait and wait > MAX_RETRY_WAIT else ""
                raise FetchError(f"HTTP {e.code} from {url}{asked}: not contacting {host if own else lane} again in this run", e.code) from e
            if wait and wait > MAX_RETRY_WAIT:
                _pause_lane(host, wait)
                raise FetchError(f"HTTP {e.code} from {url} (the site asks to wait {wait / 60:.0f} min)", e.code) from e
            # Busy (temporary server trouble): wait a little and try again.
            if e.code in (502, 503, 504) and attempt < len(RETRY_DELAYS) and not once:
                time.sleep(wait or RETRY_DELAYS[attempt])
                continue
            raise FetchError(f"HTTP {e.code} from {url}", e.code) from e
        except urllib.error.URLError as e:
            if isinstance(e.reason, TimeoutError):
                _note_timeout(host)
            raise NotReached(f"Could not reach {url}: {e.reason}") from e
        except TimeoutError as e:
            raise FetchError(f"Timed out fetching {url}") from e
        except (ConnectionError, http.client.HTTPException, ssl.SSLError, OSError) as e:
            # The site dropped the connection mid-way (reset, closed early, broken TLS). Try once more.
            if attempt == 0 and not once:
                time.sleep(RETRY_DELAYS[0])
                continue
            raise FetchError(f"Connection to {url} failed: {e.__class__.__name__}: {e}") from e
    raise AssertionError("unreachable")


RETRY_DELAYS = (5.0, 20.0)

# Politeness: at most one request every MIN_GAP seconds to any one site,
# however many companies share it (e.g. all Greenhouse boards share one API host).
MIN_GAP = 2.0
_host_locks: dict[str, threading.Lock] = {}
_last_request: dict[str, float] = {}
_registry_lock = threading.Lock()


def set_min_gap(seconds: float) -> None:
    global MIN_GAP
    MIN_GAP = max(0.0, seconds)


# Platforms where many companies' sites run on the same servers and share one rate limit:
# their requests queue in one lane, and Workday (which answers 429 quickly) gets a longer gap.
SHARED_LANES = {
    "storage.stapply.ai": ("storage.stapply.ai", 3.0),
    ".oraclecloud.com": ("oracle", None),
    ".myworkdayjobs.com": ("workday", 15.0),   # Cloudflare refused 12 a minute (2026-12-17)
    ".jobs.personio.de": ("personio", None),
    ".jobs.personio.com": ("personio", None),
    ".breezy.hr": ("breezy", None),
    ".recruitee.com": ("recruitee", None),
    ".softgarden.io": ("softgarden", None),
    ".career.softgarden.de": ("softgarden", None),
    ".dvinci-hr.com": ("dvinci", None),
    ".dvinci-easy.com": ("dvinci", None),
    ".onlyfy.jobs": ("onlyfy", None),
    ".teamtailor.com": ("teamtailor", None),
    ".app.beesite.de": ("beesite", None),
    # Sites whose robots.txt asks for a longer gap (crawl-delay).
    ".careers.hibob.com": ("hibob", None),
    ".csod.com": ("cornerstone", 10.0),
    ".concludis.de": ("concludis", None),
    ".umantis.com": ("umantis", None),
    "new.diehl.com": ("new.diehl.com", 10.0),
    "careers.segulatechnologies.com": ("careers.segulatechnologies.com", 10.0),
    "jobs.bsh-group.de": ("jobs.bsh-group.de", 10.0),
    "jobs.booking.com": ("jobs.booking.com", 5.0),
    "europa.eu": ("eures", 10.0),
    "www.helmholtz.de": ("www.helmholtz.de", 30.0),
    # Stellenticket: one server behind about 20 university job portals; parallel requests to
    # several of them earned HTTP 429 on 2026-12-15. One lane, 5 s apart.
    "stellenticket.de": ("stellenticket", 5.0),
    "dresden-concept-jobs.de": ("stellenticket", 5.0),
    "jobs.berlin-university-alliance.de": ("stellenticket", 5.0),
    "jobs.tu-berlin.de": ("stellenticket", 5.0),
    "stellenticket.bht-berlin.de": ("stellenticket", 5.0),
    "stellenticket.eah-jena.de": ("stellenticket", 5.0),
    "stellenticket.europa-uni.de": ("stellenticket", 5.0),
    "stellenticket.fu-berlin.de": ("stellenticket", 5.0),
    "stellenticket.hawk.de": ("stellenticket", 5.0),
    "stellenticket.htw-berlin.de": ("stellenticket", 5.0),
    "stellenticket.htwk-leipzig.de": ("stellenticket", 5.0),
    "stellenticket.hwr-berlin.de": ("stellenticket", 5.0),
    "stellenticket.ostfalia.de": ("stellenticket", 5.0),
    "stellenticket.th-brandenburg.de": ("stellenticket", 5.0),
    "stellenticket.tu-berlin.de": ("stellenticket", 5.0),
    "stellenticket.tu-braunschweig.de": ("stellenticket", 5.0),
    "stellenticket.udk-berlin.de": ("stellenticket", 5.0),
    "stellenticket.uni-hannover.de": ("stellenticket", 5.0),
    "gopraktikum.hwr-berlin.de": ("stellenticket", 5.0),
}


_own_addresses: set[str] = set()   # hosts put into a shared lane by share_lane


def share_lane(host: str, lane: str, gap: float) -> None:
    """Put a host in a shared lane that only the config can know (an employer's own address on a
    platform's servers)."""
    SHARED_LANES[host] = (lane, gap)
    _own_addresses.add(host)


def lane_of(host: str) -> tuple[str, float]:
    """The queue a host's requests share, and the gap between them."""
    return _lane(host)


def _lane(host: str) -> tuple[str, float]:
    """The queue a host's requests wait in, and the gap between them."""
    for suffix, (lane, gap) in SHARED_LANES.items():
        if host.endswith(suffix):
            return lane, max(MIN_GAP, gap or 0.0)
    return host, MIN_GAP


# No connection at all, several times in a row, is a refusal without a word: SAP's servers dropped
# GitHub's requests to 46 SuccessFactors sites in one round (2026-12-24).
TIMEOUTS_MEAN_REFUSED = 3
_timeouts: dict[str, int] = {}


def _note_timeout(host: str) -> None:
    lane = _lane(host)[0]
    with _stats_lock:
        _timeouts[lane] = _timeouts.get(lane, 0) + 1
        refused = _timeouts[lane] >= TIMEOUTS_MEAN_REFUSED
    if refused:
        _pause_lane(host, 3600)


_stats_lock = threading.Lock()
_requests: dict[str, int] = {}
_refusals: dict[str, dict[int, int]] = {}


def stats() -> tuple[dict[str, int], dict[str, dict[int, int]]]:
    """Requests sent per lane (site) so far, and refusals (HTTP 403/429; 200: a refusal page) per lane."""
    with _stats_lock:
        return dict(_requests), {k: dict(v) for k, v in _refusals.items()}


def reset_stats() -> None:
    with _stats_lock:
        _requests.clear()
        _refusals.clear()
        _paused_until.clear()
        _timeouts.clear()


def _count(host: str, refused: int | None = None) -> None:
    lane = _lane(host)[0]
    with _stats_lock:
        if refused is None:
            _requests[lane] = _requests.get(lane, 0) + 1
        else:
            per = _refusals.setdefault(lane, {})
            per[refused] = per.get(refused, 0) + 1


def _wait_turn(host: str) -> None:
    """The caller holds the lane until the response and any refusal have been handled."""
    lane, gap = _lane(host)
    wait = _last_request.get(lane, 0.0) + gap - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    with _stats_lock:
        if max(_paused_until.get(lane, 0.0), _paused_until.get(host, 0.0)) > time.monotonic():
            raise SitePaused(f"{lane} asked for a pause earlier; not contacting {host}")
    _last_request[lane] = time.monotonic()


MAX_RETRY_WAIT = 60.0   # longer requested pauses are honoured by not asking again in this run
_paused_until: dict[str, float] = {}


def _retry_after(e: urllib.error.HTTPError) -> float | None:
    value = e.headers.get("Retry-After") if e.headers else None
    if not value:
        return None
    try:
        wait = float(value)
    except ValueError:
        try:
            wait = parsedate_to_datetime(value).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError, OSError):
            return None
    return max(1.0, wait) if math.isfinite(wait) else None


def _pause_lane(host: str, seconds: float, host_only: bool = False) -> None:
    with _stats_lock:
        key = host if host_only else _lane(host)[0]
        _paused_until[key] = max(_paused_until.get(key, 0), time.monotonic() + seconds)


def is_paused(url: str) -> bool:
    """True while an earlier refusal prevents a request to this site."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    with _stats_lock:
        return max(_paused_until.get(_lane(host)[0], 0.0), _paused_until.get(host, 0.0)) > time.monotonic()


def paused_sites() -> list[str]:
    now = time.monotonic()
    with _stats_lock:
        return sorted(lane for lane, until in _paused_until.items() if until > now)


def pause_deadlines() -> dict[str, float]:
    """Only site names and UTC deadlines cross process boundaries. Never include a URL or token."""
    with _stats_lock:
        now, wall = time.monotonic(), time.time()
        return {key: wall + (until - now) for key, until in _paused_until.items() if until > now}


def restore_pauses(deadlines: dict[str, float]) -> None:
    with _stats_lock:
        now, wall = time.monotonic(), time.time()
        for key, until in deadlines.items():
            if until > wall:
                _paused_until[key] = max(_paused_until.get(key, 0), now + (until - wall))


def get_json(url: str, **kw: Any) -> Any:
    return _decode_json(request(url, **kw), url)


def post_json(url: str, payload: Any, **kw: Any) -> Any:
    return _decode_json(request(url, payload=payload, **kw), url)


def get_text(url: str, **kw: Any) -> str:
    return request(url, **kw).decode("utf-8", errors="replace")


def _decode_json(raw: bytes, url: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise FetchError(f"{url} did not return JSON") from e
