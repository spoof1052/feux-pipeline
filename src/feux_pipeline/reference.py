"""Chargement du référentiel des départements (contours géographiques).

Les détections FIRMS sont des points (latitude, longitude). Pour répondre à « quelles
régions brûlent le plus », il faut savoir dans quel département tombe chaque point.
On charge donc une fois les contours officiels publiés sur data.gouv.fr dans
`raw.ref_departements` ; le rattachement point → département se fait ensuite dans dbt.

Le référentiel change au plus une fois par an : on ne le retélécharge que s'il est absent
ou si on le demande (`--force`).
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import httpx

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, Settings, load_settings

log = logging.getLogger("feux_pipeline.reference")

# 96 départements métropolitains + 5 d'outre-mer. En dessous, le fichier est suspect.
MIN_DEPARTEMENTS = 96
# Australie : les régions de gestion des ressources naturelles (NRM) servent de départements,
# les États de régions. Hors du continent, sans feu suivi : île Lord Howe et île Macquarie.
NB_REGIONS_NRM = 57
NRM_ECARTEES = frozenset({1061, 6031})


class ReferentielError(RuntimeError):
    """Fichier de référence introuvable ou invalide."""


def download(
    url: str,
    *,
    http: httpx.Client | None = None,
    attempts: int = 3,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Télécharge le fichier, avec quelques essais espacés en cas d'erreur réseau ou 5xx."""
    client = http or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
    try:
        for attempt in range(1, attempts + 1):
            try:
                resp = client.get(url, follow_redirects=True)
                if resp.status_code < 500:
                    resp.raise_for_status()
                    return resp.text
                error: Exception = ReferentielError(f"HTTP {resp.status_code}")
            except httpx.TransportError as exc:
                error = exc
            except httpx.HTTPStatusError as exc:
                raise ReferentielError(f"Téléchargement refusé : {exc}") from exc
            if attempt < attempts:
                log.warning("Essai %d/%d échoué (%s), nouvel essai", attempt, attempts, error)
                sleep(5.0 * attempt)
        raise ReferentielError(f"Échec du téléchargement après {attempts} essais : {error}")
    finally:
        if http is None:
            client.close()


def parse_departements(text: str) -> list[tuple[str, str, str | None, str]]:
    """Extrait (code, nom, code_region, géométrie GeoJSON) de chaque département.

    Le format attendu est celui de data.gouv.fr : une FeatureCollection dont chaque
    entité porte les propriétés `code`, `nom` et `region`.
    """
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ReferentielError(f"GeoJSON illisible : {exc}") from exc
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        raise ReferentielError("Le fichier n'est pas une FeatureCollection GeoJSON")

    rows: dict[str, tuple[str, str, str | None, str]] = {}
    for feature in data.get("features", []):
        props = feature.get("properties") or {}
        geometry = feature.get("geometry")
        code, nom = props.get("code"), props.get("nom")
        if not code or not nom or not geometry:
            raise ReferentielError(f"Entité incomplète : {props!r}")
        if geometry.get("type") not in {"Polygon", "MultiPolygon"}:
            raise ReferentielError(f"Géométrie inattendue pour {code} : {geometry.get('type')}")
        if code in rows:
            raise ReferentielError(f"Département en double : {code}")
        rows[code] = (str(code), str(nom), props.get("region"), json.dumps(geometry))
    if len(rows) < MIN_DEPARTEMENTS:
        raise ReferentielError(f"Seulement {len(rows)} départements (au moins {MIN_DEPARTEMENTS})")
    return list(rows.values())


def parse_regions_nrm(text: str) -> list[tuple[str, str, str | None, str]]:
    """Même résultat que `parse_departements`, pour les régions NRM australiennes."""
    try:
        entites = json.loads(text)["features"]
        rows = [
            (str(p["NRM_ID"]), p["NRM_REGION"], p["STATE"], json.dumps(f["geometry"]))
            for f in entites
            if (p := f["properties"])["STATE"] != "External Territory"
            and p["NRM_ID"] not in NRM_ECARTEES
            and f["geometry"]["type"] in {"Polygon", "MultiPolygon"}
        ]
    except (ValueError, KeyError, TypeError) as exc:
        raise ReferentielError(f"Régions NRM illisibles : {exc!r}") from exc
    if len({code for code, *_ in rows}) != NB_REGIONS_NRM or len(rows) != NB_REGIONS_NRM:
        raise ReferentielError(f"{len(rows)} régions NRM lues, {NB_REGIONS_NRM} attendues")
    return rows


def load_departements(
    con: duckdb.DuckDBPyConnection,
    rows: Sequence[tuple[Any, ...]],
    *,
    source_url: str,
    now: datetime,
) -> int:
    """Remplace tout le référentiel en une transaction (tout ou rien)."""
    con.execute("begin transaction")
    try:
        con.execute("delete from raw.ref_departements")
        con.executemany(
            "insert into raw.ref_departements values (?, ?, ?, ?, ?, ?)",
            [(*row, source_url, now) for row in rows],
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return len(rows)


def run(settings: Settings, *, force: bool = False, http: httpx.Client | None = None) -> int:
    """Charge le référentiel s'il est absent (ou si `force`). Renvoie le nombre de lignes."""
    con = storage.connect(settings.duckdb_path)
    try:
        current: int = storage.scalaire(con, "select count(*) from raw.ref_departements")
        if current and not force:
            log.info("Référentiel déjà chargé (%d départements), rien à faire", current)
            return current
        log.info("Téléchargement des contours : %s", settings.ref_departements_url)
        text = download(settings.ref_departements_url, http=http)
        path: Path = settings.landing_dir / "reference" / "departements.geojson"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        australie = settings.pays == "australie"
        rows = parse_regions_nrm(text) if australie else parse_departements(text)
        loaded = load_departements(
            con,
            rows,
            source_url=settings.ref_departements_url,
            now=datetime.now(UTC).replace(tzinfo=None),
        )
        log.info("%d départements chargés dans raw.ref_departements", loaded)
        return loaded
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Charge les référentiels : départements et sites industriels"
    )
    parser.add_argument("--force", action="store_true", help="retélécharger même si déjà chargé")
    args = parser.parse_args(argv)
    try:
        settings = load_settings(require_key=False)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    from feux_pipeline import industriels  # import ici : industriels importe ce module

    try:
        run(settings, force=args.force)
        industriels.run(settings, force=args.force)
        if settings.pays == "australie":
            from feux_pipeline import localites

            localites.run(settings, force=args.force)
    except (ConfigError, ReferentielError, OSError) as exc:
        log.error("Échec du chargement du référentiel : %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
