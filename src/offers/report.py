"""Sorties: tableau console, rapport HTML, export JSON."""

from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape
from rich.console import Console
from rich.table import Table

from .models import Offer, SearchResult

_env = Environment(
    loader=PackageLoader("offers", "templates"),
    autoescape=select_autoescape(["html"]),
)


def render_html(result: SearchResult, destination: Path) -> Path:
    """Écrit le rapport HTML et renvoie son chemin."""
    template = _env.get_template("report.html")
    html = template.render(
        title=f"Offres — {result.query.keywords}",
        query=result.query,
        offers=result.offers,
        reports=result.reports,
        failures=result.failures,
        generated_at=result.finished_at.astimezone().strftime("%d/%m/%Y à %H:%M"),
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(html, encoding="utf-8")
    return destination


def offer_to_dict(offer: Offer) -> dict:
    """Version sérialisable d'une annonce, doublons compris."""
    data = {
        "source": offer.source,
        "id": offer.source_id,
        "uid": offer.uid,
        "title": offer.title,
        "price": offer.price,
        "shipping_cost": offer.shipping_cost,
        "total_price": offer.total_price,
        "reference_price": offer.reference_price,
        "currency": offer.currency,
        "url": offer.url,
        "condition": offer.condition.value,
        "distance_km": offer.distance_km,
        "city": offer.location.city if offer.location else "",
        "shipping_available": offer.shipping_available,
        "seller": offer.seller_name,
        "seller_kind": offer.seller_kind.value,
        "published_at": offer.published_at.isoformat() if offer.published_at else None,
        "image_url": offer.image_url,
        "score": offer.score,
        "score_breakdown": offer.score_breakdown,
        "suspicious": offer.suspicious,
        "flags": offer.flags,
        "also_on": offer.other_sources,
        "duplicate_urls": [d.url for d in offer.duplicates],
    }
    return data


def render_json(result: SearchResult, destination: Path) -> Path:
    payload = {
        "query": _plain(result.query),
        "generated_at": result.finished_at.isoformat(),
        "duration_s": round(result.duration_s, 2),
        "sources": [_plain(r) for r in result.reports],
        "offers": [offer_to_dict(o) for o in result.offers],
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    return destination


def print_table(result: SearchResult, console: Console | None = None, limit: int = 20) -> None:
    """Résumé console: le classement, puis l'état de chaque source."""
    console = console or Console()
    query = result.query
    where = query.origin.label if query.origin else query.near or "partout"
    radius = f" · rayon {query.radius_km:g} km" if query.radius_km else ""
    console.print(
        f"\n[bold]{query.keywords}[/bold] — {len(result.offers)} offre(s) "
        f"autour de [cyan]{where}[/cyan]{radius} "
        f"[dim]({result.duration_s:.1f}s)[/dim]\n"
    )

    # rich ne sait rétrécir que les colonnes qui acceptent le retour à la
    # ligne; comme elles sont toutes en `no_wrap` ici, il les rogne alors
    # toutes ensemble et hache les prix. On calcule donc nous-mêmes la place
    # qui reste pour le titre, et on laisse les colonnes courtes intactes.
    compact = console.width < 100
    columns: list[tuple[str, int, str]] = [
        ("#", 3, "right"),
        ("Pts" if compact else "Score", 5, "right"),
        ("Prix", 9, "right"),
    ]
    if not compact:
        columns.append(("Écart", 6, "right"))
    columns.append(("Loin" if compact else "Dist.", 6, "right"))
    if not compact:
        columns.append(("État", 13, "left"))
    columns.append(("Source", 9 if compact else 10, "left"))

    padding = 2 * (len(columns) + 1)
    title_width = max(16, console.width - sum(w for _, w, _ in columns) - padding)

    table = Table(show_lines=False, header_style="bold", box=None, pad_edge=False)
    for header, width, justify in columns:
        table.add_column(header, width=width, justify=justify, no_wrap=True,
                         style="dim" if header == "#" else None)
    table.add_column("Annonce", width=title_width, no_wrap=True)

    for i, offer in enumerate(result.offers[:limit], start=1):
        price = "—" if offer.price is None else f"{offer.price:,.0f} €".replace(",", " ")
        gap = ""
        if offer.reference_price and offer.total_price:
            delta = (offer.total_price / offer.reference_price - 1) * 100
            colour = "yellow" if offer.suspicious else "green" if delta < 0 else "red"
            gap = f"[{colour}]{delta:+.0f}%[/{colour}]"
        if offer.distance_km is not None:
            distance = f"{offer.distance_km:.0f} km"
        else:
            distance = "envoi" if offer.shipping_available else "—"

        title = offer.title
        if offer.other_sources:
            title += f" (+{', '.join(offer.other_sources)})"
        if len(title) > title_width:
            title = title[: title_width - 1] + "…"

        row = [str(i), f"[bold]{offer.score:.0f}[/bold]", price]
        if not compact:
            row.append(gap)
        row.append(distance)
        if not compact:
            row.append(offer.condition.value)
        row += [offer.source, title]
        table.add_row(*row)

    console.print(table)

    for offer in result.offers[:limit]:
        if offer.flags:
            console.print(f"  [yellow]![/yellow] {offer.title[:50]}: {'; '.join(offer.flags)}")

    console.print()
    for report in result.reports:
        if report.ok:
            console.print(
                f"  [green]✓[/green] {report.name}: {report.fetched} récupérée(s), "
                f"{report.kept} retenue(s) [dim]({report.elapsed_s}s)[/dim]"
            )
        else:
            console.print(f"  [red]✗[/red] {report.name}: {report.message}")
    console.print()


def _plain(value):
    """Dataclass → dict sérialisable, énumérations et dates aplaties."""
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items() if k not in ("raw", "duplicates")}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    return value
