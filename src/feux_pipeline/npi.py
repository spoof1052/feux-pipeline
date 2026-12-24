"""Chargement du registre australien National Pollutant Inventory."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from feux_pipeline import industriels, storage
from feux_pipeline.config import Settings
from feux_pipeline.industriels import Site
from feux_pipeline.reference import ReferentielError

log = logging.getLogger("feux_pipeline.npi")
URL = "https://services-ap1.arcgis.com/ypkPEy1AmwPKGNNv/arcgis/rest/services/National_Pollutant_Inventory/FeatureServer/0/query"
BBOX = (112.0, -44.0, 154.0, -9.0)
MIN_SITES = 5000
MAX_HORS_EMPRISE = 0.01  # au-delà, latitude et longitude sont sans doute inversées
OUT_FIELDS = (
    "facility_id,facility_name,registered_business_name,suburb,state,latitude,longitude,"
    "primary_anzsic_class_name,first_report_year,latest_report_year"
)


def _requete(
    client: httpx.Client,
    params: dict[str, Any],
    *,
    attempts: int,
    sleep: Callable[[float], None],
    url: str = URL,
) -> dict[str, Any]:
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


def telecharger(
    *,
    http: httpx.Client | None = None,
    attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Site]:
    client = http or httpx.Client(timeout=httpx.Timeout(180.0, connect=15.0))
    try:
        common = {"where": "1=1", "f": "json"}
        count_data = _requete(
            client, {**common, "returnCountOnly": "true"}, attempts=attempts, sleep=sleep
        )
        total = count_data.get("count")
        if not isinstance(total, int) or total < 0:
            raise ReferentielError("Nombre total annoncé par ArcGIS invalide")
        sites: list[Site] = []
        identifiants: set[str] = set()
        offset = hors_emprise = 0
        while offset < total:
            data = _requete(
                client,
                {
                    **common,
                    "outFields": OUT_FIELDS,
                    "returnGeometry": "false",
                    "orderByFields": "objectid",
                    "resultOffset": offset,
                    "resultRecordCount": 1000,
                },
                attempts=attempts,
                sleep=sleep,
            )
            features = data.get("features")
            if not isinstance(features, list):
                raise ReferentielError("Réponse ArcGIS sans liste features")
            for feature in features:
                attrs = feature.get("attributes", {})
                identifiant = attrs.get("facility_id")
                latitude, longitude = attrs.get("latitude"), attrs.get("longitude")
                if identifiant is None or latitude is None or longitude is None:
                    raise ReferentielError("Site NPI sans identifiant ou coordonnées")
                try:
                    latitude, longitude = float(latitude), float(longitude)
                except (TypeError, ValueError) as exc:
                    raise ReferentielError(f"Coordonnées NPI invalides pour {identifiant}") from exc
                ouest, sud, est, nord = BBOX
                if not (ouest <= longitude <= est and sud <= latitude <= nord):
                    hors_emprise += 1  # îles Christmas et Cocos : 15 sites sur 8 140
                    continue
                identifiant_texte = str(identifiant)
                if identifiant_texte in identifiants:
                    raise ReferentielError(f"Identifiant NPI dupliqué : {identifiant}")
                identifiants.add(identifiant_texte)
                nom = attrs.get("facility_name") or attrs.get("registered_business_name")
                activite = attrs.get("primary_anzsic_class_name")
                sites.append(Site(identifiant_texte, nom, activite, latitude, longitude, 4326))
            offset += len(features)
            if not features:
                break
        if offset != total:
            raise ReferentielError(f"Total NPI incohérent : {offset} sites lus, {total} annoncés")
        if hors_emprise > MAX_HORS_EMPRISE * total:
            raise ReferentielError(f"{hors_emprise} sites NPI hors emprise : fichier suspect")
        if len(sites) < MIN_SITES:
            raise ReferentielError(f"Seulement {len(sites)} sites NPI (au moins {MIN_SITES})")
        return sites
    finally:
        if http is None:
            client.close()


def run(settings: Settings, *, force: bool = False, http: httpx.Client | None = None) -> int:
    con = storage.connect(settings.duckdb_path)
    try:
        current = storage.scalaire(con, "select count(*) from raw.ref_sites_industriels")
        if current and not force:
            log.info("Sites industriels déjà chargés (%d), rien à faire", current)
            return current
        sites = telecharger(http=http)
        return industriels.charger(
            con, sites, source_url=URL, now=datetime.now(UTC).replace(tzinfo=None)
        )
    finally:
        con.close()
