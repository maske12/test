"""Mémoire des annonces déjà vues, pour ne signaler que les nouveautés.

Une base SQLite unique suffit: on ne stocke que l'identifiant, le prix et la
date de première apparition, par recherche enregistrée. C'est ce qui permet
à `offers watch` de n'alerter que sur ce qui vient de sortir, et de repérer
les baisses de prix sur les annonces déjà connues.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .models import Offer

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
    search TEXT NOT NULL,
    uid TEXT NOT NULL,
    price REAL,
    title TEXT,
    url TEXT,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    PRIMARY KEY (search, uid)
);
CREATE INDEX IF NOT EXISTS seen_by_search ON seen(search, last_seen);
"""


class Store:
    """Accès SQLite, ouvert et refermé autour de chaque opération."""

    def __init__(self, path: Path | str = "offers.db") -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def classify(self, search: str, offers: list[Offer]) -> tuple[list[Offer], list[Offer]]:
        """Sépare les annonces en (nouvelles, prix en baisse) sans rien écrire."""
        if not offers:
            return [], []
        with closing(self._connect()) as conn:
            known = {
                row["uid"]: row["price"]
                for row in conn.execute("SELECT uid, price FROM seen WHERE search = ?", (search,))
            }
        fresh, cheaper = [], []
        for offer in offers:
            if offer.uid not in known:
                fresh.append(offer)
                continue
            before, now = known[offer.uid], offer.price
            if before is not None and now is not None and now < before - 0.01:
                offer.flags.append(f"baisse de prix: {before:.0f} € → {now:.0f} €")
                cheaper.append(offer)
        return fresh, cheaper

    def remember(self, search: str, offers: list[Offer]) -> None:
        """Enregistre ou rafraîchit les annonces vues lors de ce passage."""
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            (search, o.uid, o.price, o.title, o.url, now, now)
            for o in offers
        ]
        with closing(self._connect()) as conn:
            conn.executemany(
                """
                INSERT INTO seen (search, uid, price, title, url, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(search, uid) DO UPDATE SET
                    price = excluded.price,
                    last_seen = excluded.last_seen
                """,
                rows,
            )
            conn.commit()

    def count(self, search: str) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM seen WHERE search = ?", (search,)).fetchone()
        return int(row["n"])

    def forget(self, search: str) -> int:
        with closing(self._connect()) as conn:
            cursor = conn.execute("DELETE FROM seen WHERE search = ?", (search,))
            conn.commit()
        return cursor.rowcount
