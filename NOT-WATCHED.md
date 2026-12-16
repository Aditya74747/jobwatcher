# Companies jobwatcher doesn't watch, and why

These employers' jobs don't reach you automatically. The list is here so you can look for another way in yourself. Each section says why the companies in it are left out and what might work instead.

Updated 2026-12-16. **This file is yours to edit:** note what you find. If you find a page that lists a company's jobs in a form jobwatcher can read (see "How to add companies" in [AGENTS.md](AGENTS.md)), the company can be added. [CAREER-SITES.md](CAREER-SITES.md) has career pages filtered for student jobs, for checking by hand.

Two free routes work for almost every company below:

- **The companies' own job alerts.** Most big employers let you subscribe to email alerts on their careers site (e.g. "Intern, Germany, Software"). This is allowed, because the company sends them to you. A Gmail filter can forward those emails to your ntfy topic's email address, so they reach your phone like jobwatcher's alerts.
- **Federal Employment Agency and EURES.** jobwatcher already reads both job portals, so any of these companies' jobs posted there do reach you.

## 1. Not allowed: the site forbids automated reading

The site's robots.txt (a file in which a site says what programs may read) or its terms of use say no, and jobwatcher respects that.

| Company | Careers page | What forbids it | Other ways in |
|---|---|---|---|
| Google | https://www.google.com/about/careers/applications/jobs/results/?location=Germany&employment_type=INTERN | robots.txt disallows the job search and job pages | Email alerts on the careers site |
| Meta | https://www.metacareers.com/jobs | robots.txt: no automated collection without written permission | Email alerts |
| Amazon | https://www.amazon.jobs/en/locations/germany | robots.txt disallows the whole site | Email alerts ("Job alerts" on amazon.jobs) |
| Spotify | https://www.lifeatspotify.com/jobs | robots.txt disallows its job API | Email alerts |
| Deutsche Telekom (main site) | https://careers.telekom.com/en/jobs | robots.txt disallows `/api`, where the jobs come from | Its second job site (telekom-growthhub.eightfold.ai) **is** watched, as "Deutsche Telekom", but lists only part of its jobs |
| ING | https://careers.ing.com/en/search-jobs | robots.txt disallows `/search-jobs/`; no sitemap | Email alerts |
| Companies on **rexx** systems (many German Mittelstand firms) | *(various)* | rexx's robots.txt disallows scripted clients | Their jobs often reach the Agency |

Big job boards (LinkedIn, Indeed, StepStone, XING, Glassdoor) and Stellenwerk also forbid automated reading in their terms. jobwatcher doesn't read them, not even for company names.

## 2. Refuses automated visits (403, 429 or a bot check)

| Company | Careers page | What happened | Notes |
|---|---|---|---|
| Microsoft | https://jobs.careers.microsoft.com/global/en/search?lc=Germany | Its job API answers "Please try again later" (429) | Email alerts |
| IBM | https://www.ibm.com/careers/search | Bot check | |
| Airbus | https://www.airbus.com/en/careers | Bot check; its jobs are on Workday (section 3) | |
| Bayer | https://career.bayer.com/de/jobs | 403; also on Workday | |
| Boehringer Ingelheim | https://jobs.boehringer-ingelheim.com/ | Its RSS feed works, but its job pages load a bot check | |
| Revolut | https://www.revolut.com/careers/ | 403 | |
| Trumpf | https://www.trumpf.com/de_DE/karriere/ | 403 | |
| Freudenberg | https://jobs.freudenberg.com/ | 403 | |
| Dräger | https://www.draeger.com/de_de/Careers | 403 | |
| Symrise (main site) | https://www.symrise.com/your-career/search-and-apply/ | 403 | "Symrise (France)" is watched |
| McKinsey | https://www.mckinsey.com/careers/search-jobs | Connection refused | German site: https://karriere.mckinsey.de |
| Bain | https://www.bain.com/careers/find-a-role/ | 403 | |
| Ceconomy (MediaMarkt, Saturn) | https://www.ceconomy.de/en/careers/ | 403 | |

## 3. On Workday: on hold

Workday refuses GitHub's servers with HTTP 429: only 2 of 39 Workday companies ever got through. So Workday checks are paused (owner's choice, 2026-12-16). Two free ideas:

