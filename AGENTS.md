# AGENTS.md: context for AI agents working on jobwatcher

Read this before changing anything. Keep it current: when you learn something non-obvious or change how things work, update this file in the same commit.

## What this project is for

The owner is a master's student living in Germany who is looking for **student jobs**: Werkstudent / working student, internship / Praktikum, thesis / Abschlussarbeit, HiWi, and the same in other European languages. Jobs can be in **Germany or elsewhere in the EU/EEA plus Switzerland**. The tool checks company career sites every 15 minutes and sends a phone alert (ntfy) the moment a matching job appears, so the owner can apply early.

Two goals rank above everything else:

1. **Never get blocked by a site.** Be a slow, well-behaved visitor (see "Politeness rules").
2. **Never miss or spam.** Alerts go out only for genuinely new, matching jobs. A flood of old jobs is a bug.

## How it runs

- **Production: GitHub Actions** in this public repository ([.github/workflows/watch.yml](.github/workflows/watch.yml)). It runs at minutes 7, 22, 37 and 52 of every hour (GitHub delays runs set for busy minutes), with `uv run jobwatcher check --skip workday --summary last-run.md`.
  - **Alert target:** the ntfy topic comes from the repository secret `JOBWATCHER_NTFY_TOPIC`. It is private: never write it into any file in the repository.
  - **State:** the seen-jobs database `jobwatcher.db` lives on the **`state` branch**: one commit, force-pushed after every run. Each run's report is saved there as `README.md`, so it's readable without logging in.
  - **Self-starting fallback:** GitHub's scheduler had not fired for hours on this new repository, so the last step of each run waits until 15 minutes after the run started, then starts the next run with `gh workflow run`. That step does nothing if a scheduled run happened in the last 30 minutes, or if a run is already queued, so the load stays at one round per 15 minutes. The chain needs one manual "Run workflow" to begin. Disabling the workflow stops it.
  - **Optional outside trigger:** cron-job.org can start runs every 15 minutes through the GitHub API (see [CRON-SETUP.md](CRON-SETUP.md)). When the repository variable `USE_EXTERNAL_CRON = true` is set, the waiting step is skipped and runs end right after their check.
  - **Run status, without login:** `https://api.github.com/repos/<owner>/jobwatcher/actions/runs`.
