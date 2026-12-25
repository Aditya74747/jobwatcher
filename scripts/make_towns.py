"""Write src/jobwatcher/towns.txt: towns by country, so a job in "Cholet" is known to be in France.

    python scripts/make_towns.py FOLDER     (with cities1000.txt and DE.txt from https://download.geonames.org/export/dump/)

Data: GeoNames (geonames.org), CC BY 4.0. A name that a German place has too is left out, unless the foreign
town is far bigger (Brest): a German job must never be lost. No network, no other input.
"""

import csv
import sys
from pathlib import Path

from jobwatcher.config import fold, town_key

COUNTRIES = {
    "AT": "Austria", "BE": "Belgium", "BG": "Bulgaria", "CH": "Switzerland", "CY": "Cyprus", "CZ": "Czechia", "DK": "Denmark",
    "EE": "Estonia", "ES": "Spain", "FI": "Finland", "FR": "France", "GR": "Greece", "HR": "Croatia", "HU": "Hungary",
    "IE": "Ireland", "IS": "Iceland", "IT": "Italy", "LI": "Liechtenstein", "LT": "Lithuania", "LU": "Luxembourg", "LV": "Latvia",
    "MT": "Malta", "NL": "Netherlands", "NO": "Norway", "PL": "Poland", "PT": "Portugal", "RO": "Romania", "SE": "Sweden",
    "SI": "Slovenia", "SK": "Slovakia",
    "GB": "United Kingdom", "US": "USA", "CA": "Canada", "IN": "India", "IL": "Israel", "SG": "Singapore", "CN": "China",
    "JP": "Japan", "KR": "Korea", "TW": "Taiwan", "AU": "Australia", "NZ": "New Zealand", "BR": "Brazil", "MX": "Mexico",
    "AR": "Argentina", "CL": "Chile", "CO": "Colombia", "PE": "Peru", "TR": "Turkey", "UA": "Ukraine", "RS": "Serbia",
    "ZA": "South Africa", "EG": "Egypt", "MA": "Morocco", "MY": "Malaysia", "TH": "Thailand", "VN": "Vietnam", "ID": "Indonesia",
    "PH": "Philippines", "PK": "Pakistan", "BD": "Bangladesh", "AE": "United Arab Emirates", "SA": "Saudi Arabia",
}
NEAR = set(list(COUNTRIES)[:30])            # Germany's neighbours and the rest of the EU/EEA: every town from 1,000 people
GERMAN_SIZE = 1_000                         # smaller German places only keep their name off the foreign lists
FAR_SIZE = 15_000                           # elsewhere only larger towns
# Countries, states and provinces that are also some village abroad (Canada in Spain, Colorado in Brazil).
REGIONS = {town_key(fold(n)) for n in [*COUNTRIES.values(), *"""Canada|Kanada|Espana|Italia|Polska|Mexico|Colombia|Georgia|Alabama|Alaska|
Arizona|Arkansas|California|Kalifornien|Colorado|Connecticut|Delaware|Florida|Hawaii|Idaho|Illinois|Indiana|Iowa|Kansas|Kentucky|Louisiana|
Maine|Maryland|Massachusetts|Michigan|Minnesota|Mississippi|Missouri|Montana|Nebraska|Nevada|New Hampshire|New Jersey|New Mexico|
North Carolina|North Dakota|Ohio|Oklahoma|Oregon|Pennsylvania|Rhode Island|South Carolina|South Dakota|Tennessee|Texas|Utah|
Vermont|Virginia|Washington|West Virginia|Wisconsin|Wyoming|Ontario|Quebec|Alberta|Manitoba|Saskatchewan|British Columbia|America|
Amerika|Africa|Asien|Latin America|England|Scotland|Wales|Holland""".replace("\n", "").split("|")]}
# Names that are also ordinary words in places and titles, or German states and regions.
WORDS = {"thuringen", "brandenburg", "westfalen", "niedersachsen", "holstein", "anhalt", "nordrhein", "vorpommern", "asia", "mobile", "remote", "hybrid", "office", "home", "campus", "central", "union", "enterprise", "international", "europa",
         "europe", "nord", "sud", "ost", "west", "mitte", "zentrum", "hessen", "bayern", "sachsen", "baden", "franken",
         "schwaben", "pfalz", "saar", "saarland", "ruhr", "harz", "rhein", "main", "neckar", "eifel", "data", "bar", "most",
         "split", "nice", "reading", "same", "deal", "best", "of", "normal", "university", "center", "centre", "various", "berlin",
         "hamburg", "frankfurt", "bremen", "hannover", "hanover", "heidelberg", "stuttgart", "dresden", "standort", "labor", "service",
         "global", "independence", "liberty", "progreso", "marketing", "media", "digital", "industrial", "medical", "page", "summit"}
# SAP sites cut long titles ("Göppingen Praktikum ... Bade"): the first letters of a German state are no town.
WORDS |= {s[:n] for s in ("bayern", "hessen", "sachsen", "baden", "thuringen", "niedersachsen", "nordrhein", "rheinland", "saarland",
                          "brandenburg", "mecklenburg", "schleswig", "deutschland", "germany", "wurttemberg") for n in range(4, len(s) + 1)}


def rows(path: Path):
    with path.open(encoding="utf-8", newline="") as f:
        for r in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            if r[6] == "P" and r[7] not in ("PPLX", "PPLH", "PPLQ", "PPLW"):
                yield {town_key(fold(n)) for n in (r[1], r[2])}, r[8], int(r[14] or 0)


def main(folder: Path) -> None:
    german: dict[str, int] = {}
    for names, _, size in rows(folder / "DE.txt"):
        for n in names:
            german[n] = max(german.get(n, 0), size)
    found: dict[str, tuple[int, str]] = {}
    for names, code, size in rows(folder / "cities1000.txt"):
        if code not in COUNTRIES or (code not in NEAR and size < FAR_SIZE):
            continue
        for n in names:
            if len(n) < 4 or n in WORDS | REGIONS or not n.isascii():
                continue
            if n in german and not (size >= 50_000 and size >= 20 * max(german[n], 500)):
                continue
            if size >= found.get(n, (0, ""))[0]:
                found[n] = (size, COUNTRIES[code])
    for n, size in german.items():
        if size >= GERMAN_SIZE and n not in found and n not in WORDS | REGIONS and len(n) >= 4 and n.isascii():
            found[n] = (size, "Germany")
    towns: dict[str, list[str]] = {}
    for n, (_, country) in found.items():
        towns.setdefault(country, []).append(n)
    out = Path(__file__).parent.parent / "src" / "jobwatcher" / "towns.txt"
    lines = ["# Towns by country (GeoNames, geonames.org, CC BY 4.0), written by scripts/make_towns.py. Don't edit by hand."]
    lines += [f"{c}\t{'|'.join(sorted(towns[c]))}" for c in sorted(towns)]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(found)} towns in {len(towns)} countries, {out.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
