"""Command line: jobwatcher init | add | detect | check | watch | list | status | test-notify."""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import re
import sys
import time
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime
from importlib import resources
from pathlib import Path

from . import notify
from . import http
from .config import SEARCHABLE, SOURCE_TYPES, Company, ConfigError, Filters, config_path, load
from .detect import Detected, detect, suggest_name
from .http import FetchError
from .models import Job
from .sources import fetch_jobs
from .store import Store
from .report import run_summary, verify_company
from .watcher import Backoff, check_once, watch

log = logging.getLogger("jobwatcher")


def _setup_output(verbose: bool, log_file: str | None) -> None:
    # Job titles can contain any character; never let the Windows console crash on one.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    handlers: list[logging.Handler] = []
    if sys.stdout is not None:  # None when started hidden with pythonw.exe
        handlers.append(logging.StreamHandler(sys.stdout))
    if log_file:
        # Keep at most ~4 files of 2 MB, so the log never fills the disk.
        handlers.append(logging.handlers.RotatingFileHandler(
            log_file, maxBytes=2_000_000, backupCount=3, encoding="utf-8"))
    if not handlers:
        handlers.append(logging.NullHandler())
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )


# --- init ------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    path = config_path(args.config)
    if path.exists() and not args.force:
        print(f"{path} already exists. Use --force to overwrite it.")
        return 1
    text = resources.files("jobwatcher").joinpath("example_config.toml").read_text(encoding="utf-8")
    path.write_text(text, encoding="utf-8")
    print(f"Created {path.resolve()}")
    print("Next: add companies with  uv run jobwatcher add <careers page URL>")
    return 0


# --- detect / add ------------------------------------------------------------

def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _company_block(name: str, kind: str, options: dict[str, str]) -> str:
    lines = ["", "[[company]]", f"name = {_toml_str(name)}", f"type = {_toml_str(kind)}"]
    lines += [f"{k} = {_toml_str(v)}" for k, v in options.items()]
    return "\n".join(lines) + "\n"


def _preview(company: Company) -> list[Job]:
    jobs = fetch_jobs(company)
    print(f"  Found {len(jobs)} open job(s).")
    if not jobs:
        print("  Note: zero jobs can mean the board name is wrong. Open the careers page and "
              "check that it really has no openings.")
    for job in jobs[:5]:
        print(f"    - {job.title}" + (f" ({job.location})" if job.location else ""))
    if len(jobs) > 5:
        print(f"    ... and {len(jobs) - 5} more")
    return jobs


_SETTING_FOR_TYPE = {"careerkit": "careers_url", "level_index": "careers_url", "ats_index": "platform",
                     "public_jobs": "url", "nrw": "url", "greenhouse": "board", "lever": "site", "ashby": "board", "smartrecruiters": "company",
                     "oracle": "url", "dynatrace": "url", "bsh": "url", "deutschebahn": "search", "successfactors": "url", "bite": "url", "hibob": "url", "cornerstone": "url", "concludis": "url", "umantis": "url", "markdown": "url", "tech_index": "careers_url", "germany_index": "careers_url", "xmljobs": "url", "hn_hiring": "max_pages", "pagewatch": "url", "remoteboard": "site",
                     "workable": "account", "workday": "url", "personio": "account", "recruitee": "account", "breezy": "url",
                     "eightfold": "url", "phenom": "url", "rss": "url", "embedded": "url", "arbeitsagentur": "search", "arbeitnow": "max_pages", "join": "company",
                     "softgarden": "url", "dvinci": "url", "onlyfy": "url", "beesite": "url", "html": "url", "jibe": "url", "eures": "search", "deel": "url"}


def _resolve(url: str, forced_type: str | None = None) -> tuple[str, dict[str, str], Detected | None]:
    """Return (type, options, detection) for a careers URL."""
    if forced_type:
        return forced_type, {_SETTING_FOR_TYPE[forced_type]: url}, None
    print(f"Looking at {url} ...")
    try:
        found = detect(url)
    except FetchError as e:
        print(f"  Could not open the page ({e}); trying it as a plain page anyway.")
        found = None
    if found:
        print(f"  Hiring platform: {found.type} ({found.key} = {found.value})")
        return found.type, found.options(), found
    print("  No known hiring platform found; will read job links from the page itself.")
    return "html", {"url": url}, None


def board_key(kind: str, options: dict) -> tuple[str, str]:
    """Identifies a job board regardless of the company name it is listed under."""
    value = options.get(_SETTING_FOR_TYPE.get(kind, "url")) or options.get("url") or ""
    if isinstance(value, list):
        value = ",".join(value)
    return kind, str(value).strip().rstrip("/").lower()


def _names_in(path: Path) -> set[str]:
    return {n.lower() for n in (tomllib_name(line) for line in path.read_text(encoding="utf-8").splitlines()) if n}