- **A free cloud server as a GitHub runner.** It would have its own internet address. Oracle Cloud's "Always Free" tier is one option; it needs your sign-up.
- **These companies' email alerts.**

### In config.toml, paused (39)

| Company | Careers page |
|---|---|
| Accenture | https://accenture.wd103.myworkdayjobs.com/AccentureCareers |
| Amadeus | https://amadeus.wd502.myworkdayjobs.com/jobs |
| AstraZeneca | https://astrazeneca.wd3.myworkdayjobs.com/Careers |
| Bayer | https://bayer.wd103.myworkdayjobs.com/Bayer_External_Career_Site |
| BMI Group Deutschland | https://gafsgi.wd5.myworkdayjobs.com/BMIDE |
| Brenntag | https://brenntag.wd3.myworkdayjobs.com/brenntag_jobs |
| Carl Zeiss | https://zeissgroup.wd3.myworkdayjobs.com/External |
| Clarios | https://clarios.wd5.myworkdayjobs.com/clarioscareers |
| Cloudflight | https://cloudflight.wd103.myworkdayjobs.com/en-GB/external_career_site |
| CompuGroup Medical | https://cgm.wd3.myworkdayjobs.com/cgm |
| Covestro | https://covestro.wd3.myworkdayjobs.com/cov_external |
| DATEV | https://datev.wd3.myworkdayjobs.com/de-DE/Datev_Careers |
| Debeka | https://debeka.wd3.myworkdayjobs.com/de-DE/Karriere |
| Deutsche Bank | https://db.wd3.myworkdayjobs.com/DBWebsite |
| Evonik | https://evonik.wd3.myworkdayjobs.com/External_Careers |
| Evotec | https://evotecgroup.wd3.myworkdayjobs.com/en-US/Evotec_Career_Site |
| Fresenius Medical Care | https://freseniusmedicalcare.wd3.myworkdayjobs.com/fme |
| GEA | https://gea.wd3.myworkdayjobs.com/GEACareers |
| GOLDBECK | https://goldbeck.wd103.myworkdayjobs.com/goldbeck-jobs |
| Heidelberg Materials | https://heidelbergmaterials.wd3.myworkdayjobs.com/en-US/Global_HM_Career_Site |
| Mastercard | https://mastercard.wd1.myworkdayjobs.com/CorporateCareers |
| Merck KGaA | https://msd.wd5.myworkdayjobs.com/SearchJobs |
| Mister Spex | https://misterspex.wd103.myworkdayjobs.com/de-DE/Mister_Spex_Careers |
| Novartis | https://novartis.wd3.myworkdayjobs.com/Novartis_Careers |
| Plansee Group | https://myhr.wd3.myworkdayjobs.com/PlanseeGroup_Career |
| Postbank | https://db.wd3.myworkdayjobs.com/de-DE/PBWebsite |
| PTC | https://ptc.wd1.myworkdayjobs.com/PTC |
| Qiagen | https://qiagen.wd502.myworkdayjobs.com/QIAGEN |
| Rentschler Biopharma | https://rentschler.wd3.myworkdayjobs.com/Rentschler_Career |
| Santander | https://santander.wd3.myworkdayjobs.com/de-DE/SantanderCareers |
| Sartorius | https://sartorius.wd3.myworkdayjobs.com/sartoriuscareers |
| Slack | https://salesforce.wd12.myworkdayjobs.com/Slack |
| Stryker | https://stryker.wd1.myworkdayjobs.com/StrykerCareers |
| SUSE | https://suse.wd3.myworkdayjobs.com/Jobsatsuse |
| thyssenkrupp Steel | https://steeleurope.wd3.myworkdayjobs.com/Job_Board |
| Toyota | https://toyota.wd503.myworkdayjobs.com/TMNA |
| Valeo | https://valeo.wd3.myworkdayjobs.com/en-EN/valeo_jobs |
| Vossloh | https://vossloh.wd3.myworkdayjobs.com/Vossloh_External_Careers |
| Zeppelin | https://zeppelin.wd3.myworkdayjobs.com/de-DE/careers |

### Found, not yet added (85, from workday-queue.txt)

