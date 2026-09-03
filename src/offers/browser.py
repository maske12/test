"""Aides Playwright, utilisées uniquement par les sources qui en ont besoin.

Playwright est une dépendance optionnelle (`pip install offers[browser]`):
les imports sont donc tardifs et l'erreur est explicite si elle manque.
"""

from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger(__name__)

_PLAYWRIGHT_MISSING = (
    "Playwright n'est pas installé. Installe-le avec:\n"
    "  pip install 'offers[browser]' && playwright install chromium"
)


def _playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - dépend de l'environnement
        raise RuntimeError(_PLAYWRIGHT_MISSING) from exc
    return sync_playwright


def open_page(url: str, *, headless: bool = True, storage_state: str | Path | None = None):
    """Ouvre un onglet sur `url` et le renvoie, prêt à être interrogé.

    Le `Playwright` et le navigateur sont accrochés à la page pour que
    `close_page` puisse tout refermer sans état global.
    """
    sync_playwright = _playwright()
    manager = sync_playwright().start()
    browser = manager.chromium.launch(headless=headless)
    context_args = {
        "locale": "fr-FR",
        "viewport": {"width": 1400, "height": 900},
    }
    state = Path(storage_state) if storage_state else None
    if state and state.exists():
        context_args["storage_state"] = str(state)
    context = browser.new_context(**context_args)
    page = context.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    page._offers_teardown = (context, browser, manager)  # type: ignore[attr-defined]
    return page


def close_page(page) -> None:
    """Referme onglet, contexte, navigateur et driver, sans jamais lever."""
    teardown = getattr(page, "_offers_teardown", None)
    for closer in (page,) + (teardown or ()):
        try:
            closer.close() if hasattr(closer, "close") else closer.stop()
        except Exception as exc:  # pragma: no cover - nettoyage best-effort
            log.debug("fermeture du navigateur incomplète: %s", exc)
    if teardown:
        try:
            teardown[2].stop()
        except Exception:  # pragma: no cover
            pass


def save_login_state(url: str, destination: Path, *, message: str = "") -> Path:
    """Ouvre un navigateur visible, attend la connexion, puis sauve la session.

    C'est ce qui alimente `offers fb-login`: aucun mot de passe ne transite
    par l'outil, seule la session du navigateur est enregistrée localement.
    """
    sync_playwright = _playwright()
    with sync_playwright() as manager:
        browser = manager.chromium.launch(headless=False)
        context = browser.new_context(locale="fr-FR", viewport={"width": 1400, "height": 900})
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        print(message or f"Connecte-toi dans la fenêtre ouverte sur {url}.")
        input("Appuie sur Entrée une fois connecté pour enregistrer la session… ")
        destination.parent.mkdir(parents=True, exist_ok=True)
        context.storage_state(path=str(destination))
        browser.close()
    return destination