def _append_company(path: Path, name: str, kind: str, options: dict) -> bool:
    """Append a [[company]] block unless that name is already in the file.

    Holds a lock while it re-reads and writes, so two runs of add/add-many at the same
    time cannot both add the same company (a duplicate name makes the config invalid).
    """
    lock_path = path.with_suffix(".write.lock")
    for _ in range(100):
        lock = _single_instance(lock_path)
        if lock is not None:
            break
        time.sleep(0.1)
    else:
        raise ConfigError(f"{lock_path} stayed locked; is another add-many stuck?")
    try:
        if name.lower() in _names_in(path):
            return False
        with path.open("a", encoding="utf-8") as f:
            f.write(_company_block(name, kind, options))
        return True
    finally:
        lock.close()


def cmd_add_many(args: argparse.Namespace) -> int:
    """Add many companies from a text file, checking each one first.

    One company per line:   Name | careers URL or board name [| type] [| key=value ...]
    (the | must have a space on each side)
    Lines starting with # are ignored. Companies already in the config are skipped.
    """
    path = config_path(args.config)
    cfg = load(path)
    http.set_min_gap(cfg.request_gap_seconds)
    existing = {c.name.lower() for c in cfg.companies}
    boards = {board_key(c.type, c.options) for c in cfg.companies}   # same board under another name
    germany = Filters(locations=cfg.filters.locations, outside=cfg.filters.outside)

    added, failed = 0, []
    lines = Path(args.file).read_text(encoding="utf-8-sig").splitlines()
    for raw in lines:
        line = raw.split("#", 1)[0].strip() if raw.lstrip().startswith("#") else raw.strip()
        if not line:
            continue
        # Columns are separated by " | " (with spaces), so a regex like (a|b) can contain a bare |.
        parts = [p.strip() for p in re.split(r"\s+\|\s+", line)]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            failed.append((line, "expected: Name | URL [| type] [| key=value]"))
            continue
        name, target = parts[0], parts[1]
        if name.lower() in existing:
            continue
        forced = parts[2] if len(parts) > 2 and parts[2] in SOURCE_TYPES else None
        extras: dict = dict(p.split("=", 1) for p in parts[2:] if "=" in p)
        for key, value in extras.items():
            if ";" in value:   # "search=Werkstudent;Praktikum" -> a list
                extras[key] = [v.strip() for v in value.split(";") if v.strip()]
            elif value in ("true", "false"):   # as text, `page_details = "true"` would switch nothing on
                extras[key] = value == "true"
            elif key == "check_every_minutes" and value.isdigit():
                extras[key] = int(value)
        try:
            if forced:
                kind, options = forced, {_SETTING_FOR_TYPE[forced]: target}
            else:
                found = detect(target)
                if not found:
                    # Unreviewed homepage links are mostly menus; only add pages that were checked by hand.
                    raise FetchError("no hiring platform found on the page (add it with type html "
                                     "and a link_pattern if its job links are on the page)")
                kind, options = found.type, found.options()
            options.update(extras)
            if board_key(kind, options) in boards:
                print(f"  SKIP  {name}: this {kind} board is already watched under another name")
                continue
            preview_opts = dict(options)
            if kind in SEARCHABLE and "search" not in preview_opts:
                preview_opts["search"] = cfg.search_terms
            company = Company(name=name, type=kind, options=preview_opts, filters=cfg.filters)
        except Exception as e:  # noqa: BLE001 - report this line and carry on with the rest
            failed.append((name, str(e)))
            print(f"  FAIL  {name}: {e}")
            continue
        v = verify_company(company, germany, open_link=not args.no_link_check,
                           require_germany=not args.any_location)
        if not v.ok:
            failed.append((name, f"{kind}: {v.problem}"))
            print(f"  FAIL  {name}: {kind}: {v.problem}")
            continue
        if not _append_company(path, name, kind, options):
            existing.add(name.lower())   # another run added it in the meantime
            continue
        existing.add(name.lower())
        boards.add(board_key(kind, options))
        added += 1
        print(f"  OK    {name}: {kind}, {v.jobs} job(s), {v.in_germany} in Europe, "
              f"{v.matching} student job(s) now")

    print(f"\nAdded {added} compan{'y' if added == 1 else 'ies'}; {len(failed)} could not be added.")
    if failed and args.report:
        Path(args.report).write_text("".join(f"{n} | {why}\n" for n, why in failed), encoding="utf-8")
        print(f"Failures written to {args.report}")
    return 0


def remove_companies(text: str, names: set[str]) -> tuple[str, set[str]]:
    """Drop the [[company]] blocks with these names (any case) from config text."""
    wanted = {n.lower() for n in names}
    out: list[str] = []
    block: list[str] = []
    removed: set[str] = set()

    def flush() -> None:
        name = next((tomllib_name(line) for line in block if tomllib_name(line)), None)
        if name is not None and name.lower() in wanted:
            removed.add(name)
            while out and not out[-1].strip():  # also drop the blank line before it
                out.pop()
            out.append("")
        else:
            out.extend(block)
        block.clear()

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("["):
            if block:
                flush()
            if stripped == "[[company]]":
                block.append(line)
                continue
        if block:
            block.append(line)
        else:
            out.append(line)
    if block:
        flush()
    return "\n".join(out).rstrip("\n") + "\n", removed


def tomllib_name(line: str) -> str | None:
    m = re.match(r'\s*name\s*=\s*"((?:[^"\\]|\\.)*)"', line)
    return json.loads(f'"{m.group(1)}"') if m else None


