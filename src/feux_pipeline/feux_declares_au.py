"""Feux déclarés australiens, contours réunis par Geoscience Australia (CC BY 4.0).

« Historical Bushfire Extents 2020-25 » rassemble les relevés des huit États et territoires :
date de départ, surface, méthode de relevé et contour. Le Territoire du Nord a sa propre
couche. Seuls les feux non planifiés (« Bushfire ») sont chargés, tels que reçus : les
doublons et les dates par défaut sont traités ensuite, dans dbt.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from typing import Any

import duckdb
import httpx

from feux_pipeline import storage
from feux_pipeline.config import ConfigError, Settings, load_settings

log = logging.getLogger("feux_pipeline.feux_declares_au")

# Le nom du service contient un tiret demi-cadratin (U+2013), écrit ici en encodage d'URL.
URL = (
    "https://services-ap1.arcgis.com/ypkPEy1AmwPKGNNv/arcgis/rest/services/"
    "Historical_Bushfire_Extents_2020%E2%80%9325_View/FeatureServer"
)
COUCHES = (0, 3)  # Territoire du Nord, autres États
MIN_FEUX = 5000
PAGE = 500  # les contours sont lourds
ETATS = frozenset({"NSW", "VIC", "QLD", "SA", "WA", "TAS", "ACT", "NT"})

COLONNES = {
    "couche": "INTEGER",
    "objectid": "BIGINT",
    "fire_id": "VARCHAR",
    "nom": "VARCHAR",
    "date_depart": "DATE",
    "date_fin": "DATE",
    "cause": "VARCHAR",
    "methode_releve": "VARCHAR",
    "surface_ha": "DOUBLE",
    "etat": "VARCHAR",
    "organisme": "VARCHAR",
    "ouest": "DOUBLE",
    "sud": "DOUBLE",
    "est": "DOUBLE",
    "nord": "DOUBLE",
    "geometrie_geojson": "VARCHAR",
}


class FeuxDeclaresError(RuntimeError):
    """Service indisponible ou données suspectes."""


def normaliser_etat(texte: str | None) -> str:
    """« NSW (New South Wales) » ou « NT » -> code court."""
    code = (texte or "").strip().split(" ", 1)[0].upper()
    if code not in ETATS:
        raise FeuxDeclaresError(f"État inconnu : {texte!r}")
    return code


def _date(millisecondes: int | None) -> date | None:
    """Toutes les dates sont à 0 h UTC, sans heure réelle : aucune conversion de fuseau."""
    if millisecondes is None:
        return None
    return datetime.fromtimestamp(millisecondes / 1000, UTC).date()


def _points(coordonnees: Any) -> Iterator[tuple[float, float]]:
    if coordonnees and isinstance(coordonnees[0], int | float):
        yield coordonnees[0], coordonnees[1]
    else:
        for partie in coordonnees:
            yield from _points(partie)


def lire_feu(couche: int, feature: dict[str, Any]) -> dict[str, Any]:
    p, geometrie = feature["properties"], feature.get("geometry")
    points = list(_points(geometrie["coordinates"])) if geometrie else []
    lons, lats = [x for x, _ in points], [y for _, y in points]
    return {
        "couche": couche,
        "objectid": p["objectid"],
        "fire_id": (p["fire_id"] or "").strip() or None,
        "nom": p["fire_name"],
        "date_depart": _date(p["ignition_date"]),
        "date_fin": _date(p["extinguish_date"]),
        "cause": p["ignition_cause"],
        "methode_releve": p["capt_method"],
        "surface_ha": p["area_ha"],
        "etat": normaliser_etat(p["state"]),
        "organisme": p["agency"],
        "ouest": min(lons, default=None),
        "sud": min(lats, default=None),
        "est": max(lons, default=None),
        "nord": max(lats, default=None),
        "geometrie_geojson": json.dumps(geometrie, separators=(",", ":")) if points else None,
    }


def _interroger(
    client: httpx.Client,
    couche: int,
    params: dict[str, str | int | float],
    *,
    essais: int = 4,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Une requête ArcGIS, avec reprises. Une erreur peut arriver avec un statut HTTP 200."""
    erreur: Exception | str = ""
    for essai in range(1, essais + 1):
        try:
            reponse = client.get(
                f"{URL}/{couche}/query", params={"where": "fire_type='Bushfire'", **params}
            )
            reponse.raise_for_status()
            donnees = reponse.json()
            if "error" not in donnees:
                return donnees
            erreur = str(donnees["error"])
        except (httpx.HTTPError, ValueError) as exc:
            erreur = exc
        if essai < essais:
            log.warning("Essai %d/%d échoué (%s), nouvel essai", essai, essais, erreur)
            sleep(3.0 * essai)
    raise FeuxDeclaresError(f"Couche {couche} illisible après {essais} essais : {erreur}")


