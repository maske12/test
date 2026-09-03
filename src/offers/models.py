"""Types partagés par tout le pipeline.

Chaque source normalise ses résultats vers `Offer`; tout le reste du code
(distance, dédoublonnage, scoring, rapport) ne connaît que ce type.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class Condition(str, Enum):
    """État de l'article, normalisé entre plateformes."""

    NEW = "neuf"
    LIKE_NEW = "comme neuf"
    VERY_GOOD = "très bon état"
    GOOD = "bon état"
    FAIR = "état correct"
    FOR_PARTS = "pour pièces"
    UNKNOWN = "non précisé"

    @property
    def is_new(self) -> bool:
        return self is Condition.NEW

    @property
    def quality(self) -> float:
        """0..1 — sert de composante au score. `UNKNOWN` reste neutre."""
        return {
            Condition.NEW: 1.0,
            Condition.LIKE_NEW: 0.9,
            Condition.VERY_GOOD: 0.75,
            Condition.GOOD: 0.6,
            Condition.FAIR: 0.4,
            Condition.FOR_PARTS: 0.1,
            Condition.UNKNOWN: 0.5,
        }[self]


class SellerKind(str, Enum):
    PRIVATE = "particulier"
    PRO = "professionnel"
    UNKNOWN = "inconnu"


@dataclass(frozen=True)
class GeoPoint:
    """Un point géographique et son libellé lisible."""

    lat: float
    lon: float
    label: str = ""
    city: str = ""
    postal_code: str = ""

    def distance_km(self, other: "GeoPoint") -> float:
        """Distance orthodromique (haversine) en kilomètres."""
        radius = 6371.0088
        lat1, lon1, lat2, lon2 = map(math.radians, (self.lat, self.lon, other.lat, other.lon))
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
        return 2 * radius * math.asin(min(1.0, math.sqrt(h)))


_WORD_RE = re.compile(r"[a-z0-9]+")
# Mots qui n'aident jamais à distinguer deux annonces l'une de l'autre.
_STOPWORDS = frozenset(
    """
    a au aux avec ce ces dans de des du elle en et eux il je la le les leur lui ma mais me
    meme mes moi mon ne nos notre nous on ou par pas pour qu que qui sa se ses son sur ta te
    tes toi ton tu un une vos votre vous c d j l m n s t y ete etre avoir
    tres bon etat neuf occasion vends vend vendre urgent cause depart tbe parfait super
    the and for with new used sale
    """.split()
)


def normalize_text(value: str) -> str:
    """Minuscule, sans accent, sans ponctuation — base de toutes les comparaisons."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    ascii_only = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(_WORD_RE.findall(ascii_only.lower()))


def significant_tokens(value: str) -> frozenset[str]:
    """Tokens porteurs de sens d'un titre, pour comparer deux annonces."""
    return frozenset(t for t in normalize_text(value).split() if t not in _STOPWORDS and len(t) > 1)