def cmd_remove(args: argparse.Namespace) -> int:
    path = config_path(args.config)
    # No validity check first: removing is also how to repair a file with a duplicate name.
    # The result is validated below, and the original is restored if it is not valid.
    original = path.read_text(encoding="utf-8")
    text, removed = remove_companies(original, set(args.names))
    missing = {n for n in args.names if n.lower() not in {r.lower() for r in removed}}
    path.write_text(text, encoding="utf-8")
    try:
        load(path)
    except ConfigError:
        path.write_text(original, encoding="utf-8")
        raise
    for name in sorted(removed):
        print(f"Removed {name}")
    for name in sorted(missing):
        print(f'No company named "{name}"')
    return 0 if not missing else 1


def cmd_prune(args: argparse.Namespace) -> int:
    """Take retired companies (no matching student job in 60 days) out of the config."""
    from .watcher import RETIRE_DAYS, company_groups
    path = config_path(args.config)
    cfg = load(path)
    _limit_types(cfg, args)      # judge each company only by the database of the place that checks it
    store = Store(cfg.database)
    try:
        groups = company_groups([c for c in cfg.companies if c.enabled], store, cfg.retire)
    finally:
        store.close()
    retired = [c for c in cfg.companies if groups.get(c.name) == "retired"]
    if not retired:
        print("No company is retired.")
        return 0
    for c in retired:
        print(f"{'Would remove' if args.dry_run else 'Removing'} {c.name} (no matching student job in {RETIRE_DAYS}+ days)")
    if args.dry_run:
        return 0
    original = path.read_text(encoding="utf-8")
    text, _ = remove_companies(original, {c.name for c in retired})
    path.write_text(text, encoding="utf-8")
    try:
        load(path)
    except ConfigError:
        path.write_text(original, encoding="utf-8")
        raise
    keep = path.with_name("retired-companies.toml")
    head = "" if keep.exists() else ("# Companies taken out by `jobwatcher prune`: no matching student job in their first "
                                     f"{RETIRE_DAYS} days.\n# To bring one back, copy its block into config.toml.\n")
    with keep.open("a", encoding="utf-8") as f:
        f.write(head + "".join(_company_block(c.name, c.type, c.options) for c in retired))
    print(f"Removed {len(retired)}; their lines are in {keep.name}.")
    return 0


def cmd_discover(args: argparse.Namespace) -> int:
    """Try company names on the hiring platforms; write the boards with jobs in Europe."""
    from .discover import discover
    cfg = load(config_path(args.config))
    http.set_min_gap(args.gap if args.gap is not None else cfg.request_gap_seconds)
    have = {c.name.lower() for c in cfg.companies}
    names = []
    for raw in Path(args.file).read_text(encoding="utf-8-sig").splitlines():
        name = raw.split("#", 1)[0].strip()
        if name and name.lower() not in have and name not in names:
            names.append(name)
    from .discover import PLATFORMS
    n = len(args.platforms.split(",")) if args.platforms else len(PLATFORMS)
    print(f"Trying {len(names)} companies on {n} platforms. This can take a while.", flush=True)
    found_log = Path(args.out).with_suffix(".progress.txt")
    found_log.write_text("", encoding="utf-8")

    def save(hit) -> None:  # written as found, so a long run is never lost
        with found_log.open("a", encoding="utf-8") as f:
            f.write(hit.line() + "\n")

    hits = discover(names, cfg.filters, progress=lambda m: print(m, flush=True), on_hit=save,
                    platforms=args.platforms.split(",") if args.platforms else None)
    hits.sort(key=lambda h: h.name.lower())
    Path(args.out).write_text("".join(h.line() + "\n" for h in hits), encoding="utf-8")
    sure = [h for h in hits if not h.doubt]
    print(f"\nFound {len(sure)} of {len(names)} companies with jobs in Europe; written to {args.out}.")
    if len(sure) < len(hits):
        print(f"{len(hits) - len(sure)} more board(s) name another owner or none: commented out there, look at them by hand.")
    print(f"Add them with:  jobwatcher add-many {args.out}")
    return 0


def cmd_owners(args: argparse.Namespace) -> int:
    """List watched boards whose platform names another owner than the config does. One request per board."""
    from .discover import OWNER_NAMED, owner_doubt
    cfg = load(config_path(args.config))
    http.set_min_gap(max(2.0, cfg.request_gap_seconds))
    kinds = args.platforms.split(",") if args.platforms else ["greenhouse"]
    if unknown := set(kinds) - set(OWNER_NAMED):
        raise ConfigError(f"No owner names on: {', '.join(sorted(unknown))}")
    companies = [c for c in cfg.companies if c.type in kinds]
    if args.after:
        names = [c.name.lower() for c in companies]
        if args.after.lower() not in names:
            raise ConfigError(f'No {"/".join(kinds)} company named "{args.after}"')
        companies = companies[names.index(args.after.lower()) + 1:]
    companies = companies[:args.limit] if args.limit else companies
    checked, last = 0, ""
    for c in companies:
        slug = str(c.options.get(_SETTING_FOR_TYPE[c.type]))
        doubt = owner_doubt(c.type, slug, c.name, str(c.options.get("region", "")).lower())
        if doubt:
            print(f"  {c.name} | {c.type} {slug} | {doubt}", flush=True)
        if re.search("HTTP (403|429)|asked for a pause", doubt):
            print("Refused: stopping here.")
            break
        checked, last = checked + 1, c.name
    print(f"Checked {checked} of {len(companies)} boards."
          + (f' Go on another day with --after "{last}".' if last and last != companies[-1].name else ""))
    return 0


