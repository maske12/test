"""Leboncoin — API interne `finder/search`.

C'est la seule des quatre sources à filtrer nativement par rayon autour d'un
point (lat/lng + rayon en mètres), donc la plus précise pour la distance.

Elle est en revanche protégée par DataDome: l'appel HTTP direct passe parfois,
souvent non. Dans ce cas la source bascule sur un navigateur Playwright
(`--browser`), qui charge le site puis émet la requête depuis la page — les
cookies anti-bot sont alors valides.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Iterable

from ..models import Condition, GeoPoint, Offer, SellerKind
from ..net import Blocked, HttpClient
from .base import Source

log = logging.getLogger(__name__)

API_URL = "https://api.leboncoin.fr/finder/search"
WEB_URL = "https://www.leboncoin.fr"
# Clé publique du client web, visible dans le bundle JS du site.
API_KEY = "ba0c2dad52b3ec"

PAGE_SIZE = 35

# `item_condition` renvoie un code numérique selon les catégories.
_CONDITION_CODES = {
    "1": Condition.NEW,
    "2": Condition.LIKE_NEW,
    "3": Condition.VERY_GOOD,
    "4": Condition.GOOD,
    "5": Condition.FAIR,
}
_CONDITION_LABELS = {
    "neuf": Condition.NEW,
    "comme neuf": Condition.LIKE_NEW,
    "tres bon etat": Condition.VERY_GOOD,
    "très bon état": Condition.VERY_GOOD,
    "bon etat": Condition.GOOD,
    "bon état": Condition.GOOD,
    "satisfaisant": Condition.FAIR,
    "etat correct": Condition.FAIR,
    "pour pieces": Condition.FOR_PARTS,
    "pour pièces": Condition.FOR_PARTS,
}


class LeboncoinSource(Source):
    name = "leboncoin"
    label = "Leboncoin"
    supports_radius = True

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.client = HttpClient(
            min_interval_s=1.5,
            headers={
                "api_key": self.settings.get("api_key", API_KEY),
                "Content-Type": "application/json",
                "Origin": WEB_URL,
                "Referer": f"{WEB_URL}/recherche",
            },
        )
        self._page = None  # navigateur Playwright, ouvert à la demande

    def search(self, query) -> Iterable[Offer]:
        offers: list[Offer] = []
        offset = 0
        while len(offers) < query.limit_per_source:
            payload = self._payload(query, offset)
            data = self._call(payload)
            ads = data.get("ads") or []
            if not ads:
                break
            offers.extend(parse_ad(ad) for ad in ads)
            offset += PAGE_SIZE
            if offset >= min(int(data.get("total", 0)), 1000):
                break
        return offers[: query.limit_per_source]

    def _payload(self, query, offset: int) -> dict[str, Any]:
        filters: dict[str, Any] = {
            "enums": {"ad_type": ["offer"]},
            "keywords": {"text": query.keywords},
        }
        if query.origin and query.radius_km:
            filters["location"] = {
                "area": {
                    "lat": query.origin.lat,
                    "lng": query.origin.lon,
                    "radius": int(query.radius_km * 1000),
                }
            }
        price_range: dict[str, float] = {}
        if query.min_price is not None:
            price_range["min"] = int(query.min_price)
        if query.max_price is not None:
            price_range["max"] = int(query.max_price)
        if price_range:
            filters["ranges"] = {"price": price_range}
        category = self.settings.get("category_id")
        if category:
            filters["category"] = {"id": str(category)}
        if not query.include_pro:
            filters["owner_type"] = "private"
        return {
            "filters": filters,
            "limit": PAGE_SIZE,
            "limit_alu": 0,
            "offset": offset,
            "sort_by": self.settings.get("sort_by", "relevance"),
            "sort_order": "desc",
        }

    def _call(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Appel HTTP direct, avec repli navigateur si DataDome bloque."""
        try:
            return self.client.post(API_URL, json=payload).json()
        except Blocked:
            if not self.ctx.browser:
                raise Blocked(
                    "Leboncoin bloque l'appel direct (DataDome). "
                    "Relance avec --browser pour passer par un navigateur."
                )
            log.debug("bascule sur le navigateur pour Leboncoin")
            return self._call_via_browser(payload)

    def _call_via_browser(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Émet la requête depuis la page: les cookies anti-bot s'appliquent."""
        page = self._ensure_page()
        result = page.evaluate(
            """async ({url, key, body}) => {
                const res = await fetch(url, {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json', 'api_key': key},
                    body: JSON.stringify(body),
                });
                return {status: res.status, text: await res.text()};
            }""",
            {"url": API_URL, "key": self.settings.get("api_key", API_KEY), "body": payload},
        )
        if result["status"] != 200:
            raise Blocked(f"Leboncoin a répondu {result['status']} même via le navigateur")
        return json.loads(result["text"])

    def _ensure_page(self):
        if self._page is not None:
            return self._page
        from ..browser import open_page  # import tardif: Playwright est optionnel

        self._page = open_page(WEB_URL, headless=self.settings.get("headless", True))
        return self._page

    def close(self) -> None:
        self.client.close()
        if self._page is not None:
            from ..browser import close_page

            close_page(self._page)
            self._page = None


def parse_ad(ad: dict[str, Any]) -> Offer:
    """Convertit une annonce brute Leboncoin en `Offer`."""
    prices = ad.get("price") or []
    price = float(prices[0]) if prices else None
    loc = ad.get("location") or {}
    point = None
    if loc.get("lat") is not None and loc.get("lng") is not None:
        point = GeoPoint(
            lat=float(loc["lat"]),
            lon=float(loc["lng"]),
            label=", ".join(x for x in (loc.get("city"), loc.get("zipcode")) if x),
            city=loc.get("city", "") or "",
            postal_code=str(loc.get("zipcode", "") or ""),
        )
    owner = ad.get("owner") or {}
    images = ad.get("images") or {}
    return Offer(
        source="leboncoin",
        source_id=str(ad.get("list_id", "")),
        title=ad.get("subject", "") or "",
        description=ad.get("body", "") or "",
        price=price,
        url=ad.get("url", "") or "",
        condition=_condition_of(ad),
        location=point,
        shipping_available=bool(ad.get("has_phone") is None and _is_shippable(ad)),
        seller_name=owner.get("name", "") or "",
        seller_kind=SellerKind.PRO if owner.get("type") == "pro" else SellerKind.PRIVATE,
        published_at=_parse_date(ad.get("first_publication_date")),
        image_url=images.get("thumb_url", "") or images.get("small_url", "") or "",
        images_count=int(images.get("nb_images", 0) or 0),
        raw={"city": loc.get("city", ""), "zipcode": loc.get("zipcode", "")},
    )


def _is_shippable(ad: dict[str, Any]) -> bool:
    for attr in ad.get("attributes") or []:
        if attr.get("key") in ("shippable", "colisage") and str(attr.get("value")).lower() in (
            "true",
            "1",
            "oui",
        ):
            return True
    return False


def _condition_of(ad: dict[str, Any]) -> Condition:
    for attr in ad.get("attributes") or []:
        if attr.get("key") not in ("item_condition", "condition", "etat"):
            continue
        value = str(attr.get("value", "")).strip()
        if value in _CONDITION_CODES:
            return _CONDITION_CODES[value]
        label = str(attr.get("value_label", "") or value).strip().lower()
        if label in _CONDITION_LABELS:
            return _CONDITION_LABELS[label]
    return Condition.UNKNOWN


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None
