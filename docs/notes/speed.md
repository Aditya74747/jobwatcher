# Speed of a round

Part of the notes for AI agents; start at [AGENTS.md](../../AGENTS.md). Newest facts win; correct a line here instead of adding a second one.

## Speed: what makes a round slow (keep rounds well under 10 minutes)

A round lasts as long as its **longest single-site queue**, because each site gets at most one request every 2 s (Workday: 15 s, shared by all Workday companies). The first full online run took 24 of its 25 minutes for these reasons, each now fixed:

- **617 requests to SmartRecruiters,** one search per word per company, all in one queue. SmartRecruiters is now downloaded once per board (100 jobs per request) and filtered locally. Don't add it back to `SEARCHABLE`.
- **Only 6 workers:** they sat waiting in the same queue while other sites idled. `max_parallel = 24`. More workers doesn't change per-site politeness.
- **Heavy search-based platforms every round:** Workday, Eightfold, Phenom and embedded cost one request per search word (and page) per company. `check_every_minutes = { workday = 60, eightfold = 30, phenom = 30, embedded = 30 }` checks them less often, using last-check times in the `checked` table, staggered on first check so they don't all come due in the same round. `check --all` forces everything.
- **Eightfold paging:** results are sorted newest first, so 2 pages per search are enough.
- **The daily health check re-downloaded everything:** it now runs `companies-md --verify --quick`, which opens the newest *saved* job link and the careers page per company, in parallel.
- **The daily health check must never break a run** (2026-12-16): at 939 companies it passed its 15-minute step limit. The date wasn't saved, so every run retried it: each run failed, took about 30 minutes, and every other cron start was cancelled. Its Workday link checks also earned a Workday 429 that rested 15+ Workday companies. Now the workflow writes the date first, and `--minutes 8` stops opening links after 8 minutes (the rest show "OK (not reached…)"). Workday links are never opened by it, and the careers page is skipped when a job link on the same site opened.
- **Time budget per site** (updated 2026-12-27). At 2,869 companies Greenhouse alone needed 671 checks per round (22 min at one request per 2 s). Keep the 9-minute limit per lane (`LANE_BUDGET_SECONDS`). `within_budget` reserves up to one sixth for the oldest due checks to prevent starvation. Then [priority_companies](../../config.toml), active boards and others are selected, oldest first within each group. Start selected priority boards first, cheap checks first. Minimum intervals, the quiet rule and all pauses still apply. The actual last successful response is saved separately from the randomized scheduling time. Daily health checks have 3 minutes in random order.
- **Hard stop per round** (2026-12-16): one round's check still took 20 minutes, because the per-site budget counts only the gaps between requests, not slow replies, timeouts or the extra location and description pages. Now no company check starts after 70% of the interval (`ROUND_LIMIT_SHARE`, 10½ min); the companies not started stay due and go first next round (counted under "Waiting for the next round"). Checks already running then may send requests for 90 s more (`ROUND_GRACE_SECONDS`); after that `http.request` raises `RoundOver` and the company waits for the next round without counting as a failure (a round still took 16 min before this, because EURES and Telekom send dozens of requests in a row). The location and description lookups in the main thread are exempt, or a new job could be saved without them and lost. `check --all` has no limit.
- **Personio and SmartRecruiters every 30 minutes** (2026-12-16): at 1,779 companies a round took 12.5 min; their queues (358 and 374 requests at one per 2 s) were each about 12 min. Companies checked less often than every round now get a random shift of up to a round on each check, so those all checked in the same round spread evenly (about half per round) instead of all coming due together.
- **Every search word costs requests** on every searched site, every round. Keep `search_terms` short; the title filter catches other words in the results. Eightfold gets its own shorter list (`search_terms_by_type`); Workday isn't searched.
- **SmartRecruiters lists postings newest first,** so only the newest 3 pages (300 postings) are read per board. Bosch alone used to take 51 requests per round.
- **Measured on 2026-12-15:**

  | Round | Time | Requests | Refusals |
  |---|---|---|---|
  | Before the fixes | 24 min | 2,263 | 16 |
  | Every heavy site due | 13.6 min | 1,743 | 0 |
  | Normal round | **5.7 min** | 1,165 | 0 |

  Measure again after big changes (see git history for the script idea: run `check_once` on a copy of the `state` DB with no notifiers).
