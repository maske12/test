"""Bout en bout, avec des plateformes simulées: aucune requête réseau."""

import pytest
from conftest import LYON, PARIS, VILLEURBANNE, make_offer

from offers.config import Config
from offers.models import GeoPoint, SearchQuery
from offers.net import Blocked
from offers.pipeline import Agent
from offers.sources.base import Source, SourceContext


class FakeGeocoder:
    """Un annuaire figé, pour tester sans appeler de service de géocodage."""

    KNOWN = {
        "lyon": LYON,
        "villeurbanne": VILLEURBANNE,
        "paris": PARIS,
        "69100": VILLEURBANNE,
    }

    def __init__(self):
        self.calls = []

    def geocode(self, address):
        self.calls.append(address)
        return self.KNOWN.get(" ".join((address or "").lower().split()))


def fake_source(name, offers=None, error=None, available=(True, "")):
    class _Fake(Source):
        def __init__(self, ctx):
            super().__init__(ctx)

        def availability(self):
            return available

        def search(self, query):
            if error is not None:
                raise error
            return list(offers or [])

    _Fake.name = name
    _Fake.label = name.title()
    return _Fake


def make_agent(monkeypatch, classes):
    def build(names, settings, browser=False, debug=False):
        return [cls(SourceContext(settings={})) for cls in classes]

    monkeypatch.setattr("offers.pipeline.build_sources", build)
    return Agent(Config(), geocoder=FakeGeocoder())


def test_search_merges_ranks_and_reports(monkeypatch):
    lbc = fake_source("leboncoin", [
        make_offer(source="leboncoin", source_id="a", price=900.0, location=LYON),
        make_offer(source="leboncoin", source_id="b", price=850.0, location=LYON),
        make_offer(source="leboncoin", source_id="c", price=880.0, location=LYON),
    ])
    vinted = fake_source("vinted", [
        make_offer(source="vinted", source_id="d", price=870.0, location=LYON),
        make_offer(source="vinted", source_id="e", price=600.0, location=VILLEURBANNE, distance_km=None),
    ])
    agent = make_agent(monkeypatch, [lbc, vinted])

    result = agent.search(SearchQuery(keywords="vélo", near="Lyon", radius_km=30))

    assert result.query.origin == LYON
    assert [r.ok for r in result.reports] == [True, True]
    assert sum(r.fetched for r in result.reports) == 5
    assert result.offers[0].price == 600.0  # la meilleure affaire remonte
    assert all(o.score > 0 for o in result.offers)


def test_a_blocked_source_does_not_sink_the_search(monkeypatch):
    ok = fake_source("vinted", [make_offer(source="vinted", source_id="1", price=100.0)])
    blocked = fake_source("leboncoin", error=Blocked("DataDome"))
    agent = make_agent(monkeypatch, [ok, blocked])

    result = agent.search(SearchQuery(keywords="vélo"))

    assert len(result.offers) == 1
    failure = next(r for r in result.reports if not r.ok)
    assert failure.name == "leboncoin" and "DataDome" in failure.message


def test_unexpected_errors_are_contained(monkeypatch):
    broken = fake_source("ebay", error=ValueError("réponse illisible"))
    agent = make_agent(monkeypatch, [broken])
    result = agent.search(SearchQuery(keywords="x"))
    assert result.offers == []
    assert "ValueError" in result.reports[0].message


def test_unavailable_source_is_skipped_with_its_reason(monkeypatch):
    off = fake_source("ebay", available=(False, "identifiants manquants"))
    agent = make_agent(monkeypatch, [off])
    result = agent.search(SearchQuery(keywords="x"))
    assert result.reports[0].message == "identifiants manquants"
    assert result.reports[0].fetched == 0


def test_radius_excludes_distant_listings(monkeypatch):
    src = fake_source("leboncoin", [
        make_offer(source_id="near", location=VILLEURBANNE, distance_km=None),
        make_offer(source_id="far", location=PARIS, distance_km=None, title="Vélo électrique Decathlon 920"),
    ])
    agent = make_agent(monkeypatch, [src])
    result = agent.search(SearchQuery(keywords="vélo", near="Lyon", radius_km=25))
    assert [o.source_id for o in result.offers] == ["near"]
    assert result.offers[0].distance_km == pytest.approx(4.9, abs=1.0)


def test_city_only_listings_are_geocoded_on_demand(monkeypatch):
    offer = make_offer(source_id="x", location=None, distance_km=None)
    offer.raw = {"city": "Villeurbanne"}
    agent = make_agent(monkeypatch, [fake_source("leboncoin", [offer])])
    result = agent.search(SearchQuery(keywords="vélo", near="Lyon", radius_km=30))
    assert result.offers[0].distance_km is not None
    assert result.offers[0].distance_km < 10


def test_cross_platform_duplicates_are_merged(monkeypatch):
    twin_a = make_offer(source="leboncoin", source_id="1", price=800.0, location=LYON)
    twin_b = make_offer(source="facebook", source_id="2", price=805.0, location=LYON)
    agent = make_agent(monkeypatch, [
        fake_source("leboncoin", [twin_a]),
        fake_source("facebook", [twin_b]),
    ])
    result = agent.search(SearchQuery(keywords="vélo", near="Lyon", radius_km=30))
    assert len(result.offers) == 1
    assert result.offers[0].other_sources


def test_unknown_address_is_reported_clearly(monkeypatch):
    agent = make_agent(monkeypatch, [fake_source("leboncoin", [])])
    with pytest.raises(ValueError, match="adresse introuvable"):
        agent.search(SearchQuery(keywords="vélo", near="Atlantide"))


def test_excluded_words_are_filtered_out(monkeypatch):
    src = fake_source("leboncoin", [
        make_offer(source_id="1", title="Vélo électrique complet"),
        make_offer(source_id="2", title="Vélo électrique pour pièces", description=""),
    ])
    agent = make_agent(monkeypatch, [src])
    result = agent.search(SearchQuery(keywords="vélo", exclude=["pièces"]))
    assert [o.source_id for o in result.offers] == ["1"]


def test_explicit_origin_skips_geocoding(monkeypatch):
    geocoder = FakeGeocoder()
    monkeypatch.setattr(
        "offers.pipeline.build_sources",
        lambda names, settings, browser=False, debug=False: [
            fake_source("leboncoin", [make_offer()])(SourceContext(settings={}))
        ],
    )
    agent = Agent(Config(), geocoder=geocoder)
    query = SearchQuery(keywords="vélo", origin=GeoPoint(45.75, 4.85, "Lyon"))
    agent.search(query)
    assert geocoder.calls == []
