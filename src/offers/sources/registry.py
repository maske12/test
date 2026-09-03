"""Catalogue des plateformes disponibles."""

from __future__ import annotations

from .base import Source, SourceContext
from .ebay import EbaySource
from .facebook import FacebookSource
from .leboncoin import LeboncoinSource
from .vinted import VintedSource

SOURCES: dict[str, type[Source]] = {
    cls.name: cls for cls in (LeboncoinSource, VintedSource, EbaySource, FacebookSource)
}


def source_names(*, defaults_only: bool = False) -> list[str]:
    return [
        name
        for name, cls in SOURCES.items()
        if not defaults_only or cls.enabled_by_default
    ]


def build_sources(names: list[str], settings: dict, *, browser: bool = False,
                  debug: bool = False) -> list[Source]:
    """Instancie les sources demandées avec leur configuration propre."""
    built = []
    for name in names:
        cls = SOURCES.get(name)
        if cls is None:
            raise KeyError(f"source inconnue: {name} (connues: {', '.join(SOURCES)})")
        ctx = SourceContext(settings=dict(settings.get(name, {})), browser=browser, debug=debug)
        built.append(cls(ctx))
    return built