@contextmanager
def _with_site_pauses(store: Store):
    """Keep the scheduled check and daily verification on the same refusal deadlines."""
    with closing(store):
        http.restore_pauses(store.load_pauses())
        try:
            yield store
        finally:
            store.save_pauses(http.pause_deadlines())


def cmd_companies_md(args: argparse.Namespace) -> int:
    """Write COMPANIES.md: every watched company with its careers link (and live counts with --verify)."""
    from concurrent.futures import ThreadPoolExecutor
    from .report import companies_markdown
    cfg = load(config_path(args.config))
    verified = None
    if args.verify:
        http.set_min_gap(cfg.request_gap_seconds)
        germany = Filters(locations=cfg.filters.locations, outside=cfg.filters.outside)
        enabled = [c for c in cfg.companies if c.enabled]
        if args.quick:
            # Use the jobs saved by the last check; report companies whose last check failed.
            from .report import quick_verify
            with _with_site_pauses(Store(cfg.database)) as store:
                # Only the main thread uses the store.
                problems = {name: f"last checks failed ({n}x in a row)"
                            for name, n in store.load_backoff()[0].items()}
                saved = {c.name: store.recent(3, c.name, exact=True) for c in enabled}
                deadline = time.monotonic() + args.minutes * 60 if args.minutes else None
                if deadline:   # a random order, so over several days every company gets its turn
                    import random
                    enabled = random.sample(enabled, len(enabled))
                http.set_round_deadline(deadline)
                try:
                    with ThreadPoolExecutor(max_workers=cfg.max_parallel) as pool:
                        verified = {v.name: v for v in pool.map(
                            lambda c: quick_verify(c, saved[c.name], problems, deadline), enabled)}
                finally:
                    http.set_round_deadline(None)
        else:
            with ThreadPoolExecutor(max_workers=cfg.max_parallel) as pool:
                verified = {v.name: v for v in pool.map(lambda c: verify_company(c, germany), enabled)}
    Path(args.out).write_text(companies_markdown(cfg.companies, verified, quick=args.quick), encoding="utf-8")
    print(f"Wrote {args.out} ({len(cfg.companies)} companies)")
    if verified:
        bad = [v.name for v in verified.values() if not v.ok]
        print(f"{len(verified) - len(bad)} OK" + (f"; problems: {', '.join(sorted(bad))}" if bad else ""))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    """Check every company: its jobs load, it has jobs in Europe, and a job link opens."""
    from concurrent.futures import ThreadPoolExecutor
    cfg = load(config_path(args.config))
    http.set_min_gap(cfg.request_gap_seconds)
    germany = Filters(locations=cfg.filters.locations, outside=cfg.filters.outside)
    companies = [c for c in cfg.companies if c.enabled and (not args.company or c.name.lower() == args.company.lower())]
    with ThreadPoolExecutor(max_workers=cfg.max_parallel) as pool:
        results = list(pool.map(lambda c: verify_company(c, germany, open_link=not args.no_link_check), companies))
    problems = [v for v in results if not v.ok]
    total_matching = 0
    for v in sorted(results, key=lambda v: v.name.lower()):
        total_matching += v.matching
        state = "OK  " if v.ok else "FAIL"
        detail = v.problem if not v.ok else (
            f"{v.jobs} jobs, {v.in_germany} in Europe, {v.matching} student jobs now"
            + (f"; link {v.link_note}" if v.link_note else ""))
        print(f"{state}  {v.name:<26} {detail}")
    print(f"\n{len(results) - len(problems)} of {len(results)} companies OK; "
          f"{total_matching} student jobs in Europe open right now.")
    if problems:
        print("Problems: " + ", ".join(v.name for v in problems))
    return 1 if problems else 0


def cmd_detect(args: argparse.Namespace) -> int:
    kind, options, found = _resolve(args.url)
    try:
        _preview(Company(name="preview", type=kind, options=options, filters=Filters()))
    except (FetchError, ConfigError) as e:
        print(f"  Could not read jobs: {e}")
        return 1
    print("\nConfig block:" + _company_block(suggest_name(args.url, found), kind, options))
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    path = config_path(args.config)
    cfg = load(path)

    kind, options, found = _resolve(args.url, args.type)
    name = args.name or suggest_name(args.url, found)
    if any(c.name.lower() == name.lower() for c in cfg.companies):
        print(f'A company named "{name}" is already in {path}. Pick another with --name.')
        return 1

    preview_opts = dict(options)
    if kind in SEARCHABLE and cfg.search_terms:
        preview_opts["search"] = cfg.search_terms
    company = Company(name=name, type=kind, options=preview_opts, filters=cfg.filters)
    try:
        _preview(company)
    except (FetchError, ConfigError) as e:
        print(f"  Could not read jobs: {e}")
        print("  Nothing was added. If you know the platform, pass --type and the board name.")
        return 1

    if not _append_company(path, name, kind, options):
        print(f'A company named "{name}" was added to {path} meanwhile; nothing changed.')
        return 1
    print(f'Added "{name}" to {path}.')
    return 0


