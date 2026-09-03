from conftest import make_offer

from offers.dedupe import deduplicate, jaccard, same_item


def test_jaccard_bounds():
    assert jaccard(frozenset("ab"), frozenset("ab")) == 1.0
    assert jaccard(frozenset("ab"), frozenset("cd")) == 0.0
    assert jaccard(frozenset(), frozenset("ab")) == 0.0


def test_same_item_across_platforms():
    a = make_offer(source="leboncoin", source_id="1", title="Vélo électrique Decathlon Elops 920", price=800.0)
    b = make_offer(source="facebook", source_id="9", title="Decathlon Elops 920 vélo électrique", price=810.0)
    assert same_item(a, b)


def test_different_price_is_a_different_item():
    a = make_offer(source_id="1", price=800.0)
    b = make_offer(source="facebook", source_id="9", price=650.0)
    assert not same_item(a, b)


def test_different_product_is_not_merged():
    a = make_offer(source_id="1", title="Vélo électrique Decathlon Elops 920")
    b = make_offer(source_id="2", title="Trottinette électrique Xiaomi Pro 2")
    assert not same_item(a, b)


def test_distant_twins_are_not_merged():
    a = make_offer(source_id="1", distance_km=3.0)
    b = make_offer(source="facebook", source_id="2", distance_km=60.0)
    assert not same_item(a, b)


def test_deduplicate_keeps_cheapest_and_records_the_others():
    listings = [
        make_offer(source="leboncoin", source_id="1", price=800.0, images=2),
        make_offer(source="facebook", source_id="2", price=790.0, images=5),
        make_offer(source="vinted", source_id="3", title="Aspirateur Dyson V11", price=250.0),
    ]
    result = deduplicate(listings)
    assert len(result) == 2
    best = next(o for o in result if "Vélo" in o.title)
    assert best.source == "facebook" and best.price == 790.0
    assert best.other_sources == ["leboncoin"]
    assert any("regroupées" in f for f in best.flags)


def test_deduplicate_of_unique_offers_changes_nothing():
    listings = [
        make_offer(source_id="1", title="Vélo électrique Decathlon"),
        make_offer(source_id="2", title="Perceuse Bosch GSB 18V"),
        make_offer(source_id="3", title="Table basse chêne massif"),
    ]
    assert len(deduplicate(listings)) == 3


def test_same_platform_different_sellers_are_competing_offers_not_duplicates():
    a = make_offer(source="leboncoin", source_id="1", price=800.0, seller="Camille")
    b = make_offer(source="leboncoin", source_id="2", price=805.0, seller="Dominique")
    assert not same_item(a, b)
    assert len(deduplicate([a, b])) == 2


def test_same_seller_reposting_is_still_a_duplicate():
    a = make_offer(source="leboncoin", source_id="1", price=800.0, seller="Camille")
    b = make_offer(source="leboncoin", source_id="2", price=800.0, seller="Camille")
    assert same_item(a, b)
    assert len(deduplicate([a, b])) == 1
