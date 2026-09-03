"""Géocodage et distances.

L'adresse saisie par l'utilisateur (« Lyon », « 69003 », « 12 rue X, Nantes »)
devient un point, et chaque annonce localisée est mesurée par rapport à lui.
Le géocodage est mis en cache sur disque: les mêmes villes reviennent sans
cesse d'une recherche à l'autre.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from .models import GeoPoint
from .net import HttpClient

log = logging.getLogger(__name__)

# api-adresse.data.gouv.fr: gratuit, sans clé, excellent sur la France.
BAN_URL = "https://api-adresse.data.gouv.fr/search/"
# Nominatim prend le relais hors de France.
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

_POSTAL_RE = re.compile(r"^\d{5}$")


class Unreachable(RuntimeError):
    """Aucun service de géocodage n'a répondu — à ne pas confondre avec « inconnu »."""


class Geocoder:
    """Résout une adresse en `GeoPoint`, avec cache disque."""

    def __init__(self, cache_path: Path | None = None, client: HttpClient | None = None) -> None:
        self.cache_path = cache_path
        self._client = client
        self._cache: dict[str, dict | None] = {}
        if cache_path and cache_path.exists():
            try:
                self._cache = json.loads(cache_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                log.debug("cache de géocodage illisible, on repart de zéro")

    @property
    def client(self) -> HttpClient:
        if self._client is None:
            self._client = HttpClient(
                min_interval_s=1.1,  # Nominatim: 1 req/s maximum
                headers={"User-Agent": "offers-agent/0.1 (recherche d'annonces personnelle)"},
            )
        return self._client

    def geocode(self, address: str) -> GeoPoint | None:
        """Point correspondant à l'adresse, ou None si elle est introuvable.

        Lève `Unreachable` si aucun service n'a pu être interrogé: une panne
        réseau et une adresse inexistante appellent des messages différents,
        et surtout la panne ne doit pas être mémorisée comme un « inconnu ».
        """
        key = " ".join((address or "").lower().split())
        if not key:
            return None
        if key in self._cache:
            cached = self._cache[key]
            return GeoPoint(**cached) if cached else None

        point, ban_reached = self._lookup_ban(key)
        if point is None:
            point, nominatim_reached = self._lookup_nominatim(key)
            if not (ban_reached or nominatim_reached):
                raise Unreachable(
                    "aucun service de géocodage n'est joignable "
                    "(api-adresse.data.gouv.fr, nominatim.openstreetmap.org)"
                )

        self._cache[key] = point.__dict__.copy() if point else None
        self._flush()
        return point

    def _lookup_ban(self, address: str) -> tuple[GeoPoint | None, bool]:
        params = {"q": address, "limit": 1}
        if _POSTAL_RE.match(address):
            # Un code postal seul est mieux résolu en cherchant la commune.
            params = {"q": address, "type": "municipality", "limit": 1}
        try:
            data = self.client.get(BAN_URL, params=params).json()
        except Exception as exc:  # service d'appoint: Nominatim prend le relais
            log.debug("géocodage BAN indisponible pour %r: %s", address, exc)
            return None, False
        features = data.get("features") or []
        if not features:
            return None, True
        feature = features[0]
        lon, lat = feature["geometry"]["coordinates"]
        props = feature.get("properties", {})
        return (
            GeoPoint(
                lat=float(lat),
                lon=float(lon),
                label=props.get("label", address),
                city=props.get("city") or props.get("name", ""),
                postal_code=props.get("postcode", ""),
            ),
            True,
        )

    def _lookup_nominatim(self, address: str) -> tuple[GeoPoint | None, bool]:
        try:
            data = self.client.get(
                NOMINATIM_URL,
                params={"q": address, "format": "json", "limit": 1, "addressdetails": 1},
            ).json()
        except Exception as exc:
            log.debug("géocodage Nominatim indisponible pour %r: %s", address, exc)
            return None, False
        if not data:
            return None, True
        hit = data[0]
        details = hit.get("address", {})
        city = details.get("city") or details.get("town") or details.get("village") or ""
        return (
            GeoPoint(
                lat=float(hit["lat"]),
                lon=float(hit["lon"]),
                label=hit.get("display_name", address),
                city=city,
                postal_code=details.get("postcode", ""),
            ),
            True,
        )

    def _flush(self) -> None:
        if not self.cache_path:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            log.debug("cache de géocodage non écrit: %s", exc)


def annotate_distances(offers, origin: GeoPoint | None, geocoder: Geocoder | None = None) -> None:
    """Renseigne `distance_km` sur chaque annonce localisable, sur place.

    Les annonces sans coordonnées mais avec une ville sont géocodées à la
    demande — le cache évite de repayer ce coût à chaque recherche.
    """
    if origin is None:
        return
    for offer in offers:
        point = offer.location
        if point is None and geocoder is not None:
            hint = _location_hint(offer)
            if hint:
                try:
                    point = geocoder.geocode(hint)
                except Unreachable:
                    # Sans géocodage, l'annonce reste sans distance plutôt que
                    # de faire échouer toute la recherche.
                    point = None
                offer.location = point
        if point is not None:
            offer.distance_km = round(origin.distance_km(point), 1)


def _location_hint(offer) -> str:
    """Meilleure chaîne d'adresse disponible sur une annonce non géocodée."""
    raw = offer.raw or {}
    for key in ("city_label", "city", "location", "postal_code", "zipcode"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""
