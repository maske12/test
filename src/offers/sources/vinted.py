"""Vinted — API JSON `catalog/items` (non officielle mais stable).

Vinted fonctionne à l'envoi postal: une annonce n'a pratiquement jamais de
coordonnées. Ces offres sont donc marquées « expédition » et ne sont retenues
sous un filtre de rayon que si l'utilisateur accepte les envois
(`--include-shipping`, actif par défaut).

L'API exige un cookie de session obtenu en visitant la page d'accueil.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Iterable

from ..models import Condition, Offer, SellerKind
from ..net import HttpClient
from .base import Source

log = logging.getLogger(__name__)

DEFAULT_DOMAIN = "www.vinted.fr"
PAGE_SIZE = 96

_STATUS_LABELS = {
    "neuf avec étiquette": Condition.NEW,
    "neuf, avec étiquette": Condition.NEW,
    "new with tags": Condition.NEW,
    "neuf sans étiquette": Condition.LIKE_NEW,
    "neuf, sans étiquette": Condition.LIKE_NEW,
    "new without tags": Condition.LIKE_NEW,
    "très bon état": Condition.VERY_GOOD,
    "very good": Condition.VERY_GOOD,
    "bon état": Condition.GOOD,
    "good": Condition.GOOD,
    "satisfaisant": Condition.FAIR,
    "satisfactory": Condition.FAIR,
}


class VintedSource(Source):
    name = "vinted"
    label = "Vinted"
    shipping_first = True

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.domain = self.settings.get("domain", DEFAULT_DOMAIN)
        self.base = f"https://{self.domain}"
        self.client = HttpClient(
            min_interval_s=1.0,
            headers={"Referer": f"{self.base}/catalog", "Accept": "application/json"},
        )
        self._session_ready = False

    def _ensure_session(self) -> None:
        """La page d'accueil pose les cookies exigés par /api/v2."""
        if self._session_ready:
            return
        self.client.get(self.base, headers={"Accept": "text/html"})
        self._session_ready = True

    def search(self, query) -> Iterable[Offer]:
        self._ensure_session()
        offers: list[Offer] = []
        page = 1
        per_page = min(PAGE_SIZE, query.limit_per_source)
        while len(offers) < query.limit_per_source:
            params: dict[str, Any] = {
                "page": page,
                "per_page": per_page,
                "search_text": query.keywords,
                "order": self.settings.get("order", "newest_first"),
                "currency": "EUR",
            }
            # Vinted attend des nombres simples: `10` et non `10.0`.
            if query.min_price is not None:
                params["price_from"] = f"{query.min_price:g}"
            if query.max_price is not None:
                params["price_to"] = f"{query.max_price:g}"
            data = self.client.get(f"{self.base}/api/v2/catalog/items", params=params).json()
            items = data.get("items") or []
            offers.extend(parse_item(item, self.base) for item in items)
            # Une page incomplète est forcément la dernière: demander la
            # suivante coûte une requête et une seconde de limitation de débit
            # à chaque recherche, pour un résultat toujours vide.
            if len(items) < per_page:
                break
            page += 1
            if page > 10:  # garde-fou: 10 pages suffisent largement
                break
        return offers[: query.limit_per_source]

    def close(self) -> None:
        self.client.close()


def parse_item(item: dict[str, Any], base_url: str = f"https://{DEFAULT_DOMAIN}") -> Offer:
    """Convertit un article brut Vinted en `Offer`."""
    user = item.get("user") or {}
    photo = item.get("photo") or {}
    url = item.get("url") or ""
    if url and not url.startswith("http"):
        url = f"{base_url}{url}"
    elif not url and item.get("path"):
        url = f"{base_url}{item['path']}"

    price = _amount(item.get("price"))
    # `total_item_price` inclut la protection acheteur: c'est ce qui est
    # réellement payé, donc le vrai coût pour comparer aux autres sources.
    total = _amount(item.get("total_item_price"))
    fee = round(total - price, 2) if (total is not None and price is not None) else None

    return Offer(
        source="vinted",
        source_id=str(item.get("id", "")),
        title=item.get("title", "") or "",
        description=" ".join(
            x for x in (item.get("brand_title"), item.get("size_title")) if x
        ),
        price=price,
        url=url,
        condition=_condition_of(item),
        location=None,  # Vinted n'expose pas la localisation du vendeur
        shipping_available=True,
        shipping_cost=fee if fee and fee > 0 else None,
        seller_name=user.get("login", "") or "",
        seller_kind=SellerKind.PRO if user.get("business") else SellerKind.PRIVATE,
        published_at=_parse_ts(item),
        image_url=photo.get("url", "") or "",
        images_count=1 if photo.get("url") else 0,
        raw={"brand": item.get("brand_title", ""), "size": item.get("size_title", "")},
    )


def _amount(value: Any) -> float | None:
    """Le prix est tantôt un nombre, tantôt `{"amount": "12.30"}`."""
    if isinstance(value, dict):
        value = value.get("amount")
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _condition_of(item: dict[str, Any]) -> Condition:
    label = str(item.get("status", "") or "").strip().lower()
    return _STATUS_LABELS.get(label, Condition.UNKNOWN)


def _parse_ts(item: dict[str, Any]) -> datetime | None:
    photo = item.get("photo") or {}
    ts = item.get("created_at_ts") or photo.get("high_resolution", {}).get("timestamp")
    if isinstance(ts, (int, float)):
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    if isinstance(ts, str):
        try:
            return datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None