# --- check / watch -------------------------------------------------------------

def _open(args: argparse.Namespace):
    cfg = load(config_path(args.config))
    return cfg, Store(cfg.database), notify.build(cfg.notify)


def _limit_types(cfg, args: argparse.Namespace) -> None:
    """--only / --skip: check just some platforms. Production skips Workday, which refuses GitHub's
    shared servers; the owner's PC checks only Workday, with its own database (--db)."""
    only = {t.strip() for t in (getattr(args, "only", None) or "").split(",") if t.strip()}
    skip = {t.strip() for t in (getattr(args, "skip", None) or "").split(",") if t.strip()}
    unknown = (only | skip) - set(SOURCE_TYPES)
    if unknown:
        raise ConfigError(f"Unknown platform(s): {', '.join(sorted(unknown))}")
    cfg.companies = [c for c in cfg.companies if (not only or c.type in only) and c.type not in skip]
    if cfg.fulltime:
        cfg.fulltime.searches = [c for c in cfg.fulltime.searches if (not only or c.type in only) and c.type not in skip]
    if getattr(args, "db", None):
        cfg.database = Path(args.db)


def cmd_check(args: argparse.Namespace) -> int:
    cfg = load(config_path(args.config))
    _limit_types(cfg, args)
    notifiers = notify.build(cfg.notify)
    fulltime = notify.build(cfg.fulltime.notify) if cfg.fulltime else []
    with _with_site_pauses(Store(cfg.database)) as store:
        result = check_once(cfg, store, notifiers, Backoff(store), force_all=args.all, fulltime_notifiers=fulltime)
        result.unsent = len(store.unsent())
        result.by_backup, result.in_doubt = sum(n.handed_over for n in notifiers), sum(n.in_doubt for n in notifiers)
    total = sum(len(v) for found in (result.alerted, result.fulltime) for v in found.values())
    log.info("Done: %d new matching job(s), %d site error(s).", total, len(result.failed))
    enabled = len([c for c in cfg.companies if c.enabled])
    summary = run_summary(result, enabled)
    targets = [args.summary] if args.summary else []
    if os.environ.get("GITHUB_STEP_SUMMARY"):  # shown on the GitHub Actions run page
        targets.append(os.environ["GITHUB_STEP_SUMMARY"])
    for target in targets:
        with open(target, "a", encoding="utf-8") as f:
            f.write(summary)
    # Most companies aren't due in a given round, so only those contacted count: all failed = an outage.
    waiting = len(result.skipped) + len(result.not_due) + len(result.deferred) + len(result.retired)
    return 1 if result.failed and len(result.failed) >= enabled - waiting else 0


