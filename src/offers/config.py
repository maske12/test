"""Configuration: valeurs par défaut, clés d'API, recherches enregistrées.

Tout est optionnel — l'outil fonctionne sans fichier de config — mais c'est
là qu'on range ce qu'on ne veut pas retaper: sa ville, son rayon habituel,
ses identifiants eBay, et ses recherches récurrentes.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_PATHS = [
    Path("config.toml"),
    Path("offers.toml"),
    Path.home() / ".config" / "offers" / "config.toml",
]
CACHE_DIR = Path(os.environ.get("OFFERS_CACHE_DIR", ".offers-cache"))


@dataclass
class SavedSearch:
    """Une recherche récurrente, rejouable par son nom."""

    name: str
    keywords: str
    exclude: list[str] = field(default_factory=list)
    min_price: float | None = None
    max_price: float | None = None
    near: str = ""
    radius_km: float | None = None
    conditions: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    limit_per_source: int | None = None


@dataclass
class Config:
    defaults: dict[str, Any] = field(default_factory=dict)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    searches: dict[str, SavedSearch] = field(default_factory=dict)
    path: Path | None = None

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        """Charge le premier fichier trouvé; renvoie une config vide sinon."""
        candidates = [path] if path else DEFAULT_PATHS
        for candidate in candidates:
            if candidate and candidate.exists():
                with candidate.open("rb") as handle:
                    data = tomllib.load(handle)
                return cls._from_dict(data, candidate)
        if path:
            raise FileNotFoundError(f"fichier de configuration introuvable: {path}")
        return cls()

    @classmethod
    def _from_dict(cls, data: dict[str, Any], path: Path) -> "Config":
        searches = {}
        for entry in data.get("searches", []) or []:
            if "name" not in entry or "keywords" not in entry:
                raise ValueError(
                    f"{path}: chaque [[searches]] doit avoir 'name' et 'keywords'"
                )
            known = SavedSearch.__dataclass_fields__.keys()
            searches[entry["name"]] = SavedSearch(
                **{k: v for k, v in entry.items() if k in known}
            )
        return cls(
            defaults=data.get("defaults", {}) or {},
            sources=data.get("sources", {}) or {},
            searches=searches,
            path=path,
        )

    def source_settings(self) -> dict[str, dict[str, Any]]:
        return self.sources
