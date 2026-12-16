# Career sites to check by hand

jobwatcher checks the companies in [COMPANIES.md](COMPANIES.md) on its own. The sites below can't be read automatically, because they build their job lists in the browser with JavaScript or block automated visits, so check them yourself, for example once a day. **This file is yours to edit:** fix links, add companies, and note what you found.

Most of these sites have filters on the page. Set **location** (Germany, or a European country) and **job type** (Students / Werkstudent / Praktikum / Thesis / Internship), then bookmark the filtered page.

Why each company isn't watched, grouped by reason, is in [NOT-WATCHED.md](NOT-WATCHED.md).

Links checked on 2026-12-15. "Opens" means the page loaded. "Blocks bots" means it refused the automated check but opens normally in your browser.

## Large employers not watched automatically

These build their job lists with JavaScript, block automated visits, or use a system jobwatcher can't read yet.

| Company | Careers page | Checked | Notes |
|---|---|---|---|
| Deutsche Telekom | https://careers.telekom.com/en/jobs | opens | The local config covers Eightfold and Telekom IT Solutions Slovakia. Check the main search here for additional vacancies. |
| Bayer | https://career.bayer.com/de/jobs | blocks bots | |
| Boehringer Ingelheim | https://jobs.boehringer-ingelheim.com/ | | Its feed lists mostly US jobs; search "Working Student" in the browser |
| Fresenius (Kabi, FMC, Helios) | https://karriere.fresenius.de/ | opens | Also https://jobs.freseniusmedicalcare.com/ |
| Sartorius | https://www.sartorius.com/en/company/careers | | |
| Vattenfall | https://careers.vattenfall.com/de/de/ | | Page shows the newest ~10 jobs |
| Ørsted | https://orsted.com/en/careers/vacancies-list | | German student jobs exist (Norden-Norddeich) |
| Airbus | https://www.airbus.com/en/careers | opens | Hamburg, Bremen, Munich/Taufkirchen, Toulouse |
| Deutsche Bahn | https://db.jobs/ | opens | |
| Liebherr | https://www.liebherr.com/de-de/karriere/studierende-3364244 | opens | The watcher reads only the first 10 German search results. Check older vacancies here. |
| Freudenberg | https://jobs.freudenberg.com/freudenberg/ | blocks bots | |
| STIHL | https://career.stihl.com | | |
| Jungheinrich | https://www.jungheinrich.com/karriere | | The German Onlyfy board is monitored hourly, up to 20 postings. Check here for other divisions. |
| Trumpf | https://www.trumpf.com/de_DE/karriere/ | blocks bots | |
| Dräger | https://www.draeger.com/de_de/Careers | blocks bots | |
| Symrise | https://www.symrise.com/your-career/search-and-apply/ | blocks bots | |
| McKinsey | https://www.mckinsey.com/careers/search-jobs | blocks bots | German site https://karriere.mckinsey.de |
| Roland Berger | https://www.rolandberger.com/en/Join/All-Jobs/ | | |
| Otto Group | https://www.ottogroup.com/de/karriere | opens | |
| dm | https://www.dm-jobs.com/ | opens | |
| Puma | https://about.puma.com/en/careers/job-openings | opens | |
| Bertelsmann / RTL | https://createyourowncareer.com/students | | |
| 1&1 | https://www.1und1.net/karriere | | |
| Evonik, Zeiss, Covestro, Kion, GEA, Qiagen, Novartis, Brenntag | | | Workday checks are paused. Use the employer's own alert option where available. |

## Big international companies: Germany-filtered pages

| Company | Careers page | Checked | Notes |
|---|---|---|---|
| Amazon | https://www.amazon.jobs/en/locations/germany | opens | Also "Student programs" filter |
| Google | https://www.google.com/about/careers/applications/jobs/results/?location=Germany | opens | Add `&employment_type=INTERN` |
| Microsoft | https://jobs.careers.microsoft.com/global/en/search?lc=Germany | opens | Filter "Internship" |
| IBM | https://www.ibm.com/careers/search | opens | Filter country Germany, "Internship" |

## Research institutes (many HiWi and thesis jobs)

| Organisation | Careers page | Checked | Notes |
|---|---|---|---|
| Fraunhofer | watched automatically | | See COMPANIES.md |
| FZI Forschungszentrum Informatik | https://karriere.fzi.de/Jobs/1?lang=ger | first page watched | Look beyond the first ten posts for older thesis and HiWi openings in Karlsruhe. |
| DFKI | https://jobs.dfki.de/ausschreibungen.html | check manually | The page offers a Job-Alarm for saved criteria. |
| fortiss München | https://www.fortiss.org/karriere/stellenangebote | check manually | Look under Masterarbeit for machine learning, AI and network research. |
| Universität Duisburg-Essen | https://www.uni-due.de/stellenmarkt/werkstudenten.shtml | RSS watched | SHK and WHK postings can link directly to PDFs. |

## Other places to look

| Site | Link | Checked | Notes |
|---|---|---|---|
| TUM Jobportal | https://jobs.tum.de/stellen | RSS watched | The German feed covers public posts including HiWi jobs. Check other university channels separately for internal notices. |
| Stepstone | https://www.stepstone.de/jobs/werkstudent | opens | |
| Jobvalley | https://www.jobvalley.com/ | opens | |

## Your additions

Add companies here as you find them. Supported boards include Greenhouse, Lever, Ashby, Personio (.de and .com), SmartRecruiters, Recruitee and Workable. Check the site's rules and the notes in [NOT-WATCHED.md](NOT-WATCHED.md) before using the command below. Leave Workday paused.

```powershell
uv run jobwatcher add <careers page or job link> --name "Company"
```

| Company | Careers page | Notes |
|---|---|---|
| | | |
