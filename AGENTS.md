# AGENTS.md: context for AI agents working on jobwatcher

**For every AI assistant** (Claude, Codex, Gemini, Copilot, Cursor or a chatbot): this file is the one source, `CLAUDE.md`, `GEMINI.md` and `.github/copilot-instructions.md` only point here. Read it before changing anything. It is the short part; the details are in [docs/notes/](docs/notes/). **Read the file for your task before you change something** (table below), and only that one.

## Start here

1. `git status` and `git pull --rebase`. **Another assistant may be working in this same folder:** changes you didn't make are not yours. Don't edit, stage, stash, commit or undo them. If there are any, pull only when they are committed.
2. Read "What this project is for", "What must never go wrong" and the one note for your task.
3. Look at what runs now, without a login: `git fetch origin state`, then `git show origin/state:README.md` (report of the last round), `origin/state:OPEN.md` (open jobs), `origin/state:HEALTH.md` (daily check).
4. Make the change, add a test, write the new fact into its note, run `bash scripts/check.sh`.
5. Commit and push only when the owner asked for it, as described in "Working here". Tell them plainly what you did, what you checked and what is still open.

**Where things stand (2026-12-27):** the student search runs every 15 minutes and sends phone alerts. The full-time search only collects fully remote jobs and shows them on a page; **its phone alerts are off and stay off** until the owner says so (its ntfy topic, a repository secret, isn't set). Its jobs stay visible. From January 2027 it becomes a full second search. German Indeed, LinkedIn and Glassdoor listings share a public GitHub index (`germany_index`). The historical board name stays for stable IDs. The European internship tracker (`tech_index`) covers selected Amazon, IBM, Meta and Microsoft roles. Careerkit, Level and six ATS Scrapers feeds share the two searches. All dataset links are manual only, including in diagnostics. See [dataset rules](docs/notes/datasets.md).

On 27 December GitHub checked all [26 newly added employer boards](docs/notes/adding-employers.md#direct-boards-reviewed-on-27-december-2026) without alerting on existing listings. A [second group of ten boards](docs/notes/adding-employers.md#ten-more-technology-boards-on-27-december-2026) includes ASML Berlin, HELLA, STIHL and 1&1. Compare vacancy IDs before adding another board. The [dm and Noxtua filter review](docs/notes/matching.md#dm-and-noxtua-matches) explains how content SEO and employer taglines affect matching.

## What this project is for

The owner is a master's student living in Germany who is looking for **student jobs**: Werkstudent / working student, internship / Praktikum, thesis / Abschlussarbeit, HiWi, and the same in other European languages. Jobs can be in **Germany or elsewhere in the EU/EEA plus Switzerland**. The tool checks company career sites every 15 minutes and sends a phone alert (ntfy) the moment a matching job appears, so the owner can apply early.

Two goals rank above everything else:

1. **Never get blocked by a site.** Be a slow, well-behaved visitor (see "Politeness rules").
2. **Never miss or spam.** Alerts go out only for genuinely new, matching jobs. A flood of old jobs is a bug.

**One project, two searches** (owner's decision, 2026-12-24): the student search runs now; from **January 2027** this project also searches **full-time IT jobs** ([fulltime.toml](fulltime.toml), since 2026-12-25 on for fully remote jobs only; see "Full-time search"). Every reader, employer and idea added here must serve both. Countries and companies are switched off, never removed.

## Which notes to read for which task

| Task | Read first |
|---|---|
| daily employer discovery, review queue, candidate feeds | [discovery.md](docs/notes/discovery.md) |
| add, fix or judge an employer, a job system, a reader | [adding-employers.md](docs/notes/adding-employers.md): long; search it for the system's name |
| Published datasets, source dates, manual links and Stapply | [datasets.md](docs/notes/datasets.md) |
| filters, words, fields, places, wrong or missing alerts | [matching.md](docs/notes/matching.md) |
| requests, 403/429, duplicates, reposts, night postings, "companies earn their place" | [politeness.md](docs/notes/politeness.md) |
| the GitHub workflow, the `state` branch, Workday, triggers | [running.md](docs/notes/running.md) |
| priority employers, rounds too slow, budgets, daily health check | [speed.md](docs/notes/speed.md) |
| failed / incomplete sources, the report, "lost without a reason" | [run-report.md](docs/notes/run-report.md) |
| OPEN.md, `open-jobs.json`, places and dates of open jobs, shrunken boards | [open-jobs.md](docs/notes/open-jobs.md) |
| `fulltime.toml`, remote jobs, January 2027 | [full-time.md](docs/notes/full-time.md) |
| market log, MARKET.md | [market-log.md](docs/notes/market-log.md) |
| where employers came from, what was tried and refused | [history.md](docs/notes/history.md), and [NOT-WATCHED.md](NOT-WATCHED.md) before trying a new employer |

## What must never go wrong (the short form; reasons in the notes)

- **Refusals:** one 403 or 429 and that site is left alone for the run. Never work around a refusal, a bot check or robots.txt: no browser imitation, no other addresses, no headers pretending. The only exceptions are the owner's: SmartRecruiters stays on, and Workday hosts get OpenSSL's standard cipher list.
- **Never contact:** Workable with guessed names (23-hour ban), JOIN's bulk list (403), Remotive's feed; StepStone and Glassdoor by program.
- **No flood, no loss:** a changed setting or a first check saves silently. A job that needs its page to be judged is tried again, never dropped at the first timeout. An answer without its list is an error, not "0 jobs".
- **Is the list whole?** Read the site's own count before and after adding it. This was the costliest mistake so far.
- **Two searches, one project:** every reader, employer and idea must serve the full-time search too. Its jobs never go to the student topic and never into the student list. Countries and companies are switched off, never removed.
- **Nothing runs on the owner's PC:** no scheduled tasks, no background jobs. Everything runs on GitHub Actions.
- **The state branch is never overwritten by accident:** see running.md before touching the workflow. A file named `PAUSED` in the root stops all runs.
- **What the owner wants alerted:** student jobs (Werkstudent, internship, thesis, HiWi) in tech, software, AI and data in Germany, abroad only if fully remote; since 2026-12-31 also other fields whose ad accepts "a comparable degree" (`degree.py`). No cybersecurity, no HR. PhD positions only in the full-time search.

## Code map (`src/jobwatcher/`)

| File | What it does |
|---|---|
| `cli.py` | All commands: `init add add-many remove prune detect discover owners unwatched verify companies-md check watch list export status open why robots market test-notify` |
| `config.py` | Loads `config.toml` and `fulltime.toml` (`add_fulltime`); `Filters` (include/exclude/locations); `fold()` strips accents; `keyword_regex()`; `Company.fingerprint()` |
| `sources.py` | One reader per platform: greenhouse, lever, ashby, personio, recruitee, breezy, workable, smartrecruiters, workday, eightfold, phenom, rss, embedded, arbeitsagentur, arbeitnow, eures, join, bite, hibob, cornerstone, softgarden, dvinci, onlyfy, beesite, jibe, deel, oracle, dynatrace, bsh, successfactors, concludis, umantis, deutschebahn, xmljobs, markdown, pagewatch, remoteboard, hn_hiring, germany_index, tech_index, careerkit, level_index, ats_index, public_jobs, nrw, html |
| `degree.py` | Does an ad of another field accept "a comparable degree"? Gives its words ([matching.md](docs/notes/matching.md)) |
| `detect.py` | Works out the platform from a careers URL or page |
| `discover.py` | Tries company names on 6 platforms and keeps boards with jobs in Europe |
| `report.py` | `verify_company` (jobs load, jobs in Europe, a job link opens), run summary Markdown, `COMPANIES.md` |
| `watcher.py` | `check_once` (parallel fetch, save, alert), `Backoff` (persisted per company), `watch` loop |
| `store.py` | SQLite: `jobs`, `companies` (with settings fingerprint), `backoff` |
| `http.py` | All network access: rate-limit lanes, retries, Retry-After, pause on long 429, request stats |
| `why.py` | `jobwatcher why LINK --db state.db --log FOLDER`: why a job found by hand got no alert (not watched, resting, which filter, repost/copy/night rule, silent first check, newer than the last check). Uses `Filters.why_not`, which `matches` uses too, and the market log when given; opens only the job's own page. The database: `git show origin/state:jobwatcher.db.gz \| gunzip > state.db` |
| `open_page.py` | The page of all open jobs that pass the filters (`jobwatcher open --out OPEN.md`), newest first, written after every round to `OPEN.md` on the `state` branch, so a missed alert is no missed job. One line per opening (several towns, or a copy on a job board). A long list goes on in `OPEN-2.md`; `open-jobs.json` is the same list for programs; the owner's private Apply Assistant reads it (and `open-jobs-fulltime.json`), so add fields but never rename or drop one. With the full-time search on, also `OPEN-FULLTIME.md` (and `-2`, `-3`...) |
| `robots.py` | `jobwatcher robots`: does every site's robots.txt allow the addresses our readers ask for (found without contacting the site, `http.requests_of`), and does it ask for a longer pause? One request per site, three subdomains per platform |
| `alert_text.py` | What each alert says, made to be read in two seconds by someone applying in a sprint: title `<kind emoji> <kind> · <employer>` (🎓 Thesis, 🔬 HiWi, 🧪 Internship, 💼 Werkstudent, 📌 other), then the job title, field (🤖 AI · 📊 Data · 💻 Software), 📍 place · 🏠 remote · 🕒 age, 🗓 start · ⏳ duration, 👥 openings, ⚠️ mandatory internship, ↻ recent repost. No "New job" wording (owner's choice) |
| `market.py` | The job-market log: one JSON line per new matching job (also held-back ones), with technologies, role family, level, country, remote, German asked for, salary and up to 1,200 characters of description; `jobwatcher market` writes the summary MARKET.md |
| `notify.py` | Desktop pop-up (skipped on CI/servers), ntfy, Telegram, email. One notification per job with its own link; identical openings combined; past 10 jobs, one more notification lists the rest with a link each |

Tests: `bash scripts/check.sh` (about 600 tests in three groups side by side, no network, and ruff). Word lists are compiled once and shared (`_keyword_regex`): loading the config took 44 s before 2026-12-24, now 0.2 s.

## Data files

| File | Purpose | Edit by hand? |
|---|---|---|
| `config.toml` | **Source of truth**: settings, filters, alert channels, every watched `[[company]]` | Yes, but prefer `add` / `add-many` / `remove` |
| `fulltime.toml` | The full-time search: only what differs from `config.toml`; for now fully remote jobs only (`[remote_only]`) | Yes |
| `COMPANIES.md` | Generated list of watched companies with careers links and live counts | No: `uv run jobwatcher companies-md --verify` |
| `EMAIL-ALERTS.md` | How to forward employers' own email job alerts to ntfy, for sites jobwatcher can't read | Yes |
| `CAREER-SITES.md` | Hand-kept list of career sites that can't be read automatically, for the owner to check by hand | Yes |
| `NOT-WATCHED.md` | Companies not watched, grouped by reason (not allowed, refuse visits, jobs loaded by script, universities), for the owner to find other ways in. Its Workday tables come from `config.toml` and `workday-queue.txt` | Yes; update it when a company is added or found unreadable |
| `companies-germany.txt` | Hand-verified sources in `add-many` format (`Name \| value \| type \| key=value`; columns separated by space-pipe-space; `search=a;b;c` gives a list) | Yes |
| `company-names-germany.txt` | Plain company names for `discover` | Yes |
| `boards-germany-candidates.tsv` | 8,038 German-looking job boards not watched yet (career-ops registry, CC BY 4.0), kept for the full-time search | No |
| `workday-queue.txt` | Workday boards found but not yet added | Yes: remove a line when it's added |

## Privacy

- **Personal data:** the repository is public. Never commit the ntfy topic, the owner's email addresses, the database, `current-student-jobs.csv` or logs; `.gitignore` covers the files.
- **Commit identity:** commits use the owner's GitHub "noreply" address, set in the repository's local git config.
- **Before committing:** search the staged files (`git grep --cached`) for the ntfy topic and the owner's email addresses, and make sure nothing turns up. Don't write those values into any file to do so; take them from the environment or ask the owner.

## Windows gotchas

- **Unicode:** print with `PYTHONIOENCODING=utf-8`, or Unicode job titles crash the console (the tool itself reconfigures stdout).
- **Shells:** Git Bash and PowerShell need different syntax. Paths like `/tmp` are not `C:/tmp`.

## Working here

- **Tests:** `bash scripts/check.sh` must end with "ALL GREEN" (on Windows in Git Bash). By hand: `uv run pytest`, and `uvx ruff check src tests scripts --select F,E9,B`. After editing filters also look at `tests/titles.tsv` and `tests/test_titles.py`.
- **Commit by name:** `git add` a new file by its name, then `git commit -m "what and why" -- FILE FILE`. Never `git add -A`, `git add -u` or `git commit -a`: they take another assistant's unfinished work along. Never force-push `main` and never touch the `state` branch.
- **Before a push:** all tests green, then search the staged files for the ntfy topic and the owner's addresses (see Privacy). On the owner's PC `bash ~/.claude/skills/jobwatcher/scripts/private-check.sh` does the search and must say "privacy ok".
- **After a push:** look at the next run's report on the `state` branch (refusals, "failed", "lost without a reason").

## Keeping these notes good

- A new fact goes into the topic file, in the same commit as the change; correct the old line instead of adding a second one. Only what every session needs belongs here.
- `tests/test_notes.py` fails when this file passes 20,000 characters, a topic file passes 40,000, a link is broken or a topic file is missing from the table. Then split the file or move old days to history.md; never cut facts to make it fit.