| Company | Careers page |
|---|---|
| Aareon | https://aareon.wd103.myworkdayjobs.com/de-DE/Aareon |
| Air Products GmbH | https://airproducts.wd5.myworkdayjobs.com/de-DE/AP0001 |
| AixConcept GmbH | https://harriscomputer.wd3.myworkdayjobs.com/de-DE/SIV |
| Alcoa Automotive Gmbh | https://alcoa.wd5.myworkdayjobs.com/en-US/Careers |
| ALTATEC GmbH | https://henryschein.wd1.myworkdayjobs.com/de-DE/External_Careers |
| Amor | https://amor.wd103.myworkdayjobs.com/de-DE/Amor_Careers |
| ARGES GmbH | https://novanta.wd5.myworkdayjobs.com/Novanta-Careers |
| ASID BONZ GmbH | https://medline.wd5.myworkdayjobs.com/Medline |
| Aspria Germany | https://davidlloyd.wd3.myworkdayjobs.com/de-DE/101 |
| Athora Germany | https://athora.wd3.myworkdayjobs.com/athora-careers |
| Aurelius Equity Opportunities SE & Co KGaA | https://aureliusinvest.wd3.myworkdayjobs.com/en-US/AURELIUS |
| Bavarian Nordic | https://bavariannordic.wd103.myworkdayjobs.com/en-US/BavarianNordic |
| BlackBerry | https://bb.wd3.myworkdayjobs.com/en-US/BlackBerry |
| Borr Drilling | https://borrdrilling.wd103.myworkdayjobs.com/Borr_Career_Site |
| Canadian Solar EMEA GmbH | https://canadiansolar.wd5.myworkdayjobs.com/CanadianSolar |
| Car Professional Management | https://ayvens.wd3.myworkdayjobs.com/AyvensCareers |
| Carglass® Germany | https://belron.wd3.myworkdayjobs.com/de-DE/Carglass_Deutschland |
| Carhartt WIP (Work In Progress) | https://carharttwip.wd103.myworkdayjobs.com/en-en |
| Carrier | https://carrier.wd5.myworkdayjobs.com/jobs |
| CC Pharma GmbH | https://tilray.wd3.myworkdayjobs.com/de-DE/Tilray |
| Children's Minnesota | https://ensemblehp.wd5.myworkdayjobs.com/en-US/EnsembleHealthPartnersCareers |
| Children’s Hospital of Philadelphia | https://chop.wd108.myworkdayjobs.com/CHOPExternalCareers |
| Concentrix Solar | https://cnx.wd1.myworkdayjobs.com/external_global |
| Creditreform | https://creditreform.wd103.myworkdayjobs.com/de-DE/Verband_Creditreform |
| dataline GmbH | https://selectlinegroup.wd103.myworkdayjobs.com/de-DE/Careers |
| Dbaudio | https://dbaudio.wd103.myworkdayjobs.com/en-US/dbaudiotechnik-careers-en |
| Diageo | https://diageo.wd3.myworkdayjobs.com/en-US/Diageo_Careers |
| Dr. Ellwanger & Kramm GmbH & Co. KG | https://ggwgroup.wd103.myworkdayjobs.com/de-DE/GGWGroup |
| DUAL Deutschland GmbH | https://hyperiongrp.wd3.myworkdayjobs.com/de-DE/Hyperion_External |
| EMBL Science Education & Public Engagement | https://embl.wd103.myworkdayjobs.com/EMBL |
| ESET DACH | https://eset.wd3.myworkdayjobs.com/en-US/ESET_External |
| Europcar Mobility Group | https://europcar.wd103.myworkdayjobs.com/en-GB/EuropcarCareerPage |
| EWE AG | https://ewe.wd116.myworkdayjobs.com/de-DE/EWE |
| Expedia Group | https://expedia.wd108.myworkdayjobs.com/en-US/search |
| FTI-Andersch | https://fticonsulting.wd108.myworkdayjobs.com/FTIConsultingCareers |
| Fugro Germany Land GmbH | https://fugro.wd3.myworkdayjobs.com/Careers |
| Fujifilm Europe | https://fujifilm.wd3.myworkdayjobs.com/Regional_External_Career |
| Fyber | https://digitalturbine.wd501.myworkdayjobs.com/Digital_Turbine_External_Careers |
| GE Vernova | https://gevernova.wd5.myworkdayjobs.com/Vernova_ExternalSite |
| GLP Deutschland | https://aresmgmt.wd1.myworkdayjobs.com/External |
| Greenberg Traurig Germany, LLP | https://gtlaw.wd1.myworkdayjobs.com/GTLAW |
| GROUPE MEAC S.A.S. | https://omya.wd3.myworkdayjobs.com/Omya |
| Hellmann Worldwide Logistics SE & Co. KG | https://hellmann.wd103.myworkdayjobs.com/en-US/hellmannexternaljobs |
| HiKOKI Power Tools Europe | https://metabo.wd3.myworkdayjobs.com/de-DE/kokicareers |
| Hitachi | https://hitachi.wd1.myworkdayjobs.com/hitachi |
| IFCO SYSTEMS | https://ifcosystems.wd3.myworkdayjobs.com/WorkingatIFCO |
| Immatics | https://immatics.wd3.myworkdayjobs.com/immatics_us |
| iPEK International GmbH | https://idexcorp.wd5.myworkdayjobs.com/en-US/iPEK |
| ista GmbH | https://ista.wd3.myworkdayjobs.com/en-US/ista |
| ITG GmbH Internationale Spedition + Logistik | https://lgigroup.wd3.myworkdayjobs.com/de-DE/LGI |
| JLL Workplace Strategy DACH | https://jll.wd1.myworkdayjobs.com/jllcareers |
| Kardex | https://kardex.wd103.myworkdayjobs.com/Kardex |
| KEREIS FRANCE | https://kereis.wd116.myworkdayjobs.com/fr-FR/Kereis |
| Kyriba DACH | https://kyriba.wd5.myworkdayjobs.com/Kyriba-Careers |
| Linde Material Handling Deutschland | https://kiongroup.wd3.myworkdayjobs.com/de-DE/KIONGroup |
| Marel TREIF Cutting | https://jbtm.wd108.myworkdayjobs.com/JBT_Marel_Career_Site |
| Mbda Careers | https://mbda.wd3.myworkdayjobs.com/MBDA-DE |
| medac GmbH | https://medac.wd103.myworkdayjobs.com/medac_group |
| MEDIFOX DAN | https://resmed.wd3.myworkdayjobs.com/en-US/Resmed_External_Careers |
| Moog Germany | https://moog.wd5.myworkdayjobs.com/de-DE/MOOG_External_Career_Site |
| mtu solutions | https://rollsroyce.wd3.myworkdayjobs.com/rrpowersystemsapprentice |
| Nike | https://nike.wd1.myworkdayjobs.com/nke |
| NorSea Wind | https://wilhelmsen.wd3.myworkdayjobs.com/Norsea_Norway |
| Palo Alto Networks DACH | https://paloaltonetworks.wd5.myworkdayjobs.com/en-US/panwexternalcareers |
| pro-micron GmbH | https://sandvik.wd3.myworkdayjobs.com/de-DE/sandvik-jobs |
| PROS Germany | https://pros.wd5.myworkdayjobs.com/PROS_Careers |
| PSG (Paris Saint-Germain) | https://parissaintgermain.wd3.myworkdayjobs.com/rejoigneznous |
| RACCORDS ET PLASTIQUES NICOLL | https://aliaxis.wd3.myworkdayjobs.com/Aliaxis_EMEA |
| riskmethods | https://sphera.wd1.myworkdayjobs.com/careers |
| Rite-Hite GmbH | https://ritehite.wd12.myworkdayjobs.com/RHH |
| Schwäbisch Media | https://svgruppe.wd103.myworkdayjobs.com/karriere |
| SCIENION | https://bico.wd103.myworkdayjobs.com/External |
| SevenCs GmbH | https://flir.wd1.myworkdayjobs.com/en-US/flircareers |
| Simons Voss | https://allegion.wd5.myworkdayjobs.com/de-DE/careers_SimonsVoss |
| SurTec Group | https://freudenberg.wd3.myworkdayjobs.com/freudenberg-group |
| TAKKT Group | https://takkt.wd3.myworkdayjobs.com/de-DE/TAKKT |
| Unify | https://mitel.wd3.myworkdayjobs.com/mitelcareers |
| UPM Biochemicals | https://upm.wd103.myworkdayjobs.com/Careers |
| Vantage Leuna GmbH | https://vantage.wd1.myworkdayjobs.com/Vantage_Careers |
| Vectron Systems AG | https://shift4payments.wd108.myworkdayjobs.com/Shift4_External_CareerSite |
| Viatris Germany GmbH | https://viatris.wd5.myworkdayjobs.com/External |
| VISHAY BCcomponents BEYSCHLAG GmbH | https://vishay.wd3.myworkdayjobs.com/en-US/VishayCareers |
| Vontobel | https://vontobel.wd3.myworkdayjobs.com/en-US/Vontobel_External_Career |
| Xylem Water Solutions Deutschland GmbH | https://xylem.wd5.myworkdayjobs.com/de-DE/xylem-careers |
| Zebra Enterprise Solutions GmbH | https://zebra.wd501.myworkdayjobs.com/en-US/Zebra_careers |

