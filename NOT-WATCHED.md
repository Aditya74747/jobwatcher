# Companies jobwatcher doesn't watch, and why

These employers lack full direct coverage. Some openings reach the watcher through a parent company or another public list. The tables record gaps and why each direct site was left out.

Updated 2026-12-27. **This file is yours to edit:** note what you find. If you find a page that lists a company's jobs in a form jobwatcher can read (see "How to add companies" in [AGENTS.md](AGENTS.md)), the company can be added. [CAREER-SITES.md](CAREER-SITES.md) has career pages filtered for student jobs, for checking by hand.

On 27 December, [26 boards](docs/notes/adding-employers.md#direct-boards-reviewed-on-27-december-2026) and [ten more technology boards](docs/notes/adding-employers.md#ten-more-technology-boards-on-27-december-2026) joined both searches. The latter include United Internet (1&1 and GMX) and HELLA. FlixBus is covered by Flix. All 15 former Workday queue addresses are now configured.

[Thirteen additional boards](docs/notes/adding-employers.md#thirteen-boards-and-a-github-tracker-on-27-december-2026) are now active. Encavis lists some Asset Ocean jobs. TravelPerk is already tracked as Perk. The [European internship tracker](https://github.com/Emjumaev/FAANG-2027-Internships-Tracker-Europe) supplies some Amazon, IBM, Meta and Microsoft roles indirectly. Their direct sites remain off.

Indirect German listings from Indeed, LinkedIn and Glassdoor share one GitHub snapshot. StepStone, XING and Google Jobs still lack a verified free general feed. Public jobs from [Karriere.NRW](https://karriere.nrw/), Deutsche Bundesbank and Hamburg are checked separately. The portals below remain gaps.

[Published datasets](docs/notes/datasets.md) add partial coverage of Amazon, rexx, coveto, onapply, Breezy, BITE, Careerkit and Level. A named employer below may appear in an index without direct monitoring. The rules for visiting its own site still apply.

These options can help with gaps in coverage.

- **The companies' own job alerts.** For [Google Careers](https://support.google.com/googlecareers/answer/6095419?hl=en), sign in, search for internships by location, and add an alert at the bottom of the results. Daily is the fastest option. [Microsoft Careers](https://careers.microsoft.com/v2/global/en/transparency.html) also supports alerts through a signed-in profile. For employers using Workday, check each employer's own candidate account for an alert option. These subscriptions run separately from jobwatcher.
- **Phone delivery.** Use email notifications or [ntfy email publishing](https://docs.ntfy.sh/publish/#e-mail-publishing) with a separate private topic and a mail rule limited to job alerts. Forwarded email bypasses the project's filters and duplicate checks. Keep application messages, sign-in links and the production topic private.
- **Federal Employment Agency and EURES.** jobwatcher already reads both job portals, so any of these companies' jobs posted there do reach you.

> **Most of these offer email job alerts.** [EMAIL-ALERTS.md](EMAIL-ALERTS.md) shows how to forward them from Gmail to your phone through ntfy.

## 1. Not allowed: the site forbids automated reading

The site's robots.txt (a file in which a site says what programs may read) or its terms of use say no, and jobwatcher respects that.

| Company | Careers page | What forbids it | Other ways in |
|---|---|---|---|
| H&M's own site | https://career.hm.com | Answers 403, robots.txt too (2026-12-25) | H&M's SmartRecruiters board is watched |
| Voith | https://jobs.voith.com | robots.txt disallows `/services/`, where its feed and its search page get the jobs; no sitemap. Switched off on 2026-12-25 | Email alerts on its career site; its jobs often reach the Agency |
| Meta | https://www.metacareers.com/jobs | robots.txt: no automated collection without written permission | Email alerts |
| Amazon | https://www.amazon.jobs/en/locations/germany | robots.txt disallows the whole site | Email alerts ("Job alerts" on amazon.jobs) |
| Spotify | https://www.lifeatspotify.com/jobs | robots.txt disallows its job API | Email alerts |
| Deutsche Telekom (main site) | https://careers.telekom.com/en/jobs | robots.txt disallows `/api`. Its sitemap only points to the search page. | Partial coverage through Eightfold and the [Slovak IT subsidiary](https://www.deutschetelekomitsolutions.sk/en/career). |
| T-Systems Iberia | https://www.t-systems.com/es/es/company/careers/your-entry/students-and-graduates | The page points to SmartRecruiters. Its [API robots file](https://api.smartrecruiters.com/robots.txt) disallows general automated readers. | Check the student page manually. |
| ING | https://careers.ing.com/en/search-jobs | robots.txt disallows `/search-jobs/`; no sitemap | Workday board is watched |
| Companies on **rexx** systems (many German Mittelstand firms) | *(various)* | rexx's robots.txt disallows scripted clients | Their jobs often reach the Agency |

Big job boards (StepStone, Glassdoor) and Stellenwerk also forbid automated reading in their terms. jobwatcher doesn't read them, not even for company names.

## 2. Refuses automated visits (403, 429 or a bot check)

| Company | Careers page | What happened | Notes |
|---|---|---|---|
| Microsoft | https://jobs.careers.microsoft.com/global/en/search?lc=Germany | Its job API answers "Please try again later" (429) | Email alerts |
| IBM | https://www.ibm.com/careers/search | Bot check | |
| Boehringer Ingelheim | https://jobs.boehringer-ingelheim.com/ | Its RSS feed works, but its job pages load a bot check | |
| Revolut | https://www.revolut.com/careers/ | 403 | |
| Trumpf | https://www.trumpf.com/de_DE/karriere/ | 403 | |
| Freudenberg | https://jobs.freudenberg.com/ | 403 | |
| Dräger | https://www.draeger.com/de_de/Careers | 403 | |
| Symrise (main site) | https://www.symrise.com/your-career/search-and-apply/ | 403 | "Symrise (France)" is watched |
| McKinsey | https://www.mckinsey.com/careers/search-jobs | Connection refused | German site: https://karriere.mckinsey.de |
| Bain | https://www.bain.com/careers/find-a-role/ | 403 | |
| Ceconomy (MediaMarkt, Saturn) | https://www.ceconomy.de/en/careers/ | 403 | |

## 3. Workday

Workday career sites are watched again since 2026-12-16, read from the sitemap each site's robots.txt names (Workday's job API refuses automated readers). These are still missing:

| Company | Why |
|---|---|
| PayPal | The published Workday jobs sitemap returned 429 on 27 December. The shared Workday checks stopped immediately. Leave it out. |
| Dell, Puma | Dell’s historical Workday site is unverified. No check after the PayPal refusal. Puma’s board is still unidentified. |

## 4. Jobs load by script, from an address not found yet

These sites allow programs, but their job lists are built in the browser. They may become readable if you find the address the page loads its jobs from: open the browser's developer tools, go to the "Network" tab, and run a search on the page.

| Company | Careers page | Notes |
|---|---|---|
| ASML outside Berlin | https://www.asml.com/en/careers/find-your-job | ASML Berlin is watched via its permitted Workday sitemap. The other restricted sites and filter URLs remain excluded. |
| Deutsche Telekom IT Solutions Hungary | https://www.deutschetelekomitsolutions.hu/en/open-positions/ | Dynamic search. Look for Gyakornok (intern). The group feed may cover some results. |
| Magyar Telekom | https://www.telekom.hu/karrier | The internship page loads positions separately. |
| Würth | https://www.wuerth.de/web/de/awkg/karriere/stellenangebote/stellenangebote.php | |
| Eberspächer | https://www.eberspaecher-career.com/de/jobboerse | No job links in the initial list. The German sitemap returned HTTP 500. |
| Ørsted | https://orsted.com/en/careers/vacancies-list | |
| Otto Group | https://www.ottogroup.com/de/karriere/jobs/ | Neither the group sitemap nor OTTO’s public search HTML contained vacancy links. |
| DESY | https://v22.desy.de/ | The Helmholtz XML export covers some roles. Check the separate student page by hand. Its robots file restricts AI crawlers. Also see [IT student jobs](https://it.desy.de/wir_ueber_uns/studentenjobs/). |
| Netflix | https://explore.jobs.netflix.net/careers | Readable, but no student jobs in Europe, so not added |
| TÜV Rheinland | https://jobs.tuv.com/de | Partial coverage. Job Watcher combines the visible cards with the lagging sitemap. Counts can differ. The API is disallowed. |

## Direct boards awaiting verification (2026-12-16)

| Employer | Direct page | Why it was skipped |
|---|---|---|
| Veoneer Germany | https://veoneerde.teamtailor.com/jobs | Empty feed during verification |
| Quantinuum | https://jobs.eu.lever.co/quantinuum | The location filter mistook Malta, New York for Malta in Europe. No reliable European sample verified. |
| Cirrus Logic | https://jobs.eu.lever.co/cirrus | No confirmed EU/EEA or Swiss location in the current list |
| GeoComply | https://jobs.lever.co/geocomply-2 | No confirmed European sample in the 13 listings checked |
| INSIDE M2M | https://insidem2m.recruitee.com | The robots file redirected. The new host has not been checked. |
| Robotics and AI Institute | https://jobs.lever.co/rai | No open postings on this board during verification |
| Netural | https://netural.recruitee.com/ | The employer's career.netural.com link host did not resolve locally. |
| FieldBuddy | https://fieldbuddy.recruitee.com/ | Job pages use career.fieldbuddy.com. Its robots file redirected, so the destination was left for manual verification. |
| Rubix Germany | https://rubix.onlyfy.jobs/ | The localized sample posting redirected again. Rubix France is monitored separately. |
| Amperecloud | https://jobs.amperecloud.com/ | The sample job on the employer's domain returned HTTP 307. The destination remains unverified. |

The Ashby API returned 401 on the robots file during research. These employer links came from public search results. No feed requests were made for them. The status of existing Ashby integrations is unchanged.

- Germany-focused leads include [Dataleap](https://jobs.ashbyhq.com/Dataleap), [Manex AI](https://jobs.ashbyhq.com/manex), [Thorit](https://jobs.ashbyhq.com/thorit), [comstruct](https://jobs.ashbyhq.com/comstruct), [Bettermile](https://jobs.ashbyhq.com/bettermile), [Hawk](https://jobs.ashbyhq.com/hawk), [Tools for Humanity](https://jobs.ashbyhq.com/Tools) and [Vertanical](https://jobs.ashbyhq.com/vertanical).
- Other European leads include [Sonio](https://jobs.ashbyhq.com/Sonio), [Arago](https://jobs.ashbyhq.com/arago), [Zefir](https://jobs.ashbyhq.com/zefir), [Laelaps AI](https://jobs.ashbyhq.com/laelaps) and [Kandou AI](https://jobs.ashbyhq.com/kandou-ai).

## 5. Universities whose job lists can't be read

| University | Notes |
|---|---|
| [DFKI](https://jobs.dfki.de/ausschreibungen.html) | The Augmented Vision department is watched separately. The central public search returned 18 of 18 jobs on 27 December. The sample vacancy redirected from HTTPS to HTTP. Job Watcher stopped before following it. |
| Saarland, Göttingen, Paderborn, Würzburg, KIT | Bonn’s central vacancies and Universität Siegen’s jobs are now watched. These remaining sites list jobs by script or send students to Stellenwerk, which refuses automated visits |
| HWR Berlin, UdK Berlin, TH Brandenburg, HTWK Leipzig, EAH Jena, Dresden-concept | Their Stellenticket feeds kept answering 429. EAH Jena’s own BITE board is now watched |
| HU Berlin | Its feed isn't valid XML |
| TUM legacy portal | The old portal required a login. The public [TUM Jobportal](https://jobs.tum.de/stellen) is now covered through its German RSS feed. |
| Universität Münster, Wirtschaftsinformatik | [Department job offers](https://www.wi.uni-muenster.de/de/karriere/jobangebote) include external employers. Its robots file specifies a 10-second gap. No feed request was made. Set up that delay and verify employer attribution before enabling. |


## 5b. Thesis and research job sources to check by hand (2026-12-17)

| Source | Link | Why not watched |
|---|---|---|
| Interamt (public sector: federal, state and city employers) | https://www.interamt.de | No feed found; its search pages redirect |
| karriere.bund.de (all federal employers) | https://karriere.bund.de/arbeiten-bei-uns/stellenangebote-bei-uns | robots.txt allows it, but its job list has been switched off ("können gerade leider nicht angezeigt werden", checked twice on 2026-12-31). The owner wants it added as soon as it is back |
| service.bund.de (BSI, BND and other federal employers) | https://www.service.bund.de | robots.txt disallows its job pages |
| academics.de (ZEIT, science jobs) | https://www.academics.de | Commercial job board, left alone like StepStone |
| University job pages using Stellenwerk (TU Darmstadt, Uni Hamburg, Duisburg-Essen) | https://www.stellenwerk.de | Stellenwerk answers 403 |
| Other university job pages (Freiburg, Heidelberg, Bayreuth…) | their own sites | No feed on their job pages; several load jobs by script |

## 6. Top employers and scale-ups from web lists, not watched yet (2026-12-17)

From the Trendence 2026 ranking of employers for computer science students, lists of German AI start-ups and European unicorns. Each name was tried on the supported job platforms and its homepage checked for a careers link. These have their own career sites or none we could read: check them by hand or look for a feed.

| Company | Website | Why not watched |
|---|---|---|
| Audi | https://www.audi.com | Volkswagen Group’s watched sitemap had nine Audi links. The standalone site had a certificate problem. |
| Electronic Arts | https://jobs.ea.com/ | The advertised English sitemap returned an empty response. No verified feed. |
| IKEA | https://www.ikea.com | Radancy site; robots.txt disallows `/search-jobs/` |
| Lufthansa Systems | https://www.lhsystems.com | Lufthansa Group career portal (loads by script); group jobs partly watched as Lufthansa |
| Lufthansa Industry Solutions | https://www.lufthansa-industry-solutions.com | Lufthansa Group career portal (loads by script); group jobs partly watched as Lufthansa |
| AXA | https://www.axa.de | iCIMS job portal (no reader yet) |
| Skanska | https://www.skanska.de | No job board on a supported platform found from its homepage |
| Bionorica | https://www.bionorica.de | rexx job system; its robots.txt disallows scripted clients |
| Makersite | https://makersite.io | Its Recruitee job links answer 404 |
| Scoutbee | https://scoutbee.com | No job board on a supported platform found from its homepage |
| German Bionic | https://germanbionic.com | The Personio board disallows automated visits in robots.txt. |
| Kittl | https://www.kittl.com | [Needle](https://jobs.needle.so/kittl) is watched. Coverage of the separate Leapsome board is unconfirmed. |
| Jina AI | https://jina.ai | Its parent Elastic is already watched. Coverage of Jina-specific vacancies remains unconfirmed. |
| Solsten | https://solsten.io | The published Greenhouse board returned 404 on 27 December |
| Superlist | https://www.superlist.com | Its Recruitee board answers 404 |
| Nyris | https://nyris.io | No job board on a supported platform found from its homepage |
| hallo theo | https://hallotheo.de | The softgarden vacancy list returned 404 on 27 December. |
| Flank | https://flank.work/careers | The careers page returned 429 on 27 December. Leave it alone. |
| Cognigy | https://www.cognigy.com | Its Workable board is empty (Cognigy is now part of NICE) |
| Mambu | https://mambu.com | iCIMS job portal (no reader yet) |
| wefox | https://www.wefox.com | No job board on a supported platform found from its homepage |
| Bird | https://bird.com | No job board on a supported platform found from its homepage |
| Etraveli | https://www.etraveligroup.com | No job board on a supported platform found from its homepage |
| Forto | https://forto.com | The published Lever board returned 404 on 27 December |
| Viva Wallet | https://www.vivawallet.com | No job board on a supported platform found from its homepage |
| Razor Group | https://www.razor-group.com | No job board on a supported platform found from its homepage |
| DFINITY | https://dfinity.org | No job board on a supported platform found from its homepage |
| Nothing | https://nothing.tech | No job board on a supported platform found from its homepage |
| Mews | https://www.mews.com/en/careers | The public HTML lacked the vacancies shown in search results. |
| Einride | https://www.einride.tech | Jobylon job system (no reader yet) |
| Sygnum | https://www.sygnum.com | No job board on a supported platform found from its homepage |
| HMD | https://www.hmd.com | No job board on a supported platform found from its homepage |
| Meero | https://www.meero.com | No job board on a supported platform found from its homepage |
| SellerX | https://sellerx.com | No job board on a supported platform found from its homepage |
| Blizzard Entertainment | https://www.blizzard.com | Phenom site readable, but none of its 47 jobs is in Europe |
| Tesla | https://www.tesla.com | Bot protection on its career site |
| BSI, BND, Bundesamt für Verfassungsschutz, Bundeswehr (civilian) and other federal employers | https://www.service.bund.de | service.bund.de's robots.txt disallows its job pages (`/stellenangebote`); many of these jobs also reach us through the Agency |

## Germany city search, 16 December 2026

[Walter360](https://walter360gmbh.recruitee.com/) returned HTTP 403 on its listing feed. No retry was attempted. The rest of the Recruitee checks were cancelled for this search.

Still unverified after the 27 December review are [Foodji](https://foodji.recruitee.com/), [Cefetra Group](https://cefetragroup.recruitee.com/), [DTE Consult](https://dteconsultgmbh.recruitee.com/), [OnlineDialog](https://onlinedialog.recruitee.com/). Digital Beat had an empty list. Foodji’s sample redirected to a separate host that still needs checking.

### Other German leads

[Impact Hub Berlin](https://impacthubberlin.teamtailor.com/jobs) and [Apex.AI](https://jobs.lever.co/apex-ai) had no listings on the checked feeds. [Jomigo](https://jomigo.teamtailor.com/jobs) advertised a role for a different employer, so direct company boards remain preferable.

### Germany follow-up, 16 December 2026

- **The listing address returned HTTP 404** — [Legal OS](https://legalos-gmbh.jobs.personio.de/), [WAVELABS Eternal Sun](https://wavelabs.jobs.personio.de/), [weinor](https://weinor.jobs.personio.de/), [oli.k](https://okluge.jobs.personio.de/), [Bertrandt](https://bertrandtgroup.onlyfy.jobs/).
- **No jobs appeared in the feed** — [fulfin](https://fulfin.jobs.personio.de/), [GREENPEAK Partners](https://greenpeak.jobs.personio.de/), [EssilorLuxottica Germany](https://essilorluxottica.dvinci-hr.com/de/jobs), [HR Group](https://hrg-hotels.onlyfy.jobs/).
- **Site rules exclude this request. Do not automate** — [Arteus Energy](https://arteus-energy.jobs.personio.de/).
- **Could not confirm a German location from the listing data** — [Bitkom](https://bitkomev.softgarden.io/de/vacancies), [Sunfire](https://sunfire.softgarden.io/de/vacancies), [Gräfe und Unzer](https://graefe-und-unzer.softgarden.io/de/vacancies), [Hertener Stadtwerke](https://hertenerstadtwerke-karriere.dvinci-hr.com/de/jobs), [Samsung SDI](https://samsungsdi.onlyfy.jobs/).
- **The page lacked the expected softgarden job list** — [Interone](https://interone-jobs.softgarden.io/de/vacancies).
- **Could not verify a public careers or job link after a redirect** — [Generali Deutschland](https://generali-gruppe.dvinci-hr.com/de/jobs).
- **Empty on 27 December** — [Lotto Baden-Württemberg](https://lotto-bw-karriere.dvinci-hr.com/de/jobs).
- **Overlapping boards** — use the VDI group listing instead of also polling VDI Wissensforum. The same Düsseldorf role appeared under two different IDs. The short name AGA led to AGAPLESION, whose group board is already covered.

### Employer RSS checks, 16 December 2026

- The site rules ruled out the RSS check at [Jenoptik](https://careers.jenoptik.com/), [SICK](https://jobs.sick.com/), [LEW Gruppe](https://jobs.lew.de/), [SIGNAL IDUNA](https://jobs.signal-iduna.de/), [SMA Solar Technology](https://sma.jobs/), [Clariant](https://careers.clariant.com/), [Körber](https://jobs.koerber.com/), [DEUTZ AG](https://career.deutz.com/), [Provinzial](https://karriere.provinzial.com/). Only the robots files were read. Do not enable these feeds.
- [WITRON](https://jobs.witron.com/) returned HTTP 403 for its RSS feed. The batch stopped immediately without a retry.
- These employer sites remain unverified after the stop at WITRON. [KARL STORZ](https://career.karlstorz.com/), [EDAG](https://careers.edag.com/), [DKMS](https://jobs.dkms.de/), [Ferrero](https://jobs.ferrero.com/), [Pirelli](https://jobs.pirelli.com/), [Thomas Group](https://jobs.thomas-group.com/).

### German softgarden feeds with separate job hosts, 16 December 2026

The feed listed German openings. Each sample job pointed to a different host. These checks stopped before visiting that host, so the links remain unverified. This does not indicate a refusal.

| Manual employer page | Host named by its job link |
|---|---|
| [IKA Werke](https://trainee-ikajobs.career.softgarden.de/) | `ikajobs.career.softgarden.de` |
| [Schütz Studierende](https://studierende-absolventen-schuetz.career.softgarden.de/) | `karriere.schuetz.net` |
| [Schoeller Werk](https://nachwuchs-schoellerwerk.career.softgarden.de/) | `schoellerwerk.softgarden.io` |
| [GRAF Unternehmensgruppe](https://degraf.career.softgarden.de/) | `degraf.softgarden.io` |
| [Karl Simon](https://betek-simon.career.softgarden.de/) | `simon.career.softgarden.de` |
| [EOS Studierende](https://praktiundstudi-deeos-solutions.career.softgarden.de/) | `jobs.eos-karriere.de` |
| [Wasserverband Eifel-Rur](https://wver.career.softgarden.de/) | `wver.softgarden.io` |

### German Personio boards on jobs.personio.com, 16 December 2026

- **The listing address returned HTTP 404** — [e-mobilio](https://e-mobilio.jobs.personio.com/), [SCOUTASTIC](https://scoutastic.jobs.personio.com/), [JAAI Group](https://justaddai.jobs.personio.com/), [SmartStep Consulting](https://smartstep.jobs.personio.com/), [STARFACE](https://starface-gmbh.jobs.personio.com/), [moovin](https://moovin.jobs.personio.com/), [rewoso](https://rewoso.jobs.personio.com/).
- **Site rules exclude this request. Do not automate** — [velio](https://velio.jobs.personio.com/).

### Employers from career-ops not added, 24 December 2026

- **Job system without a reader here:** Broadpin and Titanom (Workable), Analysys Mason (Pinpoint).
- **Board empty when checked:** AI for Hamburg, Lülf+ Premergency, bitaggregat, Glorya, dieBauingenieure, coma, Himbeer Media, JawBuddy, Langlauf Security Automation (JOIN); Digital Beat (Recruitee); Earlybird (Ashby).
- **Other:** SW Digital Tax (Recruitee board gone, 404); ATLAS (Ashby, no jobs in Europe).
- **Booking.com** (switched off in `config.toml` on 29 December 2026): its job site `jobs.booking.com` no longer exists (48 failed checks in a row); the new one, `careers.booking.com`, answers 403, so check it by hand.

### Boards that stopped answering, 29 December 2026

- **Refuse automated visits:** [Henkel](https://www.henkel.de/karriere) (a bot check since 21 December; switched off), [Coursera](https://careers.coursera.com) (bot check), Livestorm (its jobs are on Welcome to the Jungle, 403), [Nuitée](https://www.nuitee.com/careers) (429). Look by hand, or use the employer's own email alerts.
- **Board closed, no new one found:** Golden Pet Brands, Montu, Omnicom Health, ONESTOPTRANSFORMATION. Their old boards are tried once a day.
- **Job system without a reader here:** Rhythm Pharmaceuticals (JazzHR).
- **Too large for what it holds:** TSMG on Lever, over 4,500 jobs for drivers and test persons in more than 25 MB; switched off.

### Employers named in job-alert mails, 25 December 2026

92 employers in alert mails weren't watched. 20 were added. Not added:

- **Refuse automated visits (403):** Freudenberg and EagleBurgmann, Swiss Life.
- **rexx job system** (its robots.txt disallows scripted clients, see AGENTS.md; their own addresses answer "allowed", so the owner could decide otherwise): TeamBank, iteratec, SVA, Böllhoff, Reclay, Hosokawa Alpine, INNEO, AKDB, ADAC.
- **Jobs load by script, address not found:** ELO, Provinzial, ODDO BHF.
- **HUK-COBURG:** the Oracle host refused the robots.txt check (403) on 27 December. Leave it alone.
- **Only PDFs or no list:** Kräuter Mix, SEG Automotive, ITQ, TII, Railslove, Berlin Heart. Edgeless Systems: its Personio board is empty. Boards of other companies with the same short name: CMS (a Dutch law firm), ITQ (itq.eu); Reply's Lever board lists US jobs only.
- **Homepage not reached or no careers link:** T.A.S. force, ORmatiC, Valoon, Bioscientia, Münchener Verein, Mitsubishi Chemical, VSR, Reply. Kautex uses Taleo, which we don't read.
- **MEAG:** its jobs are read with ERGO's, from careers.munichre.com's sitemap.

### Employers that moved to a new job site, 25 December 2026

Their old boards are still read, but show only a few old ads. New jobs are on sites we can't read, so check these by hand:

- **Refuse automated visits (403):** Omio, Home24, Crowe, McDonald's Germany.
- **rexx job system:** Veolia.
- **Job system without a reader here:** Sennder (gem.com).

### Umantis employers not added, 25 December 2026

- **Their robots.txt forbids the job list:** EUCHNER, EUROGATE, OPTIMA packaging group, Flughafen Zürich.
- **Refuse to show their robots.txt (403):** MDR, UBS Card Center.
- **Job links answered 404:** Phoron.