def _completer(
    client: httpx.Client,
    couche: int,
    page: list[dict[str, Any]],
    sleep: Callable[[float], None],
) -> list[dict[str, Any]]:
    """La simplification fait perdre au service certains contours (298 feux, dont un de
    175 000 ha) : on les redemande sans simplifier."""
    perdus = [f["properties"]["objectid"] for f in page if not f.get("geometry")]
    if not perdus:
        return page
    reponse = _interroger(
        client,
        couche,
        {
            "objectIds": ",".join(map(str, perdus)),
            "outFields": "objectid",
            "outSR": 4326,
            "geometryPrecision": 5,
            "f": "geojson",
        },
        sleep=sleep,
    )
    contours = {f["properties"]["objectid"]: f.get("geometry") for f in reponse["features"]}
    return [
        f if f.get("geometry") else {**f, "geometry": contours.get(f["properties"]["objectid"])}
        for f in page
    ]


def telecharger(
    http: httpx.Client | None = None, *, sleep: Callable[[float], None] = time.sleep
) -> list[dict[str, Any]]:
    """Tous les feux des deux couches ; refuse un total différent de celui annoncé."""
    client = http or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
    feux: list[dict[str, Any]] = []
    try:
        for couche in COUCHES:
            total = _interroger(
                client, couche, {"returnCountOnly": "true", "f": "json"}, sleep=sleep
            )["count"]
            lus = 0
            while lus < total:
                page = _interroger(
                    client,
                    couche,
                    {
                        "outFields": "*",
                        "outSR": 4326,
                        "maxAllowableOffset": 0.001,
                        "geometryPrecision": 5,
                        "orderByFields": "objectid",
                        "resultOffset": lus,
                        "resultRecordCount": PAGE,
                        "f": "geojson",
                    },
                    sleep=sleep,
                )["features"]
                if not page:
                    break
                feux += [lire_feu(couche, f) for f in _completer(client, couche, page, sleep)]
                lus += len(page)
            if lus != total:
                raise FeuxDeclaresError(f"Couche {couche} : {lus} feux lus, {total} annoncés")
    finally:
        if http is None:
            client.close()
    return feux


def charger(con: duckdb.DuckDBPyConnection, feux: list[dict[str, Any]], *, now: datetime) -> int:
    """Remplace toute la table en une transaction (tout ou rien)."""
    if len(feux) < MIN_FEUX:
        raise FeuxDeclaresError(f"Seulement {len(feux)} feux (au moins {MIN_FEUX})")
    valeurs = ", ".join(f"r.{c}" for c in COLONNES)
    con.execute("begin transaction")
    try:
        con.execute("delete from raw.feux_declares_au")
        con.execute(
            f"insert into raw.feux_declares_au select {valeurs}, ?2 "
            f"from (select unnest(from_json(?1, '[{json.dumps(COLONNES)}]')) as r)",
            [json.dumps(feux, default=str), now],
        )
        con.execute("commit")
    except Exception:
        con.execute("rollback")
        raise
    return len(feux)


def run(settings: Settings, *, force: bool = False, http: httpx.Client | None = None) -> int:
    """Charge les feux s'ils sont absents (ou si `force`). Renvoie le nombre de feux."""
    con = storage.connect(settings.duckdb_path)
    try:
        presents = storage.scalaire(con, "select count(*) from raw.feux_declares_au")
        if presents and not force:
            log.info("Feux déclarés déjà chargés (%d), rien à faire", presents)
            return presents
        nb = charger(con, telecharger(http), now=datetime.now(UTC).replace(tzinfo=None))
        log.info("%d feux chargés dans raw.feux_declares_au", nb)
        return nb
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Charge les feux déclarés australiens")
    parser.add_argument("--force", action="store_true", help="recharger même si déjà présents")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s - %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        run(load_settings(require_key=False), force=args.force)
    except ConfigError as exc:
        print(f"Erreur de configuration : {exc}", file=sys.stderr)
        return 2
    except (FeuxDeclaresError, OSError) as exc:
        log.error("Échec du chargement des feux déclarés : %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
