"""eBay — API Browse officielle.

La seule source entièrement légitime et documentée du lot: clé d'application
gratuite, quotas publics, neuf et occasion, et un filtre de retrait en main
propre par code postal + rayon.

Identifiants attendus dans l'environnement ou le fichier de config:
`EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` (App ID et Cert ID d'une application
de production sur developer.ebay.com).
"""

from __future__ import annotations

import base64
import logging
import os
import time
from datetime import datetime
from typing import Any, Iterable

from ..models import Condition, Offer, SellerKind
from ..net import HttpClient
from .base import Source

log = logging.getLogger(__name__)

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
SCOPE = "https://api.ebay.com/oauth/api_scope"
PAGE_SIZE = 100

_CONDITION_IDS = {
    "1000": Condition.NEW,
    "1500": Condition.NEW,  # « Neuf (autre) »
    "1750": Condition.NEW,
    "2000": Condition.LIKE_NEW,  # reconditionné constructeur
    "2010": Condition.LIKE_NEW,
    "2020": Condition.VERY_GOOD,
    "2030": Condition.GOOD,
    "2500": Condition.GOOD,  # reconditionné vendeur
    "2750": Condition.GOOD,
    "3000": Condition.GOOD,  # occasion
    "4000": Condition.VERY_GOOD,
    "5000": Condition.GOOD,
    "6000": Condition.FAIR,
    "7000": Condition.FOR_PARTS,
}


class EbaySource(Source):
    name = "ebay"
    label = "eBay"
    supports_radius = True  # uniquement pour le retrait en main propre
    shipping_first = True

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.client_id = self.settings.get("client_id") or os.environ.get("EBAY_CLIENT_ID", "")
        self.client_secret = self.settings.get("client_secret") or os.environ.get(
            "EBAY_CLIENT_SECRET", ""
        )
        self.marketplace = self.settings.get("marketplace", "EBAY_FR")
        self.country = self.settings.get("country", "FR")
        self.client = HttpClient(min_interval_s=0.3)
        self._token = ""
        self._token_expiry = 0.0

    def availability(self) -> tuple[bool, str]:
        if not (self.client_id and self.client_secret):
            return False, (
                "identifiants manquants — définis EBAY_CLIENT_ID et EBAY_CLIENT_SECRET "
                "(clé gratuite sur developer.ebay.com)"
            )
        return True, ""

    def _access_token(self) -> str:
        """Jeton client_credentials, réutilisé jusqu'à 60 s avant expiration."""
        if self._token and time.time() < self._token_expiry - 60:
            return self._token
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        response = self.client.post(
            TOKEN_URL,
            headers={
                "Authorization": f"Basic {basic}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"grant_type": "client_credentials", "scope": SCOPE},
        )
        payload = response.json()
        if "access_token" not in payload:
            raise RuntimeError(f"eBay a refusé les identifiants: {payload}")
        self._token = payload["access_token"]
        self._token_expiry = time.time() + float(payload.get("expires_in", 7200))
        return self._token

    def search(self, query) -> Iterable[Offer]:
        headers = {
            "Authorization": f"Bearer {self._access_token()}",
            "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
        }
        postal = query.origin.postal_code if query.origin else ""
        if postal:
            headers["X-EBAY-C-ENDUSERCTX"] = (
                f"contextualLocation=country%3D{self.country}%2Czip%3D{postal}"
            )

        offers: list[Offer] = []
        offset = 0
        while len(offers) < query.limit_per_source:
            params = {
                "q": query.keywords,
                "limit": min(PAGE_SIZE, query.limit_per_source - len(offers)),
                "offset": offset,
                "sort": self.settings.get("sort", "price"),
            }
            filters = self._filters(query)
            if filters:
                params["filter"] = ",".join(filters)
            data = self.client.get(SEARCH_URL, headers=headers, params=params).json()
            items = data.get("itemSummaries") or []
            if not items:
                break
            offers.extend(parse_item(item) for item in items)
            offset += len(items)
            if offset >= int(data.get("total", 0)):
                break
        return offers[: query.limit_per_source]

    def _filters(self, query) -> list[str]:
        filters = [f"deliveryCountry:{self.country}"]
        low = "" if query.min_price is None else f"{query.min_price:g}"
        high = "" if query.max_price is None else f"{query.max_price:g}"
        if low or high:
            filters.append(f"price:[{low}..{high}]")
            filters.append("priceCurrency:EUR")
        wanted = {c for c in query.conditions}
        if wanted and not (wanted & {Condition.UNKNOWN}):
            codes = {"NEW" if c.is_new else "USED" for c in wanted}
            filters.append("conditions:{%s}" % "|".join(sorted(codes)))
        return filters


def parse_item(item: dict[str, Any]) -> Offer:
    """Convertit un `itemSummary` eBay en `Offer`."""
    price = _amount(item.get("price"))
    location = item.get("itemLocation") or {}
    seller = item.get("seller") or {}
    shipping = (item.get("shippingOptions") or [{}])[0]
    shipping_cost = _amount(shipping.get("shippingCost"))

    hint_parts = [
        str(location.get("postalCode") or ""),
        str(location.get("city") or ""),
        str(location.get("country") or ""),
    ]
    return Offer(
        source="ebay",
        source_id=str(item.get("itemId", "")),
        title=item.get("title", "") or "",
        description=item.get("shortDescription", "") or "",
        price=price,
        url=item.get("itemWebUrl", "") or "",
        condition=_condition_of(item),
        location=None,  # géocodé plus tard à partir du code postal
        shipping_available=bool(shipping.get("shippingCostType")) or shipping_cost is not None,
        shipping_cost=shipping_cost,
        seller_name=seller.get("username", "") or "",
        # eBay ne distingue pas fiablement pro/particulier sur ce point d'entrée.
        seller_kind=SellerKind.UNKNOWN,
        published_at=_parse_date(item.get("itemCreationDate")),
        image_url=(item.get("image") or {}).get("imageUrl", "") or "",
        images_count=1 + len(item.get("additionalImages") or []),
        raw={"location": ", ".join(p for p in hint_parts if p)},
    )


def _amount(value: Any) -> float | None:
    if not isinstance(value, dict):
        return None
    raw = value.get("value")
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _condition_of(item: dict[str, Any]) -> Condition:
    code = str(item.get("conditionId", "") or "")
    if code in _CONDITION_IDS:
        return _CONDITION_IDS[code]
    label = str(item.get("condition", "") or "").strip().lower()
    if label.startswith("new") or label.startswith("neuf"):
        return Condition.NEW
    if "parts" in label or "pièces" in label:
        return Condition.FOR_PARTS
    if label:
        return Condition.GOOD
    return Condition.UNKNOWN


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
