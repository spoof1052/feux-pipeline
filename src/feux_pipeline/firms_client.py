"""Client HTTP minimal pour l'API « area » de NASA FIRMS, avec reprise sur erreur.

Format : /api/area/csv/{MAP_KEY}/{SOURCE}/{ouest,sud,est,nord}/{DAY_RANGE}/{DATE}
La réponse couvre DATE .. DATE + DAY_RANGE - 1 (DAY_RANGE entre 1 et 10).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Protocol

import httpx

from feux_pipeline.config import MAX_DAY_RANGE

log = logging.getLogger(__name__)

BASE_URL = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class FirmsError(RuntimeError):
    """Erreur non récupérable (clé invalide, requête mal formée...)."""


class FirmsRetryableError(RuntimeError):
    """Erreur transitoire : on peut réessayer."""


class FirmsRateLimitError(FirmsRetryableError):
    """Quota de transactions du MAP_KEY dépassé (5000 / 10 min)."""


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 5
    base_delay_s: float = 2.0
    max_delay_s: float = 60.0
    rate_limit_delay_s: float = 120.0

    def delay(self, attempt: int, error: Exception) -> float:
        if isinstance(error, FirmsRateLimitError):
            return self.rate_limit_delay_s
        return min(self.base_delay_s * 2 ** (attempt - 1), self.max_delay_s)


def build_url(map_key: str, source: str, bbox: str, day_range: int, start: date) -> str:
    if not 1 <= day_range <= MAX_DAY_RANGE:
        raise ValueError(f"day_range doit être entre 1 et {MAX_DAY_RANGE}")
    return f"{BASE_URL}/{map_key}/{source}/{bbox}/{day_range}/{start.isoformat()}"


def redact(url: str, map_key: str) -> str:
    """Masque la clé dans les URL écrites dans les journaux."""
    return url.replace(map_key, "***") if map_key else url


def check_body(text: str) -> str:
    """FIRMS renvoie parfois une erreur en texte brut avec un statut 200."""
    first_line = text.lstrip().split("\n", 1)[0].lower()
    if first_line.startswith("latitude"):
        return text
    if "exceed" in first_line or "limit" in first_line:
        raise FirmsRateLimitError(first_line[:200])
    if "invalid" in first_line or "map_key" in first_line:
        raise FirmsError(f"Réponse FIRMS refusée : {first_line[:200]}")
    raise FirmsRetryableError(f"Réponse inattendue : {first_line[:200]!r}")


class SourceFirms(Protocol):
    """Ce dont l'ingestion a besoin : un vrai client FIRMS, ou un faux dans les tests."""

    requests_made: int

    def fetch_csv(self, source: str, bbox: str, start: date, day_range: int) -> str: ...


class FirmsClient:
    def __init__(
        self,
        map_key: str,
        *,
        http: httpx.Client | None = None,
        retry: RetryPolicy | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.map_key = map_key
        self.http = http or httpx.Client(timeout=httpx.Timeout(60.0, connect=15.0))
        self.retry = retry or RetryPolicy()
        self.sleep = sleep
        self.requests_made = 0

    def fetch_csv(self, source: str, bbox: str, start: date, day_range: int) -> str:
        url = build_url(self.map_key, source, bbox, day_range, start)
        safe_url = redact(url, self.map_key)
        for attempt in range(1, self.retry.max_attempts + 1):
            try:
                self.requests_made += 1
                return self._get_once(url)
            except (FirmsRetryableError, httpx.TransportError) as exc:
                if attempt == self.retry.max_attempts:
                    log.error("Échec définitif après %d essais : %s (%s)", attempt, safe_url, exc)
                    raise FirmsRetryableError(str(exc)) from exc
                wait = self.retry.delay(attempt, exc)
                log.warning(
                    "Essai %d/%d échoué (%s), nouvel essai dans %.0f s : %s",
                    attempt,
                    self.retry.max_attempts,
                    exc,
                    wait,
                    safe_url,
                )
                self.sleep(wait)
        raise AssertionError("inatteignable")  # pragma: no cover

    def _get_once(self, url: str) -> str:
        resp = self.http.get(url)
        if resp.status_code in RETRYABLE_STATUS:
            if resp.status_code == 429:
                raise FirmsRateLimitError("HTTP 429")
            raise FirmsRetryableError(f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise FirmsError(f"HTTP {resp.status_code} : {resp.text[:200]}")
        return check_body(resp.text)

    def close(self) -> None:
        self.http.close()
