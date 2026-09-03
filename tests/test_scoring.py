import pytest
from conftest import make_offer

from offers.models import Condition
from offers.scoring import (
    distance_component,
    freshness_component,
    price_component,
    rank,
    reference_price,
    score_offer,
    trust_component,
)


def test_reference_price_uses_comparable_titles(population):
    target = next(o for o in population if o.source_id == "deal")
    reference, observations, specific = reference_price(target, population)
    assert observations >= 4 and specific
    assert reference == pytest.approx(810, abs=30)


def test_reference_price_is_none_without_enough_data():
    lonely = make_offer(source_id="only")
    assert reference_price(lonely, [lonely]) == (None, 0, False)


def test_price_component_is_symmetric_around_the_market_price():
    at_market = price_component(make_offer(price=1000.0), 1000.0)
    assert at_market == pytest.approx(0.5)
    assert price_component(make_offer(price=400.0), 1000.0) == pytest.approx(1.0)
    assert price_component(make_offer(price=1600.0), 1000.0) == pytest.approx(0.0)
    assert price_component(make_offer(price=800.0), 1000.0) == pytest.approx(0.667, abs=0.01)
    assert price_component(make_offer(price=None), None) == 0.5


def test_an_overpriced_listing_scores_below_one_at_the_market_price():
    """Le classement doit refuser de mettre la plus chère en tête."""
    peers = [make_offer(source_id=str(i), price=900.0) for i in range(6)]
    overpriced = make_offer(source_id="cher", price=1600.0, distance_km=0.5, age_days=0)
    ranked = rank(peers + [overpriced], radius_km=30)
    assert ranked[-1].source_id == "cher"


def test_distance_component_decays_to_zero_at_the_radius():
    assert distance_component(make_offer(distance_km=0.0), 30) == pytest.approx(1.0)
    assert distance_component(make_offer(distance_km=30.0), 30) == pytest.approx(0.0)
    assert distance_component(make_offer(distance_km=15.0), 30) == pytest.approx(0.5)


def test_shipped_offers_get_a_middling_distance_score():
    shipped = make_offer(distance_km=None, location=None, shipping=True)
    unlocated = make_offer(distance_km=None, location=None, shipping=False)
    assert distance_component(shipped, 30) > distance_component(unlocated, 30)


def test_freshness_decays_with_age():
    assert freshness_component(make_offer(age_days=0)) == pytest.approx(1.0, abs=0.01)
    assert freshness_component(make_offer(age_days=14)) == pytest.approx(0.368, abs=0.01)
    assert freshness_component(make_offer(age_days=90)) < 0.01


def test_trust_rewards_complete_listings():
    rich = make_offer(images=5, description="d" * 200)
    poor = make_offer(images=0, description="", seller="", price=None)
    assert trust_component(rich) > trust_component(poor)
    assert trust_component(poor) == 0.0


def test_score_breakdown_is_reported(population):
    scored = score_offer(population[0], population, radius_km=30)
    assert set(scored.score_breakdown) == {"prix", "distance", "état", "fraîcheur", "fiabilité"}
    assert 0 <= scored.score <= 100


def test_the_bargain_ranks_first(population):
    ranked = rank(population, radius_km=30)
    assert ranked[0].source_id == "deal"
    assert ranked[0].score > ranked[-1].score


def test_absurdly_cheap_listings_are_flagged_and_penalised():
    peers = [make_offer(source_id=str(i), price=1000.0) for i in range(6)]
    trap = make_offer(source_id="trap", price=90.0)
    ranked = rank(peers + [trap], radius_km=30)
    flagged = next(o for o in ranked if o.source_id == "trap")
    assert any("anormalement bas" in f for f in flagged.flags)
    assert ranked[0].source_id != "trap"


def test_for_parts_listings_are_flagged():
    offer = score_offer(make_offer(condition=Condition.FOR_PARTS), [], radius_km=None)
    assert "vendu pour pièces" in offer.flags


def test_reference_price_reads_the_full_sample_not_the_deduplicated_list():
    """Le regroupement des doublons ne doit pas appauvrir le prix de marché."""
    sample = [make_offer(source_id=str(i), price=900.0) for i in range(6)]
    bargain = make_offer(source_id="deal", price=500.0)
    shown = [sample[0], bargain]  # ce qui resterait après regroupement

    ranked = rank(shown, radius_km=30, population=sample + [bargain])
    assert ranked[0].source_id == "deal"
    assert ranked[0].reference_price == pytest.approx(900.0)

    # sans l'échantillon complet, il n'y a plus assez de points de comparaison
    blind = rank(list(shown), radius_km=30)
    assert blind[0].reference_price is None


def test_a_reference_drawn_from_the_whole_search_is_weaker():
    """Comparer un vélo à la médiane de toute la recherche n'est qu'un indice."""
    mixed = [
        make_offer(source_id="1", title="Vélo cargo Yuba Spicy Curry", price=3000.0),
        make_offer(source_id="2", title="Casque Abus Pedelec taille L", price=90.0),
        make_offer(source_id="3", title="Antivol U Kryptonite Evolution", price=70.0),
        make_offer(source_id="4", title="Porte-bagages Racktime Standit", price=45.0),
    ]
    odd_one = make_offer(source_id="x", title="Sacoche Ortlieb Back-Roller", price=20.0)

    reference, observations, specific = reference_price(odd_one, mixed)
    assert specific is False and observations == 4

    strong = price_component(odd_one, reference, specific=True)
    weak = price_component(odd_one, reference, specific=False)
    assert weak < strong


def test_an_aberration_is_flagged_even_on_a_weak_reference():
    """Une référence assez bonne pour récompenser l'est assez pour alerter."""
    mixed = [
        make_offer(source_id=str(i), title=f"Vélo modèle {i} spécifique", price=900.0)
        for i in range(5)
    ]
    trap = make_offer(source_id="trap", title="Vélo electrique", price=90.0)

    scored = score_offer(trap, mixed + [trap], radius_km=30)
    assert any("anormalement bas" in f for f in scored.flags)


def test_suspicion_is_a_field_not_only_a_message():
    """Le rapport doit pouvoir teinter l'écart de prix sans relire les libellés."""
    peers = [make_offer(source_id=str(i), price=1000.0) for i in range(6)]
    trap = make_offer(source_id="trap", price=90.0)
    rank(peers + [trap], radius_km=30)
    assert trap.suspicious is True
    assert all(not p.suspicious for p in peers)
