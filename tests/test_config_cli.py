import argparse
from datetime import datetime, timezone

import pytest
from conftest import make_offer

from offers.cli import build_parser, parse_condition, parse_duration, query_from_args
from offers.config import Config
from offers.models import Condition, SearchResult
from offers.report import offer_to_dict, render_html, render_json

CONFIG_TOML = """
[defaults]
near = "Lyon"
radius_km = 25
limit_per_source = 40

[sources.ebay]
client_id = "ABC"
client_secret = "XYZ"

[[searches]]
name = "velo"
keywords = "vélo électrique"
max_price = 900
exclude = ["pièces", "cassé"]
radius_km = 15
"""


@pytest.fixture
def config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(CONFIG_TOML, encoding="utf-8")
    return Config.load(path)


def test_config_reads_defaults_sources_and_searches(config):
    assert config.defaults["near"] == "Lyon"
    assert config.sources["ebay"]["client_id"] == "ABC"
    assert config.searches["velo"].max_price == 900
    assert config.searches["velo"].exclude == ["pièces", "cassé"]


def test_missing_config_file_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        Config.load(tmp_path / "absent.toml")


def test_incomplete_saved_search_is_rejected(tmp_path):
    path = tmp_path / "bad.toml"
    path.write_text('[[searches]]\nname = "x"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="'name' et 'keywords'"):
        Config.load(path)


def test_no_config_anywhere_is_not_an_error(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("offers.config.DEFAULT_PATHS", [tmp_path / "nope.toml"])
    assert Config.load().searches == {}


@pytest.mark.parametrize(
    "text,seconds",
    [("30", 1800), ("45s", 45), ("20m", 1200), ("2h", 7200), ("1d", 86400)],
)
def test_parse_duration(text, seconds):
    assert parse_duration(text) == seconds


def test_parse_duration_rejects_nonsense():
    with pytest.raises(argparse.ArgumentTypeError):
        parse_duration("bientôt")


def test_parse_condition_aliases():
    assert parse_condition("Neuf") is Condition.NEW
    assert parse_condition("tres_bon") is Condition.VERY_GOOD
    with pytest.raises(argparse.ArgumentTypeError):
        parse_condition("nickel")


def test_cli_overrides_saved_search_which_overrides_defaults(config):
    args = build_parser().parse_args(["run", "velo", "--max-price", "600"])
    query = query_from_args(args, saved=config.searches["velo"], defaults=config.defaults)
    assert query.keywords == "vélo électrique"
    assert query.max_price == 600  # ligne de commande
    assert query.radius_km == 15  # recherche enregistrée
    assert query.near == "Lyon"  # défauts
    assert query.exclude == ["pièces", "cassé"]
    assert query.limit_per_source == 60  # valeur par défaut d'argparse


def test_search_arguments_are_parsed(config):
    args = build_parser().parse_args(
        ["search", "perceuse", "--near", "69003", "--radius", "10",
         "--condition", "neuf", "--exclude", "batterie", "--no-pro", "--sources", "ebay,vinted"]
    )
    query = query_from_args(args, defaults=config.defaults)
    assert query.keywords == "perceuse" and query.near == "69003"
    assert query.radius_km == 10 and query.conditions == [Condition.NEW]
    assert query.sources == ["ebay", "vinted"] and query.include_pro is False


def test_enable_facebook_adds_the_source():
    args = build_parser().parse_args(["search", "vélo", "--enable-facebook"])
    assert "facebook" in query_from_args(args).sources


def test_search_without_keywords_is_refused():
    args = build_parser().parse_args(["watch", "--interval", "10m"])
    with pytest.raises(SystemExit, match="aucun mot-clé"):
        query_from_args(args)


def _result(offers, query):
    now = datetime.now(timezone.utc)
    return SearchResult(query=query, offers=offers, reports=[], started_at=now, finished_at=now)


def test_html_report_lists_the_offers(tmp_path, config):
    args = build_parser().parse_args(["search", "vélo", "--near", "Lyon", "--radius", "30"])
    query = query_from_args(args)
    offer = make_offer(title="Vélo électrique <Decathlon>", price=780.0)
    offer.score, offer.reference_price = 82.4, 900.0
    offer.score_breakdown = {"prix": 0.6, "distance": 0.9}

    path = render_html(_result([offer], query), tmp_path / "r.html")
    html = path.read_text(encoding="utf-8")
    assert "780 €" in html and "82.4" in html
    assert "&lt;Decathlon&gt;" in html  # le titre est échappé
    assert "rayon <b>30 km</b>" in html


def test_html_report_survives_an_empty_result(tmp_path):
    args = build_parser().parse_args(["search", "introuvable"])
    html = render_html(_result([], query_from_args(args)), tmp_path / "r.html").read_text("utf-8")
    assert "Aucune offre" in html


def test_json_export_is_serialisable(tmp_path):
    import json

    args = build_parser().parse_args(["search", "vélo", "--near", "Lyon"])
    offer = make_offer(price=780.0)
    offer.duplicates = [make_offer(source="facebook", source_id="9", price=800.0)]
    data = json.loads(
        render_json(_result([offer], query_from_args(args)), tmp_path / "r.json").read_text("utf-8")
    )
    assert data["offers"][0]["price"] == 780.0
    assert data["offers"][0]["condition"] == "bon état"
    assert data["offers"][0]["also_on"] == ["facebook"]
    assert data["query"]["keywords"] == "vélo"


def test_offer_to_dict_keeps_the_useful_fields():
    payload = offer_to_dict(make_offer(price=100.0, shipping_cost=5.0))
    assert payload["total_price"] == 105.0
    assert payload["seller_kind"] == "particulier"


def _console(width):
    from rich.console import Console

    return Console(width=width, record=True, force_terminal=False)


@pytest.mark.parametrize("width", [70, 80, 100, 140, 200])
def test_console_table_never_breaks_a_price_across_lines(width):
    """Un terminal étroit doit tronquer le titre, jamais les colonnes chiffrées."""
    from offers.report import print_table

    args = build_parser().parse_args(["search", "vélo", "--near", "Lyon", "--radius", "30"])
    offers = []
    for i, price in enumerate([1450.0, 830.0, 120.0]):
        offer = make_offer(source_id=str(i), price=price,
                           title="Vélo électrique Decathlon Elops 920 E batterie neuve")
        offer.score, offer.reference_price = 70 - i, 900.0
        offers.append(offer)

    console = _console(width)
    print_table(_result(offers, query_from_args(args)), console)
    text = console.export_text()

    assert "1 450 €" in text and "830 €" in text
    assert all(len(line) <= width for line in text.splitlines())


def test_narrow_terminals_drop_the_optional_columns():
    from offers.report import print_table

    args = build_parser().parse_args(["search", "vélo"])
    offer = make_offer(price=780.0)
    offer.reference_price = 900.0

    wide, narrow = _console(140), _console(80)
    print_table(_result([offer], query_from_args(args)), wide)
    print_table(_result([offer], query_from_args(args)), narrow)

    wide_text, narrow_text = wide.export_text(), narrow.export_text()
    assert "État" in wide_text and "Écart" in wide_text
    assert "État" not in narrow_text and "Écart" not in narrow_text
    assert "780 €" in narrow_text
