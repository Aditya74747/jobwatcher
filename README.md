# jobwatcher

Get an alert within minutes of a company posting a new job on its careers page, so you can apply early.

jobwatcher checks the career pages you choose every few minutes. It remembers every job it has seen and alerts you only about new ones that match your keywords and locations. Alerts can go to:

- a **Windows pop-up**: click it to open the job;
- your **phone**, through the free [ntfy](https://ntfy.sh) app;
- **Telegram**;
- **email**.

This copy is set up for **student jobs in Germany and the rest of Europe**: Werkstudent, internship / Praktikum, thesis / Abschlussarbeit and HiWi positions, plus their names in other European languages (stage, stagiaire, tirocinio, prácticas, stagiair, staż, exjobb, harjoittelija…).

- [COMPANIES.md](COMPANIES.md) lists every company watched automatically, with a link to its careers page and live counts. Regenerate it with `uv run jobwatcher companies-md --verify`.
- [CAREER-SITES.md](CAREER-SITES.md) lists career sites to check by hand, because they can't be read automatically. Edit it freely.
- [company-names-germany.txt](company-names-germany.txt) is the list of employers that `discover` searches for. [companies-germany.txt](companies-germany.txt) holds the boards added by hand.

**Working on it with an AI assistant** (Claude Code, Codex, Gemini, Copilot…): open this folder in it. Everything it needs to know is in [AGENTS.md](AGENTS.md); a chatbot that can't open files gets that file pasted in.

## How it reads career pages

Most companies host their careers page on a hiring platform, and that platform also publishes the same jobs as data. jobwatcher reads that data, which is faster and more reliable than scraping the page, and it sees a job as soon as the job is published.

| Platform        | Used by, for example                   | Config                                          |
|-----------------|----------------------------------------|-------------------------------------------------|
| Greenhouse      | Celonis, N26, GetYourGuide             | `type = "greenhouse"`, `board = "NAME"`         |
| Lever           | Palantir                               | `type = "lever"`, `site = "NAME"`               |
| Ashby           | DeepL, Helsing, OpenAI                 | `type = "ashby"`, `board = "NAME"`              |
| Personio        | many German start-ups and SMEs         | `type = "personio"`, `account = "NAME"`         |
| Recruitee       |                                        | `type = "recruitee"`, `account = "NAME"`        |
| Workable        |                                        | `type = "workable"`, `account = "NAME"`         |
| SmartRecruiters | Bosch, Delivery Hero                   | `type = "smartrecruiters"`, `company = "NAME"`, `country = "de"` |
| Workday         | Deutsche Bank, DATEV, Accenture        | `type = "workday"`, `url = "https://NAME.wd3.myworkdayjobs.com/Site"` |
| Eightfold       | Infineon, Vodafone                     | `type = "eightfold"`, `url`, `domain`, `location = "Germany"` |
| Phenom          | DHL, Merck, Siemens Healthineers, PwC  | `type = "phenom"`, `url = "https://careers.NAME.com/global/en"` |
| RSS feeds       | SuccessFactors sites: Schaeffler, Claas, KPMG, Hensoldt | `type = "rss"`, `url = "https://HOST/services/rss/job/?keywords=({search})"` |
| Embedded JSON   | SAP                                    | `type = "embedded"`, `url` with `{search}`, `page_param = "page"` |
| Search pages    | Siemens (Avature), Fraunhofer (SuccessFactors) | `type = "html"`, `url` containing `{search}`, `link_pattern` |
| Any other page  |                                        | `type = "html"`, `url` (reads job links from the page) |

Give `add` a company's careers page and it works out the platform behind it.

## Setup

You need [uv](https://docs.astral.sh/uv/). It installs Python by itself.

```powershell
cd C:\Users\lenovo\Desktop\jobwatcher
uv run jobwatcher add https://www.company.com/careers --name "Company"   # one company
uv run jobwatcher add-many companies-germany.txt --report failed.txt      # a whole list
```

`add` and `add-many` read each company's jobs before adding it, so only boards that actually work end up in `config.toml`. `add-many` skips companies that are already there, so you can run it again after editing the list. Remove a company with `uv run jobwatcher remove "Company Name"`, or pause it with `enabled = false`.

A company whose site searches on its side can have its own `search` list, which replaces `[settings].search_terms` for it. That's useful for global employers, where English terms like "Intern" match jobs worldwide:

```toml
[[company]]
name = "Accenture"
type = "workday"
url = "https://accenture.wd103.myworkdayjobs.com/AccentureCareers"
search = ["Werkstudent", "Working Student", "Praktikum", "Abschlussarbeit", "Masterarbeit"]
```

### What gets an alert

In `config.toml`, `[filters]` decides which new jobs you hear about:

- `include`: the title must contain one of these words, e.g. `werkstud*`, `*praktikum*`, `intern`, `thesis`.
- `exclude`: never alert on these, e.g. `duales studium`, `ausbildung*`.
- `locations`: the location must mention one of these, e.g. Germany or a German city. Jobs with no location are kept, so nothing is missed.

Words match whole words, ignoring upper/lower case **and accents**: `munchen` matches "München", `practicas` matches "Prácticas", `stazysta` matches "Stażysta". So titles in any language and spelling are found. A `*` allows more letters at that end: `werkstud*` matches "Werkstudent:in" and "Werkstudierende"; `*praktikum*` matches "Pflichtpraktikum" and "Praktikumsstelle". Without a `*`, `intern` matches "Intern (m/w/d)" but not "International".

A company can have its own `include`, `exclude` or `locations`, which replace the global ones for that company.

`[settings].search_terms` are sent to sites that can search on their side (SmartRecruiters, Eightfold, Phenom, and search pages with `{search}`). Big employers then return only their student jobs instead of thousands of others, which keeps requests few and small.

### Finding more companies

```powershell
uv run jobwatcher discover company-names-germany.txt --out discovered.txt   # try each name on 7 platforms
uv run jobwatcher add-many discovered.txt --report failed.txt                # add the ones that work
uv run jobwatcher verify                                                     # check every company now
uv run jobwatcher companies-md --verify                                      # refresh COMPANIES.md
```

`discover` keeps a board only if it lists jobs in Europe. Before adding a company, `add-many` also opens one of its job links to confirm the jobs are really posted. `verify` runs the same checks on every company: its jobs load, some are in Europe, and a job link opens.

## Run it

```powershell
uv run jobwatcher watch          # check every 15 minutes, alert on new jobs (Ctrl+C to stop)
uv run jobwatcher check          # check once and exit
uv run jobwatcher list           # recently found jobs, newest first
uv run jobwatcher status         # companies, filters and alert channels
uv run jobwatcher test-notify    # send a test alert to every enabled channel
```

### Keep it running in the background

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
```

This creates a Windows scheduled task named **jobwatcher**. It runs hidden, starts each time you log in, restarts itself if it stops, and never runs twice at once. The log is written to `jobwatcher.log`. To remove it, run `scripts\uninstall-autostart.ps1`.

It runs only while your PC is on and awake. Windows sleep pauses it, and it carries on when the PC wakes up.

**The first check of a company is silent.** It saves the jobs already open and alerts only on jobs posted after that. To also get alerts for jobs already open, set `notify_existing_on_first_run = true`.

#### Reading freshness and repeat listings

Alerts and the student and full-time lists show **under 1 hour**, **under 6 hours**, **under 24 hours** or an older age. “Posted” refers to the source publication, “listed” to a job board and “first seen” to Job Watcher's discovery. A date without a reliable time stays at calendar-day precision. Edits and imports do not restart the clock.

The [Work in Germany index](https://github.com/ashishtiwari03/work-in-germany) includes selected Indeed, LinkedIn and Glassdoor listings. Job Watcher checks GitHub on each due round. The publisher refreshes less often, so these feeds can lag by hours. The old Indeed Germany source name preserves saved job IDs. Links are for manual use. The index checks 60 days of history for matching employer, title and town across portals. Repeats keep the earlier date without another alert. An undated first-check job shows when it was already listed. That date never makes it a fresh posting.

[Careerkit DACH](https://github.com/heynish/werkstudent-praktikum-jobs), [AI Jobs List](https://github.com/finalburner/ai-jobs-list) from [Level (jobsbylevel.com)](https://jobsbylevel.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), and [ATS Scrapers](https://github.com/kalil0321/ats-scrapers) supply additional listings. Job Watcher filters and merges their public data. It imports the last seven calendar days and only alerts on new matches dated within 24 hours, or today/yesterday UTC for dates without a time. See [coverage, source delays and safeguards](docs/notes/datasets.md).

`settings.priority_companies` starts selected employers early when due. Time limits, site pauses and longer intervals still apply. See the [round report](https://github.com/Aditya74747/jobwatcher/blob/state/README.md) for time since the last successful response.

#### Finding more companies

```powershell
uv run jobwatcher discover company-names-germany.txt --out discovered.txt   # try each name on 7 platforms
uv run jobwatcher add-many discovered.txt --report failed.txt                # add the ones that work
uv run jobwatcher verify                                                     # check every company now
uv run jobwatcher companies-md --verify                                      # refresh COMPANIES.md
```

`discover` keeps a board only if it lists jobs in Europe. Before adding a company, `add-many` also opens one of its job links to confirm the jobs are really posted. `verify` runs the same checks on every company: its jobs load, some are in Europe, and a job link opens.

## Run it on GitHub, even when your PC is off

[.github/workflows/watch.yml](.github/workflows/watch.yml) runs `jobwatcher check` on GitHub's servers about every 15 minutes and sends alerts to your phone through ntfy. There are no pop-ups there, because a server has no desktop.

1. Create a **public** repository on GitHub. Scheduled runs this often are free only in public repositories. Your code and company list will be visible; your ntfy topic will not.
2. In the repository, go to **Settings → Secrets and variables → Actions → New repository secret**. Add `JOBWATCHER_NTFY_TOPIC` with your topic name as the value.
3. Push this project to the repository's `main` branch.
4. Open the **Actions** tab, choose **jobwatcher → Run workflow** to run the first check now, and confirm that it ends green.

The list of jobs already seen is saved after every run in `jobwatcher.db`, on a separate branch named `state`. Push your local `jobwatcher.db` there once, so the cloud starts where your PC left off.

Good to know:

- **Runs without waiting (optional):** let cron-job.org start a run every 15 minutes so runs end right after their check; see [CRON-SETUP.md](CRON-SETUP.md).
- **Runs start themselves.** If GitHub's schedule doesn't fire, which happens on new repositories, each run starts the next one 15 minutes after it began. Start the chain once with **Run workflow**. It steps aside when scheduled runs appear and never queues a second run. To stop everything, use Actions → jobwatcher → Disable workflow.
- **Timing.** GitHub starts scheduled runs late when it's busy, sometimes by 10 to 30 minutes, so alerts can be a little slower than on your PC.
- **Only one place should send alerts.** Once the cloud works, turn off the PC task with `scripts\uninstall-autostart.ps1`, or you'll get every phone alert twice.
- **To change companies or filters,** edit `config.toml` and push. The next run uses it.
- **To pause,** go to Actions → jobwatcher → ⋯ → Disable workflow.

## Alerts on your phone

1. Install **ntfy** from the Play Store or App Store.
2. Subscribe to the topic written under `[notify.ntfy]` in `config.toml`. Anyone who knows the topic name can read your alerts, so keep it private.
3. Run `uv run jobwatcher test-notify` to check that it arrives.

**Backup by Telegram (optional).** ntfy sometimes refuses alerts from GitHub's shared servers. With a Telegram bot, those alerts arrive there instead, never in both: write to **@BotFather** in Telegram, send `/newbot`, then send your new bot any message. Save the bot's token as the repository secret `TELEGRAM_BOT_TOKEN` and your own chat number as `TELEGRAM_CHAT_ID`.

For Telegram or email, fill in those sections of `config.toml`. Passwords and tokens can be written as `"env:VARIABLE_NAME"`, so they're read from an environment variable and never stored in the file.

## Not getting blocked

jobwatcher is built to be a light, well-behaved visitor:

- **Per-site spacing.** At most one request every `request_gap_seconds` (2 s) to any one site, even when many companies share it, as all Greenhouse boards do.
- **Search instead of download.** Big employers are searched for student jobs instead of having their whole job list downloaded every round.
- **Backoff.** A site that fails is retried after 1, 3, 7, then up to 12 rounds, not every round. A site that answers "too many requests" (HTTP 429) is given the wait it asks for.
- **Interval.** The default is 15 minutes, with a little randomness. Going below 10 minutes gains little.
- **Public data only.** It reads the public job lists anyone can see, logs in nowhere and never applies for you.

## Good to know

- **Plain pages (`type = "html"`).** These work only when the page lists its jobs as ordinary links. If the jobs are loaded by JavaScript, open one job, look at its address, and add that platform's board instead, or a search page with `{search}`.
- **Your files.** `config.toml`, `jobwatcher.db` and `jobwatcher.log` are personal, and git ignores them.

## Development

```powershell
uv run pytest
```
