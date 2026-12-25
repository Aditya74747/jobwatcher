"""Places outside Germany that no word list knew (2026-12-25: alerts from Auckland, Beograd, "suchen" and "Clear")."""

from pathlib import Path

import pytest

from jobwatcher import sources
from jobwatcher.config import FULLTIME_CONFIG, add_fulltime, load, place_text
from jobwatcher.models import Job

ROOT = Path(__file__).parent.parent


@pytest.fixture()
def cfg(monkeypatch):
    monkeypatch.setenv("JOBWATCHER_NTFY_TOPIC", "test")
    return load(ROOT / "config.toml")


def passes(filters, *places):
    return [p for p in places if filters.location_ok(p) and filters.abroad_ok(Job("1", "Werkstudent Data", "u", p))]


def test_country_codes_and_us_states_are_read(cfg):
    assert passes(cfg.filters, "Auckland, NZ", "Auckland", "Beograd, , Serbia", "Belgrade, RS, Remote", "Bien Hoa, VN", "Buffalo NY",
                  "Kitchener ON", "Tewkesbury GBR", "Green Bay WI", "WI-Sun Prairie", "CHN Hebei Shijiazhuang", "Puchong, 10, MY",
                  "Nova Lima, BRA", "Fairfax, Iowa, 52228", "IE", "NL Boxmeer JP", "ES-Hub", "Wilmington, DE", "Shah Alam, Selangor, Maleisië") == []


def test_german_places_no_list_knows_are_kept(cfg):
    towns = ["Weiterstadt", "Schönaich", "Neuss (NE)", "Pforzheim (BW)", "Bad Vilbel, HE", "Gotha, SH", "Bautzen, SN", "Ditzingen, 71254",
             "Leitende ohne BR", "Zentrale IT", "Cargoboard GmbH & Co. KG", "Muster GMBH & CO", "Dsseldorf VAG", "Stockelsdorf OHS",
             "Geiselhöring, In Schicht", "Remote, DE | Ahrensburg", "Belin, DE", "DE-Remote-NRW, DE-Remote-Bayern", "D-A-CH",
             "Klünenberg 15, 49401 Damme", "BAD HOMBURG", "Berlin; Belgrade, RS", "Auckland, NZ; München", "St. Gallen, SG"]
    assert passes(cfg.filters, *towns) == towns
    # An unknown place gets no country added, so it stays unknown.
    assert place_text("Weiterstadt") == "weiterstadt" and place_text("Buffalo NY") == "buffalo ny; usa"


def test_codes_serve_the_full_time_search_too(cfg):
    add_fulltime(cfg, ROOT / FULLTIME_CONFIG, force=True)
    f = next(c.fulltime for c in cfg.companies if c.fulltime)
    assert passes(f, "Auckland, NZ", "Buffalo NY", "Carrigaline, IE") == []
    assert passes(f, "FR Cholet", "Weiterstadt", "Wien, AT") == ["FR Cholet", "Weiterstadt", "Wien, AT"]   # France and Austria are home there


def test_a_search_form_is_no_place(monkeypatch):
    def place(text):
        monkeypatch.setattr(sources, "get_text", lambda url, headers=None: f"<html><body>{text}</body></html>")
        return sources.page_location("u")
    assert place("<label>Nach Standort suchen</label>") == ""
    assert place("<b>Search by Location</b><a>Clear</a><b>Search by Location</b><a>Show More Options</a><p>LOCATION: Barasoain, ES, 31395</p>"
                 ) == "Barasoain, ES, 31395"
    assert place("<p>Some offers may vary by location. ** Hybrid working</p>") == ""
    assert place("<p>Standort: Halle (Saale)</p><p>Standort: Weiterstadt</p>") == "Weiterstadt"   # brackets: as before
