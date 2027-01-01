# Daily employer discovery and source backlog

Read [AGENTS.md](../../AGENTS.md) first. The review queue is independent of alerts. Discovery never edits a configuration file.

## How to review

1. Read NEW-EMPLOYERS.md on the state branch. Check the owner, European vacancies and whether the same jobs are already covered. The report shows at most 20 per section. The complete records are in discovery.json.
2. Review **all** lines in new-employers.txt before approving. To approve a subset, save just the approved lines in a local file and pass that file to add-many. To approve the whole reviewed file from a freshly fetched origin/state, run in Git Bash:

   ```bash
   git show origin/state:new-employers.txt > approved.txt && uv run jobwatcher add-many approved.txt
   ```

3. Review the config diff and follow the normal tests and privacy checks. The command performs the usual board and direct link verification. The first regular check silently records existing listings. Never enable notify_existing_on_first_run. No full-time phone alerts.

## Daily scan

[The workflow](../../.github/workflows/watch.yml) runs [daily_discovery.py](../../scripts/daily_discovery.py) after the normal state save. Skip rounds with less than 150 seconds available before minute 14. Cap the process at five minutes, reserve 75 seconds for slow responses and finish before the fallback. The optional update starts from the exact saved tree and uses a lease on that commit. If the branch changes, discard the update. Subsequent rounds carry the three files forward. [Discovery pauses](../../scripts/discovery_pauses.py) extend existing site deadlines before the next check.

[Discovery](../../src/jobwatcher/discovery.py) reads student names from 30 days of market entries. The optional `--include-fulltime` flag includes full-time names and is off in Actions. Counts use student filters. Skip recruiter names, watched aliases and entries in [NOT-WATCHED.md](../../NOT-WATCHED.md) and [CAREER-SITES.md](../../CAREER-SITES.md). Use the [career-ops registry](../../boards-germany-candidates.tsv) first, then one likely slug per Greenhouse, Ashby and Lever board. Do not guess Workable or use JOIN bulk, Google, or links from datasets.

- Up to 20 employers and 150 HTTP requests per UTC day, including robots, retries, redirects and owner checks. Use normal site gaps. A refusal stops that platform. Network errors, pauses and incomplete scans need a retry on another day. A clean negative waits 60 days even if the example has aged out of the market log.
- Ready requires a previously unwatched board, a European opening and either a verified matching company name or the same title and town. A contradictory owner overrides a title match. Keep ambiguous boards for manual review. A short address alone proves nothing.
- Preserve damaged state for review. A missing file starts a new queue. For a one-off local trial only, use `uv run --frozen python scripts/daily_discovery.py --trial` after fetching origin/state. It uses a temporary folder, ten names and at most 45 requests. Never schedule this on a PC.
- A robots.txt answered with 400, 401, 404 or 410 means no rules, as in `jobwatcher robots` (Ashby answers 401). In NOT-WATCHED.md, "**Name:** reason" excludes that employer and "**Reason:** Name, Name" the listed ones.
- A checkpoint before network requests and after each employer limits interrupted scans to one daily attempt. The workflow can regenerate both reports offline from the last complete checkpoint. An unfinished name stays eligible for a later day.
- The 30 December manual trial checked four registry leads in nine requests. Bela Living, cflox and IndieKidz matched by title and city. The time limit interrupted Shopwise. Nothing was added. Trial results are temporary.
- The first run on GitHub (31 December, 61 requests, no refusal) found the same three and Shopwise in 20 employers. Only cflox (Personio, 6 jobs, 1 student job) was added; the others are outside the wanted fields or unpaid. Many rounds leave under 150 spare seconds, so the daily run may start hours after midnight UTC.
- A manual search on 31 December (45 days of the market log, a career-ops web search, names tried on six platforms) covered about 120 names. Fifteen boards were added: Marquardt and Trench (Cornerstone), IGZ and FELSEN (Personio), CHAPTERS, WKV, U-ROB, nu estate and Blue Incite (JOIN), DGL and Universitätsklinikum Augsburg (softgarden), Budenheim, Losberger De Boer and Bochumer Verein (d.vinci), Sensmore (Ashby).
- Readable but left out because their student jobs are sales or marketing only: Actimi, toern, adric, Martinis, vitaservices, APM (softgarden). `elettronica` on Personio looks like sample data: every job link is a 404. The rexx sites found (iteratec, CONTACT Software, Böllhoff, DSC, Trans4mation, HOPPECKE and others) forbid script clients in robots.txt and the coveto sites answer 401, so neither is read. No readable board under their names: tracetronic, MB Energy.

## Employers from the published job files, 1 January 2027

The files of [Stapply](datasets.md) name employer, title, place and address of every job. Reading a few columns of 21 systems gave 168,000 German jobs in seconds. Each employer with a job that passes our student filter, and that we didn't watch, was read once with our own reader. Of 194 read, 138 were added and seven moved to a better list. Repeat this every few weeks; it costs one request per employer.

