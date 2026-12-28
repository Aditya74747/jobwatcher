# Speed of a round

Part of the notes for AI agents; start at [AGENTS.md](../../AGENTS.md). Newest facts win; correct a line here instead of adding a second one.

## Speed: what makes a round slow (keep rounds well under 10 minutes)

A round lasts as long as its **longest single-site queue**, because each site gets at most one request every 2 s (Workday: 15 s, shared by all Workday companies). The first full online run took 24 of its 25 minutes for these reasons, each now fixed:

- **617 requests to SmartRecruiters,** one search per word per company, all in one queue. SmartRecruiters is now downloaded once per board (100 jobs per request) and filtered locally. Don't add it back to `SEARCHABLE`.
- **Only 6 workers:** they sat waiting in the same queue while other sites idled. `max_parallel = 24`. More workers doesn't change per-site politeness.
- **Heavy search-based platforms every round:** Workday, Eightfold, Phenom and embedded cost one request per search word (and page) per company. `check_every_minutes = { workday = 60, eightfold = 30, phenom = 30, embedded = 30 }` checks them less often, using last-check times in the `checked` table, staggered on first check so they don't all come due in the same round. `check --all` forces everything.
- **Eightfold paging:** results are sorted newest first, so 2 pages per search are enough.
- **Daily health check** (2026-12-28). The quick check looks up three recent jobs by exact configured company name. A case-insensitive lookup scanned the entire jobs index for every company. With 444,671 saved jobs the indexed lookup took about half a second for 6,000 boards in an offline test. Manual searches still ignore case. The three-minute link sample runs in random order and keeps Workday and manual links out. See [running.md](running.md) for publication and retry rules.
- **SmartRecruiters** (2026-12-28). Estimate a single search from the saved list size, one request per 100 jobs up to the reader's page limit. Empty boards still cost one request. Unknown sizes and multiple searches reserve up to two pages per search. Among similarly late boards in the same 30-minute band and activity group, check cheaper boards first. Reserved and priority boards are exempt. This only allocates time. The reader still uses the live posting count and the HTTP limits still apply.
- **Time budget per site** (updated 2026-12-28). At 2,869 companies Greenhouse alone needed 671 checks per round (22 min at one request per 2 s). Keep the 9-minute limit per lane (`LANE_BUDGET_SECONDS`). `within_budget` reserves one sixth for overdue boards, expanding to at most one third for boards waiting at least one hour beyond a normal round (75 minutes total). Rank eligible boards by time since actual success, falling back to last check for unknown boards. Individual intervals and random scheduling shifts decide eligibility. Subtracting individual intervals again in ranking delayed Personio boards with longer intervals in a 24-round simulation. Then [priority_companies](../../config.toml), active boards and others are selected, oldest first within each group. Start selected priority boards first, cheap checks first. Minimum intervals, the quiet rule and all pauses still apply. The actual last successful response is saved separately from the randomized scheduling time. Daily health checks have 3 minutes in random order.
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
