"""Client HTTP partagé: en-têtes réalistes, retries, et limitation de débit.

Les plateformes visées coupent vite quand on tape trop fort. Une seule
classe centralise donc la politesse réseau pour toutes les sources.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
]


class Blocked(RuntimeError):
    """La plateforme a répondu, mais avec un mur anti-bot (403, captcha, 429)."""


class ProxyRefused(RuntimeError):
    """Le proxy sortant a refusé d'ouvrir le tunnel: rien n'a atteint la plateforme.

    À ne surtout pas confondre avec `Blocked`: un refus de tunnel se présente
    lui aussi comme un « 403 Forbidden », et le prendre pour une réponse de la
    plateforme envoie chercher un contournement anti-bot là où le problème est
    une politique réseau locale.
    """


class RateLimiter:
    """Un intervalle minimal entre deux requêtes vers un même hôte."""

    def __init__(self, min_interval_s: float) -> None:
        self.min_interval_s = min_interval_s
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            gap = time.monotonic() - self._last
            if gap < self.min_interval_s:
                time.sleep(self.min_interval_s - gap)
            self._last = time.monotonic()


class HttpClient:
    """Enveloppe httpx: retries exponentiels et détection des blocages."""

    def __init__(
        self,
        *,
        timeout: float = 20.0,
        retries: int = 3,
        min_interval_s: float = 0.7,
        user_agent: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.retries = retries
        self.limiter = RateLimiter(min_interval_s)
        base_headers = {
            "User-Agent": user_agent or random.choice(USER_AGENTS),
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            "Accept": "application/json, text/plain, */*",
        }
        base_headers.update(headers or {})
        self._client = httpx.Client(
            timeout=timeout,
            headers=base_headers,
            follow_redirects=True,
            http2=False,
        )

    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    @property
    def cookies(self) -> httpx.Cookies:
        return self._client.cookies

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """Requête avec backoff exponentiel; lève `Blocked` sur mur anti-bot."""
        host = httpx.URL(url).host
        last_error: Exception | None = None
        for attempt in range(self.retries):
            self.limiter.wait()
            try:
                response = self._client.request(method, url, **kwargs)
            except httpx.ProxyError as exc:
                # Une politique réseau ne changera pas d'avis au 2e essai.
                raise ProxyRefused(
                    f"le proxy sortant refuse la connexion vers {host} ({exc}). "
                    "Rien n'a atteint la plateforme — vérifie HTTPS_PROXY et la "
                    "politique réseau de ton environnement."
                ) from exc
            except httpx.HTTPError as exc:  # réseau, DNS, timeout
                last_error = exc
                log.debug("%s %s a échoué (essai %d): %s", method, url, attempt + 1, exc)
            else:
                if response.status_code in (403, 401, 429) or _looks_like_captcha(response):
                    raise Blocked(
                        f"{response.status_code} sur {host} "
                        "(protection anti-bot). Essaie --browser ou un proxy."
                    )
                if response.status_code >= 500:
                    last_error = httpx.HTTPStatusError(
                        f"HTTP {response.status_code}", request=response.request, response=response
                    )
                else:
                    return response
            if attempt < self.retries - 1:
                time.sleep(2**attempt + random.random())
        raise RuntimeError(f"{method} {url} a échoué après {self.retries} essais: {last_error}")

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)


def _looks_like_captcha(response: httpx.Response) -> bool:
    """DataDome & co répondent parfois 200 avec une page d'interstitiel."""
    if "text/html" not in response.headers.get("content-type", ""):
        return False
    body = response.text[:4000].lower()
    return any(marker in body for marker in ("datadome", "captcha-delivery", "geo.captcha"))