- **Added (most on SuccessFactors, 76):** SICK, EDAG, adesso SE, Pirelli, AGCO, Tchibo, valantic, Salzgitter, Provinzial, zeb, Giesecke+Devrient, flatexDEGIRO, W&W, KNDS, Everllence, MULTIVAC, Koenig & Bauer, Geberit, Arthrex, Vetter, Körber, Kistler, Capgemini and others. First check silent.
- **Moved:** Rohde & Schwarz (the old page listed only jobs outside Germany), GlobalFoundries (Workday to Eightfold), DATAGROUP (2 jobs to 160), Redcare Pharmacy (16 to 211), 1KOMMA5˚, BetterDoc, Epic Brands. The board called "adesso" is the Dutch one and stays.
- **Same title is not enough to call a gap:** MTU, msg, Liebherr and Deloitte looked uncovered only because their saved titles carry extra words. Look at the saved titles before replacing a list.
- **Left out:** boards with marketing or sales jobs only (Join's queue is full), LG CNS (403), EssilorLuxottica (sitemap over 25 MB), HUK-COBURG (refused before), Vodafone's old site opportunities.vodafone.com (looks like a leftover of jobs.vodafone.com), Bitburger Digital (no job list), Klinikum Nürnberg (robots.txt forbids all programs). Not built: Talentsoft (Framatome, Infraserv, Progroup, Grant Thornton) and Avature (UniCredit, Kienbaum, Berenberg).
- **SuccessFactors has two answers at `/sitemap.xml`:** a list of links, or a job feed with clean titles and places (AGCO, Tchibo, Ferrero; `sources._sf_feed`), up to 18 MB, so every 2 hours. All these sites share one queue at 4 s: new ones get `check_every_minutes = 60`.
- **Recruitee** takes `url` instead of `account` when an employer shows its jobs at its own address only. Such sites share Recruitee's queue.

## Source backlog

1. Expand direct German employer coverage on Greenhouse, SmartRecruiters and Recruitee. Compare vacancy IDs before adding a board.
2. Look for permitted university and research feeds for student IT, AI and data jobs.
3. Evaluate the candidates below for incremental coverage, ownership, access and publication dates. Leave unsupported sites manual.
4. Trace date provenance and precision to alerts and open-job exports. Preserve existing JSON fields. Greenhouse first_published, SmartRecruiters releasedDate and Recruitee published_at are already read. Ashby publishedAt is the last publication. Personio createdAt alone cannot prove publication. Check original employer datePosted where permitted. Distinguish day-only dates and first sightings from precise posting times. Never trust Google snippets or ingestion dates for job age.
5. Check reposts and older duplicates across sources. **Open question** — should an otherwise matching week-old job first seen today trigger an alert? No change to alert policy.

| Candidate | Priority | Check |
|---|---|---|
| [Münster Information Systems](https://www.wi.uni-muenster.de/de/karriere/jobangebote) | Very high | Wait at least ten seconds between requests. Attribute external jobs to the actual employer. |
| [TUM Community](https://jobportal.community.tum.de/feeds) | Very high | Compare with the [existing TUM feed](https://jobs.tum.de/stellen/feed.xml?lang=de). Skip login walls. |
| [Berlin Startup Jobs](https://berlinstartupjobs.com/) | High | Check for a permitted startup and internship feed. |
| [JOBWOCHE](https://www.jobwoche.de/jobs-abonnieren) | High | Compare national and regional RSS feeds for duplication and syndication dates. |
| [Jobtensor](https://jobtensor.com/) | High | Check for free IT feeds and original dates. |
| [Make it in Germany](https://www.make-it-in-germany.com/en/working-in-germany/job-listings) | Lowest | Robots excludes filtered search addresses. Likely duplicates Arbeitsagentur. Leave off. |

## Public feed review, 30 December 2026

Compared with 2,835 student listings from the 17:12 UTC state snapshot. These are counts from the public feeds sampled, not total website coverage. No candidate enabled. RSS pubDate alone is a portal date, not evidence of the original employer's posting time.

| Feed | Parsed | Additional student matches | Recommendation |
|---|---:|---:|---|
| [TUM Community](https://jobportal.community.tum.de/rss) | 71/71 | 20 | First choice. Use a dedicated parser. The [SAP thesis](https://jobportal.community.tum.de/show/334436) page confirms the portal date of 28 December, not the original hour. |
| [Münster Information Systems](https://www.wi.uni-muenster.de/career/job-offers/feed) | 6/6 | 0 | Recheck in term time. Review tutor titles and employer attribution. Ten-second minimum observed. |
| [Berlin Startup Jobs](https://berlinstartupjobs.com/feed/) | 12/12 | 0 | General feed is small. Check again for student coverage before adding it. |
| [JOBWOCHE national](https://www.jobwoche.de/rss) | 20/20 | 0 | Low priority. No evidence that regional feeds would justify hundreds of requests. |
| Jobtensor | Unknown | Unknown | HTTP 403 on the homepage. Stopped immediately. No verified feed or dates. |

All 71 TUM entries had four category fields in order — job type, advertiser, city and country. The generic RSS reader lost the location. Restoring it removed five on-site London roles from 26 filter matches. One of the 21 remaining matched LEA Partners by normalized title and employer despite different URLs. Of the 20 other titles, 16 were Ingenics Digital theses. Check topic relevance before alerting. Advertisers can be people, so verify employer attribution before including names in public reports. Compare again before enabling, including historical duplicates.
