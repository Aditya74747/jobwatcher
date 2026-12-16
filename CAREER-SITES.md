# Career sites to check by hand

jobwatcher checks the companies in [COMPANIES.md](COMPANIES.md) on its own. The sites below can't be read automatically, because they build their job lists in the browser with JavaScript or block automated visits, so check them yourself, for example once a day. **This file is yours to edit:** fix links, add companies, and note what you found.

Most of these sites have filters on the page. Set **location** (Germany, or a European country) and **job type** (Students / Werkstudent / Praktikum / Thesis / Internship), then bookmark the filtered page.

Why each company isn't watched, grouped by reason, is in [NOT-WATCHED.md](NOT-WATCHED.md).

Links checked on 2026-12-15. "Opens" means the page loaded. "Blocks bots" means it refused the automated check but opens normally in your browser.

## Large employers not watched automatically

These build their job lists with JavaScript, block automated visits, or use a system jobwatcher can't read yet.

| Company | Careers page | Checked | Notes |
|---|---|---|---|
| Deutsche Telekom | https://www.telekom.com/en/careers/jobsearch | opens | Partly watched since 2026-12-16 (its Eightfold site); the main site's jobs aren't |
| Bayer | https://career.bayer.com/de/jobs | blocks bots | |
| Boehringer Ingelheim | https://jobs.boehringer-ingelheim.com/ | | Its feed lists mostly US jobs; search "Working Student" in the browser |
| Fresenius (Kabi, FMC, Helios) | https://karriere.fresenius.de/ | opens | Also https://jobs.freseniusmedicalcare.com/ |
| Sartorius | https://www.sartorius.com/en/company/careers | | |
| E.ON | https://jobs.eon.com/ | opens | |
| Vattenfall | https://careers.vattenfall.com/de/de/ | | Page shows the newest ~10 jobs |
| Ørsted | https://orsted.com/en/careers/vacancies-list | | German student jobs exist (Norden-Norddeich) |
| Airbus | https://www.airbus.com/en/careers | opens | Hamburg, Bremen, Munich/Taufkirchen, Toulouse |
| Deutsche Bahn | https://db.jobs/ | opens | |
| Liebherr | https://www.liebherr.com/de-de/karriere/studierende-3364244 | | Students page |
| Freudenberg | https://jobs.freudenberg.com/freudenberg/ | blocks bots | |
| STIHL | https://career.stihl.com | | |
| BSH Hausgeräte | https://www.bsh-group.com/careers | | |
| Jungheinrich | https://www.jungheinrich.com/karriere | | |
| Dürr | https://durr.com/en/career/students | | |
| Trumpf | https://www.trumpf.com/de_DE/karriere/ | blocks bots | |
| Dräger | https://www.draeger.com/de_de/Careers | blocks bots | |
| Symrise | https://www.symrise.com/your-career/search-and-apply/ | blocks bots | |
| Talanx / HDI | https://careers.hdi.group/ | | |
| McKinsey | https://www.mckinsey.com/careers/search-jobs | blocks bots | German site https://karriere.mckinsey.de |
| Roland Berger | https://www.rolandberger.com/en/Join/All-Jobs/ | | |
| Otto Group | https://www.ottogroup.com/de/karriere | opens | |
| dm | https://www.dm-jobs.com/ | opens | |
| Puma | https://about.puma.com/en/careers/job-openings | opens | |
| Bertelsmann / RTL | https://createyourowncareer.com/students | | |
| 1&1 | https://www.1und1.net/karriere | | |
| Evonik, Zeiss, Covestro, Kion, GEA, Qiagen, Novartis, Brenntag | | | Workday boards found; to be added once Workday's rate limit has cooled down |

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
| Forschungszentrum Jülich | https://www.fz-juelich.de/de/karriere/stellenangebote | opens | |

## Other places to look

| Site | Link | Checked | Notes |
|---|---|---|---|
| TUM job portal | https://portal.mytum.de/jobboerse | opens | Your university's portal is often the best source of HiWi jobs |
| Stepstone | https://www.stepstone.de/jobs/werkstudent | opens | |
| Jobvalley | https://www.jobvalley.com/ | opens | |

## Your additions

Add companies here as you find them. If a company's job links start with `boards.greenhouse.io`, `jobs.lever.co`, `jobs.ashbyhq.com`, `*.jobs.personio.de`, `jobs.smartrecruiters.com`, `*.recruitee.com`, `apply.workable.com` or `*.myworkdayjobs.com`, it can be watched automatically:

```powershell
uv run jobwatcher add <careers page or job link> --name "Company"
```

| Company | Careers page | Notes |
|---|---|---|
| | | |
