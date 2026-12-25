"""Requêtes aux services ArcGIS australiens (registre NPI, localités, feux déclarés)."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

import httpx

from feux_pipeline.reference import ReferentielError

log = logging.getLogger("feux_pipeline.arcgis")


def requete(
    client: httpx.Client,
    url: str,
    params: dict[str, Any],
    *,
    attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Une requête, avec reprises. Une erreur peut arriver avec un statut HTTP 200."""
    error: Exception = ReferentielError("Réponse ArcGIS invalide")
    for attempt in range(1, attempts + 1):
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or "error" in data:
                detail = data.get("error") if isinstance(data, dict) else data
                raise ReferentielError(f"Erreur ArcGIS : {detail}")
            return data
        except httpx.TransportError as exc:
            error = exc
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code < 500:
                raise ReferentielError(f"Requête ArcGIS refusée : {exc}") from exc
            error = exc
        except ValueError as exc:
            error = ReferentielError(f"Réponse JSON ArcGIS invalide : {exc}")
        except ReferentielError as exc:
            error = exc
        if attempt < attempts:
            log.warning("Requête ArcGIS échouée (%s), nouvel essai", error)
            sleep(float(attempt))
    raise ReferentielError(f"Échec de la requête ArcGIS après {attempts} essais : {error}")