def _single_instance(lock_path: Path):
    """Return an open lock file, or None if another watcher already holds it."""
    f = open(lock_path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def cmd_watch(args: argparse.Namespace) -> int:
    path = config_path(args.config)
    lock = _single_instance(path.with_suffix(".lock"))
    if lock is None:
        log.info("Another jobwatcher is already watching with %s; this one will exit.", path)
        return 0
    cfg, store, notifiers = _open(args)
    if not notifiers:
        log.warning("No alert channel is enabled in %s; new jobs will only be printed here.", cfg.path)
    try:
        with _with_site_pauses(store):
            watch(cfg, store, notifiers, args.interval or cfg.interval_minutes,
                  notify.build(cfg.fulltime.notify) if cfg.fulltime else [])
    except KeyboardInterrupt:
        log.info("Stopped.")
    return 0


# --- list / status / test-notify -----------------------------------------------------

def _matching_rows(cfg, store: Store, company: str | None, limit: int | None, matching: bool):
    filters = {c.name: c.filters for c in cfg.companies}
    rows = store.recent(10**9 if matching else (limit or 30), company)
    if matching:
        rows = [r for r in rows if r[1] in filters and filters[r[1]].matches(r[2])]
        rows = rows[:limit] if limit else rows
    return rows


def cmd_list(args: argparse.Namespace) -> int:
    cfg = load(config_path(args.config))
    store = Store(cfg.database)
    try:
        rows = _matching_rows(cfg, store, args.company, args.limit, args.matching)
    finally:
        store.close()
    if not rows:
        print("No jobs saved yet. Run `jobwatcher check` first.")
        return 0
    for seen, company, job in rows:
        loc = f" | {job.location}" if job.location else ""
        when = datetime.fromisoformat(seen).astimezone().strftime("%Y-%m-%d %H:%M")
        print(f"{when}  {company} | {job.title}{loc}\n                  {job.url}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    """Write the jobs that match your filters to a CSV file (opens in Excel)."""
    import csv
    cfg = load(config_path(args.config))
    store = Store(cfg.database)
    try:
        rows = _matching_rows(cfg, store, args.company, None, not args.all)
    finally:
        store.close()
    rows.sort(key=lambda r: (r[1].lower(), r[2].title.lower()))
    # utf-8-sig so Excel shows umlauts correctly.
    with open(args.file, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=args.delimiter)
        w.writerow(["Company", "Title", "Location", "Link", "First seen", "Posted", "Board posted", "Updated", "Indexed"])
        for seen, company, job in rows:
            when = datetime.fromisoformat(seen).astimezone().strftime("%Y-%m-%d %H:%M")
            # Excel runs a cell that starts with one of these as a formula; titles come from strangers.
            w.writerow(["'" + x if re.match(r"\s*[=+\-@]", x) else x
                        for x in (company, job.title, job.location, job.url, when, job.posted, job.board_posted, job.updated, job.indexed)])
    print(f"Wrote {len(rows)} job(s) to {args.file}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    cfg = load(config_path(args.config))
    store = Store(cfg.database)
    try:
        counts = store.counts()
    finally:
        store.close()
    print(f"Config:   {cfg.path.resolve()}")
    print(f"Database: {cfg.database.resolve()}")
    print(f"Interval: every {cfg.interval_minutes:g} minutes")
    channels = [n.name for n in notify.build(cfg.notify)]
    print(f"Alerts:   {', '.join(channels) or 'none enabled (console only)'}")
    print(f"Filters:  include={cfg.filters.include or 'any'} exclude={cfg.filters.exclude or 'none'} "
          f"locations={cfg.filters.locations or 'any'}")
    print(f"Full-time search: {f'on, {len(cfg.fulltime.searches)} extra searches' if cfg.fulltime else cfg.fulltime_problem or 'off'}")
    print(f"\nCompanies ({len(cfg.companies)}):")
    for c in cfg.companies:
        state = "" if c.enabled else "  [paused]"
        detail = ", ".join(f"{k}={v}" for k, v in c.options.items())
        print(f"  {c.name:<24} {c.type:<16} {detail}  ({counts.get(c.name, 0)} seen){state}")
    return 0


def cmd_market(args: argparse.Namespace) -> int:
    """Summarise the job-market log (market.py) as Markdown."""
    from . import market
    cfg = load(config_path(args.config))
    folder = Path(args.folder) if args.folder else cfg.market_log
    if not folder or not folder.exists():
        print("No market log yet (settings.market_log, or --folder).")
        return 0
    parts = [market.summary(market.read(folder, days), days) for days in args.days]
    text = "\n".join(parts)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Wrote {args.out}")
    else:
        print(text)
    return 0


STUDENT_PAGES = 4    # one file holds about 2,200 jobs and was full on 2026-12-25
ALERT_DAYS = 60      # phone alerts of that many days stand in open-jobs.json
DEGREE_PAGES = 3
FULLTIME_PAGES = 8   # files of about 2,200 jobs; 14,000 jobs passed the full-time filters on 2026-12-25


def cmd_open(args: argparse.Namespace) -> int:
    """Write the page of all open jobs that pass the filters, also those of a missed alert."""
    from . import market
    from .open_page import data, pages, without_glued_town
    from .watcher import titles_from_links
    cfg = load(config_path(args.config))
    glued = {c.name: where for c in cfg.companies if (where := titles_from_links(c))}
    tidy = lambda company, j: replace(j, title=without_glued_town(j.title, j.location, glued[company])) if company in glued else j   # noqa: E731
    store = Store(Path(args.db) if args.db else cfg.database)
    if cfg.market_log and cfg.market_log.exists():
        store.alerts_from_log(lambda: market.read(cfg.market_log))
    try:
        for search, filters in (("student", cfg.filters), ("fulltime", cfg.fulltime.filters if cfg.fulltime else None)):
            if not filters:
                continue
            best = cfg.fulltime.alert if search == "fulltime" and not cfg.fulltime.page_only else None
            rows = [(seen, company, replace(tidy(company, j), fulltime=search == "fulltime")) for seen, company, j in store.open_jobs(search)]
            texts = pages(rows, filters, search, best=best, over_limit=store.over_limit(),
                          most=STUDENT_PAGES if search == "student" else FULLTIME_PAGES)
            files = [("", text) for text in texts]
            if filters.open_degree:
                files += [("-ANY-DEGREE", text) for text in pages(rows, filters, search, most=DEGREE_PAGES, degree=True)]
            for i, (part, text) in enumerate(files):
                if args.out:
                    n = sum(p == part for p, _ in files[:i + 1])
                    name = Path(args.out).stem + ("" if search == "student" else "-FULLTIME") + part + (f"-{n}" if n > 1 else "")
                    out = Path(args.out).with_stem(name)
                    out.write_text(text, encoding="utf-8")
                    print(f"Wrote {out}")
                else:
                    print(text)
            if args.json:
                out = Path(args.json).with_stem(Path(args.json).stem + ("" if search == "student" else "-fulltime"))
                sent = [(at, gone, company, tidy(company, j)) for at, gone, company, j in store.alerts(search, ALERT_DAYS)]
                out.write_text(data(rows, filters, search, best=best, alerts=sent), encoding="utf-8")
                print(f"Wrote {out}")
    finally:
        store.close()
    return 0


def cmd_robots(args: argparse.Namespace) -> int:
    """Compare what jobwatcher reads with each site's robots.txt."""
    from .robots import check_sites, report
    cfg = load(config_path(args.config))
    companies = [c for c in cfg.companies if c.enabled and (not args.only or c.type in args.only)]
    text = report(check_sites(companies, limit=args.limit))
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Wrote {args.out}")
    else:
        print(text)
    return 0


def cmd_unwatched(args: argparse.Namespace) -> int:
    """List employers with matching jobs on the public job boards that aren't watched, as input for `discover`."""
    from . import market
    cfg = load(config_path(args.config))
    folder = Path(args.folder) if args.folder else cfg.market_log
    if not folder or not folder.exists():
        print("No market log yet (settings.market_log, or --folder).")
        return 0
    found, guessed = market.unwatched(market.read(folder, args.days), {
        c.name: [str(c.options[k]) for k in ("board", "site", "company", "account") if c.options.get(k)] for c in cfg.companies})
    out = [f"# Employers with matching jobs on the Agency, Arbeitnow and EURES in the last {args.days:g} days that aren't watched:",
           f"# the first {min(len(found), args.limit)} of {len(found)}. Try them with: jobwatcher discover FILE"]
    out += [f"{name.replace('#', ' ')}  # {n} job{'s' if n > 1 else ''}, e.g. {title}" for name, n, title in found[:args.limit]]
    if guessed:
        out += ["#", "# Taken as watched under another name (check when in doubt):"]
        out += [f"#   {employer} = {name}" for employer, name in sorted(guessed.items())]
    text = "\n".join(out)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"Wrote {args.out}")
    else:
        print(text)
    return 0


def cmd_why(args: argparse.Namespace) -> int:
    """Say why a job found by hand was not alerted."""
    from . import market
    from .why import explain
    cfg = load(config_path(args.config))
    if args.db:
        cfg.database = Path(args.db)
    if not cfg.database.exists():
        print(f"No database at {cfg.database}. The live one is on the state branch:\n"
              "  git fetch origin state\n  git show origin/state:jobwatcher.db.gz | gunzip > state.db\n"
              f'  uv run jobwatcher why "{args.link}" --db state.db')
        return 1
    folder = Path(args.log) if args.log else cfg.market_log
    store = Store(cfg.database)
    try:
        print("\n".join(explain(cfg, store, args.link, not args.offline,
                                market.read(folder) if folder and folder.exists() else [])))
    finally:
        store.close()
    return 0


def cmd_test_notify(args: argparse.Namespace) -> int:
    cfg = load(config_path(args.config))
    notifiers = notify.build(cfg.notify)
    if not notifiers:
        print("No alert channel is enabled in the config.")
        return 1
    sample = Job(id="test", title="Test alert from jobwatcher", url="https://example.com/jobs/test",
                 location="Anywhere")
    ok = True
    for n in notifiers + [n.backup for n in notifiers if n.backup]:
        try:
            n.send("jobwatcher", [sample])
            print(f"  {n.name}: sent")
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"  {n.name}: FAILED - {e}")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="jobwatcher",
        description="Get an alert as soon as a company posts a new job on its careers page.",
    )
    p.add_argument("-c", "--config", help="config file (default: config.toml, or $JOBWATCHER_CONFIG)")
    p.add_argument("-v", "--verbose", action="store_true", help="show more detail")
    p.add_argument("--log-file", help="also write the log to this file")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("init", help="create a starter config.toml")
    s.add_argument("--force", action="store_true", help="overwrite an existing config")
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("add", help="add a company from its careers page URL")
    s.add_argument("url", help="careers page URL (or the board name when --type is given)")
    s.add_argument("--name", help="display name for the company")
    s.add_argument("--type", choices=list(SOURCE_TYPES),
                   help="skip detection and use this platform")
    s.set_defaults(func=cmd_add)

    s = sub.add_parser("add-many", help="add many companies from a text file (Name | URL per line)")
    s.add_argument("file")
    s.add_argument("--report", help="write the companies that could not be added to this file")
    s.add_argument("--any-location", action="store_true", help="also add companies with no jobs in Europe")
    s.add_argument("--no-link-check", action="store_true", help="do not open a job link to confirm it works")
    s.set_defaults(func=cmd_add_many)

    s = sub.add_parser("remove", help="remove companies from the config by name")
    s.add_argument("names", nargs="+")
    s.set_defaults(func=cmd_remove)

    s = sub.add_parser("prune", help="remove retired companies (no matching student job in 60 days)")
    s.add_argument("--db", help="database to judge by (default: the configured one; use the state branch's)")
    s.add_argument("--only", help="judge only these platforms (e.g. workday, with the PC's Workday database)")
    s.add_argument("--skip", help="leave out these platforms (e.g. workday, which GitHub does not check)")
    s.add_argument("--dry-run", action="store_true", help="only list them")
    s.set_defaults(func=cmd_prune)

    s = sub.add_parser("detect", help="show which platform a careers page uses, without adding it")
    s.add_argument("url")
    s.set_defaults(func=cmd_detect)

    s = sub.add_parser("check", help="check every company once (good for Task Scheduler)")
    s.add_argument("--summary", help="also write a Markdown report of this round to this file")
    s.add_argument("--all", action="store_true", help="check every company now, also heavy ones not yet due")
    s.add_argument("--only", help="check only these platforms, comma-separated (e.g. workday)")
    s.add_argument("--skip", help="leave out these platforms, comma-separated (e.g. workday)")
    s.add_argument("--db", help="database to use instead of the configured one")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("discover", help="find the job boards of many companies by name (one name per line)")
    s.add_argument("file")
    s.add_argument("--out", default="discovered.txt", help="where to write the boards found (add-many format)")
    s.add_argument("--gap", type=float, help="seconds between requests to one platform (default: request_gap_seconds)")
    s.add_argument("--platforms", help="only these platforms, comma separated (e.g. join,personio)")
    s.set_defaults(func=cmd_discover)

    s = sub.add_parser("owners", help="list watched boards that name another owner (one request per board)")
    s.add_argument("--platforms", help="greenhouse (default), ashby, lever; comma separated")
    s.add_argument("--limit", type=int, default=0, help="check at most this many boards")
    s.add_argument("--after", help="start after this company (to go on where the last run stopped)")
    s.set_defaults(func=cmd_owners)

    s = sub.add_parser("companies-md", help="write COMPANIES.md listing every company and its careers page")
    s.add_argument("--out", default="COMPANIES.md")
    s.add_argument("--verify", action="store_true", help="also check each company now and include live counts")
    s.add_argument("--quick", action="store_true",
                   help="with --verify: use the jobs the last check saved; only open the links (light)")
    s.add_argument("--minutes", type=float, default=0,
                   help="with --quick: stop opening links after this many minutes (the rest are marked not checked)")
    s.set_defaults(func=cmd_companies_md)

    s = sub.add_parser("verify", help="test every company: jobs load, jobs in Europe, a job link opens")
    s.add_argument("--company", help="only this company")
    s.add_argument("--no-link-check", action="store_true", help="do not open a job link per company")
    s.set_defaults(func=cmd_verify)

    s = sub.add_parser("watch", help="keep checking on a timer and alert on new jobs")
    s.add_argument("--interval", type=float, help="minutes between checks (overrides the config)")
    s.set_defaults(func=cmd_watch)

    s = sub.add_parser("list", help="show the most recently discovered jobs")
    s.add_argument("--company", help="only this company")
    s.add_argument("-n", "--limit", type=int, default=30)
    s.add_argument("--matching", action="store_true", help="only jobs that match your filters")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("export", help="save the jobs matching your filters to a CSV file for Excel")
    s.add_argument("file")
    s.add_argument("--company", help="only this company")
    s.add_argument("--all", action="store_true", help="all saved jobs, not only matching ones")
    s.add_argument("--delimiter", default=";", help="column separator (default ; which German Excel expects)")
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("status", help="show the config, companies and alert channels")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("market", help="summarise the job-market log: technologies, roles, places, employers")
    s.add_argument("--days", type=float, nargs="+", default=[7, 30], help="periods to summarise (default 7 30)")
    s.add_argument("--folder", help="the log folder (default: settings.market_log)")
    s.add_argument("--out", help="write Markdown here instead of printing it")
    s.set_defaults(func=cmd_market)

    s = sub.add_parser("open", help="write a page with all open jobs that pass your filters")
    s.add_argument("--db", help="database to read (default: the configured one; use the state branch's)")
    s.add_argument("--out", help="write Markdown here instead of printing it")
    s.add_argument("--json", help="also write the list for programs here (the Apply Assistant's job page reads it)")
    s.set_defaults(func=cmd_open)

    s = sub.add_parser("robots", help="check that every site's robots.txt allows what is read there")
    s.add_argument("--only", nargs="+", metavar="PLATFORM", help="only these platforms")
    s.add_argument("--limit", type=int, default=0, help="most sites to ask (default: all; one request per site)")
    s.add_argument("--out", help="write Markdown here instead of printing it")
    s.set_defaults(func=cmd_robots)

    s = sub.add_parser("unwatched", help="list employers with matching jobs on the public job boards that aren't watched")
    s.add_argument("--days", type=float, default=30, help="how far back (default 30)")
    s.add_argument("--limit", type=int, default=40, help="most employers to list (default 40)")
    s.add_argument("--folder", help="the market log's folder (default: settings.market_log)")
    s.add_argument("--out", help="write the list here, ready for `discover`")
    s.set_defaults(func=cmd_unwatched)

    s = sub.add_parser("why", help="say why a job you found yourself was not alerted")
    s.add_argument("link", help="the job's link")
    s.add_argument("--db", help="database to look in (default: the configured one; use the state branch's)")
    s.add_argument("--log", help="folder of the job-market log, which knows what was decided (default: settings.market_log)")
    s.add_argument("--offline", action="store_true", help="don't open the job's page")
    s.set_defaults(func=cmd_why)

    s = sub.add_parser("test-notify", help="send a test alert to every enabled channel")
    s.set_defaults(func=cmd_test_notify)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _setup_output(args.verbose, args.log_file)
    try:
        return args.func(args)
    except ConfigError as e:
        print(f"Config problem: {e}", file=sys.stderr)
        return 2
