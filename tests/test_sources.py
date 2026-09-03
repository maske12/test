"""Tests des adaptateurs: uniquement le décodage des réponses, sans réseau."""

from offers.models import Condition, SellerKind
from offers.sources.ebay import parse_item as parse_ebay
from offers.sources.facebook import parse_card
from offers.sources.leboncoin import parse_ad
from offers.sources.vinted import parse_item as parse_vinted

LBC_AD = {
    "list_id": 2812345678,
    "subject": "Vélo électrique Decathlon Elops 920",
    "body": "Très peu servi, batterie neuve.",
    "price": [780],
    "url": "https://www.leboncoin.fr/ad/velos/2812345678",
    "first_publication_date": "2026-08-30 09:12:44",
    "images": {"nb_images": 6, "thumb_url": "https://img.lbc/thumb.jpg"},
    "location": {"city": "Villeurbanne", "zipcode": "69100", "lat": 45.7719, "lng": 4.8902},
    "owner": {"name": "Camille", "type": "private"},
    "attributes": [{"key": "item_condition", "value": "3", "value_label": "Très bon état"}],
}

VINTED_ITEM = {
    "id": 5566778899,
    "title": "Sweat Carhartt taille M",
    "path": "/items/5566778899-sweat-carhartt",
    "price": {"amount": "38.0", "currency_code": "EUR"},
    "total_item_price": {"amount": "43.5", "currency_code": "EUR"},
    "brand_title": "Carhartt",
    "size_title": "M",
    "status": "Très bon état",
    "user": {"login": "alex_v", "business": False},
    "photo": {"url": "https://img.vinted/1.jpg", "high_resolution": {"timestamp": 1756500000}},
}

EBAY_ITEM = {
    "itemId": "v1|1234567890|0",
    "title": "Perceuse Bosch GSB 18V-55 sans fil",
    "price": {"value": "119.90", "currency": "EUR"},
    "itemWebUrl": "https://www.ebay.fr/itm/1234567890",
    "conditionId": "1000",
    "condition": "New",
    "itemLocation": {"postalCode": "69003", "city": "Lyon", "country": "FR"},
    "seller": {"username": "outils_pro69"},
    "shippingOptions": [{"shippingCostType": "FIXED", "shippingCost": {"value": "6.90"}}],
    "image": {"imageUrl": "https://img.ebay/1.jpg"},
    "itemCreationDate": "2026-08-28T14:03:00.000Z",
}

FB_CARD = {
    "id": "998877665544",
    "href": "https://www.facebook.com/marketplace/item/998877665544",
    "text": ["450 €", "Vélo électrique Moustache Samedi", "Villeurbanne, Auvergne-Rhône-Alpes"],
    "image": "https://img.fb/1.jpg",
}


def test_leboncoin_ad_is_fully_decoded():
    offer = parse_ad(LBC_AD)
    assert offer.source == "leboncoin" and offer.source_id == "2812345678"
    assert offer.price == 780.0
    assert offer.condition is Condition.VERY_GOOD
    assert offer.seller_kind is SellerKind.PRIVATE
    assert offer.location.city == "Villeurbanne"
    assert offer.location.lat == 45.7719
    assert offer.images_count == 6
    assert offer.published_at.year == 2026


def test_leboncoin_handles_missing_price_and_location():
    offer = parse_ad({"list_id": 1, "subject": "Donne canapé", "price": [], "location": {}})
    assert offer.price is None and offer.location is None
    assert offer.condition is Condition.UNKNOWN


def test_leboncoin_pro_seller_is_detected():
    ad = dict(LBC_AD, owner={"name": "Cycles SARL", "type": "pro"})
    assert parse_ad(ad).seller_kind is SellerKind.PRO


def test_vinted_item_counts_the_buyer_protection_fee():
    offer = parse_vinted(VINTED_ITEM)
    assert offer.price == 38.0
    assert offer.shipping_cost == 5.5
    assert offer.total_price == 43.5
    assert offer.condition is Condition.VERY_GOOD
    assert offer.shipping_available and offer.location is None
    assert offer.url.endswith("/items/5566778899-sweat-carhartt")
    assert offer.published_at is not None


def test_vinted_unknown_status_stays_unknown():
    offer = parse_vinted(dict(VINTED_ITEM, status="Trop bien"))
    assert offer.condition is Condition.UNKNOWN


def test_ebay_item_is_decoded_with_shipping_and_location_hint():
    offer = parse_ebay(EBAY_ITEM)
    assert offer.price == 119.90
    assert offer.shipping_cost == 6.90
    assert offer.total_price == 126.80
    assert offer.condition is Condition.NEW
    assert offer.raw["location"] == "69003, Lyon, FR"
    assert offer.published_at.year == 2026


