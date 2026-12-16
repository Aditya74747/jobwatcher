# Companies jobwatcher doesn't watch, and why

These employers' jobs don't reach you automatically. The list is here so you can look for another way in yourself. Each section says why the companies in it are left out and what might work instead.

Updated 2026-12-16. **This file is yours to edit:** note what you find. If you find a page that lists a company's jobs in a form jobwatcher can read (see "How to add companies" in [AGENTS.md](AGENTS.md)), the company can be added. [CAREER-SITES.md](CAREER-SITES.md) has career pages filtered for student jobs, for checking by hand.

These options can help with gaps in coverage.

- **The companies' own job alerts.** For [Google Careers](https://support.google.com/googlecareers/answer/6095419?hl=en), sign in, search for internships by location, and add an alert at the bottom of the results. Daily is the fastest option. [Microsoft Careers](https://careers.microsoft.com/v2/global/en/transparency.html) also supports alerts through a signed-in profile. For employers using Workday, check each employer's own candidate account for an alert option. These subscriptions run separately from jobwatcher.
- **Phone delivery.** Use email notifications or [ntfy email publishing](https://docs.ntfy.sh/publish/#e-mail-publishing) with a separate private topic and a mail rule limited to job alerts. Forwarded email bypasses the project's filters and duplicate checks. Keep application messages, sign-in links and the production topic private.
- **Federal Employment Agency and EURES.** jobwatcher already reads both job portals, so any of these companies' jobs posted there do reach you.

## 1. Not allowed: the site forbids automated reading

The site's robots.txt (a file in which a site says what programs may read) or its terms of use say no, and jobwatcher respects that.

| Company | Careers page | What forbids it | Other ways in |
|---|---|---|---|
| Google | https://www.google.com/about/careers/applications/jobs/results/?location=Germany&employment_type=INTERN | robots.txt disallows the job search and job pages | Email alerts on the careers site |
| Meta | https://www.metacareers.com/jobs | robots.txt: no automated collection without written permission | Email alerts |
| Amazon | https://www.amazon.jobs/en/locations/germany | robots.txt disallows the whole site | Email alerts ("Job alerts" on amazon.jobs) |
| Spotify | https://www.lifeatspotify.com/jobs | robots.txt disallows its job API | Email alerts |
| Deutsche Telekom (main site) | https://careers.telekom.com/en/jobs | robots.txt disallows `/api`. Its sitemap only points to the search page. | Partial coverage through Eightfold and the [Slovak IT subsidiary](https://www.deutschetelekomitsolutions.sk/en/career). |
| T-Systems Iberia | https://www.t-systems.com/es/es/company/careers/your-entry/students-and-graduates | The page points to SmartRecruiters. Its [API robots file](https://api.smartrecruiters.com/robots.txt) disallows general automated readers. | Check the student page manually. |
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
| STIHL Germany | https://corporate.stihl.de/de/karriere/stellenangebote?search=Werkstudent | The German search page returned no job cards in the HTML. |
| Deutsche Telekom IT Solutions Hungary | https://www.deutschetelekomitsolutions.hu/en/open-positions/ | Dynamic search. Look for Gyakornok (intern). The group feed may cover some results. |
| Magyar Telekom | https://www.telekom.hu/karrier | The internship page loads positions separately. |
| Würth | https://www.wuerth.de/web/de/awkg/karriere/stellenangebote/stellenangebote.php | |
| OHB | https://www.ohb.de/karriere/studierende | The student information page did not expose a usable vacancy list. |
| Jenoptik | https://www.jenoptik.com/career | References SuccessFactors. No verified vacancy feed yet. |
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
| DESY | https://v22.desy.de/ | Check by hand. Its robots file restricts AI crawlers. Also see [IT student jobs](https://it.desy.de/wir_ueber_uns/studentenjobs/). |
| Netflix | https://explore.jobs.netflix.net/careers | Readable, but no student jobs in Europe, so not added |

## Direct boards awaiting verification (2026-12-16)

| Employer | Direct page | Why it was skipped |
|---|---|---|
| Veoneer Germany | https://veoneerde.teamtailor.com/jobs | Empty feed during verification |
| Quantinuum | https://jobs.eu.lever.co/quantinuum | The location filter mistook Malta, New York for Malta in Europe. No reliable European sample verified. |
| Cirrus Logic | https://jobs.eu.lever.co/cirrus | No confirmed EU/EEA or Swiss location in the current list |
| GeoComply | https://jobs.lever.co/geocomply-2 | No confirmed European sample in the 13 listings checked |
| INSIDE M2M | https://insidem2m.recruitee.com | The robots file redirected. The new host has not been checked. |
| Robotics and AI Institute | https://jobs.lever.co/rai | No open postings on this board during verification |
| RoX Health | https://roxhealth.recruitee.com/ | Both openings said remote without a country. Could not confirm European availability. |
| Netural | https://netural.recruitee.com/ | The employer's career.netural.com link host did not resolve locally. |
| FieldBuddy | https://fieldbuddy.recruitee.com/ | Job pages use career.fieldbuddy.com. Its robots file redirected, so the destination was left for manual verification. |
| FNZ Bank SE | https://fnz-bank-se.onlyfy.jobs/ | The job list returned 404. |
| Disy Informationssysteme | https://disy.onlyfy.jobs/ | The sample posting redirected again after its locale redirect. The final posting could not be verified. |
| Rubix Germany | https://rubix.onlyfy.jobs/ | The localized sample posting redirected again. Rubix France is monitored separately. |
| anacision | https://anacision.jobs.personio.de/ | The XML feed returned 404. |
| LivEye | https://liveye.jobs.personio.de/ | The XML feed returned 404. |
| Brayn.io | https://brayn.jobs.personio.de/ | The XML feed returned 404. |
| Entelios | https://entelios.jobs.personio.de/ | The XML feed returned 404. |
| elaboratum | https://elaboratum.jobs.personio.de/ | The XML feed returned 404. |
| ramblr.ai | https://ramblr.jobs.personio.com/ | The XML feed returned 404. |
| IFA Berlin | https://ifa-berlin.jobs.personio.com/ | The XML feed returned 404. |
| Amperecloud | https://jobs.amperecloud.com/ | The sample job on the employer's domain returned HTTP 307. The destination remains unverified. |

The Ashby API returned 401 on the robots file during research. These employer links came from public search results. No feed requests were made for them. The status of existing Ashby integrations is unchanged.

- Germany-focused leads include [Dataleap](https://jobs.ashbyhq.com/Dataleap), [Manex AI](https://jobs.ashbyhq.com/manex), [Thorit](https://jobs.ashbyhq.com/thorit), [comstruct](https://jobs.ashbyhq.com/comstruct), [Bettermile](https://jobs.ashbyhq.com/bettermile), [Hawk](https://jobs.ashbyhq.com/hawk), [Tools for Humanity](https://jobs.ashbyhq.com/Tools) and [Vertanical](https://jobs.ashbyhq.com/vertanical).
- Other European leads include [Sonio](https://jobs.ashbyhq.com/Sonio), [Arago](https://jobs.ashbyhq.com/arago), [Zefir](https://jobs.ashbyhq.com/zefir), [Laelaps AI](https://jobs.ashbyhq.com/laelaps) and [Kandou AI](https://jobs.ashbyhq.com/kandou-ai).

## 5. Universities whose job lists can't be read

| University | Notes |
|---|---|
| TU Dresden, LMU München, FAU Erlangen-Nürnberg | Their job lists load by script |
| Bonn, Saarland, Bochum (RUB), Göttingen, Paderborn, TU Hamburg, Würzburg, KIT, TUM | They list jobs by script or send students to Stellenwerk, which refuses automated visits |
| HWR Berlin, UdK Berlin, TH Brandenburg, HTWK Leipzig, EAH Jena, Dresden-concept | Their Stellenticket feeds kept answering 429 |
| HU Berlin | Its feed isn't valid XML |
| TUM job portal | https://portal.mytum.de/jobboerse (needs a login) |

## Germany city search, 16 December 2026

[Walter360](https://walter360gmbh.recruitee.com/) returned HTTP 403 on its listing feed. No retry was attempted. The rest of the Recruitee checks were cancelled for this search.

These employer pages remain **unverified** after that stop. There is no indication that they refused access individually. [Eight Advisory](https://8advisory.recruitee.com/), [UP42](https://up42gmbh.recruitee.com/), [share GmbH](https://share.recruitee.com/), [CCM Europe](https://ccmeurope.recruitee.com/), [Foodji](https://foodji.recruitee.com/), [MKH Greenergy Cert](https://mkh.recruitee.com/), [U-Need](https://uneedgmbh.recruitee.com/), [Cefetra Group](https://cefetragroup.recruitee.com/), [LOGEX](https://logex.recruitee.com/), [CAELISTIC Ulm](https://caelisticgroup.recruitee.com/), [Debitos](https://debitosgmbh.recruitee.com/), [TREUREAL](https://trp.recruitee.com/), [Ginmon](https://ginmon.recruitee.com/), [DTE Consult](https://dteconsultgmbh.recruitee.com/), [Digital Beat](https://digitalbeatgmbh.recruitee.com/), [epilot](https://epilot.recruitee.com/), [Intersnack Deutschland](https://intersnackdeutschlandse.recruitee.com/), [Wacom Europe](https://wacomeurope.recruitee.com/), [OnlineDialog](https://onlinedialog.recruitee.com/), [Elephant Digital](https://elephantdigital.recruitee.com/), [ARCUS Planung](https://arcus.recruitee.com/).

### Other German leads

[Impact Hub Berlin](https://impacthubberlin.teamtailor.com/jobs) and [Apex.AI](https://jobs.lever.co/apex-ai) had no listings on the checked feeds. [Jomigo](https://jomigo.teamtailor.com/jobs) advertised a role for a different employer, so direct company boards remain preferable.
