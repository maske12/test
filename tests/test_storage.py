from conftest import make_offer

from offers.storage import Store


def test_everything_is_new_on_the_first_run(tmp_path):
    store = Store(tmp_path / "offers.db")
    offers = [make_offer(source_id="1"), make_offer(source_id="2", title="Perceuse Bosch")]
    fresh, cheaper = store.classify("velo", offers)
    assert len(fresh) == 2 and cheaper == []


def test_known_listings_stop_being_new(tmp_path):
    store = Store(tmp_path / "offers.db")
    offers = [make_offer(source_id="1"), make_offer(source_id="2", title="Perceuse Bosch")]
    store.remember("velo", offers)

    fresh, cheaper = store.classify("velo", offers + [make_offer(source_id="3", title="Scie")])
    assert [o.source_id for o in fresh] == ["3"]
    assert cheaper == []


def test_price_drops_are_detected_and_flagged(tmp_path):
    store = Store(tmp_path / "offers.db")
    store.remember("velo", [make_offer(source_id="1", price=800.0)])

    cheaper_offer = make_offer(source_id="1", price=650.0)
    fresh, cheaper = store.classify("velo", [cheaper_offer])
    assert fresh == [] and cheaper == [cheaper_offer]
    assert any("baisse de prix" in f for f in cheaper_offer.flags)


def test_a_price_increase_is_not_reported(tmp_path):
    store = Store(tmp_path / "offers.db")
    store.remember("velo", [make_offer(source_id="1", price=650.0)])
    fresh, cheaper = store.classify("velo", [make_offer(source_id="1", price=800.0)])
    assert fresh == [] and cheaper == []


def test_searches_do_not_share_their_history(tmp_path):
    store = Store(tmp_path / "offers.db")
    store.remember("velo", [make_offer(source_id="1")])
    fresh, _ = store.classify("perceuse", [make_offer(source_id="1")])
    assert len(fresh) == 1


def test_remember_is_idempotent_and_forget_clears(tmp_path):
    store = Store(tmp_path / "offers.db")
    offers = [make_offer(source_id="1")]
    store.remember("velo", offers)
    store.remember("velo", offers)
    assert store.count("velo") == 1
    assert store.forget("velo") == 1
    assert store.count("velo") == 0