def test_ebay_falls_back_on_the_condition_label():
    offer = parse_ebay(dict(EBAY_ITEM, conditionId="9999", condition="Used"))
    assert offer.condition is Condition.GOOD


def test_facebook_card_splits_price_title_and_city():
    offer = parse_card(FB_CARD)
    assert offer.price == 450.0
    assert offer.title == "Vélo électrique Moustache Samedi"
    assert offer.raw["city"] == "Villeurbanne, Auvergne-Rhône-Alpes"
    assert offer.source_id == "998877665544"


def test_facebook_handles_thousand_separators_and_free_items():
    assert parse_card(dict(FB_CARD, text=["1 250 €", "Vélo cargo", "Lyon"])).price == 1250.0
    assert parse_card(dict(FB_CARD, text=["Gratuit", "Vieux vélo", "Lyon"])).price == 0.0
    assert parse_card(dict(FB_CARD, text=["Vélo sans prix"])).price is None


def test_facebook_detects_delivery_mention():
    offer = parse_card(dict(FB_CARD, text=["450 €", "Vélo", "Livraison disponible", "Lyon"]))
    assert offer.shipping_available


# --- Vinted: la séquence de requêtes réellement émise ------------------------
# Faute de pouvoir appeler le site, on vérifie que la requête construite est
# la bonne: page d'accueil pour la session, puis /api/v2/catalog/items.

VINTED_CATALOG = {"items": [VINTED_ITEM], "pagination": {"total_entries": 1}}


def _vinted_source(pages):
    """Une source Vinted branchée sur un transport simulé, qui trace les appels."""
    import httpx

    from offers.sources.base import SourceContext
    from offers.sources.vinted import VintedSource

    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/":
            return httpx.Response(200, headers={"set-cookie": "_vinted_fr_session=abc; Path=/"},
                                  text="<html>accueil</html>")
        page = int(request.url.params.get("page", 1))
        return httpx.Response(200, json=pages[page - 1] if page <= len(pages) else {"items": []})

    source = VintedSource(SourceContext(settings={}))
    # On ne remplace que le transport: garder les en-têtes réels du client est
    # tout l'intérêt du test, qui vérifie ce qui part sur le réseau.
    source.client._client = httpx.Client(
        transport=httpx.MockTransport(handler),
        headers=source.client._client.headers,
        follow_redirects=True,
    )
    source.client.limiter.min_interval_s = 0
    return source, seen


def test_vinted_fetches_a_session_before_calling_the_api():
    from offers.models import SearchQuery

    source, seen = _vinted_source([VINTED_CATALOG])
    offers = list(source.search(SearchQuery(keywords="sweat carhartt", limit_per_source=5)))

    assert [r.url.path for r in seen] == ["/", "/api/v2/catalog/items"]
    assert seen[0].url.host == "www.vinted.fr"
    assert len(offers) == 1 and offers[0].title == "Sweat Carhartt taille M"


def test_vinted_sends_the_expected_search_parameters():
    from offers.models import SearchQuery

    source, seen = _vinted_source([VINTED_CATALOG])
    list(source.search(SearchQuery(
        keywords="sweat carhartt", min_price=10, max_price=60, limit_per_source=5
    )))

    params = seen[1].url.params
    assert params["search_text"] == "sweat carhartt"
    assert params["price_from"] == "10" and params["price_to"] == "60"
    assert params["per_page"] == "5" and params["currency"] == "EUR"
    assert params["order"] == "newest_first"
    assert seen[1].headers["accept"] == "application/json"


def test_vinted_stops_on_a_short_page_without_asking_for_the_next():
    """Une page incomplète est la dernière: la requête suivante est gâchée."""
    from offers.models import SearchQuery

    source, seen = _vinted_source([VINTED_CATALOG, {"items": []}])
    offers = list(source.search(SearchQuery(keywords="sweat", limit_per_source=200)))
    assert len(offers) == 1
    assert [r.url.params.get("page") for r in seen[1:]] == ["1"]


def test_vinted_follows_a_full_page_to_the_next_one():
    from offers.models import SearchQuery

    full = {"items": [dict(VINTED_ITEM, id=i) for i in range(96)]}
    source, seen = _vinted_source([full, VINTED_CATALOG])
    offers = list(source.search(SearchQuery(keywords="sweat", limit_per_source=200)))
    assert [r.url.params.get("page") for r in seen[1:]] == ["1", "2"]
    assert len(offers) == 97


def test_vinted_reuses_the_session_across_pages():
    from offers.models import SearchQuery

    full = {"items": [dict(VINTED_ITEM, id=i) for i in range(96)]}
    source, seen = _vinted_source([full, full, VINTED_CATALOG])
    list(source.search(SearchQuery(keywords="sweat", limit_per_source=300)))
    assert [r.url.path for r in seen].count("/") == 1  # une seule visite d'accueil
    assert len(seen) == 4
