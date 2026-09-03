#!/usr/bin/env python3
"""Génère un rapport d'exemple à partir de données fictives, sans réseau.

    python examples/demo_report.py && open reports/demo.html

Utile pour voir le rendu du classement et de la décomposition du score avant
d'avoir configuré la moindre plateforme.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from offers.dedupe import deduplicate  # noqa: E402
from offers.models import (  # noqa: E402
    Condition,
    GeoPoint,
    Offer,
    SearchQuery,
    SearchResult,
    SellerKind,
    SourceReport,
)
from offers.report import print_table, render_html, render_json  # noqa: E402
from offers.scoring import rank  # noqa: E402

LYON = GeoPoint(45.7578, 4.8320, "Lyon", "Lyon", "69000")

# (source, titre, prix, distance, état, âge en jours, photos, vendeur)
SAMPLE = [
    ("leboncoin", "Moustache Samedi 27 Xroad — batterie 500Wh", 1450, 3.1, Condition.VERY_GOOD, 1, 8, "Camille"),
    ("leboncoin", "Vélo électrique Decathlon Elops 920 E", 780, 11.4, Condition.GOOD, 4, 5, "Dominique"),
    ("leboncoin", "VAE Nakamura E-City révisé garantie 6 mois", 690, 18.9, Condition.GOOD, 12, 3, "Cycles du Rhône"),
    ("leboncoin", "Vélo électrique Decathlon Elops 920 E batterie neuve", 830, 7.2, Condition.VERY_GOOD, 2, 6, "Alex"),
    ("facebook", "Vélo électrique Decathlon Elops 920 E", 795, 11.4, Condition.UNKNOWN, 4, 1, ""),
    ("facebook", "Vélo electrique", 120, 5.5, Condition.UNKNOWN, 1, 1, ""),
    ("ebay", "Vélo électrique pliant Fiido D11 neuf", 999, None, Condition.NEW, 20, 9, "velo_store_fr"),
    ("ebay", "Kit moteur vélo électrique Bafang 250W", 245, None, Condition.NEW, 8, 4, "ebike_parts"),
    ("leboncoin", "Vélo électrique Gitane e-Verso, peu servi", 1100, 24.6, Condition.LIKE_NEW, 6, 7, "Sam"),
    ("leboncoin", "Vélo électrique O2Feel iSwan City, entretien à jour", 1250, 14.0, Condition.VERY_GOOD, 9, 5, "Noa"),
]


def build_offers() -> list[Offer]:
    now = datetime.now(timezone.utc)
    offers = []
    for i, (source, title, price, distance, condition, age, photos, seller) in enumerate(SAMPLE):
        shipping = source == "ebay"
        offers.append(
            Offer(
                source=source,
                source_id=f"demo-{i}",
                title=title,
                description="Annonce de démonstration, générée localement." if photos > 2 else "",
                price=float(price),
                url=f"https://example.test/{source}/demo-{i}",
                condition=condition,
                location=None if distance is None else LYON,
                distance_km=distance,
                shipping_available=shipping,
                shipping_cost=14.9 if shipping else None,
                seller_name=seller,
                seller_kind=SellerKind.PRO if "store" in seller or "Cycles" in seller else SellerKind.PRIVATE,
                published_at=now - timedelta(days=age),
                images_count=photos,
            )
        )
    return offers


def main() -> int:
    query = SearchQuery(
        keywords="vélo électrique",
        near="Lyon",
        origin=LYON,
        radius_km=30,
        max_price=1500,
        exclude=["kit moteur"],
    )
    collected = build_offers()
    kept = [o for o in collected if query.accepts(o)]
    ranked = rank(deduplicate(kept), query.radius_km, population=kept)

    now = datetime.now(timezone.utc)
    result = SearchResult(
        query=query,
        offers=ranked,
        reports=[
            SourceReport("leboncoin", ok=True, fetched=6, kept=6, elapsed_s=2.1),
            SourceReport("facebook", ok=True, fetched=2, kept=2, elapsed_s=4.4),
            SourceReport("ebay", ok=True, fetched=2, kept=1, elapsed_s=0.8),
            SourceReport("vinted", ok=False, message="démonstration: source non interrogée"),
        ],
        started_at=now,
        finished_at=now,
    )

    print_table(result)
    print(f"  rapport HTML: {render_html(result, Path('reports/demo.html'))}")
    print(f"  export JSON : {render_json(result, Path('reports/demo.json'))}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
