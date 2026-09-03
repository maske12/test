"""Fixtures partagées: des annonces plausibles, sans réseau."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from offers.models import Condition, GeoPoint, Offer, SellerKind  # noqa: E402

LYON = GeoPoint(45.7578, 4.8320, "Lyon", "Lyon", "69000")
VILLEURBANNE = GeoPoint(45.7719, 4.8902, "Villeurbanne", "Villeurbanne", "69100")
PARIS = GeoPoint(48.8566, 2.3522, "Paris", "Paris", "75000")


def make_offer(
    source: str = "leboncoin",
    source_id: str = "1",
    title: str = "Vélo électrique Decathlon Elops 920",
    price: float | None = 800.0,
    *,
    condition: Condition = Condition.GOOD,
    location: GeoPoint | None = LYON,
    distance_km: float | None = 4.0,
    age_days: float = 2.0,
    images: int = 4,
    description: str = "Vélo en bon état, batterie récente, révisé chez un professionnel.",
    shipping: bool = False,
    shipping_cost: float | None = None,
    seller: str = "Camille",
    seller_kind: SellerKind = SellerKind.PRIVATE,
) -> Offer:
    return Offer(
        source=source,
        source_id=source_id,
        title=title,
        description=description,
        price=price,
        url=f"https://example.test/{source}/{source_id}",
        condition=condition,
        location=location,
        distance_km=distance_km,
        shipping_available=shipping,
        shipping_cost=shipping_cost,
        seller_name=seller,
        seller_kind=seller_kind,
        published_at=datetime.now(timezone.utc) - timedelta(days=age_days),
        image_url="https://example.test/img.jpg",
        images_count=images,
    )


@pytest.fixture
def offer():
    return make_offer()


@pytest.fixture
def population():
    """Six vélos comparables autour de 800 €, plus une très bonne affaire."""
    prices = [750, 780, 800, 820, 900, 950]
    offers = [
        make_offer(source_id=str(i), price=float(p), distance_km=3.0 + i)
        for i, p in enumerate(prices)
    ]
    offers.append(make_offer(source_id="deal", price=520.0, distance_km=2.0))
    return offers
