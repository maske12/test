"""Contrat commun à toutes les plateformes.

Ajouter une plateforme = écrire une sous-classe de `Source` et l'enregistrer
dans `registry.py`. Le reste du pipeline n'a rien à savoir de plus.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterable

from ..models import Offer, SearchQuery


@dataclass
class SourceContext:
    """Ce que le pipeline met à disposition d'une source."""

    settings: dict
    browser: bool = False
    debug: bool = False


class Source(ABC):
    """Une plateforme interrogeable."""

    #: identifiant utilisé en CLI (`--sources leboncoin,vinted`)
    name: str = ""
    #: nom affiché dans les rapports
    label: str = ""
    #: la plateforme sait-elle filtrer par rayon côté serveur ?
    supports_radius: bool = False
    #: les annonces sont-elles majoritairement expédiées (donc sans distance) ?
    shipping_first: bool = False
    #: activée sans que l'utilisateur ait à le demander explicitement ?
    enabled_by_default: bool = True

    def __init__(self, ctx: SourceContext) -> None:
        self.ctx = ctx
        self.settings = ctx.settings

    def availability(self) -> tuple[bool, str]:
        """(disponible, raison). Une source non disponible est sautée proprement."""
        return True, ""

    @abstractmethod
    def search(self, query: SearchQuery) -> Iterable[Offer]:
        """Renvoie les annonces brutes normalisées. Peut lever: le pipeline gère."""

    def close(self) -> None:
        """Libère les ressources (client HTTP, navigateur)."""
