# Career sites to check by hand

jobwatcher checks the companies in [COMPANIES.md](COMPANIES.md) on its own. The sites below can't be read automatically, because they build their job lists in the browser with JavaScript or block automated visits, so check them yourself, for example once a day. **This file is yours to edit:** fix links, add companies, and note what you found.

Most of these sites have filters on the page. Set **location** (Germany, or a European country) and **job type** (Students / Werkstudent / Praktikum / Thesis / Internship), then bookmark the filtered page.

Links checked on 2026-12-15. "Opens" means the page loaded. "Blocks bots" means it refused the automated check but opens normally in your browser.

## Large employers not watched automatically

| Company | Careers page | Checked | Notes |
|---|---|---|---|
| SAP | https://jobs.sap.com/search/?q=Working+Student&locationsearch=Germany | opens | Many working-student jobs in Walldorf, Berlin and Munich |
| BMW Group | https://www.bmwgroup.jobs/de/de/jobs.html | timed out (try in browser) | Job pages live on https://jobs.bmwgroup.com/ (opens) |
| Mercedes-Benz | https://jobs.mercedes-benz.com/ | opens | Filter "Students" |
| Volkswagen Group (incl. Audi, Porsche, MAN, Cariad) | https://jobs.volkswagen-group.com/ | opens | Audi's own careers page is gone (404); Audi jobs are listed here |
| Porsche | https://jobs.porsche.com/ | opens | |
| Deutsche Telekom | https://www.telekom.com/en/careers/jobsearch | opens | |
| BASF | https://www.basf.com/global/de/careers/jobs | opens | |
| Bayer | https://career.bayer.com/de/jobs | blocks bots | |
| Siemens Energy | https://jobs.siemens-energy.com/ | opens | |
| Siemens Healthineers | https://jobs.siemens-healthineers.com/ | opens | |
| Continental | https://jobs.continental.com/ | opens | |
| Schaeffler | https://www.schaeffler.com/de/karriere/stellenangebote/ | blocks bots | |
| Airbus | https://www.airbus.com/en/careers | opens | Hamburg, Bremen, Munich/Taufkirchen, Toulouse |
| Lufthansa Group | https://www.lufthansagroup.careers/ | opens | |
| Deutsche Bahn | https://db.jobs/ | opens | |
| Commerzbank | https://jobs.commerzbank.com/ | opens | |
| Munich Re | https://www.munichre.com/de/karriere.html | opens | |
| Zalando | https://jobs.zalando.com/ | opens | |
| Lidl | https://jobs.lidl.de/ | opens | |
| Henkel | https://www.henkel.de/karriere/jobs-und-bewerbung | opens | |
| Beiersdorf | https://www.beiersdorf.de/karriere | opens | |
| Evonik | https://careers.evonik.com/en/careers/jobs.html | opens | Page shows only the newest 10 jobs |
| Puma | https://about.puma.com/en/careers/job-openings | opens | |
| Zeiss | https://www.zeiss.com/career/de/home.html | opens | |
| RWE | https://www.rwe.com/karriere/ | opens | |
| EnBW | https://www.enbw.com/karriere/ | opens | |
| Fresenius | https://karriere.fresenius.de/ | opens | |
| DZ Bank | https://karriere.dzbank.de/ | opens | |
| dm | https://www.dm-jobs.com/ | opens | |
| Telefónica Germany | https://www.telefonica.de/karriere.html | opens | |
| Otto Group | https://www.ottogroup.com/de/karriere | opens | |
| Trumpf | https://www.trumpf.com/de_DE/karriere/ | blocks bots | |
| Festo | https://www.festo.com/de/de/e/ueber-festo/karriere-id_5210/ | blocks bots | |
| Dräger | https://www.draeger.com/de_de/Careers | blocks bots | |
| KPMG Germany | https://kpmg.com/de/de/home/karriere.html | opens | |
| Deloitte Germany | https://www2.deloitte.com/de/de/careers.html | opens | |
| EY Germany | https://www.ey.com/de_de/careers | opens | |
| McKinsey | https://www.mckinsey.com/careers/search-jobs | blocks bots | |
| BCG | https://careers.bcg.com/ | opens | |

## Big international companies: Germany-filtered pages

| Company | Careers page | Checked | Notes |
|---|---|---|---|
| Amazon | https://www.amazon.jobs/en/locations/germany | opens | Also "Student programs" filter |
| Google | https://www.google.com/about/careers/applications/jobs/results/?location=Germany | opens | Add `&employment_type=INTERN` |
| Microsoft | https://jobs.careers.microsoft.com/global/en/search?lc=Germany | opens | Filter "Internship" |
| Apple | https://jobs.apple.com/de-de/search?location=germany-DEU | opens | "Students" team |
| IBM | https://www.ibm.com/careers/search | opens | Filter country Germany, "Internship" |

## Research institutes (many HiWi and thesis jobs)

| Organisation | Careers page | Checked | Notes |
|---|---|---|---|
| Fraunhofer | watched automatically | | See COMPANIES.md |
| Max Planck Society | https://www.mpg.de/stellenboerse | opens | Filter "Studentische Hilfskräfte" |
| Helmholtz Association | https://www.helmholtz.de/karriere/ | opens | Covers DLR, KIT, DESY, Jülich and more |
| Forschungszentrum Jülich | https://www.fz-juelich.de/de/karriere/stellenangebote | opens | |
| DLR | https://www.dlr.de/de/karriere | opens | |
| Leibniz Association | https://www.leibniz-gemeinschaft.de/karriere/stellenportal | opens | |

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
