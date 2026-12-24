"""Localités australiennes (Geoscape, CC BY 4.0) : l'index de la page « Ma localité ».

Elles prennent la place des communes françaises dans raw.ref_communes_centres : un nom, un
centre et la région NRM qui le contient. Pas de contour : la carte s'arrête à la région.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from feux_pipeline import storage
from feux_pipeline.config import AUSTRALIE_BBOX, Settings
from feux_pipeline.npi import _requete
from feux_pipeline.reference import ReferentielError

log = logging.getLogger("feux_pipeline.localites")
URL = (
    "https://services-ap1.arcgis.com/ypkPEy1AmwPKGNNv/arcgis/rest/services/"
    "Localities/FeatureServer/0/query"
)
MIN_LOCALITES = 14_000  # 15 669 en décembre 2026
MAX_HORS_REGION = 0.02  # territoires extérieurs, îles
# Hors de l'emprise demandée à FIRMS (île Norfolk), aucun feu ne serait jamais trouvé.
# Une localité en plusieurs morceaux garde le centre du plus grand.
CHARGEMENT = """
insert into raw.ref_communes_centres
    (code, nom, code_departement, longitude, latitude, source_url, loaded_at)
with l as (
    select unnest(from_json(?1, '[{"code": "VARCHAR", "nom": "VARCHAR", "lon": "DOUBLE",
        "lat": "DOUBLE", "aire": "DOUBLE"}]'), recursive := true)
),
grandes as (
    select * from l qualify row_number() over (partition by code order by aire desc, lon) = 1
)
select g.code, g.nom, d.code, g.lon, g.lat, ?2, ?3
from (select * from grandes where lon between ?4 and ?6 and lat between ?5 and ?7) as g
join raw.ref_departements as d
    on ST_Contains(ST_GeomFromGeoJSON(d.geometrie_geojson), ST_Point(g.lon, g.lat))
qualify row_number() over (partition by g.code order by d.code) = 1
"""


def telecharger(
    *, http: httpx.Client | None = None, sleep: Callable[[float], None] = time.sleep
) -> list[dict[str, Any]]:
    client = http or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
    try:
        base = {"where": "1=1", "f": "json"}
        total = _requete(
            client, {**base, "returnCountOnly": "true"}, attempts=3, sleep=sleep, url=URL
        ).get("count")
        if not isinstance(total, int):
            raise ReferentielError("Nombre de localités absent de la réponse")
        lignes: list[dict[str, Any]] = []
        while len(lignes) < total:
            page = _requete(
                client,
                {
                    **base,
                    "outFields": "loc_pid,loc_name,Shape__Area",
                    "returnGeometry": "false",
                    "returnCentroid": "true",
                    "outSR": 4326,
                    "orderByFields": "objectid",
                    "resultOffset": len(lignes),
                    "resultRecordCount": 1000,
                },
                attempts=3,
                sleep=sleep,
                url=URL,
            ).get("features")
            if not page:
                raise ReferentielError(f"{len(lignes)} localités lues sur {total}")
            try:
                lignes += [
                    {
                        "code": f["attributes"]["loc_pid"],
                        "nom": f["attributes"]["loc_name"],
                        "aire": f["attributes"]["Shape__Area"],
                        "lon": f["centroid"]["x"],
                        "lat": f["centroid"]["y"],
                    }
                    for f in page
                ]
            except (KeyError, TypeError) as exc:
                raise ReferentielError(f"Localité incomplète : {exc}") from exc
        return lignes
    finally:
        if http is None:
            client.close()


def run(settings: Settings, *, force: bool = False, http: httpx.Client | None = None) -> int:
    con = storage.connect(settings.duckdb_path)
    try:
        nb = storage.scalaire(con, "select count(*) from raw.ref_communes_centres")
        if nb and not force:
            log.info("Localités déjà chargées (%d), rien à faire", nb)
            return nb
        lignes = telecharger(http=http)
        attendues = len({ligne["code"] for ligne in lignes})
        con.execute("install spatial; load spatial")
        con.execute("begin transaction")
        try:
            con.execute("delete from raw.ref_communes_centres")
            con.execute(
                CHARGEMENT,
                [
                    json.dumps(lignes),
                    URL,
                    datetime.now(UTC).replace(tzinfo=None),
                    *AUSTRALIE_BBOX,
                ],
            )
            nb = storage.scalaire(con, "select count(*) from raw.ref_communes_centres")
            if nb < MIN_LOCALITES or nb < (1 - MAX_HORS_REGION) * attendues:
                raise ReferentielError(f"{nb} localités placées sur {attendues} : source suspecte")
            con.execute("commit")
        except Exception:
            con.execute("rollback")
            raise
        log.info("%d localités chargées, %d hors des régions", nb, attendues - nb)
        return nb
    finally:
        con.close()