- **Nothing runs on the owner's PC** (owner's choice, 2026-12-16). A Workday-only scheduled task on the PC was tried and removed the same day at the owner's request; don't set up scheduled tasks or background jobs there. **Workday is on hold** (owner's choice, 2026-12-16): GitHub's servers got HTTP 429 from Workday in nearly every run (only 2 of 39 Workday companies ever got through), so the workflow runs `check --skip workday`. The Workday companies stay in `config.toml`; don't add or search for Workday companies until the owner decides otherwise (options discussed: second channels for the blocked companies, or a small cloud server as a GitHub runner). `prune` with the state database must use `--skip workday` while this holds. `check` and `prune` keep `--only`, `--skip` and `--db` (check or judge some platforms with another database) for manual use.
- **Locally (Windows):** `uv run jobwatcher ...`. On the owner's PC the env var `JOBWATCHER_NTFY_TOPIC` is set at user level. In a fresh shell, export it or commands fail with "Environment variable ... is not set". The old local task that checked everything was removed so phone alerts aren't doubled; `scripts/install-autostart.ps1` would bring it back, so don't run it alongside the cloud.
- **Python 3.13 with uv.** The only runtime dependency is `truststore`, so Python verifies certificates the Windows/OS way; plain Python rejects Mercedes, VW and Allianz.

## Code map (`src/jobwatcher/`)

| File | What it does |
|---|---|
| `cli.py` | All commands: `init add add-many remove detect discover verify companies-md check watch list export status test-notify` |
| `config.py` | Loads `config.toml`; `Filters` (include/exclude/locations); `fold()` strips accents; `keyword_regex()`; `Company.fingerprint()` |
| `sources.py` | One reader per platform: greenhouse, lever, ashby, personio, recruitee, workable, smartrecruiters, workday, eightfold, phenom, rss, embedded, arbeitsagentur, arbeitnow, eures, join, softgarden, dvinci, onlyfy, beesite, jibe, deel, oracle, dynatrace, bsh, html |
| `detect.py` | Works out the platform from a careers URL or page |
| `discover.py` | Tries company names on 6 platforms and keeps boards with jobs in Europe |
| `report.py` | `verify_company` (jobs load, jobs in Europe, a job link opens), run summary Markdown, `COMPANIES.md` |
| `watcher.py` | `check_once` (parallel fetch, save, alert), `Backoff` (persisted per company), `watch` loop |
| `store.py` | SQLite: `jobs`, `companies` (with settings fingerprint), `backoff` |
| `http.py` | All network access: rate-limit lanes, retries, Retry-After, pause on long 429, request stats |
| `alert_text.py` | What each alert says, made to be read in two seconds by someone applying in a sprint: title `<kind emoji> <kind> · <employer>` (🎓 Thesis, 🔬 HiWi, 🧪 Internship, 💼 Werkstudent, 📌 other), then the job title, field (🤖 AI · 📊 Data · 💻 Software), 📍 place · 🏠 remote · 🕒 age, 🗓 start · ⏳ duration, 👥 openings, ⚠️ mandatory internship, ↻ recent repost. No "New job" wording (owner's choice) |
| `notify.py` | Desktop pop-up (skipped on CI/servers), ntfy, Telegram, email. One notification per job with its own link; identical openings combined; past 10 jobs, one more notification lists the rest with a link each |

Tests: `uv run pytest` (about 135 tests, no network). Lint: `uvx ruff check src tests --select F,E9,B` must pass.

## Data files

| File | Purpose | Edit by hand? |
|---|---|---|
| `config.toml` | **Source of truth**: settings, filters, alert channels, every watched `[[company]]` | Yes, but prefer `add` / `add-many` / `remove` |
| `COMPANIES.md` | Generated list of watched companies with careers links and live counts | No: `uv run jobwatcher companies-md --verify` |
| `CAREER-SITES.md` | Hand-kept list of career sites that can't be read automatically, for the owner to check by hand | Yes |
| `NOT-WATCHED.md` | Companies not watched, grouped by reason (not allowed, refuse visits, Workday on hold, jobs loaded by script, universities), for the owner to find other ways in. Its Workday tables come from `config.toml` and `workday-queue.txt` | Yes; update it when a company is added or found unreadable |
| `companies-germany.txt` | Hand-verified sources in `add-many` format (`Name \| value \| type \| key=value`; columns separated by space-pipe-space; `search=a;b;c` gives a list) | Yes |
| `company-names-germany.txt` | Plain company names for `discover` | Yes |
| `workday-queue.txt` | Workday boards found but not yet added (2 or 3 per round, no local test) | Yes: remove a line when it's added |

## How to add companies

1. **Platform with a public JSON feed:** Greenhouse, Lever, Ashby, Personio, Recruitee or SmartRecruiters. Run `discover` on names, then `add-many` on its output. `add-many` adds a company only if it has jobs in Europe and one of its job links opens (it tries up to 3).
2. **Workday** (`*.myworkdayjobs.com/Site`): the reader asks Workday's own country filter for European countries only. All Workday sites share one rate limit, so add Workday companies a few at a time.
3. **SuccessFactors** career sites (`/search/?q=`, job links like `/job/<title>/<id>/`): use their **RSS feed** `https://HOST/services/rss/job/?keywords=({search})` with `type = "rss"`. The feed puts the location in the title ("City, DE"), which the reader turns into "City, Germany". Prefer RSS over the HTML search page, because HTML has no locations and global companies would alert on jobs in Asia or the Americas.
4. **Eightfold** (`pcsx-data` on the page): needs `domain` and a `location` **list of countries**. "Europe" returns nothing.
5. **Phenom** (`/global/en/search-results`): the URL is the site base, e.g. `https://careers.x.com/global/en`.
6. **Plain or Avature search pages:** `type = "html"`, URL with `{search}`, and a `link_pattern` regex for job links. If each link wraps a whole job card, `title_end` (regex) cuts the title where the card's other text starts; `location` sets one place for every job when the page names none (CHECK24). A list paged by offset can put the offsets in `search` (Siemens Energy). If the site is global and gives no locations, set `search = [...]` to European-only words (Werkstudent, Praktikum, Stage, Stagiaire, Tirocinio, Prácticas, Abschlussarbeit…).
7. **Sites whose page carries its job list as JSON** (e.g. SAP's Next.js site): `type = "embedded"`, URL with `{search}`, `page_param = "page"`, `max_pages`. The reader finds a `"jobs":[...]` list anywhere in the page, including escaped flight data, and reads id, title, url and location. Use `json_key` if the list has another name (Zalando's is `data`). To find candidates, fetch a search page once and look for such lists.
8. **Federal Employment Agency (Bundesagentur für Arbeit) Jobbörse:** `type = "arbeitsagentur"`, a single source for jobs of all employers in Germany. It uses the public search API (`rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs`, header `X-API-Key: jobboerse-jobsuche`, results under `ergebnisliste`; v4 paths now answer 403). It's searched per word for jobs published in the last `published_days`, without temp agencies or private recruiters. `only_field = true` keeps only tech/software/AI/data jobs (about 57 of 611 student jobs a day). The employer name is shown in alerts.
9. **Arbeitnow:** `type = "arbeitnow"`, a free public job API (Germany-focused, all companies, newest first, updated hourly). Its terms ask not to abuse it: read the newest 2 pages, every 60 minutes. Alerts link to the job on Arbeitnow, which credits the site as its terms ask.
10. **JOIN** (`join.com/companies/NAME`, common at German start-ups and SMEs): `type = "join"`, `company = "NAME"`. The page embeds an `items` list; job links are `join.com/companies/NAME/<idParam>`. `discover --platforms join` tries names on JOIN only.
11. **German job systems:** `detect` and `add-many` recognise them from the address or page.
    - **softgarden:** `type = "softgarden"`, `url = "https://HOST"`. Newer sites publish `/jobs.feed.json`; `NAME.softgarden.io` sites use the list page `/de/vacancies`. Sign in a page: `pcw-cdn.softgarden.de`.
    - **d.vinci:** `type = "dvinci"`, `url = "https://NAME.dvinci-hr.com"`. One file of up to 7 MB, so checked hourly. It also holds recruiters' contact data: never store or print it.
    - **onlyfy:** `type = "onlyfy"`, `url = "https://NAME.onlyfy.jobs"`, newest 50 jobs, hourly.
    - **Beesite** (Mercedes, Porsche, Commerzbank, Lufthansa, Daimler Truck, KfW, Union Investment): `type = "beesite"`, `url` = the search API, `codes` = the employer's own career-level codes for student jobs (find them in the site's filter), `careers_url`.
    - **Teamtailor:** `type = "rss"` with `https://NAME.teamtailor.com/jobs.rss`.
    - **Job search APIs that need a POST** (Schwarz Digits): `type = "embedded"` with `payload = '{"term":"{search}",...}'`.
    - **Not built:** umantis (no locations), coveto (its sites answer 401). **rexx:** its robots.txt disallows scripted clients, so don't read it unless the owner decides otherwise. BITE refuses with 403.
9b. **EURES** (the EU's own job portal, all public employment services of the EU/EEA and Switzerland): `type = "eures"`, one company "EURES (EU job portal)". Public search API, no key: `POST https://europa.eu/eures/api/jv-searchengine/public/jv-search/search` (found in the portal's own scripts, 2026-12-16; 2.6 million jobs). Words are searched in titles (`specificSearchCode = "TITLE"`), newest first, 50 per word. EURES re-dates jobs when they're edited, so only jobs *created* in the last `published_days` count. Germany is left out (`countries` default): 96% of its EURES student jobs come from the Agency, which is read directly. robots.txt: `Crawl-delay: 10`, so it has its own 10 s lane and runs hourly. Europa content may be reused with the source credited; alerts link to the job on EURES. The description is kept as the job's category, so a generic title can match on its field. First test: 138 student jobs created in 3 days, 5 tech/data.
9c. **Jibe** (iCIMS career sites, e.g. Booking.com): `type = "jibe"`, `url` = the site's job list (`https://jobs.booking.com/booking/jobs`). Its own `/api/jobs` lists the newest first, 10 per page; the newest 5 pages are read. `detect` recognises Jibe sites (`jibecdn.com` on the page). Booking's robots.txt asks for 5 s between requests: `http.SHARED_LANES` gives it its own lane. Put any other `crawl-delay` the same way.
12. **Big commercial job boards** (StepStone, Indeed, LinkedIn, XING, Glassdoor): their terms forbid automated reading, so don't scrape them, not even for company names.
9d. **Deel job boards** (`jobs.deel.com/NAME`, e.g. Klarna): `type = "deel"`, `url = "https://jobs.deel.com/NAME"`. The page carries every open job as JSON (`jobPostings`, in Next.js flight data); job links are `/NAME/job-details/<id>/overview`. robots.txt disallows only `/api/`. `detect` recognises Deel links (also `/job-boards/NAME`).
12b. **Big employers checked on 2026-12-16** (owner's request: find free ways to their jobs):
    - **Deutsche Telekom:** its main site loads jobs from `/api`, which robots.txt forbids. Its Eightfold site `telekom-growthhub.eightfold.ai` (domain `telekom-growthhub.com`) is allowed and lists part of its jobs (congstar, T-Systems, AI internships): watched as "Deutsche Telekom".
    - **Not possible:** Google (robots.txt forbids its job search and job pages), Meta (robots.txt forbids any automated collection), Amazon (`amazon.jobs` robots.txt: `Disallow: /`), Spotify (its API is disallowed; its Lever board is empty), Microsoft (its Eightfold API answers "Please try again later", a refusal: leave it alone).
    - **Netflix** answers only Eightfold's older `/api/apply/v2/jobs` (allowed) and has few EU jobs, none for students: not added.
    - **Klarna:** Deel board (above). **Siemens Energy** (career site `jobs.omterra.com`, Avature): its student folder `SearchJobsStudents`, 20 per page, read as `html` with the page offsets in `search` (23 tech student jobs on day one). Its RSS feed lists the oldest 20 only, so it isn't used.
    - **CHECK24:** its own site, student level only (`career_levels=studentin`), as `html` (16 tech student jobs on day one).
    - **ING** (Radancy TalentBrew): robots.txt disallows `/search-jobs/` and there is no sitemap, so it's left out. **Puma**'s jobs come from Workday (on hold). **ASML** loads jobs by script from an address not yet found.
    - The "Amazon" Personio board was another company (3 London jobs) and was removed.
13. **Sites that refuse or can't be read** (Bayer 403, Airbus and IBM bot checks, Microsoft 429, Telekom) are left alone. List them in `CAREER-SITES.md`.

14. **Universities (HiWi jobs):** each runs its own site, so look for a feed first.
    - **Stellenticket** is one job system behind about 20 university portals (TU Berlin, FU, HTW, BHT, Berlin University Alliance, Viadrina, Hannover, TU Braunschweig, Ostfalia, HAWK…); universities and outside employers post HiWi and student jobs there. They're watched as **one** company, "Stellenticket (university job portals)": `type = "rss"`, `url` plus `more_urls` (one Atom feed per portal, `/en/job-postings.atom`), `many_employers = true` (alerts name the employer or department; no repost check), `check_every_minutes = 30`. The same vacancy appears on several portals; its id is `Vacancy/<number>`, so it alerts once (1,042 listings were 397 jobs). All its hosts share the `stellenticket` lane at 5 s: on 2026-12-15 parallel requests to several portals earned HTTP 429. HWR, UdK, TH Brandenburg, HTWK Leipzig, EAH Jena and Dresden-concept kept answering 429 and are left out; HU Berlin's feed isn't valid XML. A 429 on any feed stops the company for that run.
    - For Atom entries, the department (without the broad faculty name) and task summary become the job's category; for RSS items, the description does. The field filter reads the category when the title is generic ("Studentische Beschäftigung mit 40 Monatsstunden"); working hours and filler words ("Beschäftigung", "assistant") don't make a title specific.
    - **Also watched:** RWTH (`html`, `link_pattern = "/go/id/kbag/file/V\\d+/"`), Tübingen (RSS `freie-stellen/feed.xml`, the description names the department), HPI (`html` search on `jobs.plattnerfoundation.org/HPI/search/?q={search}`).
    - **Not possible (2026-12-15):** about 70 university and institute domains have no known job system; TU Dresden, LMU and FAU load their lists by script; Stellenwerk (student job board) answers 403, so leave it alone. Universität zu Köln's portal (`jobportal.uni-koeln.de`, robots allow) is watched as `html`; Bonn, Saarland, RUB, Göttingen, Paderborn, TUHH, Würzburg, KIT and TUM list jobs by script or send students to Stellenwerk.

A searched board (SmartRecruiters, RSS, Phenom, Eightfold, Workday) with no student jobs today still passes `add-many` and `verify` if the board itself is real. A plain HTML search page with 0 results fails, because there 0 can mean a wrong `link_pattern`.

Company names must be unique; a duplicate makes the config invalid. `add`, `add-many` and `remove` handle this, using a write lock. Don't hand-append blocks while an `add-many` is running.

## Politeness rules (learned the hard way: keep them)

- **Per-site gap:** at most one request every 2 s (`request_gap_seconds`) per site.
- **Shared lanes:** all Workday sites share one lane at 5 s, because Workday rate-limits per client across tenants. Personio and Recruitee subdomains also share a lane each.
- **Workday 429s:** Workday answered 429 after about 100 requests in a few minutes, and two companies stayed limited for hours. The Workday reader therefore filters by country on Workday's side and caps each search word at 10 pages.
- **Workable:** a few hundred guesses earned a **23-hour ban** (429 with `Retry-After: 83853`). `discover` no longer tries Workable.
- **One 429 is enough:** any "too many requests" makes the run stop contacting that site (every company on it) for the rest of the run, with no retries. The backoff then rests the companies. Only 502/503/504 (temporary server trouble) are retried. Infineon refused 8 requests on 2026-12-15 before this rule, so Eightfold now uses 5 search words and runs every 60 minutes.
- **Failing companies are rested:** they're skipped for 1, 3, 7, then up to 12 rounds (state in the DB).
- **Settings changes don't spam:** when a company's settings fingerprint changes (other board, search words, countries), its next check records the jobs now visible without alerting. Keep this, or a settings change will flood the owner's phone.
- **Old jobs aren't new:** capped sources (RSS, SmartRecruiters, Eightfold, onlyfy, Beesite, embedded) show only their newest jobs, so a closed job lets an older one slide into view. `is_old_posting` drops jobs such a source dates more than 21 days back.
- **Ghost jobs aren't new** (owner's choice, 2026-12-15): some employers take a job down and post it again under a new id. `repost_age_days` looks for an earlier job of the same company with the same title (and the same place, when both name one; "Copy of" ignored). If the first copy went up 30+ days ago (`REPOST_MAX_DAYS`, by its posting date or first-seen time, whichever is older), the job isn't alerted; the run report lists it under "Reposted jobs". A copy whose first version went up less than 7 days ago (`DUPLICATE_DAYS`) is the same opening posted twice and is not alerted (owner's report, 2026-12-16: SAP posted one job in German and English, 11 minutes apart); reposts 7–29 days later are alerted, marked "↻ Reposted: first copy went up N days ago". Titles are compared without gender tags ("(m/w/d)", "(f/m/d)") and with the student words of each language made equal (Werkstudent = Working Student, Praktikum = Internship = Stage, Abschlussarbeit = Thesis), in `store.same_job_key`. Skipped for the Agency and Arbeitnow, where the same title usually belongs to another employer. On day one this dropped Drees & Sommer (first up 148 days earlier) and a Bosch internship (35 days); SAP, FIR, Siemens and another Bosch repost were less than a month old.
- **One job, one alert** (owner's report, 2026-12-16): SAP's own site and SAP's SmartRecruiters board alerted the same job twice. A new job whose id (6+ characters) and title another watched company already saved is not alerted (`Store.seen_elsewhere`); the run report lists it under "Same job on two watched sites". Group sites that share jobs (Meyer Werft, Hörmann, Eidra, team.blue, VINCI) are caught the same way. Bischof+Klein was a second entry for BK International's board and was removed.
- **Companies earn their place** (owner's choice, 2026-12-16). Each run puts every company in a group (`watcher.group`):
  - **trial:** first 14 days after its first check (or after a settings change): checked at full speed.
  - **active:** has listed a job that passed its filters at any check, or saved before the groups existed; kept at full speed for good. Agency, Arbeitnow, `many_employers` and `keep = true` companies are always active.
  - **quiet:** past its trial with no matching job yet: checked once a day (`QUIET_EVERY_MINUTES`). One match makes it active.
  - **retired:** no matching job in 60 days (`RETIRE_DAYS`): not checked at all. `jobwatcher prune --db state.db` (with the `state` branch's database: `git show origin/state:jobwatcher.db > state.db`) takes them out of `config.toml` and keeps their blocks in `retired-companies.toml`.
  - The `useful` table holds each company's last matching time; on first use it's filled from the saved jobs (about 17 s once). The run report shows the four counts. Why: rounds were nearing the 15-minute gap at about 1,900 companies, and many small companies never post a tech student job. On 2026-12-16, 346 companies were already active and the rest on trial.
- **Load report:** each run's report lists requests per site and any 403/429. Check it after changes, on the `state` branch README.

## Speed: what makes a round slow (keep rounds well under 10 minutes)

A round lasts as long as its **longest single-site queue**, because each site gets at most one request every 2 s (Workday: 5 s, shared by all Workday companies). The first full online run took 24 of its 25 minutes for these reasons, each now fixed:

- **617 requests to SmartRecruiters,** one search per word per company, all in one queue. SmartRecruiters is now downloaded once per board (100 jobs per request) and filtered locally. Don't add it back to `SEARCHABLE`.
- **Only 6 workers:** they sat waiting in the same queue while other sites idled. `max_parallel = 24`. More workers doesn't change per-site politeness.
- **Heavy search-based platforms every round:** Workday, Eightfold, Phenom and embedded cost one request per search word (and page) per company. `check_every_minutes = { workday = 60, eightfold = 30, phenom = 30, embedded = 30 }` checks them less often, using last-check times in the `checked` table, staggered on first check so they don't all come due in the same round. `check --all` forces everything.
- **Eightfold paging:** results are sorted newest first, so 2 pages per search are enough.
- **The daily health check re-downloaded everything:** it now runs `companies-md --verify --quick`, which opens the newest *saved* job link and the careers page per company, in parallel.
- **The daily health check must never break a run** (2026-12-16): at 939 companies it passed its 15-minute step limit. The date wasn't saved, so every run retried it: each run failed, took about 30 minutes, and every other cron start was cancelled. Its Workday link checks also earned a Workday 429 that rested 15+ Workday companies. Now the workflow writes the date first, and `--minutes 8` stops opening links after 8 minutes (the rest show "OK (not reached…)"). Workday links are never opened by it, and the careers page is skipped when a job link on the same site opened.
- **Time budget per site** (2026-12-16): at 2,869 companies Greenhouse alone needed 671 checks per round (22 min at one request per 2 s). Each lane (site queue) now gets at most `LANE_BUDGET_SECONDS` = 9 min of requests per round (`watcher.within_budget`, cost from `check_cost`): active companies first, then the longest waiting; the rest go first in the next round, and the report counts them. Each lane always checks at least one company. With every company due at once, every queue stays at 9 min or less. The daily health check stops after 3 minutes, in random order, so that run still ends in time.
- **Hard stop per round** (2026-12-16): one round's check still took 20 minutes, because the per-site budget counts only the gaps between requests, not slow replies, timeouts or the extra location and description pages. Now no company check starts after 70% of the interval (`ROUND_LIMIT_SHARE`, 10½ min); the companies not started stay due and go first next round (counted under "Waiting for the next round"). Checks already running then may send requests for 90 s more (`ROUND_GRACE_SECONDS`); after that `http.request` raises `RoundOver` and the company waits for the next round without counting as a failure (a round still took 16 min before this, because EURES and Telekom send dozens of requests in a row). The location and description lookups in the main thread are exempt, or a new job could be saved without them and lost. `check --all` has no limit.
- **Personio and SmartRecruiters every 30 minutes** (2026-12-16): at 1,779 companies a round took 12.5 min; their queues (358 and 374 requests at one per 2 s) were each about 12 min. Companies checked less often than every round now get a random shift of up to a round on each check, so those all checked in the same round spread evenly (about half per round) instead of all coming due together.
- **Every search word costs requests** on every searched site, every round. Keep `search_terms` short; the title filter catches other words in the results. Workday gets its own shorter list (`search_terms_by_type`).
- **SmartRecruiters lists postings newest first,** so only the newest 3 pages (300 postings) are read per board. Bosch alone used to take 51 requests per round.
- **Measured on 2026-12-15:**

  | Round | Time | Requests | Refusals |
  |---|---|---|---|
  | Before the fixes | 24 min | 2,263 | 16 |
  | Every heavy site due | 13.6 min | 1,743 | 0 |
  | Normal round | **5.7 min** | 1,165 | 0 |

  Measure again after big changes (see git history for the script idea: run `check_once` on a copy of the `state` DB with no notifiers).

## Matching (filters in `config.toml`)

- **Accents ignored:** title, location and keywords all go through `fold()`, so "München" = "munchen" and "Stażysta" = "stazysta".
- **Keywords:** whole words; a `*` at either end allows more letters there; `=remote` matches the whole text exactly. A `*` inside a keyword ("kunstlich* intelligenz") is refused with a config error: write each form out ("kunstliche intelligenz", "kunstlicher intelligenz").
- **Include** covers German, English, French, Italian, Spanish/Portuguese, Dutch, Polish/Czech, Nordic, Hungarian and Romanian student words.
- **Field of work:**
  - `avoid` drops mechanical, production and electrical jobs, unless the title also has a `field` word, so a data or AI job in production is kept.
  - `field` lists the wanted tech, software, AI and data words.
  - `only_field = true` is set **globally** (owner's choice, 2026-12-15): companies of every sector are watched, but alerts come only for tech/software/AI/data student jobs, including non-tech jobs whose title mentions AI or data. A company can set `only_field = false` to get all its student jobs. `only_field` requires a `field` word. The listed occupation counts only when the title is generic, because the Agency's occupation labels can be wrong (a warehouse job was labelled "Informatik").
- **No cybersecurity** (owner's choice): cyber…, …security…, IT-/Informations-/Cybersicherheit, pentest, SOC, SIEM and ISMS are in `exclude`, so they're dropped even when the title also mentions data or AI.
- **No HR / People & Culture** (owner's choice, 2026-12-15): "people and culture" and "people development" are in `exclude` (always dropped). General HR words (hr, recruiting, personalentwicklung…) are in `avoid`, so they're kept only when the title itself names data, AI or software ("HR Analytics").
- **Tech inside other jobs counts** (owner's request, 2026-12-15: don't lose tech jobs, nor non-tech jobs with technology in them). Two word lists:
  - `field` (strong): AI, data, software, also in French/Spanish/Italian/Dutch/Polish ("IA", "données", "logiciel", "informatique"…) and tools (Salesforce, Power Apps, VBA, APIs, digital twin, process mining…). A strong word also rescues a job in an `avoid` field.
  - `broad`: digital, tech/technology, e-commerce, SEO, CRM, simulation, modelling, optimization, automation, reporting, robotics, embedded, quantum… They count for `only_field` but do **not** rescue an `avoid` job, so "Production Technology Assembly" and "HR Digital Transformation" stay out.
  - Measured on one day of the `state` DB: 475 more student jobs in Europe pass (e.g. "Stage Ingénieur – Solutions IA", "Salesforce Center of Excellence", "Tech Advisory", "Quantum Compilation Intern"). To find new missing words, list the jobs `matches` drops and count their title words.
- **German compounds** (owner's report, 2026-12-16): AI and data hide inside longer words: Stammdatenmanagement, Geodaten, Sensordaten, Sprachmodelle, Multi-Agenten, "mit Künstlicher Intelligenz", "maschinelles Lernen". They're listed one by one in `field`; never use "*daten" (matches Kandidaten, Soldaten) or "daten*" (matches Datenschutz, a legal job).
- **Generic titles** (owner's request, 2026-12-16): a student job whose title names no field ("Werkstudent (m/w/d)", "Internship") and fails `only_field` gets its page opened once (`page_description`): the description from the page's schema.org `JobPosting` data, else its meta description. Menus and footers are never read, and sentences about data protection are dropped, because they name "data" and "software" on every page. At most `DESCRIPTION_PAGES_PER_RUN` = 30 pages per run. EURES gives the description in its results, so no page is opened there.
- **Part-time student jobs:** a title needs a student word; "studienbegleitend" counts. Plain "Teilzeit", "Aushilfe" or "Minijob" don't: in the data those were regular staff jobs ("Senior Data Architect, part-time"). The Agency is also searched for "Studentenjob", "Studentische Hilfskraft", "Studierende" and "Bachelorarbeit", which is how part-time jobs for students are often listed there. Descriptions are read only for generic titles (see above): opening every job would multiply requests.
- **A company's own name is not a field word:** "sap" is a field word, so every SAP title used to pass. `Filters.own_name` removes the name from the title before the field check.
- **Agency search words** (`tags`) count as a field match only when neither title nor occupation is in `avoid`.
- **Exclude** covers school or apprenticeship programmes and English false friends ("early stage", "stage manager", "student recruiter").
- **Locations:**
  - Countries, codes and big cities in Europe. The UK is deliberately out (not EU), and a job with no location is kept.
  - **Jobs listed without a location** (search pages such as Siemens/Avature, Fraunhofer, Leibniz): before alerting, a new matching job's own page is opened once and its location read, from schema.org `JobPosting` data or a visible "Location(s)/Standort/Arbeitsort/Einsatzort" label (scripts ignored). The location rule then applies, so a Siemens internship in "Costa Mesa - California - United States of America" (owner's report, 2026-12-15) is dropped. If the page names no place, the job is kept.
  - `outside` lists clearly non-European places (USA, India, China, the UK, US state codes, big US and Asian cities). A location that matches neither list, such as a small German town like "Weiterstadt" or "Schönaich", is **kept**. Missing a job is worse than one stray alert. This rule found Synapticon's 7 student jobs, which the old rule had hidden.
  - US/Brazil look-alikes are left out: Porto, Athens, Naples, Hanover, Florence, Braga, and `", de"` (Delaware). German "City, BY, DE" forms are listed explicitly instead.
  - `tests/test_jobwatcher.py::test_real_config_filters` checks the real config against about 80 example titles and locations. Run it after editing filters.

## Privacy

- **Personal data:** the repository is public. Never commit the ntfy topic, the owner's email addresses, the database, `current-student-jobs.csv` or logs; `.gitignore` covers the files.
- **Commit identity:** commits use the owner's GitHub "noreply" address, set in the repository's local git config.
- **Before committing:** search the staged files (`git grep --cached`) for the ntfy topic and the owner's email addresses, and make sure nothing turns up. Don't write those values into any file to do so; take them from the environment or ask the owner.

## Windows gotchas

- **Unicode:** print with `PYTHONIOENCODING=utf-8`, or Unicode job titles crash the console (the tool itself reconfigures stdout).
- **Shells:** Git Bash and PowerShell need different syntax. Paths like `/tmp` are not `C:/tmp`.

## Status and next steps (keep this section current)

**As of 2026-12-15 (evening):**

- **Companies** total 3,514 in the local config on 2026-12-16. The workflow excludes 39 paused Workday boards, leaving 3,475 before backoff, scheduling and retirement. The 114 additions since commit `14f613f` include 14 in the first batch and 100 in the second. The generated company list and public state will lag local edits until deployment.
- **SAP** is watched via `embedded` (75 student jobs in Europe at check time).
- **Workday batch:** Kion, Zeiss, GEA, Covestro, Evonik, Qiagen, Novartis, Brenntag, Volvo, John Deere, P&G, AstraZeneca and Swiss Re. It was being added through the 5 s Workday lane when this was written; check `config.toml` for which made it.
- **Harvests:** employer names from Agency postings over 90 days. Tech/AI/data postings gave 650 employers, all sectors with 3+ postings gave 438. They ran through `discover`, the careers-page probe and JOIN discovery. Many Mittelstand misses use rexx, coveto (asks for a login, 401) or umantis. A bug in `discover` guessed "storch-and" for "Storch GmbH & Co. KG" until 2026-12-15; those names and 1,560 employers never tried are being searched again.
- **Open leads** include Fresenius (hex-encoded search), Beiersdorf and Rohde & Schwarz (HTML, no locations), dm (sitemap), Google, Liebherr and DESY. Boehringer's RSS works, but its job pages load a bot check, so it's left out.
- **Runs:** cron-job.org starts them every 15 minutes (`USE_EXTERNAL_CRON = true`), shown on GitHub as started by the owner's account. The self-starting chain ended with run 22.
- **Giants (2026-12-15, night):** of 262 major employers (DAX, big European groups, US tech with European offices), 127 were watched; 19 more were added: SuccessFactors feeds (Ferrari, Nemetschek, Nestlé, Novo Nordisk, Schindler, Stada, Vestas, Volvo Cars, Vonovia), Ericsson (Eightfold), Red Bull, H&M, CD Projekt Red (SmartRecruiters), Prosus, Gen Digital (Ashby), and units of Thales, LVMH, Swisscom and Symrise. Name guesses on small boards often hit another company with the same short name (Allegro's board was a "we moved" notice, Jungheinrich's Greenhouse board is UK only, Revolut's Personio board isn't Revolut): check titles before adding. Still missing: Workday users (Nvidia, Intel, Salesforce, PayPal, Dell, HP, Philips, Shell, Logitech, Mastercard, Sartorius, Stryker), own systems (Google, Spotify, ASML, most French, Italian and Spanish groups), and sites that refuse us (Airbus, IBM, Microsoft, Telekom, Revolut 403).
- **Kaggle datasets (2026-12-16):** the owner supplied two batches of Kaggle downloads; about 1,520 companies came from them.
  - **What was used:**
    - Hiring leaderboards with careers-site links: 153 companies.
    - German companies with size, industry and website: 200+ staff, tech firms with 51+, and later 4,590 promising mid-size (51–200 staff) non-tech firms.
    - German fintech homepages; French companies with 50+ staff and a website.
    - Employer names from job-posting datasets.
  - **How:** websites went through homepage → careers link → `detect`; names went through `discover`. Every board passed `add-many`; boards that looked like another company with the same short name were dropped.
  - **Result:** the website finds gave 573 companies, the names 604, the mid-size firms 188 (2,307 watched afterwards). Workday finds wait in `workday-queue.txt`.
  - **Not used:** construction, hospitality, retail, law and similar mid-size firms (unlikely to post tech student jobs), the official register extract (no websites), a 156,000-company table that was mostly US and India, and files with personal data (a mailing list and a job-application sheet).
  - All Kaggle files were deleted after use.
- **Workday remains paused.** Later GitHub runs showed repeated 429s. Leave the queue alone and keep `--skip workday` for production checks and pruning. Do not rotate addresses or disguise clients.
- **Direct employer additions (2026-12-16)** brought in 12 Oracle boards, Dynatrace and the European Space Agency. The 14 feeds returned 1,224 listings in 14 requests without refusals. Telekom's main sitemap lists the search page but no individual vacancies. Keep its partial Eightfold coverage.
- **Oracle Recruiting** uses `type = "oracle"` with the full employer URL ending in `/hcmUI/CandidateExperience/en/sites/CX_1/jobs` (locale and site vary). For branded names like Honeywell, use the page's `data-sitenumber` as `site_number`. Detection handles both. The public search returns the newest 100, including secondary locations. The shared oraclecloud.com lane and the 21-day age guard apply. E.ON's Oracle board supplies titles, dates and places, so don't also import jobs.eon.com sitemap links.
- **Dynatrace** uses `type = "dynatrace"` and its careers/jobs/ URL. Its page posts one search to Coveo. Only numeric job links on that board are accepted. **ESA** uses the newest HTML internship results. Its robots.txt excludes /services/, including RSS.
- **Field keywords** already match across hyphens. Use `it` for IT-Anwendungsmanagement. The old `it-*` matched Italian and Italy too.
- **Pause switch:** create a file named `PAUSED` in the repository root to stop all runs (no checks, no next run); delete it and click "Run workflow" to resume.

### Codex handoff for Claude, 2026-12-16

- 19:46 UTC. Local employer research in progress. Starting from 3,414 configured boards including the 14 above. Using public employer pages and the existing config write lock. Please avoid overlapping live checks on the same sites. No Workday, production state, notifications, scheduled tasks, commits or pushes. The new source readers and config need to travel together when the owner chooses to deploy.
- 19:50 UTC. Found a 429 race in the GitHub runner path. A worker already waiting for its turn could send after another company in that lane received a 429. Added a second check in `http._wait_turn` and a regression test. Five rate-limit tests passed offline. Research is restricted to known board URLs with no automatic retries or redirect following. The Ashby API robots file returned 401, so no new Ashby boards were probed.
- 19:56 UTC. Added BSH Hausgeräte, Forschungszentrum Jülich and four EU Lever boards. BSH uses `bsh` for the German table (persist_lang=de), dates, stable numeric IDs and places, with a 10 s lane. Jülich uses `embedded` with `json_type = "Joboffer"` to read the Plone container's direct children and canonical @id links. Its effective dates are placeholders. Both use one list request per check. Included Pflichtpraktikant in the filter after finding a BSH AI internship. No production changes.
- 20:03 UTC. Deutsche Telekom IT Solutions Slovakia now reads the 25 job cards on its own /en/career page every 30 minutes. Keep the parent Eightfold board. The Slovak listing links to public jobs.smartrecruiters.com pages and includes REF codes. The separate api.smartrecruiters.com robots file disallows general clients. No new calls to that API. Review the existing 250 SmartRecruiters boards before a future deployment. No changes made to those boards.
- 20:12 UTC. 3,438 boards locally. Added SEW-EURODRIVE, Texas Instruments, American Express, Socomec, Coherent Switzerland, Arcadis, Oracle, Lazard, Schroders, Kaiko, Karl Lagerfeld and six Teamtailor feeds including Huawei Research Center Germany. New checks on these boards have 30-minute intervals. The Oracle reader skips missing titles so a null title at Hermès no longer breaks a whole page. Found a false geographic hit on US Malta, NY. Quantinuum left out pending clearer European listings.
- 20:16 UTC. Added SEB, IRCA Group, Bigblue and Safran.AI. At 3,442 configured boards, a socket-disabled smoke test ran three checks on the 42 additions since HEAD with in-memory SQLite, synthetic listings and a local notification stub. Silent first baseline, one new match per board, silent replay. At simultaneous first launch six new Teamtailor boards deferred within the existing 540 s budget. This is a scheduling estimate, not GitHub runtime evidence.
- 20:21 UTC. Brose student page and Liebherr Germany verified and added. Brose yields six job cards. Liebherr shows the first ten vacancies, including city.label and jobDetailPageUrl in the jobs array. It uses `embedded` every 15 minutes. No restricted backend paths used. Keep a manual link for older postings.
- 20:23 UTC. 3,452 boards after adding eight Teamtailor employers with one hourly request per board. Onlyfy job links return a locale redirect. Validating only HTTPS on the same host, with a gap between the original and localized requests. No scheduled tasks, state writes or notifications.
- 20:32 UTC. 3,466 boards locally after 14 Recruitee additions, all checked hourly. 141 offline tests and Ruff passed. Added unresolved board links and concrete failure reasons to NOT-WATCHED.md. The last batches are still being verified.
- 20:33 UTC. 3,476 boards after verifying ten Onlyfy employers, including Jungheinrich, Insta and Julius Blum. Two pages per board at most, once an hour. Sample localized job pages opened on the original host. Disy and Rubix Germany redirected a second time, so both remain manual.
- 20:37 UTC. 3,514 configured. Added 23 Personio boards (60 or 90 min), 13 Oracle boards (30 min), Opera and CM.com (60 min). All 100 additions in this second batch passed listing and sample-link checks. Counts by type are 23 Personio, 22 Oracle, 15 Teamtailor RSS, 15 Recruitee, 10 Lever, 10 Onlyfy, two embedded, two HTML and BSH. No broad live sweep. Remaining cases are in NOT-WATCHED.md.
- 20:42 UTC. Final offline check against HEAD 14f613f confirmed all original 3,400 company blocks unchanged and 114 unique additions, 100 of them in this session. With Workday excluded, 3,475 are eligible before scheduling. Synthetic four-hour schedule, assuming all on trial with no network delays, deferred 38 new boards at launch, then 12, then zero. Baseline, single notification and no-repeat checks passed with SQLite in memory. This does not prove live GitHub access. See build/jobwatcher-2026-12-16.html for 33 current samples and a directory of the 100 new boards. Local only, ignored by Git.
- 20:44 UTC. New Germany-focused research round starting from 3,514 boards. Checking direct company listings for student hiring in Berlin, Munich and other German regions. Local only. No changes to existing board definitions, Workday or production state.
- 20:51 UTC. Five Germany boards added through the config lock (Berlin and Munich). Walter360 returned HTTP 403 on its Recruitee offers endpoint. No retry, stopped the entire Recruitee batch and left the rest unverified. Continuing only on independent platforms.
- 21:04 UTC. Seven Teamtailor employers with German openings added, including EIT RawMaterials, encoway, Leyton Germany, TEAM LEWIS and Front Row Group. These are long-term leads. No current field matches in this batch. Berlin, Munich, Bremen, Düsseldorf and Hamburg represented. Jomigo left out because its sample was another company's position.