Also on Workday, but their addresses aren't confirmed yet: Nvidia, Intel, Salesforce, PayPal, Dell, HP, Shell, Logitech and Puma (its job ids, e.g. R44916, are Workday's).

## 4. Jobs load by script, from an address not found yet

These sites allow programs, but their job lists are built in the browser. They may become readable if you find the address the page loads its jobs from: open the browser's developer tools, go to the "Network" tab, and run a search on the page.

| Company | Careers page | Notes |
|---|---|---|
| ASML | https://www.asml.com/en/careers/find-your-job | robots.txt disallows the filter parameters (`?job_country=`…), so a plain list or search is needed |
| Dynatrace | https://www.dynatrace.com/careers/jobs/ | Not on SmartRecruiters |
| E.ON | https://jobs.eon.com/ | |
| Liebherr | https://www.liebherr.com/de-de/karriere/studierende-3364244 | |
| STIHL | https://career.stihl.com | |
| Jungheinrich | https://www.jungheinrich.com/karriere | Its Greenhouse board is UK only |
| Dürr | https://durr.com/en/career/students | |
| BSH Hausgeräte | https://www.bsh-group.com/careers | |
| Würth | https://www.wuerth.de/web/de/awkg/karriere/stellenangebote/stellenangebote.php | |
| Hapag-Lloyd | https://www.hapag-lloyd.com/en/careers | |
| OHB | https://www.ohb.de/de/karriere | |
| Jenoptik | https://www.jenoptik.com/career | |
| Brose | https://www.brose.com/de-en/career/ | |
| Eberspächer | https://www.eberspaecher.com/en/career | |
| Siltronic | https://www.siltronic.com/en/careers | |
| Cancom | https://www.cancom.com/karriere | |
| msg | https://www.msg.group/karriere | |
| Hella (Forvia) | https://www.forvia.com/en/careers | |
| Ørsted | https://orsted.com/en/careers/vacancies-list | |
| Otto Group | https://www.ottogroup.com/de/karriere | |
| dm | https://www.dm-jobs.com/ | A sitemap may list its jobs |
| 1&1 | https://www.1und1.net/karriere | |
| Talanx | https://careers.hdi.group/ | "HDI" is watched |
| DESY | https://www.desy.de/career | Many HiWi and thesis jobs |
| Forschungszentrum Jülich | https://www.fz-juelich.de/de/karriere/stellenangebote | Many HiWi and thesis jobs |
| Netflix | https://explore.jobs.netflix.net/careers | Readable, but no student jobs in Europe, so not added |

## 5. Universities whose job lists can't be read

| University | Notes |
|---|---|
| TU Dresden, LMU München, FAU Erlangen-Nürnberg | Their job lists load by script |
| Bonn, Saarland, Bochum (RUB), Göttingen, Paderborn, TU Hamburg, Würzburg, KIT, TUM | They list jobs by script or send students to Stellenwerk, which refuses automated visits |
| HWR Berlin, UdK Berlin, TH Brandenburg, HTWK Leipzig, EAH Jena, Dresden-concept | Their Stellenticket feeds kept answering 429 |
| HU Berlin | Its feed isn't valid XML |
| TUM job portal | https://portal.mytum.de/jobboerse (needs a login) |
