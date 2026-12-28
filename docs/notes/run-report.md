# The run report

Part of the notes for AI agents; start at [AGENTS.md](../../AGENTS.md). Newest facts win; correct a line here instead of adding a second one.

## Complete, incomplete, failed: what the run report checks (2026-12-25)

- **Priority checks** (27 December 2026). See how many priority boards were due and deferred. The minutes shown are since the last usable response, including incomplete lists and unchanged snapshots. Missing entries have no recorded success since tracking began. Resting boards are split between site pauses and company cooldowns.
- **Three results per source:** failed (no usable answer), incomplete (with the reason) or complete. A reader notes what it noticed with `_gap(reason)`, `_newest(ids)` and `_left_out()` in `sources.py`; `fetch_jobs` returns them on its list (`JobList`), `watcher.list_gaps` judges them. Use them in a new reader wherever it stops at a page limit or skips an entry.
- **Lists that show only their newest jobs** are complete as long as they reach down to a job we know. If all of them are new, there may be more below: incomplete. A cap alone is no gap.
- **Without titles or places:** more than half the jobs without a title is always named. Without a place it is named on the first check, later only if the saved jobs have places (the site has changed): 56 boards never name places in their lists.
- **Where the new jobs went:** every new job gets one reason per search in `judge` (`went`): alerted, held back and why, or the filter that dropped it (`Filters.dropped_by`). A new rule that drops jobs must write its reason there. A job without one is reported as "Lost without a reason": that is a bug.
- **A pause of more than 3 rounds** (45 minutes) since the last round is named (table `last_round`).
- **Old jobs on a new board** get no alert, but always the page of open jobs. An old job that moves into view later stays there too (until 2026-12-25 it was marked as not fitting). Generic titles of a first check ("Werkstudent (m/w/d)") are judged by their own pages after the round's checks: at most 10 pages a round (`read_first_check_pages`), 5 tries each, never Workday, never an alert. `open_jobs.wanted` below 0 means "page still to be read".
- **A job's page must be that job's** (`sources._job_page`): if its address leads to a list, the start page, a login or an error page, or if it describes several jobs, it gives no place, date or description. The number or name in the address decides; another site showing one job (the platform behind a careers page) counts.
- **All places of a job** (every reader checked): fixed were Phenom, Workable, SuccessFactors pages, XML exports and forum posts (all places in the first line). Only one place to be had: Greenhouse (free text, often several), SmartRecruiters (one posting per place), JOIN, onlyfy, Arbeitnow, Jibe, and Workday, whose link names the main place only. A Workday job with its main place outside Europe and a second one in Germany is therefore missed.

- **Waiting by site** (28 December 2026). The run report groups deferred boards by shared request queue, including checks stopped by the round deadline. The longest wait uses actual successful responses. Boards without a recorded success appear separately in the last column.
