"""Occupation du sol australienne : carte ABARES « Catchment Scale Land Use », décembre 2023.

Même principe que Corine en France (`occupation_sol.py`) : 5 x 5 points par maille de 0,01°.
L'Atlas numérique (Geoscience Australia) lit lui-même le raster à cette finesse, donc aucun
fichier de plusieurs Go à télécharger. CC BY 4.0. Codes : classification ALUM version 8.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import httpx
import numpy as np
from rasterio.errors import RasterioError
from rasterio.io import MemoryFile

from feux_pipeline import storage
from feux_pipeline.config import AUSTRALIE_BBOX, Settings
from feux_pipeline.occupation_sol import OccupationSolError

log = logging.getLogger("feux_pipeline.occupation_sol_au")
URL = (
    "https://di-daa.img.arcgis.com/arcgis/rest/services/Land_and_vegetation/"
    "Catchment_Scale_Land_Use_Simplified/ImageServer/exportImage"
)
POINTS = 5  # par côté de maille
MAILLES_PAR_DEGRE = 100
LARGEUR, HAUTEUR = 6, 5  # degrés par requête : 49 requêtes
MIN_MAILLES = 5_000_000  # environ 7 millions attendues


def milieu(code: int) -> int:
    """Indice dans occupation_sol.MILIEUX d'un code ALUM ; -1 hors de la carte."""
    dizaine = code // 10
    if dizaine in (22, 31, 41):  # forêts naturelles exploitées, plantations
        return 0
    if 10 <= dizaine <= 21 or dizaine == 65:  # réserves, pâturage naturel, zones humides
        return 1
    if 30 <= dizaine <= 52:  # cultures, prairies semées, élevage intensif
        return 2
    if 53 <= dizaine <= 59:  # villes, industrie, mines
        return 3
    if 60 <= dizaine <= 66:  # eau
        return 4
    return -1


MILIEU_DU_CODE = np.array([milieu(c) for c in range(65536)], dtype=np.int8)


def parts(raster: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(part de chaque milieu, maille couverte) ; première ligne au sud, comme les mailles."""
    lignes, colonnes = raster.shape[0] // POINTS, raster.shape[1] // POINTS
    groupes = MILIEU_DU_CODE[raster[::-1]].reshape(lignes, POINTS, colonnes, POINTS)
    p = np.stack([(groupes == k).mean(axis=(1, 3)) for k in range(5)])
    return p, p[:4].sum(axis=0) > 0  # la pleine eau ne sert à rien


def _bloc(
    client: httpx.Client, ouest: int, sud: int, sleep: Callable[[float], None]
) -> tuple[int, int, np.ndarray]:
    largeur = LARGEUR * MAILLES_PAR_DEGRE * POINTS
    hauteur = HAUTEUR * MAILLES_PAR_DEGRE * POINTS
    params = {
        "bbox": f"{ouest},{sud},{ouest + LARGEUR},{sud + HAUTEUR}",
        "bboxSR": "4326",
        "imageSR": "4326",
        "size": f"{largeur},{hauteur}",
        "format": "tiff",
        "compression": "LZ77",
        "interpolation": "RSP_NearestNeighbor",
        "f": "image",
    }
    erreur: Exception | None = None
    for essai in range(1, 4):
        try:
            r = client.get(URL, params=params)
            r.raise_for_status()
            with MemoryFile(r.content) as memoire, memoire.open() as image:
                raster = image.read(1)
            if raster.shape != (hauteur, largeur):
                raise OccupationSolError(f"Image de taille inattendue : {raster.shape}")
            return ouest, sud, raster
        except (httpx.HTTPError, RasterioError, OccupationSolError) as exc:
            erreur = exc
            if essai < 3:
                sleep(5.0 * essai)
    raise OccupationSolError(f"Occupation du sol illisible en {ouest},{sud} : {erreur}")


def telecharger(
    client: httpx.Client, sleep: Callable[[float], None] = time.sleep
) -> Iterator[tuple[int, int, np.ndarray]]:
    ouest, sud, est, nord = (int(v) for v in AUSTRALIE_BBOX)
    coins = [(x, y) for y in range(sud, nord, HAUTEUR) for x in range(ouest, est, LARGEUR)]
    with ThreadPoolExecutor(4) as pool:
        yield from pool.map(lambda c: _bloc(client, c[0], c[1], sleep), coins)


def run(settings: Settings, *, force: bool = False, http: httpx.Client | None = None) -> int:
    """Charge raw.clc_mailles (mêmes colonnes qu'en France) si elle est vide."""
    con = storage.connect(settings.duckdb_path)
    client = http or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
    try:
        nb: int = storage.scalaire(con, "select count(*) from raw.clc_mailles")
        if nb and not force:
            log.info("Occupation du sol déjà chargée (%d mailles) : rien à faire", nb)
            return nb
        now = datetime.now(UTC).replace(tzinfo=None)
        con.execute("begin transaction")
        try:
            con.execute("delete from raw.clc_mailles")
            for ouest, sud, raster in telecharger(client):
                p, couvertes = parts(raster)
                i, j = np.nonzero(couvertes)
                lot = {
                    "i": i + sud * MAILLES_PAR_DEGRE,
                    "j": j + ouest * MAILLES_PAR_DEGRE,
                    **{f"p{k}": p[k][couvertes].round(4) for k in range(5)},
                }
                if len(i):
                    con.register("lot", lot)
                    con.execute(
                        "insert into raw.clc_mailles "
                        "select i || '_' || j, p0, p1, p2, p3, p4, ?, ? from lot",
                        [URL, now],
                    )
                    con.unregister("lot")
            nb = storage.scalaire(con, "select count(*) from raw.clc_mailles")
            if nb < MIN_MAILLES:
                raise OccupationSolError(f"Seulement {nb} mailles couvertes : source suspecte")
            con.execute("commit")
        except Exception:
            con.execute("rollback")
            raise
        log.info("Occupation du sol de %d mailles chargée", nb)
        return nb
    finally:
        con.close()
        if http is None:
            client.close()
