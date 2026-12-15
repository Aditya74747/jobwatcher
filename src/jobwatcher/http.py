"""Small HTTP helpers on top of the standard library."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

try:
    # Check certificates the way Windows and browsers do. Plain Python rejects some
    # big company sites (Mercedes-Benz, Volkswagen, Allianz) whose servers omit part of their chain.
    import truststore

    truststore.inject_into_ssl()
except ImportError:  # pragma: no cover
    pass

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 jobwatcher/0.1"
)
TIMEOUT = 30


class FetchError(Exception):
    """A page or API could not be fetched."""


def request(
    url: str,
    *,
    payload: Any = None,
    headers: dict[str, str] | None = None,
    timeout: float = TIMEOUT,
) -> bytes:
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
        _wait_turn(urllib.parse.urlparse(url).netloc)
        req = urllib.request.Request(url, data=body, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            # Busy or rate-limited: wait as the site asks (within reason) and try again.
            if e.code in (429, 502, 503, 504) and attempt < len(RETRY_DELAYS):
                time.sleep(_retry_after(e) or RETRY_DELAYS[attempt])
                continue
            hint = " (the site is limiting requests; a longer interval may help)" if e.code == 429 else ""
            raise FetchError(f"HTTP {e.code} from {url}{hint}") from e
        except urllib.error.URLError as e:
            raise FetchError(f"Could not reach {url}: {e.reason}") from e
        except TimeoutError as e:
            raise FetchError(f"Timed out fetching {url}") from e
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


def _wait_turn(host: str) -> None:
    with _registry_lock:
        lock = _host_locks.setdefault(host, threading.Lock())
    with lock:  # held while waiting, so requests to one host go strictly one after another
        wait = _last_request.get(host, 0.0) + MIN_GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request[host] = time.monotonic()


def _retry_after(e: urllib.error.HTTPError) -> float | None:
    value = e.headers.get("Retry-After") if e.headers else None
    try:
        return min(60.0, max(1.0, float(value))) if value else None
    except ValueError:
        return None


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
