"""Orchestration: interroger, filtrer, mesurer, regrouper, classer.

Les sources sont interrogées en parallèle et de façon indépendante: une
plateforme bloquée ou en panne dégrade le résultat, elle ne l'annule pas.
Chaque source rend compte de ce qu'elle a fait dans un `SourceReport`.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .config import CACHE_DIR, Config
from .dedupe import deduplicate
from .geo import Geocoder, annotate_distances
from .models import Offer, SearchQuery, SearchResult, SourceReport
from .net import Blocked, ProxyRefused
from .scoring import rank
from .sources import build_sources, source_names

log = logging.getLogger(__name__)


class Agent:
    """Le moteur complet, réutilisable entre plusieurs recherches."""

    def __init__(
        self,
        config: Config | None = None,
        *,
        browser: bool = False,
        debug: bool = False,
        geocoder: Geocoder | None = None,
    ) -> None:
        self.config = config or Config()
        self.browser = browser
        self.debug = debug
        self.geocoder = geocoder or Geocoder(CACHE_DIR / "geocode.json")

    def resolve_origin(self, query: SearchQuery) -> SearchQuery:
        """Transforme l'adresse saisie en point de référence."""
        if query.origin is None and query.near:
            query.origin = self.geocoder.geocode(query.near)
            if query.origin is None:
                raise ValueError(
                    f"adresse introuvable: {query.near!r}. "
                    "Essaie une ville, un code postal, ou 'ville, pays'."
                )
        return query

    def search(self, query: SearchQuery, *, names: list[str] | None = None) -> SearchResult:
        """Exécute une recherche complète et renvoie le classement final."""
        started = datetime.now(timezone.utc)
        self.resolve_origin(query)

        wanted = names or query.sources or source_names(defaults_only=True)
        sources = build_sources(
            wanted, self.config.source_settings(), browser=self.browser, debug=self.debug
        )

        collected: list[Offer] = []
        reports: list[SourceReport] = []
        try:
            with ThreadPoolExecutor(max_workers=min(4, len(sources) or 1)) as pool:
                for offers, report in pool.map(lambda s: self._run_source(s, query), sources):
                    collected.extend(offers)
                    reports.append(report)
        finally:
            for source in sources:
                try:
                    source.close()
                except Exception as exc:  # pragma: no cover - nettoyage best-effort
                    log.debug("fermeture de %s incomplète: %s", source.name, exc)

        # La distance doit être connue avant le filtrage par rayon: certaines
        # sources ne donnent qu'une ville, qu'il faut géocoder.
        annotate_distances(collected, query.origin, self.geocoder)

        kept = [o for o in collected if query.accepts(o)]
        by_source: dict[str, int] = {}
        for offer in kept:
            by_source[offer.source] = by_source.get(offer.source, 0) + 1
        for report in reports:
            report.kept = by_source.get(report.name, 0)

        ranked = rank(deduplicate(kept), query.radius_km, population=kept)
        return SearchResult(
            query=query,
            offers=ranked,
            reports=reports,
            started_at=started,
            finished_at=datetime.now(timezone.utc),
        )

    def _run_source(self, source, query: SearchQuery) -> tuple[list[Offer], SourceReport]:
        """Interroge une plateforme en isolant complètement ses erreurs."""
        available, reason = source.availability()
        if not available:
            return [], SourceReport(source.name, ok=False, message=reason)

        start = time.monotonic()
        try:
            offers = [o for o in source.search(query) if o.source_id]
        except (Blocked, ProxyRefused) as exc:
            return [], SourceReport(
                source.name, ok=False, elapsed_s=time.monotonic() - start, message=str(exc)
            )
        except Exception as exc:
            log.debug("%s a échoué", source.name, exc_info=self.debug)
            return [], SourceReport(
                source.name,
                ok=False,
                elapsed_s=time.monotonic() - start,
                message=f"{type(exc).__name__}: {exc}",
            )
        return offers, SourceReport(
            source.name,
            ok=True,
            fetched=len(offers),
            elapsed_s=round(time.monotonic() - start, 2),
        )
