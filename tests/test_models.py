from datetime import datetime, timedelta, timezone

import pytest
from conftest import LYON, PARIS, VILLEURBANNE, make_offer

from offers.models import Condition, GeoPoint, SearchQuery, SellerKind, normalize_text, significant_tokens


def test_distance_matches_known_geography():
    assert LYON.distance_km(PARIS) == pytest.approx(391, abs=5)
    assert LYON.distance_km(VILLEURBANNE) == pytest.approx(4.5, abs=1.0)
    assert LYON.distance_km(LYON) == pytest.approx(0.0, abs=1e-6)


def test_normalize_text_strips_accents_and_punctuation():
    assert normalize_text("Vélo Électrique, TRÈS bon état !") == "velo electrique tres bon etat"


def test_significant_tokens_drop_filler_words():
    tokens = significant_tokens("Vends vélo électrique Decathlon très bon état")
    assert "velo" in tokens and "decathlon" in tokens
    assert "vends" not in tokens and "tres" not in tokens


def test_fingerprint_ignores_wording_but_not_price():
    a = make_offer(title="Vélo électrique Decathlon", price=800.0)
    b = make_offer(title="Decathlon vélo électrique — très bon état", price=800.0)
    c = make_offer(title="Vélo électrique Decathlon", price=650.0)
    assert a.fingerprint == b.fingerprint
    assert a.fingerprint != c.fingerprint


def test_total_price_includes_shipping():
    assert make_offer(price=100.0, shipping_cost=7.5).total_price == 107.5
    assert make_offer(price=None).total_price is None


def test_age_days_from_publication():
    offer = make_offer()
    offer.published_at = datetime.now(timezone.utc) - timedelta(days=3, hours=1)
    assert offer.age_days == pytest.approx(3.04, abs=0.1)


def test_query_excludes_unwanted_words():
    query = SearchQuery(keywords="vélo", exclude=["pièces", "cassé"])
    assert not query.matches_text(make_offer(title="Vélo pour pièces détachées"))
    assert query.matches_text(make_offer(title="Vélo complet révisé"))


def test_query_price_bounds():
    query = SearchQuery(keywords="vélo", min_price=200, max_price=900)
    assert query.matches_price(make_offer(price=500.0))
    assert not query.matches_price(make_offer(price=1200.0))
    assert not query.matches_price(make_offer(price=50.0))


def test_offer_without_price_kept_unless_a_floor_is_set():
    assert SearchQuery(keywords="x").matches_price(make_offer(price=None))
    assert not SearchQuery(keywords="x", min_price=10).matches_price(make_offer(price=None))


def test_radius_filter_keeps_shipped_offers_without_location():
    query = SearchQuery(keywords="x", radius_km=20)
    near = make_offer(distance_km=12.0)
    far = make_offer(distance_km=90.0)
    shipped = make_offer(distance_km=None, location=None, shipping=True)
    assert query.matches_distance(near)
    assert not query.matches_distance(far)
    assert query.matches_distance(shipped)

    strict = SearchQuery(keywords="x", radius_km=20, include_shipping=False, include_unlocated=False)
    assert not strict.matches_distance(shipped)


def test_condition_filter_is_forgiving_about_unknowns():
    query = SearchQuery(keywords="x", conditions=[Condition.NEW])
    assert query.matches_condition(make_offer(condition=Condition.NEW))
    assert query.matches_condition(make_offer(condition=Condition.UNKNOWN))
    assert not query.matches_condition(make_offer(condition=Condition.FAIR))


def test_no_pro_filter():
    query = SearchQuery(keywords="x", include_pro=False)
    assert not query.accepts(make_offer(seller_kind=SellerKind.PRO))
    assert query.accepts(make_offer(seller_kind=SellerKind.PRIVATE))
