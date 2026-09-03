"""Géocodage et politesse réseau, avec des réponses simulées."""

import json

import httpx
import pytest
from conftest import LYON, make_offer

from offers.geo import Geocoder, annotate_distances
from offers.models import GeoPoint
from offers.net import Blocked, HttpClient, RateLimiter

BAN_RESPONSE = {
    "features": [
        {
            "geometry": {"coordinates": [4.8320, 45.7578]},
            "properties": {"label": "Lyon", "city": "Lyon", "postcode": "69000"},
        }
    ]
}
NOMINATIM_RESPONSE = [
    {"lat": "51.5074", "lon": "-0.1278", "display_name": "London, UK",
     "address": {"city": "London", "postcode": "SW1"}}
]


class StubClient:
    """Répond selon l'URL appelée, et compte les appels."""

    def __init__(self, ban=BAN_RESPONSE, nominatim=NOMINATIM_RESPONSE):
        self.ban, self.nominatim = ban, nominatim
        self.calls = []

    def get(self, url, params=None, headers=None):
        self.calls.append((url, params))
        payload = self.ban if "api-adresse" in url else self.nominatim
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))


def test_geocode_uses_the_french_address_api_first():
    client = StubClient()
    point = Geocoder(client=client).geocode("Lyon")
    assert point == GeoPoint(45.7578, 4.8320, "Lyon", "Lyon", "69000")
    assert len(client.calls) == 1 and "api-adresse" in client.calls[0][0]


def test_geocode_falls_back_to_nominatim_outside_france():
    client = StubClient(ban={"features": []})
    point = Geocoder(client=client).geocode("London")
    assert point.city == "London"
    assert [c[0] for c in client.calls][-1].startswith("https://nominatim")


def test_a_postal_code_is_looked_up_as_a_municipality():
    client = StubClient()
    Geocoder(client=client).geocode("69003")
    assert client.calls[0][1]["type"] == "municipality"


def test_unknown_address_returns_none():
    client = StubClient(ban={"features": []}, nominatim=[])
    assert Geocoder(client=client).geocode("Atlantide") is None


def test_empty_address_does_not_hit_the_network():
    client = StubClient()
    assert Geocoder(client=client).geocode("  ") is None
    assert client.calls == []


def test_results_are_cached_in_memory_and_on_disk(tmp_path):
    cache = tmp_path / "geo.json"
    client = StubClient()
    geocoder = Geocoder(cache_path=cache, client=client)
    geocoder.geocode("Lyon")
    geocoder.geocode("LYON")  # même clé après normalisation
    assert len(client.calls) == 1
    assert json.loads(cache.read_text("utf-8"))["lyon"]["city"] == "Lyon"

    fresh_client = StubClient()
    assert Geocoder(cache_path=cache, client=fresh_client).geocode("Lyon").city == "Lyon"
    assert fresh_client.calls == []


def test_a_corrupt_cache_is_ignored(tmp_path):
    cache = tmp_path / "geo.json"
    cache.write_text("{ pas du json", encoding="utf-8")
    assert Geocoder(cache_path=cache, client=StubClient()).geocode("Lyon").city == "Lyon"


def test_annotate_distances_without_origin_changes_nothing():
    offers = [make_offer(distance_km=None)]
    annotate_distances(offers, None)
    assert offers[0].distance_km is None


def test_annotate_distances_geocodes_city_only_listings():
    offer = make_offer(location=None, distance_km=None)
    offer.raw = {"city": "Lyon"}
    annotate_distances([offer], LYON, Geocoder(client=StubClient()))
    assert offer.distance_km == pytest.approx(0.0, abs=0.5)


def test_rate_limiter_spaces_out_calls():
    import time

    limiter = RateLimiter(0.05)
    start = time.monotonic()
    for _ in range(3):
        limiter.wait()
    assert time.monotonic() - start >= 0.09


def test_anti_bot_walls_raise_blocked():
    client = HttpClient(retries=1)
    transport = httpx.MockTransport(lambda r: httpx.Response(403, text="nope"))
    client._client = httpx.Client(transport=transport)
    with pytest.raises(Blocked, match="anti-bot"):
        client.get("https://example.test/api")


def test_a_captcha_page_served_as_200_is_still_a_block():
    client = HttpClient(retries=1)
    transport = httpx.MockTransport(
        lambda r: httpx.Response(
            200, headers={"content-type": "text/html"}, text="<script src='captcha-delivery.com'>"
        )
    )
    client._client = httpx.Client(transport=transport)
    with pytest.raises(Blocked):
        client.get("https://example.test/search")


def test_server_errors_are_retried_then_reported():
    attempts = []

    def handler(request):
        attempts.append(1)
        return httpx.Response(503)

    client = HttpClient(retries=2, min_interval_s=0)
    client._client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(RuntimeError, match="après 2 essais"):
        client.get("https://example.test/api")
    assert len(attempts) == 2


def test_a_successful_response_comes_straight_back():
    client = HttpClient(retries=2, min_interval_s=0)
    client._client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"ok": True}))
    )
    assert client.get("https://example.test/api").json() == {"ok": True}


class DeadClient:
    """Aucun service ne répond."""

    def get(self, url, params=None, headers=None):
        raise httpx.ConnectError("proxy refusé")


def test_an_unreachable_service_is_not_an_unknown_address():
    from offers.geo import Unreachable

    with pytest.raises(Unreachable, match="géocodage"):
        Geocoder(client=DeadClient()).geocode("Lyon")


def test_a_network_failure_is_never_cached_as_unknown(tmp_path):
    """Sinon une coupure passagère condamne l'adresse pour toutes les recherches suivantes."""
    from offers.geo import Unreachable

    cache = tmp_path / "geo.json"
    with pytest.raises(Unreachable):
        Geocoder(cache_path=cache, client=DeadClient()).geocode("Lyon")
    assert not cache.exists()

    assert Geocoder(cache_path=cache, client=StubClient()).geocode("Lyon").city == "Lyon"


def test_an_address_the_services_do_not_know_is_cached_as_unknown(tmp_path):
    cache = tmp_path / "geo.json"
    client = StubClient(ban={"features": []}, nominatim=[])
    assert Geocoder(cache_path=cache, client=client).geocode("Atlantide") is None
    assert json.loads(cache.read_text("utf-8")) == {"atlantide": None}


def test_annotate_distances_survives_an_unreachable_geocoder():
    offer = make_offer(location=None, distance_km=None)
    offer.raw = {"city": "Lyon"}
    annotate_distances([offer], LYON, Geocoder(client=DeadClient()))
    assert offer.distance_km is None


def test_a_refused_proxy_tunnel_is_not_a_platform_block():
    """Un tunnel refusé se présente aussi en « 403 Forbidden »: il ne doit pas
    envoyer chercher un contournement anti-bot côté plateforme."""
    from offers.net import ProxyRefused

    attempts = []

    def handler(request):
        attempts.append(1)
        raise httpx.ProxyError("403 Forbidden")

    client = HttpClient(retries=3, min_interval_s=0)
    client._client = httpx.Client(transport=httpx.MockTransport(handler))

    with pytest.raises(ProxyRefused, match="proxy sortant refuse"):
        client.get("https://www.vinted.fr/")
    assert len(attempts) == 1  # inutile de réessayer une politique réseau


def test_a_platform_403_is_still_reported_as_a_block():
    client = HttpClient(retries=1, min_interval_s=0)
    client._client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(403, text="nope"))
    )
    with pytest.raises(Blocked, match="anti-bot"):
        client.get("https://www.vinted.fr/api/v2/catalog/items")
