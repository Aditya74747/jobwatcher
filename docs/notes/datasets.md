# Published job datasets

Read [AGENTS.md](../../AGENTS.md) first. Both searches share the readers in [indexes.py](../../src/jobwatcher/indexes.py). Only GitHub's raw file host and Stapply storage receive requests from these readers. Never follow a job link for page details, verification, diagnostics or market logging. People open the links themselves.

## Sources added 27 December 2026

| Config type | Source and usual publication schedule | Check when due | Reject after |
|---|---|---|---|
| `careerkit` | [Werkstudent Praktikum Jobs](https://github.com/heynish/werkstudent-praktikum-jobs) publishes [DACH roles](https://raw.githubusercontent.com/heynish/werkstudent-praktikum-jobs/main/jobs.json) daily | 120 min | 36 h |
| `level_index` | [AI Jobs List](https://github.com/finalburner/ai-jobs-list) rebuilds an AI selection hourly using data from [Level (jobsbylevel.com)](https://jobsbylevel.com/) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | 60 min | 8 h |
| `ats_index` | [ATS Scrapers](https://github.com/kalil0321/ats-scrapers) publishes [Stapply datasets](https://data.stapply.ai/) daily | 180 min per platform | 36 h |

These are check intervals. Source updates can lag. For comparison, [Work in Germany](https://github.com/ashishtiwari03/work-in-germany/actions/workflows/scrape.yml) targets every six hours. Its jobs file changed 39 times during 14–26 December 2026 in Berlin, with a median gap of 8.25 hours. Keep checking its small publication notice each round.

## Selection and dates

- Validate counts, timestamp order and vacancy links. Use the career listing date from Careerkit and Level. Their timestamps are labelled “listed”. Level can repeat an identical link in two tables, so count unique rows and resolve its month/day against the publication year. Do not assign a time of day. Preserve Level job links and give credit when sharing the filtered data.
- ATS Scrapers uses separate [manifest](https://storage.stapply.ai/jobs/v1/manifest.json) entries for Amazon, rexx, coveto, onapply, Breezy and BITE. A change to one platform's configuration starts only its own silent baseline. Skip unchanged versions. Fetch only the fixed per-platform Parquet path, at most 25 MB per file, validate length, checksum, schema and row count, then read selected columns in memory using PyArrow. No API key, browser, full export or dataset on disk.
- Take German rows and explicitly remote EU/EEA/Swiss rows, then apply the usual filters. Combine Amazon location variants. Exclude stale records, expired deadlines, missing posting dates and records fetched more than 48 hours ago. Midnight or unzoned timestamps are day-only. Never use a collection or edit time as a publication time. Google, Meta, Tesla, Pinpoint and TikTok samples lacked dates. Some Apple timestamps tracked collection time. These exports remain off.
- Ingest the latest seven UTC calendar days. Older rows up to 60 days supply duplicate evidence only. A silent first import, a changed ID for a known opening, or a late import must not alert. A timed listing must be at most 24 hours old. Day-only listings must be dated today or yesterday UTC. The existing capped-board retention and both searches' location and job filters still apply. The full-time list has no phone alerts.
- On 27 December the initial local check found 1,748 Careerkit rows, 255 distinct Level entries and five ATS files with 31,448 Amazon, 23,743 rexx, 32,910 coveto, 3,358 onapply and 42,698 Breezy rows worldwide. It yielded 21 student and 15 remote matches before merging with existing sources. All seven baselines were silent.

## Repository review on 27 December 2026

- [Careerkit](https://github.com/heynish/werkstudent-praktikum-jobs/tree/0cfb0c9dd2315b3f4c55f03a576ce0bc71058f6d) schedules a build at 05:00 UTC. For Greenhouse it can fall back to an edit timestamp. Treat this as a listing date. Its file can publish despite partial failures. Show the publisher's failure count even on unchanged checks. The reviewed file reported 50 of 238 sources failed, including all 36 Workday boards. This describes the publisher's coverage only.
- [Level](https://github.com/finalburner/ai-jobs-list/tree/d9e6b65ee7d46980139630ff09e5637e6168f1f7) schedules a build at minute 17 each hour. The timestamp rounds to the hour and stays unchanged when the list is identical. The eight-hour limit measures the age of the last published list. Decode Markdown escapes before matching. The publisher can shorten titles and locations.
- [ATS Scrapers](https://github.com/kalil0321/ats-scrapers/tree/d23561f8c8e1a1eff37652447814cf78bea5b7cc) was checked against 15 platform files from the 14:30 UTC manifest. BITE added two distinct student roles in a replay against saved openings. Of 21,166 worldwide rows, 20,632 were German and current in the export, 20,515 had dates and 1,039 fell in the seven-day window with no expired deadline. Require the 40-character hexadecimal ID to match the jobposting path and store it exactly as the direct BITE reader does. The export uses the employer's datePosted field.

Run [the offline integration tests](../../tests/test_published_indexes.py) before changing any of these rules.
