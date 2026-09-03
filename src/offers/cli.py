"""Interface en ligne de commande.

    offers search "vélo électrique" --near Lyon --radius 30 --max-price 900
    offers run velo --html reports/velo.html
    offers watch velo --interval 20m
    offers sources
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from rich.console import Console

from . import __version__
from .config import CACHE_DIR, Config, SavedSearch
from .geo import Unreachable
from .models import Condition, SearchQuery
from .pipeline import Agent
from .report import print_table, render_html, render_json
from .sources import SOURCES, build_sources, source_names
from .storage import Store

console = Console()

CONDITION_ALIASES = {
    "neuf": Condition.NEW,
    "new": Condition.NEW,
    "comme-neuf": Condition.LIKE_NEW,
    "tres-bon": Condition.VERY_GOOD,
    "bon": Condition.GOOD,
    "correct": Condition.FAIR,
    "pieces": Condition.FOR_PARTS,
}

_DURATION_RE = re.compile(r"^(\d+)\s*([smhd]?)$", re.IGNORECASE)


def parse_duration(value: str) -> int:
    """« 30 », « 45s », « 20m », « 2h », « 1d » → secondes."""
    match = _DURATION_RE.match(value.strip())
    if not match:
        raise argparse.ArgumentTypeError(f"durée invalide: {value!r} (ex: 20m, 2h)")
    amount, unit = int(match.group(1)), match.group(2).lower()
    return amount * {"": 60, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]


def parse_condition(value: str) -> Condition:
    key = value.strip().lower().replace("_", "-")
    if key not in CONDITION_ALIASES:
        raise argparse.ArgumentTypeError(
            f"état inconnu: {value!r} (attendus: {', '.join(CONDITION_ALIASES)})"
        )
    return CONDITION_ALIASES[key]


def _add_common_args(parser: argparse.ArgumentParser, *, on_subcommand: bool = False) -> None:
    """`--config` et `-v`, acceptés avant *comme* après la sous-commande.

    Sur les sous-commandes, la valeur par défaut est supprimée: sans cela
    argparse écrase silencieusement l'option lue avant la sous-commande.
    """
    default = argparse.SUPPRESS if on_subcommand else None
    parser.add_argument("--config", type=Path, default=default,
                        help="fichier de configuration TOML")
    parser.add_argument(
        "-v", "--verbose", action="store_true",
        default=argparse.SUPPRESS if on_subcommand else False,
        help="journal détaillé",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="offers",
        description="Trouve les meilleures offres neuf et occasion dans un rayon donné.",
    )
    parser.add_argument("--version", action="version", version=f"offers {__version__}")
    _add_common_args(parser)
    sub = parser.add_subparsers(dest="command", required=True)

    search = sub.add_parser("search", help="lance une recherche ponctuelle")
    search.add_argument("keywords", help="ce que tu cherches")
    _add_query_args(search)
    _add_output_args(search)
    _add_common_args(search, on_subcommand=True)
    search.set_defaults(func=cmd_search)

    run = sub.add_parser("run", help="rejoue une recherche enregistrée dans la config")
    run.add_argument("name", help="nom de la recherche")
    _add_query_args(run, required_keywords=False)
    _add_output_args(run)
    run.add_argument("--new-only", action="store_true", help="ne montrer que les nouveautés")
    _add_common_args(run, on_subcommand=True)
    run.set_defaults(func=cmd_run)

    watch = sub.add_parser("watch", help="surveille une recherche en boucle")
    watch.add_argument("name", nargs="?", help="recherche enregistrée à surveiller")
    watch.add_argument("--keywords", help="ou bien des mots-clés directement")
    watch.add_argument("--interval", type=parse_duration, default=1800,
                       help="délai entre deux passages (défaut: 30m)")
    watch.add_argument("--rounds", type=int, default=0, help="nombre de passages (0 = sans fin)")
    _add_query_args(watch, required_keywords=False)
    _add_output_args(watch)
    _add_common_args(watch, on_subcommand=True)
    watch.set_defaults(func=cmd_watch)

    listing = sub.add_parser("sources", help="état des plateformes disponibles")
    _add_common_args(listing, on_subcommand=True)
    listing.set_defaults(func=cmd_sources)

    saved = sub.add_parser("searches", help="liste les recherches enregistrées")
    _add_common_args(saved, on_subcommand=True)
    saved.set_defaults(func=cmd_searches)

    login = sub.add_parser("fb-login", help="enregistre une session Facebook réutilisable")
    login.add_argument("--state", type=Path, default=Path("fb-auth.json"),
                       help="où enregistrer la session (défaut: fb-auth.json)")
    _add_common_args(login, on_subcommand=True)
    login.set_defaults(func=cmd_fb_login)

    forget = sub.add_parser("forget", help="oublie l'historique d'une recherche")
    forget.add_argument("name")
    forget.add_argument("--db", type=Path, default=Path("offers.db"))
    _add_common_args(forget, on_subcommand=True)
    forget.set_defaults(func=cmd_forget)
    return parser


def _add_query_args(parser: argparse.ArgumentParser, required_keywords: bool = True) -> None:
    parser.add_argument("--near", default=None, help="ville, code postal ou adresse de référence")
    parser.add_argument("--radius", type=float, default=None,
                        help="rayon maximal en km autour de --near")
    parser.add_argument("--min-price", type=float, default=None)
    parser.add_argument("--max-price", type=float, default=None)
    parser.add_argument("--exclude", action="append", default=[],
                        help="mot à exclure (répétable)")
    parser.add_argument("--condition", action="append", type=parse_condition, default=[],
                        dest="conditions", help=f"état accepté: {', '.join(CONDITION_ALIASES)}")
    parser.add_argument("--sources", help="liste séparée par des virgules")
    parser.add_argument("--limit", type=int, default=60, help="annonces par source (défaut: 60)")
    parser.add_argument("--no-shipping", action="store_true",
                        help="exclure les offres uniquement expédiables")
    parser.add_argument("--no-pro", action="store_true", help="particuliers uniquement")
    parser.add_argument("--browser", action="store_true",
                        help="passer par Chromium pour les sources protégées")
    parser.add_argument("--enable-facebook", action="store_true",
                        help="activer Facebook Marketplace (voir README: CGU et risques)")


def _add_output_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--html", type=Path, help="écrire un rapport HTML")
    parser.add_argument("--json", type=Path, dest="json_path", help="écrire un export JSON")
    parser.add_argument("--open", action="store_true", dest="open_report",
                        help="ouvrir le rapport HTML dans le navigateur")
    parser.add_argument("--top", type=int, default=20, help="lignes affichées (défaut: 20)")
    parser.add_argument("--db", type=Path, default=Path("offers.db"),
                        help="base de suivi des annonces déjà vues")


def query_from_args(args, saved: SavedSearch | None = None, defaults: dict | None = None) -> SearchQuery:
    """Fusionne, par priorité décroissante: CLI > recherche enregistrée > défauts."""
    defaults = defaults or {}

    def pick(name: str, fallback=None):
        value = getattr(args, name, None)
        if value not in (None, [], ""):
            return value
        if saved is not None:
            value = getattr(saved, name, None)
            if value not in (None, [], ""):
                return value
        value = defaults.get(name)
        return value if value not in (None, [], "") else fallback

    keywords = getattr(args, "keywords", None) or (saved.keywords if saved else "")
    if not keywords:
        raise SystemExit("aucun mot-clé: passe des mots-clés ou une recherche enregistrée")

    sources = pick("sources")
    if isinstance(sources, str):
        sources = [s.strip() for s in sources.split(",") if s.strip()]
    sources = list(sources or [])
    if getattr(args, "enable_facebook", False) and "facebook" not in sources:
        sources = (sources or source_names(defaults_only=True)) + ["facebook"]

    conditions = pick("conditions") or []
    conditions = [c if isinstance(c, Condition) else parse_condition(c) for c in conditions]

    radius = pick("radius") or pick("radius_km")
    return SearchQuery(
        keywords=keywords,
        exclude=list(pick("exclude") or []),
        min_price=pick("min_price"),
        max_price=pick("max_price"),
        near=pick("near") or "",
        radius_km=float(radius) if radius else None,
        conditions=conditions,
        sources=sources,
        limit_per_source=int(pick("limit") or pick("limit_per_source") or 60),
        include_shipping=not getattr(args, "no_shipping", False),
        include_pro=not getattr(args, "no_pro", False),
    )


def make_agent(args, config: Config) -> Agent:
    if getattr(args, "enable_facebook", False):
        config.sources.setdefault("facebook", {})["enabled"] = True
    if getattr(args, "browser", False):
        for name in SOURCES:
            config.sources.setdefault(name, {})["headless"] = True
    return Agent(config, browser=getattr(args, "browser", False), debug=args.verbose)


def emit(result, args, label: str) -> None:
    """Affiche et écrit les sorties demandées."""
    print_table(result, console, limit=args.top)
    if args.html:
        path = render_html(result, args.html)
        console.print(f"  rapport HTML: [cyan]{path}[/cyan]")
        if args.open_report:
            webbrowser.open(path.resolve().as_uri())
    if args.json_path:
        console.print(f"  export JSON: [cyan]{render_json(result, args.json_path)}[/cyan]")
    if not args.html and not args.json_path and result.offers:
        console.print(f"  [dim]astuce: --html reports/{label}.html pour un rapport lisible[/dim]")


def cmd_search(args, config: Config) -> int:
    query = query_from_args(args, defaults=config.defaults)
    result = make_agent(args, config).search(query)
    emit(result, args, "recherche")
    return 0 if not result.failures or result.offers else 1


def cmd_run(args, config: Config) -> int:
    saved = config.searches.get(args.name)
    if saved is None:
        console.print(f"[red]recherche inconnue:[/red] {args.name}")
        cmd_searches(args, config)
        return 2
    query = query_from_args(args, saved=saved, defaults=config.defaults)
    result = make_agent(args, config).search(query)

    store = Store(args.db)
    fresh, cheaper = store.classify(args.name, result.offers)
    store.remember(args.name, result.offers)
    if getattr(args, "new_only", False):
        result.offers = fresh
    console.print(
        f"[dim]{len(fresh)} nouvelle(s), {len(cheaper)} baisse(s) de prix "
        f"depuis le dernier passage[/dim]"
    )
    emit(result, args, args.name)
    return 0


def cmd_watch(args, config: Config) -> int:
    saved = config.searches.get(args.name) if args.name else None
    if args.name and saved is None and not args.keywords:
        console.print(f"[red]recherche inconnue:[/red] {args.name}")
        return 2
    args.keywords = args.keywords or (saved.keywords if saved else None)
    label = args.name or "watch"
    query = query_from_args(args, saved=saved, defaults=config.defaults)
    agent = make_agent(args, config)
    store = Store(args.db)

    round_number = 0
    while True:
        round_number += 1
        stamp = datetime.now().strftime("%H:%M:%S")
        console.rule(f"[dim]{stamp} — passage {round_number}[/dim]")
        result = agent.search(query)
        fresh, cheaper = store.classify(label, result.offers)
        store.remember(label, result.offers)
        if fresh or cheaper:
            result.offers = fresh + [o for o in cheaper if o not in fresh]
            emit(result, args, label)
        else:
            console.print(f"[dim]rien de nouveau ({len(result.offers)} annonce(s) connues)[/dim]")
        if args.rounds and round_number >= args.rounds:
            return 0
        try:
            time.sleep(args.interval)
        except KeyboardInterrupt:
            console.print("\n[dim]surveillance interrompue[/dim]")
            return 0


def cmd_sources(args, config: Config) -> int:
    console.print("\n[bold]Plateformes[/bold]\n")
    for source in build_sources(list(SOURCES), config.source_settings()):
        available, reason = source.availability()
        mark = "[green]✓[/green]" if available else "[yellow]•[/yellow]"
        traits = []
        if source.supports_radius:
            traits.append("filtre par rayon")
        if source.shipping_first:
            traits.append("majoritairement expédié")
        if not source.enabled_by_default:
            traits.append("opt-in")
        console.print(f"  {mark} [bold]{source.label}[/bold] ({source.name}) — {', '.join(traits) or '—'}")
        if reason:
            console.print(f"      [dim]{reason}[/dim]")
        source.close()
    console.print()
    return 0


def cmd_searches(args, config: Config) -> int:
    if not config.searches:
        console.print(
            "\n[dim]aucune recherche enregistrée. Ajoute des blocs [[searches]] "
            "dans config.toml (voir config.example.toml).[/dim]\n"
        )
        return 0
    console.print("\n[bold]Recherches enregistrées[/bold]\n")
    for name, saved in config.searches.items():
        bits = [saved.keywords]
        if saved.near:
            bits.append(f"près de {saved.near}")
        if saved.radius_km:
            bits.append(f"{saved.radius_km:g} km")
        if saved.max_price:
            bits.append(f"≤ {saved.max_price:g} €")
        console.print(f"  [cyan]{name}[/cyan] — {' · '.join(bits)}")
    console.print()
    return 0


def cmd_fb_login(args, config: Config) -> int:
    from .browser import save_login_state

    console.print(
        "\n[yellow]Rappel[/yellow]: automatiser Marketplace contrevient aux CGU de "
        "Facebook et peut faire limiter ton compte.\n"
    )
    path = save_login_state(
        "https://www.facebook.com/marketplace",
        args.state,
        message="Connecte-toi à Facebook dans la fenêtre qui vient de s'ouvrir.",
    )
    console.print(f"session enregistrée dans [cyan]{path}[/cyan]")
    return 0


def cmd_forget(args, config: Config) -> int:
    removed = Store(args.db).forget(args.name)
    console.print(f"{removed} annonce(s) oubliée(s) pour [cyan]{args.name}[/cyan]")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    try:
        config = Config.load(args.config)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]configuration:[/red] {exc}")
        return 2
    try:
        return args.func(args, config)
    except KeyboardInterrupt:
        console.print("\n[dim]interrompu[/dim]")
        return 130
    except Unreachable as exc:
        console.print(f"[red]réseau:[/red] {exc}")
        console.print(
            "[dim]sans géocodage, relance sans --near/--radius pour chercher partout.[/dim]"
        )
        return 1
    except (ValueError, KeyError) as exc:
        console.print(f"[red]erreur:[/red] {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