@dataclass
class Offer:
    """Une annonce normalisée, quelle que soit sa plateforme d'origine."""

    source: str
    source_id: str
    title: str
    price: float | None
    url: str
    currency: str = "EUR"
    description: str = ""
    condition: Condition = Condition.UNKNOWN
    location: GeoPoint | None = None
    distance_km: float | None = None
    shipping_available: bool = False
    shipping_cost: float | None = None
    seller_name: str = ""
    seller_kind: SellerKind = SellerKind.UNKNOWN
    published_at: datetime | None = None
    image_url: str = ""
    images_count: int = 0
    # Renseignés plus tard par le pipeline.
    score: float = 0.0
    score_breakdown: dict[str, float] = field(default_factory=dict)
    reference_price: float | None = None
    #: prix trop bas pour être crédible face aux annonces comparables
    suspicious: bool = False
    flags: list[str] = field(default_factory=list)
    duplicates: list["Offer"] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def uid(self) -> str:
        """Identifiant stable d'une annonce, réutilisé pour le suivi des nouveautés."""
        return f"{self.source}:{self.source_id}"

    @property
    def fingerprint(self) -> str:
        """Empreinte du *contenu*, pour repérer une même annonce republiée."""
        tokens = " ".join(sorted(significant_tokens(self.title)))
        price = "" if self.price is None else f"{round(self.price)}"
        return hashlib.sha1(f"{tokens}|{price}".encode()).hexdigest()[:16]

    @property
    def total_price(self) -> float | None:
        """Prix livraison comprise quand elle est connue."""
        if self.price is None:
            return None
        # Arrondi au centime: sans lui, les comparaisons de prix héritent du
        # bruit des flottants (119.9 + 6.9 = 126.80000000000001).
        return round(self.price + (self.shipping_cost or 0.0), 2)

    @property
    def age_days(self) -> float | None:
        if self.published_at is None:
            return None
        published = self.published_at
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - published
        return max(0.0, delta.total_seconds() / 86400)

    @property
    def other_sources(self) -> list[str]:
        """Autres plateformes où la même annonce a été retrouvée."""
        return sorted({d.source for d in self.duplicates} - {self.source})


@dataclass
class SearchQuery:
    """Ce que l'utilisateur cherche."""

    keywords: str
    exclude: list[str] = field(default_factory=list)
    min_price: float | None = None
    max_price: float | None = None
    near: str = ""
    origin: GeoPoint | None = None
    radius_km: float | None = None
    conditions: list[Condition] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    limit_per_source: int = 60
    include_shipping: bool = True
    include_unlocated: bool = True
    include_pro: bool = True

    @property
    def exclude_tokens(self) -> list[str]:
        return [normalize_text(x) for x in self.exclude if normalize_text(x)]

    def matches_text(self, offer: Offer) -> bool:
        """Filtre côté client: les API renvoient souvent large."""
        haystack = normalize_text(f"{offer.title} {offer.description}")
        return not any(token in haystack for token in self.exclude_tokens)

    def matches_price(self, offer: Offer) -> bool:
        price = offer.price
        if price is None:
            # Une annonce sans prix (« à donner », « me contacter ») reste
            # exploitable, sauf si l'utilisateur impose un prix plancher.
            return self.min_price is None
        if self.min_price is not None and price < self.min_price:
            return False
        if self.max_price is not None and price > self.max_price:
            return False
        return True

    def matches_condition(self, offer: Offer) -> bool:
        if not self.conditions:
            return True
        if offer.condition is Condition.UNKNOWN:
            return True  # on ne jette pas une annonce parce qu'elle est imprécise
        return offer.condition in self.conditions

    def matches_distance(self, offer: Offer) -> bool:
        if self.radius_km is None:
            return True
        if offer.distance_km is None:
            # Pas de localisation: on garde si l'annonce est expédiable
            # (Vinted, eBay) et que l'utilisateur l'accepte.
            if offer.shipping_available and self.include_shipping:
                return True
            return self.include_unlocated
        return offer.distance_km <= self.radius_km

    def accepts(self, offer: Offer) -> bool:
        if not self.include_pro and offer.seller_kind is SellerKind.PRO:
            return False
        return (
            self.matches_text(offer)
            and self.matches_price(offer)
            and self.matches_condition(offer)
            and self.matches_distance(offer)
        )


@dataclass
class SourceReport:
    """Ce qu'une source a réussi (ou non) à faire pendant une recherche."""

    name: str
    ok: bool
    fetched: int = 0
    kept: int = 0
    elapsed_s: float = 0.0
    message: str = ""


@dataclass
class SearchResult:
    query: SearchQuery
    offers: list[Offer]
    reports: list[SourceReport]
    started_at: datetime
    finished_at: datetime

    @property
    def duration_s(self) -> float:
        return (self.finished_at - self.started_at).total_seconds()

    @property
    def failures(self) -> list[SourceReport]:
        return [r for r in self.reports if not r.ok]
