"""Facebook Marketplace — désactivé par défaut, à activer en connaissance de cause.

Il n'existe aucune API publique: la seule voie est un navigateur connecté avec
*ton* compte, ce qui contrevient aux conditions d'utilisation de Facebook et
peut entraîner une limitation ou une suspension du compte. La source n'est
donc jamais active sans `--enable-facebook`, et exige une session
préalablement enregistrée par `offers fb-login`.

Marketplace filtre nativement par rayon autour d'un point, ce qui en fait
malgré tout la meilleure source « locale » après Leboncoin.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlencode

from ..models import Condition, GeoPoint, Offer, SellerKind
from .base import Source

log = logging.getLogger(__name__)

BASE_URL = "https://www.facebook.com"
SEARCH_PATH = "/marketplace/search"
DEFAULT_STATE = Path("fb-auth.json")

_PRICE_RE = re.compile(r"(\d[\d\s  .,]*)\s*€")
_FREE_RE = re.compile(r"^(gratuit|free)$", re.IGNORECASE)
_ITEM_ID_RE = re.compile(r"/marketplace/item/(\d+)")

# Script exécuté dans la page: renvoie une carte brute par annonce visible.
_EXTRACT_JS = """
() => {
    const seen = new Set();
    const cards = [];
    for (const a of document.querySelectorAll('a[href*="/marketplace/item/"]')) {
        const m = a.getAttribute('href').match(/\\/marketplace\\/item\\/(\\d+)/);
        if (!m || seen.has(m[1])) continue;
        seen.add(m[1]);
        const img = a.querySelector('img');
        cards.push({
            id: m[1],
            href: a.href.split('?')[0],
            text: (a.innerText || '').split('\\n').map(s => s.trim()).filter(Boolean),
            image: img ? img.src : '',
        });
    }
    return cards;
}
"""


class FacebookSource(Source):
    name = "facebook"
    label = "Facebook Marketplace"
    supports_radius = True
    enabled_by_default = False

    def __init__(self, ctx) -> None:
        super().__init__(ctx)
        self.state_path = Path(self.settings.get("auth_state", DEFAULT_STATE))
        self.enabled = bool(self.settings.get("enabled", False))
        self._page = None

    def availability(self) -> tuple[bool, str]:
        if not self.enabled:
            return False, (
                "désactivée par défaut — scraper Marketplace contredit les CGU de "
                "Facebook et expose ton compte. Active-la avec --enable-facebook."
            )
        if not self.state_path.exists():
            return False, (
                f"aucune session enregistrée dans {self.state_path}. "
                "Lance `offers fb-login` puis réessaie."
            )
        return True, ""

    def search(self, query) -> Iterable[Offer]:
        page = self._ensure_page(query)
        target = query.limit_per_source
        cards: dict[str, dict[str, Any]] = {}
        stagnant = 0
        while len(cards) < target and stagnant < 3:
            before = len(cards)
            for card in page.evaluate(_EXTRACT_JS):
                cards.setdefault(card["id"], card)
            if len(cards) == before:
                stagnant += 1
            else:
                stagnant = 0
            page.mouse.wheel(0, 4000)
            page.wait_for_timeout(1200)

        origin = query.origin
        return [parse_card(card, origin) for card in list(cards.values())[:target]]

    def _ensure_page(self, query):
        if self._page is not None:
            return self._page
        from ..browser import open_page

        self._page = open_page(
            self._search_url(query),
            headless=self.settings.get("headless", True),
            storage_state=self.state_path,
        )
        self._page.wait_for_timeout(2500)
        if "/login" in self._page.url:
            raise RuntimeError(
                "la session Facebook a expiré — relance `offers fb-login`"
            )
        return self._page

    def _search_url(self, query) -> str:
        params: dict[str, Any] = {"query": query.keywords, "exact": "false"}
        if query.origin:
            params["latitude"] = round(query.origin.lat, 5)
            params["longitude"] = round(query.origin.lon, 5)
        if query.radius_km:
            params["radius"] = int(query.radius_km)
        if query.min_price is not None:
            params["minPrice"] = int(query.min_price)
        if query.max_price is not None:
            params["maxPrice"] = int(query.max_price)
        if not query.include_pro:
            params["itemCondition"] = "used_like_new,used_good,used_fair"
        return f"{BASE_URL}{SEARCH_PATH}?{urlencode(params)}"

    def close(self) -> None:
        if self._page is not None:
            from ..browser import close_page

            close_page(self._page)
            self._page = None


def parse_card(card: dict[str, Any], origin: GeoPoint | None = None) -> Offer:
    """Reconstruit une annonce à partir du texte brut d'une carte Marketplace.

    Les classes CSS de Facebook sont obfusquées et changent en permanence; on
    s'appuie donc sur la structure du texte, stable de longue date:
    prix en premier, localisation en dernier, titre au milieu.
    """
    lines = [line for line in card.get("text", []) if line]
    price = _extract_price(lines)
    location_label = _extract_location(lines)
    title = _extract_title(lines, location_label)

    point = None
    if location_label and origin is not None:
        # La ville est géocodée plus tard par le pipeline via `raw`.
        point = None

    return Offer(
        source="facebook",
        source_id=str(card.get("id", "")),
        title=title,
        description="",
        price=price,
        url=card.get("href", "") or "",
        condition=Condition.UNKNOWN,  # non exposé sur la carte de résultat
        location=point,
        shipping_available=any("livraison" in line.lower() for line in lines),
        seller_kind=SellerKind.PRIVATE,
        image_url=card.get("image", "") or "",
        images_count=1 if card.get("image") else 0,
        raw={"city": location_label, "lines": lines},
    )


def _extract_price(lines: list[str]) -> float | None:
    for line in lines:
        if _FREE_RE.match(line):
            return 0.0
        match = _PRICE_RE.search(line)
        if match:
            digits = re.sub(r"[\s  .]", "", match.group(1)).replace(",", ".")
            try:
                return float(digits)
            except ValueError:
                continue
    return None


def _extract_location(lines: list[str]) -> str:
    """La dernière ligne d'une carte est la localisation, sauf si c'est le prix."""
    for line in reversed(lines):
        if _PRICE_RE.search(line) or _FREE_RE.match(line):
            continue
        if len(line) <= 60:
            return line
    return ""


def _extract_title(lines: list[str], location_label: str) -> str:
    candidates = [
        line
        for line in lines
        if line != location_label and not _PRICE_RE.search(line) and not _FREE_RE.match(line)
    ]
    return max(candidates, key=len) if candidates else ""
